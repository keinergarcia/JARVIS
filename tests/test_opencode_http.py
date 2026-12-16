from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from typing import Any

import httpx

from jarvis.config import load_config
from jarvis.intelligence.brain import BrainResponse, VoiceBrain
from jarvis.intelligence.opencode_http import (
    DEFAULT_EVENT_TYPES,
    OpenCodeHTTPClient,
    OpenCodeHTTPError,
    OpenCodeStreamEvent,
    OpenCodeTurn,
    event_from_payload,
    parse_model_ref,
    parse_sse_lines,
)
from jarvis.service.app import _probe_chat_model


def _auth(password: str = "secret") -> str:
    return "Basic " + base64.b64encode(f"opencode:{password}".encode()).decode()


def test_parse_model_ref_splits_provider_and_variant():
    assert parse_model_ref("opencode/muse-ember-1.1-free") == {
        "providerID": "opencode",
        "id": "muse-ember-1.1-free",
    }
    assert parse_model_ref("opencode-go/deepseek-v4.1-flash#fast") == {
        "providerID": "opencode-go",
        "id": "deepseek-v4.1-flash",
        "variant": "fast",
    }
    assert parse_model_ref({"providerID": "x", "id": "y"}) == {
        "providerID": "x",
        "id": "y",
    }


def test_parse_sse_lines_ignores_comments_and_handles_multiline_data():
    lines = [
        ": keepalive",
        'data: {"type": "session.text.delta",',
        'data:  "data": {"sessionID": "ses_1", "delta": "Hola"}}',
        "",
        "event: ping",
        'data: {"type": "other"}',
        "",
    ]
    payloads = list(parse_sse_lines(lines))
    assert payloads[0]["type"] == "session.text.delta"
    assert payloads[0]["data"]["delta"] == "Hola"
    assert payloads[1]["type"] == "other"


def test_turn_rejects_other_sessions_and_messages():
    turn = OpenCodeTurn("ses_1")
    assert turn.accept(
        event_from_payload(
            {
                "type": "session.text.delta",
                "data": {
                    "sessionID": "ses_2",
                    "assistantMessageID": "msg_other",
                    "delta": "NO",
                },
            }
        )
    ) is None
    assert turn.accept(
        event_from_payload(
            {
                "type": "session.text.started",
                "data": {"sessionID": "ses_1", "assistantMessageID": "msg_a"},
            }
        )
    ) is None
    assert (
        turn.accept(
            event_from_payload(
                {
                    "type": "session.text.delta",
                    "data": {
                        "sessionID": "ses_1",
                        "assistantMessageID": "msg_b",
                        "delta": "NO",
                    },
                }
            )
        )
        is None
    )
    assert (
        turn.accept(
            event_from_payload(
                {
                    "type": "session.text.delta",
                    "data": {
                        "sessionID": "ses_1",
                        "assistantMessageID": "msg_a",
                        "delta": "Hola",
                    },
                }
            )
        )
        == "Hola"
    )
    assert (
        turn.accept(
            event_from_payload(
                {
                    "type": "session.text.delta",
                    "data": {
                        "sessionID": "ses_1",
                        "assistantMessageID": "msg_a",
                        "delta": " mundo",
                    },
                }
            )
        )
        == " mundo"
    )
    assert turn.text == "Hola mundo"


def test_client_builds_auth_bodies_and_filters_stream():
    calls: list[tuple[str, str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == _auth()
        calls.append((request.method, request.url.path, request.content))
        if request.url.path == "/api/session" and request.method == "POST":
            return httpx.Response(200, json={"data": {"id": "ses_1"}})
        if request.url.path.endswith("/model"):
            return httpx.Response(200, json={})
        if "/instructions/entries/" in request.url.path:
            return httpx.Response(200, json={})
        if request.url.path.endswith("/prompt"):
            return httpx.Response(200, json={"data": {"id": "msg_user"}})
        if request.url.path.endswith("/interrupt"):
            return httpx.Response(200, json={"interrupted": True})
        if request.url.path == "/api/experimental/generate/text":
            return httpx.Response(200, json={"data": {"text": "operativo"}})
        if request.url.path == "/api/event":
            body = (
                'data: {"type":"session.text.delta","data":'
                '{"sessionID":"ses_1","assistantMessageID":"msg_a","delta":"Hola"}}\n\n'
                'data: {"type":"session.text.delta","data":'
                '{"sessionID":"ses_2","assistantMessageID":"msg_other","delta":"NO"}}\n\n'
                'data: {"type":"session.text.delta","data":'
                '{"sessionID":"ses_1","assistantMessageID":"msg_b","delta":"NO"}}\n\n'
                'data: {"type":"session.text.delta","data":'
                '{"sessionID":"ses_1","assistantMessageID":"msg_a","delta":" mundo"}}\n\n'
                'data: {"type":"session.text.ended","data":'
                '{"sessionID":"ses_1","assistantMessageID":"msg_a"}}\n\n'
            )
            return httpx.Response(
                200,
                text=body,
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(404, json={"error": "not found"})

    transport = httpx.MockTransport(handler)
    client = OpenCodeHTTPClient(
        "http://127.0.0.1:28894",
        password="secret",
        client=httpx.Client(transport=transport),
    )
    try:
        session = client.create_session(
            title="JARVIS LIVE",
            model="opencode/muse-ember-1.1-free",
        )
        assert session["id"] == "ses_1"
        client.set_model("ses_1", "opencode-go/deepseek-v4.1-flash")
        client.set_instruction("ses_1", "jarvis-persona", "Eres JARVIS.")
        client.prompt("ses_1", "Hola")
        assert client.interrupt("ses_1") == {"interrupted": True}
        assert client.generate_text("Responde solo: operativo.") == "operativo"

        turn = OpenCodeTurn("ses_1", assistant_message_id="msg_a")
        deltas = []
        for event in client.stream_events(session_id="ses_1"):
            delta = turn.accept(event)
            if delta:
                deltas.append(delta)
        assert "".join(deltas) == "Hola mundo"
        assert turn.ended is True
    finally:
        client.close()

    bodies = [(method, path, content) for method, path, content in calls]
    assert any(
        method == "POST"
        and path == "/api/session"
        and json.loads(content)["title"] == "JARVIS LIVE"
        for method, path, content in bodies
    )
    assert any(
        method == "POST"
        and path == "/api/session/ses_1/model"
        and json.loads(content)["model"]["providerID"] == "opencode-go"
        for method, path, content in bodies
    )
    assert any(
        method == "PUT"
        and path == "/api/experimental/session/ses_1/instructions/entries/jarvis-persona"
        and json.loads(content)["value"] == "Eres JARVIS."
        for method, path, content in bodies
    )
    assert any(
        method == "POST"
        and path == "/api/session/ses_1/prompt"
        and json.loads(content)["text"] == "Hola"
        for method, path, content in bodies
    )
    assert any(
        method == "POST" and path == "/api/session/ses_1/interrupt"
        for method, path, _content in bodies
    )


def test_probe_uses_generate_text_without_starting_voicebrain(monkeypatch):
    config = load_config(reload=True).model_copy(deep=True)
    config.intelligence.provider = "opencode"
    config.intelligence.opencode.probe_via_http = True
    config.intelligence.opencode.model = "opencode/muse-ember-1.1-free"

    class FakeService:
        url = "http://127.0.0.1:28894"
        password = "secret"

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def generate_text(self, prompt, model=None):
            assert "operativo" in prompt
            return "operativo"

        def close(self):
            pass

    def fail_cli(*args, **kwargs):
        raise AssertionError("no debe usarse el CLI cuando el HTTP responde")

    monkeypatch.setattr(
        "jarvis.intelligence.opencode_http.discover_service",
        lambda **kwargs: FakeService(),
    )
    monkeypatch.setattr(
        "jarvis.intelligence.opencode_http.OpenCodeHTTPClient",
        FakeClient,
    )
    monkeypatch.setattr("jarvis.intelligence.brain.VoiceBrain._opencode", fail_cli)

    ok, text, error = _probe_chat_model(config)
    assert ok is True
    assert text == "operativo"
    assert error == ""


def test_probe_http_error_does_not_fall_back_to_a_new_session(monkeypatch):
    config = load_config(reload=True).model_copy(deep=True)
    config.intelligence.provider = "opencode"
    config.intelligence.opencode.probe_via_http = True

    class FakeService:
        url = "http://127.0.0.1:28894"
        password = "secret"

    class FailingClient:
        def __init__(self, *args, **kwargs):
            pass

        def generate_text(self, prompt, model=None):
            raise OpenCodeHTTPError("rate limit", status=429, body="free limit")

        def close(self):
            pass

    def fail_cli(*args, **kwargs):
        raise AssertionError("un error HTTP no debe crear una sesión CLI")

    monkeypatch.setattr(
        "jarvis.intelligence.opencode_http.discover_service",
        lambda **kwargs: FakeService(),
    )
    monkeypatch.setattr(
        "jarvis.intelligence.opencode_http.OpenCodeHTTPClient",
        FailingClient,
    )
    monkeypatch.setattr("jarvis.intelligence.brain.VoiceBrain._opencode", fail_cli)

    ok, _text, error = _probe_chat_model(config)
    assert ok is False
    assert "rate limit" in error


def test_default_event_types_match_opencode_225_schema():
    # OpenCode 2.2.5 rechaza session.idle/session.error con HTTP 400.
    assert "session.text.delta" in DEFAULT_EVENT_TYPES
    assert "session.execution.succeeded" in DEFAULT_EVENT_TYPES
    assert "session.idle" not in DEFAULT_EVENT_TYPES
    assert "session.error" not in DEFAULT_EVENT_TYPES


def test_voice_brain_http_streams_deltas_without_cli(monkeypatch):
    config = load_config(reload=True).model_copy(deep=True)
    config.intelligence.opencode.transport = "http"
    config.intelligence.opencode.streaming = True

    class FakeStreamClient:
        def __init__(self, *args, **kwargs):
            pass

        def create_session(self, **kwargs):
            return {"id": "ses_test"}

        def set_instruction(self, *args, **kwargs):
            return {}

        def prompt(self, *args, **kwargs):
            return {}

        def stream_events(self, *, session_id="", stop_event=None, on_open=None, **kwargs):
            if on_open is not None:
                on_open()
            yield OpenCodeStreamEvent(type="session.text.delta", session_id=session_id, delta="Hola, ")
            yield OpenCodeStreamEvent(type="session.text.delta", session_id=session_id, delta="señor.")
            yield OpenCodeStreamEvent(type="session.execution.succeeded", session_id=session_id)

        def interrupt(self, *args, **kwargs):
            return {}

        def close(self):
            pass

    monkeypatch.setattr(
        "jarvis.intelligence.opencode_http.discover_service",
        lambda **kwargs: SimpleNamespace(url="http://127.0.0.1:28894", password="secret"),
    )
    monkeypatch.setattr(
        "jarvis.intelligence.opencode_http.OpenCodeHTTPClient",
        FakeStreamClient,
    )
    monkeypatch.setattr(
        "jarvis.intelligence.brain.VoiceBrain._opencode_cli",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("no debe usarse el CLI")),
    )

    brain = VoiceBrain(config)
    deltas: list[str] = []
    response = brain._opencode_http("Sistema", "Hola", on_delta=deltas.append)
    assert deltas == ["Hola, ", "señor."]
    assert response.text == "Hola, señor."
    assert response.streaming is True
    assert response.provider == "opencode"
    assert response.error == ""
    assert response.data["transport"] == "http"


def test_voice_brain_falls_back_to_cli_when_http_service_is_down(monkeypatch):
    config = load_config(reload=True).model_copy(deep=True)
    config.intelligence.opencode.transport = "http"
    config.intelligence.opencode.streaming = True
    monkeypatch.setattr(
        "jarvis.intelligence.opencode_http.discover_service",
        lambda **kwargs: None,
    )
    monkeypatch.setattr(
        "jarvis.intelligence.brain.VoiceBrain._opencode_cli",
        lambda *args, **kwargs: BrainResponse(
            text="desde cli", provider="opencode", model="fake"
        ),
    )
    brain = VoiceBrain(config)
    response = brain._opencode("Sistema", "Hola")
    assert response.text == "desde cli"
    assert response.provider == "opencode"
