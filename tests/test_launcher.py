import multiprocessing
import os
import socket
import subprocess
import sys
import threading
import time
from unittest.mock import Mock

import httpx
import pytest

from canvas_kb import __main__ as launcher
from canvas_kb import notify, paths
from canvas_kb.__main__ import HOST, LocalServer, bind_available, existing_instance


def test_loopback_port_fallback():
    assert existing_instance() is None
    with socket.socket() as occupied:
        occupied.bind((HOST, 0))
        occupied.listen()
        port = occupied.getsockname()[1]
        if port == 65535:
            pytest.skip("No higher port available")
        with bind_available(port) as sock:
            host, chosen = sock.getsockname()
            assert host == HOST
            assert chosen > port


def _serve_with_stuck_browser(ready, echo_dir):
    # Run Uvicorn on its own process's main thread so /api/shutdown can signal it.
    paths.echo_dir = lambda: echo_dir

    def open_browser(url):
        ready.send(url)
        threading.Event().wait()

    with bind_available(0) as sock:
        server = LocalServer(sock.getsockname()[1], open_browser=open_browser)
        server.run(sockets=[sock])


def test_stuck_browser_does_not_block_requests_or_exit(tmp_path):
    ctx = multiprocessing.get_context("spawn")
    reader, writer = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_serve_with_stuck_browser, args=(writer, tmp_path / "echo"))
    process.start()
    writer.close()
    try:
        assert reader.poll(10), "browser callback never started"
        with httpx.Client(base_url=reader.recv(), timeout=2, trust_env=False) as client:
            started = time.monotonic()
            health = client.get("/api/health")
            assert health.status_code == 200
            assert health.json()["status"] == "ok"
            assert health.json()["pid"] == process.pid
            assert client.get("/").status_code == 200
            assert time.monotonic() - started < 2

            with client.stream("GET", "/api/events") as stream:
                assert next(stream.iter_lines()) == "event: ping"
                started = time.monotonic()
                response = client.post("/api/shutdown")
                assert response.status_code == 200
                assert response.json() == {"ok": True}
                process.join(timeout=2)
                assert process.exitcode == 0
                assert time.monotonic() - started < 2
        assert not (paths.data_dir() / "instance.json").exists()
    finally:
        reader.close()
        if process.is_alive():
            process.kill()
            process.join(timeout=2)
        process.close()


@pytest.mark.parametrize(
    ("platform", "browser", "command", "argument"),
    [
        ("darwin", "", "open", "%s"),
        ("linux", "", "xdg-open", "%s"),
        ("darwin", sys.executable, sys.executable, "%s"),
        (
            "darwin",
            f'bad"command{os.pathsep}"{sys.executable}" --url=%s',
            sys.executable,
            "--url=%s",
        ),
    ],
)
def test_reuse_dispatches_browser_without_waiting_or_inheriting_stdio(
    monkeypatch, platform, browser, command, argument
):
    url = f"http://{HOST}:8765/"
    monkeypatch.setattr(launcher, "existing_instance", lambda: 8765)
    monkeypatch.setattr(sys, "argv", ["canvas-kb"])
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setenv("BROWSER", browser)
    popen = Mock()
    monkeypatch.setattr(subprocess, "Popen", popen)

    launcher.main()

    popen.assert_called_once_with(
        [command, argument % url],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    assert not popen.return_value.mock_calls


def test_reuse_tolerates_browser_failure(monkeypatch, capsys):
    monkeypatch.setattr(launcher, "existing_instance", lambda: 8765)
    monkeypatch.setattr(sys, "argv", ["canvas-kb"])
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("BROWSER", raising=False)
    startfile = Mock(side_effect=RuntimeError("no browser"))
    monkeypatch.setattr(os, "startfile", startfile, raising=False)

    launcher.main()

    url = f"http://{HOST}:8765/"
    startfile.assert_called_once_with(url)
    assert url in capsys.readouterr().out


@pytest.mark.asyncio
async def test_notify(monkeypatch):
    calls = []

    class Broken:
        async def send(self, notification):
            raise RuntimeError("test")

    class Working:
        async def send(self, notification):
            calls.append(notification)

    item = notify.Notification("doc_ready", "Example", "Body", "demo")
    assert not notify.channels
    await notify.notify(item)
    monkeypatch.setattr(notify, "channels", [Broken(), Working()])
    await notify.notify(item)
    assert calls == [item]
