"""Daemon-side settings access.

Reads the general user settings from the running server's `/api/settings`
endpoint, falling back to the local `user_settings.json` file (and then baked-in
defaults) when the server is unreachable. The daemon only needs the `dictation`
section.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_USER_SETTINGS_PATH = _ROOT / "user_settings.json"

_DEFAULTS = {
    "enabled": False,
    "show_mic_icon": False,
    "hotkey": "ctrl+x",
    "press_delay_ms": 250,
    "drain_ms": 2000,
}


def server_base_url() -> str:
    host = os.getenv("DICTATION_SERVER_HOST", "127.0.0.1")
    port = os.getenv("DICTATION_SERVER_PORT", "8000")
    return f"http://{host}:{port}"


def _from_server() -> dict | None:
    try:
        import httpx

        resp = httpx.get(f"{server_base_url()}/api/settings", timeout=3.0)
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, dict) and isinstance(data.get("dictation"), dict):
            return data["dictation"]
    except Exception:
        return None
    return None


def _from_file() -> dict | None:
    try:
        if _USER_SETTINGS_PATH.exists():
            data = json.loads(_USER_SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("dictation"), dict):
                return data["dictation"]
    except Exception:
        return None
    return None


def load_dictation_settings() -> dict:
    """Return the `dictation` settings section: server first, then file, then
    defaults. Missing keys are filled from defaults so callers can index safely."""
    section = _from_server()
    if section is None:
        section = _from_file()
    merged = dict(_DEFAULTS)
    if isinstance(section, dict):
        for k, v in section.items():
            if k in merged and isinstance(v, type(merged[k])):
                merged[k] = v
            elif k in merged and isinstance(merged[k], (int, float)) and isinstance(v, (int, float)):
                merged[k] = v
    return merged
