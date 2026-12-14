from __future__ import annotations

from pathlib import Path

from jarvis.config import load_config
from jarvis.service.runtime import JarvisRuntime


class FakeVoice:
    def __init__(self, config, runtime) -> None:
        self.config = config
        self.runtime = runtime
        self.started = False
        self.brain = type("Brain", (), {"gateway": None, "config": config})()

    def start(self) -> None:
        self.started = True

    def shutdown(self) -> None:
        pass

    def status(self) -> dict:
        return {"enabled": True, "state": "idle", "error": ""}


def test_enable_voice_when_runtime_booted_disabled(tmp_path: Path, monkeypatch):
    config = load_config(reload=True).model_copy(deep=True)
    config.vision.enabled = False
    config.vision.continuous = False
    config.voice.enabled = False
    config.dashboard.enabled = False
    runtime = JarvisRuntime(config)
    try:
        assert runtime.voice is None
        monkeypatch.setattr(
            "jarvis.voice.manager.VoiceManager",
            lambda cfg, rt: FakeVoice(cfg, rt),
        )
        result = runtime.enable_voice()
        assert result["ok"] is True
        assert runtime.voice is not None
        assert runtime.voice.started is True
        assert runtime.config.voice.enabled is True
    finally:
        runtime.shutdown()
