from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from ..util import new_id


@dataclass(slots=True)
class VoiceTurnTrace:
    """Per-turn latency trace shared by the voice pipeline.

    All intervals use ``time.perf_counter`` internally. ``to_dict`` returns
    milliseconds only, so the payload is safe for events, SQLite and JSON.
    """

    turn_id: str = field(default_factory=lambda: new_id("turn"))
    conversation_id: str = ""
    source: str = ""
    created_at: float = field(default_factory=time.time)
    wake_source: str = ""
    wake_decode_ms: int | None = None
    wake_segment_ms: int | None = None
    endpoint_ms: int | None = None
    speech_ms: int | None = None
    stt_ms: int | None = None
    stt_model: str = ""
    llm_provider: str = ""
    llm_model: str = ""
    llm_ttft_ms: int | None = None
    llm_total_ms: int | None = None
    llm_streaming: bool = False
    tts_first_synth_ms: int | None = None
    tts_first_audio_ms: int | None = None
    tts_synth_total_ms: int | None = None
    playback_ms: int | None = None
    tts_chars: int = 0
    barge_detect_ms: int | None = None
    audio_stop_ms: int | None = None
    interrupted: bool = False
    error: str = ""
    total_ms: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    _started: float = field(default_factory=time.perf_counter, repr=False)
    _turn_started: float | None = field(default=None, repr=False)
    _published: bool = field(default=False, repr=False)

    def mark_wake(
        self,
        source: str,
        *,
        decode_ms: int | None = None,
        segment_ms: int | None = None,
    ) -> None:
        self.wake_source = source
        self.source = self.source or source
        if decode_ms is not None:
            self.wake_decode_ms = int(decode_ms)
        if segment_ms is not None:
            self.wake_segment_ms = int(segment_ms)

    def mark_endpoint(self, *, endpoint_ms: int | None, speech_ms: int | None) -> None:
        if self._turn_started is None:
            self._turn_started = time.perf_counter()
        if endpoint_ms is not None:
            self.endpoint_ms = int(endpoint_ms)
        if speech_ms is not None:
            self.speech_ms = int(speech_ms)

    def mark_stt(self, *, latency_ms: int | None, model: str = "") -> None:
        if latency_ms is not None:
            self.stt_ms = int(latency_ms)
        if model:
            self.stt_model = model

    def mark_llm(
        self,
        *,
        provider: str = "",
        model: str = "",
        total_ms: int | None = None,
        ttft_ms: int | None = None,
        streaming: bool = False,
    ) -> None:
        if provider:
            self.llm_provider = provider
        if model:
            self.llm_model = model
        if total_ms is not None:
            self.llm_total_ms = int(total_ms)
        if ttft_ms is not None and ttft_ms > 0:
            self.llm_ttft_ms = int(ttft_ms)
        self.llm_streaming = bool(streaming)

    def mark_tts(self, result: dict[str, Any], *, chars: int = 0) -> None:
        for key in (
            "first_synth_ms",
            "first_audio_ms",
            "synth_total_ms",
            "playback_ms",
        ):
            value = result.get(key)
            if isinstance(value, (int, float)) and value >= 0:
                setattr(self, f"tts_{key}" if key != "playback_ms" else "playback_ms", int(value))
        if chars:
            self.tts_chars = int(chars)

    def mark_barge(self, *, detect_ms: int | None = None, stop_ms: int | None = None) -> None:
        self.interrupted = True
        if detect_ms is not None and detect_ms >= 0:
            self.barge_detect_ms = int(detect_ms)
        if stop_ms is not None and stop_ms >= 0:
            self.audio_stop_ms = int(stop_ms)

    def finish(self, *, error: str = "") -> dict[str, Any]:
        if error:
            self.error = error
        self.total_ms = int((time.perf_counter() - self._started) * 1000)
        return self.to_dict()

    @property
    def published(self) -> bool:
        return self._published

    def mark_published(self) -> None:
        self._published = True

    def to_dict(self) -> dict[str, Any]:
        now = time.perf_counter()
        total = self.total_ms
        if total is None:
            total = int((now - self._started) * 1000)
        turn_ms = (
            int((now - self._turn_started) * 1000)
            if self._turn_started is not None
            else total
        )
        return {
            "turn_id": self.turn_id,
            "conversation_id": self.conversation_id,
            "source": self.source,
            "created_at": self.created_at,
            "wake_source": self.wake_source,
            "wake_decode_ms": self.wake_decode_ms,
            "wake_segment_ms": self.wake_segment_ms,
            "endpoint_ms": self.endpoint_ms,
            "speech_ms": self.speech_ms,
            "stt_ms": self.stt_ms,
            "stt_model": self.stt_model,
            "llm_provider": self.llm_provider,
            "llm_model": self.llm_model,
            "llm_ttft_ms": self.llm_ttft_ms,
            "llm_total_ms": self.llm_total_ms,
            "llm_streaming": self.llm_streaming,
            "tts_first_synth_ms": self.tts_first_synth_ms,
            "tts_first_audio_ms": self.tts_first_audio_ms,
            "tts_synth_total_ms": self.tts_synth_total_ms,
            "playback_ms": self.playback_ms,
            "tts_chars": self.tts_chars,
            "barge_detect_ms": self.barge_detect_ms,
            "audio_stop_ms": self.audio_stop_ms,
            "interrupted": self.interrupted,
            "error": self.error,
            "turn_ms": int(turn_ms),
            "total_ms": int(total),
            "extra": dict(self.extra),
        }
