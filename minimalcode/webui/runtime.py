"""State for the chat web UI: settings, workspace, and one streamed turn.

The browser is only a view. Every tool still runs through the same
``ToolRuntime`` the CLI uses, bound to the workspace the user picked here, so
the web UI cannot widen the sandbox, the tool allowlist, or the file boundary.
"""

from __future__ import annotations

import contextlib
import copy
import os
import string
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import __version__
from ..agent import Agent, AgentResult
from ..config import (
    ConfigError,
    Settings,
    provider_api_key,
    write_settings_document,
)
from ..errors import MinimalCodeError
from ..highlight import strip_ansi
from ..httpclient import is_loopback_url
from ..media import ProviderMediaClient
from ..provider import create_provider
from ..provider.catalog import (
    configured_provider_for_prefix,
    context_window_for_model,
    fetch_model_context,
    infer_provider_name,
    model_part,
)
from ..session import Session, SessionStore
from ..shell import detect_shell
from ..tools import ToolRuntime
from ..vision import ProviderVisionClient
from ..web import ProviderWebClient
from .library import FolderLibrary
from .thinking import ThinkingLog

# The wire formats a provider block may use. Kept in one place because the
# settings panel offers exactly these and the override is validated here.
PROTOCOLS = ("openai_chat", "openai_responses", "anthropic_messages", "deepseek_web")
AUTO_PROVIDER = "__auto__"
# Roles a browser transcript can render. `latest_reminder` is a per-turn
# DeepSeek extension and tool results belong to the tool loop, not the chat.
_VISIBLE_ROLES = {"user": "user", "assistant": "assistant"}

Emitter = Callable[[str, dict[str, Any]], None]


def _folder_index(settings: Settings) -> FolderLibrary:
    """Return the folder index the sidebar groups conversations by.

    The document sits in the config home beside the settings it is scoped to,
    so a project checkout never gains a web-UI bookkeeping file.
    """
    return FolderLibrary(settings)


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    """Merge ``extra`` into a settings mapping without touching ``base``."""
    result = dict(base)
    for key, value in extra.items():
        current = result.get(key)
        if isinstance(value, dict) and isinstance(current, dict):
            result[key] = _merge(current, value)
        else:
            result[key] = value
    return result


def _is_loopback_url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    return is_loopback_url(value)


def _valid_provider_name(name: str) -> bool:
    """True when a name is safe to use as a ``providers`` key.

    The rule lives in ``config`` so the CLI's ``add-provider`` and this page
    accept exactly the same names.
    """
    from ..config import valid_provider_name

    return valid_provider_name(name)


class Busy(RuntimeError):
    """A second turn was requested while one is still streaming."""


_BUSY = "a turn is still running; wait for it to finish"


def _mutating(method: Callable[..., Any]) -> Callable[..., Any]:
    """Refuse a runtime change while a turn is streaming.

    ``WebRuntime.chat`` takes the same gate before it acquires the turn lock, so
    the check below cannot be overtaken by a turn that starts right after it:
    either the turn already owns the lock and the change is refused, or the
    change owns the gate until it finishes and the turn waits.
    """

    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        if not self._mutate.acquire(blocking=False):
            raise Busy(_BUSY)
        try:
            if self._lock.locked():
                raise Busy(_BUSY)
            return method(self, *args, **kwargs)
        finally:
            self._mutate.release()

    wrapper.__name__ = getattr(method, "__name__", "wrapper")
    wrapper.__doc__ = method.__doc__
    return wrapper


def browse_directories(raw: str | None) -> dict[str, Any]:
    """List child directories so the browser can offer a folder picker.

    Only names and paths are returned: the picker must not become a way to read
    file contents from the web page.
    """
    text = (raw or "").strip()
    try:
        target = Path.home() if not text else Path(text).expanduser()
        resolved = target.resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise ConfigError(f"invalid folder: {text}") from exc
    if not resolved.is_dir():
        raise ConfigError(f"not a directory: {resolved}")
    entries: list[dict[str, str]] = []
    try:
        with os.scandir(resolved) as scanner:
            for entry in scanner:
                try:
                    if not entry.is_dir():
                        continue
                except OSError:
                    continue
                entries.append({"name": entry.name, "path": str(resolved / entry.name)})
    except OSError as exc:
        raise ConfigError(f"cannot list {resolved}: {exc}") from exc
    entries.sort(key=lambda item: item["name"].lower())
    parent = resolved.parent if resolved.parent != resolved else None
    payload: dict[str, Any] = {
        "path": str(resolved),
        "parent": str(parent) if parent is not None else None,
        "directories": entries,
    }
    if parent is None and os.name == "nt":
        # Sitting on a drive root leaves no parent to walk up to, so the picker
        # offers the other drives instead of a dead end.
        payload["roots"] = [
            f"{letter}:\\"
            for letter in string.ascii_uppercase
            if Path(f"{letter}:\\").is_dir()
        ]
    return payload


class WebAgent(Agent):
    """Agent that reports deltas as events instead of writing a terminal.

    ``stream_output=False`` disables the ANSI renderers; the overrides below
    are the whole display surface, so the browser gets plain text and no
    terminal escape sequence can reach it.
    """

    def __init__(self, *, emit: Emitter, **kwargs: Any) -> None:
        self._emit = emit
        self._round = 0
        # Reasoning blocks of this turn, in the order the page showed them. The
        # page rebuilds itself from ``/api/history`` after a reload, so they are
        # handed to ``ThinkingLog`` once the turn finishes.
        self.rounds: list[dict[str, Any]] = []
        self._reasoning: list[str] = []
        self._started = time.monotonic()
        super().__init__(stream_output=False, **kwargs)

    def _settle_reasoning(self) -> None:
        """Close the reasoning block that is open, if any."""
        text = "".join(self._reasoning)
        self._reasoning.clear()
        elapsed = time.monotonic() - self._started
        self._started = time.monotonic()
        if text.strip():
            self.rounds.append({"text": text, "seconds": max(1, round(elapsed))})

    def take_reasoning(self) -> list[dict[str, Any]]:
        """Return this turn's reasoning blocks and close the last open one."""
        self._settle_reasoning()
        rounds, self.rounds = self.rounds, []
        return rounds

    def _begin_round(self) -> None:
        """Open a new reasoning/answer/activity block for the page.

        The browser appends every delta to one transcript, so without this
        boundary three tool rounds would collapse into one reasoning block and
        one answer block instead of one group per model request.
        """
        self._settle_reasoning()
        self._round += 1
        self._emit("round", {"index": self._round})

    def _write_delta(self, text: str) -> None:
        # The answer starts, so this round's reasoning block is complete.
        self._settle_reasoning()
        # Same rule as the activity lines: a color sequence the provider echoed
        # out of a terminal belongs to the terminal, not to the page.
        text = strip_ansi(text) if text else ""
        if text:
            self._emit("delta", {"text": text})

    def _write_thinking(self, text: str) -> None:
        text = strip_ansi(text) if text else ""
        if text:
            self._reasoning.append(text)
            self._emit("thinking", {"text": text})

    def _activity(self, message: str) -> None:
        text = strip_ansi(str(message)).strip()
        if text:
            self._emit("activity", {"text": text})

    def _server_tool(self, block: dict[str, Any]) -> None:
        """Send one server-side search or read-link block to the page."""
        if isinstance(block, dict) and block.get("id"):
            self._emit("tool_block", block)

    def _provider_notice(self, message: str) -> None:
        text = strip_ansi(str(message)).strip()
        if text:
            self._emit("notice", {"text": text})


class WebRuntime:
    """One workspace, one conversation, and the settings the page may change."""

    def __init__(
        self,
        settings: Settings,
        workspace: Path,
        *,
        provider: str | None = None,
        model: str | None = None,
        thinking: str | None = None,
        read_only: bool = False,
        save_session: bool = True,
    ):
        self.settings = settings
        self.workspace = workspace.resolve()
        self.read_only = read_only
        self.save_session = save_session
        self.store = SessionStore(settings)
        # Folders are a view over the sidebar, not part of a transcript, so the
        # page's grouping never changes the file the CLI resumes from.
        self.library = _folder_index(settings)
        # Reasoning is display-only and never enters the JSONL transcript, so
        # the page needs its own record to reopen a 思考 block after a reload.
        self.reasoning = ThinkingLog(settings)
        providers = settings.data.get("providers")
        provider_was_given = provider is not None
        if provider is None and model:
            inferred = (
                infer_provider_name(model, providers)
                if isinstance(providers, dict)
                else None
            )
            if inferred is not None:
                provider = inferred
        self.provider_name = provider or str(settings.data.get("provider", ""))
        # An empty selection means "let the provider preset and the global
        # setting decide", which is what the CLI does without -m/--model.
        self.model = (
            model_part(model, providers)
            if (
                model
                and not provider_was_given
                and isinstance(providers, dict)
                and provider
            )
            else (model or "").strip()
        )
        self._agent: WebAgent | None = None
        self._session: Session | None = None
        # A session picked in the sidebar; adopted instead of a new one when the
        # agent is next built.
        self._resume: Session | None = None
        self._thinking = (thinking or "").strip()
        # The composer's 联网 switch: DeepSeek's server-side web tools are
        # declared only while it is on, so a turn never searches by surprise.
        self._web_search = False
        # "" follows the preset; "high" is the composer's 内容安全 switch.
        self._safety = ""
        # Documents queued for the next user message, mirrored from the agent so
        # the page can render the chips before (and after) the turn runs.
        self._attachments: list[dict[str, Any]] = []
        # The live provider and its media client, kept for the capability panel
        # and for uploads that happen before the first message.
        self._provider: Any = None
        self._media: ProviderMediaClient | None = None
        self._shell = detect_shell(settings.get("shell.path"))
        self._clients: list[Any] = []
        # ``_lock`` is held for the whole life of a turn. ``_mutate`` is the
        # gate that keeps a settings/session change from landing between the
        # "is a turn running?" check and the reset that follows it.
        self._lock = threading.Lock()
        self._mutate = threading.Lock()
        self._sink: Emitter | None = None

    # -- settings ---------------------------------------------------------

    def _providers(self) -> dict[str, Any]:
        table = self.settings.data.get("providers")
        return table if isinstance(table, dict) else {}

    def _provider_block(self, name: str) -> dict[str, Any]:
        block = self._providers().get(name)
        if not isinstance(block, dict):
            raise ConfigError(f"provider {name!r} is not defined")
        return block

    def _default_model(self) -> str:
        return str(self.settings.data.get("model", ""))

    def effective_model(self) -> str:
        """Return the model this runtime would ask for right now."""
        if self.model:
            return self.model
        try:
            preset = self._provider_block(self.provider_name).get("model")
        except ConfigError:
            preset = None
        if isinstance(preset, str) and preset.strip():
            return preset
        return self._default_model()

    @staticmethod
    def _context_window_from_block(block: Any) -> int | None:
        if not isinstance(block, dict):
            return None
        value = block.get("context_window")
        if isinstance(value, bool):
            return None
        try:
            window = int(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return window if window > 0 else None

    def current_context_window(self) -> int | None:
        """Return the window the live provider would use for this model."""
        provider = self._provider
        if provider is not None:
            try:
                window = int(getattr(provider, "context_window", 0))
            except (TypeError, ValueError, OverflowError):
                window = 0
            if window > 0:
                return window
        model = self.effective_model()
        try:
            block = self._provider_block(self.provider_name)
        except ConfigError:
            block = None
        configured = self._context_window_from_block(block)
        if self.settings.provider_has_override(self.provider_name, "context_window"):
            return configured
        if (
            isinstance(block, dict)
            and block.get("context_window_auto") is True
            and block.get("context_window_model") == model
        ):
            return configured
        local_endpoint = isinstance(block, dict) and _is_loopback_url(
            block.get("base_url")
        )
        inferred = (
            None
            if local_endpoint
            else context_window_for_model(model, provider=self.provider_name)
        )
        if inferred is not None:
            return inferred
        preset = self.settings.provider_preset_value(
            self.provider_name, "context_window"
        )
        return preset if isinstance(preset, int) else configured

    def _chat_config(self) -> dict[str, Any]:
        """Return the config of the provider that carries the chat request."""
        provider = self._provider
        config = getattr(provider, "config", None)
        if isinstance(config, dict):
            return config
        try:
            _, config = self.settings.provider_config(self.provider_name or None)
        except (ConfigError, ValueError):
            return {}
        return config

    def _feature_source(self) -> tuple[str, dict[str, Any]] | None:
        """Return the provider that supplies the DeepSeek-only features.

        A session may talk to another vendor while a DeepSeek key is configured:
        OCR, speech, and the standalone Search API are plain HTTP calls, so that
        block can still run them. The live provider wins when it is the DeepSeek
        API, which keeps a single-provider setup on its own credentials.
        """
        from ..deepseek import feature_source, is_deepseek_api

        provider = self._provider
        config = getattr(provider, "config", None)
        if isinstance(config, dict) and is_deepseek_api(config):
            return str(provider.name), config
        return feature_source(self.settings, self.provider_name or None)

    def capabilities(self) -> dict[str, Any]:
        """Return the DeepSeek-only features this runtime may use right now.

        A live provider already answered this at construction; before the first
        turn the same question is asked of the configured preset, so the composer
        can hide a switch it cannot honour instead of failing later. The chat
        provider and the feature provider are resolved separately: the former
        owns the request-side features, the latter the HTTP-call ones.
        """
        from ..deepseek import features as deepseek_features

        source = self._feature_source()
        return dict(
            deepseek_features(
                self._chat_config(),
                source=source[1] if source is not None else None,
                source_name=source[0] if source is not None else "",
            )
        )

    def describe(self) -> dict[str, Any]:
        """Return everything the settings panel and header need."""
        from ..deepseek import is_deepseek_api

        providers: list[dict[str, Any]] = []
        default_model = self._default_model()
        for name, block in self._providers().items():
            if not isinstance(block, dict):
                continue
            models: list[str] = []
            for candidate in (block.get("model"), default_model):
                if isinstance(candidate, str) and candidate and candidate not in models:
                    models.append(candidate)
            configured_window = self._context_window_from_block(block)
            explicit_window = self.settings.provider_has_override(
                name, "context_window"
            )
            generated_model = block.get("context_window_model")
            generated_window = (
                block.get("context_window_auto") is True
                and isinstance(generated_model, str)
                and generated_model == (block.get("model") or default_model)
            )
            if not explicit_window and not generated_window:
                preset_window = self.settings.provider_preset_value(
                    name, "context_window"
                )
                if isinstance(preset_window, int) and not isinstance(
                    preset_window, bool
                ):
                    configured_window = preset_window
            model_contexts: dict[str, int] = {}
            local_endpoint = _is_loopback_url(block.get("base_url"))
            for candidate in models:
                window = context_window_for_model(candidate, provider=name)
                use_configured = configured_window is not None and (
                    explicit_window
                    or (
                        block.get("context_window_auto") is True
                        and generated_model == candidate
                    )
                )
                if local_endpoint or use_configured or window is None:
                    window = configured_window
                if window is not None:
                    model_contexts[candidate] = window
            providers.append(
                {
                    "name": name,
                    "protocol": str(block.get("protocol", "openai_chat")),
                    "base_url": str(block.get("base_url", "")),
                    "models": models,
                    "context_window": self._context_window_from_block(block),
                    "model_contexts": model_contexts,
                    "has_api_key": provider_api_key(block) is not None,
                    "api_key_env": str(block.get("api_key_env") or ""),
                    "local": _is_loopback_url(block.get("base_url")),
                    # The page marks the options that can supply the DeepSeek
                    # feature set, so a custom endpoint is never mistaken for one.
                    "deepseek": is_deepseek_api(block),
                }
            )
        providers.sort(key=lambda item: item["name"])
        current = next(
            (item for item in providers if item["name"] == self.provider_name), None
        )
        session = self._session
        capability = self.capabilities()
        return {
            "version": __version__,
            "workspace": str(self.workspace),
            "provider": self.provider_name,
            "protocol": current["protocol"] if current else "",
            "model": self.effective_model(),
            "context_window": self.current_context_window(),
            "providers": providers,
            "protocols": list(PROTOCOLS),
            "read_only": self.read_only,
            "settings_path": str(self.settings.source),
            "busy": self._lock.locked(),
            "thinking": self._thinking != "none",
            # `deepseek.available` means a DeepSeek block exists somewhere in
            # the file; `deepseek.active` means the chat provider is that block.
            # Server tools, documents, safety, and titles need the second one.
            "deepseek": capability,
            "web_search": self._web_search,
            # Which code path a search would take: `server` means the model asks
            # DeepSeek to search on its servers, `local` means this process would
            # POST the per-request Search API, `off` means neither is configured.
            "web_search_mode": self._web_search_mode(capability),
            # Either path is enough to show the composer switch. Hiding it while
            # the standalone Search API is enabled left that configuration with
            # no way to turn web access on at all.
            "web_search_available": self._web_path(capability) != "off",
            # The review rides on the chat request, so a remembered "high" must
            # not look active after switching to a provider that cannot carry it.
            "safety": bool(capability.get("active"))
            and (self._safety or self._preset_safety()) == "high",
            "attachments": list(self._attachments),
            "session": (
                {"id": session.session_id, "title": session.title}
                if session is not None
                else None
            ),
        }

    def _web_path(self, capability: dict[str, Any] | None = None) -> str:
        """Return the path a search would take if the switch were on.

        ``server`` — the model asks DeepSeek's servers to search, which needs the
        chat provider to be the DeepSeek API; ``local`` — a turn would POST the
        standalone Search/Fetch API from here, which any configured DeepSeek
        block can do; ``off`` — neither is configured, so the switch could not do
        anything.
        """
        capability = self.capabilities() if capability is None else capability
        if capability.get("web_search"):
            return "server"
        if capability.get("search_api") or capability.get("fetch_api"):
            return "local"
        return "off"

    def _web_search_mode(self, capability: dict[str, Any] | None = None) -> str:
        """Return the web path this runtime would actually take.

        The switch is part of the answer: an off switch means no web access at
        all, whatever the provider could have done.
        """
        return self._web_path(capability) if self._web_search else "off"

    def _preset_safety(self) -> str:
        """Return the safety level the provider preset asks for."""
        provider = self._provider
        if provider is not None:
            return str(getattr(provider, "safety_level", "low"))
        try:
            _, config = self.settings.provider_config(self.provider_name or None)
        except (ConfigError, ValueError):
            return "low"
        block = config.get("safety_check")
        if isinstance(block, dict):
            return str(block.get("level") or "low")
        return "low"

    def sessions(self) -> list[dict[str, Any]]:
        """Past conversations recorded for this workspace, newest first."""
        rows: list[dict[str, Any]] = []
        workspace = os.path.normcase(str(self.workspace))
        filed = self.library.assignments(self.workspace)
        for row in self.store.list():
            recorded = str(row.get("workspace") or "")
            if not recorded or os.path.normcase(recorded) != workspace:
                continue
            rows.append(
                {
                    "id": row["session_id"],
                    "title": row["title"],
                    "created_at": row["created_at"],
                    "folder": filed.get(row["session_id"]),
                }
            )
        return rows

    def folders(self) -> list[dict[str, Any]]:
        """Folders the sidebar shows for this workspace, in creation order."""
        return self.library.folders(self.workspace)

    def library_state(self) -> dict[str, Any]:
        """Everything the sidebar needs to re-render after it changes."""
        return {
            "state": self.describe(),
            "sessions": self.sessions(),
            "folders": self.folders(),
        }

    @_mutating
    def open_session(self, identifier: object) -> dict[str, Any]:
        """Reopen a recorded conversation instead of starting a new one.

        Only a conversation this workspace lists can be adopted: the sidebar
        shows nothing else, and a transcript recorded in another folder would
        run its next tool call against the wrong working directory.
        """
        if not isinstance(identifier, str) or not identifier:
            raise ConfigError("session id is required")
        workspace = os.path.normcase(str(self.workspace))
        recorded = next(
            (
                row
                for row in self.store.list()
                if row["session_id"] == identifier
                and row.get("workspace")
                and os.path.normcase(str(row["workspace"])) == workspace
            ),
            None,
        )
        if recorded is None:
            raise ConfigError(f"unknown session: {identifier}")
        session = self.store.load(
            Path(str(recorded["path"])), default_workspace=self.workspace
        )
        self._reset()
        self._session = session
        self._resume = session
        provider = session.provider
        if provider and provider in self._providers():
            self.provider_name = provider
            self.model = session.model
        return self.describe()

    @_mutating
    def delete_session(self, identifier: object) -> dict[str, Any]:
        """Delete one recorded conversation from this workspace.

        The file is unlinked, so the conversation is gone for the CLI too; the
        page cannot delete anything it does not list.
        """
        if not isinstance(identifier, str) or not identifier:
            raise ConfigError("session id is required")
        if not any(row["id"] == identifier for row in self.sessions()):
            # The sidebar only lists this workspace, so nothing else is in reach.
            raise ConfigError(f"unknown session: {identifier}")
        workspace = os.path.normcase(str(self.workspace))
        recorded = next(
            (
                row
                for row in self.store.list()
                if row["session_id"] == identifier
                and row.get("workspace")
                and os.path.normcase(str(row["workspace"])) == workspace
            ),
            None,
        )
        if recorded is None:
            raise ConfigError(f"unknown session: {identifier}")
        self.store.delete(Path(str(recorded["path"])))
        self.library.forget(self.workspace, identifier)
        try:
            self.reasoning.forget(identifier)
        except (ConfigError, OSError, ValueError):
            pass
        current = self._session
        if current is not None and current.session_id == identifier:
            # The transcript is gone, so a live agent must not append to it.
            self._reset()
        return self.library_state()

    @_mutating
    def create_folder(self, name: object) -> dict[str, Any]:
        """Add a folder to the sidebar and report the id it was given."""
        folder = self.library.create(self.workspace, name)
        payload = self.library_state()
        payload["folder"] = folder
        return payload

    @_mutating
    def rename_folder(self, identifier: object, name: object) -> dict[str, Any]:
        self.library.rename(self.workspace, identifier, name)
        return self.library_state()

    @_mutating
    def delete_folder(self, identifier: object) -> dict[str, Any]:
        """Remove a folder; the conversations filed in it stay, unfiled."""
        self.library.delete(self.workspace, identifier)
        return self.library_state()

    @_mutating
    def assign_folder(self, identifier: object, folder: object) -> dict[str, Any]:
        """File a conversation into a folder, or back to uncategorized."""
        if not isinstance(identifier, str) or not identifier:
            raise ConfigError("session id is required")
        if folder is not None and not isinstance(folder, str):
            raise ConfigError("folder id must be a string or null")
        if not any(row["id"] == identifier for row in self.sessions()):
            raise ConfigError(f"unknown session: {identifier}")
        self.library.assign(self.workspace, identifier, folder or "")
        return self.library_state()

    @_mutating
    def set_thinking(self, enabled: object) -> dict[str, Any]:
        """Turn the composer's 深度思考 switch on or off."""
        if not isinstance(enabled, bool):
            raise ConfigError("thinking must be a boolean")
        previous = self._thinking
        self._thinking = "" if enabled else "none"
        try:
            self._reload_agent()
        except BaseException:
            self._thinking = previous
            raise
        return self.describe()

    def _apply_switches(self, provider: Any) -> None:
        """Push the composer's DeepSeek switches onto a live provider.

        The 联网 switch is the server-tool switch when the chat provider is the
        DeepSeek API: turning it on declares ``deepseek_web_search`` /
        ``deepseek_read_url`` for the next request, so the model searches inside
        the turn instead of this process paying the standalone Search/Fetch fee
        per call. Another vendor's endpoint would reject those declarations, so
        there the switch only drives the standalone client instead. The tool
        runtime is refreshed too, because it decides which schemas are advertised
        and refuses a replayed local ``web_search`` while a server tool covers it.
        """
        from ..deepseek import is_deepseek_api
        from ..deepseek import server_tools as preset_server_tools

        if not hasattr(provider, "set_server_tools"):
            # A stand-in provider (tests, a plugin) has no server tools, so the
            # switches stay inert instead of failing the turn.
            return
        deepseek = is_deepseek_api(provider.config)
        if not deepseek:
            # The review is a request field, so another endpoint cannot carry
            # it; a remembered "high" must not look active after a switch.
            self._safety = ""
        provider.set_server_tools(
            preset_server_tools(provider.config)
            if self._web_search and deepseek
            else ()
        )
        if self._safety and deepseek:
            provider.set_safety_level(self._safety)
        agent = self._agent
        # Only a live provider has an agent whose tool list this switch drives;
        # during `_build()` the new runtime gets its own `server_tools` from the
        # caller, and mutating the old agent there would leak a rejected change.
        if agent is not None and provider is agent.provider:
            agent.tools.server_tools = tuple(provider.server_tools)
            agent.refresh_tools()

    def _require_media(self, capability: str) -> ProviderMediaClient:
        """Return the media client, building the agent when it does not exist.

        The capability flag and the client have to agree: OCR and speech can be
        supplied by another configured DeepSeek block, while a document's
        ``file_id`` is attached to the chat request and needs the chat provider
        itself to be the DeepSeek API.
        """
        self._ensure_agent()
        client = self._media
        state = self.capabilities()
        if (
            client is None
            or not state.get(capability)
            or not getattr(client, f"{capability}_enabled", False)
        ):
            reason = state.get("active_reason") or state.get("reason")
            raise ConfigError(
                reason or f"{capability} is not available for this provider"
            )
        return client

    @_mutating
    def set_web_search(self, enabled: object) -> dict[str, Any]:
        """Turn the composer's 联网 switch on or off.

        The switch drives the server-side tools (see ``_apply_switches``), and
        ``_web_search`` is only the page's view of it; what actually reaches the
        request is decided by ``provider.server_tools``.

        A provider with the standalone Search/Fetch API enabled is just as valid
        a web path, so the guard asks ``_web_path`` instead of the server-tool
        flag alone: refusing here made the switch error out on a configuration
        that can search perfectly well.
        """
        if not isinstance(enabled, bool):
            raise ConfigError("web_search must be a boolean")
        capability = self.capabilities()
        if enabled and self._web_path(capability) == "off":
            raise ConfigError(
                capability.get("reason") or "web search is not available here"
            )
        previous = self._web_search
        self._web_search = enabled
        provider = self._provider
        if provider is not None:
            try:
                self._apply_switches(provider)
            except BaseException:
                self._web_search = previous
                with contextlib.suppress(Exception):
                    self._apply_switches(provider)
                raise
        return self.describe()

    @_mutating
    def set_safety(self, enabled: object) -> dict[str, Any]:
        """Turn the composer's 内容安全 switch on or off.

        The review rides on the chat request, so it needs the chat provider to be
        the DeepSeek API even when another block supplies the media features.
        """
        if not isinstance(enabled, bool):
            raise ConfigError("safety must be a boolean")
        capability = self.capabilities()
        if enabled and not capability.get("active"):
            raise ConfigError(
                capability.get("active_reason")
                or capability.get("reason")
                or "content safety is not available here"
            )
        previous = self._safety
        self._safety = "high" if enabled else "low"
        provider = self._provider
        if provider is not None:
            try:
                self._apply_switches(provider)
            except BaseException:
                self._safety = previous
                with contextlib.suppress(Exception):
                    self._apply_switches(provider)
                raise
        return self.describe()

    @_mutating
    def attach_document(
        self,
        filename: str,
        data: bytes,
        purpose: object = None,
    ) -> dict[str, Any]:
        """Upload and parse a document, queuing it for the next message."""
        client = self._require_media("documents")
        if purpose is not None and not isinstance(purpose, str):
            raise ConfigError("purpose must be a string")
        result = client.upload(filename, data, purpose)
        agent = self._agent
        if agent is not None:
            agent.pending_attachments.append(
                {
                    "file_id": result["file_id"],
                    "filename": result["filename"],
                    "purpose": result["purpose"],
                }
            )
            self._attachments = list(agent.pending_attachments)
        return {"attachments": list(self._attachments), "state": self.describe()}

    @_mutating
    def detach_document(self, file_id: object) -> dict[str, Any]:
        """Drop one queued document before the next message is sent."""
        if not isinstance(file_id, str) or not file_id:
            raise ConfigError("file id is required")
        agent = self._agent
        if agent is not None:
            agent.pending_attachments = [
                item
                for item in agent.pending_attachments
                if item.get("file_id") != file_id
            ]
            self._attachments = list(agent.pending_attachments)
        return {"attachments": list(self._attachments), "state": self.describe()}

    @_mutating
    def recognize_text(
        self, filename: str, data: bytes, purpose: object = None
    ) -> dict[str, Any]:
        """OCR one uploaded file; the text is inserted into the composer."""
        client = self._require_media("ocr")
        if purpose is not None and not isinstance(purpose, str):
            raise ConfigError("purpose must be a string")
        result = client.ocr(filename, data, purpose)
        return {
            "text": str(result.get("text") or ""),
            "pages": int(result.get("page_count") or 0),
            "truncated": bool(result.get("truncated")),
        }

    @_mutating
    def transcribe(self, filename: str, data: bytes) -> dict[str, Any]:
        """Transcribe one recorded clip (16-bit PCM WAV or Ogg Opus)."""
        client = self._require_media("asr")
        result = client.transcribe(filename, data)
        return {
            "text": str(result.get("text") or ""),
            "duration_ms": result.get("duration_ms"),
        }

    @_mutating
    def speak(self, text: object) -> dict[str, Any]:
        """Synthesize one answer as audio for the page's player."""
        client = self._require_media("tts")
        if not isinstance(text, str) or not text.strip():
            raise ConfigError("text is required")
        result = client.speech(text)
        audio = result.get("audio")
        if not isinstance(audio, (bytes, bytearray)) or not audio:
            raise ConfigError("speech synthesis returned no audio")
        return {"audio": bytes(audio), "format": result.get("format") or "wav"}

    def inspect_model(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Resolve a model without changing settings.

        The settings page calls this while the user edits the model field. The
        response names the inferred provider, a context window when known, and
        where that window came from. A remote lookup is best effort and bounded.
        """
        if not isinstance(payload, dict):
            raise ConfigError("model lookup payload must be an object")
        raw_model = payload.get("model")
        if not isinstance(raw_model, str) or not raw_model.strip():
            raise ConfigError("model is required")
        model = raw_model.strip()
        providers = self._providers()
        custom = bool(payload.get("custom"))
        auto = bool(payload.get("auto_provider"))
        requested = payload.get("provider")
        if custom:
            name = str(payload.get("name") or "custom")
            config: dict[str, Any] = {}
        else:
            auto_selection = (
                auto
                or requested is None
                or requested == ""
                or requested == AUTO_PROVIDER
            )
            if auto_selection:
                inferred = infer_provider_name(
                    model,
                    providers,
                    current=self.provider_name,
                )
                if inferred is None:
                    raise ConfigError("cannot infer a provider for this model")
                name = inferred
                if "/" in model:
                    prefix = model.split("/", 1)[0]
                    if configured_provider_for_prefix(prefix, providers):
                        model = model_part(model, providers)
            else:
                if not isinstance(requested, str) or requested not in providers:
                    raise ConfigError(f"unknown provider: {requested!r}")
                name = requested
            try:
                _, config = self.settings.provider_config(name)
            except ConfigError:
                block = self._providers().get(name)
                config = copy.deepcopy(block) if isinstance(block, dict) else {}

        protocol = payload.get("protocol")
        if protocol is not None:
            if not isinstance(protocol, str) or protocol not in PROTOCOLS:
                raise ConfigError(f"unsupported protocol: {protocol!r}")
            config["protocol"] = protocol
        base_url = payload.get("base_url")
        if base_url is not None:
            if not isinstance(base_url, str) or not base_url.strip():
                raise ConfigError("base_url must be a non-empty string")
            config["base_url"] = base_url.strip()
        api_key = payload.get("api_key")
        if api_key is not None:
            if not isinstance(api_key, str):
                raise ConfigError("api_key must be a string")
            if api_key.strip():
                config["api_key"] = api_key.strip()
        if not config.get("base_url"):
            raise ConfigError("a provider or base_url is required")

        configured_window = None
        if not custom and self.settings.provider_has_override(name, "context_window"):
            configured_window = self._context_window_from_block(config)
        local_endpoint = _is_loopback_url(config.get("base_url"))
        catalog_window = context_window_for_model(model, provider=name)
        window = configured_window or (None if local_endpoint else catalog_window)
        source = (
            "provider"
            if configured_window is not None
            else "catalog"
            if window is not None
            else ""
        )
        remote_attempted = False
        if window is None and payload.get("fetch_context", True):
            remote_attempted = True
            window = fetch_model_context(name, config, model)
            if window is not None:
                source = "remote"
        if window is None:
            if local_endpoint:
                window = self._context_window_from_block(config)
            else:
                window = catalog_window
            if window is not None:
                source = "provider"
        warning = ""
        if window is None and remote_attempted:
            warning = "供应商模型列表没有返回上下文窗口，将使用供应商默认值"
        return {
            "provider": name,
            "model": model,
            "context_window": window,
            "source": source,
            "warning": warning,
        }

    @_mutating
    def apply_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Persist the provider/format/model/API key chosen in the page.

        Only the keys that were sent are written, and they are written as a
        delta on top of the user's own settings file, so every other preset and
        every ``${VAR}`` placeholder stays live. Command-line overrides applied
        by this process (``--sandbox`` and friends) survive because the live
        settings mapping is updated instead of reloaded.

        ``custom: true`` defines a new endpoint instead of overriding one: the
        page sends a name and a base URL, and the block is validated by
        ``write_settings_document`` before the live mapping changes, so a typo is
        reported here rather than failing the next start.

        A provider that only exists in this process (``--anthropic-env``
        injects one into ``settings.data``) is never written: a block holding a
        model and nothing else would fail validation on the next start, and a
        pinned default provider would name something that file cannot define.
        """
        if not isinstance(payload, dict):
            raise ConfigError("settings payload must be an object")
        custom = bool(payload.get("custom"))
        name = payload.get("name") if custom else payload.get("provider")
        auto_provider = bool(payload.get("auto_provider")) or (
            not custom and name == AUTO_PROVIDER
        )
        model = payload.get("model")
        if model is not None:
            if not isinstance(model, str):
                raise ConfigError("model must be a string")
            model = model.strip()
        if custom:
            if not isinstance(name, str) or not name.strip():
                raise ConfigError("a custom API needs a name")
            name = name.strip()
            if not _valid_provider_name(name):
                raise ConfigError(
                    "provider names match [A-Za-z0-9][A-Za-z0-9._-]{0,31}"
                )
            if name in self._providers():
                raise ConfigError(f"provider {name!r} already exists")
        elif auto_provider:
            if not model:
                raise ConfigError("automatic provider selection needs a model")
            inferred = infer_provider_name(
                model,
                self._providers(),
                current=self.provider_name,
            )
            if inferred is None:
                raise ConfigError("cannot infer a provider for this model")
            name = inferred
            if "/" in model:
                prefix = model.split("/", 1)[0]
                if configured_provider_for_prefix(prefix, self._providers()):
                    model = model_part(model, self._providers())
        elif name is not None and (
            not isinstance(name, str) or name not in self._providers()
        ):
            raise ConfigError(f"unknown provider: {name!r}")
        protocol = payload.get("protocol")
        if protocol is not None and (
            not isinstance(protocol, str) or protocol not in PROTOCOLS
        ):
            raise ConfigError(f"unsupported protocol: {protocol!r}")
        api_key = payload.get("api_key")
        if api_key is not None:
            if not isinstance(api_key, str):
                raise ConfigError("api_key must be a string")
            api_key = api_key.strip()
        base_url = payload.get("base_url")
        if base_url is not None:
            if not isinstance(base_url, str):
                raise ConfigError("base_url must be a string")
            base_url = base_url.strip()
            if custom and not base_url:
                raise ConfigError("a custom API needs a base_url")
        if custom and not api_key and not _is_loopback_url(base_url):
            # A hosted endpoint without a credential can only fail on the first
            # turn; a local server is the one case that legitimately has none.
            raise ConfigError(
                "a custom API needs an API key; a local endpoint may omit it"
            )

        target = name or self.provider_name
        manual_context = payload.get("context_window")
        if manual_context is not None and (
            not isinstance(manual_context, int)
            or isinstance(manual_context, bool)
            or manual_context < 1
        ):
            raise ConfigError("context_window must be a positive integer")
        existing_block = self._providers().get(target)
        explicit_context = isinstance(existing_block, dict) and (
            self.settings.provider_has_override(target, "context_window")
        )
        lookup_base_url = (
            base_url
            if isinstance(base_url, str) and base_url
            else existing_block.get("base_url")
            if isinstance(existing_block, dict)
            else None
        )
        local_endpoint = _is_loopback_url(lookup_base_url)
        automatic_context = (
            context_window_for_model(model, provider=target)
            if model and not local_endpoint
            else None
        )
        if (
            automatic_context is None
            and manual_context is None
            and model
            and not explicit_context
            and payload.get("fetch_context")
        ):
            lookup_config = (
                copy.deepcopy(existing_block)
                if isinstance(existing_block, dict)
                else {}
            )
            if protocol:
                lookup_config["protocol"] = protocol
            if base_url:
                lookup_config["base_url"] = base_url
            if api_key:
                lookup_config["api_key"] = api_key
            if lookup_config.get("base_url"):
                automatic_context = fetch_model_context(target, lookup_config, model)

        block: dict[str, Any] = {}
        updates: dict[str, Any] = {}
        if name:
            updates["provider"] = name
        if model:
            updates["model"] = model
            block["model"] = model
        if protocol:
            block["protocol"] = protocol
        if api_key:
            block["api_key"] = api_key
        if base_url:
            block["base_url"] = base_url
        if manual_context is not None:
            block["context_window"] = manual_context
            block["context_window_auto"] = bool(payload.get("context_window_auto"))
            if model:
                block["context_window_model"] = model
        elif automatic_context is not None and not explicit_context:
            block["context_window"] = automatic_context
            block["context_window_auto"] = True
            block["context_window_model"] = model
        if custom:
            # A new endpoint must not inherit another protocol's request shape,
            # so the format is explicit even when the page sent the default.
            block.setdefault("protocol", "openai_chat")
            if not api_key:
                block["require_api_key"] = False
        if block:
            updates["providers"] = {target: block}
        persist = bool(block and (custom or self._persistable(target)))
        document = (
            _merge(dict(self.settings.raw or {}), updates)
            if persist
            else copy.deepcopy(self.settings.raw or {})
        )
        effective = _merge(self.settings.data, updates)
        candidate = Settings(
            data=effective,
            home=self.settings.home,
            source=self.settings.source,
            raw=document,
        )

        settings_before = self.settings
        provider_name_before = self.provider_name
        model_before = self.model
        provider_before = self._provider
        media_before = self._media
        safety_before = self._safety
        self.settings = candidate
        self.provider_name = name or provider_name_before
        self.model = model or model_before
        self._provider = None
        self._media = None
        try:
            provider, built_name, built_model, clients, tools = self._build()
            built_provider = self._provider
            built_media = self._media
            built_safety = self._safety
        except BaseException:
            # A rejected selection must leave both the file and the live
            # Settings object exactly as they were.
            self.settings = settings_before
            self.provider_name = provider_name_before
            self.model = model_before
            self._provider = provider_before
            self._media = media_before
            self._safety = safety_before
            raise

        self.settings = settings_before
        self.provider_name = provider_name_before
        self.model = model_before
        self._provider = provider_before
        self._media = media_before
        self._safety = safety_before

        def close_candidate() -> None:
            for client in clients:
                client.close()
            provider.close()
            manager = getattr(tools, "mcp", None)
            if manager is not None:
                manager.close()

        agent = self._agent
        old_provider = agent.provider if agent is not None else None
        old_tools = agent.tools if agent is not None else None
        old_clients = self._clients
        old_mcp = getattr(old_tools, "mcp", None) if old_tools is not None else None
        if agent is not None:
            try:
                agent.switch_runtime(provider, tools)
                self._apply_switches(provider)
            except BaseException:
                if agent.provider is provider:
                    agent.switch_runtime(old_provider, old_tools)
                close_candidate()
                self._safety = safety_before
                raise
        try:
            if persist:
                write_settings_document(document, settings_before.home)
        except BaseException:
            if agent is not None and agent.provider is provider:
                agent.switch_runtime(old_provider, old_tools)
            close_candidate()
            self._safety = safety_before
            raise

        settings_before.raw = document
        settings_before.data = effective
        self.provider_name, self.model = built_name, built_model
        self._safety = built_safety
        if agent is None:
            # The next request builds from the now-validated settings. These
            # clients were only needed to prove that selection can be built.
            close_candidate()
            return self.describe()

        self._provider = built_provider
        self._media = built_media
        self._clients = clients
        for client in old_clients:
            client.close()
        if old_provider is not None:
            old_provider.close()
        if old_mcp is not None:
            old_mcp.close()
        return self.describe()

    def _persistable(self, name: str) -> bool:
        """True when ``name`` is a provider this settings file can define.

        Bundled presets and providers the user already wrote into the file can
        gain an override; one injected in memory (``--anthropic-env``) cannot.
        """
        from ..config import DEFAULT_SETTINGS

        raw_providers = (self.settings.raw or {}).get("providers")
        if isinstance(raw_providers, dict) and name in raw_providers:
            return True
        return name in DEFAULT_SETTINGS.get("providers", {})

    @_mutating
    def set_workspace(self, raw: object) -> dict[str, Any]:
        """Point the agent at another local folder and start a new session."""
        if not isinstance(raw, str) or not raw.strip():
            raise ConfigError("workspace path is required")
        try:
            resolved = Path(raw).expanduser().resolve()
        except (OSError, RuntimeError, ValueError) as exc:
            raise ConfigError(f"invalid workspace: {raw}") from exc
        if not resolved.is_dir():
            raise ConfigError(f"workspace is not a directory: {resolved}")
        if resolved != self.workspace:
            self._reset()
            self.workspace = resolved
        return self.describe()

    @_mutating
    def new_session(self) -> dict[str, Any]:
        """Forget the conversation and start an empty one in this workspace."""
        self._reset()
        return self.describe()

    # -- conversation -----------------------------------------------------

    def history(self) -> dict[str, Any]:
        """Return the visible transcript of the current session.

        An assistant message carries the reasoning the page recorded for it, so
        a reload rebuilds the same 思考 blocks instead of dropping them.
        """
        session = self._session
        messages: list[dict[str, Any]] = []
        if session is not None:
            for message in session.messages:
                role = _VISIBLE_ROLES.get(str(message.get("role")))
                content = message.get("content")
                if role is None or not isinstance(content, str) or not content:
                    continue
                messages.append({"role": role, "content": content})
                if role == "assistant":
                    # Search/read-link cards and their citations are display
                    # only, but a reload must rebuild them from the transcript.
                    blocks = message.get("server_tools")
                    if isinstance(blocks, list) and blocks:
                        messages[-1]["server_tools"] = blocks
                    citations = message.get("citations")
                    if isinstance(citations, list) and citations:
                        messages[-1]["citations"] = citations
            try:
                recorded = self.reasoning.recall(session.session_id, messages)
            except (ConfigError, OSError, ValueError):
                recorded = {}
            for index, rounds in recorded.items():
                messages[index]["thinking"] = rounds
        return {
            "messages": messages,
            "session": (
                {"id": session.session_id, "title": session.title}
                if session is not None
                else None
            ),
        }

    def chat(self, message: str, emit: Emitter) -> None:
        """Run one turn and stream its events to ``emit``.

        The turn owns ``self._lock`` for its whole life, so settings and
        workspace changes are refused instead of pulling the runtime out from
        under a running tool. The ``_mutate`` gate is taken first and released
        immediately: a change already in flight finishes before the turn starts,
        and a change that starts after it sees the locked turn.
        """
        text = (message or "").strip()
        if not text:
            raise ValueError("message is empty")
        if not self._mutate.acquire(blocking=False):
            raise Busy("a turn is still running")
        try:
            started = self._lock.acquire(blocking=False)
        finally:
            self._mutate.release()
        if not started:
            raise Busy("a turn is still running")
        self._sink = emit
        try:
            agent = self._ensure_agent()
            # A turn that died while writing to a closed socket can leave blocks
            # behind; this turn must not inherit them.
            agent.take_reasoning()
            emit(
                "start",
                {
                    "provider": agent.provider.name,
                    "model": agent.provider.model,
                    "workspace": str(self.workspace),
                },
            )
            result = self._run_turn(agent, text, emit)
            reasoning = agent.take_reasoning()
            if result is not None:
                self._remember_reasoning(agent, result, reasoning)
                emit("done", self._done_payload(agent, result))
        finally:
            self._sink = None
            # The turn consumed (or kept) whatever was queued; the page renders
            # the chips from this mirror, so it has to follow the agent.
            if self._agent is not None:
                self._attachments = list(self._agent.pending_attachments)
            self._lock.release()

    def _remember_reasoning(
        self, agent: WebAgent, result: AgentResult, reasoning: list[dict[str, Any]]
    ) -> None:
        """Keep this turn's reasoning so a reload can still open it.

        The transcript stays provider-neutral, so this record lives beside it in
        the config home. Losing it must not fail a turn whose answer already
        reached the page.
        """
        session = agent.session
        if session.path is None:
            # ``--no-session`` keeps the transcript in memory only; the page
            # starts over after a reload, so there is nothing to restore.
            return
        try:
            self.reasoning.remember(session.session_id, result.text or "", reasoning)
        except (ConfigError, OSError, ValueError):
            return

    def _run_turn(
        self, agent: WebAgent, text: str, emit: Emitter
    ) -> AgentResult | None:
        try:
            return agent.run(text)
        except (MinimalCodeError, OSError, ValueError) as exc:
            emit("error", {"message": str(exc)})
        except Exception as exc:  # noqa: BLE001 - the page must show the failure
            emit("error", {"message": f"{type(exc).__name__}: {exc}"})
        return None

    def _done_payload(self, agent: WebAgent, result: AgentResult) -> dict[str, Any]:
        return {
            "text": result.text,
            "completed": result.completed,
            "turns": result.turns,
            "usage": result.run_usage,
            "usage_estimated": result.usage_estimated,
            "session": {
                "id": agent.session.session_id,
                "title": agent.session.title,
            },
        }

    # -- agent lifecycle --------------------------------------------------

    def _emit(self, event: str, data: dict[str, Any]) -> None:
        sink = self._sink
        if sink is not None:
            sink(event, data)

    def _build(self) -> tuple[Any, str, str, list[Any], ToolRuntime]:
        """Create a provider, its optional clients, and a tool runtime.

        The chat provider owns the model request; the DeepSeek feature set may
        come from another configured block (OCR, speech, the standalone Search
        API), so the media client is built from that block's credentials. Vision
        stays on the chat provider: it is the block that describes the image the
        user is about to send.
        """
        provider: Any = None
        clients: list[Any] = []
        tools: ToolRuntime | None = None
        try:
            provider, name, model = create_provider(
                self.settings,
                provider_name=self.provider_name or None,
                model=self.model or None,
                thinking=self._thinking or None,
            )
            source = self._feature_source()
            source_name, source_config = (
                source if source is not None else (name, provider.config)
            )
            # A provider that brought its own `web_tools` keeps them; otherwise
            # the DeepSeek block's standalone Search/Fetch API is the local path.
            web_config = (
                provider.config
                if isinstance(provider.config.get("web_tools"), dict)
                else source_config
            )
            web_client = ProviderWebClient(name, web_config)
            clients.append(web_client)
            vision_client = ProviderVisionClient(name, provider.config, model=model)
            clients.append(vision_client)
            media_client = ProviderMediaClient(source_name, source_config)
            clients.append(media_client)
            tools = ToolRuntime(
                self.settings,
                self.workspace,
                self._shell,
                web_client=web_client,
                vision_client=vision_client,
                media_client=media_client,
                server_tools=(),
                provider_name=name,
                model=model,
                thinking=provider.thinking,
                read_only=self.read_only,
            )
            # A composer switch turned on before the first turn has to reach the
            # provider that will carry it. The runtime then follows the provider,
            # so schemas and dispatch agree from the first request.
            self._apply_switches(provider)
            tools.server_tools = tuple(getattr(provider, "server_tools", ()))
            self._provider = provider
            self._media = media_client if media_client.enabled else None
            return provider, name, model, clients, tools
        except BaseException:
            if tools is not None:
                manager = getattr(tools, "mcp", None)
                if manager is not None:
                    manager.close()
            for client in clients:
                client.close()
            if provider is not None:
                provider.close()
            raise

    def _ensure_agent(self) -> WebAgent:
        if self._agent is not None:
            return self._agent
        if not self.workspace.is_dir():
            raise ConfigError(f"workspace is no longer a directory: {self.workspace}")
        safety_before = self._safety
        provider, name, model, clients, tools = self._build()
        resumed = self._resume
        try:
            if resumed is not None:
                session = resumed
                self._record_switch(session, name, model)
            else:
                save = (
                    bool(self.settings.get("session.save", True)) and self.save_session
                )
                session = self.store.create(
                    self.workspace, provider=name, model=model, save=save
                )
            # The runtime's own ``_emit`` dispatches to whichever socket is open
            # for the current turn, so one agent serves every request.
            agent = WebAgent(
                emit=self._emit,
                settings=self.settings,
                provider=provider,
                session=session,
                tool_runtime=tools,
                shell=self._shell,
            )
        except BaseException:
            # Building the transcript or agent can fail after the provider and
            # MCP servers are live. None of those handles belong to the runtime
            # yet, so close the complete candidate before propagating the error.
            self._resume = resumed
            self._provider = None
            self._media = None
            self._safety = safety_before
            for client in reversed(clients):
                client.close()
            manager = getattr(tools, "mcp", None)
            if manager is not None:
                manager.close()
            provider.close()
            raise
        self._resume = None
        self.provider_name, self.model = name, model
        self._agent = agent
        self._session = session
        self._clients = clients
        return agent

    @staticmethod
    def _record_switch(session: Session, provider: str, model: str) -> None:
        """Record the provider/model a reopened conversation now runs on."""
        if session.provider == provider and session.model == model:
            return
        session.provider, session.model = provider, model
        try:
            session.append_event({"type": "meta", "provider": provider, "model": model})
        except (OSError, TypeError, ValueError):
            pass

    def _reload_agent(self) -> None:
        """Rebuild provider and tools but keep the conversation.

        A model or format change is the web equivalent of `/model`: the
        transcript stays addressable, the provider sees it under its own
        protocol, and a session that already exists records the switch in its
        own meta event.

        Nothing is replaced until the new provider and tools exist: a selection
        that cannot be built leaves the running turn's provider, clients, and
        MCP servers untouched and still tracked for ``close``.
        """
        agent = self._agent
        if agent is None:
            return
        old_provider = agent.provider
        old_tools = agent.tools
        old_handle = self._provider
        old_media = self._media
        old_safety = self._safety
        old_clients = self._clients
        old_mcp = getattr(agent.tools, "mcp", None)
        provider, name, model, clients, tools = self._build()
        built_media = self._media
        try:
            agent.switch_runtime(provider, tools)
        except BaseException:
            if agent.provider is provider:
                agent.switch_runtime(old_provider, old_tools)
            self._provider = old_handle
            self._media = old_media
            self._safety = old_safety
            for client in reversed(clients):
                client.close()
            manager = getattr(tools, "mcp", None)
            if manager is not None:
                manager.close()
            provider.close()
            raise
        self.provider_name, self.model = name, model
        self._provider = provider
        self._media = built_media
        self._clients = clients
        for client in old_clients:
            client.close()
        old_provider.close()
        if old_mcp is not None:
            # The new runtime started its own servers; the old child processes
            # must not outlive the switch.
            old_mcp.close()

    def _reset(self) -> None:
        agent, self._agent = self._agent, None
        self._session = None
        self._resume = None
        clients, self._clients = self._clients, []
        # The queued uploads belong to the agent that was just dropped: their
        # `file_id`s are still valid, but nothing would attach them now.
        self._attachments = []
        provider = self._provider
        self._provider = None
        self._media = None
        mcp_manager = None
        if agent is not None:
            provider = agent.provider
            mcp_manager = getattr(agent.tools, "mcp", None)
            agent.close()
        for client in clients:
            client.close()
        if provider is not None:
            provider.close()
        if mcp_manager is not None:
            # A stdio MCP server is a child process; leaving it behind while the
            # browser moves to another folder would keep it alive.
            mcp_manager.close()

    def close(self) -> None:
        """Release the provider, its optional clients, and every MCP server."""
        self._reset()


__all__ = [
    "PROTOCOLS",
    "Busy",
    "WebAgent",
    "WebRuntime",
    "browse_directories",
]
