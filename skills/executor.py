"""
Skill executor: run a skill's hard-coded tool steps and package the results as
model-only context for the user's /command message.
"""

import json
import logging
from datetime import date, datetime

from agent.sse import _sse

log = logging.getLogger(__name__)


def _interpolate(template: str, context: dict) -> str:
    """Simple {key} variable substitution in a string."""
    result = template
    for key, value in context.items():
        result = result.replace("{" + key + "}", str(value))
    return result


def _interpolate_args(args: dict, context: dict) -> dict:
    """Interpolate all string values in an args dict."""
    return {k: _interpolate(v, context) if isinstance(v, str) else v for k, v in args.items()}


def _parse_skill_inputs(skill: dict, raw_args: str) -> dict:
    """
    Parse user-provided arguments for a skill.
    
    Simple strategy: if there's one required input, the entire raw_args string
    is its value. If multiple, split by spaces (first N-1 are positional, last
    gets the remainder). Falls back to defaults for missing optional inputs.
    """
    inputs = skill.get("inputs", [])
    if not inputs:
        return {}

    result = {}
    parts = raw_args.strip().split() if raw_args.strip() else []

    required = [i for i in inputs if i.get("required", False)]
    optional = [i for i in inputs if not i.get("required", False)]

    if len(required) == 1 and not optional:
        # Single required arg: whole string is its value
        result[required[0]["name"]] = raw_args.strip()
    elif len(required) <= 1 and len(inputs) == 1:
        # Single input total
        result[inputs[0]["name"]] = raw_args.strip() if raw_args.strip() else inputs[0].get("default", "")
    else:
        # Positional assignment
        all_inputs = required + optional
        for i, inp in enumerate(all_inputs):
            if i < len(parts) - 1:
                result[inp["name"]] = parts[i]
            elif i == len(all_inputs) - 1 and parts:
                # Last arg gets remainder
                result[inp["name"]] = " ".join(parts[i:])
            else:
                result[inp["name"]] = inp.get("default", "")

    # Fill defaults for anything missing
    for inp in inputs:
        if inp["name"] not in result or not result[inp["name"]]:
            result[inp["name"]] = inp.get("default", "")

    return result


def _resolve_current_location() -> str | None:
    """
    Read the user's current location from the manual section of memory.json.
    Returns the stored location string, or None if it isn't set.
    """
    try:
        from config import get_raw_memory
        manual = get_raw_memory().get("manual", {}) or {}
        location = str(manual.get("location", "")).strip()
        return location or None
    except Exception as e:
        log.warning("skill_executor: reading location from memory failed: %s", e)
        return None


async def run_skill_steps(skill: dict, raw_args: str, mcp):
    """Yields SSE strings, then the skill's `files` entry (a dict)."""
    skill_name = skill["name"]

    # Parse inputs
    user_inputs = _parse_skill_inputs(skill, raw_args)

    # Resolve the user's current location from memory (manual section), so inputs
    # can fall back to the user's stored city instead of a hardcoded default.
    current_location = _resolve_current_location()

    # If an input was left empty or explicitly asks for the current location,
    # substitute the stored location when we have one.
    for inp in skill.get("inputs", []):
        name = inp["name"]
        value = user_inputs.get(name, "")
        if current_location and (not value or value == "{current_location}"):
            user_inputs[name] = current_location
        elif value == "{current_location}":
            # No stored location to resolve the sentinel — fall back to the
            # input's static fallback so the sentinel never leaks downstream.
            user_inputs[name] = inp.get("fallback", "Atlanta")

    # Build interpolation context with built-in variables
    context = {
        "date": date.today().isoformat(),
        "time": datetime.now().strftime("%H:%M"),
        "day": datetime.now().strftime("%A"),
        "current_location": current_location or "",
        **user_inputs,
    }

    yield _sse("skill_start", json.dumps({
        "name": skill_name,
        "command": skill["command"],
        "inputs": user_inputs,
        "total_steps": len(skill["steps"]),
    }))

    log.info("skill_executor: starting '%s' with inputs=%s", skill_name, user_inputs)

    step_results: list[dict] = []

    for i, step in enumerate(skill["steps"]):
        step_id = step.get("id", f"step_{i}")
        tool_name = step["tool"]
        tool_args = _interpolate_args(step.get("args", {}), context)
        progress = {"step_index": i, "step_id": step_id, "total_steps": len(skill["steps"])}

        yield _sse("skill_step", json.dumps({**progress, "status": "running"}))
        try:
            result = await mcp.call_tool(tool_name, tool_args)
            log.info("skill step %s/%s done: %s | result_len=%d", i+1, len(skill["steps"]), tool_name, len(result))
        except Exception as e:
            result = f"Error calling {tool_name}: {e}"
            log.error("skill step %s/%s failed: %s | %s", i+1, len(skill["steps"]), tool_name, e)

        # Store in context for future step interpolation
        if step.get("output_key"):
            context[step["output_key"]] = result

        step_results.append({"step_id": step_id, "tool": tool_name, "args": tool_args, "result": result})
        yield _sse("skill_step", json.dumps({**progress, "status": "done"}))

    yield _sse("skill_complete", json.dumps({
        "name": skill_name,
        "steps_completed": len(skill["steps"]),
    }))
    yield {"type": "skill", "text": _build_context(skill, step_results, context)}


def _build_context(skill: dict, step_results: list[dict], context: dict) -> str:
    parts = [f"[Results of the {skill['command']} command, gathered for this message]"]

    # Include the result prompt if defined
    result_prompt = skill.get("result_prompt", "")
    if result_prompt:
        parts.append(_interpolate(result_prompt, context))
        parts.append("")

    for sr in step_results:
        parts.append(f"--- [{sr['step_id']}] {sr['tool']}({json.dumps(sr['args'])}) ---")
        parts.append(sr["result"])
        parts.append("")

    return "\n".join(parts)
