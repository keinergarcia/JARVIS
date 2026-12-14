from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Callable

from .util import new_id, safe_json


@dataclass(slots=True)
class Event:
    type: str
    summary: str
    severity: str = "info"
    data: dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=lambda: new_id("evt"))
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "ts": self.ts,
            "type": self.type,
            "severity": self.severity,
            "summary": self.summary,
            "data": safe_json(self.data),
        }


class EventBus:
    """Thread-safe async fan-out plus a bounded in-memory journal.

    Producers may run in capture/voice threads. The bus binds to the server's
    event loop and dispatches via call_soon_threadsafe. Sinks (SQLite) run on
    that loop and must be quick.
    """

    def __init__(self, journal_size: int = 200) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._sinks: list[Callable[[dict[str, Any]], None]] = []
        self._journal: deque[dict[str, Any]] = deque(maxlen=journal_size)
        self._lock = threading.Lock()

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def add_sink(self, sink: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            self._sinks.append(sink)

    def publish(self, event: Event | dict[str, Any]) -> None:
        payload = event.to_dict() if isinstance(event, Event) else safe_json(event)
        with self._lock:
            self._journal.append(payload)
        loop = self._loop
        if loop and loop.is_running():
            loop.call_soon_threadsafe(self._dispatch, payload)
        else:
            self._dispatch(payload)

    def _dispatch(self, payload: dict[str, Any]) -> None:
        with self._lock:
            sinks = list(self._sinks)
            subscribers = list(self._subscribers)
        for sink in sinks:
            try:
                sink(payload)
            except Exception:
                pass
        for queue in subscribers:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                pass

    async def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        self._subscribers.add(queue)
        try:
            while True:
                yield await queue.get()
        finally:
            self._subscribers.discard(queue)

    def journal(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._journal)[-limit:][::-1]
