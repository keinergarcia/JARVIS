from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class Monitor:
    index: int
    device: str
    name: str
    x: int
    y: int
    width: int
    height: int
    primary: bool = False
    scale: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "device": self.device,
            "name": self.name,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "primary": self.primary,
            "scale": self.scale,
        }


@dataclass(slots=True)
class WindowInfo:
    hwnd: int
    title: str
    process: str
    pid: int
    exe: str = ""
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    monitor_index: int | None = None
    minimized: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "hwnd": self.hwnd,
            "title": self.title,
            "process": self.process,
            "pid": self.pid,
            "exe": self.exe,
            "rect": {"x": self.x, "y": self.y, "width": self.width, "height": self.height},
            "monitor_index": self.monitor_index,
            "minimized": self.minimized,
        }


@dataclass(slots=True)
class FrameMeta:
    id: str
    ts: float
    monitor_index: int
    width: int
    height: int
    change_score: float = 0.0
    hash_distance: int = 0
    jpeg: bytes = b""
    thumbnail: bytes = b""
    window: WindowInfo | None = None

    def to_dict(self, include_sizes: bool = True) -> dict[str, Any]:
        value: dict[str, Any] = {
            "id": self.id,
            "ts": self.ts,
            "monitor_index": self.monitor_index,
            "width": self.width,
            "height": self.height,
            "change_score": round(self.change_score, 5),
            "hash_distance": self.hash_distance,
            "window": self.window.to_dict() if self.window else None,
        }
        if include_sizes:
            value["jpeg_bytes"] = len(self.jpeg)
            value["thumbnail_bytes"] = len(self.thumbnail)
        return value


@dataclass(slots=True)
class VoiceStatus:
    enabled: bool = True
    state: str = "idle"
    muted: bool = False
    wake_word: str = "JARVIS"
    wake_engine: str = "openwakeword"
    last_wake_ts: float | None = None
    last_instruction: str = ""
    last_response: str = ""
    stt_model: str = ""
    tts_voice: str = ""
    input_device: str = ""
    listening: bool = False
    speaking: bool = False
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "state": self.state,
            "muted": self.muted,
            "wake_word": self.wake_word,
            "wake_engine": self.wake_engine,
            "last_wake_ts": self.last_wake_ts,
            "last_instruction": self.last_instruction,
            "last_response": self.last_response,
            "stt_model": self.stt_model,
            "tts_voice": self.tts_voice,
            "input_device": self.input_device,
            "listening": self.listening,
            "speaking": self.speaking,
            "error": self.error,
        }


@dataclass(slots=True)
class ActionRequest:
    id: str
    action: str
    params: dict[str, Any]
    status: str = "pending"
    created_ts: float = 0.0
    expires_ts: float = 0.0
    requested_by: str = "mcp"
    result: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "action": self.action,
            "params": self.params,
            "status": self.status,
            "created_ts": self.created_ts,
            "expires_ts": self.expires_ts,
            "requested_by": self.requested_by,
            "result": self.result,
        }
