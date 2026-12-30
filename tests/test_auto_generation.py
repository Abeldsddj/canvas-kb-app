"""Real serial job queue, isolated SQLite, synthetic caches and mock transports."""

import asyncio
import hashlib
import re
from contextlib import closing
from functools import partial
from threading import Event

import httpx
import pytest
from test_recording_rollup import CONFIG, SYNTHESIS, note, upload

from canvas_kb import db, paths
from canvas_kb.canvas import client as canvas_client
from canvas_kb.ingest.extract import cache_path
from canvas_kb.study import auto
from canvas_kb.study.engine import ApiEngine


@pytest.fixture
def model(monkeypatch):
    calls = []

    async def request(self, prompt):
        if "期末复习主线（跨周串联）" in prompt:
            calls.append("cross")
            return SYNTHESIS, False
        if match := re.search(r"## W(\d+)｜", prompt):
            week = int(match[1])
            calls.append(week)
            return note(week), False
        if "## 这周在讲什么" in prompt:
            section = "这周在讲什么"
        elif "## 这节课重点讲了啥" in prompt:
            section = "这节课重点讲了啥"
        elif "考试结构与老师强调" in prompt or "## 任务要求" in prompt:
            section = "基本信息"
        else:
            section = "本周概览"
        calls.append(section)
        return f"## {section}\n- 合成演示\n【全文完】", False

    monkeypatch.setattr(ApiEngine, "_request", request)
    return calls


@pytest.fixture
def course(client, model):
    for code in ("STAT1001", "STAT1002"):
        assert client.post("/api/courses", json={"code": code, "name": "Demo"}).is_success
    return client


def schedule(client, ids=None, concurrent=False):
    async def run():
        async def one():
            return await auto.schedule_auto_generation(
                client.app.state, trigger="sync", course_ids=ids
            )

        return await asyncio.gather(one(), one(), one()) if concurrent else await one()

    return client.portal.call(run)


def drain(client, *, failed_sync=False):
    async def wait():
        state = client.app.state
        async with asyncio.timeout(10), state.events.subscribe() as events:
            while state.jobs.pending:
                await events.get()

    client.portal.call(wait)
    with closing(db.connect()) as conn:
        other = [
            tuple(r) for r in conn.execute("SELECT kind,status FROM jobs WHERE status<>'succeeded'")
        ]
        assert other == ([("sync", "failed")] if failed_sync else [])


def documents():
    with closing(db.connect()) as conn:
        return [
            tuple(r)
            for r in conn.execute(
                """SELECT week,kind,assignment_id FROM study_docs WHERE course_id=1 ORDER BY id"""
            )
        ]


def assignments():
    with closing(db.connect()) as conn, conn:
        conn.executemany(
            """INSERT INTO assignments(course_id,canvas_id,title,html_url,submission_state,description)
               VALUES(1,?,?,'https://example.invalid','unsubmitted',?)""",
            [
                (1, "Lab report", "Upload a report."),
                (2, "Quiz A", ""),
                (3, "Quiz B", "Prep materials"),
                (4, "Final Exam", ""),
                (5, "Group project", ""),
            ],
        )


@pytest.mark.parametrize(
    "patch",
    [
        {**CONFIG, "auto_generate": False},
        {**CONFIG, "llm_mode": "web"},
        {"llm_model": "mock", "llm_base_url": "https://example.invalid/v1"},
        {"llm_model": "   ", "llm_base_url": "http://127.0.0.1:11434/v1"},
        {"llm_model": "mock", "llm_api_key": "   "},
        {},
    ],
)
def test_disabled_or_unconfigured_does_not_record_baseline_or_queue(course, patch, model):
    assert course.get("/api/settings").json()["auto_generate"] is True
    assert course.patch("/api/settings", json=patch).is_success
    assert course.patch("/api/settings", json={"auto_generate": "false"}).status_code == 422
    upload(course, 1, slide=True)
    assignments()
    assert schedule(course) == []
    with closing(db.connect()) as conn:
        assert not conn.execute("SELECT count(*) FROM jobs").fetchone()[0]
        assert not conn.execute(
            "SELECT * FROM settings WHERE key LIKE 'auto_generation:%'"
        ).fetchall()
    assert not model and not documents()


def test_cold_semester_then_change_old_week_and_guide_without_backfill(course, model):
    course.patch("/api/settings", json=CONFIG)
    for w in range(1, 13):
        upload(course, w, slide=True)
        upload(course, w)
    upload(course, 13, "too short")
    upload(course, 1, course_id=2, slide=True)
    assignments()
    reports = schedule(course, [1], concurrent=True)
    assert sorted(len(r[0]["job_ids"]) for r in reports) == [0, 0, 5]
    assert sum(r[0]["deferred_count"] for r in reports) == 11
    drain(course)
    expected = [(12, k, None) for k in ("preview", "review", "lecture")] + [
        (None, "guide", 1),
        (None, "guide", 4),
    ]
    assert documents() == expected
    assert len(model) == 5
    overview = course.get("/api/overview").json()
    assert any(
        w["code"] == "auto_generate_summary" and "11" in w["message"] for w in overview["warnings"]
    )
    with closing(db.connect()) as conn:
        assert not conn.execute("SELECT * FROM course_rollups").fetchall()
        assert not conn.execute("SELECT * FROM study_docs WHERE course_id=2").fetchall()
    assert not schedule(course, [1])[0]["job_ids"]
    assert len(schedule(course, [2])[0]["job_ids"]) == 2
    drain(course)

    with closing(db.connect()) as conn, conn:
        updated = hashlib.sha256(b"updated").hexdigest()
        cache_path(updated, ".html").write_text("Replaced file, same ID")
        conn.execute("UPDATE sources SET sha256=? WHERE week=3 AND kind='slide'", (updated,))
        conn.execute("UPDATE assignments SET description='New brief' WHERE id=1")
    schedule(course, [1])
    drain(course)
    expected += [(3, k, None) for k in ("preview", "review", "lecture")] + [(None, "guide", 1)]
    assert documents() == expected
    assert not schedule(course, [1])[0]["job_ids"]
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE sources SET sha256=? WHERE week=12 AND kind='slide'", (updated,))
    schedule(course, [1])
    drain(course)
    assert documents() == expected + [(12, "preview", None), (12, "review", None)]
    assert not schedule(course, [1])[0]["job_ids"]


def test_empty_and_broken_cache_do_not_take_the_first_week_slot(course):
    course.patch("/api/settings", json=CONFIG)
    assignments()
    schedule(course, [1])
    drain(course)
    assert documents() == [(None, "guide", 1), (None, "guide", 4)]
    for w in (1, 2, 3):
        upload(course, w, slide=True)
    with closing(db.connect()) as conn:
        digest = conn.execute("SELECT sha256 FROM sources WHERE week=3").fetchone()[0]
        cache_path(digest, ".html").unlink()
    assert schedule(course, [1])[0]["deferred_count"] == 1
    drain(course)
    assert documents()[-2:] == [(2, "preview", None), (2, "review", None)]
    # The live course scope grew. The actual exam has not changed.
    assert len(documents()) == 4
    assert not schedule(course, [1])[0]["job_ids"]


@pytest.mark.parametrize("failed", [True, False])
def test_echo_during_canvas_download_preserves_cold_guard(course, monkeypatch, failed):
    course.patch("/api/settings", json=CONFIG)
    started, release = Event(), asyncio.Event()

    async def sync(ctx, ids, *, discover_only):
        ctx.synced_course_ids = [1]
        started.set()
        await release.wait()
        if failed:
            raise canvas_client.CanvasError("test_error", "Synthetic failure")
        return {"courses": 1, "partial": True}

    monkeypatch.setattr("canvas_kb.api.jobs.sync", sync)
    upload(course, 1, slide=True)
    course.post("/api/sync", json={})
    assert started.wait(3)
    path = paths.echo_dir() / "STAT1001" / "W01_2026-08-03_lecture.vtt"
    path.parent.mkdir(parents=True)
    path.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:40.000\n" + "Synthetic " * 60)
    course.app.state.echo.stable_seconds = 0
    assert course.post("/api/echo/scan").json()["added"] == 1
    assert not documents()
    for w in (2, 3, 4):
        upload(course, w, slide=True)
    course.portal.call(release.set)
    drain(course, failed_sync=failed)
    assert documents() == [(4, "preview", None), (4, "review", None)]


def test_first_bulk_echo_after_canvas_does_not_unfreeze_the_semester(course, model):
    course.patch("/api/settings", json=CONFIG)
    for w in range(1, 13):
        upload(course, w, slide=True)
    schedule(course, [1])
    drain(course)
    for w in range(1, 13):
        upload(course, w)
    schedule(course, [1])
    drain(course)
    assert documents() == [(12, k, None) for k in ("preview", "review", "review", "lecture")]
    upload(course, 5, "New lecture " * 40)
    schedule(course, [1])
    drain(course)
    assert documents()[-3:] == [(5, k, None) for k in ("preview", "review", "lecture")]


def test_change_during_running_and_queued_uses_newest_material(course, monkeypatch):
    course.patch("/api/settings", json=CONFIG)
    upload(course, 1, slide=True)
    started, release = Event(), asyncio.Event()
    prompts = []

    async def pause(self, prompt):
        prompts.append(prompt)
        if len(prompts) == 1:
            started.set()
            await release.wait()
        section = "这周在讲什么" if "## 这周在讲什么" in prompt else "本周概览"
        return f"## {section}\n- 测试\n【全文完】", False

    monkeypatch.setattr(ApiEngine, "_request", pause)
    schedule(course, [1])
    assert started.wait(3)
    upload(course, 1, "Updated slides", slide=True)
    assert not schedule(course, [1])[0]["job_ids"]
    course.portal.call(release.set)
    drain(course)
    assert documents() == [(1, k, None) for k in ("preview", "review", "preview")]
    assert "Updated slides" not in prompts[0]
    assert len(prompts) == 3 and all("Updated slides" in p for p in prompts[1:])
    assert not schedule(course, [1])[0]["job_ids"]


def test_incremental_new_week_changed_transcript_and_real_rollup(course, model):
    course.patch("/api/settings", json=CONFIG)
    upload(course, 1, slide=True)
    upload(course, 1)
    schedule(course, [1])
    drain(course)
    assert documents() == [(1, k, None) for k in ("preview", "review", "lecture")]
    url = "/api/courses/1/recording-rollup"
    assert course.post(url + "/generate").status_code == 202
    drain(course)
    assert course.get(url).json()["covered_weeks"] == [1]
    model.clear()
    upload(course, 2, slide=True)
    upload(course, 2)
    reports = schedule(course, [1], concurrent=True)
    drain(course)
    assert sum(len(r[0]["job_ids"]) for r in reports) == 4
    assert documents()[-3:] == [(2, k, None) for k in ("preview", "review", "lecture")]
    assert model[-2:] == [2, "cross"] and len(model) == 5
    assert course.get(url).json()["covered_weeks"] == [1, 2]
    assert not schedule(course, [1])[0]["job_ids"]
    model.clear()
    with closing(db.connect()) as conn, conn:
        updated = hashlib.sha256(b"replacement speech").hexdigest()
        cache_path(updated, ".txt").write_text("Replacement transcript " * 25)
        conn.execute("UPDATE sources SET sha256=? WHERE week=1 AND kind='transcript'", (updated,))
    assert len(schedule(course, [1])[0]["job_ids"]) == 3
    drain(course)
    assert documents()[-2:] == [(1, "review", None), (1, "lecture", None)]
    assert model[-2:] == [1, "cross"] and len(model) == 4
    assert not course.get(url).json()["stale"]


def test_echo_scan_only_affected_courses_new_and_same_id_updates(course, model):
    course.patch("/api/settings", json=CONFIG)
    upload(course, 1, slide=True)
    upload(course, 1, slide=True, course_id=2)
    path = paths.echo_dir() / "STAT1001" / "W01_2026-08-03_lecture.vtt"
    path.parent.mkdir(parents=True)

    def write(word):
        path.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:40.000\n" + word * 60)

    write("Synthetic ")
    course.app.state.echo.stable_seconds = 0
    assert course.post("/api/echo/scan").json()["added"] == 1
    drain(course)
    assert documents() == [(1, k, None) for k in ("preview", "review", "lecture")]
    assert len(model) == 3
    write("Replacement ")
    assert course.post("/api/echo/scan").json()["added"] == 0
    drain(course)
    assert documents()[-2:] == [(1, "review", None), (1, "lecture", None)]
    assert len(model) == 5
    course.post("/api/echo/scan")
    drain(course)
    assert len(model) == 5


@pytest.mark.parametrize("partial", [True, False])
def test_api_sync_hook_uses_only_synced_courses(course, monkeypatch, model, partial):
    config = {
        "canvas_base_url": "https://campus.invalid",
        "canvas_token": "demo",
        "llm_model": "mock",
        "llm_base_url": "https://model.invalid/v1",
        "llm_api_key": "fake",
    }
    assert course.patch("/api/settings", json=config).is_success
    upload(course, 1, slide=True, course_id=2)

    def handler(request):
        path = request.url.path
        if path == "/api/v1/courses":
            return httpx.Response(200, json=[{"id": 10, "course_code": "STAT1001", "name": "Demo"}])
        if path.endswith("/files"):
            return httpx.Response(200, json=[{"id": 8, "display_name": "W01.html", "url": "/demo"}])
        if path == "/demo":
            return httpx.Response(200, text="synthetic course material")
        if path.endswith("/assignments") and partial:
            return httpx.Response(403)
        if path.endswith("/front_page"):
            return httpx.Response(200, json={})
        return httpx.Response(200, json=[])

    monkeypatch.setattr(canvas_client, "CanvasClient", partial_client(handler))
    job = course.post("/api/sync", json={}).json()["job_id"]
    drain(course)
    assert course.get(f"/api/jobs/{job}").json()["result"]["partial"] is partial
    assert documents() == [(1, "preview", None), (1, "review", None)]
    assert len(model) == 2


def partial_client(handler):
    return partial(canvas_client.CanvasClient, transport=httpx.MockTransport(handler))


def test_disable_after_queue_respects_pending_work_and_cancel_does_not_retry(course, monkeypatch):
    course.patch("/api/settings", json=CONFIG)
    upload(course, 1, slide=True)
    started = Event()

    async def pause(self, prompt):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(ApiEngine, "_request", pause)
    first, second = schedule(course, [1])[0]["job_ids"]
    assert started.wait(3)
    assert not schedule(course, [1])[0]["job_ids"]
    assert course.patch("/api/settings", json={"auto_generate": False}).is_success
    course.post(f"/api/jobs/{first}/cancel")

    async def wait():
        async with asyncio.timeout(3), course.app.state.events.subscribe() as events:
            while course.app.state.jobs.pending:
                await events.get()

    course.portal.call(wait)
    assert course.get(f"/api/jobs/{second}").json()["error_code"] == "auto_disabled"
    assert course.patch("/api/settings", json={"auto_generate": True}).is_success
    assert not schedule(course, [1])[0]["job_ids"]
