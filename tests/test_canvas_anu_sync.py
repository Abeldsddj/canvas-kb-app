"""Offline Canvas module and assignment tests with synthetic IDs and content."""

import json
from collections import Counter
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from test_canvas_sync import _run

from canvas_kb import db
from canvas_kb.ingest.extract import cache_path
from canvas_kb.ingest.week import slide_week


def _a(fid):
    return f'<a href="/courses/88/files/{fid}/download?download_frd=1">file</a>'


class Campus:
    def __init__(self):
        self.counts = Counter()
        self.course = {"id": 88, "name": "Demo", "apply_assignment_group_weights": True}
        self.titles = {}
        self.folder_ids = {}
        self.resources = {
            "modules": [],
            "files": [],
            "folders": [],
            "assignment_groups": [{"id": 3, "name": "Written", "group_weight": 25}],
            "assignments": [],
            "front_page": 404,
        }

    def __call__(self, request):
        assert request.method == "GET"
        path = request.url.path.removeprefix("/api/v1/").removeprefix("courses/88/")
        self.counts[path] += 1
        if path == "courses":
            return httpx.Response(200, json=[self.course])
        if path.startswith("files/"):
            fid = int(path.split("/")[-1])
            return httpx.Response(200, json=self.file(fid))
        if path.startswith("/data/"):
            return httpx.Response(200, text=f"<p>{path}</p>")
        data = self.resources[path]
        return httpx.Response(data) if isinstance(data, int) else httpx.Response(200, json=data)

    def file(self, fid):
        return {
            "id": fid,
            "display_name": self.titles.get(fid, f"Reading {fid}.html"),
            "url": f"/data/{fid}",
            "folder_id": self.folder_ids.get(fid),
            "updated_at": "2026-07-01T12:00:00Z",
        }

    def run(self, client):
        job, _ = client.portal.call(_run, self)
        assert job.status == "succeeded", job
        return job.result


def rows():
    with closing(db.connect()) as conn:
        return {int(r["external_id"]): r for r in conn.execute("SELECT * FROM sources")}


def test_assignment_module_preference_and_refresh(client):
    mock = Campus()
    mock.resources["assignments"] = [
        {"id": 70, "name": "Week 3 Quiz"},
        {"id": 71, "name": "Essay"},
        {"id": 72, "name": "Project"},
    ]
    quiz = {"type": "Assignment", "content_id": 70}
    essay = {"type": "Assignment", "content_id": 71}
    mock.resources["modules"] = [
        {"name": "  ", "items": [essay]},
        {"name": "Assessments", "items": [quiz, essay]},
        {"name": "Other", "items": [essay]},
        {"name": "Week 5", "items": [dict(quiz, content_id="70"), {"type": "Assignment"}]},
        {"name": "Week 8", "items": [quiz, {"type": "Quiz", "content_id": 72}]},
    ]

    def placements():
        mock.run(client)
        return {
            item["canvas_id"]: (item["module_name"], item["week"])
            for item in client.get("/api/assignments?course_id=1").json()
        }

    expected = {70: ("Week 5", 5), 71: ("Assessments", None), 72: (None, None)}
    assert placements() == expected
    assert not client.get("/api/courses/1/weeks").json()["weeks"]
    mock.resources["modules"] = 403
    assert placements() == expected
    mock.resources["modules"] = [{"name": "Week 7", "items": [essay]}]
    assert placements() == {70: (None, 3), 71: ("Week 7", 7), 72: (None, None)}
    mock.resources["modules"] = []
    assert placements()[71] == (None, None)


@pytest.mark.parametrize("denial", [403, 404])
def test_bare_files_require_course_ownership_and_never_move_another_course(client, denial):
    calls = Counter()
    allowed = False

    def handle(request):
        path = request.url.path.removeprefix("/api/v1/")
        calls[path] += 1
        if path == "courses":
            return httpx.Response(200, json=[{"id": 2, "name": "B"}, {"id": 1, "name": "A"}])
        if path == "courses/2/modules":
            module = {"name": "Week 3", "items": [{"type": "File", "content_id": 500}]}
            return httpx.Response(200, json=[module])
        if path == "courses/1/front_page":
            return httpx.Response(200, json={"body": '<a href="/files/500/download">B</a>'})
        if path == "courses/1/assignments":
            task = {"id": 4, "name": "Task", "description": '<a href="/api/v1/files/501">A</a>'}
            return httpx.Response(200, json=[task])
        if path == "courses/1/files/500" and not allowed:
            return httpx.Response(denial)
        if path in ("files/500", "courses/1/files/500", "courses/1/files/501"):
            return httpx.Response(200, json=Campus().file(int(path.split("/")[-1])))
        if path.startswith("/data/"):
            return httpx.Response(200, text=path)
        return httpx.Response(200, json=[])

    job, _ = client.portal.call(_run, handle)
    assert job.status == "succeeded" and job.result["downloaded"] == 2
    (skip,) = job.result["skipped_items"]
    assert str(denial) in skip["reason"] and "当前课程" in skip["reason"]
    assert calls["courses/1/files/500"] == calls["courses/1/files/501"] == 1
    assert not calls["files/501"]
    first = rows()
    assert first[501]["course_id"] == 2
    original = Path(first[500]["path"])
    assert first[500]["course_id"] == 1 and first[500]["week"] == 3
    assert original.parent.name == "W03"
    # Even a misleading successful response cannot move a source on a later A-only sync.
    allowed = True
    job, _ = client.portal.call(lambda: _run(handle, course_ids=[2]))
    assert job.status == "succeeded" and job.result["downloaded"] == 0
    assert "另一门课程" in job.result["skipped_items"][0]["reason"]
    assert dict(rows()[500]) == dict(first[500])
    assert original.read_text() == "/data/500" and calls["/data/500"] == 1


def test_bare_links_cannot_fall_back_to_unscoped_or_mismatched_responses(client):
    def handle(request):
        path = request.url.path.removeprefix("/api/v1/")
        if path == "courses":
            return httpx.Response(200, json=[{"id": 88, "name": "Demo"}])
        if path == "courses/88/front_page":
            links = "".join(f'<a href="/files/{i}">file</a>' for i in (1, 2, 3))
            return httpx.Response(200, json={"body": links})
        if path == "courses/88/files":
            # An overlapping inventory entry must not undo a bare link's verification.
            return httpx.Response(200, json=[Campus().file(1)])
        if path == "courses/88/files/1":
            return httpx.Response(302, headers={"Location": "/api/v1/files/1"})
        if path == "courses/88/files/2":
            return httpx.Response(200, json=Campus().file(42))
        if path == "courses/88/files/3":
            return httpx.Response(200, json={**Campus().file(3), "course_id": 77})
        assert path in (
            "courses/88/assignment_groups",
            "courses/88/modules",
            "courses/88/assignments",
            "courses/88/folders",
        )
        return httpx.Response(200, json=[])

    job, _ = client.portal.call(_run, handle)
    assert job.status == "succeeded" and job.result["skipped_count"] == 3
    assert not job.result["downloaded"] and not rows()


def test_homepage_rowspans_and_assignment_attachments(client):
    class HiddenAttachments(Campus):
        def file(self, fid):
            # 19 homepage readings and 10 assignment-only files are hidden from Files.
            return {**super().file(fid), "hidden_for_user": fid <= 19 or fid >= 28}

    mock = HiddenAttachments()
    table = "<table><tr><th>Topic</th><th>Week</th><th>Reading</th></tr>"
    for n in range(1, 10):
        table += (
            f'<tr><td rowspan="3">topic</td><td rowspan="3">{n}</td><td>{_a(n * 3 - 2)}</td></tr>'
            f"<tr><td>{_a(n * 3 - 1)}</td></tr><tr><td>{_a(n * 3)}</td></tr>"
        )
    mock.resources["front_page"] = {"url": "schedule", "title": "Home", "body": table + "</table>"}
    mock.resources["modules"] = [
        {"name": "Information", "items": [{"type": "Page", "page_url": "schedule"}]}
    ]
    mock.resources["files"] = 403
    body = "".join(_a(n) for n in range(28, 38)) + '<a href="/courses/77/files/99">other</a>'
    mock.resources["assignments"] = [
        {"id": 7, "name": "Assessment 1", "description": body},
        *({"id": key, "name": f"Quiz {key}", "description": None} for key in range(100, 137)),
    ]
    result = mock.run(client)
    assert result["downloaded"] == 37 and result["skipped_count"] == 1
    assert mock.counts["folders"] == mock.counts["front_page"] == 1
    assert not mock.counts["pages/schedule"] and not mock.counts["files/99"]
    data = rows()
    assert set(data) == set(range(1, 38))
    for n in range(1, 28):
        assert data[n]["week"] == (n + 2) // 3 and data[n]["kind"] == "slide"
        assert Path(data[n]["path"]).is_file()
    for n in range(28, 38):
        assert data[n]["kind"] == "task" and data[n]["week"] is None
        assert Path(data[n]["path"]).is_file()
    items = client.get("/api/assignments").json()
    assert len(items) == 38 and items[0]["title"] == "Assessment 1"
    assert len(client.get("/api/assignments/1").json()["sources"]) == 10
    assert [g["kind"] for g in client.get("/api/courses/1/weeks").json()["module_groups"]] == [
        "assignment"
    ]


def test_all_placements_and_priorities(client):
    mock = Campus()
    mock.titles = {1: "W10S1.html", 2: "Topic03_x.html"}
    mock.folder_ids = dict.fromkeys(range(1, 4), 5)
    mock.resources.update(
        modules=[
            {"name": name, "items": [{"type": "File", "content_id": 1}]}
            for name in ("Week 13 (Non-teaching)", "Week 6", "Week 7")
        ],
        files=[mock.file(1)],
        folders=[{"id": 5, "full_name": "course files/Readings/W4"}],
        front_page={
            "url": "only-home",
            "body": "<table><tr><td>周次</td><td>标题</td></tr>"
            + "".join(
                f"<tr><td>{week}</td><td>{_a(i)}</td></tr>"
                for i, week in enumerate(("8", "8", "8", "1-2", "Break", "第9周"), 1)
            )
            + "</table>",
        },
        assignments=[{"id": 13, "name": "Work", "description": _a(1)}],
    )
    assert mock.run(client)["downloaded"] == 6
    data = rows()
    assert [data[i]["week"] for i in range(1, 7)] == [6, 3, 4, None, None, 9]
    assert mock.counts["/data/1"] == 1


@pytest.mark.parametrize(
    ("name", "week"),
    [
        ("W10S1", 10),
        ("Topic03_x", 3),
        ("Topic01Lesson01", 1),
        ("topic03lesson04.pdf", 3),
        ("Topic03A", 3),
        ("Topic02Sample-Reading2000.pdf", 2),
        ("Topic02sample", None),
        ("Topic2026Reading", None),
        ("Topic123X", None),
        ("Topic2026", None),
        ("SubTopic03", None),
        ("Tutorial 3", None),
        ("Ready Reckoner 04", None),
    ],
)
def test_week_boundaries(name, week):
    assert slide_week(name) == week
    assert slide_week(name, "Week 13 (Non-teaching)") == week
    assert slide_week(name, "第13周 非教学") == week
    assert slide_week(name, "Week 8") == 8


def test_reclassify_without_redownloading_or_reverting_user_choices(client):
    mock = Campus()
    mock.resources["files"] = [mock.file(n) for n in (1, 2, 3)]
    assert mock.run(client)["downloaded"] == 3
    before = rows()
    manual = before[3]["id"]
    assert client.patch(f"/api/sources/{manual}", json={"week": 5}).is_success
    mock.resources["modules"] = [
        {"name": "Topic01Lesson01", "items": [{"type": "File", "content_id": 1}]},
        {"name": "Week 9", "items": [{"type": "File", "content_id": n} for n in (2, 3)]},
    ]
    cache = cache_path(before[2]["sha256"], ".html")
    cache.unlink()
    assert mock.run(client)["downloaded"] == 0
    after = rows()
    assert after[1]["week"] == 1 and Path(after[1]["path"]).parent.name == "W01"
    assert after[2]["week"] == 9 and Path(after[2]["path"]).parent.name == "W09"
    assert cache.is_file()
    assert after[3]["assigned_by"] == "user" and after[3]["week"] == 5
    assert Path(after[3]["path"]).parent.name == "W05"
    for n in (1, 2):
        assert Path(after[n]["path"]).is_file() and not Path(before[n]["path"]).exists()
    assert all(mock.counts[f"/data/{n}"] == 1 for n in before)


@pytest.mark.parametrize("status", [403, 404])
def test_front_page_and_folders_are_optional(client, status):
    mock = Campus()
    mock.resources.update(front_page=status, folders=status, files=[mock.file(1)])
    result = mock.run(client)
    assert not result["partial"] and result["downloaded"] == 1
    assert mock.counts["front_page"] == mock.counts["folders"] == 1


def test_replaced_assignment_links_without_files_inventory(client):
    mock = Campus()
    first = {"id": 1, "name": "Old title", "description": _a(10) + _a(12) + _a(13)}
    second = {"id": 2, "name": "Shared", "description": _a(10)}
    mock.resources.update(files=403, assignments=[first, second])
    mock.run(client)
    data = rows()
    url = "/api/assignments/1"
    assert client.put(f"{url}/sources/{data[12]['id']}").is_success
    assert client.delete(f"{url}/sources/{data[13]['id']}").is_success

    def linked(aid):
        return {s["id"] for s in client.get(f"/api/assignments/{aid}").json()["sources"]}

    first.update(locked_for_user=True, description="<p></p>")
    mock.run(client)
    assert linked(1) == {data[10]["id"], data[12]["id"]}
    mock.resources["assignments"] = 500
    mock.run(client)
    assert linked(1) == {data[10]["id"], data[12]["id"]}
    mock.resources["assignments"] = [first, second]
    second["description"] = ""
    mock.run(client)
    assert not linked(2) and data[10]["id"] in linked(1)
    first.update(name="New title", locked_for_user=False, description=_a(11))
    mock.run(client)
    assert linked(1) == {rows()[11]["id"], data[12]["id"]}
    assert Path(data[10]["path"]).is_file()
    with closing(db.connect()) as conn:
        assert dict(
            conn.execute("SELECT source_id,linked FROM assignment_sources WHERE assigned_by='user'")
        ) == {data[12]["id"]: 1, data[13]["id"]: 0}


def test_group_failure_preserves_weights_but_successful_empty_list_clears_them(client):
    mock = Campus()
    mock.resources["assignments"] = [{"id": 1, "name": "Essay", "assignment_group_id": 3}]
    mock.run(client)
    url = "/api/assignments/1"
    group = {"name": "Written", "weight": 25, "count": 1}
    assert client.get(url).json()["group"] == group
    mock.resources["assignment_groups"] = 500
    assert mock.run(client)["partial"]
    assert client.get(url).json()["group"] == group
    mock.resources["assignment_groups"] = []
    mock.run(client)
    assert client.get(url).json()["group"] is None


@pytest.mark.parametrize("rediscovered_later", [False, True])
def test_superseded_brief_in_modules_cannot_relink_by_name(client, rediscovered_later):
    mock = Campus()
    mock.titles = {10: "Assignment 1 brief.html", 11: "Updated instructions.html"}
    item = {"id": 1, "name": "Assignment 1", "description": _a(10)}
    mock.resources.update(
        assignments=[item],
        files=403,
        modules=[{"name": "Week 4", "items": [{"type": "File", "content_id": 10}]}],
    )
    mock.run(client)
    old = rows()[10]["id"]
    url = "/api/assignments/1"
    assert [s["id"] for s in client.get(url).json()["sources"]] == [old]
    if rediscovered_later:
        modules = mock.resources["modules"]
        mock.resources["modules"] = []
    else:
        # A temporary outage can leave the source with only its module placement.
        mock.resources["assignments"] = 500
        mock.run(client)
        mock.resources["assignments"] = [item]
    item["description"] = _a(11)
    if rediscovered_later:
        mock.run(client)
        mock.resources["modules"] = modules
    for _ in range(2):
        mock.run(client)
        detail = client.get(url).json()
        assert [s["title"] for s in detail["sources"]] == [mock.titles[11]]
        assert [s["id"] for s in detail["suggestions"]] == [old]
    item["description"] = _a(10)
    mock.run(client)
    assert [s["id"] for s in client.get(url).json()["sources"]] == [old]


def test_multi_source_rules_metadata_and_user_unlink(client):
    mock = Campus()
    body = _a(1) + _a(2)
    rubric = [{"description": "Quality", "points": 9}]
    first = {
        "id": 7,
        "name": "Assessment 1: Proposal",
        "description": body,
        "rubric": rubric,
        "points_possible": 100,
        "assignment_group_id": 3,
        "submission_types": ["on_paper", "none"],
        "allowed_extensions": ["pdf"],
        "omit_from_final_grade": True,
        "due_at": "2026-08-25T01:00:00Z",
        "submission": {"workflow_state": "submitted", "grade": "private"},
    }
    second = {
        "id": 8,
        "name": "Presentation",
        "submission_types": ["external_tool"],
        "assignment_group_id": 3,
        "description": _a(2),
    }
    mock.titles = {
        1: "notes.html",
        2: "reading.html",
        3: "Assessment01 brief.html",
        4: "Presentation Rubric.html",
        5: "Report.html",
        6: "Quiz.html",
        7: "marking criteria.html",
        8: "评分标准.html",
    }
    mock.resources["modules"] = [
        {"name": "Week 8", "items": [{"type": "File", "content_id": n} for n in range(2, 9)]}
    ]
    mock.resources["assignments"] = [first, second]
    assert mock.run(client)["downloaded"] == 8
    data = rows()
    detail = client.get("/api/assignments/1").json()
    assert detail["description"] == body and detail["rubric"] == rubric
    assert detail["allowed_extensions"] == ["pdf"] and detail["omit_from_final_grade"]
    assert (
        detail["offline"] and detail["points"] == 100 and detail["submission_state"] == "submitted"
    )
    assert "private" not in str(detail)
    assert detail["group"] == {"name": "Written", "weight": 25, "count": 2}
    assert detail["guide"]["state"] == "available"
    item = client.get("/api/assignments").json()[0]
    assert item["group"] == detail["group"]
    assert item["group_name"] == "Written" and item["group_weight"] == 25
    assert item["submission_types"] == ["on_paper", "none"] and item["offline"]
    assert item["html_url"] == "https://canvas.invalid/courses/88/assignments/7"
    other = client.get("/api/assignments/2").json()
    assert not other["offline"]
    assert {s["title"] for s in detail["sources"]} == {mock.titles[i] for i in (1, 2, 3)}
    assert {s["title"] for s in other["sources"]} == {mock.titles[i] for i in (2, 4)}
    assert {s["title"] for s in detail["suggestions"]} >= {"Report.html", "Quiz.html"}
    assert {n for n, r in data.items() if r["kind"] == "task"} == {1}
    assert {r["week"] for r in data.values() if r["kind"] == "slide"} == {8}
    assert client.patch("/api/assignments/1", json={"title": "no"}).status_code == 422
    url = f"/api/assignments/1/sources/{data[1]['id']}"
    assert client.delete(url).is_success
    first.update(locked_for_user=True, description="")
    mock.course["apply_assignment_group_weights"] = False
    assert mock.run(client)["downloaded"] == 0
    detail = client.get("/api/assignments/1").json()
    assert detail["description"] == body and detail["group"]["weight"] is None
    assert data[1]["id"] not in {s["id"] for s in detail["sources"] + detail["suggestions"]}
    with closing(db.connect()) as conn:
        assert conn.execute(
            "SELECT linked,assigned_by FROM assignment_sources WHERE source_id=?", (data[1]["id"],)
        ).fetchone()[:] == (0, "user")
    assert client.put(url).is_success
    mock.resources["assignments"] = [first]
    mock.run(client)
    assert client.get("/api/assignments/2").status_code == 404
    assert len(client.get("/api/assignments").json()) == 1
    assert client.get("/api/assignments/1").json()["group"]["count"] == 1
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT missing FROM assignments WHERE id=2").fetchone()[0] == 1
    mock.resources["assignments"] = 403
    mock.run(client)
    assert len(client.get("/api/assignments").json()) == 1


def test_module_group_order_hidden_downloads_and_true_orphans(client):
    class HiddenFiles(Campus):
        def file(self, fid):
            data = super().file(fid)
            data.update(hidden_for_user=True, locked=True, locked_for_user=(fid == 41))
            if fid == 42:
                data.pop("url")
            return data

    mock = HiddenFiles()
    names = ["Course information", "Assessments", *[f"Assessment {n}" for n in range(1, 5)]]
    mock.titles = {
        2: "Week 3 Deferred Progress Report.html",
        3: "Week 4 Case.html",
        7: "Topic02Sample-Reading2000.html",
        8: "Week 3 mixed.html",
    }
    modules = [
        {"name": name, "position": i * 3, "items": [{"type": "File", "content_id": i}]}
        for i, name in enumerate(names, 1)
    ]
    modules[0]["items"] = [{"type": "Page", "page_url": "policies"}]
    modules[1]["items"].append({"type": "File", "content_id": 8})
    modules.append(
        {
            "name": "Week 6",
            "position": 25,
            "items": [
                {"type": "File", "content_id": 8},
                {"type": "File", "content_id": 40, "locked_for_user": True},
            ],
        }
    )
    mock.resources["modules"] = modules[::-1]
    mock.resources["pages/policies"] = {"title": "Policies", "body": _a(1)}
    mock.resources["files"] = 403
    mock.resources["front_page"] = {
        "title": "Home",
        "body": _a(7) + _a(9) + _a(10) + _a(41) + _a(42),
    }
    mock.resources["assignments"] = [
        {"id": 1, "name": "Assessment 1", "description": _a(3) + _a(10) + _a(11)}
    ]
    result = mock.run(client)
    assert result["downloaded"] == 11
    assert not any(mock.counts[f"/data/{i}"] for i in (40, 41, 42))
    assert mock.counts["files/40"] == 0
    data = rows()
    assert data[2]["week"] is data[3]["week"] is None
    assert data[2]["kind"] == "task" and data[8]["week"] == 6
    assert json.loads(data[1]["placements"]) == [
        {"via": "module", "name": names[0], "position": 3, "week": None},
        {"via": "page", "name": "Policies", "week": None},
    ]
    assert [p["position"] for p in json.loads(data[8]["placements"])] == [25, 6]
    url = "/api/courses/1/weeks"
    result = client.get(url).json()
    assert [w["week"] for w in result["weeks"]] == [2, 6]
    groups = result["module_groups"]
    assert [g["name"] for g in groups] == [*names, "作业相关资料", "课程首页资料"]
    assert [g["kind"] for g in groups] == ["module"] * 6 + ["assignment", "page"]
    assert [g["key"] for g in groups[-2:]] == ["assignment", "page"]
    assert [{s["id"] for s in g["sources"]} for g in groups] == [
        *({data[i]["id"]} for i in range(1, 7)),
        {data[10]["id"], data[11]["id"]},
        {data[9]["id"]},
    ]
    assert len({g["key"] for g in groups}) == len(groups)
    assert {s["id"] for s in client.get("/api/assignments/1").json()["sources"]} == {
        data[i]["id"] for i in (3, 10, 11)
    }
    orphan = client.post(
        "/api/sources",
        data={"course_id": 1, "kind": "slide"},
        files={"file": ("misc.html", b"orphan")},
    ).json()
    unsorted = client.get(url).json()["module_groups"][-1]
    assert (unsorted["name"], unsorted["key"], unsorted["kind"]) == (
        "未归类",
        "unsorted",
        "unsorted",
    )
    assert [s["id"] for s in unsorted["sources"]] == [orphan["id"]]
    client.patch(f"/api/sources/{orphan['id']}", json={"week": 1})
    moved = client.patch(f"/api/sources/{data[2]['id']}", json={"week": 8}).json()
    assert moved["kind"] == "slide" and moved["week"] == 8
    assert mock.run(client)["downloaded"] == 0
    response = client.get(url).json()
    assert [w["week"] for w in response["weeks"]] == [1, 2, 6, 8]
    assert "unsorted" not in {g["key"] for g in response["module_groups"]}
    assert "Assessments" not in {g["name"] for g in response["module_groups"]}
