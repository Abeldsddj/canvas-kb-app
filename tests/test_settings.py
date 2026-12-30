import json
import os
import socket
from contextlib import closing

import httpx
import pytest
from pydantic import ValidationError

from canvas_kb import db, paths, settings
from canvas_kb.schemas import SecretsPatch, SettingsPatch, SettingsResponse


def test_paths(tmp_path):
    db.initialize()
    assert paths.db_path().parent == tmp_path / "data"
    for directory in (paths.text_cache_dir(), paths.uploads_dir(), paths.logs_dir()):
        assert directory.is_relative_to(tmp_path / "data") and directory.is_dir()
    assert paths.secrets_path() == tmp_path / "config/secrets.json"
    assert paths.output_dir() == tmp_path / "output"
    course = paths.output_dir() / "DEMO"
    assert paths.slides_dir(course, None) == course / "01_原始课件/未归类"
    assert paths.slides_dir(course, 5) == course / "01_原始课件/W05"
    assert (
        paths.study_doc_path(course, 5, "preview", "AB12")
        == course / "02_课前预习/W05_AB12_课前预习.docx"
    )
    assert (
        paths.study_doc_path(course, 5, "review", "AB12")
        == course / "03_课后复习/W05_AB12_课后复习.docx"
    )
    assert not course.exists()


def test_secret_storage():
    assert not settings.secret_status().canvas_token.configured
    patch = SettingsPatch(
        canvas_token="synthetic-token",
        canvas_token_expires_on="2026-12-31",
        output_dir="test",
    )
    conf = SettingsPatch(canvas_base_url="https://school.invalid")
    settings.write_secrets(patch, conf)
    settings.write_secrets(SecretsPatch(llm_api_key="synthetic-key"), conf)
    path = paths.secrets_path()
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
    assert json.loads(path.read_bytes()) == {
        "canvas_token": "synthetic-token",
        "canvas_token_origin": "https://school.invalid",
        "canvas_token_expires_on": "2026-12-31",
        "llm_api_key": "synthetic-key",
        "llm_api_key_origin": "https://api.openai.com",
    }
    status = settings.secret_status().model_dump(mode="json")
    assert status == {
        "canvas_token": {"configured": True, "expires_on": "2026-12-31"},
        "llm_api_key": {"configured": True},
    }
    response = SettingsResponse(**status, output_dir="out", echo_dir="echo")
    assert "synthetic" not in response.model_dump_json()
    assert "synthetic" not in repr(patch)
    settings.write_secrets(SecretsPatch(canvas_token=None), conf)
    assert not settings.secret_status().canvas_token.configured
    assert settings.secret_status().llm_api_key.configured


@pytest.mark.parametrize(
    "bad",
    [
        {"jobs": []},
        {"canvas_token": "secret"},
        {"context_length": -2},
        {"calendar": {"week_one_monday": "2026-08-03", "sync_status": "ok"}},
    ],
)
def test_settings_whitelist(bad):
    db.initialize()
    with closing(db.connect()) as conn:
        settings.write_settings(
            conn, {"calendar": {"week_one_monday": "2026-08-03"}, "context_length": 8192}
        )
        with pytest.raises(ValidationError):
            settings.write_settings(conn, {"llm_model": "should not persist", **bad})
        saved = settings.read_settings(conn)
        assert saved.llm_model is None
        assert saved.context_length == 8192
        assert saved.calendar.week_one_monday.isoformat() == "2026-08-03"


def test_network_guard():
    with pytest.raises(AssertionError, match="blocked"):
        socket.getaddrinfo("example.invalid", 443)
    with socket.socket() as sock, pytest.raises(AssertionError, match="blocked"):
        sock.connect(("192.0.2.1", 443))


@pytest.mark.parametrize(
    "url",
    [
        "http://canvas.invalid",
        "https://school.edu/courses/1",
        "https://school.edu/../",
        "https://localhost",
        "https://[::1]",
        "https://192.168.0.4",
        "https://10.9.0.1",
        "https://169.254.169.254",
        "https://2130706433",
        "https://",
        "https:///missing",
        "https://bad host",
        "https://user:password@canvas.invalid",
        "https://canvas.invalid:99999",
        "https://canvas.invalid/?access_token=secret",
        "https://canvas.invalid/#fragment",
    ],
)
def test_canvas_url_rejects_invalid_or_sensitive_input(client, url):
    response = client.patch(
        "/api/settings", json={"canvas_base_url": url, "canvas_token": "secret"}
    )
    assert response.status_code == 422 and "secret" not in response.text
    assert not settings.secret_status().canvas_token.configured
    assert client.get("/api/settings").json()["canvas_base_url"] is None


def test_canvas_url_precedence_and_reset(client, monkeypatch):
    monkeypatch.setenv("CANVAS_KB_CANVAS_BASE_URL", "https://fallback.invalid")
    for value in ("https://campus.invalid", None, ""):
        response = client.patch("/api/settings", json={"canvas_base_url": value})
        assert response.json()["canvas_base_url"] == (value or None)
        with closing(db.connect()) as conn:
            assert settings.canvas_base_url(conn) == (value or "https://fallback.invalid")


def test_credentials_bound_to_origins_and_cleared(client, monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("unexpected outbound request")

    monkeypatch.setattr(httpx.AsyncClient, "send", reject)
    patch = {
        "canvas_base_url": "https://School.edu:443/",
        "canvas_token": "OLD",
        "canvas_token_expires_on": "2027-02-01",
        "llm_base_url": "https://provider.invalid:8443/v1",
        "llm_api_key": "KEY",
    }
    assert client.patch("/api/settings", json=patch).is_success
    stored = json.loads(paths.secrets_path().read_bytes())
    assert stored["canvas_token_origin"] == "https://school.edu"
    assert stored["llm_api_key_origin"] == "https://provider.invalid:8443"
    same = {
        "canvas_base_url": "https://school.edu",
        "llm_base_url": "https://provider.invalid:8443/v2",
    }
    assert client.patch("/api/settings", json=same).is_success
    assert json.loads(paths.secrets_path().read_bytes()) == stored
    changed = {
        "canvas_base_url": "https://elsewhere.invalid",
        "llm_base_url": "https://provider.invalid/v1",
    }
    assert client.patch("/api/settings", json=changed).is_success
    assert json.loads(paths.secrets_path().read_bytes()) == {}
    for target in ("canvas", "llm"):
        assert not client.post("/api/settings/test", json={"target": target}).json()["ok"]
    assert client.patch(
        "/api/settings", json={**changed, "canvas_token": "NEW", "llm_api_key": "NEW_KEY"}
    ).is_success
    assert settings._load_secrets().canvas_token_origin == changed["canvas_base_url"]
    assert settings._load_secrets().llm_api_key_origin == "https://provider.invalid"


def test_fallback_changes_cannot_retarget_existing_token(client, monkeypatch):
    env = "CANVAS_KB_CANVAS_BASE_URL"
    monkeypatch.setenv(env, "https://a.invalid")
    assert client.patch("/api/settings", json={"canvas_token": "A"}).is_success
    monkeypatch.setenv(env, "https://b.invalid")
    result = client.post("/api/settings/test", json={"target": "canvas"}).json()
    assert not result["ok"] and "重新填写" in result["message"]
    assert client.patch("/api/settings", json={"canvas_base_url": None}).is_success
    assert not settings.secret_status().canvas_token.configured
    assert client.patch(
        "/api/settings", json={"canvas_base_url": "https://a.invalid", "canvas_token": "A"}
    ).is_success
    assert client.patch("/api/settings", json={"canvas_base_url": ""}).is_success
    assert not settings.secret_status().canvas_token.configured


def test_failed_patch_does_not_change_credentials(client, tmp_path):
    assert client.patch(
        "/api/settings", json={"canvas_base_url": "https://a.invalid", "canvas_token": "A"}
    ).is_success
    before = paths.secrets_path().read_bytes()
    result = client.patch(
        "/api/settings",
        json={
            "canvas_base_url": "https://b.invalid",
            "canvas_token": "B",
            "output_dir": str(tmp_path / "EchoTranscripts"),
        },
    )
    assert result.status_code == 422
    assert paths.secrets_path().read_bytes() == before
    assert client.get("/api/settings").json()["canvas_base_url"] == "https://a.invalid"


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
def test_ollama_models_without_key(client, monkeypatch, host):
    base = f"http://{host}:11434/v1"

    async def send(self, request, **kwargs):
        assert str(request.url) == base + "/models"
        assert "authorization" not in request.headers
        return httpx.Response(200, json={"data": []}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    assert client.patch("/api/settings", json={"llm_base_url": base}).is_success
    assert client.post("/api/settings/test", json={"target": "llm"}).json()["ok"]


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost.remote.invalid/v1",
        "http://192.168.0.1",
        "https://user@ai.invalid",
        "https://ai.invalid?key=private",
    ],
)
def test_invalid_llm_url_is_rejected(client, url):
    result = client.patch("/api/settings", json={"llm_base_url": url, "llm_api_key": "secret"})
    assert result.status_code == 422 and "HTTPS" in result.text and "private" not in result.text
    assert not settings.secret_status().llm_api_key.configured


def test_legacy_binding_and_corrupt_secret_recovery(caplog):
    db.initialize()
    with closing(db.connect()) as conn, conn:
        settings.write_settings(conn, {"canvas_base_url": "https://a.invalid"})
    path = paths.secrets_path()
    path.parent.mkdir(exist_ok=True)
    path.write_text('{"canvas_token":"private","llm_api_key":"private"}')
    db.initialize()
    assert settings._load_secrets().canvas_token_origin == "https://a.invalid"
    assert settings._load_secrets().llm_api_key_origin == "https://api.openai.com"
    path.write_text('{"canvas_token":"private')
    db.initialize()
    assert not settings.secret_status().canvas_token.configured
    assert "secrets.json" in caplog.text and "private" not in caplog.text


def test_internal_settings_cannot_be_injected(client):
    for key in ("canvas_origin", "output_dir_history", "canvas_token_origin", "llm_api_key_origin"):
        assert client.patch("/api/settings", json={key: "/"}).status_code == 422
    assert client.app.docs_url is client.app.redoc_url is None


def test_upgrade_never_binds_an_unknown_legacy_token_to_environment(monkeypatch):
    path = paths.secrets_path()
    path.parent.mkdir(exist_ok=True)
    path.write_text('{"canvas_token":"old","canvas_token_expires_on":"2027-01-01"}')
    monkeypatch.setenv("CANVAS_KB_CANVAS_BASE_URL", "https://unknown.invalid")
    db.initialize()
    assert json.loads(path.read_bytes()) == {}


def test_secret_replacement_happens_after_sql_commit(client, monkeypatch):
    original = settings.write_secrets

    def verify(patch, conf):
        with closing(db.connect()) as conn:
            assert settings.canvas_base_url(conn) == "https://campus.invalid"
        original(patch, conf)

    monkeypatch.setattr(settings, "write_secrets", verify)
    response = client.patch(
        "/api/settings", json={"canvas_base_url": "https://campus.invalid", "canvas_token": "test"}
    )
    assert response.is_success and response.json()["canvas_token"]["configured"]
