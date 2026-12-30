"""Deterministic evidence checks. Never edit a student's pasted input in place."""

import itertools
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, replace

from ..schemas import WarningItem
from . import assessment
from .guide import attachment_names
from .parse import (
    GUIDE,
    GUIDE_V4,
    INLINE_LITERAL,
    LECTURE_REMINDERS,
    LECTURE_V3,
    PREVIEW,
    PREVIEW_V2,
    REVIEW,
    REVIEW_V2,
    REVIEW_V3,
    REVIEW_V4,
    Block,
    StudyText,
    inline,
    reminder_body,
    without_emphasis,
)
from .prompt import Source

SLIDES_ONLY_NOTE = "这周还没有录音字幕，本文按课件自身的结构整理。"
_LIMITS = {
    1: {"preview": 2500, "review": 4500},
    2: {"preview": 1000, "review": 2500},
    3: {"review": 4800, "lecture": 1100},
    4: {"review": 5000},
}

_CLOCK = r"(?:\d{1,3}:)?\d{1,2}:\d{2}"
_STAMP = re.compile(rf"\[\s*(?:(R\d+)\s+)?({_CLOCK})(?:\s*[-–—]\s*({_CLOCK}))?\s*\]", re.IGNORECASE)
_RECORD = re.compile(r"\[\s*(R\d+)(?=\s|\])", re.IGNORECASE)
_SOURCE = re.compile(r"\[\s*([a-z]\d+)\b[^\]\n]*\]", re.IGNORECASE)
_QUOTE = re.compile(
    r'“([^”\n]+)”|"([^"\n]+)"|「([^」\n]+)」|‘([^’\n]+)’|(?<!\w)\x27([^\x27\n]+)\x27(?!\w)'
)
_LOCATOR = rf"(?:pp?(?:\.\s*|\s+)\d+(?:\s*[-–—]\s*\d+)?|{_CLOCK}(?:\s*[-–—]\s*{_CLOCK})?)"
# Match literals first, even inside emphasis. Never round-trip Markdown through a formatter.
_REFERENCE = re.compile(
    INLINE_LITERAL.pattern
    + rf"|[\[［]\s*(?:(?:[SR]\d+\s+)?{_LOCATOR}|(?P<label>[SR]\d+))\s*[\]］]"
    + rf"|[(（]\s*[SR]\d+\s+{_LOCATOR}\s*[)）]",
    re.IGNORECASE,
)
_V4_REFERENCE = re.compile(
    _REFERENCE.pattern + r"|[\[［]\s*[SR]\d+\s+[^\[\]［］\n]{1,80}[\]］]",
    re.IGNORECASE,
)
_ENGLISH = re.compile(
    r"\b(?:the|an|and|or|with|is|are|was|were|this|that|these|those|of|to|from|for|on|"
    r"we|our|you|your|they|their|will|can|have|has|does|not|today|lecture|class|hello|"
    r"[a-z]{3,}(?:ing|ed|ly))\b"
)
_ASSESSMENTS = {
    "考试": re.compile(
        r"考试|测验|期中|期末|会考|考点|(?a:\b(?:exams?|examinations?|quiz(?:zes)?|tests?|midterms?|finals?)\b)",
        re.IGNORECASE,
    ),
    "作业": re.compile(r"作业|(?a:\b(?:assignments?|homework|coursework)\b)", re.IGNORECASE),
    "Project": re.compile(r"项目|(?a:\bprojects?\b)", re.IGNORECASE),
}


@dataclass(frozen=True)
class Audited:
    document: StudyText
    warnings: list[WarningItem]


def _words(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", text).casefold().replace("’", "").replace("'", "")
    # Keep each decimal, percentage or clock value intact (15 is not 15.5).
    return re.findall(r"\d+(?:[.:]\d+)+%?|\d+%|[a-z0-9]+", normalized)


def _verified(words: list[str], corpus: str) -> bool:
    phrase = " " + " ".join(words) + " "
    if phrase in corpus:
        return True
    if len(words) < 6 or re.search(r"\d", phrase):
        return False
    # Require most adjacent word pairs, not just the same bag of words.
    matches = sum(f" {a} {b} " in corpus for a, b in itertools.pairwise(words))
    return matches >= 0.7 * (len(words) - 1)


def _english_quotes(text: str, *, legacy: bool = False, lecture: bool = False):
    for quote in _QUOTE.finditer(text):
        body = quote[quote.lastindex]
        words = _words(body)
        if not re.search(r"[a-zA-Z]", body) or re.search("[一-鿿]", body):
            continue
        if (
            not legacy
            and sum(word.isalpha() for word in words) < 4
            and not (lecture and re.search(r"\d", body))
        ):
            continue
        yield quote, body, words


def _unverified(
    text: str, corpora: dict[str, str], *, legacy: bool, lecture: bool = False
) -> Iterator[str]:
    references = list(_RECORD.finditer(text)) if legacy else []
    for quote, body, words in _english_quotes(text, legacy=legacy, lecture=lecture):
        if references:
            closest = min(
                references,
                key=lambda r: min(abs(r.start() - quote.end()), abs(quote.start() - r.end())),
            )
            choices = [corpora.get(closest[1].upper(), "")]
        else:
            choices = corpora.values()
        if not any(_verified(words, corpus) for corpus in choices):
            yield body


def _seconds(clock: str) -> int | None:
    *hours, minute, second = map(int, clock.split(":"))
    if second >= 60 or (hours and minute >= 60):
        return None
    return sum(hours) * 3600 + minute * 60 + second


def page_warnings(sources: list[Source], *, with_labels: bool = True) -> list[WarningItem]:
    result = []
    for source in sources:
        if source.unread:
            reason = {"no_text": "无可用文字", "unsupported": "格式不支持", "error": "提取失败"}
            note = f"本机未读取此附件（{reason[source.unread]}），请核对原件"
        elif source.empty_pages or source.scan:
            pages = "、".join(map(str, source.empty_pages))
            note = "第 " + pages + " 页无文字，未读取" if pages else "扫描件，未读取文字"
        else:
            continue
        title = f"{source.label} · {source.title}" if with_labels else source.title
        result.append(WarningItem(code="unread_pages", message=f"{title}   {note}。"))
    return result


def _legacy_checks(
    document: StudyText, kind: str, recordings: dict[str, Source], corpora: dict[str, str]
) -> Audited:
    warnings = []

    def warn(code: str, message: str):
        warnings.append(WarningItem(code=code, message=message))

    latest = {}
    invalid = set()

    def check_stamp(m: re.Match) -> str:
        label = (m[1] or "").upper()
        if not label and len(recordings) == 1:
            label = next(iter(recordings))
        source = recordings.get(label)
        start, end = _seconds(m[2]), _seconds(m[3] or m[2])
        if (
            not source
            or not source.duration_s
            or start is None
            or end is None
            or start > end
            or end > source.duration_s + 60
        ):
            invalid.add(label or "来源不明")
            return f"[{label}]" if source else ""
        latest[label] = max(latest.get(label, 0), end)
        return m[0]

    unverified = 0
    checked = []
    for block in document.blocks:
        flagged = kind == "review" and any(
            quote for line in _lines(block) for quote in _unverified(line, corpora, legacy=True)
        )

        text = _STAMP.sub(check_stamp, block.text)
        rows = tuple(tuple(_STAMP.sub(check_stamp, cell) for cell in row) for row in block.rows)
        unverified += flagged
        checked.append(replace(block, text=text, rows=rows, unverified=flagged))
    if invalid:
        warn(
            "hallucinated_timestamp",
            "已移除超出时长或无有效来源的时间戳：" + "、".join(sorted(invalid)),
        )
    for label, s in recordings.items():
        if not s.duration_s:
            warn("no_timestamps", f"{label} 无时间戳，已跳过时长和覆盖率检查。")
        elif (latest or invalid) and latest.get(label, 0) < 0.7 * s.duration_s:
            warn(
                "low_coverage",
                f"录音 {label} 只引用到 {latest.get(label, 0) / s.duration_s:.0%}，后半段可能没读到。",
            )
    if unverified:
        warn("unverified_quote", f"有 {unverified} 处英文原话未在字幕中核对到，请回听确认。")
    return Audited(replace(document, blocks=tuple(checked)), warnings)


def clean_modern(document: StudyText, labels: set[str] | None = None) -> StudyText:
    """Clean references without interpreting literal code, formulas or deadline times."""

    def remove(match: re.Match) -> str:
        if match.lastgroup in ("code", "math"):
            return match[0]
        if labels is not None and match["label"] and match["label"].upper() not in labels:
            return match[0]
        return ""

    def clean(text: str) -> str:
        pattern = _V4_REFERENCE if labels is None else _REFERENCE
        return pattern.sub(remove, text).rstrip()

    blocks = []
    in_summary = False
    plain = labels is None or document.version >= 3
    for block in document.blocks:
        if block.kind == "heading":
            in_summary = not plain and block.section == REVIEW_V2[2]
        if block.kind in ("formula", "code"):
            blocks.append(block)
            continue
        reminder = reminder_body(block)
        kind = block.kind
        if reminder is not None:
            kind = "paragraph" if plain else "aside"
        text = clean(reminder if reminder is not None else block.text)
        rows = tuple(tuple(clean(cell) for cell in row) for row in block.rows)
        if in_summary and kind in ("quote", "list"):
            kind = "paragraph"
        if kind == "aside" or (in_summary and kind == "paragraph"):
            text = without_emphasis(text).strip()
        if text or rows:
            marker = block.marker if kind == "list" else ""
            blocks.append(
                replace(block, kind=kind, text=text, rows=rows, marker=marker, unverified=False)
            )
    return replace(document, blocks=tuple(blocks))


def _missing(document: StudyText, kind: str, sources: list[Source]) -> list[str]:
    sections = {b.section for b in document.blocks}
    if document.version == 4:
        expected = tuple(REVIEW_V4[i] for i in (0, 1, 3, 4))
    elif document.version == 3:
        expected = {"review": REVIEW_V3[:2], "lecture": LECTURE_V3}[kind]
    elif document.version == 2:
        expected = {
            "preview": PREVIEW_V2,
            "review": (REVIEW_V2[0], REVIEW_V2[2], "老师课堂提醒"),
        }[kind]
        if any(b.kind == "aside" and b.text.strip() for b in document.blocks):
            sections.add("老师课堂提醒")
    else:
        optional = {REVIEW[3]}
        if not any(not s.recording for s in sources):
            optional.add(REVIEW[6])
        expected = {
            "preview": tuple(s for s in PREVIEW if s != PREVIEW[1]),
            "review": tuple(s for s in REVIEW if s not in optional),
        }[kind]
    return [s for s in expected if s not in sections]


def _lines(block: Block) -> Iterator[str]:
    if block.rows:
        yield from (" ".join(row) for row in block.rows)
    else:
        yield block.text


_NO_ARRANGEMENTS = re.compile(
    r"(?:本节|这节|本次|这次)?(?:课堂|课)?(?:录音)?中?(?:老师)?"
    r"(?:未|没有)(?:提及|提到|提过|涉及)(?:任何)?"
    r"(?:(?:作业|考试|Project)(?:[、，,/和或及]+(?:作业|考试|Project))*)?"
    r"(?:相关)?(?:安排|内容|提醒)?[。.!！]?",
    re.IGNORECASE,
)
_TEACHER_REPORT = re.compile(
    r"老师(?:用|举|打了|说|问|提醒|强调|讲|要求|反复)|课上(?:说|举了|出了一道|强调)"
)


def _has_classroom_detail(document: StudyText) -> bool:
    # The introduction and closing light topics may explicitly mention the teacher.
    in_details = False
    for block in document.blocks:
        if block.section:
            in_details = block.section in REVIEW_V3[1:3]
        if (
            in_details
            and block.kind not in ("code", "formula")
            and any(_TEACHER_REPORT.search(INLINE_LITERAL.sub(" ", line)) for line in _lines(block))
        ):
            return True
    return False


def _evidence_checks(
    document: StudyText, recordings: dict[str, Source], corpora: dict[str, str], *, lecture: bool
) -> Iterator[WarningItem]:
    quotes = []
    claims = []
    arrangements = []
    section = ""
    for block in document.blocks:
        if block.kind == "heading":
            if not lecture or block.section or block.level <= 2:
                section = block.section
            if lecture:
                continue
        if block.kind in ("formula", "code"):
            continue
        for line in _lines(block):
            prose = INLINE_LITERAL.sub(" ", line)
            quotes.extend(_unverified(prose, corpora, legacy=False, lecture=lecture))
            if lecture and section == LECTURE_REMINDERS:
                # The quoted sentence can wrap to the next indented line of a bullet.
                if arrangements and block.kind == "paragraph" and prose[:1].isspace():
                    arrangements[-1] += " " + prose.strip()
                else:
                    arrangements.append(prose)
            elif (
                lecture
                or block.kind == "aside"
                or (section == REVIEW_V2[2] and block.kind != "heading")
            ):
                claims.append(prose)
    if quotes:
        details = "、".join(f"“{q}”" for q in dict.fromkeys(quotes))
        yield WarningItem(
            code="unverified_quote", message=f"未在字幕中核对到{details}，请回听确认。"
        )

    if (
        lecture
        and any(b.section == LECTURE_REMINDERS for b in document.blocks)
        and not _NO_ARRANGEMENTS.fullmatch(
            "".join(without_emphasis(" ".join(arrangements)).split())
        )
    ):
        claims.extend(arrangements)
        missing = [
            str(i)
            for i, line in enumerate(arrangements, 1)
            if not any(_english_quotes(line, lecture=True))
        ]
        if missing or not arrangements:
            items = "第 " + "、".join(missing) + " 条" if missing else ""
            yield WarningItem(
                code="missing_quote",
                message=f"{LECTURE_REMINDERS}{items}缺少英文原话，请对照字幕补充。",
            )
    body = " ".join(claims)
    mentioned = [name for name, pattern in _ASSESSMENTS.items() if pattern.search(body)]
    if not mentioned:
        return
    # There is no language metadata. Require common English words and enough
    # English speech to avoid flagging non-English captions with isolated terms.
    if not any(
        _ENGLISH.search(corpora[key])
        and len(corpora[key].split()) > sum(c.isalpha() and not c.isascii() for c in source.content)
        for key, source in recordings.items()
    ):
        return
    transcript = " ".join(corpora.values())
    unsupported = [name for name in mentioned if not _ASSESSMENTS[name].search(transcript)]
    if unsupported:
        yield WarningItem(
            code="unsupported_assessment",
            message="英文字幕中未找到有关" + "、".join(unsupported) + "的说法，请向老师核实。",
        )


def _visible_length(document: StudyText) -> int:
    return sum(
        len("".join(part.split()))
        for block in document.blocks
        if block.kind != "notice"
        for line in _lines(block)
        for _, part in inline(line)
    )


def _review_evidence(document: StudyText, corpora: dict[str, str], warn):
    # Only the fifth section reports speech. Quoted slide terms elsewhere are not claims.
    in_section = False
    items = []
    for block in document.blocks:
        if block.kind == "heading":
            if block.level <= 2:
                in_section = block.section == REVIEW_V4[4]
            continue
        if not in_section or block.kind in ("code", "formula"):
            continue
        for line in _lines(block):
            prose = INLINE_LITERAL.sub(" ", line)
            if items and block.kind == "paragraph" and block.continuation:
                items[-1] += " " + prose.strip()
            else:
                items.append(prose)
    missing = False
    unverified = []
    for item in items:
        quotes = list(_english_quotes(item, lecture=True))
        for _, body, words in quotes:
            if len(words) > 20 or not any(_verified(words, c) for c in corpora.values()):
                unverified.append(body)
        if (
            not quotes
            and re.search(
                r"【考核结构】|(?:作业|考试|期中|期末|测验|Assignment|Project|Quiz|Exam)"
                r".{0,32}(?:截止|提交|占比?|分值|权重|时间|日期|安排|满分|%|[0-9]+分)",
                item,
                re.IGNORECASE,
            )
            and not _NO_ARRANGEMENTS.fullmatch(item.strip())
        ):
            missing = True
    if unverified:
        details = "、".join(f"“{q}”" for q in dict.fromkeys(unverified))
        warn("unverified_quote", f"第五节原话超过 20 词或未在字幕中核对到：{details}，请回听确认。")
    if missing:
        warn("missing_quote", "第五节的考核安排缺少英文原话，请核对字幕。")


def _compact_guide(document: StudyText, sources: list[Source]) -> StudyText:
    document = clean_modern(document)
    if not sources or not (facts := sources[0].facts):
        return document
    blocks = []
    section = ""
    for block in document.blocks:
        if block.kind == "heading" and block.level <= 2:
            section = block.section
            blocks.append(block)
            if section == GUIDE_V4[0]:
                blocks.extend(Block("list", line, marker="-") for line in facts.brief())
            elif section == GUIDE_V4[4]:
                names = attachment_names(sources) or ["无额外附件"]
                blocks.extend(Block("list", name, marker="-") for name in names)
        elif section != GUIDE_V4[4]:
            if section == GUIDE_V4[0] and re.match(
                r"^(?:Canvas (?:已挂载|未挂载|提交)|(?:独立 )?Rubric[：:])",
                without_emphasis(block.text),
            ):
                continue
            blocks.append(block)
    return replace(document, blocks=tuple(blocks))


def _guide_checks(document, sources, warn):
    labels = {s.label for s in sources if not s.unread}
    invalid = set()
    cited = missing = False
    section = ""
    paragraphs = []
    for block in document.blocks:
        quoted = block.kind in {"quote", "note", "exam"}
        if block.kind == "heading" and (block.section or block.level <= 2):
            section = block.section
        for i, line in enumerate(_lines(block)):
            if block.continuation and paragraphs:
                paragraphs[-1][0].append(line)
            else:
                requirement = (
                    section == GUIDE[1] and block.kind != "heading" and (not block.rows or i > 0)
                )
                paragraphs.append(([line], requirement, quoted))
    runs = []
    previous_quoted = False
    for lines, requirement, quoted in paragraphs:
        paragraph = " ".join(lines)
        refs = {ref.upper() for ref in _SOURCE.findall(paragraph)}
        invalid.update(refs - labels)
        cited |= bool(refs & labels)
        if requirement and not refs.intersection(labels):
            missing = True
        # A Markdown '>' on every wrapped line creates separate blocks. Merge
        # only for the word threshold, keeping per-requirement citations intact.
        if quoted and previous_quoted:
            runs[-1].append(paragraph)
        else:
            runs.append([paragraph])
        previous_quoted = quoted
    corpus = None
    flagged = False
    for lines in runs:
        paragraph = " ".join(lines)
        if flagged:
            break
        # A soft line wrap is part of the same paragraph. Lists, blank lines and
        # Chinese prose separate runs. Compare contiguous words within one source.
        for run in re.split(r"[\u3400-\u9fff]+", _SOURCE.sub(" ", paragraph)):
            words = _words(run)
            if sum(w[0].isalpha() for w in words) < 80:
                continue
            if corpus is None:
                corpus = [" " + " ".join(_words(s.content)) + " " for s in sources]
            if not any(" " + " ".join(words) + " " in text for text in corpus):
                flagged = True
                break
    if invalid and document.version == 1:
        warn("invalid_source", "材料包中没有这些来源编号：" + "、".join(sorted(invalid)))
    if document.version == 1 and (missing or not cited):
        warn("missing_source", "作业要求缺少可核对的来源编号，请逐条对照原材料。")
    if flagged:
        warn(
            "possible_ghostwriting",
            "发现材料中未找到的连续 80 词以上英文段落，可能涉及代写，请核对并勿直接提交。",
        )


def audit(
    document: StudyText, kind: str, sources: list[Source], *, api_truncated: bool | None = None
) -> Audited:
    document = document.for_kind(kind)
    version = document.version
    warnings = []

    def warn(code: str, message: str):
        warnings.append(WarningItem(code=code, message=message))

    if api_truncated or (api_truncated is not None and not document.complete):
        warn("possible_truncation", "AI 回复可能已截断，请重试或更换模型。")
    elif not document.complete:
        warn("possible_truncation", "缺少【全文完】，回复可能已截断。请让 AI 继续并追加粘贴。")

    if kind == "guide":
        _guide_checks(document, sources, warn)
        expected = GUIDE
        if version == 4 and sources and sources[0].facts and sources[0].facts.scope_guide:
            document = assessment.assemble(clean_modern(document), sources)
            expected = ()
        elif version == 4:
            document = _compact_guide(document, sources)
            expected = (GUIDE_V4[0], GUIDE_V4[2], GUIDE_V4[4])
        sections = {b.section for b in document.blocks}
        if missing := [s for s in expected if s not in sections]:
            warn("missing_sections", "未识别章节：" + "、".join(missing))
        visible = _visible_length(document)
        if visible > 2000:
            warn("over_length", f"正文约 {visible} 字，超过建议上限 2000 字。")
        warnings.extend(page_warnings(sources, with_labels=version == 1))
        return Audited(document, warnings)

    recordings = {s.label: s for s in sources if s.recording}
    legacy = version == 1
    check_quotes = (version, kind) in {(2, "review"), (3, "lecture")}
    if legacy or check_quotes or (version == 4 and recordings):
        corpora = {
            key: " " + " ".join(_words(_STAMP.sub(" ", s.content))) + " "
            for key, s in recordings.items()
        }
    if not legacy:
        document = clean_modern(
            document, None if version == 4 else {s.label.upper() for s in sources}
        )
    if missing := _missing(document, kind, sources):
        warn("missing_sections", "未识别章节：" + "、".join(missing))
    if legacy:
        checked = _legacy_checks(document, kind, recordings, corpora)
        warnings.extend(checked.warnings)
        document = checked.document
    elif check_quotes:
        warnings.extend(_evidence_checks(document, recordings, corpora, lecture=kind == "lecture"))
    elif version >= 3 and kind == "review":
        if version == 4 and recordings:
            _review_evidence(document, corpora, warn)
        if version == 3 and _has_classroom_detail(document):
            warn("classroom_detail", "知识点中可能混入了老师的课堂讲述，请对照课件核实。")
        if not recordings:
            if version == 3 and any(
                b.section in (REVIEW_V3[3], REVIEW_V2[1]) for b in document.blocks
            ):
                warn(
                    "unexpected_light_topics", "这周没有录音字幕，暂时无法判断老师带过了哪些内容。"
                )
            body = tuple(b for b in document.blocks if b.text.strip() != SLIDES_ONLY_NOTE)
            document = replace(document, blocks=(Block("notice", SLIDES_ONLY_NOTE), *body))
    limit = _LIMITS[version][kind]
    visible = _visible_length(document)
    if version >= 3 and visible > limit:
        warn("over_length", f"正文约 {visible} 字，超过建议上限 {limit} 字。")
    elif version < 3 and visible > 1.5 * limit:
        warn("over_length", f"正文约 {visible} 字，超过建议上限 {limit} 字的 150%。")
    if kind != "lecture":
        warnings.extend(page_warnings(sources, with_labels=legacy))
    return Audited(document, warnings)


def preview_markdown(document: StudyText) -> str:
    """Serialize the very same checked blocks and alerts used by Word."""
    parts = []
    for block in document.blocks:
        if block.rows:
            rows = [
                "| " + " | ".join(cell.replace("|", r"\|") for cell in row) + " |"
                for row in block.rows
            ]
            rows.insert(1, "| " + "--- | " * len(block.rows[0]))
            parts.append("\n".join(rows))
            if block.unverified:
                parts.append("表中有原话未在字幕中核对到")
            continue
        prefix = {
            "heading": "#" * block.level + " ",
            "aside": "> **老师课堂提醒** ",
            "exam": "> [!exam] ",
            "note": "> [!note] ",
            "quote": "> ",
            "list": "  " * (block.level - 1) + block.marker + " ",
        }.get(block.kind, "")
        alert = "  〔未在字幕中核对到〕" if block.unverified else ""
        parts.append(prefix + block.text + alert)
    return "\n\n".join(parts)
