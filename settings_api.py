"""Endpoints behind the settings UI: general settings, API keys, apps and sites."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

import config
from dictation import supervisor

router = APIRouter()

_LOOPBACK = {"127.0.0.1", "::1"}


def require_local(request: Request) -> None:
    """Dev mode listens on the network; keys and launch paths stay on this PC."""
    if not request.client or request.client.host not in _LOOPBACK:
        raise HTTPException(403, "only available on the computer running localAssist")


@router.get("/api/settings")
async def read_settings():
    return config.get_user_settings()


@router.post("/api/settings")
async def write_settings(patch: dict, request: Request):
    ollama = patch.get("ollama")
    if "workspace_path" in patch or (isinstance(ollama, dict) and "base_url" in ollama):
        require_local(request)
    workspace = patch.get("workspace_path")
    if isinstance(workspace, str) and workspace.strip() and not config.is_valid_workspace(workspace):
        raise HTTPException(400, "That folder can't be used as a workspace. Pick an existing "
                                 "folder that isn't a drive root, your home folder, or a system folder.")
    before = config.get_user_settings()
    merged = config.save_user_settings(patch)
    config.apply_runtime_config(merged)
    try:
        supervisor.reconcile_from_settings(before, merged)
    except Exception as exc:
        logging.warning(f"[dictation] settings reconcile failed (non-fatal): {exc}")
    return merged


@router.get("/api/workspace", dependencies=[Depends(require_local)])
async def read_workspace():
    return {"current": str(config.get_workspace_root())}


@router.get("/api/secrets", dependencies=[Depends(require_local)])
async def read_secrets():
    return config.get_secret_status()


@router.post("/api/secrets", dependencies=[Depends(require_local)])
async def write_secrets(patch: dict[str, str]):
    try:
        config.save_secrets(patch)
    except ValueError:
        raise HTTPException(400, "secrets.json is not valid JSON; fix or delete it first")
    return config.get_secret_status()


class Allowlist(BaseModel):
    apps: dict[str, str]
    sites: dict[str, str]
    search: dict[str, str] | None = None  # None leaves the saved section as is


def _load_allowlist() -> dict:
    try:
        data = json.loads(config.ALLOWLIST_PATH.read_text(encoding="utf-8"))
        return {**({"search": data["search"]} if "search" in data else {}),
                "apps": dict(data.get("apps") or {}), "sites": dict(data.get("sites") or {})}
    except FileNotFoundError:
        return {"apps": {}, "sites": {}}
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(400, "app_page_allowlist.json is not valid; fix or delete it first")


def _web_address(name: str, raw: str) -> str:
    url = raw.strip()
    if "://" not in url:
        url = f"https://{url}"
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise HTTPException(400, f"{name}: not a web address")
    return url


@router.get("/api/allowlist", dependencies=[Depends(require_local)])
async def read_allowlist():
    # Without its own "search" section the daemon uses the defaults, so show those.
    return {"search": config.ALLOWLIST_DEFAULTS["search"], **_load_allowlist()}


@router.put("/api/allowlist", dependencies=[Depends(require_local)])
def write_allowlist(body: Allowlist):
    current = _load_allowlist()
    saved = current["apps"]
    names = [n.strip().casefold() for n in [*body.apps, *body.sites]]
    if not all(names) or len(set(names)) != len(names):
        raise HTTPException(400, "every app and site needs its own name")

    apps = {}
    for name, raw in body.apps.items():
        path = raw.strip().strip('"')
        # An already-saved entry whose shortcut has since moved must not block other edits.
        if path != saved.get(name):
            p = Path(path)
            if not (p.is_absolute() and p.suffix.lower() == ".lnk" and p.is_file()):
                raise HTTPException(400, f"{name}: not an existing .lnk shortcut")
        apps[name.strip()] = path

    sites = {name.strip(): _web_address(name, raw) for name, raw in body.sites.items()}

    data = {**current, "apps": apps, "sites": sites}
    if body.search is not None:
        keys = [n.strip().casefold() for n in body.search]
        if not all(keys) or len(set(keys)) != len(keys):
            raise HTTPException(400, "every site search needs its own name")
        search = {name.strip(): _web_address(name, raw) for name, raw in body.search.items()}
        for name, url in search.items():
            if "{}" not in url:
                raise HTTPException(400, f"{name}: put {{}} where the search words go")
        data["search"] = search
    config.write_json(config.ALLOWLIST_PATH, data)
    # The daemon loads the list once, at its start.
    if supervisor.is_running():
        supervisor.stop()
        supervisor.start()
    return data
