"""Smooth, real-time mouse control for Windows.

Why not ``SetCursorPos``? It teleports the pointer, ignores easing and is easy
to detect as synthetic. This module drives the pointer with ``SendInput`` using
absolute virtual-desktop coordinates, which:

* works across monitors with negative origins;
* bypasses pointer acceleration, so the visual path matches the computed path;
* lets the caller emit a 60-120 Hz trajectory instead of one jump.

The controller is opt-in (``enabled``) and stops if the user grabs the mouse
while an autonomous move is in progress.
"""

from __future__ import annotations

import math
import random
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79


class MouseDisabled(RuntimeError):
    pass


class MouseBackend(Protocol):
    def position(self) -> tuple[int, int]: ...
    def screen_bounds(self) -> tuple[int, int, int, int]: ...
    def move_abs(self, x: int, y: int) -> None: ...
    def button(self, button: str, down: bool) -> None: ...
    def wheel(self, delta: int) -> None: ...


class Win32MouseBackend:
    """SendInput backend; all coordinates are logical virtual-desktop pixels."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._wintypes = wintypes

    def position(self) -> tuple[int, int]:
        point = self._wintypes.POINT()
        self._ctypes.windll.user32.GetCursorPos(self._ctypes.byref(point))
        return int(point.x), int(point.y)

    def screen_bounds(self) -> tuple[int, int, int, int]:
        user32 = self._ctypes.windll.user32
        x = int(user32.GetSystemMetrics(_SM_XVIRTUALSCREEN))
        y = int(user32.GetSystemMetrics(_SM_YVIRTUALSCREEN))
        width = int(user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN))
        height = int(user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN))
        if width <= 0 or height <= 0:
            width = int(user32.GetSystemMetrics(0)) or 1920
            height = int(user32.GetSystemMetrics(1)) or 1080
            x, y = 0, 0
        return x, y, width, height

    def _send(self, dx: int, dy: int, flags: int, data: int = 0) -> None:
        # Reuse the project's correctly-sized INPUT structures. Importing here
        # keeps the module importable on non-Windows machines.
        from .automation.actions import INPUT, MOUSEINPUT, _send_inputs

        mi = MOUSEINPUT(int(dx), int(dy), int(data), int(flags), 0, None)
        item = INPUT()
        item.type = 0
        item.mi = mi
        _send_inputs([item])

    def move_abs(self, x: int, y: int) -> None:
        vx, vy, width, height = self.screen_bounds()
        nx = int(round((int(x) - vx) * 65535 / max(1, width - 1)))
        ny = int(round((int(y) - vy) * 65535 / max(1, height - 1)))
        nx = max(0, min(65535, nx))
        ny = max(0, min(65535, ny))
        self._send(
            nx,
            ny,
            MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
        )

    def button(self, button: str, down: bool) -> None:
        flags = {
            ("left", True): MOUSEEVENTF_LEFTDOWN,
            ("left", False): MOUSEEVENTF_LEFTUP,
            ("right", True): MOUSEEVENTF_RIGHTDOWN,
            ("right", False): MOUSEEVENTF_RIGHTUP,
            ("middle", True): MOUSEEVENTF_MIDDLEDOWN,
            ("middle", False): MOUSEEVENTF_MIDDLEUP,
        }.get((button, down))
        if flags:
            self._send(0, 0, flags)

    def wheel(self, delta: int) -> None:
        self._send(0, 0, MOUSEEVENTF_WHEEL, int(delta))


@dataclass(slots=True)
class MouseStatus:
    enabled: bool
    x: int
    y: int
    bounds: tuple[int, int, int, int]
    moving: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "x": self.x,
            "y": self.y,
            "bounds": {
                "x": self.bounds[0],
                "y": self.bounds[1],
                "width": self.bounds[2],
                "height": self.bounds[3],
            },
            "moving": self.moving,
        }


class MouseController:
    def __init__(self, backend: MouseBackend | None = None, *, enabled: bool = False) -> None:
        self.backend = backend or Win32MouseBackend()
        self._enabled = bool(enabled)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_target = (0, 0)

    # ------------------------------------------------------------------ state
    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        self._enabled = bool(enabled)
        if not enabled:
            self.stop()
        return self.status()

    def status(self) -> dict[str, Any]:
        try:
            x, y = self.backend.position()
            bounds = self.backend.screen_bounds()
        except Exception:
            x = y = 0
            bounds = (0, 0, 0, 0)
        return MouseStatus(
            enabled=self._enabled,
            x=x,
            y=y,
            bounds=bounds,
            moving=bool(self._thread and self._thread.is_alive()),
        ).to_dict()

    def _ensure(self) -> None:
        if not self._enabled:
            raise MouseDisabled("El control de ratón está desactivado")

    def _clamp(self, x: int, y: int) -> tuple[int, int]:
        vx, vy, width, height = self.backend.screen_bounds()
        return (
            max(vx, min(vx + max(0, width - 1), int(x))),
            max(vy, min(vy + max(0, height - 1), int(y))),
        )

    # ------------------------------------------------------------------ motion
    @staticmethod
    def _ease(t: float) -> float:
        t = max(0.0, min(1.0, t))
        return t * t * (3.0 - 2.0 * t)

    def _duration(self, start: tuple[int, int], end: tuple[int, int]) -> float:
        distance = math.hypot(end[0] - start[0], end[1] - start[1])
        return min(0.9, max(0.12, distance / 1900.0))

    def _path(
        self,
        start: tuple[int, int],
        end: tuple[int, int],
        duration: float,
        *,
        human: bool,
        steps: int | None = None,
    ) -> list[tuple[int, int]]:
        distance = math.hypot(end[0] - start[0], end[1] - start[1])
        if distance < 1.0:
            return [end]
        count = steps or max(8, min(180, int(duration * 120)))
        # A gentle cubic Bezier with a small perpendicular bow avoids the
        # "ruler-straight" look of linear interpolation.
        bow = min(70.0, distance * 0.12)
        if human:
            bow *= random.uniform(0.6, 1.15)
        nx = -(end[1] - start[1]) / max(1e-6, distance)
        ny = (end[0] - start[0]) / max(1e-6, distance)
        c1 = (
            start[0] + (end[0] - start[0]) * 0.3 + nx * bow,
            start[1] + (end[1] - start[1]) * 0.3 + ny * bow,
        )
        c2 = (
            start[0] + (end[0] - start[0]) * 0.7 + nx * bow * 0.5,
            start[1] + (end[1] - start[1]) * 0.7 + ny * bow * 0.5,
        )
        points: list[tuple[int, int]] = []
        for index in range(1, count + 1):
            t = self._ease(index / count)
            inv = 1.0 - t
            x = inv**3 * start[0] + 3 * inv**2 * t * c1[0] + 3 * inv * t**2 * c2[0] + t**3 * end[0]
            y = inv**3 * start[1] + 3 * inv**2 * t * c1[1] + 3 * inv * t**2 * c2[1] + t**3 * end[1]
            if human and index < count:
                x += random.uniform(-0.8, 0.8)
                y += random.uniform(-0.8, 0.8)
            points.append(self._clamp(int(round(x)), int(round(y))))
        points[-1] = end
        return points

    def move_to(
        self,
        x: int,
        y: int,
        duration: float | None = None,
        *,
        human: bool = True,
        respect_user: bool = True,
        block: bool = True,
    ) -> dict[str, Any]:
        self._ensure()
        start = self.backend.position()
        end = self._clamp(int(x), int(y))
        duration = self._duration(start, end) if duration is None else max(0.02, float(duration))
        points = self._path(start, end, duration, human=human)
        self._last_target = end
        self._stop.clear()

        def run() -> None:
            started = time.perf_counter()
            for index, point in enumerate(points):
                if self._stop.is_set():
                    return
                target_time = started + duration * (index + 1) / len(points)
                self.backend.move_abs(*point)
                now = time.perf_counter()
                if target_time > now:
                    time.sleep(target_time - now)
                if respect_user and index > 2:
                    actual = self.backend.position()
                    if math.hypot(actual[0] - point[0], actual[1] - point[1]) > 45:
                        # Someone grabbed the mouse; do not fight them.
                        self._stop.set()
                        return

        if block:
            run()
            return {"ok": True, "x": end[0], "y": end[1], "points": len(points), "duration": round(duration, 3)}
        if self._thread and self._thread.is_alive():
            self._stop.set()
            self._thread.join(timeout=0.5)
        self._thread = threading.Thread(target=run, name="jarvis-mouse-move", daemon=True)
        self._thread.start()
        return {"ok": True, "x": end[0], "y": end[1], "points": len(points), "duration": round(duration, 3), "async": True}

    def move_rel(self, dx: int, dy: int, duration: float | None = None, **kwargs: Any) -> dict[str, Any]:
        x, y = self.backend.position()
        return self.move_to(x + int(dx), y + int(dy), duration, **kwargs)

    def click(
        self,
        x: int | None = None,
        y: int | None = None,
        *,
        button: str = "left",
        clicks: int = 1,
        interval: float = 0.12,
    ) -> dict[str, Any]:
        self._ensure()
        if x is not None and y is not None:
            self.move_to(x, y, human=True, respect_user=False)
        for index in range(max(1, int(clicks))):
            self.backend.button(button, True)
            time.sleep(0.03)
            self.backend.button(button, False)
            if index + 1 < clicks:
                time.sleep(max(0.03, interval))
        px, py = self.backend.position()
        return {"ok": True, "x": px, "y": py, "button": button, "clicks": max(1, int(clicks))}

    def drag(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        *,
        button: str = "left",
        duration: float | None = None,
    ) -> dict[str, Any]:
        self._ensure()
        self.move_to(x1, y1, human=True, respect_user=False)
        self.backend.button(button, True)
        try:
            time.sleep(0.08)
            self.move_to(x2, y2, duration, human=True, respect_user=False)
        finally:
            self.backend.button(button, False)
        return {"ok": True, "from": [x1, y1], "to": [x2, y2], "button": button}

    def scroll(self, delta: int) -> dict[str, Any]:
        self._ensure()
        self.backend.wheel(int(delta))
        return {"ok": True, "delta": int(delta)}

    def follow(
        self,
        target: Callable[[], tuple[int, int] | None],
        *,
        seconds: float = 5.0,
        hz: float = 60.0,
        max_step: int = 18,
    ) -> dict[str, Any]:
        """Track a moving target in real time, one small correction per tick."""
        self._ensure()
        self._stop.clear()
        started = time.perf_counter()
        steps = 0
        interval = 1.0 / max(5.0, min(float(hz), 120.0))
        while not self._stop.is_set() and time.perf_counter() - started < seconds:
            try:
                point = target()
            except Exception:
                point = None
            if point is not None:
                tx, ty = self._clamp(int(point[0]), int(point[1]))
                cx, cy = self.backend.position()
                dx, dy = tx - cx, ty - cy
                distance = math.hypot(dx, dy)
                if distance > 1:
                    scale = min(1.0, max_step / distance)
                    self.backend.move_abs(
                        int(round(cx + dx * scale)),
                        int(round(cy + dy * scale)),
                    )
                    steps += 1
            time.sleep(interval)
        return {"ok": True, "steps": steps, "seconds": round(time.perf_counter() - started, 2)}

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=0.6)
        self._thread = None
        return self.status()
