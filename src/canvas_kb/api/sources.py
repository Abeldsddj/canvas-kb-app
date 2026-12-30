import asyncio
import hashlib
import json
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Form, Request, UploadFile
from pydantic import PositiveInt

from .. import db, files, paths, settings
from ..canvas.client import MAX_BYTES
from ..ingest import echo
from ..ingest.extract import extract_cached
from ..ingest.week import slide_week
from ..schemas import (
    EchoClaimRequest,
    EchoScanResponse,
    OkResponse,
    Source,
    SourceKind,
    SourcePatch,
)
from ..study import auto
from .assignments import assignment, set_link
from .common import _course, _source
from .errors import ApiError

router = APIRouter(tags=["sources"])


@router.post("/sources", response_model=Source, status_code=201)
async def upload_source(
    request: Request,
    file: UploadFile,
    course_id: Annotated[PositiveInt, Form()],
    kind: Annotated[SourceKind, Form()],
    week: Annotated[PositiveInt | None, Form()] = None,
    assignment_id: Annotated[PositiveInt | None, Form()] = None,
):
    if file.size is not None and file.size > MAX_BYTES:
        raise ApiError(413, "file_too_large", "文件超过 200 MB")
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ApiError(413, "file_too_large", "文件超过 200 MB")
    if not data:
        raise ApiError(422, "empty_file", "文件为空")
    title = files.safe_name(Path((file.filename or "").replace("\\", "/")).name, extension=True)
    source = await asyncio.to_thread(_upload, data, title, course_id, kind, week, assignment_id)
    if assignment_id:
        await request.app.state.events.changed("assignments", course_id)
    await request.app.state.events.changed("sources", course_id)
    return source


def _upload(data, title, course_id, kind, week, assignment_id):
    with closing(db.connect()) as conn:
        course = _course(conn, course_id)
        if assignment_id:
            assignment(conn, assignment_id, course_id)
        config = settings.read_settings(conn)
    transcript = kind == SourceKind.TRANSCRIPT
    assigned = "user" if week or kind != SourceKind.SLIDE else "rule"
    if kind == SourceKind.SLIDE:
        week = slide_week(title, manual=week)
    elif kind == SourceKind.TASK:
        week = None
    external_id = str(uuid4())
    digest = hashlib.sha256(data).hexdigest()
    directory = (
        paths.uploads_dir() / external_id
        if transcript
        else files.material_dir(config, course["folder"], week, kind)
    )
    try:
        result = extract_cached(Path(title), digest, transcript=transcript, data=data)
    except (ValueError, OverflowError):
        raise ApiError(422, "invalid_transcript", "字幕格式或时间无效，请检查文件") from None
    with closing(db.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        placements = []
        if assignment_id:
            task = assignment(conn, assignment_id, course_id)
            placements.append(
                {
                    "via": "assignment",
                    "name": task["title"],
                    "assignment_id": assignment_id,
                    "week": None,
                }
            )
        path = files.atomic_write_bytes(directory / title, data)
        row = conn.execute(
            """INSERT INTO sources(course_id,week,kind,origin,external_id,title,path,sha256,bytes,
                    assigned_by,text_status,page_count,empty_pages,duration_s,created_at,placements)
                    VALUES(?,?,?,'upload',?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *""",
            (
                course_id,
                week,
                kind,
                external_id,
                title,
                str(path),
                digest,
                len(data),
                assigned,
                result.status,
                result.page_count,
                json.dumps(result.empty_pages),
                result.duration_s,
                datetime.now(UTC).isoformat(),
                json.dumps(placements, ensure_ascii=False),
            ),
        ).fetchone()
        if assignment_id:
            set_link(conn, assignment_id, row["id"], True)
    return _source(row)


@router.patch("/sources/{id}", response_model=Source)
async def patch_source(id: PositiveInt, body: SourcePatch, request: Request):
    """人工归类，后续自动规则保留此选择。"""
    with closing(db.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        old = conn.execute("SELECT * FROM sources WHERE id=?", (id,)).fetchone()
        if not old:
            raise ApiError(404, "source_not_found", "材料不存在")
        course_id = body.course_id if "course_id" in body.model_fields_set else old["course_id"]
        week = body.week if "week" in body.model_fields_set else old["week"]
        classify = bool(body.model_fields_set & {"course_id", "week"})
        kind = "slide" if week and old["kind"] == "task" else old["kind"]
        path = Path(old["path"])
        if classify and course_id:
            course = _course(conn, course_id)
            if kind != "transcript" and old["origin"] != "echo":
                path = files.move_material(
                    settings.read_settings(conn), path, course["folder"], week, kind
                )
        row = conn.execute(
            """UPDATE sources SET assigned_by=?,kind=?,week=?,course_id=?,path=?,excluded=coalesce(?,excluded)
                              WHERE id=? RETURNING *""",
            (
                "user" if classify else old["assigned_by"],
                kind,
                week,
                course_id,
                str(path),
                body.excluded if "excluded" in body.model_fields_set else None,
                id,
            ),
        ).fetchone()
    for changed_id in {course_id, old["course_id"]}:
        await request.app.state.events.changed("sources", changed_id)
    return _source(row)


@router.post("/echo/scan", response_model=EchoScanResponse)
async def scan_echo(request: Request):
    return await scan_and_notify(request.app.state)


async def scan_and_notify(state):
    result, changed = await state.echo.scan()
    if changed:
        courses = state.echo.changed_course_ids
        await state.events.changed("sources")
        if getattr(state, "sync_echo_courses", None) is not None:
            state.sync_echo_courses.update(courses)
        elif courses:
            await auto.schedule_auto_generation(state, trigger="echo", course_ids=courses)
    return result


@router.post("/echo/claims", response_model=OkResponse)
async def claim_echo_directory(body: EchoClaimRequest, request: Request):
    try:
        await asyncio.to_thread(echo.claim_echo_directory, body.directory, body.course_id)
    except echo.NotClaimable as exc:
        raise ApiError(422, "not_claimable", str(exc)) from None
    except LookupError:
        raise ApiError(404, "course_not_found", "课程不存在") from None
    except ValueError:
        raise ApiError(422, "invalid_directory", "请选择一级课程目录") from None
    await request.app.state.events.changed("sources")
    return OkResponse(ok=True)
