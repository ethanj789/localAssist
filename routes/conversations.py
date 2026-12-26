from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import db

router = APIRouter()


class RenameConversationRequest(BaseModel):
    title: str


@router.get("/conversations")
async def get_conversations():
    db.cleanup_old_conversations()
    return db.get_conversations()


@router.get("/conversations/{conversation_id}")
async def get_conversation_details(conversation_id: str):
    conv = db.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    messages = db.get_messages(conversation_id)
    return {"conversation": conv, "messages": messages}


@router.get("/subagent_runs/{conversation_id}")
async def get_subagent_runs(conversation_id: str):
    """Return all persisted subagent runs for a conversation (oldest first),
    each with its parsed transcript, so the subagent-activity panel can restore
    past runs on reopen. Returns an empty list when there are none."""
    return {"runs": db.get_subagent_runs(conversation_id)}


@router.put("/conversations/{conversation_id}")
async def rename_conversation(conversation_id: str, req: RenameConversationRequest):
    conv = db.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    db.update_conversation_title(conversation_id, req.title)
    return {"status": "ok", "title": req.title}


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str):
    conv = db.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    db.delete_conversation(conversation_id)
    return {"status": "ok"}
