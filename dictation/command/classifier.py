"""SetFit command classifier on onnxruntime, and allowlist name matching.

The model is trained and exported outside this repo; model/ holds the export.
"""
from __future__ import annotations

import difflib
import os
import re
from pathlib import Path

# must be set before numpy is imported; saves ~400 MB of committed memory
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

_MODEL_DIR = Path(__file__).parent / "model"
_MATCH_CUTOFF = 0.86


class Classifier:
    def __init__(self, directory: Path = _MODEL_DIR) -> None:
        options = ort.SessionOptions()
        options.log_severity_level = 3
        self._session = ort.InferenceSession(str(directory / "model_int8.onnx"), options,
                                             providers=["CPUExecutionProvider"])
        self._tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self._tokenizer.no_padding()
        self._tokenizer.enable_truncation(128)
        head = np.load(directory / "head.npz")
        self._coef, self._intercept = head["coef"], head["intercept"]
        self._labels = [str(x) for x in head["labels"]]

    def classify(self, text: str) -> tuple[str, float]:
        encoded = self._tokenizer.encode(text)
        feed = {"input_ids": np.array([encoded.ids], np.int64),
                "attention_mask": np.array([encoded.attention_mask], np.int64),
                "token_type_ids": np.array([encoded.type_ids], np.int64)}
        embedding = self._session.run(None, feed)[0][0]
        logits = self._coef @ embedding + self._intercept
        p = np.exp(logits - logits.max())
        p /= p.sum()
        best = int(p.argmax())
        return self._labels[best], float(p[best])


def split_words(text: str) -> list[str]:
    return re.findall(r"[\w+']+", text.lower())


def match_names(words: list[str], names) -> dict[str, tuple[int, int]]:
    """Names fuzzy-matched against runs of 1-3 words, as name -> (start, end).
    A name found only inside a longer match ("news" in "google news") is dropped."""
    runs = [("".join(words[i:i + n]), i, i + n)
            for n in (1, 2, 3) for i in range(len(words) - n + 1)]
    found = {}
    for name in names:
        key = name.lower().replace(" ", "")
        scored = [(difflib.SequenceMatcher(None, run, key).ratio(), start - end, start, end)
                  for run, start, end in runs]
        best = max(scored, default=None)
        if best and best[0] >= _MATCH_CUTOFF:
            found[name] = (best[2], best[3])
    return {name: (s, e) for name, (s, e) in found.items()
            if not any(a <= s and e <= b and b - a > e - s for a, b in found.values())}
