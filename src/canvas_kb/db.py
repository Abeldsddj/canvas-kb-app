"""SQLite connections and startup maintenance. Call initialize() once per server."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from importlib.resources import files

from . import paths, settings


def connect() -> sqlite3.Connection:
    """Caller owns the connection. Use contextlib.closing for its lifetime."""
    paths.data_dir().mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(paths.db_path())
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    return db


def migrate(db: sqlite3.Connection) -> None:
    """Apply numbered package resources in order, recording each in its transaction."""
    db.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)""")
    # 001 and 002 shipped at the package root. Keep those resources immutable.
    package = files("canvas_kb")
    scripts = (
        *package.joinpath("migrations").iterdir(),
        *package.joinpath("db", "migrations").iterdir(),
    )
    migrations = sorted((int(f.name.split("_")[0]), f) for f in scripts if f.name.endswith(".sql"))
    for version, resource in migrations:
        if db.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone():
            continue
        with db:
            # executescript commits a pending transaction, so start this one inside it.
            db.executescript("BEGIN IMMEDIATE;\n" + resource.read_text(encoding="utf-8"))
            db.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (version, datetime.now(UTC).isoformat()),
            )


def recover_interrupted(db: sqlite3.Connection) -> None:
    finished = datetime.now(UTC).isoformat()
    with db:
        for table in ("jobs", "study_docs"):
            db.execute(
                f"UPDATE {table} SET status='failed', error_code='interrupted', finished_at=? "
                "WHERE status IN ('running','queued')",
                (finished,),
            )
        db.execute(
            """UPDATE course_rollups SET status='failed', error_message='生成中断，请重试。',
                       updated_at=? WHERE status='generating'""",
            (finished,),
        )


def initialize() -> None:
    paths.ensure_data_dirs()
    with closing(connect()) as db:
        migrate(db)
        recover_interrupted(db)
        settings.upgrade_origins(db)
