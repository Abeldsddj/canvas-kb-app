import asyncio
import json
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from canvas_kb import db, paths, settings
from canvas_kb.canvas.client import CanvasClient
from canvas_kb.canvas.sync import sync
from canvas_kb.events import EventBus
from canvas_kb.ingest.extract import cache_path
from canvas_kb.jobs import JobQueue, get_job


async def _run(handler, **options):
    client = CanvasClient(
        "https://canvas.invalid",
        "demo",
        transport=httpx.MockTransport(handler),
        sleep=lambda _: asyncio.sleep(0),
    )
    jobs = JobQueue(EventBus())
    jobs.start()
    try:
        async with asyncio.timeout(3), jobs.events.subscribe() as q:
            job_id = await jobs.enqueue_sync(lambda ctx: sync(ctx, client=client, **options))
            events = []
            while job_id in jobs.pending:
                events.append(await q.get())
            return get_job(job_id), events
    finally:
        await jobs.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("count", "options", "expected"),
    [(3, {}, 3), (4, {}, 4), (6, {}, 6), (7, {"course_ids": [2]}, 1)],
)
async def test_first_download_small_or_explicit(count, options, expected):
    db.initialize()
    requests = []

    def handle(request):
        path = request.url.path
        requests.append(path)
        if path == "/api/v1/courses":
            return httpx.Response(200, json=[{"id": i + 10, "name": "Demo"} for i in range(count)])
        return httpx.Response(200, json=[])

    job, _ = await _run(handle, **options)
    assert job.status == "succeeded" and not job.result["discovered_only"]
    assert job.result["courses"] == expected and job.result["courses_found"] == count
    assert sum(path.endswith("/assignments") for path in requests) == expected
    assert "/api/v1/courses/11/modules" in requests
    assert not paths.output_dir().exists()


@pytest.mark.asyncio
async def test_first_discovery_then_sync_only_selected_courses():
    db.initialize()
    with closing(db.connect()) as conn, conn:
        conn.execute("INSERT INTO courses(code,name,folder) VALUES('C1','Manual','original')")
    requests = []

    def handle(request):
        path = request.url.path
        requests.append(path)
        if path == "/api/v1/courses":
            return httpx.Response(200, json=[{"id": i, "name": f"C{i}"} for i in range(1, 8)])
        if path.endswith("/files"):
            return httpx.Response(200, json=[{"id": 1, "display_name": "T07.html", "url": "/data"}])
        if path == "/data":
            return httpx.Response(200, text="Notes")
        return httpx.Response(200, json=[])

    job, events = await _run(handle)
    assert job.status == "succeeded" and job.result["discovered_only"]
    assert (
        job.result["courses_found"] == 7 and job.result["courses"] == job.result["downloaded"] == 0
    )
    assert any('"scope":"courses"' in event for event in events)
    assert requests == ["/api/v1/courses"] and not paths.output_dir().exists()
    with closing(db.connect()) as conn:
        rows = conn.execute("SELECT * FROM courses ORDER BY canvas_id").fetchall()
        assert len(rows) == 7 and rows[0]["folder"] == "original"
        assert all(not row["active"] and row["last_synced_at"] is None for row in rows)

    job, _ = await _run(handle)
    assert not job.result["discovered_only"] and requests == ["/api/v1/courses"] * 2
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE courses SET active=1 WHERE canvas_id=2")
    job, _ = await _run(handle)
    assert not job.result["discovered_only"] and job.result["downloaded"] == 1
    assert requests[3:] == [
        f"/api/v1/courses/2/{kind}"
        for kind in (
            "assignment_groups",
            "assignments",
            "modules",
            "front_page",
            "files",
            "folders",
        )
    ] + ["/data"]
    assert list(paths.output_dir().iterdir()) == [paths.output_dir() / "C2"]
    assert (paths.output_dir() / "C2/01_原始课件/W07/T07.html").is_file()


@pytest.mark.asyncio
async def test_modules_pages_403_and_manual_edits():
    db.initialize()
    version = 1

    def handle(request):
        path = request.url.path.removeprefix("/api/v1/")
        data = {
            "courses": [{"id": 7, "course_code": "A", "name": "Demo"}],
            "courses/7/front_page": {},
            "courses/7/folders": [],
            "courses/7/assignment_groups": [],
            "courses/7/modules": [
                {
                    "id": 3,
                    "name": "Week 2",
                    "items": [
                        {"type": "File", "content_id": 5},
                        {"type": "ExternalTool", "title": "Tool"},
                        {"type": "Page", "page_url": "materials"},
                        {"type": "File", "content_id": 9},
                    ],
                }
            ],
            "courses/7/pages/materials": {
                "body": '<a href="/courses/7/files/6/download">Reading</a><a href="https://example.invalid/files/99">Other</a>'
            },
            "courses/7/assignments": [
                {"id": 45, "name": "Quiz", "submission": {"workflow_state": "submitted"}}
            ],
            "files/5": {
                "id": 5,
                "display_name": "W03.html",
                "url": "/data",
                "updated_at": f"2026-01-0{version}T01:00:00Z",
            },
            "files/6": {"id": 6, "display_name": "More.zip", "url": "/data"},
            "files/9": {"id": 9, "locked_for_user": True},
        }
        if path == "courses/7/files":
            return httpx.Response(403)
        if path == "/data":
            return httpx.Response(200, content=f"<p>demo {version}</p>".encode())
        return httpx.Response(200, json=data[path])

    job, events = await _run(handle)
    assert job.status == "succeeded"
    assert job.result["downloaded"] == 2 and job.result["skipped_count"] == 4
    assert any("未开放文件列表" in r["reason"] for r in job.result["skipped_items"])
    assert any('"scope":"sources"' in event for event in events)
    with closing(db.connect()) as conn, conn:
        rows = conn.execute("SELECT * FROM sources ORDER BY external_id").fetchall()
        first, second = rows
        assert first["week"] == 2 and second["week"] == 2 and second["text_status"] == "unsupported"
        assert cache_path(first["sha256"], ".html").read_text() == "[p.1]\ndemo 1"
        assert conn.execute("SELECT submission_state FROM assignments").fetchone()[0] == "submitted"
        conn.execute("UPDATE assignments SET done_override=0")
        conn.execute("UPDATE sources SET week=NULL,assigned_by='user' WHERE external_id='5'")
        original = Path(first["path"])
        original.write_bytes(b"notes")
    version = 2
    job, _ = await _run(handle)
    assert job.status == "succeeded"
    with closing(db.connect()) as conn:
        current = conn.execute("SELECT * FROM sources WHERE external_id='5'").fetchone()
        assert original.read_bytes() == b"notes" and current["week"] is None
        assert "W03_更新" in current["path"] and "未归类" in current["path"]
        assert conn.execute("SELECT done_override FROM assignments").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_401_interrupts_sibling_downloads():
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def handle(request):
        path = request.url.path
        if path == "/api/v1/courses":
            return httpx.Response(200, json=[{"id": 1, "name": "A"}])
        if path.endswith("/files"):
            return httpx.Response(
                200, json=[{"id": 1, "url": "/slow"}, {"id": 2, "url": "/unauthorized"}]
            )
        if path == "/slow":
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()
        if path == "/unauthorized":
            await started.wait()
            return httpx.Response(401)
        return httpx.Response(200, json=[])

    db.initialize()
    job, _ = await _run(handle)
    assert stopped.is_set() and job.error_code == "canvas_unauthorized"


@pytest.mark.asyncio
async def test_expired_token():
    db.initialize()
    job, _ = await _run(lambda request: httpx.Response(401))
    assert job.status == "failed" and job.error_code == "canvas_unauthorized"


@pytest.mark.asyncio
async def test_bad_downloads_and_cdn_401_are_partial_and_do_not_abort():
    db.initialize()

    def handle(request):
        path = request.url.path
        if path == "/api/v1/courses":
            return httpx.Response(200, json=[{"id": 1, "name": "A"}, {"id": 2, "name": "B"}])
        if path.endswith("1/files"):
            return httpx.Response(
                200,
                json=[
                    {"id": i, "display_name": f"{i}.html", "url": f"/d/{i}"} for i in range(1, 7)
                ],
            )
        if path.endswith("2/files"):
            return httpx.Response(200, json=[{"id": 7, "display_name": "7.html", "url": "/d/7"}])
        if path == "/d/1":
            return httpx.Response(500)
        if path == "/d/2":
            return httpx.Response(410)
        if path == "/d/3":
            raise httpx.ConnectError("offline")
        if path == "/d/4":
            return httpx.Response(302, headers={"location": "https://cdn.invalid/storage"})
        if path == "/storage":
            assert "authorization" not in request.headers
            return httpx.Response(401)
        if path.startswith("/d/"):
            return httpx.Response(200, text="<p>lecture</p>")
        return httpx.Response(200, json=[])

    job, events = await _run(handle)
    assert job.status == "succeeded" and job.result["partial"]
    updates = [
        json.loads(event.split("data: ")[1]) for event in events if event.startswith("event: job")
    ]
    listing = [e for e in updates if e["stage"] == "listing"]
    assert listing and all(e["done"] is e["total"] is None for e in listing)
    files = [e for e in updates if e["stage"] in ("downloading", "extracting")]
    assert {e["stage"] for e in files} == {"downloading", "extracting"}
    assert {e["total"] for e in files} == {7}
    done = [e["done"] for e in files]
    assert done == sorted(done) and set(done) == set(range(8))
    assert job.done == job.total == 7
    assert job.result["skipped_count"] == 4 and job.result["downloaded"] == 3
    assert {r["title"] for r in job.result["skipped_items"]} == {f"{i}.html" for i in range(1, 5)}
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT count(last_synced_at) FROM courses").fetchone()[0] == 2


def test_adopt_manual_course_and_lock_school(client, tmp_path):
    assert client.patch(
        "/api/settings", json={"canvas_base_url": "https://canvas.invalid", "canvas_token": "A"}
    ).is_success
    course = client.post("/api/courses", json={"code": "AB-123", "name": "Demo"}).json()
    cid = course["id"]
    slide = client.post(
        "/api/sources",
        files={"file": ("Week 1.html", b"<p>hello</p>")},
        data={"course_id": cid, "kind": "slide"},
    ).json()
    doc = client.post(
        "/api/study-docs", json={"course_id": cid, "week": 1, "mode": "web", "kind": "preview"}
    ).json()
    assert client.post(
        f"/api/study-docs/{doc['id']}/paste", json={"markdown": "## 核心概念\nexample"}
    ).is_success

    def handle(request):
        data = (
            [{"id": 7, "name": "Remote", "course_code": "ab 123"}]
            if request.url.path.endswith("/courses")
            else []
        )
        return httpx.Response(200, json=data)

    job, _ = client.portal.call(_run, handle)
    assert job.status == "succeeded"
    courses = client.get("/api/courses").json()
    assert len(courses) == 1 and courses[0]["id"] == cid and courses[0]["canvas_id"] == 7
    weeks = client.get(f"/api/courses/{cid}/weeks").json()["weeks"]
    assert (
        weeks[0]["sources"][0]["id"] == slide["id"]
        and weeks[0]["preview"]["ready_doc_id"] == doc["id"]
    )
    with closing(db.connect()) as conn:
        assert settings.internal(conn, "canvas_origin") == "https://canvas.invalid"
    for url in ("https://b.invalid", "https://canvas.invalid:444", None):
        blocked = client.patch("/api/settings", json={"canvas_base_url": url, "canvas_token": "B"})
        assert blocked.status_code == 422 and "学校" in blocked.text
    assert settings._load_secrets().canvas_token.get_secret_value() == "A"
    assert client.get("/api/settings").json()["canvas_base_url"] == "https://canvas.invalid"
