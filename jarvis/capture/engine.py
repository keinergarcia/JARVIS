from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import cv2
import numpy as np

from ..config import CaptureConfig, VisionConfig
from ..logging_setup import get_logger
from ..models import Monitor
from ..perception.windows import get_monitors
from ..util import resize_max

log = get_logger("capture")

FrameCallback = Callable[[Monitor, np.ndarray, float], None]
ErrorCallback = Callable[[str], None]


@dataclass(slots=True)
class MonitorCaptureState:
    index: int
    backend: str = ""
    frames: int = 0
    errors: int = 0
    last_frame_ts: float = 0.0
    last_error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "backend": self.backend,
            "frames": self.frames,
            "errors": self.errors,
            "last_frame_ts": self.last_frame_ts,
            "last_error": self.last_error,
        }


def _parse_dxgi_outputs() -> list[dict[str, Any]]:
    import dxcam

    text = dxcam.output_info()
    outputs: list[dict[str, Any]] = []
    pattern = re.compile(
        r"Device\[(?P<device>\d+)\] Output\[(?P<output>\d+)\]: "
        r"Res:\((?P<width>\d+), (?P<height>\d+)\) Rot:(?P<rotation>\d+) Primary:(?P<primary>True|False)"
    )
    for line in text.splitlines():
        match = pattern.search(line.strip())
        if match:
            outputs.append(
                {
                    "device_idx": int(match.group("device")),
                    "output_idx": int(match.group("output")),
                    "width": int(match.group("width")),
                    "height": int(match.group("height")),
                    "rotation": int(match.group("rotation")),
                    "primary": match.group("primary") == "True",
                }
            )
    return outputs


def _match_dxgi_output(monitor: Monitor) -> dict[str, Any]:
    outputs = _parse_dxgi_outputs()
    candidates = [
        output
        for output in outputs
        if output["width"] == monitor.width and output["height"] == monitor.height
    ]
    if not candidates:
        candidates = [
            output
            for output in outputs
            if output["rotation"] % 180 == 0
            and (output["width"], output["height"]) == (monitor.height, monitor.width)
        ]
    if not candidates and outputs:
        candidates = outputs
    if candidates:
        for output in candidates:
            if output["primary"] == monitor.primary:
                return output
        return candidates[0]
    return {"device_idx": 0, "output_idx": monitor.index, "width": monitor.width, "height": monitor.height}


class CaptureEngine:
    """Continuous screen capture with WGC primary and DXGI fallback.

    The engine only captures. Change detection, storage and
    OCR happen in the runtime callback, before any data leaves the process.
    """

    def __init__(
        self,
        config: VisionConfig,
        capture_config: CaptureConfig,
        on_frame: FrameCallback,
        on_error: ErrorCallback | None = None,
    ) -> None:
        self.config = config
        self.capture_config = capture_config
        self.fps = min(5.0, max(0.25, float(config.fps)))
        if float(config.fps) > self.fps:
            from ..logging_setup import get_logger

            get_logger("capture").warning(
                "vision.fps=%.1f limitado a %.1f para proteger CPU/GPU",
                float(config.fps),
                self.fps,
            )
        self.on_frame = on_frame
        self.on_error = on_error
        self._stop = threading.Event()
        self._threads: dict[int, threading.Thread] = {}
        self._states: dict[int, MonitorCaptureState] = {}
        self._lock = threading.Lock()
        self._running = False
        self._started_at = 0.0
        self._monitors: list[Monitor] = []
        self._log = log

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        if self._running:
            return
        self._monitors = self.selected_monitors()
        if not self._monitors:
            raise RuntimeError("No monitors available for capture")
        self._stop.clear()
        self._states = {monitor.index: MonitorCaptureState(index=monitor.index) for monitor in self._monitors}
        self._running = True
        self._started_at = time.time()
        for monitor in self._monitors:
            thread = threading.Thread(
                target=self._worker,
                args=(monitor,),
                name=f"jarvis-capture-{monitor.index}",
                daemon=True,
            )
            self._threads[monitor.index] = thread
            thread.start()
        self._log.info(
            "captura iniciada: %s monitor(es), backend=%s, fps=%.1f",
            len(self._monitors),
            self.config.capture_backend,
            self.fps,
        )

    def stop(self, timeout: float = 5.0) -> None:
        if not self._running:
            return
        self._stop.set()
        for thread in self._threads.values():
            thread.join(timeout=timeout)
        self._threads.clear()
        self._running = False
        self._log.info("captura detenida")

    def selected_monitors(self) -> list[Monitor]:
        monitors = get_monitors()
        if self.config.monitor_ids:
            wanted = set(self.config.monitor_ids)
            monitors = [monitor for monitor in monitors if monitor.index in wanted]
        return monitors

    def _worker(self, monitor: Monitor) -> None:
        backend = self.config.capture_backend
        if backend == "auto":
            try:
                self._run_wgc(monitor)
                return
            except Exception as exc:
                self._record_error(monitor.index, f"WGC: {type(exc).__name__}: {exc}")
                if self._stop.is_set():
                    return
                self._log.warning("WGC falló en monitor %s: %s. Probando DXGI.", monitor.index, exc)
                try:
                    self._run_dxgi(monitor)
                    return
                except Exception as dxgi_exc:
                    self._record_error(monitor.index, f"DXGI: {type(dxgi_exc).__name__}: {dxgi_exc}")
                    return
        if backend == "wgc":
            try:
                self._run_wgc(monitor)
            except Exception as exc:
                self._record_error(monitor.index, f"WGC: {type(exc).__name__}: {exc}")
            return
        try:
            self._run_dxgi(monitor)
        except Exception as exc:
            self._record_error(monitor.index, f"DXGI: {type(exc).__name__}: {exc}")

    def _run_wgc(self, monitor: Monitor) -> None:
        from windows_capture import WindowsCapture

        interval_ms = max(1, int(round(1000.0 / max(0.1, self.fps))))
        capture = WindowsCapture(
            cursor_capture=self.capture_config.cursor,
            draw_border=False,
            minimum_update_interval=interval_ms,
            monitor_index=monitor.index + 1,  # WGC wrapper is 1-based.
        )
        closed = threading.Event()
        first_frame = threading.Event()

        @capture.event
        def on_frame_arrived(frame: Any, control: Any) -> None:
            if self._stop.is_set():
                try:
                    control.stop()
                except Exception:
                    pass
                return
            try:
                buffer = getattr(frame, "frame_buffer", None)
                if buffer is None:
                    return
                image = np.asarray(buffer)
                if image.ndim != 3 or image.shape[2] != 4:
                    return
                rgb = cv2.cvtColor(image, cv2.COLOR_BGRA2RGB)
                first_frame.set()
                self._emit(monitor, rgb)
            except Exception as exc:
                self._record_error(monitor.index, f"WGC frame: {type(exc).__name__}: {exc}")

        @capture.event
        def on_closed() -> None:
            closed.set()

        control = capture.start_free_threaded()
        with self._lock:
            state = self._states.get(monitor.index)
            if state:
                state.backend = "wgc"
        try:
            while not self._stop.is_set() and not closed.is_set():
                time.sleep(0.1)
        finally:
            try:
                control.stop()
            except Exception:
                pass
            closed.wait(1.0)
        if not first_frame.is_set() and not self._stop.is_set():
            raise RuntimeError("WGC no entregó ningún fotograma")

    def _run_dxgi(self, monitor: Monitor) -> None:
        import dxcam

        output = _match_dxgi_output(monitor)
        camera = dxcam.create(
            device_idx=int(output.get("device_idx", 0)),
            output_idx=int(output.get("output_idx", monitor.index)),
            output_color="RGB",
        )
        if camera is None:
            raise RuntimeError("dxcam no pudo crear la cámara")
        with self._lock:
            state = self._states.get(monitor.index)
            if state:
                state.backend = "dxgi"
        interval = 1.0 / max(0.1, self.fps)
        next_at = time.monotonic()
        try:
            while not self._stop.is_set():
                try:
                    frame = camera.grab()
                except Exception as exc:
                    self._record_error(monitor.index, f"DXGI grab: {type(exc).__name__}: {exc}")
                    time.sleep(self.capture_config.error_backoff_seconds)
                    continue
                if frame is not None:
                    self._emit(monitor, frame)
                next_at += interval
                delay = next_at - time.monotonic()
                if delay < 0:
                    next_at = time.monotonic()
                    delay = 0.005
                self._stop.wait(delay)
        finally:
            try:
                release = getattr(camera, "release", None)
                if callable(release):
                    release()
            except Exception:
                pass
            del camera

    def _emit(self, monitor: Monitor, image: np.ndarray) -> None:
        ts = time.time()
        with self._lock:
            state = self._states.get(monitor.index)
            if state:
                state.frames += 1
                state.last_frame_ts = ts
        try:
            self.on_frame(monitor, image, ts)
        except Exception as exc:
            self._record_error(monitor.index, f"frame callback: {type(exc).__name__}: {exc}")

    def _record_error(self, monitor_index: int, message: str) -> None:
        with self._lock:
            state = self._states.get(monitor_index)
            if state:
                state.errors += 1
                state.last_error = message
        self._log.warning("monitor %s: %s", monitor_index, message)
        if self.on_error:
            try:
                self.on_error(message)
            except Exception:
                pass

    def capture_once(self, monitor_index: int) -> np.ndarray | None:
        """Grab a fresh frame when observation is paused, without storing it."""
        monitor = next((item for item in get_monitors() if item.index == monitor_index), None)
        if monitor is None:
            return None
        import dxcam

        output = _match_dxgi_output(monitor)
        camera = dxcam.create(
            device_idx=int(output.get("device_idx", 0)),
            output_idx=int(output.get("output_idx", monitor_index)),
            output_color="RGB",
        )
        if camera is None:
            return None
        try:
            for _ in range(8):
                frame = camera.grab()
                if frame is not None:
                    return frame
                time.sleep(0.06)
            return None
        finally:
            try:
                release = getattr(camera, "release", None)
                if callable(release):
                    release()
            except Exception:
                pass
            del camera

    def status(self) -> dict[str, Any]:
        with self._lock:
            states = [state.to_dict() for state in self._states.values()]
        return {
            "running": self._running,
            "backend_requested": self.config.capture_backend,
            "fps_requested": self.fps,
            "monitors": [monitor.to_dict() for monitor in (self._monitors or self.selected_monitors())],
            "states": states,
            "uptime_seconds": round(time.time() - self._started_at, 1) if self._running else 0.0,
            "paused": not self._running,
        }
