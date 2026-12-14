"""VRAM-aware model residency.

The RTX 5060 has 8 GB. A chat model, a vision model, Whisper and TTS cannot all
be resident at once, so the runtime needs one place that answers: what is
loaded, how much does it cost, and what must be released before loading
something else.

This layer does not implement inference. It orchestrates the existing LM Studio
controls (``VLMRouter.models`` / ``ensure_loaded`` / ``unload``) and exposes a
budget. If the provider cannot report a size, it is marked as unknown rather
than guessed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DEFAULT_BUDGET_GB = 7.2


@dataclass(slots=True)
class ModelSlot:
    id: str
    provider: str = "lmstudio"
    type: str = ""
    state: str = "unknown"
    max_context: int = 0
    quantization: str = ""
    size_gb: float = 0.0

    @property
    def loaded(self) -> bool:
        return self.state == "loaded"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "provider": self.provider,
            "type": self.type,
            "state": self.state,
            "max_context": self.max_context,
            "quantization": self.quantization,
            "size_gb": round(self.size_gb, 2),
            "loaded": self.loaded,
        }


class ResidencyManager:
    def __init__(
        self,
        config: Any,
        *,
        vlm: Any | None = None,
        budget_gb: float = DEFAULT_BUDGET_GB,
    ) -> None:
        self.config = config
        self.vlm = vlm
        self.budget_gb = max(1.0, float(budget_gb))

    def _models(self) -> list[ModelSlot]:
        if self.vlm is None:
            return []
        try:
            source = getattr(self.vlm, "local", self.vlm)
            raw = source.models(force=True) or []
        except Exception:
            return []
        slots: list[ModelSlot] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            size = 0.0
            for key in ("size_bytes", "size", "file_size"):
                value = item.get(key)
                if isinstance(value, (int, float)) and value > 0:
                    size = float(value) / 1_000_000_000
                    break
            slots.append(
                ModelSlot(
                    id=str(item.get("id") or item.get("model") or "unknown"),
                    type=str(item.get("type") or ""),
                    state=str(item.get("state") or "unknown"),
                    max_context=int(item.get("max_context_length") or item.get("loaded_context_length") or 0),
                    quantization=str(item.get("quantization") or ""),
                    size_gb=size,
                )
            )
        return slots

    def status(self) -> dict[str, Any]:
        models = self._models()
        loaded = [slot for slot in models if slot.loaded]
        used = sum(slot.size_gb for slot in loaded)
        headroom = max(0.0, self.budget_gb - used)
        warning = ""
        if used > self.budget_gb:
            warning = (
                f"Los modelos cargados ocupan ~{used:.1f} GB y el presupuesto es "
                f"{self.budget_gb:.1f} GB. Descarga uno antes de cargar otro."
            )
        elif len(loaded) > 1 and any(slot.type in {"vlm", "vision"} for slot in loaded) and any(
            slot.type not in {"vlm", "vision"} for slot in loaded
        ):
            warning = "Hay un VLM y un LLM cargados a la vez; en 8 GB conviene alternarlos."
        return {
            "budget_gb": self.budget_gb,
            "used_gb": round(used, 2),
            "headroom_gb": round(headroom, 2),
            "loaded_count": len(loaded),
            "models": [slot.to_dict() for slot in models],
            "warning": warning,
            "provider": "lmstudio",
        }

    def ensure(self, model: str, *, kind: str = "llm") -> dict[str, Any]:
        if self.vlm is None:
            return {"ok": False, "error": "No hay gestor de modelos LM Studio"}
        model = (model or "").strip()
        if not model:
            return {"ok": False, "error": "Falta el nombre del modelo"}
        before = self.status()
        # Loading a second large model on 8 GB is the failure mode this exists
        # to prevent. Release the current resident set first when switching.
        if before["loaded_count"] and not any(
            item["id"] == model and item["loaded"] for item in before["models"]
        ):
            self.release()
        try:
            if hasattr(self.vlm, "ensure_loaded"):
                ok, message = self.vlm.ensure_loaded(model)
            elif hasattr(self.vlm, "local") and hasattr(self.vlm.local, "ensure_loaded"):
                ok, message = self.vlm.local.ensure_loaded(model)
            elif hasattr(self.vlm, "load_local"):
                result = self.vlm.load_local()
                ok, message = bool(result.get("ok")), str(result.get("error") or "")
            else:
                return {"ok": False, "error": "El proveedor no sabe cargar modelos"}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "before": before}
        return {"ok": bool(ok), "message": message, "model": model, "kind": kind, "status": self.status()}

    def release(self) -> dict[str, Any]:
        if self.vlm is None:
            return {"ok": False, "error": "No hay gestor de modelos LM Studio"}
        try:
            if hasattr(self.vlm, "unload"):
                result = self.vlm.unload()
            elif hasattr(self.vlm, "unload_local"):
                result = self.vlm.unload_local()
            else:
                return {"ok": False, "error": "El proveedor no sabe descargar modelos"}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return {"ok": bool(result.get("ok")), "result": result, "status": self.status()}
