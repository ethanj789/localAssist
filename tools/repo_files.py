"""
tools/repo_files.py — Repo-rooted file tools for CODING mode.

Assistant mode stays pinned to aiWorkspace via tools/files.py (unchanged). The
coding agent is rooted at the repository root (config.ROOT_DIR) so it can read,
search, and edit localAssist itself. These functions take the root explicitly
and apply a WIDER skip set (SKIP_DIRS_CODING) so a repo-wide walk never crawls
the virtualenv, VCS, caches, chat storage, or the vector index.

Matching reuses the pure helpers in tools/files.py (fuzzy filename,
separator-normalized name, content line ranges) — only the root and skip set
differ. A result cap keeps a repo-wide keyword scan bounded (search-hygiene).
"""
import os
import fnmatch
import logging
from pathlib import Path
from mcp import types

from config import ROOT_DIR
from tools.files import (
    SKIP_DIRS,
    MAX_SCAN_BYTES,
    _is_sensitive,
    _is_scannable,
    _normalize_name,
    _fuzzy_filename_match,
    _FUZZY_FILENAME_THRESHOLD,
    _find_topic_ranges,
    _is_glob_pattern,
    _read_scannable,
)

log = logging.getLogger(__name__)

# Coding mode walks the whole repo, so the skip set must exclude everything the
# assistant's aiWorkspace walk never had to think about: the venv, VCS, IDE/tool
# config, dependency and build output, chat storage, and the vector index.
SKIP_DIRS_CODING = SKIP_DIRS | {
    ".kiro", "chat_files", "voiceChats", "scratch", ".index",
    "static",  # vendored fonts/css/js assets — heavy, not source the agent edits
    ".pytest_cache", ".ruff_cache", "htmlcov", ".idea", ".vscode",
    "site-packages", "env",
}

# Result caps so a repo-wide keyword scan stays bounded (search-hygiene rule).
MAX_RESULT_FILES = 50
MAX_SNIPPET_LINES = 200

CODING_ROOT = ROOT_DIR


def _walk_repo(root: Path, skip_dirs: set[str]):
    """Yield (abs_path, rel_path) for every non-skipped, non-symlink file under
    root. rel_path uses forward slashes. Mirrors the os.walk + dirs[:] prune
    pattern used across tools/files.py, with the coding skip set."""
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        level = Path(dirpath).relative_to(root)
        prefix = str(level).replace("\\", "/") if str(level) != "." else ""
        for f in files:
            abs_path = Path(dirpath) / f
            if abs_path.is_symlink():
                continue
            rel_path = f if not prefix else f"{prefix}/{f}"
            yield abs_path, rel_path


# ── search (keyword / glob / fuzzy / content) ─────────────────────────────────

def _repo_list_by_glob(pattern: str, root: Path = CODING_ROOT) -> list[types.TextContent]:
    pattern = pattern.lstrip("./\\")
    lines: list[str] = []
    for abs_path, rel_path in _walk_repo(root, SKIP_DIRS_CODING):
        if _is_sensitive(abs_path.name, rel_path):
            continue
        target = rel_path if ("/" in pattern or "\\" in pattern) else abs_path.name
        if fnmatch.fnmatch(target.lower(), pattern.lower()):
            lines.append(f"  {rel_path}")
            if len(lines) >= MAX_RESULT_FILES:
                lines.append(f"  … (capped at {MAX_RESULT_FILES} files; narrow the pattern)")
                break
    if not lines:
        return [types.TextContent(type="text", text=f"No files matching '{pattern}'.")]
    return [types.TextContent(type="text", text=f"Files matching '{pattern}':\n" + "\n".join(lines))]


def _repo_keyword_search(topic: str | None, root: Path = CODING_ROOT) -> list[types.TextContent]:
    """Keyword/fuzzy/content search over the repo. No topic -> list all files.
    Reuses tools/files.py matching; adds result caps. No semantic search."""
    topic_lower = topic.lower() if topic else None
    topic_norm = _normalize_name(topic) if topic else None

    file_count = 0
    snippet_lines = 0
    capped = False
    lines: list[str] = []

    for abs_path, rel_path in _walk_repo(root, SKIP_DIRS_CODING):
        if file_count >= MAX_RESULT_FILES or snippet_lines >= MAX_SNIPPET_LINES:
            capped = True
            break

        if topic_lower is None:
            if not _is_sensitive(abs_path.name, rel_path):
                lines.append(f"  {rel_path}")
                file_count += 1
            continue

        name = abs_path.name
        if topic_lower in name.lower():
            lines.append(f"  {rel_path}  [match: filename]")
            file_count += 1
            continue
        if topic_norm and topic_norm in _normalize_name(rel_path):
            lines.append(f"  {rel_path}  [match: name]")
            file_count += 1
            continue
        if _fuzzy_filename_match(topic_lower, name) >= _FUZZY_FILENAME_THRESHOLD:
            lines.append(f"  {rel_path}  [match: filename (fuzzy)]")
            file_count += 1
            continue

        if not _is_scannable(abs_path, rel_path):
            continue
        file_lines = _read_scannable(abs_path)
        if file_lines is None:
            continue
        hit_ranges = _find_topic_ranges(file_lines, topic_lower, context=2)
        if hit_ranges:
            range_strs = ", ".join(f"{s}-{e}" for s, e in hit_ranges)
            lines.append(f"  {rel_path}  [match: lines {range_strs}]")
            file_count += 1
            snippet_lines += sum(e - s + 1 for s, e in hit_ranges)

    if not lines:
        return [types.TextContent(type="text", text="No files found.")]
    if capped:
        lines.append(f"  … (results capped at {MAX_RESULT_FILES} files / {MAX_SNIPPET_LINES} snippet lines; narrow the query)")
    return [types.TextContent(type="text", text="\n".join(lines))]


async def _repo_search_workspace(query: str | None, root: Path = CODING_ROOT) -> list[types.TextContent]:
    """Coding-mode search_workspace: glob when the query looks like a pattern,
    otherwise keyword/fuzzy/content. No semantic matching (unlike assistant)."""
    if not query:
        return _repo_keyword_search(None, root)
    if _is_glob_pattern(query):
        return _repo_list_by_glob(query, root)
    return _repo_keyword_search(query, root)


# ── read ──────────────────────────────────────────────────────────────────────

async def _repo_read_file(path: str, start: int = 1, count: int | None = None,
                          root: Path = CODING_ROOT) -> list[types.TextContent]:
    """Read a file under the repo root with the same jail/symlink/sensitive
    guards as the aiWorkspace reader, re-anchored to `root`."""
    from tools.files import MAX_FILE_LINES, _has_symlink_component

    raw = root / path
    if _has_symlink_component(raw):
        return [types.TextContent(type="text", text="Access denied: symlinks not allowed.")]
    target = raw.resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return [types.TextContent(type="text", text="Access denied.")]
    if target.is_symlink():
        return [types.TextContent(type="text", text="Access denied: symlinks not allowed.")]
    if _is_sensitive(target.name, path):
        return [types.TextContent(type="text", text="Access denied: sensitive file.")]

    try:
        size = target.stat().st_size
    except FileNotFoundError:
        return [types.TextContent(type="text", text=f"File not found: {path}. Include the file extension. Use search_workspace to list files.")]

    with target.open("rb") as f:
        raw_bytes = f.read(MAX_SCAN_BYTES)
    truncated_by_size = size > MAX_SCAN_BYTES
    all_lines = raw_bytes.decode(errors="replace").splitlines()
    total = len(all_lines)

    if total == 0:
        return [types.TextContent(type="text", text=f"{path}: empty file.")]
    if count is not None and count <= 0:
        return [types.TextContent(type="text", text="count must be > 0.")]

    start = max(1, min(start, total))
    end = (start + count - 1) if count is not None else total
    end = min(end, start + MAX_FILE_LINES - 1, total)
    selected = all_lines[start - 1:end]
    was_clamped = end < total and (count is None or start + count - 1 > end)

    if truncated_by_size:
        header = f"Contents of {path} (lines {start}-{end}, file exceeds size limit — prefix only):\n\n"
    else:
        header = f"Contents of {path} (lines {start}-{end} of {total}):\n\n"
    content = "\n".join(selected)
    if was_clamped or truncated_by_size:
        content += f"\n\n[... truncated at line {end} of {total}{'+ (file exceeds size limit)' if truncated_by_size else ''}]"

    return [types.TextContent(type="text", text=header + content)]
