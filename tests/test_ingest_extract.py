import hashlib
from io import BytesIO

from docx import Document
from pptx import Presentation
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.package import Part
from pptx.opc.packuri import PackURI
from pptx.util import Inches
from synthetic_pdf import make_pdf

from canvas_kb.ingest import extract


def test_pdf_threshold_and_anchors():
    parsed = extract.extract(make_pdf([b"x" * 19, b"y" * 20]), ".pdf")
    assert (parsed.status, parsed.empty_pages, parsed.page_count) == ("partial", [1], 2)
    assert "[p.2]\n" + "y" * 20 in parsed.text
    scan = extract.extract(make_pdf([b"x" * 19] * 4 + [b"y" * 20]), ".pdf")
    assert scan.status == "no_text" and scan.empty_pages == [1, 2, 3, 4]
    assert extract.clean_document_pages(["Header\nA\nFooter\n1", "Header\nB\nFooter\n2"]) == [
        "Header\nA\nFooter",
        "B",
    ]


def test_smartart_text():
    doc = Presentation()
    slide = doc.slides.add_slide(doc.slide_layouts[6])
    blob = b'<diagram xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:t>Diagram text</a:t></diagram>'
    part = Part(
        PackURI("/ppt/diagrams/data1.xml"),
        "application/vnd.openxmlformats-officedocument.drawingml.diagramData+xml",
        slide.part.package,
        blob,
    )
    slide.part.relate_to(part, RT.DIAGRAM_DATA)
    data = BytesIO()
    doc.save(data)
    assert "Diagram text" in extract.extract(data.getvalue(), ".pptx").text


def test_pptx_order_notes_table():
    doc = Presentation()
    slide = doc.slides.add_slide(doc.slide_layouts[6])
    for x, y, value in [(0, 3, "Bottom"), (2, 1, "Right"), (0, 1, "Left")]:
        slide.shapes.add_textbox(Inches(x), Inches(y), Inches(1), Inches(1)).text = value
    slide.shapes.add_table(1, 1, 0, Inches(2), Inches(1), Inches(1)).table.cell(0, 0).text = "Row"
    slide.notes_slide.notes_text_frame.text = "Notes"
    data = BytesIO()
    doc.save(data)
    assert (
        extract.extract(data.getvalue(), ".pptx").text == "[p.1]\nLeft\nRight\nRow\nBottom\nNotes"
    )


def test_pptx_soft_breaks_repeated_margins_and_blank_page():
    doc = Presentation()
    for n in range(1, 5):
        slide = doc.slides.add_slide(doc.slide_layouts[6])
        if n != 2:
            slide.shapes.add_textbox(
                0, 0, Inches(3), Inches(2)
            ).text = f"Title {n}\vLine {n}\n© Example University"
            slide.notes_slide.notes_text_frame.text = f"Note\v{n}"
    data = BytesIO()
    doc.save(data)
    result = extract.extract(data.getvalue(), ".pptx")
    assert (result.status, result.page_count, result.empty_pages) == ("partial", 4, [2])
    assert result.text == (
        "[p.1]\nTitle 1\nLine 1\n© Example University\nNote\n1\n[p.2]\n\n"
        "[p.3]\nTitle 3\nLine 3\nNote\n3\n[p.4]\nTitle 4\nLine 4\nNote\n4"
    )


def test_docx_html_and_cache(tmp_path, monkeypatch):
    doc = Document()
    doc.add_paragraph("First")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "Second"
    data = BytesIO()
    doc.save(data)
    assert "First\nSecond" in extract.extract(data.getvalue(), ".docx").text
    assert extract.extract(b"demo", ".zip").status == "unsupported"
    path = tmp_path / "demo.html"
    path.write_bytes(b"<script>secret</script><p>Demo &amp; ok</p>")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    result = extract.extract_cached(path, sha)
    assert result.text == "[p.1]\nDemo & ok"
    assert extract.cache_path(sha, ".html").name == f"{sha}-html-v1.txt"
    path.unlink()
    assert extract.extract_cached(path, sha) == result


def test_identical_bytes_different_transcript_parsers(tmp_path):
    data = b"WEBVTT\n\n00:00.000 --> 00:03.000\nSo\n\n00:03.000 --> 00:04.000\nSome &lt;y&gt; words"
    sha = hashlib.sha256(data).hexdigest()
    for ext in (".txt", ".vtt"):
        extract.extract_cached(tmp_path / ("a" + ext), sha, transcript=True, data=data)
    assert "WEBVTT" in extract.cache_path(sha, ".txt").read_text()
    assert extract.cache_path(sha, ".vtt").read_text() == "[00:00:00] So Some <y> words\n"
