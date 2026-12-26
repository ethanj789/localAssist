from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from config import get_raw_memory, save_memory
from tools.memory import normalize_key, upsert_entry

router = APIRouter()


@router.get("/memory")
async def get_memory():
    return get_raw_memory()


class MemorySlotIn(BaseModel):
    key: str
    value: str
    bucket: str = "agent_managed"  # "manual" | "agent_managed" (UI always sends explicit)


@router.put("/memory")
async def upsert_memory_slot(slot: MemorySlotIn):
    bucket = slot.bucket
    if bucket not in ("manual", "agent_managed"):
        raise HTTPException(status_code=400, detail=f"Invalid bucket '{bucket}'.")

    k = normalize_key(slot.key)
    value = (slot.value or "").strip()
    if not k:
        raise HTTPException(status_code=400, detail="Key is empty after normalization.")
    if not value:
        raise HTTPException(status_code=400, detail="Value is required.")

    data = get_raw_memory()
    manual = data.get("manual") if isinstance(data.get("manual"), dict) else {}
    agent_managed = data.get("agent_managed") if isinstance(data.get("agent_managed"), dict) else {}

    if bucket == "manual":
        # A key lives in exactly one bucket: promoting to manual drops any
        # agent-managed entry with the same key.
        agent_managed.pop(k, None)
        manual[k] = value  # manual entries are plain key -> value strings
    else:
        manual.pop(k, None)
        upsert_entry(agent_managed, k, value)

    data["manual"] = manual
    data["agent_managed"] = agent_managed
    save_memory(data)
    return {"status": "ok", "bucket": bucket, "key": k}


@router.delete("/memory/{bucket}/{key}")
async def delete_memory_slot(bucket: str, key: str):
    if bucket not in ("manual", "agent_managed"):
        raise HTTPException(status_code=400, detail=f"Invalid bucket '{bucket}'.")

    data = get_raw_memory()
    section = data.get(bucket)
    if not isinstance(section, dict):
        section = {}
    if key not in section:
        raise HTTPException(status_code=404, detail=f"'{key}' not found in {bucket}.")
    del section[key]
    data[bucket] = section
    save_memory(data)
    return {"status": "ok"}
