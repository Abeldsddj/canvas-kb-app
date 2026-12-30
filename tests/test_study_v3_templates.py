"""Approved samples, strict source separation, and compatibility with old headings."""

import re
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest
from docx import Document

from canvas_kb.study.audit import SLIDES_ONLY_NOTE, audit, preview_markdown
from canvas_kb.study.engine import ApiEngine, finish
from canvas_kb.study.parse import LECTURE_V3, REVIEW_V3, NotAStudyDocError, parse, without_emphasis
from canvas_kb.study.prompt import Source

SAMPLES = Path(__file__).parent / "fixtures" / "study_v3"
END = "\n【全文完】"
SLIDES = Source("S1", "抽样.pdf", "[p.1] Sampling and confidence intervals")
QUOTE = "it is due Friday of week three at 11:59 pm and it is worth 15 percent"
RECORDING = Source(
    "R1",
    "课堂.vtt",
    """[00:00:02] For Assignment 2, tell me who is missing from your data, not just how many people you asked.
[00:03:00] It is due Friday of week three at 11:59 pm
[00:03:05] and it is worth 15 percent.
[00:04:10] For the midterm, I will give you the formula, but you have to tell me what it means.
[00:05:00] Project groups will be posted next week.""",
    3600,
)
SOURCES = [SLIDES, RECORDING]
REVIEW = "## 这周的主线\n先看样本。\n## 知识点详解\n偏差。"
NONE = "- 本节录音未提及作业或考试安排"
PREVIOUS_V3 = ("这节课重点讲了啥", "老师强调要记的", "需要注意的坑", "作业与考试提醒")
OLD_LECTURE = (
    "这节课老师怎么讲的",
    "老师反复强调、必须记住的",
    "容易踩坑和需要注意的地方",
    "作业 / Project / 考试提醒",
)


def sample(kind):
    return (SAMPLES / f"{kind}.md").read_text(encoding="utf8").rstrip() + END


def lecture(reminders=NONE, detail="- 核对数据。", sections=LECTURE_V3):
    items = [reminders, "- 先看抽样规则。", "- 本节录音未特别强调易错点", detail]
    if sections in (PREVIOUS_V3, OLD_LECTURE):
        items[0], items[3] = items[3], items[0]
    return (
        "\n".join(f"## {title}\n{item}" for title, item in zip(sections, items, strict=True)) + END
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "title", "sections", "names"),
    [
        ("review", "课后复习", REVIEW_V3, "抽样.pdf、课堂.vtt"),
        ("lecture", "老师上课讲什么", LECTURE_V3, "课堂.vtt"),
    ],
)
async def test_approved_v3_samples_export_in_full(kind, title, sections, names):
    raw = sample(kind)
    result = await finish(raw, kind, SOURCES, "STAT1001 · 数据与决策入门", 1)
    assert result.warnings == [] and result.markdown == raw
    assert parse(raw).version == 3
    assert [s for s in raw.splitlines() if s] == [
        *[s.rstrip() for s in result.preview.splitlines() if s],
        "【全文完】",
    ]
    with ZipFile(BytesIO(result.docx)) as archive:
        assert archive.testzip() is None
        xml = archive.read("word/document.xml")
        assert all(
            tag not in xml for tag in (b"StudyExam", b"StudyNote", b"StudyAside", b"w:highlight")
        )
    doc = Document(BytesIO(result.docx))
    assert doc.core_properties.title.endswith(title)
    assert doc.sections[0].header.paragraphs[0].text.endswith(title)
    assert doc.paragraphs[1].text == title
    assert doc.paragraphs[-1].text == "整理自：" + names
    assert [p.text for p in doc.paragraphs if p.style.name == "Heading 2"] == list(sections)
    # Check every heading, paragraph, numbered step and table cell, in order.
    expected = []
    for block in parse(raw).blocks:
        if block.rows:
            assert len(doc.tables) == 1
            assert tuple(tuple(c.text for c in r.cells) for r in doc.tables[0].rows) == block.rows
        else:
            prefix = ("•" if block.marker == "-" else block.marker) + "  " if block.marker else ""
            expected.append(prefix + without_emphasis(block.text))
    assert [p.text for p in doc.paragraphs[2:-1]] == expected
    assert not doc.element.xpath("//w:pPr/w:shd")
    if kind == "review":
        assert len(doc.tables[0].rows) == 4 and b"E4EDF2" in xml
    else:
        assert not doc.tables and "11:59" in result.preview and "抽样.pdf" not in doc.element.xml


def test_review_sample_marks_exam_terms_but_not_everyday_examples():
    raw = sample("review")
    lines = raw.splitlines()
    headings = [line for line in lines if line.startswith("### ")]
    assert len(headings) == 6 and all("（" in line and "）" in line for line in headings)
    for term in (
        "选择偏差（selection bias）",
        "无回应偏差（nonresponse bias）",
        "测量偏差（measurement bias）",
        "1. 算样本比例（sample proportion）",
        "2. 估计标准误（standard error）",
        "3. 算误差范围（margin of error）",
        "4. 构造置信区间（confidence interval）",
    ):
        assert term in raw
    assert "标准差（standard deviation）和标准误（standard error）" in raw
    for example in ("食堂", "打靶", "美国大选"):
        stories = [line for line in lines if example in line]
        assert stories and not re.search(r"[a-zA-Z]", "".join(stories))


def test_review_sample_uses_standalone_english_formulas():
    lines = sample("review").splitlines()
    assert not any(re.match(r"^[一-鿿]+\s*[≈=]", line) for line in lines)
    assert "SE = √(p(1-p)/n)" in lines
    assert "Margin of Error (ME) = z × SE" in lines
    assert "Confidence Interval (CI) = Sample Proportion ± ME" in lines


def test_lecture_sample_is_a_short_flat_checklist():
    blocks = parse(sample("lecture")).blocks
    transcript = " ".join(line.partition("] ")[2] for line in RECORDING.text.splitlines())
    visible = sum(len("".join(without_emphasis(b.text).split())) for b in blocks)
    assert 600 <= visible <= 750
    counts = []
    for block in blocks:
        if block.kind == "heading":
            assert block.level == 2 and block.section == LECTURE_V3[len(counts)]
            counts.append(0)
        else:
            assert block.kind == "list" and block.marker == "-" and block.level == 1
            counts[-1] += 1
            if len(counts) == 1:
                quote = block.text.partition("“")[2].removesuffix("”")
                assert block.text.endswith("”") and 5 <= len(quote.split()) <= 20
                assert quote in transcript
    reminders, emphasis, pitfalls, main = counts
    assert 2 <= main <= 3 and 1 <= emphasis <= 5 and 1 <= pitfalls <= 3 and reminders


@pytest.mark.asyncio
@pytest.mark.parametrize("sections", [LECTURE_V3, PREVIOUS_V3])
async def test_reminders_are_checked_in_place_and_word_preserves_order(sections):
    heading = "### 考试 “invented deadline at 11:50 pm”"
    raw = lecture(f"{heading}\n- 截止 “{QUOTE}”。", sections=sections)
    result = await finish(raw, "lecture", SOURCES, "STAT1001", 1)
    assert not result.warnings
    doc = Document(BytesIO(result.docx))
    assert [p.text for p in doc.paragraphs if p.style.name == "Heading 2"] == list(sections)
    missing = raw.replace(f"“{QUOTE}”", "明天")
    warnings = audit(parse(missing), "lecture", SOURCES).warnings
    assert [w.code for w in warnings] == ["missing_quote"]
    assert "作业与考试提醒第 1 条" in warnings[0].message
    wrong = raw.replace("15 percent", "16 percent")
    assert [w.code for w in audit(parse(wrong), "lecture", SOURCES).warnings] == [
        "unverified_quote"
    ]


def test_old_lecture_headings_are_preserved_and_still_require_all_four_sections():
    raw = lecture("本节录音未提及相关安排。", sections=OLD_LECTURE)
    checked = audit(parse(raw, "lecture"), "lecture", SOURCES)
    assert checked.document.version == 3 and not checked.warnings
    headings = [b for b in checked.document.blocks if b.kind == "heading"]
    assert tuple(b.text for b in headings) == OLD_LECTURE
    assert tuple(b.section for b in headings) == PREVIOUS_V3
    for title in OLD_LECTURE:
        partial = parse(raw.replace("## " + title, "## 其他"))
        assert [w.code for w in audit(partial, "lecture", SOURCES).warnings] == ["missing_sections"]
    missing = parse(lecture("- 作业明天截止。", sections=OLD_LECTURE))
    assert [w.code for w in audit(missing, "lecture", SOURCES).warnings] == ["missing_quote"]


@pytest.mark.parametrize("kind", ["review", "lecture"])
@pytest.mark.parametrize("label", ["> [!exam]", "[!note]", "- [!exam]"])
def test_v3_cleaning_is_silent_and_does_not_invent_a_reminder(kind, label):
    prose = f"{label} 电阻 (R1) 到 11:59 [S1 p.12][R1 00:03:05][00:02:30][S1][R1]"
    raw = {"review": REVIEW + "\n" + prose + END, "lecture": lecture(detail=prose)}[kind]
    result = audit(parse(raw), kind, SOURCES)
    assert not result.warnings
    block = next(b for b in result.document.blocks if "电阻" in b.text)
    assert block.kind == "paragraph" and not block.marker
    assert block.text == "电阻 (R1) 到 11:59"
    assert "老师课堂提醒" not in preview_markdown(result.document)


@pytest.mark.parametrize("section", ["老师带过，可以先放一放", "可以先放一放", "老师带过"])
def test_review_uses_v3_even_with_an_abbreviated_last_section(section):
    raw = REVIEW + f"\n“a sentence from the slides”\n## {section}\n- 小节。" + END
    doc = parse(raw)
    assert doc.version == 3 and not audit(doc, "review", SOURCES).warnings
    reviewed = audit(doc, "review", [SLIDES])
    assert [w.code for w in reviewed.warnings] == ["unexpected_light_topics"]
    assert preview_markdown(reviewed.document).startswith(SLIDES_ONLY_NOTE + "\n\n")
    assert (
        preview_markdown(audit(reviewed.document, "review", [SLIDES]).document).count(
            SLIDES_ONLY_NOTE
        )
        == 1
    )


def test_review_flags_explicit_teacher_examples_only_in_detailed_sections():
    raw = REVIEW.replace("先看样本。", "老师讲得最久的是第一节。")
    assert not audit(parse(raw + END), "review", SOURCES).warnings
    checked = audit(parse(raw + "\n### 1. 偏差\n老师用打靶来举例。" + END), "review", SOURCES)
    assert [w.code for w in checked.warnings] == ["classroom_detail"]
    assert "老师用打靶" in preview_markdown(checked.document)


@pytest.mark.parametrize("kind,sections", [("review", REVIEW_V3[:2]), ("lecture", LECTURE_V3)])
def test_all_required_sections_and_no_extras(kind, sections):
    for section in sections:
        raw = {"review": REVIEW + END, "lecture": lecture()}[kind]
        result = audit(parse(raw.replace("## " + section, "## 其他")), kind, SOURCES)
        assert [w.code for w in result.warnings] == ["missing_sections"]
        assert result.warnings[0].message == "未识别章节：" + section


@pytest.mark.parametrize("kind,limit", [("review", 4800), ("lecture", 1100)])
def test_v3_length_threshold_excludes_program_note_and_markdown(kind, limit):
    heading = {"review": REVIEW_V3[0], "lecture": LECTURE_V3[0]}[kind]
    term = "标准误（standard error） SE = √(p(1-p)/n)"
    padding = limit - len(heading) - len(term.replace(" ", ""))
    for extra in (0, 1):
        raw = f"## {heading}\n**{term}**\n" + "字 " * (padding + extra) + END
        result = audit(parse(raw), kind, [SLIDES])
        assert ("over_length" in {w.code for w in result.warnings}) == bool(extra)


@pytest.mark.parametrize(
    "wrong", [QUOTE.replace("15", "50"), QUOTE.replace("11:59", "11:50"), "50 percent"]
)
def test_numeric_quotes_match_word_for_word_against_one_original_recording(wrong):
    assert not audit(parse(lecture(f"- 截止 “{QUOTE}”。")), "lecture", SOURCES).warnings
    raw = lecture(f"- 截止 “{wrong}”。")
    result = audit(parse(raw), "lecture", [Source("S1", "slide.pdf", wrong), RECORDING])
    assert [w.code for w in result.warnings] == ["unverified_quote"]
    assert wrong in result.warnings[0].message


def test_lecture_understands_wrapped_quotes_and_a_single_explicit_absence():
    folded = lecture(f"- 作业截止。\n  老师说 “{QUOTE}”。")
    assert not audit(parse(folded), "lecture", SOURCES).warnings
    absence = lecture("这节课老师没有提及作业、Project 或考试安排。")
    neutral = [Source("R1", "lecture.txt", "The sample must represent the population.")]
    assert not audit(parse(absence), "lecture", neutral).warnings


def test_lecture_audits_whole_body_skips_headings_and_checks_each_reminder():
    neutral = [Source("R1", "lecture.txt", "The sample must represent the population.")]
    raw = lecture(detail="### 考试 “a completely invented heading”\n- 先看样本。")
    assert not audit(parse(raw), "lecture", neutral).warnings
    claims = lecture(detail="期中考试要解释 “a completely invented statement”。")
    assert {w.code for w in audit(parse(claims), "lecture", neutral).warnings} == {
        "unverified_quote",
        "unsupported_assessment",
    }
    lines = f"- 作业 “{QUOTE}”。\n- 考试需带证件。\n- Project 分组 “project groups will be posted next week”。"
    result = audit(parse(lecture(lines)), "lecture", SOURCES)
    assert [w.code for w in result.warnings] == ["missing_quote"]
    assert "第 2 条" in result.warnings[0].message
    assert "missing_quote" in {
        w.code for w in audit(parse(lecture(NONE + "\n- 另有考试。")), "lecture", SOURCES).warnings
    }


@pytest.mark.parametrize(
    ("kind", "heading"),
    [
        ("preview", "本周结论"),
        ("lecture", "可以先放一放"),
        ("review", "核心概念"),
        ("lecture", "这周的主线"),
        ("review", "这节课老师怎么讲的"),
    ],
)
def test_wrong_kind_headings_do_not_identify_a_document(kind, heading):
    with pytest.raises(NotAStudyDocError):
        parse("## " + heading, kind)


@pytest.mark.asyncio
async def test_long_review_and_lecture_reuse_map_and_verify_original_quotes():
    def response(text):
        choice = SimpleNamespace(message=SimpleNamespace(content=text), finish_reason="stop")
        return SimpleNamespace(choices=[choice])

    create = AsyncMock(
        side_effect=[
            response("课件概念及例题"),
            response("上半节，重。"),
            response("下半节，带过。"),
            response(sample("review")),
            response(sample("lecture")),
        ]
    )
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    engine = ApiEngine(client, "demo", context_length=1200)
    sources = [
        Source("S1", "slides.pdf", "课件" * 310),
        Source("R1", "lecture.vtt", RECORDING.text + "\n[00:26:00] Closing words.", 1600),
    ]
    for kind in ("review", "lecture"):
        result = await engine.generate(kind, sources, "STAT1001", 1)
        assert result.warnings == []
    prompts = [call.kwargs["messages"][0]["content"] for call in create.await_args_list]
    assert len(prompts) == 5
    assert "课件控制在原文一半以内" in prompts[0]
    for prompt in prompts[-2:]:
        assert "上半节，重。" in prompt and "下半节，带过。" in prompt
        assert "课件概念及例题" in prompt and "tell me who is missing" not in prompt
    assert "这周有课堂录音" in prompts[-2] and "## 这节课重点讲了啥" in prompts[-1]
