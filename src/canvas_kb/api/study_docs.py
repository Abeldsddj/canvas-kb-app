import asyncio
from typing import Annotated

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import PositiveInt

from ..schemas import (
    BatchStudyDocCreate,
    BatchStudyDocResponse,
    ErrorResponse,
    JobAccepted,
    OkResponse,
    PasteRequest,
    RecordingRollupGenerate,
    RecordingRollupResponse,
    StudyDoc,
    StudyDocAwaitingPaste,
    StudyDocCreate,
    StudyDocQueued,
    StudyDocReady,
)
from ..study import rollup, service
from .common import open_local_item
from .errors import ApiError

router = APIRouter(tags=["study_docs"])
CourseId = Annotated[int, Path(gt=0, le=2**63 - 1)]
ROLLUP = "/courses/{course_id}/recording-rollup"


@router.get(ROLLUP, response_model=RecordingRollupResponse)
async def get_recording_rollup(course_id: CourseId, request: Request):
    """按当前有效录音计算覆盖情况，不调用 AI。"""
    job_id = request.app.state.jobs.rollup_job(course_id)
    return await asyncio.to_thread(rollup.status, course_id, job_id)


@router.post(
    ROLLUP + "/generate",
    response_model=JobAccepted,
    status_code=202,
    responses={
        409: {"model": ErrorResponse, "description": "already_generating，已有生成任务"},
        422: {"model": ErrorResponse, "description": "参数无效或 no_transcript，无已归类字幕"},
    },
)
async def generate_recording_rollup(
    course_id: CourseId, request: Request, body: RecordingRollupGenerate | None = None
):
    """默认只处理变动周，force=true 重新蒸馏所有可读周。"""
    job = await rollup.enqueue(course_id, body.force if body else False, request.app.state)
    return JobAccepted(job_id=job)


@router.post(ROLLUP + "/open", response_model=OkResponse)
def open_recording_rollup(course_id: CourseId):
    """在本机打开最近一次成功导出的汇总 Word。"""
    return open_local_item("recording_rollup", course_id)


@router.get(ROLLUP + "/prompt", response_class=PlainTextResponse, response_model=str)
def recording_rollup_prompt(course_id: CourseId, force: bool = False):
    """网页 AI 提示词包。默认只提供变动周字幕及旧周摘要，force=true 导出全部可读周。"""
    return PlainTextResponse(rollup.prompt(course_id, force), headers={"Cache-Control": "no-store"})


@router.post(
    ROLLUP + "/paste",
    response_model=RecordingRollupResponse,
    responses={409: {"model": ErrorResponse, "description": "材料或汇总已变化，或正在生成"}},
)
async def paste_recording_rollup(course_id: CourseId, body: PasteRequest, request: Request):
    """粘贴待更新周或全量周清单及期末复习主线，复用本地缓存并导出 Word。"""
    return await rollup.paste(course_id, body.markdown, request.app.state.events)


class MarkdownResponse(PlainTextResponse):
    media_type = "text/markdown"


@router.post(
    "/study-docs",
    status_code=201,
    response_model=StudyDocAwaitingPaste,
    response_description="mode=web，等待回填",
    responses={
        202: {"model": StudyDocQueued, "description": "mode=api，已排队"},
        409: {"model": ErrorResponse, "description": "已在生成或材料缓存不可用"},
    },
)
async def create_study_doc(body: StudyDocCreate, request: Request):
    created = await service.create(body, request.app.state)
    if isinstance(created, StudyDocQueued):
        return JSONResponse(created.model_dump(mode="json"), status_code=202)
    return created


@router.post(
    "/courses/{course_id}/study-docs/batch",
    response_model=BatchStudyDocResponse,
    status_code=202,
    responses={201: {"model": BatchStudyDocResponse, "description": "网页模式，等待逐周回填"}},
)
async def create_study_docs(course_id: CourseId, body: BatchStudyDocCreate, request: Request):
    """按周升序处理，单项不可生成或重复时列入 skipped。"""
    result = await service.create_batch(course_id, body, request.app.state)
    if body.mode == "web":
        return JSONResponse(result.model_dump(mode="json"), status_code=201)
    return result


@router.get(
    "/courses/{course_id}/study-docs/bundles.zip",
    response_class=Response,
    responses={
        200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
def download_bundles(
    request: Request,
    course_id: CourseId,
    doc_ids: Annotated[
        str,
        Query(
            pattern=r"^[1-9][0-9]{0,18}(,[1-9][0-9]{0,18}){0,29}$",
            description="本课程网页文档 ID，逗号分隔，1 至 30 项",
        ),
    ],
):
    ids = [int(value) for value in doc_ids.split(",")]
    if len(request.query_params.getlist("doc_ids")) != 1 or max(ids) > 2**63 - 1:
        raise ApiError(422, "validation_error", "文档编号无效。")
    return Response(
        service.download_bundles(course_id, ids),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="course-{course_id}-bundles.zip"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/study-docs/{id}", response_model=StudyDoc)
def get_study_doc(id: PositiveInt):
    return service.get_doc(id)


@router.get("/study-docs/{id}/bundle.md", response_class=MarkdownResponse, response_model=str)
def download_bundle(id: PositiveInt):
    return MarkdownResponse(
        service.download(id),
        headers={
            "Content-Disposition": 'attachment; filename="bundle.md"',
            "Cache-Control": "no-store",
        },
    )


@router.post(
    "/study-docs/{id}/paste",
    response_model=StudyDocReady,
    responses={
        422: {"model": ErrorResponse, "description": "参数无效或 not_a_study_doc，保留原状态"}
    },
)
async def paste_study_doc(id: PositiveInt, body: PasteRequest, request: Request):
    """可重复提交修正后的 Markdown。"""
    return await service.paste(id, body.markdown, request.app.state.events)
