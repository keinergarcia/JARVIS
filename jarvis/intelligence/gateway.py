"""Model gateway: provider catalog, task routing, health and failover.

The gateway is intentionally small. It speaks the two protocols that cover the
local ecosystem:

* OpenAI-compatible (LM Studio, llama.cpp server, vLLM, LocalAI, hosted APIs);
* Ollama's native ``/api/chat``.

It does not load or unload models; that is the residency layer's job. It does
choose the best *available* provider for a task, skip providers in cooldown,
record latency/tokens and fall through to the next one instead of failing the
turn.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from ..config import DATA_DIR, JarvisConfig, ensure_dirs
from ..events import Event
from .. import providers as provider_registry
from .. import secretstore
from ..util import new_id, safe_json

Transport = Callable[[str, str, dict[str, Any], dict[str, str], float], dict[str, Any]]

SCHEMA = """
CREATE TABLE IF NOT EXISTS model_calls (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    task TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_model_calls_ts ON model_calls(ts DESC);
"""


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    id: str
    kind: str
    base_url: str
    model: str
    api_key_env: str = ""
    api_key: str = ""
    tags: frozenset[str] = frozenset({"chat"})
    priority: int = 50
    timeout_s: float = 120.0
    cost_in: float = 0.0
    cost_out: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "base_url": self.base_url,
            "model": self.model,
            "tags": sorted(self.tags),
            "priority": self.priority,
            "timeout_s": self.timeout_s,
        }


@dataclass(slots=True)
class GatewayResponse:
    text: str
    provider: str
    model: str
    error: str = ""
    latency_ms: int = 0
    usage: dict[str, int] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return bool(self.text) and not self.error

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "provider": self.provider,
            "model": self.model,
            "error": self.error,
            "latency_ms": self.latency_ms,
            "usage": self.usage,
            "ok": self.ok,
        }


def _http_transport(
    method: str,
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
) -> dict[str, Any]:
    import httpx

    with httpx.Client(timeout=httpx.Timeout(timeout, connect=6.0)) as client:
        response = client.request(method, url, json=payload, headers=headers)
        response.raise_for_status()
        return response.json()


def providers_from_config(config: JarvisConfig) -> list[ProviderSpec]:
    providers: list[ProviderSpec] = []
    if config.intelligence.lmstudio.enabled:
        model_name = config.intelligence.lmstudio.model
        tags = {"chat", "fast", "local"}
        if any(marker in model_name.casefold() for marker in ("vl", "vision", "llava", "minicpm", "pixtral")):
            tags.add("vision")
        providers.append(
            ProviderSpec(
                id="lmstudio",
                kind="openai",
                base_url=config.intelligence.lmstudio.base_url.rstrip("/"),
                model=model_name,
                tags=frozenset(tags),
                priority=10,
                timeout_s=float(config.intelligence.lmstudio.timeout_seconds),
            )
        )
    extra = config.intelligence.openai_compatible or {}
    if extra.get("base_url") and extra.get("model"):
        providers.append(
            ProviderSpec(
                id=str(extra.get("id") or "openai_compatible"),
                kind=str(extra.get("kind") or "openai"),
                base_url=str(extra["base_url"]).rstrip("/"),
                model=str(extra["model"]),
                api_key_env=str(extra.get("api_key_env") or ""),
                tags=frozenset(extra.get("tags") or {"chat"}),
                priority=int(extra.get("priority", 40)),
                timeout_s=float(extra.get("timeout_seconds", 120)),
                cost_in=float(extra.get("cost_in", 0.0)),
                cost_out=float(extra.get("cost_out", 0.0)),
            )
        )
    for provider_id, settings in (
        ("gemini", config.intelligence.gemini),
        ("openrouter", config.intelligence.openrouter),
    ):
        if not settings.enabled:
            continue
        key = secretstore.get(f"{provider_id}_api_key") or os.environ.get(
            settings.api_key_env, ""
        )
        if not key:
            continue
        providers.append(
            ProviderSpec(
                id=provider_id,
                kind="openai",
                base_url=settings.base_url.rstrip("/"),
                model=settings.model,
                api_key_env=settings.api_key_env,
                api_key=key,
                tags=frozenset({"chat", "cloud"}),
                priority=20 if provider_id == "gemini" else 30,
                timeout_s=float(settings.timeout_seconds),
            )
        )
    for record in provider_registry.list_providers(enabled=True):
        key = secretstore.get(record.secret_name) or ""
        if record.protocol != "ollama" and not key:
            continue
        tags = set(record.tags) or {"chat"}
        tags.add("chat")
        providers.append(
            ProviderSpec(
                id=record.id,
                kind=record.protocol,
                base_url=record.base_url.rstrip("/"),
                model=record.model,
                api_key=key,
                tags=frozenset(tags),
                priority=int(record.priority),
                timeout_s=120.0,
            )
        )
    return providers


class ModelGateway:
    def __init__(
        self,
        providers: Iterable[ProviderSpec],
        *,
        transport: Transport | None = None,
        bus: Any | None = None,
        path: Path | str | None = None,
        cooldown_s: float = 60.0,
    ) -> None:
        self.providers = list(providers)
        self.transport = transport or _http_transport
        self.bus = bus
        self.cooldown_s = max(1.0, float(cooldown_s))
        self._cooldowns: dict[str, float] = {}
        self._lock = threading.RLock()
        self.path = Path(path) if path else None
        self._conn: sqlite3.Connection | None = None
        if self.path is not None:
            ensure_dirs()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=20)
            self._conn.row_factory = sqlite3.Row
            with self._lock:
                self._conn.executescript(SCHEMA)
                self._conn.commit()

    # ------------------------------------------------------------------ routing
    def _candidates(self, task: str, require: str | None, provider_id: str | None = None) -> list[ProviderSpec]:
        now = time.time()
        available = [
            provider
            for provider in self.providers
            if (not require or require in provider.tags)
            and (not provider_id or provider.id == provider_id)
            and self._cooldowns.get(provider.id, 0.0) <= now
        ]
        if not available:
            # Everything is cooling down; try anyway rather than failing the turn.
            available = [
                provider
                for provider in self.providers
                if (not require or require in provider.tags)
                and (not provider_id or provider.id == provider_id)
            ]
        prefer = {
            "vision": "vision",
            "code": "code",
            "router": "fast",
            "ack": "fast",
            "deep": "deep",
            "mission": "chat",
            "agent": "chat",
        }.get(task, "chat")
        available.sort(
            key=lambda provider: (
                0 if prefer in provider.tags else 1,
                provider.priority,
                provider.id,
            )
        )
        return available

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        task: str = "chat",
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.25,
        max_tokens: int = 2048,
        require: str | None = None,
        provider_id: str | None = None,
    ) -> GatewayResponse:
        candidates = self._candidates(task, require, provider_id)
        if not candidates:
            return GatewayResponse(
                text="",
                provider="",
                model="",
                error="No hay proveedores de modelo configurados",
            )
        last_error = ""
        for provider in candidates:
            started = time.perf_counter()
            try:
                payload = self._payload(provider, messages, tools, temperature, max_tokens)
                headers = {"Content-Type": "application/json"}
                key = provider.api_key or (
                    os.environ.get(provider.api_key_env, "") if provider.api_key_env else ""
                )
                if provider.kind == "anthropic":
                    headers["anthropic-version"] = "2023-06-01"
                    if key:
                        headers["x-api-key"] = key
                elif key:
                    headers["Authorization"] = f"Bearer {key}"
                data = self.transport(
                    "POST",
                    self._url(provider),
                    payload,
                    headers,
                    provider.timeout_s,
                )
                text, usage = self._parse(provider, data)
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                if not text:
                    raise RuntimeError("respuesta vacía")
                self._cooldowns.pop(provider.id, None)
                self._record(provider, task, "ok", elapsed_ms, usage, 0.0, "")
                self._publish(
                    "model.used",
                    f"Modelo {provider.id} respondió en {elapsed_ms} ms",
                    {"provider": provider.id, "model": provider.model, "task": task, "latency_ms": elapsed_ms},
                )
                return GatewayResponse(
                    text=text,
                    provider=provider.id,
                    model=provider.model,
                    latency_ms=elapsed_ms,
                    usage=usage,
                )
            except Exception as exc:
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                last_error = f"{provider.id}: {type(exc).__name__}: {exc}"
                self._cooldowns[provider.id] = time.time() + self.cooldown_s
                self._record(provider, task, "error", elapsed_ms, {}, 0.0, last_error)
                self._publish(
                    "model.failed",
                    f"Modelo {provider.id} falló",
                    {"provider": provider.id, "task": task, "error": last_error[:300]},
                )
        return GatewayResponse(text="", provider="", model="", error=last_error)

    @staticmethod
    def _url(provider: ProviderSpec) -> str:
        base = provider.base_url.rstrip("/")
        if provider.kind == "anthropic":
            if base.endswith("/v1"):
                return base + "/messages"
            return base + "/v1/messages"
        if provider.kind == "ollama":
            return base + "/api/chat"
        return base + "/chat/completions"

    @staticmethod
    def _payload(
        provider: ProviderSpec,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        if provider.kind == "anthropic":
            system = "\n".join(
                str(message.get("content") or "")
                for message in messages
                if message.get("role") == "system"
            ).strip()
            conversation = [
                {
                    "role": "assistant" if message.get("role") == "assistant" else "user",
                    "content": str(message.get("content") or ""),
                }
                for message in messages
                if message.get("role") in {"user", "assistant"}
            ]
            payload = {
                "model": provider.model,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "messages": conversation,
            }
            if system:
                payload["system"] = system
            return payload
        if provider.kind == "ollama":
            payload: dict[str, Any] = {
                "model": provider.model,
                "messages": messages,
                "stream": False,
                "options": {"temperature": temperature, "num_predict": max_tokens},
            }
            if tools:
                payload["tools"] = tools
            return payload
        payload = {
            "model": provider.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = tools
        return payload

    @staticmethod
    def _parse(provider: ProviderSpec, data: dict[str, Any]) -> tuple[str, dict[str, int]]:
        if provider.kind == "anthropic":
            blocks = data.get("content") or []
            text = "\n".join(
                str(block.get("text") or "")
                for block in blocks
                if isinstance(block, dict) and block.get("type") == "text"
            ).strip()
            usage_data = data.get("usage") or {}
            usage = {
                "prompt_tokens": int(usage_data.get("input_tokens") or 0),
                "completion_tokens": int(usage_data.get("output_tokens") or 0),
            }
            return text, usage
        if provider.kind == "ollama":
            message = data.get("message") or {}
            text = str(message.get("content") or "").strip()
            usage = {
                "prompt_tokens": int(data.get("prompt_eval_count") or 0),
                "completion_tokens": int(data.get("eval_count") or 0),
            }
            return text, usage
        choices = data.get("choices") or [{}]
        message = choices[0].get("message") or {}
        text = str(message.get("content") or "").strip()
        usage_data = data.get("usage") or {}
        usage = {
            "prompt_tokens": int(usage_data.get("prompt_tokens") or 0),
            "completion_tokens": int(usage_data.get("completion_tokens") or 0),
        }
        return text, usage

    # ------------------------------------------------------------------ health
    def health(self) -> dict[str, Any]:
        now = time.time()
        return {
            "providers": [
                {
                    **provider.to_dict(),
                    "cooldown_s": max(0, int(self._cooldowns.get(provider.id, 0.0) - now)),
                    "available": self._cooldowns.get(provider.id, 0.0) <= now,
                }
                for provider in self.providers
            ],
            "calls": self.stats(),
        }

    def stats(self) -> dict[str, Any]:
        if self._conn is None:
            return {}
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, COUNT(*) AS n, AVG(latency_ms) AS avg_ms, SUM(cost_usd) AS cost "
                "FROM model_calls GROUP BY status"
            ).fetchall()
        return {
            row["status"]: {
                "calls": int(row["n"]),
                "avg_ms": round(float(row["avg_ms"] or 0), 1),
                "cost_usd": round(float(row["cost"] or 0), 6),
            }
            for row in rows
        }

    def recent(self, limit: int = 30) -> list[dict[str, Any]]:
        if self._conn is None:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM model_calls ORDER BY ts DESC LIMIT ?",
                (max(1, min(int(limit), 200)),),
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------ internal
    def _record(
        self,
        provider: ProviderSpec,
        task: str,
        status: str,
        latency_ms: int,
        usage: dict[str, int],
        cost: float,
        error: str,
    ) -> None:
        if self._conn is None:
            return
        prompt_tokens = int(usage.get("prompt_tokens", 0))
        completion_tokens = int(usage.get("completion_tokens", 0))
        if not cost:
            cost = (
                prompt_tokens / 1_000_000 * provider.cost_in
                + completion_tokens / 1_000_000 * provider.cost_out
            )
        with self._lock:
            self._conn.execute(
                "INSERT INTO model_calls(id, ts, provider, model, task, status, latency_ms, "
                "prompt_tokens, completion_tokens, cost_usd, error) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    new_id("mcl"),
                    time.time(),
                    provider.id,
                    provider.model,
                    task,
                    status,
                    latency_ms,
                    prompt_tokens,
                    completion_tokens,
                    float(cost),
                    error[:2000],
                ),
            )
            self._conn.commit()

    def _publish(self, type_: str, summary: str, data: dict[str, Any]) -> None:
        if self.bus is None:
            return
        try:
            self.bus.publish(Event(type=type_, summary=summary, data=safe_json(data)))
        except Exception:
            pass

    def close(self) -> None:
        if self._conn is not None:
            with self._lock:
                self._conn.close()
                self._conn = None
