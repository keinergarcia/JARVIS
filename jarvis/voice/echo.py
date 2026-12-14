from __future__ import annotations

from collections import deque
from typing import Any

import numpy as np
from scipy.signal import resample_poly

TARGET_RATE = 16000


def _rms(values: np.ndarray) -> float:
    if len(values) == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(values))) + 1e-12)


class EchoGuard:
    """Cheap playback-aware echo detector.

    It does not perform full AEC. It compares the energy envelope of what the
    speakers are playing with the envelope captured by the microphone. When the
    microphone follows the playback envelope (with a small room delay) and is
    not much louder than it, the frame is treated as echo. A user speaking over
    JARVIS raises the level and/or decorrelates the envelope, which allows the
    barge-in detector to fire.

    This keeps the microphone open during TTS, which is required for real
    interruptions, without letting JARVIS trigger on its own voice.
    """

    def __init__(
        self,
        *,
        frame_ms: int = 20,
        history_ms: int = 2400,
        correlation_threshold: float = 0.55,
        energy_ratio: float = 1.8,
        min_rms: float = 0.003,
        max_lag_ms: int = 500,
    ) -> None:
        self.frame = max(1, int(TARGET_RATE * frame_ms / 1000))
        self.max_env = max(4, int(history_ms / frame_ms))
        self.correlation_threshold = float(correlation_threshold)
        self.energy_ratio = float(energy_ratio)
        self.min_rms = float(min_rms)
        self.max_lag = max(0, int(max_lag_ms / frame_ms))
        self._ref: deque[float] = deque(maxlen=self.max_env)
        self._mic: deque[float] = deque(maxlen=self.max_env)
        self._ref_pending = np.zeros(0, dtype=np.float32)
        self._mic_pending = np.zeros(0, dtype=np.float32)
        self._last_corr = 0.0
        self._last_lag = 0
        self._last_ref_rms = 0.0
        self._last_mic_rms = 0.0

    def reset(self) -> None:
        self._ref.clear()
        self._mic.clear()
        self._ref_pending = np.zeros(0, dtype=np.float32)
        self._mic_pending = np.zeros(0, dtype=np.float32)
        self._last_corr = 0.0
        self._last_lag = 0
        self._last_ref_rms = 0.0
        self._last_mic_rms = 0.0

    @staticmethod
    def _at_16k(pcm: np.ndarray, rate: int) -> np.ndarray:
        values = np.asarray(pcm, dtype=np.float32).reshape(-1)
        if rate != TARGET_RATE and len(values):
            values = resample_poly(values, TARGET_RATE, int(rate)).astype(np.float32)
        return values

    def _append(self, target: deque[float], pending: np.ndarray, values: np.ndarray) -> np.ndarray:
        pending = np.concatenate([pending, values])
        while len(pending) >= self.frame:
            block, pending = pending[: self.frame], pending[self.frame :]
            target.append(_rms(block))
        return pending

    def add_reference(self, pcm: np.ndarray, sample_rate: int) -> None:
        values = self._at_16k(pcm, sample_rate)
        if len(values):
            self._ref_pending = self._append(self._ref, self._ref_pending, values)

    def add_mic(self, pcm: np.ndarray, sample_rate: int = TARGET_RATE) -> None:
        values = self._at_16k(pcm, sample_rate)
        if len(values):
            self._mic_pending = self._append(self._mic, self._mic_pending, values)

    @staticmethod
    def _corr(a: np.ndarray, b: np.ndarray) -> float:
        a = a - float(np.mean(a))
        b = b - float(np.mean(b))
        denom = float(np.linalg.norm(a) * np.linalg.norm(b))
        if denom <= 1e-9:
            return 0.0
        return float(np.dot(a, b) / denom)

    def is_echo(self) -> bool:
        if len(self._mic) < 8 or len(self._ref) < 8:
            return False
        mic = np.asarray(self._mic, dtype=np.float32)
        ref = np.asarray(self._ref, dtype=np.float32)
        window = min(30, len(mic))
        mic_window = mic[-window:]
        mic_rms = float(np.mean(mic_window))
        self._last_mic_rms = mic_rms
        if mic_rms < self.min_rms:
            self._last_corr = 0.0
            return False
        best_corr = -1.0
        best_lag = 0
        best_ref_rms = 0.0
        for lag in range(0, min(self.max_lag, len(ref) - window) + 1):
            end = len(ref) - lag if lag else len(ref)
            start = end - window
            if start < 0:
                continue
            ref_window = ref[start:end]
            ref_rms = float(np.mean(ref_window))
            if ref_rms < self.min_rms:
                continue
            corr = self._corr(mic_window, ref_window)
            if corr > best_corr:
                best_corr = corr
                best_lag = lag
                best_ref_rms = ref_rms
        self._last_corr = max(0.0, best_corr)
        self._last_lag = best_lag
        self._last_ref_rms = best_ref_rms
        if best_corr < self.correlation_threshold:
            return False
        # A clearly louder microphone than the reference means a person is
        # speaking over the playback; do not suppress it as echo.
        if mic_rms > max(self.min_rms, best_ref_rms) * self.energy_ratio:
            return False
        return True

    def status(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "last_correlation": round(self._last_corr, 3),
            "last_lag_ms": self._last_lag * 20,
            "mic_rms": round(self._last_mic_rms, 5),
            "reference_rms": round(self._last_ref_rms, 5),
            "correlation_threshold": self.correlation_threshold,
            "energy_ratio": self.energy_ratio,
            "history_frames": len(self._ref),
        }
