"""
tools/command.py — terminal command execution for CODING mode.

Two separable concerns:

  validate_command(cmd, root) — best-effort escape detection BEFORE the command
    reaches the user. It rejects the obvious foot-guns (parent-dir traversal,
    absolute paths / drive letters that leave the repo, home-dir expansions) the
    way edit anchor-resolution rejects a bad anchor: the caller turns a rejection
    into a tool result the model can learn from, without bothering the UI. This
    is NOT a sandbox — a shell command can still name arbitrary paths via env
    vars, concatenation, or a child process. The real safety control is the
    mandatory human confirmation in the UI; this just blocks the clearly-wrong.

  run_command(cmd, cwd, timeout) — runs the (already-approved) command through
    PowerShell, captures stdout+stderr, enforces a wall-clock timeout, and caps
    the output size. cwd sets only where the command starts; it is validated to
    live within the repo root.
"""
import asyncio
import logging
import re
import subprocess
from pathlib import Path

from config import ROOT_DIR, SUBPROCESS_CREATIONFLAGS

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 60          # seconds
MAX_OUTPUT_CHARS = 20_000     # cap captured stdout/stderr; keep head + tail

CODING_ROOT = ROOT_DIR

# Prefix forcing UTF-8 output so captured text isn't mojibake. Windows
# PowerShell otherwise emits the console OEM code page (or UTF-16 on redirect),
# which decodes to garbage box-drawing/accented chars for the model to read.
_UTF8_PREFIX = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $OutputEncoding=[Text.Encoding]::UTF8; "

# Patterns that signal a command is trying to reach outside the repo. Heuristic,
# not exhaustive — see module docstring. Human approval is the real gate.
#
# FUTURE: a read-only allowlist (e.g. `git status`, `dir`, `type`, `python -V`)
# could skip the confirm gate here. Deliberately NOT built in v1 — everything is
# confirmed. Add the allowlist check at the top of validate_command when wanted.
_WINDOWS_DRIVE_ABS = re.compile(r"(^|[\s\"'=(;|&])[A-Za-z]:[\\/]")   # C:\  D:/ ...
_UNIX_ABS = re.compile(r"(^|[\s\"'=(;|&])/[^/\s]")                    # /etc  /usr ...
_UNC_PATH = re.compile(r"(^|[\s\"'=(;|&])\\\\")                       # \\server\share
_HOME_REF = re.compile(r"(^|[\s\"'=(;|&])(~|\$HOME|\$env:USERPROFILE|%USERPROFILE%|%HOMEPATH%)",
                       re.IGNORECASE)
_PARENT_TRAVERSAL = re.compile(r"(^|[\s\"'=(;|&/\\])\.\.([\\/]|$)")   # ..  ../  ..\\


def validate_command(cmd: str, root: Path = CODING_ROOT) -> dict:
    """Return {"ok": True} or {"ok": False, "error": <reason>}.

    Rejects commands that visibly attempt to leave `root`: parent traversal,
    absolute/UNC paths, and home-directory expansions. Everything else passes to
    the confirm gate (where the human is the real check)."""
    text = (cmd or "").strip()
    if not text:
        return {"ok": False, "error": "Empty command."}

    if _PARENT_TRAVERSAL.search(text):
        return {"ok": False, "error": (
            "Command contains '..' (parent-directory traversal). Commands must stay "
            "within the repository root. Rewrite it using paths relative to the repo "
            "root with no '..' segments."
        )}
    if _WINDOWS_DRIVE_ABS.search(text) or _UNIX_ABS.search(text) or _UNC_PATH.search(text):
        return {"ok": False, "error": (
            "Command references an absolute or UNC path, which may point outside the "
            "repository. Use paths relative to the repo root instead."
        )}
    if _HOME_REF.search(text):
        return {"ok": False, "error": (
            "Command references a home directory (~ / $HOME / %USERPROFILE%). Commands "
            "must operate inside the repository root only. Use a relative path."
        )}
    return {"ok": True}


def _resolve_cwd(cwd: str | None, root: Path) -> Path:
    """Resolve cwd against root and assert it stays inside root. Raises
    ValueError if it escapes (defense-in-depth beyond validate_command)."""
    base = root if not cwd else (root / cwd)
    resolved = base.resolve()
    resolved.relative_to(root.resolve())   # raises ValueError if outside
    return resolved


def _truncate(text: str) -> str:
    """Cap output while keeping BOTH ends: build/test failures put the real
    error at the tail, so head-only truncation often hides it. Keeps the first
    ~60% and last ~40% of the budget with an elision marker between."""
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    head_n = int(MAX_OUTPUT_CHARS * 0.6)
    tail_n = MAX_OUTPUT_CHARS - head_n
    elided = len(text) - head_n - tail_n
    return f"{text[:head_n]}\n\n[... {elided} chars elided ...]\n\n{text[-tail_n:]}"


def _kill_tree(pid: int) -> None:
    """Kill the process AND its descendants by PID. subprocess.Popen.kill() only
    kills the PowerShell process, orphaning any children it spawned (python,
    npm, …). On Windows, taskkill /T /F terminates the whole tree."""
    try:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
                       creationflags=SUBPROCESS_CREATIONFLAGS)
    except Exception as e:
        log.warning("taskkill failed for pid %s: %s", pid, e)


def _run_blocking(cmd: str, work_dir: Path, timeout: int) -> tuple[bool, int | None, bytes, bytes]:
    """Spawn PowerShell and run `cmd` to completion (or timeout), returning
    (timed_out, returncode, stdout, stderr). Runs in a worker thread via
    asyncio.to_thread, so it does NOT depend on the event loop's subprocess
    support — the asyncio subprocess API raises NotImplementedError under
    uvicorn's default SelectorEventLoop on Windows, which this avoids entirely."""
    try:
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _UTF8_PREFIX + cmd],
            cwd=str(work_dir),
            stdin=subprocess.DEVNULL,   # prompts get EOF instead of hanging
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=SUBPROCESS_CREATIONFLAGS,
        )
    except Exception as e:
        return (False, None, b"", f"Command failed to start: {type(e).__name__}: {e}".encode())

    try:
        out, err = proc.communicate(timeout=timeout)
        return (False, proc.returncode, out, err)
    except subprocess.TimeoutExpired:
        _kill_tree(proc.pid)
        # Recover whatever was buffered before the kill (often where the hang is).
        try:
            out, err = proc.communicate(timeout=2)
        except Exception:
            out, err = b"", b""
        return (True, None, out, err)


async def run_command(cmd: str, cwd: str | None = None, timeout: int = DEFAULT_TIMEOUT,
                      root: Path = CODING_ROOT) -> str:
    """Execute an APPROVED command via PowerShell and return a formatted result
    string (exit code + captured stdout/stderr, head+tail truncated). Never
    raises — errors (timeout, spawn failure, bad cwd) come back as the result
    string so the agent loop can feed them to the model."""
    try:
        work_dir = _resolve_cwd(cwd, root)
    except ValueError:
        return "Command NOT run: resolved working directory is outside the repository root."

    log.info("run_command | cwd=%s | cmd=%s", work_dir, cmd[:200])

    timed_out, returncode, stdout_b, stderr_b = await asyncio.to_thread(
        _run_blocking, cmd, work_dir, timeout
    )

    stdout = _truncate(stdout_b.decode("utf-8", errors="replace")) if stdout_b else ""
    stderr = _truncate(stderr_b.decode("utf-8", errors="replace")) if stderr_b else ""

    parts = []
    if timed_out:
        parts.append(f"Command timed out after {timeout}s; the process tree was killed. "
                     "Any partial output captured before the timeout is shown below.")
    else:
        parts.append(f"Exit code: {returncode}")
    parts.append("--- stdout ---\n" + (stdout if stdout.strip() else "(empty)"))
    if stderr.strip():
        parts.append("--- stderr ---\n" + stderr)
    return "\n".join(parts)
