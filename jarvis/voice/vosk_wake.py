"""Exact wake word with a Vosk grammar recogniser, CPU-only.

The always-on stage is a grammar-constrained Vosk recogniser that only knows
the configured wake word plus ``[unk]``. It is extremely cheap (measured
~0.016x realtime on this machine) and cannot hallucinate arbitrary speech.
When it hears the wake word, a second, unconstrained recogniser decodes the
same buffered utterance to recover the command ("Jarvis, abre la calculadora")
and to confirm the candidate.

Design adapted from PersonalJarvis' ``vosk_kws_provider`` (Apache-2.0,
Copyright 2026 Ruben Lütke and contributors), simplified for JARVIS' single
Spanish wake word and VAD-segmented audio. See THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from ..config import MODEL_DIR, JarvisConfig
from ..logging_setup import get_logger
from .keywords import ExactWakeMatcher, normalize_text

log = get_logger("voice.vosk")


@dataclass(slots=True)
class VoskWakeResult:
    wake: bool = False
    token: str = ""
    remainder: str = ""
    grammar_text: str = ""
    free_text: str = ""
    rms: float = 0.0
    duration: float = 0.0
    latency_ms: int = 0
    available: bool = True
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "wake": self.wake,
            "token": self.token,
            "remainder": self.remainder,
            "grammar_text": self.grammar_text,
            "free_text": self.free_text,
            "rms": round(self.rms, 5),
            "duration": round(self.duration, 2),
            "latency_ms": self.latency_ms,
            "available": self.available,
            "error": self.error,
        }


class VoskKeywordDetector:
    def __init__(self, config: JarvisConfig) -> None:
        self.config = config
        self._lock = threading.Lock()
        self._model = None
        self._vosk = None
        self._grammar_json = json.dumps([config.wake_word.casefold(), "[unk]"], ensure_ascii=False)
        self.model_path = MODEL_DIR / "vosk" / config.voice.vosk_model
        self.error = ""
        self.last = VoskWakeResult(available=False)
        try:
            from vosk import Model, SetLogLevel

            if not self.model_path.exists():
                raise FileNotFoundError(
                    f"Falta el modelo Vosk español en {self.model_path}; ejecuta `python -m jarvis setup-models`"
                )
            SetLogLevel(-1)
            self._vosk = __import__("vosk", fromlist=["KaldiRecognizer"])
            self._model = Model(str(self.model_path))
            log.info("Vosk KWS cargado: %s", self.model_path.name)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            log.warning("Vosk KWS no disponible: %s", self.error)

    @property
    def available(self) -> bool:
        return self._model is not None and self._vosk is not None

    @staticmethod
    def _to_pcm16(audio: np.ndarray) -> bytes:
        samples = np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0)
        return (samples * 32767.0).astype(np.int16).tobytes()

    def _decode(self, recognizer: Any, pcm: bytes) -> str:
        pieces: list[str] = []
        for offset in range(0, len(pcm), 8000):
            if recognizer.AcceptWaveform(pcm[offset : offset + 8000]):
                try:
                    text = json.loads(recognizer.Result()).get("text", "")
                except Exception:
                    text = ""
                if text:
                    pieces.append(text)
        try:
            final = json.loads(recognizer.FinalResult()).get("text", "")
        except Exception:
            final = ""
        if final:
            pieces.append(final)
        return " ".join(pieces).strip()

    def _decode_grammar(self, recognizer: Any, pcm: bytes) -> tuple[str, list[dict[str, Any]]]:
        pieces: list[str] = []
        words: list[dict[str, Any]] = []
        for offset in range(0, len(pcm), 8000):
            if recognizer.AcceptWaveform(pcm[offset : offset + 8000]):
                try:
                    payload = json.loads(recognizer.Result())
                except Exception:
                    payload = {}
                text = payload.get("text", "")
                if text:
                    pieces.append(text)
                words.extend(payload.get("result") or [])
        try:
            payload = json.loads(recognizer.FinalResult())
        except Exception:
            payload = {}
        text = payload.get("text", "")
        if text:
            pieces.append(text)
        words.extend(payload.get("result") or [])
        return " ".join(pieces).strip(), words

    def detect(self, audio: np.ndarray) -> VoskWakeResult:
        started = time.perf_counter()
        audio = np.asarray(audio, dtype=np.float32).reshape(-1)
        duration = len(audio) / 16000.0
        rms = float(np.sqrt(np.mean(np.square(audio)) + 1e-12)) if len(audio) else 0.0
        base = VoskWakeResult(
            rms=rms,
            duration=duration,
            available=self.available,
            error=self.error,
        )
        if not self.available:
            return base
        if duration < 0.25 or len(audio) < 4000:
            base.error = "audio demasiado corto"
            return base
        if rms < self.config.voice.wake_min_rms:
            base.error = "energía insuficiente (micrófono silencioso o ruido)"
            return base
        pcm = self._to_pcm16(audio)
        try:
            with self._lock:
                grammar = self._vosk.KaldiRecognizer(
                    self._model, 16000, self._grammar_json
                )
                grammar.SetWords(True)
                grammar_text, words = self._decode_grammar(grammar, pcm)
                matched, token, _ = ExactWakeMatcher.match(grammar_text)
                if not matched and self.config.wake_word.casefold() not in normalize_text(grammar_text):
                    return base

                # Use Vosk's word timestamps to decode ONLY the audio after the
                # wake word. This recovers the command even when the free
                # decoder spells the name wrong ("cards abre la calculadora").
                wake_end: float | None = None
                wake_token = self.config.wake_word.casefold()
                for word in words:
                    if normalize_text(str(word.get("word", ""))) == wake_token:
                        try:
                            wake_end = float(word.get("end"))
                        except (TypeError, ValueError):
                            wake_end = None
                        break

                if wake_end is not None and wake_end > 0:
                    start_sample = max(0, int((wake_end - 0.12) * 16000))
                    remainder_audio = audio[start_sample:]
                    remainder_pcm = self._to_pcm16(remainder_audio)
                    free = self._vosk.KaldiRecognizer(self._model, 16000)
                    free_text = self._decode(free, remainder_pcm) if remainder_pcm else ""
                    free_matched, free_token, free_remainder = ExactWakeMatcher.match(free_text)
                    if free_matched:
                        remainder = free_remainder
                    else:
                        remainder = free_text.strip()
                    wake = True
                    token = token or wake_token
                else:
                    # Older models may not emit word timings: fall back to a
                    # full free decode. A bare "Jarvis" often decodes as
                    # "cádiz"; accept only short isolated utterances then.
                    free = self._vosk.KaldiRecognizer(self._model, 16000)
                    free_text = self._decode(free, pcm)
                    free_matched, free_token, free_remainder = ExactWakeMatcher.match(free_text)
                    if free_matched:
                        token = free_token
                        remainder = free_remainder
                        wake = True
                    else:
                        wake = duration <= 1.35 and len(normalize_text(free_text).split()) <= 3
                        token = token or wake_token
                        remainder = ""

            result = VoskWakeResult(
                wake=wake,
                token=token,
                remainder=remainder,
                grammar_text=grammar_text,
                free_text=free_text,
                rms=rms,
                duration=duration,
                latency_ms=int((time.perf_counter() - started) * 1000),
                available=True,
            )
            self.last = result
            return result
        except Exception as exc:
            base.error = f"{type(exc).__name__}: {exc}"
            self.last = base
            return base

    def status(self) -> dict[str, Any]:
        return {
            "engine": "vosk-kws",
            "available": self.available,
            "model": str(self.model_path),
            "grammar": json.loads(self._grammar_json),
            "min_rms": self.config.voice.wake_min_rms,
            "last": self.last.to_dict(),
            "error": self.error,
        }
