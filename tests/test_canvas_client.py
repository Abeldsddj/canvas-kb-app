import asyncio

import httpx
import pytest

from canvas_kb import __version__
from canvas_kb.canvas.client import CanvasClient, CanvasError

pytestmark = pytest.mark.asyncio
BASE = "https://canvas.invalid"


async def test_canvas_api_passes_user_agent_check():
    def handle(request):
        if not request.headers.get("user-agent", "").strip():
            return httpx.Response(403, text="A valid user agent is required")
        assert request.headers["user-agent"] == f"Canvas-KB/{__version__}"
        assert request.headers["authorization"] == "Bearer demo"
        if request.url.path == "/api/v1/users/self":
            return httpx.Response(200, json={"id": 1})
        assert request.url.path == "/api/v1/courses"
        return httpx.Response(200, json=[{"id": 2}])

    async with CanvasClient(BASE, "demo", transport=httpx.MockTransport(handle)) as client:
        assert await client.get_self() == {"id": 1}
        assert await client.list_active_courses() == [{"id": 2}]


@pytest.mark.parametrize("other", ["https://other.invalid", BASE + ":8443"])
async def test_redirects_strip_auth_permanently_and_get_only(tmp_path, other):
    requests = []

    def handle(request):
        requests.append(request)
        chain = ["/second", other + "/object", BASE + "/back"]
        if len(requests) <= len(chain):
            return httpx.Response(
                302,
                headers={
                    "location": chain[len(requests) - 1],
                    "set-cookie": "session=demo; Path=/",
                },
            )
        return httpx.Response(200, content=b"demo")

    async with CanvasClient(BASE, "demo", transport=httpx.MockTransport(handle)) as client:
        await client.download("/start", tmp_path / "out")
    assert (tmp_path / "out").read_bytes() == b"demo"
    assert all(r.method == "GET" for r in requests)
    assert all(r.headers["user-agent"] == f"Canvas-KB/{__version__}" for r in requests)
    assert all("cookie" not in r.headers for r in requests)
    assert [r.headers.get("authorization") for r in requests] == [
        "Bearer demo",
        "Bearer demo",
        None,
        None,
    ]


async def test_https_and_size(tmp_path):
    def handle(request):
        assert request.url.scheme == "https"
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"location": "http://canvas.invalid/file"})
        return httpx.Response(200, content=b"demo")

    path = tmp_path / "out"
    path.write_bytes(b"original")
    async with CanvasClient(BASE, "demo", transport=httpx.MockTransport(handle)) as client:
        for url in ("/redirect", "http://other.invalid", "/file"):
            with pytest.raises(CanvasError):
                await client.download(url, path, max_bytes=3)
        assert path.read_bytes() == b"original" and not list(tmp_path.glob("*.part"))


async def test_pagination_modules_and_xssi():
    def handle(request):
        if request.url.path.endswith("/items"):
            return httpx.Response(200, json=[{"id": 3}, {"id": 4}])
        if request.url.path.endswith("/modules"):
            return httpx.Response(200, json=[{"id": 2, "items_count": 2, "items": []}])
        return httpx.Response(
            200, content=b'while(1); [{"id":1}]', headers={"link": '</more>; rel="next"'}
        )

    async with CanvasClient(BASE, "demo", transport=httpx.MockTransport(handle)) as client:
        assert len((await client.list_modules(1))[0]["items"]) == 2
        with pytest.raises(CanvasError, match="循环"):
            await client.list_active_courses()


async def test_retry_and_unauthorized():
    times = []
    statuses = iter([429, 503, 500, 200, 401])

    async def sleep(seconds):
        times.append(seconds)

    async with CanvasClient(
        BASE,
        "demo",
        sleep=sleep,
        transport=httpx.MockTransport(
            lambda req: httpx.Response(next(statuses), content=b"while(1); {}")
        ),
    ) as client:
        assert await client.get_self() == {}
        with pytest.raises(CanvasError) as exc:
            await client.get_self()
        assert exc.value.code == "canvas_unauthorized" and times == [1, 2, 4]


async def test_cancel_and_streamed_size_limit(tmp_path):
    started = asyncio.Event()

    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"x" * 65536
            started.set()
            await asyncio.Event().wait()

    def handle(request):
        return httpx.Response(200, stream=SlowStream())

    async with CanvasClient(BASE, "token", transport=httpx.MockTransport(handle)) as client:
        path = tmp_path / "download"
        with pytest.raises(CanvasError, match="大小"):
            await client.download("/file", path, max_bytes=10)
        task = asyncio.create_task(client.download("/file", path))
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not list(tmp_path.iterdir())


async def test_bound_concurrency():
    active = peak = 0

    async def handle(request):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(0)
        active -= 1
        return httpx.Response(200, json={})

    async with CanvasClient(BASE, "x", transport=httpx.MockTransport(handle)) as client:
        await asyncio.gather(*(client.get_self() for _ in range(10)))
    assert peak == 4


async def test_401_after_redirect_back_without_credentials_is_not_token_failure(tmp_path):
    def handle(request):
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "https://cdn.invalid/out"})
        if request.url.path == "/out":
            return httpx.Response(302, headers={"location": BASE + "/return"})
        if request.url.path == "/return":
            assert "authorization" not in request.headers
            return httpx.Response(401)
        assert request.headers["authorization"] == "Bearer demo"
        return httpx.Response(200, json={"id": 1})

    async with CanvasClient(BASE, "demo", transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(CanvasError) as exc:
            await client.download("/start", tmp_path / "a")
        assert exc.value.code == "canvas_http"
        assert await client.get_self() == {"id": 1}
