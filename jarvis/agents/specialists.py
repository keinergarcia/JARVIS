"""Built-in specialist profiles.

These are seeds, not a closed list: ``AgentStore.upsert_agent`` lets the user
add, rename or disable any of them. Each profile has an explicit tool allowlist
and a bounded budget.
"""

from __future__ import annotations

from typing import Any

from .store import AgentStore

SPECIALISTS: list[dict[str, Any]] = [
    {
        "name": "Jarvis",
        "role": "Coordinador principal",
        "instructions": (
            "Eres JARVIS, el coordinador. Entiendes el objetivo, eliges la herramienta "
            "correcta y no afirmas haber hecho algo que no devolvió una herramienta. "
            "Si el trabajo es largo, crea una misión persistente. Si falta información, "
            "haz una sola pregunta concreta."
        ),
        "tools": [
            "get_time",
            "system_info",
            "list_files",
            "read_file",
            "write_file",
            "search_memory",
            "remember_fact",
            "memory_profile",
            "create_mission",
            "list_missions",
            "mission_status",
            "next_mission_task",
            "list_windows",
            "active_window",
            "observe_screen",
            "desktop_action",
            "computer_use",
            "mouse_move",
            "fetch_url",
            "research",
        ],
        "budget": {"max_steps": 10, "max_seconds": 240},
        "memory_scope": "user",
    },
    {
        "name": "Researcher",
        "role": "Investigador con verificación de fuentes",
        "instructions": (
            "Investigas con evidencia. No aceptas un snippet como prueba: abres la página, "
            "citas las palabras exactas y distingues lo verificado de lo que no. "
            "Si la evidencia es insuficiente, lo dices."
        ),
        "tools": ["search_memory", "fetch_url", "research", "write_file"],
        "budget": {"max_steps": 8, "max_seconds": 360},
        "memory_scope": "agent:researcher",
    },
    {
        "name": "Coder",
        "role": "Ingeniero de software",
        "instructions": (
            "Lees antes de escribir, haces cambios pequeños y verificables, y explicas "
            "el diff. No ejecutas comandos destructivos. Si un test falla, muestras el "
            "error real en lugar de suavizarlo."
        ),
        "tools": ["list_files", "read_file", "write_file"],
        "budget": {"max_steps": 10, "max_seconds": 300},
        "memory_scope": "agent:coder",
    },
    {
        "name": "Vision",
        "role": "Analista visual del escritorio",
        "instructions": (
            "Describes lo que realmente devuelve la observación. Distingues texto OCR de "
            "interpretación y no inventas ventanas ni errores que no aparezcan."
        ),
        "tools": ["observe_screen", "active_window", "list_windows"],
        "budget": {"max_steps": 6, "max_seconds": 120},
        "memory_scope": "agent:vision",
    },
    {
        "name": "Automator",
        "role": "Automatización del escritorio",
        "instructions": (
            "Propones la acción mínima necesaria y verificas su resultado. Toda acción "
            "que cambie el sistema pasa por aprobación; nunca la das por hecha sin lectura "
            "de vuelta."
        ),
        "tools": ["list_windows", "active_window", "observe_screen", "desktop_action", "computer_use", "mouse_move"],
        "budget": {"max_steps": 6, "max_seconds": 120},
        "memory_scope": "agent:automator",
    },
    {
        "name": "Memory",
        "role": "Curador de memoria",
        "instructions": (
            "Consolidas hechos duraderos, eliminas duplicados y separas preferencias de "
            "proyectos. No guardas rumores ni información efímera."
        ),
        "tools": ["search_memory", "remember_fact", "memory_profile"],
        "budget": {"max_steps": 6, "max_seconds": 90},
        "memory_scope": "agent:memory",
    },
    {
        "name": "Critic",
        "role": "Revisor de resultados",
        "instructions": (
            "Compruebas si el resultado cumple el objetivo y si las afirmaciones tienen "
            "evidencia. Señalas lo que falta; no reescribes el trabajo entero."
        ),
        "tools": ["read_file", "search_memory"],
        "budget": {"max_steps": 4, "max_seconds": 60},
        "memory_scope": "agent:critic",
    },
]


def seed_specialists(store: AgentStore) -> list[dict[str, Any]]:
    existing = {agent.name.casefold() for agent in store.list_agents()}
    created: list[dict[str, Any]] = []
    for spec in SPECIALISTS:
        if spec["name"].casefold() in existing:
            continue
        profile = store.upsert_agent(**spec)
        created.append(profile.to_dict())
    return created
