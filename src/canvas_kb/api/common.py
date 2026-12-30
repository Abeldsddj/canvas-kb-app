"""Shared row projections and course checks for API handlers."""

import json
from contextlib import closing

from .. import db, files
from ..schemas import OkResponse, Source
from .errors import ApiError


def _model(model, row):
    return model(**{key: row[key] for key in model.model_fields})


def _course(conn, course_id):
    row = conn.execute("SELECT * FROM courses WHERE id=?", (course_id,)).fetchone()
    if not row:
        raise ApiError(404, "course_not_found", "课程不存在")
    return row


def _source(row):
    item = dict(row)
    item["empty_pages"] = json.loads(item["empty_pages"])
    return _model(Source, item)


def open_local_item(kind, item_id):
    try:
        with closing(db.connect()) as conn:
            files.open_item(conn, kind, item_id)
    except FileNotFoundError:
        raise ApiError(404, "file_not_found", "文件或目录不存在") from None
    except (ValueError, OSError):
        raise ApiError(403, "open_denied", "无法安全打开该项目，请检查文件类型和目录权限") from None
    return OkResponse(ok=True)
