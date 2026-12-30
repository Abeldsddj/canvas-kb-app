"""Course identifiers shared by Canvas courses and Echo transcript directories."""

import re
import unicodedata

_CODE = re.compile(r"(?<![A-Z0-9])([A-Z]{2,8})[ _-]*([0-9]{3,5})(?![A-Z0-9])")
_CALENDAR = {
    "SEMESTER",
    "SEM",
    "TERM",
    "YEAR",
    "WEEK",
    "WK",
    "SESSION",
    "QUARTER",
    "TRIMESTER",
    "TRIM",
    "SPRING",
    "SUMMER",
    "AUTUMN",
    "FALL",
    "WINTER",
    "JANUARY",
    "FEBRUARY",
    "MARCH",
    "APRIL",
    "MAY",
    "JUNE",
    "JULY",
    "AUGUST",
    "SEPTEMBER",
    "OCTOBER",
    "NOVEMBER",
    "DECEMBER",
    "JAN",
    "FEB",
    "MAR",
    "APR",
    "JUN",
    "JUL",
    "AUG",
    "SEP",
    "SEPT",
    "OCT",
    "NOV",
    "DEC",
    "MONDAY",
    "TUESDAY",
    "WEDNESDAY",
    "THURSDAY",
    "FRIDAY",
    "SATURDAY",
    "SUNDAY",
    "MON",
    "TUE",
    "WED",
    "THU",
    "FRI",
    "SAT",
    "SUN",
}


def normalize_code(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())


def course_keys(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKC", text).upper()
    return {a + b for a, b in _CODE.findall(normalized) if a not in _CALENDAR}
