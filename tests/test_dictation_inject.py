"""Tests for the SendInput Unicode injector.

The INPUT-struct mapping is pure and tested directly. The sink's send is patched
so no real keystrokes are emitted during the run.

Run: .venv\\Scripts\\python.exe -m tests.test_dictation_inject
"""
import dictation.inject as inject
from dictation.inject import (
    build_inputs,
    KeystrokeSink,
    KEYEVENTF_UNICODE,
    KEYEVENTF_KEYUP,
    INPUT_KEYBOARD,
    VK_RETURN,
)


def test_ascii_char_is_down_up_unicode():
    inputs = build_inputs("A")
    assert len(inputs) == 2
    down, up = inputs
    assert down.type == INPUT_KEYBOARD
    assert down.u.ki.wScan == ord("A")
    assert down.u.ki.dwFlags == KEYEVENTF_UNICODE
    assert up.u.ki.dwFlags == (KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)
    print("ok test_ascii_char_is_down_up_unicode")


def test_newline_is_vk_return():
    inputs = build_inputs("\n")
    assert len(inputs) == 2
    assert inputs[0].u.ki.wVk == VK_RETURN
    assert inputs[0].u.ki.dwFlags == 0
    assert inputs[1].u.ki.dwFlags == KEYEVENTF_KEYUP
    print("ok test_newline_is_vk_return")


def test_carriage_return_skipped():
    assert build_inputs("\r") == [] or len(build_inputs("\r")) == 0
    # \r\n collapses to just the newline pair.
    assert len(build_inputs("\r\n")) == 2
    print("ok test_carriage_return_skipped")


def test_surrogate_pair_non_bmp():
    # U+1F600 (emoji) is outside the BMP -> two UTF-16 units -> 4 key events.
    inputs = build_inputs("\U0001F600")
    assert len(inputs) == 4, len(inputs)
    units = [inputs[0].u.ki.wScan, inputs[2].u.ki.wScan]
    assert 0xD800 <= units[0] <= 0xDBFF, units  # high surrogate
    assert 0xDC00 <= units[1] <= 0xDFFF, units  # low surrogate
    print("ok test_surrogate_pair_non_bmp")


def test_sink_ignores_partials_injects_finals_with_spacing():
    sent = []
    orig = inject._send
    inject._send = lambda inputs: sent.append(len(inputs))
    try:
        sink = KeystrokeSink()
        sink.on_partial("provisional text")  # must not inject
        assert sent == []
        sink.on_final("hello")
        sink.on_final("world")  # should be prefixed with a space
        # "hello" -> 5 chars * 2 events = 10; " world" -> 6 chars * 2 = 12.
        assert sent == [10, 12], sent
    finally:
        inject._send = orig
    print("ok test_sink_ignores_partials_injects_finals_with_spacing")


def test_sink_skips_empty_finals():
    sent = []
    orig = inject._send
    inject._send = lambda inputs: sent.append(len(inputs))
    try:
        sink = KeystrokeSink()
        sink.on_final("   ")
        sink.on_final("")
        assert sent == []
    finally:
        inject._send = orig
    print("ok test_sink_skips_empty_finals")


def test_finals_mid_hold_are_queued_not_typed():
    # While a modifier is held, finals must queue (not type) and on_final must
    # not block — so the read loop keeps delivering partials.
    sent = []
    orig_send = inject._send
    orig_async = inject._user32.GetAsyncKeyState
    inject._send = lambda inputs: sent.append(inputs)
    inject._user32.GetAsyncKeyState = lambda vk: -32768  # held throughout
    try:
        sink = KeystrokeSink()
        sink.on_final("first")
        sink.on_final("second")
        assert sent == [], "nothing types while modifier held"
        assert sink._queue == ["first", "second"], sink._queue
    finally:
        inject._send = orig_send
        inject._user32.GetAsyncKeyState = orig_async
    print("ok test_finals_mid_hold_are_queued_not_typed")


def test_final_after_release_types_immediately():
    # Keys already up (trailing final after release) → type right away, no wait.
    sent = []
    orig_send = inject._send
    orig_async = inject._user32.GetAsyncKeyState
    inject._send = lambda inputs: sent.append(len(inputs))
    inject._user32.GetAsyncKeyState = lambda vk: 0  # nothing held
    try:
        sink = KeystrokeSink()
        sink.on_final("hello")  # 5 chars * 2 = 10 events
        assert sent == [10], sent
        assert sink._queue == []
    finally:
        inject._send = orig_send
        inject._user32.GetAsyncKeyState = orig_async
    print("ok test_final_after_release_types_immediately")


def test_flush_drains_queue_in_order_after_release():
    # Queued mid-hold finals; flush waits out the lagging release, then types
    # all of them in order with spacing. No synthetic key event is ever sent.
    sent_texts = []
    polls = {"n": 0}
    orig_send = inject._send
    orig_async = inject._user32.GetAsyncKeyState

    def counting_async(vk):
        if vk == inject.VK_CONTROL:
            polls["n"] += 1
            return -32768 if polls["n"] < 3 else 0  # clears after a few polls
        return 0

    # Reconstruct the typed string from Unicode key-down events.
    def capture(inputs):
        chars = [
            chr(i.u.ki.wScan)
            for i in inputs
            if i.u.ki.dwFlags == inject.KEYEVENTF_UNICODE
        ]
        sent_texts.append("".join(chars))

    inject._send = capture
    inject._user32.GetAsyncKeyState = counting_async
    inject._MODIFIER_POLL_S = 0
    try:
        sink = KeystrokeSink()
        sink.reset_spacing()
        sink._queue = ["first", "second"]  # arrived mid-hold
        sink.flush()
        assert polls["n"] >= 3, polls  # waited for release
        assert sent_texts == ["first", " second"], sent_texts
        assert sink._queue == []
    finally:
        inject._send = orig_send
        inject._user32.GetAsyncKeyState = orig_async
    print("ok test_flush_drains_queue_in_order_after_release")


def test_flush_times_out_if_key_stuck():
    # If a modifier never clears, flush must still type rather than hang.
    sent = []
    orig_send = inject._send
    orig_async = inject._user32.GetAsyncKeyState
    inject._send = lambda inputs: sent.append(inputs)
    inject._user32.GetAsyncKeyState = lambda vk: -32768  # always held
    orig_timeout = inject._MODIFIER_WAIT_TIMEOUT_S
    inject._MODIFIER_WAIT_TIMEOUT_S = 0.02
    inject._MODIFIER_POLL_S = 0.005
    try:
        sink = KeystrokeSink()
        sink._queue = ["stuck"]
        sink.flush()
        assert sent, "must type after timeout even if modifier stays down"
        assert sink._queue == []
    finally:
        inject._send = orig_send
        inject._user32.GetAsyncKeyState = orig_async
        inject._MODIFIER_WAIT_TIMEOUT_S = orig_timeout
    print("ok test_flush_times_out_if_key_stuck")


if __name__ == "__main__":
    test_ascii_char_is_down_up_unicode()
    test_newline_is_vk_return()
    test_carriage_return_skipped()
    test_surrogate_pair_non_bmp()
    test_sink_ignores_partials_injects_finals_with_spacing()
    test_sink_skips_empty_finals()
    test_finals_mid_hold_are_queued_not_typed()
    test_final_after_release_types_immediately()
    test_flush_drains_queue_in_order_after_release()
    test_flush_times_out_if_key_stuck()
    print("\nall dictation inject tests passed")
