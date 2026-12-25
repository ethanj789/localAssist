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

Voice commands use an ONNX export of GLiNER2.5-multi-Decide from the Hugging Face cache.
The app runs Hugging Face offline, so download it before starting:

```powershell
pip install huggingface_hub
hf download gia-uh/gliner2.5-multi-decide-ONNX onnx/model_fp16.onnx onnx/model_fp16.onnx.data tokenizer.json --revision 9c486ff0f36f25ff216fd5f1b6046056c2fbc8ec
```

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
