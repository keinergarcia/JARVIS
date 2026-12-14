"""Local secret storage for provider API keys.

Keys are written to ``data/secrets.json`` with a best-effort user-only ACL and
are never returned in full by the API. Environment variables remain supported
as a fallback for CI and advanced users.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from .config import DATA_DIR, ensure_dirs

_PATH = DATA_DIR / "secrets.json"
_LOCK = threading.RLock()


def _secure(path: Path) -> None:
    if sys.platform != "win32":
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return
    try:
        user = os.environ.get("USERNAME", "")
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"],
            check=False,
            capture_output=True,
            timeout=10,
        )
    except Exception:
        pass


def _load() -> dict[str, str]:
    if not _PATH.exists():
        return {}
    try:
        value = json.loads(_PATH.read_text(encoding="utf-8"))
        return {str(key): str(item) for key, item in value.items() if isinstance(item, str)}
    except (OSError, json.JSONDecodeError):
        return {}


def _save(values: dict[str, str]) -> None:
    ensure_dirs()
    _PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = _PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(values, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, _PATH)
    _secure(_PATH)


def get(name: str) -> str:
    with _LOCK:
        return _load().get(name, "")


def has(name: str) -> bool:
    return bool(get(name))


def masked(name: str) -> str:
    value = get(name)
    if not value:
        return ""
    return "••••••" + value[-4:]


def set_secret(name: str, value: str) -> None:
    name = (name or "").strip()
    value = (value or "").strip()
    if not name or not value:
        raise ValueError("Nombre y valor del secreto son obligatorios")
    with _LOCK:
        values = _load()
        values[name] = value
        _save(values)


def delete(name: str) -> bool:
    with _LOCK:
        values = _load()
        if name not in values:
            return False
        values.pop(name, None)
        _save(values)
        return True


def status(names: list[str]) -> dict[str, Any]:
    return {
        name: {"configured": has(name), "masked": masked(name)}
        for name in names
    }
