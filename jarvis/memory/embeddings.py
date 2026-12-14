"""Local embeddings through LM Studio / an OpenAI-compatible endpoint.

No cloud and no new dependency: the model runs in LM Studio (or any local
OpenAI-compatible server) and the embedding is stored in SQLite by
``SemanticMemory``. If no embedding model is configured, semantic memory keeps
working lexically.
"""

from __future__ import annotations

import time
from typing import Any, Callable

import httpx

Transport = Callable[[str, dict[str, Any], dict[str, str], float], dict[str, Any]]


class LocalEmbeddings:
    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        api_key_env: str = "",
        timeout_s: float = 30.0,
        transport: Transport | None = None,
    ) -> None:
        self.base_url = (base_url or "http://127.0.0.1:1234/v1").rstrip("/")
        self.model = (model or "").strip()
        self.api_key_env = api_key_env
        self.timeout_s = max(2.0, float(timeout_s))
        self.transport = transport or self._http_transport
        self._last_error = ""

    @property
    def last_error(self) -> str:
        return self._last_error

    def __call__(self, text: str) -> list[float]:
        if not self.model:
            raise RuntimeError("No hay modelo de embeddings configurado")
        headers = {"Content-Type": "application/json"}
        if self.api_key_env:
            import os

            key = os.environ.get(self.api_key_env, "")
            if key:
                headers["Authorization"] = f"Bearer {key}"
        payload = {"model": self.model, "input": str(text or "")}
        try:
            data = self.transport(
                f"{self.base_url}/embeddings",
                payload,
                headers,
                self.timeout_s,
            )
            items = data.get("data") or []
            if not items:
                raise RuntimeError("El endpoint no devolvió embeddings")
            vector = items[0].get("embedding") or []
            if not isinstance(vector, list) or not vector:
                raise RuntimeError("Embedding vacío")
            self._last_error = ""
            return [float(value) for value in vector]
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            raise

    def probe(self) -> dict[str, Any]:
        if not self.model:
            return {"ok": False, "error": "Sin modelo configurado", "model": ""}
        started = time.perf_counter()
        try:
            vector = self("JARVIS embedding probe")
        except Exception as exc:
            return {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "model": self.model,
                "base_url": self.base_url,
            }
        return {
            "ok": True,
            "model": self.model,
            "base_url": self.base_url,
            "dimensions": len(vector),
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }

    @staticmethod
    def _http_transport(
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> dict[str, Any]:
        with httpx.Client(timeout=httpx.Timeout(timeout, connect=5.0)) as client:
            response = client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            return response.json()
