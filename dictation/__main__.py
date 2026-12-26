"""Entry point for the dictation daemon.

    python -m dictation                 run the full daemon (hotkey + mic + pill)
    python -m dictation --feed FILE.wav  dev harness: stream a wav through the
                                         STT leg and print the transcription

The `--feed` harness exercises the full WS/drain/sink pipeline without a mic or
hotkey, against a running server.
"""
from __future__ import annotations

import hf_offline 

import argparse
import asyncio
import logging
import os
import sys
import threading

from .settings import load_dictation_settings, server_base_url
from .sinks import StdoutSink
from .ws_client import SttWsClient, SAMPLE_RATE


def _ws_url() -> str:
    base = server_base_url().replace("http://", "ws://").replace("https://", "wss://")
    return f"{base}/stt/stream"


def _read_wav_pcm16_mono_16k(path: str) -> bytes:
    """Read a WAV file and return raw 16 kHz mono int16 PCM bytes."""
    import wave

    with wave.open(path, "rb") as wf:
        channels = wf.getnchannels()
        width = wf.getsampwidth()
        rate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
    if width != 2:
        raise SystemExit(f"--feed expects 16-bit PCM wav, got {width * 8}-bit")
    import numpy as np

    data = np.frombuffer(frames, dtype=np.int16)
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1).astype(np.int16)
    if rate != SAMPLE_RATE:
        # Linear resample to 16k — good enough for the dev harness.
        n_out = int(round(len(data) * SAMPLE_RATE / rate))
        x = np.linspace(0, len(data), num=n_out, endpoint=False)
        data = np.interp(x, np.arange(len(data)), data).astype(np.int16)
    return data.tobytes()


async def _run_feed(path: str, settings: dict) -> None:
    sink = StdoutSink()
    client = SttWsClient(
        _ws_url(),
        sink,
        provider="azure",
        drain_ms=int(settings.get("drain_ms", 2000)),
        on_error=lambda m: print(f"[error] {m}", file=sys.stderr, flush=True),
        on_ready=lambda: print("[ready]", flush=True),
    )
    await client.start()
    pcm = _read_wav_pcm16_mono_16k(path)
    # Stream in ~20 ms frames to mimic live capture pacing.
    frame = int(SAMPLE_RATE * 0.02) * 2
    for i in range(0, len(pcm), frame):
        await client.push(pcm[i : i + frame])
        await asyncio.sleep(0.02)
    await client.stop()
    print("[closed]", flush=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="dictation")
    parser.add_argument("--feed", metavar="WAV", help="dev harness: stream a wav file")
    parser.add_argument("--log", default="INFO", help="log level (default INFO)")
    args = parser.parse_args(argv)

    from logging.handlers import RotatingFileHandler

    from config import DATA_DIR, ensure_std_streams

    # Windowed build: stderr is None, so a StreamHandler on it would crash.
    ensure_std_streams("dictation.out")

    log_dir = DATA_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "dictation.log"
    handlers = [
        logging.StreamHandler(sys.stderr),
        RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=1, encoding="utf-8"),
    ]
    logging.basicConfig(
        level=getattr(logging, args.log.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s | %(message)s",
        handlers=handlers,
    )
    history = logging.getLogger("dictation.commands")
    history.addHandler(logging.FileHandler(log_dir / "commands.jsonl", encoding="utf-8", delay=True))
    history.setLevel(logging.INFO)
    history.propagate = False

    settings = load_dictation_settings()
    log = logging.getLogger("dictation")
    log.info("[main] settings: %s", settings)

    if args.feed:
        asyncio.run(_run_feed(args.feed, settings))
        return

    lock = _acquire_single_instance()
    if lock is None:
        log.warning("[main] another dictation daemon is already running — exiting.")
        return
    _exit_with_parent()
    try:
        from .daemon import run

        run(settings)  # blocking (Qt on main thread)
    finally:
        _release_single_instance(lock)


def _exit_with_parent() -> None:
    """Exit when the server that spawned us dies, however it dies."""
    pid = os.environ.get("LOCALASSIST_PARENT_PID")
    if not pid or sys.platform != "win32":
        return  # run by hand

    import ctypes
    from ctypes import wintypes

    k = ctypes.windll.kernel32
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    SYNCHRONIZE, INFINITE = 0x00100000, 0xFFFFFFFF
    handle = k.OpenProcess(SYNCHRONIZE, False, int(pid))

    def _wait():
        if handle:
            k.WaitForSingleObject(handle, INFINITE)
        logging.getLogger("dictation").info("[main] server is gone — exiting.")
        os._exit(0)  # Qt owns the main thread

    threading.Thread(target=_wait, daemon=True).start()


def _acquire_single_instance():
    """Named mutex so a second daemon exits instead of double-binding the hotkey.
    Returns the handle to hold, or None if one is already running."""
    try:
        import ctypes
        from ctypes import wintypes

        k = ctypes.windll.kernel32
        k.CreateMutexW.restype = wintypes.HANDLE
        k.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        handle = k.CreateMutexW(None, False, "Local\\localAssistDictationDaemon")
        ERROR_ALREADY_EXISTS = 183
        if k.GetLastError() == ERROR_ALREADY_EXISTS:
            return None
        return handle
    except Exception:
        return True  # non-Windows / failure: don't block startup


def _release_single_instance(handle) -> None:
    try:
        import ctypes

        if handle and handle is not True:
            ctypes.windll.kernel32.ReleaseMutex(handle)
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        pass


if __name__ == "__main__":
    main()
