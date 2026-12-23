"""Async WebSocket client for the dictation leg of `/stt/stream`.

Mirrors the browser `sttStream.js` handshake (start → push PCM → stop) but adds
a real drain: on stop it sends the `stop` control frame and keeps reading until
the server's `done` signal arrives or `drain_ms` elapses, so trailing Azure
finals (which fire while the engine flushes) are not lost.

Partials go to `sink.on_partial`; finals to `sink.on_final`. Errors invoke
`on_error`. The client never injects text itself — that is the sink's job.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Callable

import websockets

from .sinks import TextSink

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000


class SttWsClient:
    def __init__(
        self,
        url: str,
        sink: TextSink,
        *,
        provider: str = "azure",
        drain_ms: int = 2000,
        on_error: Callable[[str], None] | None = None,
        on_ready: Callable[[], None] | None = None,
    ) -> None:
        self._url = url
        self._sink = sink
        self._provider = provider
        self._drain_ms = drain_ms
        self._on_error = on_error or (lambda m: log.error("[stt] %s", m))
        self._on_ready = on_ready or (lambda: None)
        self._ws = None
        self._reader: asyncio.Task | None = None
        self._ready = asyncio.Event()
        self._done = asyncio.Event()

    async def start(self) -> None:
        self._ws = await websockets.connect(self._url, max_size=None)
        self._done.clear()
        self._ready.clear()
        self._reader = asyncio.create_task(self._read_loop())
        await self._ws.send(
            json.dumps(
                {
                    "type": "start",
                    "source": "dictation",
                    "provider": self._provider,
                    "sampleRate": SAMPLE_RATE,
                }
            )
        )
        try:
            await asyncio.wait_for(self._ready.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            self._on_error("stt start timed out")

    async def push(self, pcm: bytes) -> None:
        if self._ws is not None:
            try:
                await self._ws.send(pcm)
            except Exception as exc:
                self._on_error(f"audio send failed: {exc}")

    async def stop(self) -> None:
        """Send stop, drain trailing finals until `done` or timeout, then close."""
        if self._ws is None:
            return
        try:
            await self._ws.send(json.dumps({"type": "stop"}))
        except Exception:
            pass
        try:
            await asyncio.wait_for(self._done.wait(), timeout=self._drain_ms / 1000.0)
        except asyncio.TimeoutError:
            log.debug("[stt] drain timed out after %dms", self._drain_ms)
        await self._close()

    async def _close(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            try:
                await self._reader
            except (asyncio.CancelledError, Exception):
                pass
            self._reader = None
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None

    async def _read_loop(self) -> None:
        assert self._ws is not None
        try:
            async for raw in self._ws:
                if isinstance(raw, (bytes, bytearray)):
                    continue
                try:
                    msg = json.loads(raw)
                except (ValueError, TypeError):
                    continue
                kind = msg.get("type")
                if kind == "ready":
                    self._ready.set()
                    self._on_ready()
                elif kind == "partial":
                    self._sink.on_partial(msg.get("text", ""))
                elif kind == "final":
                    self._sink.on_final(msg.get("text", ""))
                elif kind == "error":
                    self._on_error(msg.get("message", "stt error"))
                elif kind == "done":
                    self._done.set()
                    break
        except asyncio.CancelledError:
            raise
        except websockets.ConnectionClosed:
            self._done.set()
        except Exception as exc:
            self._on_error(f"stt read error: {exc}")
            self._done.set()
