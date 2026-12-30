"""Asynchronous generation and content-addressed, resumable evidence extraction."""

import asyncio
import hashlib
import re
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import NamedTemporaryFile

from openai import AsyncOpenAI

from .. import paths
from ..schemas import GenerateStage as Stage
from ..schemas import WarningItem
from .audit import audit, preview_markdown
from .parse import parse
from .prompt import Source, build_prompt, is_assessment, map_prompt
from .render import render_docx

Progress = Callable[[Stage, int | None, int | None], Awaitable[None]]
SEGMENT_SECONDS = 25 * 60
SEGMENT_CHARS = 20_000
# The shared evidence prompt is unchanged. Keep old preview/lecture cache keys;
# a changed guide map prompt already gets a new key through its content.
_MAP_VERSION = "3"
_ADMIN = re.compile(
    r"office hours?|consultation|contact (?:me|us)|group registration|academic integrity|"
    r"special consideration|absence|请假|分组|咨询时间|联系方式|学术规范",
    re.IGNORECASE,
)
_TIME = re.compile(r"(?<!\d)(\d{1,3}):([0-5]\d):([0-5]\d)(?!\d)")
_CONTEXT = re.compile(
    r"context[_ ]length[_ ]exceeded|maximum context|context (?:window|length|limit)|too many tokens|input (?:is )?too long|exceeds? .{0,20}token limit|上下文.{0,10}(超|长)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Generated:
    markdown: str
    warnings: list[WarningItem]
    docx: bytes
    preview: str


class TruncatedMapError(ValueError):
    pass


def estimate_tokens(text: str) -> int:
    # Conservative multilingual estimate, also works for non-OpenAI tokenizers.
    ascii_count = sum(c.isascii() for c in text)
    return len(text) - ascii_count + (ascii_count + 2) // 3


def segments(text: str, cap: int = SEGMENT_CHARS) -> Iterator[str]:
    """Prefer complete cues, split even a single overlong untimed cue without loss."""
    if cap <= 0:
        raise ValueError("invalid character limit")
    chunk = ""
    start = None
    for line in text.splitlines(keepends=True):
        stamp = _TIME.search(line)
        seconds = None
        if stamp:
            seconds = int(stamp[1]) * 3600 + int(stamp[2]) * 60 + int(stamp[3])
        if chunk and (
            len(chunk) + len(line) > cap
            or (start is not None and seconds is not None and seconds - start >= SEGMENT_SECONDS)
        ):
            yield chunk
            chunk = ""
            start = None
        if start is None:
            start = seconds
        for offset in range(0, len(line), cap):
            part = line[offset : offset + cap]
            if offset + cap < len(line):
                yield part
            else:
                chunk += part
    if chunk:
        yield chunk


def _store(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(text.encode())
        except OSError:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


async def finish(
    markdown: str,
    kind: str,
    sources: list[Source],
    course: str,
    week: int | None,
    progress: Progress | None = None,
    *,
    api_truncated: bool | None = None,
) -> Generated:
    """Both entry points use exactly the same checks and Word conversion."""
    if progress:
        await progress(Stage.CHECKING, None, None)
    checked = await asyncio.to_thread(
        lambda: audit(parse(markdown, kind), kind, sources, api_truncated=api_truncated)
    )
    if progress:
        await progress(Stage.RENDERING, None, None)
    docx = await asyncio.to_thread(
        render_docx, checked.document, kind, sources, course, week, warnings=checked.warnings
    )
    return Generated(markdown, checked.warnings, docx, preview_markdown(checked.document))


class ApiEngine:
    def __init__(
        self,
        client: AsyncOpenAI,
        model: str,
        context_length: int = 64_000,
        progress: Progress | None = None,
        cancel: asyncio.Event | None = None,
    ):
        self.client = client
        self.model = model
        self.context_length = context_length
        self.progress = progress
        self.cancel = cancel

    def _check(self):
        if self.cancel and self.cancel.is_set():
            raise asyncio.CancelledError

    async def _stage(self, stage: Stage, done: int | None = None, total: int | None = None):
        self._check()
        if self.progress:
            await self.progress(stage, done, total)
        self._check()

    async def _request(self, prompt: str) -> tuple[str, bool]:
        self._check()
        call = self.client.chat.completions.create(
            model=self.model, messages=[{"role": "user", "content": prompt}]
        )
        if self.cancel is None:
            result = await call
        else:
            request = asyncio.create_task(call)
            stop = asyncio.create_task(self.cancel.wait())
            try:
                await asyncio.wait((request, stop), return_when=asyncio.FIRST_COMPLETED)
                self._check()
                result = await request
            finally:
                for task in (request, stop):
                    task.cancel()
                await asyncio.gather(request, stop, return_exceptions=True)
        content = result.choices[0].message.content
        if not content or not content.strip():
            raise ValueError("empty model response")
        return content, getattr(result.choices[0], "finish_reason", None) == "length"

    async def _evidence(self, label: str, chunk: str, kind: str) -> str:
        prompt = map_prompt(label, chunk, kind=kind)
        key = hashlib.sha256(f"map-v{_MAP_VERSION}\0{self.model}\0{prompt}".encode()).hexdigest()
        cache = paths.data_dir() / "cache" / "map" / (key + ".txt")
        try:
            cached = await asyncio.to_thread(cache.read_text, encoding="utf8")
            if cached.strip():
                return cached
        except (FileNotFoundError, UnicodeDecodeError):
            pass
        try:
            evidence, truncated = await self._request(prompt)
            if truncated:
                raise TruncatedMapError("分段笔记被截断，请重试或更换模型。")
        except Exception as exc:
            # The configured context can be larger than the actual endpoint's.
            if len(chunk) < 1024 or not _CONTEXT.search(str(exc)):
                raise
            middle = len(chunk) // 2
            left = await self._evidence(label, chunk[:middle], kind)
            right = await self._evidence(label, chunk[middle:], kind)
            evidence = left + "\n" + right
        await asyncio.to_thread(_store, cache, evidence)
        return evidence

    def _chunks(self, sources: list[Source]) -> dict[str, list[str]]:
        cap = max(1, min(SEGMENT_CHARS, int(self.context_length * 0.6)))
        slides = "".join(s.content for s in sources if not s.recording)
        map_slides = (
            not any(s.recording for s in sources)
            or estimate_tokens(slides) > 0.5 * self.context_length
        )
        return {
            s.label: list(segments(s.content, cap)) for s in sources if s.recording or map_slides
        }

    async def _map(self, sources: list[Source], kind: str) -> list[Source]:
        chunks = await asyncio.to_thread(self._chunks, sources)
        total = sum(map(len, chunks.values()))
        done = 0
        mapped = []
        await self._stage(Stage.MAPPING, done, total)
        for s in sources:
            if s.label not in chunks:
                mapped.append(s)
                continue
            notes = []
            for chunk in chunks[s.label]:
                notes.append(await self._evidence(s.label, chunk, kind))
                done += 1
                await self._stage(Stage.MAPPING, done, total)
            if kind == "review":
                # Shared map notes intentionally omit general announcements.
                # Carry a small number of original cues into the optional sixth section.
                text = s.content
                notices = []
                for match in _ADMIN.finditer(text):
                    notices.append(text[max(0, match.start() - 70) : match.end() + 210])
                    if len(notices) == 4:
                        break
                if notices:
                    notes.append("行政事项原文摘录\n" + "\n…\n".join(notices))
            mapped.append(replace(s, text="证据笔记\n" + "\n".join(notes)))
        return mapped

    async def generate(
        self, kind: str, sources: list[Source], course: str, week: int | None
    ) -> Generated:
        await self._stage(Stage.READING)
        # Retain the full snapshot for audit and Word, including unread attachments.
        readable = [s for s in sources if not s.scan and not s.unread]
        prompt = await asyncio.to_thread(
            build_prompt,
            kind,
            readable,
            course,
            week,
            assessment_budget=min(18000, max(300, int(self.context_length * 0.6) - 900)),
        )
        markdown = None
        if is_assessment(kind, readable):
            # One bounded selection request. Never expand a lightweight guide
            # into one provider request per chunk of every sample paper.
            await self._stage(Stage.WRITING)
            markdown, truncated = await self._request(prompt)
        elif await asyncio.to_thread(estimate_tokens, prompt) <= 0.7 * self.context_length:
            await self._stage(Stage.WRITING)
            try:
                markdown, truncated = await self._request(prompt)
            except Exception as exc:
                if not _CONTEXT.search(str(exc)):
                    raise
        if markdown is None:
            condensed = await self._map(readable, kind)
            await self._stage(Stage.WRITING)
            markdown, truncated = await self._request(build_prompt(kind, condensed, course, week))
        generated = await finish(
            markdown, kind, sources, course, week, self._stage, api_truncated=truncated
        )
        self._check()
        return generated
