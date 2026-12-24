import logging

from config import load_memory
import prompts

log = logging.getLogger(__name__)


def build_system_prompt(lean: bool = False) -> str:
    """Assemble the system prompt exactly as a live turn does.

    Single source of truth for the system string so the KV-cache warmup
    (server.py) and the real agent turn stay byte-identical. The edit log is no
    longer embedded here — pending edits are DB truth and applied edits leave
    their real tool result in history, so nothing edit-related belongs in the
    system prompt (which would nuke the KV cache on every change). Memory is the
    one accepted KV nuker and stays.

    `lean` swaps the full SYSTEM_PROMPT for the trimmed SYSTEM_PROMPT_LEAN. Both
    variants append the same memory-management block and user memory, so the
    only prefix difference is the base prompt.
    """
    memory = load_memory()
    base = prompts.SYSTEM_PROMPT_LEAN if lean else prompts.SYSTEM_PROMPT
    system = base + "\n\n" + prompts.MEMORY_MANAGEMENT_PROMPT
    if memory:
        system = system + "\n\n" + memory
    return system


def build_ollama_tools(mcp_tools: list[dict], lean: bool = False) -> list[dict]:
    """Map MCP tool defs into the Ollama tools array shape. Shared by the
    agent turn and the KV-cache warmup so the rendered prompt prefix matches.

    `lean` substitutes a tool's one-line lean description (from the registry's
    LEAN_DESCRIPTIONS map) for the full `description`. Schemas are unchanged —
    the model still needs the real parameters; only the prose shrinks. A tool
    with no lean entry (e.g. an external MCP tool) keeps its full description. In
    lean mode the model can call get_tool_info to pull a full description back on
    demand."""
    lean_map = {}
    if lean:
        from tools.registry import LEAN_DESCRIPTIONS
        lean_map = LEAN_DESCRIPTIONS
    out = []
    for t in mcp_tools:
        name = t["name"]
        desc = lean_map.get(name) or t.get("description", "")
        out.append({
            "type": "function",
            "function": {
                "name": name,
                "description": desc,
                "parameters": t.get("inputSchema", {}),
            },
        })
    if lean:
        from tools.registry import GET_TOOL_INFO_TOOL
        out.append({
            "type": "function",
            "function": {
                "name": GET_TOOL_INFO_TOOL["name"],
                "description": GET_TOOL_INFO_TOOL["description"],
                "parameters": GET_TOOL_INFO_TOOL["inputSchema"],
            },
        })
    return out
