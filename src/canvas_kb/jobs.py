"""One serial consumer per job kind. Runners own their domain results."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime

from . import db
from .events import EventBus
from .schemas import BatchCancelResponse, GenerateStage, Job, JobEvent, JobKind, SyncStage

logger = logging.getLogger(__name__)


class JobError(Exception):
    """Only these curated errors may be surfaced to clients."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _now():
    return datetime.now(UTC).isoformat()


def get_job(job_id: int) -> Job | None:
    with closing(db.connect()) as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        if data["result"]:
            data["result"] = json.loads(data["result"])
        return Job(**data)


@dataclass
class JobContext:
    id: int
    events: EventBus
    synced_course_ids: list[int] | None = None

    async def checkpoint(self) -> None:
        await asyncio.sleep(0)
        if asyncio.current_task().cancelling():
            raise asyncio.CancelledError

    async def progress(
        self,
        stage: SyncStage | GenerateStage | str,
        done: int | None = None,
        total: int | None = None,
    ) -> None:
        await self.checkpoint()
        job = get_job(self.id)
        event = JobEvent(
            id=self.id,
            kind=job.kind,
            ref_id=job.ref_id,
            status="running",
            stage=stage,
            done=done,
            total=total,
        )
        with closing(db.connect()) as conn, conn:
            conn.execute(
                "UPDATE jobs SET stage=?,done=?,total=? WHERE id=?",
                (event.stage, done, total, self.id),
            )
        await self.events.publish(event)


Runner = Callable[[JobContext], Awaitable[dict[str, object] | None]]


class JobQueue:
    def __init__(self, events: EventBus):
        self.events = events
        self.queues = {kind: asyncio.Queue() for kind in JobKind}
        self.workers = []
        self.running = {}
        self._finished = {}
        self.pending = {}
        # A rollup is a generate job without a study_docs ref_id. Keep the active
        # course association until _finish, including cancellations before startup.
        self.rollups: dict[int, int] = {}
        self._rechecks: dict[int, Callable[[], Awaitable]] = {}
        self._closing = False

    def start(self):
        self.workers = [asyncio.create_task(self._worker(q)) for q in self.queues.values()]

    def recheck_after(self, job_id, callback):
        """Coalesce newer inputs arriving while a generation is in progress."""
        if job_id in self.pending and not self._closing:
            self._rechecks[job_id] = callback
            return True
        return False

    async def close(self):
        self._closing = True
        for job_id in list(self.pending):
            await self.cancel(job_id)
        for q in self.queues.values():
            q.put_nowait(None)
        await asyncio.gather(*self.workers)

    async def enqueue_generate(self, study_doc_id: int, runner: Runner) -> int:
        return await self._enqueue(JobKind.GENERATE, study_doc_id, runner)

    async def enqueue_rollup(self, course_id: int, runner: Runner) -> int | None:
        return await self._enqueue(JobKind.GENERATE, None, runner, rollup=course_id)

    def rollup_job(self, course_id: int) -> int | None:
        return next((job for job, course in self.rollups.items() if course == course_id), None)

    async def enqueue_sync(self, runner: Runner) -> int:
        for job_id, kind in self.pending.items():
            if kind == JobKind.SYNC:
                return job_id
        return await self._enqueue(JobKind.SYNC, None, runner)

    async def _enqueue(self, kind, ref, runner, *, rollup=None):
        with closing(db.connect()) as conn, conn:
            if (
                rollup is not None
                and not conn.execute(
                    """INSERT INTO course_rollups(course_id,status,updated_at) VALUES(?,'generating',?)
                   ON CONFLICT(course_id) DO UPDATE SET status='generating',error_message=NULL,
                   updated_at=excluded.updated_at WHERE course_rollups.status<>'generating'""",
                    (rollup, _now()),
                ).rowcount
            ):
                return None
            job_id = conn.execute(
                "INSERT INTO jobs(kind,ref_id,status,created_at) VALUES (?,?,'queued',?)",
                (kind, ref, _now()),
            ).lastrowid
        if rollup is not None:
            self.rollups[job_id] = rollup
        self.pending[job_id] = kind
        self.queues[kind].put_nowait((job_id, runner))
        await self._emit(job_id)
        return job_id

    async def _emit(self, job_id):
        job = get_job(job_id)
        await self.events.publish(JobEvent(**job.model_dump(include=set(JobEvent.model_fields))))

    async def cancel(self, job_id: int) -> Job | None:
        if task := self.running.get(job_id):
            if not task.done():
                task.cancel()
            await asyncio.shield(self._finished[job_id])
        elif job_id in self.pending:
            await self._finish(job_id, "cancelled")
        return get_job(job_id)

    async def cancel_generate_batch(self, job_ids: list[int]) -> BatchCancelResponse:
        ids = list(dict.fromkeys(job_ids))
        cancelled = set()
        # Remove queued work before waiting for a running job's publication barrier.
        for job_id in sorted(ids, key=self.running.__contains__):
            if self.pending.get(job_id) == JobKind.GENERATE:
                job = await self.cancel(job_id)
                if job and job.status == "cancelled":
                    cancelled.add(job_id)
        return BatchCancelResponse(
            cancelled=[i for i in ids if i in cancelled],
            unchanged=[i for i in ids if i not in cancelled],
        )

    async def _finish(self, job_id, status, result=None, error=None):
        job = get_job(job_id)
        course = self.rollups.get(job_id)
        payload = json.dumps(result, ensure_ascii=False) if result is not None else None
        with closing(db.connect()) as conn, conn:
            conn.execute(
                """UPDATE jobs SET status=?,result=?,error_code=?,error_message=?,finished_at=?
                            WHERE id=?""",
                (
                    status,
                    payload,
                    error.code if error else None,
                    error.message if error else None,
                    _now(),
                    job_id,
                ),
            )
            if course is not None:
                if status != "succeeded":
                    conn.execute(
                        """UPDATE course_rollups SET status='failed',error_message=?,updated_at=?
                           WHERE course_id=? AND status='generating'""",
                        (error.message if error else "生成已取消。", _now(), course),
                    )
            elif job.kind == JobKind.GENERATE:
                doc = conn.execute(
                    "SELECT course_id FROM study_docs WHERE id=?", (job.ref_id,)
                ).fetchone()
                if doc:
                    course = doc[0]
                if status != "succeeded":
                    conn.execute(
                        """UPDATE study_docs SET status='failed',error_code=?,finished_at=?
                                    WHERE id=? AND status IN ('queued','running')""",
                        (error.code if error else "cancelled", _now(), job.ref_id),
                    )
        rollup = self.rollups.pop(job_id, None)
        recheck = self._rechecks.pop(job_id, None)
        if recheck and not self._closing and (
            status == "succeeded" or (error and error.code == "materials_changed")
        ):
            await recheck()
        self.pending.pop(job_id, None)
        await self._emit(job_id)
        if job.kind == JobKind.GENERATE:
            await self.events.changed("recording_rollup" if rollup else "study_docs", course)

    async def _worker(self, queue):
        while item := await queue.get():
            job_id, runner = item
            if job_id not in self.pending:
                continue
            self._finished[job_id] = asyncio.get_running_loop().create_future()
            try:
                await self._run(job_id, runner)
            except Exception as exc:  # noqa: BLE001 - isolate jobs without logging sensitive inputs
                # A failing database must not kill the serial consumer. Never log
                # provider text, request bodies or credentials.
                logger.error("任务 %s 状态写入失败 (%s)", job_id, type(exc).__name__)
            finally:
                self.pending.pop(job_id, None)
                self.rollups.pop(job_id, None)
                self.running.pop(job_id, None)
                self._finished.pop(job_id).set_result(None)

    async def _run(self, job_id, runner):
        try:
            with closing(db.connect()) as conn, conn:
                conn.execute("UPDATE jobs SET status='running' WHERE id=?", (job_id,))
            await self._emit(job_id)
            if job_id not in self.pending:
                return
            self.running[job_id] = asyncio.ensure_future(runner(JobContext(job_id, self.events)))
            result = await self.running[job_id]
        except asyncio.CancelledError:
            await self._finish(job_id, "cancelled")
        except JobError as exc:
            await self._finish(job_id, "failed", error=exc)
        except Exception as exc:  # noqa: BLE001 - isolate jobs without logging sensitive inputs
            logger.error("任务 %s 执行失败 (%s)", job_id, type(exc).__name__)
            await self._finish(
                job_id, "failed", error=JobError("job_failed", "任务失败，请检查配置并重试")
            )
        else:
            await self._finish(job_id, "succeeded", result)
