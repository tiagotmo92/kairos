"""Barramento assíncrono de eventos em tempo real do K.A.I.R.O.S."""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


class EventBus:
    """Pub/Sub em memória para WebSocket HUD, motor proativo e logs."""

    def __init__(self, max_history: int = 100) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._history: deque[dict[str, Any]] = deque(maxlen=max_history)

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    async def publish(
        self,
        event_type: str,
        summary: str,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        event = {
            "id": str(uuid4()),
            "type": event_type,
            "summary": summary,
            "data": data or {},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        self._history.append(event)

        stale: list[asyncio.Queue[dict[str, Any]]] = []
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                stale.append(queue)
        for queue in stale:
            self._subscribers.discard(queue)

        return event

    def recent_events(self, limit: int = 30) -> list[dict[str, Any]]:
        items = list(self._history)
        return list(reversed(items[-limit:]))
