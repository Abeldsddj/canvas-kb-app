"""Read-only index of one directory level of EchoTranscripts."""

import asyncio
import hashlib
import json
import re
import stat
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path

from .. import db, settings
from ..files import echo_root
from ..schemas import EchoScanResponse
from .course import course_keys
from .extract import cache_path, extract_cached
from .week import extract_week, in_semester, monday, teaching_week

MAX_SIZE = 12 * 1024 * 1024
_NAME = re.compile(r"^W(\d+)_(\d{4}-\d{2}-\d{2}|日期未知)_", re.IGNORECASE)


class NotClaimable(ValueError):
    """Recovered can contain recordings from unrelated courses."""


def _recovered(directory: str) -> bool:
    return directory.casefold() == "recovered"


def _dedup_key(path, digest):
    # Identical bytes in Recovered must not inherit a different file's manual claim.
    return _recovered(path.parent.name), digest


def _metadata(name: str):
    if match := _NAME.match(name):
        try:
            return int(match[1]), date.fromisoformat(match[2])
        except ValueError:
            return int(match[1]), None
    return None, None


def _match(courses, directory, day, calendar, previous=None):
    if _recovered(directory):
        return None
    in_term = in_semester(day, calendar)
    keys = course_keys(directory)
    matches = []
    for row in courses:
        # Keep out-of-term directory claims only for files already claimed.
        if directory in json.loads(row["echo_dirs"]) and (in_term or previous == row["id"]):
            return row["id"]
        if in_term and keys & (course_keys(row["code"]) | course_keys(row["name"])):
            matches.append(row["id"])
    if len(matches) == 1:
        return matches[0]
    return previous if previous in matches else None


def claim_echo_directory(directory: str, course_id: int) -> None:
    if _recovered(directory):
        raise NotClaimable("Recovered 可能包含多门课的字幕，不能整目录认领")
    if directory in ("", ".", "..") or any(c in directory for c in "/\\\0"):
        raise ValueError("无效课程目录")
    with closing(db.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        courses = conn.execute("SELECT id,echo_dirs FROM courses").fetchall()
        if not any(c["id"] == course_id for c in courses):
            raise LookupError("课程不存在")
        for row in courses:
            names = json.loads(row["echo_dirs"])
            new = [n for n in names if n != directory]
            if row["id"] == course_id:
                new.append(directory)
            if new != names:
                conn.execute(
                    "UPDATE courses SET echo_dirs=? WHERE id=?", (json.dumps(new), row["id"])
                )
        conn.execute(
            """UPDATE sources SET course_id=? WHERE origin='echo' AND assigned_by='rule'
                     AND substr(external_id,1,instr(external_id,'/')-1)=?""",
            (course_id, directory),
        )
        _realign(conn, settings.read_settings(conn).calendar)


def _relative_weeks(conn, rows, dates, calendar):
    """Only collapse gaps shared by all courses, with slide evidence of overflow."""
    matched = {}
    for row in rows:
        day = dates[row["id"]]
        if row["course_id"] is None or not day or not in_semester(day, calendar):
            continue
        start = monday(day)
        if not calendar or start >= calendar.week_one_monday:
            matched[row["id"]] = (row["course_id"], start)
    if not matched:
        return {}
    active = sorted({start for _, start in matched.values()})
    first = calendar.week_one_monday if calendar else active[0]
    weeks = {start: 1 + (start - first).days // 7 for start in active}
    limits = dict(
        conn.execute(
            """SELECT course_id,max(week) FROM sources
           WHERE kind='slide' AND week IS NOT NULL GROUP BY course_id"""
        )
    )
    # A gap in one course is insufficient. Manual records also count as
    # evidence of teaching but their own week is never updated.
    gap = weeks[active[-1]] - weeks[active[0]] + 1 > len(active)
    if gap and any(
        course in limits and weeks[start] > limits[course] for course, start in matched.values()
    ):
        weeks = {start: week for week, start in enumerate(active, 1)}
    return {
        key: min(weeks[start], limits.get(course, weeks[start]))
        for key, (course, start) in matched.items()
    }


def _realign(conn, calendar):
    """Run after matching, including older indexed files and cache hits."""
    rows = conn.execute(
        """SELECT id,course_id,title,recorded_on,week,assigned_by
           FROM sources WHERE origin='echo'"""
    ).fetchall()
    dates = {}
    for row in rows:
        try:
            day = date.fromisoformat(row["recorded_on"]) if row["recorded_on"] else None
        except ValueError:
            day = None
        dates[row["id"]] = day or _metadata(row["title"])[1]
    explicit_breaks = bool(calendar and calendar.holidays)
    relative = {} if explicit_breaks else _relative_weeks(conn, rows, dates, calendar)
    changes = []
    for row in rows:
        if row["assigned_by"] != "rule":
            continue
        # Echo's leading Wxx counts breaks and is never a teaching week.
        week = extract_week(_NAME.sub("", Path(row["title"]).stem), allow_lecture=False)
        if week is None:
            week = (
                teaching_week(dates[row["id"]], calendar)
                if explicit_breaks
                else relative.get(row["id"])
            )
        if week != row["week"]:
            changes.append((week, row["id"]))
    conn.executemany("UPDATE sources SET week=? WHERE id=? AND assigned_by='rule'", changes)


def _stat(path):
    info = path.stat()
    return info.st_size, info.st_mtime_ns


def _snapshot():
    files = {}
    try:
        with closing(db.connect()) as conn:
            root = echo_root(settings.read_settings(conn))
        try:
            directories = list(root.iterdir())
        except FileNotFoundError:
            return root, {}
        for directory in directories:
            # Unlike is_dir/is_file, lstat propagates permission failures.
            if not stat.S_ISDIR(directory.lstat().st_mode):
                continue
            for path in directory.iterdir():
                if path.suffix.lower() == ".vtt" and stat.S_ISREG(path.lstat().st_mode):
                    files[path] = _stat(path)
    except OSError:
        # A racing rename or denied Downloads permission makes the listing incomplete.
        return None, None
    return root, files


class EchoScanner:
    def __init__(self, stable_seconds: float = 2, sleep=asyncio.sleep):
        self.stable_seconds = stable_seconds
        self.sleep = sleep
        self.lock = asyncio.Lock()
        self.known = {}
        self.changed_course_ids = []

    async def scan(self) -> tuple[EchoScanResponse, bool]:
        async with self.lock:
            root, snapshot = await asyncio.to_thread(_snapshot)
            if snapshot and any(self.known.get(p, (None,))[0] != s for p, s in snapshot.items()):
                await self.sleep(self.stable_seconds)
            result, changed, courses = await asyncio.to_thread(self._index, root, snapshot)
            self.changed_course_ids = courses
            return result, changed

    def _read(self, path, stamp):
        if not 0 < stamp[0] <= MAX_SIZE or path.parent.is_symlink() or path.is_symlink():
            return None
        if _stat(path) != stamp:
            return None
        if (
            (known := self.known.get(path))
            and known[0] == stamp
            and cache_path(known[1], path.suffix).is_file()
        ):
            return known
        with path.open("rb") as handle:
            data = handle.read(MAX_SIZE + 1)
        if len(data) != stamp[0] or _stat(path) != stamp:
            return None
        if not re.match(rb"^(?:\xef\xbb\xbf)?WEBVTT(?:[ \t\r\n]|$)", data):
            return None
        digest = hashlib.sha256(data).hexdigest()
        parsed = extract_cached(path, digest, transcript=True, data=data)
        return stamp, digest, parsed.duration_s, parsed.status

    @staticmethod
    def _assigned(conn):
        return set(
            conn.execute(
                """SELECT course_id,id,week,sha256,text_status FROM sources
                   WHERE origin='echo' AND course_id IS NOT NULL AND missing=0 AND excluded=0"""
            )
        )

    def _index(self, root, snapshot):
        valid = {}
        for path, stamp in (snapshot or {}).items():
            try:
                if item := self._read(path, stamp):
                    valid[path] = item
            except PermissionError:
                snapshot = None
                break
            except (OSError, ValueError, OverflowError):
                continue
        if snapshot is not None:
            self.known = valid
        added = 0
        with closing(db.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            before = self._assigned(conn)
            config = settings.read_settings(conn)
            if snapshot is not None and root == echo_root(config):
                courses = conn.execute("SELECT id,code,name,echo_dirs FROM courses").fetchall()
                existing = {
                    r["external_id"]: r
                    for r in conn.execute("SELECT * FROM sources WHERE origin='echo'")
                }
                # Prefer the already indexed path when two names have identical bytes.
                by_hash = {_dedup_key(Path(r["path"]), r["sha256"]): r for r in existing.values()}
                for row in existing.values():
                    if Path(row["path"]) not in snapshot and not row["missing"]:
                        conn.execute("UPDATE sources SET missing=1 WHERE id=?", (row["id"],))
                seen = set()
                for path, (stamp, digest, duration, status) in valid.items():
                    relative = path.relative_to(root).as_posix()
                    key = _dedup_key(path, digest)
                    duplicate = by_hash.get(key)
                    if key in seen:
                        continue
                    if duplicate and duplicate["external_id"] != relative:
                        other = Path(duplicate["path"])
                        if other in valid and valid[other][1] == digest:
                            continue
                        if other not in snapshot and relative not in existing:
                            conn.execute(
                                "UPDATE sources SET external_id=? WHERE id=?",
                                (relative, duplicate["id"]),
                            )
                            existing[relative] = duplicate
                        elif other in snapshot and other not in valid:
                            continue
                    seen.add(key)
                    old = existing.get(relative)
                    hint, day = _metadata(path.name)
                    course = _match(
                        courses,
                        path.parent.name,
                        day,
                        config.calendar,
                        old["course_id"] if old else None,
                    )
                    if old and old["assigned_by"] == "user":
                        course = old["course_id"]
                    values = (
                        course,
                        str(path),
                        digest,
                        stamp[0],
                        duration,
                        hint,
                        day.isoformat() if day else None,
                        path.name,
                        status,
                    )
                    fields = [
                        "course_id",
                        "path",
                        "sha256",
                        "bytes",
                        "duration_s",
                        "week_hint",
                        "recorded_on",
                        "title",
                        "text_status",
                    ]
                    if old:
                        if old["missing"] or tuple(old[k] for k in fields) != values:
                            conn.execute(
                                """UPDATE sources SET course_id=?,path=?,sha256=?,bytes=?,
                                duration_s=?,week_hint=?,recorded_on=?,title=?,text_status=?,
                                missing=0 WHERE id=?""",
                                (*values, old["id"]),
                            )
                    else:
                        conn.execute(
                            """INSERT INTO sources(course_id,path,sha256,bytes,duration_s,week_hint,
                            recorded_on,title,text_status,external_id,created_at,kind,origin)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?,'transcript','echo')""",
                            (*values, relative, datetime.now(UTC).isoformat()),
                        )
                        added += 1
            _realign(conn, config.calendar)
            unclaimed = conn.execute(
                "SELECT count(*) FROM sources WHERE origin='echo' AND course_id IS NULL"
            ).fetchone()[0]
            changed = bool(conn.total_changes)
            courses = sorted({r[0] for r in before ^ self._assigned(conn)}) if changed else []
            return EchoScanResponse(added=added, unclaimed=unclaimed), changed, courses
