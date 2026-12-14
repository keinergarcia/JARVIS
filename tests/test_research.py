from __future__ import annotations

from pathlib import Path

from jarvis.research import (
    ResearchRunner,
    extract_quote,
    fix_citations,
    quote_support,
)

PAGE = (
    "El cielo es azul durante el día. "
    "El agua hierve a 100 grados Celsius al nivel del mar. "
    "La fotosíntesis convierte la luz en energía química."
)


def test_quote_support_exact_partial_missing():
    assert quote_support("El cielo es azul durante el día", PAGE) == "exact"
    assert quote_support("El cielo es azul durante el dia", PAGE) in {"partial", "exact"}
    assert quote_support("Los unicornios existen en Marte", PAGE) == "missing"


def test_fix_citations():
    body = "Afirmación [1], otra [2], inventada [9], combinada [1,9]."
    fixed = fix_citations(body, {1, 2})
    assert "[1]" in fixed
    assert "[2]" in fixed
    assert "[?]" in fixed
    assert "[1]" in fixed


def test_extract_quote_prefers_relevant_sentence():
    quote = extract_quote(PAGE, "agua hierve")
    assert "agua" in quote.casefold()


def test_runner_builds_verified_report(tmp_path: Path):
    def search(query: str, limit: int = 4):
        return [{"title": "Datos del agua", "url": "https://example.com/agua"}]

    def fetch(url: str):
        return PAGE

    runner = ResearchRunner(
        store_path=tmp_path / "research.db",
        search=search,
        fetch=fetch,
        max_sources=3,
        max_seconds=10,
    )
    result = runner.run("¿A qué temperatura hierve el agua?")
    assert result["verified"] >= 1
    assert "https://example.com/agua" in result["report"]
    assert "Citas exactas" in result["report"]
    assert runner.get(result["id"])["question"] == "¿A qué temperatura hierve el agua?"


def test_runner_handles_no_sources(tmp_path: Path):
    runner = ResearchRunner(
        store_path=tmp_path / "research.db",
        search=lambda query, limit=4: [],
        fetch=lambda url: "",
    )
    result = runner.run("Pregunta sin fuentes")
    assert result["findings"] == []
    assert "No se encontraron fuentes" in result["report"]
