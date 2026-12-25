"""Process-wide library env vars. Import before numpy, transformers,
huggingface_hub or gliner2.
"""
import os

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
# OpenBLAS commits a large buffer per thread as soon as numpy is imported
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
