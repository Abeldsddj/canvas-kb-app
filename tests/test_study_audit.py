from canvas_kb.study.audit import audit
from canvas_kb.study.parse import parse
from canvas_kb.study.prompt import Source

SOURCES = [
    Source("R1", "one.vtt", "Key ideas don't change.", 100),
    Source("R2", "two.vtt", "Only from two", 1000),
    Source("R3", "three.txt", "Other ideas"),
]


def test_each_recording_has_own_clock():
    raw = parse("## 本周结论\n[R1 00:01:10] [R2 00:06:50] [R3 00:03:00] [R4 00:12:00]\n【全文完】")
    result = audit(raw, "review", SOURCES)
    assert raw.blocks[1].text.endswith("[R4 00:12:00]")
    assert result.document.blocks[1].text.strip() == "[R1 00:01:10] [R2 00:06:50] [R3]"
    assert {w.code for w in result.warnings} == {
        "missing_sections",
        "hallucinated_timestamp",
        "no_timestamps",
        "low_coverage",
    }
    assert [w.message for w in result.warnings if w.code == "low_coverage"] == [
        "录音 R2 只引用到 41%，后半段可能没读到。"
    ]


def test_exact_tolerance_and_timestamp_inside_table():
    result = audit(
        parse("本周结论\n|a|b|\n|-|-|\n|[R1 00:02:40]|[R1 00:02:41]|"), "review", SOURCES[:1]
    )
    assert result.document.blocks[1].rows[-1] == ("[R1 00:02:40]", "[R1]")
    assert "low_coverage" not in {w.code for w in result.warnings}


def test_normalized_quotes_and_wrong_recording():
    result = audit(
        parse("""## 考点与老师强调
> [!exam] “KEY ideas, don’t change” [R1 00:01:30]
“Only from two” [R1 00:01:30]
"Only from two" [R2 00:14:00]
“中文引用”"""),
        "review",
        SOURCES,
    )
    assert [b.unverified for b in result.document.blocks] == [False, False, True, False, False]
    assert "Only from two" in result.document.blocks[2].text
    assert "unverified_quote" in {w.code for w in result.warnings}


def test_length_threshold_counts_visible_text():
    result = audit(parse("## 核心概念\n**" + "字" * 3746 + "**\n【全文完】"), "preview", [])
    assert [w.code for w in result.warnings] == ["missing_sections"]
    result = audit(parse("核心概念\n" + "字" * 3747), "preview", [])
    assert {w.code for w in result.warnings} == {
        "missing_sections",
        "over_length",
        "possible_truncation",
    }


def test_quote_across_cues_and_table_source_column():
    recordings = [
        Source("R1", "lecture.vtt", "[00:00:10] Two lines\n[00:00:12] are one.", 20),
        SOURCES[1],
    ]
    doc = parse(
        '## 本周结论\n"Two lines are one" [R1 00:00:15]\n|原话|来源|\n|-|-|\n|“Only from two”|[R1 00:00:15]|'
    )
    result = audit(doc, "review", recordings)
    assert not result.document.blocks[1].unverified
    assert result.document.blocks[2].unverified


def test_ranges_reject_invalid_start_end_and_reversed_clocks():
    ranges = ["00:60:01-00:01:10", "00:00:01-00:01:60", "00:01:20-00:01:10", "00:00:01-08:05:00"]
    for clock in ranges:
        result = audit(parse(f"## 本周结论\n[R1 {clock}]"), "review", SOURCES[:1])
        assert result.document.blocks[1].text == "[R1]"
        assert {"hallucinated_timestamp", "low_coverage"} <= {w.code for w in result.warnings}
    valid = audit(parse("## 本周结论\n[R1 00:01 – 01:10]"), "review", SOURCES[:1])
    assert not {"low_coverage", "hallucinated_timestamp"} & {w.code for w in valid.warnings}
