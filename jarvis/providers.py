"""Generic AI provider registry with key-prefix detection.

Any OpenAI-compatible endpoint is supported, plus Anthropic's native protocol.
Keys are stored in ``data/secrets.json``; the registry only stores a reference
to the secret name, never the key itself.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import DATA_DIR, ensure_dirs
from .secretstore import get as get_secret, masked as masked_secret, set_secret, delete as delete_secret
from .util import new_id

_PATH = DATA_DIR / "providers.json"
_LOCK = threading.RLock()

DEFAULT_MODELS = {
    "gemini": "gemini-2.5-flash",
    "openai": "gpt-4o-mini",
    "openrouter": "google/gemini-2.5-flash",
    "anthropic": "claude-sonnet-4-5",
    "groq": "llama-3.3-70b-versatile",
    "xai": "grok-3-mini",
    "nvidia": "meta/llama-3.1-8b-instruct",
    "huggingface": "meta-llama/Llama-3.1-8B-Instruct",
    "ollama": "qwen3:8b",
    "custom": "",
}

DEFAULT_BASE_URLS = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "anthropic": "https://api.anthropic.com",
    "groq": "https://api.groq.com/openai/v1",
    "xai": "https://api.x.ai/v1",
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "huggingface": "https://router.huggingface.co/v1",
    "ollama": "http://127.0.0.1:11434",
    "custom": "",
}

LABELS = {
    "gemini": "Google Gemini",
    "openai": "OpenAI",
    "openrouter": "OpenRouter",
    "anthropic": "Anthropic Claude",
    "groq": "Groq",
    "xai": "xAI Grok",
    "nvidia": "NVIDIA NIM",
    "huggingface": "HuggingFace",
    "ollama": "Ollama local",
    "custom": "API compatible",
}

#: Prefix rules, most specific first. `sk-` alone is ambiguous, so OpenAI is
#: only a fallback and the user can always override URL/model.
_KEY_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^sk-ant-", re.I), "anthropic"),
    (re.compile(r"^sk-or-", re.I), "openrouter"),
    (re.compile(r"^sk-proj-", re.I), "openai"),
    (re.compile(r"^sk-svcacct-", re.I), "openai"),
    (re.compile(r"^AIza[0-9A-Za-z_\-]{20,}", re.I), "gemini"),
    (re.compile(r"^gsk_", re.I), "groq"),
    (re.compile(r"^xai-", re.I), "xai"),
    (re.compile(r"^nvapi-", re.I), "nvidia"),
    (re.compile(r"^hf_", re.I), "huggingface"),
    (re.compile(r"^sk-", re.I), "openai"),
)


@dataclass(slots=True)
class ProviderRecord:
    id: str
    label: str
    protocol: str  # openai | anthropic | ollama
    base_url: str
    model: str
    enabled: bool = True
    priority: int = 50
    tags: list[str] = field(default_factory=lambda: ["chat", "cloud"])
    created_at: float = field(default_factory=time.time)

    @property
    def secret_name(self) -> str:
        return f"provider_{self.id}_api_key"

    def to_public(self) -> dict[str, Any]:
        configured = bool(get_secret(self.secret_name))
        return {
            "id": self.id,
            "label": self.label,
            "protocol": self.protocol,
            "base_url": self.base_url,
            "model": self.model,
            "enabled": self.enabled,
            "priority": self.priority,
            "tags": self.tags,
            "key_configured": configured,
            "key_masked": masked_secret(self.secret_name),
            "custom": True,
        }


def _load() -> list[ProviderRecord]:
    if not _PATH.exists():
        return []
    try:
        raw = json.loads(_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    records: list[ProviderRecord] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        try:
            records.append(
                ProviderRecord(
                    id=str(item["id"]),
                    label=str(item.get("label") or "API"),
                    protocol=str(item.get("protocol") or "openai"),
                    base_url=str(item.get("base_url") or ""),
                    model=str(item.get("model") or ""),
                    enabled=bool(item.get("enabled", True)),
                    priority=int(item.get("priority", 50)),
                    tags=[str(tag) for tag in (item.get("tags") or ["chat", "cloud"])],
                    created_at=float(item.get("created_at", time.time())),
                )
            )
        except Exception:
            continue
    return records


def _save(records: list[ProviderRecord]) -> None:
    ensure_dirs()
    _PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = [
        {
            "id": record.id,
            "label": record.label,
            "protocol": record.protocol,
            "base_url": record.base_url,
            "model": record.model,
            "enabled": record.enabled,
            "priority": record.priority,
            "tags": record.tags,
            "created_at": record.created_at,
        }
        for record in records
    ]
    tmp = _PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, _PATH)


def list_providers(*, enabled: bool | None = None) -> list[ProviderRecord]:
    with _LOCK:
        records = _load()
    if enabled is not None:
        records = [record for record in records if record.enabled == enabled]
    return records


def get_provider(provider_id: str) -> ProviderRecord | None:
    with _LOCK:
        return next((record for record in _load() if record.id == provider_id), None)


def add_provider(
    *,
    label: str = "",
    protocol: str = "openai",
    base_url: str = "",
    model: str = "",
    api_key: str = "",
    tags: list[str] | None = None,
    priority: int = 50,
) -> ProviderRecord:
    api_key = (api_key or "").strip()
    provider = (protocol or "openai").strip().lower()
    if provider not in {"openai", "anthropic", "ollama"}:
        provider = "openai"
    base_url = (base_url or DEFAULT_BASE_URLS.get("custom", "")).strip().rstrip("/")
    model = (model or "").strip()
    if not base_url:
        raise ValueError("La URL base es obligatoria")
    if not model:
        raise ValueError("El modelo es obligatorio")
    record = ProviderRecord(
        id=new_id("api"),
        label=(label or "API de IA").strip()[:80],
        protocol=provider,
        base_url=base_url,
        model=model,
        priority=max(1, min(int(priority), 100)),
        tags=list(tags or (["chat", "cloud"] if provider != "ollama" else ["chat", "local"])),
    )
    if api_key:
        set_secret(record.secret_name, api_key)
    with _LOCK:
        records = _load()
        records.append(record)
        _save(records)
    return record


def delete_provider(provider_id: str) -> bool:
    with _LOCK:
        records = _load()
        kept = [record for record in records if record.id != provider_id]
        if len(kept) == len(records):
            return False
        _save(kept)
    record = next((item for item in records if item.id == provider_id), None)
    if record is not None:
        delete_secret(record.secret_name)
    return True


def set_enabled(provider_id: str, enabled: bool) -> bool:
    with _LOCK:
        records = _load()
        record = next((item for item in records if item.id == provider_id), None)
        if record is None:
            return False
        record.enabled = bool(enabled)
        _save(records)
        return True


def _host_label(base_url: str) -> str:
    host = re.sub(r"^https?://", "", base_url or "").split("/")[0].lower()
    if "googleapis" in host:
        return "gemini"
    if "openrouter" in host:
        return "openrouter"
    if "anthropic" in host:
        return "anthropic"
    if "openai" in host:
        return "openai"
    if "groq" in host:
        return "groq"
    if "x.ai" in host:
        return "xai"
    if "nvidia" in host:
        return "nvidia"
    if "huggingface" in host:
        return "huggingface"
    if "localhost" in host or "127.0.0.1" in host:
        return "ollama" if ":11434" in host else "custom"
    return "custom"


def detect(api_key: str = "", *, base_url: str = "", model: str = "") -> dict[str, Any]:
    key = (api_key or "").strip()
    kind = ""
    confidence = "low"
    for pattern, candidate in _KEY_RULES:
        if pattern.search(key):
            kind = candidate
            confidence = "high"
            break
    if not kind and base_url:
        kind = _host_label(base_url)
        confidence = "medium" if kind != "custom" else "low"
    if not kind and model:
        lowered = model.casefold()
        if "gemini" in lowered:
            kind = "gemini"
        elif "claude" in lowered:
            kind = "anthropic"
        elif "grok" in lowered:
            kind = "xai"
        elif "llama" in lowered or "mixtral" in lowered:
            kind = "groq"
        confidence = "medium" if kind else "low"
    if not kind:
        kind = "custom"
    protocol = "anthropic" if kind == "anthropic" else "ollama" if kind == "ollama" else "openai"
    resolved_base = (base_url or DEFAULT_BASE_URLS.get(kind, "")).strip().rstrip("/")
    resolved_model = (model or DEFAULT_MODELS.get(kind, "")).strip()
    return {
        "detected": bool(key or base_url or model),
        "provider": kind,
        "label": LABELS.get(kind, "API de IA"),
        "protocol": protocol,
        "base_url": resolved_base,
        "model": resolved_model,
        "confidence": confidence,
        "note": (
            "Detectado por el formato de la clave."
            if confidence == "high"
            else "No reconocí la clave; revisa la URL y el modelo o edítalos."
        ),
    }
