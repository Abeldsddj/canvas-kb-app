"""Reserved for optional notification delivery. UI updates use SSE."""

from contextlib import suppress
from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class Notification:
    kind: Literal["new_materials", "due_soon", "doc_ready", "sync_failed"]
    title: str
    body: str
    dedupe_key: str


class NotificationChannel(Protocol):
    async def send(self, notification: Notification) -> None: ...


channels: list[NotificationChannel] = []


async def notify(notification: Notification) -> None:
    for channel in channels:
        # Failure of one optional channel must not stop the others.
        with suppress(Exception):
            await channel.send(notification)
