"""Runs a Command: focus or launch a .lnk, open a URL, web-search, or send a media key.

Apps launch via the .lnk (os.startfile) so the shortcut's working dir and args
come along. Sites and searches open a tab in the current Chrome window
(new=0, the "clicking a link" feel).
"""
from __future__ import annotations

import logging
import os
import urllib.parse
import webbrowser

from . import windows
from .types import Command, MediaKey, OpenApp, OpenSite, WebSearch

log = logging.getLogger(__name__)

_SEARCH_URL = "https://www.google.com/search?q="


def execute(cmd: Command) -> None:
    if isinstance(cmd, OpenApp):
        if windows.focus_app(cmd.path):
            log.info("[command] focused app: %s", cmd.name)
        else:
            log.info("[command] open app: %s (%s)", cmd.name, cmd.path)
            os.startfile(cmd.path)
    elif isinstance(cmd, OpenSite):
        log.info("[command] open site: %s (%s)", cmd.name, cmd.url)
        webbrowser.open(cmd.url, new=0)
    elif isinstance(cmd, WebSearch):
        url = _SEARCH_URL + urllib.parse.quote_plus(cmd.query)
        log.info("[command] web search: %s", cmd.query)
        webbrowser.open(url, new=0)
    elif isinstance(cmd, MediaKey):
        log.info("[command] media key: %s x%d", cmd.name, cmd.presses)
        windows.press_key(cmd.vk, cmd.presses)
    else:
        raise TypeError(f"unknown command: {cmd!r}")
