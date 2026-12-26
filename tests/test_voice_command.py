"""Standalone tests for dictation/command/ (no pytest, no network, no Ollama).

Covers resolver lookups, name matching, the pipeline rules (against a fake
classifier), actuator dispatch (mocked), the agent prompt handoff, and phrase
cases against the bundled model. Granite is stubbed.

Run: .venv\\Scripts\\python.exe -m tests.test_voice_command
"""
import json
import tempfile
from pathlib import Path

from fastapi import FastAPI
from starlette.testclient import TestClient

from routes import settings as settings_api, voice_prompt
from dictation.command import actuators, pipeline, query, windows
from dictation.command.classifier import Classifier, match_names, split_words
from dictation.command.pipeline import Pipeline
from dictation.command.resolver import Allowlist, load_allowlist
from dictation.command.types import MediaKey, OpenApp, OpenSite, WebSearch

_CODE = r"C:\x\Code.lnk"


def _allowlist() -> Allowlist:
    return Allowlist(
        apps={"discord": r"C:\x\Discord.lnk", "code": _CODE, "vsc": _CODE, "vscode": _CODE},
        sites={"youtube": "https://youtube.com", "github": "https://github.com",
               "news": "https://news.google.com", "google news": "https://news.google.com",
               "canvas": "https://canvas.example"},
    )


class _FakeClassifier:
    def __init__(self, label, prob=0.9):
        self._result = (label, prob)

    def classify(self, text):
        return self._result


def _parse(label, text, *, prob=0.9, granite="", allowlist=None):
    orig = pipeline.site_query, pipeline.clean_query
    pipeline.site_query = lambda t, url: granite
    pipeline.clean_query = lambda t, url: t
    try:
        return Pipeline(_FakeClassifier(label, prob), allowlist or _allowlist(),
                        "http://unused").parse(text)
    finally:
        pipeline.site_query, pipeline.clean_query = orig


# --- name matching ---

def test_match_names():
    words = split_words("Open Google News.")
    assert list(match_names(words, ["news", "google news"])) == ["google news"]
    assert list(match_names(split_words("open the news"), ["news", "google news"])) == ["news"]
    assert list(match_names(split_words("open you tube"), ["youtube"])) == ["youtube"]
    assert match_names(split_words("open the weather"), ["youtube", "code"]) == {}
    assert match_names([], ["code"]) == {}


# --- resolver ---

def test_resolver():
    al = _allowlist()
    assert al.resolve("YouTube") == ("site", "https://youtube.com")
    assert al.resolve("discord") == ("app", r"C:\x\Discord.lnk")
    assert al.resolve("nope") is None
    # no "search" section in the user's file: the defaults apply
    assert al.search_url("amazon") == "https://www.amazon.com/s?k={}"
    assert al.home_url("amazon") == "https://www.amazon.com"


def test_load_allowlist_search_section():
    path = Path(tempfile.mkdtemp()) / "list.json"
    path.write_text(json.dumps({"search": {"wiki": "https://w.example/?q={}"}}), encoding="utf-8")
    al = load_allowlist(path)
    assert al.search_url("wiki") and al.search_url("youtube") is None


# --- pipeline ---

def test_media_keys():
    assert _parse("playpause", "pause") == [MediaKey("playpause", 0xB3, 1)]
    assert _parse("volup", "louder") == [MediaKey("volup", 0xAF, 5)]
    assert _parse("mute", "mute") == [MediaKey("mute", 0xAD, 1)]


def test_low_probability_is_search():
    assert _parse("mute", "something odd", prob=0.19) == [WebSearch("something odd")]


def test_open():
    assert _parse("open", "open discord and youtube") == [
        OpenApp("discord", r"C:\x\Discord.lnk"), OpenSite("youtube", "https://youtube.com")]
    assert _parse("open", "open vsc code vscode") == [OpenApp("vsc", _CODE)]
    assert _parse("open", "open google news") == [OpenSite("google news", "https://news.google.com")]
    assert _parse("open", "open the weather") == [WebSearch("open the weather")]
    assert _parse("open", "open steam", allowlist=Allowlist({}, {})) == []


def test_site_search():
    assert _parse("site", "search youtube for lo fi", granite="lo fi") == [
        OpenSite("youtube", "https://www.youtube.com/results?search_query=lo+fi")]
    assert _parse("site", "github tutorials on youtube", granite="github tutorials")[0].name == "youtube"
    # Granite unavailable: the words around the site name are searched
    assert _parse("site", "youtube pasta")[0].url.endswith("search_query=pasta")


def test_site_with_nothing_to_search_opens_it():
    for text in ("Go to GitHub.", "um can you pull up github please", "take me to github"):
        assert _parse("site", text) == [OpenSite("github", "https://github.com")], text


def test_site_without_name_or_search_url_is_web_search():
    assert _parse("site", "search wikipedia for cats") == [WebSearch("search wikipedia for cats")]
    assert _parse("site", "canvas homework") == [WebSearch("canvas homework")]


def test_empty_transcript():
    assert _parse("search", "   ") == []


# --- query regex pre-filter ---

def test_query_regex():
    assert query._regex_is_clean("who won the 1998 world cup")
    assert not query._regex_is_clean("search cheapest 3d printer")
    assert not query._regex_is_clean("um google italian restaurants")
    assert query.clean_query("who won the 1998 world cup", "http://unused") == "who won the 1998 world cup"


# --- actuators and focus ---

def test_actuators_dispatch():
    calls = []
    orig = (actuators.os.startfile, actuators.webbrowser.open,
            windows.focus_app, windows.press_key)
    actuators.os.startfile = lambda p: calls.append(("startfile", p))
    actuators.webbrowser.open = lambda u, new=0: calls.append(("open", u, new))
    windows.focus_app = lambda p: p.endswith("Running.lnk")
    windows.press_key = lambda vk, times=1: calls.append(("key", vk, times))
    try:
        for cmd in (OpenApp("discord", r"C:\x\Discord.lnk"), OpenApp("r", r"C:\x\Running.lnk"),
                    OpenSite("youtube", "https://youtube.com"), WebSearch("causes of vertigo"),
                    MediaKey("volup", 0xAF, 5)):
            actuators.execute(cmd)
    finally:
        (actuators.os.startfile, actuators.webbrowser.open,
         windows.focus_app, windows.press_key) = orig
    assert calls == [
        ("startfile", r"C:\x\Discord.lnk"),
        ("open", "https://youtube.com", 0),
        ("open", "https://www.google.com/search?q=causes+of+vertigo", 0),
        ("key", 0xAF, 5),
    ], calls


def test_window_belongs_to_shortcut():
    assert windows.belongs_to(r"C:\a\Kiro\Kiro.exe", r"C:\a\kiro\kiro.exe")
    assert windows.belongs_to(r"C:\a\Discord\app-1\Discord.exe", r"C:\a\Discord\Discord.exe")
    assert windows.belongs_to(r"C:\a\Steam\bin\cef\steamwebhelper.exe", r"C:\a\Steam\steam.exe")
    assert not windows.belongs_to(r"C:\b\Code.exe", r"C:\a\Code.exe")
    assert not windows.belongs_to(r"C:\a\helper.exe", r"C:\a\Code.exe")


# --- agent prompt handoff ---

def test_voice_prompt_is_claimed_once():
    app = FastAPI()
    app.include_router(voice_prompt.router)
    client = TestClient(app)
    orig = settings_api._LOOPBACK
    settings_api._LOOPBACK = {"testclient"}
    try:
        client.post("/api/voice-prompt", json={"text": "tidy my notes"})
        assert client.post("/api/voice-prompt/claim").json() == {"text": "tidy my notes"}
        assert client.post("/api/voice-prompt/claim").json() == {"text": ""}
        settings_api._LOOPBACK = set()
        assert client.post("/api/voice-prompt", json={"text": "x"}).status_code == 403
    finally:
        settings_api._LOOPBACK = orig


# --- bundled model ---

_PHRASES = [
    ("pause", "playpause"), ("Pause.", "playpause"), ("next song", "next"),
    ("previous song", "prev"), ("crank it up", "volup"), ("Volume up.", "volup"),
    ("turn it down", "voldown"), ("mute", "mute"), ("open kiro", "open"),
    ("Open Discord.", "open"), ("search youtube for lofi", "site"),
    ("what's the weather tomorrow", "search"),
]


def test_model_phrases():
    model = Classifier()
    got = [(text, model.classify(text)[0]) for text, _ in _PHRASES]
    assert got == _PHRASES, [g for g, w in zip(got, _PHRASES) if g != w]


def main():
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("\nALL PASS")


if __name__ == "__main__":
    main()
