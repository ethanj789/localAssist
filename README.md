# localAssist

A self-hosted AI assistant that runs on your own machine. A chat UI in the
browser drives an agent that can actually do things — search the web, work with
your files, remember what matters, and more — with your data staying local by
default.

It's local-first: point it at a model running locally through Ollama and
nothing leaves your machine. Cloud models (Groq, OpenRouter) are supported too,
and you can switch between them per conversation. Web search and news reach out
to their APIs when you use those tools; the model itself can stay entirely
local.

## What it can do

- **Chat with tools** — the agent decides when to reach for a tool and streams
  its answer back as it works.
- **Web search** — looks things up and pulls in current information.
- **Files** — reads, searches, and edits files in a sandboxed workspace. Edits
  are proposed for you to approve before anything is written.
- **Memory** — remembers facts about you across conversations.
- **Plans** — breaks bigger requests into steps and tracks its progress.
- **News & weather** — quick current info without leaving the chat.
- **Email drafts** — opens a prefilled compose window.
- **Skills** — slash commands (`/briefing`, `/research`, `/notes`) that chain a
  few steps into one action.
- **Voice input** — talk to it instead of typing.
- **Semantic search** — finds things by meaning, not just keywords, across your
  workspace.
- **Coding mode** — a separate agent rooted at the whole repo that loops
  autonomously until the task is done and can run terminal commands (with your
  approval). See "Coding mode" below.

## Notes

There's a built-in handwriting notes app — write on a canvas, and it transcribes
your pages in the background using native Windows Ink handwriting recognition —
fully local via the OS. The recognized text is indexed alongside the rest of
your workspace, so the assistant can search and reference your handwritten
notes.

The Windows Ink tool is a small C# CLI. Build it once with
`pwsh winink/build.ps1`; the notes app invokes it automatically. See
`winink/README.md` for details.

## Coding mode

Alongside the default **assistant** mode there's a second **coding** mode.
Toggle it with the chip in the composer before the first message; it's pinned
for that conversation.

How it differs from assistant mode:

- **Scope.** Assistant mode is confined to `aiWorkspace/`. Coding mode is rooted
  at the repository root, so it can read, search, and edit the project's own
  source.
- **The loop.** It keeps working after every tool result and after plain text.
  To end the turn the agent must call `attempt_completion`, or `ask_followup` to
  pause and ask you a question.
- **Tools.** File read/edit and web search, plus a repo-rooted keyword/glob/fuzzy
  file search, plus `run_command` for terminal commands.
- **Edits.** Same approve / auto-approve flow as assistant mode.

### Running commands — always confirmed

Every terminal command the agent wants to run is shown to you for approval
before it executes. There is no auto-run for commands (the auto-approve chip
covers edits only). Commands are validated first: anything that visibly tries
to leave the repo — `..`, absolute paths, drive letters, or home-directory
references (`~`, `$HOME`, `%USERPROFILE%`) — is rejected before you ever see it.

**This is not a sandbox.** The repo-root working directory only controls where a
command starts; a shell command can still reach elsewhere, and the validation is
best-effort. **Your approval is the real safety control** — read each command
before you approve it.

## Voice input (streaming STT)

The mic button streams your voice to the backend over a WebSocket
(`/stt/stream`) and drops recognized text into the composer live. The engine
sits behind a provider interface (`stt/`); pick it in `.env`:

```
STT_PROVIDER=azure          # "echo" (no network, for testing) or "azure"
AZURE_SPEECH_KEY=<your key>
AZURE_SPEECH_REGION=<your region>
```

- **`echo`** — no-network stub for testing the mic → socket → UI path.
- **`azure`** — Azure Speech SDK streaming recognition.

Switching providers is config-only: flip `STT_PROVIDER` in `.env` and restart.

## MCP servers

The assistant can pull in tools from external [Model Context Protocol](https://modelcontextprotocol.io)
servers alongside its built-in ones. Local (stdio) and remote (HTTP / SSE)
servers are both supported.

### Configuring servers

Servers go in `mcp_servers.json` at the repo root, using the same `mcpServers`
shape every other MCP client uses, so you can paste blocks straight in:

```json
{
  "mcpServers": {
    "time": {
      "command": "uvx",
      "args": ["mcp-server-time"]
    },
    "remote-example": {
      "url": "https://example.com/mcp",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

**Transport is inferred:**

- a `command` → **stdio** (a local process; `args` and `env` are passed through)
- a `url` → **http** (streamable HTTP, the default for remote)
- a `url` with `"type": "sse"` → **sse** (legacy Server-Sent Events override)

`headers` (remote auth) and `env` (stdio secrets) stay on the server — they're
never sent to the browser or written anywhere else.

### Enable / disable + status (the sidecar)

Per-server state lives next to the config in `mcp_meta.json`, keyed by the same
server name:

- `enabled` / `order` — yours to set (missing entries are auto-backfilled on
  load; set `"enabled": false` to keep a server configured but off).
- `last_status` / `last_error` / `tool_count` — written automatically after each
  connect, and surfaced in the UI.

This keeps `mcp_servers.json` paste-in friendly — it only ever holds real server
blocks, while enable/disable and runtime status live in the sidecar.

### Reloading from the UI

**Settings → MCP Servers** lists every configured server with its transport,
tool count, and status (including disabled and failed ones). From there:

- **reload** — re-read both files and reconnect.
- **+ add server** — add a stdio / http / sse server to `mcp_servers.json`.
- **on / off** — toggle `enabled` in the sidecar.
- **✕** — remove the server from `mcp_servers.json`.

Every change reloads automatically. New or removed tools take effect on the
next turn of each conversation.