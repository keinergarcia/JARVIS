from __future__ import annotations

from pathlib import Path

from jarvis.memory.semantic import SemanticMemory


def test_remember_and_search(tmp_path: Path):
    memory = SemanticMemory(tmp_path / "memory.db")
    memory.remember(scope="user", key="ciudad", value="Madrid")
    memory.remember(scope="user", key="trabajo", value="Ingeniero de software")

    results = memory.search("¿Dónde vivo? Madrid")
    assert results
    assert any(item["key"] == "ciudad" for item in results)


def test_new_value_supersedes_old(tmp_path: Path):
    memory = SemanticMemory(tmp_path / "memory.db")
    first = memory.remember(scope="user", key="ciudad", value="Madrid")
    second = memory.remember(scope="user", key="ciudad", value="Barcelona")

    assert first["id"] != second["id"]
    active = memory.profile("user")
    assert len(active) == 1
    assert active[0]["value"] == "Barcelona"
    assert memory.get(first["id"])["superseded_by"] == second["id"]


def test_same_value_different_key_is_deduplicated(tmp_path: Path):
    memory = SemanticMemory(tmp_path / "memory.db")
    first = memory.remember(scope="user", key="ciudad", value="Madrid")
    second = memory.remember(scope="user", key="residencia", value="Madrid")
    assert first["id"] == second["id"]
    assert len(memory.profile("user")) == 1


def test_scope_isolation(tmp_path: Path):
    memory = SemanticMemory(tmp_path / "memory.db")
    memory.remember(scope="user", key="proyecto", value="JARVIS")
    memory.remember(scope="agent:coder", key="proyecto", value="otro")
    assert len(memory.profile("user")) == 1
    assert len(memory.profile("agent:coder")) == 1


def test_episodes_and_consolidation(tmp_path: Path):
    memory = SemanticMemory(tmp_path / "memory.db")
    memory.remember_episode("El usuario pidió investigar portátiles", scope="user")
    assert memory.stats()["episodes"] == 1
    results = memory.search("portátiles")
    assert any(item["type"] == "episode" for item in results)

    memory.remember(scope="user", key="a", value="mismo valor")
    memory.remember(scope="user", key="b", value="mismo valor")
    result = memory.consolidate("user")
    assert "merged" in result
    assert len(memory.profile("user")) == 1


def test_optional_embeddings(tmp_path: Path):
    memory = SemanticMemory(
        tmp_path / "memory.db",
        embed=lambda text: [1.0, 0.0, 0.0],
    )
    memory.remember(scope="user", key="color", value="azul")
    results = memory.search("tono preferido")
    assert results
    assert results[0]["semantic"] == 1.0


def test_forget(tmp_path: Path):
    memory = SemanticMemory(tmp_path / "memory.db")
    fact = memory.remember(scope="user", key="temporal", value="borrar")
    assert memory.forget(fact["id"]) is True
    assert memory.profile("user") == []
