"""Scheduled agent routines.

A routine is a prompt plus a schedule (``every_seconds`` or ``at_time``). The
scheduler marks the next run *before* executing, so a slow agent cannot be
started twice by the same tick.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from typing import Any

from ..util import truncate
from .models import AgentRoutine
from .runtime import AgentRuntime
from .store import AgentStore


def next_run_for(routine: AgentRoutine, now: float | None = None) -> float | None:
    now = time.time() if now is None else now
    if routine.every_seconds and routine.every_seconds > 0:
        return now + int(routine.every_seconds)
    if routine.at_time:
        try:
            hour, minute = [int(part) for part in routine.at_time.split(":", 1)]
        except (ValueError, TypeError):
            return now + 3600
        try:
            current = datetime.fromtimestamp(now)
            target = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if target.timestamp() <= now:
                target += timedelta(days=1)
            return target.timestamp()
        except (OSError, OverflowError, ValueError):
            # Windows rejects some historical timestamps; a routine still needs
            # a sane next run rather than an exception.
            return now + 3600
    return None


class AgentScheduler:
    def __init__(
        self,
        store: AgentStore,
        runtime: AgentRuntime,
        *,
        tick_seconds: float = 5.0,
        bus: Any | None = None,
    ) -> None:
        self.store = store
        self.runtime = runtime
        self.tick_seconds = max(0.5, float(tick_seconds))
        self.bus = bus
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._running: set[str] = set()
        self._lock = threading.RLock()

    def _publish(self, type_: str, summary: str, data: dict[str, Any]) -> None:
        if self.bus is None:
            return
        try:
            from ..events import Event

            self.bus.publish(Event(type=type_, summary=summary, data=data))
        except Exception:
            pass

    # ------------------------------------------------------------------ CRUD
    def add(
        self,
        agent_id: str,
        name: str,
        prompt: str,
        *,
        every_seconds: int | None = None,
        at_time: str = "",
        enabled: bool = True,
    ) -> AgentRoutine:
        return self.store.add_routine(
            agent_id,
            name,
            prompt,
            every_seconds=every_seconds,
            at_time=at_time,
            enabled=enabled,
        )

    def list(self, *, enabled: bool | None = None) -> list[dict[str, Any]]:
        return [routine.to_dict() for routine in self.store.list_routines(enabled=enabled)]

    def set_enabled(self, routine_id: str, enabled: bool) -> bool:
        return self.store.set_routine_enabled(routine_id, enabled)

    def delete(self, routine_id: str) -> bool:
        return self.store.delete_routine(routine_id)

    # ------------------------------------------------------------------ execution
    def tick(self, now: float | None = None) -> list[dict[str, Any]]:
        """Run every due routine that is not already running. Returns launches."""
        launched: list[dict[str, Any]] = []
        for routine in self.store.due_routines(now):
            with self._lock:
                if routine.id in self._running:
                    continue
                self._running.add(routine.id)
            next_run = next_run_for(routine, now)
            self.store.mark_routine_run(routine.id, next_run=next_run)
            thread = threading.Thread(
                target=self._execute,
                args=(routine,),
                name=f"jarvis-routine-{routine.id}",
                daemon=True,
            )
            thread.start()
            launched.append(routine.to_dict())
        return launched

    def _execute(self, routine: AgentRoutine) -> None:
        try:
            result = self.runtime.run(routine.agent_id, routine.prompt)
            self._publish(
                "agent.routine.completed",
                f"Rutina completada: {routine.name}",
                {
                    "routine_id": routine.id,
                    "agent_id": routine.agent_id,
                    "status": result.get("status"),
                    "result": truncate(str(result.get("result") or ""), 500),
                },
            )
        except Exception as exc:
            self._publish(
                "agent.routine.failed",
                f"Rutina fallida: {routine.name}",
                {
                    "routine_id": routine.id,
                    "agent_id": routine.agent_id,
                    "error": f"{type(exc).__name__}: {exc}",
                },
            )
        finally:
            with self._lock:
                self._running.discard(routine.id)

    def run_now(self, routine_id: str) -> dict[str, Any]:
        routine = next(
            (item for item in self.store.list_routines() if item.id == routine_id),
            None,
        )
        if routine is None:
            raise KeyError(f"Rutina no encontrada: {routine_id}")
        return self.runtime.run(routine.agent_id, routine.prompt)

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="jarvis-agent-scheduler", daemon=True
        )
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                pass
            self._stop.wait(self.tick_seconds)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
