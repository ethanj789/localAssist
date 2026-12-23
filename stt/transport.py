from __future__ import annotations

import asyncio
import json
import logging

from fastapi import WebSocket, WebSocketDisconnect

from .factory import get_stt_provider
from .base import STTError

log = logging.getLogger(__name__)


async def handle_stt_socket(ws: WebSocket, config: dict | None = None) -> None:
    """Drive one STT session over a WebSocket.

    Client sends a `start` control message, then binary 16 kHz mono int16 PCM
    frames, then `stop`. Provider `partial`/`final` text is relayed back as JSON
    on the same socket. Provider callbacks may fire on a provider-owned thread,
    so results are handed to the event loop via call_soon_threadsafe.
    """
    await ws.accept()
    loop = asyncio.get_running_loop()
    provider = None

    def relay(kind: str, text: str):
        loop.call_soon_threadsafe(
            lambda: asyncio.ensure_future(ws.send_json({"type": kind, "text": text}))
        )

    def relay_error(message: str):
        loop.call_soon_threadsafe(
            lambda: asyncio.ensure_future(ws.send_json({"type": "error", "message": message}))
        )

    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break

            data = msg.get("bytes")
            if data is not None:
                if provider is not None:
                    provider.push_audio(data)
                continue

            text = msg.get("text")
            if text is None:
                continue
            try:
                payload = json.loads(text)
            except (ValueError, TypeError):
                await ws.send_json({"type": "error", "message": "malformed control message"})
                continue

            kind = payload.get("type")
            if kind == "start":
                if provider is not None:
                    provider.stop()
                try:
                    provider = get_stt_provider(payload.get("provider"), config)
                    provider.start(
                        lambda t: relay("partial", t),
                        lambda t: relay("final", t),
                        relay_error,
                    )
                except STTError as exc:
                    provider = None
                    await ws.send_json({"type": "error", "message": str(exc)})
                    continue
                await ws.send_json({"type": "ready"})
            elif kind == "stop":
                if provider is not None:
                    # provider.stop() blocks until the engine flushes its final
                    # recognition (Azure). Run it off the event loop so trailing
                    # final relays (call_soon_threadsafe) can still be scheduled,
                    # then signal `done` so a draining client knows every final
                    # has been sent and it can close.
                    await loop.run_in_executor(None, provider.stop)
                    provider = None
                await ws.send_json({"type": "done"})
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        log.error("[stt] stream error: %s", exc)
    finally:
        if provider is not None:
            try:
                provider.stop()
            except Exception:
                pass
