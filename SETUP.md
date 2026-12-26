# Setup

What a new machine needs. To build the exe, see `BUILDING.md`.

## Install

- Windows 10 1809 or later
- .NET 8 runtime or newer (handwriting recognition)
- [Ollama](https://ollama.com), running

## Models

```powershell
ollama pull gemma4:e2b           # chat (default)
ollama pull ibm/granite4:350m-h  # subagents, voice search queries
ollama pull mxbai-embed-large    # semantic search
```

The voice command classifier ships in `dictation/command/model/`; nothing to download.

## Voice keys

| Hold | Does |
|---|---|
| Ctrl+Win | Dictate |
| Ctrl+Win+Tab | Command: media keys, open apps and sites, search a site or the web |
| Ctrl+Win+Shift | Send what you said to the agent as a new chat |

Site searches use the `search` section of `app_page_allowlist.json` (site name to URL,
with `{}` for the query). Without one, YouTube, GitHub, Twitch, Reddit and Amazon work.
Search addresses can also be edited in the Setup dialog. Volume steps per command and the
hold delay are in the sidebar's Dictation settings.
Each command transcript, its label and probability are appended to `logs/commands.jsonl`
in the data folder, for retraining the classifier.

## In the app's Setup dialog

Each key is only needed for its feature.

| Setting | Feature |
|---|---|
| Tavily key | Web search |
| GNews key | News |
| Azure speech key and region | Dictation and mic input |
| Speech-to-text provider: Azure | Real transcription (the default, `echo`, is a test stub) |
| Apps and sites | What voice commands can open |

## Running from source

Also needs Python 3.13 and the .NET 8 SDK.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
pwsh winink\build.ps1
.venv\Scripts\python.exe server.py
```
