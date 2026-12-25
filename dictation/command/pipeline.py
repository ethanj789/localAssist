"""parse(transcript) -> list[Command]. The locked decision logic.

One classify() call yields intent + target picks. Rules:
- web-search intent → clean the query with Granite, emit WebSearch.
- open-* intent → act on the target picks that cleared the floor; is_site()
  (not the intent head) decides OpenApp vs OpenSite per name.
- open-* intent but no target cleared the floor → fall back to web-search.
  The target score, not intent confidence, is what separates a real command
  from a non-command.
"""
from __future__ import annotations

import logging

from .classifier import Classifier
from .query import clean_query
from .resolver import Allowlist
from .types import Command, OpenApp, OpenSite, WebSearch

log = logging.getLogger(__name__)


class Pipeline:
    def __init__(self, classifier: Classifier, allowlist: Allowlist, ollama_base_url: str) -> None:
        self._classifier = classifier
        self._allowlist = allowlist
        self._ollama_base_url = ollama_base_url

    def parse(self, transcript: str) -> list[Command]:
        transcript = (transcript or "").strip()
        if not transcript:
            return []

        c = self._classifier.classify(transcript)

        if c.intent != "web-search" and not self._allowlist.permitted_list:
            log.warning("[pipeline] no apps or sites set up: %r", transcript)
            return []
        if c.intent != "web-search" and c.targets:
            commands = [cmd for name, _ in c.targets
                        if (cmd := self._to_command(name)) is not None]
            if commands:
                return commands

        return [self._web_search(transcript)]

    def _to_command(self, name: str) -> Command | None:
        resolved = self._allowlist.resolve(name)
        if resolved is None:
            return None
        kind, value = resolved
        return OpenSite(name, value) if kind == "site" else OpenApp(name, value)

    def _web_search(self, transcript: str) -> WebSearch:
        return WebSearch(clean_query(transcript, self._ollama_base_url))
