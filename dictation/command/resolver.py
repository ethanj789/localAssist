"""Loads the app/page allowlist and answers name lookups.

The allowlist is both the permitted set the classifier matches against AND the
safety allowlist for launching — curated by hand, never scanned from the Start
Menu. `PERMITTED_LIST` is the flat list of names fed to GLiNER's target head;
`is_site()` / `resolve()` are pure dict lookups that decide .lnk-vs-URL.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from config import DATA_DIR

log = logging.getLogger(__name__)

# User-curated config (will get a UI later) — lives in the writable data dir.
_ALLOWLIST_PATH = DATA_DIR / "app_page_allowlist.json"


class Allowlist:
    def __init__(self, apps: dict[str, str], sites: dict[str, str]) -> None:
        self._apps = apps
        self._sites = sites

    @property
    def permitted_list(self) -> list[str]:
        """Flat list of every name (app + site), for the GLiNER target head."""
        return list(self._apps) + list(self._sites)

    def is_site(self, name: str) -> bool:
        return name.casefold() in {k.casefold() for k in self._sites}

    def resolve(self, name: str) -> tuple[str, str] | None:
        """Return (kind, value) for a matched name: ('site', url) or
        ('app', lnk_path). None if the name is not on the allowlist."""
        key = name.casefold()
        for k, url in self._sites.items():
            if k.casefold() == key:
                return ("site", url)
        for k, path in self._apps.items():
            if k.casefold() == key:
                return ("app", path)
        return None


def load_allowlist(path: Path | None = None) -> Allowlist:
    path = path or _ALLOWLIST_PATH
    if not path.exists():
        log.warning("[resolver] no allowlist at %s — app/page commands disabled until set", path)
        return Allowlist({}, {})
    data = json.loads(path.read_text(encoding="utf-8"))
    apps = data.get("apps") or {}
    sites = data.get("sites") or {}
    if not isinstance(apps, dict) or not isinstance(sites, dict):
        raise ValueError(f"{path.name}: 'apps' and 'sites' must be objects")

    missing = [p for p in apps.values() if not Path(p).exists()]
    if missing:
        log.warning("[resolver] %d app shortcut(s) missing on disk: %s",
                    len(missing), ", ".join(missing))
    return Allowlist(apps, sites)
