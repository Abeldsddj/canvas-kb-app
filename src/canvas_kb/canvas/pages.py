"""Same-course Canvas file links and optional teaching weeks from syllabus tables."""

import re

import httpx
from bs4 import BeautifulSoup


def empty_description(body):
    if not body:
        return True
    soup = BeautifulSoup(body, "html.parser")
    return not soup.get_text(strip=True) and not soup.find(["a", "img", "iframe"])


def _span(cell, attribute):
    try:
        return max(1, min(1000, int(cell.get(attribute, 1))))
    except ValueError:
        return 1


def _row_weeks(table):
    # Carry occupied columns into the next row, including spans before Week.
    spans = {}
    column = None
    for row in table.find_all("tr"):
        if row.find_parent("table") is not table:
            continue
        cells = {n: value for n, (value, _) in spans.items()}
        spans = {n: (value, left - 1) for n, (value, left) in spans.items() if left > 1}
        n = 0
        for cell in row.find_all(["td", "th"], recursive=False):
            value = cell.get_text(" ", strip=True)
            height = _span(cell, "rowspan")
            for _ in range(_span(cell, "colspan")):
                while n in cells:
                    n += 1
                cells[n] = value
                if height > 1:
                    spans[n] = (value, height - 1)
                n += 1
        if column is None:
            column = next((i for i, v in cells.items() if v.casefold() in {"week", "周次"}), None)
        match = re.fullmatch(
            r"(?:Week\s*|第\s*)?([0-9]{1,2})(?:\s*周)?", cells.get(column, ""), re.IGNORECASE
        )
        if match and 1 <= int(match[1]) <= 52:
            yield id(row), int(match[1])


def file_links(client, cid, body, title, skip, *, table_weeks=False):
    soup = BeautifulSoup(body or "", "html.parser")
    weeks = {}
    if table_weeks:
        for table in soup.find_all("table"):
            weeks.update(_row_weeks(table))
    for tag in soup.find_all("a", href=True):
        try:
            url = client.base.join(tag["href"])
        except httpx.InvalidURL:
            skip(title, "无效链接")
            continue
        if not client.same_origin(url) or url.userinfo:
            skip(title, "外部链接")
            continue
        match = re.fullmatch(rf"/(?:api/v1/)?(courses/{cid}/)?files/([0-9]+)(?:/.*)?", url.path)
        if match:
            yield int(match[2]), weeks.get(id(tag.find_parent("tr"))), match[1] is None
