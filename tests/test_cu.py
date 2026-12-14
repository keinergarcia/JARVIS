from __future__ import annotations

from pathlib import Path

import numpy as np

from jarvis.cu import CUEngine, parse_action


class FakeVLM:
    def __init__(self, replies: list[str]) -> None:
        self.replies = replies
        self.calls = 0

    def __call__(self, image, prompt):
        self.calls += 1
        return self.replies.pop(0) if self.replies else '{"done":true,"summary":"fin"}'


def make_engine(tmp_path: Path, replies: list[str], *, verify_changes: bool = True) -> tuple[CUEngine, list]:
    frame = {"n": 0}
    calls: list[tuple[str, dict]] = []

    def capture():
        frame["n"] += 1
        value = 0 if frame["n"] == 1 or not verify_changes else 255
        return None, np.full((12, 12, 3), value, dtype=np.uint8)

    def automate(action: str, params: dict):
        calls.append((action, params))
        return {"ok": True, "status": "executed"}

    engine = CUEngine(
        capture=capture,
        uia=lambda: {"elements": [], "text": ""},
        ocr=lambda image: "",
        vlm=FakeVLM(replies),
        automate=automate,
        active_window=lambda: {"title": "Test", "process": "test.exe"},
        path=tmp_path / "cu.db",
        max_steps=4,
        max_retries=0,
    )
    return engine, calls


def test_parse_action():
    assert parse_action('{"action":"click","params":{"x":1,"y":2}}')["action"] == "click"
    assert parse_action('```json\n{"done":true,"summary":"ok"}\n```')["done"] is True
    assert parse_action("texto") is None


def test_cu_completes_and_persists(tmp_path: Path):
    engine, calls = make_engine(
        tmp_path,
        [
            '{"thought":"pulsa","action":"click","params":{"x":5,"y":5}}',
            '{"done":true,"summary":"hecho"}',
        ],
    )
    result = engine.run("Pulsa el botón")
    assert result["status"] == "completed"
    assert result["summary"] == "hecho"
    assert calls == [("click", {"x": 5, "y": 5})]
    assert engine.get(result["id"])["steps"][0]["action"] == "click"


def test_cu_rejects_invalid_json(tmp_path: Path):
    engine, _ = make_engine(tmp_path, ["no soy json"])
    result = engine.run("Haz algo")
    assert result["status"] == "failed"
    assert "JSON" in result["error"]


def test_cu_rejects_unknown_action(tmp_path: Path):
    engine, _ = make_engine(tmp_path, ['{"action":"run_shell","params":{}}'])
    result = engine.run("Haz algo")
    assert result["status"] == "failed"
    assert "no permitida" in result["error"]


def test_cu_blocks_without_verifiable_progress(tmp_path: Path):
    engine, _ = make_engine(
        tmp_path,
        ['{"action":"click","params":{"x":1,"y":1}}'],
        verify_changes=False,
    )
    result = engine.run("Haz algo")
    assert result["status"] == "blocked"
    assert "Sin progreso" in result["error"]
