"""Build the versioned study handout template with uv run scripts/generate_base_docx.py."""

from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from docx import Document
from docx.enum.style import WD_STYLE_TYPE as Style
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

TARGET = Path(__file__).resolve().parents[1] / "src/canvas_kb/study/base.docx"
NAVY, TEAL, INK, MUTE = "15344D", "006D70", "263C4C", "516C7E"


def tag(name, **attrs):
    el = OxmlElement("w:" + name)
    for k, v in attrs.items():
        el.set(qn("w:" + k), str(v))
    return el


def font(style, size, color, bold=False, face="Calibri"):
    style.font.name = face
    fonts = style.element.rPr.rFonts
    fonts.attrib.clear()  # theme fonts otherwise override the explicit typefaces
    for attr in ("ascii", "hAnsi", "eastAsia"):
        fonts.set(qn("w:" + attr), "Microsoft YaHei" if attr == "eastAsia" else face)
    style.font.size = Pt(size)
    style.font.bold = bold
    style.font.color.rgb = RGBColor.from_string(color)


def border(style, edge, color, size, gap, fill=None):
    props = style.element.get_or_add_pPr()
    borders = tag("pBdr")
    borders.append(tag(edge, val="single", sz=size, space=gap, color=color))
    props.insert_element_before(borders, "w:spacing", "w:ind", "w:jc")
    if fill:
        props.insert_element_before(tag("shd", val="clear", fill=fill), "w:spacing", "w:ind")


def table_style(styles):
    style = styles.add_style("Study Grid", Style.TABLE)
    style.base_style = styles["Normal Table"]
    props = tag("tblPr")
    props.append(tag("tblStyleRowBandSize", val=1))
    borders = tag("tblBorders")
    for edge in ("bottom", "insideH"):
        borders.append(tag(edge, val="single", sz=5, color="D5E3E7"))
    props.append(borders)
    margins = tag("tblCellMar")
    for side in ("top", "left", "bottom", "right"):
        margins.append(tag(side, w=125, type="dxa"))
    props.append(margins)
    style.element.append(props)
    for kind, fill in (("band1Horz", "EEF5F7"), ("band2Horz", "FFFFFF"), ("firstRow", NAVY)):
        band = tag("tblStylePr", type=kind)
        cell = tag("tcPr")
        cell.append(tag("shd", val="clear", fill=fill))
        band.append(cell)
        style.element.append(band)


def template():
    doc = Document()
    doc.core_properties.author = "Canvas-KB"
    doc.core_properties.comments = ""
    section = doc.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.left_margin = section.right_margin = Mm(23)
    section.top_margin, section.bottom_margin = Mm(23), Mm(22)
    section.header_distance = section.footer_distance = Mm(11)
    styles = doc.styles
    normal = styles["Normal"]
    font(normal, 11.5, INK)
    p = normal.paragraph_format
    p.space_after = Pt(6)
    p.line_spacing = 1.35
    p.widow_control = True
    p.keep_together = False

    def paragraph(name, size, color, before=0, after=6, strong=False, keep=False):
        if name in styles:
            style = styles[name]
        else:
            style = styles.add_style(name, Style.PARAGRAPH)
            style.base_style = normal
        font(style, size, color, strong)
        fmt = style.paragraph_format
        fmt.space_before, fmt.space_after = Pt(before), Pt(after)
        fmt.keep_with_next = keep
        if keep:
            fmt.keep_together = True
        return style

    paragraph("Study Kicker", 10, TEAL, 0, 2, True, True)
    paragraph("Study Title", 26, NAVY, 0, 12, True, True)
    for i, (size, color) in enumerate(((19, NAVY), (15, TEAL), (12.5, "335979")), 1):
        style = paragraph(f"Heading {i}", size, color, 17 - i * 2, 7, True, True)
        style.paragraph_format.line_spacing = 1.18

    for name, ink, accent, fill in (
        ("Study Exam", "76341D", "D66739", "FFF1E7"),
        ("Study Note", "15535D", "139491", "E7F6F4"),
    ):
        style = paragraph(name, 11, ink, 10, 10)
        style.paragraph_format.left_indent = Mm(4)
        style.paragraph_format.right_indent = Mm(3)
        border(style, "left", accent, 22, 8, fill)
    aside = paragraph("Study Aside", 11.5, INK, 4, 8)
    aside.paragraph_format.left_indent = Mm(5)
    border(aside, "left", "B9D5D8", 6, 7)  # border width is in eighths of a point
    quote = paragraph("Study Quote", 11, MUTE, 4, 8)
    quote.paragraph_format.left_indent = Mm(7)
    quote.font.italic = True
    for level in (1, 2):
        style = paragraph(f"Study List {level}", 11.5, INK, 0, 4)
        style.paragraph_format.left_indent = Mm(7 * level)
        style.paragraph_format.first_line_indent = Mm(-6)
    paragraph("Study Source", 10, MUTE, 0, 4)
    for name, color, header in (("Study Header Cell", "FFFFFF", True), ("Study Cell", INK, False)):
        cell = paragraph(name, 10.5, color, 0, 0, header, header)
        cell.paragraph_format.line_spacing = 1.2
    table_style(styles)
    for name, size, color, bold, face in (
        ("Study Code", 10, NAVY, False, "Consolas"),
        ("Study Alert", 9, "A54621", False, "Calibri"),
        ("Study Label", 10, TEAL, True, "Calibri"),
        ("Study Aside Label", 11.5, MUTE, True, "Calibri"),
        ("Study Citation", 9.5, MUTE, False, "Calibri"),
    ):
        font(styles.add_style(name, Style.CHARACTER), size, color, bold, face)

    for name, edge in (("Study Running Head", "bottom"), ("Study Folio", "top")):
        style = paragraph(name, 9.5, MUTE, 0, 0)
        border(style, edge, "B9D5D8", 6, 5)
    section.header.paragraphs[0].style = "Study Running Head"
    footer = section.footer.paragraphs[0]
    footer.style = "Study Folio"
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.add_run("Canvas-KB     /     ")
    page = tag("fldSimple", instr="PAGE", dirty="true")
    page.append(footer.add_run("1")._r)
    footer._p.append(page)
    return doc


def build() -> bytes:
    raw = BytesIO()
    template().save(raw)
    result = BytesIO()
    # OPC metadata and the zip directory must not depend on the local clock.
    with ZipFile(raw) as src, ZipFile(result, "w") as dst:
        for name in sorted(src.namelist()):
            dst.writestr(ZipInfo(name), src.read(name), compress_type=ZIP_DEFLATED)
    return result.getvalue()


if __name__ == "__main__":
    TARGET.write_bytes(build())
