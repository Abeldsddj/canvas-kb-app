import asyncio
import hashlib
import json
from contextlib import closing
from functools import partial
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx2
import pytest
from docx import Document

from canvas_kb import db, paths, settings
from canvas_kb.api.errors import ApiError
from canvas_kb.ingest.extract import cache_path
from canvas_kb.schemas import StudyDocCreate
from canvas_kb.study import service

URL = "/api/study-docs"
WEB = {"course_id": 1, "week": 5, "kind": "review", "mode": "web"}
PREVIEW = {**WEB, "kind": "preview"}
LECTURE = {**WEB, "kind": "lecture"}


def add_source(conn, sid, kind, title, text, status="ok", duration=None, course=1, week=5):
    digest = hashlib.sha256(text.encode()).hexdigest()
    conn.execute(
        """INSERT INTO sources(id,course_id,kind,origin,external_id,title,path,sha256,bytes,week,
                 duration_s,text_status,page_count,empty_pages,created_at)
                 VALUES(?,?,?,'upload',?,?,?,?,?,?,?,?,?,?,?)""",
        (
            sid,
            course,
            kind,
            str(sid),
            title,
            "unused",
            digest,
            len(text),
            week,
            duration,
            status,
            10,
            "[2,3]" if status == "partial" else "[]",
            "2026-01-01T00:00:00Z",
        ),
    )
    if status != "no_text":
        cache_path(digest, Path(title).suffix).write_text(text, encoding="utf8")


@pytest.fixture
def seeded(client):
    with closing(db.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO courses(code,name,folder) VALUES('A','演示','DEMO'),('B','其他','B')"
        )
        add_source(conn, 1, "slide", "slides.pdf", "[p.1] synthetic content", "partial")
        add_source(
            conn, 2, "transcript", "lecture.vtt", "[00:00:01] synthetic lecture", duration=1200
        )
        add_source(conn, 3, "slide", "scan.pdf", "", "no_text")
        add_source(conn, 4, "slide", "other.pdf", "foreign course", course=2)
        add_source(conn, 5, "transcript", "empty.txt", "   ")
        add_source(conn, 6, "transcript", "untimed.txt", "more text", week=6)
        settings.write_settings(
            conn, {"llm_model": "mock", "llm_base_url": "http://localhost:11434/v1"}
        )
    return client


def test_web_roundtrip_and_preserve_notes(seeded):
    response = seeded.post(URL, json=WEB)
    assert response.status_code == 201
    data = response.json()
    url = f"{URL}/{data['id']}"
    assert data["status"] == "awaiting_paste"
    assert data["bundle"]["attach_originals"] == ["scan.pdf"]
    assert seeded.get(url).json()["bundle"] == data["bundle"]
    download = seeded.get(url + "/bundle.md")
    assert download.status_code == 200 and download.text == data["bundle"]["copy_text"]
    assert "text/markdown; charset=utf-8" in download.headers["content-type"]
    assert "attachment" in download.headers["content-disposition"]
    assert "more text" not in download.text and "foreign course" not in download.text
    with closing(db.connect()) as conn, conn:
        snapshot = json.loads(conn.execute("SELECT sources FROM study_docs").fetchone()[0])
        assert [item["label"] for item in snapshot] == ["S1", "R1", "S2"]
        conn.execute("UPDATE sources SET title='changed',duration_s=99,sha256='changed' WHERE id=2")
    assert seeded.get(url + "/bundle.md").text == download.text
    bad = seeded.post(url + "/paste", json={"markdown": "# 随意文本"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "not_a_study_doc"
    assert seeded.get(url).json()["status"] == "awaiting_paste"
    raw = "## 本周结论\n> [!exam] “not in recording” [R1 00:03:00]\n[R1 01:00:00]\n" + "字" * 6800
    result = seeded.post(url + "/paste", json={"markdown": raw})
    assert result.status_code == 200
    doc = result.json()
    assert doc["status"] == "ready"
    assert {w["code"] for w in doc["warnings"]} >= {
        "low_coverage",
        "unverified_quote",
        "possible_truncation",
        "hallucinated_timestamp",
        "over_length",
    }
    output = Path(doc["docx_path"])
    assert output == paths.output_dir() / "DEMO/03_课后复习/W05_A_课后复习.docx"
    content = "\n".join(p.text for p in Document(output).paragraphs)
    notes, _ = content.split("本周结论", 1)
    assert "生成说明" in notes
    assert all(
        w["message"] in notes
        for w in doc["warnings"]
        if w["code"] in {"possible_truncation", "low_coverage", "unverified_quote", "unread_pages"}
    )
    assert "2、3 页无文字" in notes and "扫描件" in notes and "粘贴" in notes
    assert "lecture.vtt" in content and "not in recording" in content
    assert "01:00:00" not in content and "00:03:00" in content
    preview = seeded.get(url).json()
    assert preview["raw_markdown"] == raw
    assert "01:00:00" not in preview["markdown"] and "00:03:00" in preview["markdown"]
    assert "〔未在字幕中核对到〕" in preview["markdown"]
    corrected = {"markdown": "## 本周结论\n核对 “synthetic lecture” [R1 00:18:00]\n【全文完】"}
    again = seeded.post(url + "/paste", json=corrected).json()
    assert again["docx_path"] == str(output)
    assert [w["code"] for w in again["warnings"]] == [
        "missing_sections",
        "unread_pages",
        "unread_pages",
    ]
    output.write_bytes(b"student notes")
    second = Path(seeded.post(url + "/paste", json=corrected).json()["docx_path"])
    assert (
        second == output.with_stem(output.stem + "_v2") and output.read_bytes() == b"student notes"
    )
    assert seeded.post(url + "/paste", json=corrected).json()["docx_path"] == str(second)
    assert seeded.post(url + "/paste", json={"markdown": "oops"}).status_code == 422
    assert seeded.get(url).json()["status"] == "ready"


def test_large_bundle_scan_and_read_only_output(seeded, tmp_path):
    with closing(db.connect()) as conn, conn:
        add_source(conn, 7, "slide", "long.pdf", "文" * 60000)
        settings.write_settings(conn, {"output_dir": str(tmp_path / "custom")})
    response = seeded.post(URL, json=PREVIEW).json()
    assert response["bundle"]["delivery"] == "file"
    url = f"{URL}/{response['id']}"
    text = seeded.get(url + "/bundle.md").text
    assert "文" * 60000 in text and response["bundle"]["chars"] == len(text)
    assert "lecture.vtt" not in text
    payload = {"markdown": "## 核心概念\n说明\n【全文完】"}
    path = Path(seeded.post(url + "/paste", json=payload).json()["docx_path"])
    assert path == tmp_path / "custom/DEMO/02_课前预习/W05_A_课前预习.docx"
    path.chmod(0o444)
    try:
        assert seeded.post(url + "/paste", json=payload).json()["docx_path"].endswith("_v2.docx")
    finally:
        path.chmod(0o644)
    scan = seeded.post(URL, json={**PREVIEW, "source_ids": [3]})
    assert scan.status_code == 422 and scan.json()["error"]["code"] == "scans_only"


@pytest.mark.parametrize("annotated", [True, False])
def test_legacy_doc_is_preserved_and_republished_with_safe_code(seeded, annotated):
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE courses SET code='A/B:12' WHERE id=1")
    doc_id = seeded.post(URL, json=PREVIEW).json()["id"]
    url = f"{URL}/{doc_id}/paste"
    body = {"markdown": "## 核心概念\nfirst\n【全文完】"}
    first = Path(seeded.post(url, json=body).json()["docx_path"])
    assert first.name == "W05_AB12_课前预习.docx"
    old = first.rename(first.with_name("W05_课前预习.docx"))
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE study_docs SET docx_path=? WHERE id=?", (str(old), doc_id))
    if annotated:
        doc = Document(old)
        doc.add_paragraph("个人批注")
        doc.save(old)
    before = old.read_bytes()
    body["markdown"] = "## 核心概念\nsecond\n【全文完】"
    new = Path(seeded.post(url, json=body).json()["docx_path"])
    assert new == first and old.read_bytes() == before
    assert "second" in [p.text for p in Document(new).paragraphs]
    new.write_bytes(b"personal notes")
    version = Path(seeded.post(url, json=body).json()["docx_path"])
    assert version.name == "W05_AB12_课前预习_v2.docx"
    assert new.read_bytes() == b"personal notes" and old.read_bytes() == before


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ({**WEB, "source_ids": [4, 2]}, "invalid_sources"),
        ({**WEB, "source_ids": [2, 999]}, "invalid_sources"),
        ({**LECTURE, "source_ids": [1, 5]}, "no_transcript"),
        ({**WEB, "source_ids": []}, "no_slides"),
        ({**WEB, "source_ids": [2]}, "no_slides"),
        ({**LECTURE, "mode": "api", "source_ids": [1]}, "no_transcript"),
        ({**WEB, "mode": "api", "source_ids": [2, 3]}, "scans_only"),
        ({**WEB, "source_ids": [2, 3]}, "scans_only"),
        ({**PREVIEW, "mode": "api", "source_ids": [3]}, "scans_only"),
        ({**PREVIEW, "source_ids": [2]}, "no_slides"),
    ],
)
def test_reject_before_creating_rows(seeded, body, error):
    response = seeded.post(URL, json=body)
    assert response.status_code == 422 and response.json()["error"]["code"] == error
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT count(*) FROM study_docs").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0


def mock_ai(monkeypatch):
    factory = MagicMock()
    monkeypatch.setattr(service, "AsyncOpenAI", factory)
    create = AsyncMock(
        return_value=SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="## 本周结论\n[R1 00:19:00]\n【全文完】")
                )
            ]
        )
    )
    factory.return_value.__aenter__.return_value.chat.completions.create = create
    return create


def test_shared_queue_success_and_failure(seeded, monkeypatch):
    create = mock_ai(monkeypatch)

    async def drain(job_id):
        async with asyncio.timeout(5), seeded.app.state.events.subscribe() as queue:
            while job_id in seeded.app.state.jobs.pending:
                await queue.get()

    ready_id = None
    for failure in (False, True):
        if failure:
            create.side_effect = RuntimeError("private text")
        response = seeded.post(URL, json={**WEB, "mode": "api"})
        assert response.status_code == 202
        queued = response.json()
        assert queued["status"] == "queued"
        seeded.portal.call(drain, queued["job_id"])
        url = f"{URL}/{queued['id']}"
        doc = seeded.get(url).json()
        with closing(db.connect()) as conn:
            job = conn.execute("SELECT * FROM jobs WHERE id=?", (queued["job_id"],)).fetchone()
        assert doc["job_id"] == job["id"] and job["ref_id"] == doc["id"]
        week = seeded.get("/api/courses/1/weeks").json()["weeks"][0]["review"]
        assert week["doc_id"] == doc["id"]
        if failure:
            assert week["state"] == "failed" and week["ready_doc_id"] == ready_id
            assert job["status"] == doc["status"] == "failed"
            assert (
                doc["error_code"] == "generation_failed"
                and "private text" not in job["error_message"]
            )
        else:
            ready_id = doc["id"]
            assert week["ready_doc_id"] == ready_id
            assert doc["status"] == "ready" and job["status"] == "succeeded"
            assert job["stage"] == "rendering" and Path(doc["docx_path"]).is_file()
            assert "scan.pdf" not in create.await_args.kwargs["messages"][0]["content"]
            paragraphs = [p.text for p in Document(doc["docx_path"]).paragraphs]
            notes = paragraphs[2 : paragraphs.index("本周结论")]
            assert notes[0] == "生成说明"
            assert notes[1:] == [
                w["message"] for w in doc["warnings"] if w["code"] == "unread_pages"
            ]
            assert any("scan.pdf" in line and "扫描件" in line for line in notes)
            assert seeded.get(url + "/bundle.md").status_code == 409
            assert seeded.post(url + "/paste", json={"markdown": "## 本周结论"}).status_code == 409


def test_external_queue_callback(seeded):
    with pytest.MonkeyPatch.context() as monkeypatch:
        _external_queue(seeded, monkeypatch)


def _external_queue(seeded, monkeypatch):
    mock_ai(monkeypatch)
    jobs = seeded.app.state.jobs
    monkeypatch.setattr(jobs, "enqueue_generate", AsyncMock(return_value=89))
    data = seeded.post(URL, json={**WEB, "mode": "api"}).json()
    doc_id, runner = jobs.enqueue_generate.await_args.args
    assert doc_id == data["id"] and data["job_id"] == 89
    url = f"{URL}/{data['id']}"
    assert seeded.get(url).json()["status"] == "queued"
    progress = AsyncMock()
    result = seeded.portal.call(runner, SimpleNamespace(progress=progress))
    assert result["status"] == "ready" and seeded.get(url).json()["status"] == "ready"
    assert [a.args[0] for a in progress.await_args_list] == [
        "reading",
        "writing",
        "checking",
        "rendering",
    ]


def test_events_and_missing_doc(seeded):
    assert seeded.get(URL + "/999").status_code == 404
    with pytest.MonkeyPatch.context() as patch:
        events = seeded.app.state.events
        patch.setattr(events, "changed", AsyncMock())
        doc = seeded.post(URL, json=WEB).json()
        url = f"{URL}/{doc['id']}/paste"
        assert seeded.post(url, json={"markdown": "## 本周结论"}).status_code == 200
        assert [call.args for call in events.changed.await_args_list] == [("study_docs", 1)] * 2


def test_enqueue_failure_is_reported(seeded):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            seeded.app.state.jobs,
            "enqueue_generate",
            AsyncMock(side_effect=RuntimeError("private")),
        )
        result = seeded.post(URL, json={**WEB, "mode": "api"})
        assert result.status_code == 503
        assert result.json()["error"]["code"] == "enqueue_failed"
        with closing(db.connect()) as conn:
            row = conn.execute("SELECT * FROM study_docs").fetchone()
            assert row["status"] == "failed" and row["error_code"] == "enqueue_failed"


@pytest.mark.parametrize("phase", ["before_lock", "installing"])
def test_cancel_during_publication(seeded, monkeypatch, phase):
    mock_ai(monkeypatch)
    entered, release = Event(), Event()
    fs = service.files
    publish, write = service._publish, fs.atomic_write_bytes

    def before_lock(doc_id, result, stop):
        entered.set()
        assert stop.wait(5)
        return publish(doc_id, result, stop)

    def installing(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return write(*args, **kwargs)

    if phase == "before_lock":
        monkeypatch.setattr(service, "_publish", before_lock)
    else:
        monkeypatch.setattr(fs, "atomic_write_bytes", installing)
    queued = seeded.post(URL, json={**WEB, "mode": "api"}).json()
    assert entered.wait(5)
    jobs = seeded.app.state.jobs

    async def cancel():
        task = asyncio.create_task(jobs.cancel(queued["job_id"]))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        return await asyncio.wait_for(task, 5)

    job = seeded.portal.call(cancel)
    doc = seeded.get(f"{URL}/{queued['id']}").json()
    if phase == "before_lock":
        assert job.status == "cancelled" and doc["status"] == "failed"
        assert doc["error_code"] == "cancelled"
        assert not list(paths.output_dir().rglob("*.docx"))
    else:
        assert job.status == "succeeded" and doc["status"] == "ready"
        assert Path(doc["docx_path"]).exists()


@pytest.mark.parametrize("mode", ["web", "api"])
def test_publish_rechecks_status_inside_transaction(seeded, mode):
    created, _ = service._create(StudyDocCreate(**{**WEB, "mode": mode}))
    doc_id = created.id if mode == "web" else created
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE study_docs SET status='failed' WHERE id=?", (doc_id,))
    with pytest.raises(ApiError, match="取消"):
        service._publish(doc_id, service.Generated("raw", [], b"test", "checked"))
    assert not list(paths.output_dir().rglob("*.docx"))


@pytest.mark.parametrize(
    ("url", "reason"), [("http://ai.invalid/v1", "HTTPS"), ("https://other.invalid", "重新填写")]
)
def test_generation_rechecks_origin_and_protocol(seeded, monkeypatch, url, reason):
    seeded.patch(
        "/api/settings", json={"llm_base_url": "https://ai.invalid/v1", "llm_api_key": "private"}
    )
    with closing(db.connect()) as conn, conn:
        settings.write_settings(conn, {"llm_base_url": url})
    result = seeded.post("/api/settings/test", json={"target": "llm"}).json()
    assert not result["ok"] and reason in result["message"]
    doc_id, _ = service._create(StudyDocCreate(**{**WEB, "mode": "api"}))
    mock_ai(monkeypatch)
    with pytest.raises(ApiError, match=reason):
        seeded.portal.call(service.run_generation, doc_id)
    service.AsyncOpenAI.assert_not_called()


def test_preview_and_word_share_checked_ranges_and_table_alerts(seeded):
    doc_id = seeded.post(URL, json=WEB).json()["id"]
    url = f"{URL}/{doc_id}"
    markdown = "## 本周结论\n[R1 00:00:01-00:19:00]\n|原话|来源|\n|-|-|\n|“made up”|[R1 08:00:00-08:05:00]|\n[R9 00:00:10]\n【全文完】"
    ready = seeded.post(url + "/paste", json={"markdown": markdown}).json()
    assert "low_coverage" not in {w["code"] for w in ready["warnings"]}
    detail = seeded.get(url).json()
    assert detail["raw_markdown"] == markdown
    doc = Document(ready["docx_path"])
    word = " ".join(p.text for p in doc.paragraphs) + doc.tables[0].cell(1, 1).text
    for text in (detail["markdown"], word):
        assert "08:00:00" not in text and "R9" not in text
        assert "00:19:00" in text and "表中有原话未在字幕中核对到" in text
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE study_docs SET audited_markdown=NULL")
    assert seeded.get(url).json()["markdown"] == detail["markdown"]


def test_llm_redirect_cannot_forward_materials(seeded, monkeypatch):
    assert seeded.patch(
        "/api/settings", json={"llm_base_url": "https://model.invalid/v1", "llm_api_key": "mock"}
    ).is_success
    requests = []

    def redirect(request):
        requests.append(request.url.host)
        return httpx2.Response(307, headers={"location": "http://untrusted.invalid/upload"})

    monkeypatch.setattr(
        service,
        "DefaultAsyncHttpxClient",
        partial(service.DefaultAsyncHttpxClient, transport=httpx2.MockTransport(redirect)),
    )
    doc_id, _ = service._create(StudyDocCreate(**{**WEB, "mode": "api"}))
    with pytest.raises(ApiError):
        seeded.portal.call(service.run_generation, doc_id)
    assert requests == ["model.invalid"]


REVIEW_V3 = "## 这周的主线\n先看抽样。\n## 知识点详解\n抽样偏差。\n【全文完】"
LECTURE_V3 = (
    "## 这节课老师怎么讲的\n老师讲了一个例子。\n## 老师反复强调、必须记住的\n先看样本。\n"
    "## 容易踩坑和需要注意的地方\n老师这节课没有特别提醒。\n"
    "## 作业 / Project / 考试提醒\n本节录音未提及相关安排。\n【全文完】"
)


def week_state(client, number):
    weeks = client.get("/api/courses/1/weeks").json()["weeks"]
    return next(w for w in weeks if w["week"] == number)


def test_slides_only_review_then_older_recording_moves_from_unclassified(seeded, monkeypatch):
    with closing(db.connect()) as conn, conn:
        add_source(conn, 7, "slide", "only.pdf", "sampling bias", week=7)
        add_source(conn, 8, "transcript", "early.txt", "recorded before publication", week=None)
    monkeypatch.setattr("canvas_kb.api.courses.teaching_week", lambda *a, **kw: 7)
    overview = seeded.get("/api/overview").json()["courses"][0]
    assert overview["preview"]["state"] == overview["review"]["state"] == "available"
    assert overview["lecture"]["blocked_reason"] == "no_transcript"
    request = {**WEB, "week": 7}
    result = seeded.post(URL, json=request).json()
    assert "这周没有课堂录音" in result["bundle"]["copy_text"]
    url = f"{URL}/{result['id']}"
    ready = seeded.post(url + "/paste", json={"markdown": REVIEW_V3}).json()
    assert ready["warnings"] == []
    saved = seeded.get(url).json()
    note = "这周还没有录音字幕，本文按课件自身的结构整理。"
    assert saved["raw_markdown"] == REVIEW_V3
    assert saved["markdown"].startswith(note + "\n\n## 这周的主线")
    doc = Document(ready["docx_path"])
    assert doc.paragraphs[2].text == note and doc.paragraphs[2].style.name == "Study Source"
    assert doc.paragraphs[-1].text == "整理自：only.pdf"
    assert not week_state(seeded, 7)["review"]["stale"]

    assert seeded.patch("/api/sources/8", json={"week": 7}).is_success
    for state in (week_state(seeded, 7), seeded.get("/api/overview").json()["courses"][0]):
        assert state["review"]["stale"] and state["review"]["ready_doc_id"] == result["id"]
        assert state["lecture"]["state"] == "available"
    updated = seeded.post(URL, json=request).json()
    assert "这周有课堂录音" in updated["bundle"]["copy_text"]
    assert not week_state(seeded, 7)["review"]["stale"]
    assert seeded.get(url).json()["markdown"] == saved["markdown"]


def test_lecture_snapshot_word_and_stale_compare_only_recordings(seeded):
    result = seeded.post(URL, json=LECTURE).json()
    assert result["bundle"]["attach_originals"] == []
    assert "slides.pdf" in result["bundle"]["copy_text"]
    with closing(db.connect()) as conn:
        snapshot = json.loads(conn.execute("SELECT sources FROM study_docs").fetchone()[0])
    assert [(s["label"], s["title"]) for s in snapshot] == [
        ("S1", "slides.pdf"),
        ("R1", "lecture.vtt"),
    ]
    url = f"{URL}/{result['id']}"
    ready = seeded.post(url + "/paste", json={"markdown": LECTURE_V3}).json()
    assert ready["warnings"] == []
    output = Path(ready["docx_path"])
    assert output == paths.output_dir() / "DEMO/04_老师上课讲什么/W05_A_老师上课讲什么.docx"
    word = Document(output)
    assert word.paragraphs[-1].text == "整理自：lecture.vtt"
    assert "slides.pdf" not in word.element.xml
    assert not week_state(seeded, 5)["lecture"]["stale"]
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE sources SET week=7 WHERE id=1")
        add_source(conn, 7, "slide", "replacement.pdf", "different")
        conn.execute("UPDATE sources SET created_at='2999-01-01' WHERE id=7")
    assert not week_state(seeded, 5)["lecture"]["stale"]
    with closing(db.connect()) as conn, conn:
        digest = hashlib.sha256(b"updated").hexdigest()
        cache_path(digest, ".vtt").write_text("updated", encoding="utf8")
        conn.execute("UPDATE sources SET sha256=? WHERE id=2", (digest,))
    assert week_state(seeded, 5)["lecture"]["stale"]
    assert seeded.patch("/api/sources/2", json={"week": None}).is_success
    status = week_state(seeded, 5)["lecture"]
    assert status["stale"] and status["blocked_reason"] == "no_transcript"
    assert status["ready_doc_id"] == result["id"]


@pytest.mark.parametrize("scan", [False, True])
def test_recording_without_readable_slides_only_allows_lecture(seeded, scan):
    if scan:
        with closing(db.connect()) as conn, conn:
            add_source(conn, 7, "slide", "scan.pdf", "", "partial", week=6)
            conn.execute("UPDATE sources SET empty_pages='[1,2,3,4,5,6,7,8]' WHERE id=7")
    reason = "scans_only" if scan else "no_slides"
    week = week_state(seeded, 6)
    for body in (WEB, PREVIEW):
        assert week[body["kind"]]["blocked_reason"] == reason
        for mode in ("api", "web"):
            error = seeded.post(URL, json={**body, "week": 6, "mode": mode})
            assert error.status_code == 422 and error.json()["error"]["code"] == reason
    assert week["lecture"]["state"] == "available"
    created = seeded.post(URL, json={**LECTURE, "week": 6})
    assert created.status_code == 201
    prompt = created.json()["bundle"]["copy_text"]
    assert "untimed.txt" in prompt and "### S1" not in prompt and "scan.pdf" not in prompt
    assert seeded.post(
        f"{URL}/{created.json()['id']}/paste", json={"markdown": LECTURE_V3}
    ).is_success


def test_recording_only_api_batch_creates_just_the_lecture(seeded, monkeypatch):
    async def request(self, prompt):
        assert "## 这节课重点讲了啥" in prompt and "### S1" not in prompt
        return LECTURE_V3, False

    monkeypatch.setattr(service.ApiEngine, "_request", request)
    items = [{"week": 6, "kind": kind} for kind in ("preview", "review", "lecture")]
    batch = seeded.post("/api/courses/1/study-docs/batch", json={"items": items, "mode": "api"})
    assert batch.status_code == 202
    result = batch.json()
    assert [s["code"] for s in result["skipped"]] == ["no_slides", "no_slides"]
    (created,) = result["created"]
    assert created["kind"] == "lecture"
    assert result["total_estimated_chars"] == len("more text")

    async def drain():
        async with asyncio.timeout(5), seeded.app.state.events.subscribe() as queue:
            while created["job_id"] in seeded.app.state.jobs.pending:
                await queue.get()

    seeded.portal.call(drain)
    doc = seeded.get(f"{URL}/{created['doc_id']}").json()
    assert doc["status"] == "ready" and not doc["warnings"]
    assert Document(doc["docx_path"]).paragraphs[-1].text == "整理自：untimed.txt"
    assert not week_state(seeded, 6)["lecture"]["stale"]


def test_pending_transcript_defers_review_and_lecture_including_batch(seeded):
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE sources SET text_status='pending' WHERE id=2")
    state = week_state(seeded, 5)
    assert state["preview"]["state"] == "available"
    items = []
    for body in (WEB, LECTURE):
        assert state[body["kind"]]["blocked_reason"] == "transcript_pending"
        response = seeded.post(URL, json=body)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "transcript_pending"
        items.append({"week": 5, "kind": body["kind"]})
    batch = seeded.post("/api/courses/1/study-docs/batch", json={"items": items, "mode": "api"})
    assert [s["code"] for s in batch.json()["skipped"]] == ["transcript_pending"] * 2
    assert not batch.json()["created"]
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE sources SET text_status='no_text' WHERE id=2")
    assert week_state(seeded, 5)["review"]["state"] == "available"
    assert "这周没有课堂录音" in seeded.post(URL, json=WEB).json()["bundle"]["copy_text"]


@pytest.mark.parametrize(
    ("body", "wrong"),
    [
        (PREVIEW, REVIEW_V3),
        (PREVIEW, LECTURE_V3),
        (WEB, LECTURE_V3),
        (WEB, "## 这周在讲什么"),
        (LECTURE, REVIEW_V3),
        (LECTURE, "## 核心概念"),
    ],
)
def test_paste_into_wrong_slot_preserves_frozen_bundle(seeded, body, wrong):
    created = seeded.post(URL, json=body).json()
    url = f"{URL}/{created['id']}"
    response = seeded.post(url + "/paste", json={"markdown": wrong})
    assert response.status_code == 422 and response.json()["error"]["code"] == "not_a_study_doc"
    doc = seeded.get(url).json()
    assert doc["status"] == "awaiting_paste" and doc["bundle"] == created["bundle"]
    assert doc["raw_markdown"] is None and doc["docx_path"] is None
