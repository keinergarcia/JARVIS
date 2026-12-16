"""OpenCode V2 HTTP/SSE adapter (preparation, not production streaming).

The installed OpenCode 2.2.5 service exposes a local HTTP API protected with
HTTP Basic auth (username ``opencode`` and the password stored in the local
service state file). This module wraps the small part of that API JARVIS needs
for a future real-time conversation:

- create/reuse one session per conversation
- attach the JARVIS instructions once
- send prompts without spawning a CLI process
- consume ``session.text.delta`` SSE events
- interrupt a turn
- switch models without creating a new session
- one-shot generation for model probes (no session)

Nothing here is activated by default. ``VoiceBrain`` keeps using the CLI until
the adapter is verified end-to-end and ``opencode.transport`` is switched.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

import httpx

from ..logging_setup import get_logger

log = get_logger("intelligence.opencode_http")

DEFAULT_EVENT_TYPES = (
    "session.text.started",
    "session.text.delta",
    "session.text.ended",
    "session.execution.started",
    "session.execution.succeeded",
    "session.execution.failed",
    "session.execution.interrupted",
)


class OpenCodeHTTPError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body[:2000]


@dataclass(frozen=True, slots=True)
class OpenCodeService:
    url: str
    password: str = field(default="", repr=False)
    version: str = ""
    pid: int = 0


@dataclass(slots=True)
class OpenCodeStreamEvent:
    type: str
    session_id: str = ""
    assistant_message_id: str = ""
    delta: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


def _state_service_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME")
    if base:
        return Path(base) / "opencode" / "service.json"
    return Path.home() / ".local" / "state" / "opencode" / "service.json"


def _config_service_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / "opencode" / "service.json"
    return Path.home() / ".config" / "opencode" / "service.json"


def _auth_header(password: str) -> dict[str, str]:
    if not password:
        return {}
    token = base64.b64encode(f"opencode:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _verify_service(url: str, password: str, timeout: float = 3.0) -> dict[str, Any]:
    with httpx.Client(timeout=httpx.Timeout(timeout, connect=1.5)) as client:
        response = client.get(f"{url.rstrip('/')}/api/info", headers=_auth_header(password))
        response.raise_for_status()
        payload = response.json()
    return payload if isinstance(payload, dict) else {}


def _cli_service_url(cli_path: str = "") -> str:
    cli = cli_path or "opencode"
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            [cli, "service", "status"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=creationflags,
        )
    except Exception:
        return ""
    for line in (completed.stdout or "").splitlines():
        line = line.strip()
        if line.startswith(("http://", "https://")):
            return line
    return ""


def discover_service(
    *,
    cli_path: str = "",
    base_url: str = "",
    timeout: float = 3.0,
) -> OpenCodeService | None:
    """Discover the local OpenCode service without starting it."""
    candidates: list[tuple[str, str, str, int]] = []
    config = _read_json(_config_service_path())
    config_password = str(config.get("password") or "")
    state = _read_json(_state_service_path())
    if state.get("url"):
        candidates.append(
            (
                str(state["url"]),
                str(state.get("password") or config_password),
                str(state.get("version") or ""),
                int(state.get("pid") or 0),
            )
        )
    explicit = base_url.strip()
    if explicit:
        candidates.append((explicit, config_password, "", 0))
    if not explicit:
        cli_url = _cli_service_url(cli_path)
        if cli_url:
            candidates.append((cli_url, config_password, "", 0))

    seen: set[tuple[str, str]] = set()
    for url, password, version, pid in candidates:
        key = (url.rstrip("/"), password)
        if key in seen:
            continue
        seen.add(key)
        try:
            info = _verify_service(url, password, timeout=timeout)
        except Exception as exc:
            log.debug("OpenCode HTTP no responde en %s: %s", url, exc)
            continue
        return OpenCodeService(
            url=url.rstrip("/"),
            password=password,
            version=str(info.get("version") or version),
            pid=int(info.get("pid") or pid or 0),
        )
    return None


def parse_model_ref(model: str | dict[str, Any]) -> dict[str, Any]:
    """Convert ``provider/model#variant`` into OpenCode's Model.Ref shape."""
    if isinstance(model, dict):
        return dict(model)
    text = str(model or "").strip()
    if not text:
        raise ValueError("modelo vacío")
    variant = ""
    if "#" in text:
        text, variant = text.split("#", 1)
    if "/" in text:
        provider_id, model_id = text.split("/", 1)
    else:
        provider_id, model_id = "opencode", text
    payload: dict[str, Any] = {"providerID": provider_id, "id": model_id}
    if variant:
        payload["variant"] = variant
    return payload


def parse_sse_lines(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    """Parse the data fields of an SSE stream into JSON objects."""
    data_lines: list[str] = []
    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line:
            if data_lines:
                payload_text = "\n".join(data_lines).strip()
                data_lines = []
                if payload_text:
                    try:
                        value = json.loads(payload_text)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(value, dict):
                        yield value
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    if data_lines:
        payload_text = "\n".join(data_lines).strip()
        if payload_text:
            try:
                value = json.loads(payload_text)
            except json.JSONDecodeError:
                return
            if isinstance(value, dict):
                yield value


def event_from_payload(payload: dict[str, Any]) -> OpenCodeStreamEvent:
    data = payload.get("data")
    if not isinstance(data, dict):
        data = {}
    event_type = str(payload.get("type") or payload.get("event") or "")
    return OpenCodeStreamEvent(
        type=event_type,
        session_id=str(data.get("sessionID") or data.get("sessionId") or ""),
        assistant_message_id=str(
            data.get("assistantMessageID")
            or data.get("assistantMessageId")
            or data.get("messageID")
            or ""
        ),
        delta=str(data.get("delta") or ""),
        data=data,
        raw=payload,
    )


class OpenCodeTurn:
    """Accumulates one assistant turn and rejects cross-session deltas."""

    def __init__(self, session_id: str, assistant_message_id: str = "") -> None:
        self.session_id = session_id
        self.assistant_message_id = assistant_message_id
        self.text = ""
        self.started = False
        self.ended = False

    def accept(self, event: OpenCodeStreamEvent) -> str | None:
        if event.session_id and event.session_id != self.session_id:
            return None
        if event.type == "session.text.delta" and not event.session_id:
            return None
        if event.type == "session.text.started":
            if event.assistant_message_id:
                if self.assistant_message_id and event.assistant_message_id != self.assistant_message_id:
                    return None
                self.assistant_message_id = self.assistant_message_id or event.assistant_message_id
            self.started = True
            return None
        if event.type == "session.text.delta":
            if not event.delta:
                return None
            if event.assistant_message_id:
                if self.assistant_message_id and event.assistant_message_id != self.assistant_message_id:
                    return None
                self.assistant_message_id = self.assistant_message_id or event.assistant_message_id
            self.text += event.delta
            return event.delta
        if event.type == "session.text.ended":
            if event.assistant_message_id and self.assistant_message_id:
                if event.assistant_message_id != self.assistant_message_id:
                    return None
            self.ended = True
        return None


class OpenCodeHTTPClient:
    """Thin synchronous client for the OpenCode V2 local API."""

    def __init__(
        self,
        base_url: str,
        *,
        password: str = "",
        timeout: float = 10.0,
        event_timeout: float = 120.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.password = password
        self.timeout = float(timeout)
        self.event_timeout = float(event_timeout)
        self._client = client or httpx.Client(
            timeout=httpx.Timeout(self.timeout, connect=3.0)
        )
        self._owns_client = client is None

    def __repr__(self) -> str:
        return f"OpenCodeHTTPClient(base_url={self.base_url!r})"

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _headers(self) -> dict[str, str]:
        return _auth_header(self.password)

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        response = self._client.request(
            method,
            f"{self.base_url}{path}",
            json=json_body,
            params=params,
            headers=self._headers(),
            timeout=httpx.Timeout(timeout or self.timeout, connect=3.0),
        )
        if response.status_code >= 400:
            raise OpenCodeHTTPError(
                f"OpenCode HTTP {response.status_code}: {response.text[:500]}",
                status=response.status_code,
                body=response.text,
            )
        if not response.content:
            return {}
        try:
            payload = response.json()
        except json.JSONDecodeError as exc:
            raise OpenCodeHTTPError("OpenCode devolvió JSON inválido") from exc
        return payload if isinstance(payload, dict) else {"data": payload}

    # ------------------------------------------------------------------ sessions
    def info(self) -> dict[str, Any]:
        return self._request("GET", "/api/info")

    def create_session(
        self,
        *,
        title: str = "",
        model: str | dict[str, Any] | None = None,
        agent: str = "",
    ) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if title:
            body["title"] = title
        if model:
            body["model"] = parse_model_ref(model)
        if agent:
            body["agent"] = agent
        payload = self._request("POST", "/api/session", json_body=body)
        data = payload.get("data")
        return data if isinstance(data, dict) else payload

    def set_instruction(self, session_id: str, key: str, value: Any) -> dict[str, Any]:
        return self._request(
            "PUT",
            f"/api/experimental/session/{session_id}/instructions/entries/{key}",
            json_body={"value": value},
        )

    def set_model(self, session_id: str, model: str | dict[str, Any]) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/api/session/{session_id}/model",
            json_body={"model": parse_model_ref(model)},
        )

    def prompt(
        self,
        session_id: str,
        text: str,
        *,
        message_id: str = "",
        delivery: str = "",
        resume: bool | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"text": text}
        if message_id:
            body["id"] = message_id
        if delivery:
            body["delivery"] = delivery
        if resume is not None:
            body["resume"] = resume
        if metadata:
            body["metadata"] = metadata
        return self._request(
            "POST",
            f"/api/session/{session_id}/prompt",
            json_body=body,
        )

    def interrupt(self, session_id: str, *, resume: bool = False) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/api/session/{session_id}/interrupt",
            params={"resume": "true" if resume else "false"},
        )

    def generate_text(
        self,
        prompt: str,
        *,
        model: str | dict[str, Any] | None = None,
    ) -> str:
        body: dict[str, Any] = {"prompt": prompt}
        if model:
            body["model"] = parse_model_ref(model)
        payload = self._request(
            "POST",
            "/api/experimental/generate/text",
            json_body=body,
            timeout=max(self.timeout, 60.0),
        )
        data = payload.get("data")
        if isinstance(data, dict):
            return str(data.get("text") or "").strip()
        return ""

    # -------------------------------------------------------------------- events
    def stream_events(
        self,
        *,
        session_id: str = "",
        assistant_message_id: str = "",
        types: Iterable[str] | None = None,
        stop_event: Any | None = None,
        on_open: Callable[[], None] | None = None,
    ) -> Iterator[OpenCodeStreamEvent]:
        params: dict[str, Any] = {"types": list(types or DEFAULT_EVENT_TYPES)}
        headers = self._headers()
        with self._client.stream(
            "GET",
            f"{self.base_url}/api/event",
            params=params,
            headers=headers,
            timeout=httpx.Timeout(self.event_timeout, connect=5.0),
        ) as response:
            if response.status_code >= 400:
                body = response.read().decode("utf-8", errors="replace")
                raise OpenCodeHTTPError(
                    f"OpenCode event stream {response.status_code}: {body[:500]}",
                    status=response.status_code,
                    body=body,
                )
            if on_open is not None:
                try:
                    on_open()
                except Exception:
                    pass
            for payload in parse_sse_lines(response.iter_lines()):
                if stop_event is not None and getattr(stop_event, "is_set", lambda: False)():
                    return
                event = event_from_payload(payload)
                if session_id and event.session_id and event.session_id != session_id:
                    continue
                if (
                    assistant_message_id
                    and event.assistant_message_id
                    and event.assistant_message_id != assistant_message_id
                ):
                    continue
                yield event


def stream_turn(
    client: OpenCodeHTTPClient,
    session_id: str,
    text: str,
    *,
    stop_event: Any | None = None,
    assistant_message_id: str = "",
) -> Iterator[str]:
    """Yield text deltas for one turn, filtering by session and message id."""
    turn = OpenCodeTurn(session_id, assistant_message_id=assistant_message_id)
    client.prompt(session_id, text)
    for event in client.stream_events(
        session_id=session_id,
        assistant_message_id=turn.assistant_message_id,
        stop_event=stop_event,
    ):
        delta = turn.accept(event)
        if delta:
            yield delta
        if event.type in {
            "session.text.ended",
            "session.execution.succeeded",
            "session.execution.failed",
            "session.execution.interrupted",
            "session.idle",
            "session.error",
        }:
            if turn.ended or event.type != "session.text.ended":
                return
