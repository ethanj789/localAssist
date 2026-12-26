"""Extracts search text from a spoken transcript via Granite over Ollama.

For web searches, an optional regex pre-filter short-circuits clean queries to
skip the model call (latency only: regex alone fails messy cases, so it never
replaces Granite, just skips it when there's nothing to fix).
"""
from __future__ import annotations

import json
import logging
import re

import httpx

log = logging.getLogger(__name__)

_MODEL = "ibm/granite4:350m-h"
_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}
_PROMPT = """Extract the search topic from spoken speech-to-text. Drop any leading command
words, filler, stutters, and self-corrections. Output JSON {"query": "..."}.
Examples:
input: "look up flights to lisbon"  -> {"query": "flights to lisbon"}
input: "search cheapest 3d printer"  -> {"query": "cheapest 3d printer"}
input: "um google italian restaurants near me"  -> {"query": "italian restaurants near me"}
input: "find uh symptoms of no wait causes of vertigo"  -> {"query": "causes of vertigo"}
input: "who won the 1998 world cup"  -> {"query": "who won the 1998 world cup"}"""

_SITE_PROMPT = """The user wants to search inside a website. Output JSON {"query": "..."} with only the words to type into that site's search box.
Leave out the website name, command words and filler.
Examples:
"youtube pasta recipes" -> {"query": "pasta recipes"}
"see if reddit has anything on standing desks" -> {"query": "standing desks"}
"uh browse github for a markdown parser" -> {"query": "markdown parser"}
"i wanna buy running shoes on amazon" -> {"query": "running shoes"}
"put on some valorant streams on twitch" -> {"query": "valorant streams"}"""

# Leading command/filler words a clean query won't have. If none of these show up
# and the text has no stutter/self-correction markers, skip Granite.
_LEADING_CMD = re.compile(
    r"^\s*(search|google|look\s+up|find|search\s+for|look\s+for)\b", re.IGNORECASE
)
_DISFLUENCY = re.compile(r"\b(um+|uh+|er+|no\s+wait|i\s+mean)\b", re.IGNORECASE)


def _regex_is_clean(transcript: str) -> bool:
    """True when the transcript has no command prefix and no disfluency markers:
    nothing for Granite to strip, so use it verbatim."""
    return not _LEADING_CMD.search(transcript) and not _DISFLUENCY.search(transcript)


def clean_query(transcript: str, base_url: str, *, skip_clean: bool = True) -> str:
    transcript = transcript.strip()
    if not transcript or (skip_clean and _regex_is_clean(transcript)):
        return transcript
    return _ask_granite(_PROMPT, transcript, base_url) or transcript


def site_query(transcript: str, base_url: str) -> str:
    """Words to type into a website's search box; "" if the model call fails."""
    return _ask_granite(_SITE_PROMPT, transcript, base_url)


def _ask_granite(prompt: str, transcript: str, base_url: str) -> str:
    payload = {
        "model": _MODEL,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": transcript},
        ],
        "stream": False,
        "think": False,          # Granite 400s on think:true
        "format": _SCHEMA,
        "options": {"temperature": 0.0},
    }
    try:
        resp = httpx.post(f"{base_url}/api/chat", json=payload, timeout=30.0)
        resp.raise_for_status()
        content = resp.json()["message"]["content"]
        return json.loads(content).get("query", "").strip()
    except Exception as exc:
        log.warning("[command] query extraction failed: %s", exc)
        return ""
