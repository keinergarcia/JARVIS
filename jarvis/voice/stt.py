from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..config import MODEL_DIR, JarvisConfig
from ..logging_setup import get_logger

log = get_logger("voice.stt")


@dataclass(slots=True)
class STTResult:
    text: str = ""
    language: str = ""
    probability: float = 0.0
    duration: float = 0.0
    latency_ms: int = 0
    model: str = ""
    error: str = ""
    available: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "language": self.language,
            "probability": round(self.probability, 3),
            "duration": round(self.duration, 2),
            "latency_ms": self.latency_ms,
            "model": self.model,
            "error": self.error,
            "available": self.available,
        }


class WhisperSTT:
    """faster-whisper with local model paths, Spanish decoding and hotwords.

    The microphone path must never spend time downloading a model or probing
    the Hugging Face network. If the configured local model is missing, the
    tiny local model is used immediately and the status says so.
    """

    def __init__(self, config: JarvisConfig) -> None:
        self.config = config
        self._models: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._error = ""
        self._loaded_paths: dict[str, str] = {}
        self._last_used = 0.0

    @property
    def last_used(self) -> float:
        return self._last_used

    def idle_seconds(self) -> float:
        return max(0.0, time.time() - self._last_used) if self._last_used else 0.0

    def _local_model_dir(self, size: str):
        return MODEL_DIR / f"whisper-{size}"

    def _resolve_model(self, size: str) -> tuple[str, bool, str]:
        local = self._local_model_dir(size)
        if (local / "model.bin").exists():
            return str(local), True, size
        if size != "tiny":
            tiny = self._local_model_dir("tiny")
            if (tiny / "model.bin").exists():
                log.warning("Modelo STT %s no instalado; usando tiny local", size)
                return str(tiny), True, "tiny"
            log.warning("Modelo STT %s no instalado; usando caché tiny", size)
            size = "tiny"
        return size, False, size

    def _get_model(self, size: str) -> Any:
        with self._lock:
            if size in self._models:
                return self._models[size]
            from faster_whisper import WhisperModel

            model_ref, local_only, resolved = self._resolve_model(size)
            model = WhisperModel(
                model_ref,
                device=self.config.voice.stt_device,
                compute_type=self.config.voice.stt_compute_type,
                cpu_threads=max(1, self.config.voice.stt_cpu_threads),
                num_workers=1,
                download_root=str(MODEL_DIR / "whisper"),
                local_files_only=local_only,
            )
            self._models[resolved] = model
            self._loaded_paths[resolved] = model_ref
            return model

    @staticmethod
    def _prepare_audio(audio: np.ndarray) -> np.ndarray:
        pcm = np.asarray(audio, dtype=np.float32).reshape(-1)
        if len(pcm) == 0:
            return pcm
        pcm = pcm - float(np.mean(pcm))
        peak = float(np.max(np.abs(pcm)))
        if 0.002 < peak < 0.35:
            pcm = pcm * min(5.0, 0.82 / peak)
        return np.clip(pcm, -1.0, 1.0).astype(np.float32)

    def transcribe(
        self,
        audio: np.ndarray,
        *,
        model_size: str | None = None,
        language: str | None = None,
        initial_prompt: str | None = None,
        beam_size: int = 5,
    ) -> STTResult:
        started = time.perf_counter()
        self._last_used = time.time()
        size = model_size or self.config.voice.stt_model
        if audio is None or len(audio) < 1600:
            return STTResult(model=size, error="audio demasiado corto", available=False)
        audio = np.asarray(audio, dtype=np.float32).reshape(-1)
        rms = float(np.sqrt(np.mean(np.square(audio)) + 1e-12))
        peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
        if rms < 0.0018 or peak < 0.008:
            return STTResult(
                model=size,
                error="audio casi silencioso (revisa el micrófono)",
                available=False,
                duration=len(audio) / 16000.0,
            )
        prepared = self._prepare_audio(audio)
        try:
            model = self._get_model(size)
            segments, info = model.transcribe(
                prepared,
                language=language or self.config.language,
                task="transcribe",
                beam_size=max(1, beam_size),
                best_of=max(1, beam_size),
                patience=1.0,
                temperature=0.0,
                vad_filter=False,
                condition_on_previous_text=False,
                initial_prompt=initial_prompt,
                hotwords=self.config.voice.stt_hotwords or None,
                without_timestamps=True,
            )
            texts = []
            for segment in segments:
                text = (segment.text or "").strip()
                if text:
                    texts.append(text)
            return STTResult(
                text=" ".join(texts).strip(),
                language=str(getattr(info, "language", language or "")),
                probability=float(getattr(info, "language_probability", 0.0) or 0.0),
                duration=len(audio) / 16000.0,
                latency_ms=int((time.perf_counter() - started) * 1000),
                model=getattr(model, "model_size_or_path", size) if isinstance(getattr(model, "model_size_or_path", None), str) else size,
            )
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
            log.warning("STT falló: %s", self._error)
            return STTResult(
                latency_ms=int((time.perf_counter() - started) * 1000),
                model=size,
                error=self._error,
                available=False,
            )

    def warmup(self, sizes: list[str] | None = None) -> None:
        for size in sizes or [self.config.voice.stt_model]:
            try:
                self._get_model(size)
            except Exception as exc:
                log.warning("no se pudo cargar Whisper %s: %s", size, exc)

    def unload(self) -> None:
        with self._lock:
            self._models.clear()
            self._loaded_paths.clear()

    def status(self) -> dict[str, Any]:
        return {
            "model": self.config.voice.stt_model,
            "loaded_models": list(self._models.keys()),
            "loaded_paths": dict(self._loaded_paths),
            "device": self.config.voice.stt_device,
            "compute_type": self.config.voice.stt_compute_type,
            "cpu_threads": self.config.voice.stt_cpu_threads,
            "hotwords": self.config.voice.stt_hotwords,
            "error": self._error,
            "idle_seconds": round(self.idle_seconds(), 1),
        }
