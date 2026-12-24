"""Force Hugging Face libraries offline. Import before any transformers /
sentence_transformers / huggingface_hub / gliner2 import.
"""
import os

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

try:
    from transformers.utils import logging as _tlog
    _tlog.set_verbosity_error()
except Exception:
    pass
