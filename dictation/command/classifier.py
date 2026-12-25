"""GLiNER2, in-process. One extract() call carries both decision heads.

Intent head (single-label): open-app / open-site / web-search — used ONLY for
open-vs-search. Target head (multi-label against PERMITTED_LIST): which allowlist
name(s) were spoken. App-vs-site is decided later by the matched name's policy,
not by the intent head's app/site guess (that guess is phrasing-driven).

Load once at daemon startup (cold start ~11 s); warm calls are ~0.3 s.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

_MODEL_ID = "fastino/GLiNER2.5-Decide"

INTENT = "intent"
TARGET = "target"
_INTENT_LABELS = ["open-app", "open-site", "web-search"]

_EXTRACT_THRESHOLD = 0.3
_TARGET_FLOOR = 0.5
_TARGET_TOP_K = 6


class Classification:
    def __init__(self, intent: str | None, targets: list[tuple[str, float]]) -> None:
        self.intent = intent
        self.targets = targets  # (name, confidence), already floored & sorted desc


class Classifier:
    def __init__(self, permitted_list: list[str]) -> None:
        from gliner2 import GLiNER2

        self._model = GLiNER2.from_pretrained(_MODEL_ID)
        self._permitted = list(permitted_list)
        log.info("[classifier] loaded %s (%d permitted names)", _MODEL_ID, len(self._permitted))

    def classify(self, transcript: str) -> Classification:
        schema = self._model.create_schema().classification(INTENT, _INTENT_LABELS)
        if self._permitted:  # gliner2 crashes on an empty label list
            schema = schema.classification(TARGET, self._permitted, multi_label=True,
                                           cls_threshold=_TARGET_FLOOR, top_k=_TARGET_TOP_K)
        result = self._model.extract(
            transcript, schema,
            threshold=_EXTRACT_THRESHOLD, include_confidence=True,
        )
        return Classification(_parse_intent(result), _parse_targets(result))


def _parse_intent(result: dict) -> str | None:
    """Intent head returns a single {"label", "confidence"} dict (single-label)."""
    picks = result.get(INTENT)
    if isinstance(picks, dict) and "label" in picks:
        return picks["label"]
    if isinstance(picks, str):
        return picks
    label, _ = _top_label(picks)  # tolerate a list form
    return label


def _parse_targets(result: dict) -> list[tuple[str, float]]:
    picks = result.get(TARGET)
    out: list[tuple[str, float]] = []
    for label, conf in _iter_labels(picks):
        if conf >= _TARGET_FLOOR:
            out.append((label, conf))
    out.sort(key=lambda t: t[1], reverse=True)
    return out


def _iter_labels(picks):
    """Yield (label, confidence) from GLiNER2's classification result shape,
    tolerating dict / list-of-dict / list-of-str forms."""
    if picks is None:
        return
    if isinstance(picks, dict):
        for label, conf in picks.items():
            yield label, _as_conf(conf)
        return
    if isinstance(picks, str):
        yield picks, 1.0
        return
    for item in picks:
        if isinstance(item, dict):
            label = item.get("label") or item.get("text") or item.get("class")
            if label is not None:
                yield label, _as_conf(item.get("confidence", item.get("score", 1.0)))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            yield item[0], _as_conf(item[1])
        elif isinstance(item, str):
            yield item, 1.0


def _top_label(picks) -> tuple[str | None, float]:
    best: tuple[str | None, float] = (None, 0.0)
    for label, conf in _iter_labels(picks):
        if conf >= best[1]:
            best = (label, conf)
    return best


def _as_conf(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 1.0
