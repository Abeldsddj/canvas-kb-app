import sqlite3
from contextlib import closing
from importlib.resources import files

import pytest
from fastapi.testclient import TestClient

from canvas_kb import db, paths, settings
from canvas_kb.app import app


def test_schema_and_connections():
    db.initialize()
    with closing(db.connect()) as conn:
        applied = conn.execute("SELECT applied_at FROM schema_migrations").fetchone()[0]
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        conn.execute("INSERT INTO courses(code,name,folder) VALUES('A','Example','A')")
        conn.commit()

    db.initialize()
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT code FROM courses").fetchone()[0] == "A"
        tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        assert {row[0] for row in tables} == {
            "courses",
            "sources",
            "study_docs",
            "assignments",
            "assignment_sources",
            "course_rollup_weeks",
            "course_rollups",
            "jobs",
            "settings",
            "schema_migrations",
        }
        versions = conn.execute("SELECT * FROM schema_migrations ORDER BY version").fetchall()
        assert [r["version"] for r in versions] == [1, 2, 3, 4, 5, 6, 7]
        assert versions[0]["applied_at"] == applied
        assert [r["name"] for r in conn.execute("PRAGMA index_info(sources_by_week)")] == [
            "course_id",
            "week",
            "kind",
        ]
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            conn.execute(
                """INSERT INTO assignments(course_id,canvas_id,title,html_url,submission_state)
                   VALUES (999,1,'Example','https://example.invalid','unsubmitted')"""
            )


def test_lecture_migration_preserves_the_entire_v2_database():
    with closing(db.connect()) as conn, conn:
        conn.execute(
            "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        for version, name in enumerate(("001_init.sql", "002_audited_preview.sql"), 1):
            sql = files("canvas_kb").joinpath("migrations", name).read_text(encoding="utf8")
            conn.executescript(sql)
            conn.execute("INSERT INTO schema_migrations VALUES (?, 'original')", (version,))
        conn.execute("INSERT INTO courses(code,name,folder) VALUES('A','Example','A')")
        conn.executemany(
            """INSERT INTO study_docs(
                   id,course_id,week,kind,mode,status,sources,prompt_version,model,raw_markdown,
                   warnings,docx_path,docx_sha256,error_code,created_at,finished_at,audited_markdown)
               VALUES(?,1,?,?,?,?,?,'2',?,?,?,?,?,?,'created','finished',?)""",
            [
                (
                    8,
                    3,
                    "preview",
                    "web",
                    "ready",
                    '[{"id":2}]',
                    None,
                    "原文 [S1]",
                    "[]",
                    "课前预习.docx",
                    "a" * 64,
                    None,
                    "原文",
                ),
                (
                    43,
                    8,
                    "review",
                    "api",
                    "ready",
                    '[{"id":9}]',
                    "demo",
                    "复习 [R1]",
                    '[{"code":"missing_sections"}]',
                    "课后复习.docx",
                    "b" * 64,
                    None,
                    "复习",
                ),
                (
                    61,
                    9,
                    "review",
                    "api",
                    "failed",
                    "[]",
                    "demo",
                    None,
                    "[]",
                    None,
                    None,
                    "interrupted",
                    None,
                ),
            ],
        )
        conn.execute(
            "INSERT INTO jobs(kind,ref_id,status,created_at) VALUES('generate',43,'succeeded','t')"
        )
        conn.commit()

        def documents():
            return [dict(row) for row in conn.execute("SELECT * FROM study_docs ORDER BY id")]

        insert = """INSERT INTO study_docs(course_id,week,kind,mode,status,sources,prompt_version,
                    created_at) VALUES(1,1,?,'web','awaiting_paste','[]','3','t')"""
        before = documents()
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            conn.execute(insert, ("lecture",))
        db.migrate(conn)
        assert documents() == [dict(row, assignment_id=None) for row in before]
        assert conn.execute("SELECT ref_id FROM jobs").fetchone()[0] == 43
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute(insert, ("lecture",)).lastrowid == 62
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            conn.execute(insert, ("invalid",))
        conn.commit()
        upgraded = documents()
        history = conn.execute("SELECT * FROM schema_migrations ORDER BY version").fetchall()
        assert [row["version"] for row in history] == [1, 2, 3, 4, 5, 6, 7]
        assert [row["applied_at"] for row in history[:2]] == ["original", "original"]
        db.migrate(conn)
        assert documents() == upgraded
        assert (
            conn.execute("SELECT * FROM schema_migrations ORDER BY version").fetchall() == history
        )


def test_startup_recovery():
    assert not paths.db_path().exists()
    with TestClient(app), closing(db.connect()) as conn, conn:
        for state in ("running", "queued"):
            conn.execute(
                "INSERT INTO jobs(kind,ref_id,status,created_at) VALUES ('generate',1,?,?)",
                (state, "2026-01-01T00:00:00Z"),
            )
        conn.execute("INSERT INTO courses(code,name,folder) VALUES('A','Example','A')")
        for state in ("running", "queued", "awaiting_paste", "ready"):
            conn.execute(
                """INSERT INTO study_docs(course_id,week,kind,mode,status,sources,prompt_version,created_at)
                       VALUES(1,1,'preview','api',?,'[]','v1','2026-01-01T00:00:00Z')""",
                (state,),
            )
    with TestClient(app), closing(db.connect()) as conn:
        for table, preserved in (("jobs", []), ("study_docs", ["awaiting_paste", "ready"])):
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
            for row in rows[:2]:
                assert row["status"] == "failed"
                assert row["error_code"] == "interrupted"
                assert row["finished_at"].endswith("+00:00")
            assert [row["status"] for row in rows[2:]] == preserved
            assert all(row["error_code"] is None for row in rows[2:])


def _legacy_database(conn, version):
    scripts = (
        "migrations/001_init.sql",
        "migrations/002_audited_preview.sql",
        "db/migrations/003_lecture_kind.sql",
        "db/migrations/004_modules_and_guides.sql",
        "db/migrations/005_assignment_module.sql",
        "db/migrations/006_recording_rollup.sql",
    )
    conn.execute(
        "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    for number, name in enumerate(scripts[:version], 1):
        conn.executescript(files("canvas_kb").joinpath(name).read_text(encoding="utf-8"))
        conn.execute("INSERT INTO schema_migrations VALUES (?, 'original')", (number,))


@pytest.mark.parametrize("legacy", ["empty", "settings", "course", "explicit"])
def test_auto_generate_default_is_a_one_time_upgrade(legacy):
    with closing(db.connect()) as conn, conn:
        _legacy_database(conn, 6)
        if legacy == "settings":
            settings.write_settings(conn, {"llm_model": "synthetic"})
        if legacy in ("course", "explicit"):
            conn.execute("INSERT INTO courses(code,name,folder) VALUES('A','Example','A')")
        if legacy == "explicit":
            settings.remember(conn, "auto_generate", True)

    db.initialize()
    with closing(db.connect()) as conn, conn:
        assert settings.read_settings(conn).auto_generate is (legacy in ("empty", "explicit"))
        if legacy in ("settings", "course"):
            assert settings.internal(conn, "auto_generate") is False
        settings.write_settings(conn, {"llm_model": "configured later"})
    db.initialize()
    with closing(db.connect()) as conn:
        assert settings.read_settings(conn).auto_generate is (legacy in ("empty", "explicit"))


def test_assignment_module_upgrade_preserves_v4_fields_and_links():
    with closing(db.connect()) as conn, conn:
        _legacy_database(conn, 4)
        conn.executescript("""
            INSERT INTO courses(id,code,name,folder) VALUES(5,'A','Example','A');
            INSERT INTO assignments VALUES(17,5,555,'Exam','2026-08-01T00:00:00Z',98,
                'https://example.invalid/','graded',1,'Brief','[{"points":98}]',
                '["online_upload"]','["pdf"]',1,1,'Exams',45);
            INSERT INTO sources(id,course_id,kind,origin,external_id,title,path,sha256,bytes,created_at)
                VALUES(29,5,'task','canvas','12','Brief','example.pdf','hash',123,'created');
            INSERT INTO assignment_sources VALUES(17,29,0,'user','created');
            INSERT INTO study_docs(course_id,assignment_id,kind,mode,status,sources,prompt_version,created_at)
                VALUES(5,17,'guide','web','ready','[]','3','created');
        """)
        before = dict(conn.execute("SELECT * FROM assignments").fetchone())
        db.migrate(conn)
        assert dict(conn.execute("SELECT * FROM assignments").fetchone()) == {
            **before,
            "module_name": None,
        }
        conn.execute("UPDATE assignments SET module_name='Week 5'")
        conn.commit()
        db.migrate(conn)
        assert dict(conn.execute("SELECT * FROM assignments").fetchone()) == {
            **before,
            "module_name": "Week 5",
        }
        link = conn.execute("SELECT * FROM assignment_sources").fetchone()
        assert tuple(link) == (17, 29, 0, "user", "created")
        assert conn.execute("SELECT assignment_id FROM study_docs").fetchone()[0] == 17
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


def test_modules_and_guides_upgrade_from_003_is_lossless_and_repeatable():
    with closing(db.connect()) as conn, conn:
        _legacy_database(conn, 3)
        conn.executescript("""
            INSERT INTO courses(id,code,name,folder) VALUES(5,'A','Example','A');
            INSERT INTO assignments VALUES(17,5,555,'Exam','2026-08-01T00:00:00Z',98,
                'https://example.invalid/','graded',1);
            INSERT INTO sources VALUES(29,5,'transcript','echo','A/example.vtt','example.vtt',
                'echo/example.vtt','hash',123,'remote','2026-07-27',80,1,3,'user','ok',NULL,'[]',0,'created');
            INSERT INTO sources VALUES(35,5,'slide','canvas','f','lecture.pdf','folder/lecture.pdf',
                'hash2',456,'remote',NULL,NULL,NULL,NULL,'rule','partial',4,'[2]',1,'created');
            INSERT INTO study_docs VALUES(93,5,1,'lecture','api','ready',
                '[{"id":29,"label":"R1","sha256":"hash"}]','3','demo','raw','[{"code":"w"}]',
                '04_老师上课讲什么/week.docx','hash3','prior','created','finished','audited');
            INSERT INTO jobs(kind,ref_id,status,created_at) VALUES('generate',93,'succeeded','created');
        """)

        def snapshot(table):
            return [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY id")]

        tables = ("courses", "assignments", "sources", "study_docs", "jobs")
        before = {t: snapshot(t) for t in tables}
        db.migrate(conn)
        after = {t: snapshot(t) for t in tables}
        for t in tables:
            for old, new in zip(before[t], after[t], strict=True):
                assert {k: new[k] for k in old} == old
        assert all(r["placements"] == "[]" and r["excluded"] == 0 for r in after["sources"])
        assert after["study_docs"][0]["assignment_id"] is None
        assert after["assignments"][0] == {
            **before["assignments"][0],
            "description": "",
            "rubric": "[]",
            "submission_types": "[]",
            "allowed_extensions": "[]",
            "omit_from_final_grade": 0,
            "missing": 0,
            "group_name": "",
            "group_weight": None,
            "module_name": None,
        }
        db.migrate(conn)
        assert {t: snapshot(t) for t in tables} == after
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        assert (
            conn.execute("SELECT count(*) FROM schema_migrations WHERE version=4").fetchone()[0]
            == 1
        )
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            conn.execute("UPDATE sources SET origin='echo',external_id='A/example.vtt' WHERE id=35")
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            conn.execute("UPDATE sources SET course_id=88 WHERE id=35")
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            conn.execute("UPDATE sources SET origin='unknown' WHERE id=35")
        conn.execute("UPDATE sources SET kind='task' WHERE id=35")
        conn.execute("INSERT INTO assignment_sources(assignment_id,source_id) VALUES(17,35)")
        link = conn.execute("SELECT * FROM assignment_sources").fetchone()
        assert link["assigned_by"] == "rule" and link["linked"] and link["created_at"]
        insert = """INSERT INTO study_docs(course_id,week,kind,assignment_id,mode,status,
                    sources,prompt_version,created_at) VALUES(5,?,?,?,'web','ready','[]','3','t')"""
        for values in (
            (1, "guide", 17),
            (None, "guide", None),
            (None, "review", None),
            (1, "lecture", 17),
        ):
            with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
                conn.execute(insert, values)
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            conn.execute(insert, (None, "guide", 999))
        conn.execute(insert, (None, "guide", 17))
        conn.execute("DELETE FROM assignments WHERE id=17")
        assert not conn.execute("SELECT * FROM assignment_sources").fetchall()
        assert snapshot("study_docs") == after["study_docs"]


def test_recording_rollup_upgrade_is_additive_idempotent_and_cascades():
    with closing(db.connect()) as conn, conn:
        _legacy_database(conn, 5)
        conn.executescript("""
            INSERT INTO courses(id,code,name,folder) VALUES(1,'STAT1001','Demo','demo');
            INSERT INTO courses(id,code,name,folder) VALUES(2,'STAT1002','Demo2','demo2');
            INSERT INTO sources(course_id,kind,origin,external_id,title,path,sha256,bytes,created_at)
                VALUES(1,'transcript','upload','a','demo.txt','unused','hash',300,'t');
            INSERT INTO study_docs(course_id,week,kind,mode,status,sources,prompt_version,
                raw_markdown,created_at) VALUES(1,2,'review','web','ready','[]','3','demo','t');
            INSERT INTO jobs(kind,ref_id,status,created_at) VALUES('generate',1,'succeeded','t');
        """)

        def snapshot():
            return {
                table: list(conn.execute(f"SELECT * FROM {table}"))
                for table in ("courses", "sources", "study_docs", "jobs")
            }

        before = snapshot()
        db.migrate(conn)
        conn.execute("INSERT INTO course_rollups(course_id,updated_at) VALUES(2,'t')")
        conn.execute(
            "INSERT INTO course_rollup_weeks(course_id,week,status,updated_at) VALUES(2,1,'ready','t')"
        )
        conn.commit()
        db.migrate(conn)
        sql = files("canvas_kb").joinpath("db/migrations/006_recording_rollup.sql").read_text()
        assert "BEGIN" not in sql.upper() and "COMMIT" not in sql.upper()
        conn.executescript(sql)
        assert snapshot() == before
        assert conn.execute("SELECT status FROM course_rollups").fetchone()[0] == "idle"
        assert conn.execute("SELECT status FROM course_rollup_weeks").fetchone()[0] == "ready"
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE course_rollup_weeks SET status='idle'")
        conn.execute("DELETE FROM courses WHERE id=2")
        for table in ("course_rollups", "course_rollup_weeks"):
            assert not conn.execute(f"SELECT * FROM {table}").fetchall()
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
