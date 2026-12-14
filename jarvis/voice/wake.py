"""Wake selection: Vosk exact KWS primary, optional openWakeWord fast path.

Wake architecture adapted from PersonalJarvis (Apache-2.0); see
THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..config import JarvisConfig
from ..logging_setup import get_logger
from .keywords import ExactWakeMatcher, normalize_text
from .vosk_wake import VoskKeywordDetector

log = get_logger("voice.wake")


class WakeDetector:
    """openWakeWord fast path (optional; model must be present)."""

    def __init__(self, config: JarvisConfig) -> None:
        self.config = config
        self.model = None
        self.error = ""
        self._buffer = np.zeros(0, dtype=np.int16)
        self._score = 0.0
        self._lock = threading.Lock()
        if not config.voice.openwakeword_enabled:
            self.error = "openWakeWord desactivado; Vosk KWS es la vía primaria"
            return
        from ..config import MODEL_DIR

        root = MODEL_DIR / "openwakeword"
        models = []
        for name in config.voice.wake_models:
            candidate = root / name
            if candidate.exists():
                models.append(str(candidate))
        if not models:
            self.error = f"No hay modelos de activación en {root}"
            return
        try:
            from openwakeword.model import Model

            melspec = root / "melspectrogram.onnx"
            embedding = root / "embedding_model.onnx"
            self.model = Model(
                wakeword_models=models,
                inference_framework="onnx",
                melspec_model_path=str(melspec) if melspec.exists() else "",
                embedding_model_path=str(embedding) if embedding.exists() else "",
            )
            log.info("openWakeWord cargado: %s", models)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            log.warning("openWakeWord no disponible: %s", self.error)

    @property
    def available(self) -> bool:
        return self.model is not None

    @property
    def last_score(self) -> float:
        return self._score

    def feed(self, audio: np.ndarray) -> float:
        if self.model is None:
            return 0.0
        chunk = np.asarray(audio, dtype=np.float32)
        int16 = np.clip(chunk, -1.0, 1.0)
        int16 = (int16 * 32767.0).astype(np.int16)
        with self._lock:
            self._buffer = np.concatenate([self._buffer, int16])
            peak = 0.0
            while len(self._buffer) >= 1280:
                frame = self._buffer[:1280]
                self._buffer = self._buffer[1280:]
                try:
                    scores = self.model.predict(frame)
                    for value in scores.values():
                        peak = max(peak, float(value))
                except Exception as exc:
                    log.debug("wake predict falló: %s", exc)
            if peak:
                self._score = peak
            return peak

    def reset(self) -> None:
        with self._lock:
            self._buffer = np.zeros(0, dtype=np.int16)
            if self.model is not None:
                try:
                    self.model.reset()
                except Exception:
                    pass

    def status(self) -> dict[str, Any]:
        return {
            "engine": "openwakeword",
            "available": self.available,
            "models": self.config.voice.wake_models,
            "threshold": self.config.voice.wake_threshold,
            "last_score": round(self._score, 4),
            "error": self.error,
        }


@dataclass(slots=True)
class WakeEvent:
    source: str
    score: float
    transcript: str = ""
    remainder: str = ""
    latency_ms: int = 0
    segment_ms: int = 0
    segment_ended_at: float = 0.0


class HybridWake:
    """openWakeWord (fast) + Vosk grammar (exact, lightweight).

    Whisper is no longer used while idle. If Vosk is unavailable and the user
    explicitly selects the legacy engine, the old tiny-Whisper fallback still
    exists as an escape hatch.
    """

    def __init__(self, config: JarvisConfig, stt: Any = None) -> None:
        self.config = config
        self.stt = stt
        self.detector = WakeDetector(config)
        self.vosk: VoskKeywordDetector | None = None
        if config.voice.exact_keyword_fallback and config.voice.exact_keyword_engine in {"auto", "vosk"}:
            self.vosk = VoskKeywordDetector(config)
        self.matcher = ExactWakeMatcher()
        self.last_transcript = ""
        self.last_source = ""

    def check_oww(self, audio: np.ndarray) -> WakeEvent | None:
        score = self.detector.feed(audio)
        if score >= self.config.voice.wake_threshold:
            self.last_source = "openwakeword"
            self.detector.reset()
            return WakeEvent(
                source="openwakeword",
                score=score,
                segment_ended_at=time.time(),
            )
        return None

    def check_keyword(self, audio: np.ndarray) -> WakeEvent | None:
        if not self.config.voice.exact_keyword_fallback:
            return None
        if self.vosk is not None and self.vosk.available:
            result = self.vosk.detect(audio)
            if not result.wake:
                return None
            free_matched = bool(result.free_text) and self.matcher.match(result.free_text)[0]
            self.last_transcript = result.free_text if free_matched else self.config.wake_word
            self.last_source = "vosk_kws"
            return WakeEvent(
                source="vosk_kws",
                score=0.0,
                transcript=self.last_transcript,
                remainder=result.remainder,
                latency_ms=int(result.latency_ms),
                segment_ended_at=time.time(),
            )
        # Legacy escape hatch only when Vosk is not installed/available.
        if (
            self.config.voice.exact_keyword_engine in {"auto", "whisper"}
            and self.stt is not None
        ):
            result = self.stt.transcribe(
                audio,
                model_size="tiny",
                initial_prompt="Jarvis.",
                beam_size=1,
            )
            if not result.text:
                return None
            self.last_transcript = result.text
            matched, token, remainder = self.matcher.match(result.text)
            if not matched:
                return None
            self.last_source = "keyword_stt"
            return WakeEvent(
                source="keyword_stt",
                score=0.0,
                transcript=result.text,
                remainder=remainder,
                latency_ms=int(result.latency_ms),
                segment_ended_at=time.time(),
            )
        return None

    def status(self) -> dict[str, Any]:
        return {
            **self.detector.status(),
            "last_transcript": self.last_transcript,
            "last_source": self.last_source,
            "exact_keyword_fallback": self.config.voice.exact_keyword_fallback,
            "exact_keyword_engine": self.config.voice.exact_keyword_engine,
            "vosk": self.vosk.status() if self.vosk else {"available": False},
        }
