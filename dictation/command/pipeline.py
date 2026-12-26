"""parse(transcript) -> list[Command].

One classify() call picks the label. Media labels send a key; `open` launches
the named allowlist entries; `site` searches inside a website; everything else,
and anything that names nothing known, is a web search.
"""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.parse

from .classifier import Classifier, match_names, split_words
from .query import clean_query, site_query
from .resolver import Allowlist
from .types import Command, MediaKey, OpenApp, OpenSite, WebSearch

log = logging.getLogger(__name__)
# Every classified transcript, kept apart as training data for the classifier.
history = logging.getLogger("dictation.commands")

_MIN_PROB = 0.2
_MEDIA_KEYS = {"playpause": 0xB3, "next": 0xB0, "prev": 0xB1,
               "volup": 0xAF, "voldown": 0xAE, "mute": 0xAD}
_VOLUME = {"volup", "voldown"}
# What may surround a site name when there is nothing to search for.
_FILLER = re.compile(r"\b(go to|open up|open|pull up|take me to|load|um+|uh+|can you|please)\b")


class Pipeline:
    def __init__(self, classifier: Classifier, allowlist: Allowlist, ollama_base_url: str,
                 volume_steps: int = 5) -> None:
        self._classifier = classifier
        self._allowlist = allowlist
        self._ollama_base_url = ollama_base_url
        self._volume_steps = volume_steps

    def parse(self, transcript: str) -> list[Command]:
        transcript = (transcript or "").strip()
        if not transcript:
            return []
        label, prob = self._classifier.classify(transcript)
        history.info(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "text": transcript,
                                 "label": label, "prob": round(prob, 2)}, ensure_ascii=False))
        if prob < _MIN_PROB:
            label = "search"

        if label in _MEDIA_KEYS:
            presses = self._volume_steps if label in _VOLUME else 1
            return [MediaKey(label, _MEDIA_KEYS[label], presses)]
        if label == "open":
            if not self._allowlist.names:
                log.warning("[pipeline] no apps or sites set up: %r", transcript)
                return []
            if commands := self._open(transcript):
                return commands
        if label == "site":
            if command := self._site(transcript):
                return [command]
        return [WebSearch(clean_query(transcript, self._ollama_base_url))]

    def _open(self, transcript: str) -> list[Command]:
        matches = match_names(split_words(transcript), self._allowlist.names)
        commands: dict[str, Command] = {}  # keyed by target: aliases open it once
        for name in sorted(matches, key=matches.get):
            kind, value = self._allowlist.resolve(name)
            command = OpenSite(name, value) if kind == "site" else OpenApp(name, value)
            commands.setdefault(value.casefold(), command)
        return list(commands.values())

    def _site(self, transcript: str) -> Command | None:
        words = split_words(transcript)
        matches = match_names(words, self._allowlist.site_names)
        if not matches:
            return None
        # "github tutorials on youtube" searches youtube.
        name = min(matches, key=lambda n: (words[max(matches[n][0] - 1, 0)] != "on", matches[n]))
        start, end = matches[name]
        rest = " ".join(words[:start] + words[end:])
        template = self._allowlist.search_url(name)
        if not _FILLER.sub("", rest).strip():
            return OpenSite(name, self._allowlist.home_url(name))
        if template is None:
            return None
        query = site_query(transcript, self._ollama_base_url) or rest
        log.info("[pipeline] search %s for %r", name, query)
        return OpenSite(name, template.replace("{}", urllib.parse.quote_plus(query)))
