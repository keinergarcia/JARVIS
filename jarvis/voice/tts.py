from __future__ import annotations

import io
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..config import MODEL_DIR, JarvisConfig
from ..logging_setup import get_logger
from ..util import split_sentences, strip_markdown_for_speech
from .audio import AudioPlayer

log = get_logger("voice.tts")


@dataclass(slots=True)
class TTSResult:
    text: str = ""
    wav_bytes: bytes = b""
    duration: float = 0.0
    latency_ms: int = 0
    voice: str = ""
    error: str = ""
    available: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "duration": round(self.duration, 2),
            "latency_ms": self.latency_ms,
            "voice": self.voice,
            "error": self.error,
            "available": self.available,
        }


class PiperTTS:
    def __init__(self, config: JarvisConfig) -> None:
        self.config = config
        self._voice = None
        self._lock = threading.Lock()
        self._error = ""
        self._player = OfflinePlayer()

    def _voice_path(self) -> Path:
        return MODEL_DIR / "piper" / f"{self.config.voice.tts_voice}.onnx"

    def _ensure_loaded(self) -> bool:
        if self._voice is not None:
            return True
        path = self._voice_path()
        if not path.exists():
            self._error = f"Falta la voz Piper: {path}"
            return False
        try:
            try:
                from piper_tts import PiperVoice
            except ImportError:
                from piper import PiperVoice

            self._voice = PiperVoice.load(str(path))
            log.info("Piper cargado bajo demanda: %s", path.name)
            return True
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
            log.warning("Piper no disponible: %s", self._error)
            return False

    @property
    def available(self) -> bool:
        return self._voice_path().exists()

    def synthesize(self, text: str) -> TTSResult:
        started = time.perf_counter()
        text = strip_markdown_for_speech(text)
        if not text:
            return TTSResult(error="texto vacío", available=False)
        if not self._ensure_loaded() or self._voice is None:
            return TTSResult(text=text, error=self._error or "Piper no disponible", available=False)
        try:
            with self._lock:
                buffer = io.BytesIO()
                with wave.open(buffer, "wb") as wf:
                    self._voice.synthesize_wav(text, wf)
                data = buffer.getvalue()
            with wave.open(io.BytesIO(data), "rb") as wf:
                duration = wf.getnframes() / max(1, wf.getframerate())
            return TTSResult(
                text=text,
                wav_bytes=data,
                duration=duration,
                latency_ms=int((time.perf_counter() - started) * 1000),
                voice=self.config.voice.tts_voice,
            )
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
            return TTSResult(text=text, error=self._error, available=False)

    def speak(
        self,
        text: str,
        *,
        player: AudioPlayer | None = None,
        stop_event: threading.Event | None = None,
        on_sentence: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        player = player or self._player
        stop_event = stop_event or threading.Event()
        started = time.perf_counter()
        sentences = split_sentences(text, max_chars=260)
        spoken: list[str] = []
        first_synth_at: float | None = None
        first_audio_at: float | None = None
        synth_total_ms = 0
        playback_ms = 0

        def _mark_first_audio() -> None:
            nonlocal first_audio_at
            if first_audio_at is None:
                first_audio_at = time.perf_counter()

        for sentence in sentences:
            if stop_event.is_set():
                break
            result = self.synthesize(sentence)
            synth_total_ms += max(0, int(result.latency_ms))
            if first_synth_at is None:
                first_synth_at = time.perf_counter()
            if not result.available or not result.wav_bytes:
                return {
                    "ok": False,
                    "spoken": " ".join(spoken),
                    "error": result.error,
                    "latency_ms": int((time.perf_counter() - started) * 1000),
                    "first_synth_ms": (
                        int((first_synth_at - started) * 1000) if first_synth_at else None
                    ),
                    "first_audio_ms": (
                        int((first_audio_at - started) * 1000) if first_audio_at else None
                    ),
                    "synth_total_ms": synth_total_ms,
                    "playback_ms": playback_ms,
                }
            if on_sentence:
                on_sentence(sentence)
            completed = player.play_wav_bytes(
                result.wav_bytes,
                volume=self.config.voice.tts_volume,
                stop_event=stop_event,
                on_first_audio=_mark_first_audio,
            )
            playback_ms += max(0, int(result.duration * 1000))
            spoken.append(sentence)
            if not completed or stop_event.is_set():
                break
        return {
            "ok": bool(spoken),
            "spoken": " ".join(spoken),
            "error": "" if spoken else "no se reprodujo audio",
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "first_synth_ms": (
                int((first_synth_at - started) * 1000) if first_synth_at else None
            ),
            "first_audio_ms": (
                int((first_audio_at - started) * 1000) if first_audio_at else None
            ),
            "synth_total_ms": synth_total_ms,
            "playback_ms": playback_ms,
        }

    def status(self) -> dict[str, Any]:
        return {
            "engine": "piper",
            "voice": self.config.voice.tts_voice,
            "available": self.available,
            "loaded": self._voice is not None,
            "path": str(self._voice_path()),
            "error": self._error,
        }


class OfflinePlayer:
    """Minimal player used when TTS is invoked outside the voice manager."""

    def play_wav_bytes(
        self,
        data: bytes,
        *,
        volume: float = 1.0,
        stop_event: Any = None,
        on_first_audio: Callable[[], None] | None = None,
    ) -> bool:
        import sounddevice as sd

        try:
            with wave.open(io.BytesIO(data), "rb") as wf:
                rate = wf.getframerate()
                raw = wf.readframes(wf.getnframes())
            import numpy as np

            audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            sd.play(np.clip(audio * volume, -1, 1), rate)
            if on_first_audio is not None:
                try:
                    on_first_audio()
                except Exception:
                    pass
            sd.wait()
            return True
        except Exception as exc:
            log.warning("reproducción offline falló: %s", exc)
            return False
