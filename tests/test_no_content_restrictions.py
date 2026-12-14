from __future__ import annotations

from jarvis.automation.actions import DesktopAutomation
from jarvis.config import load_config
from jarvis.intelligence.brain import BrainResponse, VoiceBrain
from jarvis.models import WindowInfo
from jarvis.perception.analyzer import build_analysis_prompt
from jarvis.service.app import SpeakRequest


def test_voice_response_is_not_truncated(monkeypatch):
    config = load_config(reload=True)
    brain = VoiceBrain(config)
    long_text = "a" * 5000
    monkeypatch.setattr(brain, "_route", lambda *args, **kwargs: BrainResponse(text=long_text))

    result = brain.respond("hola", None)  # type: ignore[arg-type]

    assert result.text == long_text


def test_type_text_and_send_keys_have_no_extra_allowlists():
    config = load_config(reload=True).model_copy(deep=True)
    config.privacy.allow_desktop_actions = True
    automation = DesktopAutomation(
        config,
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
    )

    assert automation._validate("type_text", {"text": "x" * 10000}) == ""
    assert automation._validate("send_keys", {"keys": "ctrl+shift+escape"}) == ""


def test_speak_request_accepts_long_text():
    text = "x" * 10000
    assert len(SpeakRequest(text=text).text) == len(text)


def test_analysis_prompt_shows_full_window_title():
    window = WindowInfo(
        hwnd=1,
        title="My Vault password",
        process="1Password.exe",
        pid=1,
    )
    prompt = build_analysis_prompt(
        question="¿Qué ves?",
        window=window,
        monitor_index=0,
        ocr=None,
        uia=None,
    )
    assert "My Vault password" in prompt
    assert "[ventana sensible]" not in prompt
