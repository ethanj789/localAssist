# Building the app

Run from the repo root. Close the app first, or the build can't replace its files.

```powershell
# Build (replaces dist\)
.venv\Scripts\python.exe -m PyInstaller localAssist.spec --noconfirm

# Run
.\dist\localAssist\localAssist.exe     # tray icon: click to open, right-click to quit

# Run from source instead
.venv\Scripts\python.exe server.py
```

Only when needed:

```powershell
pwsh winink\build.ps1                               # after C# changes, or if winink\bin is missing
.venv\Scripts\python.exe -m pip install pyinstaller  # new venv (not in requirements.txt)
Get-Process localAssist -ErrorAction SilentlyContinue | Stop-Process   # stuck app
```

## Dev and app are separate

| | Dev (source) | App (exe) |
|---|---|---|
| Data, settings, secrets, chats | `user_data\` | `%LOCALAPPDATA%\localAssist\` |
| `.env` | loaded | ignored |
| Address | `0.0.0.0:8000` (reachable from your network) | `127.0.0.1:8000` (this PC only) |
| Auto-reload | yes | no, rebuild |

- Both use port 8000, so run one at a time.
- A rebuild keeps the app's data.

## Changes that can work in dev and break in the app

| If you... | Then... |
|---|---|
| Add a non-Python file outside `static\` or `skills\definitions\` | add it to `datas` in `localAssist.spec` |
| Add a tool app, or a subfolder or new file type in `tool_apps\notes` | add it to `datas`; name its Python modules in `hiddenimports` |
| Add a pip package, or load a module by name or file path | you may need `hiddenimports` or `collect_all` |
| Write a file | write under `config.DATA_DIR`, never next to the code |
| Read a bundled file | build the path from `Path(__file__)`, not the current folder |
| Start a Python subprocess | use `spawn_argv` / `spawn_env` and add the role to the dispatcher in `server.py` |
| Call an outside program (`uvx`, `npx`, `dotnet`) | it must be installed system-wide |
| Add a setting that lives in `.env` | give the app another way to set it |

The exe runs on this PC because the models are already in your Hugging Face cache and
.NET is installed. Another machine needs both.

## Before calling a build good

Page loads, chat replies, a tool call works, notes and handwriting work, dictation and
voice commands work, and closing the app leaves no `localAssist` process.

Log: `%LOCALAPPDATA%\localAssist\logs\logs.txt`
