"""Persistent mission engine.

The engine is deliberately boring: one ready task at a time, every transition
written to SQLite, every result checkpointed, and a hard budget. It does not
call an LLM by itself; tasks either name a tool or are reasoning steps handled
by the injected ``brain`` callable.

Resume semantics: ``recover()`` turns interrupted ``running`` rows back into
``queued``/``ready``. ``run_mission()`` can then continue from the first
unfinished task, with prior results available through ``{{result:<key>}}``
templates in task arguments.
"""

from __future__ import annotations

import json
import re
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from ..events import Event
from ..util import truncate
from .models import Mission, MissionBudget, MissionStatus, MissionTask, TaskStatus
from .planner import PlannedTask, plan_goal, plan_with_llm
from .store import MissionStore

ALLOWED_MISSION_TRANSITIONS: dict[MissionStatus, set[MissionStatus]] = {
    MissionStatus.PROPOSED: {MissionStatus.APPROVED, MissionStatus.CANCELLED},
    MissionStatus.APPROVED: {MissionStatus.QUEUED, MissionStatus.CANCELLED},
    MissionStatus.QUEUED: {
        MissionStatus.RUNNING,
        MissionStatus.PAUSED,
        MissionStatus.CANCELLED,
    },
    MissionStatus.RUNNING: {
        MissionStatus.PAUSED,
        MissionStatus.BLOCKED,
        MissionStatus.COMPLETED,
        MissionStatus.FAILED,
        MissionStatus.CANCELLED,
    },
    MissionStatus.PAUSED: {MissionStatus.QUEUED, MissionStatus.CANCELLED},
    MissionStatus.BLOCKED: {MissionStatus.QUEUED, MissionStatus.CANCELLED},
    MissionStatus.FAILED: {MissionStatus.QUEUED, MissionStatus.CANCELLED},
    MissionStatus.COMPLETED: set(),
    MissionStatus.CANCELLED: set(),
}


class MissionEngine:
    def __init__(
        self,
        store: MissionStore,
        *,
        registry: Any | None = None,
        brain: Callable[[str, str], str] | None = None,
        verifier: Callable[[MissionTask, str], tuple[bool, str]] | None = None,
        context_factory: Callable[[Mission, MissionTask], Any] | None = None,
        bus: Any | None = None,
        max_workers: int = 2,
        tick_seconds: float = 0.5,
    ) -> None:
        self.store = store
        self.registry = registry
        self.brain = brain
        self.verifier = verifier
        self.context_factory = context_factory
        self.bus = bus
        self.max_workers = max(1, int(max_workers))
        self.tick_seconds = max(0.05, float(tick_seconds))
        self._stop = threading.Event()
        self._scheduler: threading.Thread | None = None
        self._pool: ThreadPoolExecutor | None = None
        self._active: set[str] = set()
        self._lock = threading.RLock()
        self._mission_locks: dict[str, threading.Lock] = {}

    # ------------------------------------------------------------------ events
    def _publish(self, type_: str, mission: Mission, summary: str, **data: Any) -> None:
        self.store.add_event(mission.id, type_, data)
        if self.bus is None:
            return
        try:
            self.bus.publish(
                Event(
                    type=type_,
                    summary=summary,
                    data={"mission_id": mission.id, "title": mission.title, **data},
                )
            )
        except Exception:
            pass

    # ------------------------------------------------------------------ lifecycle
    def recover(self) -> dict[str, int]:
        result = self.store.recover()
        for mission in self.store.list_missions(status=MissionStatus.QUEUED):
            self._publish(
                "mission.recovered",
                mission,
                f"Misión recuperada: {mission.title}",
                tasks=result["tasks"],
            )
        return result

    def create(
        self,
        goal: str,
        *,
        title: str = "",
        budget: Any | None = None,
        acceptance: str = "",
        priority: int = 5,
        metadata: dict[str, Any] | None = None,
        plan: list[PlannedTask] | list[dict[str, Any]] | None = None,
        use_llm_planner: bool = False,
    ) -> Mission:
        goal = (goal or "").strip()
        if not goal:
            raise ValueError("El objetivo de la misión no puede estar vacío")
        if isinstance(budget, dict):
            budget = MissionBudget.from_dict(budget)
        mission = self.store.create_mission(
            title or truncate(goal, 80),
            goal,
            budget=budget,
            acceptance=acceptance,
            priority=priority,
            metadata=metadata,
        )
        if plan is None:
            if use_llm_planner and self.brain is not None:
                tools = self.registry.names() if hasattr(self.registry, "names") else []
                plan = plan_with_llm(
                    goal,
                    tools,
                    lambda prompt: self.brain(prompt, ""),
                )
            else:
                plan = plan_goal(goal)

        key_to_id: dict[str, str] = {}
        created: list[MissionTask] = []
        pending_deps: list[tuple[MissionTask, list[str]]] = []
        for item in plan:
            if isinstance(item, PlannedTask):
                spec = item.to_dict()
            else:
                spec = dict(item)
            key = str(spec.get("key") or f"t{len(created) + 1}")
            depends_on_keys = [str(dep) for dep in spec.get("depends_on") or []]
            task = self.store.add_task(
                mission.id,
                str(spec.get("title") or f"Paso {len(created) + 1}"),
                tool=str(spec.get("tool") or ""),
                args=spec.get("args") if isinstance(spec.get("args"), dict) else {},
                depends_on=[],
                description=str(spec.get("description") or ""),
                priority=int(spec.get("priority", 5)),
                max_retries=mission.budget.max_retries,
                verify_tool=str(spec.get("verify_tool") or ""),
            )
            key_to_id[key] = task.id
            created.append(task)
            pending_deps.append((task, depends_on_keys))
        # Second pass: a plan may name a dependency that appears later; link
        # only after every key exists so ordering cannot silently drop an edge.
        for task, depends_on_keys in pending_deps:
            depends_on = [key_to_id[key] for key in depends_on_keys if key in key_to_id]
            if depends_on:
                self.store.update_task(task.id, depends_on=depends_on)
        mission.checkpoint = {"key_to_id": key_to_id, "results": {}}
        self.store.update_mission(mission.id, checkpoint=mission.checkpoint)
        self._publish(
            "mission.created",
            mission,
            f"Misión creada: {mission.title}",
            tasks=len(created),
        )
        return self.store.get_mission(mission.id) or mission

    def approve(self, mission_id: str) -> Mission:
        mission = self._require(mission_id)
        if mission.status != MissionStatus.PROPOSED:
            raise ValueError(f"La misión no está propuesta: {mission.status.value}")
        self._transition(mission, MissionStatus.APPROVED)
        return self.store.get_mission(mission_id) or mission

    def start(self, mission_id: str) -> Mission:
        mission = self._require(mission_id)
        if mission.status == MissionStatus.PROPOSED:
            self._transition(mission, MissionStatus.APPROVED)
            mission = self._require(mission_id)
        if mission.status == MissionStatus.APPROVED:
            self._transition(mission, MissionStatus.QUEUED)
            mission = self._require(mission_id)
        if mission.status in {MissionStatus.BLOCKED, MissionStatus.FAILED, MissionStatus.PAUSED}:
            self._reset_failed_tasks(mission)
            self._transition(mission, MissionStatus.QUEUED)
            mission = self._require(mission_id)
        if mission.status == MissionStatus.QUEUED:
            self._wake_scheduler()
        return mission

    def pause(self, mission_id: str) -> Mission:
        mission = self._require(mission_id)
        if mission.status in {MissionStatus.QUEUED, MissionStatus.RUNNING}:
            self._transition(mission, MissionStatus.PAUSED)
        return self._require(mission_id)

    def resume(self, mission_id: str) -> Mission:
        mission = self._require(mission_id)
        if mission.status in {
            MissionStatus.PAUSED,
            MissionStatus.BLOCKED,
            MissionStatus.FAILED,
        }:
            self._reset_failed_tasks(mission)
            self._transition(mission, MissionStatus.QUEUED)
            self._wake_scheduler()
        return self._require(mission_id)

    def cancel(self, mission_id: str) -> Mission:
        mission = self._require(mission_id)
        if not mission.status.terminal:
            self._transition(mission, MissionStatus.CANCELLED)
        return self._require(mission_id)

    def _require(self, mission_id: str) -> Mission:
        mission = self.store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"Misión no encontrada: {mission_id}")
        return mission

    def _transition(self, mission: Mission, target: MissionStatus) -> None:
        allowed = ALLOWED_MISSION_TRANSITIONS.get(mission.status, set())
        if target not in allowed:
            raise ValueError(
                f"Transición no permitida: {mission.status.value} -> {target.value}"
            )
        fields: dict[str, Any] = {"status": target}
        now = time.time()
        if target == MissionStatus.RUNNING and mission.started_at is None:
            fields["started_at"] = now
        if target == MissionStatus.COMPLETED:
            fields["completed_at"] = now
        self.store.update_mission(mission.id, **fields)
        self._publish(
            f"mission.{target.value}",
            mission,
            f"Misión {target.value}: {mission.title}",
        )

    def _reset_failed_tasks(self, mission: Mission) -> None:
        for task in mission.tasks:
            if task.status in {TaskStatus.FAILED, TaskStatus.BLOCKED}:
                self.store.update_task(
                    task.id,
                    status=TaskStatus.READY,
                    error="",
                )

    # ------------------------------------------------------------------ next action
    def next_action(self, mission_id: str) -> dict[str, Any]:
        mission = self._require(mission_id)
        task = self.store.next_ready_task(mission_id)
        if task is None:
            pending = [
                item
                for item in mission.tasks
                if item.status not in {TaskStatus.COMPLETED, TaskStatus.CANCELLED}
            ]
            return {
                "mission_id": mission.id,
                "actionable": False,
                "reason": "ALL_TASKS_COMPLETED" if not pending else "WAITING_ON_DEPENDENCIES",
                "mission_status": mission.status.value,
            }
        return {
            "mission_id": mission.id,
            "actionable": True,
            "task": task.to_dict(),
            "reason": "NEXT_TASK_SELECTED",
        }

    # ------------------------------------------------------------------ execution
    def _render_args(self, mission: Mission, args: dict[str, Any]) -> dict[str, Any]:
        results = (mission.checkpoint or {}).get("results", {})
        key_to_id = (mission.checkpoint or {}).get("key_to_id", {})
        id_to_key = {value: key for key, value in key_to_id.items()}

        def replace(value: Any) -> Any:
            if isinstance(value, str):
                def substitute(match: re.Match[str]) -> str:
                    key = match.group(1)
                    if key in results:
                        return str(results[key])
                    # Allow referencing by task id too.
                    task_key = id_to_key.get(key)
                    if task_key and task_key in results:
                        return str(results[task_key])
                    return ""

                return re.sub(r"\{\{result:([\w\-]+)\}\}", substitute, value)
            if isinstance(value, dict):
                return {key: replace(item) for key, item in value.items()}
            if isinstance(value, list):
                return [replace(item) for item in value]
            return value

        return replace(args)

    def _reason(self, mission: Mission, task: MissionTask) -> str:
        if self.brain is None:
            raise RuntimeError(
                "La tarea requiere razonamiento, pero no hay cerebro configurado"
            )
        results = (mission.checkpoint or {}).get("results", {})
        context = "\n\n".join(
            f"[{key}]\n{truncate(str(value), 4000)}" for key, value in results.items()
        )
        prompt = str(task.args.get("prompt") or mission.goal)
        return self.brain(prompt, context)

    def _default_verify(self, task: MissionTask, result: str) -> tuple[bool, str]:
        text = (result or "").strip()
        if not text:
            return False, "Resultado vacío"
        lowered = text.casefold()
        for marker in ("traceback (most recent call last)", "error:", "failed:", "access denied"):
            if marker in lowered[:400]:
                return False, f"El resultado contiene '{marker}'"
        return True, "ok"

    def _execute_task(self, mission: Mission, task: MissionTask) -> tuple[bool | None, str]:
        claimed = self.store.claim_task(task.id)
        if claimed is None:
            return None, "La tarea ya no es ejecutable o la está ejecutando otro worker"
        task = claimed
        started = time.time()
        self._publish(
            "mission.task.started",
            mission,
            f"Tarea iniciada: {task.title}",
            task_id=task.id,
            tool=task.tool,
        )
        try:
            if task.tool:
                if self.registry is None:
                    raise RuntimeError("No hay registro de herramientas")
                args = self._render_args(mission, task.args)
                context = None
                if self.context_factory is not None:
                    context = self.context_factory(mission, task)
                result_obj = self.registry.execute(
                    task.tool,
                    args,
                    context=context,
                    mission_id=mission.id,
                )
                if hasattr(result_obj, "ok"):
                    ok = bool(result_obj.ok)
                    result = (
                        str(result_obj.data)
                        if ok
                        else str(getattr(result_obj, "error", "herramienta falló"))
                    )
                else:
                    ok = True
                    result = str(result_obj)
            else:
                ok = True
                result = self._reason(mission, task)

            elapsed = time.time() - started
            if ok and task.verify_tool and self.registry is not None:
                verify = self.registry.execute(
                    task.verify_tool,
                    {"result": result, "task_id": task.id},
                    context=None,
                    mission_id=mission.id,
                )
                if hasattr(verify, "ok"):
                    ok = bool(verify.ok)
                    if not ok:
                        result = f"Verificación fallida: {getattr(verify, 'error', '')}"

            if ok and self.verifier is not None:
                ok, detail = self.verifier(task, result)
                if not ok:
                    result = f"Verificación fallida: {detail}\n{result}"

            mission = self.store.get_mission(mission.id)
            if mission is None:
                return None, "Misión eliminada durante la ejecución"
            checkpoint = dict(mission.checkpoint or {})
            key_to_id = checkpoint.get("key_to_id", {})
            task_key = next(
                (key for key, task_id in key_to_id.items() if task_id == task.id),
                task.id,
            )
            results = dict(checkpoint.get("results", {}))
            results[task_key] = truncate(result, 30000)
            checkpoint["results"] = results
            spent = mission.spent
            spent.steps += 1
            spent.seconds += elapsed
            self.store.update_mission(
                mission.id,
                checkpoint=checkpoint,
                spent=spent,
                last_heartbeat=time.time(),
            )

            if ok:
                self.store.update_task(
                    task.id,
                    status=TaskStatus.COMPLETED,
                    result=truncate(result, 30000),
                    error="",
                    completed_at=time.time(),
                )
                self._publish(
                    "mission.task.completed",
                    mission,
                    f"Tarea completada: {task.title}",
                    task_id=task.id,
                    elapsed=round(elapsed, 3),
                )
                return True, result

            self.store.update_task(
                task.id,
                status=TaskStatus.FAILED,
                result=truncate(result, 30000),
                error=truncate(result, 4000),
                completed_at=time.time(),
            )
            self._publish(
                "mission.task.failed",
                mission,
                f"Tarea fallida: {task.title}",
                task_id=task.id,
                error=truncate(result, 500),
            )
            return False, result
        except Exception as exc:
            elapsed = time.time() - started
            error = f"{type(exc).__name__}: {exc}"
            self.store.update_task(
                task.id,
                status=TaskStatus.FAILED,
                error=truncate(error, 4000),
                completed_at=time.time(),
            )
            mission = self.store.get_mission(mission.id)
            if mission is None:
                return None, "Misión eliminada durante la ejecución"
            spent = mission.spent
            spent.steps += 1
            spent.seconds += elapsed
            self.store.update_mission(
                mission.id,
                spent=spent,
                last_heartbeat=time.time(),
                error=truncate(error, 4000),
            )
            self._publish(
                "mission.task.failed",
                mission,
                f"Tarea fallida: {task.title}",
                task_id=task.id,
                error=truncate(error, 500),
            )
            return False, error

    def _mission_lock(self, mission_id: str) -> threading.Lock:
        with self._lock:
            lock = self._mission_locks.get(mission_id)
            if lock is None:
                lock = threading.Lock()
                self._mission_locks[mission_id] = lock
            return lock

    def run_mission(self, mission_id: str, *, max_steps: int | None = None) -> Mission:
        # One in-process worker per mission. The scheduler and an explicit API
        # run can race; the atomic task claim protects the DB, this protects
        # the mission state machine from duplicate transitions.
        lock = self._mission_lock(mission_id)
        if not lock.acquire(blocking=False):
            return self._require(mission_id)
        with self._lock:
            self._active.add(mission_id)
        try:
            return self._run_mission(mission_id, max_steps=max_steps)
        finally:
            lock.release()
            with self._lock:
                self._active.discard(mission_id)

    def _run_mission(self, mission_id: str, *, max_steps: int | None = None) -> Mission:
        mission = self._require(mission_id)
        if mission.status == MissionStatus.APPROVED:
            self._transition(mission, MissionStatus.QUEUED)
            mission = self._require(mission_id)
        if mission.status == MissionStatus.PROPOSED:
            raise ValueError("La misión requiere aprobación antes de ejecutarse")
        if mission.status == MissionStatus.PAUSED:
            return mission
        if mission.status.terminal:
            return mission

        if mission.status == MissionStatus.QUEUED:
            self._transition(mission, MissionStatus.RUNNING)
            mission = self._require(mission_id)

        step_limit = mission.budget.max_steps if max_steps is None else max_steps
        started = time.time()
        last_mission = mission
        while True:
            mission = self.store.get_mission(mission_id)
            if mission is None:
                break
            last_mission = mission
            if mission.status != MissionStatus.RUNNING:
                break
            if mission.spent.steps >= step_limit:
                self.store.update_mission(
                    mission.id, error=f"Presupuesto de pasos agotado ({step_limit})"
                )
                self._transition(mission, MissionStatus.BLOCKED)
                break
            if time.time() - (mission.started_at or started) >= mission.budget.max_seconds:
                self.store.update_mission(
                    mission.id,
                    error=f"Presupuesto de tiempo agotado ({mission.budget.max_seconds:.0f}s)",
                )
                self._transition(mission, MissionStatus.BLOCKED)
                break

            task = self.store.next_ready_task(mission_id)
            if task is None:
                pending = [
                    item
                    for item in mission.tasks
                    if item.status not in {TaskStatus.COMPLETED, TaskStatus.CANCELLED}
                ]
                if not pending:
                    self._transition(mission, MissionStatus.COMPLETED)
                else:
                    self.store.update_mission(
                        mission.id,
                        error="Sin tareas ejecutables: dependencias bloqueadas",
                    )
                    self._transition(mission, MissionStatus.BLOCKED)
                break

            ok, result = self._execute_task(mission, task)
            if ok is None:
                # Another worker claimed it; re-read and move on.
                continue
            if ok:
                continue

            mission = self._require(mission_id)
            task = self.store.get_task(task.id)
            if task is not None and task.attempts <= task.max_retries:
                self.store.update_task(task.id, status=TaskStatus.READY, error="")
                spent = mission.spent
                spent.retries += 1
                self.store.update_mission(mission.id, spent=spent)
                self._publish(
                    "mission.task.retry",
                    mission,
                    f"Reintentando tarea: {task.title} ({task.attempts}/{task.max_retries})",
                    task_id=task.id,
                )
                continue
            self.store.update_mission(
                mission.id,
                error=f"Tarea fallida tras reintentos: {task.title if task else task_id}",
            )
            self._transition(mission, MissionStatus.BLOCKED)
            break

        current = self.store.get_mission(mission_id)
        return current if current is not None else last_mission

    # ------------------------------------------------------------------ background
    def start_background(self) -> None:
        if self._scheduler is not None and self._scheduler.is_alive():
            return
        self._stop.clear()
        self._pool = ThreadPoolExecutor(
            max_workers=self.max_workers, thread_name_prefix="jarvis-mission"
        )
        self._scheduler = threading.Thread(
            target=self._scheduler_loop, name="jarvis-mission-scheduler", daemon=True
        )
        self._scheduler.start()

    def _scheduler_loop(self) -> None:
        while not self._stop.is_set():
            try:
                for mission in self.store.list_missions(limit=100):
                    if self._stop.is_set():
                        break
                    if mission.status not in {
                        MissionStatus.QUEUED,
                        MissionStatus.APPROVED,
                    }:
                        continue
                    with self._lock:
                        if mission.id in self._active:
                            continue
                        self._active.add(mission.id)
                    assert self._pool is not None
                    self._pool.submit(self._run_guarded, mission.id)
            except Exception:
                pass
            self._stop.wait(self.tick_seconds)

    def _run_guarded(self, mission_id: str) -> None:
        try:
            self.run_mission(mission_id)
        except Exception:
            traceback.print_exc()
        finally:
            with self._lock:
                self._active.discard(mission_id)

    def _wake_scheduler(self) -> None:
        self._stop.wait(0)  # no-op; the loop polls at tick_seconds

    def stop_background(self) -> None:
        self._stop.set()
        if self._scheduler is not None:
            self._scheduler.join(timeout=5)
            self._scheduler = None
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None
        # Give in-flight missions a short grace period before the runtime
        # closes the SQLite connections they write to.
        deadline = time.time() + 5.0
        while time.time() < deadline:
            with self._lock:
                if not self._active:
                    break
            time.sleep(0.1)

    # ------------------------------------------------------------------ read helpers
    def status(self, mission_id: str, *, events: int = 30) -> dict[str, Any]:
        mission = self._require(mission_id)
        return {
            "mission": mission.to_dict(),
            "events": self.store.events(mission_id, limit=events),
            "next": self.next_action(mission_id),
        }

    def list(self, status: MissionStatus | str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        return [
            mission.to_dict(include_tasks=False)
            for mission in self.store.list_missions(status=status, limit=limit, with_tasks=True)
        ]

    def stats(self) -> dict[str, Any]:
        return self.store.stats()
