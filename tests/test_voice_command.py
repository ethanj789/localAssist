"""Standalone tests for dictation/command/ (no pytest, no model, no network).

Covers the pure logic: resolver lookups, the pipeline decision rules (against a
fake classifier), the query regex pre-filter, and actuator dispatch (mocked).
GLiNER and Granite are not exercised here — those are integration-tested live.

Run: .venv\\Scripts\\python.exe -m tests.test_voice_command
"""
import json
import tempfile
from pathlib import Path

from dictation.command.resolver import Allowlist, load_allowlist
from dictation.command.pipeline import Pipeline
from dictation.command.classifier import Classification
from dictation.command.types import OpenApp, OpenSite, WebSearch
from dictation.command import query, actuators


def _allowlist() -> Allowlist:
    return Allowlist(
        apps={"discord": r"C:\x\Discord.lnk", "code": r"C:\x\Code.lnk"},
        sites={"youtube": "https://youtube.com", "twitch": "https://twitch.tv"},
    )


class _FakeClassifier:
    """Returns a scripted Classification, bypassing GLiNER."""
    def __init__(self, intent, targets):
        self._c = Classification(intent, targets)

    def classify(self, transcript):
        return self._c


def _pipeline(intent, targets):
    # ollama url unused: the regex pre-filter keeps clean text off the model,
    # and web-search tests use text with no command prefix / disfluency.
    return Pipeline(_FakeClassifier(intent, targets), _allowlist(), "http://unused")


# --- resolver ---

def test_resolver_permitted_list_is_flat():
    al = _allowlist()
    assert al.permitted_list == ["discord", "code", "youtube", "twitch"]
    print("ok test_resolver_permitted_list_is_flat")


def test_resolver_is_site_case_insensitive():
    al = _allowlist()
    assert al.is_site("YouTube") and al.is_site("youtube")
    assert not al.is_site("discord")
    print("ok test_resolver_is_site_case_insensitive")


def test_resolver_resolve():
    al = _allowlist()
    assert al.resolve("YouTube") == ("site", "https://youtube.com")
    assert al.resolve("discord") == ("app", r"C:\x\Discord.lnk")
    assert al.resolve("nope") is None
    print("ok test_resolver_resolve")


def test_resolver_loads_real_allowlist():
    al = load_allowlist()
    assert "youtube" in al.permitted_list
    assert al.is_site("youtube")
    print("ok test_resolver_loads_real_allowlist")


# --- pipeline decision rules ---

def test_pipeline_open_app():
    out = _pipeline("open-app", [("discord", 0.99)]).parse("open discord")
    assert out == [OpenApp("discord", r"C:\x\Discord.lnk")], out
    print("ok test_pipeline_open_app")


def test_pipeline_site_policy_overrides_intent_head():
    # Intent head says open-app, but the matched name is a site → OpenSite.
    out = _pipeline("open-app", [("youtube", 0.99)]).parse("open youtube")
    assert out == [OpenSite("youtube", "https://youtube.com")], out
    print("ok test_pipeline_site_policy_overrides_intent_head")


def test_pipeline_web_search_intent():
    # Clean text (no command prefix) stays off Granite via the regex pre-filter,
    # so this asserts routing only — query cleaning is integration-tested live.
    out = _pipeline("web-search", [("youtube", 0.99)]).parse("tallest mountain in japan")
    assert out == [WebSearch("tallest mountain in japan")], out
    print("ok test_pipeline_web_search_intent")


def test_pipeline_fallback_when_no_target_clears_floor():
    # open-* intent but the target head picked nothing → web-search fallback.
    out = _pipeline("open-site", []).parse("open the weather forecast")
    assert out == [WebSearch("open the weather forecast")], out
    print("ok test_pipeline_fallback_when_no_target_clears_floor")


def test_pipeline_fallback_when_target_unresolvable():
    out = _pipeline("open-app", [("ghost", 0.99)]).parse("open ghost")
    assert out == [WebSearch("open ghost")], out
    print("ok test_pipeline_fallback_when_target_unresolvable")


def test_pipeline_compound_executes_all_resolved():
    out = _pipeline("open-app", [("discord", 0.99), ("youtube", 0.97)]).parse("open discord and youtube")
    assert out == [OpenApp("discord", r"C:\x\Discord.lnk"),
                   OpenSite("youtube", "https://youtube.com")], out
    print("ok test_pipeline_compound_executes_all_resolved")


def test_pipeline_empty_transcript():
    assert _pipeline("web-search", []).parse("   ") == []
    print("ok test_pipeline_empty_transcript")


# --- query regex pre-filter ---

def test_query_regex_clean_vs_dirty():
    assert query._regex_is_clean("who won the 1998 world cup")
    assert not query._regex_is_clean("search cheapest 3d printer")
    assert not query._regex_is_clean("um google italian restaurants")
    assert not query._regex_is_clean("look up flights to lisbon")
    print("ok test_query_regex_clean_vs_dirty")


def test_query_skips_model_on_clean_text():
    # skip_clean=True and clean text → returned verbatim, no network call.
    out = query.clean_query("who won the 1998 world cup", "http://unused")
    assert out == "who won the 1998 world cup", out
    print("ok test_query_skips_model_on_clean_text")


# --- actuators (mocked side effects) ---

def test_actuators_dispatch():
    calls = []
    orig_start, orig_open = actuators.os.startfile, actuators.webbrowser.open
    actuators.os.startfile = lambda p: calls.append(("startfile", p))
    actuators.webbrowser.open = lambda u, new=0: calls.append(("open", u, new))
    try:
        actuators.execute(OpenApp("discord", r"C:\x\Discord.lnk"))
        actuators.execute(OpenSite("youtube", "https://youtube.com"))
        actuators.execute(WebSearch("causes of vertigo"))
    finally:
        actuators.os.startfile, actuators.webbrowser.open = orig_start, orig_open
    assert calls[0] == ("startfile", r"C:\x\Discord.lnk"), calls
    assert calls[1] == ("open", "https://youtube.com", 0), calls
    assert calls[2][0] == "open" and calls[2][2] == 0
    assert "causes+of+vertigo" in calls[2][1], calls[2]
    print("ok test_actuators_dispatch")


def main():
    test_resolver_permitted_list_is_flat()
    test_resolver_is_site_case_insensitive()
    test_resolver_resolve()
    test_resolver_loads_real_allowlist()
    test_pipeline_open_app()
    test_pipeline_site_policy_overrides_intent_head()
    test_pipeline_web_search_intent()
    test_pipeline_fallback_when_no_target_clears_floor()
    test_pipeline_fallback_when_target_unresolvable()
    test_pipeline_compound_executes_all_resolved()
    test_pipeline_empty_transcript()
    test_query_regex_clean_vs_dirty()
    test_query_skips_model_on_clean_text()
    test_actuators_dispatch()
    print("\nALL PASS")


if __name__ == "__main__":
    main()
