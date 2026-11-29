"""Standalone tests for tools/repo_files.py (no pytest).

Run: .venv\\Scripts\\python.exe -m tests.test_repo_files
"""
import asyncio
import tempfile
from pathlib import Path

from tools import repo_files


def _build_tree(root: Path):
    (root / "server.py").write_text("import os\n\ndef run_loop():\n    return 42\n", encoding="utf-8")
    (root / "notes.txt").write_text("hello world\nthe magic keyword lives here\nbye\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=abc123\n", encoding="utf-8")
    (root / "api_key.txt").write_text("sk-xxxx\n", encoding="utf-8")
    for junk in (".venv", ".git", ".kiro", "node_modules", "__pycache__", "chat_files", ".index"):
        d = root / junk
        d.mkdir()
        (d / "junk.py").write_text("the magic keyword is also buried in junk here\n", encoding="utf-8")


def _text(result) -> str:
    return result[0].text if result else ""


def test_skip_dirs_excluded():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _build_tree(root)
        out = _text(asyncio.run(repo_files._repo_search_workspace(None, root)))
        assert "server.py" in out, out
        for junk in (".venv/", ".git/", ".kiro/", "node_modules/", "__pycache__/", "chat_files/", ".index/"):
            assert junk not in out, f"skip dir leaked: {junk}\n{out}"
        print("ok test_skip_dirs_excluded")


def test_sensitive_blocked_in_listing():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _build_tree(root)
        out = _text(asyncio.run(repo_files._repo_search_workspace(None, root)))
        assert ".env" not in out, out
        assert "api_key.txt" not in out, out
        print("ok test_sensitive_blocked_in_listing")


def test_sensitive_read_denied():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _build_tree(root)
        out = _text(asyncio.run(repo_files._repo_read_file(".env", root=root)))
        assert "Access denied" in out, out
        print("ok test_sensitive_read_denied")


def test_fuzzy_filename():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _build_tree(root)
        out = _text(asyncio.run(repo_files._repo_search_workspace("servr", root)))
        assert "server.py" in out, out
        print("ok test_fuzzy_filename")


def test_content_match_line_ranges():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _build_tree(root)
        out = _text(asyncio.run(repo_files._repo_search_workspace("magic keyword", root)))
        assert "notes.txt" in out, out
        assert "lines" in out, out
        # junk dirs must NOT contribute content hits
        assert "junk.py" not in out, out
        print("ok test_content_match_line_ranges")


def test_glob():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _build_tree(root)
        out = _text(asyncio.run(repo_files._repo_search_workspace("*.py", root)))
        assert "server.py" in out, out
        assert "notes.txt" not in out, out
        print("ok test_glob")


def test_result_cap():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for i in range(repo_files.MAX_RESULT_FILES + 20):
            (root / f"f{i}.py").write_text("x = 1\n", encoding="utf-8")
        out = _text(asyncio.run(repo_files._repo_search_workspace(None, root)))
        assert "capped" in out, out
        print("ok test_result_cap")


def test_read_file_ok():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _build_tree(root)
        out = _text(asyncio.run(repo_files._repo_read_file("server.py", root=root)))
        assert "run_loop" in out, out
        print("ok test_read_file_ok")


def test_read_file_jail():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _build_tree(root)
        out = _text(asyncio.run(repo_files._repo_read_file("../outside.txt", root=root)))
        assert "Access denied" in out or "not found" in out.lower(), out
        print("ok test_read_file_jail")


def main():
    test_skip_dirs_excluded()
    test_sensitive_blocked_in_listing()
    test_sensitive_read_denied()
    test_fuzzy_filename()
    test_content_match_line_ranges()
    test_glob()
    test_result_cap()
    test_read_file_ok()
    test_read_file_jail()
    print("\nALL PASS")


if __name__ == "__main__":
    main()
