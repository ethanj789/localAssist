"""
tools/embeddings.py — Text embedding via Ollama's /api/embed.
"""
import logging

import httpx

from config import CONFIG

log = logging.getLogger(__name__)

DEFAULT_MODEL = "mxbai-embed-large"
BATCH_SIZE = 32


def _embed(batch: list[str], model: str) -> list[list[float]]:
    resp = httpx.post(
        f"{CONFIG['ollama_base_url']}/api/embed",
        # CPU only, so the embedder never competes with the chat model for VRAM
        json={"model": model, "input": batch, "options": {"num_gpu": 0}},
        timeout=300,
    )
    if resp.is_error:
        raise RuntimeError(f"Ollama {resp.status_code}: {resp.text}")
    return resp.json()["embeddings"]


def get_embeddings(inputs: list[str], model: str = DEFAULT_MODEL, retry: bool = True) -> list[list[float]] | None:
    """
    Fetch embeddings from Ollama.
    Always batches inputs.
    """
    if not inputs:
        return []

    try:
        embeddings = []
        for i in range(0, len(inputs), BATCH_SIZE):
            embeddings += _embed(inputs[i:i + BATCH_SIZE], model)

        # Same validation as before
        dim = len(embeddings[0])
        if dim == 0:
            log.error("Embedding model returned empty vectors.")
            return None

        for i, v in enumerate(embeddings):
            if len(v) != dim:
                log.error(f"Inconsistent embedding dimensions at index {i}.")
                return None

        return embeddings

    except Exception as e:
        log.error(f"Embedding failed: {e}")
        if retry:
            log.info("Retrying embedding...")
            return get_embeddings(inputs, model, retry=False)
        return None
