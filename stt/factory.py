from __future__ import annotations

import os

from .base import STTProvider, STTError

_VALID = {"echo", "azure"}
_DEFAULT = "echo"


def _normalize(value) -> str | None:
    if isinstance(value, str):
        name = value.strip().lower()
        if name in _VALID:
            return name
    return None


def resolve_stt_provider_name(explicit: str | None = None, config: dict | None = None) -> str:
    """Pick the STT provider: explicit request, then config, then env, then default."""
    return (
        _normalize(explicit)
        or _normalize((config or {}).get("stt_provider"))
        or _normalize(os.getenv("STT_PROVIDER"))
        or _DEFAULT
    )


def get_stt_provider(name: str | None = None, config: dict | None = None) -> STTProvider:
    resolved = resolve_stt_provider_name(name, config)
    if resolved == "echo":
        from .echo import EchoSTTProvider
        return EchoSTTProvider()
    if resolved == "azure":
        from .azure import AzureSTTProvider
        return AzureSTTProvider()
    raise STTError(f"unknown STT provider: {resolved}")
