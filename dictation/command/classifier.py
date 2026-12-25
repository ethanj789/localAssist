"""GLiNER2.5-multi-Decide on onnxruntime. One call carries both decision heads.

Intent head (single-label): open-app / open-site / web-search — used ONLY for
open-vs-search. Target head (multi-label against PERMITTED_LIST): which allowlist
name(s) were spoken. App-vs-site is decided later by the matched name's policy,
not by the intent head's app/site guess (that guess is phrasing-driven).

Load once at daemon startup (cold start ~3 s); warm calls are ~0.2 s.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

INTENT = "intent"
TARGET = "target"
_INTENT_LABELS = ["open-app", "open-site", "web-search"]

_TARGET_FLOOR = 0.5
_TARGET_TOP_K = 6


class Classification:
    def __init__(self, intent: str | None, targets: list[tuple[str, float]]) -> None:
        self.intent = intent
        self.targets = targets  # (name, confidence), already floored & sorted desc


class Classifier:
    def __init__(self, permitted_list: list[str]) -> None:
        import onnxruntime as ort

        from .onnx_classifier import REPO, OnnxClassifier, cached_model_dir

        options = ort.SessionOptions()
        options.log_severity_level = 3  # the export triggers many constant_folding warnings
        self._model = OnnxClassifier(cached_model_dir(), options)
        self._permitted = list(permitted_list)
        log.info("[classifier] loaded %s (%d permitted names)", REPO, len(self._permitted))

    def classify(self, transcript: str) -> Classification:
        tasks = {INTENT: {"labels": _INTENT_LABELS}}
        if self._permitted:  # an empty label list has nothing to score
            tasks[TARGET] = {"labels": self._permitted, "multi_label": True,
                             "cls_threshold": _TARGET_FLOOR, "top_k": _TARGET_TOP_K}
        result = self._model.classify(transcript, tasks)

        intent, _ = result[INTENT]
        # the model falls back to its single best label when none clears the floor
        targets = [t for t in result.get(TARGET, []) if t[1] >= _TARGET_FLOOR]
        targets.sort(key=lambda t: t[1], reverse=True)
        return Classification(intent, targets)
