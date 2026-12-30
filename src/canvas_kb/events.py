"""App-wide, ephemeral refresh signals. SQLite is the source of truth."""

import asyncio
from contextlib import asynccontextmanager

from .schemas import ChangedEvent, JobEvent, PingEvent


class EventBus:
    def __init__(self, ping_seconds: float = 15):
        self.ping_seconds = ping_seconds
        self._listeners = set()
        self._closed = False

    @asynccontextmanager
    async def subscribe(self):
        queue = asyncio.Queue(maxsize=128)
        self._listeners.add(queue)
        try:
            yield queue
        finally:
            self._listeners.discard(queue)

    async def publish(self, event: JobEvent | ChangedEvent | PingEvent) -> None:
        name = (
            "job"
            if isinstance(event, JobEvent)
            else "changed"
            if isinstance(event, ChangedEvent)
            else "ping"
        )
        message = f"event: {name}\ndata: {event.model_dump_json()}\n\n"
        for queue in self._listeners:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(message)

    async def changed(self, scope: str, course_id: int | None = None) -> None:
        await self.publish(ChangedEvent(scope=scope, course_id=course_id))

    def close(self) -> None:
        self._closed = True
        for queue in self._listeners:
            if not queue.full():
                queue.put_nowait(None)

    async def stream(self):
        ping = "event: ping\ndata: {}\n\n"
        async with self.subscribe() as queue:
            yield ping
            while not self._closed:
                try:
                    message = await asyncio.wait_for(queue.get(), self.ping_seconds)
                    if message is not None:
                        yield message
                except TimeoutError:
                    yield ping
