"""One place for filesystem boundaries, collision handling and opening local items."""

import errno
import hashlib
import os
import re
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from datetime import date
from itertools import count
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import paths
from .schemas import Settings
from .settings import internal, read_settings

_RESERVED = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]) *(?:\.|$)", re.IGNORECASE)
_OPENABLE = {".pdf", ".pptx", ".docx", ".html", ".htm", ".txt", ".vtt", ".srt"}


def safe_name(name: str, *, extension: bool = False) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(name)).strip(" .")
    suffix = Path(name).suffix[:32] if extension else ""
    stem = name.removesuffix(suffix)[:120].rstrip(" .") or "untitled"
    if _RESERVED.match(stem):
        stem = "_" + stem
    # Keep room for version/date suffixes even on byte-limited filesystems.
    stem = stem.encode()[: 210 - len(suffix.encode())].decode(errors="ignore").rstrip(" .")
    return stem + suffix


def contained(root: Path, path: Path) -> Path:
    root = root.resolve()
    candidate = (root / path).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError("路径超出允许目录")
    return candidate


def echo_root(settings: Settings) -> Path:
    return Path(settings.echo_dir or paths.echo_dir()).expanduser().resolve()


def output_root(settings: Settings) -> Path:
    return Path(settings.output_dir or paths.output_dir()).expanduser().resolve()


def within(root: Path, path: Path) -> bool:
    """Compare resolved paths, including case aliases on insensitive volumes."""
    if path.is_relative_to(root):
        return True
    if root.exists():
        for parent in (path, *path.parents):
            if parent.exists() and os.path.samefile(root, parent):
                return True
    return False


def course_dir(settings: Settings, folder: str) -> Path:
    path = contained(output_root(settings), Path(folder))
    if within(echo_root(settings), path):
        raise ValueError("不能在字幕目录写入文件")
    return path


def material_dir(settings: Settings, folder: str, week: int | None, kind: str) -> Path:
    base = course_dir(settings, folder)
    directory = {"slide": paths.slides_dir, "task": paths.attachments_dir}[kind]
    target = contained(base, directory(base, week))
    if within(echo_root(settings), target):
        raise ValueError("不能在字幕目录写入文件")
    return target


def new_folder(db: sqlite3.Connection, code: str) -> str:
    """Reserve a name in the course transaction. Writers create the directory on demand."""
    used = {r[0].casefold() for r in db.execute("SELECT folder FROM courses")}
    settings = read_settings(db)
    for n in count(1):
        name = safe_name(code) + (f"_{n}" if n > 1 else "")
        if name.casefold() not in used and not os.path.lexists(output_root(settings) / name):
            course_dir(settings, name)
            return name


def sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _replaceable(path: Path, previous: str | None) -> bool:
    try:
        return bool(
            previous
            and not path.is_symlink()
            and path.is_file()
            and path.stat().st_mode & 0o222
            and os.access(path, os.W_OK)
            and sha256_file(path) == previous
        )
    except OSError:
        return False


def install_file(
    temp: Path,
    path: Path,
    previous_sha256: str | None = None,
    *,
    previous_path: Path | None = None,
    updated_on: date | None = None,
) -> Path:
    """Publish a completed temporary file in the same directory, preserving edits."""
    previous = previous_path or path
    if updated_on:
        path = path.with_stem(f"{path.stem}_更新{updated_on.isoformat()}")
    elif previous.parent == path.parent and _replaceable(previous, previous_sha256):
        try:
            return temp.replace(previous)
        except PermissionError:  # e.g. open in Word
            pass
    for n in count(1):
        candidate = path if n == 1 else path.with_stem(f"{path.stem}_v{n}")
        if os.path.lexists(candidate):
            continue
        try:
            if os.name == "nt":
                # Windows rename fails when the destination exists.
                return temp.rename(candidate)
            os.link(temp, candidate)
        except FileExistsError:
            continue
        except OSError as exc:
            # Some removable volumes do not support hard links.
            if exc.errno not in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP):
                raise
            try:
                candidate.touch(exist_ok=False)
            except FileExistsError:
                continue
            try:
                return temp.replace(candidate)
            except OSError:
                candidate.unlink(missing_ok=True)
                raise
        else:
            try:
                temp.unlink()
            except OSError:
                candidate.unlink(missing_ok=True)
                raise
            return candidate


def atomic_write_bytes(
    path: Path,
    data: bytes,
    previous_sha256: str | None = None,
    *,
    previous_path: Path | None = None,
    updated_on: date | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
            handle.close()
            return install_file(
                temp, path, previous_sha256, previous_path=previous_path, updated_on=updated_on
            )
        finally:
            handle.close()
            temp.unlink(missing_ok=True)


def move_material(
    settings: Settings, source: Path, folder: str, week: int | None, kind: str
) -> Path:
    """Best effort, same filesystem only. A failed move must not undo classification."""
    try:
        if source.is_symlink() or not source.is_file():
            return source
        contained(output_root(settings), source)
        if within(echo_root(settings), source.resolve()):
            return source
        target = material_dir(settings, folder, week, kind)
        if source.parent != target:
            target.mkdir(parents=True, exist_ok=True)
            return install_file(source, target / source.name)
    except (ValueError, OSError):
        pass
    return source


def system_open(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


def open_item(
    db: sqlite3.Connection, type: str, id: int, opener: Callable[[Path], None] | None = None
) -> None:
    settings = read_settings(db)
    roots = [output_root(settings)]
    for entry in internal(db, "output_dir_history", []):
        previous = Path(entry)
        if previous.is_absolute() and previous.resolve() == previous:
            roots.append(previous)
    if type == "source":
        row = db.execute(
            "SELECT path,origin,kind,missing FROM sources WHERE id=?", (id,)
        ).fetchone()
        if not row or row["missing"]:
            raise FileNotFoundError
        if row["origin"] == "echo":
            roots = [echo_root(settings)]
        elif row["kind"] == "transcript":
            roots = [paths.uploads_dir()]
    elif type == "study_doc":
        row = db.execute(
            "SELECT docx_path FROM study_docs WHERE id=? AND status='ready'", (id,)
        ).fetchone()
    elif type == "recording_rollup":
        row = db.execute("SELECT docx_path FROM course_rollups WHERE course_id=?", (id,)).fetchone()
    elif type == "course_folder":
        row = db.execute("SELECT folder FROM courses WHERE id=?", (id,)).fetchone()
    else:
        raise ValueError("无效类型")
    if not row or not row[0]:
        raise FileNotFoundError
    for root in roots:
        if type != "course_folder" and not Path(row[0]).is_relative_to(root):
            continue
        path = contained(root, Path(row[0]))
        if type == "course_folder":
            if path.is_dir() and path != root.resolve():
                break
        elif path.is_file():
            break
        else:
            raise FileNotFoundError
    else:
        if type == "course_folder":
            raise FileNotFoundError
        raise ValueError("路径超出允许目录")
    if type == "course_folder":
        (opener or system_open)(path)
        return
    if path.suffix.lower() not in _OPENABLE or (
        type in ("study_doc", "recording_rollup") and path.suffix.lower() != ".docx"
    ):
        raise ValueError("此文件类型请从课程文件夹手动打开")
    (opener or system_open)(path)
