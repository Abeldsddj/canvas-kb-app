"""Synthetic examples double as reproducible Word layout fixtures."""

import re
from datetime import date
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document

from canvas_kb.schemas import AssignmentGroup
from canvas_kb.study import rollup_text
from canvas_kb.study.audit import SLIDES_ONLY_NOTE, audit, preview_markdown
from canvas_kb.study.engine import finish
from canvas_kb.study.guide import GuideFacts
from canvas_kb.study.parse import GUIDE_V4, REVIEW_V4, parse, parse_blocks
from canvas_kb.study.prompt import Source
from canvas_kb.study.render import render_docx

SAMPLES = Path(__file__).parent / "fixtures" / "study_v4"
CODE = "STAT1001"
COURSE = CODE + " · 抽样与推断"
QUOTE = "The quiz is worth 15 percent of your final grade."
SLIDE = Source("S1", "抽样与推断.pdf", "Standard error and sampling distributions")
CAPTION = Source("R1", "课堂.txt", "[00:00:02] " + QUOTE, 2000)
END = "\n【全文完】"


def sample(kind):
    return (SAMPLES / f"{kind}.md").read_text(encoding="utf8")


def guide_sources():
    facts = GuideFacts(
        title="巴士候车调查",
        description="Design a survey of waiting times.",
        rubric=[{"description": "Reproducibility"}, {"description": "Justification"}],
        due_at="2026-09-08T09:00:00Z",
        time_zone="Asia/Tokyo",
        points=100,
        group=AssignmentGroup(name="调查", weight=30, count=2),
        omit_from_final_grade=False,
        submission_types=["online_upload"],
        allowed_extensions=["pdf", "xlsx"],
        html_url="https://example.invalid/assignments/1",
    )
    return [
        Source("S1", "Canvas 作业页", facts.text, facts=facts),
        Source("S2", "巴士调查案例.pdf"),
        Source("S3", "计算模板.xlsx"),
    ]


def rollup_sample():
    notes, cross = rollup_text.read_web(sample("rollup"), {1, 2, 4}, {1, 2, 4}, {3}, "demo")
    full = rollup_text.assemble(CODE, {**notes, 3: rollup_text.INCOMPLETE}, cross)
    return render_docx(parse_blocks(full), "rollup", [], CODE, None)


def light_word(data):
    doc = Document(BytesIO(data))
    assert not doc.tables and not doc.element.xpath("//w:pPr/w:shd")
    assert not re.search(r"\[(?:R1|S1|00:)|【全文完】", doc.element.xml)
    return doc


@pytest.mark.asyncio
async def test_compact_guide_word_and_frozen_metadata(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    raw = sample("guide")
    assert parse(raw).version == 4
    result = await finish(raw, "guide", guide_sources(), COURSE, None)
    assert not result.warnings
    doc = light_word(result.docx)
    lines = [p.text for p in doc.paragraphs]
    assert lines[0] == "STAT1001 — 巴士候车调查"
    assert all(
        t in lines[1] for t in ("Canvas 作业页", "巴士调查案例.pdf", date.today().isoformat())
    )
    assert doc.paragraphs[1].hyperlinks[0].address == "https://example.invalid/assignments/1"
    assert [p.text for p in doc.paragraphs if p.style.name == "Heading 2"] == list(GUIDE_V4)
    assert [p.text.split(" – ")[0] for p in doc.paragraphs if p.style.name == "Heading 3"] == [
        "Task 1",
        "Task 2",
        "Task 3",
        "Part A",
    ]
    for value in (
        "18:00（Asia/Tokyo）",
        "本地 2026-09-08 09:00",
        "满分 100",
        "分组共占 30%",
        "已挂载独立 Rubric",
        "n_h = n × N_h / N",
    ):
        assert value in result.preview and value in "\n".join(lines)
    assert "来源对照" not in lines and "评分标准原文" not in lines


def test_minimal_guide_optional_background_materials_and_integrity():
    page = guide_sources()[0]
    facts = page.facts.model_copy(update={"rubric": []})
    sources = [Source("S1", page.title, facts.text, facts=facts)]
    raw = (
        "## 基本信息\n- 个人\n## 任务要求\n### Task 1\n- 只交报告 [R1 00:00:10]\n## 配套材料\n- /private/invented.pdf"
        + END
    )
    checked = audit(parse(raw), "guide", sources)
    assert not checked.warnings
    preview = preview_markdown(checked.document)
    assert "无额外附件" in preview and "/private" not in preview and "[R1" not in preview
    assert "Canvas 未挂载独立 Rubric，评分标准见任务描述/附件" in preview
    assert parse("## 题目背景", "guide").blocks[0].section == "案例背景"
    essay = "invented example paragraph " * 28
    changed = parse(raw.replace("只交报告", essay))
    assert [w.code for w in audit(changed, "guide", sources).warnings] == ["possible_ghostwriting"]
    assert not audit(changed, "guide", sources + [Source("S2", "brief.pdf", essay)]).warnings
    assert "missing_sections" in {
        w.code for w in audit(parse("## 基本信息" + END), "guide", sources).warnings
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("recorded", [True, False])
async def test_v4_bilingual_review_export(recorded):
    raw = sample("review")
    sources = [SLIDE, CAPTION] if recorded else [SLIDE]
    if not recorded:
        raw = re.sub(r"- 【考核结构】.*", "暂无录音，仅据课件整理。", raw)
    parsed = parse(raw)
    assert parsed.version == 4
    assert [b.section for b in parsed.blocks if b.section] == list(REVIEW_V4)
    result = await finish(raw, "review", sources, COURSE, 4)
    assert not result.warnings
    assert result.preview.startswith(SLIDES_ONLY_NOTE) == (not recorded)
    doc = light_word(result.docx)
    assert any(p.style.name == "Study List 2" for p in doc.paragraphs)
    assert len([p for p in doc.paragraphs if p.style.name == "Heading 2"]) == 6
    lines = "\n".join(p.text for p in doc.paragraphs)
    for term in ("SE = √(p̂(1-p̂)/n)", "Critical Value — 临界值", "8.  解释置信水平", "【易错点】"):
        assert term in lines
    assert (QUOTE in lines) == recorded and lines.count(SLIDES_ONLY_NOTE) == int(not recorded)
    assert "[S1" not in result.preview and "[R1" not in result.preview


def test_only_recorded_section_five_verifies_quotes_including_numbers():
    raw = (
        """## 一、本周概览
“from another set of lecture slides”
## 二、核心知识点
1. 估计 “estimated value for group 42”
## 四、术语表
- “A long English term 15” — 释义
## 五、老师强调的重点与考点提示
- 【考核结构】测验占 15%。 “15 percent”
## 六、行政要点备忘
- 分组 “groups of 6”"""
        + END
    )

    def codes(text, sources=(SLIDE, CAPTION)):
        return [w.code for w in audit(parse(text), "review", sources).warnings]

    assert codes(raw) == []
    assert codes(raw.replace("15 percent", "50 percent")) == ["unverified_quote"]
    assert codes(raw.replace("15 percent", "50 percent"), [SLIDE]) == []
    assert codes(raw.replace("“15 percent”", "")) == ["missing_quote"]
    short = raw.split("## 六")[0] + END
    assert not codes(short)
    for heading in (REVIEW_V4[0], REVIEW_V4[1], REVIEW_V4[3], REVIEW_V4[4]):
        assert codes(short.replace(heading, "其他")) == ["missing_sections"]
    assert codes(short.replace("估计", "字" * 5000)) == ["over_length"]
    assert parse("## 术语表", "preview").version == 1
    assert parse("## 四、术语表", "review").version == 4
    assert parse("## 知识点详解\n### 核心知识点", "review").version == 3
    assert parse("## 这周的主线\n" + raw, "review").version == 4


def test_rollup_sample_word():
    doc = light_word(rollup_sample())
    headers = [p.text for p in doc.paragraphs if p.style.name == "Heading 2"]
    assert [h[:3] for h in headers[:-1]] == ["W01", "W02", "W03", "W04"]
    assert headers[-1] == rollup_text.CROSS[3:]
    assert "暂以课件为准" in doc.element.xml
