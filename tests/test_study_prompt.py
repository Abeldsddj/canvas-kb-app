from canvas_kb.study.prompt import (
    CLIPBOARD_MAX_CHARS,
    PROMPT_VERSION,
    Source,
    build_prompt,
    bundle,
    map_prompt,
)


def test_review_materials_once_and_private():
    sources = [
        Source("S1", "slide.pdf", r"[p.12] {materials} {course} {index} \1"),
        Source("R1", "first.vtt", "[00:01:23] <v Synthetic Name>evidence</v> {week}", 100),
        Source("R2", "second.txt", "<v.speaker Other Name>text"),
    ]
    prompt = build_prompt("review", sources, "STAT1001 {week}", 5)
    assert prompt == build_prompt("review", sources, "STAT1001 {week}", 5)
    assert PROMPT_VERSION == "4"
    assert sources[0].text in prompt and "[00:01:23] evidence {week}" in prompt
    assert "Name" not in prompt and "STAT1001 {week}" in prompt
    for value in (
        "2000~3500 字",
        "5000 字",
        "## 一、本周概览",
        "## 二、核心知识点",
        "## 三、课堂案例与例子",
        "## 四、术语表",
        "## 五、老师强调的重点与考点提示",
        "## 六、行政要点备忘",
        "这周有课堂录音",
        "用字幕的时间戳估算",
        "【全文完】",
        "无时间戳",
    ):
        assert value in prompt
    assert prompt.rstrip().endswith("- R2 · second.txt")
    assert "{mode}" not in prompt and "这周没有课堂录音" not in prompt
    slides_only = build_prompt("review", sources[:1], "STAT1001", 5)
    assert "这周没有课堂录音" in slides_only and "这周有课堂录音" not in slides_only
    assert "{mode}" not in slides_only
    lecture = build_prompt("lecture", sources, "STAT1001", 5)
    assert "400~800 字" in lecture and "单层短条目" in lecture
    assert [line for line in lecture.splitlines() if line.startswith("## ")] == [
        "## 作业与考试提醒",
        "## 老师强调要记的",
        "## 需要注意的坑",
        "## 这节课重点讲了啥",
    ]
    assert "前两节最重要" in lecture and "2~3 条" in lecture
    assert "- 本节录音未特别强调易错点" in lecture
    assert "- 本节录音未提及作业或考试安排" in lecture
    assert "只用来核对专有名词的拼写" in lecture and "5~20 个词" in lecture
    mapped = map_prompt("R2", "R2 {fragment}")
    assert "R2 {fragment}" in mapped and "从 R2 的下列片段" in mapped
    assert all(
        s in mapped for s in ("重、中、带过", "逐字英文原话", "不判断分量", "不要输出时间戳和页码")
    )
    assert "录音控制在原文四分之一以内，课件控制在原文一半以内" in mapped
    assert "数字和步骤写全" in mapped and "同学的发言" in mapped


def test_bilingual_exam_rules_in_all_study_prompts():
    slides = Source("S1", "抽样.pdf", "Sampling and confidence intervals")
    sources = [slides, Source("R1", "课堂.vtt", "What does the formula mean?")]
    for materials in ([slides], sources):
        review = build_prompt("review", materials, "STAT1001", 1)
        for rule in (
            "公式与表达式一律用英文原式",
            "英文变量名",
            "Total Cost = Fixed Cost + Variable Cost",
            "SE = √(p(1-p)/n)",
            "绝不写成纯中文公式",
            "只有公式较抽象时",
            "概念和考点全部中英混合",
            "中文（课件英文原词）",
            "流程步骤与阶段动作",
            "分类项、属性维度",
            "专业单据和字段",
            "考试范围内的关键词",
            "输入（Input）、处理（Processing）、输出（Output）",
            "小节标题、关键分点和术语表",
            "生活例子与通俗比喻保持全中文",
            "日常词一律不加英文",
        ):
            assert rule in review
        assert "√人数" not in review

    lecture = build_prompt("lecture", sources, "STAT1001", 1)
    assert "考试重点和专业概念用中英混合" in lecture
    assert "老师明确说出的公式用英文原式" in lecture
    assert "日常课堂举例和必要的衔接用全中文" in lecture
    preview = build_prompt("preview", [slides], "STAT1001", 1)
    assert "核心概念和关键术语首次出现时中英混合" in preview
    assert "最多一个" in preview and "英文原式和英文变量名" in preview
    assert "生活例子和日常比喻用全中文" in preview and "√人数" not in preview


def test_preview_scans_and_exact_boundary():
    scan = Source("S1", "scan.pdf", "ignored", scan=True)
    prompt = build_prompt("preview", [scan], "STAT1001", 2)
    assert "ignored" not in prompt
    assert all(
        s in prompt
        for s in ("600~1000", "## 这周在讲什么", "## 先认识这几个概念", "## 上课时留意听", "扫描件")
    )
    assert "【全文完】" in prompt and "术语对照表" not in prompt
    exact = prompt.ljust(CLIPBOARD_MAX_CHARS, "字")
    result = bundle(exact, [scan])
    assert result.chars == 60_000 and result.delivery == "clipboard" and result.copy_text == exact
    result = bundle(exact + "字", [scan])
    assert result.delivery == "file" and result.chars == 60001
    assert result.attach_originals == ["scan.pdf"] and len(result.copy_text.splitlines()) == 3
    assert "按材料包开头的要求写，不要写页码和时间戳" in result.copy_text
    assert "核对所有来源编号" not in result.copy_text
