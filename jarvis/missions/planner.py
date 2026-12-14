"""Mission decomposition.

Two planners live here:

* ``plan_goal`` is deterministic and offline. It recognises a handful of goal
  shapes (research, screen, files, memory, system) and otherwise builds a
  three-step plan: retrieve context, reason, write a result.
* ``plan_with_llm`` is used only when a brain callable is supplied. It asks for
  strict JSON and validates every tool name against the registry; a malformed
  plan falls back to the deterministic one instead of executing guesses.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable


@dataclass(slots=True)
class PlannedTask:
    key: str
    title: str
    tool: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    priority: int = 5
    verify_tool: str = ""
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "title": self.title,
            "tool": self.tool,
            "args": self.args,
            "depends_on": self.depends_on,
            "priority": self.priority,
            "verify_tool": self.verify_tool,
            "description": self.description,
        }


def _slug(text: str) -> str:
    value = re.sub(r"[^\w\-]+", "-", text.lower(), flags=re.UNICODE).strip("-")
    return value[:48] or "mision"


def _words(goal: str) -> set[str]:
    return set(re.findall(r"\b[\wáéíóúüñ]+\b", goal.casefold(), flags=re.UNICODE))


RESEARCH_WORDS = {
    "investiga",
    "investigar",
    "investigación",
    "research",
    "busca",
    "buscar",
    "compara",
    "comparar",
    "informe",
    "reporte",
    "fuentes",
    "evidencia",
    "mercado",
    "competencia",
}
SCREEN_WORDS = {"pantalla", "ventana", "error", "interfaz", "ui", "visual", "mira"}
FILE_WORDS = {"archivo", "archivos", "carpeta", "directorio", "lee", "leer", "lista", "listar"}
MEMORY_WORDS = {"recuerda", "memoria", "preferencia", "preferencias", "qué sabes", "que sabes"}
SYSTEM_WORDS = {"sistema", "cpu", "ram", "disco", "proceso", "equipo", "hardware"}


def plan_goal(goal: str) -> list[PlannedTask]:
    text = (goal or "").strip()
    words = _words(text)
    lowered = text.casefold()

    if words & RESEARCH_WORDS:
        return [
            PlannedTask(
                key="research",
                title="Investigar y verificar fuentes",
                tool="research",
                args={"question": text},
                priority=9,
                verify_tool="",
                description="Búsqueda web, lectura de fuentes y verificación de citas.",
            )
        ]

    if words & SCREEN_WORDS:
        return [
            PlannedTask(
                key="observe",
                title="Observar la pantalla actual",
                tool="observe_screen",
                args={"question": text},
                priority=9,
            ),
            PlannedTask(
                key="reason",
                title="Interpretar lo observado",
                tool="",
                args={"prompt": text},
                depends_on=["observe"],
                priority=6,
            ),
        ]

    if words & FILE_WORDS:
        target = _extract_path(text)
        return [
            PlannedTask(
                key="list",
                title="Listar el contenido disponible",
                tool="list_files",
                args={"path": target or ".", "limit": 100},
                priority=8,
            ),
            PlannedTask(
                key="reason",
                title="Responder sobre los archivos",
                tool="",
                args={"prompt": text},
                depends_on=["list"],
                priority=6,
            ),
        ]

    if words & MEMORY_WORDS:
        return [
            PlannedTask(
                key="recall",
                title="Recuperar memoria relevante",
                tool="search_memory",
                args={"query": text, "limit": 8},
                priority=9,
            ),
            PlannedTask(
                key="reason",
                title="Responder con la memoria recuperada",
                tool="",
                args={"prompt": text},
                depends_on=["recall"],
                priority=6,
            ),
        ]

    if words & SYSTEM_WORDS:
        return [
            PlannedTask(
                key="system",
                title="Consultar el estado del sistema",
                tool="system_info",
                args={},
                priority=9,
            ),
            PlannedTask(
                key="reason",
                title="Resumir el estado",
                tool="",
                args={"prompt": text},
                depends_on=["system"],
                priority=6,
            ),
        ]

    # Generic: retrieve context and reason. The result is persisted in the
    # mission checkpoint/result, so no write approval is needed to finish.
    return [
        PlannedTask(
            key="recall",
            title="Recuperar contexto relevante",
            tool="search_memory",
            args={"query": text, "limit": 6},
            priority=7,
        ),
        PlannedTask(
            key="reason",
            title="Razonar y producir el resultado",
            tool="",
            args={"prompt": text},
            depends_on=["recall"],
            priority=6,
        ),
    ]


def _extract_path(text: str) -> str:
    match = re.search(r"([A-Za-z]:\\[^\s\"']+|(?:\.{0,2}/)[^\s\"']+)", text)
    return match.group(1) if match else ""


PLANNING_PROMPT = """Eres el planificador de JARVIS. Descompón el objetivo en tareas ejecutables.

Herramientas disponibles:
{tools}

Devuelve SOLO un objeto JSON con esta forma:
{{"tasks":[{{"key":"t1","title":"...","tool":"nombre","args":{{}},"depends_on":[],"priority":5}}]}}

Reglas:
- Usa solo herramientas de la lista. Si una tarea es razonamiento, usa "tool": "".
- No inventes argumentos que no puedas deducir del objetivo.
- Máximo 8 tareas. Sin ciclos. Devuelve el JSON sin markdown.
"""


def plan_with_llm(
    goal: str,
    tools: Iterable[str],
    llm: Callable[[str], str],
) -> list[PlannedTask]:
    tool_list = ", ".join(sorted(set(tools)))
    prompt = PLANNING_PROMPT.format(tools=tool_list)
    raw = llm(f"{prompt}\n\nObjetivo: {goal}") or ""
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        return plan_goal(goal)
    try:
        payload = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return plan_goal(goal)

    allowed = set(tool_list.split(", ")) if tool_list else set()
    tasks: list[PlannedTask] = []
    for index, item in enumerate(payload.get("tasks") or []):
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or f"t{index + 1}")[:40]
        tool = str(item.get("tool") or "").strip()
        if tool and tool not in allowed:
            tool = ""
        args = item.get("args") if isinstance(item.get("args"), dict) else {}
        deps = [
            str(dep)
            for dep in (item.get("depends_on") or [])
            if isinstance(dep, (str, int))
        ]
        tasks.append(
            PlannedTask(
                key=key,
                title=str(item.get("title") or f"Paso {index + 1}")[:200],
                tool=tool,
                args=args,
                depends_on=deps,
                priority=max(1, min(int(item.get("priority", 5)), 10)),
            )
        )
    if not tasks:
        return plan_goal(goal)
    return tasks[:8]
