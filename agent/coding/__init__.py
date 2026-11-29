"""
agent/coding/ — the Cline-style CODING agent mode.

A self-contained agent loop, rooted at the repository root (so it can work on
localAssist itself), kept separate from the assistant loop (agent/loop.py) by
design: its terminator, tool roster, and root differ. It imports the shared
mechanics (SSE formatting, Ollama streaming, tool-call parsing, id-minting, DB
writes, the confirm-gate apply helpers) rather than reimplementing them.

Modules:
    prompt   — the coding system prompt (swapped in on mode switch; nukes KV)
    tools    — the coding tool roster + roster-building helper
    results  — coding-specific tool-result strings (command/ask/completion)
    loop     — coding_tool_loop: own while-True, own terminator, own dispatch

FUTURE: unify this with agent/loop.py into one mode-parameterized loop; and
centralize tool registries so each agent imports its roster from tools/.
"""

CODING_MODE = "coding"
