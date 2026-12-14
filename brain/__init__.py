"""JARVIS BRAIN: local persistent knowledge and memory.

The module intentionally owns a separate SQLite database (``data/brain.db``)
instead of changing the existing ``jarvis.db`` schema. It reads existing voice
turns through ``MemoryStore`` and exposes a small, provider-agnostic service to
the runtime.
"""

from .service import BrainService
from .store import BrainStore

__all__ = ["BrainService", "BrainStore"]
