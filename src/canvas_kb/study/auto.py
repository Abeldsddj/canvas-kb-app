"""Schedule only current or changed work. Never backfill an untouched semester."""

import asyncio
import hashlib
import json
import logging
import sqlite3
from collections import defaultdict
from contextlib import closing

from .. import db, settings
from ..api.errors import ApiError
from ..schemas import StudyDocCreate, StudyDocMode
from . import guide, rollup, scope, service

logger = logging.getLogger(__name__)


def _key(course_id):
    return f"auto_generation:{course_id}"


def deferred_count(conn, course_id):
    history = settings.internal(conn, _key(course_id), {}).get("deferred", [])
    if not history:
        return 0
    started = {
        r[0]
        for r in conn.execute(
            """SELECT DISTINCT week FROM study_docs WHERE course_id=?
               AND week IS NOT NULL AND status<>'failed'""",
            (course_id,),
        )
    }
    return len(set(history) - started)


def _courses(course_ids):
    with closing(db.connect()) as conn:
        if not settings.auto_enabled(settings.read_settings(conn)):
            return []
        return [
            r[0]
            for r in conn.execute("SELECT id FROM courses WHERE active=1 ORDER BY id")
            if course_ids is None or r[0] in course_ids
        ]


def _reserve_one(conn, body, snapshot, model, latest, waiting):
    snapshot[0]["automatic"] = True
    if latest and latest["status"] in ("queued", "running"):
        if latest["status"] == "queued" and any(
            s.get("automatic") for s in json.loads(latest["sources"])
        ):
            # Replace an unsent automatic snapshot under the same writer lock.
            # A manually selected subset is never changed behind the user's back.
            conn.execute(
                "UPDATE study_docs SET sources=? WHERE id=?",
                (json.dumps(snapshot, ensure_ascii=False), latest["id"]),
            )
        else:
            job = conn.execute(
                """SELECT id FROM jobs WHERE kind='generate' AND ref_id=?
                   AND status IN ('queued','running') ORDER BY id DESC LIMIT 1""",
                (latest["id"],),
            ).fetchone()
            if job:
                waiting.add(job[0])
        return None
    return service.reserve_doc(conn, body, snapshot, model)


def _weekly(conn, course_id, model, has_rollup, waiting):
    grouped = defaultdict(list)
    for r in conn.execute(
        """SELECT * FROM sources WHERE course_id=? AND week>0 AND kind IN ('slide','transcript')
           AND excluded=0 AND missing=0 ORDER BY week,id""",
        (course_id,),
    ):
        grouped[r["week"]].append(r)
    # Fingerprint per week, including stable-ID replacements and reassignments.
    # No text read for deferred history on the first sync.
    fingerprints = {}
    for w, rows in grouped.items():
        if any(r["text_status"] in ("ok", "partial") for r in rows):
            fingerprints[str(w)] = {}
            for kind in ("slide", "transcript"):
                inputs = [
                    (r["id"], r["sha256"], r["text_status"]) for r in rows if r["kind"] == kind
                ]
                if inputs:
                    fingerprints[str(w)][kind] = hashlib.sha256(
                        json.dumps(inputs).encode()
                    ).hexdigest()
    if not fingerprints:
        return [], 0
    weeks = {int(w) for w in fingerprints}

    def materials_for(w):
        return [
            service.material_for(dict(r, empty_pages=json.loads(r["empty_pages"])))
            for r in grouped[w]
        ]

    # A stale metadata flag on a missing/empty cache must not displace the
    # newest usable week during cold start.
    for latest in sorted(weeks, reverse=True):
        newest = materials_for(latest)
        if any(service.select_materials(k, newest)[1] is None for k in ("preview", "lecture")):
            break
        weeks.remove(latest)
        del fingerprints[str(latest)]
    else:
        return [], 0
    docs = defaultdict(list)
    for doc in conn.execute(
        """SELECT id,week,kind,status,sources,created_at FROM study_docs
           WHERE course_id=? AND week IS NOT NULL ORDER BY id DESC""",
        (course_id,),
    ):
        docs[doc["week"], doc["kind"]].append(doc)
    prior = settings.internal(conn, _key(course_id), {})
    cold = len(weeks) >= 2 and not prior and not docs and not has_rollup
    changed = {
        int(w) for w, token in fingerprints.items() if prior and prior["weeks"].get(w) != token
    }
    previous_deferred = set(prior.get("deferred", [])) & weeks
    # Canvas and Echo can each import the semester in a separate first batch.
    # Keep deferred weeks deferred if the *only* change is the other bulk import.
    for kind in ("slide", "transcript"):
        if any(kind in old for old in prior.get("weeks", {}).values()):
            continue
        first_batch = {
            w
            for w in previous_deferred
            if kind in fingerprints[str(w)]
            and fingerprints[str(w)] == {**prior["weeks"][str(w)], kind: fingerprints[str(w)][kind]}
        }
        if (
            first_batch
            and kind in fingerprints[str(latest)]
            and (len(first_batch) >= 2 or first_batch == previous_deferred)
        ):
            changed -= first_batch
    deferred = weeks - {latest} if cold else previous_deferred - changed
    candidates = {latest} | changed
    if not cold:
        # A manual export may already be stale when automation is enabled.
        candidates.update(w for w, _ in docs if w in weeks)
    reserved = []
    for w in sorted(candidates, reverse=True):
        materials = newest if w == latest else materials_for(w)
        for kind in ("preview", "review", "lecture"):
            history = docs.get((w, kind), [])
            if not history and w != latest and w not in changed:
                continue
            if history and history[0]["status"] == "awaiting_paste":
                continue
            usable, reason = service.select_materials(kind, materials)
            if reason:
                continue
            if history and not service.weekly_stale(kind, history[0], usable):
                continue  # Includes cancelled/failed attempts on identical material.
            ready = next((d for d in history if d["status"] == "ready"), None)
            if ready and not service.weekly_stale(kind, ready, usable):
                continue
            body = StudyDocCreate(course_id=course_id, kind=kind, week=w, mode="api")
            doc_id = _reserve_one(
                conn,
                body,
                service.weekly_snapshot(usable),
                model,
                history[0] if history else None,
                waiting,
            )
            if doc_id:
                reserved.append(doc_id)
    settings.remember(conn, _key(course_id), {"weeks": fingerprints, "deferred": sorted(deferred)})
    return reserved, len(deferred) if cold else 0


def _guides(conn, course_id, model, waiting):
    for row in conn.execute(
        "SELECT * FROM assignments WHERE course_id=? AND missing=0 ORDER BY id", (course_id,)
    ):
        if (
            scope.assessment_kind(
                row["title"], row["group_name"], json.loads(row["submission_types"])
            )
            == "quiz"
        ):
            continue
        docs = conn.execute(
            """SELECT id,status,sources FROM study_docs WHERE assignment_id=? AND kind='guide'
               ORDER BY id DESC""",
            (row["id"],),
        ).fetchall()
        if docs and docs[0]["status"] == "awaiting_paste":
            continue
        if docs:
            facts = guide.facts_for(conn, row)
            linked = service.guide_materials(conn, row, facts)
            ready = next((d for d in docs if d["status"] == "ready"), None)
            if any(
                d and not guide.materials_changed(json.loads(d["sources"]), facts, linked)
                for d in (docs[0], ready)
            ):
                continue
        try:
            snapshot = service._guide_snapshot(conn, row)
        except ApiError:
            continue  # A missing written brief or cache must not stop other work.
        body = service.GuideTarget(course_id, row["id"], StudyDocMode.API)
        doc_id = _reserve_one(conn, body, snapshot, model, docs[0] if docs else None, waiting)
        if doc_id:
            yield doc_id


def _reserve(course_id, waiting):
    # Baseline and reservations are one transaction, shared with manual clicks.
    with closing(db.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        config = settings.read_settings(conn)
        if (
            not settings.auto_enabled(config)
            or not conn.execute(
                "SELECT 1 FROM courses WHERE id=? AND active=1", (course_id,)
            ).fetchone()
        ):
            return [], 0, None
        previous = conn.execute(
            "SELECT * FROM course_rollups WHERE course_id=?", (course_id,)
        ).fetchone()
        reserved, skipped = _weekly(
            conn, course_id, config.llm_model, previous is not None, waiting
        )
        reserved.extend(_guides(conn, course_id, config.llm_model, waiting))
        refresh = None
        if previous and (
            previous["docx_path"]
            or previous["full_markdown"]
            or previous["status"] in ("ready", "generating")
        ):
            refresh = previous["status"]
        return reserved, skipped, refresh


async def _dispatch(state, course_id, *, retry=True):
    waiting = set()
    reservation = asyncio.create_task(asyncio.to_thread(_reserve, course_id, waiting))
    try:
        reserved, skipped, refresh = await asyncio.shield(reservation)
    except asyncio.CancelledError:
        # SQLite work in a thread may have committed even after cancellation.
        reserved, _, _ = await reservation
        for doc_id in reserved:
            service._failed(doc_id, "cancelled")
        raise
    jobs = []
    try:
        while reserved:
            try:
                job = await service.enqueue_reserved(reserved[0], state, automatic=True)
                jobs.append(job.job_id)
            except ApiError as exc:
                logger.warning("自动生成入队失败 (%s)", exc.code)
            reserved.pop(0)
    finally:
        for doc_id in reserved:
            service._failed(doc_id, "cancelled")
    if jobs or skipped:
        await state.events.changed("study_docs", course_id)
    if refresh:
        status = await asyncio.to_thread(rollup.status, course_id)
        if status.stale and status.transcript_week_count and status.status != "generating":
            try:
                jobs.append(await rollup.enqueue(course_id, False, state, automatic=True))
            except ApiError as exc:
                logger.warning("自动更新录播汇总未入队 (%s)", exc.code)

    async def recheck():
        return await schedule_auto_generation(
            state, trigger="materials_changed", course_ids=[course_id]
        )

    # A running rollup checks fingerprints before every provider call. Replan
    # after it settles if a new scan overlapped that work.
    if refresh == "generating" and (active := state.jobs.rollup_job(course_id)):
        waiting.add(active)
    settled = [job for job in waiting if not state.jobs.recheck_after(job, recheck)]
    if settled and retry:
        # The job finished between the SQLite read and registration above.
        jobs.extend((await _dispatch(state, course_id, retry=False))["job_ids"])
    return {"course_id": course_id, "job_ids": jobs, "deferred_count": skipped}


async def schedule_auto_generation(app_state, *, trigger: str, course_ids: list[int] | None = None):
    """Called by the same hooks for manual and startup sync, periodic and manual Echo."""
    summaries = []
    if not hasattr(app_state, "auto_generation_lock"):
        app_state.auto_generation_lock = asyncio.Lock()
    async with app_state.auto_generation_lock:
        try:
            courses = await asyncio.to_thread(_courses, course_ids)
        except (sqlite3.Error, OSError, ValueError) as exc:
            logger.warning("自动生成设置不可用 (%s, %s)", trigger, type(exc).__name__)
            return []
        for course_id in courses:
            try:
                summaries.append(await _dispatch(app_state, course_id))
            except (sqlite3.Error, OSError, ValueError, ApiError) as exc:
                # Sync already succeeded. Isolate courses without logging provider data.
                logger.warning(
                    "自动生成调度失败 (%s, %s, %s)", trigger, course_id, type(exc).__name__
                )
    return summaries
