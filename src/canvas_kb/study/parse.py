"""A small, loss-tolerant Markdown reader. Unrecognised lines stay visible."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace


class NotAStudyDocError(ValueError):
    def __init__(self):
        super().__init__("未识别到对应的学习文档章节，请核对粘贴栏并复制 AI 回复的完整正文。")


PREVIEW = ("三句话看懂这周", "先备知识", "核心概念", "术语对照表", "带着问题去听", "课件导读")
REVIEW = (
    "本周结论",
    "老师补充的内容",
    "考点与老师强调",
    "讲授与课件不一致",
    "易混淆对比表",
    "自测题",
    "课件有、课上没细讲",
    "自测题答案",
)
PREVIEW_V2 = ("这周在讲什么", "先认识这几个概念", "上课时留意听")
REVIEW_V2 = ("老师重点讲的内容", "可以先放一放", "没听课 / 考前急救总结")
REVIEW_V3 = ("这周的主线", "知识点详解", "容易混淆的地方", "老师带过，可以先放一放")
REVIEW_V4 = (
    "本周概览",
    "核心知识点",
    "课堂案例与例子",
    "术语表",
    "老师强调的重点与考点提示",
    "行政要点备忘",
)
ASSESSMENT = ("基本信息", "考试范围与该看哪些 PPT / 样卷", "考试结构与老师强调", "复习路径建议")
QUIZ = ("基本信息", "考试范围与建议查看的 PPT", "复习指路")
GUIDE_V4 = ("基本信息", "案例背景", "任务要求", "评分要点", "配套材料")
LECTURE_REMINDERS = "作业与考试提醒"
LECTURE_EMPHASIS = "老师强调要记的"
LECTURE_PITFALLS = "需要注意的坑"
LECTURE_SUMMARY = "这节课重点讲了啥"
LECTURE_V3 = (LECTURE_REMINDERS, LECTURE_EMPHASIS, LECTURE_PITFALLS, LECTURE_SUMMARY)
GUIDE = ("要交什么", "具体要求", "评分标准怎么看", "附件要点", "建议步骤", "提交清单", "需要问老师")
_SECTIONS = {
    "guide": frozenset(GUIDE + GUIDE_V4 + ASSESSMENT + QUIZ),
    "preview": frozenset(PREVIEW + PREVIEW_V2),
    "review": frozenset(REVIEW + REVIEW_V2 + REVIEW_V3 + REVIEW_V4),
    "lecture": frozenset(LECTURE_V3),
}
_V4_SECTIONS = frozenset(REVIEW_V4 + GUIDE_V4 + ASSESSMENT + QUIZ)
_V3_SECTIONS = frozenset(REVIEW_V3 + LECTURE_V3)
_V2_SECTIONS = frozenset(PREVIEW_V2 + REVIEW_V2)
_ALIASES = {
    **dict.fromkeys(_V4_SECTIONS, ()),
    GUIDE_V4[1]: ("题目背景",),
    GUIDE[0]: ("要交什麼",),
    GUIDE[1]: ("具體要求",),
    GUIDE[2]: ("評分標準怎麼看",),
    GUIDE[3]: ("附件重點",),
    GUIDE[4]: ("建議步驟",),
    GUIDE[5]: ("提交清單",),
    GUIDE[6]: ("需要問老師",),
    PREVIEW[0]: ("三句話看懂這週", "三句話看懂這周", "三句话看懂本周", "三句話看懂本週"),
    PREVIEW[1]: ("先備知識", "预备知识", "預備知識", "前置知识", "前置知識"),
    PREVIEW[2]: ("核心概念讲解", "核心概念講解", "关键概念", "關鍵概念"),
    PREVIEW[3]: ("術語對照表", "术语表", "術語表", "术语对照", "術語對照"),
    PREVIEW[4]: ("帶著問題去聽", "帶着問題去聽", "带着问题去听课", "课前问题"),
    PREVIEW[5]: ("課件導讀", "投影片導讀"),
    REVIEW[0]: ("本週結論", "本周結論", "本周总结", "本週總結"),
    REVIEW[1]: ("老師補充的內容", "老师补充", "老師補充", "教师补充的内容"),
    REVIEW[2]: ("考點與老師強調", "考点和老师强调", "考点与强调", "老师强调与考点", "考点", "考點"),
    REVIEW[3]: ("講授與課件不一致", "讲授与课件的差异", "讲授与课件不一致之处"),
    REVIEW[4]: ("易混淆對比表", "易混淆概念对比", "易混淆概念对比表", "易混淆对比"),
    REVIEW[5]: ("自測題", "自我检测", "自我測驗"),
    REVIEW[6]: ("課件有、課上沒細講", "课件有但课上没细讲", "課件有但課上沒細講"),
    REVIEW[7]: ("自測題答案", "参考答案", "參考答案", "答案与解析", "答案與解析"),
    PREVIEW_V2[0]: ("这周讲什么", "本周在讲什么", "本周讲什么", "這週在講什麼"),
    PREVIEW_V2[1]: ("先认识几个概念", "先认识这些概念", "先認識這幾個概念"),
    PREVIEW_V2[2]: ("上课留意", "上课时留意", "上课留意听", "上課時留意聽"),
    REVIEW_V2[0]: ("老师重点讲了什么", "老师重点讲的", "老師重點講的內容"),
    REVIEW_V2[1]: ("可以放一放", "先放一放", "可以先放放"),
    REVIEW_V2[2]: ("急救总结", "考前急救总结", "没听课急救总结", "沒聽課考前急救總結"),
    REVIEW_V3[0]: ("本周的主线", "這週的主線"),
    REVIEW_V3[1]: ("知識點詳解",),
    REVIEW_V3[2]: ("易混淆的地方",),
    REVIEW_V3[3]: ("老师带过", "老师带过,可以先放一放", "老師帶過，可以先放一放"),
    # Earlier v3 replies retain their original heading text in previews and Word.
    LECTURE_SUMMARY: ("这节课老师怎么讲的", "這節課老師怎麼講的"),
    LECTURE_EMPHASIS: (
        "老师反复强调、必须记住的",
        "老师反复强调，必须记住的",
        "老師反復強調、必須記住的",
    ),
    LECTURE_PITFALLS: ("容易踩坑和需要注意的地方", "容易踩坑与需要注意的地方"),
    LECTURE_REMINDERS: (
        "作业 / Project / 考试提醒",
        "作业、Project、考试提醒",
        "作業 / Project / 考試提醒",
    ),
}


def _name(title: str) -> str:
    return re.sub(r"[\s/／]+", "", title).casefold()


_NAMES = {_name(name): key for key, aliases in _ALIASES.items() for name in (key, *aliases)}
_PREFIX = re.compile(
    r"^(?:第?[一二三四五六七八九十\d]+[章节節.、：:）) ]+|[（(][一二三四五六七八九十\d]+[）)]|[①-⑩])\s*"
)
_CITATION = re.compile(
    r"【\d+†[^】\n]*】|\ue200(?:cite|filecite)[^\ue201\n]*\ue201|:contentReference\[oaicite:\d+\]\{index=\d+\}"
)
_OPENING = re.compile(
    r"(?:(?:好的|当然可以)[，,！!。 ]*(?:(?:以下|下面)(?:是|为|提供)[^：:。\n]{0,120}[：:。…]*)?"
    r"|(?:以下|下面)(?:是|为|提供)[^：:。\n]{0,100}(?:预习|复习|文档|笔记|内容|整理|Markdown|导读|学习资料)[^：:。\n]{0,20}[：:。]?)",
    re.IGNORECASE,
)
_CALLOUT = re.compile(r"^(?:\[!(exam|note)\]|【(考点|注意|考點)】)\s*", re.IGNORECASE)
_ASIDE = re.compile(r"^(?P<wrap>\*\*|__)?老师课堂提醒(?(wrap)[:：]?(?P=wrap))[\s:：]*")
_BARE_LABEL = re.compile(r"^(考点|考點|注意)(?=[:：\s])")
_FENCE = re.compile(r"^\x60{3}(?:md|markdown)?\s*$", re.IGNORECASE)
_ITEM = re.compile(r"^([ \t]*)([-+*]|\d+[.)、])\s+(.+)$")


@dataclass(frozen=True)
class Block:
    kind: str
    text: str = ""
    level: int = 1
    section: str = ""
    marker: str = ""
    rows: tuple[tuple[str, ...], ...] = ()
    unverified: bool = False
    continuation: bool = False


@dataclass(frozen=True)
class StudyText:
    blocks: tuple[Block, ...]
    complete: bool

    @property
    def version(self) -> int:
        # Old bundles can be pasted after an upgrade. Only the reply tells us its format.
        if any(b.section in _V4_SECTIONS for b in self.blocks):
            return 4
        if any(b.section in _V3_SECTIONS for b in self.blocks):
            return 3
        return 2 if any(b.section in _V2_SECTIONS for b in self.blocks) else 1

    def for_kind(self, kind: str) -> "StudyText":
        """A foreign heading may be a subtopic. It cannot identify the whole document."""
        expected = _SECTIONS[kind]
        sections = {b.section for b in self.blocks if b.section}
        if sections.isdisjoint(expected):
            raise NotAStudyDocError()
        if sections <= expected:
            return self
        return replace(
            self,
            blocks=tuple(
                replace(b, section="") if b.section and b.section not in expected else b
                for b in self.blocks
            ),
        )


def _heading(line: str) -> Block | None:
    match = re.match(r"^(#{1,6})\s*(.+)", line)
    title = match[2].strip() if match else line
    key = _PREFIX.sub("", title.strip("*# ")).strip("* ")
    # Ignore a trailing source while matching, but leave the original for audit.
    key = re.sub(r"[\[［]\s*(?:[SR]\d+|p\.|\d+:)[^\[\]［］]*[\]］]$", "", key, flags=re.IGNORECASE)
    if not match and re.search(r"[:：]\s*\S", key):
        return None
    key = re.split(r"[（(:：｜|—]", key, maxsplit=1)[0].strip()
    section = _NAMES.get(_name(key), "")
    if match and len(match[1]) > 2 and section in _V4_SECTIONS:
        section = ""  # A topic inside an older review does not change its format.
    if match or section:
        return Block("heading", title, min(3, len(match[1])) if match else 2, section)
    return None


def _quote_label(line: str) -> tuple[str, str]:
    content = line.removeprefix(">").lstrip()
    if aside := _ASIDE.match(content):
        return "aside", content[aside.end() :].rstrip()
    label = _CALLOUT.match(content)
    if not label and line.startswith(">"):
        label = _BARE_LABEL.match(content)
    if not label:
        return "", content.rstrip()
    kind = "exam" if label[label.lastindex].lower() in ("exam", "考点", "考點") else "note"
    return kind, content[label.end() :].lstrip(" ：:\t").rstrip()


def reminder_body(block: Block) -> str | None:
    """Normalize stray legacy labels in v2, including those inside a list item."""
    if block.kind in ("aside", "exam", "note"):
        return _ASIDE.sub("", _CALLOUT.sub("", block.text))
    if block.kind == "list":
        kind, body = _quote_label(block.text)
        if kind:
            return _ASIDE.sub("", body)
    return None


def _quote(lines: list[str], i: int) -> tuple[Block, int]:
    first = lines[i].lstrip()
    kind, content = _quote_label(first)
    if not first.startswith(">") and content:
        return Block(kind, content), i + 1
    parts = [content]
    i += 1
    while i < len(lines) and lines[i].lstrip().startswith(">"):
        next_kind, continuation = _quote_label(lines[i].lstrip())
        if next_kind:
            break  # An adjacent labelled reminder starts its own block.
        parts.append(continuation)
        i += 1
    return Block(kind or "quote", " ".join(filter(None, parts))), i


def _cells(line: str) -> tuple[str, ...]:
    if "|" not in line:
        return ()
    line = line.removeprefix("|")
    if not line.endswith(r"\|"):
        line = line.removesuffix("|")
    return tuple(s.strip().replace(r"\|", "|") for s in re.split(r"(?<!\\)\|", line))


def _table(lines: list[str], i: int) -> tuple[Block, int] | None:
    if "|" not in lines[i] or i + 1 == len(lines):
        return None
    head, rule = (_cells(s.strip()) for s in lines[i : i + 2])
    if (
        not 2 <= len(head) <= 12
        or len(head) != len(rule)
        or not all(re.fullmatch(r":?-+:?", s) for s in rule)
    ):
        return None
    rows = [head]
    i += 2
    while i < len(lines):
        row = _cells(lines[i].strip())
        if len(row) != len(head):
            break
        rows.append(row)
        i += 1
    return Block("table", rows=tuple(rows)), i


def _unwrap(raw: str) -> list[str]:
    lines = _CITATION.sub("", raw).strip("\ufeff \t\n\r").splitlines()
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines) and _OPENING.fullmatch(lines[i].strip()) and not _heading(lines[i].strip()):
        i += 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines) and _FENCE.fullmatch(lines[i].strip()):
        i += 1
        if i < len(lines) and lines[-1].strip() == "\x60" * 3:
            lines.pop()
    while i < len(lines) and not lines[-1].strip():
        lines.pop()
    return lines[i:]


def parse_blocks(raw: str) -> StudyText:
    """Read Markdown without imposing a weekly template (also used by course rollups)."""
    lines = _unwrap(raw)
    complete = bool(lines and lines[-1].rstrip().endswith("【全文完】"))
    if complete:
        lines[-1] = lines[-1].rstrip().removesuffix("【全文完】")
    blocks = []
    i = 0
    while i < len(lines):
        original = lines[i]
        line = original.strip()
        i += 1
        if not line:
            continue
        # Inner code fences can contain headings, source-like subscripts and quotes.
        if fence := re.match(r"^(\x60{3,}|~{3,})", line):
            end = next((j for j in range(i, len(lines)) if lines[j].strip() == fence[1]), None)
            if end is not None:
                blocks.append(Block("code", "\n".join(lines[i - 1 : end + 1])))
                i = end + 1
                continue
        # Keep a display equation together, including list-like lines and pipes.
        closing = next(
            (
                end
                for start, end in (("$$", "$$"), (r"\[", r"\]"))
                if line.startswith(start) and end not in line[len(start) :]
            ),
            None,
        )
        if not closing and (env := re.match(r"\\begin\{([\w*]+)\}", line)):
            closing = r"\end{" + env[1] + "}"
            if closing in line:
                blocks.append(Block("formula", original))
                continue
        if closing:
            end = next((j for j in range(i, len(lines)) if closing in lines[j]), None)
            if end is not None:
                blocks.append(Block("formula", "\n".join(lines[i - 1 : end + 1])))
                i = end + 1
                continue
        if line.startswith(">") or _ASIDE.match(line) or _CALLOUT.match(line):
            block, i = _quote(lines, i - 1)
        elif table := _table(lines, i - 1):
            block, i = table
        elif heading := _heading(line):
            block = heading
        elif item := _ITEM.match(original):
            block = Block("list", item[3], 2 if item[1] else 1, marker=item[2])
        else:
            continuation = (
                bool(blocks)
                and blocks[-1].kind in ("paragraph", "list")
                and bool(lines[i - 2].strip())
            )
            block = Block("paragraph", original.rstrip(), continuation=continuation)
        blocks.append(block)
    return StudyText(tuple(blocks), complete)


def parse(raw: str, kind: str | None = None) -> StudyText:
    document = parse_blocks(raw)
    if not any(b.section for b in document.blocks):
        raise NotAStudyDocError()
    # “术语表” is also an alias of the original preview glossary.
    sections = {b.section for b in document.blocks}
    if sections.intersection(REVIEW_V4) or (kind == "review" and sections <= {"", PREVIEW[3]}):
        document = replace(
            document,
            blocks=tuple(
                replace(b, section=REVIEW_V4[3])
                if b.section == PREVIEW[3] and "术语表" in b.text and b.level <= 2
                else b
                for b in document.blocks
            ),
        )
    return document.for_kind(kind) if kind else document


# Match delimited math before emphasis: e.g. $a*b*c$ is not italic.
INLINE_LITERAL = re.compile(
    r"(?P<code>\x60[^\x60\n]+\x60)|(?P<math>\$\$.+?\$\$|\$[^$\n]+\$|\\\(.+?\\\)|\\\[.+?\\\])"
)
_INLINE = re.compile(
    INLINE_LITERAL.pattern + r"|(?P<bold>\*\*[^*\n]+\*\*|__[^_\n]+__)"
    r"|(?P<italic>\*[^*\n]+\*|(?<!\w)_[^_\n]+_(?!\w))"
)


def without_emphasis(text: str) -> str:
    """Keep literal Markdown delimiters for code and math when removing emphasis."""

    def unwrap(m: re.Match) -> str:
        trim = {"bold": 2, "italic": 1}.get(m.lastgroup, 0)
        return m[0][trim:-trim] if trim else m[0]

    return _INLINE.sub(unwrap, text)


def inline(text: str) -> Iterator[tuple[str, str]]:
    start = 0
    for m in _INLINE.finditer(text):
        if m.start() > start:
            yield "plain", text[start : m.start()]
        trim = {"bold": 2, "italic": 1, "code": 1}.get(m.lastgroup, 0)
        yield m.lastgroup, m[0][trim:-trim] if trim else m[0]
        start = m.end()
    if start < len(text):
        yield "plain", text[start:]
