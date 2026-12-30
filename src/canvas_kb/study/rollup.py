"""Incremental course recording summaries. Only current, readable transcripts go to AI."""

import asyncio
import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .. import db, files, paths, settings
from ..api.common import _course
from ..api.errors import ApiError
from ..ingest.extract import source_cache
from ..jobs import JobContext, JobError
from ..schemas import RecordingRollupResponse, WarningItem
from . import rollup_text as markdown
from . import service
from .parse import parse_blocks
from .prompt import Source
from .render import render_docx
from .rollup_text import INCOMPLETE, Note


def _rows(conn, course_id):
    return conn.execute(
        """SELECT week,id,sha256,text_status,bytes,title FROM sources
           WHERE course_id=? AND week>0 AND kind='transcript' AND excluded=0 AND missing=0
           ORDER BY week,id""",
        (course_id,),
    ).fetchall()


def _speech(row, *, probe):
    if row["text_status"] not in ("ok", "partial"):
        return ""
    try:
        path = source_cache(row["sha256"], Path(row["title"]).suffix)
        with path.open(encoding="utf8") as handle:
            text = handle.read(4096 if probe else -1)
            if probe and len(text) == 4096:
                excerpt = _plain_speech(text)
                if len(excerpt) >= 300:
                    return excerpt
                text += handle.read()
    except (OSError, ValueError):
        return ""
    return _plain_speech(text)


def _plain_speech(text):
    # Time codes and speaker tags are not speech, even in older extraction caches.
    speech = re.sub(r"\[(?:\d+:)?\d{1,2}:\d{2}\]", " ", Source("R1", "", text).content)
    return " ".join(speech.split())


@dataclass(frozen=True)
class RecordingWeek:
    fingerprint: str
    names: list[str]
    texts: tuple[str, ...]

    @classmethod
    def read(cls, rows, *, probe):
        readable = [(r, text) for r in rows if len(text := _speech(r, probe=probe)) >= 300]
        # A second, unusable file cannot change a ready week's evidence.
        inputs = [r for r, _ in readable] or rows
        material = "\n".join(
            f"{r['id']}:{r['sha256']}:{r['text_status']}:{r['bytes']}" for r in inputs
        )
        return cls(
            hashlib.sha256(material.encode()).hexdigest(),
            [r["title"].replace("\\", "/").rsplit("/", 1)[-1] for r in inputs],
            tuple(text for _, text in readable),
        )


@dataclass(frozen=True)
class Snapshot:
    course_id: int
    code: str
    rows: list[sqlite3.Row]
    weeks: dict[int, RecordingWeek]
    cached: dict[int, Note]
    previous: dict

    @property
    def available(self):
        return {w for w, data in self.weeks.items() if data.texts}

    @property
    def incomplete(self):
        return self.weeks.keys() - self.available

    @property
    def pending(self):
        return self.available - self.cached.keys()

    @property
    def covered(self):
        return json.loads(self.previous.get("covered_weeks_json", "[]"))

    @property
    def cross(self):
        return self.previous.get("cross_week_markdown", "")

    @property
    def token(self):
        material = [(w, data.fingerprint) for w, data in self.weeks.items()]
        return hashlib.sha256(json.dumps([self.course_id, material]).encode()).hexdigest()

    @property
    def stale(self):
        if self.weeks.keys() != set(self.covered) or self.weeks.keys() != self.cached.keys():
            return True
        # A job can have checkpointed a new week and then failed during synthesis.
        return bool(self.cached) and (
            markdown.assemble(self.code, self.cached, self.cross) != self.previous["full_markdown"]
        )

    def needs_synthesis(self, force):
        if not self.available:
            return False
        if force or self.pending or not self.cross:
            return True
        # Adding only an incomplete week does not warrant another provider call.
        previous = self.previous["full_markdown"]
        return bool(set(self.covered) - self.weeks.keys()) or any(
            n.section(w) not in previous
            for w, n in self.notes().items()
            if n.status == "ready" or w in self.covered
        )

    def notes(self):
        return {**self.cached, **dict.fromkeys(self.incomplete, INCOMPLETE)}

    def check(self, conn):
        # Recheck before every send and again inside the publication transaction.
        if _rows(conn, self.course_id) != self.rows:
            raise ApiError(409, "materials_changed", "录音材料已变化，请重新生成。")


def _snapshot(course_id, *, probe=False):
    with closing(db.connect()) as conn:
        conn.execute("BEGIN")
        code = _course(conn, course_id)["code"]
        rows = _rows(conn, course_id)
        previous = conn.execute(
            "SELECT * FROM course_rollups WHERE course_id=?", (course_id,)
        ).fetchone()
        cache = conn.execute(
            "SELECT * FROM course_rollup_weeks WHERE course_id=?", (course_id,)
        ).fetchall()
    if not probe and not rows:
        raise ApiError(422, "no_transcript", "本课程还没有已归类的录音字幕。")
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["week"]].append(row)
    weeks = {w: RecordingWeek.read(group, probe=probe) for w, group in grouped.items()}
    hits = {}
    for row in cache:
        week = row["week"]
        data = weeks.get(week)
        if (
            data
            and data.fingerprint == row["source_fingerprint"]
            and bool(data.texts) == (row["status"] == "ready")
        ):
            hits[week] = Note(row["topic_title"], row["body_markdown"], row["status"])
    return Snapshot(course_id, code, rows, weeks, hits, dict(previous or {}))


def status(course_id, job_id=None):
    snap = _snapshot(course_id, probe=True)
    row = snap.previous
    return RecordingRollupResponse(
        course_id=course_id,
        status=row.get("status", "idle"),
        covered_weeks=snap.covered,
        ready_weeks=sorted(snap.available - snap.pending),
        incomplete_weeks=sorted(snap.incomplete),
        pending_weeks=sorted(snap.pending),
        stale=snap.stale,
        transcript_week_count=len(snap.weeks),
        markdown=row.get("full_markdown") or None,
        docx_path=row.get("docx_path"),
        warnings=json.loads(row.get("warnings_json", "[]")),
        updated_at=row.get("updated_at"),
        job_id=job_id if row.get("status") == "generating" else None,
        error_message=row.get("error_message"),
    )


def _save_note(conn, snap, week, note):
    data = snap.weeks[week]
    conn.execute(
        """INSERT INTO course_rollup_weeks
           (course_id,week,topic_title,status,body_markdown,source_fingerprint,source_names_json,updated_at)
           VALUES(?,?,?,?,?,?,?,?)
           ON CONFLICT(course_id,week) DO UPDATE SET topic_title=excluded.topic_title,
           status=excluded.status,body_markdown=excluded.body_markdown,
           source_fingerprint=excluded.source_fingerprint,source_names_json=excluded.source_names_json,
           updated_at=excluded.updated_at""",
        (
            snap.course_id,
            week,
            note.title,
            note.status,
            note.body,
            data.fingerprint,
            json.dumps(data.names, ensure_ascii=False),
            service._now(),
        ),
    )


def _checkpoint(snap, week, note):
    with closing(db.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        snap.check(conn)
        # A cancelled to_thread call can still acquire the lock after a retry.
        current = conn.execute(
            "SELECT updated_at FROM course_rollups WHERE course_id=?", (snap.course_id,)
        ).fetchone()
        if not current or current[0] != snap.previous["updated_at"]:
            raise ApiError(409, "rollup_changed", "汇总已更新，请刷新后重试。")
        _save_note(conn, snap, week, note)


def _busy():
    return ApiError(409, "already_generating", "该课程的录播汇总正在生成或已排队。")


def _publish(snap, notes, cross, web, stop):
    full = markdown.assemble(snap.code, notes, cross)
    warnings = [
        WarningItem(code="incomplete_transcript", message=f"W{w:02d} 转录不完整，暂以课件为准。")
        for w in sorted(snap.incomplete)
    ]
    docx = render_docx(parse_blocks(full), "rollup", [], snap.code, None, warnings=warnings)
    with closing(db.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        snap.check(conn)
        previous = conn.execute(
            "SELECT * FROM course_rollups WHERE course_id=?", (snap.course_id,)
        ).fetchone()
        if web and previous and previous["status"] == "generating":
            raise _busy()
        if dict(previous or {}) != snap.previous:
            raise ApiError(409, "rollup_changed", "汇总已更新，请刷新后重试。")
        config = settings.read_settings(conn)
        try:
            course = files.course_dir(config, _course(conn, snap.course_id)["folder"])
        except ValueError as exc:
            raise ApiError(409, "invalid_folder", "课程目录超出输出目录。") from exc
        target = paths.recording_rollup_path(course, files.safe_name(snap.code))
        # API ready weeks were saved individually, before synthesis. Pasted weeks
        # and incomplete notices are committed together with the resulting Word.
        for week, note in notes.items():
            if (web or note.status == "incomplete") and snap.cached.get(week) != note:
                _save_note(conn, snap, week, note)
        conn.execute(
            """DELETE FROM course_rollup_weeks WHERE course_id=?
               AND week NOT IN (SELECT value FROM json_each(?))""",
            (snap.course_id, json.dumps(sorted(notes))),
        )
        path = service.install_word(config, course, target, previous, docx, stop)
        conn.execute(
            """INSERT INTO course_rollups
               (course_id,status,covered_weeks_json,cross_week_markdown,full_markdown,
                docx_path,docx_sha256,warnings_json,updated_at)
               VALUES(?,'ready',?,?,?,?,?,?,?)
               ON CONFLICT(course_id) DO UPDATE SET status='ready',error_message=NULL,
               covered_weeks_json=excluded.covered_weeks_json,
               cross_week_markdown=excluded.cross_week_markdown,full_markdown=excluded.full_markdown,
               docx_path=excluded.docx_path,docx_sha256=excluded.docx_sha256,
               warnings_json=excluded.warnings_json,updated_at=excluded.updated_at""",
            (
                snap.course_id,
                json.dumps(sorted(notes)),
                cross,
                full,
                str(path),
                hashlib.sha256(docx).hexdigest(),
                json.dumps([w.model_dump() for w in warnings], ensure_ascii=False),
                service._now(),
            ),
        )
    return {"course_id": snap.course_id, "docx_path": str(path)}


async def _request(engine, snap, prompt):
    with closing(db.connect()) as conn:
        snap.check(conn)
    raw, truncated = await engine._request(prompt)
    if truncated:
        raise ApiError(422, "truncated_rollup", "汇总回复已截断，请重试或更换模型。")
    return raw


async def _generate(ctx: JobContext, course_id, force):
    await ctx.progress("reading")
    snap = await asyncio.to_thread(_snapshot, course_id)
    targets = sorted(snap.available if force else snap.pending)
    notes = snap.notes()
    cross = snap.cross if snap.available else ""
    if snap.needs_synthesis(force):
        with closing(db.connect()) as conn:
            config = settings.read_settings(conn)
        async with service.api_engine(config, config.llm_model) as engine:
            budget = int(0.65 * engine.context_length)
            await ctx.progress("mapping", 0, len(targets))
            for index, week in enumerate(targets, 1):
                prompt = markdown.week_prompt(snap.code, week, snap.weeks[week].texts, budget)
                note = markdown.read_week(await _request(engine, snap, prompt), week)
                await asyncio.to_thread(_checkpoint, snap, week, note)
                notes[week] = note
                await ctx.progress("mapping", index, len(targets))
            await ctx.progress("writing")
            prompt = markdown.synthesis_prompt(snap.code, notes, budget)
            cross = markdown.read_cross(await _request(engine, snap, prompt))
    await ctx.progress("checking")
    await ctx.progress("rendering")
    return await service.publish_with_cancellation(_publish, snap, notes, cross, False)


async def enqueue(course_id, force, state, *, automatic=False):
    with closing(db.connect()) as conn:
        _course(conn, course_id)
        if not _rows(conn, course_id):
            raise ApiError(422, "no_transcript", "本课程还没有已归类的录音字幕。")

    async def runner(ctx):
        try:
            if automatic:
                with closing(db.connect()) as conn:
                    if not settings.auto_enabled(settings.read_settings(conn)):
                        raise ApiError(409, "auto_disabled", "自动生成已关闭或模型不可用。")
            return await _generate(ctx, course_id, force)
        except Exception as exc:  # noqa: BLE001 - never expose provider data
            error = service._failure(exc)
            raise JobError(error.code, error.message) from None

    try:
        job = await state.jobs.enqueue_rollup(course_id, runner)
    except (sqlite3.Error, RuntimeError, OSError):
        raise ApiError(503, "enqueue_failed", "无法加入生成队列，请重试。") from None
    if job is None:
        raise _busy()
    await state.events.changed("recording_rollup", course_id)
    return job


def prompt(course_id, force):
    snap = _snapshot(course_id)
    targets = snap.available if force else snap.pending
    return markdown.web_prompt(
        snap.code,
        {w: snap.weeks[w].texts for w in sorted(targets)},
        {w: note for w, note in snap.cached.items() if w not in targets},
        sorted(snap.incomplete),
        snap.token,
    )


def _paste(course_id, raw):
    snap = _snapshot(course_id)
    if snap.previous.get("status") == "generating":
        raise _busy()
    updates, cross = markdown.read_web(
        raw, snap.available, snap.pending, snap.incomplete, snap.token
    )
    _publish(snap, {**snap.notes(), **updates}, cross, True, None)
    return status(course_id)


async def paste(course_id, raw, events):
    result = await asyncio.to_thread(_paste, course_id, raw)
    await events.changed("recording_rollup", course_id)
    return result
