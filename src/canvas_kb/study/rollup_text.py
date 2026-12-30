"""Shared, source-bounded Markdown format for API and pasted recording summaries."""

import re
from dataclasses import dataclass

from ..api.errors import ApiError
from .audit import clean_modern, preview_markdown
from .parse import parse_blocks
from .prompt import _fill

CROSS = "## 期末复习主线（跨周串联）"
_WEEK = re.compile(r"^##\s+W(\d{1,9})\s*[｜|:：–—-]\s*(.+)$", re.IGNORECASE)
_SECTIONS = ("### 核心知识点", "### 考点与老师强调")
_TOKEN = re.compile(r"<!--\s*rollup:([a-f0-9]{64})\s*-->")


@dataclass(frozen=True)
class Note:
    title: str
    body: str
    status: str = "ready"

    def section(self, week: int) -> str:
        return f"## W{week:02d}｜{self.title}\n\n{self.body}"


INCOMPLETE = Note(
    "录音转录不完整",
    "### 说明\n\n原始转录不完整，暂以课件为准。补录完整字幕后，可一键更新汇总，补充本周重点。",
    "incomplete",
)


def assemble(code: str, notes: dict[int, Note], cross: str) -> str:
    first, last = min(notes), max(notes)
    parts = [
        f"# {code} 录播重点提炼汇总（W{first:02d}–W{last:02d}）",
        "仅据已归类的课程录音整理，按教学周更新。转录不完整的周次仅保留说明。",
        *(notes[w].section(w) for w in sorted(notes)),
    ]
    if cross:
        parts.extend((CROSS, cross))
    return "\n\n".join(parts)


def _sample(text: str, budget: int) -> str:
    if len(text) <= budget:
        return text
    # Take windows throughout the recording, including the opening and closing
    # reminders. Delimit omissions to avoid joining unrelated statements.
    width = max(1, budget // 6 - 8)
    starts = [(len(text) - width) * i // 5 for i in range(6)]
    return "\n（中间略）\n".join(text[i : i + width] for i in starts)


def week_prompt(code: str, week: int, texts: tuple[str, ...], budget: int) -> str:
    parts = [f"录音 {i}\n{_sample(text, budget // len(texts))}" for i, text in enumerate(texts, 1)]
    return _fill("rollup_week", course=code, week=f"{week:02d}", materials="\n\n".join(parts))


def synthesis_prompt(code: str, notes: dict[int, Note], budget: int) -> str:
    ready = [n.section(w) for w, n in sorted(notes.items()) if n.status == "ready"]
    sections = [_sample(section, budget // len(ready)) for section in ready]
    return _fill("rollup_synthesis", course=code, materials="\n\n".join(sections))


def _invalid():
    return ApiError(
        422, "invalid_rollup", "请核对周次、主题、两个三级标题和期末复习主线，粘贴完整清单。"
    )


def _clean(raw: str) -> str:
    doc = clean_modern(parse_blocks(raw))
    if not doc.blocks or any(b.kind in ("code", "table") for b in doc.blocks):
        raise _invalid()
    return preview_markdown(doc).strip()


def _note(title: str, body: str) -> Note:
    headings = re.findall(r"^#.*$", body, re.MULTILINE)
    first, _, second = body.partition(_SECTIONS[1])
    if (
        not title.strip()
        or tuple(headings) != _SECTIONS
        or not first.startswith(_SECTIONS[0])
        or not first.removeprefix(_SECTIONS[0]).strip()
        or not second.strip()
    ):
        raise _invalid()
    return Note(title.strip(), body)


def read_week(raw: str, week: int) -> Note:
    title, _, body = _clean(raw).partition("\n")
    if match := _WEEK.fullmatch(title):
        if int(match[1]) != week:
            raise _invalid()
        title = match[2]
    else:
        title = re.sub(r"^(?:#+\s*|(?:topic_title|主题)[：:]\s*)", "", title)
    return _note(title, body.strip())


def read_cross(raw: str) -> str:
    body = _clean(raw).removeprefix(CROSS).strip()
    if not body or re.search(r"^#", body, re.MULTILINE):
        raise _invalid()
    return body


def web_prompt(code, targets, cached, incomplete, token):
    weeks = "、".join(f"W{w:02d}" for w in targets) or "无"
    skip = "、".join(f"W{w:02d}" for w in incomplete) or "无"
    parts = [
        f"{code} 录播重点提炼汇总。需蒸馏：{weeks}。转录不完整（程序补说明，不要写）：{skip}。",
        f"第一行原样保留 <!-- rollup:{token} -->，用来核对材料版本。",
        "按周升序只返回需蒸馏周的二级标题、主题与两节正文，最后给出一份期末复习主线。",
        "以下各段的输出格式只适用于相应部分。旧周清单仅供串联，不要重复输出。",
    ]
    for week, texts in targets.items():
        # Bound multi-week clipboard exports as well as individual long recordings.
        parts.append(week_prompt(code, week, texts, min(60000, 120000 // len(targets))))
    if targets or any(n.status == "ready" for n in cached.values()):
        parts.append("结合上面新周的提炼与下列旧周清单。\n" + synthesis_prompt(code, cached, 40000))
    else:
        parts.append("没有可读字幕，请仅返回首行版本标记。")
    return "\n\n".join(parts)


def read_web(raw, available, pending, incomplete, token):
    if any(sent != token for sent in _TOKEN.findall(raw)):
        raise ApiError(409, "materials_changed", "录音已变化，请重新导出提示词。")
    text = _TOKEN.sub("", raw).strip()
    if not available and not text and _TOKEN.search(raw):
        return {}, ""
    sections = re.split(r"(?m)(?=^##\s+)", _clean(text))
    notes = {}
    cross = ""
    seen = set()
    for section in sections[1:]:
        title, _, body = section.strip().partition("\n")
        if cross:
            raise _invalid()
        if title == CROSS:
            cross = read_cross(body)
        elif match := _WEEK.fullmatch(title):
            week = int(match[1])
            if week in seen or week not in available | incomplete:
                raise _invalid()
            seen.add(week)
            if week in available:
                notes[week] = _note(match[2], body.strip())
        else:
            raise _invalid()
    if not pending <= notes.keys() or (available and not cross) or not (cross or seen):
        raise _invalid()
    return notes, cross if available else ""
