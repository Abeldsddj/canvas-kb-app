"""Default to synthetic, offline tests with independent application directories."""

import ipaddress
import socket

import pytest
from fastapi.testclient import TestClient

from canvas_kb.app import app


def require_loopback(host):
    if isinstance(host, bytes):
        host = host.decode("ascii")
    if host == "localhost":
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise AssertionError(f"External network access blocked: {host!r}")


@pytest.fixture(autouse=True, scope="session")
def offline():
    resolve = socket.getaddrinfo

    def local_resolve(host, *args, **kwargs):
        require_loopback(host)
        return resolve(host, *args, **kwargs)

    def guard(method):
        def local_call(sock, *args, **kwargs):
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                require_loopback(args[-1][0])
            return method(sock, *args, **kwargs)

        return local_call

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket, "getaddrinfo", local_resolve)
        for name in ("connect", "connect_ex", "sendto"):
            patch.setattr(socket.socket, name, guard(getattr(socket.socket, name)))
        yield


@pytest.fixture(autouse=True)
def isolated_paths(tmp_path, monkeypatch):
    monkeypatch.setattr("canvas_kb.paths.echo_dir", lambda: tmp_path / "EchoTranscripts")
    monkeypatch.delenv("CANVAS_KB_CANVAS_BASE_URL", raising=False)
    for name in ("data", "config", "output"):
        monkeypatch.setenv(f"CANVAS_KB_{name.upper()}_DIR", str(tmp_path / name))


@pytest.fixture
def client():
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        yield client
