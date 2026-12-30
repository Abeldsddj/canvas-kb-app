"""Classification is independent of linking. A weekly slide can support several tasks."""

import json
import re
import unicodedata
from pathlib import Path

from ..ingest.week import slide_week

_TASK_MODULE = re.compile(r"assessment|assignment|作业|考核", re.IGNORECASE)
_STRONG = re.compile(
    r"\b(?:assignment|assessment|project|task|case) brief\b|\bbrief$"
    r"|rubric|marking[\s_-]*(?:guide|criteria)|assignment[\s_-]*instructions|作业说明|评分标准",
    re.IGNORECASE,
)
_WEAK = re.compile(r"project|case|report|quiz|exam|brief", re.IGNORECASE)
_NUMBER = re.compile(r"(?<![a-z])(?P<type>assignment|assessment|作业|考核)\s*0*(\d+)(?!\d)")


def classify(title, placements, folder):
    modules = [p for p in placements if p["via"] == "module"]
    module = next((p["name"] for p in modules if p["week"]), "")
    row = next((p["week"] for p in placements if p["via"] == "page" and p["week"]), None)
    # A filename alone (e.g. "Week 3 Deferred Progress Report") doesn't turn
    # assessment material into a lecture slide. An actual weekly placement can.
    uses = {p["via"] for p in placements} - {"files"}
    if not module and (
        uses == {"assignment"}
        or any(_TASK_MODULE.search(p["name"]) for p in modules)
        or _STRONG.search(_normal(Path(title).stem))
    ):
        return ("slide", row) if row else ("task", None)
    return "slide", slide_week(title, module, folder=folder, row_week=row)


def _normal(text):
    return re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", text).casefold()).strip()


def matches(title, placements, assignments):
    """Return possible assignment IDs and whether a single match can be linked."""
    filename = _normal(Path(title).stem)
    names = [filename, *(_normal(p["name"]) for p in placements if p["via"] == "module")]
    numbers = {pair for name in names for pair in _NUMBER.findall(name)}
    hits = set()
    for row in assignments:
        target = _normal(row["title"])
        if numbers.intersection(_NUMBER.findall(target)) or (
            target and any(f" {target} " in f" {name} " for name in names)
        ):
            hits.add(row["id"])
    weak_only = _WEAK.search(title) and not (_STRONG.search(filename) or numbers)
    return hits, len(hits) == 1 and not weak_only


def suggest(row, placements, assignment_id, assignments):
    hits, _ = matches(row["title"], placements, assignments)
    if hits:
        return assignment_id in hits
    return row["kind"] == "task" or bool(_WEAK.search(row["title"]))


def prune_attachments(conn, assignment_id, current_files, previous_files):
    """Reconcile even files no longer discoverable via Modules or the Files tab."""
    removed = set()
    rows = conn.execute(
        """SELECT s.id, s.external_id, s.placements FROM assignment_sources l
           JOIN sources s ON s.id=l.source_id WHERE l.assignment_id=?
           AND l.assigned_by='rule' AND l.linked=1 AND s.origin='canvas'""",
        (assignment_id,),
    ).fetchall()
    for row in rows:
        if row["external_id"] in current_files:
            continue
        # Older placements didn't record IDs. Direct links always took
        # precedence over name matches for a file with assignment placements.
        if row["external_id"] in previous_files or any(
            p["via"] == "assignment" and p.get("assignment_id", assignment_id) == assignment_id
            for p in json.loads(row["placements"])
        ):
            conn.execute(
                """DELETE FROM assignment_sources
                   WHERE assignment_id=? AND source_id=? AND assigned_by='rule'""",
                (assignment_id, row["id"]),
            )
            removed.add(int(row["external_id"]))
    return removed


def update_links(conn, source_id, title, entry, assignments):
    targets = entry.assignment_ids
    if not targets:
        hits, unique = matches(title, entry.placements, assignments)
        if unique:
            # A superseded brief can still be listed with the same name in
            # Modules or Files. Remember only this conflicting name match until
            # the teacher explicitly links it again. User decisions always win.
            conn.executemany(
                """INSERT INTO assignment_sources(assignment_id,source_id,linked,assigned_by)
                   VALUES (?,?,0,'rule') ON CONFLICT DO NOTHING""",
                [(aid, source_id) for aid in hits & entry.removed_from],
            )
            targets = hits - entry.removed_from
    existing = {
        row[0]
        for row in conn.execute(
            """SELECT assignment_id FROM assignment_sources
               WHERE source_id=? AND assigned_by='rule' AND linked=1""",
            (source_id,),
        )
    }
    if existing == targets:
        return
    conn.execute(
        "DELETE FROM assignment_sources WHERE source_id=? AND assigned_by='rule' AND linked=1",
        (source_id,),
    )
    conn.executemany(
        """INSERT INTO assignment_sources(assignment_id,source_id,linked,assigned_by)
           VALUES (?,?,1,'rule') ON CONFLICT(assignment_id,source_id)
           DO UPDATE SET linked=1 WHERE assigned_by='rule' AND ?""",
        [(aid, source_id, aid in entry.assignment_ids) for aid in targets],
    )
