"""Loads the app/page allowlist and answers name lookups.

The allowlist is also the safety allowlist for launching: curated by hand, never
scanned from the Start Menu.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from urllib.parse import urlsplit

from config import ALLOWLIST_DEFAULTS, ALLOWLIST_PATH

log = logging.getLogger(__name__)


class Allowlist:
    def __init__(self, apps: dict[str, str], sites: dict[str, str],
                 search: dict[str, str] | None = None) -> None:
        self._apps = apps
        self._sites = sites
        self._search = ALLOWLIST_DEFAULTS["search"] if search is None else search

    @property
    def names(self) -> list[str]:
        """Every name that can be opened (app + site)."""
        return list(self._apps) + list(self._sites)

    @property
    def site_names(self) -> list[str]:
        """Every website name, whether it can be opened, searched, or both."""
        return list(dict.fromkeys([*self._sites, *self._search]))

    def resolve(self, name: str) -> tuple[str, str] | None:
        """Return (kind, value) for a matched name: ('site', url) or
        ('app', lnk_path). None if the name is not on the allowlist."""
        if (url := _lookup(self._sites, name)) is not None:
            return ("site", url)
        if (path := _lookup(self._apps, name)) is not None:
            return ("app", path)
        return None

    def search_url(self, name: str) -> str | None:
        """Search URL template with a {} for the query."""
        return _lookup(self._search, name)

    def home_url(self, name: str) -> str:
        if (url := _lookup(self._sites, name)) is not None:
            return url
        parts = urlsplit(_lookup(self._search, name))
        return f"{parts.scheme}://{parts.netloc}"


def _lookup(table: dict[str, str], name: str) -> str | None:
    key = name.casefold()
    return next((v for k, v in table.items() if k.casefold() == key), None)


def load_allowlist(path: Path | None = None) -> Allowlist:
    path = path or ALLOWLIST_PATH
    if not path.exists():
        log.warning("[resolver] no allowlist at %s: app/page commands disabled until set", path)
        return Allowlist({}, {})
    data = json.loads(path.read_text(encoding="utf-8"))
    apps = data.get("apps") or {}
    sites = data.get("sites") or {}
    search = data.get("search")
    if not all(isinstance(t, dict) for t in (apps, sites, {} if search is None else search)):
        raise ValueError(f"{path.name}: 'apps', 'sites' and 'search' must be objects")
    missing = [p for p in apps.values() if not Path(p).exists()]
    if missing:
        log.warning("[resolver] %d app shortcut(s) missing on disk: %s",
                    len(missing), ", ".join(missing))
    return Allowlist(apps, sites, search)
