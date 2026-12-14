from __future__ import annotations

from jarvis.config import load_config
from jarvis.models import WindowInfo


def test_window_metadata_is_never_masked():
    config = load_config(reload=True)
    assert not hasattr(config.privacy, "sensitive_window_exclusion")
    window = WindowInfo(
        hwnd=1,
        title="My Vault password",
        process="Vault.exe",
        pid=10,
        exe="C:\\Vault.exe",
    )

    value = window.to_dict()

    assert value["title"] == "My Vault password"
    assert value["process"] == "Vault.exe"
    assert value["exe"] == "C:\\Vault.exe"
