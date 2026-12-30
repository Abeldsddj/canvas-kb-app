"""Mechanical cleanup only. No speaker annotations survive in the text cache."""

import html
import math
import re
from typing import NamedTuple

_TIME = r"(?:\d{2,}:)?\d{2}:\d{2}[.,]\d{3}"
_TIMING = re.compile(rf"^({_TIME})\s+-->\s+({_TIME})(?:\s.*)?$")
_TAG = re.compile(r"</?(?:[a-zA-Z][^<>]*|\d{2}:[^<>]*)>")


class Transcript(NamedTuple):
    text: str
    duration_s: int | None


def _seconds(value: str) -> float:
    *hours, minutes, seconds = value.replace(",", ".").split(":")
    if (hours and len(hours[0]) > 6) or int(minutes) >= 60 or float(seconds) >= 60:
        raise ValueError("字幕时间无效")
    return int(hours[0] if hours else 0) * 3600 + int(minutes) * 60 + float(seconds)


def _clean(text: str) -> str:
    plain = html.unescape(_TAG.sub("", text))
    # Some exports encode speaker annotations as literal entities, too.
    return " ".join(re.sub(r"</?v(?:[.\s][^<>]*)?>", "", plain, flags=re.IGNORECASE).split())


def _new_text(previous: str, current: str) -> str:
    if previous and (current == previous or current.startswith(previous + " ")):
        return current[len(previous) :].strip()
    # A rolling two-line caption may drop its first line as it gains a new one.
    a, b = previous.split(), current.split()
    for overlap in range(min(len(a), len(b), 100), 0, -1):
        if a[-overlap:] == b[:overlap]:
            return " ".join(b[overlap:])
    return current


def parse(data: bytes, extension: str) -> Transcript:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252")
    extension = extension.lower()
    if "\0" in text or extension not in (".txt", ".vtt", ".srt"):
        raise ValueError("请上传 VTT、SRT 或 TXT 字幕")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n", text.strip())
    segments = []
    duration = None
    previous_start, previous_end, previous_full = -1, -1, ""
    para_start = None
    paragraph = ""
    for block in blocks:
        if extension == ".txt":
            segments.append((None, _clean(block)))
            continue
        lines = block.splitlines()
        if not lines or lines[0].strip().startswith(("NOTE", "STYLE", "REGION")):
            continue
        i = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if i is None:
            continue
        timing = _TIMING.fullmatch(lines[i].strip())
        if not timing:
            raise ValueError("字幕时间格式无效")
        start, end = map(_seconds, timing.groups())
        if end < start or start < previous_start:
            raise ValueError("字幕时间顺序无效")
        previous_start = start
        full = _clean(" ".join(lines[i + 1 :]))
        if not full:
            continue
        duration = max(duration or 0, math.ceil(end))
        new = _new_text(previous_full, full)
        previous_full = full
        if new:
            if paragraph and (
                start - previous_end > 2 or (len(paragraph) > 400 and paragraph[-1] in ".?!。？！")
            ):
                segments.append((para_start, paragraph))
                paragraph = ""
            if not paragraph:
                para_start = int(start)
            paragraph = (paragraph + " " + new).strip()
        previous_end = end
    if paragraph:
        segments.append((para_start, paragraph))

    output, last = [], None
    for when, paragraph in segments:
        unique = []
        for sentence in re.split(r"(?<=[。！？])|(?<=[.!?])\s+", paragraph):
            sentence = sentence.strip()
            if sentence and sentence != last:
                unique.append(sentence)
                last = sentence
        if unique:
            prefix = (
                "" if when is None else f"[{when // 3600:02}:{when // 60 % 60:02}:{when % 60:02}] "
            )
            output.append(prefix + " ".join(unique))
    if not output:
        if previous_start >= 0:
            # A valid timed export can contain only empty or speaker-only cues.
            return Transcript("", None)
        raise ValueError("没有可用字幕")
    return Transcript("\n".join(output) + "\n", duration)
