import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

from dotenv import load_dotenv
if not getattr(sys, "frozen", False):
    load_dotenv()

ROOT_DIR = Path(__file__).resolve().parent


def _data_dir() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(os.environ["LOCALAPPDATA"]) / "localAssist"
    else:
        base = ROOT_DIR / "user_data"
    base.mkdir(parents=True, exist_ok=True)
    return base


# All runtime-writable data lives here (DB, settings, notes, logs, caches).
# Read-only bundled assets (static/, default model_settings.json) stay under
# ROOT_DIR / the bundle.
DATA_DIR = _data_dir()

MODEL_SETTINGS_PATH = ROOT_DIR / "model_settings.json"  # shipped default, read-only
USER_SETTINGS_PATH = DATA_DIR / "user_settings.json"
# Secrets live in their OWN file, separate from general settings, so the
# settings store can be surfaced/edited freely without exposing API keys.
SECRETS_PATH = DATA_DIR / "secrets.json"


# Directory names that must never appear anywhere in a coding root — credential
# stores and VCS/venv internals the agent has no business being rooted inside.
_CODING_ROOT_BLOCKED_PARTS = {
    ".ssh", ".aws", ".gnupg", ".git", ".config",
    "venv", ".venv", "env", "site-packages", "node_modules",
}


def resolve_coding_root(raw: str | None) -> Path:
    """Validate a user-supplied coding root and return a safe absolute Path.

    Falls back to ROOT_DIR (never raises) when the value is missing, not an
    existing directory, or points somewhere unsafe: a drive/filesystem root, the
    user's home directory itself, or any path containing a blocked component
    (credential stores, VCS/venv internals). Catastrophic targets only — a
    normal nested folder like C:\\ethan\\school is allowed."""
    if not raw or not str(raw).strip():
        return ROOT_DIR
    try:
        p = Path(str(raw).strip()).expanduser().resolve()
    except Exception:
        return ROOT_DIR

    if not p.is_dir():
        return ROOT_DIR
    # Drive/filesystem root (C:\, D:\, /): whole-disk access.
    if p == p.anchor and p.anchor:
        return ROOT_DIR
    if p.parent == p:
        return ROOT_DIR
    # The home directory itself (subfolders are fine).
    try:
        if p == Path.home().resolve():
            return ROOT_DIR
    except Exception:
        pass
    parts_lower = {part.lower() for part in p.parts}
    if parts_lower & _CODING_ROOT_BLOCKED_PARTS:
        return ROOT_DIR
    return p


def list_coding_dirs(raw: str | None) -> dict:
    """List immediate subdirectories of `raw` for the folder-picker UI.

    `raw` blank => start at ROOT_DIR's parent so the repo and its siblings show.
    Hidden folders and the blocked parts (see `_CODING_ROOT_BLOCKED_PARTS`) are
    filtered out. Returns the resolved current path, its parent (None at a
    drive/fs root), and the child dirs sorted case-insensitively."""
    if raw and str(raw).strip():
        try:
            cur = Path(str(raw).strip()).expanduser().resolve()
        except Exception:
            cur = ROOT_DIR.parent
    else:
        cur = ROOT_DIR.parent

    if not cur.is_dir():
        cur = ROOT_DIR.parent

    dirs = []
    try:
        for entry in cur.iterdir():
            name = entry.name
            if name.startswith("."):
                continue
            if name.lower() in _CODING_ROOT_BLOCKED_PARTS:
                continue
            try:
                if entry.is_dir():
                    dirs.append(name)
            except OSError:
                continue
    except (PermissionError, OSError):
        dirs = []

    dirs.sort(key=str.lower)
    parent = None if cur.parent == cur else str(cur.parent)
    return {"current": str(cur), "parent": parent, "dirs": dirs}


def _load_model_settings() -> dict[str, dict[str, Any]]:
    defaults = {
        "default": {
            "provider": "ollama",
            "model": "gemma4:e2b",
            "temperature": 0.7,
            "max_tokens": 5000,
            "reasoning_effort": "",
            "thinking": False,
            "enabled": True,
        },
        "tool": {
            "provider": "groq",
            "model": "openai/gpt-oss-20b",
            "openrouter_model": "openai/gpt-oss-20b:free",
            "temperature": 0.7,
            "max_tokens": 5000,
            "reasoning_effort": "",
            "enabled": True,
        },
        "answer": {
            "provider": "groq",
            "model": "openai/gpt-oss-20b",
            "openrouter_model": "openai/gpt-oss-20b:free",
            "temperature": 0.7,
            "max_tokens": 5000,
            "reasoning_effort": "",
            "enabled": True,
        },
        "coding": {
            "provider": "groq",
            "model": "qwen/qwen3.6-27b",
            "openrouter_model": "qwen/qwen3-coder:free",
            "temperature": 0.7,
            "max_tokens": 5000,
            "reasoning_effort": "",
            "enabled": True,
        },
        "thinking": {
            "provider": "groq",
            "model": "openai/gpt-oss-120b",
            "openrouter_model": "openai/gpt-oss-120b:free",
            "temperature": 0.7,
            "max_tokens": 5000,
            "reasoning_effort": "",
            "enabled": True,
        },
        "summarize": {
            "provider": "groq",
            "model": "openai/gpt-oss-20b",
            "openrouter_model": "openai/gpt-oss-20b:free",
            "temperature": 0.3,
            "max_tokens": 300,
            "reasoning_effort": "",
            "enabled": True,
        },
        "compact": {
            "provider": "groq",
            "model": "openai/gpt-oss-20b",
            "openrouter_model": "openai/gpt-oss-20b:free",
            "temperature": 0.1,
            "max_tokens": 200,
            "reasoning_effort": "",
            "enabled": True,
        },
        "title": {
            "provider": "groq",
            "model": "openai/gpt-oss-20b",
            "openrouter_model": "openai/gpt-oss-20b:free",
            "temperature": 0.5,
            "max_tokens": 150,
            "reasoning_effort": "",
            "enabled": True,
        },
    }
    try:
        if MODEL_SETTINGS_PATH.exists():
            with MODEL_SETTINGS_PATH.open("r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                for key, value in defaults.items():
                    if isinstance(loaded.get(key), dict):
                        merged = dict(value)
                        merged.update({k: v for k, v in loaded[key].items() if isinstance(v, (str, int, float, bool)) or v is None})
                        defaults[key] = merged
    except Exception as exc:
        print(f"[config] failed to load model config {MODEL_SETTINGS_PATH}: {exc}")

    return defaults


MODEL_SETTINGS = _load_model_settings()


def get_model_setting(name: str, fallback: str | None = None) -> dict[str, Any]:
    entry = MODEL_SETTINGS.get(name) or {}
    if not entry:
        return {}
    if entry.get("enabled", True):
        return dict(entry)
    if fallback:
        fallback_entry = MODEL_SETTINGS.get(fallback) or {}
        if fallback_entry:
            return dict(fallback_entry)
    return dict(entry)


def get_model_value(name: str, key: str, fallback: Any = None) -> Any:
    return get_model_setting(name).get(key, fallback)


# ─── General user settings (user_settings.json) ─────────────────────────────
# A single general-purpose settings store the web UI reads/writes and the
# dictation daemon reads on startup. Kept deliberately general so other UI
# settings migrate in here over time. Separate from model_settings.json and the
# MCP sidecar, which govern unrelated concerns.

USER_SETTINGS_DEFAULTS: dict[str, Any] = {
    "dictation": {
        "enabled": False,
        "show_mic_icon": False,
        "press_delay_ms": 750,
        "drain_ms": 2000,
        # Key presses per "volume up" / "volume down".
        "volume_steps": 2,
    },
    # Trim the system prompt and/or tool descriptions sent to the model. Each
    # flag swaps in a leaner variant; the warmup and both agent loops must read
    # the same flags so the primed KV prefix matches the live turn.
    "lean": {
        "prompt": False,
        "tools": False,
    },
    # Local Ollama connection + tunables. Empty / zero means "unset, fall back
    # to env then the hardcoded default", so a fresh install with an empty
    # settings file behaves exactly as before.
    "ollama": {
        "base_url": "",
        "num_ctx": 0,
        "thinking": False,
    },
    # Default chat model and STT engine. Empty => env (MODEL / STT_PROVIDER) then
    # the hardcoded default.
    "model": "",
    "stt_provider": "",
    # Runtime tunables. Zero => env then the hardcoded default. These seed CONFIG
    # at import and are re-applied to the live CONFIG dict on a settings POST, so
    # a change takes effect mid-chat (next turn) without a restart.
    "limits": {
        "max_searches": 0,
        "max_tokens": 0,
        "temperature": 0.0,
        "max_emails": 0,
        "max_tools": 0,
    },
    # Agent workspace folder (user content, lives anywhere on the device). Empty
    # => fall back to the WORKSPACE env var, then DATA_DIR/workspace. Validated
    # through resolve_coding_root before use (see get_workspace_root).
    "workspace_path": "",
}


def _deep_merge_settings(defaults: dict, loaded: Any) -> dict:
    """Recursively overlay `loaded` onto `defaults`.

    Only keys already present in `defaults` are honored; unknown keys in the
    loaded file are ignored so the shape stays predictable. Nested dicts recurse;
    scalars are taken from `loaded` when the type is compatible."""
    merged = dict(defaults)
    if not isinstance(loaded, dict):
        return merged
    for key, default_val in defaults.items():
        if key not in loaded:
            continue
        val = loaded[key]
        if isinstance(default_val, dict):
            merged[key] = _deep_merge_settings(default_val, val if isinstance(val, dict) else {})
        elif isinstance(val, type(default_val)) or (
            isinstance(default_val, (int, float)) and isinstance(val, (int, float))
        ):
            merged[key] = val
    return merged


def get_user_settings() -> dict[str, Any]:
    """Return the merged user settings (defaults overlaid with the file)."""
    loaded: Any = None
    try:
        if USER_SETTINGS_PATH.exists():
            with USER_SETTINGS_PATH.open("r", encoding="utf-8") as fh:
                loaded = json.load(fh)
    except Exception as exc:
        print(f"[config] failed to load user settings {USER_SETTINGS_PATH}: {exc}")
        loaded = None
    return _deep_merge_settings(USER_SETTINGS_DEFAULTS, loaded)


def save_user_settings(patch: dict[str, Any]) -> dict[str, Any]:
    """Shallow-per-section merge `patch` into the current settings, persist, and
    return the fresh merged view. `patch` is validated against the known shape
    (unknown keys dropped) so a malformed POST can't corrupt the store."""
    current = get_user_settings()
    validated = _deep_merge_settings(current, patch)
    try:
        with USER_SETTINGS_PATH.open("w", encoding="utf-8") as fh:
            json.dump(validated, fh, indent=4)
    except Exception as exc:
        print(f"[config] failed to save user settings {USER_SETTINGS_PATH}: {exc}")
    return validated


# ─── Secrets (secrets.json) ─────────────────────────────────────────────────
# API keys live in their own file (DATA_DIR/secrets.json), the single source of
# truth in both dev and packaged builds — no env fallback, so `.env` keys are
# ignored for secrets. Returns "" when unset; callers treat an empty key as
# "feature disabled" and degrade gracefully.

def get_secret(name: str) -> str:
    """Return the value for secret `name` from secrets.json, or "" when unset."""
    try:
        if SECRETS_PATH.exists():
            with SECRETS_PATH.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                val = data.get(name)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    except Exception as exc:
        print(f"[config] failed to load secrets {SECRETS_PATH}: {exc}")
    return ""


SECRET_NAMES = ("TAVILY_API_KEY", "GNEWS_API_KEY", "AZURE_SPEECH_KEY", "AZURE_SPEECH_REGION")

ALLOWLIST_PATH = DATA_DIR / "app_page_allowlist.json"
ALLOWLIST_DEFAULTS = {
    "apps": {},
    "sites": {
        "youtube": "https://youtube.com",
        "twitch": "https://twitch.tv",
        "reddit": "https://reddit.com",
        "github": "https://github.com",
    },
    "search": {
        "youtube": "https://www.youtube.com/results?search_query={}",
        "github": "https://github.com/search?q={}",
        "twitch": "https://www.twitch.tv/search?term={}",
        "reddit": "https://www.reddit.com/search/?q={}",
        "amazon": "https://www.amazon.com/s?k={}",
    },
}


def ensure_data_files() -> None:
    """Create the user-editable files that are missing. Never overwrites."""
    for path, content in (
        (USER_SETTINGS_PATH, USER_SETTINGS_DEFAULTS),
        (SECRETS_PATH, dict.fromkeys(SECRET_NAMES, "")),
        (ALLOWLIST_PATH, ALLOWLIST_DEFAULTS),
    ):
        try:
            with path.open("x", encoding="utf-8") as fh:
                json.dump(content, fh, indent=4)
        except FileExistsError:
            pass


def write_json(path: Path, data: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=4), encoding="utf-8")
    os.replace(tmp, path)


def get_secret_status() -> dict[str, bool]:
    return {name: bool(get_secret(name)) for name in SECRET_NAMES}


def save_secrets(patch: dict[str, str]) -> None:
    """Set the given keys ("" clears). Raises ValueError on an unreadable file
    so the keys already in it aren't wiped."""
    data = json.loads(SECRETS_PATH.read_text(encoding="utf-8")) if SECRETS_PATH.exists() else {}
    if not isinstance(data, dict):
        raise ValueError("secrets.json is not a JSON object")
    data.update({k: v.strip() for k, v in patch.items() if k in SECRET_NAMES})
    write_json(SECRETS_PATH, data)


def is_valid_workspace(raw: str) -> bool:
    p = Path(raw.strip()).expanduser()
    if not p.is_absolute() or not p.is_dir():
        return False
    resolved = resolve_coding_root(raw)
    if resolved != p.resolve():
        return False
    return not (IS_FROZEN and resolved.is_relative_to(ROOT_DIR))


def get_lean_flags() -> tuple[bool, bool]:
    """Return (lean_prompt, lean_tools) from user settings. Single read point so
    the warmup and both agent loops stay in sync on which prefix to build."""
    lean = get_user_settings().get("lean", {})
    return bool(lean.get("prompt")), bool(lean.get("tools"))


def get_workspace_root() -> Path:
    """Resolve the agent workspace folder. Precedence:
        1. user_settings["workspace_path"] (folder-picker UI) — wins
        2. WORKSPACE env var (dev/power-user override)
        3. DATA_DIR / "workspace" (writable default, valid in dev and bundle)
    The chosen path is validated through resolve_coding_root (rejects drive
    roots, home, credential/VCS dirs). The default is created if absent so the
    validator's is_dir() check passes on a fresh install."""
    picked = get_user_settings().get("workspace_path")
    if isinstance(picked, str) and picked.strip():
        root = resolve_coding_root(picked)
        # In the exe ROOT_DIR is the bundle, which must never become the workspace.
        if not (IS_FROZEN and root == ROOT_DIR):
            return root

    env_ws = os.getenv("WORKSPACE")
    if env_ws and env_ws.strip():
        # Relative env values resolve against ROOT_DIR (preserves the historical
        # `WORKSPACE=aiWorkspace` dev default).
        p = Path(env_ws.strip())
        if not p.is_absolute():
            p = ROOT_DIR / p
        return resolve_coding_root(str(p))

    default = DATA_DIR / "workspace"
    default.mkdir(parents=True, exist_ok=True)
    return resolve_coding_root(str(default))


def _normalize_provider(value: Any) -> str | None:
    if isinstance(value, str):
        provider = value.strip().lower()
        if provider in {"groq", "openrouter", "ollama"}:
            return provider
    return None

configured_provider = os.getenv("USE_PROVIDER", "").strip().lower()
if configured_provider in {"groq", "openrouter", "ollama"}:
    use_external_provider_value = configured_provider in {"groq", "openrouter"}
else:
    use_external_provider_value = os.getenv("USE_EXTERNAL_PROVIDER", "false").lower() == "true"

# Cloud provider is always openrouter; groq remains available as an explicit override via USE_PROVIDER=groq
default_remote = "groq" if os.getenv("USE_PROVIDER", "").strip().lower() == "groq" else "openrouter"

def resolve_runtime_config(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Resolve the user-configurable runtime values with precedence
    settings → env → hardcoded default. Returns ONLY the settings-driven keys so
    the caller can overlay them onto CONFIG. Used at import to seed CONFIG and on
    a settings POST to re-apply changes live (see apply_runtime_config)."""
    s = settings if settings is not None else get_user_settings()
    ollama = s.get("ollama", {}) if isinstance(s.get("ollama"), dict) else {}
    limits = s.get("limits", {}) if isinstance(s.get("limits"), dict) else {}

    base_url = (ollama.get("base_url") or "").strip() or os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
    num_ctx = int(ollama.get("num_ctx") or os.getenv("OLLAMA_NUM_CTX", "32768"))
    thinking = bool(ollama.get("thinking")) or os.getenv("OLLAMA_THINKING", "false").lower() == "true"

    model = (s.get("model") or "").strip() or os.getenv("MODEL", get_model_value("default", "model", "gemma4:e2b"))
    stt = (s.get("stt_provider") or "").strip().lower() or (os.getenv("STT_PROVIDER", "echo").strip().lower() or "echo")

    return {
        "ollama_base_url": base_url,
        # Ollama context window. The stock default (2048) is far too small for
        # vision turns — image tokens overflow it and the model hallucinates.
        "ollama_num_ctx": num_ctx,
        "ollama_thinking": thinking,
        "model": model,
        "stt_provider": stt,
        "max_searches": int(limits.get("max_searches") or os.getenv("MAX_SEARCHES", "6")),
        "max_emails": int(limits.get("max_emails") or os.getenv("MAX_EMAILS", "1")),
        # Runaway safety net only; set very high so legitimate long runs aren't cut off.
        "max_tools": int(limits.get("max_tools") or os.getenv("MAX_TOOLS", "1000")),
        "max_tokens": int(limits.get("max_tokens") or os.getenv("MAX_TOKENS", str(get_model_value("default", "max_tokens", 5000)))),
        "temperature": float(limits.get("temperature") or os.getenv("TEMPERATURE", str(get_model_value("default", "temperature", 0.7)))),
    }


# ─── Subprocess re-entrancy (frozen builds) ─────────────────────────────────
# In a PyInstaller bundle sys.executable is the app .exe, not a Python
# interpreter, so `<exe> -m some.module` is meaningless. Instead we re-launch
# the same .exe with LOCALASSIST_ROLE set, and the entry script (server.py)
# dispatches on it before booting the server. In dev we keep today's
# `python -m module` form.
IS_FROZEN = getattr(sys, "frozen", False)


def spawn_env(role: str) -> dict[str, str]:
    """Environment for a role-flagged child (frozen) relaunch of this exe."""
    return {**os.environ, "LOCALASSIST_ROLE": role}


def spawn_argv(role: str, module: str) -> list[str]:
    """Argv to spawn a helper process: the role-flagged exe when frozen, else
    `python -m <module>` for dev."""
    if IS_FROZEN:
        return [sys.executable]
    return [sys.executable, "-m", module]


# Keep helper child console windows from flashing on Windows frozen builds.
# 0 is a no-op flag on non-Windows / when the attribute is absent.
SUBPROCESS_CREATIONFLAGS = (
    getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_FROZEN else 0
)


CONFIG = {
    "open_router_override": os.getenv("USE_OPENROUTER_FIRST", "false").lower() == "true",
    "use_provider": configured_provider or (default_remote if use_external_provider_value else "ollama"),
    "use_external_provider": use_external_provider_value,
    "groq_model":       os.getenv("GROQ_MODEL", get_model_value("tool", "model", "openai/gpt-oss-20b")),
    # Dev: `python -m mcp_infra.server`. Frozen: handled by MCPClient relaunching
    # the exe with LOCALASSIST_ROLE=mcp (MCP_CMD env override still wins if set).
    "mcp_server_cmd": os.getenv("MCP_CMD", f"{sys.executable} -m mcp_infra.server"),
    **resolve_runtime_config(),
}


def apply_runtime_config(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Re-resolve the settings-driven runtime values and write them into the live
    CONFIG dict, so a settings change takes effect on the next turn without a
    restart. CONFIG is the shared mutable store the agent/provider code reads per
    call. Returns the keys that were updated."""
    resolved = resolve_runtime_config(settings)
    CONFIG.update(resolved)
    return resolved


# ─── Ops / infra knobs (env → default, read once) ───────────────────────────
# Process-level plumbing (logging, local daemon/server address, MCP sidecar
# path). NOT user settings — these are env-overridable ops knobs whose defaults
# are already correct for a shipped bundle, so nothing breaks when no `.env` is
# present. Centralized here so every env read lives in config.py and there's one
# place to check what the app reads from the environment.

LOG_DIR = DATA_DIR / "logs"
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
LOG_MAX_BYTES = int(os.getenv("LOG_MAX_BYTES", str(2 * 1024 * 1024)))
LOG_BACKUPS = int(os.getenv("LOG_BACKUPS", "2"))


def ensure_std_streams(filename: str) -> None:
    """In a windowed build sys.stdout/stderr are None, so any print() or a
    StreamHandler write raises. Redirect the missing stream(s) to a log file so
    stray writes are captured instead of crashing. No-op when a console exists."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stream = open(LOG_DIR / filename, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream

# Local server address the dictation daemon calls back to.
DICTATION_SERVER_HOST = os.getenv("DICTATION_SERVER_HOST", "127.0.0.1")
DICTATION_SERVER_PORT = os.getenv("DICTATION_SERVER_PORT", "8000")

# MCP external-servers sidecar file (writable data dir so edits survive updates).
MCP_SERVERS_CONFIG_PATH = Path(os.getenv("MCP_SERVERS_CONFIG", str(DATA_DIR / "mcp_servers.json")))
# SUMMARY_MODEL = "meta-llama/llama-4-scout-17b-16e-instruct"  # using small model for compression tasks
# SUMMARY_MODEL = "llama-3.1-8b-instant" #deprecated :C
# SMALL_MODEL = "llama-3.1-8b-instant" #deprecated :C
SUMMARY_MODEL = get_model_value("summarize", "model", get_model_value("default", "model", "openai/gpt-oss-20b"))
SMALL_MODEL = get_model_value("tool", "model", SUMMARY_MODEL)
# RESPONSE_MODEL = "meta-llama/llama-4-scout-17b-16e-instruct"  #deprecated
RESPONSE_MODEL = get_model_value("answer", "model", get_model_value("default", "model", "qwen/qwen3.6-27b"))
# CODING_MODEL = "llama-3.3-70b-versatile"
CODING_MODEL = get_model_value("coding", "model", RESPONSE_MODEL)
THINKING_MODEL = get_model_value("thinking", "model", RESPONSE_MODEL)

# history options
MAX_HISTORY = 10
SUMMARIZE_THRESHOLD = 8
SUMMARIZE_KEEP_LAST = 3

# coding model routing
# CODING_MODEL = "qwen/qwen3.6-27b"
CODING_PHRASES = [
    "write a", "write me", "generate a", "create a", "make a",
    "fix this", "debug this", "help me code", "how do i implement",
    "whats wrong with", "can you code", "show me how to",
]
CODING_KEYWORDS = {
    "debug", "refactor", "algorithm", "recursion", "compile",
    "stackoverflow", "syntax error", "runtime error", "null pointer",
    "segfault", "dockerfile", "kubernetes", "git", "npm", "pip",
    "import", "instanceof", "polymorphism", "inheritance", "<coding>", "<thinking>"
}

# memory
MEMORY_FILE = DATA_DIR / "memory.json"

def load_memory() -> str:
    try:
        import json
        if MEMORY_FILE.exists():
            data = json.loads(MEMORY_FILE.read_text())
            if not data:
                return ""
            
            output = []
            
            # Manual memories
            manual = data.get("manual", {})
            if manual:
                output.append("User context (manual):")
                for k, v in manual.items():
                    output.append(f"- {k}: {v}")
            
            # Agent-managed preferences (keyed key -> value store).
            agent_managed = data.get("agent_managed", {})
            if isinstance(agent_managed, dict) and agent_managed:
                if output: output.append("") # spacer
                output.append("User preferences:")
                for k, slot in agent_managed.items():
                    val = slot.get("value", "") if isinstance(slot, dict) else slot
                    output.append(f"- {k}: {val}")
            
            return "\n".join(output)
    except Exception:
        pass
    return ""

def get_raw_memory() -> dict:
    try:
        import json
        if MEMORY_FILE.exists():
            return json.loads(MEMORY_FILE.read_text())
    except Exception:
        pass
    return {"manual": {}, "agent_managed": {}}

def save_memory(data: dict):
    import json
    MEMORY_FILE.write_text(json.dumps(data, indent=4))


# ─── Edit-confirmation policy ───────────────────────────────────────────────
# The single source of truth for which tools must be confirmed by the user
# before their tool call is answered (break-and-resume). It lives here (a leaf
# module that imports nothing project-local) because BOTH `db`
# (get_pending_tool_call) and `agent` (the tool loop) need it, and `db` must not
# import `agent` or we'd get a db<->agent import cycle. Previously `db.py` kept
# its own duplicate of this set that had to be manually kept in sync.
#
# The edit-RESULT strings (applied/stale/invalid/read-only/reject) and the
# extra-edit auto-reject message live in agent/edits.py, not here — those are
# agent-turn contract vocabulary, used only inside the agent package, and are
# behavior rather than configuration.

# Tools whose call must be confirmed by the user (break-and-resume): when one
# is called, the turn ends with the tool call left UNANSWERED in the DB and the
# UI surfaces a pending approval derived from DB truth.
REQUIRES_CONFIRMATION = {"propose_edit", "run_command"}
