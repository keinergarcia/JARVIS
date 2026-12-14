from __future__ import annotations

from pathlib import Path

from jarvis.config import load_config
from jarvis.memory.embeddings import LocalEmbeddings
from jarvis.memory.semantic import SemanticMemory


def test_local_embeddings_probe():
    def transport(url, payload, headers, timeout):
        assert url.endswith("/embeddings")
        assert payload["model"] == "local-embed"
        return {"data": [{"embedding": [0.1, 0.2, 0.3]}]}

    embed = LocalEmbeddings(
        "http://127.0.0.1:1234/v1",
        "local-embed",
        transport=transport,
    )
    assert embed("hola") == [0.1, 0.2, 0.3]
    probe = embed.probe()
    assert probe["ok"] is True
    assert probe["dimensions"] == 3


def test_semantic_memory_uses_local_embeddings(tmp_path: Path):
    def transport(url, payload, headers, timeout):
        return {"data": [{"embedding": [1.0, 0.0, 0.0]}]}

    embed = LocalEmbeddings("http://127.0.0.1:1234/v1", "local-embed", transport=transport)
    memory = SemanticMemory(tmp_path / "memory.db", embed=embed)
    memory.remember(scope="user", key="color", value="azul")
    results = memory.search("tono favorito")
    assert results
    assert results[0]["semantic"] == 1.0


def test_memory_config_defaults_to_lexical():
    config = load_config(reload=True)
    assert config.memory.embedding_model == ""
    assert config.memory.embedding_base_url.startswith("http://127.0.0.1")
