"""Course-local, deterministic assessment classification and study directions."""

import re
import unicodedata
from pathlib import Path

from ..ingest.extract import source_cache
from ..ingest.week import extract_week, module_week
from ..schemas import AssessmentKind, AssignmentScopeGuide, ScopeSlideRef

_EXAM = re.compile(r"\b(?:exams?|examinations?|mid\s*terms?)\b|期[中末]考")
_QUIZ = re.compile(r"\b(?:quiz(?:zes)?|mcqs?|tests?)\b|测验|小测")
_PRACTICE = re.compile(r"\b(?:examples?|practice|practise|mock|sample|past)\b|模拟|练习")
_ORDINAL = re.compile(r"\b(?:quiz|mcq|test)\s*(?:no\s*)?(\d{1,2})\b(?!\s*%)")
_ADMIN = re.compile(
    r"\b(?:syllabus|course outline|administration|housekeeping|timetable|office hours|"
    r"academic integrity|contact details|reading list)\b|课程大纲|行政通知"
)
_EXAM_FILE = re.compile(r"\b(?:exams?|examinations?|revision|midterm)\b|样卷|复习|试卷")
_SAMPLE = re.compile(r"\b(?:sample|past|practice|mock)\b|样卷|往年")


def _normal(text):
    return re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", text).casefold()).strip()


def assessment_kind(title: str, group: str, submission_types: list[str]) -> AssessmentKind:
    title, group = _normal(title), _normal(group)
    if _PRACTICE.search(title) and (_EXAM.search(title) or _EXAM.search(group)):
        return "assignment"
    if _PRACTICE.search(group):
        group = ""
    if _EXAM.search(title) or _EXAM.search(group):
        return "exam"
    if _QUIZ.search(title) or _QUIZ.search(group):
        return "quiz"
    if (
        submission_types
        and set(submission_types) <= {"online_quiz", "external_tool"}
        and re.search(r"\b(?:quizzing|multiple choice|in class checks)\b", group)
    ):
        return "quiz"
    return "assignment"


def _linked_weeks(conn, row, *, include_hints=False):
    weeks = set()
    for source in conn.execute(
        """SELECT s.week,s.title,s.week_hint,s.kind FROM assignment_sources l
           JOIN sources s ON s.id=l.source_id
           WHERE l.assignment_id=? AND l.linked=1 AND s.course_id=?
           AND s.excluded=0 AND s.missing=0""",
        (row["id"], row["course_id"]),
    ):
        week = source["week"]
        if include_hints and not week and source["kind"] != "transcript":
            # An Echo Wxx hint counts breaks and is never a teaching week.
            week = extract_week(source["title"]) or source["week_hint"]
        if week and week > 0:
            weeks.add(week)
    return weeks


def assignment_week(conn, row) -> int | None:
    explicit = module_week(row["module_name"] or "") or extract_week(
        row["title"], allow_lecture=False
    )
    if explicit is not None:
        return explicit
    linked = _linked_weeks(conn, row)
    if len(linked) != 1:
        return None
    week = linked.pop()
    exists = conn.execute(
        """SELECT 1 FROM sources WHERE course_id=? AND week=? AND kind IN ('slide','transcript')
           AND excluded=0 AND missing=0
           UNION ALL SELECT 1 FROM study_docs WHERE course_id=? AND week=? LIMIT 1""",
        (row["course_id"], week, row["course_id"], week),
    ).fetchone()
    return week if exists else None


def _weight(conn, row, group) -> str | None:
    parts = []
    if row["points"] is not None:
        parts.append(f"满分 {row['points']:g}")
    weight = row["group_weight"]
    if row["omit_from_final_grade"]:
        parts.append("本项不计入总评")
    elif weight is not None and group and group.count > 1:
        # Prefer point shares when all the grades are known. Drop rules and
        # later assignments may affect the actual grade, so label this an estimate.
        total, known, count = conn.execute(
            """SELECT sum(points),count(points),count(*) FROM assignments
               WHERE course_id=? AND group_name=? AND missing=0 AND omit_from_final_grade=0""",
            (row["course_id"], group.name),
        ).fetchone()
        by_points = total and known == count
        share = row["points"] / total if by_points else 1 / count
        estimate = f"{weight * share:.1f}".removesuffix(".0")
        basis = "" if by_points else "按均分估算，"
        if count < group.count:
            basis = f"其中 {count} 项计分，" + basis
        parts.append(
            f"所属分组 {group.name} 占 {weight:g}%（共 {group.count} 项，{basis}单次约占 {estimate}%）"
        )
    elif weight is not None:
        parts.append(f"占总成绩 {weight:g}%")
    elif match := re.search(r"(?<![\d.])(\d{1,2}(?:\.\d+)?|100)\s*%", row["title"]):
        parts.append(f"标题标注 {match[1]}%（请核对总评占比）")
    return " · ".join(parts) or None


def week_label(weeks):
    if not weeks:
        return "周次待确认"
    groups = []
    start = end = weeks[0]
    for w in weeks[1:]:
        if w != end + 1:
            groups.append(str(start) if start == end else f"{start}–{end}")
            start = w
        end = w
    groups.append(str(start) if start == end else f"{start}–{end}")
    return "第 " + "、".join(groups) + " 周"


def exam_file(title):
    return bool(_EXAM_FILE.search(_normal(title)))


def sample_file(title):
    return bool(_SAMPLE.search(_normal(title)))


def _recommend(files, weeks, exam):
    slides = [s for s in files if s["kind"] == "slide" and s["week"] in weeks]
    if not exam:
        # Native decks and PDFs first, with room for each matching week.
        ranked = sorted(
            slides, key=lambda s: Path(s["title"]).suffix.lower() not in {".pdf", ".ppt", ".pptx"}
        )
        first = {}
        for s in ranked:
            first.setdefault(s["week"], s)
        result = [*first.values(), *(s for s in ranked if s != first[s["week"]])]
        return sorted(result[:12], key=lambda s: s["week"])
    matches = [s for s in files if exam_file(s["title"])]
    matches.sort(key=lambda s: (not sample_file(s["title"]), -(s["week"] or 0)))
    latest = [s for s in slides if s["week"] == weeks[-1] and not exam_file(s["title"])]
    return (matches[: 12 - min(3, len(latest))] + latest)[:12]


def scope_for(conn, row, facts, week) -> AssignmentScopeGuide:
    """No cache reads or model calls on assignment list, detail or overview."""
    course = row["course_id"]
    files = []
    real = set()
    for source in conn.execute(
        """SELECT s.id,s.kind,s.title,s.week FROM sources s
           LEFT JOIN assignment_sources l ON l.source_id=s.id AND l.assignment_id=?
           WHERE s.course_id=? AND s.excluded=0 AND s.missing=0
           AND (l.linked IS NULL OR l.linked=1) ORDER BY s.week,s.id""",
        (row["id"], course),
    ):
        if _ADMIN.search(_normal(source["title"])):
            continue
        if source["week"] and source["kind"] in ("slide", "transcript"):
            real.add(source["week"])
        if source["kind"] != "transcript":
            files.append(source)
    ready = {"lecture": set(), "review": set()}
    for kind, w in conn.execute(
        """SELECT DISTINCT kind,week FROM study_docs WHERE course_id=? AND status='ready'
           AND kind IN ('lecture','review')""",
        (course,),
    ):
        ready[kind].add(w)
        real.add(w)
    exam = facts.assessment_kind == "exam"
    if exam:
        weeks = sorted({s["week"] for s in files if s["week"] and s["kind"] == "slide"})
    elif week:
        weeks = [week]
        number = _ORDINAL.search(_normal(re.sub(r"\d+\s*%", "", row["title"])))
        if number and int(number[1]) == week - 1 and week - 1 in real:
            weeks.insert(0, week - 1)
    else:
        weeks = sorted(_linked_weeks(conn, row, include_hints=True) or real)
    refs = [
        ScopeSlideRef(source_id=s["id"], title=s["title"], week=s["week"])
        for s in _recommend(files, weeks, exam)
    ]
    rollup = conn.execute(
        """SELECT 1 FROM course_rollups WHERE course_id=?
           AND (status='ready' OR full_markdown<>'' OR docx_path IS NOT NULL)""",
        (course,),
    ).fetchone()
    intro = "" if facts.has_brief else "Canvas 未提供单独题干，"
    suggestion = f"建议先复习{week_label(weeks)}的授课内容" if weeks else "暂未匹配到教学周"
    return AssignmentScopeGuide(
        weeks=weeks,
        weight_summary=_weight(conn, row, facts.group),
        recommended_slides=refs,
        has_rollup=bool(rollup),
        review_weeks=sorted(ready["review"].intersection(weeks)),
        lecture_weeks=sorted(ready["lecture"].intersection(weeks)),
        note=f"{intro}{suggestion}，实际范围请以课程公告和老师说明为准。",
    )


_RULE = re.compile(
    r"\b(?:minutes?|hours?|multiple choice|mcqs?|questions?|sections?|allowed|bring|allows?|"
    r"open book|closed book|calculators?|covers?|attempts?|duration|format|marks?|worth)\b|"
    r"分钟|小时|选择题|简答|题型|道题|开卷|闭卷|携带|允许|范围|涵盖|限时|答题|占比|计算器|截止|满分|限次"
)


def _recordings(conn, course, scope, exam):
    for week, body in conn.execute(
        """SELECT week,coalesce(audited_markdown,raw_markdown) FROM study_docs
           WHERE id IN (SELECT max(id) FROM study_docs
           WHERE course_id=? AND kind='lecture' AND status='ready' GROUP BY week)
           ORDER BY week DESC""",
        (course,),
    ):
        if exam or week in scope.weeks:
            yield f"第 {week} 周课堂", body or ""
    rollup = conn.execute(
        "SELECT full_markdown FROM course_rollups WHERE course_id=?", (course,)
    ).fetchone()
    if rollup:
        yield "全课录播汇总", rollup[0]
    if exam:
        # Use just the latest recording week and explicit revision sessions.
        latest = None
        for row in conn.execute(
            """SELECT title,week,sha256 FROM sources WHERE course_id=? AND week>0
               AND kind='transcript' AND missing=0 AND excluded=0 AND text_status IN ('ok','partial')
               ORDER BY week DESC,id""",
            (course,),
        ):
            latest = latest or row["week"]
            if row["week"] != latest and not exam_file(row["title"]):
                continue
            try:
                text = source_cache(row["sha256"], Path(row["title"]).suffix).read_text("utf8")
            except (OSError, ValueError):
                continue
            yield f"第 {row['week']} 周录音", text


def reminders(conn, course, facts) -> list[str]:
    exam = facts.assessment_kind == "exam"
    marker = _EXAM if exam else _QUIZ
    notes = {}
    for label, body in _recordings(conn, course, facts.scope_guide, exam):
        for line in re.split(r"\n|(?<=[。！？])|(?<=[.!?])\s+", body):
            line = re.sub(r"^\s*(?:[-*>]+|\[[\d:]+])\s*", "", line).strip()
            if not 6 <= len(line) <= 180 or line.startswith("#"):
                continue
            normal = _normal(line)
            if not marker.search(normal) or not _RULE.search(normal):
                continue
            if (
                exam
                and ("final" in facts.title.lower() or "期末" in facts.title)
                and ("midterm" in normal or "期中" in normal or "mid semester" in normal)
            ):
                continue
            if (
                exam
                and re.search(r"mid\s*(?:term|semester)|期中", _normal(facts.title))
                and ("final" in normal or "期末" in normal)
            ):
                continue
            if not exam:
                number = _ORDINAL.search(normal)
                if number and number[1] not in _ORDINAL.findall(_normal(facts.title)):
                    continue
            notes.setdefault(line, f"{label}摘录 · {line}")
            if len(notes) == (5 if exam else 3):
                return list(notes.values())
    return list(notes.values())
