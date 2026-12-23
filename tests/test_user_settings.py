"""Tests for the general user settings store (config.get/save_user_settings)
and the /api/settings endpoints.

The store is pointed at a temp file so the real user_settings.json is never
touched. The endpoints are mounted on a throwaway FastAPI app so the full
server (MCP, db, index) is never imported.

Run: .venv\\Scripts\\python.exe -m tests.test_user_settings
"""
import json
import tempfile
from pathlib import Path

import config


def _with_temp_store():
    tmp = Path(tempfile.mkdtemp()) / "user_settings.json"
    config.USER_SETTINGS_PATH = tmp
    return tmp


def test_defaults_when_no_file():
    _with_temp_store()
    s = config.get_user_settings()
    assert s["dictation"]["enabled"] is False
    assert s["dictation"]["show_mic_icon"] is False
    assert s["dictation"]["press_delay_ms"] == 750
    assert s["dictation"]["drain_ms"] == 2000
    print("ok test_defaults_when_no_file")


def test_save_roundtrip_and_merge():
    tmp = _with_temp_store()
    merged = config.save_user_settings({"dictation": {"enabled": True}})
    # Patched key changed; untouched keys retain defaults.
    assert merged["dictation"]["enabled"] is True
    assert merged["dictation"]["press_delay_ms"] == 750
    # Persisted to disk and reloadable.
    reloaded = config.get_user_settings()
    assert reloaded["dictation"]["enabled"] is True
    on_disk = json.loads(tmp.read_text())
    assert on_disk["dictation"]["enabled"] is True
    print("ok test_save_roundtrip_and_merge")


def test_unknown_keys_dropped():
    _with_temp_store()
    merged = config.save_user_settings(
        {"dictation": {"enabled": True, "bogus": 123}, "unknown_section": {"x": 1}}
    )
    assert "bogus" not in merged["dictation"]
    assert "unknown_section" not in merged
    print("ok test_unknown_keys_dropped")


def test_type_mismatch_ignored():
    _with_temp_store()
    # enabled must stay a bool; a string patch is rejected, default kept.
    merged = config.save_user_settings({"dictation": {"enabled": "yes"}})
    assert merged["dictation"]["enabled"] is False
    # int/float are interchangeable for numeric fields.
    merged = config.save_user_settings({"dictation": {"drain_ms": 1500}})
    assert merged["dictation"]["drain_ms"] == 1500
    print("ok test_type_mismatch_ignored")


def test_malformed_file_falls_back_to_defaults():
    tmp = _with_temp_store()
    tmp.write_text("{ not valid json")
    s = config.get_user_settings()
    assert s["dictation"]["enabled"] is False
    print("ok test_malformed_file_falls_back_to_defaults")


def test_api_get_and_post():
    _with_temp_store()
    from fastapi import FastAPI
    from starlette.testclient import TestClient

    app = FastAPI()

    @app.get("/api/settings")
    async def _read():
        return config.get_user_settings()

    @app.post("/api/settings")
    async def _write(patch: dict):
        return config.save_user_settings(patch)

    client = TestClient(app)
    got = client.get("/api/settings").json()
    assert got["dictation"]["enabled"] is False
    posted = client.post("/api/settings", json={"dictation": {"enabled": True}}).json()
    assert posted["dictation"]["enabled"] is True
    assert client.get("/api/settings").json()["dictation"]["enabled"] is True
    print("ok test_api_get_and_post")


if __name__ == "__main__":
    test_defaults_when_no_file()
    test_save_roundtrip_and_merge()
    test_unknown_keys_dropped()
    test_type_mismatch_ignored()
    test_malformed_file_falls_back_to_defaults()
    test_api_get_and_post()
    print("\nall user settings tests passed")
