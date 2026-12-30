import pytest

from canvas_kb.study.parse import NotAStudyDocError, inline, parse


@pytest.mark.parametrize("raw", ["", "  \n", "# Demo\n一般文本", "好的，以下是复习内容：\n"])
def test_reject_only_without_sections(raw):
    with pytest.raises(NotAStudyDocError):
        parse(raw)


def test_wrappers_aliases_and_body():
    raw = """好的，以下是整理好的复习笔记：
~~~markdown
# 新标题
#### **一、老師補充的內容**
【3†source】例子 [R1 00:02:31]\ue200cite\ue202turn0file0\ue201
## ② 考點與老師強調
> [!exam]
> 保留我
【注意】反例
> 引用
- 第一层
    1. 第二层
**自測題**
未知 [方括号] :contentReference[oaicite:1]{index=3}
【全文完】
~~~""".replace("~~~", "\x60" * 3)
    doc = parse(raw)
    assert doc.complete
    assert [b.section for b in doc.blocks if b.section] == [
        "老师补充的内容",
        "考点与老师强调",
        "自测题",
    ]
    assert [b.kind for b in doc.blocks] == [
        "heading",
        "heading",
        "paragraph",
        "heading",
        "exam",
        "note",
        "quote",
        "list",
        "list",
        "heading",
        "paragraph",
    ]
    assert doc.blocks[1].level == 3
    assert doc.blocks[2].text == "例子 [R1 00:02:31]"
    assert doc.blocks[4].text == "保留我" and doc.blocks[8].level == 2
    assert doc.blocks[-1].text == "未知 [方括号]"


def test_inline_and_table_preserve_malformed_rows():
    assert list(inline("甲**乙** *丙* \x60code\x60")) == [
        ("plain", "甲"),
        ("bold", "乙"),
        ("plain", " "),
        ("italic", "丙"),
        ("plain", " "),
        ("code", "code"),
    ]
    doc = parse("術語對照表\n a | b\n:--|--:\n| c\\|d | e |\n| 多 | 列 | 不丢 |\n尾句")
    assert doc.blocks[1].rows == (("a", "b"), ("c|d", "e"))
    assert doc.blocks[2].text == "| 多 | 列 | 不丢 |" and doc.blocks[3].text == "尾句"


def test_unknown_syntax_preserved_with_known_section():
    lines = [
        "{x}[] 🐋",
        "<details>内容</details>",
        "*未闭合",
        "| A | B |",
        "公式：a_b_c",
        "~~删线~~",
        "\\[",
        "结尾",
    ]
    doc = parse("前序文字\n# 核心概念\n## 额外章节\n" + "\n".join(lines))
    assert [b.text for b in doc.blocks] == ["前序文字", "核心概念", "额外章节", *lines]
    assert not doc.complete


@pytest.mark.parametrize(
    "heading",
    [
        "① 三句話看懂這週",
        "### 課件導讀",
        "1. 本週結論",
        "考点与老师强调：",
        "#### 术语对照表（英文）",
    ],
)
def test_recognise_single_heading(heading):
    assert parse(heading).blocks[0].section


def test_bare_callout_labels_in_quotes():
    blocks = parse("## 本周结论\n> 考点：要点\n> 注意 提示").blocks
    assert [(b.kind, b.text) for b in blocks[1:]] == [("exam", "要点"), ("note", "提示")]
