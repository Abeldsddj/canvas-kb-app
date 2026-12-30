"""Assemble short study directions from verified excerpts and local course metadata."""

import json
import re

from .parse import ASSESSMENT, QUIZ, Block, StudyText, without_emphasis
from .scope import sample_file, week_label

_UNSPECIFIED = "暂未在课件或录音中获取到具体题型安排。"


def _excerpts(document, facts, sources):
    """An AI can select evidence, never supply an unsupported exam condition."""
    evidence = [
        ("Canvas", facts.description),
        ("评分标准", json.dumps(facts.rubric, ensure_ascii=False)),
        *[(s.title, s.content) for s in sources[1:] if not s.unread and not sample_file(s.title)],
    ]
    matches = []
    section = ""
    for block in document.blocks:
        if block.kind == "heading":
            section = block.section
            continue
        if section not in ASSESSMENT[:3] or block.kind not in ("list", "paragraph", "quote"):
            continue
        text = without_emphasis(block.text).strip(' “”"')
        if not 4 <= len(text) <= 180 or text in (t for _, _, t in matches):
            continue
        for label, body in evidence:
            # Require a whole sentence or line. Substrings may drop negations.
            boundary = r"(?:^|[。！？.!?\n])\s*[-•]?\s*" + re.escape(text)
            if re.search(boundary + r"(?=$|[\n。！？.!?]|(?<=[。！？.!?])\s)", body):
                matches.append((section, label, text))
                break
        if len(matches) == 8:
            break
    return matches


def assemble(document, sources):
    facts = sources[0].facts
    scope = facts.scope_guide
    exam = facts.assessment_kind == "exam"
    headings = ASSESSMENT if exam else QUIZ
    blocks = []

    def section(title):
        blocks.append(Block("heading", title, level=2, section=title))

    def item(text):
        blocks.append(Block("list", " ".join(text.splitlines()), marker="-"))

    excerpts = _excerpts(document, facts, sources)
    section(headings[0])
    for text in facts.assessment_info():
        item(text)
    for part, label, text in excerpts:
        if part == ASSESSMENT[0] and label == "Canvas":
            item(f"Canvas · {text}")

    section(headings[1])
    item(scope.note)
    for part, label, text in excerpts:
        if part == ASSESSMENT[1]:
            item(f"{label} · {text}")
    # Preserve filenames exactly, with no hallucinated PPTs or duplicate samples.
    names = {s.title for s in scope.recommended_slides}
    files = facts.slide_list() + [s.title for s in sources[1:] if s.title not in names]
    limit = 12 if exam else 6
    for text in files[:limit]:
        item(text)
    if len(files) > limit:
        item(f"另有 {len(files) - limit} 份资料，可在课程页查看。")
    if not files:
        item("尚未匹配到课件，请打开 Canvas 查看最新安排。")

    if exam:
        section(ASSESSMENT[2])
    rules = [f"{label} · {text}" for part, label, text in excerpts if part == ASSESSMENT[2]]
    if not rules and facts.description:
        # Short standalone instructions remain useful even if a model omitted them.
        for line in facts.description.splitlines():
            if (
                4 <= len(line) <= 160
                and re.search(
                    r"minutes?|hours?|questions?|allowed|bring|closed.book|open.book|"
                    r"题型|选择题|答题|时间|分钟|允许|携带|开卷|闭卷",
                    line,
                    re.IGNORECASE,
                )
                and not any(line == t for _, _, t in excerpts)
            ):
                rules.append("Canvas · " + line)
                break
    for rule in rules[:3]:
        item(rule)
    for note in facts.reminders[:3]:
        item(note)
    if exam and not rules and not facts.reminders:
        item(_UNSPECIFIED)

    section(headings[-1])
    if scope.has_rollup:
        item("先看课程顶部「全课录播重点提炼汇总」，标出需要回看的主题。")
    slides = "按上方文件名翻阅课件，" if files else ""
    links = []
    for title, weeks in (("课后复习", scope.review_weeks), ("老师上课讲什么", scope.lecture_weeks)):
        if weeks:
            links.append(f"{week_label(weeks)}「{title}」")
    if links:
        item(slides + "回看" + "、".join(links) + "，核对没听懂的部分。")
    else:
        item(slides + "可在课程页按周生成「课后复习」或「老师上课讲什么」补缺。")
    if exam:
        item("有样卷时先限时自测，再对照课件复盘错题。")
        item("考前回到 Canvas 核实时间、地点和允许携带的材料。")
    return StudyText(tuple(blocks), document.complete)
