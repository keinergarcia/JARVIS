from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from jarvis.config import ensure_token, load_config, save_config
from jarvis.service.app import create_app


def _test_config(tmp_path: Path):
    config = load_config(reload=True).model_copy(deep=True)
    config.vision.enabled = False
    config.vision.continuous = False
    config.voice.enabled = False
    config.dashboard.enabled = False
    # The test asserts the default local-only state regardless of the user's
    # active config file.
    config.privacy.cloud_images = False
    path = tmp_path / "jarvis.test.json"
    save_config(config, path)
    return config, path


def test_api_security_and_websocket(tmp_path: Path, monkeypatch):
    config, config_path = _test_config(tmp_path)
    config.intelligence.provider = "gemini"
    config.intelligence.gemini.model = "gemini-dashboard-test"
    save_config(config, config_path)
    monkeypatch.setenv("JARVIS_CONFIG", str(config_path))
    app = create_app(config)
    token = ensure_token()
    headers = {"X-JARVIS-Token": token}
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/api/status").status_code == 401
        assert client.get("/api/status", headers=headers).status_code == 200
        intelligence = client.get("/api/status", headers=headers).json()["intelligence"]
        assert intelligence["model"] == "gemini-dashboard-test"
        dashboard = client.get("/dashboard")
        assert dashboard.status_code == 200
        assert token[:8] in dashboard.text
        state = client.get("/api/state", headers=headers)
        assert state.status_code == 200
        privacy = client.get("/api/privacy", headers=headers).json()
        assert privacy["cloud_images"] is False
        with client.websocket_connect(f"/ws?token={token}") as ws:
            snapshot = ws.receive_json()
            assert snapshot["type"] == "snapshot"
            assert snapshot["status"]["name"] == "JARVIS"
        bad_cloud = client.patch(
            "/api/privacy",
            headers=headers,
            json={"cloud_images": True, "confirm": False},
        )
        assert bad_cloud.status_code == 400
        retention = client.patch(
            "/api/privacy",
            headers=headers,
            json={"retention_days": 3},
        )
        assert retention.status_code == 200
        assert client.get("/api/privacy", headers=headers).json()["retention_days"] == 3


def test_vision_provider_and_local_controls(tmp_path: Path, monkeypatch):
    config, config_path = _test_config(tmp_path)
    config.intelligence.provider = "gemini"
    save_config(config, config_path)
    monkeypatch.setenv("JARVIS_CONFIG", str(config_path))
    app = create_app(config)
    token = ensure_token()
    headers = {"X-JARVIS-Token": token}
    with TestClient(app) as client:
        runtime = app.state.runtime
        calls: list[str] = []

        def fake_load() -> dict:
            calls.append("load")
            return {"ok": True, "state": "loaded"}

        def fake_unload() -> dict:
            calls.append("unload")
            return {"ok": True, "state": "not-loaded"}

        monkeypatch.setattr(runtime.vlm, "load_local", fake_load)
        monkeypatch.setattr(runtime.vlm, "unload_local", fake_unload)

        vision = client.get("/api/vision", headers=headers)
        assert vision.status_code == 200
        assert "provider_preference" in vision.json()

        switched = client.patch("/api/vision", headers=headers, json={"provider": "local"})
        assert switched.status_code == 200
        assert switched.json()["vision"]["provider"] == "local"
        assert calls == ["load"]

        unloaded = client.post("/api/vision/local/unload", headers=headers)
        assert unloaded.status_code == 200
        assert calls == ["load", "unload"]
        assert unloaded.json()["vision"]["provider"] == "opencode"

        def fake_remove() -> dict:
            return {"ok": True, "model": config.intelligence.lmstudio.model, "freed_bytes": 123}

        monkeypatch.setattr(runtime.vlm, "remove_local", fake_remove)
        removed = client.post("/api/vision/local/remove", headers=headers)
        assert removed.status_code == 200
        assert removed.json()["remove"]["freed_bytes"] == 123
        assert config.intelligence.lmstudio.enabled is False
        assert all(provider.id != "lmstudio" for provider in runtime.gateway.providers)


def test_mcp_tools_are_registered():
    sys.path.insert(0, str(Path(__file__).parents[1] / "mcp-server"))
    import server

    tools = asyncio.run(server.mcp.list_tools())
    names = {tool.name for tool in tools}
    required = {
        "jarvis_get_screen_state",
        "jarvis_get_latest_frame",
        "jarvis_get_monitors",
        "jarvis_get_active_window",
        "jarvis_get_screen_text",
        "jarvis_get_visual_history",
        "jarvis_get_recent_events",
        "jarvis_analyze_screen",
        "jarvis_start_observation",
        "jarvis_stop_observation",
        "jarvis_get_voice_status",
        "jarvis_speak",
        "jarvis_listen",
        "jarvis_execute_desktop_action",
    }
    assert required.issubset(names)
