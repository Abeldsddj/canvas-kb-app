import os

from fastapi import APIRouter

from .. import __version__
from ..schemas import ErrorResponse, HealthResponse

probe = APIRouter(tags=["local"])


@probe.get("/health", response_model=HealthResponse, responses={403: {"model": ErrorResponse}})
async def health() -> HealthResponse:
    return HealthResponse(status="ok", version=__version__, pid=os.getpid())
