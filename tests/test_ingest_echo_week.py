import json
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest

from canvas_kb import db, paths, settings
from canvas_kb.ingest.course import course_keys
from canvas_kb.ingest.echo import EchoScanner, claim_echo_directory
from canvas_kb.ingest.extract import cache_path
from canvas_kb.ingest.week import slide_week, teaching_week
from canvas_kb.schemas import AcademicCalendar

CAL = AcademicCalendar(
    week_one_monday=date(2026, 7, 27), holidays=[{"start": "2026-09-07", "end": "2026-09-20"}]
)


@pytest.mark.parametrize(
    ("day", "number"),
    [
        ("2026-07-26", 1),
        ("2026-07-25", None),
        ("2026-09-12", None),
        ("2026-09-20", 7),
        ("2026-09-21", 7),
        ("2027-05-01", None),
    ],
)
def test_week(day, number):
    assert teaching_week(date.fromisoformat(day), CAL) == number


def test_slide_priority():
    assert slide_week("W04_2", "Week 5", 6) == 6
    assert slide_week("Lecture-6.pdf", "Week 1") == 1
    assert slide_week("Week1-3", "第4週") == 4
    assert slide_week("xW01 W00", "Wk52") == 52
    assert slide_week("W01 W02", "Week02-06") is None


@pytest.mark.parametrize(
    ("title", "week"),
    [
        ("Week06 (W5 problems)", 6),
        ("W5 Week 6", 6),
        ("第6周_W5", 6),
        ("Week06 第7週 W5", None),
        ("Week2-4 Topic 3", None),
        ("Week 6 Lecture 2 Topic 7", 6),
        ("Lec_3 T07", 3),
        ("W02 Topic 7", 2),
        ("Topic 7", 7),
        ("Topic_07.pdf", 7),
        ("IT101 T07_Case", 7),
        (" T07 ", 7),
        ("T10_Case", 10),
        ("CS100_T08_Case", 8),
        ("(T52)", 52),
        ("IT101", None),
        ("CS100", None),
        ("MGT200", None),
        ("IT07", None),
        ("T07B", None),
        ("T7", None),
        ("T007", None),
        ("T00", None),
        ("T53", None),
        ("SubTopic 7", None),
        ("Topic 7a", None),
        ("Topic_07 T08", None),
    ],
)
def test_explicit_week_and_topic_boundaries(title, week):
    assert slide_week(title) == week


def _file(root, folder, name, body):
    path = root / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("WEBVTT\n\n00:00.000 --> 00:03.000\n<v Jane>" + body, encoding="utf-8")
    return path


@pytest.fixture
def root(tmp_path):
    db.initialize()
    root = tmp_path / "EchoTranscripts"
    with closing(db.connect()) as conn, conn:
        settings.write_settings(conn, {"echo_dir": str(root), "calendar": CAL})
        conn.execute("INSERT INTO courses(code,name,folder) VALUES ('AB 1234','Demo','demo')")
    return root


@pytest.mark.asyncio
async def test_scan_claim_and_missing(root):
    scan = EchoScanner(stable_seconds=0)
    main = _file(root, "ab-1234", "W09_2026-09-20_a.vtt", "one")
    second = _file(root, "ab-1234", "W09_2026-09-20_a_2.vtt", "two")
    _file(root, "ab-1234", "W09_2026-09-20_a (1).vtt", "one")
    _file(root, "unknown", "W00_日期未知_title.vtt", "three")
    _file(root, "ab-1234", "W02_2025-01-01_title.vtt", "four")
    _file(root, "ab-1234/nested", "ignored.vtt", "nested")
    files = {p: p.read_bytes() for p in root.rglob("*.vtt")}
    result, changed = await scan.scan()
    assert changed and result.added == 4 and result.unclaimed == 2
    assert not (await scan.scan())[1]
    assert files == {p: p.read_bytes() for p in root.rglob("*.vtt")}
    assert main.is_file()
    with closing(db.connect()) as conn, conn:
        row = conn.execute("SELECT * FROM sources WHERE path=?", (str(second),)).fetchone()
        assert (row["course_id"], row["week_hint"], row["week"]) == (1, 9, 7)
        assert conn.execute("SELECT week FROM sources WHERE week_hint=0").fetchone()[0] is None
        conn.execute("UPDATE sources SET week=3,assigned_by='user' WHERE id=?", (row["id"],))
    claim_echo_directory("unknown", 1)
    _file(root, "unknown", "W01_2026-08-03_b.vtt", "another")
    result, _ = await scan.scan()
    assert result.unclaimed == 1 and result.added == 1
    second.unlink()
    await scan.scan()
    with closing(db.connect()) as conn:
        current = conn.execute("SELECT * FROM sources WHERE id=?", (row["id"],)).fetchone()
        assert current["missing"] and current["week"] == 3
        assert cache_path(current["sha256"], ".vtt").read_text() == "[00:00:00] two\n"


@pytest.mark.asyncio
async def test_explicit_claim_outside_term_and_relocated_duplicate(root):
    scan = EchoScanner(0)
    path = _file(root, "old", "W01_2024-10-01_demo.vtt", "hello")
    assert (await scan.scan())[0].unclaimed == 1
    claim_echo_directory("old", 1)
    assert (await scan.scan())[0].unclaimed == 0
    moved = path.rename(path.with_stem(path.stem + " (1)"))
    assert (await scan.scan())[0].added == 0
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT path,missing FROM sources").fetchone()[:] == (str(moved), 0)


@pytest.mark.asyncio
async def test_stability_validation_and_ambiguity(root):
    path = _file(root, "AB1234", "W03_日期未知_1.vtt", "testing")
    (path.parent / "bad.vtt").write_text("00:00.000 --> 00:01.000\nno header")
    (path.parent / "empty.vtt").write_text("WEBVTT\n\n")
    with (path.parent / "large.vtt").open("wb") as f:
        f.truncate(12 * 1024 * 1024 + 1)
    with closing(db.connect()) as conn, conn:
        conn.execute("INSERT INTO courses(code,name,folder) VALUES('AB1234','A','B')")

    async def changed(delay):
        assert delay == 2
        path.write_bytes(path.read_bytes() + b"!")

    assert (await EchoScanner(sleep=changed).scan())[0].added == 0
    assert (await EchoScanner(0).scan())[0].unclaimed == 1


@pytest.mark.asyncio
async def test_preserve_bound_echo_after_new_ambiguity(root):
    scan = EchoScanner(0)
    _file(root, "ab-1234", "W01_2026-07-27_demo.vtt", "hello")
    assert (await scan.scan())[0].unclaimed == 0
    with closing(db.connect()) as conn, conn:
        conn.execute("INSERT INTO courses(code,name,folder) VALUES('AB1234','New','A')")
    _file(root, "ab-1234", "W02_2026-08-03_demo.vtt", "new")
    assert (await scan.scan())[0].unclaimed == 1
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT course_id FROM sources WHERE week=1").fetchone()[0] == 1


@pytest.mark.asyncio
async def test_echo_matches_code_or_name_and_title_beats_calendar(root):
    assert course_keys("Semester 2026 April 2026 TEST9002_Sem 2") == {"TEST9002"}
    assert course_keys("ＡＢ-123/abcdefgh_12345 A123 ABCDEFGHI123 AB12 AB123456") == {
        "AB123",
        "ABCDEFGH12345",
    }
    with closing(db.connect()) as conn, conn:
        settings.write_settings(conn, {"calendar": None})
        conn.execute(
            """INSERT INTO courses(code,name,folder) VALUES
            ('TEST9002_Sem 2','Management','A'),
            ('DEMO9001/DEMO6001','Computing','B'),
            ('Semester 2026','Economics ECON1234','C')"""
        )
    _file(root, "TEST9002", "W13_2026-08-03_Week 11 - Class.vtt", "one")
    _file(root, "Semester 2026 DEMO6001", "W05_日期未知_Lecture 4.vtt", "two")
    _file(root, "ECON1234_Sem 2", "W03_日期未知_第2周.vtt", "three")
    _file(root, "Semester 2026", "W04_日期未知_example.vtt", "four")
    _file(root, "TEST9002_DEMO9001", "W01_日期未知_joint.vtt", "five")
    scan = EchoScanner(0)
    assert (await scan.scan())[0].unclaimed == 2
    with closing(db.connect()) as conn, conn:
        rows = conn.execute("SELECT week_hint, course_id, week FROM sources")
        assert {r[0]: r[1:] for r in rows} == {
            13: (2, 11),
            5: (3, None),
            3: (4, 2),
            4: (None, None),
            1: (None, None),
        }
        settings.write_settings(conn, {"calendar": CAL})
    assert not (await scan.scan())[0].added
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT week FROM sources WHERE week_hint=13").fetchone()[0] == 11
        assert conn.execute("SELECT week FROM sources WHERE week_hint=3").fetchone()[0] == 2


def test_recovered_cannot_be_claimed_even_with_legacy_directory_binding(client):
    client.app.state.echo.stable_seconds = 0
    client.post("/api/echo/scan")
    with closing(db.connect()) as conn, conn:
        conn.execute(
            """INSERT INTO courses(code,name,folder,echo_dirs)
               VALUES('AB1234','Demo','demo','["Recovered"]')"""
        )
    path = _file(paths.echo_dir(), "Recovered", "AB1234 Week 4.vtt", "文" * 300)
    before = path.read_bytes()
    assert client.post("/api/echo/scan").json()["unclaimed"] == 1
    for directory in ("Recovered", "reCOveRED"):
        error = client.post("/api/echo/claims", json={"directory": directory, "course_id": 1})
        assert error.status_code == 422 and error.json()["error"]["code"] == "not_claimable"
    with closing(db.connect()) as conn:
        row = conn.execute("SELECT id,course_id FROM sources").fetchone()
        assert row["course_id"] is None
    assert client.patch(f"/api/sources/{row['id']}", json={"course_id": 1}).is_success
    assert client.post("/api/echo/scan").json()["unclaimed"] == 0
    assert path.read_bytes() == before


@pytest.mark.asyncio
async def test_recovered_does_not_inherit_a_matching_hash_from_another_directory(root):
    path = _file(root, "AB1234", "lecture.vtt", "same audio")
    scan = EchoScanner(0)
    await scan.scan()
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE sources SET assigned_by='user',week=3")
    path.unlink()
    recovered = _file(root, "Recovered", "unknown.vtt", "same audio")
    assert (await scan.scan())[0].unclaimed == 1
    with closing(db.connect()) as conn:
        row = conn.execute("SELECT * FROM sources WHERE path=?", (str(recovered),)).fetchone()
        assert row["course_id"] is None and row["assigned_by"] == "rule"


def test_echo_cleaned_speech_threshold_and_lecture_gate(client):
    client.app.state.echo.stable_seconds = 0
    client.post("/api/echo/scan")
    client.post("/api/courses", json={"code": "AB1234", "name": "Demo"})
    name = "W05_日期未知_Week 1.vtt"
    request = {"course_id": 1, "week": 1, "kind": "lecture", "mode": "web"}
    for i, speech in enumerate(("Hello.", "", "文" * 299, "文" * 300)):
        path = _file(paths.echo_dir(), "AB1234", name, speech)
        if i == 0:
            path.write_bytes(path.read_bytes() + b"\n\n00:00.000 --> 00:01.000\nHello." * 45)
            assert path.stat().st_size > 1300
        before = path.read_bytes()
        assert client.post("/api/echo/scan").json()["added"] == int(i == 0)
        assert path.read_bytes() == before
        (week,) = client.get("/api/courses/1/weeks").json()["weeks"]
        assert week["review"]["blocked_reason"] == "no_slides"
        if len(speech) < 300:
            assert week["sources"][0]["text_status"] == "no_text"
            assert week["transcript_chars"] == 0
            assert week["lecture"]["blocked_reason"] == "no_transcript"
            error = client.post("/api/study-docs", json=request)
            assert error.status_code == 422 and error.json()["error"]["code"] == "no_transcript"
        else:
            assert week["sources"][0]["text_status"] == "ok"
            assert week["lecture"]["state"] == "available"
            assert client.post("/api/study-docs", json=request).status_code == 201


@pytest.mark.asyncio
async def test_rescan_corrects_old_v1_short_caption_status_on_cache_hit(root):
    original = _file(root, "AB1234", "W01_2026-07-27_intro.vtt", "文" * 299)
    await EchoScanner(0).scan()
    with closing(db.connect()) as conn, conn:
        digest = conn.execute("SELECT sha256 FROM sources").fetchone()[0]
        conn.execute("UPDATE sources SET text_status='ok'")
    meta = cache_path(digest, ".vtt").with_suffix(".json")
    meta.write_text(json.dumps({**json.loads(meta.read_text()), "status": "ok"}))
    before = original.read_bytes()
    result, changed = await EchoScanner(0).scan()
    assert changed and result.added == 0 and original.read_bytes() == before
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT text_status FROM sources").fetchone()[0] == "no_text"


@pytest.mark.asyncio
@pytest.mark.parametrize("layer", ["root", "directory", "metadata", "contents"])
async def test_echo_permission_failure_skips_all_missing_marks(root, monkeypatch, layer):
    gone = _file(root, "ab-1234", "first.vtt", "one")
    present = _file(root, "ab-1234", "second.vtt", "two")
    await EchoScanner(0).scan()
    gone.unlink()
    method, target = {
        "root": ("iterdir", root),
        "directory": ("iterdir", present.parent),
        "metadata": ("lstat", present),
        "contents": ("open", present),
    }[layer]
    original = getattr(Path, method)

    def denied(self, *args, **kwargs):
        if self == target:
            raise PermissionError
        return original(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, method, denied)
        assert not (await EchoScanner(0).scan())[1]
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT sum(missing) FROM sources").fetchone()[0] == 0
    await EchoScanner(0).scan()
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT title FROM sources WHERE missing").fetchone()[0] == gone.name


def test_partial_and_overlapping_holidays(client):
    cal = AcademicCalendar(
        week_one_monday="2026-02-23",
        holidays=[
            {"start": "2026-03-09", "end": "2026-03-09"},
            {"start": "2026-03-09", "end": "2026-03-10"},
            {"start": "2026-04-07", "end": "2026-04-17"},
        ],
    )
    assert teaching_week(date(2026, 3, 10), cal) == 3
    assert teaching_week(date(2026, 3, 16), cal) == 4
    assert teaching_week(date(2026, 4, 6), cal) is None
    assert teaching_week(date(2026, 4, 20), cal) == 7
    assert client.patch("/api/settings", json={"calendar": cal.model_dump(mode="json")}).json()[
        "holiday_weeks"
    ] == [7, 8]
    assert slide_week("Week 3 Lecture 5.pdf") == 3
    exact = AcademicCalendar(
        week_one_monday="2026-02-23", holidays=[{"start": "2026-03-11", "end": "2026-03-13"}]
    )
    assert teaching_week(date(2026, 3, 16), exact) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("with_calendar", [True, False])
async def test_realign_cached_echo_using_only_shared_breaks(root, with_calendar):
    with closing(db.connect()) as conn, conn:
        config = AcademicCalendar(week_one_monday=CAL.week_one_monday) if with_calendar else None
        settings.write_settings(conn, {"calendar": config})
        conn.execute("INSERT INTO courses(code,name,folder) VALUES('CD5678','Other','other')")
        conn.execute("""INSERT INTO sources(course_id,kind,origin,external_id,title,path,sha256,bytes,
                    week,created_at) VALUES(1,'slide','upload','s','Week12.pdf','s','hash',10,12,'t')""")
    # Course A has no W6 recording. Course B confirms W6 is an active week.
    for n in [1, 2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 14]:
        day = CAL.week_one_monday + timedelta(weeks=n - 1)
        folder = "CD5678" if n in (6, 10, 12) else "AB1234"
        _file(root, folder, f"W{n:02d}_{day}_Lecture 99.vtt", str(n))
    _file(root, "AB1234", "W9_2026-09-21_Week 7 - Enterprise Architecture.vtt", "named")
    _file(root, "AB1234", "W13_2026-10-19_Week 10.vtt", "manual")
    _file(root, "unknown", "W07_2026-09-07_Lecture.vtt", "unclaimed")
    scan = EchoScanner(0)
    assert (await scan.scan())[0].added == 15
    with closing(db.connect()) as conn, conn:
        conn.execute(
            "UPDATE sources SET week=week_hint WHERE origin='echo' AND course_id IS NOT NULL"
        )
        conn.execute("UPDATE sources SET week=4,assigned_by='user' WHERE title LIKE '%Week 10.vtt'")
    info, changed = await scan.scan()
    assert changed and not info.added and info.unclaimed == 1
    with closing(db.connect()) as conn:
        records = conn.execute(
            "SELECT * FROM sources WHERE origin='echo' AND course_id IS NOT NULL"
        ).fetchall()
        assert {r["week"] for r in records} == set(range(1, 13))
        for r in records:
            if r["assigned_by"] == "user":
                assert r["week"] == 4
            else:
                hint = r["week_hint"]
                assert r["week"] == (hint if hint <= 6 else hint - 2)
    assert not (await scan.scan())[1]


@pytest.mark.asyncio
async def test_title_wins_over_calendar_and_unconfirmed_gaps_remain(root):
    scan = EchoScanner(0)
    _file(root, "AB1234", "W09_2026-09-21_Week 5.vtt", "named")
    _file(root, "AB1234", "W09_2026-09-21_Lecture 8.vtt", "dated")
    _file(root, "AB1234", "W07_2026-09-07_midterm.vtt", "holiday")

    def weeks():
        with closing(db.connect()) as conn:
            return dict(conn.execute("SELECT title,week FROM sources"))

    await scan.scan()
    assert weeks() == {
        "W09_2026-09-21_Week 5.vtt": 5,
        "W09_2026-09-21_Lecture 8.vtt": 7,
        "W07_2026-09-07_midterm.vtt": None,
    }
    with closing(db.connect()) as conn, conn:
        settings.write_settings(conn, {"calendar": None})
    await scan.scan()
    assert weeks() == {
        "W09_2026-09-21_Week 5.vtt": 5,
        "W09_2026-09-21_Lecture 8.vtt": 3,
        "W07_2026-09-07_midterm.vtt": 1,
    }
    _file(root, "AB1234", "W08_2026-09-14_class.vtt", "middle")
    with closing(db.connect()) as conn, conn:
        conn.execute("""INSERT INTO sources(course_id,kind,origin,external_id,title,path,sha256,bytes,
                    week,created_at) VALUES(1,'slide','upload','s','Week2.pdf','s','hash',10,2,'t')""")
    await scan.scan()
    assert weeks()["W09_2026-09-21_Lecture 8.vtt"] == 2
    assert weeks()["W09_2026-09-21_Week 5.vtt"] == 5
