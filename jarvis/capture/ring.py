from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from ..models import FrameMeta
from ..util import dhash64, hamming64


class FrameBuffer:
    def __init__(self, per_monitor: int = 8) -> None:
        self.per_monitor = per_monitor
        self._frames: dict[int, deque[FrameMeta]] = {}
        self._lock = threading.Lock()

    def add(self, frame: FrameMeta) -> None:
        with self._lock:
            buffer = self._frames.setdefault(frame.monitor_index, deque(maxlen=self.per_monitor))
            buffer.append(frame)

    def latest(self, monitor_index: int) -> FrameMeta | None:
        with self._lock:
            buffer = self._frames.get(monitor_index)
            return buffer[-1] if buffer else None

    def latest_any(self) -> FrameMeta | None:
        with self._lock:
            latest = None
            for buffer in self._frames.values():
                if buffer and (latest is None or buffer[-1].ts > latest.ts):
                    latest = buffer[-1]
            return latest

    def all_latest(self) -> list[FrameMeta]:
        with self._lock:
            return [buffer[-1] for buffer in self._frames.values() if buffer]

    def get(self, frame_id: str) -> FrameMeta | None:
        with self._lock:
            for buffer in self._frames.values():
                for frame in reversed(buffer):
                    if frame.id == frame_id:
                        return frame
        return None

    def clear(self) -> None:
        with self._lock:
            self._frames.clear()


@dataclass(slots=True)
class ChangeResult:
    score: float
    hash_distance: int
    changed: bool
    keyframe: bool
    initial: bool


class ChangeDetector:
    def __init__(self, threshold: float = 0.012, cooldown: float = 1.2, keyframe_interval: float = 15.0) -> None:
        self.threshold = threshold
        self.cooldown = cooldown
        self.keyframe_interval = keyframe_interval
        self._state: dict[int, dict[str, Any]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _gray(image: np.ndarray) -> np.ndarray:
        gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
        return cv2.resize(gray, (64, 36), interpolation=cv2.INTER_AREA)

    def reset(self) -> None:
        with self._lock:
            self._state.clear()

    def observe(self, monitor_index: int, image: np.ndarray, ts: float | None = None) -> ChangeResult:
        ts = ts or time.time()
        small = self._gray(image)
        digest = dhash64(image)
        with self._lock:
            state = self._state.get(monitor_index)
            if state is None:
                self._state[monitor_index] = {
                    "gray": small,
                    "hash": digest,
                    "last_emit": ts,
                    "last_keyframe": ts,
                }
                return ChangeResult(score=0.0, hash_distance=0, changed=True, keyframe=True, initial=True)

            score = float(np.mean(np.abs(small.astype(np.float32) - state["gray"].astype(np.float32))) / 255.0)
            distance = hamming64(digest, int(state["hash"]))
            significant = score >= self.threshold or distance >= 12
            keyframe_due = ts - float(state["last_keyframe"]) >= self.keyframe_interval
            emitting = False
            keyframe = False
            if significant and ts - float(state["last_emit"]) >= self.cooldown:
                emitting = True
                state["last_emit"] = ts
            if keyframe_due and ts - float(state["last_keyframe"]) >= self.keyframe_interval:
                keyframe = True
                emitting = True
                state["last_keyframe"] = ts
                state["last_emit"] = ts
            if emitting:
                state["gray"] = small
                state["hash"] = digest
            return ChangeResult(
                score=score,
                hash_distance=distance,
                changed=significant,
                keyframe=keyframe,
                initial=False,
            )
