from __future__ import annotations

from pathlib import Path

import pytest

from jarvis.config import JarvisConfig, load_config, save_config
from jarvis.model_catalog import CHAT_MODELS, DEFAULT_CHAT_MODEL, VISION_MODEL


def test_main_config_is_valid():
    config = load_config(reload=True)
    assert config.name == "JARVIS"
    assert config.wake_word == "JARVIS"
    assert config.privacy.local_wake_detection is True
    assert config.privacy.save_audio is False
    assert config.vision.ocr_max_width >= 1600
    assert config.voice.activation == "wake_word"
    assert config.vision.fps == 5.0
    assert config.vision.vlm_provider == "opencode"
    assert config.intelligence.cloud_vision.model == VISION_MODEL
    assert config.intelligence.opencode.persistent_session is False
    assert config.intelligence.opencode.timeout_seconds == 60
    # The active config may intentionally select a different verified catalog
    # model (the user picked DeepSeek). The invariant is that it resolves to a
    # real catalog entry, not that it equals the default.
    assert config.intelligence.opencode.model in {option["id"] for option in CHAT_MODELS}
    default = next(option for option in CHAT_MODELS if option["id"] == DEFAULT_CHAT_MODEL)
    assert default["free"] is True and default["verified"] is True


def test_schema_and_roundtrip(tmp_path: Path):
    config = load_config(reload=True)
    schema = JarvisConfig.model_json_schema(by_alias=True)
    assert "properties" in schema
    target = tmp_path / "jarvis.json"
    save_config(config, target)
    loaded = load_config(target, reload=True)
    assert loaded.model_dump() == config.model_dump()
    assert "$schema" in target.read_text(encoding="utf-8")


def test_cloud_images_requires_cloud_vision(tmp_path: Path):
    config = load_config(reload=True).model_copy(deep=True)
    config.privacy.cloud_images = True
    config.intelligence.cloud_vision.enabled = False
    with pytest.raises(ValueError):
        JarvisConfig.model_validate(config.model_dump())


def test_wake_word_cannot_be_empty():
    config = load_config(reload=True).model_dump()
    config["wake_word"] = "  "
    with pytest.raises(ValueError):
        JarvisConfig.model_validate(config)
