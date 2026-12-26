"""Global hold-to-talk hotkey via pynput.

Three modes share the Ctrl+Win base chord: holding it past `press_delay_ms`
starts dictation; holding it *with* Tab starts a command session, and with Shift
an agent session (Tab wins if both are held). The mode is decided once, when the delay elapses, from whatever is held at that
instant (the "commit") and stays fixed until release. Fires `on_commit(mode)`
then, and `on_release(mode)` when a base modifier (Ctrl or Win) lifts.

Any key other than the base modifiers, Tab and Shift, pressed at any point after
Ctrl+Win goes down, cancels the session (`on_cancel`) and nothing is injected.
A quick tap of the base chord (shorter than the delay) starts nothing. Lifting a
base modifier before the delay elapses is a quiet abort — no session, no cancel.
Left and right Ctrl/Win are equivalent; Tab release after commit is a no-op.
"""
from __future__ import annotations

import enum
import logging
import threading

log = logging.getLogger(__name__)


class Mode(enum.Enum):
    DICTATION = "dictation"
    COMMAND = "command"
    AGENT = "agent"


# Named non-letter keys → virtual-key code. These never type a character or
# trigger a Ctrl-shortcut when they leak, unlike letter keys (Ctrl+A/Z/X...).
_NAMED_VK = {
    "space": 0x20,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
}
_VK_NAME = {vk: name for name, vk in _NAMED_VK.items()}


def _parse_combo(combo: str) -> tuple[frozenset[str], str | None]:
    """Return (modifier-token set, key token or None).

    The key token is a single character (`"a"`) or a named key (`"space"`,
    `"f8"`); the matcher resolves named keys to a virtual-key code."""
    mods: set[str] = set()
    key: str | None = None
    for part in combo.lower().split("+"):
        part = part.strip()
        if not part:
            continue
        if part in ("ctrl", "control"):
            mods.add("ctrl")
        elif part in ("win", "cmd", "super", "meta"):
            mods.add("win")
        elif part in ("alt", "option"):
            mods.add("alt")
        elif part == "shift":
            mods.add("shift")
        else:
            key = part
    return frozenset(mods), key


class ModeHotkeyListener:
    """Ctrl+Win base chord with an optional Tab modifier to pick command mode.

    Callbacks run on the pynput listener thread:
      on_commit(mode)  — delay elapsed, mode locked
      on_release(mode) — a base modifier lifted after commit
      on_cancel()      — a foreign key arrived; nuke without injecting
    """

    _BASE = frozenset({"ctrl", "win"})

    def __init__(
        self,
        on_commit,
        on_release,
        on_cancel,
        press_delay_ms: int = 750,
    ) -> None:
        self._on_commit = on_commit
        self._on_release = on_release
        self._on_cancel = on_cancel
        self._press_delay = max(0, press_delay_ms) / 1000.0
        self._held_mods: set[str] = set()
        self._tab_down = False
        self._shift_down = False
        self._mode: Mode | None = None  # set at commit, cleared at release/cancel
        self._pending: threading.Timer | None = None
        self._listener = None
        self._lock = threading.Lock()

    def _base_held(self) -> bool:
        return self._BASE <= self._held_mods

    def _cancel_pending(self) -> None:
        if self._pending is not None:
            self._pending.cancel()
            self._pending = None

    def _commit(self) -> None:
        with self._lock:
            self._pending = None
            if self._mode is not None:  # already committed/cancelled
                return
            # A release can race the timer: only commit if the base is still held.
            if not self._base_held():
                return
            if self._tab_down:
                self._mode = Mode.COMMAND
            else:
                self._mode = Mode.AGENT if self._shift_down else Mode.DICTATION
            mode = self._mode
        try:
            self._on_commit(mode)
        except Exception as exc:
            log.error("[hotkey] on_commit failed: %s", exc)

    def _fire_cancel(self) -> None:
        self._mode = None
        try:
            self._on_cancel()
        except Exception as exc:
            log.error("[hotkey] on_cancel failed: %s", exc)

    def _fire_release(self, mode: Mode) -> None:
        self._mode = None
        try:
            self._on_release(mode)
        except Exception as exc:
            log.error("[hotkey] on_release failed: %s", exc)

    # ── Key-event mapping ────────────────────────────────────────────────────

    def _mod_of(self, key) -> str | None:
        from pynput import keyboard as kb

        mapping = {
            kb.Key.ctrl_l: "ctrl", kb.Key.ctrl_r: "ctrl", kb.Key.ctrl: "ctrl",
            kb.Key.cmd: "win", kb.Key.cmd_l: "win", kb.Key.cmd_r: "win",
        }
        return mapping.get(key)

    def _is_tab(self, key) -> bool:
        from pynput import keyboard as kb

        return key == kb.Key.tab or getattr(key, "vk", None) == 0x09

    def _is_shift(self, key) -> bool:
        from pynput import keyboard as kb
        return key in (kb.Key.shift, kb.Key.shift_l, kb.Key.shift_r)

    # ── pynput handlers ──────────────────────────────────────────────────────

    def _handle_press(self, key) -> None:
        mod = self._mod_of(key)
        if mod:
            with self._lock:
                self._held_mods.add(mod)
                arm = self._base_held() and self._mode is None and self._pending is None
                if arm:
                    if self._press_delay > 0:
                        self._pending = threading.Timer(self._press_delay, self._commit)
                        self._pending.daemon = True
                        self._pending.start()
            if arm and self._press_delay <= 0:
                self._commit()
            return

        if self._is_tab(key):
            # Tab is a mode selector, never foreign input. After commit it's a
            # no-op (mode is locked); before commit it steers toward command.
            self._tab_down = True
            return

        if self._is_shift(key):
            self._shift_down = True
            return

        # Any other key, once Ctrl+Win is in play, cancels the session.
        with self._lock:
            engaged = self._pending is not None or self._mode is not None
            if not engaged:
                return
            self._cancel_pending()
        self._fire_cancel()

    def _handle_release(self, key) -> None:
        mod = self._mod_of(key)
        if mod:
            with self._lock:
                self._held_mods.discard(mod)
                base_up = not self._base_held()
                if not base_up:
                    return
                # Base modifier lifted.
                if self._mode is not None:
                    mode = self._mode
                    committed = True
                else:
                    self._cancel_pending()  # released before commit → quiet abort
                    committed = False
            if committed:
                self._fire_release(mode)
            return

        if self._is_tab(key):
            self._tab_down = False
        elif self._is_shift(key):
            self._shift_down = False

    # ── Lifecycle ────────────────────────────────────────────────────────────

    def start(self) -> None:
        from pynput import keyboard as kb

        self._listener = kb.Listener(
            on_press=self._handle_press, on_release=self._handle_release
        )
        self._listener.start()
        log.info("[hotkey] listening: ctrl+win (dictation), +tab (command), +shift (agent)")

    def stop(self) -> None:
        with self._lock:
            self._cancel_pending()
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None
