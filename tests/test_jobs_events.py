import asyncio
import json
import sqlite3

import pytest

from canvas_kb import db
from canvas_kb.events import EventBus
from canvas_kb.jobs import JobQueue, get_job


@pytest.mark.asyncio
async def test_sse_broadcast_and_heartbeat():
    bus = EventBus(0.01)
    first, second = bus.stream(), bus.stream()
    try:
        assert await anext(first) == await anext(second) == "event: ping\ndata: {}\n\n"
        await bus.changed("courses", 3)
        assert (
            await anext(first)
            == await anext(second)
            == 'event: changed\ndata: {"scope":"courses","course_id":3}\n\n'
        )
        assert "event: ping" in await anext(first)
    finally:
        await first.aclose()
        await second.aclose()


@pytest.mark.asyncio
async def test_jobs_deduplicate_serial_parallel_and_cancel():
    db.initialize()
    bus = EventBus()
    jobs = JobQueue(bus)
    sync_running = asyncio.Event()
    gen_running = asyncio.Event()
    last_running = asyncio.Event()

    async def sync(ctx):
        await ctx.progress("listing")
        sync_running.set()
        await asyncio.Event().wait()

    async def generate(ctx):
        await ctx.progress("writing", 1, 2)
        gen_running.set()
        await asyncio.Event().wait()

    async def last(ctx):
        last_running.set()
        return {"done": True}

    jobs.start()
    try:
        async with asyncio.timeout(3), bus.subscribe() as q:
            s = await jobs.enqueue_sync(sync)
            assert s == await jobs.enqueue_sync(sync)
            a = await jobs.enqueue_generate(1, generate)
            b = await jobs.enqueue_generate(2, last)
            c = await jobs.enqueue_generate(3, last)
            await sync_running.wait()
            await gen_running.wait()
            assert s == await jobs.enqueue_sync(sync)
            assert get_job(a).stage == "writing" and get_job(b).status == "queued"
            assert (await jobs.cancel(b)).status == "cancelled"
            assert not last_running.is_set()
            assert (await jobs.cancel(a)).status == "cancelled"
            await last_running.wait()
            assert (await jobs.cancel(s)).status == "cancelled"
            while True:
                event = await q.get()
                if event.startswith("event: job"):
                    data = json.loads(event.split("data: ")[1])
                    if data["id"] == c and data["status"] == "succeeded":
                        break
            assert get_job(c).result == {"done": True}
    finally:
        await jobs.close()


@pytest.mark.asyncio
async def test_unexpected_failure_is_private_and_worker_survives():
    db.initialize()
    jobs = JobQueue(EventBus())
    jobs.start()

    async def fail(ctx):
        raise RuntimeError("secret")

    async def ok(ctx):
        return {}

    try:
        async with asyncio.timeout(3), jobs.events.subscribe() as queue:
            first = await jobs.enqueue_generate(1, fail)
            second = await jobs.enqueue_generate(2, ok)
            while get_job(second).status != "succeeded":
                await queue.get()
            assert get_job(first).status == "failed"
            assert "secret" not in get_job(first).model_dump_json()
    finally:
        await jobs.close()


@pytest.mark.asyncio
async def test_finish_db_error_releases_pending_and_worker_continues(monkeypatch, caplog):
    db.initialize()
    jobs = JobQueue(EventBus())
    original = jobs._finish
    failed = asyncio.Event()

    async def broken(*args, **kwargs):
        failed.set()
        raise sqlite3.OperationalError("private database error")

    async def runner(ctx):
        return {"ok": True}

    jobs.start()
    try:
        async with asyncio.timeout(3):
            monkeypatch.setattr(jobs, "_finish", broken)
            first = await jobs.enqueue_sync(runner)
            await failed.wait()
            assert first not in jobs.pending
            assert "OperationalError" in caplog.text and "private" not in caplog.text
            monkeypatch.setattr(jobs, "_finish", original)
            async with jobs.events.subscribe() as messages:
                second = await jobs.enqueue_sync(runner)
                while second in jobs.pending:
                    await messages.get()
                assert second != first and get_job(second).status == "succeeded"
    finally:
        await jobs.close()
