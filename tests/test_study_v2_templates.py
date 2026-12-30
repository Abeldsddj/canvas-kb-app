"""Synthetic preview and review examples without the end marker."""

import re
from contextlib import closing
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Mm, Pt

from canvas_kb import db
from canvas_kb.study.audit import audit, preview_markdown
from canvas_kb.study.engine import ApiEngine, finish
from canvas_kb.study.parse import PREVIEW_V2, REVIEW_V2, NotAStudyDocError, parse
from canvas_kb.study.prompt import Source
from canvas_kb.study.render import render_docx

SAMPLE_A = """## 这周在讲什么
假如学校想知道同学们每周自习多少小时，不可能把两万人挨个问一遍，只能问其中几百个，再推到全校。这周讲的就是这件事怎么做才信得过。前半讲怎么选人：选偏了，问再多也没用。后半讲误差：就算选得公平，每次问到的结果也会有点出入，要学会说清这个出入有多大。

## 先认识这几个概念
### 总体和样本（population / sample）
总体是你真正想了解的所有人，样本是你实际问到的那些人。上面的例子里，全校两万人是总体，问到的几百人是样本。看到任何调查，先问自己两件事：它想说的是谁？它实际问的又是谁？这周的麻烦，大多出在这两群人对不上。

### 抽样偏差（sampling bias）
如果只在图书馆门口发问卷，问到的多半是本来就爱自习的人，算出来的时间会偏高。这种朝一个方向跑偏的错，就叫抽样偏差。最容易误会的是以为人多就能抵消。其实在同一个门口再问一千人，只会让你更相信一个错的数字。

### 随机抽样（random sampling）
随机抽样是对付偏差的办法：由抽签一样的规则决定问谁，不由调查的人挑，也不靠谁愿意来。要留意，“随机”和日常说的“随便”不是一回事。在路上随便拦几个人，拦到的只是那个时间恰好路过的人。

### 误差范围（margin of error）
新闻里常说“支持率 48%，误差正负 3 个百分点”，后面那半句就是误差范围。就算抽样很公平，换一批人来问，结果也会有小小的出入，它说的就是这个出入大概有多大。样本越大，它越小。要小心的是，它只管抽样的运气，管不了前面说的偏差。

## 上课时留意听
- 样本从 400 人加到 1600 人，误差为什么只减了一半，而不是降到四分之一？
- 一份调查的误差范围很小，有没有可能还是错得很离谱？会错在哪一步？
- 95% 置信区间（confidence interval）里的 95%，说的到底是什么事情的 95%？"""

SAMPLE_B = """## 老师重点讲的内容
下面按老师花的力气从重到轻排，时间不够就从上往下读。

### 1. 样本选偏了，加再多人也救不回来
我们想了解的是一大群人，也就是总体（population），但实际只能问到其中一部分，也就是样本（sample）。如果选人的方式让某一类人更容易被问到，结果就会朝一个方向跑偏，这叫抽样偏差（sampling bias）。

它和普通的误差不同。普通误差有高有低，人多了会互相抵消。偏差每次都往同一边错，人再多也抵消不了，只会让你更放心地相信一个错的数字。

常见的来源有两种。一种是只问了方便找到的人，叫便利抽样（convenience sampling）。另一种是问卷发得很公平，但只有某些人愿意回，叫无回应偏差（nonresponse bias）。看一份调查时，先别看人数，先看这些人是怎么来的、谁没被算进去。

> **老师课堂提醒** 这是整节课讲得最久的一段。老师用的例子是在图书馆门口调查自习时间：问 50 人偏高，问 5000 人还是偏高，因为不去图书馆的人始终没被问到。后来讲误差时又绕回来说了一遍。Assignment 2 要写清数据里漏掉了谁，老师的原话是 “tell me who is missing from your data”。只写一句“样本量太小”不够。

### 2. 误差范围只管运气，不管偏差
就算选人完全公平，换一批人来问，结果也会有点不一样。误差范围（margin of error）说的就是这种靠运气产生的出入大概有多大。比如“支持率 48%，正负 3 个百分点”，是说光是抽样的运气，就可能让这个数字偏出 3 个百分点左右。

关键在于它只算了运气这一项。问的人不对、问题问得有诱导性、很多人不肯回答，这些都不在那个“正负 3”里面。所以误差范围很小，只说明结果稳定，不说明结果正确。

> **老师课堂提醒** 老师在这里停下来问全班：一份调查误差只有正负 1，能不能直接相信？不少人点头，老师说考试里每年都有很多人错在这里，原话是 “a small margin of error does not mean the survey is right”。答题时先说样本怎么来的，再谈误差有多大，顺序不要反。

### 3. 想让误差减半，人数要变成四倍
样本越大，误差范围越小，但不是人数翻倍、误差就减半。它跟人数的平方根走，估算比例时可以粗略地记成：误差 ≈ 1 ÷ √人数。

400 人大约是正负 5 个百分点，1600 人大约是正负 2.5 个百分点。人数变成四倍，误差才减一半。所以很多民调只问一千人左右：再往上加，花的钱很多，换来的精确很少。

> **老师课堂提醒** 老师没有推导公式，而是把 100、400、1600 三个数当场算了一遍，让大家看误差怎么从 10 降到 5 再降到 2.5。老师说考试会给公式，不用背，但要能用一句话解释为什么不值得无限加人，原话是 “I care about the explanation, not the algebra”。

### 4. 95% 说的是方法有多可靠
把结果加减误差范围，得到的那一段就是置信区间（confidence interval）。95% 的意思是：用同样的方法反复抽样，每次都算一个区间，大约 95% 的区间会包住真实的数字。它说的是这套方法的命中率。常见的错误说法是“真实数字有 95% 的概率在这一个区间里”。

> **老师课堂提醒** 老师拿套圈打比方：柱子不动，动的是每次扔出去的圈，95% 是你套中的比例。讲完让大家两两互相解释了一遍，提醒写报告时照这个意思说。

## 可以先放一放
- 有限总体修正（finite population correction）：课件上公式很长，看着最难，老师只说了一句这门课用不到，就翻过去了。
- 分层抽样（stratified sampling）的权重计算：老师只讲了为什么要分组，计算部分让大家有兴趣自己看。
- 抽样方法的发展历史：课件有两页，课上没有提到。

## 没听课 / 考前急救总结
这节课其实只在讲一件事：问了一小部分人，凭什么敢说全体的情况。老师最在意的是样本怎么来的。选人的方式偏了，问再多人也没用，Assignment 2 就要你说清楚数据里漏掉了谁。第二件要记住的是，误差范围只算了运气造成的出入，不包括偏差，所以误差小不等于调查可信，考试里每年都有人错在这里。答题先讲样本来源，再讲误差大小。计算上只要知道人数变成四倍、误差才减一半，公式会给，重点是能解释。95% 置信区间说的是方法的命中率，不是这一次猜中的概率。如果只剩五分钟，就把第一点看懂：先问谁没被算进来，再看人数。"""

SLIDES = Source("S1", "抽样与误差.pdf", "[p.12] Sampling bias")
RECORDING = Source(
    "R1",
    "第 4 周.vtt",
    """[00:00:01] For Assignment 2, tell me who is missing from your data.
[00:03:10] If we ask students at the library entrance, we miss everyone who never visits the library. Asking more people at the same entrance will not fix that problem.
[00:12:33] On the exam, a small margin of error does not mean the survey is right.
[00:24:20] I care about the explanation,
[00:24:22] not the algebra.""",
    duration_s=3600,
)
SOURCES = [SLIDES, RECORDING]
END = "\n【全文完】"


def _review(aside="> 老师课堂提醒：先看样本。", summary="要先看样本。"):
    return f"## 老师重点讲的内容\n{aside}\n## 没听课 / 考前急救总结\n{summary}{END}"


def _docx(result, sources=SOURCES, kind="review"):
    return Document(
        BytesIO(
            render_docx(
                result.document,
                kind,
                sources,
                "DEMO1001 数据与决策入门",
                4,
                warnings=result.warnings,
            )
        )
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "sample", "sources", "aside_count"),
    [("preview", SAMPLE_A, [SLIDES], 0), ("review", SAMPLE_B, SOURCES, 4)],
)
async def test_approved_samples_through_shared_pipeline(kind, sample, sources, aside_count):
    result = await finish(sample + END, kind, sources, "DEMO1001 数据与决策入门", 4)
    assert result.warnings == []
    assert result.markdown == sample + END
    assert result.preview.count("> **老师课堂提醒** ") == aside_count
    assert result.preview.splitlines()[-1] == sample.splitlines()[-1]
    doc = Document(BytesIO(result.docx))
    body = "\n".join(p.text for p in doc.paragraphs)
    for text in (result.preview, body):
        assert not re.search(r"\[(?:[SR]\d+|p\.|\d+:|!(?:exam|note))", text, re.IGNORECASE)
        assert not any(
            s in text for s in ("生成说明", "来源对照", "【全文完】", "未在字幕中核对到")
        )
        assert "S1" not in text and "R1" not in text
    with ZipFile(BytesIO(result.docx)) as archive:
        xml = archive.read("word/document.xml")
        assert not any(tag in xml for tag in (b"w:shd", b"w:highlight", b"StudyNote", b"StudyExam"))
    assert not doc.tables
    assert doc.paragraphs[-1].text == "整理自：" + "、".join(s.title for s in sources)
    assert doc.paragraphs[-1].style.name == "Study Source"
    assert doc.paragraphs[-1].style.font.size == Pt(10)
    style = doc.styles["Study Aside"]
    assert not style.font.italic and str(style.font.color.rgb) == "263C4C"
    assert style.paragraph_format.left_indent.twips == Mm(5).twips
    assert style.element.pPr.find(qn("w:shd")) is None
    border = style.element.pPr.find(qn("w:pBdr")).find(qn("w:left"))
    assert border.get(qn("w:color")) == "B9D5D8" and border.get(qn("w:sz")) == "6"
    reminders = [p for p in doc.paragraphs if p.style.name == "Study Aside"]
    assert len(reminders) == aside_count
    for p in reminders:
        label = p.runs[0]
        assert label.text.strip() == "老师课堂提醒"
        assert label.style.font.bold and str(label.style.font.color.rgb) == "516C7E"
        assert p._p.pPr.find(qn("w:pBdr")).find(qn("w:left")).get(qn("w:sz")) == "6"
        assert not any(r.italic for r in p.runs)
        assert p.text[len(label.text) :] in result.preview
    if kind == "review":
        summary = doc.paragraphs[-2]
        assert summary.text == sample.splitlines()[-1] and summary.style.name == "Normal"
        assert summary._p.xpath("./w:pPr/w:pBdr") == []
        assert not any(r.bold or r.italic for r in summary.runs)


@pytest.mark.parametrize(
    ("heading", "section"),
    [
        ("这周在讲什么", PREVIEW_V2[0]),
        ("## 先 认识 这几个 概念", PREVIEW_V2[1]),
        ("上课留意", PREVIEW_V2[2]),
        ("### ① 老师重点讲的内容", REVIEW_V2[0]),
        ("可以放一放", REVIEW_V2[1]),
        ("急救总结", REVIEW_V2[2]),
        ("考前急救总结", REVIEW_V2[2]),
        ("二、没听课／考前急救总结", REVIEW_V2[2]),
    ],
)
def test_any_new_heading_selects_v2(heading, section):
    doc = parse("## 本周结论\n" + heading)
    assert doc.version == 2 and doc.blocks[1].section == section


def test_plain_prose_is_never_a_section_or_truncated():
    for line in ("老师课堂提醒", "## 重点", "总结", "这周在讲什么：听一听", "核心概念: 有正文"):
        with pytest.raises(NotAStudyDocError):
            parse(line)
    doc = parse("""## 老师重点讲的内容
核心概念：保留正文
急救总结: 这也是正文
老师课堂提醒：注意力机制
> **老师课堂提醒：** 这里不能少
> 第二句
> 第三句

> 注意力机制的重要性

> 考点滴整理""")
    assert [(b.kind, b.text) for b in doc.blocks[1:]] == [
        ("paragraph", "核心概念：保留正文"),
        ("paragraph", "急救总结: 这也是正文"),
        ("aside", "注意力机制"),
        ("aside", "这里不能少 第二句 第三句"),
        ("quote", "注意力机制的重要性"),
        ("quote", "考点滴整理"),
    ]
    assert all(not b.section for b in doc.blocks[1:])


def test_leaked_locations_removed_from_preview_and_word_only_where_unambiguous():
    raw = _review(
        "> **老师课堂提醒** 电阻 (R1) [S1 p.12][R1 00:12:33][p.12][00:11:22][S1][R1]\n"
        "> 还有 (S1 p.4)（R1 00:12:33）[R8 00:10–03:11] [R8] [S9] (p.12) (00:12:33)"
    )
    document = parse(raw)
    result = audit(document, "review", SOURCES)
    assert result.warnings == [] and "[S1 p.12]" in document.blocks[1].text
    for text in (
        preview_markdown(result.document),
        "\n".join(p.text for p in _docx(result).paragraphs),
    ):
        for token in ("[S1", "[R1", "[p.12]", "[00:11:22]", "(S1 p.4)", "（R1", "[R8 00:10"):
            assert token not in text
        assert "电阻 (R1)" in text and "[R8] [S9] (p.12) (00:12:33)" in text


def test_cleaning_preserves_inline_math_code_equations_and_tables():
    raw = (
        _review().removesuffix(END)
        + r"""
**看这里 [S1 p.12]** $\frac{[S1]}{[R1]}$ 和 `[R1 00:12:33]`
\([S1]\) \[[R1]\]
$$
x=[S1 p.12]
$$
```python
print("[R1 00:00:00]")
## 本周结论
```
| 例 | 引用 |
|---|---|
| `[S1]` | 保留[R1 00:11:12] |
【全文完】"""
    )
    result = audit(parse(raw), "review", SOURCES)
    assert result.warnings == []
    preview = preview_markdown(result.document)
    for snippet in (
        r"$\frac{[S1]}{[R1]}$",
        r"\([S1]\) \[[R1]\]",
        "x=[S1 p.12]",
        'print("[R1 00:00:00]")',
    ):
        assert snippet in preview
    assert "`[R1 00:12:33]`" in preview
    assert "看这里 [S1" not in preview
    assert result.document.blocks[-1].rows[-1] == ("`[S1]`", "保留")
    doc = _docx(result)
    assert 'print("[R1 00:00:00]")' in "\n".join(p.text for p in doc.paragraphs)
    assert doc.tables[0].cell(1, 0).text == "[S1]"


@pytest.mark.parametrize("marker", ["> [!exam]", "> [!note]", "[!note]", "> 考点：", "> 注意 "])
def test_legacy_callout_becomes_one_unshaded_aside(marker):
    result = audit(parse(_review(marker + "\n> 保留原话\n> 还有下一句")), "review", SOURCES)
    assert not result.warnings
    preview = preview_markdown(result.document)
    assert "> **老师课堂提醒** 保留原话 还有下一句" in preview and "[!" not in preview
    doc = _docx(result)
    assert [p.style.name for p in doc.paragraphs].count("Study Aside") == 1
    assert not doc.element.xpath("//w:shd")


@pytest.mark.parametrize(
    ("claim", "summary"),
    [
        ("会出现在考试里。", False),
        ("提交作业。", False),
        ("准备 Project。", False),
        ("准备 quiz。", True),
        ("要交 assignment。", True),
        ("下周有 EXAM。", True),
    ],
)
def test_unsupported_assessment_only_in_reminders_or_summary(claim, summary):
    recording = Source("R1", "lecture.txt", "The examples concern sampling bias and projections.")
    raw = _review(summary=claim) if summary else _review("老师课堂提醒：" + claim)
    result = audit(parse(raw), "review", [recording])
    assert [w.code for w in result.warnings] == ["unsupported_assessment"]
    assert "请向老师核实" in result.warnings[0].message
    assert not audit(
        parse(_review(claim + "\n> 老师课堂提醒 这是一个例子。")), "review", [recording]
    ).warnings


@pytest.mark.parametrize(
    "transcript",
    [
        "这一节只讲抽样，怎样选人最公平。",
        "这一节先讲 margin of error 的计算方法。",
        "Nous allons parler de la taille des échantillons.",
        "",
        "There are two quizzes.",
    ],
)
def test_unsupported_skips_non_english_and_recognises_english_variants(transcript):
    doc = parse(_review("老师课堂提醒：考试要解释推导。"))
    result = audit(doc, "review", [Source("R1", "lecture.txt", transcript)])
    assert not result.warnings


def test_footer_warnings_and_no_inline_quote_marks_or_short_term_checks():
    raw = _review(
        '> 老师课堂提醒 “margin of error” “this sentence was invented” 和 "these words are missing"。'
    )
    sources = [Source("S1", "课件.pdf", empty_pages=(4,)), RECORDING]
    result = audit(parse(raw), "review", sources, api_truncated=True)
    notices = {w.code: w.message for w in result.warnings}
    assert notices.keys() == {"possible_truncation", "unverified_quote", "unread_pages"}
    assert "this sentence was invented" in notices["unverified_quote"]
    assert "these words are missing" in notices["unverified_quote"]
    assert "margin of error" not in notices["unverified_quote"]
    assert "未在字幕中核对到" not in preview_markdown(result.document)
    assert not any(b.unverified for b in result.document.blocks)
    doc = _docx(result, sources)
    paragraphs = [p.text for p in doc.paragraphs]
    assert paragraphs[2:4] == [notices["possible_truncation"], "老师重点讲的内容"]
    assert paragraphs[-3].startswith("整理自：") and "第 4 页" in paragraphs[-1]
    assert notices["unverified_quote"] in paragraphs[-2:]
    assert all(doc.paragraphs[i].style.name == "Study Source" for i in (2, -3, -2, -1))
    assert not any(
        s in "\n".join(paragraphs) for s in ("S1", "R1", "生成说明", "〔未在字幕中核对到〕")
    )
    assert not doc.element.xpath("//w:shd")
    assert not any(r.style.name == "Study Alert" for p in doc.paragraphs for r in p.runs)


def test_missing_sections_and_optional_light_topics():
    old = parse("## 本周结论\n没有时间戳。" + END)
    assert old.version == 1
    assert [w.code for w in audit(old, "review", SOURCES).warnings] == ["missing_sections"]
    result = audit(parse("## 这周在讲什么"), "preview", [SLIDES])
    warnings = {w.code: w.message for w in result.warnings}
    assert warnings.keys() == {"possible_truncation", "missing_sections"}
    assert all(s in warnings["missing_sections"] for s in PREVIEW_V2[1:])
    result = audit(parse("## 老师重点讲的内容\n> 老师课堂提醒 [R1]" + END), "review", SOURCES)
    assert [w.code for w in result.warnings] == ["missing_sections"]
    assert all(s in result.warnings[0].message for s in ("老师课堂提醒", "急救总结"))
    assert "可以先放一放" not in result.warnings[0].message
    assert not audit(parse(_review()), "review", SOURCES).warnings


@pytest.mark.parametrize(
    ("kind", "heading", "threshold"),
    [("preview", PREVIEW_V2[0], 1500), ("review", REVIEW_V2[0], 3750)],
)
def test_v2_warns_only_above_150_percent(kind, heading, threshold):
    for extra in (0, 1):
        doc = parse(f"## {heading}\n**" + "字 " * (threshold - len(heading) + extra) + "**" + END)
        result = audit(doc, kind, SOURCES)
        assert ("over_length" in {w.code for w in result.warnings}) == bool(extra)


def test_reminder_and_summary_keep_plain_type_even_when_model_adds_emphasis():
    raw = _review("> **老师课堂提醒** *先看样本*", "> **再看误差**").replace(
        "## 老师重点讲的内容", "## 老师重点讲的内容 [R1 00:12:33]"
    )
    result = audit(parse(raw), "review", SOURCES)
    assert not result.warnings
    assert preview_markdown(result.document).splitlines() == [
        "## 老师重点讲的内容",
        "",
        "> **老师课堂提醒** 先看样本",
        "",
        "## 没听课 / 考前急救总结",
        "",
        "再看误差",
    ]
    doc = _docx(result)
    assert doc.paragraphs[-2].style.name == "Normal" and doc.paragraphs[-2].text == "再看误差"
    assert not any(r.italic for r in doc.paragraphs[-4].runs)


def test_web_paste_stores_raw_and_cleaned_review_separately(client):
    course = client.post("/api/courses", json={"code": "DEMO1001", "name": "数据与决策入门"}).json()
    response = client.post(
        "/api/sources",
        data={"course_id": course["id"], "week": 4, "kind": "transcript"},
        files={"file": ("lecture.txt", RECORDING.text.encode())},
    )
    assert response.status_code == 201 and response.json()["text_status"] == "ok"
    slide = client.post(
        "/api/sources",
        data={"course_id": course["id"], "week": 4, "kind": "slide"},
        files={"file": ("survey.html", b"<p>Sampling bias</p>")},
    )
    assert slide.status_code == 201
    created = client.post(
        "/api/study-docs",
        json={"course_id": course["id"], "week": 4, "kind": "review", "mode": "web"},
    )
    assert created.status_code == 201
    url = f"/api/study-docs/{created.json()['id']}"
    raw = SAMPLE_B.replace("> **老师课堂提醒**", "> [!exam] [R1 00:12:33]", 1) + END
    posted = client.post(url + "/paste", json={"markdown": raw})
    assert posted.status_code == 200 and posted.json()["warnings"] == []
    saved = client.get(url).json()
    assert saved["raw_markdown"] == raw and saved["markdown"].count("> **老师课堂提醒**") == 4
    assert "[R1" not in saved["markdown"] and "[!exam]" not in saved["markdown"]
    assert Document(saved["docx_path"]).paragraphs[-1].text == "整理自：lecture.txt、survey.html"
    with closing(db.connect()) as conn:
        row = conn.execute("SELECT prompt_version, audited_markdown FROM study_docs").fetchone()
        assert row["prompt_version"] == "4" and row["audited_markdown"] == saved["markdown"]


@pytest.mark.asyncio
async def test_long_api_review_verifies_against_original_captions_after_mapping():
    def response(text, finish_reason="stop"):
        choice = SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish_reason)
        return SimpleNamespace(choices=[choice])

    recording = Source("R1", "long.vtt", RECORDING.text + "\n[00:40:00] Another example.", 2700)
    create = AsyncMock(
        side_effect=[
            response("抽样偏差，重。"),
            response("另一个例子，带过。"),
            response(SAMPLE_B + END, "length"),
        ]
    )
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    result = await ApiEngine(client, "demo", context_length=800).generate(
        "review", [SLIDES, recording], "DEMO1001", 4
    )
    prompts = [call.kwargs["messages"][0]["content"] for call in create.await_args_list]
    assert len(prompts) == 3 and "重、中、带过" in prompts[0] and "Another example." in prompts[1]
    assert "抽样偏差，重。" in prompts[2] and "tell me who is missing" not in prompts[2]
    assert [w.code for w in result.warnings] == ["possible_truncation"]
    assert Document(BytesIO(result.docx)).paragraphs[2].text == result.warnings[0].message


def test_mistyped_list_callout_and_short_english_caption():
    raw = _review("- [!note] 老师课堂提醒：考试会考这道题。")
    result = audit(parse(raw), "review", [Source("R1", "lec.txt", "Sampling bias matters.")])
    assert [w.code for w in result.warnings] == ["unsupported_assessment"]
    assert "> **老师课堂提醒** 考试会考这道题。" in preview_markdown(result.document)
    assert result.document.blocks[1].marker == ""
