"""Standalone tests for the STT provider interface + echo provider + factory.

Run: .venv\\Scripts\\python.exe -m tests.test_stt_echo
"""
from stt import get_stt_provider, resolve_stt_provider_name
from stt.echo import EchoSTTProvider


def _collect():
    events = []
    return (
        events,
        lambda t: events.append(("partial", t)),
        lambda t: events.append(("final", t)),
        lambda m: events.append(("error", m)),
    )


def test_echo_emits_partial_then_final_in_order():
    events, on_p, on_f, on_e = _collect()
    p = EchoSTTProvider()
    p.start(on_p, on_f, on_e)
    p.push_audio(b"\x00\x00" * 160)  # 10ms @16k mono int16
    p.push_audio(b"\x01\x00" * 160)
    p.stop()

    kinds = [k for k, _ in events]
    assert kinds == ["partial", "final"], events
    assert events[0][1] == "listening", events
    assert events[1][1].startswith("[echo] received 640 bytes"), events
    assert not any(k == "error" for k, _ in events), events
    print("ok test_echo_emits_partial_then_final_in_order")


def test_echo_no_audio_only_final():
    events, on_p, on_f, on_e = _collect()
    p = EchoSTTProvider()
    p.start(on_p, on_f, on_e)
    p.stop()
    assert [k for k, _ in events] == ["final"], events
    print("ok test_echo_no_audio_only_final")


def test_factory_resolution_order():
    assert resolve_stt_provider_name("azure") == "azure"
    assert resolve_stt_provider_name(None, {"stt_provider": "azure"}) == "azure"
    assert resolve_stt_provider_name("bogus") == "echo"  # invalid falls through to default
    assert resolve_stt_provider_name() == "echo"
    assert isinstance(get_stt_provider("echo"), EchoSTTProvider)
    print("ok test_factory_resolution_order")


if __name__ == "__main__":
    test_echo_emits_partial_then_final_in_order()
    test_echo_no_audio_only_final()
    test_factory_resolution_order()
    print("\nall stt echo tests passed")
