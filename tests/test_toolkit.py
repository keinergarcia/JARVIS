from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from jarvis.safety import ApprovalBroker, PathGuard, SafetyPolicy
from jarvis.toolkit import ToolContext, ToolRegistry, register_builtin_tools
from jarvis.toolkit.builtin import _safe_url


def make_registry(tmp_path: Path, *, approve: bool = True) -> tuple[ToolRegistry, ToolContext]:
    broker = ApprovalBroker(tmp_path / "approvals.db", auto_decide=approve)
    registry = ToolRegistry(
        path=tmp_path / "tools.db",
        approvals=broker,
        safety=SafetyPolicy(),
    )
    register_builtin_tools(registry)
    context = ToolContext(
        workspace=tmp_path,
        paths=PathGuard([tmp_path]),
    )
    return registry, context


def test_builtin_tools_run(tmp_path: Path):
    registry, context = make_registry(tmp_path)
    result = registry.execute("get_time", {}, context=context)
    assert result.ok
    assert "epoch" in result.data

    result = registry.execute("system_info", {}, context=context)
    assert result.ok
    assert "platform" in result.data


def test_write_file_requires_and_gets_approval(tmp_path: Path):
    registry, context = make_registry(tmp_path, approve=True)
    result = registry.execute("write_file", {"path": "nota.txt", "content": "hola"}, context=context)
    assert result.ok
    assert (tmp_path / "nota.txt").read_text(encoding="utf-8") == "hola"
    assert any(run["status"] == "ok" for run in registry.recent_runs())


def test_write_file_denied(tmp_path: Path):
    registry, context = make_registry(tmp_path, approve=False)
    result = registry.execute("write_file", {"path": "nota.txt", "content": "hola"}, context=context)
    assert not result.ok
    assert "Aprobación denegada" in result.error
    assert not (tmp_path / "nota.txt").exists()


def test_write_file_waits_for_human_decision(tmp_path: Path):
    broker = ApprovalBroker(tmp_path / "approvals.db", auto_decide=None, poll_seconds=0.02)
    registry = ToolRegistry(path=tmp_path / "tools.db", approvals=broker, safety=SafetyPolicy())
    register_builtin_tools(registry)
    context = ToolContext(workspace=tmp_path, paths=PathGuard([tmp_path]))
    results: list = []

    def call() -> None:
        results.append(
            registry.execute(
                "write_file",
                {"path": "aprobado.txt", "content": "ok"},
                context=context,
            )
        )

    thread = threading.Thread(target=call)
    thread.start()
    for _ in range(100):
        pending = broker.pending()
        if pending:
            broker.decide(pending[0]["id"], True, by="test")
            break
        time.sleep(0.02)
    thread.join(timeout=3)
    assert results and results[0].ok
    assert (tmp_path / "aprobado.txt").read_text(encoding="utf-8") == "ok"


def test_path_escape_is_denied(tmp_path: Path):
    registry, context = make_registry(tmp_path)
    result = registry.execute("read_file", {"path": "../../outside.txt"}, context=context)
    assert not result.ok
    assert "fuera del espacio" in result.error


def test_shell_is_not_registered(tmp_path: Path):
    registry, _ = make_registry(tmp_path)
    assert "run_shell" not in registry.names()


def test_safe_url_blocks_private_hosts():
    with pytest.raises(ValueError):
        _safe_url("http://127.0.0.1/admin")
    with pytest.raises(ValueError):
        _safe_url("http://localhost/admin")
    with pytest.raises(ValueError):
        _safe_url("file:///C:/Windows/win.ini")


def test_tool_timeout_returns_without_waiting(tmp_path: Path):
    registry, context = make_registry(tmp_path)

    def slow() -> str:
        time.sleep(1.5)
        return "tarde"

    from jarvis.toolkit import ToolSpec
    from jarvis.safety.risk import RiskTier

    registry.register(
        ToolSpec(
            name="slow_tool",
            description="",
            parameters={"type": "object", "properties": {}},
            handler=slow,
            risk=RiskTier.SAFE,
            timeout_s=0.1,
        )
    )
    started = time.perf_counter()
    result = registry.execute("slow_tool", {}, context=context)
    elapsed = time.perf_counter() - started
    assert not result.ok
    assert elapsed < 1.0


def test_desktop_action_delegates_to_existing_gate(tmp_path: Path):
    registry, context = make_registry(tmp_path)

    class FakeAutomation:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict]] = []

        def request(self, action, params, requested_by="agent", wait=True):
            self.calls.append((action, params))
            return {"ok": True, "status": "executed"}

    automation = FakeAutomation()
    context.automation = automation
    result = registry.execute(
        "desktop_action",
        {"action": "focus_window", "params": {"title": "Bloc de notas"}},
        context=context,
    )
    assert result.ok
    assert automation.calls == [("focus_window", {"title": "Bloc de notas"})]


def test_unknown_tool_is_reported(tmp_path: Path):
    registry, context = make_registry(tmp_path)
    result = registry.execute("nope", {}, context=context)
    assert not result.ok
    assert "desconocida" in result.error
