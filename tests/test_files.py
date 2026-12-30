from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from canvas_kb import db, files, paths


@pytest.mark.parametrize("unsafe", ["CON", "prn.pdf", "NUL.txt", "aux .txt", "COM1", "LPT9.pptx"])
def test_names(unsafe):
    assert files.safe_name(unsafe, extension=True).startswith("_")
    assert files.safe_name("...") == "untitled"
    assert files.safe_name('A/B:*?<>|"\\C .') == "ABC"
    assert len(files.safe_name("课" * 300 + ".pdf", extension=True).encode()) < 255


def test_containment(tmp_path):
    root = tmp_path / "output"
    root.mkdir()
    (root / "link").symlink_to(tmp_path, target_is_directory=True)
    for item in ("../a", "link/a", tmp_path / "elsewhere"):
        with pytest.raises(ValueError):
            files.contained(root, Path(item))


def test_protected_versions(tmp_path):
    path = tmp_path / "W01.docx"
    assert files.atomic_write_bytes(path, b"v1") == path
    assert files.atomic_write_bytes(path, b"v2", files.sha256_file(path)) == path
    digest = files.sha256_file(path)
    path.write_bytes(b"student notes")
    assert files.atomic_write_bytes(path, b"v3", digest).name == "W01_v2.docx"
    assert files.atomic_write_bytes(path, b"v4", digest).name == "W01_v3.docx"
    assert path.read_bytes() == b"student notes"
    updated = files.atomic_write_bytes(path, b"slide", updated_on=date(2026, 9, 1))
    assert updated.name == "W01_更新2026-09-01.docx"
    assert not list(tmp_path.glob("*.part"))


def test_open_resolves_from_db(tmp_path):
    db.initialize()
    folder = paths.output_dir() / "A"
    folder.mkdir(parents=True)
    doc = folder / "a.docx"
    doc.write_bytes(b"demo")
    opened = []
    with closing(db.connect()) as conn, conn:
        conn.execute("INSERT INTO courses(code,name,folder) VALUES('A','A','A')")
        conn.execute(
            """INSERT INTO study_docs(course_id,week,kind,mode,status,sources,prompt_version,
            docx_path,created_at) VALUES (1,1,'review','web','ready','[]','v',?,'2026-01-01')""",
            (str(doc),),
        )
        files.open_item(conn, "course_folder", 1, opened.append)
        files.open_item(conn, "study_doc", 1, opened.append)
        assert opened == [folder, doc]
        conn.execute("UPDATE study_docs SET docx_path=?", (str(tmp_path / "outside.docx"),))
        with pytest.raises(ValueError):
            files.open_item(conn, "study_doc", 1, opened.append)


def test_open_historical_roots_but_reject_escape(client, monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr(files, "system_open", opened.append)
    cid = client.post("/api/courses", json={"code": "AB", "name": "Demo"}).json()["id"]
    slide = client.post(
        "/api/sources",
        files={"file": ("Week 1.html", b"<p>hello</p>")},
        data={"course_id": cid, "kind": "slide"},
    ).json()
    doc_id = client.post(
        "/api/study-docs", json={"course_id": cid, "week": 1, "mode": "web", "kind": "preview"}
    ).json()["id"]
    doc = client.post(
        f"/api/study-docs/{doc_id}/paste", json={"markdown": "## 核心概念\nexample"}
    ).json()
    for directory in ("new", "third"):
        assert client.patch(
            "/api/settings", json={"output_dir": str(tmp_path / directory)}
        ).is_success
    for kind, key in [("source", slide["id"]), ("study_doc", doc_id), ("course_folder", cid)]:
        assert client.post("/api/open", json={"type": kind, "id": key}).is_success
    assert (
        opened[0].name == "Week 1.html"
        and opened[1] == Path(doc["docx_path"])
        and opened[2] == paths.output_dir() / "AB"
    )
    outside = tmp_path / "outside.docx"
    outside.write_bytes(b"private")
    opened[1].unlink()
    opened[1].symlink_to(outside)
    assert client.post("/api/open", json={"type": "study_doc", "id": doc_id}).status_code == 403
    assert len(opened) == 3


def test_echo_case_alias_rejected(client, tmp_path, monkeypatch):
    echo = paths.echo_dir()
    alias = tmp_path / "echotranscripts"
    echo.mkdir()
    alias.mkdir(exist_ok=True)
    real = files.os.path.samefile
    monkeypatch.setattr(
        files.os.path, "samefile", lambda a, b: str(a).casefold() == str(b).casefold() or real(a, b)
    )
    assert (
        client.patch(
            "/api/settings", json={"output_dir": str(alias / "new" / "nested")}
        ).status_code
        == 422
    )
