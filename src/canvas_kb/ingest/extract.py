"""Synchronous extraction. Callers run parsing and cache I/O in a worker thread."""

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree

import pdfplumber
from bs4 import BeautifulSoup
from docx import Document
from pptx import Presentation
from pptx.opc.constants import RELATIONSHIP_TYPE as RT

from .. import paths
from ..files import atomic_write_bytes
from ..schemas import TextStatus
from .subtitle import parse


@dataclass(frozen=True)
class Extraction:
    text: str
    status: TextStatus
    page_count: int | None = None
    empty_pages: list[int] = field(default_factory=list)
    duration_s: int | None = None


def clean_document_pages(pages: list[str]) -> list[str]:
    """Keep the first occurrence of recurring margins, never dedupe body paragraphs."""
    lines = [
        [
            s
            for line in page.splitlines()
            if (s := " ".join(line.split())) and not re.fullmatch(r"\d+(?:\s*/\s*\d+)?", s)
        ]
        for page in pages
    ]
    margins = Counter(line for page in lines if len(page) > 1 for line in {page[0], page[-1]})
    seen = set()
    cleaned = []
    for page in lines:
        kept = []
        for i, line in enumerate(page):
            if i in (0, len(page) - 1) and margins[line] >= max(2, len(pages) / 2):
                if line in seen:
                    continue
                seen.add(line)
            kept.append(line)
        cleaned.append("\n".join(kept))
    return cleaned


def _slide_text(shapes):
    for shape in sorted(shapes, key=lambda s: (s.top or 0, s.left or 0)):
        if hasattr(shape, "shapes"):
            yield from _slide_text(shape.shapes)
        elif shape.has_text_frame:
            yield shape.text
        elif shape.has_table:
            for row in shape.table.rows:
                yield " | ".join(cell.text for cell in row.cells)


def _slides(data):
    for slide in Presentation(BytesIO(data)).slides:
        lines = list(_slide_text(slide.shapes))
        for rel in slide.part.rels.values():
            if not rel.is_external and rel.reltype == RT.DIAGRAM_DATA:
                root = ElementTree.fromstring(rel.target_part.blob)
                lines.extend(
                    t.text or ""
                    for t in root.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}t")
                )
        # Keep notes outside the visible page margins until footer removal.
        notes = slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
        yield (
            "\n".join(lines).replace("\x0b", "\n"),
            notes.text.replace("\x0b", "\n") if notes else "",
        )


def _docx(data):
    for block in Document(BytesIO(data)).iter_inner_content():
        if hasattr(block, "text"):
            yield block.text
        else:
            for row in block.rows:
                yield " | ".join(c.text for c in row.cells)


def extract(data: bytes, extension: str) -> Extraction:
    extension = extension.lower()
    if extension == ".pdf":
        with pdfplumber.open(BytesIO(data)) as doc:
            pages = []
            for page in doc.pages:
                pages.append(page.extract_text() or "")
                page.close()
        # Measure raw visible text before removing repeated margins.
        empty = [i for i, p in enumerate(pages, 1) if len("".join(p.split())) < 20]
        pages = clean_document_pages(pages)
    elif extension == ".pptx":
        slides = list(_slides(data))
        empty = [i for i, (page, notes) in enumerate(slides, 1) if not (page + notes).strip()]
        visible = clean_document_pages([page for page, _ in slides])
        pages = [f"{page}\n{notes}" for page, (_, notes) in zip(visible, slides)]
    elif extension == ".docx":
        pages = ["\n".join(_docx(data))]
        empty = [] if pages[0].strip() else [1]
    elif extension in (".html", ".htm"):
        soup = BeautifulSoup(data, "html.parser")
        for tag in soup(["script", "style", "noscript", "head"]):
            tag.decompose()
        pages = [soup.get_text("\n", strip=True)]
        empty = [] if pages[0] else [1]
    else:
        return Extraction("", TextStatus.UNSUPPORTED)
    status = TextStatus.OK
    if len(empty) * 5 >= len(pages) * 4:
        status = TextStatus.NO_TEXT
    elif empty:
        status = TextStatus.PARTIAL
    text = "\n".join(f"[p.{i}]\n{page.strip()}" for i, page in enumerate(pages, 1))
    return Extraction(text, status, len(pages), empty)


def cache_path(sha256: str, extension: str) -> Path:
    if not re.fullmatch("[0-9a-f]{64}", sha256):
        raise ValueError("无效文件哈希")
    kind = extension.lower().removeprefix(".")
    if not re.fullmatch("[a-z0-9]+", kind):
        raise ValueError("无效文件类型")
    return paths.text_cache_dir() / f"{sha256}-{kind}-v1.txt"


def source_cache(sha256: str, extension: str) -> Path:
    """Use legacy cache only when its sidecar confirms the exact format."""
    cache = cache_path(sha256, extension)
    if not cache.is_file():
        old = cache.with_name(f"{sha256}-v1.txt")
        try:
            info = json.loads(old.with_suffix(".json").read_bytes())
            if info["format"][0] == extension.lower():
                return old
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            pass
    return cache


def _transcript(text: str, duration: int | None) -> Extraction:
    # Count cleaned speech, excluding timestamps added by the subtitle parser.
    speech = re.sub(r"^\[\d+:\d{2}:\d{2}\] ", "", text, flags=re.MULTILINE).strip()
    status = TextStatus.OK if len(speech) >= 300 else TextStatus.NO_TEXT
    return Extraction(text, status, duration_s=duration)


def extract_cached(
    path: Path, sha256: str, *, transcript: bool = False, data: bytes | None = None
) -> Extraction:
    ext = path.suffix.lower()
    if not transcript and ext not in {".pdf", ".pptx", ".docx", ".html", ".htm"}:
        return Extraction("", TextStatus.UNSUPPORTED)
    cache = cache_path(sha256, ext)
    meta = cache.with_suffix(".json")
    try:
        info = json.loads(meta.read_bytes())
        if info["format"] == [ext, transcript]:
            text = cache.read_text(encoding="utf-8")
            if transcript:
                # Re-evaluate old V1 caches which marked all parsed subtitles as OK.
                return _transcript(text, info["duration_s"])
            return Extraction(
                text,
                TextStatus(info["status"]),
                info["page_count"],
                info["empty_pages"],
                info["duration_s"],
            )
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if data is None:
        data = path.read_bytes()
    if transcript:
        result = _transcript(*parse(data, ext))
    else:
        try:
            result = extract(data, ext)
        except Exception:  # noqa: BLE001 - isolate third-party parsers
            # Broken documents remain available to open locally.
            return Extraction("", TextStatus.ERROR)
    if result.status == TextStatus.UNSUPPORTED:
        return result
    info = {
        "format": [ext, transcript],
        "status": result.status,
        "page_count": result.page_count,
        "empty_pages": result.empty_pages,
        "duration_s": result.duration_s,
    }
    for target, payload in ((cache, result.text.encode()), (meta, json.dumps(info).encode())):
        if not target.exists():
            atomic_write_bytes(target, payload)
    return result
