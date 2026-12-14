from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from ..config import MODEL_DIR
from ..logging_setup import get_logger

log = get_logger("voice.vad")


@dataclass(slots=True)
class SpeechSegment:
    audio: np.ndarray
    duration: float
    started_at: float
    ended_at: float
    forced: bool = False
    peak_probability: float = 0.0
    endpoint_ms: int = 0
    voiced_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "duration": round(self.duration, 2),
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "forced": self.forced,
            "peak_probability": round(self.peak_probability, 3),
            "endpoint_ms": self.endpoint_ms,
            "voiced_ms": self.voiced_ms,
        }


class SileroVAD:
    """Silero VAD on ONNX Runtime, without torch.

    The wrapper follows the official Silero ONNX contract: a 64-sample context
    is prepended to every 512-sample frame, and the recurrent state is carried
    across frames. It supports both common exports:

    - ``h``/``c`` inputs (state shape ``2 x 1 x 64``), used by the model that
      ships with openWakeWord;
    - a single ``state`` input (shape ``2 x 1 x 128``), used by Silero v6.

    Design adapted from PersonalJarvis' torch-free ``SileroVad`` (Apache-2.0,
    Copyright 2026 Ruben Lütke and contributors). See THIRD_PARTY_NOTICES.md.
    """

    def __init__(self, model_path: Path | str | None = None) -> None:
        self._lock = threading.Lock()
        self._session = None
        self._input_names: set[str] = set()
        self._input_seq = 512
        self._context_len = 64
        self._state_mode = ""
        self._state_dim = 64
        self._h: np.ndarray | None = None
        self._c: np.ndarray | None = None
        self._state: np.ndarray | None = None
        self._context = np.zeros((1, 64), dtype=np.float32)
        self._sr = np.array(16000, dtype=np.int64)
        self.model_path = ""
        self.error = ""
        try:
            import onnxruntime as ort

            candidates = [
                Path(model_path) if model_path else None,
                MODEL_DIR / "vad" / "silero_vad.onnx",
                MODEL_DIR / "openwakeword" / "silero_vad.onnx",
            ]
            path = next((item for item in candidates if item and item.exists()), None)
            if path is None:
                raise FileNotFoundError(
                    "No se encontró silero_vad.onnx; ejecuta `python -m jarvis setup-models`"
                )
            self.model_path = str(path)
            options = ort.SessionOptions()
            options.inter_op_num_threads = 1
            options.intra_op_num_threads = 1
            self._session = ort.InferenceSession(
                str(path),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
            inputs = {item.name: item for item in self._session.get_inputs()}
            self._input_names = set(inputs)
            seq = inputs["input"].shape[1]
            if isinstance(seq, int) and seq > 512:
                self._context_len = seq - 512
            self._context = np.zeros((1, self._context_len), dtype=np.float32)
            if "h" in inputs and "c" in inputs:
                self._state_mode = "hc"
                self._state_dim = int(inputs["h"].shape[-1])
                self._h = np.zeros((2, 1, self._state_dim), dtype=np.float32)
                self._c = np.zeros((2, 1, self._state_dim), dtype=np.float32)
            elif "state" in inputs:
                self._state_mode = "state"
                self._state_dim = int(inputs["state"].shape[-1])
                self._state = np.zeros((2, 1, self._state_dim), dtype=np.float32)
            else:
                raise RuntimeError(f"Modelo VAD sin estado reconocible: {sorted(self._input_names)}")
            log.info("Silero VAD ONNX cargado: %s (%s)", path.name, self._state_mode)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            log.warning("Silero VAD no disponible: %s", self.error)

    @property
    def available(self) -> bool:
        return self._session is not None

    def reset(self) -> None:
        with self._lock:
            self._context = np.zeros((1, self._context_len), dtype=np.float32)
            if self._state_mode == "hc":
                self._h = np.zeros((2, 1, self._state_dim), dtype=np.float32)
                self._c = np.zeros((2, 1, self._state_dim), dtype=np.float32)
            elif self._state_mode == "state":
                self._state = np.zeros((2, 1, self._state_dim), dtype=np.float32)

    def probability(self, chunk: np.ndarray) -> float:
        if self._session is None:
            return 0.0
        frame = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if len(frame) < 512:
            frame = np.pad(frame, (0, 512 - len(frame)))
        else:
            frame = frame[:512]
        try:
            with self._lock:
                feed = {
                    "input": np.concatenate([self._context, frame.reshape(1, -1)], axis=1),
                    "sr": self._sr,
                }
                if self._state_mode == "hc":
                    feed["h"] = self._h
                    feed["c"] = self._c
                else:
                    feed["state"] = self._state
                outputs = self._session.run(None, feed)
                names = [item.name for item in self._session.get_outputs()]
                values = dict(zip(names, outputs))
                if self._state_mode == "hc":
                    self._h = values.get("hn", self._h)
                    self._c = values.get("cn", self._c)
                else:
                    self._state = values.get("stateN", values.get("state", self._state))
                self._context = frame.reshape(1, -1)[:, -self._context_len :]
                return float(np.asarray(values[names[0]]).reshape(-1)[0])
        except Exception as exc:
            log.debug("VAD inference falló: %s", exc)
            return 0.0

    def status(self) -> dict[str, Any]:
        return {
            "engine": "silero-onnx",
            "available": self.available,
            "backend": "onnxruntime-cpu",
            "model": self.model_path,
            "state_mode": self._state_mode,
            "error": self.error,
            "torch": False,
        }


class SpeechSegmenter:
    """Streaming VAD segmenter with pre-roll and configurable silence cutoff."""

    def __init__(
        self,
        vad: SileroVAD,
        *,
        threshold: float = 0.5,
        start_frames: int = 2,
        silence_ms: int = 1200,
        max_seconds: float = 45.0,
        pre_roll_ms: int = 400,
        min_speech_ms: int = 220,
        energy_fallback: bool = True,
    ) -> None:
        self.vad = vad
        self.threshold = threshold
        self.start_frames = start_frames
        self.silence_windows = max(1, int(math.ceil(silence_ms / 32)))
        self.max_windows = max(4, int(max_seconds * 16000 / 512))
        self.pre_roll_windows = max(0, int(math.ceil(pre_roll_ms / 32)))
        self.min_speech_windows = max(1, int(math.ceil(min_speech_ms / 32)))
        self.energy_fallback = energy_fallback
        self._pending = np.zeros(0, dtype=np.float32)
        self._pre_roll: deque[np.ndarray] = deque(maxlen=self.pre_roll_windows)
        self._speech: list[np.ndarray] = []
        self._start_count = 0
        self._silence_count = 0
        self._in_speech = False
        self._started_at = 0.0
        self._peak = 0.0
        self._total_speech = 0
        self._voiced_windows = 0

    @property
    def in_speech(self) -> bool:
        return self._in_speech

    @property
    def speech_ms(self) -> int:
        # Solo ventanas con voz real: ni pre-roll ni silencio de cierre.
        return self._voiced_windows * 32

    def reset(self, *, reset_vad: bool = False) -> None:
        if reset_vad:
            self.vad.reset()
        self._pending = np.zeros(0, dtype=np.float32)
        self._pre_roll.clear()
        self._speech = []
        self._start_count = 0
        self._silence_count = 0
        self._in_speech = False
        self._started_at = 0.0
        self._peak = 0.0
        self._total_speech = 0
        self._voiced_windows = 0

    def _probability(self, window: np.ndarray) -> float:
        if self.vad.available:
            return self.vad.probability(window)
        if not self.energy_fallback:
            return 0.0
        rms = float(np.sqrt(np.mean(np.square(window))) + 1e-9)
        return 1.0 if rms > 0.012 else 0.0

    def feed(self, chunk: np.ndarray) -> list[SpeechSegment]:
        self._pending = np.concatenate([self._pending, np.asarray(chunk, dtype=np.float32)])
        segments: list[SpeechSegment] = []
        while len(self._pending) >= 512:
            window = self._pending[:512].copy()
            self._pending = self._pending[512:]
            probability = self._probability(window)
            self._peak = max(self._peak, probability)
            if not self._in_speech:
                if self.pre_roll_windows:
                    self._pre_roll.append(window)
                if probability >= self.threshold:
                    self._start_count += 1
                else:
                    self._start_count = 0
                if self._start_count >= self.start_frames:
                    self._in_speech = True
                    self._started_at = time.time()
                    self._speech = list(self._pre_roll)
                    self._total_speech = len(self._speech)
                    # Las ventanas que confirman el inicio sí son voz; el
                    # pre-roll anterior no debe contar para el barge-in.
                    self._voiced_windows = max(1, self._start_count)
                    self._silence_count = 0
                    self._pre_roll.clear()
                continue
            self._speech.append(window)
            self._total_speech += 1
            if probability >= self.threshold:
                self._silence_count = 0
                self._voiced_windows += 1
            else:
                self._silence_count += 1
            ended = self._silence_count >= self.silence_windows
            forced = len(self._speech) >= self.max_windows
            if ended or forced:
                speech = np.concatenate(self._speech) if self._speech else np.zeros(0, dtype=np.float32)
                if self._silence_count > 0:
                    speech = speech[: max(0, len(speech) - self._silence_count * 512)]
                duration = len(speech) / 16000.0
                if duration >= self.min_speech_windows * 512 / 16000.0:
                    segments.append(
                        SpeechSegment(
                            audio=np.ascontiguousarray(speech),
                            duration=duration,
                            started_at=self._started_at,
                            ended_at=time.time(),
                            forced=forced,
                            peak_probability=self._peak,
                            endpoint_ms=int(self._silence_count * 32),
                            voiced_ms=int(self._voiced_windows * 32),
                        )
                    )
                self._in_speech = False
                self._speech = []
                self._start_count = 0
                self._silence_count = 0
                self._peak = 0.0
                self._total_speech = 0
                self._voiced_windows = 0
        return segments


def create_segmenter(
    vad: SileroVAD,
    mode: str = "command",
    config: Any | None = None,
) -> SpeechSegmenter:
    voice = getattr(config, "voice", None) if config is not None else None
    threshold = float(getattr(voice, "vad_threshold", 0.5))
    if mode == "keyword":
        return SpeechSegmenter(
            vad,
            threshold=threshold,
            silence_ms=450,
            max_seconds=5.0,
            pre_roll_ms=500,
            min_speech_ms=120,
        )
    if mode == "barge":
        threshold = float(getattr(voice, "barge_in_threshold", 0.62))
        silence_ms = int(getattr(voice, "silence_ms", 1200))
        pre_roll_ms = int(getattr(voice, "pre_roll_ms", 400))
        max_seconds = float(getattr(voice, "max_utterance_seconds", 45.0))
        min_speech_ms = int(getattr(voice, "min_speech_ms", 220))
        return SpeechSegmenter(
            vad,
            threshold=threshold,
            silence_ms=silence_ms,
            max_seconds=max_seconds,
            pre_roll_ms=pre_roll_ms,
            min_speech_ms=min_speech_ms,
        )
    silence_ms = int(getattr(voice, "silence_ms", 1200))
    pre_roll_ms = int(getattr(voice, "pre_roll_ms", 400))
    max_seconds = float(getattr(voice, "max_utterance_seconds", 45.0))
    min_speech_ms = int(getattr(voice, "min_speech_ms", 220))
    return SpeechSegmenter(
        vad,
        threshold=threshold,
        silence_ms=silence_ms,
        max_seconds=max_seconds,
        pre_roll_ms=pre_roll_ms,
        min_speech_ms=min_speech_ms,
    )
