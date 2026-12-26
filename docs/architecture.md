# Architecture

Applies to MinimalCode 1.14.0.

MinimalCode keeps one process and one HTTP connection pool per run. There is no daemon, UI framework, embedded database, or background service.

## Request flow

```text
CLI
  -> Settings + shell detection
  -> session load/create
  -> repository instructions re-read (AGENTS.md / CLAUDE.md)
  -> provider stream request
  -> assistant message or tool calls
  -> focused tool execution
  -> tool result appended to JSONL
  -> next model turn
  -> final text / JSON
```

## Modules

| Module | Responsibility |
|---|---|
| `config.py` | Settings merge, home JSON defaults (`defaults.json` core plus `models.json` / `search.json`), validation, environment expansion, atomic config writes |
| `builtin_defaults.py` | Bootstrap Python literals for core defaults, 39 provider presets, and web-tools vendors; home JSON files override them and the package ships no config JSON |
| `httpclient.py` | Client construction, proxy policy for loopback targets, bounded connection retries |
| `sandbox/` | Sandbox policy, path/network checks, pluggable backends, bounded execution, audit |
| `shell.py` | Shell detection, command prefixing, sandbox delegation, UTF-8 normalization |
| `prompt.py` | Execution-first default prompt, `AGENTS.md` discovery, marked summary block merge |
| `provider/` | OpenAI Chat/Responses and Anthropic Messages payloads, HTTP retries, and SSE parsing |
| `web.py` | Top-level `web_tools` routing (`resolve_web_tools`) and the `ProviderWebClient` adapters for DeepSeek, Tavily, Brave, Serper, Exa, Bocha, Jina, SearXNG, and generic REST vendors |
| `vision.py` | Provider-backed `read_image`: base64 data URL inlining, content-based format sniffing, clipboard image input, output cap |
| `errors.py` | The shared exception hierarchy (`MinimalCodeError` with `ConfigError`, `ShellError`, `ProviderError`, `ToolError`, `ClipboardError`) |
| `media.py` | Configurable provider OCR, speech, and document-parsing client |
| `deepseek.py` | The DeepSeek-API-only capability set, `feature_source()` (which configured block runs the HTTP-call features), server-tool declarations, and the predicate that gates them |
| `clipboard.py` | Cross-platform clipboard image reader (PowerShell, osascript, wl-paste, xclip) |
| `importer.py` | `import-pi`: Pi settings discovery, provider/model/context-window migration, optional API-key copy |
| `tools/` | Tool schemas, workspace-bound file/search/process tools, and dispatch |
| `computer_use/` | Windows GUI backend: Win32 window enumeration, batched SendInput, optional GDI screenshots, persistent UI Automation worker |
| `mcp/` | MCP client: JSON-RPC framing, stdio/HTTP/SSE transports, tool discovery, and the server manager |
| `subagent.py` | Child `minimalcode -p` command construction, depth tracking |
| `session.py` | Append-only JSONL history, conversation title event, project-scoped discovery, post-compaction rewrite |
| `reminder.py` | `latest_reminder` content: date, localized weekday, location, platform, language |
| `clawd.py` | Clawd on Desk bridge: prefs/runtime file discovery, lifecycle events, background delivery |
| `agent.py` | Tool loop, concurrent subagent and read-only dispatch, usage accounting, compaction, session summary, interrupted-turn repair, in-session provider switch |
| `highlight/` | Incremental Markdown rendering, code coloring, and ANSI styling |
| `cli.py` | Interactive and non-interactive command handling, `/model` runtime provider swap, `config add-provider` |
| `terminal_input.py` | Interactive multiline buffer, hard-wrap layout, bracket-aware paste, bounded persistent history, slash-command completion, word/line editing keys, and cross-row Backspace |

## Package layout

0.7.0 split the four large modules into packages; 1.12.0 added
`computer_use/`. Only the names listed in a package's `__all__` are public; the
pre-split module-level aliases were removed. Private helpers are imported from
the submodule that defines and uses them.

### `tools/`

| Module | Responsibility |
|---|---|
| `runtime.py` | `ToolRuntime`: shared settings, path resolver, dispatcher, allowlist gate, activity text |
| `schemas.py` | Provider-facing tool declarations, the canonical tool-name set, and enablement rules |
| `files.py` | `read`/`read_range`, `write`, `append_file`, atomic line-ending-preserving `edit`, post-write validation and rollback |
| `search.py` | Bounded `rg`/Python search processes, smart-case, output parsing |
| `search_tools.py` | `grep` and `find`, ignore globs, sandbox glob exclusions |
| `process.py` | `shell` and `subagent`: command construction, sandbox entry, child exit code |
| `remote.py` | Provider-backed `read_image`, plus the optional local `web_search` / `web_fetch` fallback |
| `media_tools.py` | Provider-backed `ocr`, `transcribe`, `speech`, and the `/attach` document upload |
| `computer.py` | `computer` action routing, TTL-bounded observation tokens, bounded vision cache, stale-state checks |
| `validation.py` | Argument arity/type checks before a handler runs |

`ToolRuntime` is composed from the file, search, process, remote, media, and
Computer Use mixins, so every tool shares one sandbox, workspace, and configuration
instance. It also owns the `MCPManager`, so the discovered MCP tools follow the
same `tools.allow`, `--read-only`, and dispatch path as the built-in ones.

### `computer_use/`

`backend.py` defines the platform-neutral `WindowInfo`, `Rect`,
`ElementReference`, and `ComputerObservation` records plus the backend protocol.
`windows.py` enumerates safe top-level windows, captures the target through
`PrintWindow`/GDI and encodes a PNG with only the standard library when a
screenshot is requested, converts screen-relative input through batched
virtual-desktop `SendInput`, and keeps one `windows_uia.ps1` JSON-lines worker
for accessibility snapshots and UI Automation actions.

The PowerShell helper is a static packaged asset. Requests arrive as JSON lines
on stdin; model text is never interpolated into a PowerShell command. It walks
the Control View tree with depth/node caps, assigns stable indexes and runtime
IDs, retains the resulting element handles, redacts password fields, and invokes
Value/Invoke/SelectionItem/Toggle patterns without rebuilding the tree for each
action. The Python backend applies the process denylist before any capture or
input and rejects terminal, security, password-manager, overlay, login, ChatGPT,
and Codex windows.

`tools/computer.py` creates one observation token per snapshot. Every mutating
action consumes that exact token, executes one action, waits `settle_ms`, and
refreshes the UIA tree. Action refreshes omit screenshots by default and can opt
in with `screenshot: true` or `vision: true`. Screenshot bytes go directly to
the active provider's vision client; only the description, dimensions, hash,
and accessibility state enter the tool result. Screenshot metadata includes the
target window size and scale factors; the vision prompt requires the model to
return original window pixels even when `max_screenshot_width` downscaled the
image. `scroll` can target an observed element instead of raw coordinates.
`wait` consumes an observation and polls accessibility state until requested
text appears or a bounded `timeout_ms` expires, then returns one fresh token
(`matched: false` on timeout) so asynchronous UI work does not require a model
round trip for every poll.

Web search lives in the top-level `web_tools` block, independent of the chat
model configuration. `web.resolve_web_tools(settings, provider_name, provider_config)`
returns a `WebRoute`: `server` when the active provider is the DeepSeek API and
the selected web vendor is DeepSeek (`deepseek_web_search` /
`deepseek_read_url`, the free built-in path); `client` when a local
`ProviderWebClient` adapter should serve `web_search` / `web_fetch`; or `none`.
The `auto` selector prefers DeepSeek when it is configured and available, then
falls back to another enabled vendor with a credential. `create_provider` applies
the server-tool set to the provider, and the CLI constructs the local client
only for a `client` route. Every non-DeepSeek chat using the DeepSeek vendor
— or a DeepSeek chat that explicitly selects another vendor — uses the local
client; DeepSeek's standalone Search/Fetch API is billed per successful request.
A legacy provider-scoped `providers.<name>.web_tools` block is still translated
by the same route resolver so older settings keep working.

`ProviderWebClient` accepts the flattened vendor block and dispatches by
`kind`. DeepSeek and the generic adapter use a DeepSeek-shaped JSON contract;
Tavily, Brave, Serper, Exa, Bocha, and Jina translate the shared search/fetch
arguments to their own endpoints and response shapes; SearXNG speaks its JSON
search API. Vendors without a fetch endpoint fall back to a bounded direct HTTP
fetch with a small HTML-to-text extractor. Results are still bounded, scored,
deduplicated, and truncated before reaching the model.

`available_tool_schemas(..., server_tools=...)` hides the local web pair while
server-side declarations cover it, and `ToolRuntime.dispatch` refuses a replayed
local call instead of billing both paths.

A session has one chat provider, but the DeepSeek feature set may come from
another configured block. `deepseek.feature_source(settings, active)` returns the
first usable `api.deepseek.com` provider (the active one, then the `deepseek` and
`deepseek-anthropic` presets, then names alphabetically, skipping a block whose
`${VAR}` is unset or that requires a key it does not have).
`deepseek.features(config, source=..., source_name=...)`
answers both questions separately: `active` gates the request-side features
(server tools, documents, safety, titles), `available` gates the HTTP-call ones
(OCR, speech). The CLI builds its `media` client from that source, so switching
to another vendor keeps the media tools; the web client follows the top-level
`web_tools` route, and vision stays on the chat provider because it describes
the image the user is about to send.

Reasoning is display-only except inside a tool loop. `ProviderReply.reasoning`
accumulates the deltas the Chat parser already streams, and `as_message()` writes
it as `reasoning_content` on a tool-call assistant message, because the next
request of that loop has to see the reasoning that asked for the call.
`_chat_messages()` in `chat.py` drops a stale field from a finished answer, both
for a resumed session and for an older file that never had one. Anthropic
Messages keeps its signature blocks on the same tool-call message; a finished
answer retains neither.

### `mcp/`

| Module | Responsibility |
|---|---|
| `protocol.py` | JSON-RPC 2.0 message builders/validators, content conversion, tool schema conversion and name normalisation |
| `transport.py` | `StdioTransport` (PATH/PATHEXT command resolution, child process pipes), `HTTPTransport` (streamable HTTP), `SSETransport` (legacy HTTP+SSE), base or inherited environment for stdio servers |
| `client.py` | `MCPClient`: handshake, `tools/list` pagination, `tools/call`, server-request handling, per-server status |
| `manager.py` | `MCPManager`: start servers concurrently, failure isolation, namespaced tool index, allowlist/read-only helpers, refresh, shutdown |

A client serialises requests over one session and answers `ping` and
`roots/list` from inside the receive loop. Sampling and elicitation are refused
with `-32601`; the client has no second model call to offer.


### `sandbox/`

| Module | Responsibility |
|---|---|
| `runner.py` | `SandboxRunner`: path resolution, policy checks, command execution |
| `policy.py` | Immutable `SandboxPolicy`, settings validation, network denial |
| `sensitive.py` | Credential-like path rules and search exclusion globs |
| `network.py` | Command-string network detection and host allowlisting |
| `backends.py` | `local`, `bwrap`, `firejail`, `sandbox-exec`, `docker`, selection |
| `execution.py` | Bounded stdout/stderr capture, timeout tree kill, rlimits |
| `audit.py` | Bounded denial/note trail surfaced in `/status` and `sandbox` |

### `provider/`

| Module | Responsibility |
|---|---|
| `client.py` | `OpenAICompatibleProvider`: configuration, HTTP client, dispatch |
| `chat.py` | Chat Completions payload, SSE stream, non-stream parsing, reasoning capture and replay |
| `responses.py` | Responses payload, event stream, non-stream parsing |
| `anthropic.py` | Anthropic Messages payload, SSE stream, non-stream parsing |
| `anthropic_env.py` | Claude Code style `ANTHROPIC_*` environment provider for `--anthropic-env` |
| `transport.py` | Request construction, connection retries, HTTP status retries |
| `common.py` | Usage/content/argument normalization shared by every protocol |
| `server_tools.py` | DeepSeek server-tool blocks: parse, normalize for display, replay read links |
| `types.py` | `ToolCall`, `ProviderReply` (content, calls, usage, preserved protocol blocks, reasoning, title) |
| `catalog.py` | Model-family provider inference, local context-window estimates, and one-deadline `/models`, Ollama `/api/show`, and LM Studio metadata discovery |
| `factory.py` | `create_provider`, provider/model/effort/context resolution, and applying the resolved web route server-tool set |

### `highlight/`

| Module | Responsibility |
|---|---|
| `markdown.py` | Incremental Markdown state machine over streamed deltas |
| `thinking.py` | Six-level heading styling for streamed reasoning text |
| `code.py` | Fenced-code tokenizer and keyword/number/string styling |
| `sanitize.py` | Terminal escape/control sequence removal across deltas |
| `color.py` | ANSI capability detection and Windows console enabling |
| `palette.py` | Dark/light palettes, `strip_ansi`, style wrapper |

## Public surface and patch targets

- Import public objects from the package facade (`minimalcode.tools`,
  `minimalcode.sandbox`, `minimalcode.provider`, `minimalcode.highlight`).
- Import helpers from the submodule that owns them, for example
  `minimalcode.tools.search.run_python_grep` or
  `minimalcode.sandbox.execution._posix_limits`.
- `unittest.mock.patch` must target the module whose global the implementation
  looks up at call time. For example, patch
  `minimalcode.provider.transport.time.sleep`, not
  `minimalcode.provider.time.sleep`.

The 0.6 → 0.7 migration table is in [compatibility.md](compatibility.md).

## Performance choices

- One reusable `httpx2.Client` maintains the connection pool.
- All four provider-facing HTTP clients (protocol, web, vision, and media) are built by `httpclient.build_client`, so proxy rules and retry policy cannot drift between them.
- Loopback endpoints ignore environment proxies; an injected transport is never shadowed by proxy mounts.
- Token estimates weight CJK and emoji characters at roughly one token each instead of `len / 4`, and estimated usage is marked as such.
- Tool schemas are static; the execution-first system prompt is built once per agent rather than once per turn.
- Adjacent read-only tool calls share one bounded thread group, so a turn that reads several files pays one round of latency instead of one per call; the dispatcher, not the schema list, is the enforcement point for `tools.allow` and `--read-only`. The in-process regex fallback skips its `SIGALRM` guard off the main thread (it already did for subagent workers); when the backend can spawn argv children, `grep` uses the timeout-bounded child process instead.
- `read` decodes strictly first, so a file that is valid UTF-8 is scanned once; only a non-UTF-8 range is read a second time to return the lossy content alongside a warning.
- `rg` is used when available; a timeout-bounded Python fallback keeps commands working without it.
- Shell and search output is captured through bounded head/tail buffers, so a noisy command cannot exhaust memory or disk.
- Tool output is truncated by head and tail, preserving both leading context and final errors.
- MCP servers start concurrently (at most four at a time), and an empty `mcp.servers` object starts no thread or process at all. A failed server costs one timeout window at startup and nothing afterwards, because its tools are simply absent from the advertised list.
- MCP results are converted to text before they reach the transcript: image and audio blocks report their MIME type and payload size instead of inlining base64, and the whole result is clipped by head and tail under `mcp.max_output_chars`.
- Untrusted model, tool, and error text is stripped of terminal control sequences before display.
- Interactive input uses one editable multiline buffer. Ordinary `CR` submits, `LF` and recognized modified-Enter sequences insert a newline, bracketed paste keeps one block, and a short queue probe joins terminal paste that omits the markers. `CRLF` is consumed as one newline. `Tab` / `Shift+Tab` cycle slash-command completions, `Up` / `Down` move between logical lines and then walk history, and the buffer supports word/line deletion and movement keys. History is a separate bounded `<home>/history.jsonl` (500 entries of 20,000 characters, deduplicated, atomically replaced) and never touches the session transcript. Non-interactive prompts and piped stdin keep the physical-line reader.
- Session writes are append-only, with one exception: a compaction that would leave the file more than twice the size of the state it keeps rewrites it atomically (temp file, `fsync`, `os.replace`), and configuration is otherwise the only atomically rewritten file.
- The renderer treats incomplete inline markers as active styles, emits text without waiting for a newline, and keeps redirected and JSON output as raw Markdown.
- One `ProviderMediaClient` serves OCR, speech recognition, speech synthesis,
  and document upload, so a session that mixes them keeps one connection pool.
- A document uploaded through `/attach` is cached by file name and content
  hash, so attaching the same file twice costs one hash instead of a second
  paid parse.
- The conversation title is requested once per session, not once per turn: the
  provider may hold the response open for up to five seconds while it generates
  the title.
- A `latest_reminder` turn is built per user message and never stored, so a
  session replayed days later does not claim the old date.
- Search results are ordered before they are deduplicated, so the copy kept for
  a mirrored URL is the best-scoring one rather than the first one returned.

## See also

- [../README.md](../README.md): the user-facing introduction, CLI reference, and
  the tool and provider tables.
- [configuration.md](configuration.md): every setting, its default, and its
  security boundary.
- [compatibility.md](compatibility.md): the public surface, the file-by-file
  version history, and the 0.6 → 0.7 migration tables.
