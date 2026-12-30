"""Offline assignment facts, evidence, queue, Web round trip and publication."""

import asyncio
import json
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import AsyncMock

import pytest
from docx import Document
from docx.shared import Pt
from synthetic_pdf import make_pdf

from canvas_kb import db, files, paths
from canvas_kb.study.audit import audit
from canvas_kb.study.engine import ApiEngine
from canvas_kb.study.parse import ASSESSMENT, GUIDE, GUIDE_V4, parse
from canvas_kb.study.prompt import Source

BASE = "/api/assignments/"
CONFIG = {
    "llm_model": "mock",
    "llm_base_url": "https://example.invalid/v1",
    "llm_api_key": "synthetic-private-key",
}
RUBRIC = [
    {
        "description": "Document **quality**",
        "points": 15,
        "long_description": "Check | format",
        "ratings": [
            {"description": "Excellent", "long_description": "All criteria met", "points": 15},
            {"description": "Incomplete", "points": 0},
        ],
    },
    {"description": "Original work", "points": 25},
]
TASKS = [
    (
        "CAT Report",
        "Submit a report as PDF.",
        "2026-08-28T07:00:00Z",
        "online_upload",
        "pdf",
        "提交报告 PDF",
    ),
    (
        "Lab:Code/2",
        "Upload your own source as ZIP.",
        "2026-10-09T06:00:00Z",
        "online_upload",
        "zip",
        "提交源文件 ZIP",
    ),
    (
        "Final exam",
        "On campus examination. Bring student ID.",
        "2026-10-10T06:00:00Z",
        "on_paper",
        None,
        "线下考试，携带学生证",
    ),
]


def seed():
    with closing(db.connect()) as conn, conn:
        conn.execute("""INSERT INTO courses(code,name,folder,time_zone)
                       VALUES('XA1001','Demo','demo','Australia/Canberra')""")
        for n, (title, description, due, method, ext, _) in enumerate(TASKS, 1):
            conn.execute(
                """INSERT INTO assignments(course_id,canvas_id,title,due_at,points,html_url,
                    description,rubric,submission_types,allowed_extensions,
                    group_name,group_weight,omit_from_final_grade,submission_state)
                    VALUES(1,?,?,?,?,?,?,?,?,?,?,?,?,'graded')""",
                (
                    n,
                    title,
                    due,
                    100,
                    f"https://example.invalid/assignments/{n}",
                    f"<p>{description}</p><script>private-script</script>",
                    json.dumps(RUBRIC if ext else []),
                    json.dumps([method]),
                    json.dumps([ext] if ext else []),
                    "Coursework" if ext else "Exam",
                    20 if ext else None,
                    n == 3,
                ),
            )


def attach(client, assignment_id, body=b"Detailed instructions", name="brief.html", **options):
    data = {"course_id": 1, "kind": "task", **options}
    if assignment_id is not None:
        data["assignment_id"] = assignment_id
    response = client.post("/api/sources", data=data, files={"file": (name, body)})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def reply(n=1, citation="[S1]"):
    return f"""## 要交什么
{TASKS[n - 1][-1]} [S1]
## 具体要求
- 核对形式与范围 {citation}
## 评分标准怎么看
核对材料中列明的评分项
## 附件要点
先查看原材料
## 建议步骤
截止前 7 天核对要求，截止前 1 天复查。
## 提交清单
- [ ] 核对材料和身份信息
## 需要问老师
范围有变化吗？
【全文完】"""


def create(client, n=1, mode="web", status=None):
    response = client.post(f"{BASE}{n}/guide", json={"mode": mode})
    assert response.status_code == (status or {"api": 202, "web": 201}[mode]), response.text
    return response.json()


def paste(client, doc, text):
    r = client.post(f"/api/study-docs/{doc['id']}/paste", json={"markdown": text})
    assert r.status_code == 200, r.text
    return r.json()


def drain(client, doc):
    async def wait():
        state = client.app.state
        async with asyncio.timeout(8), state.events.subscribe() as events:
            while doc["job_id"] in state.jobs.pending:
                await events.get()

    client.portal.call(wait)
    job = client.get(f"/api/jobs/{doc['job_id']}").json()
    assert job["status"] == "succeeded", job
    return job["result"]


@pytest.mark.parametrize("mode", ["api", "web"])
@pytest.mark.parametrize("n", [1, 2, 3], ids=["business", "programming", "offline-exam"])
def test_facts_rubric_sources_and_sections(n, mode, client, monkeypatch):
    seed()
    attach(client, n)
    attach(client, n, b"linked weekly course file", "lesson.html", kind="slide", week=5)
    other = attach(client, n, b"unlinked")
    client.delete(f"{BASE}{n}/sources/{other}")
    skipped = attach(client, n, b"private-excluded")
    client.patch(f"/api/sources/{skipped}", json={"excluded": True})
    attach(client, 1 + n % 3, b"other assignment")
    ai = AsyncMock(return_value=(reply(n, "[S2 p.1]"), False))
    monkeypatch.setattr(ApiEngine, "_request", ai)
    if mode == "api":
        client.patch("/api/settings", json=CONFIG)
    doc = create(client, n, mode)
    url = f"/api/study-docs/{doc['id']}"
    if mode == "api":
        ready = drain(client, doc)
        prompt = ai.await_args.args[0]
        assert client.get(url + "/bundle.md").status_code == 409
        assert client.post(url + "/paste", json={"markdown": reply(n)}).status_code == 409
    else:
        prompt = client.get(url + "/bundle.md").text
        assert prompt == doc["bundle"]["copy_text"] == client.get(url).json()["bundle"]["copy_text"]
        assert (
            client.post(url + "/paste", json={"markdown": "## 本周结论\nwrong"}).status_code == 422
        )
        ready = paste(client, doc, reply(n, "[S2 p.1]"))
        assert not ai.called
    title, description, due, method, ext, task = TASKS[n - 1]
    for wanted in (
        "S1 · Canvas 作业页",
        "S2 · brief.html",
        "S3 · lesson.html",
        description,
        "Detailed instructions",
        "linked weekly course file",
        "【全文完】",
        "禁止代写论点、正文段落、详细提纲正文、示例答案、代码或题目答案",
        "小题",
        *(
            (
                "不含路径",
                "英文原式",
                "中文白话解释",
                "中文（英文原词）",
                "评分标准（Rubric）",
                "自然流畅的简体中文",
                *GUIDE_V4,
            )
            if ext
            else (*ASSESSMENT, "不猜题、不解题")
        ),
    ):
        assert wanted in prompt
    for unwanted in (
        "private-script",
        "other assignment",
        "unlinked",
        "private-excluded",
        CONFIG["llm_api_key"],
    ):
        assert unwanted not in prompt
    if ext:
        assert "All criteria met" in prompt
    assert not ready["warnings"]
    path = Path(ready["docx_path"])
    assert path == paths.output_dir() / f"demo/05_作业解析/{files.safe_name(title)}_作业解析.docx"
    word = Document(path)
    assert word.styles["Normal"].paragraph_format.line_spacing == Pt(19)
    facts = {r.cells[0].text: r.cells[1].text for r in word.tables[0].rows[1:]}
    assert facts["作业名称"] == title and facts["满分"] == "100"
    assert facts["截止时间"] == due[:10] + " 17:00（堪培拉时间 Australia/Canberra）"
    assert method in facts["提交方式"]
    assert facts["Canvas 链接"] == f"https://example.invalid/assignments/{n}"
    if ext:
        assert facts["分组占比"] == "Coursework 分组共占 20%（2 项）"
        assert facts["允许文件类型"] == ext
        criteria = word.tables[1]
        assert criteria.cell(1, 0).text == "Document **quality**\nCheck | format"
        assert criteria.cell(1, 1).text == "15"
        assert criteria.cell(1, 2).text == "15 · Excellent · All criteria met\n0 · Incomplete"
        assert criteria.cell(2, 0).text == "Original work"
    else:
        assert "线下或免线上提交" in facts["提交方式"]
        assert facts["分组占比"] == "本项不计入总评"
        assert len(word.tables) == 1
    paragraphs = [p.text for p in word.paragraphs]
    assert [h for h in paragraphs if h in GUIDE] == list(GUIDE)
    order = ["生成说明", "作业信息", "评分标准原文", *GUIDE, "来源对照"]
    positions = [paragraphs.index(heading) for heading in order]
    assert positions == sorted(positions)
    text = "\n".join(paragraphs)
    assert task in text and "[S2 p.1]" in text and "截止前 7 天" in text
    assert not any(
        t in text for t in ("示例答案", "def main", "题目答案", "自测题答案", "第 None 周")
    )
    detail = client.get(url).json()
    assert detail["kind"] == "guide" and detail["week"] is None and detail["assignment_id"] == n
    assert task in detail["markdown"] and "【全文完】" not in detail["markdown"]
    item = client.get(BASE + str(n)).json()["guide"]
    assert item["state"] == "ready" and item["ready_doc_id"] == doc["id"] and not item["stale"]
    assert (
        client.get(f"/api/courses/1/study-docs/bundles.zip?doc_ids={doc['id']}").status_code == 404
    )
    opened = []
    monkeypatch.setattr(files, "system_open", opened.append)
    assert client.post("/api/open", json={"type": "study_doc", "id": doc["id"]}).is_success
    assert opened == [path]


@pytest.mark.parametrize("mode", ["api", "web"])
def test_unread_guide_attachments_warn_without_sending_or_false_staleness(
    client, monkeypatch, mode
):
    seed()
    names = ["Assignment brief.pdf", "workbook.xlsx", "broken.pdf"]
    ids = [
        attach(client, 1, make_pdf([b"private scan"]), names[0]),
        attach(client, 1, b"secret spreadsheet", names[1]),
        attach(client, 1, b"bad private data", names[2]),
    ]
    attach(client, 1, b"Readable details", "details.html")
    ai = AsyncMock(return_value=(reply(), False))
    monkeypatch.setattr(ApiEngine, "_request", ai)
    client.patch("/api/settings", json=CONFIG)
    doc = create(client, mode=mode)
    url = f"/api/study-docs/{doc['id']}"
    if mode == "api":
        ready = drain(client, doc)
        prompt = ai.await_args.args[0]
    else:
        assert doc["bundle"]["attach_originals"] == names
        assert client.get(url).json()["bundle"]["attach_originals"] == names
        prompt = client.get(url + "/bundle.md").text
        ready = paste(client, doc, reply())
    assert "S2 · details.html" in prompt and "Readable details" in prompt
    assert not any(
        text in prompt
        for text in [*names, "private scan", "secret spreadsheet", "bad private data"]
    )
    with closing(db.connect()) as conn:
        snapshot = json.loads(conn.execute("SELECT sources FROM study_docs").fetchone()[0])
    assert [s["id"] for s in snapshot[2:]] == ids
    assert [s["unread"] for s in snapshot[2:]] == ["no_text", "unsupported", "error"]
    assert all(s["cache"] is None for s in snapshot[2:])
    assert client.get(url).json()["warnings"] == ready["warnings"]
    assert [w["code"] for w in ready["warnings"]] == ["unread_pages"] * 3
    paragraphs = [p.text for p in Document(ready["docx_path"]).paragraphs]
    for name, warning in zip(names, ready["warnings"], strict=True):
        message = warning["message"]
        assert name in message and "未读取" in message
        assert (
            paragraphs.index("生成说明") < paragraphs.index(message) < paragraphs.index("作业信息")
        )
    assert not client.get(BASE + "1").json()["guide"]["stale"]
    client.delete(f"{BASE}1/sources/{ids[1]}")
    assert client.get(BASE + "1").json()["guide"]["stale"]


def test_title_only_unavailable_and_configuration_preflight(client):
    seed()
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE assignments SET description='<p>&nbsp;</p>',rubric='[]' WHERE id=1")
    attach(client, 1, b"unsupported", "scan.xyz")
    attach(client, 1, b"<p></p>", "empty.html")
    for mode in ["web", "api"]:
        assert create(client, 1, mode, 422)["error"]["code"] == "no_brief"
    assert client.get(BASE + "1").json()["guide"]["blocked_reason"] == "no_brief"
    assert create(client, 99, "web", 404)["error"]["code"] == "assignment_not_found"
    attach(client, 1)
    assert create(client, 1, "api", 422)["error"]["code"] == "llm_not_configured"
    with closing(db.connect()) as conn, conn:
        assert not conn.execute("SELECT * FROM study_docs").fetchall()
        conn.execute("UPDATE assignments SET description='' WHERE id=2")
    assert "S2 · brief.html" in create(client)["bundle"]["copy_text"]
    assert "All criteria met" in create(client, 2)["bundle"]["copy_text"]


def test_web_snapshot_stale_and_annotation_protection_on_forced_redo(client, monkeypatch):
    seed()
    doc = create(client)
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE assignments SET group_weight=45 WHERE id=1")
    assert client.get(BASE + "1").json()["guide"]["stale"]
    ready = paste(client, doc, reply())
    old = Path(ready["docx_path"])
    assert "20%" in Document(old).tables[0].cell(4, 1).text
    old.write_bytes(b"my annotations")
    client.patch("/api/settings", json=CONFIG)
    monkeypatch.setattr(ApiEngine, "_request", AsyncMock(return_value=(reply(), False)))
    redo = create(client, 1, "api")
    new = Path(drain(client, redo)["docx_path"])
    assert new == old.with_stem(old.stem + "_v2") and old.read_bytes() == b"my annotations"
    assert "45%" in Document(new).tables[0].cell(4, 1).text
    assert not client.get(BASE + "1").json()["guide"]["stale"]
    again = create(client, 1, "api")
    assert drain(client, again)["docx_path"] == str(new)
    assert again["id"] != redo["id"]
    attach(client, 1)
    assert client.get(BASE + "1").json()["guide"]["stale"]


def test_audit_soft_wrap_exact_threshold_and_word_notice(client):
    seed()
    doc = create(client)
    para = " ".join(["unique"] * 40)
    raw = reply(citation="[S42 p.3]").replace("【全文完】", f"{para}\n{para}")
    ready = paste(client, doc, raw)
    warnings = {w["code"]: w["message"] for w in ready["warnings"]}
    assert {
        "invalid_source",
        "missing_source",
        "possible_ghostwriting",
        "possible_truncation",
    } <= warnings.keys()
    paragraphs = [p.text for p in Document(ready["docx_path"]).paragraphs]
    assert paragraphs[2] == "生成说明"
    assert all(paragraphs.index(w) < paragraphs.index("作业信息") for w in warnings.values())
    for count, source_text in [(79, ""), (80, para + " " + para)]:
        text = "## 具体要求\n" + "unique " * count + "[S1]\n【全文完】"
        result = audit(parse(text), "guide", [Source("S1", "page", source_text)])
        assert [w.code for w in result.warnings] == ["missing_sections"]
    long = audit(parse("## 提交清单\n" + "字" * 3100), "guide", [])
    assert "over_length" in {w.code for w in long.warnings}


@pytest.mark.parametrize("prefix", ["> ", "> [!note] ", "> [!exam] "])
def test_guide_audit_combines_adjacent_quoted_lines(prefix):
    line = "unverified " * 40
    text = f"## 具体要求\n{prefix}{line}[S1]\n> {line}[S1]\n【全文完】"
    for corpus, expected in [("", True), (line * 2, False)]:
        result = audit(parse(text), "guide", [Source("S1", "page", corpus)])
        assert ("possible_ghostwriting" in {w.code for w in result.warnings}) is expected


def test_queue_deduplicates_and_rechecks_unlinked_material(client, monkeypatch):
    seed()
    linked = attach(client, 2)
    client.patch("/api/settings", json=CONFIG)
    started = Event()

    async def wait(prompt):
        started.set()
        await asyncio.Event().wait()

    ai = AsyncMock(side_effect=wait)
    monkeypatch.setattr(ApiEngine, "_request", ai)
    first = create(client, 1, "api")
    assert started.wait(4)
    assert create(client, 1, "api", 409)["error"]["code"] == "already_generating"
    second = create(client, 2, "api")
    assert client.get(BASE + "2").json()["guide"]["state"] == "generating"
    assert client.delete(f"{BASE}2/sources/{linked}").is_success
    assert client.post(f"/api/jobs/{first['job_id']}/cancel").json()["status"] == "cancelled"

    async def finished():
        state = client.app.state
        async with asyncio.timeout(5), state.events.subscribe() as queue:
            while second["job_id"] in state.jobs.pending:
                await queue.get()

    client.portal.call(finished)
    assert client.get(f"/api/jobs/{second['job_id']}").json()["error_code"] == "materials_changed"
    assert ai.call_count == 1 and not list(paths.output_dir().rglob("*.docx"))


def test_renamed_task_uses_current_safe_title_and_retains_first_export(client):
    seed()
    n = 2
    attach(client, n)
    first = Path(paste(client, create(client, n), reply())["docx_path"])
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE assignments SET title='Revised:Task' WHERE id=2")
    assert client.get(BASE + str(n)).json()["guide"]["stale"]
    second = Path(paste(client, create(client, n), reply())["docx_path"])
    assert second.name == "RevisedTask_作业解析.docx"
    assert first.is_file() and first.name == "LabCode2_作业解析.docx"
    assert "17:00" in Document(second).tables[0].cell(2, 1).text


def test_long_guides_keep_guardrails_during_mapping_and_download(client, monkeypatch):
    seed()
    client.patch("/api/settings", json={**CONFIG, "context_length": 10000})
    attach(client, 1, b"assignment material " * 3200)
    web = create(client)
    assert web["bundle"]["delivery"] == "file"
    assert (
        "禁止代写" in web["bundle"]["copy_text"] and "不要写页码" not in web["bundle"]["copy_text"]
    )
    bundle = client.get(f"/api/study-docs/{web['id']}/bundle.md")
    assert len(bundle.text) > 60000 and "禁止代写" in bundle.text
    prompts = []

    async def answer(self, prompt):
        prompts.append(prompt)
        if "## 任务要求" in prompt:
            return reply(), False
        return "核对材料 [S2 p.1]", False

    monkeypatch.setattr(ApiEngine, "_request", answer)
    drain(client, create(client, 1, "api"))
    assert len(prompts) > 2 and all("禁止代写" in prompt for prompt in prompts)
    assert "证据笔记" in prompts[-1] and "S2 · brief.html" in prompts[-1]


def test_task_links_are_course_scoped_and_guides_use_their_own_endpoint(client):
    seed()
    other = client.post("/api/courses", json={"code": "ABC", "name": "Another"}).json()["id"]
    data = {"course_id": other, "kind": "task", "assignment_id": 1}
    response = client.post("/api/sources", data=data, files={"file": ("brief.html", b"private")})
    assert response.status_code == 422 and response.json()["error"]["code"] == "course_mismatch"
    assert not list(paths.output_dir().rglob("brief.html"))
    source = attach(client, None, course_id=other)
    for method in ("PUT", "DELETE"):
        assert client.request(method, f"{BASE}1/sources/{source}").status_code == 422
    assert not client.get(BASE + "1").json()["sources"]
    weekly = {"week": 1, "kind": "guide"}
    assert (
        client.post("/api/study-docs", json={"course_id": 1, "mode": "web", **weekly}).status_code
        == 422
    )
    assert (
        client.post(
            "/api/courses/1/study-docs/batch", json={"mode": "web", "items": [weekly]}
        ).status_code
        == 422
    )
    with closing(db.connect()) as conn:
        assert not conn.execute("SELECT id FROM study_docs").fetchall()
        assert not conn.execute("SELECT * FROM assignment_sources").fetchall()


def test_task_upload_folder_and_shared_safe_word_basename(client):
    seed()
    source = attach(client, 1, name="Week 3 requirements.html")
    with closing(db.connect()) as conn, conn:
        record = conn.execute("SELECT path, week FROM sources WHERE id=?", (source,)).fetchone()
        assert Path(record["path"]).parent == paths.output_dir() / "demo/05_作业解析/附件"
        assert record["week"] is None
        conn.execute("UPDATE assignments SET title='CAT: Report' WHERE id=2")
    result = client.get("/api/courses/1/weeks").json()
    assert not result["weeks"] and result["module_groups"][0]["kind"] == "assignment"
    first = Path(paste(client, create(client, 1), reply())["docx_path"])
    second = Path(paste(client, create(client, 2), reply(2))["docx_path"])
    assert second == first.with_stem(first.stem + "_v2")
    assert Document(first).tables[0].cell(1, 1).text == "CAT Report"
    assert Document(second).tables[0].cell(1, 1).text == "CAT: Report"
    assert Path(paste(client, create(client, 1), reply())["docx_path"]) == first
    assert client.get("/api/overview").json()["week"] is None
