import pytest

from canvas_kb.ingest.subtitle import parse


def test_anonymous_rolling_vtt():
    data = """WEBVTT

NOTE ignored

00:00.000 --> 00:01.000
<v Private Person>One &amp; <b>two</b></v>

00:00.500 --> 00:01.900
One &amp; two three

00:01.900 --> 00:02.000
two three four.

00:05.000 --> 00:06.800 align:left
&lt;v Jane&gt;Five. Five.
"""
    text, duration = parse(data.encode(), ".VTT")
    assert text == "[00:00:00] One & two three four.\n[00:00:05] Five.\n"
    assert duration == 7


def test_srt_and_text():
    assert parse(b"1\r\n00:01:00,500 --> 00:01:03,000\r\nLine", ".srt") == ("[00:01:00] Line\n", 63)
    assert parse("<v 私人>你好。你好。\n\n世界".encode(), ".txt") == ("你好。\n世界\n", None)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"NOTE ignore",
        b"01:00.000 --> 00:01.000\nHi",
        b"00:05.000 --> 00:06.000\nA\n\n00:01.000 --> 00:04.000\nB",
        b"00:61.000 --> 01:02.000\nA",
    ],
)
def test_bad_cues(data):
    with pytest.raises(ValueError):
        parse(data, ".vtt")
