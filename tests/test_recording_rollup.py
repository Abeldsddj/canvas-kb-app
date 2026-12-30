"""Synthetic, offline course summaries through real extraction, queue and Word export."""

import asyncio
import hashlib
import json
import re
from contextlib import closing
from pathlib import Path
from threading import Event

import pytest
from docx import Document

from canvas_kb import db, files, paths
from canvas_kb.ingest.extract import cache_path
from canvas_kb.study.engine import ApiEngine
from canvas_kb.study.rollup_text import CROSS

URL = "/api/courses/1/recording-rollup"
CONFIG = {"llm_model": "mock", "llm_base_url": "http://localhost:11434/v1"}
LINE = "抽样时先核对目标总体和抽样框，排除系统性偏差，再用标准误说明重复抽样的波动"
SYNTHESIS = CROSS + "\n- 明确目标总体 → 检查覆盖范围 → 解释估计的不确定性。[R1 00:12:33]"


def note(week):
    return f"""## W{week:02d}｜抽样与推断 {week} [S1 p.12]
### 核心知识点
- 抽样框（Sampling Frame）决定哪些对象有机会入样。[R1 00:01:23]
- 估计样本比例，保留英文原式 SE = √(p(1-p)/n)。
### 考点与老师强调
- 说明入样条件与总体是否一致。[00:01:29]"""


@pytest.fixture
def course(client):
    for code in ("STAT1001", "STAT1002"):
        assert client.post("/api/courses", json={"code": code, "name": "抽样与推断"}).is_success
    return client


def upload(client, week, text=None, course_id=1, *, slide=False):
    data = {"course_id": course_id, "kind": "slide" if slide else "transcript"}
    if week:
        data["week"] = week
    title = "slides.html" if slide else f"week-{week}.txt"
    body = text or f"synthetic-week-{week} " + LINE * 12
    response = client.post("/api/sources", data=data, files={"file": (title, body.encode())})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def read(client):
    response = client.get(URL)
    assert response.is_success, response.text
    return response.json()


def start(client, force=False):
    response = client.post(URL + "/generate", json={"force": True} if force else None)
    assert response.status_code == 202, response.text
    return response.json()["job_id"]


def drain(client, job_id, expected="succeeded"):
    async def wait():
        state = client.app.state
        async with asyncio.timeout(8), state.events.subscribe() as events:
            while job_id in state.jobs.pending:
                await events.get()

    client.portal.call(wait)
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == expected, job
    assert job["ref_id"] is None and job["kind"] == "generate"
    return job


def generate(client, force=False):
    job = drain(client, start(client, force))
    state = read(client)
    assert state["status"] == "ready" and not state["stale"] and state["job_id"] is None
    assert job["result"] == {"course_id": 1, "docx_path": state["docx_path"]}
    return state


@pytest.fixture
def ai(course, monkeypatch):
    assert course.patch("/api/settings", json=CONFIG).is_success
    calls = []

    async def request(self, prompt):
        if "期末复习主线" in prompt:
            assert "synthetic-week" not in prompt and "转录不完整" not in prompt
            calls.append("cross")
            return SYNTHESIS, False
        week = int(re.search(r"## W(\d+)｜", prompt)[1])
        assert "DO_NOT_SEND" not in prompt
        calls.append(week)
        return note(week), False

    monkeypatch.setattr(ApiEngine, "_request", request)
    return calls


def cache():
    with closing(db.connect()) as conn:
        return {r["week"]: dict(r) for r in conn.execute("SELECT * FROM course_rollup_weeks")}


def test_incremental_replace_repair_delete_annotate_open_and_force(course, ai, monkeypatch):
    upload(course, 3)
    first = upload(course, 1)
    upload(course, 8, slide=True)
    upload(course, None, "DO_NOT_SEND" * 40)
    upload(course, 1, "DO_NOT_SEND" * 40, course_id=2)
    excluded = upload(course, 1, "DO_NOT_SEND" * 40)
    course.patch(f"/api/sources/{excluded}", json={"excluded": True})
    state = read(course)
    assert state["transcript_week_count"] == 2 and state["pending_weeks"] == [1, 3]
    assert state["status"] == "idle" and state["stale"] and not ai
    state = generate(course)
    assert state["ready_weeks"] == state["covered_weeks"] == [1, 3]
    assert state["pending_weeks"] == state["incomplete_weeks"] == []
    assert ai == [1, 3, "cross"]
    original = cache()
    with closing(db.connect()) as conn:
        row = conn.execute("SELECT * FROM sources WHERE id=?", (first,)).fetchone()
    material = f"{first}:{row['sha256']}:ok:{row['bytes']}"
    assert original[1]["source_fingerprint"] == hashlib.sha256(material.encode()).hexdigest()
    assert json.loads(original[1]["source_names_json"]) == ["week-1.txt"]
    output = Path(state["docx_path"])
    assert output == paths.recording_rollup_path(paths.output_dir() / "STAT1001")
    assert output.name == "00_STAT1001_Recording重点提炼汇总.docx"
    word = Document(output)
    assert not word.tables and not word.element.xpath("//w:pPr/w:shd")
    assert word.paragraphs[0].text == "STAT1001 录播重点提炼汇总（W01–W03）"
    assert [p.text for p in word.paragraphs if p.style.name == "Heading 2"] == [
        "W01｜抽样与推断 1",
        "W03｜抽样与推断 3",
        CROSS[3:],
    ]
    for artifact in [word.element.xml, state["markdown"], original[1]["body_markdown"]]:
        for token in ("[S1", "[R1", "[00:", "W08", "DO_NOT_SEND"):
            assert token not in artifact
    ai.clear()
    generate(course)
    assert not ai and original == cache()
    output.write_bytes(b"synthetic handwritten annotations")
    upload(course, 4)
    assert read(course)["pending_weeks"] == [4]
    state = generate(course)
    assert ai == [4, "cross"]
    assert all(cache()[w] == original[w] for w in (1, 3))
    v2 = Path(state["docx_path"])
    assert v2 == output.with_stem(output.stem + "_v2")
    assert output.read_bytes() == b"synthetic handwritten annotations"
    opened = []
    monkeypatch.setattr(files, "system_open", opened.append)
    assert course.post(URL + "/open").json() == {"ok": True} and opened == [v2]
    ai.clear()
    upload(course, 2, "short")
    assert read(course)["incomplete_weeks"] == [2]
    state = generate(course)
    assert not ai and state["covered_weeks"] == [1, 2, 3, 4]
    assert cache()[2]["status"] == "incomplete" and state["warnings"]
    assert "### 说明" in state["markdown"] and "暂以课件为准" in state["markdown"]
    assert state["docx_path"] == str(v2)
    upload(course, 2)
    assert read(course)["pending_weeks"] == [2]
    assert not generate(course)["incomplete_weeks"] and cache()[2]["status"] == "ready"
    assert ai == [2, "cross"]
    ai.clear()
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE sources SET text_status='partial',bytes=bytes+1 WHERE id=?", (first,))
    assert read(course)["pending_weeks"] == [1]
    generate(course)
    assert (
        ai == [1, "cross"] and cache()[1]["source_fingerprint"] != original[1]["source_fingerprint"]
    )
    ai.clear()
    course.patch(f"/api/sources/{first}", json={"excluded": True})
    assert read(course)["stale"] and not read(course)["pending_weeks"]
    state = generate(course)
    assert ai == ["cross"] and 1 not in cache() and "W01" not in state["markdown"]
    ai.clear()
    generate(course, True)
    assert ai == [2, 3, 4, "cross"]


def test_no_transcript_short_and_mislabelled_transcript_need_no_provider(course):
    upload(course, 8, slide=True)
    assert read(course)["transcript_week_count"] == 0
    for response in [course.post(URL + "/generate"), course.get(URL + "/prompt")]:
        assert response.status_code == 422 and response.json()["error"]["code"] == "no_transcript"
    assert course.post(URL + "/open").status_code == 404
    short = upload(course, 5, "[00:01:02] " * 80 + "不完整")
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE sources SET text_status='ok' WHERE id=?", (short,))
    state = generate(course)
    assert state["incomplete_weeks"] == [5] and state["ready_weeks"] == []
    assert CROSS not in state["markdown"] and "W08" not in state["markdown"]
    upload(course, 5, "字" * 300)
    assert read(course)["pending_weeks"] == [5]


def test_same_id_replacement_multi_recording_and_last_week_deleted(course, ai):
    sid = upload(course, 2)
    upload(course, 2, "第二份字幕" + LINE * 10)
    generate(course)
    assert ai == [2, "cross"] and len(json.loads(cache()[2]["source_names_json"])) == 2
    ai.clear()
    upload(course, 2, "残片")
    assert not read(course)["stale"]
    updated = "替换后的字幕" + LINE * 10
    digest = hashlib.sha256(updated.encode()).hexdigest()
    cache_path(digest, ".txt").write_text(updated, encoding="utf8")
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE sources SET sha256=? WHERE id=?", (digest, sid))
    assert read(course)["pending_weeks"] == [2]
    exported = course.get(URL + "/prompt").text
    assert all(s in exported for s in ("替换后的字幕", "第二份字幕"))
    assert "残片" not in exported and "synthetic-week" not in exported
    ready = generate(course)
    assert ai == [2, "cross"]
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE sources SET missing=1 WHERE course_id=1")
    current = read(course)
    assert current["stale"] and not current["ready_weeks"] and current["covered_weeks"] == [2]
    assert current["docx_path"] == ready["docx_path"]
    assert course.post(URL + "/generate").json()["error"]["code"] == "no_transcript"


def test_course_change_and_progress_events(course, ai, monkeypatch):
    upload(course, 1)
    events = []
    bus = course.app.state.events
    original = bus.publish

    async def record(event):
        events.append(event.model_dump(mode="json"))
        await original(event)

    monkeypatch.setattr(bus, "publish", record)
    generate(course)
    assert events[-1] == {"scope": "recording_rollup", "course_id": 1}
    assert any(e.get("stage") == "mapping" and e["done"] == e["total"] == 1 for e in events)
    assert any(e.get("status") == "succeeded" for e in events)


@pytest.mark.parametrize("broken,truncated", [("## W04｜缺失", False), (note(1), True)])
def test_invalid_generation_does_not_cache_partial_week(course, ai, monkeypatch, broken, truncated):
    upload(course, 1)

    async def answer(self, prompt):
        return broken, truncated

    monkeypatch.setattr(ApiEngine, "_request", answer)
    job = drain(course, start(course), "failed")
    assert job["error_code"] == ("truncated_rollup" if truncated else "invalid_rollup")
    assert not cache() and read(course)["pending_weeks"] == [1]


def test_web_incremental_full_export_stale_input_and_invalid_paste(course):
    upload(course, 1)
    upload(course, 2, "too short")
    upload(course, 10, "DO_NOT_SEND" * 40, course_id=2)
    prompt = course.get(URL + "/prompt")
    assert prompt.headers["cache-control"] == "no-store"
    assert "synthetic-week-1" in prompt.text and "DO_NOT_SEND" not in prompt.text
    assert "需蒸馏：W01" in prompt.text and "W02" in prompt.text
    token = re.search("<!-- rollup:.*? -->", prompt.text)[0]

    def paste(text, code=200):
        response = course.post(URL + "/paste", json={"markdown": text})
        assert response.status_code == code, response.text
        return response.json()

    for bad in ["random", note(1), note(3) + "\n" + SYNTHESIS, SYNTHESIS]:
        paste(bad, 422)
    assert not cache()
    raw = token + "\n" + note(1) + "\n## W02｜编造\n- 不可采纳\n" + SYNTHESIS
    result = paste(raw)
    assert result["ready_weeks"] == [1] and result["incomplete_weeks"] == [2]
    assert "不可采纳" not in result["markdown"] and "[S1" not in result["markdown"]
    assert result == read(course)
    first = cache()[1]
    upload(course, 4)
    assert paste(raw, 409)["error"]["code"] == "materials_changed"
    prompt = course.get(URL + "/prompt").text
    assert "synthetic-week-4" in prompt and "synthetic-week-1" not in prompt
    assert "W01｜抽样与推断" in prompt
    assert "synthetic-week-1" in course.get(URL + "/prompt?force=true").text
    result = paste(note(4) + "\n" + SYNTHESIS)
    assert cache()[1] == first and result["ready_weeks"] == [1, 4]
    assert Path(result["docx_path"]).is_file()
    paste(result["markdown"])
    assert cache()[1] == first
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE course_rollups SET docx_path='/outside/invalid.docx'")
    assert course.post(URL + "/open").status_code == 403


def test_failed_synthesis_does_not_lose_checkpoint_or_publish_private_error(
    course, ai, monkeypatch
):
    upload(course, 1)
    previous = generate(course)
    upload(course, 3)
    ai.clear()
    original = ApiEngine._request

    async def fail(self, prompt):
        if CROSS in prompt:
            raise RuntimeError("private recording data")
        return await original(self, prompt)

    with monkeypatch.context() as patch:
        patch.setattr(ApiEngine, "_request", fail)
        failed = drain(course, start(course), "failed")
    state = read(course)
    assert "private recording" not in str((state, failed))
    assert state["status"] == "failed" and state["stale"] and state["error_message"]
    assert state["covered_weeks"] == [1] and state["ready_weeks"] == [1, 3]
    assert state["markdown"] == previous["markdown"] and ai == [3]
    assert generate(course)["covered_weeks"] == [1, 3]
    assert ai == [3, "cross"]


def test_queued_and_running_cancel_preserve_course_and_document_isolation(course, ai, monkeypatch):
    upload(course, 1)
    upload(course, 1, course_id=2)
    entered = Event()

    async def wait(self, prompt):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(ApiEngine, "_request", wait)
    running = start(course)
    assert entered.wait(5)
    state = read(course)
    assert state["status"] == "generating" and state["job_id"] == running
    assert course.get(f"/api/jobs/{running}").json()["stage"] == "mapping"
    assert course.post(URL + "/generate").status_code == 409
    assert course.post(URL + "/paste", json={"markdown": note(1)}).status_code == 409
    other = URL.replace("/1/", "/2/")
    queued = course.post(other + "/generate").json()["job_id"]
    for job, url in ((queued, other), (running, URL)):
        assert course.post(f"/api/jobs/{job}/cancel").json()["status"] == "cancelled"
        doc = course.get(url).json()
        assert (
            doc["status"] == "failed" and doc["job_id"] is None and "取消" in doc["error_message"]
        )
    assert not cache()
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE course_rollups SET status='generating'")
        db.recover_interrupted(conn)
    assert "中断" in read(course)["error_message"]


def test_long_transcript_and_exclusion_while_provider_is_running(course, ai, monkeypatch):
    source = upload(course, 1, "开头" + LINE * 3000 + "结尾")

    async def change(self, prompt):
        assert len(prompt) < 50000 and "开头" in prompt and "结尾" in prompt
        with closing(db.connect()) as conn, conn:
            conn.execute("UPDATE sources SET excluded=1 WHERE id=?", (source,))
        return note(1), False

    monkeypatch.setattr(ApiEngine, "_request", change)
    assert drain(course, start(course), "failed")["error_code"] == "materials_changed"
    assert not cache() and not read(course)["docx_path"]
