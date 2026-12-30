"""Resolve paths on demand so a test or launcher can isolate all local state."""

import os
from pathlib import Path

import platformdirs

APP_NAME = "canvas-kb"
STUDY_TITLES = {"preview": "课前预习", "review": "课后复习", "lecture": "老师上课讲什么"}
_STUDY_FOLDERS = {"preview": "02", "review": "03", "lecture": "04"}


def data_dir() -> Path:
    return Path(
        os.getenv("CANVAS_KB_DATA_DIR") or platformdirs.user_data_dir(APP_NAME)
    ).expanduser()


def config_dir() -> Path:
    return Path(
        os.getenv("CANVAS_KB_CONFIG_DIR") or platformdirs.user_config_dir(APP_NAME)
    ).expanduser()


def output_dir() -> Path:
    return Path(os.getenv("CANVAS_KB_OUTPUT_DIR") or "~/Canvas-KB").expanduser()


def echo_dir() -> Path:
    return Path(platformdirs.user_downloads_dir()) / "EchoTranscripts"


def db_path() -> Path:
    return data_dir() / "canvas-kb.sqlite3"


def secrets_path() -> Path:
    return config_dir() / "secrets.json"


def text_cache_dir() -> Path:
    return data_dir() / "cache" / "text"


def uploads_dir() -> Path:
    return data_dir() / "uploads"


def logs_dir() -> Path:
    return data_dir() / "logs"


def ensure_data_dirs() -> None:
    for directory in (text_cache_dir(), uploads_dir(), logs_dir()):
        directory.mkdir(parents=True, exist_ok=True)


def slides_dir(course_folder: Path, week: int | None) -> Path:
    return course_folder / "01_原始课件" / ("未归类" if week is None else f"W{week:02d}")


def study_doc_path(course_folder: Path, week: int, kind: str, safe_code: str) -> Path:
    title = STUDY_TITLES[kind]
    number = _STUDY_FOLDERS[kind]
    return course_folder / f"{number}_{title}" / f"W{week:02d}_{safe_code}_{title}.docx"


def attachments_dir(course_folder: Path, week: int | None = None) -> Path:
    return course_folder / "05_作业解析" / "附件"


def recording_rollup_path(course: Path, safe_code: str | None = None) -> Path:
    folder = course / f"04_{STUDY_TITLES['lecture']}"
    return folder / f"00_{safe_code or course.name}_Recording重点提炼汇总.docx"


def guide_path(course_folder: Path, safe_title: str) -> Path:
    return attachments_dir(course_folder).parent / f"{safe_title}_作业解析.docx"
