from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from docx import Document

from canvas_kb.study.audit import audit
from canvas_kb.study.parse import parse
from canvas_kb.study.prompt import Source
from canvas_kb.study.render import render_docx

PREVIEW = r"""# 第五周
## 核心概念
### 折现
**现值**、*未来值* 和 CODE。$\alpha_i + x^{2} \leq \pi$ [S1 p.12]
【注意】必须统一单位。
## 术语对照表
| 英文 | 中文 | 一句话解释 |
| --- | --- | --- |
| Value | 价值 | 示例 |
| Time | 时间 | 第二行 |
## 新章节
未知语法 ~~~ {正文}。🧭
【全文完】""".replace("CODE", "\x60PV\x60")
REVIEW = r"""## 本周结论
> [!exam]
> “Unverified statement” [R1 00:08:00]
> [!note] 再确认
## 易混淆对比表
| 类型 | 公式 |
| --- | --- |
| 比例 | $\frac{a+b}{c}$ [S1 p.12] |
| 根式 | $\sqrt{x^2+1}$ |
## 自测题
$$
\begin{matrix}
a_1 & a_2 \\
- b & c
\end{matrix}
$$
【全文完】"""
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


@pytest.mark.parametrize(("kind", "sample"), [("preview", PREVIEW), ("review", REVIEW)])
def test_handouts(tmp_path, kind, sample):
    sources = [Source("S1", "synthetic.pdf", empty_pages=(3, 9))]
    if kind == "review":
        sources.append(Source("R1", "synthetic.vtt", "different quote", 600))
    result = audit(parse(sample), kind, sources)
    data = render_docx(result.document, kind, sources, "DEMO", 5)
    path = tmp_path / f"{kind}.docx"
    path.write_bytes(data)
    doc = Document(path)
    body = "\n".join(p.text for p in doc.paragraphs)
    assert doc.paragraphs[2].text == "生成说明"
    assert "3、9 页无文字" in doc.paragraphs[3].text
    assert "来源对照\nS1" in body and "synthetic.pdf" in body
    assert len(doc.tables) == 1 and len(doc.tables[0].rows) == 3
    assert doc.tables[0].style.name == "Study Grid"
    for i, row in enumerate(doc.tables[0].rows):
        assert row._tr.find(f"{W}trPr/{W}cantSplit") is not None
        for cell in row.cells:
            assert bool(cell.paragraphs[0].paragraph_format.keep_with_next) == (i == 0)
    assert doc.tables[0].cell(0, 0).paragraphs[0].style.name == "Study Header Cell"
    if kind == "preview":
        assert "未知语法 ~~~ {正文}。🧭" in body
        assert "现值、未来值 和 PV。αᵢ + x² ≤ π [S1 p.12]" in body
        runs = {r.text: r for p in doc.paragraphs for r in p.runs}
        assert runs["现值"].bold and runs["未来值"].italic
        assert runs["PV"].style.name == "Study Code"
        assert doc.tables[0].columns[2].width > doc.tables[0].columns[0].width
    else:
        assert body.endswith("R1     synthetic.vtt")
        assert "未在字幕中核对到" in body and "Unverified statement" in body
        assert any(p.style.name == "Study Exam" for p in doc.paragraphs)
        assert REVIEW[REVIEW.index("$$") : REVIEW.rindex("$$") + 2] in body
        for i, formula in enumerate((r"$\frac{a+b}{c}$", r"$\sqrt{x^2+1}$"), 1):
            p = doc.tables[0].cell(i, 1).paragraphs[0]
            assert p.runs[0].text == formula and p.runs[0].style.name == "Study Code"
    with ZipFile(BytesIO(data)) as z:
        assert z.testzip() is None
        styles = ET.fromstring(z.read("word/styles.xml"))
        by_id = {s.get(W + "styleId"): s for s in styles.findall(W + "style")}
        for key in ("Normal", "Heading1", "Heading2", "Heading3", "StudyExam", "StudyNote"):
            style = by_id[key]
            fonts = style.find(f"{W}rPr/{W}rFonts")
            assert fonts.get(W + "eastAsia") == "Microsoft YaHei"
            assert fonts.get(W + "ascii") == fonts.get(W + "hAnsi") == "Calibri"
            if key.startswith("Heading"):
                assert style.find(f"{W}pPr/{W}keepNext") is not None
            if key.startswith("Study"):
                assert style.find(f"{W}pPr/{W}shd") is not None
                assert style.find(f"{W}pPr/{W}pBdr/{W}left") is not None
        bands = by_id["StudyGrid"].findall(W + "tblStylePr")
        assert {b.get(W + "type") for b in bands} == {"band1Horz", "band2Horz", "firstRow"}
        assert len({b.find(f"{W}tcPr/{W}shd").get(W + "fill") for b in bands}) == 3
        assert by_id["StudyHeaderCell"].find(f"{W}rPr/{W}color").get(W + "val") == "FFFFFF"
        assert "第 5 周" in z.read("word/header1.xml").decode()
        assert b"PAGE" in z.read("word/footer1.xml")
        xml = ET.fromstring(z.read("word/document.xml"))
        assert xml.find(f".//{W}tblHeader") is not None
        assert xml.find(f".//{W}tblPr/{W}tblCellMar/{W}left").get(W + "w") == "125"
        assert xml.find(f".//{W}pPr/{W}shd") is not None
        assert xml.find(f".//{W}pPr/{W}pBdr/{W}left") is not None
        assert xml.find(f".//{W}tcPr/{W}shd").get(W + "fill") == "15344D"


@pytest.mark.parametrize(
    ("course", "expected"),
    [
        ("CS-101 · cs 101 Algorithms", "cs 101 Algorithms"),
        ("CS 101 · Intro to CS-101", "Intro to CS-101"),
        ("ABC · Economics", "ABC · Economics"),
        ("AB · AB " + "课" * 80, "AB " + "课" * 56 + "…"),
    ],
)
def test_course_label_in_header_and_kicker(course, expected):
    doc = Document(BytesIO(render_docx(parse(PREVIEW), "preview", [], course, 5)))
    assert doc.sections[0].header.paragraphs[0].text.split("     /     ")[0] == expected
    assert doc.paragraphs[0].text == f"W05     /     {expected}"


def test_bare_matrix_environment_and_unsupported_characters():
    matrix = r"""\begin{pmatrix}
- **a** & b \\
| x | y |
\end{pmatrix}"""
    document = parse("## 核心概念\n带控制字符\x00的文字\n" + matrix)
    data = render_docx(document, "preview", [], "demo", 2)
    doc = Document(BytesIO(data))
    assert any(p.text == matrix and p.runs[0].style.name == "Study Code" for p in doc.paragraphs)
    assert any(r"带控制字符\x00的文字" in p.text for p in doc.paragraphs)


def test_common_math_commands():
    doc = parse(r"""## 核心概念
$\Theta \Omega \Phi \Psi \log \ln \max \min \ge \le$""")
    data = render_docx(doc, "preview", [], "A", 1)
    assert "Θ Ω Φ Ψ log ln max min ≥ ≤" in [p.text for p in Document(BytesIO(data)).paragraphs]
