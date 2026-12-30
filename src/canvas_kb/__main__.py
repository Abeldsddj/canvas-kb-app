"""Local launcher. Probe our previous process before starting another server."""

import argparse
import errno
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import threading
from collections.abc import Callable
from contextlib import suppress
from http.client import HTTPConnection, HTTPException

import uvicorn

from . import paths
from .app import app
from .schemas import HealthResponse

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
BrowserOpener = Callable[[str], object]


def _spawn(command: list[str]) -> None:
    subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def open_default_browser(url: str) -> None:
    """Dispatch the URL without waiting for a foreground browser wrapper."""
    for entry in os.environ.get("BROWSER", "").split(os.pathsep):
        if not entry:
            continue
        try:
            # An executable path can itself contain spaces.
            if shutil.which(entry):
                args = [entry]
            else:
                # Keep Windows path separators intact when splitting arguments.
                args = shlex.split(entry.replace("\\", "\\\\") if os.name == "nt" else entry)
            if not args:
                continue
            if "%s" in entry:
                args = [arg.replace("%s", url) for arg in args]
            else:
                args.append(url)
            _spawn(args)
            return
        except (OSError, ValueError):
            continue

    if sys.platform == "win32":
        os.startfile(url)
    else:
        _spawn(["open" if sys.platform == "darwin" else "xdg-open", url])


def _try_open(opener: BrowserOpener, url: str) -> None:
    # The printed URL remains usable even if no browser can be launched.
    with suppress(Exception):
        opener(url)


def existing_instance() -> int | None:
    """Best-effort detection using a local hint, never a user-supplied URL."""
    try:
        record = json.loads((paths.data_dir() / "instance.json").read_text(encoding="utf-8"))
        port = int(record["port"])
        if not 1 <= port <= 65535:
            return None
        connection = HTTPConnection(HOST, port, timeout=0.5)
        try:
            connection.request("GET", "/api/health")
            response = connection.getresponse()
            if response.status == 200:
                health = HealthResponse.model_validate_json(response.read(1024))
                if health.pid == record["pid"]:
                    return port
        finally:
            connection.close()
    except (OSError, HTTPException, ValueError, TypeError, KeyError):
        pass
    return None


def bind_available(port: int) -> socket.socket:
    while port <= 65535:
        sock = socket.socket()
        try:
            sock.bind((HOST, port))
            return sock
        except OSError as exc:
            sock.close()
            if exc.errno != errno.EADDRINUSE:
                raise
            port += 1
    raise OSError("没有可用的本机端口")


class LocalServer(uvicorn.Server):
    def __init__(self, port: int, open_browser: bool | BrowserOpener):
        super().__init__(
            uvicorn.Config(
                app, host=HOST, port=port, proxy_headers=False, timeout_graceful_shutdown=3
            )
        )
        self.url = f"http://{HOST}:{port}/"
        if isinstance(open_browser, bool):
            self.open_browser = open_default_browser if open_browser else None
        else:
            self.open_browser = open_browser
        self.hint = paths.data_dir() / "instance.json"
        self.record = json.dumps({"pid": os.getpid(), "port": port})

    async def startup(self, sockets=None):
        await super().startup(sockets)
        if self.started:
            self.hint.write_text(self.record, encoding="utf-8")
            print(f"Canvas-KB 已在 {self.url} 启动，按 Ctrl+C 退出。", flush=True)
            if self.open_browser is not None:
                # Uvicorn is listening. A stuck opener must not hold up the loop
                # or interpreter shutdown (which waits for the default executor).
                threading.Thread(
                    target=_try_open, args=(self.open_browser, self.url), daemon=True
                ).start()

    async def shutdown(self, sockets=None):
        if events := getattr(self.config.app.state, "events", None):
            events.close()
        try:
            await super().shutdown(sockets)
        finally:
            if self.hint.exists() and self.hint.read_text(encoding="utf-8") == self.record:
                self.hint.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(prog="canvas-kb")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port 必须在 1 到 65535 之间")

    port = existing_instance()
    if port is not None:
        url = f"http://{HOST}:{port}/"
        print(f"Canvas-KB 已在 {url} 运行。", flush=True)
        if not args.no_browser:
            # Dispatch before this short-lived process exits, without waiting for the child.
            _try_open(open_default_browser, url)
        return

    with bind_available(args.port) as sock:
        port = sock.getsockname()[1]
        server = LocalServer(port, not args.no_browser)
        try:
            server.run(sockets=[sock])
        except KeyboardInterrupt:
            # Uvicorn re-raises SIGINT after draining requests and running shutdown.
            return
        if not server.started:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
