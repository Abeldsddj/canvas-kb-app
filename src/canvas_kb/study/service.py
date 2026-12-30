"""Study snapshot, persistence and job orchestration. Own all SQL for this package."""

import asyncio
import hashlib
import json
import re
import sqlite3
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from threading import Event
from zipfile import ZIP_DEFLATED, ZipFile

from openai import (
    APIConnectionError,
    AsyncOpenAI,
    AuthenticationError,
    DefaultAsyncHttpxClient,
    RateLimitError,
)

from .. import db, files, paths, settings
from ..api.errors import ApiError
from ..events import EventBus
from ..ingest.extract import source_cache
from ..jobs import JobContext, JobError
from ..schemas import (
    BatchStudyDocCreate,
    BatchStudyDocCreated,
    BatchStudyDocResponse,
    BatchStudyDocSkipped,
    Bundle,
    StudyDoc,
    StudyDocAwaitingPaste,
    StudyDocCreate,
    StudyDocMode,
    StudyDocQueued,
    StudyDocReady,
)
from . import scope
from .audit import audit, preview_markdown
from .engine import ApiEngine, Generated, Progress, TruncatedMapError, finish
from .guide import GuideFacts, facts_for, linked_sources, materials_changed
from .parse import NotAStudyDocError, parse
from .prompt import PROMPT_VERSION, Source, build_prompt, bundle


def _now():
    return datetime.now(UTC).isoformat()


def _doc(conn: sqlite3.Connection, doc_id: int) -> sqlite3.Row:
    row = conn.execute(
        """SELECT d.*, c.code, c.name, c.folder,
        (SELECT id FROM jobs WHERE kind='generate' AND ref_id=d.id ORDER BY id DESC LIMIT 1) job_id
        FROM study_docs d JOIN courses c ON c.id=d.course_id WHERE d.id=?""",
        (doc_id,),
    ).fetchone()
    if row is None:
        raise ApiError(404, "study_doc_not_found", "学习文档不存在")
    return row


def _sources(snapshot: list[dict], *, read: bool = True) -> list[Source]:
    result = []
    for item in snapshot:
        facts = GuideFacts.model_validate(item["facts"]) if "facts" in item else None
        text = facts.text if read and facts else ""
        if read and item["cache"]:
            try:
                text = (paths.text_cache_dir() / item["cache"]).read_text(encoding="utf8")
            except (OSError, UnicodeError) as e:
                raise ApiError(409, "missing_text", "原材料缓存不可用，请重新选择材料生成。") from e
        result.append(
            Source(
                item["label"],
                item["title"],
                text,
                item["duration_s"],
                tuple(item["empty_pages"]),
                item["scan"],
                facts,
                unread=item.get("unread"),
            )
        )
    return result


@dataclass(frozen=True)
class Material:
    row: dict
    cache: Path | None = None
    chars: int = 0
    scan: bool = False
    missing_text: bool = False

    @property
    def recording(self) -> bool:
        return self.row["kind"] == "transcript"


def _scan(row, pages) -> bool:
    return row["kind"] != "transcript" and (
        row["text_status"] == "no_text"
        or (
            row["page_count"] is not None
            and row["page_count"] > 0
            and len(pages) >= 0.8 * row["page_count"]
        )
    )


def material_for(row: dict) -> Material:
    """Check the actual cache once per source, including when computing week states."""
    if row.get("excluded") or row.get("missing"):
        return Material(row)
    pages = row["empty_pages"]
    if _scan(row, pages):
        return Material(row, scan=True)
    if row["text_status"] not in ("ok", "partial"):
        return Material(row)
    try:
        cache = source_cache(row["sha256"], Path(row["title"]).suffix)
        text = cache.read_text(encoding="utf8")
    except (OSError, ValueError):
        return Material(row, missing_text=True)
    return Material(row, cache, len(text)) if text.strip() else Material(row)


_INPUT_KINDS = {
    "preview": ("slide",),
    "review": ("slide", "transcript"),
    "lecture": ("slide", "transcript"),
}
_BLOCKED = {
    "no_slides": "还缺可用课件，请先添加课件。",
    "scans_only": "所选课件都是扫描件，请添加一份有可读文字的课件。",
    "no_transcript": "还缺录音字幕，请先添加一份有效字幕。",
    "transcript_pending": "录音字幕还在读取，请稍后再试。",
    "missing_text": "原材料缓存不可用，请重新导入材料。",
}


def select_materials(kind: str, materials: list[Material]) -> tuple[list[Material], str | None]:
    """Single eligibility rule for the overview, course week, single and batch requests."""
    inputs = [
        m
        for m in materials
        if m.row["kind"] in _INPUT_KINDS[kind]
        and not m.row.get("excluded")
        and not m.row.get("missing")
    ]
    # Lecture slides are optional spelling aids. Only readable text is useful.
    if kind == "lecture":
        inputs = [m for m in inputs if m.recording or m.chars]
    usable = [m for m in inputs if m.chars or m.scan]
    if kind in ("preview", "review"):
        slides = [m for m in inputs if not m.recording]
        if not any(m.chars or m.missing_text for m in slides):
            return usable, "scans_only" if any(m.scan for m in slides) else "no_slides"
    if any(m.recording and m.row["text_status"] == "pending" for m in inputs):
        return usable, "transcript_pending"
    if any(m.missing_text for m in inputs):
        return usable, "missing_text"
    if kind == "lecture" and not any(m.recording for m in usable):
        return usable, "no_transcript"
    return usable, None


def weekly_stale(kind, current, usable):
    snapshot = json.loads(current["sources"])
    automatic = bool(snapshot and snapshot[0].get("automatic"))
    recorded = [s for s in snapshot if s.get("label", "").startswith("R")]
    if kind == "lecture":
        snapshot = recorded
        usable = [m for m in usable if m.recording]
    selected = {s["id"]: s.get("sha256") for s in snapshot}
    now = {m.row["id"]: m.row["sha256"] for m in usable}
    if automatic:
        # All eligible materials were included. Realignment can move an older
        # recording into this week without changing its creation timestamp.
        return selected != now
    # An intentionally deselected older source doesn't make a fresh document stale.
    # The first recording changes the review even when reassigned from an older week.
    return (
        any(now.get(i) != digest for i, digest in selected.items())
        or any(
            m.row["id"] not in selected and m.row["created_at"] > current["created_at"]
            for m in usable
        )
        or (kind == "review" and not recorded and any(m.recording for m in usable))
    )


def _snapshot(conn: sqlite3.Connection, body: StudyDocCreate) -> tuple[list[dict], int]:
    if body.source_ids is None:
        selected = conn.execute(
            "SELECT * FROM sources WHERE course_id=? AND week=? ORDER BY id",
            (body.course_id, body.week),
        )
    else:
        rows = conn.execute("SELECT * FROM sources WHERE course_id=?", (body.course_id,))
        by_id = {r["id"]: r for r in rows}
        if any(sid not in by_id for sid in body.source_ids):
            raise ApiError(422, "invalid_sources", "所选材料不存在或不属于本课程。")
        selected = [by_id[sid] for sid in dict.fromkeys(body.source_ids)]
    materials = []
    for r in selected:
        if r["kind"] not in _INPUT_KINDS[body.kind]:
            continue
        materials.append(material_for({**r, "empty_pages": json.loads(r["empty_pages"])}))
    usable, reason = select_materials(body.kind, materials)
    if reason:
        raise ApiError(409 if reason == "missing_text" else 422, reason, _BLOCKED[reason])
    return weekly_snapshot(usable), sum(m.chars for m in usable)


def weekly_snapshot(usable):
    counts = {"R": 0, "S": 0}
    snapshot = []
    for material in usable:
        r = material.row
        prefix = "R" if material.recording else "S"
        counts[prefix] += 1
        snapshot.append(
            {
                "id": r["id"],
                "label": f"{prefix}{counts[prefix]}",
                "sha256": r["sha256"],
                "title": r["title"],
                "duration_s": r["duration_s"],
                "empty_pages": r["empty_pages"],
                "scan": material.scan,
                "cache": material.cache.name if material.cache else None,
            }
        )
    return snapshot


def guide_materials(conn, assignment, facts):
    linked = []
    for row in linked_sources(conn, assignment, facts):
        pages = json.loads(row["empty_pages"])
        unread = None if row["text_status"] in ("ok", "partial") else row["text_status"]
        if _scan(row, pages):
            unread = "no_text"
        linked.append(dict(row, unread=unread, empty_pages=pages))
    # Keep readable S2... labels stable when an unread attachment is present.
    return sorted(linked, key=lambda s: bool(s["unread"]))


def _guide_snapshot(conn, assignment) -> list[dict]:
    facts = facts_for(conn, assignment)
    linked = guide_materials(conn, assignment, facts)
    if facts.scope_guide:
        facts.reminders = scope.reminders(conn, assignment["course_id"], facts)
    elif not facts.has_brief and not any(not s["unread"] for s in linked):
        raise ApiError(422, "no_brief", "请先上传或关联有可读文字的作业说明文件。")
    snapshot = [
        {
            "id": None,
            "label": "S1",
            "title": "Canvas 作业页",
            "sha256": facts.digest,
            "facts": facts.model_dump(mode="json"),
            "duration_s": None,
            "empty_pages": [],
            "scan": False,
            "cache": None,
        }
    ]
    for row in linked:
        pages = row["empty_pages"]
        cache = None
        if not row["unread"]:
            material = material_for(row)
            if not material.cache:
                raise ApiError(409, "missing_text", "原材料缓存不可用，请重新导入材料。")
            cache = material.cache.name
        snapshot.append(
            {
                "id": row["id"],
                "label": f"S{len(snapshot) + 1}",
                "title": row["title"],
                "sha256": row["sha256"],
                "duration_s": None,
                "empty_pages": pages,
                "scan": False,
                "cache": cache,
                "unread": row["unread"],
            }
        )
    return snapshot


def _bundle_path(doc_id: int):
    return paths.data_dir() / "cache" / "bundles" / f"{doc_id}.md"


def _read_bundle(row: sqlite3.Row) -> str:
    if row["mode"] != "web":
        raise ApiError(409, "not_web_doc", "仅网页模式提供材料包。")
    try:
        return _bundle_path(row["id"]).read_bytes().decode()
    except FileNotFoundError as e:
        raise ApiError(404, "bundle_not_found", "材料包不存在，请重新生成。") from e


def download(doc_id: int) -> str:
    with closing(db.connect()) as conn:
        return _read_bundle(_doc(conn, doc_id))


def download_bundles(course_id: int, doc_ids: list[int]) -> bytes:
    ids = list(dict.fromkeys(doc_ids))
    placeholders = ",".join("?" for _ in ids)
    with closing(db.connect()) as conn:
        docs = conn.execute(
            f"""SELECT id,week,kind,mode FROM study_docs
                WHERE course_id=? AND mode='web' AND week IS NOT NULL AND id IN ({placeholders})
                ORDER BY week,kind,id""",
            (course_id, *ids),
        ).fetchall()
    if len(docs) != len(ids):
        raise ApiError(404, "study_doc_not_found", "本课程中找不到所选网页学习文档。")
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr(
            "00_使用说明.txt",
            "请按周次逐份将 .md 材料包发给网页 AI，每份新建一个对话。若有扫描件，请附上原文件。\n"
            "请 AI 按材料包要求生成完整 Markdown，再将回复贴回 Canvas-KB 对应周次的"
            + "、".join(paths.STUDY_TITLES.values())
            + "相应栏目，生成 Word。\n",
        )
        for doc in docs:
            title = paths.STUDY_TITLES[doc["kind"]]
            stem = f"W{doc['week']:02d}_{title}_材料包"
            name = f"{stem}.md"
            if name in archive.namelist():
                name = f"{stem}_{doc['id']}.md"
            archive.writestr(name, _read_bundle(doc))
    return output.getvalue()


def get_doc(doc_id: int) -> StudyDoc:
    with closing(db.connect()) as conn:
        row = _doc(conn, doc_id)
    materials: Bundle | None = None
    if row["status"] == "awaiting_paste":
        materials = bundle(_read_bundle(row), _sources(json.loads(row["sources"]), read=False))
    preview = row["audited_markdown"]
    if preview is None and row["raw_markdown"]:
        # Pre-migration documents only have raw text. Never fall back to showing
        # unchecked citations, even when an old source cache is missing.
        try:
            sources = _sources(json.loads(row["sources"]))
            preview = preview_markdown(
                audit(parse(row["raw_markdown"]), row["kind"], sources).document
            )
        except (ApiError, NotAStudyDocError):
            preview = "原材料不可用，无法核对预览。请打开已导出的 Word。"
    return StudyDoc(
        id=row["id"],
        course_id=row["course_id"],
        week=row["week"],
        assignment_id=row["assignment_id"],
        kind=row["kind"],
        mode=row["mode"],
        status=row["status"],
        job_id=row["job_id"],
        markdown=preview,
        raw_markdown=row["raw_markdown"],
        docx_path=row["docx_path"],
        bundle=materials,
        warnings=json.loads(row["warnings"]),
        error_code=row["error_code"],
    )


@dataclass(frozen=True)
class GuideTarget:
    course_id: int
    assignment_id: int
    mode: StudyDocMode
    kind = "guide"
    week = None


def reserve_doc(
    conn, body: StudyDocCreate | GuideTarget, snapshot: list[dict], model: str | None
) -> int:
    """Caller holds the write transaction, including the last check for concurrent clicks."""
    assignment_id = body.assignment_id if isinstance(body, GuideTarget) else None
    if conn.execute(
        """SELECT 1 FROM study_docs WHERE course_id=? AND week IS ? AND kind=? AND assignment_id IS ?
           AND status IN ('queued','running') LIMIT 1""",
        (body.course_id, body.week, body.kind, assignment_id),
    ).fetchone():
        raise ApiError(409, "already_generating", "该文档正在生成或已排队。")
    return conn.execute(
        """INSERT INTO study_docs(course_id,week,assignment_id,kind,mode,status,sources,prompt_version,model,created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (
            body.course_id,
            body.week,
            assignment_id,
            body.kind,
            body.mode,
            "awaiting_paste" if body.mode == "web" else "queued",
            json.dumps(snapshot, ensure_ascii=False),
            PROMPT_VERSION if body.kind in ("guide", "review") else "3",
            model,
            _now(),
        ),
    ).lastrowid


@dataclass(frozen=True)
class LocalQuiz:
    doc_id: int


def _create(
    body: StudyDocCreate | GuideTarget,
) -> tuple[StudyDocAwaitingPaste | LocalQuiz | int, int]:
    with closing(db.connect()) as conn, conn:
        if isinstance(body, GuideTarget):
            conn.execute("BEGIN IMMEDIATE")
            assignment = conn.execute(
                "SELECT * FROM assignments WHERE id=? AND course_id=? AND missing=0",
                (body.assignment_id, body.course_id),
            ).fetchone()
            if not assignment:
                raise ApiError(404, "assignment_not_found", "作业不存在")
            snapshot, estimated_chars = _guide_snapshot(conn, assignment), 0
            facts = GuideFacts.model_validate(snapshot[0]["facts"])
            if (
                facts.assessment_kind == "quiz"
                and not facts.has_brief
                and not any(item["cache"] for item in snapshot)
            ):
                # The server publishes immediately, even for web users. No
                # paste bundle, queue slot, credentials or model are involved.
                local = GuideTarget(body.course_id, body.assignment_id, StudyDocMode.API)
                return LocalQuiz(reserve_doc(conn, local, snapshot, None)), 0
        course = conn.execute("SELECT * FROM courses WHERE id=?", (body.course_id,)).fetchone()
        if not course:
            raise ApiError(404, "course_not_found", "课程不存在")
        config = settings.read_settings(conn)
        if isinstance(body, GuideTarget) and body.mode == "api":
            try:
                settings.llm_connection(config)
            except ValueError as exc:
                raise ApiError(422, "llm_not_configured", str(exc)) from None
        if isinstance(body, StudyDocCreate):
            snapshot, estimated_chars = _snapshot(conn, body)
        web = body.mode == "web"
        model = None
        if web:
            sources = _sources(snapshot)
            prompt = build_prompt(
                body.kind, sources, f"{course['code']} · {course['name']}", body.week
            )
        else:
            model = config.llm_model
            if not model:
                raise ApiError(422, "llm_not_configured", "请在设置中填写 AI 模型。")
        # For guides the assignment and links are already locked together.
        # Weekly selection takes the writer lock only at reservation time.
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        doc_id = reserve_doc(conn, body, snapshot, model)
        if web:
            path = _bundle_path(doc_id)
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(prompt.encode())
            except OSError as exc:
                raise ApiError(
                    409, "bundle_write_failed", "材料包保存失败，请检查写入权限。"
                ) from exc
            return StudyDocAwaitingPaste(
                id=doc_id, status="awaiting_paste", bundle=bundle(prompt, sources)
            ), estimated_chars
        return doc_id, estimated_chars


def install_word(config, course, target, previous, data, stop):
    """Publish under the caller's transaction. Never reuse an unrelated basename."""
    try:
        parent = files.contained(course, target.parent)
        if files.within(files.echo_root(config), parent):
            raise ValueError
        target = parent / target.name
    except ValueError as exc:
        raise ApiError(409, "invalid_folder", "课程目录超出输出目录。") from exc
    if previous and (
        not previous["docx_path"]
        or not re.fullmatch(
            rf"{re.escape(target.stem)}(?:_v[0-9]+)?\.docx", Path(previous["docx_path"]).name
        )
    ):
        previous = None
    if stop and stop.is_set():
        raise asyncio.CancelledError
    try:
        return files.atomic_write_bytes(
            target,
            data,
            previous["docx_sha256"] if previous else None,
            previous_path=Path(previous["docx_path"]) if previous else None,
        )
    except OSError as exc:
        raise ApiError(
            409, "docx_write_failed", "无法保存 Word，请检查输出目录和写入权限。"
        ) from exc


async def publish_with_cancellation(publish, *args):
    # Cancellation may abort up to installation. Once it begins, wait for commit
    # even if the user presses cancel again.
    stop = Event()
    publishing = asyncio.create_task(asyncio.to_thread(publish, *args, stop))
    while not publishing.done():
        try:
            await asyncio.shield(publishing)
        except asyncio.CancelledError:
            stop.set()
    return publishing.result()


def _publish(doc_id: int, result: Generated, stop: Event | None = None) -> StudyDocReady:
    with closing(db.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _doc(conn, doc_id)
        allowed = ("running",) if row["mode"] == "api" else ("awaiting_paste", "ready")
        if row["status"] not in allowed:
            raise ApiError(409, "not_publishable", "文档已取消或当前状态不允许发布。")
        config = settings.read_settings(conn)
        title = None
        try:
            course = files.course_dir(config, row["folder"])
            if row["kind"] == "guide":
                title = json.loads(row["sources"])[0]["facts"]["title"]
                target = paths.guide_path(course, files.safe_name(title))
            else:
                target = paths.study_doc_path(
                    course, row["week"], row["kind"], files.safe_name(row["code"])
                )
        except ValueError as exc:
            raise ApiError(409, "invalid_folder", "课程目录超出输出目录。") from exc
        previous = conn.execute(
            """SELECT docx_path, docx_sha256 FROM study_docs
            WHERE course_id=? AND week IS ? AND kind=? AND assignment_id IS ?
              AND status='ready' AND docx_path IS NOT NULL
              AND (assignment_id IS NULL OR json_extract(sources,'$[0].facts.title')=?)
            ORDER BY finished_at DESC,id DESC LIMIT 1""",
            (row["course_id"], row["week"], row["kind"], row["assignment_id"], title),
        ).fetchone()
        path = install_word(config, course, target, previous, result.docx, stop)
        updated = conn.execute(
            """UPDATE study_docs SET status='ready',raw_markdown=?,audited_markdown=?,warnings=?,docx_path=?,
               docx_sha256=?,finished_at=?,error_code=NULL WHERE id=? AND status=?""",
            (
                result.markdown,
                result.preview,
                json.dumps([w.model_dump() for w in result.warnings], ensure_ascii=False),
                str(path),
                hashlib.sha256(result.docx).hexdigest(),
                _now(),
                doc_id,
                row["status"],
            ),
        )
        if updated.rowcount != 1:
            raise ApiError(409, "not_publishable", "文档状态已改变，请刷新。")
        return StudyDocReady(
            id=doc_id, status="ready", docx_path=str(path), warnings=result.warnings
        )


def _inputs(doc_id: int, web: bool):
    with closing(db.connect()) as conn:
        row = _doc(conn, doc_id)
        snapshot = json.loads(row["sources"])
        if not web:
            # The user may have deselected an item while this job waited in the queue.
            if conn.execute(
                """SELECT 1 FROM json_each(?) snap JOIN sources s
                   ON s.id=json_extract(snap.value,'$.id') WHERE s.excluded=1 OR s.missing=1 LIMIT 1""",
                (row["sources"],),
            ).fetchone():
                raise ApiError(409, "materials_changed", "已排除部分材料，请重新生成。")
            if row["kind"] == "guide":
                assignment = conn.execute(
                    "SELECT * FROM assignments WHERE id=? AND missing=0", (row["assignment_id"],)
                ).fetchone()
                facts = facts_for(conn, assignment) if assignment else None
                if not assignment or materials_changed(
                    snapshot, facts, guide_materials(conn, assignment, facts)
                ):
                    raise ApiError(409, "materials_changed", "作业或关联材料已变化，请重新生成。")
                if facts.scope_guide:
                    # Navigation and short recording excerpts may have changed
                    # while queued. Re-read only current evidence before sending.
                    facts.reminders = scope.reminders(conn, row["course_id"], facts)
                    snapshot[0]["facts"] = facts.model_dump(mode="json")
    if web and row["mode"] != "web":
        raise ApiError(409, "not_web_doc", "仅网页模式支持回填。")
    return row, _sources(snapshot), f"{row['code']} · {row['name']}"


async def paste(doc_id: int, markdown: str, events: EventBus) -> StudyDocReady:
    row, sources, course = await asyncio.to_thread(_inputs, doc_id, True)
    try:
        result = await finish(markdown, row["kind"], sources, course, row["week"])
    except NotAStudyDocError as e:
        raise ApiError(422, "not_a_study_doc", str(e)) from e
    ready = await asyncio.to_thread(_publish, doc_id, result)
    await events.changed("study_docs", row["course_id"])
    return ready


def _failure(exc: Exception) -> ApiError:
    # Providers can echo both credentials and course content. Persist only safe messages.
    if isinstance(exc, ApiError):
        return exc
    if isinstance(exc, TruncatedMapError):
        return ApiError(422, "truncated_map", "分段笔记被截断，请重试或更换模型。")
    if isinstance(exc, NotAStudyDocError):
        return ApiError(422, "not_a_study_doc", "AI 返回的内容缺少学习文档章节，请重试。")
    if isinstance(exc, AuthenticationError):
        return ApiError(401, "llm_unauthorized", "AI 密钥无效，请更新。")
    if isinstance(exc, RateLimitError):
        return ApiError(429, "llm_rate_limit", "AI 服务繁忙或额度不足，请稍后重试。")
    if isinstance(exc, APIConnectionError):
        return ApiError(503, "llm_unavailable", "无法连接 AI 服务，请检查网络和地址。")
    return ApiError(502, "generation_failed", "生成失败，请检查模型、上下文长度和材料后重试。")


def _failed(doc_id: int, code: str):
    with closing(db.connect()) as conn, conn:
        conn.execute(
            """UPDATE study_docs SET status='failed',error_code=?,finished_at=?
                        WHERE id=? AND status IN ('queued','running')""",
            (code, _now(), doc_id),
        )


@asynccontextmanager
async def api_engine(config, model, progress=None, cancel=None):
    if not model:
        raise ApiError(422, "llm_not_configured", "请在设置中填写 AI 模型。")
    try:
        endpoint, key = settings.llm_connection(config)
    except ValueError as exc:
        raise ApiError(422, "llm_not_configured", str(exc)) from None
    async with AsyncOpenAI(
        api_key=key or "local",
        base_url=str(endpoint),
        http_client=DefaultAsyncHttpxClient(follow_redirects=False),
    ) as client:
        yield ApiEngine(client, model, config.context_length or 64000, progress, cancel)


async def run_generation(
    doc_id: int, progress: Progress | None = None, cancel: asyncio.Event | None = None
) -> dict:
    """External queue owns jobs and SSE. This callback owns the study_docs lifecycle."""
    try:
        with closing(db.connect()) as conn, conn:
            config = settings.read_settings(conn)
            if not conn.execute(
                """UPDATE study_docs SET status='running'
                                   WHERE id=? AND mode='api' AND status='queued'""",
                (doc_id,),
            ).rowcount:
                raise ApiError(409, "not_queued", "文档不在生成队列中。")
        row, sources, course = await asyncio.to_thread(_inputs, doc_id, False)
        if (
            row["kind"] == "guide"
            and not row["model"]
            and sources[0].facts.assessment_kind == "quiz"
        ):
            generated = await finish("## 基本信息\n【全文完】", "guide", sources, course, None)
        else:
            async with api_engine(config, row["model"], progress, cancel) as engine:
                generated = await engine.generate(row["kind"], sources, course, row["week"])
        if cancel and cancel.is_set():
            raise asyncio.CancelledError
        ready = await publish_with_cancellation(_publish, doc_id, generated)
        return ready.model_dump(mode="json")
    except asyncio.CancelledError:
        await asyncio.to_thread(_failed, doc_id, "cancelled")
        raise
    except Exception as e:  # noqa: BLE001 - translate provider errors without leaking their text
        error = _failure(e)
        await asyncio.to_thread(_failed, doc_id, error.code)
        raise error from None


async def _submit(
    body: StudyDocCreate | GuideTarget, state
) -> tuple[StudyDocAwaitingPaste | StudyDocQueued | StudyDocReady, int]:
    created, chars = await asyncio.to_thread(_create, body)
    if isinstance(created, LocalQuiz):
        return StudyDocReady.model_validate(await run_generation(created.doc_id)), 0
    if isinstance(created, StudyDocAwaitingPaste):
        return created, chars

    return await enqueue_reserved(created, state), chars


async def enqueue_reserved(created: int, state, *, automatic=False) -> StudyDocQueued:
    async def runner(context: JobContext):
        try:
            if automatic:
                with closing(db.connect()) as conn:
                    if not settings.auto_enabled(settings.read_settings(conn)):
                        raise ApiError(409, "auto_disabled", "自动生成已关闭或模型不可用。")
            return await run_generation(created, context.progress)
        except ApiError as exc:
            raise JobError(exc.code, exc.message) from None

    try:
        job_id = await state.jobs.enqueue_generate(created, runner)
    except (sqlite3.Error, RuntimeError, OSError):
        _failed(created, "enqueue_failed")
        raise ApiError(503, "enqueue_failed", "无法加入生成队列，请重试。") from None
    return StudyDocQueued(id=created, status="queued", job_id=job_id)


async def create(
    body: StudyDocCreate | GuideTarget, state
) -> StudyDocAwaitingPaste | StudyDocQueued | StudyDocReady:
    created, _ = await _submit(body, state)
    await state.events.changed("study_docs", body.course_id)
    return created


async def create_guide(assignment_id: int, mode: StudyDocMode, state):
    with closing(db.connect()) as conn:
        row = conn.execute(
            "SELECT course_id FROM assignments WHERE id=? AND missing=0", (assignment_id,)
        ).fetchone()
    if not row:
        raise ApiError(404, "assignment_not_found", "作业不存在")
    return await create(GuideTarget(row["course_id"], assignment_id, mode), state)


async def create_batch(course_id: int, body: BatchStudyDocCreate, state) -> BatchStudyDocResponse:
    created, skipped = [], []
    seen = set()
    for item in sorted(body.items, key=lambda item: item.week):
        key = (item.week, item.kind)
        if key in seen:
            skipped.append(
                BatchStudyDocSkipped(
                    **item.model_dump(), code="duplicate", message="本批次已包含该项。"
                )
            )
            continue
        seen.add(key)
        request = StudyDocCreate(course_id=course_id, mode=body.mode, **item.model_dump())
        try:
            doc, chars = await _submit(request, state)
        except ApiError as exc:
            if exc.code == "course_not_found":
                raise
            skipped.append(
                BatchStudyDocSkipped(**item.model_dump(), code=exc.code, message=exc.message)
            )
            continue
        created.append(
            BatchStudyDocCreated(
                **item.model_dump(),
                doc_id=doc.id,
                status=doc.status,
                estimated_chars=chars,
                job_id=doc.job_id if isinstance(doc, StudyDocQueued) else None,
                bundle=doc.bundle if isinstance(doc, StudyDocAwaitingPaste) else None,
            )
        )
    if created:
        await state.events.changed("study_docs", course_id)
    return BatchStudyDocResponse(
        created=created,
        skipped=skipped,
        total_estimated_chars=sum(d.estimated_chars for d in created),
    )
