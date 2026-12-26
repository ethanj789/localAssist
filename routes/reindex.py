import asyncio
import logging

from fastapi import APIRouter

from tools.index import build_index

router = APIRouter()


@router.post("/reindex/files")
async def reindex_files():
    """Force a full workspace file index rebuild in the background."""
    async def _run():
        try:
            await asyncio.get_running_loop().run_in_executor(None, lambda: build_index(force=True))
            logging.info("[reindex] File index rebuild complete.")
        except Exception as exc:
            logging.error(f"[reindex] File index rebuild failed: {exc}")
    asyncio.get_event_loop().create_task(_run())
    return {"status": "ok", "message": "File re-index started in background."}


@router.post("/reindex/ocr")
async def reindex_ocr():
    """Wipe existing recognized-text output and re-run Ink recognition for all pages."""
    import shutil
    from tool_apps.notes.api import backfill_ocr_for_existing_pages, OUTPUT_DIR
    # Clear existing output so backfill processes everything fresh
    if OUTPUT_DIR.exists():
        shutil.rmtree(OUTPUT_DIR)
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    async def _run():
        try:
            await asyncio.get_running_loop().run_in_executor(None, backfill_ocr_for_existing_pages)
            logging.info("[reindex] Ink recognition backfill complete.")
            # Recognized note text is indexed as ordinary files now — a normal
            # build_index picks up the regenerated 0.txt files (and runs the
            # notes-layout migration/cleanup) in one pass.
            await asyncio.get_running_loop().run_in_executor(None, build_index)
            logging.info("[reindex] Workspace reindex complete.")
        except Exception as exc:
            logging.error(f"[reindex] Ink re-index failed: {exc}")
    asyncio.get_event_loop().create_task(_run())
    return {"status": "ok", "message": "Ink recognition re-index started in background."}
