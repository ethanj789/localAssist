"""GLiNER2.5-multi-Decide classification on onnxruntime, without torch or gliner2.

Model files: gia-uh/gliner2.5-multi-decide-ONNX @ REVISION (third-party export).
Covers classification heads only: no entity extraction, label descriptions,
examples or truncation (voice commands are far below the context limit).
"""
from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

REPO = "gia-uh/gliner2.5-multi-decide-ONNX"
REVISION = "9c486ff0f36f25ff216fd5f1b6046056c2fbc8ec"
FILES = ("onnx/model_fp16.onnx", "onnx/model_fp16.onnx.data", "tokenizer.json")

# same pattern as gliner2.processing.word_splitter.WhitespaceTokenSplitter
_MARKS = "".join(chr(c) for c in range(sys.maxunicode + 1)
                 if unicodedata.category(chr(c)).startswith("M"))
_WORD = rf"[\w{_MARKS}\u200c\u200d]"
_SPLIT = re.compile(
    rf"""(?:https?://[^\s]+|www\.[^\s]+)
    |[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{{2,}}
    |@[a-z0-9_]+
    |{_WORD}+(?:[-_]{_WORD}+)*
    |\S""",
    re.VERBOSE | re.IGNORECASE,
)


def cached_model_dir() -> Path:
    """Snapshot directory of the pinned files in the Hugging Face cache."""
    from huggingface_hub import snapshot_download

    return Path(snapshot_download(REPO, revision=REVISION, allow_patterns=list(FILES),
                                  local_files_only=True))


class OnnxClassifier:
    def __init__(self, model_dir: str | Path, options: ort.SessionOptions | None = None):
        model_dir = Path(model_dir)
        self.tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self.session = ort.InferenceSession(
            str(model_dir / "onnx" / "model_fp16.onnx"), options,
            providers=["CPUExecutionProvider"])

    def _ids(self, piece: str) -> list[int]:
        return self.tokenizer.encode(piece, add_special_tokens=False).ids

    def encode(self, text: str, tasks: dict) -> tuple[list[int], list[int]]:
        """Return (input_ids, positions of each label's [L] marker)."""
        ids: list[int] = []
        marks: list[int] = []
        for n, (name, task) in enumerate(tasks.items()):
            if n:
                ids += self._ids("[SEP_STRUCT]")
            for piece in ("(", "[P]", name, "("):
                ids += self._ids(piece)
            for label in task["labels"]:
                marks.append(len(ids))
                ids += self._ids("[L]") + self._ids(label)
            ids += self._ids(")") + self._ids(")")
        ids += self._ids("[SEP_TEXT]")
        if not text.endswith((".", "!", "?")):
            text += "."
        for match in _SPLIT.finditer(text):
            ids += self._ids(match.group().lower())
        return ids, marks

    def classify(self, text: str, tasks: dict) -> dict:
        """tasks: {name: {"labels": [...], "multi_label": bool,
                          "cls_threshold": 0.5, "top_k": None}}

        Single-label -> (label, probability). Multi-label -> [(label, prob), ...],
        decoded like gliner2: labels >= threshold, else the single best one,
        then cut to top_k.
        """
        ids, marks = self.encode(text, tasks)
        logits = self.session.run(["logits"], {
            "input_ids": np.array([ids], np.int64),
            "attention_mask": np.ones((1, len(ids)), np.int64),
            "marker_positions": np.array([marks], np.int64),
        })[0].reshape(-1).astype(np.float64)

        results, start = {}, 0
        for name, task in tasks.items():
            labels = task["labels"]
            x = logits[start:start + len(labels)]
            start += len(labels)
            if not task.get("multi_label"):
                p = np.exp(x - x.max())
                p /= p.sum()
                best = int(p.argmax())
                results[name] = (labels[best], float(p[best]))
                continue
            p = 1 / (1 + np.exp(-x))
            threshold = task.get("cls_threshold", 0.5)
            chosen = [(l, float(v)) for l, v in zip(labels, p) if v >= threshold]
            if not chosen:
                best = int(p.argmax())
                chosen = [(labels[best], float(p[best]))]
            if task.get("top_k") is not None:
                chosen = sorted(chosen, key=lambda kv: kv[1], reverse=True)[:task["top_k"]]
            results[name] = chosen
        return results
