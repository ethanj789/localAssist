"""Server-side supervisor for the dictation daemon subprocess.

The server owns the daemon's lifecycle: it spawns `python -m dictation` when
`dictation.enabled` is true and stops it when false. The settings file plus the
tracked process handle are the single source of truth, and all operations are
idempotent (enable twice = one process; disable with nothing running = no-op).
"""
from __future__ import annotations

import logging
import os
import subprocess
import threading
from pathlib import Path

from config import DATA_DIR, IS_FROZEN, SUBPROCESS_CREATIONFLAGS, spawn_argv, spawn_env

log = logging.getLogger(__name__)

_ROOT = Path(__file__).resolve().parent.parent
_lock = threading.Lock()
_proc: subprocess.Popen | None = None

# Injectable so tests can assert spawn/stop without launching Python.
_spawn = None


def _default_spawn() -> subprocess.Popen:
    # Frozen: relaunch this exe as the dictation role; the repo root won't exist
    # in a bundle, so run from DATA_DIR. Dev: `python -m dictation` from the repo.
    env = spawn_env("dictation") if IS_FROZEN else dict(os.environ)
    # Passed explicitly: in a venv, the child's getppid() is the python launcher.
    env["LOCALASSIST_PARENT_PID"] = str(os.getpid())
    cwd = str(DATA_DIR) if IS_FROZEN else str(_ROOT)
    return subprocess.Popen(
        spawn_argv("dictation", "dictation"),
        cwd=cwd,
        env=env,
        creationflags=SUBPROCESS_CREATIONFLAGS,
    )


def is_running() -> bool:
    with _lock:
        return _proc is not None and _proc.poll() is None


def start() -> bool:
    """Spawn the daemon if not already running. Returns True if a new process
    was started."""
    global _proc
    with _lock:
        if _proc is not None and _proc.poll() is None:
            return False
        spawn = _spawn or _default_spawn
        try:
            _proc = spawn()
            log.info("[dictation] daemon started (pid=%s)", getattr(_proc, "pid", "?"))
            return True
        except Exception as exc:
            log.error("[dictation] failed to start daemon: %s", exc)
            _proc = None
            return False


def stop() -> bool:
    """Terminate the daemon if running. Returns True if a process was stopped."""
    global _proc
    with _lock:
        if _proc is None or _proc.poll() is not None:
            _proc = None
            return False
        try:
            _proc.terminate()
            try:
                _proc.wait(timeout=5)
            except Exception:
                _proc.kill()
            log.info("[dictation] daemon stopped")
            return True
        except Exception as exc:
            log.error("[dictation] failed to stop daemon: %s", exc)
            return False
        finally:
            _proc = None


def apply(enabled: bool) -> None:
    """Make the running state match `enabled` (idempotent)."""
    if enabled:
        start()
    else:
        stop()


def reconcile_from_settings(before: dict, after: dict) -> None:
    """Called after a settings write: if dictation.enabled changed, start/stop."""
    old = (before or {}).get("dictation", {})
    new = (after or {}).get("dictation", {})
    was, now = bool(old.get("enabled", False)), bool(new.get("enabled", False))
    if was != now:
        apply(now)
    elif now and old != new:  # the daemon reads its settings only at start
        stop()
        start()
