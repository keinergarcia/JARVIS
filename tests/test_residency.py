from __future__ import annotations

from jarvis.config import load_config
from jarvis.runtime.residency import ResidencyManager


class FakeVLM:
    def __init__(self) -> None:
        self.loaded = "a"
        self.calls: list[str] = []

    def models(self, force: bool = False):
        return [
            {
                "id": "a",
                "type": "vlm",
                "state": "loaded" if self.loaded == "a" else "not-loaded",
                "max_context_length": 4096,
                "quantization": "Q4_K_M",
                "size_bytes": 6_000_000_000,
            },
            {
                "id": "b",
                "type": "llm",
                "state": "loaded" if self.loaded == "b" else "not-loaded",
                "size_bytes": 5_000_000_000,
            },
        ]

    def ensure_loaded(self, model: str):
        self.calls.append(f"load:{model}")
        self.loaded = model
        return True, "ok"

    def unload(self):
        self.calls.append("unload")
        self.loaded = ""
        return {"ok": True}


def test_residency_reports_budget_and_warning():
    vlm = FakeVLM()
    manager = ResidencyManager(load_config(reload=True), vlm=vlm, budget_gb=7.2)
    status = manager.status()
    assert status["used_gb"] == 6.0
    assert status["headroom_gb"] == 1.2
    assert status["loaded_count"] == 1
    assert "warning" in status


def test_residency_releases_before_switching():
    vlm = FakeVLM()
    manager = ResidencyManager(load_config(reload=True), vlm=vlm, budget_gb=7.2)
    result = manager.ensure("b")
    assert result["ok"] is True
    assert "unload" in vlm.calls
    assert "load:b" in vlm.calls
    assert result["status"]["loaded_count"] == 1
