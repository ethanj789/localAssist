"""Tests for first-run files, the settings UI endpoints, the origin guard and
the empty apps/sites list. All files are redirected to a temp dir.

Run: .venv\\Scripts\\python.exe -m tests.test_settings_api
"""
import json
import tempfile
from pathlib import Path

from fastapi import FastAPI
from starlette.testclient import TestClient

import config
from local_guard import LocalGuard, is_allowed
from routes import settings as settings_api
from dictation.command.pipeline import Pipeline
from dictation.command.resolver import Allowlist


def _temp_data() -> Path:
    tmp = Path(tempfile.mkdtemp())
    config.USER_SETTINGS_PATH = tmp / "user_settings.json"
    config.SECRETS_PATH = tmp / "secrets.json"
    config.ALLOWLIST_PATH = tmp / "app_page_allowlist.json"
    return tmp


def _client(local: bool = True) -> TestClient:
    app = FastAPI()
    app.add_middleware(LocalGuard)
    app.include_router(settings_api.router)
    # "testclient" is TestClient's peer address.
    settings_api._LOOPBACK = {"127.0.0.1", "::1"} | ({"testclient"} if local else set())
    return TestClient(app, base_url="http://127.0.0.1:8000")


def test_first_run_files_never_overwrite():
    _temp_data()
    config.SECRETS_PATH.write_text('{"TAVILY_API_KEY": "mine"}', encoding="utf-8")
    config.ensure_data_files()
    assert json.loads(config.USER_SETTINGS_PATH.read_text()) == config.USER_SETTINGS_DEFAULTS
    assert set(json.loads(config.ALLOWLIST_PATH.read_text())["sites"]) == {"youtube", "twitch", "reddit", "github"}
    assert config.SECRETS_PATH.read_text() == '{"TAVILY_API_KEY": "mine"}'
    config.SECRETS_PATH.unlink()
    config.ensure_data_files()
    assert json.loads(config.SECRETS_PATH.read_text()) == dict.fromkeys(config.SECRET_NAMES, "")


def test_secrets_are_write_only():
    _temp_data()
    c = _client()
    r = c.post("/api/secrets", json={"TAVILY_API_KEY": " abc123 ", "OTHER": "x"})
    assert r.json()["TAVILY_API_KEY"] is True
    assert "abc123" not in r.text + c.get("/api/secrets").text
    assert config.get_secret("TAVILY_API_KEY") == "abc123"
    assert "OTHER" not in config.SECRETS_PATH.read_text()
    assert c.post("/api/secrets", json={"TAVILY_API_KEY": ""}).json()["TAVILY_API_KEY"] is False
    config.SECRETS_PATH.write_text("{broken", encoding="utf-8")
    assert c.post("/api/secrets", json={"GNEWS_API_KEY": "y"}).status_code == 400
    assert config.SECRETS_PATH.read_text() == "{broken"


def test_sensitive_endpoints_need_local_client():
    _temp_data()
    c = _client(local=False)
    assert c.get("/api/secrets").status_code == 403
    assert c.put("/api/allowlist", json={"apps": {}, "sites": {}}).status_code == 403
    assert c.post("/api/settings", json={"workspace_path": "C:\\x"}).status_code == 403
    assert c.post("/api/settings", json={"lean": {"prompt": True}}).status_code == 200


def test_workspace_validated():
    tmp = _temp_data()
    c = _client()
    for bad in ("nope", str(tmp / "missing"), str(Path.home()), tmp.anchor):
        assert c.post("/api/settings", json={"workspace_path": bad}).status_code == 400, bad
    assert c.post("/api/settings", json={"workspace_path": str(tmp)}).status_code == 200
    assert c.post("/api/settings", json={"workspace_path": ""}).status_code == 200


def test_allowlist():
    tmp = _temp_data()
    c = _client()
    lnk = tmp / "App.lnk"
    lnk.write_bytes(b"")
    r = c.put("/api/allowlist", json={"apps": {"app": f'"{lnk}"'}, "sites": {"gh": "github.com"}})
    assert r.json() == {"apps": {"app": str(lnk)}, "sites": {"gh": "https://github.com"}}, r.text
    assert c.get("/api/allowlist").json() == {**r.json(), "search": config.ALLOWLIST_DEFAULTS["search"]}
    lnk.unlink()  # a saved entry whose shortcut vanished doesn't block saving
    assert c.put("/api/allowlist", json=r.json()).status_code == 200

    # the hand-edited "search" section survives a save from the UI
    search = {"wiki": "https://w.example/?q={}"}
    config.write_json(config.ALLOWLIST_PATH, {"apps": {}, "sites": {}, "search": search})
    c.put("/api/allowlist", json={"apps": {}, "sites": {"a": "a.com"}})
    assert json.loads(config.ALLOWLIST_PATH.read_text())["search"] == search

    body = {"apps": {}, "sites": {}, "search": {"w": "w.example/?q={}"}}
    assert c.put("/api/allowlist", json=body).json()["search"] == {"w": "https://w.example/?q={}"}
    for bad in ({"w": "https://w.example"}, {"w": "file:///{}"}, {"w": "a.com/{}", "W": "b.com/{}"}):
        assert c.put("/api/allowlist", json={**body, "search": bad}).status_code == 400, bad
    for bad in (
        {"apps": {"x": "C:\\Windows\\System32\\cmd.exe"}, "sites": {}},
        {"apps": {}, "sites": {"x": "file:///C:/a"}},
        {"apps": {}, "sites": {"a": "a.com", "A": "b.com"}},
    ):
        assert c.put("/api/allowlist", json=bad).status_code == 400, bad


def test_origin_guard():
    assert is_allowed("127.0.0.1:8000", None)
    assert is_allowed("localhost:8000", "http://localhost:8000")
    assert is_allowed("192.168.1.5:8000", "http://192.168.1.5:8000")
    assert is_allowed("localhost:8000", "chrome-extension://abc")
    assert not is_allowed("localhost:8000", "https://evil.example")
    assert not is_allowed("localhost:8000", "null")
    assert not is_allowed("evil.example:8000", "http://evil.example:8000")
    _temp_data()
    r = _client().post("/api/settings", content=b"{}", headers={"origin": "https://evil.example"})
    assert r.status_code == 403


def test_empty_list_opens_nothing():
    class Fake:
        def classify(self, text):
            return "open", 0.9

    assert Pipeline(Fake(), Allowlist({}, {}), "").parse("open steam") == []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
