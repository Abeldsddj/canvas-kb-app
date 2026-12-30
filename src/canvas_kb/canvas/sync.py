"""Discover via Modules first. The Files tab only supplements this list."""

import asyncio
import json
from collections import defaultdict
from contextlib import ExitStack, closing
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from .. import db, files, settings
from ..ingest.course import normalize_code
from ..ingest.extract import cache_path, extract_cached
from ..ingest.week import module_week
from ..jobs import JobContext
from ..schemas import SyncResult
from ..urls import origin
from .client import MAX_BYTES, CanvasClient, CanvasError, configured_client
from .materials import classify, prune_attachments, update_links
from .pages import empty_description, file_links


def _utc(value):
    if not value:
        return None
    return datetime.fromisoformat(value).astimezone(UTC).isoformat()


def _now():
    return datetime.now(UTC).isoformat()


def _courses(remote, ids, school, *, check_config, discover_only):
    result = []
    with closing(db.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            settings.check_school(conn, school)
            if check_config and settings.canvas_base_url(conn) != school:
                raise ValueError("学校网址已变更，请重新同步")
        except ValueError as exc:
            raise CanvasError("canvas_origin", str(exc)) from None
        first = not conn.execute(
            "SELECT 1 FROM courses WHERE canvas_id IS NOT NULL LIMIT 1"
        ).fetchone()
        listing_only = first and ids is None and (discover_only or len(remote) > 6)
        for item in remote:
            code = item.get("course_code") or item["name"]
            values = code, item["name"], item.get("time_zone"), item["id"]
            row = conn.execute("SELECT * FROM courses WHERE canvas_id=?", (item["id"],)).fetchone()
            if not row:
                normalized = normalize_code(code)
                matches = [
                    r
                    for r in conn.execute("SELECT id,code FROM courses WHERE canvas_id IS NULL")
                    if normalized and normalize_code(r["code"]) == normalized
                ]
                if len(matches) == 1:
                    row = matches[0]
                    conn.execute(
                        """UPDATE courses SET canvas_id=?,
                           active=CASE WHEN ? THEN 0 ELSE active END WHERE id=?""",
                        (item["id"], listing_only, row["id"]),
                    )
            if row:
                conn.execute(
                    "UPDATE courses SET code=?,name=?,time_zone=? WHERE canvas_id=?", values
                )
            else:
                conn.execute(
                    """INSERT INTO courses(code,name,time_zone,canvas_id,folder,active)
                       VALUES (?,?,?,?,?,?)""",
                    (*values, files.new_folder(conn, code), not listing_only),
                )
            course = conn.execute(
                "SELECT * FROM courses WHERE canvas_id=?", (item["id"],)
            ).fetchone()
            if course["active"] and (ids is None or course["id"] in ids):
                result.append(course)
        if remote or not first:
            settings.remember(conn, "canvas_origin", school)
    return result, listing_only


def _assignments(client, course, items, groups, weighted, skip):
    attachments = []
    with closing(db.connect()) as conn, conn:
        # Only a successful, fully paginated list is authoritative.
        conn.execute(
            "UPDATE assignments SET missing=1 WHERE course_id=? AND canvas_id IS NOT NULL",
            (course["id"],),
        )
        previous = dict(
            conn.execute(
                "SELECT canvas_id,description FROM assignments WHERE course_id=? AND canvas_id IS NOT NULL",
                (course["id"],),
            )
        )
        for item in items:
            submission = item.get("submission") or {}
            state = (
                submission.get("workflow_state") or item.get("submission_state") or "unsubmitted"
            )
            fallback = f"/courses/{course['canvas_id']}/assignments/{item['id']}"
            url = client.base.join(item.get("html_url") or fallback)
            if not client.same_origin(url) or url.userinfo:
                url = client.base.join(fallback)
            group = (groups or {}).get(item.get("assignment_group_id"), {})
            description = item.get("description") or ""
            keep_description = _locked(item) and empty_description(description)
            row = conn.execute(
                """INSERT INTO assignments(course_id,canvas_id,title,due_at,points,html_url,
                       submission_state,description,rubric,submission_types,allowed_extensions,
                       omit_from_final_grade,group_name,group_weight)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(course_id,canvas_id) DO UPDATE SET
                       title=excluded.title,due_at=excluded.due_at,points=excluded.points,
                       html_url=excluded.html_url,submission_state=excluded.submission_state,
                       description=CASE WHEN ? THEN assignments.description ELSE excluded.description END,
                       rubric=excluded.rubric,submission_types=excluded.submission_types,
                       allowed_extensions=excluded.allowed_extensions,
                       omit_from_final_grade=excluded.omit_from_final_grade,
                       group_name=CASE WHEN ? THEN assignments.group_name ELSE excluded.group_name END,
                       group_weight=CASE WHEN ? THEN assignments.group_weight ELSE excluded.group_weight END,
                       missing=0 RETURNING id,title,description""",
                (
                    course["id"],
                    item["id"],
                    item["name"],
                    _utc(item.get("due_at")),
                    item.get("points_possible"),
                    str(url),
                    state,
                    description,
                    json.dumps(item.get("rubric") or []),
                    json.dumps(item.get("submission_types") or []),
                    json.dumps(item.get("allowed_extensions") or []),
                    bool(item.get("omit_from_final_grade")),
                    group.get("name") or "",
                    group.get("group_weight") if weighted else None,
                    keep_description,
                    groups is None,
                    groups is None,
                ),
            ).fetchone()
            links = list(
                file_links(client, course["canvas_id"], row["description"], row["title"], skip)
            )
            removed = set()
            if not keep_description:
                # A failed assignments request may have left incomplete placements.
                old = previous.get(item["id"])
                previous_files = set()
                if old and old != description:
                    previous_files = {
                        str(key)
                        for key, _, _ in file_links(
                            client, course["canvas_id"], old, row["title"], lambda *_: None
                        )
                    }
                removed = prune_attachments(
                    conn, row["id"], {str(key) for key, _, _ in links}, previous_files
                )
            attachments.append((row["id"], row["title"], links, removed))
    return attachments


def _locked(item):
    # Files can be hidden from the inventory yet accessible from a page or assignment.
    return bool(item.get("locked_for_user"))


@dataclass
class _Candidate:
    file_id: int
    placements: list[dict] = field(default_factory=list)
    assignment_ids: set[int] = field(default_factory=set)
    removed_from: set[int] = field(default_factory=set)
    metadata: dict | None = None
    verify_course: bool = False

    def add(self, via, name, week=None, *, position=None, assignment_id=None):
        place = {"via": via, "name": name, "week": week}
        if via == "module":
            place["position"] = position
        if assignment_id is not None:
            place["assignment_id"] = assignment_id
            self.assignment_ids.add(assignment_id)
        if place not in self.placements:
            self.placements.append(place)


async def _optional(request, title, skip, fallback):
    try:
        return await request
    except CanvasError as exc:
        if exc.code == "canvas_unauthorized":
            raise
        if exc.status not in (403, 404):
            skip(title, exc.message)
        return fallback


def _save_assignment_modules(course_id, names):
    # Only a complete Modules listing can establish that a placement was removed.
    with closing(db.connect()) as conn, conn:
        conn.execute(
            "UPDATE assignments SET module_name=NULL WHERE course_id=? AND module_name IS NOT NULL",
            (course_id,),
        )
        conn.executemany(
            "UPDATE assignments SET module_name=? WHERE course_id=? AND canvas_id=?",
            ((name, course_id, key) for key, name in names.items()),
        )


async def _discover(client, course, skip, assignments):
    cid = course["canvas_id"]
    candidates = {}
    locked = set()
    pages = defaultdict(list)
    assignment_modules = {}

    def candidate(key):
        return candidates.setdefault(key, _Candidate(key))

    try:
        modules = await client.list_modules(cid)
    except CanvasError as exc:
        if exc.status not in (403, 404):
            raise
        skip("Modules", "该课未开放模块列表")
        modules = None
    for index, module in enumerate(modules or (), 1):
        position = module.get("position", index)
        name = module.get("name") or ""
        for item in module["items"]:
            kind, title = item.get("type"), item.get("title", name)
            if kind == "Assignment" and item.get("content_id") and name.strip():
                key = str(item["content_id"])
                previous = assignment_modules.get(key)
                if not previous or (module_week(previous) is None and module_week(name)):
                    assignment_modules[key] = name
            if _locked(item) or _locked(module):
                skip(title, "已锁定")
                if kind == "File" and item.get("content_id"):
                    locked.add(int(item["content_id"]))
            elif kind in ("ExternalUrl", "ExternalTool"):
                skip(title, "外链或外部工具")
            elif kind == "File" and item.get("content_id"):
                candidate(int(item["content_id"])).add(
                    "module", name, module_week(name), position=position
                )
            elif kind == "Page" and item.get("page_url"):
                pages[item["page_url"]].append((name, position))

    if modules is not None:
        _save_assignment_modules(course["id"], assignment_modules)

    front = await _optional(client.get_front_page(cid), "Front page", skip, None)
    front_slug = (front or {}).get("url") or "front_page"
    if front:
        pages.setdefault(front_slug, [])
    for slug, parents in pages.items():
        if front and slug == front_slug:
            page = front
        else:
            try:
                page = await client.get_page(cid, slug)
            except CanvasError as exc:
                if exc.code == "canvas_unauthorized":
                    raise
                skip(slug, "页面不可访问")
                continue
        title = page.get("title") or slug
        links = file_links(client, cid, page.get("body"), title, skip, table_weeks=True)
        for key, week, bare in links:
            entry = candidate(key)
            entry.verify_course |= bare
            for parent, position in parents:
                entry.add("module", parent, module_week(parent), position=position)
            entry.add("page", title, week)

    for assignment_id, title, links, _ in assignments or ():
        for key, _, bare in links:
            entry = candidate(key)
            entry.verify_course |= bare
            entry.add("assignment", title, assignment_id=assignment_id)
    try:
        for item in await client.list_files(cid):
            entry = candidate(int(item["id"]))
            entry.metadata = item
            entry.add("files", "Files")
    except CanvasError as exc:
        if exc.status not in (403, 404):
            raise
        skip("Files", "该课未开放文件列表")
    for assignment_id, _, _, removed in assignments or ():
        for key in removed:
            if key in candidates:
                candidates[key].removed_from.add(assignment_id)
    folders = await _optional(client.list_folders(cid), "Folders", skip, [])
    return [v for k, v in candidates.items() if k not in locked], {
        folder["id"]: folder.get("full_name") or "" for folder in folders
    }


@dataclass
class _FileProgress:
    ctx: JobContext
    total: int
    done: int = 0

    async def report(self, stage):
        await self.ctx.progress(stage, self.done, self.total)


def _existing(conn, key, course_id):
    row = conn.execute(
        "SELECT * FROM sources WHERE origin='canvas' AND external_id=?", (key,)
    ).fetchone()
    if row and row["course_id"] not in (None, course_id):
        raise CanvasError("file_course_mismatch", "文件已属于另一门课程，保留原件和归类")
    return row


async def _save(client, course, entry, progress, folders, listed):
    item = entry.metadata
    if entry.verify_course:
        try:
            item = await client.get_course_file(course["canvas_id"], entry.file_id)
        except CanvasError as exc:
            if exc.status not in (403, 404):
                raise
            raise CanvasError(
                "file_course_mismatch", f"无法确认文件属于当前课程（{exc.status}），已跳过"
            ) from None
        if (
            not isinstance(item, dict)
            or item.get("id") != entry.file_id
            or item.get("course_id", course["canvas_id"]) != course["canvas_id"]
        ):
            raise CanvasError("file_course_mismatch", "无法确认文件属于当前课程，已跳过")
    key = str(entry.file_id)
    with closing(db.connect()) as conn:
        old = _existing(conn, key, course["id"])
        config = settings.read_settings(conn)
    if item is None or (not entry.verify_course and not item.get("url") and not _locked(item)):
        item = await client.get_file(entry.file_id)
    title = files.safe_name(item.get("display_name") or item.get("filename") or key, extension=True)
    if _locked(item) or not item.get("url"):
        raise CanvasError("file_locked", "文件已锁定或不可访问")
    if (item.get("size") or 0) > MAX_BYTES:
        raise CanvasError("file_too_large", "文件超过大小限制")
    updated = _utc(item.get("updated_at"))
    folder = folders.get(item.get("folder_id"), "")
    unchanged = bool(
        old and updated and old["remote_updated_at"] == updated and Path(old["path"]).is_file()
    )
    with ExitStack() as stack:
        result = None
        if unchanged:
            source = Path(old["path"])
            digest = old["sha256"]
            # A lost cache can be repaired from the original without downloading it.
            if (
                old["text_status"] != "unsupported"
                and (
                    old["text_status"] in ("pending", "error")
                    or not cache_path(digest, Path(old["title"]).suffix).is_file()
                )
                and await asyncio.to_thread(files.sha256_file, source) == digest
            ):
                result = await asyncio.to_thread(extract_cached, source, digest)
        else:
            await progress.report("downloading")
            root = files.output_root(config)
            root.mkdir(parents=True, exist_ok=True)
            source = Path(stack.enter_context(TemporaryDirectory(dir=root))) / title
            await client.download(item["url"], source)
            await progress.report("extracting")
            digest = await asyncio.to_thread(files.sha256_file, source)
            result = await asyncio.to_thread(extract_cached, source, digest)

        with closing(db.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            # Re-read after network/CPU work so a concurrent manual correction wins.
            old = _existing(conn, key, course["id"])
            # Refresh provenance even for unchanged and manually placed files.
            placements = json.dumps(entry.placements, ensure_ascii=False)
            if old and old["assigned_by"] == "user":
                course_id, kind, week = old["course_id"], old["kind"], old["week"]
            else:
                course_id = course["id"]
                kind, week = classify(title, entry.placements, folder)
            if old and old["sha256"] == digest and Path(old["path"]).is_file():
                path = Path(old["path"])
                if old["assigned_by"] == "rule":
                    path = files.move_material(config, path, course["folder"], week, kind)
            else:
                target = files.material_dir(config, course["folder"], week, kind)
                target.mkdir(parents=True, exist_ok=True)
                update = date.today() if old and old["sha256"] != digest else None
                path = files.install_file(source, target / title, updated_on=update)
            fields = ("kind", "week", "title", "path", "placements", "course_id")
            changed = (
                not unchanged
                or result is not None
                or old["missing"]
                or tuple(old[k] for k in fields)
                != (kind, week, title, str(path), placements, course_id)
            )
            source_id = (
                old["id"]
                if not changed
                else conn.execute(
                    """INSERT INTO sources(course_id,week,title,path,external_id,sha256,bytes,remote_updated_at,
                         text_status,page_count,empty_pages,created_at,origin,kind,placements)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'canvas',?,?)
                         ON CONFLICT(origin,external_id) DO UPDATE SET course_id=excluded.course_id,
                         week=excluded.week,title=excluded.title,path=excluded.path,sha256=excluded.sha256,
                         bytes=excluded.bytes,remote_updated_at=excluded.remote_updated_at,
                         text_status=excluded.text_status,page_count=excluded.page_count,
                         empty_pages=excluded.empty_pages,missing=0,kind=excluded.kind,
                         placements=excluded.placements RETURNING id""",
                    (
                        course_id,
                        week,
                        title,
                        str(path),
                        key,
                        digest,
                        old["bytes"] if unchanged else path.stat().st_size,
                        updated,
                        result.status if result else old["text_status"],
                        result.page_count if result else old["page_count"],
                        json.dumps(result.empty_pages) if result else old["empty_pages"],
                        _now(),
                        kind,
                        placements,
                    ),
                ).fetchone()[0]
            )
            if listed and course_id == course["id"]:
                # A file can reappear in Modules several syncs after it vanished
                # from an assignment body. Its last saved placements still apply.
                if old and not entry.assignment_ids:
                    entry.removed_from.update(
                        p["assignment_id"]
                        for p in json.loads(old["placements"])
                        if p["via"] == "assignment" and "assignment_id" in p
                    )
                assignments = conn.execute(
                    "SELECT id,title FROM assignments WHERE course_id=? AND missing=0", (course_id,)
                ).fetchall()
                update_links(conn, source_id, title, entry, assignments)
        if changed:
            await progress.ctx.events.changed("sources", course_id)
        return not unchanged


async def _save_batch(canvas, course, entries, progress, skip, folders, listed):
    async def save(entry):
        saved = False
        try:
            saved = await _save(canvas, course, entry, progress, folders, listed)
        except CanvasError as exc:
            if exc.code == "canvas_unauthorized":
                raise
            skip((entry.metadata or {}).get("display_name", str(entry.file_id)), exc.message)
        except (httpx.HTTPError, httpx.InvalidURL):
            skip((entry.metadata or {}).get("display_name", str(entry.file_id)), "文件网络请求失败")
        # Advance on completion, including unchanged and skipped files, never on dispatch.
        progress.done += 1
        await progress.report("extracting" if saved else "downloading")
        return saved

    # Bound downloaded files and concurrent parsers, not only network connections.
    # An authenticated Canvas 401 cancels siblings before the HTTP client closes.
    tasks = [asyncio.create_task(save(entry)) for entry in entries]
    try:
        return sum(await asyncio.gather(*tasks))
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def sync(
    ctx: JobContext,
    course_ids: list[int] | None = None,
    *,
    discover_only: bool = False,
    client: CanvasClient | None = None,
) -> SyncResult:
    skipped = []
    downloaded = 0
    await ctx.progress("listing")
    check_config = client is None
    if client is None:
        with closing(db.connect()) as conn:
            try:
                base = settings.canvas_base_url(conn)
                if base:
                    settings.check_school(conn, base)
            except ValueError as exc:
                raise CanvasError("canvas_origin", str(exc)) from None
            client = configured_client(base)
    async with client as canvas:
        remote = {c["id"]: c for c in await canvas.list_active_courses() if c.get("name")}
        courses, discovered_only = _courses(
            remote.values(),
            course_ids,
            origin(canvas.base),
            check_config=check_config,
            discover_only=discover_only,
        )
        await ctx.events.changed("courses")
        pending = []
        for course in courses:
            await ctx.progress("listing")
            cid = course["canvas_id"]

            def skip(title, reason, course_id=course["id"]):
                skipped.append({"course_id": course_id, "title": title, "reason": reason})

            groups = await _optional(
                canvas.list_assignment_groups(cid), "Assignment groups", skip, None
            )
            assignments = None
            try:
                assignments = _assignments(
                    canvas,
                    course,
                    await canvas.list_assignments(cid),
                    {g["id"]: g for g in groups} if groups is not None else None,
                    remote[cid].get("apply_assignment_group_weights") is not False,
                    skip,
                )
            except CanvasError as exc:
                if exc.code == "canvas_unauthorized":
                    raise
                skip(
                    "Assignments", "该课未开放作业列表" if exc.status in (403, 404) else exc.message
                )
            try:
                entries, folders = await _discover(canvas, course, skip, assignments)
            except CanvasError as exc:
                if exc.code == "canvas_unauthorized":
                    raise
                skip(course["name"], exc.message)
                continue
            pending.append((course, entries, skip, folders, assignments is not None))

        progress = _FileProgress(ctx, sum(len(entries) for _, entries, *_ in pending))
        for course, entries, skip, folders, listed in pending:
            for i in range(0, len(entries), 4):
                downloaded += await _save_batch(
                    canvas, course, entries[i : i + 4], progress, skip, folders, listed
                )
            if listed:
                await ctx.events.changed("assignments", course["id"])
            with closing(db.connect()) as conn, conn:
                conn.execute(
                    "UPDATE courses SET last_synced_at=? WHERE id=?", (_now(), course["id"])
                )
            await ctx.events.changed("courses", course["id"])
    ctx.synced_course_ids = [course["id"] for course in courses]
    return {
        "discovered_only": discovered_only,
        "courses_found": len(remote),
        "courses": len(courses),
        "downloaded": downloaded,
        "partial": bool(skipped),
        "skipped_count": len(skipped),
        "skipped_items": skipped,
    }
