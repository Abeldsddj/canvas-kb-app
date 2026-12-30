from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from ..schemas import ChangedEvent, JobEvent, PingEvent

router = APIRouter(tags=["events"])


class EventStream(StreamingResponse):
    media_type = "text/event-stream"


@router.get(
    "/events",
    response_class=EventStream,
    response_model=JobEvent | ChangedEvent | PingEvent,
    openapi_extra={
        "x-sse-events": {
            event: {"$ref": f"#/components/schemas/{model.__name__}"}
            for event, model in (("job", JobEvent), ("changed", ChangedEvent), ("ping", PingEvent))
        }
    },
)
async def events(request: Request):
    """全局 SSE 流。响应模型描述每条事件的 data。重连后用 REST 刷新，不回放。"""
    return EventStream(
        request.app.state.events.stream(),
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
