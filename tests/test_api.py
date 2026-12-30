import json
import os
from pathlib import Path

import pytest

from canvas_kb import __version__
from canvas_kb.app import app
from canvas_kb.schemas import ErrorResponse


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost:8765", "[::1]", "[::1]:8000"])
def test_health(client, host):
    response = client.get("/api/health", headers={"Host": host})
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__, "pid": os.getpid()}


@pytest.mark.parametrize(
    "host",
    [
        "evil.com",
        "localhost.evil.com",
        "localhost:65536",
        "localhost@evil.com",
        "127.0.0.2",
        "::1",
        "localhost:",
    ],
)
def test_host(client, host):
    response = client.get("/api/health", headers={"host": host})
    assert response.status_code == 403
    assert ErrorResponse.model_validate(response.json()).error.code == "forbidden"


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize(
    "headers",
    [
        {"origin": "https://evil.com"},
        {"origin": "null"},
        {"origin": "http://localhost:8765"},
        {"origin": "http://127.0.0.1:8000"},
        {"origin": "https://127.0.0.1:8765"},
        {"origin": "http://127.0.0.1:8765/"},
        {"sec-fetch-site": "cross-site", "origin": "http://127.0.0.1:8765"},
        {"sec-fetch-site": "same-site"},
        {"referer": "https://evil.com"},
        [("host", "localhost"), ("host", "evil.com")],
        [("origin", "http://127.0.0.1:8765"), ("origin", "https://evil.com")],
    ],
)
def test_write_rejected_before_routing(client, method, headers):
    response = client.request(method, "/api/shutdown", headers=headers)
    assert response.status_code == 403
    assert "access-control-allow-origin" not in response.headers


def test_same_origin_and_no_cors(client):
    response = client.post(
        "/api/shutdown",
        headers={"origin": "http://127.0.0.1:8765", "sec-fetch-site": "same-origin"},
    )
    assert response.status_code == 200
    for response in (
        client.options(
            "/api/shutdown",
            headers={"origin": "https://evil.com", "access-control-request-method": "POST"},
        ),
        client.get("/api/health", headers={"Origin": "https://evil.com"}),
    ):
        assert not any(name.startswith("access-control-") for name in response.headers)


def test_validation_never_echoes_secrets(client):
    response = client.patch(
        "/api/settings", json={"jobs": ["synthetic-token"], "canvas_token": "synthetic-token"}
    )
    assert response.status_code == 422
    assert "synthetic-token" not in response.text
    assert ErrorResponse.model_validate(response.json()).error.code == "validation_error"
    assert client.post("/api/open", json={"type": "source", "path": "/tmp"}).status_code == 422
    assert client.patch("/api/assignments/1", json={"title": "Example"}).status_code == 422
    assert client.patch("/api/assignments/1", json={"done_override": None}).status_code == 404
    assert client.post("/api/settings/test", json={"target": "other"}).status_code == 422


# A valid synthetic request for every route in section 5.
ROUTES = [
    ("get", "/settings", None),
    ("patch", "/settings", {"llm_model": "demo"}),
    ("post", "/settings/test", {"target": "canvas"}),
    ("get", "/courses", None),
    ("post", "/courses", {"code": "A", "name": "Demo"}),
    ("patch", "/courses/{id}", {"active": True}),
    ("get", "/overview", None),
    ("get", "/courses/{id}/weeks", None),
    ("get", "/courses/{course_id}/recording-rollup", None),
    ("post", "/courses/{course_id}/recording-rollup/generate", None),
    ("post", "/courses/{course_id}/recording-rollup/open", None),
    ("get", "/courses/{course_id}/recording-rollup/prompt", None),
    ("post", "/courses/{course_id}/recording-rollup/paste", {"markdown": "# Demo"}),
    (
        "post",
        "/courses/{course_id}/study-docs/batch",
        {"mode": "web", "items": [{"week": 1, "kind": "preview"}]},
    ),
    ("get", "/courses/{course_id}/study-docs/bundles.zip", None),
    ("post", "/sync", {}),
    ("post", "/sources", None),
    ("patch", "/sources/{id}", {"week": None}),
    ("post", "/echo/scan", None),
    ("post", "/echo/claims", {"course_id": 1, "directory": "A"}),
    (
        "post",
        "/study-docs",
        {"course_id": 1, "week": 5, "kind": "review", "mode": "web", "source_ids": [11, 12]},
    ),
    ("get", "/study-docs/{id}", None),
    ("get", "/study-docs/{id}/bundle.md", None),
    ("post", "/study-docs/{id}/paste", {"markdown": "# Demo"}),
    ("get", "/assignments", None),
    ("get", "/assignments/{id}", None),
    ("post", "/assignments/{id}/guide", {"mode": "web"}),
    ("put", "/assignments/{id}/sources/{source_id}", None),
    ("delete", "/assignments/{id}/sources/{source_id}", None),
    ("patch", "/assignments/{id}", {"done_override": True}),
    ("get", "/jobs/{id}", None),
    ("post", "/jobs/{id}/cancel", None),
    ("post", "/jobs/cancel-batch", {"job_ids": [1]}),
    ("post", "/open", {"type": "course_folder", "id": 1}),
    ("post", "/shutdown", None),
    ("get", "/events", None),
]


@pytest.mark.parametrize("method,route,body", ROUTES)
def test_routes(client, method, route, body):
    kwargs = {"json": body} if body is not None else {}
    if route == "/sources":
        kwargs = {
            "files": {"file": ("demo.txt", b"synthetic")},
            "data": {"course_id": "1", "kind": "transcript"},
        }
    if route == "/events":
        app.state.events.close()  # Bound the stream to its initial heartbeat.
    if route.endswith("/bundles.zip"):
        kwargs["params"] = {"doc_ids": "1"}
    result = client.request(method, "/api" + route.format(id=1, course_id=1, source_id=1), **kwargs)
    expected = 404 if "{" in route or route in {"/sources", "/echo/claims", "/open"} else 200
    if method == "post" and route == "/courses":
        expected = 201
    if route == "/sync":
        expected = 202
    if route.startswith("/study-docs"):
        expected = 404
        code = "course_not_found" if route == "/study-docs" else "study_doc_not_found"
        assert ErrorResponse.model_validate(result.json()).error.code == code
    assert result.status_code == expected


def test_openapi_snapshot():
    frozen = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"
    schema = app.openapi()
    expected_json = json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    assert frozen.read_bytes() == expected_json.encode()
    paths = schema["paths"]
    expected = {(method, "/api" + route) for method, route, _ in ROUTES}
    expected.add(("get", "/api/health"))
    assert {(method, path) for path, ops in paths.items() for method in ops} == expected

    for method, path in expected:
        responses = paths[path][method]["responses"]
        for code, info in responses.items():
            if int(code) >= 400:
                assert info["content"] == {
                    "application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}}
                }
    assert "multipart/form-data" in paths["/api/sources"]["post"]["requestBody"]["content"]
    created = paths["/api/study-docs"]["post"]["responses"]
    for status, model in (("201", "StudyDocAwaitingPaste"), ("202", "StudyDocQueued")):
        assert created[status]["content"]["application/json"]["schema"]["$ref"].endswith(
            "/" + model
        )
    bundle = paths["/api/study-docs/{id}/bundle.md"]["get"]
    assert "text/markdown" in bundle["responses"]["200"]["content"]
    stream = paths["/api/events"]["get"]
    assert "text/event-stream" in stream["responses"]["200"]["content"]
    assert set(stream["x-sse-events"]) == {"job", "changed", "ping"}
    for event in stream["x-sse-events"].values():
        assert event["$ref"].split("/")[-1] in schema["components"]["schemas"]
