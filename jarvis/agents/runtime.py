"""Agent execution loop.

An agent is a profile plus a bounded ReAct loop: the brain answers with a JSON
action (``{"tool": ..., "args": ...}``) or a final answer. Every tool call goes
through the registry, with the agent's allowlist and the global risk gate.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import re
import time
from typing import Any, Callable

from ..util import truncate
from ..safety.risk import RiskTier
from .models import AgentProfile
from .store import AgentStore

_JSON_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)

SYSTEM_TEMPLATE = """{role}

{instructions}

Herramientas disponibles:
{tools}

Memoria relevante:
{memory}

Responde SIEMPRE con un único objeto JSON, sin markdown:
{{"tool": "nombre", "args": {{...}}}}
o, cuando hayas terminado:
{{"final": "respuesta completa para el usuario"}}

Reglas:
- Usa solo las herramientas de la lista.
- No inventes resultados de herramientas.
- Si no necesitas herramientas, responde con "final".
- No pidas confirmación al usuario: el sistema ya la gestiona.
- Presupuesto: máximo {max_steps} pasos.
"""


class AgentRuntime:
    def __init__(
        self,
        store: AgentStore,
        registry: Any,
        *,
        brain: Callable[..., Any] | None = None,
        memory: Any | None = None,
        bus: Any | None = None,
        context_factory: Callable[[AgentProfile, Any], Any] | None = None,
    ) -> None:
        self.store = store
        self.registry = registry
        self.brain = brain
        self.memory = memory
        self.bus = bus
        self.context_factory = context_factory

    def _publish(self, type_: str, summary: str, data: dict[str, Any]) -> None:
        if self.bus is None:
            return
        try:
            from ..events import Event

            self.bus.publish(Event(type=type_, summary=summary, data=data))
        except Exception:
            pass

    # ------------------------------------------------------------------ loop
    def run(
        self,
        agent_id: str,
        prompt: str,
        *,
        context: Any | None = None,
        max_steps: int | None = None,
    ) -> dict[str, Any]:
        profile = self.store.get_agent(agent_id)
        if profile is None:
            raise KeyError(f"Agente no encontrado: {agent_id}")
        if not profile.enabled:
            raise ValueError(f"Agente deshabilitado: {profile.name}")
        if self.brain is None:
            raise RuntimeError("No hay cerebro configurado para los agentes")

        steps_limit = max_steps or int(profile.budget.get("max_steps", 6))
        steps_limit = max(1, min(int(steps_limit), 20))
        seconds_limit = float(profile.budget.get("max_seconds", 120.0))
        run = self.store.create_run(profile.id, prompt, budget=profile.budget)
        started = time.time()

        memory_text = ""
        if self.memory is not None:
            try:
                items = self.memory.search(prompt, scope=profile.scope(), limit=6)
                memory_text = "\n".join(
                    f"- {item.get('key', item.get('type', ''))}: {item.get('value', item.get('content', ''))}"
                    for item in items
                )
            except Exception:
                memory_text = ""

        tools = [
            spec["function"]
            for spec in self.registry.schemas(profile.tools)
            if spec.get("function")
        ]
        system = SYSTEM_TEMPLATE.format(
            role=f"{profile.name} — {profile.role}",
            instructions=profile.instructions.strip(),
            tools=json.dumps(tools, ensure_ascii=False, indent=2) if tools else "(ninguna)",
            memory=memory_text or "(sin memoria relevante)",
            max_steps=steps_limit,
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ]
        self.store.add_message(run.id, role="user", content=prompt)

        final = ""
        status = "completed"
        error = ""
        steps = 0
        for step in range(1, steps_limit + 1):
            steps = step
            if time.time() - started >= seconds_limit:
                final = "Presupuesto de tiempo agotado; devuelvo el progreso disponible."
                status = "timeout"
                break
            try:
                raw = self._call_brain(messages, tools)
            except Exception as exc:
                status = "failed"
                error = f"{type(exc).__name__}: {exc}"
                break
            action = parse_action(raw)
            if action is None or "final" in action:
                final = str(action.get("final")) if action else str(raw or "")
                break
            tool = str(action.get("tool") or "").strip()
            args = action.get("args") if isinstance(action.get("args"), dict) else {}
            if not tool:
                final = str(raw or "")
                break
            allowed = set(profile.tools)
            ceiling_name = str(profile.permissions.get("max_tier", "ask")).lower()
            ceiling = RiskTier(ceiling_name) if ceiling_name in {tier.value for tier in RiskTier} else RiskTier.ASK
            spec = self.registry.get(tool) if hasattr(self.registry, "get") else None
            over_ceiling = bool(spec is not None and spec.risk.order > ceiling.order)
            if tool not in allowed:
                result_text = f"ERROR: la herramienta '{tool}' no está concedida a {profile.name}"
                tool_ok = False
            elif over_ceiling:
                result_text = (
                    f"ERROR: '{tool}' supera el techo de permisos de {profile.name} "
                    f"({spec.risk.value} > {ceiling.value})"
                )
                tool_ok = False
            else:
                if context is None and self.context_factory is not None:
                    context = self.context_factory(profile, run)
                result = self.registry.execute(
                    tool,
                    args,
                    context=context,
                    allowed_tools=allowed,
                    agent_id=profile.id,
                )
                tool_ok = bool(getattr(result, "ok", False))
                result_text = str(getattr(result, "data", result)) if tool_ok else str(
                    getattr(result, "error", result)
                )
            self.store.add_message(
                run.id,
                role="tool",
                tool=tool,
                args=args,
                result=result_text,
            )
            messages.append({"role": "assistant", "content": str(raw or "")})
            messages.append(
                {
                    "role": "user",
                    "content": f"RESULTADO DE {tool} ({'ok' if tool_ok else 'error'}):\n"
                    f"{truncate(result_text, 8000)}",
                }
            )
        else:
            final = final or "Se alcanzó el máximo de pasos sin una respuesta final."

        if status == "completed" and not final:
            final = "El agente terminó sin producir una respuesta."
        self.store.finish_run(
            run.id,
            status=status,
            result=final,
            error=error,
            steps=steps,
        )
        if self.memory is not None and final:
            try:
                self.memory.remember_episode(
                    f"Agente {profile.name} — {prompt}\nResultado: {final}",
                    scope=profile.scope(),
                    role="agent",
                    metadata={"agent_id": profile.id, "run_id": run.id},
                    importance=0.45,
                )
            except Exception:
                pass
        self._publish(
            "agent.completed" if status == "completed" else "agent.failed",
            f"Agente {profile.name}: {status}",
            {
                "agent_id": profile.id,
                "run_id": run.id,
                "status": status,
                "steps": steps,
                "error": truncate(error, 300),
            },
        )
        return {
            "run": self.store.get_run(run.id),
            "agent": profile.to_dict(),
            "result": final,
            "messages": self.store.messages(run.id),
            "status": status,
            "error": error,
        }

    def _call_brain(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> str:
        assert self.brain is not None
        signature = inspect.signature(self.brain)
        positional = [
            parameter
            for parameter in signature.parameters.values()
            if parameter.kind
            in {inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD}
        ]
        if len(positional) >= 2:
            value = self.brain(messages, tools)
        else:
            user = "\n".join(
                f"{message.get('role')}: {message.get('content')}" for message in messages
            )
            value = self.brain(user)
        if inspect.isawaitable(value):
            value = asyncio.run(value)
        if isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False)
        return str(value or "")


def parse_action(text: str) -> dict[str, Any] | None:
    raw = (text or "").strip()
    if not raw:
        return None
    match = _JSON_FENCE.search(raw)
    if match:
        raw = match.group(1)
    else:
        start, end = raw.find("{"), raw.rfind("}")
        if start >= 0 and end > start:
            raw = raw[start : end + 1]
        else:
            return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    if "tool" in payload or "final" in payload:
        return payload
    if "name" in payload and "arguments" in payload:
        return {"tool": payload["name"], "args": payload.get("arguments") or {}}
    if "action" in payload:
        return {"tool": payload["action"], "args": payload.get("action_input") or {}}
    return None
