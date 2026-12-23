"""Global hold-to-talk hotkey via pynput.

Parses a combo string like `ctrl+x` into a set of required keys (ctrl and
win each match either side). Fires `on_press` once the full combo has been held
past `press_delay_ms` (so a quick tap — e.g. a real Ctrl+X cut — doesn't start
dictation), and `on_release` when it stops being fully held. Auto-repeat is
naturally absorbed because we only fire on the *transition* into/out of held.
"""
from __future__ import annotations

import logging
import threading

log = logging.getLogger(__name__)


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


class HotkeyListener:
    def __init__(self, combo: str, on_press, on_release, press_delay_ms: int = 0) -> None:
        self._mods, self._char = _parse_combo(combo)
        self._on_press = on_press
        self._on_release = on_release
        self._press_delay = max(0, press_delay_ms) / 1000.0
        self._held_mods: set[str] = set()
        self._char_down = False
        self._fired = False
        self._pending: threading.Timer | None = None
        self._listener = None

    def _combo_satisfied(self) -> bool:
        if self._mods - self._held_mods:
            return False
        if self._char is not None and not self._char_down:
            return False
        return True

    def _evaluate(self) -> None:
        satisfied = self._combo_satisfied()
        if satisfied and not self._fired and self._pending is None:
            # A quick tap (e.g. a real Ctrl+X cut) must not start dictation, so
            # the press only fires once the combo is held past press_delay.
            if self._press_delay > 0:
                self._pending = threading.Timer(self._press_delay, self._fire_press)
                self._pending.daemon = True
                self._pending.start()
            else:
                self._fire_press()
        elif not satisfied:
            if self._pending is not None:  # released before the delay elapsed
                self._pending.cancel()
                self._pending = None
            if self._fired:
                self._fired = False
                try:
                    self._on_release()
                except Exception as exc:
                    log.error("[hotkey] on_release failed: %s", exc)

    def _fire_press(self) -> None:
        self._pending = None
        # A late release can race the timer: only fire if still held.
        if not self._combo_satisfied():
            return
        self._fired = True
        try:
            self._on_press()
        except Exception as exc:
            log.error("[hotkey] on_press failed: %s", exc)

    def _mod_of(self, key) -> str | None:
        from pynput import keyboard as kb

        mapping = {
            kb.Key.ctrl_l: "ctrl", kb.Key.ctrl_r: "ctrl", kb.Key.ctrl: "ctrl",
            kb.Key.cmd: "win", kb.Key.cmd_l: "win", kb.Key.cmd_r: "win",
            kb.Key.alt_l: "alt", kb.Key.alt_r: "alt", kb.Key.alt: "alt",
            kb.Key.alt_gr: "alt",
            kb.Key.shift: "shift", kb.Key.shift_l: "shift", kb.Key.shift_r: "shift",
        }
        return mapping.get(key)

    def _char_of(self, key) -> str | None:
        """Resolve an incoming key event to the combo's key token.

        Named keys (space, F-keys) and A–Z are matched by virtual-key code: it
        is layout-stable and unaffected by modifiers, whereas with Ctrl held
        `char` becomes a control code (Ctrl+Z -> '\\x1a') and never matches.
        """
        vk = getattr(key, "vk", None)
        if vk is not None:
            if 65 <= vk <= 90:
                return chr(vk).lower()
            if vk in _VK_NAME:
                return _VK_NAME[vk]
        ch = getattr(key, "char", None)
        if ch:
            return ch.lower()
        return None

    def _handle_press(self, key) -> None:
        mod = self._mod_of(key)
        if mod:
            self._held_mods.add(mod)
        elif self._char is not None and self._char_of(key) == self._char:
            self._char_down = True
        self._evaluate()

    def _handle_release(self, key) -> None:
        mod = self._mod_of(key)
        if mod:
            self._held_mods.discard(mod)
        elif self._char is not None and self._char_of(key) == self._char:
            self._char_down = False
        self._evaluate()

    def start(self) -> None:
        from pynput import keyboard as kb

        self._listener = kb.Listener(
            on_press=self._handle_press, on_release=self._handle_release
        )
        self._listener.start()
        combo = sorted(self._mods) + ([self._char] if self._char else [])
        log.info("[hotkey] listening for %s", "+".join(combo))

    def stop(self) -> None:
        if self._pending is not None:
            self._pending.cancel()
            self._pending = None
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None
