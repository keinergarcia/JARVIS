from __future__ import annotations

from types import SimpleNamespace

from jarvis.config import load_config
from jarvis.perception.vlm import LocalVLM


def test_status_does_not_report_configured_but_unloaded_vision_model(monkeypatch):
    config = load_config(reload=True).model_copy(deep=True)
    local = LocalVLM(config)
    configured = config.intelligence.lmstudio.model
    runtime_id = f"{configured}:2"
    models = [{"id": runtime_id, "type": "vlm", "state": "not-loaded", "quantization": "Q4_K_M"}]
    monkeypatch.setattr(local, "models", lambda force=False: models)
    monkeypatch.setattr(local, "disk_models", lambda force=False: [])

    assert local.status()["configured_model"] == configured
    assert local.status()["vision_model"] == ""
    assert local.status()["installed"] is False

    models[0]["state"] = "loaded"
    assert local.status()["vision_model"] == runtime_id
    assert local.local_state() == "loaded"


def test_remove_model_unloads_all_instances_and_only_deletes_its_folder(tmp_path, monkeypatch):
    config = load_config(reload=True).model_copy(deep=True)
    config.intelligence.lmstudio.model = "qwen3.8-9b-distill-uncensored-heretic"
    local = LocalVLM(config)
    root = tmp_path / "models"
    model_dir = root / "Qwen" / "qwen-q4"
    model_file = model_dir / "weights.gguf"
    model_file.parent.mkdir(parents=True)
    model_file.write_bytes(b"model")
    unrelated = root / "Other" / "keep.gguf"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_bytes(b"keep")
    monkeypatch.setattr(local, "_lms", lambda: "lms")
    monkeypatch.setattr(local, "_models_root", lambda: root)

    loaded = [
        {"modelKey": config.intelligence.lmstudio.model, "identifier": f"{config.intelligence.lmstudio.model}:2"},
        {"modelKey": config.intelligence.lmstudio.model, "identifier": f"{config.intelligence.lmstudio.model}:3"},
    ]

    def fake_json(_executable, *args):
        if args == ("ls", "--json"):
            return [{
                "type": "llm",
                "vision": True,
                "modelKey": config.intelligence.lmstudio.model,
                "path": "Qwen/qwen-q4/weights.gguf",
                "sizeBytes": 11,
            }]
        if args == ("ps", "--json"):
            return list(loaded)
        raise AssertionError(args)

    monkeypatch.setattr(local, "_lms_json", fake_json)
    unload_calls = []

    def fake_run(command, **_kwargs):
        identifier = command[-1]
        unload_calls.append(identifier)
        loaded[:] = [item for item in loaded if item["identifier"] != identifier]
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("jarvis.perception.vlm.subprocess.run", fake_run)

    result = local.remove_model()

    assert result["ok"] is True
    assert result["freed_bytes"] == len(b"model")
    assert unload_calls == [
        f"{config.intelligence.lmstudio.model}:2",
        f"{config.intelligence.lmstudio.model}:3",
    ]
    assert not model_dir.exists()
    assert unrelated.exists()
