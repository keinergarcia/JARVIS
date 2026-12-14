"""Deep research with deterministic evidence verification."""

from .runner import DuckDuckGoSearch, ResearchRunner, SearchHit
from .verify import (
    Finding,
    ResearchReport,
    extract_quote,
    fix_citations,
    quote_support,
    render_report,
)

__all__ = [
    "DuckDuckGoSearch",
    "Finding",
    "ResearchReport",
    "ResearchRunner",
    "SearchHit",
    "extract_quote",
    "fix_citations",
    "quote_support",
    "render_report",
]
