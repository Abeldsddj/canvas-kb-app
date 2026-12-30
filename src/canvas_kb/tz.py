"""Resolve named school zones for deadlines, including daylight saving time."""

import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def zone(name: str | None) -> ZoneInfo | None:
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            pass
    return None


def local_zone() -> ZoneInfo:
    if tz := zone(os.getenv("TZ")):
        return tz
    try:
        name = str(Path("/etc/localtime").resolve()).partition("/zoneinfo/")[2]
        if tz := zone(name) or zone(Path("/etc/timezone").read_text().strip()):
            return tz
    except OSError:
        pass
    return ZoneInfo("UTC")


def school_time(value: datetime, time_zone: str | None) -> str:
    tz = zone(time_zone) or local_zone()
    label = "堪培拉时间 " if tz.key == "Australia/Canberra" else ""
    return f"{value.astimezone(tz):%Y-%m-%d %H:%M}（{label}{tz.key}）"
