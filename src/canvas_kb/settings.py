"""The SQLite allowlist and the separate, write-only credential store."""

import json
import logging
import os
import sqlite3
from pathlib import Path
from tempfile import mkstemp

import httpx
from pydantic import ValidationError

from . import paths
from .schemas import (
    CanvasTokenStatus,
    SecretsPatch,
    SecretStatus,
    SecretStatuses,
    Settings,
    SettingsPatch,
)
from .urls import LOOPBACK, origin, validate_canvas_url, validate_llm_base_url

logger = logging.getLogger(__name__)


class StoredSecrets(SecretsPatch):
    canvas_token_origin: str | None = None
    llm_api_key_origin: str | None = None


def internal(db, key, default=None):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def remember(db, key, value):
    db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)", (key, json.dumps(value)))


def read_settings(db: sqlite3.Connection) -> Settings:
    values = {
        key: json.loads(value)
        for key, value in db.execute("SELECT key, value FROM settings")
        if key in Settings.model_fields
    }
    return Settings.model_validate(values)


def canvas_base_url(db: sqlite3.Connection) -> str | None:
    return effective_canvas(read_settings(db))


def effective_canvas(conf: Settings) -> str | None:
    return validate_canvas_url(conf.canvas_base_url or os.getenv("CANVAS_KB_CANVAS_BASE_URL"))


def llm_connection(conf: Settings) -> tuple[httpx.URL, str | None]:
    url = validate_llm_base_url(conf.llm_base_url)
    secrets = _load_secrets()
    if secrets.llm_api_key:
        if secrets.llm_api_key_origin != origin(url):
            raise ValueError("AI 服务地址已变更，请为当前服务重新填写 API Key")
        return url, secrets.llm_api_key.get_secret_value()
    if url.host not in LOOPBACK:
        raise ValueError("请为当前 AI 服务填写 API Key")
    return url, None


def auto_enabled(conf: Settings) -> bool:
    if not conf.auto_generate or conf.llm_mode != "api" or not (conf.llm_model or "").strip():
        return False
    try:
        endpoint, key = llm_connection(conf)
    except ValueError:
        return False
    # Only loopback models (e.g. Ollama) may run without credentials.
    return bool(key.strip()) if key else endpoint.host in LOOPBACK


SCHOOL_HINT = "本地已有其他学校的 Canvas 数据，请使用原学校网址或为新学校设置独立数据目录"


def check_school(db, target):
    has_courses = db.execute("SELECT 1 FROM courses WHERE canvas_id IS NOT NULL LIMIT 1").fetchone()
    if has_courses and (not target or internal(db, "canvas_origin") != target):
        raise ValueError(SCHOOL_HINT)


def write_settings(db: sqlite3.Connection, values: dict[str, object]) -> None:
    """Validate the entire patch before writing. Caller owns the transaction."""
    patch = Settings(**values)
    db.executemany(
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        [
            (key, json.dumps(value, ensure_ascii=False))
            for key, value in patch.model_dump(mode="json", exclude_unset=True).items()
        ],
    )


def _load_secrets() -> StoredSecrets:
    try:
        return StoredSecrets.model_validate_json(paths.secrets_path().read_bytes())
    except FileNotFoundError:
        return StoredSecrets()
    except ValidationError:
        logger.warning("secrets.json 格式损坏，请重新填写凭据")
        return StoredSecrets()


def secret_status() -> SecretStatuses:
    secrets = _load_secrets()
    return SecretStatuses(
        canvas_token=CanvasTokenStatus(
            configured=bool(secrets.canvas_token),
            expires_on=secrets.canvas_token_expires_on if secrets.canvas_token else None,
        ),
        llm_api_key=SecretStatus(configured=bool(secrets.llm_api_key)),
    )


def write_secrets(patch: SecretsPatch, conf: Settings) -> None:
    """Atomically replace a private plaintext file. Never return credential values."""
    path = paths.secrets_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    updates = patch.model_dump(exclude_unset=True, include=set(SecretsPatch.model_fields))
    secrets = _load_secrets().model_copy(update=updates)
    if (
        "canvas_token" in patch.model_fields_set
        and "canvas_token_expires_on" not in patch.model_fields_set
    ):
        secrets.canvas_token_expires_on = None
    if "canvas_token" in updates:
        secrets.canvas_token_origin = effective_canvas(conf) if secrets.canvas_token else None
        if secrets.canvas_token and not secrets.canvas_token_origin:
            raise ValueError("请先填写学校 Canvas 的 HTTPS 根地址")
        if not secrets.canvas_token:
            secrets.canvas_token_expires_on = None
    if "llm_api_key" in updates:
        secrets.llm_api_key_origin = (
            origin(validate_llm_base_url(conf.llm_base_url)) if secrets.llm_api_key else None
        )
    payload = secrets.model_dump(mode="json", exclude_none=True)
    for field in ("canvas_token", "llm_api_key"):
        value = getattr(secrets, field)
        if value is not None:
            payload[field] = value.get_secret_value()

    fd, filename = mkstemp(dir=path.parent)
    temp = Path(filename)
    try:
        with os.fdopen(fd, "wb") as handle:
            if os.name == "posix":
                os.fchmod(fd, 0o600)
            handle.write(json.dumps(payload).encode())
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def credentials_patch(db: sqlite3.Connection, patch: SettingsPatch, conf: Settings) -> SecretsPatch:
    """Compute credential changes while the caller holds the settings write lock."""
    values = patch.model_dump(include=set(SecretsPatch.model_fields), exclude_unset=True)
    stored = _load_secrets()
    if "canvas_base_url" in patch.model_fields_set or values.get("canvas_token"):
        target = effective_canvas(conf)
        check_school(db, target)
        if values.get("canvas_token") and not target:
            raise ValueError("请先填写学校 Canvas 的 HTTPS 根地址")
        if (
            (stored.canvas_token or stored.canvas_token_expires_on)
            and stored.canvas_token_origin != target
            and "canvas_token" not in values
        ):
            values["canvas_token"] = None
            values["canvas_token_expires_on"] = None
    if "llm_base_url" in patch.model_fields_set or values.get("llm_api_key"):
        target = origin(validate_llm_base_url(conf.llm_base_url))
        if stored.llm_api_key and stored.llm_api_key_origin != target:
            values.setdefault("llm_api_key", None)
    return SecretsPatch(**values)


def upgrade_origins(db):
    """Bind legacy credentials once, before any URL patches or automatic sync."""
    conf = read_settings(db)
    stored = _load_secrets()
    updates = {}
    try:
        canvas = effective_canvas(conf)
    except ValueError:
        canvas = None
    if (
        canvas
        and internal(db, "canvas_origin") is None
        and db.execute("SELECT 1 FROM courses WHERE canvas_id IS NOT NULL LIMIT 1").fetchone()
    ):
        with db:
            remember(db, "canvas_origin", canvas)
    if stored.canvas_token and not stored.canvas_token_origin:
        # A mutable environment fallback cannot prove where an old token belongs.
        updates["canvas_token"] = stored.canvas_token if canvas and conf.canvas_base_url else None
        updates["canvas_token_expires_on"] = stored.canvas_token_expires_on
    if stored.llm_api_key and not stored.llm_api_key_origin:
        try:
            validate_llm_base_url(conf.llm_base_url)
            updates["llm_api_key"] = stored.llm_api_key
        except ValueError:
            updates["llm_api_key"] = None
    if updates:
        write_secrets(SecretsPatch(**updates), conf)
