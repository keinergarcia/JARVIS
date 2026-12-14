from __future__ import annotations

from pathlib import Path

import pytest

from jarvis.missions import (
    MissionBudget,
    MissionEngine,
    MissionStatus,
    MissionStore,
    TaskStatus,
    plan_goal,
)
from jarvis.toolkit import ToolResult


class FakeRegistry:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.fail_once: set[str] = set()

    def names(self) -> list[str]:
        return ["echo", "fail"]

    def execute(self, name: str, args: dict, context=None, mission_id: str = "", **kwargs):
        self.calls.append((name, dict(args)))
        if name == "echo":
            return ToolResult(True, data=str(args.get("text", "")))
        if name == "fail":
            if name in self.fail_once:
                self.fail_once.discard(name)
                return ToolResult(False, error="fallo temporal")
            return ToolResult(True, data="recuperado")
        return ToolResult(False, error="desconocida")


def make_engine(tmp_path: Path, registry: FakeRegistry | None = None) -> MissionEngine:
    store = MissionStore(tmp_path / "missions.db")
    return MissionEngine(
        store,
        registry=registry or FakeRegistry(),
        brain=lambda prompt, context: f"razonamiento: {prompt} | {context[:40]}",
    )


def test_mission_runs_dag_and_renders_results(tmp_path: Path):
    registry = FakeRegistry()
    engine = make_engine(tmp_path, registry)
    mission = engine.create(
        "Probar misión",
        plan=[
            {"key": "a", "title": "Primero", "tool": "echo", "args": {"text": "hola"}},
            {
                "key": "b",
                "title": "Segundo",
                "tool": "echo",
                "args": {"text": "{{result:a}}!"},
                "depends_on": ["a"],
            },
        ],
    )
    assert mission.status == MissionStatus.PROPOSED
    with pytest.raises(ValueError):
        engine.run_mission(mission.id)

    engine.approve(mission.id)
    done = engine.run_mission(mission.id)
    assert done.status == MissionStatus.COMPLETED
    assert done.completed_tasks == 2
    assert registry.calls[1][1]["text"] == "hola!"


def test_mission_retries_then_succeeds(tmp_path: Path):
    registry = FakeRegistry()
    registry.fail_once.add("fail")
    engine = make_engine(tmp_path, registry)
    mission = engine.create(
        "Reintentar",
        plan=[{"key": "a", "title": "Fallar una vez", "tool": "fail"}],
    )
    engine.approve(mission.id)
    done = engine.run_mission(mission.id)
    assert done.status == MissionStatus.COMPLETED
    assert done.spent.retries == 1
    assert done.tasks[0].attempts == 2


def test_mission_blocks_after_retries(tmp_path: Path):
    registry = FakeRegistry()

    class AlwaysFail(FakeRegistry):
        def execute(self, name, args, context=None, mission_id: str = "", **kwargs):
            return ToolResult(False, error="siempre falla")

    engine = make_engine(tmp_path, AlwaysFail())
    mission = engine.create(
        "Fallar",
        plan=[{"key": "a", "title": "Fallar", "tool": "fail"}],
    )
    engine.approve(mission.id)
    blocked = engine.run_mission(mission.id)
    assert blocked.status == MissionStatus.BLOCKED
    assert "fallida" in blocked.error.casefold()


def test_mission_budget_blocks(tmp_path: Path):
    engine = make_engine(tmp_path)
    mission = engine.create(
        "Dos pasos con un solo paso de presupuesto",
        budget=MissionBudget(max_steps=1),
        plan=[
            {"key": "a", "title": "A", "tool": "echo", "args": {"text": "a"}},
            {"key": "b", "title": "B", "tool": "echo", "args": {"text": "b"}, "depends_on": ["a"]},
        ],
    )
    engine.approve(mission.id)
    blocked = engine.run_mission(mission.id)
    assert blocked.status == MissionStatus.BLOCKED
    assert "presupuesto" in blocked.error.casefold()
    assert blocked.tasks[0].status == TaskStatus.COMPLETED
    assert blocked.tasks[1].status == TaskStatus.PENDING


def test_recover_resumes_interrupted_mission(tmp_path: Path):
    engine = make_engine(tmp_path)
    mission = engine.create(
        "Recuperar",
        plan=[
            {"key": "a", "title": "A", "tool": "echo", "args": {"text": "a"}},
            {"key": "b", "title": "B", "tool": "echo", "args": {"text": "b"}, "depends_on": ["a"]},
        ],
    )
    engine.approve(mission.id)
    engine.store.update_mission(mission.id, status=MissionStatus.RUNNING)
    engine.store.update_task(mission.tasks[0].id, status=TaskStatus.RUNNING)
    recovered = engine.recover()
    assert recovered["missions"] == 1
    assert engine.store.get_mission(mission.id).status == MissionStatus.QUEUED
    done = engine.run_mission(mission.id)
    assert done.status == MissionStatus.COMPLETED


def test_pause_and_resume(tmp_path: Path):
    engine = make_engine(tmp_path)
    mission = engine.create("Pausar", plan=[{"key": "a", "title": "A", "tool": "echo"}])
    engine.approve(mission.id)
    engine.start(mission.id)
    paused = engine.pause(mission.id)
    assert paused.status == MissionStatus.PAUSED
    resumed = engine.resume(mission.id)
    assert resumed.status == MissionStatus.QUEUED


def test_mission_links_dependencies_declared_out_of_order(tmp_path: Path):
    engine = make_engine(tmp_path)
    mission = engine.create(
        "Dependencia invertida",
        plan=[
            {"key": "b", "title": "B", "tool": "echo", "args": {"text": "b"}, "depends_on": ["a"]},
            {"key": "a", "title": "A", "tool": "echo", "args": {"text": "a"}},
        ],
    )
    tasks = {task.title: task for task in mission.tasks}
    assert tasks["B"].depends_on == [tasks["A"].id]
    engine.approve(mission.id)
    done = engine.run_mission(mission.id)
    assert done.status == MissionStatus.COMPLETED


def test_deleting_a_running_mission_does_not_crash_engine(tmp_path: Path):
    engine = make_engine(tmp_path)

    class DeletingRegistry(FakeRegistry):
        def execute(self, name, args, context=None, mission_id: str = "", **kwargs):
            engine.store.delete_mission(mission_id)
            return ToolResult(True, data="ok")

    engine.registry = DeletingRegistry()
    mission = engine.create(
        "Borrar mientras corre",
        plan=[{"key": "a", "title": "A", "tool": "echo"}],
    )
    engine.approve(mission.id)
    result = engine.run_mission(mission.id)
    assert engine.store.get_mission(mission.id) is None
    assert result.id == mission.id


def test_planner_recognises_research():
    tasks = plan_goal("Investiga el mercado de portátiles y compara fuentes")
    assert tasks
    assert tasks[0].tool == "research"
