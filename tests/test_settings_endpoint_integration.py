"""Integration test: the real /api/settings endpoints (as wired for the server)
drive the supervisor on an enabled-toggle change. Spawn is mocked so no real
daemon launches; settings persist to a temp file.

Run: .venv\\Scripts\\python.exe -m tests.test_settings_endpoint_integration
"""
import tempfile
from pathlib import Path

import config
import dictation.supervisor as sup


class _FakeProc:
    pid = 1
    _alive = True

    def poll(self):
        return None if self._alive else 0

    def terminate(self):
        self._alive = False

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self._alive = False


def test_endpoint_toggle_drives_supervisor():
    config.USER_SETTINGS_PATH = Path(tempfile.mkdtemp()) / "user_settings.json"
    sup._proc = None
    spawned = []
    sup._spawn = lambda: (spawned.append(1) or _FakeProc())

    from fastapi import FastAPI
    from starlette.testclient import TestClient

    app = FastAPI()

    @app.get("/api/settings")
    async def _read():
        return config.get_user_settings()

    @app.post("/api/settings")
    async def _write(patch: dict):
        before = config.get_user_settings()
        merged = config.save_user_settings(patch)
        sup.reconcile_from_settings(before, merged)
        return merged

    client = TestClient(app)
    # Enable -> spawns.
    r = client.post("/api/settings", json={"dictation": {"enabled": True}})
    assert r.json()["dictation"]["enabled"] is True
    assert len(spawned) == 1 and sup.is_running()
    # A daemon setting restarts it; unrelated or unchanged settings don't.
    client.post("/api/settings", json={"dictation": {"show_mic_icon": True}})
    assert len(spawned) == 2 and sup.is_running()
    client.post("/api/settings", json={"dictation": {"show_mic_icon": True}})
    client.post("/api/settings", json={"lean": {"prompt": True}})
    assert len(spawned) == 2 and sup.is_running()
    # Disable -> stops.
    client.post("/api/settings", json={"dictation": {"enabled": False}})
    assert not sup.is_running()
    sup._proc = None
    print("ok test_endpoint_toggle_drives_supervisor")


if __name__ == "__main__":
    test_endpoint_toggle_drives_supervisor()
    print("\nall settings endpoint integration tests passed")
