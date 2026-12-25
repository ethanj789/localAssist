# Build: .venv\Scripts\python.exe -m PyInstaller localAssist.spec --noconfirm
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

datas = [
    ("static", "static"),
    ("model_settings.json", "."),
    ("skills/definitions", "skills/definitions"),
    ("winink/bin", "winink/bin"),
]
# Listed by pattern so tool_apps/notes/data (personal notes) never ships.
datas += [
    (str(p), "tool_apps/notes")
    for pattern in ("*.html", "*.js", "*.css", "*.json", "api.py")
    for p in Path("tool_apps/notes").glob(pattern)
]

binaries = collect_dynamic_libs("azure.cognitiveservices.speech")

# api.py is loaded by file path, so its imports need to be named here.
hiddenimports = [
    "tool_apps.notes.api",
    "tool_apps.notes.recognition_state",
    "tool_apps.notes.winink_recognizer",
]

gliner_datas, gliner_binaries, gliner_hidden = collect_all("gliner2")
datas += gliner_datas
binaries += gliner_binaries
hiddenimports += gliner_hidden

a = Analysis(
    ["server.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name="localAssist",
    console=False,
    icon="static/icons/icon128.png",
)
coll = COLLECT(exe, a.binaries, a.datas, name="localAssist")
