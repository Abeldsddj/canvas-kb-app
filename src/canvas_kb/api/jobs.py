from fastapi import APIRouter, Request
from pydantic import PositiveInt

from .. import jobs
from ..canvas.sync import sync
from ..schemas import BatchCancelRequest, BatchCancelResponse, Job, JobAccepted, SyncRequest
from ..study import auto
from .errors import ApiError

router = APIRouter(tags=["jobs"])


async def enqueue_sync(state, body: SyncRequest):
    async def runner(ctx):
        # An Echo scan may finish midway through a multi-batch Canvas download.
        # Establish the cold baseline only once that download has settled.
        echoes = set()
        state.sync_echo_courses = echoes
        try:
            result = await sync(ctx, body.course_ids, discover_only=body.discover_only)
        except Exception:
            # A failed Canvas sync cannot invalidate an independent Echo scan.
            state.sync_echo_courses = None
            if echoes:
                await auto.schedule_auto_generation(
                    state, trigger="echo", course_ids=sorted(echoes)
                )
            raise
        finally:
            state.sync_echo_courses = None
        if not result.get("discovered_only") and result.get("courses"):
            ids = ctx.synced_course_ids if ctx.synced_course_ids is not None else body.course_ids
            affected = None if ids is None else sorted(echoes.union(ids))
            await auto.schedule_auto_generation(state, trigger="sync", course_ids=affected)
        elif echoes:
            await auto.schedule_auto_generation(state, trigger="echo", course_ids=sorted(echoes))
        return result

    return await state.jobs.enqueue_sync(runner)


@router.post("/sync", response_model=JobAccepted, status_code=202)
async def start_sync(body: SyncRequest, request: Request):
    """已有同步在跑时复用同一任务。"""
    job_id = await enqueue_sync(request.app.state, body)
    return JobAccepted(job_id=job_id)


@router.post("/jobs/cancel-batch", response_model=BatchCancelResponse)
async def cancel_batch(body: BatchCancelRequest, request: Request):
    """仅取消排队或运行中的生成任务，其余编号归入 unchanged。"""
    return await request.app.state.jobs.cancel_generate_batch(body.job_ids)


@router.get("/jobs/{id}", response_model=Job)
async def get_job(id: PositiveInt):
    if (job := jobs.get_job(id)) is None:
        raise ApiError(404, "job_not_found", "任务不存在")
    return job


@router.post("/jobs/{id}/cancel", response_model=Job)
async def cancel_job(id: PositiveInt, request: Request):
    if (job := await request.app.state.jobs.cancel(id)) is None:
        raise ApiError(404, "job_not_found", "任务不存在")
    return job
