"""Hands a spoken agent prompt from the dictation daemon to the web UI.

The daemon posts the text and opens the UI, which claims it once and sends it as
a new chat. The text never travels in a URL, so a link can't prompt the agent.
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from routes.settings import require_local

router = APIRouter(prefix="/api/voice-prompt", dependencies=[Depends(require_local)])

_TTL_SECONDS = 60.0
_pending: tuple[float, str] | None = None


class VoicePrompt(BaseModel):
    text: str


@router.post("")
async def put_prompt(body: VoicePrompt):
    global _pending
    _pending = (time.monotonic(), body.text)
    return {"status": "ok"}


@router.post("/claim")
async def claim_prompt():
    global _pending
    pending, _pending = _pending, None
    fresh = pending is not None and time.monotonic() - pending[0] < _TTL_SECONDS
    return {"text": pending[1] if fresh else ""}
