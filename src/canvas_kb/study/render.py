"""Render parsed blocks using only the styles in base.docx."""

import re
import sys
from copy import deepcopy
from datetime import date
from importlib.resources import files
from io import BytesIO

from docx import Document
from docx.enum.text import WD_LINE_SPACING
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Emu, Mm, Pt, RGBColor

from ..paths import STUDY_TITLES
from ..schemas import WarningItem
from .audit import page_warnings
from .guide import attachment_names
from .parse import Block, StudyText, inline
from .prompt import Source

_SYMBOLS = {
    "Theta": "Θ",
    "Omega": "Ω",
    "Phi": "Φ",
    "Psi": "Ψ",
    "psi": "ψ",
    "log": "log",
    "ln": "ln",
    "max": "max",
    "min": "min",
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "delta": "δ",
    "theta": "θ",
    "lambda": "λ",
    "mu": "μ",
    "pi": "π",
    "rho": "ρ",
    "sigma": "σ",
    "phi": "φ",
    "omega": "ω",
    "Delta": "Δ",
    "Sigma": "Σ",
    "sum": "∑",
    "infty": "∞",
    "pm": "±",
    "cdot": "⋅",
    "times": "×",
    "le": "≤",
    "leq": "≤",
    "ge": "≥",
    "geq": "≥",
    "neq": "≠",
    "approx": "≈",
    "to": "→",
    "rightarrow": "→",
}
_SUPER = str.maketrans("0123456789+-=()in", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁱⁿ")
_SUB = str.maketrans("0123456789+-=()in", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ᵢₙ")
_COMPLEX = re.compile(r"\\(?:frac|[td]frac|sqrt|begin|end|[a-zA-Z]*matrix|\\)|\n")
_CITE = re.compile(r"(\[(?:R\d+(?: [\d:]+(?:\s*[-–—]\s*[\d:]+)?)?|S\d+(?: p\.[\d–-]+)?)\])")
_UNSAFE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _safe(text: str) -> str:
    return _UNSAFE.sub(lambda m: ascii(m[0])[1:-1], text)


def _math(raw: str) -> str | None:
    """Return None unless every operation can be represented safely in Unicode."""
    if _COMPLEX.search(raw):
        return None
    width = 1 if raw.startswith("$") and not raw.startswith("$$") else 2
    body = raw[width:-width]
    body = re.sub(r"\\([a-zA-Z]+)", lambda m: _SYMBOLS.get(m[1], m[0]), body)

    def script(match: re.Match) -> str:
        chars = match[2] or match[3]
        mapping = _SUPER if match[1] == "^" else _SUB
        if all(ord(c) in mapping for c in chars):
            return chars.translate(mapping)
        return match[0]

    body = re.sub(r"([_^])(?:\{([^{}]+)\}|([0-9in]))", script, body)
    return None if re.search(r"[\\{}_^]", body) else body


def _runs(p, text: str):
    text = _safe(text)
    # Bare LaTeX often contains Markdown delimiters. Preserve the complete line.
    if _COMPLEX.search(text) and not re.search(r"\$|\\\(|\\\[", text):
        p.add_run(text, "Study Code")
        return
    for kind, value in inline(text):
        if kind == "math":
            pretty = _math(value)
            if pretty is None:
                p.add_run(value, "Study Code")
            else:
                p.add_run(pretty)
        elif kind == "code":
            p.add_run(value, "Study Code")
        elif kind == "plain":
            for i, part in enumerate(_CITE.split(value)):
                if part:
                    p.add_run(part, "Study Citation" if i % 2 else None)
        else:
            run = p.add_run(value)
            if kind == "bold":
                run.bold = True
            else:
                run.italic = True


def _table(doc, block: Block, *, after_heading: bool, light: bool = False, literal: bool = False):
    count = len(block.rows[0])
    table = doc.add_table(rows=0, cols=count, style="Study Grid")
    table.autofit = False
    margins = table.style.element.find("w:tblPr/w:tblCellMar", table.style.element.nsmap)
    if margins is not None:
        table._tbl.tblPr.insert_element_before(deepcopy(margins), "w:tblLook")
    # Previewers may ignore conditional styles. Resolve fills from the named
    # template style so a white header remains readable there too.
    fills = {
        band.get(qn("w:type")): band.find("w:tcPr/w:shd", band.nsmap)
        for band in table.style.element.findall(qn("w:tblStylePr"))
    }
    if light:
        # Set both the style and the explicit cell fill for Word and previewers.
        fills["firstRow"].set(qn("w:fill"), "E4EDF2")
        doc.styles["Study Header Cell"].font.color.rgb = RGBColor.from_string("263C4C")
    section = doc.sections[0]
    width = section.page_width - section.left_margin - section.right_margin
    table_width = table._tbl.tblPr.find(qn("w:tblW"))
    table_width.set(qn("w:type"), "dxa")
    table_width.set(qn("w:w"), str(Emu(width).twips))
    fractions = [1 / count] * count
    if literal:
        fractions = {2: [0.23, 0.77], 3: [0.34, 0.12, 0.54]}[count]
    elif count == 3 and "英文" in block.rows[0][0]:
        fractions = [0.25, 0.22, 0.53]
    for col, fraction in zip(table.columns, fractions):
        col.width = Emu(round(width * fraction))
    for i, values in enumerate(block.rows):
        row = table.add_row()
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        if not i:
            row._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for cell, value in zip(row.cells, values):
            band = "firstRow" if not i else "band1Horz" if i % 2 else "band2Horz"
            cell._tc.get_or_add_tcPr().append(deepcopy(fills[band]))
            p = cell.paragraphs[0]
            p.style = "Study Cell" if i else "Study Header Cell"
            if not i and after_heading:
                p.paragraph_format.keep_with_next = True
            if literal:
                p.add_run(_safe(value))
            else:
                _runs(p, value)


def _callout(doc, style: str):
    p = doc.add_paragraph(style=style)
    for prop in ("w:pBdr", "w:shd"):
        p._p.get_or_add_pPr().append(deepcopy(p.style.element.pPr.find(qn(prop))))
    return p


def _aside(doc, text: str):
    p = doc.add_paragraph(style="Study Aside")
    # Some previewers only display explicit paragraph borders. There is no fill.
    p._p.get_or_add_pPr().append(deepcopy(p.style.element.pPr.find(qn("w:pBdr"))))
    p.add_run("老师课堂提醒   ", "Study Aside Label")
    _runs(p, text)


def course_label(course: str) -> str:
    """The study engine supplies 'code · name' or a standalone display name."""

    def normalized(text: str) -> str:
        return re.sub(r"[\s-]+", "", text).casefold()

    label = " ".join(_safe(course).split())
    code, separator, name = label.partition(" · ")
    if separator and normalized(code) in normalized(name):
        label = name
    return label if len(label) <= 60 else label[:59].rstrip() + "…"


def _guide_metadata(doc, sources):
    p = doc.add_paragraph(style="Study Source")
    url = sources[0].facts.html_url
    p.add_run("来源  ")
    if url and url.startswith(("https://", "http://")):
        link = OxmlElement("w:hyperlink")
        link.set(qn("r:id"), p.part.relate_to(_safe(url), RT.HYPERLINK, is_external=True))
        link.append(p.add_run("Canvas 作业页 ↗")._r)
        p._p.append(link)
    else:
        p.add_run("Canvas 作业页")
    if sources[0].facts.scope_guide:
        p.add_run(f"  ·  整理于 {date.today():%Y-%m-%d}")
        return
    names = "、".join(attachment_names(sources)) or "无额外附件"
    p.add_run(f"  ·  {_safe(names)}  ·  解析于 {date.today():%Y-%m-%d}")


def _compact_styles(doc, rollup):
    # Keep the range together in a one-line rollup title for ordinary course codes.
    if rollup:
        section = doc.sections[0]
        section.left_margin = section.right_margin = Mm(20)
    doc.styles["Study Title"].font.size = Pt(20 if rollup else 22)
    doc.styles["Study Title"].paragraph_format.space_after = Pt(6)
    doc.styles["Normal"].font.size = Pt(11)
    doc.styles["Normal"].paragraph_format.line_spacing = Pt(18)
    for level in (2, 3):
        fmt = doc.styles[f"Heading {level}"].paragraph_format
        fmt.space_before = Pt(9 if level == 2 else 6)
        fmt.space_after = Pt(4)
    for level in (1, 2):
        style = doc.styles[f"Study List {level}"]
        style.font.size = Pt(11)
        fmt = style.paragraph_format
        fmt.keep_together = True
        fmt.left_indent = Mm(6 * level)
        fmt.first_line_indent = Mm(-5)
        fmt.space_after = Pt(2 if rollup else 3)
    if sys.platform == "darwin":
        # The template's Windows font may otherwise fall back glyph by glyph.
        for fonts in doc.styles.element.xpath(".//w:rFonts[@w:eastAsia='Microsoft YaHei']"):
            fonts.set(qn("w:eastAsia"), "Hiragino Sans GB")


def render_docx(
    document: StudyText,
    kind: str,
    sources: list[Source],
    course: str,
    week: int | None,
    *,
    warnings: list[WarningItem] | None = None,
) -> bytes:
    doc = Document(BytesIO(files(__package__).joinpath("base.docx").read_bytes()))
    rollup = kind == "rollup"
    modern = document.version == 4 or rollup
    if kind == "guide" or document.version >= 3 or rollup:
        # Keep bilingual lines readable without compounding CJK fallback font metrics.
        body = doc.styles["Normal"].paragraph_format
        body.line_spacing = Pt(19)
        body.line_spacing_rule = WD_LINE_SPACING.AT_LEAST
    if modern:
        _compact_styles(doc, rollup)
    if kind == "lecture":
        sources = [source for source in sources if source.recording]
    code = _safe(course.partition(" · ")[0])
    course = course_label(course)
    blocks = document.blocks
    facts = None
    if kind == "guide" and week is None and sources and sources[0].facts:
        facts = sources[0].facts
        title = f"{code} — {_safe(facts.title)}" if modern else _safe(facts.title) + " · 作业解析"
        label = "作业解析"
        if modern and facts.scope_guide:
            label = "考试备考路标" if facts.assessment_kind == "exam" else "Quiz 备考路标"
            title = f"{_safe(facts.title)} · {label}"
        header = [course, label]
        kicker = None if modern else course
    elif rollup:
        title = _safe(blocks[0].text)
        header = [course, "录播重点提炼汇总"]
        kicker = None
        blocks = blocks[1:]
    elif week is not None and kind in STUDY_TITLES:
        title = STUDY_TITLES[kind]
        header = [course, f"第 {week} 周", title]
        kicker = f"W{week:02d}     /     {course}"
    else:
        raise ValueError("缺少作业信息或教学周")
    doc.core_properties.title = (" · ".join(header) if not facts else f"{course} · {title}")[:255]
    doc.sections[0].header.paragraphs[0].add_run("     /     ".join(header))
    if kicker:
        doc.add_paragraph(kicker, "Study Kicker")
    doc.add_paragraph(title, "Study Title")
    legacy = document.version == 1 and not rollup
    if warnings is None:
        warnings = page_warnings(sources, with_labels=legacy)
    if facts and modern:
        _guide_metadata(doc, sources)
        for notice in warnings:
            doc.add_paragraph(_safe(notice.message), "Study Source")
    elif facts:
        doc.add_heading("生成说明", level=2)
        doc.add_paragraph(
            "本解析用于核对作业要求和安排进度。提交前请以 Canvas 原文为准。", "Study Source"
        )
        for notice in warnings:
            _callout(doc, "Study Note").add_run(_safe(notice.message))
        doc.add_heading("作业信息", level=2)
        _table(doc, Block("table", rows=facts.information()), after_heading=True, literal=True)
        doc.add_heading("评分标准原文", level=2)
        if facts.rubric:
            _table(doc, Block("table", rows=facts.criteria()), after_heading=True, literal=True)
        else:
            doc.add_paragraph("Canvas 未提供评分标准，请核对作业说明和附件。")
    elif legacy:
        important = {"possible_truncation", "low_coverage", "unverified_quote", "unread_pages"}
        notices = [w for w in warnings if w.code in important]
        if notices:
            doc.add_heading("生成说明", level=2)
            for notice in notices:
                _callout(doc, "Study Note").add_run(_safe(notice.message))
    else:
        for notice in warnings:
            if notice.code == "possible_truncation":
                doc.add_paragraph(_safe(notice.message), "Study Source")

    styles = {
        "paragraph": "Normal",
        "notice": "Study Source",
        "exam": "Study Exam",
        "note": "Study Note",
        "quote": "Study Quote",
        "formula": "Normal",
    }
    for index, block in enumerate(blocks):
        if block.kind == "aside":
            _aside(doc, block.text)
            continue
        if block.kind == "table":
            previous = blocks[index - 1] if index else None
            _table(
                doc,
                block,
                after_heading=bool(previous and previous.kind == "heading" and previous.level == 2),
                light=modern or document.version == 3,
            )
            if block.unverified:
                doc.add_paragraph().add_run("表中有原话未在字幕中核对到", "Study Alert")
            continue
        style = styles.get(block.kind, "Normal")
        if block.kind == "heading":
            style = f"Heading {block.level}"
        elif block.kind == "list":
            style = f"Study List {block.level}"
        if block.kind in ("exam", "note"):
            p = _callout(doc, style)
            p.add_run("考点   " if block.kind == "exam" else "注意   ").bold = True
        else:
            p = doc.add_paragraph(style=style)
        if (
            modern
            and block.kind == "list"
            and index + 1 < len(blocks)
            and blocks[index + 1].kind == "list"
            and blocks[index + 1].level > block.level
        ):
            p.paragraph_format.keep_with_next = True
        if block.marker:
            p.add_run(
                ("•" if block.marker in ("*", "-", "+") else block.marker) + "  ", "Study Label"
            )
        if facts and facts.scope_guide and modern and block.kind == "list":
            p.add_run(_safe(block.text))
        elif block.kind in ("formula", "code"):
            p.add_run(_safe(block.text), "Study Code")
        else:
            _runs(p, block.text)
        if block.unverified:
            p.add_run("  〔未在字幕中核对到〕", "Study Alert")

    if legacy:
        doc.add_heading("来源对照", level=2)
        for source in sources:
            p = doc.add_paragraph(style="Study Source")
            p.add_run(source.label + "     ", "Study Label")
            p.add_run(_safe(source.title))
    elif not facts:
        if sources:
            names = "、".join(_safe(source.title) for source in sources)
            doc.add_paragraph("整理自：" + names, "Study Source")
        for notice in warnings:
            if notice.code in {
                "unread_pages",
                "unverified_quote",
                "unsupported_assessment",
                "missing_quote",
                "unexpected_light_topics",
                "classroom_detail",
            }:
                doc.add_paragraph(_safe(notice.message), "Study Source")
    out = BytesIO()
    doc.save(out)
    return out.getvalue()
