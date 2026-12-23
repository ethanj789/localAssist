"""Tests for the dictation WS client + drain logic against the echo provider.

A throwaway FastAPI app mounting only the STT transport is served by uvicorn on
an ephemeral port in a background thread, so the client talks over a real
WebSocket. The full server (MCP, db, index) is never imported.

Run: .venv\\Scripts\\python.exe -m tests.test_dictation_ws_client
"""
import asyncio
import contextlib
import socket
import threading
import time

import uvicorn
from fastapi import FastAPI, WebSocket

from stt.transport import handle_stt_socket
from dictation.ws_client import SttWsClient


class _CollectSink:
    def __init__(self):
        self.partials = []
        self.finals = []

    def on_partial(self, text):
        self.partials.append(text)

    def on_final(self, text):
        self.finals.append(text)


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class _Server:
    def __init__(self, app, port):
        cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        self.server = uvicorn.Server(cfg)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        for _ in range(100):
            if self.server.started:
                break
            time.sleep(0.05)
        return self

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(timeout=5)


def _make_app(delay_before_done=0.0):
    app = FastAPI()
    cfg = {"stt_provider": "echo"}

    @app.websocket("/stt/stream")
    async def _route(ws: WebSocket):
        await handle_stt_socket(ws, cfg)

    return app


def test_feed_roundtrip_and_drain_on_done():
    port = _free_port()
    with _Server(_make_app(), port):
        sink = _CollectSink()

        async def run():
            client = SttWsClient(
                f"ws://127.0.0.1:{port}/stt/stream", sink, provider="echo", drain_ms=3000
            )
            await client.start()
            await client.push(b"\x00\x00" * 160)
            await asyncio.sleep(0.1)
            await client.stop()

        asyncio.run(run())
        assert "listening" in sink.partials, sink.partials
        assert sink.finals and "bytes" in sink.finals[0], sink.finals
    print("ok test_feed_roundtrip_and_drain_on_done")


def test_drain_times_out_when_no_done():
    """A server that accepts the socket but never replies to `stop` forces the
    client's drain to fall back to its timeout path and still close cleanly."""
    port = _free_port()
    app = FastAPI()

    @app.websocket("/stt/stream")
    async def _route(ws: WebSocket):
        await ws.accept()
        # Honor start with a ready, then go silent — never send done.
        with contextlib.suppress(Exception):
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                text = msg.get("text")
                if text and '"start"' in text:
                    await ws.send_json({"type": "ready"})

    with _Server(app, port):
        async def run():
            client = SttWsClient(
                f"ws://127.0.0.1:{port}/stt/stream", _CollectSink(), provider="echo", drain_ms=400
            )
            await client.start()
            t0 = time.monotonic()
            await client.stop()
            return time.monotonic() - t0

        elapsed = asyncio.run(run())
        # Drain should give up near drain_ms, not hang forever.
        assert 0.3 <= elapsed <= 2.0, elapsed
    print("ok test_drain_times_out_when_no_done")


if __name__ == "__main__":
    test_feed_roundtrip_and_drain_on_done()
    test_drain_times_out_when_no_done()
    print("\nall dictation ws client tests passed")
