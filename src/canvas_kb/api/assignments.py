import json
from contextlib import closing

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import PositiveInt

from .. import db
from ..canvas.materials import suggest
from ..schemas import (
    Assignment,
    AssignmentDetail,
    AssignmentItem,
    AssignmentPatch,
    ErrorResponse,
    GuideRequest,
    OkResponse,
    StudyDocAwaitingPaste,
    StudyDocQueued,
    StudyDocReady,
    WeekDoc,
)
from ..study import guide, scope, service
from .common import _source
from .errors import ApiError

router = APIRouter(prefix="/assignments", tags=["assignments"])


def assignment(conn, id, course_id=None):
    row = conn.execute("SELECT * FROM assignments WHERE id=? AND missing=0", (id,)).fetchone()
    if not row:
        raise ApiError(404, "assignment_not_found", "作业不存在")
    if course_id is not None and row["course_id"] != course_id:
        raise ApiError(422, "course_mismatch", "材料和作业必须属于同一门课")
    return row


def _guide(conn, row, facts):
    docs = conn.execute(
        """SELECT id,status,sources,finished_at FROM study_docs
           WHERE assignment_id=? AND kind='guide' ORDER BY id DESC""",
        (row["id"],),
    ).fetchall()
    linked = service.guide_materials(conn, row, facts)
    brief = facts.scope_guide is not None or facts.has_brief or any(not s["unread"] for s in linked)
    state = "available" if brief else "blocked"
    ready = max(
        (d for d in docs if d["status"] == "ready"),
        key=lambda d: (d["finished_at"] or "", d["id"]),
        default=None,
    )
    stale = False
    if docs:
        latest = docs[0]
        state = "generating" if latest["status"] in ("running", "queued") else latest["status"]
        current = ready if state == "failed" and ready else latest
        stale = guide.materials_changed(json.loads(current["sources"]), facts, linked)
    return WeekDoc(
        state=state,
        doc_id=docs[0]["id"] if docs else None,
        ready_doc_id=ready["id"] if ready else None,
        stale=stale,
        blocked_reason=None if brief else "no_brief",
    )


def assignment_item(conn, row, *, sources=None) -> AssignmentItem:
    """Project the public fields only. Canvas stores list fields as JSON text."""
    facts = guide.facts_for(conn, row)
    if sources is None:
        sources = [
            _source(source)
            for source in conn.execute(
                """SELECT s.* FROM assignment_sources l JOIN sources s ON s.id=l.source_id
                   WHERE l.assignment_id=? AND l.linked=1 AND s.course_id=? ORDER BY s.id""",
                (row["id"], row["course_id"]),
            )
        ]
    return AssignmentItem(
        week=scope.assignment_week(conn, row),
        assessment_kind=facts.assessment_kind,
        scope_guide=facts.scope_guide,
        module_name=row["module_name"],
        sources=sources,
        rubric=facts.rubric,
        group=facts.group,
        group_name=row["group_name"],
        group_weight=row["group_weight"],
        guide=_guide(conn, row, facts),
        **{key: row[key] for key in Assignment.model_fields},
        submission_types=facts.submission_types,
        offline=facts.offline,
        omit_from_final_grade=row["omit_from_final_grade"],
    )


@router.get("", response_model=list[AssignmentItem])
def list_assignments(course_id: PositiveInt | None = None):
    with closing(db.connect()) as conn:
        return [
            assignment_item(conn, row)
            for row in conn.execute(
                """SELECT * FROM assignments WHERE
                missing=0 AND (? IS NULL OR course_id=?) ORDER BY due_at IS NULL, julianday(due_at),id""",
                (course_id, course_id),
            )
        ]


@router.patch("/{id}", response_model=AssignmentItem)
async def patch_assignment(id: PositiveInt, body: AssignmentPatch, request: Request):
    with closing(db.connect()) as conn, conn:
        row = conn.execute(
            "UPDATE assignments SET done_override=? WHERE id=? AND missing=0 RETURNING *",
            (body.done_override, id),
        ).fetchone()
        if not row:
            raise ApiError(404, "assignment_not_found", "作业不存在")
        item = assignment_item(conn, row)
    await request.app.state.events.changed("assignments", item.course_id)
    return item


@router.get("/{id}", response_model=AssignmentDetail)
def get_assignment(id: PositiveInt):
    with closing(db.connect()) as conn:
        conn.execute("BEGIN")
        row = assignment(conn, id)
        assignments = conn.execute(
            "SELECT id,title FROM assignments WHERE course_id=? AND missing=0", (row["course_id"],)
        ).fetchall()
        sources, suggestions = [], []
        for source in conn.execute(
            """SELECT s.*, l.linked, l.assigned_by AS link_owner FROM sources s LEFT JOIN assignment_sources l
               ON l.source_id=s.id AND l.assignment_id=? WHERE s.course_id=? ORDER BY s.id""",
            (id, row["course_id"]),
        ):
            if source["linked"]:
                sources.append(_source(source))
            elif (
                (source["linked"] is None or source["link_owner"] == "rule")
                and source["kind"] != "transcript"
                and not source["missing"]
                and suggest(source, json.loads(source["placements"]), id, assignments)
            ):
                suggestions.append(_source(source))
        return AssignmentDetail(
            **assignment_item(conn, row, sources=sources).model_dump(),
            description=row["description"],
            allowed_extensions=json.loads(row["allowed_extensions"]),
            suggestions=suggestions,
        )


def set_link(conn, id, source_id, linked):
    conn.execute(
        """INSERT INTO assignment_sources(assignment_id,source_id,linked,assigned_by)
           VALUES(?,?,?,'user') ON CONFLICT(assignment_id,source_id)
           DO UPDATE SET linked=excluded.linked,assigned_by='user'""",
        (id, source_id, linked),
    )


async def _link(request, id, source_id, linked):
    with closing(db.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = assignment(conn, id)
        source = conn.execute("SELECT course_id FROM sources WHERE id=?", (source_id,)).fetchone()
        if not source:
            raise ApiError(404, "source_not_found", "材料不存在")
        if source["course_id"] != row["course_id"]:
            raise ApiError(422, "course_mismatch", "材料和作业必须属于同一门课")
        set_link(conn, id, source_id, linked)
    await request.app.state.events.changed("assignments", row["course_id"])
    return OkResponse(ok=True)


@router.put("/{id}/sources/{source_id}", response_model=OkResponse)
async def link_source(id: PositiveInt, source_id: PositiveInt, request: Request):
    return await _link(request, id, source_id, True)


@router.delete("/{id}/sources/{source_id}", response_model=OkResponse)
async def unlink_source(id: PositiveInt, source_id: PositiveInt, request: Request):
    return await _link(request, id, source_id, False)


@router.post(
    "/{id}/guide",
    status_code=201,
    response_model=StudyDocAwaitingPaste,
    response_description="mode=web，等待回填",
    responses={
        200: {"model": StudyDocReady, "description": "无独立题干的测验，本地直接导出 Word"},
        202: {"model": StudyDocQueued, "description": "mode=api，已排队"},
        409: {"model": ErrorResponse, "description": "已在生成或材料缓存不可用"},
        422: {"model": ErrorResponse, "description": "参数无效或 no_brief"},
    },
)
async def create_guide(id: PositiveInt, body: GuideRequest, request: Request):
    created = await service.create_guide(id, body.mode, request.app.state)
    if isinstance(created, StudyDocReady):
        return JSONResponse(created.model_dump(mode="json"), status_code=200)
    if isinstance(created, StudyDocQueued):
        return JSONResponse(created.model_dump(mode="json"), status_code=202)
    return created
