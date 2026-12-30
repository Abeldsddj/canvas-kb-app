"""Assemble the loopback-only FastAPI application."""

import asyncio
import re
import signal
import sqlite3
from contextlib import asynccontextmanager, closing, suppress
from importlib.resources import files
from pathlib import Path

import uvicorn
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from . import __version__, db
from . import settings as config
from .api import assignments, courses, events, health, jobs, settings, sources, study_docs
from .api.common import open_local_item
from .api.errors import ApiError, error_response
from .events import EventBus
from .ingest.echo import EchoScanner
from .jobs import JobQueue
from .schemas import OkResponse, OpenRequest, SyncRequest
from .urls import CANVAS_HINT, LLM_HINT

_HOST = re.compile(r"(127\.0\.0\.1|localhost|\[::1\])(?::([0-9]{1,5}))?", re.ASCII | re.IGNORECASE)
_WRITES = {"POST", "PATCH", "PUT", "DELETE"}


def _authority(value: str, scheme: str) -> tuple[str, int] | None:
    match = _HOST.fullmatch(value)
    if not match:
        return None
    port = int(match[2]) if match[2] else (443 if scheme == "https" else 80)
    if not 1 <= port <= 65535:
        return None
    return match[1].lower(), port


def is_local_request(request: Request) -> bool:
    headers = request.headers
    scheme = request.scope["scheme"]
    hosts = headers.getlist("host")
    host = _authority(hosts[0], scheme) if len(hosts) == 1 else None
    sites = headers.getlist("sec-fetch-site")
    if (
        host is None
        or len(sites) > 1
        or any(site.strip().lower() not in {"same-origin", "same-site", "none"} for site in sites)
    ):
        return False
    if request.method not in _WRITES:
        return True

    origins = headers.getlist("origin")
    if not origins:
        # CLI clients do not send browser fetch metadata.
        return "referer" not in headers and not any(k.startswith("sec-fetch-") for k in headers)
    if len(origins) != 1:
        return False
    protocol, _, authority = origins[0].partition("://")
    return protocol.lower() == scheme and _authority(authority, scheme) == host


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.initialize()
    app.state.events = EventBus()
    app.state.jobs = JobQueue(app.state.events)
    app.state.jobs.start()
    app.state.echo = EchoScanner()
    app.state.auto_generation_lock = asyncio.Lock()
    scan = asyncio.create_task(_scan_loop(app))
    try:
        with closing(db.connect()) as conn:
            base_url = None
            with suppress(ValueError):
                base_url = config.canvas_base_url(conn)
        if base_url and config.secret_status().canvas_token.configured:
            await jobs.enqueue_sync(app.state, SyncRequest())
        yield
    finally:
        scan.cancel()
        with suppress(asyncio.CancelledError):
            await scan
        await app.state.jobs.close()


async def _scan_loop(app):
    while True:
        with suppress(OSError, sqlite3.Error):
            await sources.scan_and_notify(app.state)
        await asyncio.sleep(60)


local = APIRouter(tags=["local"])


@local.post("/shutdown", response_model=OkResponse)
async def shutdown(request: Request):
    request.app.state.events.close()
    # The launcher runs Uvicorn on the main thread. Ask its signal owner to drain
    # gracefully, without sending a process-wide signal to an embedded host.
    owner = getattr(signal.getsignal(signal.SIGINT), "__self__", None)
    if isinstance(owner, uvicorn.Server) and owner.config.app is request.app:
        owner.should_exit = True
    return OkResponse(ok=True)


@local.post("/open", response_model=OkResponse)
def open_item(body: OpenRequest):
    """使用系统程序打开指定资源，仅接收类型和 ID。"""
    return open_local_item(body.type, body.id)


class SPA(StaticFiles):
    async def get_response(self, path, scope):
        if path == "api" or path.startswith(("api/", "api\\")):
            raise HTTPException(404)
        try:
            return await super().get_response(path, scope)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            return await super().get_response("index.html", scope)


def create_app() -> FastAPI:
    app = FastAPI(
        title="Canvas-KB", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None
    )

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if not is_local_request(request):
            return error_response(403, "forbidden", "仅允许本机同源请求")
        return await call_next(request)

    @app.exception_handler(ApiError)
    async def business_error(request: Request, exc: ApiError):
        return error_response(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # FastAPI's default includes raw input, which may contain credentials.
        for error in exc.errors():
            hint = {"canvas_base_url": CANVAS_HINT, "llm_base_url": LLM_HINT}.get(error["loc"][-1])
            if hint:
                return error_response(422, "validation_error", hint)
        return error_response(422, "validation_error", "请求参数无效，请检查后重试")

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return error_response(exc.status_code, "http_error", str(exc.detail))

    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception):
        return error_response(500, "internal_error", "服务内部错误，请稍后重试")

    app.include_router(health.probe, prefix="/api")
    # Using "model" here would assign the route's success media type (SSE or Markdown)
    # to its errors too. All errors are JSON, including on download routes.
    content = {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}}}
    errors = {
        403: {"content": content, "description": "拒绝非本机或跨源请求"},
        422: {"content": content, "description": "请求参数无效"},
        404: {"content": content, "description": "资源不存在"},
    }
    app.include_router(local, prefix="/api", responses=errors)
    for module in (settings, courses, sources, study_docs, assignments, jobs, events):
        app.include_router(module.router, prefix="/api", responses=errors)

    static = files("canvas_kb").joinpath("static")
    if not static.is_dir():
        static = Path(__file__).resolve().parents[2] / "web" / "dist"
    app.state.static_dir = Path(str(static)).resolve() if static.is_dir() else None
    if static.is_dir():
        app.mount("/", SPA(directory=str(static)), name="static")
    return app


app = create_app()
