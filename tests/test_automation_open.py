from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from jarvis.automation.actions import DesktopAutomation, build_app_command, is_http_url
from jarvis.config import load_config
from jarvis.intelligence.brain import (
    VoiceBrain,
    _norm,
    parse_desktop_command,
    parse_scroll_command,
)
from jarvis.models import Monitor, WindowInfo
from jarvis.perception.analyzer import build_analysis_prompt, draw_cursor_marker
from jarvis.perception.ocr import OCRLine, OCRResult


def _automation() -> DesktopAutomation:
    config = load_config(reload=True).model_copy(deep=True)
    config.privacy.allow_desktop_actions = True
    for action in ("open_app", "open_url", "click_text"):
        if action not in config.automation.allowed_actions:
            config.automation.allowed_actions.append(action)
    return DesktopAutomation(config, None, None)  # type: ignore[arg-type]


def test_parse_chrome_incognito() -> None:
    text = "abre Chrome en incógnito"
    parsed = parse_desktop_command(text, _norm(text))
    assert parsed is not None
    assert parsed["action"] == "open_app"
    assert parsed["params"] == {"app": "chrome", "incognito": True}


def test_parse_chrome_incognito_with_url() -> None:
    text = "abre Chrome en incógnito y ve a google.com"
    parsed = parse_desktop_command(text, _norm(text))
    assert parsed is not None
    assert parsed["action"] == "open_app"
    assert parsed["params"]["app"] == "chrome"
    assert parsed["params"]["incognito"] is True
    assert parsed["params"]["url"] == "https://google.com"


def test_parse_incognito_without_app_defaults_to_chrome() -> None:
    text = "abre una ventana incógnita"
    parsed = parse_desktop_command(text, _norm(text))
    assert parsed is not None
    assert parsed["params"] == {"app": "chrome", "incognito": True}


def test_parse_url_without_app() -> None:
    text = "abre https://example.com"
    parsed = parse_desktop_command(text, _norm(text))
    assert parsed is not None
    assert parsed["action"] == "open_url"
    assert parsed["params"]["url"] == "https://example.com"
    assert parsed["params"]["browser"] == "default"


def test_parse_known_app() -> None:
    text = "abre la calculadora"
    parsed = parse_desktop_command(text, _norm(text))
    assert parsed is not None
    assert parsed["action"] == "open_app"
    assert parsed["params"] == {"app": "calc"}


def test_parse_focus_keeps_focus_action() -> None:
    text = "enfoca Chrome"
    parsed = parse_desktop_command(text, _norm(text))
    assert parsed is not None
    assert parsed["action"] == "focus_window"
    assert parsed["params"] == {"title": "Chrome"}


def test_parse_unknown_target_falls_back_to_focus() -> None:
    text = "abre el manhwa que dice planta intercambio de madre"
    parsed = parse_desktop_command(text, _norm(text))
    assert parsed is not None
    assert parsed["action"] == "focus_window"


def test_parse_open_chapter_uses_click_text() -> None:
    text = "abre el capítulo 19"
    parsed = parse_desktop_command(text, _norm(text))
    assert parsed is not None
    assert parsed["action"] == "click_text"
    assert parsed["params"] == {"text": "capítulo 19"}


def test_parse_explicit_click_text() -> None:
    text = "haz clic en el botón de leer"
    parsed = parse_desktop_command(text, _norm(text))
    assert parsed is not None
    assert parsed["action"] == "click_text"
    assert parsed["params"] == {"text": "botón de leer"}


def test_parse_scroll_commands() -> None:
    cases = {
        "haz scroll": -360,
        "scroll arriba": 600,
        "baja la página": -720,
        "sube la página": 720,
        "baja un poco": -240,
        "sube mucho": 960,
        "página siguiente": -720,
        "página anterior": 720,
        "desplázate hacia abajo": -600,
        "baja": -600,
        "sube": 600,
    }
    for text, expected in cases.items():
        assert parse_scroll_command(_norm(text)) == expected, text
    assert parse_scroll_command(_norm("hola")) is None


def test_build_chrome_incognito_command(monkeypatch) -> None:
    monkeypatch.setattr(
        "jarvis.automation.actions.find_app_executable",
        lambda app: r"C:\Chrome\chrome.exe",
    )
    command = build_app_command("chrome", incognito=True, url="https://example.com")
    assert command == [
        r"C:\Chrome\chrome.exe",
        "--incognito",
        "https://example.com",
    ]


def test_open_actions_validate(monkeypatch) -> None:
    monkeypatch.setattr(
        "jarvis.automation.actions.find_app_executable",
        lambda app: r"C:\Apps\fake.exe",
    )
    automation = _automation()
    assert automation._validate("open_app", {"app": "chrome", "incognito": True}) == ""
    assert (
        automation._validate(
            "open_url",
            {"url": "https://example.com", "browser": "chrome", "incognito": True},
        )
        == ""
    )
    assert "URL no válida" in automation._validate(
        "open_url", {"url": "file:///C:/secret.txt"}
    )
    assert automation._validate("click_text", {"text": "Capítulo 19"}) == ""
    assert is_http_url("https://example.com")
    assert not is_http_url("javascript:alert(1)")


def test_locate_text_maps_ocr_to_screen(monkeypatch) -> None:
    monitor = Monitor(
        index=0,
        device="DISPLAY1",
        name="DISPLAY1",
        x=0,
        y=0,
        width=200,
        height=100,
        primary=True,
    )
    monkeypatch.setattr("jarvis.automation.actions.get_monitors", lambda: [monitor])
    monkeypatch.setattr("jarvis.automation.actions.active_window", lambda: None)
    monkeypatch.setattr(
        "jarvis.automation.actions.cursor_position", lambda: {"monitor_index": 0}
    )
    line = OCRLine(text="Capitulo 19", x=50, y=20, width=80, height=20)
    monkeypatch.setattr(
        "jarvis.automation.actions.ocr_image",
        lambda *args, **kwargs: OCRResult(text="Capitulo 19", lines=[line]),
    )
    config = load_config(reload=True).model_copy(deep=True)
    automation = DesktopAutomation(
        config,
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        screen_provider=lambda monitor_index=None: (
            SimpleNamespace(monitor_index=0),
            np.zeros((100, 200, 3), dtype=np.uint8),
        ),
    )
    located = automation._locate_text("capítulo 19")
    assert located["ok"] is True
    assert located["text"] == "Capitulo 19"
    assert located["x"] == 90
    assert located["y"] == 30


def test_analysis_prompt_includes_cursor() -> None:
    prompt = build_analysis_prompt(
        question="¿Qué estoy señalando con el mouse?",
        window=WindowInfo(hwnd=1, title="Test", process="test.exe", pid=1),
        monitor_index=0,
        ocr=None,
        uia=None,
        concise=True,
        cursor={
            "x": 100,
            "y": 200,
            "monitor_index": 0,
            "image_x": 80,
            "image_y": 160,
            "on_analyzed_monitor": True,
            "window": {"title": "Test", "process": "test.exe"},
        },
        cursor_element={
            "control_type": "LinkControl",
            "name": "Planta de intercambio",
            "value": "",
        },
    )
    assert "diana roja" in prompt
    assert "Planta de intercambio" in prompt
    assert "Ventana bajo el cursor" in prompt


def test_cursor_marker_changes_image() -> None:
    image = np.zeros((120, 160, 3), dtype=np.uint8)
    marked = draw_cursor_marker(image, 80, 60)
    assert marked.shape == image.shape
    assert int(marked.sum()) > 0
    assert int(image.sum()) == 0


class _ActionStore:
    def __init__(self) -> None:
        self.row = None
        self.decided = ""

    def create_action(self, action, params, requested_by, ttl_seconds):
        self.row = {
            "id": "act_auto",
            "action": action,
            "params": params,
            "status": "pending",
            "created_ts": 0,
            "expires_ts": 9999999999,
            "requested_by": requested_by,
            "result": {},
        }
        return dict(self.row)

    def decide_action(self, action_id, status):
        self.decided = status
        if self.row:
            self.row["status"] = status
        return dict(self.row) if self.row else None

    def get_action(self, action_id):
        return dict(self.row) if self.row else None

    def set_action_result(self, action_id, status, result):
        if self.row:
            self.row["status"] = status
            self.row["result"] = result


class _ActionBus:
    def __init__(self) -> None:
        self.events = []

    def publish(self, event):
        self.events.append(event)


def test_request_auto_executes_without_approval(monkeypatch) -> None:
    config = load_config(reload=True).model_copy(deep=True)
    config.privacy.allow_desktop_actions = True
    config.privacy.require_action_approval = False
    store = _ActionStore()
    bus = _ActionBus()
    automation = DesktopAutomation(config, store, bus)  # type: ignore[arg-type]
    monkeypatch.setattr(
        automation,
        "execute",
        lambda action_id: {"ok": True, "action_id": action_id, "result": {"ok": True}, "error": ""},
    )
    result = automation.request(
        "scroll", {"delta": -120}, requested_by="test", wait=False
    )
    assert result["ok"] is True
    assert result["auto_executed"] is True
    assert result["status"] == "executed"
    assert store.decided == "approved"
    assert any(event.type == "action.auto_approved" for event in bus.events)


class _ScrollAutomation:
    def __init__(self) -> None:
        self.calls = []

    def request(self, action, params, **kwargs):
        self.calls.append((action, params, kwargs))
        return {"ok": True, "status": "executed", "result": {"ok": True}}


class _ScrollRuntime:
    def __init__(self) -> None:
        self.automation = _ScrollAutomation()


def test_voice_scroll_executes_directly() -> None:
    brain = VoiceBrain(load_config(reload=True))
    brain.config.privacy.allow_desktop_actions = True
    runtime = _ScrollRuntime()
    response = brain.respond("baja la página", runtime)  # type: ignore[arg-type]
    assert response.intent == "desktop_action"
    assert "Hecho" in response.text
    assert runtime.automation.calls[0][0] == "scroll"
    assert runtime.automation.calls[0][1] == {"delta": -720}


class _PendingAutomation:
    def __init__(self) -> None:
        self.pending = True
        self.approved = False

    def has_pending(self) -> bool:
        return self.pending

    def approve_last(self) -> dict:
        self.pending = False
        self.approved = True
        return {"ok": True, "action_id": "act_test", "result": {"ok": True}}

    def deny_last(self) -> dict:
        self.pending = False
        return {"ok": True, "action": {"status": "denied"}}


class _CursorRuntime:
    automation = None

    async def analyze_screen(self, **kwargs):
        assert kwargs.get("cursor_focus") is True
        return {
            "text": "Veo la portada que estás señalando.",
            "provider": "test",
            "cursor": {"x": 10, "y": 20, "monitor_index": 0},
            "frame": {"id": "frm_test"},
        }


def test_voice_yes_executes_pending_action() -> None:
    brain = VoiceBrain(load_config(reload=True))
    automation = _PendingAutomation()
    runtime = type("Runtime", (), {"automation": automation})()
    response = brain.respond("sí", runtime)  # type: ignore[arg-type]
    assert response.intent == "desktop_action"
    assert "Hecho" in response.text
    assert automation.approved is True


def test_voice_cursor_intent_uses_cursor_analysis() -> None:
    brain = VoiceBrain(load_config(reload=True))
    response = brain.respond(
        "mira lo que señalo con el mouse", _CursorRuntime()  # type: ignore[arg-type]
    )
    assert response.intent == "cursor_analysis"
    assert "portada" in response.text
