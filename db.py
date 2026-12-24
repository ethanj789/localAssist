import sqlite3
import json
import uuid
from datetime import datetime
from pathlib import Path

from config import DATA_DIR

DB_FILE = DATA_DIR / "chat_history.db"

def get_db_connection():
    conn = sqlite3.connect(DB_FILE)
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT,
                tool_calls TEXT,
                tool_call_id TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
            )
        """)
        # Migrate: add provider column if it doesn't exist yet
        try:
            conn.execute("ALTER TABLE conversations ADD COLUMN provider TEXT")
        except Exception:
            pass  # column already exists
        # Migrate: add mode column — "assistant" (default) or "coding". Pins the
        # conversation to one agent mode (assistant=aiWorkspace, coding=repo root).
        try:
            conn.execute("ALTER TABLE conversations ADD COLUMN mode TEXT")
        except Exception:
            pass  # column already exists
        # Migrate: add coding_root column — the folder a coding conversation is
        # rooted at. Unset => repo root (config.ROOT_DIR). Coding-only; assistant
        # ignores it. Latest-wins: rewritten whenever a coding /chat turn sends a
        # new root, so a chat can be repointed without starting over.
        try:
            conn.execute("ALTER TABLE conversations ADD COLUMN coding_root TEXT")
        except Exception:
            pass  # column already exists
        # Migrate: add thinking_content column for storing thinking tokens
        try:
            conn.execute("ALTER TABLE messages ADD COLUMN thinking_content TEXT")
        except Exception:
            pass  # column already exists
        # LEGACY: the `images` column is superseded by the generalized `files`
        # column below and is no longer read or written. Kept as a harmless
        # empty column (dropping it would force a SQLite table rebuild).
        try:
            conn.execute("ALTER TABLE messages ADD COLUMN images TEXT")
        except Exception:
            pass  # column already exists
        # Migrate: add files column — stores a JSON list of lean *file objects*
        # for uploaded attachments (PDF/images/...). See file_store.py:
        #   {"type","path":<file_id>,"name","pages","hasText"}
        try:
            conn.execute("ALTER TABLE messages ADD COLUMN files TEXT")
        except Exception:
            pass  # column already exists
        # Subagent sidecar
        conn.execute("""
            CREATE TABLE IF NOT EXISTS subagent_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                tool_call_id TEXT NOT NULL,
                agent_name TEXT NOT NULL,
                task TEXT,
                digest TEXT,
                transcript_json TEXT,
                status TEXT NOT NULL DEFAULT 'done',
                created_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
            )
        """)
        conn.commit()


def create_conversation(title="New Chat", provider: str | None = None, mode: str = "assistant") -> str:
    conv_id = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO conversations (id, title, provider, mode, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (conv_id, title, provider, mode, now, now)
        )
        conn.commit()
    return conv_id

def get_conversations() -> list[dict]:
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT id, title, provider, mode, coding_root, created_at, updated_at FROM conversations ORDER BY updated_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

def get_conversation(conversation_id: str) -> dict | None:
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT id, title, provider, mode, coding_root, created_at, updated_at FROM conversations WHERE id = ?",
            (conversation_id,)
        ).fetchone()
        return dict(row) if row else None


def infer_provider_from_messages(messages: list[dict]) -> str | None:
    for message in messages:
        tool_calls = message.get("tool_calls") or []
        for tool_call in tool_calls:
            if isinstance(tool_call, dict) and "id" in tool_call:
                return "groq"
            if isinstance(tool_call, dict) and "function" in tool_call:
                return "ollama"
    return None


# def resolve_conversation_provider(conversation_id: str, fallback_provider: str) -> str:
#     conv = get_conversation(conversation_id)
#     if not conv:
#         return fallback_provider

#     stored_provider = conv.get("provider")
#     if stored_provider:
#         return stored_provider

#     inferred_provider = infer_provider_from_messages(get_messages(conversation_id))
#     if not inferred_provider:
#         inferred_provider = fallback_provider

#     update_conversation_provider(conversation_id, inferred_provider)
#     return inferred_provider
def resolve_conversation_provider(conversation_id: str, fallback_provider: str) -> str:
    conv = get_conversation(conversation_id)
    if not conv:
        return fallback_provider

    return conv.get("provider") or fallback_provider


def resolve_conversation_mode(conversation_id: str, fallback_mode: str = "assistant") -> str:
    """Return the conversation's pinned agent mode ("assistant" | "coding").
    Mirrors resolve_conversation_provider: a conversation keeps the mode it was
    created with for its whole life. Falls back for unknown conversations."""
    conv = get_conversation(conversation_id)
    if not conv:
        return fallback_mode
    return conv.get("mode") or fallback_mode


def resolve_conversation_coding_root(conversation_id: str, fallback_root: str) -> str:
    """Return the coding conversation's current root folder, or fallback_root if
    unset/unknown. Unlike mode, this is NOT pinned: a coding /chat turn rewrites
    it (latest-wins), so a chat can be repointed at a new folder."""
    conv = get_conversation(conversation_id)
    if not conv:
        return fallback_root
    return conv.get("coding_root") or fallback_root


def get_conversation_title(conversation_id: str) -> str | None:
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT title FROM conversations WHERE id = ?",
            (conversation_id,)
        ).fetchone()
        return row["title"] if row else None

def get_messages(conversation_id: str) -> list[dict]:
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT role, content, tool_calls, tool_call_id, thinking_content, images, files FROM messages WHERE conversation_id = ? ORDER BY id ASC",
            (conversation_id,)
        ).fetchall()
        
        messages = []
        for r in rows:
            msg = {
                "role": r["role"],
                "content": r["content"]
            }
            if r["tool_calls"]:
                msg["tool_calls"] = json.loads(r["tool_calls"])
            if r["tool_call_id"]:
                msg["tool_call_id"] = r["tool_call_id"]
            if r["thinking_content"]:
                msg["thinking_content"] = r["thinking_content"]
            # files is a JSON list of lean file objects (see file_store.py),
            # kept as a separate key so it never pollutes the text sent to the
            # model. The agent rebuilds page-image base64 from these on each
            # turn (file_store.page_rel_paths); extracted text already lives in
            # `content` (spliced at upload), so it's never re-injected here.
            if r["files"]:
                try:
                    file_objs = json.loads(r["files"])
                    if file_objs:
                        msg["files"] = file_objs
                except (json.JSONDecodeError, TypeError):
                    pass
            # LEGACY fallback: a row not yet folded into `files` (e.g. migration
            # couldn't move the source). Expose the old path list so nothing
            # silently vanishes; the agent tolerates both shapes.
            elif r["images"]:
                try:
                    paths = json.loads(r["images"])
                    if paths:
                        msg["images"] = paths
                except (json.JSONDecodeError, TypeError):
                    pass
            messages.append(msg)
        return messages

# Tools whose tool call must be confirmed by the user before it is answered.
# The canonical set lives in config (a leaf module), so both `db` and `agent`
# import it from there without forming a db<->agent import cycle.
from config import REQUIRES_CONFIRMATION


def get_pending_tool_call(conversation_id: str) -> dict | None:
    """Return the conversation's single pending (unanswered) confirm-required
    tool call, or None.

    The pending invariant (DB truth): a conversation has a pending edit iff its
    last message is an ``assistant`` message carrying ``tool_calls`` for a
    confirm-required tool that has NO matching ``tool`` result for that id.
    This is the single source of truth for "show the modal", "disable input",
    and "what to apply on approve", and it survives restart because it lives in
    the DB.

    Returns ``{"tool_call_id", "name", "arguments"}`` for the first
    confirm-required call in that dangling assistant message (there is at most
    one pending per conversation under Option P), else ``None``.
    """
    messages = get_messages(conversation_id)
    # Collect every tool_call_id that already has a tool result answering it.
    answered_ids = {
        m.get("tool_call_id")
        for m in messages
        if m.get("role") == "tool" and m.get("tool_call_id")
    }

    # Walk from the end: the pending call must belong to the LAST assistant
    # tool_calls message. If that message's confirm-required call is answered,
    # there is no pending edit.
    for msg in reversed(messages):
        if msg.get("role") != "assistant":
            continue
        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            continue
        # This is the most recent assistant tool_calls message.
        for tc in tool_calls:
            if not isinstance(tc, dict):
                continue
            func = tc.get("function") or {}
            name = func.get("name")
            tc_id = tc.get("id")
            if (
                name in REQUIRES_CONFIRMATION
                and tc_id
                and tc_id not in answered_ids
            ):
                return {
                    "tool_call_id": tc_id,
                    "name": name,
                    "arguments": func.get("arguments") or "{}",
                }
        # Most recent assistant tool_calls message had no unanswered
        # confirm-required call → nothing pending.
        return None
    return None


def add_message(conversation_id: str, role: str, content: str | None, tool_calls: list | None = None, tool_call_id: str | None = None, thinking_content: str | None = None, files: list | None = None):
    now = datetime.utcnow().isoformat()
    tool_calls_str = json.dumps(tool_calls) if tool_calls else None
    files_str = json.dumps(files) if files else None
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO messages (conversation_id, role, content, tool_calls, tool_call_id, thinking_content, files, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (conversation_id, role, content, tool_calls_str, tool_call_id, thinking_content, files_str, now)
        )
        conn.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (now, conversation_id)
        )
        conn.commit()

def update_conversation_title(conversation_id: str, title: str):
    now = datetime.utcnow().isoformat()
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
            (title, now, conversation_id)
        )
        conn.commit()

def update_conversation_mode(conversation_id: str, mode: str):
    """Record the agent mode ("assistant"|"coding") for this conversation."""
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE conversations SET mode = ? WHERE id = ?",
            (mode, conversation_id)
        )
        conn.commit()


def update_conversation_coding_root(conversation_id: str, coding_root: str):
    """Record the folder a coding conversation is rooted at (latest-wins)."""
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE conversations SET coding_root = ? WHERE id = ?",
            (coding_root, conversation_id)
        )
        conn.commit()


def update_conversation_provider(conversation_id: str, provider: str):
    """Record which provider (groq|ollama) was used for this conversation."""
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE conversations SET provider = ? WHERE id = ?",
            (provider, conversation_id)
        )
        conn.commit()

def update_message_content(conversation_id: str, tool_call_id: str, new_content: str):
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE messages SET content = ? WHERE conversation_id = ? AND tool_call_id = ?",
            (new_content, conversation_id, tool_call_id)
        )
        conn.commit()

def add_subagent_run(
    conversation_id: str,
    tool_call_id: str,
    agent_name: str,
    task: str,
    digest: str,
    transcript: list | dict | None = None,
    status: str = "done",
):
    """Write one subagent sidecar row. `digest` is stored verbatim (the exact
    string used as the inline tool result), not re-derived from the transcript."""
    now = datetime.utcnow().isoformat()
    transcript_str = json.dumps(transcript) if transcript is not None else None
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO subagent_runs (conversation_id, tool_call_id, agent_name, task, digest, transcript_json, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (conversation_id, tool_call_id, agent_name, task, digest, transcript_str, status, now)
        )
        conn.commit()

def get_subagent_run(conversation_id: str, tool_call_id: str) -> dict | None:
    """Fetch a subagent run by (conversation_id, tool_call_id); `transcript` is
    parsed from JSON into a Python object (or None)."""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT * FROM subagent_runs WHERE conversation_id = ? AND tool_call_id = ?",
            (conversation_id, tool_call_id)
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    raw = d.get("transcript_json")
    try:
        d["transcript"] = json.loads(raw) if raw else None
    except (json.JSONDecodeError, TypeError):
        d["transcript"] = None
    return d

def get_subagent_runs(conversation_id: str) -> list[dict]:
    """Return all subagent runs for a conversation, oldest first, with each
    row's `transcript_json` parsed into `transcript`. Used to restore the
    subagent-activity panel on chat reopen (mirrors how pending edits are
    restored from the DB). Keyed by conversation only — scoped to the current
    chat, matching the sidebar model."""
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM subagent_runs WHERE conversation_id = ? ORDER BY id ASC",
            (conversation_id,)
        ).fetchall()
    out = []
    for row in rows:
        d = dict(row)
        raw = d.pop("transcript_json", None)
        try:
            d["transcript"] = json.loads(raw) if raw else None
        except (json.JSONDecodeError, TypeError):
            d["transcript"] = None
        out.append(d)
    return out


def delete_conversation(conversation_id: str):
    with get_db_connection() as conn:
        conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        conn.commit()
    # Remove the conversation's stored files so they don't orphan on disk.
    try:
        import file_store
        file_store.delete_conversation_files(conversation_id)
    except Exception:
        pass

def clear_all_conversations():
    with get_db_connection() as conn:
        conn.execute("DELETE FROM conversations")
        conn.commit()
    try:
        import file_store
        file_store.delete_all_files()
    except Exception:
        pass

def cleanup_old_conversations(days=30):
    import datetime as dt
    cutoff = (dt.datetime.utcnow() - dt.timedelta(days=days)).isoformat()
    with get_db_connection() as conn:
        conn.execute("DELETE FROM conversations WHERE updated_at < ?", (cutoff,))
        conn.commit()
    # Prune file folders whose conversation no longer exists in the DB.
    try:
        remaining_ids = [r["id"] for r in get_conversations()]
    except Exception:
        remaining_ids = []
    try:
        import file_store
        file_store.prune_orphaned_files(remaining_ids)
    except Exception:
        pass
