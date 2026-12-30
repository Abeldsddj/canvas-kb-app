"""Offline Canvas scope matching and short Word exports with synthetic evidence."""

import json
from contextlib import closing
from unittest.mock import AsyncMock

import pytest
from docx import Document
from synthetic_pdf import make_pdf
from test_assignment_guide import CONFIG, attach, drain

from canvas_kb import db
from canvas_kb.study import scope, service
from canvas_kb.study.engine import ApiEngine
from canvas_kb.study.parse import ASSESSMENT, QUIZ


@pytest.mark.parametrize(
    ("title", "group", "expected"),
    [
        ("Final Exam", "", "exam"),
        ("Exam (in-person)", "Quizzes", "exam"),
        ("End of Semester Exam", "", "exam"),
        ("Mid-Semester Exam", "", "exam"),
        ("Midterm", "", "exam"),
        ("Assessment", "Final Exams", "exam"),
        ("Midterm Quiz", "", "exam"),
        ("Week 11 - Tutorial Quiz 10", "", "quiz"),
        ("Quiz A", "", "quiz"),
        ("A", "Weekly Quizzes", "quiz"),
        ("MCQ 2", "", "quiz"),
        ("Tutorial test", "", "quiz"),
        ("A", "Multiple choice", "quiz"),
        ("Example report", "Group projects", "assignment"),
        ("Practice Exam", "Exams", "assignment"),
        ("Presentation", "Labs", "assignment"),
        ("Contest", "Teamwork", "assignment"),
        ("Testing software", "Projects", "assignment"),
    ],
)
def test_classification(title, group, expected):
    assert scope.assessment_kind(title, group, ["external_tool"]) == expected


@pytest.fixture
def course(client):
    with closing(db.connect()) as conn, conn:
        conn.execute("""INSERT INTO courses(code,name,folder,time_zone)
                        VALUES('S1001','Tests','demo','Australia/Canberra'),
                              ('B1002','Other','other','UTC')""")
        conn.executemany(
            """INSERT INTO assignments(course_id,canvas_id,title,due_at,points,html_url,
               submission_types,group_name,group_weight,submission_state)
               VALUES(1,?,?,'2026-08-28T07:00:00Z',10,'https://example.invalid/test',
                      '["external_tool"]','Weekly Quizzes',10,'unsubmitted')""",
            [(n, f"Week {n + 1} - Tutorial Quiz {n}") for n in range(1, 12)],
        )
        conn.execute("""INSERT INTO assignments(course_id,canvas_id,title,html_url,points,
                     submission_types,group_name,group_weight,submission_state)
                     VALUES(1,12,'Final Exam','https://example.invalid/exam',100,
                     '["on_paper"]','Exam',50,'unsubmitted')""")
        conn.executemany(
            """INSERT INTO study_docs(course_id,week,kind,status,mode,created_at,
                 sources,prompt_version,audited_markdown) VALUES(1,?,?,'ready','api','t','[]','4',?)""",
            [
                (10, "review", "基础"),
                (11, "lecture", "- Quiz 10 allows two attempts.\n- Quiz 1 allows 4 attempts."),
                (1, "review", "other"),
            ],
        )
    for w in (1, 10, 11):
        attach(
            client,
            None,
            make_pdf([b"synthetic readable material " * 3]),
            f"W{w}_Topic.pdf",
            kind="slide",
            week=w,
        )
    return client


def test_local_scope_weight_ordinal_and_real_files(course):
    client = course
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE assignments SET title='Week 10 - Quiz 9' WHERE id=9")
        conn.execute("UPDATE assignments SET title='Week 11 - Quiz A (10%)' WHERE id=11")
        conn.execute(
            "UPDATE assignments SET title='In-class Quiz',omit_from_final_grade=1 WHERE id=1"
        )
        conn.execute("UPDATE assignments SET title='Week 11 - Quiz 9' WHERE id=2")
        conn.execute("UPDATE assignments SET title='Team Report',group_name='Projects' WHERE id=3")
    for flag in ("missing", "excluded"):
        sid = attach(client, None, name=flag + ".html", kind="slide", week=10)
        with closing(db.connect()) as conn, conn:
            conn.execute(f"UPDATE sources SET {flag}=1 WHERE id=?", (sid,))
    attach(client, None, name="Office hours.html", kind="slide", week=10)
    attach(client, None, name="Foreign.html", kind="slide", week=10, course_id=2)
    items = {item["id"]: item for item in client.get("/api/assignments").json()}
    item = items[10]
    assert item["assessment_kind"] == "quiz" and item["week"] == 11
    info = item["scope_guide"]
    assert info["weeks"] == [10, 11]
    assert info["recommended_slides"] == [
        {"source_id": 2, "week": 10, "title": "W10_Topic.pdf"},
        {"source_id": 3, "week": 11, "title": "W11_Topic.pdf"},
    ]
    assert info["review_weeks"] == [10] and info["lecture_weeks"] == [11]
    assert not info["has_rollup"]
    assert "第 10–11 周" in info["note"]
    assert items[9]["scope_guide"]["weeks"] == [10]  # no real W09
    assert items[11]["scope_guide"]["weeks"] == items[2]["scope_guide"]["weeks"] == [11]
    assert items[1]["scope_guide"]["weeks"] == [1, 10, 11]
    assert "不计入总评" in items[1]["scope_guide"]["weight_summary"]
    assert items[3]["assessment_kind"] == "assignment" and items[3]["scope_guide"] is None
    assert items[3]["guide"]["blocked_reason"] == "no_brief"
    for source in (1, 2):
        client.put(f"/api/assignments/1/sources/{source}")
    assert client.get("/api/assignments/1").json()["scope_guide"]["weeks"] == [1, 10]


@pytest.mark.parametrize("mode", ["api", "web"])
def test_quiz_immediate_word_without_key_bundle_or_job(course, mode, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("No client, model or credentials required for a title-only quiz")

    monkeypatch.setattr(service, "api_engine", forbidden)
    monkeypatch.setattr(service.settings, "llm_connection", forbidden)
    url = "/api/assignments/10"
    item = course.get(url).json()
    assert item["guide"]["state"] == "available" and item["guide"]["blocked_reason"] is None
    response = course.post(url + "/guide", json={"mode": mode})
    assert response.status_code == 200, response.text
    ready = response.json()
    assert ready["status"] == "ready" and not ready["warnings"]
    word = Document(ready["docx_path"])
    assert [p.text for p in word.paragraphs if p.style.name == "Heading 2"] == list(QUIZ)
    assert word.paragraphs[1].hyperlinks[0].address == "https://example.invalid/test"
    text = "\n".join(p.text for p in word.paragraphs)
    for token in (
        "满分 10",
        "Weekly Quizzes 占 10%",
        "共 11 项，单次约占 0.9%",
        "2026-08-28 17:00",
        "外部工具",
        "第 10–11 周",
        "W10_Topic.pdf",
        "W11_Topic.pdf",
        "课后复习",
        "老师上课讲什么",
        "Quiz 10 allows two attempts.",
    ):
        assert token in text
    assert "4 attempts" not in text and "W1_Topic" not in text
    assert not word.tables and len(word.paragraphs) < 20
    doc = course.get(f"/api/study-docs/{ready['id']}").json()
    assert not doc["job_id"] and not doc["bundle"] and "W11_Topic.pdf" in doc["markdown"]
    state = course.get(url).json()["guide"]
    assert state["state"] == "ready" and not state["stale"] and not state["blocked_reason"]
    with closing(db.connect()) as conn, conn:
        assert not conn.execute("SELECT 1 FROM jobs").fetchall()
        conn.execute("UPDATE sources SET excluded=1 WHERE id=2")
    assert course.get(url).json()["guide"]["stale"]


@pytest.mark.parametrize("mode", ["web", "api"])
def test_exam_uses_sample_rollup_and_last_recording_and_rejects_invented_rules(
    course, monkeypatch, mode
):
    sample = attach(
        course,
        None,
        make_pdf([b"synthetic sample directions and practice material"]),
        "Sample Exam.pdf",
    )
    attach(course, None, b"Foreign private", "Past Exam.html", course_id=2)
    unlinked = attach(course, None, b"Unlinked private", "Revision.html")
    course.delete(f"/api/assignments/12/sources/{unlinked}")
    attach(
        course,
        None,
        b"The final exam lasts 90 minutes.\n"
        + "".join(f"Other content. Sentence {n}. " for n in range(40)).encode(),
        "Revision.txt",
        week=11,
        kind="transcript",
    )
    with closing(db.connect()) as conn, conn:
        conn.execute("""INSERT INTO course_rollups(course_id,status,updated_at,full_markdown)
                      VALUES(1,'ready','t','- Final exam allows a calculator.\n- Unrelated private discussion.')""")
    url = "/api/assignments/12"
    exam = course.get(url).json()
    assert exam["assessment_kind"] == "exam" and exam["guide"]["state"] == "available"
    assert exam["guide"]["blocked_reason"] is None
    info = exam["scope_guide"]
    assert info["weeks"] == [1, 10, 11] and info["has_rollup"]
    assert "占总成绩 50%" in info["weight_summary"]
    assert info["recommended_slides"] == [
        {"source_id": sample, "week": None, "title": "Sample Exam.pdf"},
        {"source_id": 3, "week": 11, "title": "W11_Topic.pdf"},
    ]
    ai = AsyncMock(
        return_value=("## 基本信息\n## 考试结构与老师强调\n- 允许携带六本教材。\n【全文完】", False)
    )
    monkeypatch.setattr(ApiEngine, "_request", ai)
    course.patch("/api/settings", json=CONFIG)
    response = course.post(url + "/guide", json={"mode": mode})
    doc = response.json()
    if mode == "web":
        assert response.status_code == 201
        prompt = doc["bundle"]["copy_text"]
        result = course.post(
            f"/api/study-docs/{doc['id']}/paste", json={"markdown": ai.return_value[0]}
        ).json()
    else:
        assert response.status_code == 202
        result = drain(course, doc)
        prompt = ai.await_args.args[0]
    for token in (
        "synthetic sample directions",
        "Final exam allows a calculator.",
        "90 minutes",
        "W11_Topic.pdf",
    ):
        assert token in prompt
    assert "private" not in prompt and "Other content." not in prompt
    word = Document(result["docx_path"])
    assert [p.text for p in word.paragraphs if p.style.name == "Heading 2"] == list(ASSESSMENT)
    text = "\n".join(p.text for p in word.paragraphs)
    for token in (
        "占总成绩 50%",
        "线下纸笔",
        "Sample Exam.pdf",
        "W11_Topic.pdf",
        "全课录播",
        "calculator",
        "90 minutes",
    ):
        assert token in text
    assert "六本教材" not in text and not result["warnings"]
    assert not course.get(url).json()["guide"]["stale"]
    course.patch(f"/api/sources/{sample}", json={"excluded": True})
    assert course.get(url).json()["guide"]["stale"]


def test_light_quiz_with_prep_and_empty_exam_fallback(course, monkeypatch):
    course.patch("/api/settings", json=CONFIG)
    ai = AsyncMock(
        return_value=(
            "## 基本信息\n## 考试结构与老师强调\n- Only one attempt is allowed.\n【全文完】",
            False,
        )
    )
    monkeypatch.setattr(ApiEngine, "_request", ai)
    with closing(db.connect()) as conn, conn:
        conn.execute(
            "UPDATE assignments SET title='In-class Quiz (Individual - 20%)',submission_types=? WHERE id=10",
            (json.dumps(["online_quiz"]),),
        )
    attach(course, 10, b"Only one attempt is allowed.", "Prep Guide.html")
    for aid in (10, 12):
        response = course.post(f"/api/assignments/{aid}/guide", json={"mode": "api"})
        assert response.status_code == 202
        result = drain(course, response.json())
        text = "\n".join(p.text for p in Document(result["docx_path"]).paragraphs)
        if aid == 10:
            assert "Only one attempt is allowed." in text and "Prep Guide.html" in text
        else:
            assert "暂未在课件或录音中获取到具体题型安排" in text
            assert "Only one attempt" not in text
    assert ai.await_count == 2


def test_large_practice_paper_is_bounded_and_never_becomes_an_exam_rule(course, monkeypatch):
    course.patch("/api/settings", json={**CONFIG, "context_length": 8192})
    attach(
        course, None, b"Open book permitted.\n" + b"sample paper body " * 20000, "Past Exam.html"
    )
    with closing(db.connect()) as conn, conn:
        conn.execute("""UPDATE assignments SET description=
            'Calculators are not allowed. There are 12 questions.' WHERE id=12""")
    ai = AsyncMock(
        return_value=(
            (
                "## 基本信息\n## 考试结构与老师强调\n- Open book permitted.\n"
                "- allowed.\n- There are 12 questions.\n【全文完】"
            ),
            False,
        )
    )
    monkeypatch.setattr(ApiEngine, "_request", ai)
    doc = course.post("/api/assignments/12/guide", json={"mode": "api"}).json()
    ready = drain(course, doc)
    assert ai.await_count == 1 and len(ai.await_args.args[0]) < 8192
    text = "\n".join(p.text for p in Document(ready["docx_path"]).paragraphs)
    assert "Past Exam.html" in text and "There are 12 questions." in text
    assert "Open book permitted" not in text and "Canvas · allowed." not in text
