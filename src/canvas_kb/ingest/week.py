"""Keep the extension's relative Wxx hint separate from academic weeks."""

import re
from datetime import date, timedelta

from ..schemas import AcademicCalendar

FULL_WEEK = (
    r"(?<![A-Za-z])Week[\s_-]*([0-9]{1,2})(?![A-Za-z0-9])",
    r"第\s*([0-9]{1,2})\s*[週周]",
)
SHORT_WEEK = (
    r"(?<![A-Za-z0-9])W([0-9]{1,2})(?:S[0-9]+)?(?![A-Za-z0-9])",
    r"(?<![A-Za-z])Wk([0-9]{1,2})(?![A-Za-z0-9])",
)
LECTURE = r"(?<![A-Za-z])(?:Lecture|Lec|L)[\s_-]*([0-9]{1,2})(?![A-Za-z0-9])"
TOPIC = (
    r"(?<![^\W_])Topic[\s_-]*([0-9]{1,2})(?:Lesson[0-9]{1,2})?(?-i:(?![0-9a-z]))",
    r"(?<![^\W_])T([0-9]{2})(?![^\W_])",
)
RANGE = re.compile(
    r"(?<![A-Za-z])(?:Week|Wk)[\s_-]*(\d{1,2})\s*[-–—~～]\s*(\d{1,2})(?![A-Za-z0-9])", re.IGNORECASE
)


def extract_week(text: str, *, allow_lecture: bool = True) -> int | None:
    if any(int(m[1]) != int(m[2]) for m in RANGE.finditer(text)):
        return None
    priorities = (
        (FULL_WEEK, SHORT_WEEK, (LECTURE,), TOPIC) if allow_lecture else (FULL_WEEK, SHORT_WEEK)
    )
    for patterns in priorities:
        numbers = {int(n) for p in patterns for n in re.findall(p, text, re.IGNORECASE)}
        if numbers:
            if len(numbers) != 1:
                return None
            number = numbers.pop()
            return number if 1 <= number <= 52 else None
    return None


def module_week(name: str) -> int | None:
    if re.search(r"non[\s‐‑–—_-]*teaching|非教学", name, re.IGNORECASE):
        return None
    return extract_week(name)


def slide_week(
    filename: str,
    module: str = "",
    manual: int | None = None,
    *,
    folder: str = "",
    row_week: int | None = None,
) -> int | None:
    return (
        manual or module_week(module) or extract_week(filename) or extract_week(folder) or row_week
    )


def in_semester(day: date | None, calendar: AcademicCalendar | None) -> bool:
    return not day or not calendar or -7 <= (day - calendar.week_one_monday).days <= 26 * 7


def monday(day: date, *, recording: bool = True) -> date:
    offset = -1 if recording and day.weekday() == 6 else day.weekday()
    return day - timedelta(days=offset)


def teaching_week(
    day: date | None, calendar: AcademicCalendar | None, *, recording: bool = True
) -> int | None:
    if day is None or calendar is None or not in_semester(day, calendar):
        return None
    first = calendar.week_one_monday
    current = monday(day, recording=recording)
    if current < first:
        return None

    n = (current - first).days // 7
    skipped = holiday_weeks(calendar)
    return None if n + 1 in skipped else 1 + n - sum(i <= n for i in skipped)


def holiday_weeks(calendar: AcademicCalendar | None) -> list[int]:
    """One-based calendar weeks, including overlapping and partial holidays once."""
    if not calendar or not calendar.holidays:
        return []
    first = calendar.week_one_monday.toordinal()
    ranges = [(h.start.toordinal(), h.end.toordinal()) for h in calendar.holidays]
    result = []
    for i in range(27):
        start = first + i * 7
        if sum(any(a <= day <= b for a, b in ranges) for day in range(start, start + 5)) >= 3:
            result.append(i + 1)
    return result
