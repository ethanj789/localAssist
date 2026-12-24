"""Runs a Command: launch a .lnk, open a URL, or web-search.

Apps launch via the .lnk (os.startfile) so the shortcut's working dir and args
come along. Sites and searches open a tab in the current Chrome window
(new=0 — the "clicking a link" feel).
"""
from __future__ import annotations

import logging
import os
import urllib.parse
import webbrowser

from .types import Command, OpenApp, OpenSite, WebSearch

log = logging.getLogger(__name__)

_SEARCH_URL = "https://www.google.com/search?q="


def execute(cmd: Command) -> None:
    if isinstance(cmd, OpenApp):
        log.info("[command] open app: %s (%s)", cmd.name, cmd.path)
        os.startfile(cmd.path)
    elif isinstance(cmd, OpenSite):
        log.info("[command] open site: %s (%s)", cmd.name, cmd.url)
        webbrowser.open(cmd.url, new=0)
    elif isinstance(cmd, WebSearch):
        url = _SEARCH_URL + urllib.parse.quote_plus(cmd.query)
        log.info("[command] web search: %s", cmd.query)
        webbrowser.open(url, new=0)
    else:
        raise TypeError(f"unknown command: {cmd!r}")
