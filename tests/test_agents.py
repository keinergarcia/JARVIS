from __future__ import annotations

from pathlib import Path

from jarvis.agents import AgentRuntime, AgentScheduler, AgentStore, next_run_for, parse_action
from jarvis.agents.models import AgentRoutine
from jarvis.safety.risk import RiskTier
from jarvis.toolkit import ToolResult, ToolSpec


class FakeRegistry:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def schemas(self, names=None):
        return [
            {
                "type": "function",
                "function": {
                    "name": "echo",
                    "description": "Devuelve el texto",
                    "parameters": {"type": "object", "properties": {"text": {"type": "string"}}},
                },
            }
        ]

    def execute(self, name, args, context=None, allowed_tools=None, agent_id="", **kwargs):
        self.calls.append((name, dict(args)))
        if name == "echo":
            return ToolResult(True, data=f"eco:{args.get('text', '')}")
        return ToolResult(False, error="desconocida")


def test_parse_action():
    assert parse_action('{"tool":"echo","args":{"text":"hola"}}')["tool"] == "echo"
    assert parse_action('```json\n{"final":"listo"}\n```')["final"] == "listo"
    assert parse_action("texto normal") is None


def test_agent_loop_executes_tool_then_final(tmp_path: Path):
    store = AgentStore(tmp_path / "agents.db")
    agent = store.upsert_agent(
        name="Tester",
        role="Pruebas",
        instructions="Haz lo que se pide.",
        tools=["echo"],
        budget={"max_steps": 4, "max_seconds": 30},
    )
    registry = FakeRegistry()
    replies = [
        '{"tool":"echo","args":{"text":"hola"}}',
        '{"final":"listo"}',
    ]

    def brain(messages, tools):
        return replies.pop(0)

    runtime = AgentRuntime(store, registry, brain=brain)
    result = runtime.run(agent.id, "Di hola")
    assert result["status"] == "completed"
    assert result["result"] == "listo"
    assert registry.calls == [("echo", {"text": "hola"})]
    assert any(message["role"] == "tool" for message in result["messages"])


def test_agent_rejects_tool_outside_allowlist(tmp_path: Path):
    store = AgentStore(tmp_path / "agents.db")
    agent = store.upsert_agent(
        name="Limitado",
        role="Pruebas",
        instructions="",
        tools=["echo"],
        budget={"max_steps": 2, "max_seconds": 10},
    )

    def brain(messages, tools):
        return '{"tool":"read_file","args":{"path":"x"}}'

    runtime = AgentRuntime(store, FakeRegistry(), brain=brain)
    result = runtime.run(agent.id, "Lee un archivo")
    assert result["status"] == "completed"
    assert "no está concedida" in result["messages"][-1]["result"]


def test_agent_rejects_tool_above_permission_ceiling(tmp_path: Path):
    store = AgentStore(tmp_path / "agents.db")
    agent = store.upsert_agent(
        name="Ceiling",
        role="Pruebas",
        instructions="",
        tools=["write_file"],
        permissions={"max_tier": "safe"},
        budget={"max_steps": 2, "max_seconds": 10},
    )

    class CeilingRegistry(FakeRegistry):
        def get(self, name):
            return ToolSpec(
                name=name,
                description="",
                parameters={},
                handler=lambda: None,
                risk=RiskTier.ASK,
            )

    def brain(messages, tools):
        return '{"tool":"write_file","args":{"path":"x","content":"y"}}'

    runtime = AgentRuntime(store, CeilingRegistry(), brain=brain)
    result = runtime.run(agent.id, "Escribe")
    assert "supera el techo" in result["messages"][-1]["result"]


def test_scheduler_next_run():
    every = AgentRoutine(
        id="r1",
        agent_id="a1",
        name="Cada minuto",
        prompt="hola",
        every_seconds=60,
    )
    assert next_run_for(every, now=1000.0) == 1060.0

    daily = AgentRoutine(
        id="r2",
        agent_id="a1",
        name="Diaria",
        prompt="hola",
        at_time="08:00",
    )
    value = next_run_for(daily, now=1_700_000_000.0)
    assert value is not None and value > 1_700_000_000.0


def test_scheduler_tick_launches_due_routine(tmp_path: Path):
    store = AgentStore(tmp_path / "agents.db")
    agent = store.upsert_agent(name="Rutinario", tools=["echo"], budget={"max_steps": 2})
    calls: list[str] = []

    class FakeRuntime:
        def run(self, agent_id, prompt):
            calls.append(prompt)
            return {"status": "completed", "result": "ok"}

    scheduler = AgentScheduler(store, FakeRuntime())  # type: ignore[arg-type]
    routine = scheduler.add(agent.id, "Prueba", "haz algo", every_seconds=60)
    store.mark_routine_run(routine.id, next_run=0)
    launched = scheduler.tick(now=1000.0)
    assert launched
