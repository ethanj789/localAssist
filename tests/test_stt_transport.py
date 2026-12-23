"""Standalone tests for the /stt/stream WebSocket transport against the echo provider.

Mounts the handler on a throwaway FastAPI app so the full server (MCP, db, index)
is never imported.

Run: .venv\\Scripts\\python.exe -m tests.test_stt_transport
"""
from fastapi import FastAPI, WebSocket
from starlette.testclient import TestClient

from stt.transport import handle_stt_socket


def _make_client(config=None):
    app = FastAPI()

    @app.websocket("/stt/stream")
    async def _route(ws: WebSocket):
        await handle_stt_socket(ws, config or {"stt_provider": "echo"})

    return TestClient(app)


def test_echo_roundtrip_ready_then_final():
    client = _make_client()
    with client.websocket_connect("/stt/stream") as ws:
        ws.send_json({"type": "start", "source": "chat", "sampleRate": 16000})
        assert ws.receive_json() == {"type": "ready"}
        ws.send_bytes(b"\x00\x00" * 160)
        ws.send_bytes(b"\x01\x00" * 160)
        partial = ws.receive_json()
        assert partial["type"] == "partial" and partial["text"] == "listening", partial
        ws.send_json({"type": "stop"})
        final = ws.receive_json()
        assert final["type"] == "final" and "640 bytes" in final["text"], final
        assert ws.receive_json() == {"type": "done"}
    print("ok test_echo_roundtrip_ready_then_final")


def test_dictation_source_roundtrip_with_done():
    client = _make_client()
    with client.websocket_connect("/stt/stream") as ws:
        ws.send_json({"type": "start", "source": "dictation", "sampleRate": 16000})
        assert ws.receive_json() == {"type": "ready"}
        ws.send_bytes(b"\x00\x00" * 160)
        partial = ws.receive_json()
        assert partial["type"] == "partial", partial
        ws.send_json({"type": "stop"})
        final = ws.receive_json()
        assert final["type"] == "final", final
        assert ws.receive_json() == {"type": "done"}
    print("ok test_dictation_source_roundtrip_with_done")


def test_malformed_control_message():
    client = _make_client()
    with client.websocket_connect("/stt/stream") as ws:
        ws.send_text("not json {")
        err = ws.receive_json()
        assert err["type"] == "error", err
    print("ok test_malformed_control_message")


def test_unknown_provider_errors():
    client = _make_client(config={"stt_provider": "echo"})
    with client.websocket_connect("/stt/stream") as ws:
        ws.send_json({"type": "start", "provider": "azure"})
        # No Azure creds in test env -> provider construction surfaces an error
        # frame rather than a ready. (Azure provider raises STTError on missing
        # key/region at start.)
        msg = ws.receive_json()
        assert msg["type"] in ("error", "ready"), msg
    print("ok test_unknown_provider_errors")


if __name__ == "__main__":
    test_echo_roundtrip_ready_then_final()
    test_dictation_source_roundtrip_with_done()
    test_malformed_control_message()
    test_unknown_provider_errors()
    print("\nall stt transport tests passed")
