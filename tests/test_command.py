"""Standalone tests for tools/command.py (no pytest).

Run: .venv\\Scripts\\python.exe -m tests.test_command
"""
import asyncio
import tempfile
from pathlib import Path

from tools import command as cmd


def test_validate_accepts_plain():
    assert cmd.validate_command("python --version")["ok"]
    assert cmd.validate_command("dir")["ok"]
    assert cmd.validate_command("python -m tests.test_command")["ok"]
    print("ok test_validate_accepts_plain")


def test_validate_rejects_parent():
    r = cmd.validate_command("type ..\\notes.txt")
    assert not r["ok"] and "traversal" in r["error"].lower(), r
    assert not cmd.validate_command("cd ../.. && dir")["ok"]
    print("ok test_validate_rejects_parent")


def test_validate_rejects_absolute():
    # All harmless reads/listings — we only assert the absolute/UNC-path guard
    # fires, never anything destructive.
    assert not cmd.validate_command(r"type C:\Windows\win.ini")["ok"]
    assert not cmd.validate_command("cat /etc/hostname")["ok"]
    assert not cmd.validate_command(r"dir \\server\share")["ok"]
    print("ok test_validate_rejects_absolute")


def test_validate_rejects_home():
    assert not cmd.validate_command("dir ~")["ok"]
    assert not cmd.validate_command("ls $HOME")["ok"]
    assert not cmd.validate_command("dir %USERPROFILE%")["ok"]
    print("ok test_validate_rejects_home")


def test_validate_empty():
    assert not cmd.validate_command("")["ok"]
    assert not cmd.validate_command("   ")["ok"]
    print("ok test_validate_empty")


def test_run_captures_output():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        out = asyncio.run(cmd.run_command("Write-Output 'hello-from-test'", root=root))
        assert "hello-from-test" in out, out
        assert "Exit code: 0" in out, out
        print("ok test_run_captures_output")


def test_run_under_selector_loop():
    """Regression: uvicorn on Windows runs a SelectorEventLoop, where the
    asyncio subprocess API raises NotImplementedError. run_command must work
    there (it runs subprocess in a worker thread). Reproduce that loop exactly."""
    import sys
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        if sys.platform == "win32":
            loop = asyncio.SelectorEventLoop()
        else:
            loop = asyncio.new_event_loop()
        try:
            out = loop.run_until_complete(
                cmd.run_command("Write-Output 'sel-loop-ok'", root=root)
            )
        finally:
            loop.close()
        assert "sel-loop-ok" in out, out
        assert "NotImplementedError" not in out, out
        print("ok test_run_under_selector_loop")


def test_run_utf8_output():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        # A non-ASCII string must survive intact (not mojibake) thanks to the
        # UTF-8 output-encoding prefix.
        out = asyncio.run(cmd.run_command("Write-Output 'café—✓'", root=root))
        assert "café—✓" in out, out
        print("ok test_run_utf8_output")


def test_run_timeout():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        out = asyncio.run(cmd.run_command("Start-Sleep -Seconds 10", timeout=2, root=root))
        assert "timed out" in out.lower(), out
        print("ok test_run_timeout")


def test_run_truncation_head_and_tail():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        # Emit a long run of 'A's then a unique tail marker so we can assert
        # BOTH ends survive (head-only truncation would drop the marker).
        big = cmd.MAX_OUTPUT_CHARS + 5000
        out = asyncio.run(cmd.run_command(f"('A' * {big}) + 'TAILMARKER'", root=root))
        assert "elided" in out.lower(), out[-200:]
        assert "AAAA" in out, "head missing"
        assert "TAILMARKER" in out, "tail missing — head-only truncation regressed"
        print("ok test_run_truncation_head_and_tail")


def test_unit_truncate_keeps_both_ends():
    s = "H" * 100 + "M" * (cmd.MAX_OUTPUT_CHARS) + "T" * 100
    out = cmd._truncate(s)
    assert out.startswith("H"), out[:20]
    assert out.rstrip().endswith("T"), out[-20:]
    assert "elided" in out
    print("ok test_unit_truncate_keeps_both_ends")


def test_run_cwd_outside_rejected():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "repo"
        root.mkdir()
        out = asyncio.run(cmd.run_command("dir", cwd="..", root=root))
        assert "outside the repository" in out.lower(), out
        print("ok test_run_cwd_outside_rejected")


def main():
    test_validate_accepts_plain()
    test_validate_rejects_parent()
    test_validate_rejects_absolute()
    test_validate_rejects_home()
    test_validate_empty()
    test_run_captures_output()
    test_run_under_selector_loop()
    test_run_utf8_output()
    test_run_timeout()
    test_run_truncation_head_and_tail()
    test_unit_truncate_keeps_both_ends()
    test_run_cwd_outside_rejected()
    print("\nALL PASS")


if __name__ == "__main__":
    main()
