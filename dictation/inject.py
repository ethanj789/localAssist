"""SendInput Unicode keystroke injector — the default TextSink.

Types finalized text into whatever window currently has focus using synthetic
Unicode key events (`KEYEVENTF_UNICODE`), so it works regardless of keyboard
layout and never touches the clipboard. Partials are ignored on purpose — only
committed finals are typed, so nothing ever needs un-typing.

Characters outside the BMP are sent as UTF-16 surrogate pairs (two key events).
Newlines are sent as VK_RETURN. A space is prepended between consecutive finals
so Azure's per-phrase segments don't run together.

Kept behind the TextSink protocol so a future LLM-cleanup stage can wrap or
replace it without touching capture or transport.
"""
from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes

log = logging.getLogger(__name__)

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_RETURN = 0x0D

# Modifiers that, if physically held when we inject, turn our Unicode chars into
# shortcuts (the dictation hotkey is a Ctrl chord, held through the drain).
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_SHIFT = 0x10
VK_LWIN = 0x5B
VK_RWIN = 0x5C
_MODIFIER_VKS = (VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN)

_CHUNK = 200  # events per SendInput call; keeps the array small for long text


ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


# The union must be sized for its LARGEST member (MOUSEINPUT), or sizeof(INPUT)
# is too small and SendInput rejects every call with ERROR_INVALID_PARAMETER.
class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _key_event(scan: int, flags: int, vk: int = 0) -> _INPUT:
    return _INPUT(
        type=INPUT_KEYBOARD,
        u=_INPUTUNION(ki=_KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)),
    )




def build_inputs(text: str) -> list[_INPUT]:
    """Map `text` to a flat list of INPUT key-down/up events.

    Pure (no OS call) so it is unit-testable: a char -> down+up Unicode pair,
    surrogate-pair code points -> two such pairs, '\\n' -> VK_RETURN down+up.
    """
    inputs: list[_INPUT] = []
    for ch in text:
        if ch == "\n":
            inputs.append(_key_event(0, 0, vk=VK_RETURN))
            inputs.append(_key_event(0, KEYEVENTF_KEYUP, vk=VK_RETURN))
            continue
        if ch == "\r":
            continue
        for unit in _utf16_units(ch):
            inputs.append(_key_event(unit, KEYEVENTF_UNICODE))
            inputs.append(_key_event(unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
    return inputs


def _utf16_units(ch: str) -> list[int]:
    b = ch.encode("utf-16-le")
    return [int.from_bytes(b[i : i + 2], "little") for i in range(0, len(b), 2)]


_user32 = ctypes.WinDLL("user32", use_last_error=True)
# Declare the signature so the pointer arg isn't truncated to 32 bits on 64-bit
# Python — the default (all-int) marshalling corrupts the array pointer and
# SendInput silently inserts 0 events.
_user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
_user32.SendInput.restype = wintypes.UINT
_user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_user32.GetAsyncKeyState.restype = wintypes.SHORT


def _any_modifier_held() -> bool:
    """Read-only check: is a hotkey modifier physically down right now?

    GetAsyncKeyState polls the hardware state; it injects nothing, so the
    hold-to-talk listener never sees a phantom key event from this.
    """
    return any(_user32.GetAsyncKeyState(vk) & 0x8000 for vk in _MODIFIER_VKS)


def _send(inputs: list[_INPUT]) -> None:
    if not inputs:
        return
    n = len(inputs)
    arr = (_INPUT * n)(*inputs)
    sent = _user32.SendInput(n, arr, ctypes.sizeof(_INPUT))
    if sent != n:
        err = ctypes.get_last_error()
        log.warning("[inject] SendInput sent %d/%d events (err=%d)", sent, n, err)


_MODIFIER_POLL_S = 0.01
_MODIFIER_WAIT_TIMEOUT_S = 1.5


class KeystrokeSink:
    """Default TextSink: injects finals as Unicode keystrokes; ignores partials.

    Azure emits several finals over one hold (one per phrase), and some arrive
    while the hotkey modifier is still physically down — typing then would turn
    the Unicode chars into shortcuts. So finals are queued (in order, none
    dropped) and typed only once the modifiers are up. `on_final` never blocks,
    so the WS read loop keeps delivering live partials to the pill. We never
    synthesize a key-up, which the hold-to-talk listener would read as a release.

    Flushing is opportunistic: a final that arrives with modifiers already up
    drains the whole queue immediately; otherwise `flush()` (called once the
    session ends) drains it after a bounded wait for the real release.
    """

    def __init__(self) -> None:
        self._needs_leading_space = False
        self._queue: list[str] = []
        self._lock = threading.Lock()

    def on_partial(self, text: str) -> None:
        # Provisional — display only. Never injected.
        return

    def on_final(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        with self._lock:
            self._queue.append(text)
        # Fast path: keys already up (trailing finals after release) → type now.
        if not _any_modifier_held():
            self._drain()

    def flush(self) -> None:
        """Type any queued finals, waiting out a lagging modifier release first.

        Called off the WS read loop (on session end) so the bounded wait never
        stalls partial delivery.
        """
        deadline = time.monotonic() + _MODIFIER_WAIT_TIMEOUT_S
        while _any_modifier_held() and time.monotonic() < deadline:
            time.sleep(_MODIFIER_POLL_S)
        self._drain()

    def _drain(self) -> None:
        with self._lock:
            pending, self._queue = self._queue, []
        for text in pending:
            if self._needs_leading_space:
                text = " " + text
            self._type(text)
            self._needs_leading_space = True

    def _type(self, text: str) -> None:
        inputs = build_inputs(text)
        for i in range(0, len(inputs), _CHUNK):
            _send(inputs[i : i + _CHUNK])

    def reset_spacing(self) -> None:
        """Call at the start of a new session so it doesn't lead with a space."""
        self._needs_leading_space = False
