import json
from collections import defaultdict
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Request
from pydantic import PositiveInt

from .. import db, files, settings
from ..ingest.week import module_week, monday, teaching_week
from ..schemas import (
    Course,
    CourseCreate,
    CourseModuleGroup,
    CoursePatch,
    CourseRef,
    CourseWeek,
    CourseWeeksResponse,
    OverviewCourse,
    OverviewResponse,
    SourceSummary,
    WeekDoc,
)
from ..study import auto
from ..study.service import material_for, select_materials, weekly_stale
from .assignments import assignment_item
from .common import _course, _model

router = APIRouter(tags=["courses"])


@router.get("/courses", response_model=list[Course])
async def list_courses():
    with closing(db.connect()) as conn:
        return [_model(Course, r) for r in conn.execute("SELECT * FROM courses ORDER BY id")]


@router.post("/courses", response_model=Course, status_code=201)
async def create_course(body: CourseCreate, request: Request):
    with closing(db.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        folder = files.new_folder(conn, body.code)
        row = conn.execute(
            "INSERT INTO courses(code,name,folder) VALUES(?,?,?) RETURNING *",
            (body.code, body.name, folder),
        ).fetchone()
    await request.app.state.events.changed("courses", row["id"])
    return _model(Course, row)


@router.patch("/courses/{id}", response_model=Course)
async def patch_course(id: PositiveInt, body: CoursePatch, request: Request):
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE courses SET active=? WHERE id=?", (body.active, id))
        course = _course(conn, id)
    await request.app.state.events.changed("courses", id)
    return _model(Course, course)


@router.get("/overview", response_model=OverviewResponse)
def get_overview():
    today = date.today()
    with closing(db.connect()) as conn:
        conn.execute("BEGIN")
        config = settings.read_settings(conn)
        calendar_week = teaching_week(today, config.calendar, recording=False)
        courses = []
        for row in conn.execute("SELECT * FROM courses WHERE active=1 ORDER BY id"):
            # Read only the focus week's caches, even for a course with years of history.
            weeks = {
                r[0]
                for r in conn.execute(
                    """SELECT week FROM sources WHERE course_id=? AND week IS NOT NULL
                   AND kind IN ('slide','transcript')
                   UNION SELECT week FROM study_docs WHERE course_id=? AND week IS NOT NULL""",
                    (row["id"], row["id"]),
                )
            }
            last = max(weeks, default=None)
            focus = calendar_week if calendar_week in weeks else last
            info = _weeks(conn, row["id"], only=focus)[0] if focus is not None else None
            sources = info.sources if info else []
            courses.append(
                OverviewCourse(
                    course=_model(CourseRef, row),
                    focus_week=focus,
                    week_count=len(weeks),
                    max_week=last,
                    slide_count=sum(s.kind == "slide" for s in sources),
                    transcript_count=sum(s.kind == "transcript" for s in sources),
                    preview=info.preview if info else _state("preview", [], []),
                    review=info.review if info else _state("review", [], []),
                    lecture=info.lecture if info else _state("lecture", [], []),
                )
            )
        focuses = {c.focus_week for c in courses if c.focus_week is not None}
        current = calendar_week in focuses
        week = calendar_week if current else max(focuses, default=None)
        start = monday(today, recording=False) if current else None
        unclaimed = conn.execute("""SELECT substr(external_id,1,instr(external_id,'/')-1) AS directory,
                    count(*) AS count FROM sources WHERE origin='echo' AND course_id IS NULL
                    GROUP BY directory ORDER BY directory""")
        now = datetime.now(UTC)
        assignments = conn.execute(
            """SELECT a.* FROM assignments a JOIN courses c ON a.course_id=c.id
                    WHERE c.active=1 AND julianday(a.due_at) BETWEEN julianday(?) AND julianday(?)
                    AND a.missing=0
                    ORDER BY julianday(a.due_at),a.id""",
            (now.isoformat(), (now + timedelta(days=7)).isoformat()),
        )
        warnings = []
        for item in courses:
            if count := auto.deferred_count(conn, item.course.id):
                warnings.append(
                    {
                        "code": "auto_generate_summary",
                        "message": f"{item.course.code} 首次自动生成仅处理最新一周，另有 {count} 个历史周可按需补齐。",
                    }
                )
        if not files.echo_root(config).is_dir():
            warnings.append(
                {"code": "echo_dir_missing", "message": "未找到 Echo 字幕目录，请在设置中选择"}
            )
        expires = settings.secret_status().canvas_token.expires_on
        if expires and (expires - today).days <= 14:
            warnings.append(
                {
                    "code": "canvas_token_expiring",
                    "message": f"Canvas 令牌到期日为 {expires}，请更新",
                }
            )
        return OverviewResponse(
            week=week,
            week_start=start,
            week_end=start + timedelta(days=6) if start else None,
            last_synced_at=conn.execute("SELECT max(last_synced_at) FROM courses").fetchone()[0],
            courses=courses,
            assignments=[assignment_item(conn, a) for a in assignments],
            unclaimed=[dict(u) for u in unclaimed],
            warnings=warnings,
        )


@router.get("/courses/{id}/weeks", response_model=CourseWeeksResponse)
def get_course_weeks(id: PositiveInt):
    with closing(db.connect()) as conn:
        conn.execute("BEGIN")
        return CourseWeeksResponse(
            course=_model(CourseRef, _course(conn, id)),
            weeks=_weeks(conn, id),
            module_groups=_module_groups(conn, id),
        )


def _group(placements):
    for place in placements:
        if place["via"] != "module" or not place.get("name"):
            continue
        if not place.get("week") and module_week(place["name"]) is None:
            name = place["name"]
            position = place.get("position")
            return (
                (0, position if position is not None else float("inf")),
                f"module:{name}",
                name,
                "module",
            )
    uses = {place["via"] for place in placements}
    if "assignment" in uses:
        return (1, 0), "assignment", "作业相关资料", "assignment"
    if "page" in uses:
        return (2, 0), "page", "课程首页资料", "page"
    return (3, 0), "unsorted", "未归类", "unsorted"


def _module_groups(conn, course_id):
    groups = {}
    order = {}
    for row in conn.execute(
        "SELECT * FROM sources WHERE course_id=? AND week IS NULL ORDER BY id", (course_id,)
    ):
        rank, key, name, kind = _group(json.loads(row["placements"]))
        if key not in groups:
            groups[key] = CourseModuleGroup(key=key, name=name, kind=kind, sources=[])
            order[key] = rank
        summary = _model(SourceSummary, {**row, "empty_pages": json.loads(row["empty_pages"])})
        groups[key].sources.append(summary)
    return [groups[key] for key in sorted(groups, key=order.get)]


def _state(kind, materials, docs):
    usable, reason = select_materials(kind, materials)
    state = "blocked" if reason else "available"
    doc_id, stale = None, False
    ready = max(
        (d for d in docs if d["status"] == "ready"),
        key=lambda d: (d["finished_at"] or "", d["id"]),
        default=None,
    )
    if docs:
        latest = docs[0]
        state = "generating" if latest["status"] in ("queued", "running") else latest["status"]
        doc_id = latest["id"]
        current = ready if state == "failed" and ready else latest
        stale = weekly_stale(kind, current, usable)
    return WeekDoc(
        state=state,
        doc_id=doc_id,
        ready_doc_id=ready["id"] if ready else None,
        stale=stale,
        blocked_reason=reason,
    )


def _weeks(conn, course_id, *, only=None):
    sources, docs = defaultdict(list), defaultdict(list)
    chars = defaultdict(int)
    weeks = set()
    clause = " AND week=?" if only is not None else " AND week IS NOT NULL"
    params = (course_id, only) if only is not None else (course_id,)
    for row in conn.execute(
        "SELECT * FROM sources WHERE course_id=? AND kind IN ('slide','transcript')"
        + clause
        + " ORDER BY id",
        params,
    ):
        item = dict(row)
        item["empty_pages"] = json.loads(item["empty_pages"])
        material = material_for(item)
        chars[row["week"], row["kind"]] += material.chars
        sources[row["week"]].append(material)
        weeks.add(row["week"])
    for row in conn.execute(
        """SELECT id,week,kind,sources,status,created_at,finished_at FROM study_docs
                WHERE course_id=?"""
        + clause
        + " ORDER BY id DESC",
        params,
    ):
        docs[row["week"], row["kind"]].append(row)
        weeks.add(row["week"])
    return [
        CourseWeek(
            week=w,
            slide_chars=chars[w, "slide"],
            transcript_chars=chars[w, "transcript"],
            sources=[_model(SourceSummary, m.row) for m in sources[w]],
            preview=_state("preview", sources[w], docs[w, "preview"]),
            review=_state("review", sources[w], docs[w, "review"]),
            lecture=_state("lecture", sources[w], docs[w, "lecture"]),
        )
        for w in sorted(weeks)
    ]
