import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from docx import Document
from openai import AsyncOpenAI

from canvas_kb import paths
from canvas_kb.study.engine import ApiEngine, segments
from canvas_kb.study.prompt import Source, build_prompt

pytestmark = pytest.mark.asyncio
SOURCES = [
    Source("S1", "demo.pdf", "slide text"),
    Source(
        "R1", "demo.vtt", "[00:00:00] First cue.\n[00:25:00] Next cue.\n[00:51:00] Last cue.", 3100
    ),
]
REPLY = "## 本周结论\n“Last cue” [R1 00:51:00]\n【全文完】"


def response(content):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def mock_client(*responses):
    client = MagicMock(spec=AsyncOpenAI)
    client.chat = MagicMock()
    client.chat.completions.create = AsyncMock(side_effect=responses)
    return client


async def test_direct_shared_prompt_and_stages():
    progress = AsyncMock()
    client = mock_client(response(REPLY))
    result = await ApiEngine(client, "demo", progress=progress).generate(
        "review", SOURCES, "demo", 3
    )
    assert result.docx.startswith(b"PK") and result.markdown == REPLY
    assert [w.code for w in result.warnings] == ["missing_sections"]
    assert "生成说明" not in [p.text for p in Document(BytesIO(result.docx)).paragraphs]
    client.chat.completions.create.assert_awaited_once_with(
        model="demo",
        messages=[{"role": "user", "content": build_prompt("review", SOURCES, "demo", 3)}],
    )
    assert [call.args[0] for call in progress.await_args_list] == [
        "reading",
        "writing",
        "checking",
        "rendering",
    ]


async def test_review_only_restores_admin_cues_after_shared_mapping():
    client = mock_client(response("单周提炼"))
    engine = ApiEngine(client, "mock")
    sources = [Source("R1", "week.txt", "抽样" * 1000 + " Office hours are on Mondays.")]
    review = await engine._map(sources, "review")
    lecture = await engine._map(sources, "lecture")
    assert "Office hours are on Mondays" in review[0].content
    assert "Office hours" not in lecture[0].content
    client.chat.completions.create.assert_awaited_once()


async def test_context_error_maps_by_time_then_reduces_and_caches():
    client = mock_client(
        ValueError("context_length_exceeded"),
        response("第一份"),
        response("第二份"),
        response("第三份"),
        response(REPLY),
    )
    progress = AsyncMock()
    engine = ApiEngine(client, "demo", progress=progress)
    await engine.generate("review", SOURCES, "demo", 3)
    calls = [
        c.kwargs["messages"][0]["content"] for c in client.chat.completions.create.await_args_list
    ]
    assert len(calls) == 5
    for i, cue in enumerate(("First cue.", "Next cue.", "Last cue."), 1):
        assert cue in calls[i] and "R1" in calls[i] and "slide text" not in calls[i]
    assert calls[0].split("### S1")[0] == calls[-1].split("### S1")[0]
    assert "第一份\n第二份\n第三份" in calls[-1] and "slide text" in calls[-1]
    assert ("mapping", 3, 3) in [c.args for c in progress.await_args_list]
    assert len(list((paths.data_dir() / "cache" / "map").glob("*.txt"))) == 3
    client = mock_client(response(REPLY))
    await ApiEngine(client, "demo", 800).generate("review", SOURCES, "demo", 3)
    client.chat.completions.create.assert_awaited_once()


async def test_estimated_limit_and_resume_after_failure():
    client = mock_client(response("note 1"), RuntimeError("offline"))
    with pytest.raises(RuntimeError, match="offline"):
        await ApiEngine(client, "demo", 800).generate("review", SOURCES, "demo", 3)
    retry = mock_client(response("note 2"), response("note 3"), response(REPLY))
    await ApiEngine(retry, "demo", 800).generate("review", SOURCES, "demo", 3)
    calls = retry.chat.completions.create.await_args_list
    assert len(calls) == 3 and "Next cue." in calls[0].kwargs["messages"][0]["content"]
    assert "note 1" in calls[-1].kwargs["messages"][0]["content"]


async def test_cancel_interrupts_pending_network():
    started = asyncio.Event()
    cancel = asyncio.Event()

    async def wait(**kwargs):
        started.set()
        await asyncio.Event().wait()

    client = mock_client()
    client.chat.completions.create.side_effect = wait
    engine = ApiEngine(client, "demo", cancel=cancel)
    task = asyncio.create_task(engine.generate("review", SOURCES, "demo", 3))
    await asyncio.wait_for(started.wait(), 1)
    cancel.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)


async def test_char_boundaries_do_not_lose_untimed_text():
    for length in range(1, 24):
        text = "first\n" + "A" * length + "\nend"
        chunks = list(segments(text, 7))
        assert "".join(chunks) == text and max(map(len, chunks)) <= 7


async def test_length_finish_reason_cannot_poison_map_or_suggest_paste():
    partial = response(REPLY)
    partial.choices[0].finish_reason = "length"
    with pytest.raises(ValueError, match="截断"):
        await ApiEngine(mock_client(partial), "demo", 800).generate("review", SOURCES, "demo", 3)
    assert not list((paths.data_dir() / "cache" / "map").glob("*.txt"))
    for reply in (partial, response("## 本周结论\npartial")):
        result = await ApiEngine(mock_client(reply), "demo").generate("review", SOURCES, "demo", 3)
        warnings = [w.message for w in result.warnings if w.code == "possible_truncation"]
        assert len(warnings) == 1 and "重试" in warnings[0] and "粘贴" not in warnings[0]
        paragraphs = [p.text for p in Document(BytesIO(result.docx)).paragraphs]
        assert paragraphs[2:4] == ["生成说明", warnings[0]]
        assert paragraphs.index("本周结论") > 3
