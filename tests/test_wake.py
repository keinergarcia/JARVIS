from __future__ import annotations

from pathlib import Path

from jarvis.config import load_config
from jarvis.voice.wake import WakeDetector

MODEL_DIR = Path(__file__).parents[1] / "models" / "openwakeword"


def test_wake_models_are_installed():
    config = load_config(reload=True).model_copy(deep=True)
    config.voice.openwakeword_enabled = True
    detector = WakeDetector(config)
    if not detector.available:
        import pytest

        pytest.skip(f"openWakeWord no disponible: {detector.error}")
    assert (MODEL_DIR / "hey_jarvis_v0.1.onnx").exists()
    assert (MODEL_DIR / "melspectrogram.onnx").exists()
    assert (MODEL_DIR / "embedding_model.onnx").exists()
    assert detector.status()["engine"] == "openwakeword"
