"""Command dataclasses. No Unknown/other: every transcript acts."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OpenApp:
    name: str      # matched allowlist key
    path: str      # .lnk path to launch


@dataclass(frozen=True)
class OpenSite:
    name: str      # matched allowlist key
    url: str


@dataclass(frozen=True)
class WebSearch:
    query: str


@dataclass(frozen=True)
class MediaKey:
    name: str      # classifier label
    vk: int
    presses: int = 1


Command = OpenApp | OpenSite | WebSearch | MediaKey
