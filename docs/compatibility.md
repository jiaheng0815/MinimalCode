# Compatibility and migration

Applies to MinimalCode 1.14.0.

The public API of a package is the set of names in its `__all__`. Everything
else is internal and may move between releases.

Every 1.x release through 1.13.0 kept all `__all__` names, CLI flags,
configuration keys, JSON output fields, session formats, and import paths, and
the per-version sections below record anything that moved. The deliberate
exception is 1.14.0, which removed the local web UI (`--web`, `--web-host`,
`--web-port`, and the `minimalcode.webui` package) and the `deepseek_web`
protocol (`deepseek-web` preset and `protocol: "deepseek_web"`). The
0.6 → 0.7 migration still describes the current public surface
(`minimalcode.httpclient`, `minimalcode.clipboard`, `minimalcode.mcp`,
`minimalcode.media`, and `minimalcode.computer_use` are new modules, not renamed
ones). Existing names remain valid: new tools join `tools.allow` (and the
read-only set only when safe), new settings blocks are optional, and a
`settings.json` written for any earlier release keeps loading unless it uses
the removed `deepseek-web` preset or `deepseek_web` protocol. Effective defaults
that changed are listed below so an explicitly configured value can preserve
the older behavior.

## Version index

Key: **added** means opt-in surface only, **changed** means a default or an
observable behaviour moved, **fixed** means a defect repair behind unchanged
keys. Each version links to its own section.

| Version | Kind | What it means when upgrading |
|---|---|---|
| [1.14.0](#what-1140-added) | added, changed, fixed, removed | Top-level multi-vendor `web_tools`; `llama` / `basalt` presets; home-only `defaults.json` / `models.json` / `search.json` defaults (no packaged config JSON); license changed from Apache-2.0 to the custom, non-OSI MinimalCode Open License 1.0; terminal history and completion; Computer Use `wait` and element scrolling; MCP alias, Windows command resolution, and `inherit_env`; `--web` and `deepseek_web` removed. |
| [1.13.0](#what-1130-changed) | added, changed | Execution-first prompt; faster persistent Computer Use worker; lightweight action refreshes; `move` and `screenshot` arguments. |
| [1.12.0](#what-1120-added) | added | Windows Computer Use: the opt-in `computer` tool, `computer_use` package, screenshot vision recognition, UI Automation observation, and simulated input. |
| [1.11.3](#what-1113-fixed) | fixed | Hardening only: malformed input, protocol replay, web-runtime switching, modified-Enter handling. |
| [1.11.2](#what-1112-fixed) | fixed | The multiline input regression from 1.11.1: `LF` and modified Enter insert a newline, plain `Enter` submits, a paste stays whole. |
| [1.11.1](#what-1111-fixed) | fixed | The Agent web path works again: the bundled DeepSeek presets enable `web_tools` and disable `server_tools`. An omitted `--sandbox` flag no longer overrides `sandbox.enabled`. |
| [1.11.0](#what-1110-added) | added | `providers.<name>.thinking` and the keyless `ninfer` preset. Only a provider that pins an effort changes its default. |
| [1.10.1](#what-1101-changed) | changed | The bundled presets drop the billed `web_tools` block (restored in 1.11.1). The key itself and an existing block keep working. |
| [1.10.0](#what-1100-added) | added, changed, fixed | DeepSeek's HTTP features can come from another configured block; a Chat tool-call message replays `reasoning_content`; a provider switch keeps the media tools. |
| [1.9.0](#what-190-changed) | changed | Web search defaults to the server-side tools. A file that explicitly wrote `web_tools.enabled: true` keeps paying per call until the key is changed. |
| [1.8.1](#what-181-fixed) | fixed | The page keeps its reasoning blocks across a reload; `Origin` must match the host *and* the port. |
| [1.8.0](#what-180-added) | added | `--web` and the `webui/` package. The terminal path is untouched. |
| [1.7.0](#what-170-added) | added | `media` blocks, session titles, `latest_reminder`, reranked search results. New tools need an explicit `tools.allow` entry. |
| [1.6.0](#what-160-added) | added | `mcp.servers`. No `mcp` block, no child process. |
| 1.0 – 1.5.4 | added, fixed | Additive or defect-fix releases; no configuration change is required. |

The following keys changed their effective default without changing their name:
`server_tools.enabled` and `web_tools.enabled` in 1.9.0 (flipped back in
1.11.1), `providers.<name>.thinking` in 1.11.0, `computer_use.settle_ms` in
1.13.0, and the top-level `thinking` in 1.14.0 (`high` → `max`). The bundled
presets also set `server_tools.enabled: true` again while
`web_tools` moves to the top level. A file that explicitly wrote the old value
keeps it: nothing is rewritten on the user's behalf, and no `init` or `config`
command repairs a stale block.

## What 1.14.0 added

- `computer` adds the opt-in `wait` action (bounded `timeout_ms`) and accepts
  `element_index` as an alternative to coordinates for `scroll`. Observation
  results add coordinate-scale metadata. Existing action payloads and session
  files continue to work unchanged.
- The interactive terminal reads and writes `<home>/history.jsonl` (500 entries,
  20,000 characters each, deduplicated). The file is optional convenience
  state: a missing, corrupt, or unwritable history never blocks input, and
  sessions remain authoritative.
- Top-level `web_tools` configuration with `provider` / `providers` like the
  chat `provider` / `providers` tables. DeepSeek, Tavily, Brave, Serper, Exa,
  Bocha, Jina, SearXNG, and generic REST adapters are bundled;
  `minimalcode.web.resolve_web_tools()`, `WebRoute`, and `create_web_client()`
  expose the route to embedders. `auto` prefers DeepSeek when usable, then the
  first other enabled vendor with a credential.
- New keyless local presets: `llama` (llama.cpp `openai_responses`,
  `context_window: 262144`, `thinking: xhigh`) and `basalt`
  (`openai_responses`, `context_window: 524288`, `thinking: xhigh`, bundled
  `vision` for `Qwen4-35B-A3B-Basalt`). The default `provider` / `model` remain
  `deepseek` / `deepseek-flash`.
- `minimalcode.provider.catalog.fetch_model_context()` exposes bounded model
  metadata discovery to embedders: OpenAI-compatible `/models`, Ollama
  `/api/show`, and LM Studio `/api/v0/models` share one deadline, an 8 MiB
  response cap, no redirects or retries, and return `None` on failure.

## What 1.14.0 changed

- A DeepSeek API chat provider whose selected web vendor is DeepSeek now uses
  the built-in free `deepseek_web_search` / `deepseek_read_url` server tools.
  `server_tools.enabled` is `true` in the bundled DeepSeek presets, and
  `server_tools.web_search` / `read_url` can disable one. Another chat provider
  using the DeepSeek vendor uses the local `web_search` / `web_fetch` client
  against the paid standalone Search/Fetch API. Selecting another web vendor
  (e.g. Tavily) clears the DeepSeek server-tool declarations for that session.
- A legacy `providers.<name>.web_tools` block is still accepted and translated
  through the same router. New configuration should use top-level `web_tools`;
  `minimalcode init` and `config show` never write provider-scoped blocks.
- The top-level `thinking` default is now `max` (it was `high` in 1.13.0). The
  CLI resolves context windows from known model families and preset fallbacks;
  `fetch_model_context()` remains available to embedders but is not called
  during startup.
- Defaults are split and live only in the configuration home: `defaults.json`
  keeps core settings, `models.json` holds the 39 provider presets, and
  `search.json` holds the top-level `web_tools` vendors. `minimalcode init`
  seeds all three from the built-in Python bootstrap literals; the package no
  longer ships any config JSON. Home files override those fallbacks and
  `settings.json` overrides everything. A missing home default file falls back
  to the built-in literal; an existing unreadable or malformed file raises
  `ConfigError`. The first normal run creates `settings.json` with `provider`
  and `model` when it is absent and seeds any missing default files. The
  generated `settings.json` template no longer duplicates providers or web
  tools. Existing full settings files keep working unchanged unless they use
  the removed `deepseek-web` preset or `deepseek_web` protocol.
- The license changes from Apache License 2.0 to the custom MinimalCode Open
  License 1.0 (MCOL-1.0, SPDX `LicenseRef-MinimalCode-1.0`) starting with
  1.14.0; `pyproject.toml` declares that identifier and ships `LICENSE`,
  `NOTICE`, `TERMS.md`, and `CLA.md` in the wheel. Releases 1.0.0 through
  1.13.0 keep Apache-2.0. The new text keeps a broad copyright and patent
  grant, conditions it on Section 4, and changes the architecture of the
  license (it is not an OSI-approved license):
  - Section 4 states the attribution, modification-marking, license-copy, and
    NOTICE duties as conditions of the grant; a distribution that misses one is
    outside the grant, and permission for it ends automatically at the moment
    of the failure without notice or a cure period.
  - Section 9 separates curable first failures (30 days after learning of the
    failure, with written notice, retroactive reinstatement) from Serious
    Failures (removing or concealing notices, passing a modified version off
    as the original, continuing after learning of the failure, a repeat
    failure), which are restored only by a written reinstatement.
  - Section 10 adds remedies: injunction and takedown, removal or recall,
    damages by actual loss, infringer's profits, reasonable royalty, or
    statutory damages, and reasonable expenses including attorney fees and
    notarization fees.
  - Sections 7 and 8 keep the disclaimer and liability limit only to the
    extent applicable law allows, and preserve liability for intentional
    misconduct, gross negligence, and death or personal injury; Section 12
    adds severability and no-waiver.
  - Section 5 replaces the trademark clause with a no-endorsement clause;
    misrepresentation of origin or endorsement is addressed under unfair
    competition and false advertising law.
  - Section 6 and `CLA.md` record the chain of rights: contributors keep
    copyright, contributions to the Official Repository require the CLA, and
    the CLA grants the Licensor distribution rights and a written enforcement
    right.
  - Sections 11, 13, and 14 add PRC governing law and jurisdiction at the
    Licensor's domicile, a written-notice rule, and version applicability.
  - Running the software, Provider Services, command execution, and the
    ownership of Output move to `TERMS.md`; `LICENSE` governs copying,
    modification, and distribution only.
- Every release from 1.14.0 is published with `NOTICE` and a CycloneDX 1.5
  SBOM (`sbom.cdx.json`, generated by `scripts/sbom.py`).

## What 1.14.0 fixed

- The legacy singular `mcp.server` block is normalized into `mcp.servers`
  instead of being ignored; explicit `servers` entries win on a name clash.
- Stdio MCP commands are resolved through `PATH`/`PATHEXT`, so Windows `.cmd`
  shims such as `npx`, `uvx`, and `open-computer-use` start correctly.
- `inherit_env: true` on a stdio server now actually passes the parent process
  environment to the child (it was validated/documented but ignored).

## What 1.14.0 removed

- The local web UI is removed: the `--web`, `--web-host`, and `--web-port` flags,
  the `minimalcode.webui` package (`serve`, `create_server`, `WebRuntime`,
  `WebAgent`), its `webui/assets/*` package data, and the `<home>/webui/` folders
  and thinking state. The terminal is the only front end. Session JSONL files
  are unchanged, so existing sessions still resume with `--continue`.
- The `deepseek_web` chat-app protocol is removed: the `deepseek-web` preset,
  the `DEEPSEEK_WEB_TOKEN` / cookie settings, `protocol: "deepseek_web"`, the
  bundled proof-of-work wasm, and the optional `minimalcode[deepseek-web]`
  dependency are gone. A settings file naming that protocol or preset is
  rejected; use the documented DeepSeek API presets instead.

## What 1.13.0 changed

- The bundled system prompt is execution-first and no longer contains a
  personality or conversational persona. Custom `SYSTEM.md` files still
  replace it unchanged.
- `computer_use.settle_ms` now defaults to 80 ms instead of 180 ms. An explicit
  value is preserved.
- Computer Use action refreshes omit screenshots by default. Pass
  `screenshot: true` for a local screenshot without vision, or `vision: true`
  for screenshot analysis.
- `computer` adds `move` for pointer movement and hover. All existing actions
  remain available.
- The Windows UIA helper is a persistent JSON-lines worker and caches observed
  element handles, so element operations no longer start PowerShell and rebuild
  the tree for every request.

## What 1.12.0 added

- `computer_use.enabled` adds the Windows-only `computer` tool. It is disabled
  by default and is not part of `--read-only`.
- `computer` combines real-time target-window screenshots, the active
  provider's vision model, UI Automation tree/focus/selection data, TTL-bounded
  observation tokens, and post-action re-observation. Observation descriptions
  have a bounded in-memory cache; action refreshes are accessibility-only unless
  the action opts into `vision: true`.
- Supported actions are `open_url`, `list`, `observe`, `activate`, `click`,
  `type`, `key`, `scroll`, `drag`, and `set_value`. Element actions prefer
  accessibility patterns and exact coordinates remain available as a fallback.
- `minimalcode.computer_use` and `minimalcode.tools.COMPUTER_SCHEMA` are new
  public package surfaces. The existing CLI, provider protocols, session
  format, and tool schemas are otherwise unchanged.
- No new Python runtime dependency is introduced. The Windows backend uses
  `ctypes`/Win32, GDI, and the system Windows PowerShell UI Automation assembly.

## What 1.11.3 fixed

- The web composer inserts a newline itself for `Ctrl+Enter`, `Cmd+Enter`, and
  `Alt+Enter`; plain `Enter` still submits and multiline paste remains intact.
- Oversized integers and deeply nested JSON in settings, transcripts, web
  requests, MCP messages, and provider responses are reported or skipped
  through the owning error type instead of escaping as Python recursion errors.
- Responses fallback keeps reasoning, usage, title, citations, and server-tool
  blocks. Anthropic replay keeps read-link signatures even beside preserved
  assistant blocks.
- Damaged tool histories are normalized into protocol-valid call/result pairs.
  The same history remains usable across Chat, Responses, and Messages.
- Session lists match `load()` for provider/model/workspace metadata and late
  titles. A web delete is scoped to the current workspace.
- Provider/thinking switches validate a complete candidate before replacing
  the live runtime, roll back on failure, and close unused clients and MCP
  processes.
- Non-loopback web binds create an API token automatically and cap concurrent
  handlers; loopback use keeps the previous no-token workflow.

## What 1.11.2 fixed

- The raw terminal reader distinguishes submission (`CR`) from an inserted
  newline (`LF`). This restores Ctrl+Enter and the line breaks produced by
  clipboard paste.
- Common CSI-u and modifyOtherKeys sequences for Ctrl+Enter / Shift+Enter are
  normalized to a newline. On Windows, held Ctrl / Shift modifiers are checked
  when the console delivers the same carriage return as ordinary Enter.
- Terminals that paste without bracketed markers are detected by a short input
  queue probe. The message stays open while more pasted characters are ready,
  and a `CRLF` pair is consumed as one newline.

## What 1.11.1 fixed

- DeepSeek documents `deepseek_web_search` and `deepseek_read_url` for Chatbot
  conversations. MinimalCode runs an Agent with client-side function tools, so
  the server-only default hid another working path and left networking unusable.
  The `deepseek` and `deepseek-anthropic` presets now ship a complete enabled
  `web_tools` block and `server_tools.enabled: false`.
- `deepseek.server_tools()` returns no declarations when `web_tools.enabled` is
  true. A settings file written by 1.9.0 through 1.11.0 can therefore keep its
  `server_tools.enabled: true` value while `web_search` / `web_fetch` work again;
  nothing is rewritten.
- A server-only Agent configuration receives one startup notice directing it to
  the standalone block. `--quiet`, `--json`, and the fixed default stay silent.
- The standalone DeepSeek Search/Fetch API is billed per successful request.
  The former "free default web path" description was incorrect for this Agent
  configuration and has been removed from the current docs.
- The interactive prompt now edits one multiline buffer. Backspace at the first
  cell of a hard-wrapped row joins it to the preceding row, and logical
  continuation lines behave the same way. Piped input keeps the old physical
  line reader.
- Omitting `--sandbox` / `--no-sandbox` preserves `sandbox.enabled` from the
  settings file. Explicit CLI flags continue to win.

## What 1.11.0 added

- `providers.<name>.thinking`: a default reasoning effort for one endpoint, one
  of `EFFORT_LEVELS`. The precedence is `--thinking` / `/effort` → the provider
  value → the top-level `thinking`, so an explicit flag always wins and every
  provider without the key is unchanged. An invalid value is rejected when the
  provider resolves, naming the file and the key.
- The `ninfer` preset: `openai_chat`, `http://localhost:8080/v1`,
  `require_api_key: false`, `context_window: 262144`, `thinking: xhigh`. It is a
  local endpoint, so a loopback `base_url` also makes it ignore the proxy
  environment. Like the other local presets it does not guess a model ID; pick
  one with `/model ninfer/<model>` or `-m`.

## What 1.10.1 changed

- The bundled `deepseek` and `deepseek-anthropic` presets no longer contain a
  `web_tools` block. `minimalcode init` and `config show` therefore never emit
  `https://api.deepseek.com/v1/tools`, `search`, or `fetch`: the only default web
  path is `server_tools`, which bills model tokens only. 1.11.1 restored the
  enabled block in both presets because the server-tool path cannot serve an
  Agent; see `## What 1.11.1 fixed`.
- `web_tools` is still a supported configuration key with the same schema. A
  settings file that writes the complete block and sets `enabled: true` behaves
  exactly as before (5 CNY per 1,000 successful requests). `ProviderWebClient`
  still rejects a partial block, so a half-written one cannot silently bill.
- A leftover block with `enabled: false` stays inert: no request, no cost, no
  startup notice. Delete the block to remove it from the file.
- The `deepseek-anthropic` preset had lost `search_path` in 1.10.0 while removing
  a duplicated `base_url`; enabling that block would have failed validation.
  The block is now gone with the rest of the paid endpoint.

## What 1.10.0 added

- `minimalcode.deepseek.feature_source(settings, active)`: the provider that
  supplies OCR, speech, and the standalone Search/Fetch API when the chat
  provider is not the DeepSeek API. `deepseek.features()` grew `active`,
  `provider`, and `active_reason` beside `available`, so the two questions are
  answered separately.
- `ProviderReply.reasoning`, and an `as_message()` that writes it as
  `reasoning_content` on a tool-call assistant message.
- `minimalcode config add-provider <name> --base-url URL [--protocol P]
  [--model M] [--api-key-env VAR|--api-key KEY]`, and
  `config.valid_provider_name()`.
- `POST /api/settings` accepts `custom`, `name`, and `base_url`, which define a
  new provider block from the page; `WebRuntime.describe()` reports a per
  provider `deepseek` flag and the new capability fields.
- The page's custom-API form required a key for a non-loopback endpoint and
  wrote `require_api_key: false` for a keyless loopback endpoint.
  `config add-provider` enforced neither: it accepted an omitted key and did
  not write `require_api_key`, so a keyless CLI-defined endpoint needs
  `require_api_key: false` written by hand.
- A "自定义 API…" entry and two extra inputs in the web settings dialog.
- Optional `reasoning_content` on a Chat tool-call assistant message in the
  JSONL session; readers that ignore unknown keys can skip it.

## What 1.10.0 changed

- DeepSeek's HTTP-call features (OCR, speech, the standalone Search/Fetch API)
  are resolved independently of the chat provider, so a session on another
  vendor keeps them while a credentialled DeepSeek block is configured. Server
  tools, documents, safety, and titles still require the chat provider itself to
  be the DeepSeek API.
- A Chat tool-call assistant message now keeps the turn's `reasoning_content`
  and sends it back on the next request, which is what DeepSeek requires when a
  tool result follows. A finished answer's reasoning is still dropped, both from
  the transcript and from a replayed request.
- A document upload is refused when the chat provider cannot carry its
  `file_id`, instead of attaching it to a request that would reject it.
- The 内容安全 switch no longer follows a provider switch: it is cleared when the
  new chat provider is not the DeepSeek API.

## What 1.10.0 fixed

- `WebRuntime._apply_switches()` called `set_server_tools` / `set_safety_level`
  twice, so each switch ran twice; it also refreshed the old agent's tool list
  while `_build()` was preparing a new provider, so a rejected switch could leave
  the running agent with the new server tools.
- The 联网 switch only recognised the server-tool path: with
  `server_tools.enabled: false` and `web_tools.enabled: true` the button was
  hidden and `POST /api/web-search` answered `web search is not available here`,
  even though the standalone Search API could search perfectly well. Both paths
  now count, and `web_search_mode` reports which one a turn would take.
- `/model` (including a provider change) and `/new` pass the running provider's
  `server_tools` to the rebuilt `ToolRuntime`, so the dispatcher's refusal
  survives a switch instead of silently disappearing.
- `defaults.json` declared `deepseek-anthropic.web_tools.base_url` twice; JSON
  keeps the last value, so a static reader could not see it. The duplicate is
  gone.
- The README still said 1.8.1 and had no 1.9.0 upgrade section at the 1.9.0 tag;
  the documentation now matches the released code.

## What 1.9.0 added

- `minimalcode.deepseek` with `API_HOSTS`, `READ_URL_TOOL`, `SERVER_TOOL_NAMES`,
  `WEB_SEARCH_TOOL`, `api_host`, `declarations`, `features`, `is_deepseek_api`,
  `migration_notice`, `server_tools`, `unavailable_reason`, and
  `web_tools_enabled` in `__all__`; the module is the single predicate that gates
  every DeepSeek-only capability.
- `minimalcode.provider.server_tools`: one normalized block shape
  (`kind`, `action`, `sources`, `page`, `error`, `signature`) across Chat,
  Responses, and Messages, plus the per-protocol replay of `read_link`.
- `ProviderReply.server_tools` and `ProviderReply.citations`, and a
  `ProviderReply.as_message()` that carries them into the transcript.
- `providers.<name>.server_tools` (`enabled`, `web_search`, `read_url`), and
  `available_tool_schemas(..., server_tools=...)`.
- `ToolRuntime(..., server_tools=...)`, and a `ToolRuntime.server_tools`
  attribute the owner refreshes when a switch changes.
- `WebRuntime.describe()` fields `web_search_mode` and `web_search_available`.
- HTTP surface: `POST /api/attach?name=`, `/api/detach`, `/api/ocr`,
  `/api/transcribe`, `/api/speech` for documents, OCR, and speech, plus the
  switch routes `/api/web-search` and `/api/safety`.
- Web page controls: 联网搜索, 内容安全, document attachments, OCR, recording, and
  answer playback.

## What 1.9.0 changed

- Web search defaults to the server-side tools. `deepseek` and
  `deepseek-anthropic` ship `server_tools.enabled: true` with `web_search` and
  `read_url` both on, and `web_tools.enabled: false`. While a server tool covers
  the same ground, the local `web_search` / `web_fetch` function schemas are not
  advertised; both names stay valid in `tools.allow` and in the read-only set, so
  an allowlist written for 1.8.x does not become a configuration error.
- A replayed local `web_search` / `web_fetch` call is refused by
  `ToolRuntime.dispatch` with a message naming the server-side tool and the two
  keys, so a restored session or an ignoring provider cannot bill both paths in
  one turn.
- An old `web_tools.enabled: true` configuration keeps working and is reported
  once at startup (`deepseek.migration_notice()`), pointing at the per-call price
  and `server_tools.enabled`; `--quiet` and `--json` stay silent.
- The composer's 联网 switch now drives `server_tools`, and the tool list is
  rebuilt when it changes. `set_server_tools()` still refuses to switch on for an
  endpoint that is not the DeepSeek API.
- Web upload bodies no longer share the 1 MiB JSON cap: documents are allowed
  100 MiB and audio 8 MiB, and an over-limit body closes the connection.

## What 1.9.0 fixed

- `GET /api/history` keeps server-tool blocks and citations after a reload, and
  they are filtered out of the replayed request body (Chat does it in
  `_chat_messages`).
- `_read_json` allowed only 1 MiB, so a document or a recording could not be
  uploaded at all; the upload routes use `_read_upload()` with their own limits
  and close the connection when one is exceeded.

## What 1.8.1 fixed

- The web page restores a finished turn's reasoning expanded, not collapsed:
  the blocks come back from `GET /api/history`, the title toggles them for the
  mouse and the keyboard alike, and the choice is remembered per browser.
- `/api/*` requests carrying another loopback origin are refused. `Origin` must
  match the `Host` header's hostname *and* port, so a page served by another
  local app can no longer drive a tool loop that runs commands in the workspace.
- Settings, session, and workspace changes take the same gate a starting turn
  takes, so one can no longer land between the "is a turn running?" check and
  the reset that follows it. A provider switch that cannot be built keeps the
  live provider, its clients, and its MCP servers, and rolls the reported
  provider/model back.
- `webui/folders.json` and `webui/thinking.json` serialize their
  load-modify-save cycles; both documents keep `version: 1`.
- A compaction rewrite keeps the session's `title` event, a failed title write
  keeps the previous title, queued attachments survive a failed message append,
  and a compaction cut never makes the history longer.

## What 1.8.0 added

- `minimalcode.webui` with `serve` and `create_server` in `__all__`.
  `WebRuntime`, `WebAgent`, and `browse_directories` live in
  `minimalcode.webui.runtime`, and a test that stubs the model client patches
  `minimalcode.webui.runtime.create_provider`.
- `--web`, `--web-host`, and `--web-port`. `--web` serves the page instead of
  the interactive loop and refuses a prompt, `--session`, or `--continue`.
- `SessionStore.delete`, which unlinks only files inside the `sessions/`
  directory and raises `ValueError` for any other path.
- `Agent._begin_round`, a no-op hook called before each model request;
  `WebAgent` overrides it to open a display block per round.
- HTTP surface: `GET /api/state`, `/api/history`, `/api/sessions`, and
  `/api/browse`; `POST /api/chat` (SSE), `/api/settings`, `/api/session`,
  `/api/session/delete`, `/api/session/folder`, `/api/folder`,
  `/api/folder/delete`, `/api/thinking`, `/api/workspace`, and `/api/new`.
- `webui/assets/*` in the package data, so the page ships inside the wheel.
- Sidebar and reasoning state live beside the transcript, not in it:
  `<home>/webui/folders.json` holds the folder index and
  `<home>/webui/thinking.json` holds display-only reasoning, so the JSONL a
  session writes keeps its 1.7.0 format. (1.9.0 adds one optional field: a Chat
  assistant message that carried tool calls keeps its `reasoning_content`, which
  readers that ignore unknown keys can skip.)

## What 1.8.0 changed

- `Agent` gained the `_begin_round` hook; every existing display hook keeps its
  behaviour, so terminal output is unchanged.
- A settings write, workspace switch, or conversation switch that arrives
  while a turn is running returns 409 instead of pulling the runtime out from
  under a running tool.
- The web settings panel writes only the keys the user changed
  (`provider`, `model`, and `providers.<name>.{protocol,model,api_key}`) and
  updates the live `Settings` mapping in place instead of reloading it, so
  command-line overrides survive a model switch.

## What 1.7.0 added

- `minimalcode.media` with `ProviderMediaClient`, `DOCUMENT_PURPOSES`,
  `OCR_PURPOSES`, `SPEECH_FORMATS`, and `VOICE_IDS` in `__all__`.
- Tools `ocr`, `transcribe`, and `speech`. `--read-only` keeps `ocr` and
  `transcribe` (they only read and upload) but not `speech`, which writes a
  file.
- `/attach <path> [purpose]`, `/listen <audio-path>`, `/say [text]`, and the
  non-interactive `--attach <path>`.
- `providers.<name>.media` (four endpoints plus size, page, character, voice,
  and format limits), `providers.<name>.session_title.enabled`,
  `providers.<name>.safety_check.level`, and the
  `providers.<name>.latest_reminder` flag.
- Session titles: a `title` event in the JSONL, `SessionStore.set_title`,
  `Session.title`, `ProviderReply.title`, and a title column in
  `minimalcode sessions`.
- `reminder.py` with `build_reminder`, `supports_reminder`, `weekday_name`,
  `PLATFORMS`, and `UNSUPPORTED_PROTOCOLS` in `__all__`, driven by the new
  `reminder` settings block.
- `minimalcode clawd [status|install|remove|test]` and the `integrations.clawd`
  block (`enabled`, `agent_id`, `runtime_file`, `timeout_seconds`).
- `web_tools.min_rerank_score` and `web_tools.default_need_content`.

## What 1.7.0 changed

- `web_search` sorts by `rerank_score` before de-duplicating, so the mirrors of
  one URL keep the best-scored copy instead of the first one seen;
  `need_content` falls back to `web_tools.default_need_content` when the model
  omits it.
- `Agent.__init__` accepts `clawd=`, and `Agent` reports session, prompt, tool,
  subagent, compaction, and turn events to it. Retries now reach both surfaces
  through the new `_provider_notice` hook instead of binding `notify` straight
  to `_activity`.
- Subagent children are started with `MINIMALCODE_NO_CLAWD=1`, so only the
  parent reports; the depth variable keeps its 1.6.0 name.
- A refusal (`refusal` or `content_filter`) ends the turn and is reported as an
  early stop, not as a normal answer that could be resumed.

## What 1.6.0 added

- `minimalcode.mcp` with `MCPClient`, `MCPManager`, `MCPServerConfig`,
  `MCPTool`, `MCPError`, `MCPTimeout`, `TOOL_PREFIX`, and
  `sanitize_tool_name` in `__all__`. Internals live in `protocol.py`,
  `transport.py`, `client.py`, and `manager.py`; import them from the submodule
  that defines them.
- `mcp` settings block with `servers` (stdio, streamable HTTP, legacy SSE) and
  per-server timeouts, environment, headers, cwd, tool filters, and read-only
  mode.
- Namespaced `mcp__<server>__<tool>` declarations in the same schema list as
  the built-in tools, `tools.allow` wildcards (`mcp__<server>`,
  `mcp__<server>__*`), and `--read-only` support for `readOnlyHint` tools.
- `minimalcode mcp` and `/mcp [refresh]`.
- An `mcp` object in `Agent.status()` / `/status` output.

## What 1.6.0 changed

- `ToolRuntime.dispatch` routes `mcp__` names to the MCP manager after the
  same `tools.allow` / `--read-only` check that gates built-in tools.
- `ToolRuntime._allowed_tool_names` is now an instance method (it has to see
  the discovered MCP tools); it was private before and still is.
- `available_tool_schemas` accepts an optional `mcp_schemas` keyword. The
  positional parameters and the return type are unchanged.

## What 1.5.4 changed

- The directory-option exemption names the options it accepts, so the `--`
  end-of-options marker no longer exempts a sensitive directory.
- Combined inline flags (`-ec`, `-xc`) are treated like `-c`, and a PowerShell
  `-EncodedCommand` payload is decoded and scanned (undecodable fails closed).
- A bare backslash escape is resolved for unquoted words (`cat \.env`), while
  quoted text stays a literal file name.
- `curl -X POST` is no longer read as `-x` (proxy) under `allowlist`, and a
  process launcher inside `python -c` counts as a network reach under `deny`.
- A local script named like a network subcommand (`npm run install`) is allowed.
- `edit` counts physical lines, `append_file` keeps a CRLF payload for a file
  with no line ending, and `write` reports the ending it actually wrote.
- The Responses parsers assemble one element id per tool call and surface
  reasoning deltas on the non-streaming SSE path.

## What 1.5.3 changed

- The sensitive-path gate inspects the value of a PowerShell `-Param:value` word
  instead of skipping the whole word as an option.
- Both shell scanners analyse the command once per quote-escape dialect
  (`\"` and `` `" ``) and union the findings, so an escaped quote can no longer
  swallow the rest of the line.
- Line continuations (`\`, `` ` ``, `^` before a newline) are joined before
  analysis.
- A missing entry in the network option table no longer ends the subcommand
  probe: `npm --loglevel verbose install x` is detected again.
- Audit redaction covers `https://<token>@host` userinfo and keyword names with
  suffixes such as `AWS_SECRET_ACCESS_KEY`.
- `grep` passes `--crlf`, decodes with `utf-8-sig`, applies
  `tools.max_file_bytes` to both engines, and refuses an explicitly named
  oversized file with a clear error.
- A PowerShell block comment no longer makes `powershell_heredoc_delimiter`
  report a bash heredoc.

## What 1.5.2 changed

Every change is a defect fix or an additive protocol:

- `protocol: "deepseek_web"` speaks the chat.deepseek.com web endpoint: the
  payload is the browser's, the reply is a JSON-patch SSE stream, and the
  `x-ds-pow-response` proof-of-work ticket is solved with DeepSeek's own wasm
  module through wasmtime.
- The session id is read from `biz_data.id` (the real shape; the nested
  `chat_session.id` still works), and the completion carries `stream: true` plus a
  `client_stream_id`, without which the server answers one non-SSE JSON body.
- The single-use PoW ticket no longer rides along on the next turn's handshake,
  and the optional cookie is attached before the handshakes instead of after them.
- A `Bearer ` prefix pasted into `DEEPSEEK_WEB_TOKEN` is stripped instead of
  being doubled, and `-m`/`/model` picks the requested `model_type` over the
  preset's `default`.
- Untyped stream fragments are shown as answer text rather than dropped, a
  `response/content` patch is counted as answer text, an ordinary JSON answer
  with a `name` field stays prose, and a tool call whose string arguments cannot
  be decoded asks the model to repair itself instead of passing raw text as
  `{"value": ...}`.
- Streamed text is decoded without rewriting commas inside string literals, and
  the wasm solver allocates each argument at exactly its own length: the module
  frees with that length, so a reused or rounded buffer makes the call trap.
- `_read_body` maps bare `OSError`/TLS failures to `ProviderError`, so a dropped
  TLS session surfaces with the proxy hint instead of a traceback.
- `web_search` joins the boolean keys that are placeholder-expanded and
  type-checked, and `config show` redacts an inline `cookie`.

## What 1.5.1 changed

- Quotes no longer hide a sensitive path: `type ".env"` and
  `Get-Content '.ssh/id_rsa'` are refused like their unquoted forms. A directory
  named by a long option (`minimalcode --home <dir>`) is not treated as a
  credential read, which is what spawned subagents rely on.
- The network gate now sees four more spellings: curl's attached
  `-xhost:port` proxy, the `\\?\UNC\host\share` path form, a
  `(New-Object Net.WebClient).DownloadString(...)` typed straight into the shell,
  and inline scripts run by `py -3 -c` or a versioned interpreter. Under
  `allowlist` those targets also join the host comparison.
- Audit records redact quoted `-b` / `-H` / `--header` values, so
  `recent_denials` is no longer a second plaintext copy of a cookie or token.
- A Chat tool call sent as "id once, arguments in unlabelled chunks" keeps all
  of its arguments, and a server that reuses one `index` for a second call no
  longer interleaves the two. Each connection attempt is bounded by the
  remaining `timeout_seconds` budget.
- `edit` reports at most 40 lines of an out-of-range file, `write` refuses an
  existing file above `tools.max_file_bytes` instead of raising `MemoryError`,
  `grep(path=<file>, glob=…)` returns the same result with and without
  `ripgrep`, and the timeout a `subagent` reports matches the 3600-second
  ceiling that is actually enforced.
- Piped stdio is UTF-8 (children get `PYTHONUTF8=1`), `thinking` in
  `settings.json` is case-insensitive, and a multi-line paste starting with `/`
  reaches the model instead of being dropped as an unknown command.

## What 1.5.0 changed

Every change is a defect fix, and most make the sandbox stricter in a case that
used to be silently wrong:

- A `shell` command string is now checked against the sensitive-file policy. An
  unquoted word naming `.env`, `~/.ssh/id_rsa`, `.git/config`, and the rest of
  the list is refused before the command runs, in every sandbox mode, including
  the default `sandbox.enabled: false` where `read` and `write` already refuse
  the same paths. A quoted inline command (`cmd /c "type .env"`,
  `pwsh -Command "Get-Content .env"`) is scanned recursively; quoted data
  (`git commit -m "document .env"`) is left alone.
- The sensitive-path list recognizes `.envrc`, `secrets.yaml`/`.yml`/`.toml`,
  `credentials.yaml`/`.yml`/`.toml`, and `.git/config`. `secrets.py` and
  `credentials.py` stay readable, and the search exclusion globs list the new
  names individually so a source file is not hidden from `grep` either.
- `network_policy: allowlist` now isolates the network on the namespace and
  container backends (`bwrap` `/ `firejail` / `sandbox-exec` / `docker`) exactly
  as `deny` does. Treating it as `allow` gave the backend process unrestricted
  egress and left the string gate as the only control.
- A `data:` payload split across several SSE lines is reassembled before
  parsing, for the Chat, Responses, and Anthropic parsers. Streams that put one
  complete payload per `data:` line with no blank separator keep working.
- A Chat server that omits `index` and interleaves two tool calls now matches
  each fragment by call id, so both calls keep their arguments; an object-form
  `arguments` value replaces a partially received string instead of being
  ignored.
- Captured child output that is not valid UTF-8 is decoded with the active
  Windows console/OEM code page (then the locale encoding) instead of being
  turned into U+FFFD.

## What 1.4.3 changed

No public `__all__` name, CLI flag, configuration key, JSON output field, session
format, or import path changed; nothing was added or removed either. Every
change is a defect fix, and the observable differences only appear in cases
that used to be wrong:

- The network gate sees four spellings it used to miss entirely: `env -S` /
  `env --split-string` (the option's value is the command, and it was skipped as
  an ordinary option value), the `py` launcher and attached `-m` spelling of a
  `pip` install (`py -3 -m pip install`, `python -mpip install`), PowerShell's
  `(New-Object Net.WebClient).DownloadString/DownloadFile` inside an inline
  command, and `\\host\share` UNC paths, which reach SMB with no client name and
  no URL scheme. Under `allowlist` a UNC host is also compared against
  `allowed_hosts`.
- Audit records redact credentials attached to their flag (`-uadmin:pw`,
  `--user=admin:pw`, `mysql -phunter2`); `-p` is only masked when a value is
  attached, so `docker run -p 8080:80` stays readable.
- `write` keeps a file's UTF-8 BOM, matching what `edit` and `read` already did.
- A validator that cannot run (broken ruff configuration, timeout, missing tool)
  no longer counts as a new diagnostic, so it cannot roll back and delete a
  freshly written Python file; it is reported in `warnings` instead.
- A `glob` containing `/` is matched relative to the search root. `find` and
  `grep` used to return no results for it whenever `rg` was installed, while the
  Python fallback found the files.
- `{a,b}` expansion is capped, so a pathological pattern can no longer hang a
  search; and a match line is no longer split on a form feed, U+2028, or a lone
  CR, which silently dropped the tail of the match.
- Provider connection retries, including the `Retry-After` wait, now stay inside
  `timeout_seconds`.
- An Anthropic-compatible gateway that ends a stream with `data: [DONE]` instead
  of `message_stop` is treated as a clean finish once the stop reason arrived,
  so a completed answer and its tool calls are no longer dropped as incomplete.

## What 1.4.2 changed

No public `__all__` name, CLI flag, configuration key, JSON output field, session
format, or import path changed; nothing was added or removed either. Every
change is a defect fix, and the observable differences only appear in cases
that used to be wrong:

- The network gate inspects inline `sh -c` / `pwsh -Command` strings with their
  real command head, decodes every `-EncodedCommand` abbreviation, treats
  `npx`/`bunx` and `curl.cmd`/`wget.ps1` as network clients, and fails closed
  past the nesting budget. Quoted command names inside an ordinary inline
  command no longer trigger a false denial.
- A tool group larger than `tools.max_parallel` / `subagent.max_parallel` runs
  every call; a limit of 1 used to execute only the first one.
- `edit` keeps a UTF-8 BOM, rejects NUL bytes, and patches an unterminated last
  line with the file's own line ending.
- A session file whose last line lost its terminator gets one before the next
  append; a lone surrogate is escaped instead of failing the append; a
  `--session` directory outside the store keeps its permissions.
- A `shell.path` of `cmd.exe` is rejected instead of silently running nothing,
  and the `docker` backend refuses a PowerShell command rather than handing its
  syntax to `/bin/sh`.
- `/summary` writes through the tool policy, so `--read-only` and
  `tools.allow` now apply to it.

## What 1.4.1 changed

Additive: no public `__all__` name, CLI flag, configuration key, JSON output
field, or session format was removed, and no import path moved. New surfaces:

- `read_range` and `append_file`; both join `READ_ONLY_TOOLS`.
- `edit` accepts `start_line`, `end_line`, and `new_text`; `old_text` remains as
  the exact-text fallback.
- `read` results report the detected `line_ending`.

Behavior changes, all corrections:

- `edit` replaces a line range unless `old_text` is used, and rejects mixing the
  two modes.
- `write`, `edit`, and `append_file` roll back a Python write that introduces a
  `py_compile` error or a new `ruff` diagnostic.
- `settings.json` stores only the keys the user changed, so defaults added by a
  later release still apply.
- `--read-only` keeps `read_range` enabled.

## What 1.4.0 changed

Additive: no public `__all__` name, CLI flag, configuration key, JSON output
field, or session format was removed, and no import path moved. New surfaces:

- `--read-only`, plus the `tools.allow` and `tools.max_parallel` keys.
- Provider key `prompt_cache` for `anthropic_messages`.
- `ToolRuntime(read_only=...)`, and `available_tool_schemas(..., allowed=...)`.
- `/status` gains `read_only` and `tools`.

Behavior changes, all corrections:

- `read` on a non-UTF-8 range now returns lossy content plus a `warnings` entry
  instead of U+FFFD with no signal; a leading UTF-8 BOM is stripped.
- Adjacent read-only tool calls in one turn run concurrently; results keep
  request order.
- A compaction that would leave the session file more than twice the state it
  keeps rewrites the file to `meta` plus the compact event.

## What 1.3.2 changed

A defect-fix release: no public name, CLI flag, configuration key, JSON field,
session format, or tool schema was removed, and no import path moved.

Observable behavior changes, all corrections of a wrong result:

- `grep` / `find` hide every sensitive path. With ripgrep installed, the
  exclusion globs were narrower than the authoritative policy, so `.env-prod`,
  `KEY.PEM`, and `Secrets` came back from searches that `read` refused.
  Output lines are now re-checked against `SandboxRunner.is_allowed`, and both
  engines pass `--no-config` to ripgrep so `RIPGREP_CONFIG_PATH` cannot widen
  the file set or re-enable following symlinks.
- Glob matching now follows ripgrep in both engines: `*` does not cross `/`
  (`find("src/*.py")` no longer returns `src/deep/nested.py`) and matching is
  case-sensitive on Windows (`A.PY` no longer matches `*.py`).
- `write` rejects content containing a NUL byte instead of creating a file that
  `read` classifies as binary.
- Resuming a session whose recorded provider is not in `settings.json` is an
  error. It used to fall back to the default provider, sending a history
  recorded for one wire protocol to another.
- On Windows the WSL launcher (`C:\Windows\System32\bash.exe`) is no longer
  selected as the native shell.
- Compaction and `/summary` requests are counted in `usage` / `session_usage`
  and in the `[usage]` line.

The remaining fixes only change the outcome of failing cases: non-finite
`usage` numbers and a non-finite `Retry-After` no longer escape as
`OverflowError` / `ValueError`, an SSE body starting with a BOM keeps its first
event, a non-streaming Responses request answered with SSE keeps its text and
tool calls, a reused tool-call `index` starts a new call, an endpoint with a
query string keeps it, non-streaming bodies respect `timeout_seconds`, a failed
session write no longer ends the REPL, `subagent` worker-thread exhaustion is a
tool error, a session ID from another workspace resolves, an in-flight
truncated search result cannot masquerade as a match, a fully held reasoning
block resets its sanitizer, an isolated ESC no longer joins lines, and C1
control sequences are consumed instead of printed.

## What 1.3.1 changed

A defect-fix release: no public name, CLI flag, configuration key, JSON field,
session format, or tool schema was removed, and no import path moved.

Observable behavior changes, both corrections of a wrong result:

- A closed stdout reader (`minimalcode ... | head`) exits `0`. On Windows the
  broken pipe surfaces as `OSError: EINVAL`, which used to be reported as
  `error: [Errno 22] Invalid argument` with exit code `2`; the shutdown flush
  then failed again and replaced the status with `120`.
- `minimalcode --home DIR <command>` runs the management command. It used to
  send the command word to the model as a prompt, which cost a request and could
  execute tools.

The remaining fixes only change the outcome of failing cases: non-string
`role`/`type` values in provider payloads and session files are skipped instead
of raising, `redacted_thinking` in a non-streaming Anthropic reply no longer
breaks the turn, compaction cannot re-summarize its own summary, the Python
`grep` fallback matches line content without the terminator and reports
`truncated` only past the limit, `**/` globs match zero directories, quoted
command operators are not treated as separators, `busybox`/`toybox` wrappers and
wrapped commands inside `sh -c` are detected, `web_tools.trust_env` /
`vision.trust_env` honour `${ENV}` expansion, and a rate limit without retry time
reports the HTTP status instead of `None`.

## What 1.3.0 changed

No public name, CLI flag, configuration key, JSON field, session format, or tool
schema was removed. Additions: interactive clipboard image paste (empty Enter
reads the clipboard image and routes it through the provider `vision` block),
the `minimalcode.clipboard` module, and the `ClipboardError` exception type.

Observable behavior changes for an existing installation:

- A provider, web, or vision request answered with a 3xx now fails with an
  error instead of following the redirect. Following a 307/308 replayed the
  whole request body, and `x-api-key` plus custom credential headers survived a
  cross-origin hop.
- Files created by `write` use the process umask instead of a fixed `0600`.
- `minimalcode config set-model` also rewrites the active provider's `model`,
  so the command changes the model that is actually sent.
- Resuming a session restores the provider and model recorded in it; explicit
  `--provider` / `--model` still win.
- An empty Chat reply is stored with `content: ""` instead of `null`, and null
  history from older sessions is repaired at startup.
- `requires-python` is now `>=3.11,<3.14`, matching the tested matrix.

## What 1.2.0 changed

No public name, CLI flag, configuration key, JSON field, session format, or tool
schema was removed. Additions only:

- A third wire protocol, `anthropic_messages`, alongside `openai_chat` and
  `openai_responses`. It is selected per provider, so an existing file that uses
  the other two is unaffected.
- The `--anthropic-env` flag, which synthesizes a provider from `ANTHROPIC_*` /
  `CLAUDE_CODE_*` for one run without touching `settings.json`. It is mutually
  exclusive with `--provider`.
- The interactive `/model [provider/model]` command, which switches the active
  provider and model for the current session only. `settings.json` is not
  rewritten, so the next run starts from the configured default again.
- Provider presets in `defaults.json` for 33 hosted vendors plus `ollama`,
  `lmstudio`, and `vllm`. Presets merge under existing settings, so a provider a
  user already defined keeps the keys it sets.

The only observable behavior change for an unchanged settings file is the
provider listing growing: `config show` and the `/model` listing now include
`deepseek-anthropic` and the new presets. `--json` output, exit codes, session
files, and the four package `__all__` surfaces are unchanged.

## What 1.1.0 changed

No public name, CLI flag, configuration key, JSON field, session format, or tool
schema changed. Two behavior additions: repository instructions are re-read at the
start of every run instead of being cached per process, and the interactive
`/summary` command writes a marked summary block into the workspace `AGENTS.md`.

## What changed in 0.7.0

The package split temporarily kept the pre-split module-level names as warning
shims during development. They were removed before the 0.7.0 release, so the
shipped package exposes only the names in each `__all__`:

- The four package facades only re-export their `__all__` names. Looking up any
  other pre-split name raises `AttributeError`; there is no `__getattr__`
  fallback and no `DeprecationWarning`.
- Private helpers are imported from the submodule that defines them.
- `unittest.mock.patch` must target the module whose global is looked up at call
  time. A patch on a facade name no longer reaches the implementation.

CLI flags, configuration keys, session files, and tool behavior are unchanged.

## Import migration

| Removed facade name | Import from |
|---|---|
| `minimalcode.tools.IGNORED_DIRECTORIES` | `minimalcode.tools.search` |
| `minimalcode.tools.IGNORED_GLOBS` | `minimalcode.tools.search` |
| `minimalcode.tools.Path` | `pathlib` |
| `minimalcode.tools.shutil` | `shutil` |
| `minimalcode.tools.run_shell` | `minimalcode.shell` |
| `minimalcode.tools._inline_python_grep` | `minimalcode.tools.search.inline_python_grep` |
| `minimalcode.tools._parse_python_grep` | `minimalcode.tools.search._parse_python_grep` |
| `minimalcode.tools._run_bounded_command` | `minimalcode.tools.search.run_bounded_command` |
| `minimalcode.tools._run_python_grep` | `minimalcode.tools.search.run_python_grep` |
| `minimalcode.tools._smart_case_ignore` | `minimalcode.tools.search.smart_case_ignore` |
| `minimalcode.sandbox.shutil` | `minimalcode.sandbox.backends.shutil` |
| `minimalcode.sandbox._Capture` | `minimalcode.sandbox.execution._Capture` |
| `minimalcode.sandbox._child_env` | `minimalcode.sandbox.execution._child_env` |
| `minimalcode.sandbox._decode_output` | `minimalcode.sandbox.execution._decode_output` |
| `minimalcode.sandbox._execute` | `minimalcode.sandbox.execution._execute` |
| `minimalcode.sandbox._finish_capture` | `minimalcode.sandbox.execution._finish_capture` |
| `minimalcode.sandbox._join_readers` | `minimalcode.sandbox.execution._join_readers` |
| `minimalcode.sandbox._posix_limits` | `minimalcode.sandbox.execution._posix_limits` |
| `minimalcode.sandbox._pump` | `minimalcode.sandbox.execution._pump` |
| `minimalcode.sandbox._resource_limiter` | `minimalcode.sandbox.execution._resource_limiter` |
| `minimalcode.sandbox._set_limit` | `minimalcode.sandbox.execution._set_limit` |
| `minimalcode.sandbox._terminate_tree` | `minimalcode.sandbox.execution._terminate_tree` |
| `minimalcode.sandbox._auto_backend` | `minimalcode.sandbox.backends._auto_backend` |
| `minimalcode.sandbox._docker_user` | `minimalcode.sandbox.backends._docker_user` |
| `minimalcode.sandbox._host_allowed` | `minimalcode.sandbox.network.host_allowed` |
| `minimalcode.sandbox._is_within` | `minimalcode.sandbox.policy._is_within` |
| `minimalcode.sandbox._number` | `minimalcode.sandbox.policy._number` |
| `minimalcode.sandbox._string_tuple` | `minimalcode.sandbox.policy._string_tuple` |
| `minimalcode.provider.time` | `minimalcode.provider.transport.time` |
| `minimalcode.provider._connection_backoff` | `minimalcode.httpclient.connection_backoff` |
| `minimalcode.provider._content_text` | `minimalcode.provider.common.content_text` |
| `minimalcode.provider._decode_json_body` | `minimalcode.provider.common.decode_json_body` |
| `minimalcode.provider._is_event_stream` | `minimalcode.provider.common.is_event_stream` |
| `minimalcode.provider._normalize_usage` | `minimalcode.provider.common.normalize_usage` |
| `minimalcode.provider._stream_event_error` | `minimalcode.provider.common.stream_event_error` |
| `minimalcode.provider._tool_arguments` | `minimalcode.provider.common.tool_arguments` |
| `minimalcode.highlight._PALETTES` | `minimalcode.highlight.palette._PALETTES` |
| `minimalcode.highlight._supports_color` | `minimalcode.highlight.color._supports_color` |
| `minimalcode.highlight._enable_windows_ansi` | `minimalcode.highlight.color._enable_windows_ansi` |

## Patch-target migration

Patch the module that performs the lookup, not the facade:

| Old patch target | New patch target |
|---|---|
| `minimalcode.tools.shutil.which` | `minimalcode.tools.search_tools.shutil.which` |
| `minimalcode.tools._run_bounded_command` | `minimalcode.tools.search.run_bounded_command` |
| `minimalcode.tools.run_shell` | `minimalcode.tools.process.run_shell` |
| `minimalcode.tools.Path.expanduser` | `minimalcode.sandbox.runner.Path.expanduser` |
| `minimalcode.sandbox.shutil.which` | `minimalcode.sandbox.backends.shutil.which` |
| `minimalcode.provider.time.sleep` | `minimalcode.provider.transport.time.sleep` |
| `minimalcode.highlight._supports_color` | `minimalcode.highlight.color._supports_color` |

## Finding remaining uses

Facade access now fails early instead of warning, so the test suite is the
fastest detector:

```console
python -m unittest discover -s tests -v
python -m compileall -q minimalcode tests main.py
```

To audit a checkout that imports internals, search for the facade prefixes:

```console
rg -n "minimalcode\.(tools|sandbox|provider|highlight)\." .
```

## Policy

- No new compatibility shims are added for internal names. Rename imports in the
  same release that moves a helper.
- `__all__` is the contract; documenting a name there makes it part of the
  public API and keeps it stable across releases.
- Behavior changes and removals are recorded in `CHANGELOG.md`.

## See also

- [../CHANGELOG.md](../CHANGELOG.md): the same changes grouped by release, with
  the defects and their tests.
- [configuration.md](configuration.md): every key, default, and enum a
  `settings.json` can contain.
- [architecture.md](architecture.md): where each module lives and which one owns
  a given setting.
- [../README.md](../README.md): the user-facing introduction and the
  one-line-per-version upgrade table.
