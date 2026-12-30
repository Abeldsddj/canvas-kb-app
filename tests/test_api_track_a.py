import asyncio
import json
from contextlib import aclosing, closing
from datetime import UTC, date, datetime, timedelta

import httpx
from fastapi.testclient import TestClient

from canvas_kb import db, files, paths
from canvas_kb.api import jobs
from canvas_kb.app import app, create_app


def course(client, code="DEMO"):
    response = client.post("/api/courses", json={"code": code, "name": "Demo"})
    assert response.status_code == 201
    return response.json()["id"]


def upload(client, course_id, name, data, **kwargs):
    response = client.post(
        "/api/sources", files={"file": (name, data)}, data={"course_id": course_id, **kwargs}
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_configuration_and_both_connection_tests(client, monkeypatch):
    assert client.get("/api/settings").json()["output_dir"] == str(paths.output_dir())
    for target in ("canvas", "llm"):
        assert not client.post("/api/settings/test", json={"target": target}).json()["ok"]
    monkeypatch.setenv("CANVAS_KB_CANVAS_BASE_URL", "https://canvas.invalid")
    settings = client.patch(
        "/api/settings",
        json={
            "llm_base_url": "https://mock.invalid/v1",
            "canvas_token": "synthetic-token",
            "llm_api_key": "synthetic-key",
            "canvas_token_expires_on": str(date.today()),
        },
    )
    assert settings.json()["canvas_token"]["configured"] and "synthetic" not in settings.text
    assert "canvas_token_expiring" in client.get("/api/overview").text

    async def send(self, request, **kwargs):
        canvas = request.url.host == "canvas.invalid"
        assert request.url.path == ("/api/v1/users/self" if canvas else "/v1/models")
        assert request.headers["authorization"] == "Bearer synthetic-" + (
            "token" if canvas else "key"
        )
        return httpx.Response(200, json={"data": []}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    for target in ("canvas", "llm"):
        assert client.post("/api/settings/test", json={"target": target}).json()["ok"]
    assert not client.patch("/api/settings", json={"canvas_token": None}).json()["canvas_token"][
        "configured"
    ]


def test_upload_reclassify_open_and_stale(client, monkeypatch):
    a, b = course(client), course(client, "B")
    assert len(client.get("/api/courses").json()) == 2
    assert not client.patch(f"/api/courses/{b}", json={"active": False}).json()["active"]
    assert len(client.get("/api/overview").json()["courses"]) == 1
    slide = upload(client, a, "Week 1.html", b"<p>hello</p>", kind="slide")
    assert slide["week"] == 1 and slide["text_status"] == "ok"
    url = f"/api/courses/{a}/weeks"
    week = client.get(url).json()["weeks"][0]
    assert (
        week["preview"]["state"] == "available"
        and week["review"]["state"] == "available"
        and week["lecture"]["blocked_reason"] == "no_transcript"
    )
    with closing(db.connect()) as conn, conn:
        row = conn.execute("SELECT * FROM sources").fetchone()
        snapshot = json.dumps([{"id": slide["id"], "label": "S1", "sha256": row["sha256"]}])
        conn.execute(
            """INSERT INTO study_docs(course_id,week,kind,mode,status,sources,prompt_version,created_at)
                    VALUES(?,1,'preview','web','ready',?,'v1',?)""",
            (a, snapshot, datetime.now(UTC).isoformat()),
        )
    short = upload(client, a, "short.txt", b"x" * 299, kind="transcript", week="1")
    assert short["text_status"] == "no_text"
    assert client.get(url).json()["weeks"][0]["lecture"]["blocked_reason"] == "no_transcript"
    transcript = upload(client, a, "demo.txt", b"x" * 300, kind="transcript", week="1")
    assert transcript["duration_s"] is None
    week = client.get(url).json()["weeks"][0]
    assert week["review"]["state"] == week["lecture"]["state"] == "available"
    assert not week["preview"]["stale"]
    opened = []
    monkeypatch.setattr(files, "system_open", opened.append)
    for kind, item in [("source", slide["id"]), ("source", transcript["id"]), ("course_folder", a)]:
        assert client.post("/api/open", json={"type": kind, "id": item}).json()["ok"]
    assert (
        opened[1].is_relative_to(paths.uploads_dir()) and opened[2] == paths.output_dir() / "DEMO"
    )
    patch = client.patch(f"/api/sources/{slide['id']}", json={"course_id": b, "week": None}).json()
    assert patch["assigned_by"] == "user" and patch["week"] is None
    assert (
        not opened[0].exists()
        and (paths.slides_dir(paths.output_dir() / "B", None) / "Week 1.html").is_file()
    )
    week = client.get(url).json()["weeks"][0]
    assert week["preview"]["stale"] and week["preview"]["doc_id"] == 1
    assert (
        client.post(
            "/api/sources",
            files={"file": ("bad.srt", b"empty")},
            data={"course_id": a, "kind": "transcript"},
        ).status_code
        == 422
    )


def test_echo_claim_overview_and_assignments(client, tmp_path):
    a = course(client)
    root = tmp_path / "echo"
    folder = root / "unknown"
    folder.mkdir(parents=True)
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    assert client.patch(
        "/api/settings", json={"echo_dir": str(root), "calendar": {"week_one_monday": str(monday)}}
    ).is_success
    app.state.echo.stable_seconds = 0
    path = folder / f"W00_{monday}_title.vtt"
    path.write_bytes(b"WEBVTT\n\n00:00.000 --> 00:01.000\nHi")
    assert client.post("/api/echo/scan").json()["unclaimed"] == 1
    assert client.get("/api/overview").json()["unclaimed"] == [{"directory": "unknown", "count": 1}]
    assert client.post("/api/echo/claims", json={"directory": "unknown", "course_id": a}).json()[
        "ok"
    ]
    assert (
        client.post("/api/echo/claims", json={"directory": "..", "course_id": a}).status_code == 422
    )
    due = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    with closing(db.connect()) as conn, conn:
        conn.execute(
            """INSERT INTO assignments(course_id,canvas_id,title,due_at,html_url,submission_state)
                    VALUES(?,3,'Quiz',?,'https://canvas.invalid','unsubmitted')""",
            (a, due),
        )
    overview = client.get("/api/overview").json()
    assert overview["week"] == 1 and overview["courses"][0]["transcript_count"] == 1
    assert len(overview["assignments"]) == 1 and not overview["unclaimed"]
    item = client.get(f"/api/assignments?course_id={a}").json()[0]
    assert client.patch(f"/api/assignments/{item['id']}", json={"done_override": True}).json()[
        "done_override"
    ]
    assert client.get("/api/overview").json()["assignments"][0]["id"] == item["id"]
    assert (
        client.patch(f"/api/assignments/{item['id']}", json={"done_override": None}).json()[
            "done_override"
        ]
        is None
    )


def test_assignment_weeks_and_course_filter_do_not_create_weeks(client):
    a, b = course(client), course(client, "B")
    due = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    monday = date.today() - timedelta(days=date.today().weekday())
    assert client.patch(
        "/api/settings", json={"calendar": {"week_one_monday": str(monday)}}
    ).is_success
    with closing(db.connect()) as conn, conn:
        conn.executemany(
            """INSERT INTO assignments(course_id,canvas_id,title,module_name,due_at,points,
                   html_url,submission_state,group_weight,rubric)
               VALUES(?,?,?,?,?,10,'https://canvas.invalid','unsubmitted',25,'[{"points":10}]')""",
            [
                (a, 1, "Week 3 Quiz", "Week 5", None),
                (a, 2, "W04 Lab", "Assessments", None),
                (a, 3, "Report", None, None),
                (a, 4, "Lecture 2", "Week 8 (Non-teaching)", due),
                (a, 5, "Week 2-3 Project", None, None),
                (b, 1, "Exam", None, None),
            ],
        )
    slide = upload(client, a, "W02.html", b"<p>Slides</p>", kind="slide")
    other = upload(client, a, "Other.html", b"<p>Notes</p>", kind="slide", week=2)
    brief = upload(client, a, "Brief.html", b"<p>Brief</p>", kind="task")
    for aid in (1, 2, 3):
        assert client.put(f"/api/assignments/{aid}/sources/{slide['id']}").is_success
    for source in (other, brief):
        assert client.put(f"/api/assignments/3/sources/{source['id']}").is_success

    url = f"/api/assignments?course_id={a}"
    items = {item["canvas_id"]: item for item in client.get(url).json()}
    assert {key: item["week"] for key, item in items.items()} == {
        1: 5,
        2: 4,
        3: 2,
        4: None,
        5: None,
    }
    assert all(item["course_id"] == a for item in items.values())
    assert len(client.get("/api/assignments").json()) == 6
    assert len(client.get(f"/api/assignments?course_id={b}").json()) == 1
    assert [w["week"] for w in client.get(f"/api/courses/{a}/weeks").json()["weeks"]] == [2]
    assert items[3]["sources"] == [slide, other, brief]
    assert items[3]["rubric"] == [{"points": 10}]
    assert items[3]["guide"]["state"] == "available"
    assert items[3]["points"] == 10 and items[3]["group_weight"] == 25
    assert items[4]["due_at"] and items[4]["html_url"] == "https://canvas.invalid"
    assert client.get("/api/overview").json()["assignments"] == [items[4]]
    detail = client.get("/api/assignments/3").json()
    assert {k: detail[k] for k in items[3]} == items[3]

    assert client.patch(f"/api/sources/{other['id']}", json={"week": 3}).is_success
    assert client.get("/api/assignments/3").json()["week"] is None
    assert client.delete(f"/api/assignments/3/sources/{other['id']}").is_success
    assert client.get("/api/assignments/3").json()["week"] == 2
    assert client.patch(f"/api/sources/{slide['id']}", json={"course_id": b}).is_success
    assert client.get("/api/assignments/3").json()["week"] is None
    assert client.get("/api/assignments/3").json()["sources"] == [brief]


def test_task_attachment_needs_an_independent_teaching_week(client):
    a = course(client)
    with closing(db.connect()) as conn, conn:
        conn.execute(
            """INSERT INTO assignments(course_id,canvas_id,title,html_url,submission_state)
               VALUES(?,12,'Exam','https://canvas.invalid','unsubmitted')""",
            (a,),
        )
        conn.execute(
            """INSERT INTO sources(course_id,week,kind,origin,external_id,title,path,sha256,bytes,created_at)
               VALUES(?,9,'task','canvas','12','Exam','exam.pdf','hash',123,'created')""",
            (a,),
        )
        conn.execute("INSERT INTO assignment_sources(assignment_id,source_id) VALUES(1,1)")
    assert client.get("/api/assignments").json()[0]["week"] is None
    assert client.get(f"/api/courses/{a}/weeks").json()["weeks"] == []
    assert client.get("/api/overview").json()["courses"][0]["week_count"] == 0
    with closing(db.connect()) as conn, conn:
        conn.execute(
            """INSERT INTO study_docs(course_id,week,kind,mode,status,sources,prompt_version,created_at)
               VALUES(?,9,'preview','web','ready','[]','v1','created')""",
            (a,),
        )
    assert client.get("/api/assignments").json()[0]["week"] == 9
    assert [w["week"] for w in client.get(f"/api/courses/{a}/weeks").json()["weeks"]] == [9]


def test_sync_cancel(client, monkeypatch):
    async def runner(ctx, ids, *, discover_only):
        assert discover_only is False
        await ctx.progress("listing")
        await asyncio.Event().wait()

    monkeypatch.setattr(jobs, "sync", runner)
    job = client.post("/api/sync", json={}).json()["job_id"]
    assert client.post("/api/sync", json={}).json()["job_id"] == job
    url = f"/api/jobs/{job}"
    assert client.get(url).json()["status"] in {"queued", "running"}
    assert client.post(url + "/cancel").json()["status"] == "cancelled"


def test_sse_stream(client, monkeypatch):
    bus = app.state.events
    stream = bus.stream

    async def bounded():
        async with aclosing(stream()) as messages:
            yield await anext(messages)
            await bus.changed("courses", 3)
            yield await anext(messages)

    monkeypatch.setattr(bus, "stream", bounded)
    response = client.get("/api/events")
    assert response.headers["content-type"].startswith("text/event-stream")
    assert (
        response.text
        == 'event: ping\ndata: {}\n\nevent: changed\ndata: {"scope":"courses","course_id":3}\n\n'
    )


def test_static_spa_does_not_capture_api(monkeypatch, tmp_path):
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("app")
    (static / "asset.js").write_text("asset")
    monkeypatch.setattr("canvas_kb.app.files", lambda name: tmp_path)
    with TestClient(create_app(), base_url="http://localhost") as client:
        (static / "404.html").write_text("old fallback")
        for route in ("/", "/courses/1", "/courses/week.1", "/missing.js"):
            response = client.get(route)
            assert response.status_code == 200 and response.text == "app"
        assert client.get("/asset.js").text == "asset"
        assert (
            client.patch("/api/settings", json={"output_dir": str(static / "courses")}).status_code
            == 422
        )
        assert client.get("/api/missing").status_code == 404
        assert client.get("/api/health").json()["status"] == "ok"


def test_restart_syncs_with_saved_school_url(monkeypatch):
    with TestClient(create_app(), base_url="http://localhost") as first:
        saved = first.patch(
            "/api/settings",
            json={
                "canvas_base_url": "https://campus.invalid",
                "canvas_token": "synthetic-token",
            },
        )
        assert saved.is_success

    requested = []

    async def send(self, request, **kwargs):
        requested.append(request.url)
        return httpx.Response(200, json=[], request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    with TestClient(create_app(), base_url="http://localhost") as second:

        async def drain():
            async with asyncio.timeout(5), second.app.state.events.subscribe() as queue:
                while second.app.state.jobs.pending:
                    await queue.get()

        second.portal.call(drain)
        assert second.get("/api/jobs/1").json()["status"] == "succeeded"
    assert [(url.host, url.path) for url in requested] == [("campus.invalid", "/api/v1/courses")]


def test_overview_content_weeks_and_due_dates_only(client, monkeypatch):
    class Today(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 28)

    monkeypatch.setattr("canvas_kb.api.courses.date", Today)
    a, b, c, disabled = [course(client, code) for code in ("A", "B", "C", "D")]
    client.patch(f"/api/courses/{disabled}", json={"active": False})
    upload(client, disabled, "week 23.html", b"disabled", kind="slide")
    upload(client, c, "notes.html", b"no week", kind="slide")
    empty = client.get("/api/overview").json()
    assert empty["week"] is None and all(item["week_count"] == 0 for item in empty["courses"])
    assert not any(w["code"] == "no_calendar" for w in empty["warnings"])
    assert client.get(f"/api/courses/{c}/weeks").json()["weeks"] == []

    upload(client, a, "Week 12.html", b"slides", kind="slide")
    upload(client, a, "talk.txt", b"x" * 325, kind="transcript", week=12)
    upload(client, a, "Topic02Sample-Reading2000.html", b"reading", kind="slide")
    with closing(db.connect()) as conn, conn:
        now = datetime.now(UTC)
        conn.executemany(
            """INSERT INTO assignments(course_id,canvas_id,title,due_at,html_url,
                    submission_state,done_override,description)
                    VALUES(?,?,'Quiz',?,'https://example.invalid/','graded',1,'requirements')""",
            [(a, n, (now + timedelta(days=n)).isoformat()) for n in (3, 8)]
            + [
                (a, 1, (now - timedelta(hours=1)).isoformat()),
                (disabled, 2, (now + timedelta(days=1)).isoformat()),
            ],
        )
        conn.executemany(
            """INSERT INTO study_docs(course_id,week,kind,mode,status,sources,
                    prompt_version,created_at) VALUES(?, ?, ?,'web','ready','[]','3','t')""",
            [(a, 12, "lecture"), (b, 10, "preview")],
        )
    task = client.get(f"/api/assignments?course_id={a}").json()[0]
    assert client.post(f"/api/assignments/{task['id']}/guide", json={"mode": "web"}).is_success
    response = client.get(f"/api/courses/{a}/weeks").json()
    assert [w["week"] for w in response["weeks"]] == [2, 12]
    assert response["module_groups"] == []
    for calendar in [
        None,
        {"week_one_monday": "2026-07-27"},
        {"week_one_monday": "2026-09-07"},
        {"week_one_monday": "2026-09-14"},
    ]:
        assert client.patch("/api/settings", json={"calendar": calendar}).is_success
        overview = client.get("/api/overview").json()
        assert overview["week"] == 12
        assert overview["week_start"] is overview["week_end"] is None
        assert not any(w["code"] == "no_calendar" for w in overview["warnings"])
        assert [item["canvas_id"] for item in overview["assignments"]] == [3]
        first, second, third = overview["courses"]
        assert [
            (r["week_count"], r["max_week"], r["focus_week"]) for r in (first, second, third)
        ] == [(2, 12, 12), (1, 10, 10), (0, None, None)]
        assert first["slide_count"] == first["transcript_count"] == 1
        assert first["lecture"]["state"] == second["preview"]["state"] == "ready"
        for key in ("preview", "review", "lecture"):
            assert first[key] == response["weeks"][-1][key]
        assert third["lecture"]["state"] == "blocked"
    # Current W2 wins globally, but the second course still focuses its document-only W10.
    client.patch("/api/settings", json={"calendar": {"week_one_monday": "2026-12-21"}})
    overview = client.get("/api/overview").json()
    assert overview["week"] == 2 and overview["week_start"] == "2026-12-28"
    assert overview["week_end"] == "2027-01-03"
    assert [item["focus_week"] for item in overview["courses"]] == [2, 10, None]
    assert overview["courses"][0]["transcript_count"] == 0
    assert overview["courses"][0]["max_week"] == 12
