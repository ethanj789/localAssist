"""Standalone tests for conversation `mode` persistence (no pytest).

Run: .venv\\Scripts\\python.exe -m tests.test_mode_persistence
"""
import tempfile
from pathlib import Path

import db


def _fresh_db():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    db.DB_FILE = Path(tmp.name)
    db.init_db()
    return Path(tmp.name)


def test_default_mode_assistant():
    _fresh_db()
    cid = db.create_conversation()
    conv = db.get_conversation(cid)
    assert conv["mode"] == "assistant", conv
    print("ok test_default_mode_assistant")


def test_coding_mode_persisted():
    _fresh_db()
    cid = db.create_conversation(mode="coding")
    conv = db.get_conversation(cid)
    assert conv["mode"] == "coding", conv
    assert db.resolve_conversation_mode(cid) == "coding"
    print("ok test_coding_mode_persisted")


def test_resolve_unknown_falls_back():
    _fresh_db()
    assert db.resolve_conversation_mode("does-not-exist") == "assistant"
    assert db.resolve_conversation_mode("does-not-exist", "coding") == "coding"
    print("ok test_resolve_unknown_falls_back")


def test_update_mode():
    _fresh_db()
    cid = db.create_conversation(mode="assistant")
    db.update_conversation_mode(cid, "coding")
    assert db.resolve_conversation_mode(cid) == "coding"
    print("ok test_update_mode")


def test_conversations_list_includes_mode():
    _fresh_db()
    db.create_conversation(mode="coding")
    rows = db.get_conversations()
    assert rows and "mode" in rows[0], rows
    print("ok test_conversations_list_includes_mode")


def main():
    test_default_mode_assistant()
    test_coding_mode_persisted()
    test_resolve_unknown_falls_back()
    test_update_mode()
    test_conversations_list_includes_mode()
    print("\nALL PASS")


if __name__ == "__main__":
    main()
