"""Batch catch-up over HTTP, with real extraction, queue, publication and downloads."""

import asyncio
import re
from contextlib import closing
from io import BytesIO
from pathlib import Path
from threading import Event
from zipfile import ZipFile

import pytest
from docx import Document
from synthetic_pdf import make_pdf

from canvas_kb import db, paths
from canvas_kb.study import service

BATCH = "/api/courses/1/study-docs/batch"
ZIP = "/api/courses/1/study-docs/bundles.zip"
CANCEL = "/api/jobs/cancel-batch"
WEEKS = "/api/courses/1/weeks"
SLIDE = "Supply and demand in a competitive market"
SLIDE_CHARS = len(f"[p.1]\n{SLIDE}")
SPEECH = "需求增加，" + "供给和需求决定市场价格" * 30
VTT = f"""WEBVTT

00:00:07.000 --> 00:00:10.000
<v 老师姓名>{SPEECH}</v>
"""
TRANSCRIPT = f"[00:00:07] {SPEECH}\n"


def item(week, kind="preview"):
    return {"week": week, "kind": kind}


def upload(client, week, name="slides.pdf", data=None, kind="slide", course=1):
    response = client.post(
        "/api/sources",
        data={"course_id": course, "week": week, "kind": kind},
        files={"file": (name, data or make_pdf([SLIDE.encode()]))},
    )
    assert response.status_code == 201
    return response.json()


@pytest.fixture
def course(client):
    assert client.post("/api/courses", json={"code": "ECO", "name": "经济学"}).is_success
    assert client.patch(
        "/api/settings", json={"llm_model": "mock", "llm_base_url": "http://localhost:11434/v1"}
    ).is_success
    return client


@pytest.fixture
def four_weeks(course):
    for week in range(1, 5):
        upload(course, week)
    return course


def simulate_ai(monkeypatch, *, block=False, fail=None):
    calls = []
    entered, release = Event(), asyncio.Event()

    async def request(self, prompt):
        week = int(re.search(r"第 (\d+) 周", prompt)[1])
        with closing(db.connect()) as conn:
            active = conn.execute("SELECT id FROM jobs WHERE status='running' AND kind='generate'")
            calls.append((week, [row["id"] for row in active]))
        entered.set()
        if block:
            await asyncio.wait_for(release.wait(), 8)
        if week == fail:
            raise RuntimeError("private provider details")
        if "## 二、核心知识点" in prompt:
            return "## 这周的主线\n价格。\n## 知识点详解\n需求。\n【全文完】", False
        return f"## 核心概念\n第 {week} 周的内容 [S1 p.1]\n【全文完】", False

    monkeypatch.setattr(service.ApiEngine, "_request", request)
    return calls, entered, release


def submit(client, items, mode="api"):
    response = client.post(BATCH, json={"items": items, "mode": mode})
    assert response.status_code == (202 if mode == "api" else 201)
    return response.json()


def drain(client, ids):
    async def wait():
        state = client.app.state
        async with asyncio.timeout(10), state.events.subscribe() as queue:
            while any(i in state.jobs.pending for i in ids):
                await queue.get()

    client.portal.call(wait)
    return [client.get(f"/api/jobs/{i}").json() for i in ids]


def test_api_serial_failure_does_not_block_later_words(four_weeks, monkeypatch):
    client = four_weeks
    calls, _, _ = simulate_ai(monkeypatch, fail=2)
    result = submit(client, [item(w) for w in (4, 2, 3, 1)])
    created = result["created"]
    assert [d["week"] for d in created] == [1, 2, 3, 4]
    assert all(d["status"] == "queued" and d["bundle"] is None for d in created)
    assert all(d["estimated_chars"] == SLIDE_CHARS for d in created)
    assert result["skipped"] == [] and result["total_estimated_chars"] == 4 * SLIDE_CHARS
    ids = [d["job_id"] for d in created]
    jobs = drain(client, ids)
    assert calls == [(week, [job_id]) for week, job_id in enumerate(ids, 1)]
    assert [j["status"] for j in jobs] == ["succeeded", "failed", "succeeded", "succeeded"]
    for job, entry in zip(jobs, created, strict=True):
        assert job["ref_id"] == entry["doc_id"]
        doc = client.get(f"/api/study-docs/{entry['doc_id']}").json()
        week = entry["week"]
        if week == 2:
            assert doc["status"] == "failed" and doc["docx_path"] is None
            assert (
                job["error_code"] == "generation_failed" and "private" not in job["error_message"]
            )
        else:
            assert doc["status"] == "ready"
            word = Path(doc["docx_path"])
            assert word.name == f"W{week:02d}_ECO_课前预习.docx"
            assert any(f"第 {week} 周的内容" in p.text for p in Document(word).paragraphs)
    assert len(list(paths.output_dir().rglob("*.docx"))) == 3
    assert client.get(ZIP, params={"doc_ids": created[0]["doc_id"]}).status_code == 404


@pytest.mark.parametrize("include_running", [False, True])
def test_cancel_rest_and_preserve_completed_word(four_weeks, monkeypatch, include_running):
    client = four_weeks
    calls, entered, release = simulate_ai(monkeypatch, block=True)
    created = submit(client, [item(w) for w in range(1, 5)])["created"]
    ids = [d["job_id"] for d in created]
    assert entered.wait(5)
    assert [client.get(f"/api/jobs/{i}").json()["status"] for i in ids] == [
        "running",
        "queued",
        "queued",
        "queued",
    ]
    selected = ids if include_running else ids[1:]
    try:
        result = client.post(CANCEL, json={"job_ids": [*selected, ids[-1], 999]}).json()
        assert result == {"cancelled": selected, "unchanged": [999]}
    finally:
        client.portal.call(release.set)
    jobs = drain(client, ids)
    assert calls == [(1, [ids[0]])]
    assert [j["status"] for j in jobs if j["id"] in selected] == ["cancelled"] * len(selected)
    for entry in created:
        if entry["job_id"] in selected:
            doc = client.get(f"/api/study-docs/{entry['doc_id']}").json()
            assert doc["status"] == "failed" and doc["error_code"] == "cancelled"
            assert doc["docx_path"] is None
    words = list(paths.output_dir().rglob("*.docx"))
    assert len(words) == (0 if include_running else 1)
    saved = {word: word.read_bytes() for word in words}
    assert client.post(CANCEL, json={"job_ids": ids}).json() == {"cancelled": [], "unchanged": ids}
    if not include_running:
        assert jobs[0]["status"] == "succeeded" and words[0].name == "W01_ECO_课前预习.docx"
        assert words[0].read_bytes() == saved[words[0]] and Document(words[0]).paragraphs


def test_cancel_ignores_sync(client):
    async def sync(ctx):
        await asyncio.Event().wait()

    job_id = client.portal.call(client.app.state.jobs.enqueue_sync, sync)
    assert client.post(CANCEL, json={"job_ids": [job_id]}).json() == {
        "cancelled": [],
        "unchanged": [job_id],
    }
    assert client.get(f"/api/jobs/{job_id}").json()["status"] == "running"


def test_mixed_skips_and_active_single_week(course, monkeypatch):
    client = course
    calls, entered, release = simulate_ai(monkeypatch, block=True)
    for week in (1, 3, 4):
        upload(client, week)
    assert upload(client, 2, data=make_pdf([b""]))["text_status"] == "no_text"
    single = client.post("/api/study-docs", json={"course_id": 1, **item(1), "mode": "api"}).json()
    assert entered.wait(5)
    try:
        result = submit(
            client,
            [
                item(5),
                item(1),
                item(2),
                item(3),
                item(3, "review"),
                item(3, "lecture"),
                item(3),
                item(4),
            ],
        )
        assert [d["week"] for d in result["created"]] == [3, 3, 4]
        assert result["total_estimated_chars"] == 3 * SLIDE_CHARS
        assert [(d["week"], d["kind"], d["code"]) for d in result["skipped"]] == [
            (1, "preview", "already_generating"),
            (2, "preview", "scans_only"),
            (3, "lecture", "no_transcript"),
            (3, "preview", "duplicate"),
            (5, "preview", "no_slides"),
        ]
        assert all(d["message"] for d in result["skipped"])
        skipped = submit(client, [item(3), item(4)])
        assert skipped["created"] == [] and skipped["total_estimated_chars"] == 0
        assert [d["code"] for d in skipped["skipped"]] == ["already_generating"] * 2
    finally:
        client.portal.call(release.set)
    jobs = drain(client, [single["job_id"], *(d["job_id"] for d in result["created"])])
    assert all(job["status"] == "succeeded" for job in jobs)
    assert [week for week, _ in calls] == [1, 3, 3, 4]


def test_web_frozen_zip_and_week_estimates(course):
    client = course
    upload(client, 1)
    upload(client, 2)
    upload(client, 2, "lecture.vtt", VTT.encode(), "transcript")
    upload(client, 2, "scan.pdf", make_pdf([b""]))
    upload(client, 3, "scan.pdf", make_pdf([b""]))
    weeks = client.get(WEEKS).json()["weeks"]
    assert [(w["slide_chars"], w["transcript_chars"]) for w in weeks] == [
        (SLIDE_CHARS, 0),
        (SLIDE_CHARS, len(TRANSCRIPT)),
        (0, 0),
    ]
    result = submit(
        client,
        [item(2, "review"), item(1), item(2), item(2, "lecture"), item(3), item(3, "review")],
        "web",
    )
    created = result["created"]
    assert [d["code"] for d in result["skipped"]] == ["scans_only", "scans_only"]
    assert [(d["week"], d["kind"], d["estimated_chars"]) for d in created] == [
        (1, "preview", SLIDE_CHARS),
        (2, "review", SLIDE_CHARS + len(TRANSCRIPT)),
        (2, "preview", SLIDE_CHARS),
        (2, "lecture", SLIDE_CHARS + len(TRANSCRIPT)),
    ]
    assert result["total_estimated_chars"] == 4 * SLIDE_CHARS + 2 * len(TRANSCRIPT)
    assert created[1]["bundle"]["attach_originals"] == ["scan.pdf"]
    assert created[3]["bundle"]["attach_originals"] == []
    # Neither the single download nor the ZIP may reconstruct from current sources.
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE sources SET title='moved.pdf',week=7")
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
    ids = ",".join(str(d["doc_id"]) for d in created)
    response = client.get(ZIP, params={"doc_ids": ids})
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == 'attachment; filename="course-1-bundles.zip"'
    assert response.headers["cache-control"] == "no-store"
    with ZipFile(BytesIO(response.content)) as archive:
        names = [
            "W01_课前预习_材料包.md",
            "W02_课后复习_材料包.md",
            "W02_课前预习_材料包.md",
            "W02_老师上课讲什么_材料包.md",
        ]
        assert sorted(archive.namelist()) == sorted(["00_使用说明.txt", *names])
        guide = archive.read("00_使用说明.txt").decode()
        assert all(s in guide for s in ("网页 AI", "逐份", "Canvas-KB", "Word"))
        for name, entry in zip(names, created, strict=True):
            assert entry["status"] == "awaiting_paste" and entry["job_id"] is None
            url = f"/api/study-docs/{entry['doc_id']}"
            assert client.get(url).json()["bundle"] == entry["bundle"]
            assert archive.read(name) == client.get(url + "/bundle.md").content
            text = archive.read(name).decode()
            assert "moved" not in text and "<v" not in text and "老师姓名" not in text
            assert f"### S1\n[p.1]\n{SLIDE}" in text
            if entry["kind"] == "review":
                assert f"### R1\n{TRANSCRIPT}" in text
                assert "编号、页码和时间戳只供你定位和估算时长，不要写进正文" in text
                assert "[S1 p.12]" not in text and "[R1 00:12:33]" not in text
            elif entry["kind"] == "lecture":
                assert f"### R1\n{TRANSCRIPT}" in text
                assert "## 这节课重点讲了啥" in text and "scan.pdf" not in text
            else:
                assert "需求增加" not in text
    assert client.post("/api/courses", json={"code": "B", "name": "其他"}).is_success
    upload(client, 1, course=2)
    foreign = client.post("/api/study-docs", json={"course_id": 2, "mode": "web", **item(1)}).json()
    for invalid in (foreign["id"], 999):
        error = client.get(ZIP, params={"doc_ids": f"{ids},{invalid}"})
        assert error.status_code == 404 and error.headers["content-type"] == "application/json"


def test_missing_cache_skips_one_week_and_zip_preserves_distinct_versions(course):
    client = course
    upload(client, 1)
    next(paths.text_cache_dir().glob("*.txt")).unlink()
    upload(client, 2, data=make_pdf([b"Different text with more than twenty characters"]))
    assert client.get(WEEKS).json()["weeks"][0]["slide_chars"] == 0
    result = submit(client, [item(1), item(2)], "web")
    assert [d["code"] for d in result["skipped"]] == ["missing_text"]
    first = result["created"][0]["doc_id"]
    second = submit(client, [item(2)], "web")["created"][0]["doc_id"]
    response = client.get(ZIP, params={"doc_ids": f"{first},{first},{second}"})
    with ZipFile(BytesIO(response.content)) as archive:
        assert archive.namelist() == [
            "00_使用说明.txt",
            "W02_课前预习_材料包.md",
            f"W02_课前预习_材料包_{second}.md",
        ]


def test_strict_batch_inputs_and_limits(course):
    client = course
    for items in (
        [],
        [item(1)] * 31,
        [item(0)],
        [item("1")],
        [item(True)],
        [item(1.0)],
        [item(2**63)],
        [item(1, "unknown")],
        [{**item(1), "source_ids": []}],
    ):
        assert client.post(BATCH, json={"items": items, "mode": "web"}).status_code == 422
    for extra in ({"mode": "other"}, {"mode": "web", "course_id": 2}, {}):
        assert client.post(BATCH, json={"items": [item(1)], **extra}).status_code == 422
    for ids in ([], [1] * 51, [0], [True], [1.0], ["1"]):
        assert client.post(CANCEL, json={"job_ids": ids}).status_code == 422
    for value in ("", "0", "-1", "1,", "1,,2", "a", "1,../2", str(2**63), "1," * 30 + "1"):
        assert client.get(ZIP, params={"doc_ids": value}).status_code == 422
    assert client.get(f"{ZIP}?doc_ids=1&doc_ids=2").status_code == 422
    assert len(submit(client, [item(w) for w in range(1, 31)])["skipped"]) == 30
    assert client.post(CANCEL, json={"job_ids": [1] * 50}).json()["unchanged"] == [1]
