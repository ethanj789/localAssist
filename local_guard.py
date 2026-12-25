"""Rejects requests that another website sends to this server through the browser."""
from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlsplit

from starlette.responses import PlainTextResponse

_NAMES = {"localhost", socket.gethostname().lower()} | {
    h.strip().lower() for h in os.getenv("ALLOWED_HOSTS", "").split(",") if h.strip()
}


def _host_ok(host: str) -> bool:
    # A DNS-rebinding page arrives under its own domain name, never an IP literal.
    name = urlsplit(f"//{host}").hostname or ""
    if name in _NAMES:
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def is_allowed(host: str, origin: str | None) -> bool:
    if not _host_ok(host):
        return False
    if origin is None:  # not a cross-origin browser request (daemon, curl)
        return True
    parts = urlsplit(origin)
    return parts.scheme == "chrome-extension" or parts.netloc.lower() == host.lower()


class LocalGuard:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = {k: v.decode("latin-1") for k, v in scope["headers"]}
            if not is_allowed(headers.get(b"host", ""), headers.get(b"origin")):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await PlainTextResponse("forbidden origin", 403)(scope, receive, send)
                return
        await self.app(scope, receive, send)
