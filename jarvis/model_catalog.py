from __future__ import annotations

from typing import Any

# Modelos de chat para JARVIS. Los precios son USD por millón de tokens.
# `verified=False` significa que este CLI no pudo completar una prueba real;
# el selector lo muestra deshabilitado para no romper una conversación.
CHAT_MODELS: list[dict[str, Any]] = [
    {
        "id": "opencode/muse-ember-1.1-free",
        "label": "Muse Ember 1.1 Free",
        "free": True,
        "input": 0.0,
        "output": 0.0,
        "verified": True,
        "recommended": True,
        "note": "Free verificado; ~4,3 s en prueba de personalidad.",
    },
    {
        "id": "opencode/nemotron-3.5-lightning-free",
        "label": "Nemotron 3.5 Lightning Free",
        "free": True,
        "input": 0.0,
        "output": 0.0,
        "verified": True,
        "recommended": False,
        "note": "Free verificado; ~2,4 s técnico, ~7,9 s con personalidad.",
    },
    {
        "id": "opencode/iceman-free",
        "label": "Iceman Free",
        "free": True,
        "input": 0.0,
        "output": 0.0,
        "verified": True,
        "recommended": False,
        "note": "Free verificado.",
    },
    {
        "id": "opencode/flint-40b-free",
        "label": "Flint 40B Free",
        "free": True,
        "input": 0.0,
        "output": 0.0,
        "verified": True,
        "recommended": False,
        "note": "Free verificado.",
    },
    {
        "id": "opencode/seaglass-alpha-free",
        "label": "Seaglass Alpha Free",
        "free": True,
        "input": 0.0,
        "output": 0.0,
        "verified": True,
        "recommended": False,
        "note": "Free verificado; algo más lento.",
    },
    {
        "id": "lmstudio/qwen3.8-9b-distill-uncensored-heretic",
        "label": "Qwen 3.8 local (LM Studio)",
        "provider": "lmstudio",
        "model": "qwen3.8-9b-distill-uncensored-heretic",
        "free": True,
        "input": 0.0,
        "output": 0.0,
        "verified": True,
        "recommended": False,
        "note": "Local: usa ~7,8 GB de VRAM. Se carga al seleccionar y se mide.",
    },
    {
        "id": "opencode-go/mimo-v2.6-flash",
        "label": "MiMo-V2.6-Flash",
        "free": False,
        "input": 0.14,
        "output": 0.28,
        "verified": True,
        "recommended": False,
        "note": "Barato verificado; ~7,4 s con personalidad.",
    },
    {
        "id": "opencode-go/deepseek-v4.1-flash",
        "label": "DeepSeek V4.1 Flash",
        "free": False,
        "input": 0.15,
        "output": 0.60,
        "verified": True,
        "recommended": False,
        "note": "Barato verificado; ~3,4 s en prueba de chat.",
    },
    {
        "id": "opencode-go/glm-5.3-flash",
        "label": "GLM-5.3-Flash",
        "free": False,
        "input": 0.15,
        "output": 0.50,
        "verified": True,
        "recommended": False,
        "note": "Barato verificado; también es el modelo de visión.",
    },
    {
        "id": "opencode-go/muse-spark-1.3-contributor",
        "label": "Muse Spark 1.3 Contributor",
        "free": False,
        "input": 0.10,
        "output": 0.20,
        "verified": False,
        "recommended": False,
        "note": "El CLI devolvió error en la prueba; no se ofrece para conversar.",
    },
    {
        "id": "opencode/mimo-v2.6-flash-free",
        "label": "MiMo-V2.6-Flash Free",
        "free": True,
        "input": 0.0,
        "output": 0.0,
        "verified": False,
        "recommended": False,
        "note": "El CLI devolvió error en la prueba; no se ofrece.",
    },
    {
        "id": "opencode/deepseek-v4.1-flash-free",
        "label": "DeepSeek V4.1 Flash Free",
        "free": True,
        "input": 0.0,
        "output": 0.0,
        "verified": False,
        "recommended": False,
        "note": "El CLI devolvió error en la prueba; no se ofrece.",
    },
]

DEFAULT_CHAT_MODEL = "opencode/muse-ember-1.1-free"
LOCAL_CHAT_MODEL = "lmstudio/qwen3.8-9b-distill-uncensored-heretic"
VISION_MODEL = "opencode-go/glm-5.3-flash"
PROBE_MAX_SECONDS = 30.0


def get_chat_model(model_id: str) -> dict[str, Any] | None:
    return next((item for item in CHAT_MODELS if item["id"] == model_id), None)
