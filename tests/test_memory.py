from __future__ import annotations

import time
from pathlib import Path

from jarvis.memory.store import MemoryStore


def test_event_ocr_and_search(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory.db")
    try:
        store.add_event(
            {
                "id": "evt_1",
                "ts": time.time(),
                "type": "screen.changed",
                "severity": "info",
                "summary": "Cambio en la Bóveda de contraseñas",
                "data": {"window_title": "Bóveda"},
            }
        )
        results = store.search_visual("boveda")
        assert results
        assert results[0]["kind"] == "event"
        store.add_ocr(
            frame_id=None,
            ts=time.time(),
            monitor_index=0,
            text="Error: no se puede conectar al servidor",
            engine="windows-media-ocr",
            language="es-ES",
        )
        ocr_results = store.search_visual("servidor")
        assert any(item["kind"] == "ocr" for item in ocr_results)
        assert store.latest_ocr(0)["text"].startswith("Error")
    finally:
        store.close()


def test_action_lifecycle(tmp_path: Path):
    store = MemoryStore(tmp_path / "actions.db")
    try:
        action = store.create_action("focus_window", {"title": "Test"}, "test", 60)
        assert store.pending_actions()
        decided = store.decide_action(action["id"], "approved")
        assert decided["status"] == "approved"
        store.set_action_result(action["id"], "executed", {"ok": True})
        assert store.get_action(action["id"])["status"] == "executed"
        assert store.pending_actions() == []
    finally:
        store.close()


def test_retention_purges_old_events(tmp_path: Path):
    store = MemoryStore(tmp_path / "retention.db")
    try:
        old_ts = time.time() - 4 * 86400
        store.add_event(
            {
                "id": "evt_old",
                "ts": old_ts,
                "type": "screen.changed",
                "summary": "antiguo",
                "data": {},
            }
        )
        store.add_event(
            {
                "id": "evt_new",
                "ts": time.time(),
                "type": "screen.changed",
                "summary": "nuevo",
                "data": {},
            }
        )
        deleted = store.purge(1, 100)
        assert deleted["events"] >= 1
        ids = [event["id"] for event in store.recent_events(10)]
        assert "evt_new" in ids
        assert "evt_old" not in ids
    finally:
        store.close()
