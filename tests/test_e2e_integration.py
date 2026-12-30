"""Offline HTTP flows using real storage, queue workers, SSE and Word rendering."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from threading import Event

import httpx
import httpx2
import pytest
from docx import Document
from synthetic_pdf import make_pdf

from canvas_kb import files, paths
from canvas_kb.canvas import client as canvas_client
from canvas_kb.study import service

PDF = make_pdf([b"Demand elasticity and market equilibrium"])
VTT = b"""WEBVTT

00:00:00.000 --> 00:00:03.000
Market prices

00:00:02.000 --> 00:00:06.000
Market prices change with demand.

00:01:00.000 --> 00:02:00.000
For a given market, an increase in demand shifts the demand curve to the right.
The market clearing price moves along the existing supply curve until the quantity
of goods supplied matches the quantity demanded. Comparing this new equilibrium
with the initial one helps us understand why a steeper supply curve changes
the magnitude of the price adjustment.

00:19:55.000 --> 00:20:00.000
Closing remarks.
"""


def test_manual_to_word_without_credentials(client, monkeypatch, tmp_path):
    # Use the actual default output layout underneath an isolated student home.
    monkeypatch.delenv("CANVAS_KB_OUTPUT_DIR")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    root = tmp_path / "Canvas-KB" / "ECON"
    assert not paths.secrets_path().exists()
    course = client.post("/api/courses", json={"code": "ECON", "name": "Economics"}).json()
    assert not root.exists()
    cid = course["id"]
    opened = []
    monkeypatch.setattr(files, "system_open", opened.append)
    for kind, name, data in (("slide", "lecture.pdf", PDF), ("transcript", "lecture.vtt", VTT)):
        response = client.post(
            "/api/sources",
            data={"course_id": cid, "week": 1, "kind": kind},
            files={"file": (name, data)},
        )
        assert response.status_code == 201 and response.json()["text_status"] == "ok"
        assert client.post(
            "/api/open", json={"type": "source", "id": response.json()["id"]}
        ).is_success
        assert opened[-1].read_bytes() == data
    assert client.post("/api/open", json={"type": "course_folder", "id": cid}).is_success
    assert opened[-1] == root

    for kind, folder, markdown in (
        ("preview", "02_课前预习", "## 核心概念\n弹性与价格 [S1 p.1]"),
        ("review", "03_课后复习", "## 本周结论\n> [!exam] “invented quote” [R1 00:02:00]"),
    ):
        request = {"course_id": cid, "week": 1, "mode": "web", "kind": kind}
        created = client.post("/api/study-docs", json=request)
        assert created.status_code == 201
        doc_id = created.json()["id"]
        url = f"/api/study-docs/{doc_id}"
        bundle = client.get(url + "/bundle.md")
        assert bundle.status_code == 200 and "Demand elasticity" in bundle.text
        assert bundle.text.count("Market prices") == int(kind == "review")
        if kind == "review":
            assert "Market prices change with demand." in bundle.text
        bad = client.post(url + "/paste", json={"markdown": "# unrelated"})
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "not_a_study_doc"
        assert client.get(url).json()["status"] == "awaiting_paste"
        pasted = client.post(url + "/paste", json={"markdown": markdown})
        assert pasted.status_code == 200
        warnings = {"possible_truncation", "missing_sections"}
        if kind == "review":
            warnings |= {"low_coverage", "unverified_quote"}
        assert {item["code"] for item in pasted.json()["warnings"]} == warnings
        output = Path(pasted.json()["docx_path"])
        assert output == root / folder / f"W01_ECON_{folder[3:]}.docx"
        edited = Document(output)
        edited.add_paragraph("我的课堂批注")
        edited.save(output)
        annotated = output.read_bytes()
        revised = client.post(url + "/paste", json={"markdown": markdown + "\n【全文完】"})
        second = Path(revised.json()["docx_path"])
        assert second == output.with_stem(output.stem + "_v2")
        assert Document(second).paragraphs and output.read_bytes() == annotated
        new = client.post("/api/study-docs", json=request).json()
        status = client.get(f"/api/courses/{cid}/weeks").json()["weeks"][0][kind]
        assert status["state"] == "awaiting_paste" and status["doc_id"] == new["id"]
        assert status["ready_doc_id"] == doc_id
        assert client.post("/api/open", json={"type": "study_doc", "id": doc_id}).is_success
        assert opened[-1] == second
    assert not paths.secrets_path().exists()


def wait_for_job(client, job_id):
    async def wait():
        async with asyncio.timeout(8), client.app.state.events.subscribe() as queue:
            while job_id in client.app.state.jobs.pending:
                await queue.get()

    client.portal.call(wait)
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "succeeded", job
    return job["result"]


@pytest.mark.parametrize(("count", "listing_only"), [(4, False), (7, True)])
def test_canvas_first_sync(client, monkeypatch, count, listing_only):
    config = {"canvas_base_url": "https://campus.invalid", "canvas_token": "demo"}
    assert client.patch("/api/settings", json=config).is_success
    ids = range(1, count + 1)

    def canvas(request):
        path = request.url.path.removeprefix("/api/v1/")
        if path == "users/self":
            return httpx.Response(200, json={"id": 1})
        if path == "courses":
            assert request.url.params["enrollment_state"] == "active"
            return httpx.Response(200, json=[{"id": i, "name": f"C{i}"} for i in ids])
        assert not listing_only, path
        if path.startswith("/download/"):
            return httpx.Response(200, text=path)
        _, cid, kind = path.split("/")
        data = {
            "modules": [],
            "front_page": {},
            "folders": [],
            "files": [{"id": int(cid), "display_name": "W01.html", "url": f"/download/{cid}"}],
            "assignment_groups": [],
            "assignments": [{"id": int(cid), "name": f"Quiz {cid}"}],
        }
        return httpx.Response(200, json=data[kind])

    monkeypatch.setattr(
        canvas_client,
        "CanvasClient",
        partial(canvas_client.CanvasClient, transport=httpx.MockTransport(canvas)),
    )
    assert client.post("/api/settings/test", json={"target": "canvas"}).json()["ok"]
    sync = client.post("/api/sync", json={})
    result = wait_for_job(client, sync.json()["job_id"])
    assert result["courses_found"] == count and result["discovered_only"] is listing_only
    assert result["courses"] == result["downloaded"] == (0 if listing_only else count)
    courses = client.get("/api/courses").json()
    assert {c["canvas_id"] for c in courses} == set(ids)
    assert all(c["active"] == (not listing_only) for c in courses)
    assignments = client.get("/api/assignments").json()
    if listing_only:
        assert not assignments and not paths.output_dir().exists()
    else:
        assert {a["course_id"] for a in assignments} == {c["id"] for c in courses}
        for i in ids:
            slide = paths.output_dir() / f"C{i}/01_原始课件/W01/W01.html"
            assert slide.read_text() == f"/download/{i}"


def test_discover_only_api(client, monkeypatch):
    config = {"canvas_base_url": "https://campus.invalid", "canvas_token": "demo"}
    assert client.patch("/api/settings", json=config).is_success

    def canvas(request):
        assert request.url.path == "/api/v1/courses"
        return httpx.Response(200, json=[{"id": 7, "name": "Demo"}])

    monkeypatch.setattr(
        canvas_client,
        "CanvasClient",
        partial(canvas_client.CanvasClient, transport=httpx.MockTransport(canvas)),
    )
    sync = client.post("/api/sync", json={"discover_only": True})
    result = wait_for_job(client, sync.json()["job_id"])
    assert result["discovered_only"] and result["courses_found"] == 1
    course = client.get("/api/courses").json()[0]
    assert not course["active"] and not paths.output_dir().exists()
    upload = client.post(
        "/api/sources",
        data={"course_id": course["id"], "kind": "slide"},
        files={"file": ("Week1.html", b"notes")},
    )
    assert upload.status_code == 201
    assert (paths.output_dir() / "Demo/01_原始课件/W01/Week1.html").is_file()


def test_canvas_echo_api_and_assignments(client, tmp_path, monkeypatch):
    monkeypatch.setenv("CANVAS_KB_CANVAS_BASE_URL", "https://fallback.invalid")
    echo = tmp_path / "echo"
    config = {
        "canvas_base_url": "https://campus.invalid",
        "canvas_token": "campus-token",
        "echo_dir": str(echo),
        "calendar": {"week_one_monday": "2026-08-03"},
        "llm_base_url": "https://model.invalid/v1",
        "llm_model": "demo",
        "llm_api_key": "model-key",
        "auto_generate": False,  # This test controls the manual generation queue and SSE.
    }
    patch = client.patch("/api/settings", json=config)
    assert (
        patch.status_code == 200
        and "campus-token" not in patch.text
        and "model-key" not in patch.text
    )
    assert client.get("/api/settings").json()["canvas_base_url"] == "https://campus.invalid"
    due = (datetime.now(UTC) + timedelta(days=1)).isoformat()

    def canvas(request):
        assert request.method == "GET" and request.url.scheme == "https"
        if request.url.host == "cdn.invalid":
            assert "authorization" not in request.headers
            return httpx.Response(200, content=PDF)
        assert request.url.host == "campus.invalid"
        assert request.headers["authorization"] == "Bearer campus-token"
        path = request.url.path.removeprefix("/api/v1/")
        if path == "courses/7/files":
            return httpx.Response(403)
        if path == "/download":
            return httpx.Response(302, headers={"location": "https://cdn.invalid/signed"})
        data = {
            "users/self": {"id": 2},
            "courses": [{"id": 7, "name": "Economics", "course_code": "ECON"}],
            "courses/7/front_page": {},
            "courses/7/folders": [],
            "courses/7/assignment_groups": [],
            "courses/7/modules": [{"name": "Week 1", "items": [{"type": "File", "content_id": 8}]}],
            "files/8": {"id": 8, "display_name": "W01.pdf", "url": "/download"},
            "courses/7/assignments": [{"id": 9, "name": "Quiz", "due_at": due}],
        }
        return httpx.Response(200, json=data[path])

    monkeypatch.setattr(
        canvas_client,
        "CanvasClient",
        partial(canvas_client.CanvasClient, transport=httpx.MockTransport(canvas)),
    )
    assert client.post("/api/settings/test", json={"target": "canvas"}).json()["ok"]
    sync = client.post("/api/sync", json={})
    assert sync.status_code == 202
    result = wait_for_job(client, sync.json()["job_id"])
    cid = client.get("/api/courses").json()[0]["id"]
    assert result == {
        "discovered_only": False,
        "courses_found": 1,
        "courses": 1,
        "downloaded": 1,
        "partial": True,
        "skipped_count": 1,
        "skipped_items": [{"course_id": cid, "title": "Files", "reason": "该课未开放文件列表"}],
    }
    path = echo / "unmatched" / "W99_2026-08-03_lecture.vtt"
    path.parent.mkdir(parents=True)
    path.write_bytes(VTT)
    client.app.state.echo.stable_seconds = 0
    assert client.post("/api/echo/scan").json()["unclaimed"] == 1
    assert client.post(
        "/api/echo/claims", json={"course_id": cid, "directory": "unmatched"}
    ).json()["ok"]
    assert not client.get("/api/overview").json()["unclaimed"] and path.read_bytes() == VTT

    request = {"course_id": cid, "week": 1, "kind": "review", "mode": "web"}
    old = client.post("/api/study-docs", json=request).json()["id"]
    markdown = "## 本周结论\n需求 [R1 00:19:55]\n【全文完】"
    assert client.post(f"/api/study-docs/{old}/paste", json={"markdown": markdown}).is_success
    release = asyncio.Event()

    async def model(req):
        assert str(req.url) == "https://model.invalid/v1/chat/completions"
        assert req.headers["authorization"] == "Bearer model-key"
        prompt = json.loads(req.content)["messages"][0]["content"]
        assert "Demand elasticity" in prompt and "Closing remarks" in prompt
        await asyncio.wait_for(release.wait(), 5)
        return httpx2.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": markdown}}]}
        )

    monkeypatch.setattr(
        service,
        "DefaultAsyncHttpxClient",
        partial(service.DefaultAsyncHttpxClient, transport=httpx2.MockTransport(model)),
    )
    monkeypatch.setattr(service, "AsyncOpenAI", partial(service.AsyncOpenAI, max_retries=0))
    # TestClient buffers until EOF. Bound the real SSE endpoint after the final refresh.
    stream = client.app.state.events.stream
    subscribed = Event()

    async def bounded():
        completed = False
        async with asyncio.timeout(10), aclosing(stream()) as messages:
            async for message in messages:
                subscribed.set()
                yield message
                if completed and message.startswith("event: changed"):
                    return
                completed = '"status":"succeeded"' in message

    monkeypatch.setattr(client.app.state.events, "stream", bounded)
    with ThreadPoolExecutor(max_workers=1) as pool:
        response = pool.submit(client.get, "/api/events")
        assert subscribed.wait(3)
        queued = client.post("/api/study-docs", json={**request, "mode": "api"})
        assert queued.status_code == 202
        job_id = queued.json()["job_id"]
        new = queued.json()["id"]
        weeks = f"/api/courses/{cid}/weeks"
        state = client.get(weeks).json()["weeks"][0]["review"]
        assert (
            state["state"] == "generating"
            and state["doc_id"] == new
            and state["ready_doc_id"] == old
        )
        client.portal.call(release.set)
        ready = wait_for_job(client, job_id)
        sse = response.result(timeout=10)
    assert sse.headers["content-type"].startswith("text/event-stream")
    frames = [frame.splitlines() for frame in sse.text.strip().split("\n\n")]
    jobs = [json.loads(data[6:]) for event, data in frames if event == "event: job"]
    assert {job["id"] for job in jobs} == {job_id}
    assert jobs[0]["status"] == "queued" and jobs[-1]["status"] == "succeeded"
    assert {job["stage"] for job in jobs} >= {"reading", "writing", "checking", "rendering"}
    assert frames[-1][0] == "event: changed"
    assert json.loads(frames[-1][1][6:]) == {"scope": "study_docs", "course_id": cid}
    assert client.get(weeks).json()["weeks"][0]["review"]["ready_doc_id"] == new
    assert ready["id"] == new and Document(ready["docx_path"]).paragraphs

    (assignment,) = client.get(f"/api/assignments?course_id={cid}").json()
    assert assignment["title"] == "Quiz" and assignment["done_override"] is None
    url = f"/api/assignments/{assignment['id']}"
    for override in (True, None):
        assert (
            client.patch(url, json={"done_override": override}).json()["done_override"] is override
        )
        assert client.get("/api/overview").json()["assignments"][0]["id"] == assignment["id"]
