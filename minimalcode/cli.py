from __future__ import annotations

import argparse
import errno
import json
import math
import os
import stat
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import __version__
from .config import (
    APP_NAME,
    EFFORT_LEVELS,
    Settings,
    _unresolved_env,
    ensure_config,
    expand_env,
    file_settings,
    home_dir,
    load_settings,
    redact_config,
    save_settings,
    settings_path,
)
from .errors import ConfigError, MinimalCodeError
from .highlight import sanitize_terminal_text, style_activity_tag
from .sandbox import NETWORK_POLICIES, SANDBOX_BACKENDS
from .terminal_input import InputHistory

if TYPE_CHECKING:
    from .agent import Agent, AgentResult
    from .provider.anthropic_env import AnthropicEnvConfig
    from .session import Session, SessionStore


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="minimalcode",
        description="Fast, minimal terminal coding agent.",
    )
    parser.add_argument("prompt", nargs="*", help="Initial message")
    parser.add_argument("-p", "--print", dest="print_mode", action="store_true")
    parser.add_argument("--json", dest="json_output", action="store_true")
    parser.add_argument(
        "-c", "--continue", dest="continue_session", action="store_true"
    )
    parser.add_argument("--session", help="Session ID, partial ID, or JSONL path")
    parser.add_argument("--no-session", action="store_true")
    parser.add_argument("--provider", help="Provider name from settings")
    parser.add_argument(
        "--anthropic-env",
        action="store_true",
        help=(
            "Use the Anthropic Messages protocol configured by Claude Code style "
            "ANTHROPIC_* / CLAUDE_CODE_* environment variables without editing "
            "settings.json"
        ),
    )
    parser.add_argument("-m", "--model", help="Provider model ID")
    parser.add_argument(
        "--attach",
        action="append",
        default=None,
        metavar="PATH",
        help=(
            "Upload a document before the first turn and attach it to that "
            "user message; repeatable"
        ),
    )
    parser.add_argument(
        "--thinking",
        type=str.lower,
        choices=EFFORT_LEVELS,
        metavar="EFFORT",
        help=(
            f"Provider reasoning effort ({', '.join(EFFORT_LEVELS)}); "
            "'none' disables thinking"
        ),
    )
    parser.add_argument("--max-turns", type=int)
    parser.add_argument(
        "--read-only",
        action="store_true",
        help=(
            "Keep the read-only tools (read, read_range, grep, find, read_image, "
            "web_search, web_fetch, ocr, transcribe, and MCP tools the server "
            "marks read-only) and refuse every tool that can change the workspace"
        ),
    )
    parser.add_argument("--cwd", help="Workspace directory")
    parser.add_argument("--home", help="Config directory (default ~/.MinimalCode)")
    parser.add_argument(
        "--sandbox",
        dest="sandbox_enabled",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "Enable the sandbox execution layer (off by default). The workspace "
            "and sensitive-file boundary applies either way; any --sandbox-* "
            "option also enables it"
        ),
    )
    parser.add_argument(
        "--sandbox-backend",
        choices=SANDBOX_BACKENDS,
        help="Sandbox backend: auto, local, bwrap, firejail, sandbox-exec, docker",
    )
    parser.add_argument(
        "--sandbox-root",
        action="append",
        metavar="PATH",
        help="Extra writable/readable root (repeatable)",
    )
    parser.add_argument(
        "--sandbox-network",
        choices=NETWORK_POLICIES,
        help="Network policy: deny (default), allowlist, or allow",
    )
    parser.add_argument(
        "--sandbox-allow-host",
        action="append",
        metavar="HOST",
        help="Allowed host for --sandbox-network allowlist (repeatable)",
    )
    parser.add_argument(
        "--sandbox-timeout",
        type=float,
        metavar="SECONDS",
        help="Maximum runtime for one sandboxed command",
    )
    parser.add_argument(
        "--sandbox-max-output",
        type=int,
        metavar="CHARS",
        help="Maximum stdout/stderr returned for a sandboxed command",
    )
    parser.add_argument(
        "--sandbox-allow-sensitive",
        dest="sandbox_allow_sensitive",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Allow sandboxed tools to read and write credential-like files",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Hide tool activity and the token usage summary",
    )
    parser.add_argument(
        "--no-highlight",
        action="store_true",
        help="Show plain Markdown without terminal highlighting",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    return parser


_MANAGEMENT_COMMANDS = (
    "clawd",
    "config",
    "import-pi",
    "init",
    "mcp",
    "sandbox",
    "sessions",
    "shell",
)

# The wire formats a new provider may use. `config add-provider` validates here
# before the settings file does.
_PROTOCOLS = ("openai_chat", "openai_responses", "anthropic_messages")
_INTERACTIVE_COMMANDS = (
    "/attach",
    "/clear",
    "/compact",
    "/effort",
    "/exit",
    "/help",
    "/listen",
    "/mcp",
    "/model",
    "/new",
    "/quit",
    "/say",
    "/session",
    "/status",
    "/summary",
)


def _management_argv(argv: Sequence[str]) -> list[str] | None:
    """Reorder argv so a management command comes first, or return None.

    ``minimalcode --home DIR sessions`` means the same thing as
    ``minimalcode sessions --home DIR``. Reading the command word only from the
    first position sent the word "sessions" to the model instead: a paid turn
    that also ran tools, for what the user meant as a status read. Only
    ``--home`` is lifted because every management subcommand accepts it; any
    other leading option keeps the old behaviour of treating the words as a
    prompt.
    """
    prefix: list[str] = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--home" and index + 1 < len(argv):
            prefix.extend(argv[index : index + 2])
            index += 2
            continue
        if token.startswith("--home="):
            prefix.append(token)
            index += 1
            continue
        break
    if index >= len(argv) or argv[index] not in _MANAGEMENT_COMMANDS:
        return None
    return [argv[index], *prefix, *argv[index + 1 :]]


def _clawd_probe() -> int:
    """POST one probe event and report Clawd's verdict.

    The written preference file says nothing about what the running Clawd has
    loaded, so this is the only check that proves the reporting path works.
    """
    from .clawd import probe_state, registered_agent_id, runtime_path

    agent_id = registered_agent_id()
    if not agent_id:
        print(
            "not registered; exit Clawd, run `minimalcode clawd install`, "
            "then start Clawd again"
        )
        return 1
    status = probe_state(
        agent_id=agent_id,
        session_id="minimalcode-clawd-probe",
        cwd=Path.cwd(),
        runtime_file=runtime_path(),
    )
    if status is None:
        print(f"Clawd on Desk is not running ({runtime_path()})")
        return 1
    if status == 200:
        print(sanitize_terminal_text(f"accepted as {agent_id}"))
        return 0
    if status == 204:
        print(
            sanitize_terminal_text(
                f"Clawd rejected {agent_id}: unknown or disabled. Restart Clawd "
                "after install, and check Settings -> AI Coding Tools"
            )
        )
        return 1
    print(sanitize_terminal_text(f"unexpected status {status}"))
    return 1


def _management_command(argv: Sequence[str]) -> int | None:
    reordered = _management_argv(argv)
    if reordered is None:
        return None
    argv = reordered
    command = argv[0]
    if command == "init":
        parser = argparse.ArgumentParser(prog="minimalcode init")
        parser.add_argument("--force", action="store_true")
        parser.add_argument("--home")
        args = parser.parse_args(argv[1:])
        path = ensure_config(args.home, overwrite=args.force)
        print(sanitize_terminal_text(str(path)))
        return 0

    if command == "config":
        parser = argparse.ArgumentParser(prog="minimalcode config")
        parser.add_argument(
            "action",
            nargs="?",
            choices=(
                "show",
                "path",
                "init",
                "set-model",
                "set-provider",
                "add-provider",
            ),
            default="show",
        )
        parser.add_argument("value", nargs="?")
        parser.add_argument("--home")
        # `add-provider` defines a new endpoint once; it is then selectable with
        # --provider or /model.
        parser.add_argument("--base-url")
        parser.add_argument("--protocol", default="openai_chat")
        parser.add_argument("--model")
        parser.add_argument("--api-key-env")
        parser.add_argument("--api-key")
        parser.add_argument("--context-window", type=int)
        args = parser.parse_args(argv[1:])
        if args.action in {"show", "path", "init"} and args.value is not None:
            parser.error(f"unexpected argument: {args.value}")
        if args.action == "init":
            path = ensure_config(args.home)
            print(sanitize_terminal_text(str(path)))
            return 0
        if args.action == "path":
            print(sanitize_terminal_text(str(settings_path(args.home))))
            return 0
        settings = load_settings(args.home)
        if args.action == "set-model":
            if not args.value or not args.value.strip():
                raise ConfigError("model ID must not be empty")
            from .provider.catalog import (
                configured_provider_for_prefix,
                context_window_for_model,
                infer_provider_name,
                model_part,
            )

            model = args.value.strip()
            providers = settings.data.get("providers")
            if not isinstance(providers, dict):
                raise ConfigError("providers must be an object")
            current_provider = str(settings.data.get("provider"))
            target = infer_provider_name(
                model,
                providers,
                current=current_provider,
            )
            if target is None:
                target = current_provider
            if "/" in model:
                prefix = model.split("/", 1)[0]
                if configured_provider_for_prefix(prefix, providers):
                    model = model_part(model, providers)
            active = providers.get(target)
            if not isinstance(active, dict):
                raise ConfigError(f"provider {target!r} is not defined")
            settings.data["provider"] = target
            settings.data["model"] = model
            active["model"] = model
            updates: dict[str, Any] = {
                "provider": target,
                "model": model,
                "providers": {target: {"model": model}},
            }
            if args.context_window is not None:
                if args.context_window < 1:
                    raise ConfigError("--context-window must be a positive integer")
                active["context_window"] = args.context_window
                active["context_window_auto"] = False
                active["context_window_model"] = model
                provider_update = updates["providers"][target]
                provider_update["context_window"] = args.context_window
                provider_update["context_window_auto"] = False
                provider_update["context_window_model"] = model
            else:
                window = context_window_for_model(model, provider=target)
                if window is not None and not settings.provider_has_override(
                    target, "context_window"
                ):
                    active["context_window"] = window
                    active["context_window_auto"] = True
                    active["context_window_model"] = model
                    provider_update = updates["providers"][target]
                    provider_update["context_window"] = window
                    provider_update["context_window_auto"] = True
                    provider_update["context_window_model"] = model
            path = save_settings(settings, updates, args.home)
            print(sanitize_terminal_text(f"{path}: provider={target} model={model}"))
            return 0
        if args.action == "set-provider":
            if not args.value:
                raise ConfigError("provider name must not be empty")
            provider = args.value.strip()
            providers = settings.data["providers"]
            config = providers.get(provider)
            if not isinstance(config, dict):
                raise ConfigError(f"provider {provider!r} is not defined")
            settings.data["provider"] = provider
            updates = {"provider": provider}
            provider_model = config.get("model")
            if isinstance(provider_model, str) and provider_model.strip():
                settings.data["model"] = provider_model.strip()
                updates["model"] = provider_model.strip()
            else:
                print(
                    sanitize_terminal_text(
                        f"warning: provider {provider!r} has no default model; "
                        f"the current model {settings.data.get('model')!r} will "
                        "be used until you run `minimalcode config set-model`"
                    ),
                    file=sys.stderr,
                )
            path = save_settings(settings, updates, args.home)
            print(sanitize_terminal_text(f"{path}: provider={provider}"))
            return 0
        if args.action == "add-provider":
            from .config import valid_provider_name
            from .provider.catalog import context_window_for_model

            name = (args.value or "").strip()
            if not name:
                raise ConfigError("provider name must not be empty")
            if not valid_provider_name(name):
                raise ConfigError(
                    "provider names match [A-Za-z0-9][A-Za-z0-9._-]{0,31}"
                )
            if name in settings.data["providers"]:
                raise ConfigError(f"provider {name!r} already exists")
            if not args.base_url or not args.base_url.strip():
                raise ConfigError("--base-url is required")
            if args.protocol not in _PROTOCOLS:
                raise ConfigError(f"unsupported protocol: {args.protocol!r}")
            block: dict[str, Any] = {
                "protocol": args.protocol,
                "base_url": args.base_url.strip(),
            }
            model = (args.model or "").strip()
            if model:
                block["model"] = model
            if args.context_window is not None:
                if args.context_window < 1:
                    raise ConfigError("--context-window must be a positive integer")
                block["context_window"] = args.context_window
                block["context_window_auto"] = False
                # An empty model ID would fail validation as "not a string";
                # the window alone is a valid manual pin.
                if model:
                    block["context_window_model"] = model
            elif model:
                window = context_window_for_model(model, provider=name)
                if window is not None:
                    block["context_window"] = window
                    block["context_window_auto"] = True
                    block["context_window_model"] = model
            if args.api_key_env:
                block["api_key_env"] = args.api_key_env
            if args.api_key:
                block["api_key"] = args.api_key
            updates: dict[str, Any] = {"provider": name, "providers": {name: block}}
            if model:
                updates["model"] = model
            path = save_settings(settings, updates, args.home)
            print(sanitize_terminal_text(f"{path}: provider={name}"))
            return 0
        print(
            json.dumps(
                # Show the file the user would edit, with defaults merged but
                # `${VAR}` placeholders intact, instead of the runtime view.
                redact_config(file_settings(settings)),
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0

    if command == "clawd":
        from .clawd import (
            prefs_paths,
            prefs_version,
            read_endpoint,
            register_custom_application,
            registered_agent_id,
            runtime_path,
            unregister_custom_application,
        )

        parser = argparse.ArgumentParser(prog="minimalcode clawd")
        parser.add_argument(
            "action",
            nargs="?",
            choices=("status", "install", "remove", "test"),
            default="status",
        )
        parser.add_argument("--home")
        args = parser.parse_args(argv[1:])
        if args.action == "test":
            return _clawd_probe()
        if args.action == "install":
            if read_endpoint(runtime_path()) is not None:
                # Clawd keeps its preferences in memory and writes the whole
                # snapshot back when the pet is moved or a setting changes, so
                # a registration written while it runs can disappear before the
                # next start. Refusing beats reporting a success that vanishes.
                print(
                    "Clawd on Desk is running; exit it first, then run "
                    "`minimalcode clawd install` again",
                    file=sys.stderr,
                )
                return 1
            agent_id, written = register_custom_application()
            print(sanitize_terminal_text(f"registered {agent_id}"))
            if not written:
                print("already registered")
            else:
                # A missing preference file is created here, so a source
                # checkout can be prepared before its first start.
                print(
                    "start Clawd on Desk (installed build, or `npm start` in a "
                    "source checkout) to load the registration",
                    file=sys.stderr,
                )
            return 0
        if args.action == "remove":
            if read_endpoint(runtime_path()) is not None:
                print(
                    "Clawd on Desk is running; exit it first, then run "
                    "`minimalcode clawd remove` again",
                    file=sys.stderr,
                )
                return 1
            removed = unregister_custom_application()
            if removed is None:
                print("no registration found")
            else:
                print(sanitize_terminal_text(f"removed {removed}"))
            return 0
        endpoint = read_endpoint(runtime_path())
        status = "not running" if endpoint is None else f"running ({endpoint})"
        agent_id = registered_agent_id()
        registration = agent_id or "not registered (run: minimalcode clawd install)"
        version = prefs_version()
        rows = [
            f"status : {status}",
            f"agent  : {registration}",
            f"schema : {version if version is not None else 'unknown'}",
            f"runtime: {runtime_path()}",
        ]
        for path in prefs_paths():
            rows.append(f"file   : {path}")
        for row in rows:
            print(sanitize_terminal_text(row))
        return 0

    if command == "sessions":
        from .session import SessionStore

        parser = argparse.ArgumentParser(prog="minimalcode sessions")
        parser.add_argument("--home")
        args = parser.parse_args(argv[1:])
        settings = load_settings(args.home)
        rows = SessionStore(settings).list()
        for row in rows:
            line = (
                f"{row['created_at']}  {row['session_id'][:10]}  "
                f"{row['provider']}/{row['model']}  {row['workspace']}"
            )
            if row.get("title"):
                line = f"{line}  {row['title']}"
            print(sanitize_terminal_text(line))
        return 0

    if command == "shell":
        from .shell import detect_shell

        parser = argparse.ArgumentParser(prog="minimalcode shell")
        parser.add_argument("--home")
        args = parser.parse_args(argv[1:])
        settings = load_settings(args.home)
        shell = detect_shell(settings.get("shell.path"))
        print(sanitize_terminal_text(f"{shell.label}\t{shell.executable}"))
        return 0

    if command == "sandbox":
        from .sandbox import SandboxRunner, available_backends

        parser = argparse.ArgumentParser(prog="minimalcode sandbox")
        parser.add_argument("--home")
        parser.add_argument("--cwd", help="Workspace directory")
        args = parser.parse_args(argv[1:])
        settings = load_settings(args.home)
        workspace = _resolve_cwd(args.cwd)
        runner = SandboxRunner.from_settings(settings, workspace)
        payload = runner.summary()
        payload["available_backends"] = available_backends()
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    if command == "mcp":
        from .mcp import MCPManager
        from .sandbox import SandboxRunner

        parser = argparse.ArgumentParser(prog="minimalcode mcp")
        parser.add_argument("--home")
        parser.add_argument("--cwd", help="Workspace directory")
        args = parser.parse_args(argv[1:])
        settings = load_settings(args.home)
        workspace = _resolve_cwd(args.cwd)
        sandbox = SandboxRunner.from_settings(settings, workspace)
        manager = MCPManager.from_settings(settings, workspace, sandbox=sandbox)
        try:
            # Starting the servers is the point of this command: a server that
            # cannot start must be visible here before a paid model turn.
            manager.start()
            payload = manager.summary()
        finally:
            manager.close()
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    if command == "import-pi":
        from .importer import import_pi_settings

        parser = argparse.ArgumentParser(prog="minimalcode import-pi")
        parser.add_argument("--home", help="MinimalCode config directory")
        parser.add_argument("--pi-home", help="Pi agent config directory")
        # Copying credentials is opt-in: a migration command should not write a
        # second plaintext copy of an API key unless it is asked to.
        secrets = parser.add_mutually_exclusive_group()
        secrets.add_argument(
            "--secrets",
            dest="copy_secrets",
            action="store_true",
            help="Copy API keys from Pi into settings.json",
        )
        secrets.add_argument(
            "--no-secrets",
            dest="copy_secrets",
            action="store_false",
            help="Skip API keys and reference environment variables (default)",
        )
        parser.set_defaults(copy_secrets=False)
        parser.add_argument("--overwrite", action="store_true")
        args = parser.parse_args(argv[1:])
        result = import_pi_settings(
            destination_home=args.home or home_dir(),
            pi_home=args.pi_home,
            include_secrets=args.copy_secrets,
            overwrite=args.overwrite,
        )
        print(
            sanitize_terminal_text(
                f"imported {result.provider}/{result.model} into {result.settings_path}"
            )
        )
        if result.skipped:
            print(sanitize_terminal_text(f"skipped: {', '.join(result.skipped)}"))
        return 0
    return None


def _resolve_cwd(raw: str | None) -> Path:
    try:
        path = Path(raw).expanduser() if raw else Path.cwd()
        resolved = path.resolve()
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise ConfigError(f"invalid workspace: {raw}") from exc
    if not resolved.is_dir():
        raise ConfigError(f"workspace is not a directory: {resolved}")
    return resolved


def _sandbox_tuning_requested(args: argparse.Namespace) -> bool:
    """Return True when the CLI asked for sandbox behaviour, not just its state."""
    if args.sandbox_backend or args.sandbox_root or args.sandbox_network:
        return True
    if args.sandbox_allow_host:
        return True
    if args.sandbox_timeout is not None or args.sandbox_max_output is not None:
        return True
    return args.sandbox_allow_sensitive is not None


def _apply_sandbox_overrides(settings: Settings, args: argparse.Namespace) -> None:
    """Apply CLI sandbox flags on top of the loaded settings (in memory)."""
    sandbox = settings.data.setdefault("sandbox", {})
    if args.sandbox_enabled is not None:
        sandbox["enabled"] = args.sandbox_enabled
    elif _sandbox_tuning_requested(args):
        # The sandbox is off by default, so a flag that only tunes it would
        # otherwise be a silent no-op.
        sandbox["enabled"] = True
    if args.sandbox_backend is not None:
        sandbox["backend"] = args.sandbox_backend
    if args.sandbox_root:
        roots = list(sandbox.get("allowed_roots") or [])
        for root in args.sandbox_root:
            if root not in roots:
                roots.append(root)
        sandbox["allowed_roots"] = roots
    if args.sandbox_network is not None:
        sandbox["network_policy"] = args.sandbox_network
    if args.sandbox_allow_host:
        hosts = list(sandbox.get("allowed_hosts") or [])
        for host in args.sandbox_allow_host:
            cleaned = host.strip().lower()
            if cleaned and cleaned not in hosts:
                hosts.append(cleaned)
        sandbox["allowed_hosts"] = hosts
    if args.sandbox_timeout is not None:
        sandbox["timeout_seconds"] = args.sandbox_timeout
    if args.sandbox_max_output is not None:
        sandbox["max_output_chars"] = args.sandbox_max_output
    if args.sandbox_allow_sensitive is not None:
        sandbox["allow_sensitive_files"] = args.sandbox_allow_sensitive
    if sandbox.get("network_policy") == "allowlist" and not sandbox.get(
        "allowed_hosts"
    ):
        raise ConfigError(
            "--sandbox-network allowlist requires at least one "
            "--sandbox-allow-host (or sandbox.allowed_hosts)"
        )


def _apply_anthropic_env(
    settings: Settings, args: argparse.Namespace
) -> AnthropicEnvConfig:
    """Install the environment-derived provider in memory and return it.

    The settings file stays untouched: only this process's ``settings.data``
    gains the provider entry, so the next ordinary run behaves as before.
    """
    from .provider.anthropic_env import from_anthropic_env

    env_config = from_anthropic_env(model=args.model, thinking=args.thinking)
    settings.data.setdefault("providers", {})[env_config.provider] = env_config.config
    settings.data["provider"] = env_config.provider
    if env_config.compact_at is not None:
        settings.data.setdefault("context", {})["compact_at"] = env_config.compact_at
    return env_config


def _load_or_create_session(
    store: SessionStore,
    args: argparse.Namespace,
    settings: Settings,
    cwd: Path,
    provider: str,
    model: str,
) -> tuple[Session, Path]:
    if args.continue_session and args.session:
        raise ConfigError("--continue and --session cannot be used together")
    if args.no_session and (args.continue_session or args.session):
        raise ConfigError(
            "--no-session cannot be combined with --continue or --session"
        )
    if args.continue_session:
        session = store.latest(cwd)
        if session is None:
            raise FileNotFoundError(f"no saved session for {cwd}")
        if args.cwd:
            session.cwd = cwd
        return session, session.cwd
    if args.session:
        identifier = args.session.strip()
        if not identifier:
            raise ConfigError("--session must not be empty")
        session = store.resolve(identifier, cwd)
        if args.cwd:
            session.cwd = cwd
        return session, session.cwd
    save = bool(settings.get("session.save", True)) and not args.no_session
    return store.create(cwd, provider=provider, model=model, save=save), cwd


def _paste_shortcut() -> str:
    """Name the terminal's paste shortcut without assuming it is Ctrl+V."""
    if os.name == "nt":
        return "Ctrl+V"
    if sys.platform == "darwin":
        return "Cmd+V"
    return "Ctrl+Shift+V"


def _warn_web_routing(
    config: dict[str, Any],
    *,
    quiet: bool = False,
    stream: Any = None,
) -> None:
    """Print one startup line when an agent is on the chatbot web path.

    MinimalCode runs a client tool loop, so the standalone Search/Fetch API is
    the working web path. A settings file that enables only DeepSeek's
    conversation server tools gets one actionable notice. Machine-readable
    output stays clean.
    """
    if quiet:
        return
    from .deepseek import migration_notice

    notice = migration_notice(config)
    if not notice:
        return
    print(
        sanitize_terminal_text(notice),
        file=sys.stderr if stream is None else stream,
        flush=True,
    )


def _print_banner(
    provider: str,
    model: str,
    shell_label: str,
    effort: str,
    cwd: Path,
    session: Session,
    *,
    vision_enabled: bool = False,
    read_only: bool = False,
) -> None:
    print(
        sanitize_terminal_text(
            f"{APP_NAME} {__version__} | {provider}/{model} | {shell_label}"
            f" | effort {effort}"
        )
    )
    print(f"cwd: {sanitize_terminal_text(str(cwd))}")
    if session.path:
        print(f"session: {sanitize_terminal_text(str(session.path))}")
    if read_only:
        print("read-only: write, edit, shell, and subagent are disabled")
    print(
        "Type /help for commands. Tab completes, Up/Down recalls history; "
        "end a line with \\ to continue, or paste text."
    )
    if vision_enabled:
        print(f"Paste an image with {_paste_shortcut()}, then press Enter.")


def _ensure_newline(result: AgentResult) -> None:
    if result.text and not result.text.endswith("\n"):
        print()


def _format_usage(usage: dict[str, int], *, estimated: bool = False) -> str:
    prompt = int(usage.get("prompt_tokens", 0) or 0)
    completion = int(usage.get("completion_tokens", 0) or 0)
    total = int(usage.get("total_tokens", 0) or 0) or prompt + completion
    if not (prompt or completion or total):
        return ""
    parts = [
        f"{prompt:,} prompt",
        f"{completion:,} completion",
        f"{total:,} total",
    ]
    cached = int(usage.get("cached_tokens", 0) or 0)
    reasoning = int(usage.get("reasoning_tokens", 0) or 0)

    if cached:
        hit_rate = cached / prompt if prompt else 0.0
        parts.append(f"{cached:,} cached")
        parts.append(f"{hit_rate:.2%} hit rate")

    if reasoning:
        parts.append(f"{reasoning:,} reasoning")

    line = "[usage] " + " | ".join(parts)
    if estimated:
        # Say so instead of presenting a character-count guess as billed usage.
        line += " (estimated)"
    return line


def _print_usage(result: AgentResult) -> None:
    # The summary goes to stderr so piped stdout still contains only the answer.
    usage = getattr(result, "run_usage", None)
    if usage is None:
        usage = getattr(result, "usage", None)
    if not usage:
        return
    line = _format_usage(
        usage, estimated=bool(getattr(result, "usage_estimated", False))
    )
    # Generation speed is completion tokens over model request time; without a
    # measured duration (or without completion tokens) there is nothing honest
    # to report.
    speed = float(getattr(result, "tokens_per_second", 0.0) or 0.0)
    if speed > 0:
        line += f" | {speed:.1f} tok/s"
    if line:
        print(style_activity_tag(line, sys.stderr), file=sys.stderr)
        sys.stderr.flush()


def _handle_effort(agent: Agent, text: str) -> None:
    parts = text.split()
    if len(parts) > 2:
        print(f"usage: /effort [{'|'.join(EFFORT_LEVELS)}]", file=sys.stderr)
        return
    if len(parts) == 1:
        print(
            f"effort: {agent.provider.thinking} (available: {', '.join(EFFORT_LEVELS)})"
        )
        return
    requested = parts[1].lower()
    if requested not in EFFORT_LEVELS:
        print(
            f"unknown effort: {sanitize_terminal_text(parts[1])} "
            f"(choose from {', '.join(EFFORT_LEVELS)})",
            file=sys.stderr,
        )
        return
    agent.provider.thinking = requested
    tools = getattr(agent, "tools", None)
    if tools is not None and hasattr(tools, "thinking"):
        tools.thinking = requested
    print(f"effort: {requested}")


def _provider_credential(config: dict[str, object]) -> tuple[str, bool]:
    """Describe a provider key without printing its value and say if it is usable."""
    expanded = expand_env(config)
    unresolved = _unresolved_env(expanded)
    if unresolved is not None:
        return f"unresolved {unresolved}", False
    if expanded.get("api_key"):
        return "inline key (set)", True
    headers = expanded.get("headers")
    if isinstance(headers, dict):
        names = {str(name).lower() for name in headers}
        if "authorization" in names or "x-api-key" in names:
            return "header credential (set)", True
    env_name = expanded.get("api_key_env")
    require_key = expanded.get("require_api_key", True)
    if isinstance(require_key, str):
        require_key = require_key.strip().lower() not in {"0", "false", "no", "off"}
    if isinstance(env_name, str) and env_name:
        if os.environ.get(env_name):
            return f"{env_name} (set)", True
        if require_key is False:
            return f"{env_name} (not required)", True
        return f"{env_name} (missing)", False
    if require_key is False:
        return "no key required", True
    return "no key", False


def _print_models(agent: Agent, settings: Settings) -> None:
    print(
        "model: "
        f"{sanitize_terminal_text(str(agent.provider.name))}/"
        f"{sanitize_terminal_text(str(agent.provider.model))}"
    )
    providers = settings.data.get("providers", {})
    detected: list[tuple[str, str, str]] = []
    for name in sorted(providers):
        config = providers[name]
        if not isinstance(config, dict):
            continue
        credential, available = _provider_credential(config)
        if not available:
            continue
        default_model = config.get("model")
        model_text = (
            str(default_model)
            if isinstance(default_model, str) and default_model.strip()
            else "-"
        )
        detected.append((str(name), model_text, credential))
    if detected:
        print(f"providers with detected credentials ({len(detected)}):")
        for name, model_text, credential in detected:
            print(
                "  "
                f"{sanitize_terminal_text(name)}  "
                f"{sanitize_terminal_text(model_text)}  "
                f"{sanitize_terminal_text(credential)}"
            )
    else:
        print("no provider credentials detected")
    print("use /model provider/model or /model <model> to switch")


def _feature_source(
    settings: Settings, name: str, config: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    """Return the block that supplies the DeepSeek-only feature set.

    The selected provider carries the chat request. OCR, speech, and the
    standalone Search API are plain HTTP calls, so another configured DeepSeek
    block can supply them: switching the chat provider to another vendor then
    keeps those tools instead of silently dropping them.
    """
    from .deepseek import feature_source

    return feature_source(settings, name) or (name, config)


def _switch_runtime(
    agent: Agent,
    settings: Settings,
    provider_name: str,
    model: str,
) -> tuple[str, str]:
    """Build and install a new provider without losing the session history."""
    from .media import ProviderMediaClient
    from .provider import create_provider
    from .tools import ToolRuntime
    from .vision import ProviderVisionClient
    from .web import ProviderWebClient, create_web_client

    provider, name, resolved_model = create_provider(
        settings,
        provider_name=provider_name,
        model=model,
        thinking=agent.provider.thinking,
    )
    web_client: ProviderWebClient | None = None
    vision_client: ProviderVisionClient | None = None
    media_client: ProviderMediaClient | None = None
    try:
        source_name, source_config = _feature_source(settings, name, provider.config)
        web_client, _web_route = create_web_client(settings, name, provider.config)
        vision_client = ProviderVisionClient(
            name, provider.config, model=resolved_model
        )
        media_client = ProviderMediaClient(source_name, source_config)
        tools = ToolRuntime(
            settings,
            agent.session.cwd,
            agent.shell,
            web_client=web_client,
            vision_client=vision_client,
            media_client=media_client,
            # The new provider declares its own server-side tools; the tool
            # runtime has to know, or a replayed local `web_search` would slip
            # past the dispatcher's refusal and bill the Search API twice.
            server_tools=getattr(provider, "server_tools", ()),
            provider_name=name,
            model=resolved_model,
            thinking=provider.thinking,
            read_only=getattr(agent.tools, "read_only", False),
            mcp_manager=getattr(agent.tools, "mcp", None),
        )
        old_provider = agent.provider
        old_tools = agent.tools
        agent.switch_runtime(provider, tools)
    except BaseException:
        if web_client is not None:
            web_client.close()
        if vision_client is not None:
            vision_client.close()
        if media_client is not None:
            media_client.close()
        provider.close()
        raise
    old_provider.close()
    for client in (
        old_tools.web_client,
        old_tools.vision_client,
        getattr(old_tools, "media_client", None),
    ):
        if client is not None:
            client.close()
    return name, resolved_model


def _handle_model(agent: Agent, settings: Settings, text: str) -> bool:
    parts = text.split()
    if len(parts) == 1:
        _print_models(agent, settings)
        return False
    if len(parts) != 2:
        print(
            "usage: /model [provider/model] (or /model <model>)",
            file=sys.stderr,
        )
        return False

    providers = settings.data.get("providers")
    if not isinstance(providers, dict):
        print("model switch failed: providers must be an object", file=sys.stderr)
        return False
    selector = parts[1].strip()
    provider_name, separator, model = selector.partition("/")
    provider_name = provider_name.strip()
    model = model.strip()
    from .provider.catalog import (
        configured_provider_for_prefix,
        infer_provider_name,
    )

    if separator and provider_name:
        aliased = configured_provider_for_prefix(provider_name, providers)
        if aliased is not None:
            provider_name = aliased
    if not separator and provider_name not in providers:
        inferred = infer_provider_name(
            provider_name,
            providers,
            current=agent.provider.name,
        )
        if inferred is None:
            print(
                f"model switch failed: cannot infer provider for "
                f"{sanitize_terminal_text(provider_name)}",
                file=sys.stderr,
            )
            return False
        provider_name, model, separator = inferred, provider_name, "/"
    elif not provider_name or (separator and not model):
        print(
            "usage: /model [provider/model] (or /model <model>)",
            file=sys.stderr,
        )
        return False

    config = providers.get(provider_name)
    if not isinstance(config, dict):
        available = ", ".join(sorted(providers))
        message = f"unknown provider: {sanitize_terminal_text(provider_name)}"
        if available:
            message += f" (available: {sanitize_terminal_text(available)})"
        print(message, file=sys.stderr)
        return False
    if not separator:
        try:
            _, resolved_config = settings.provider_config(provider_name)
        except ConfigError as exc:
            print(
                f"model switch failed: {sanitize_terminal_text(str(exc))}",
                file=sys.stderr,
            )
            return False
        default_model = resolved_config.get("model")
        if not isinstance(default_model, str) or not default_model.strip():
            print(
                f"provider {sanitize_terminal_text(provider_name)} has no default "
                f"model; use /model {sanitize_terminal_text(provider_name)}/<model>",
                file=sys.stderr,
            )
            return False
        model = default_model.strip()

    try:
        name, resolved_model = _switch_runtime(agent, settings, provider_name, model)
    except (MinimalCodeError, OSError, TypeError, ValueError) as exc:
        print(
            f"model switch failed: {sanitize_terminal_text(str(exc))}",
            file=sys.stderr,
        )
        return False
    print(
        "model: "
        f"{sanitize_terminal_text(name)}/{sanitize_terminal_text(resolved_model)}"
        f" | context {agent.provider.context_window:,}"
    )
    return True


def _handle_mcp(agent: Agent, text: str) -> None:
    """Print MCP server state; ``/mcp refresh`` re-lists server tools."""
    parts = text.split()
    action = parts[1].lower() if len(parts) > 1 else ""
    if action and action != "refresh":
        print("usage: /mcp [refresh]", file=sys.stderr)
        return
    manager = getattr(agent.tools, "mcp", None)
    if manager is None:
        print("this runtime has no MCP manager", file=sys.stderr)
        return
    if action == "refresh":
        try:
            added = agent.refresh_tools()
        except (MinimalCodeError, OSError) as exc:
            print(
                f"mcp refresh failed: {sanitize_terminal_text(str(exc))}",
                file=sys.stderr,
            )
            return
        if added:
            print("mcp: added " + sanitize_terminal_text(", ".join(sorted(added))))
        else:
            print("mcp: no new tools")
    payload = manager.summary()
    for server in payload.get("servers", []):
        line = (
            f"{server['name']}  {server['transport']}  {server['state']}  "
            f"{len(server.get('tools', []))} tools"
        )
        if server.get("error"):
            line += f"  {server['error']}"
        print(sanitize_terminal_text(line))
    if not payload.get("servers"):
        print("no MCP servers configured (add mcp.servers to settings.json)")
    for note in payload.get("notes", []):
        print(sanitize_terminal_text(f"note: {note}"), file=sys.stderr)


def _handle_attach(agent: Agent, text: str) -> None:
    """Upload a document so that the next message can reference it natively."""
    parts = text.split()
    if len(parts) < 2:
        print("usage: /attach <path> [purpose]", file=sys.stderr)
        return
    path = parts[1]
    purpose = parts[2] if len(parts) > 2 else None
    try:
        result = agent.attach(path, purpose)
    except (MinimalCodeError, OSError, ValueError) as exc:
        print(
            f"attach failed: {sanitize_terminal_text(str(exc))}",
            file=sys.stderr,
        )
        return
    print(
        sanitize_terminal_text(
            f"attached {result['filename']} as {result['file_id']} "
            f"({result['purpose']}); it rides along with the next message"
        )
    )


def _handle_listen(agent: Agent, text: str) -> str | None:
    """Transcribe an audio file and return the text to send as the message."""
    parts = text.split()
    if len(parts) < 2:
        print("usage: /listen <audio-path>", file=sys.stderr)
        return None
    try:
        result = agent.tools.transcribe(parts[1])
    except (MinimalCodeError, OSError, ValueError) as exc:
        print(
            f"listen failed: {sanitize_terminal_text(str(exc))}",
            file=sys.stderr,
        )
        return None
    transcript = str(result.get("text") or "").strip()
    if not transcript:
        print("listen: the provider returned no text", file=sys.stderr)
        return None
    print(sanitize_terminal_text(f"[heard] {transcript}"))
    return transcript


def _handle_say(agent: Agent, text: str) -> None:
    """Synthesize speech for the given text, or for the last answer."""
    parts = text.split(maxsplit=1)
    body = parts[1].strip() if len(parts) > 1 else ""
    if not body:
        for message in reversed(agent.session.messages):
            if message.get("role") == "assistant" and isinstance(
                message.get("content"), str
            ):
                body = message["content"].strip()
                break
    if not body:
        print("usage: /say <text>", file=sys.stderr)
        return
    stamp = time.strftime("%Y%m%d-%H%M%S")
    try:
        result = agent.tools.speech(body, f"speech-{stamp}.wav")
    except (MinimalCodeError, OSError, ValueError) as exc:
        print(
            f"say failed: {sanitize_terminal_text(str(exc))}",
            file=sys.stderr,
        )
        return
    print(sanitize_terminal_text(f"wrote {result['bytes']} bytes to {result['path']}"))


def _run_once(agent: Agent, args: argparse.Namespace, prompt: str) -> int:
    result = agent.run(prompt)
    if args.json_output:
        payload = {
            "text": result.text,
            "completed": result.completed,
            "turns": result.turns,
            # ``usage`` is this run; ``session_usage`` is the whole session, so a
            # resumed run cannot silently report the cumulative total as its own.
            "usage": result.run_usage,
            "session_usage": result.usage,
            "usage_estimated": result.usage_estimated,
            "tokens_per_second": result.tokens_per_second,
            "session": str(agent.session.path) if agent.session.path else None,
        }
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    else:
        _ensure_newline(result)
        if not args.quiet:
            _print_usage(result)
    return 0 if result.completed else 1


_PASTE_START = "\x1b[200~"
_PASTE_END = "\x1b[201~"
_PASTE_SETTLE_SECONDS = 0.02
_PASTE_MAX_CHARS = 1_000_000
# Lines already buffered inside TextIOWrapper when select() only sees the raw
# file descriptor. They are drained here so a POSIX multi-line paste does not
# submit only its first line.
_INPUT_LINES: list[str] = []
# A non-blocking read can return the beginning of a line that has not arrived
# completely. Keep it here instead of treating the fragment as a message.
_INPUT_FRAGMENT = ""


def _terminal_can_paste() -> bool:
    """Return True when bracketed paste can be enabled safely."""
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, OSError, ValueError):
        return False


def _write_terminal(sequence: str) -> None:
    try:
        sys.stdout.write(sequence)
        sys.stdout.flush()
    except (OSError, ValueError):
        pass


@contextmanager
def _bracketed_paste() -> Iterator[None]:
    """Let the terminal mark pasted text so its newlines do not submit."""
    enabled = _terminal_can_paste()
    if enabled:
        from .highlight.color import _enable_windows_ansi

        # On Windows the enable sequence only becomes a control code once
        # virtual-terminal output is on; otherwise it prints as garbage.
        enabled = _enable_windows_ansi(sys.stdout)
    if enabled:
        _write_terminal("\x1b[?2004h")
    try:
        yield
    finally:
        if enabled:
            _write_terminal("\x1b[?2004l")


def _read_paste(line: str) -> str:
    """Collect a bracketed paste that continues after its first line.

    Reading stops exactly at the closing marker, so a newline inside the pasted
    block never submits the message and text typed after the block is left for
    the next prompt.
    """
    before, _, pasted = line.partition(_PASTE_START)
    while _PASTE_END not in pasted and len(pasted) < _PASTE_MAX_CHARS:
        try:
            char = sys.stdin.read(1)
        except (AttributeError, OSError, ValueError):
            break
        if not char:
            break
        pasted += char
    end = pasted.find(_PASTE_END)
    if end < 0:
        return before + pasted
    # Text typed after the closing marker belongs to this message too; the
    # previous implementation silently dropped it.
    return before + pasted[:end] + pasted[end + len(_PASTE_END) :]


def _read_buffered_line() -> str | None:
    """Try to read a complete line already buffered inside ``sys.stdin``.

    ``select`` only observes the file descriptor; ``input()`` may have read a
    whole paste into TextIOWrapper's decoded buffer. A non-blocking ``readline``
    returns that line without waiting for the terminal. A line without its
    newline is a fragment, not a submitted message, so it is retained and
    prepended to the next read.
    """
    global _INPUT_FRAGMENT
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        return None
    set_blocking = getattr(os, "set_blocking", None)
    if set_blocking is None:
        # ``os.set_blocking`` only reached Windows in Python 3.12, and the
        # console branch of ``_input_pending`` probes with ``msvcrt.kbhit``
        # instead, so an older interpreter has nothing to peek at here.
        return None
    try:
        set_blocking(fd, False)
        try:
            line = sys.stdin.readline()
        except (BlockingIOError, OSError, ValueError):
            return None
        finally:
            set_blocking(fd, True)
    except (OSError, ValueError):
        return None
    if not line:
        return None
    line = _INPUT_FRAGMENT + line
    _INPUT_FRAGMENT = ""
    if not line.endswith("\n"):
        _INPUT_FRAGMENT = line
        return None
    return line


def _input_pending(timeout: float = _PASTE_SETTLE_SECONDS) -> bool:
    """Return True when stdin already holds more input (a multi-line paste).

    A terminal without bracketed-paste support hands a pasted block over one
    line at a time, so the lines are drained with a short settle window before
    the first line is submitted as a message.
    """
    try:
        if not sys.stdin.isatty():
            return False
    except (AttributeError, OSError, ValueError):
        return False
    if _INPUT_LINES:
        return True
    if os.name == "nt":
        try:
            import ctypes
            import msvcrt

            handle = msvcrt.get_osfhandle(sys.stdin.fileno())
            mode = ctypes.c_uint32()
            if not ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                # NUL and redirected character devices report isatty() but are
                # not consoles; kbhit() on them would claim input forever.
                return False
        except (AttributeError, ImportError, OSError, ValueError):
            return False
        deadline = time.monotonic() + timeout
        while True:
            if msvcrt.kbhit():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.002)
    try:
        import select
    except ImportError:
        return False
    try:
        readable, _, _ = select.select([sys.stdin], [], [], timeout)
    except (OSError, ValueError):
        return False
    if readable:
        return True
    line = _read_buffered_line()
    if line is not None:
        _INPUT_LINES.append(line)
        return True
    return False


def _read_input_line(prompt: str = "") -> str:
    """Return a buffered line when one exists, else read from the terminal."""
    global _INPUT_FRAGMENT
    if _INPUT_LINES:
        line = _INPUT_FRAGMENT + _INPUT_LINES.pop(0)
        _INPUT_FRAGMENT = ""
    else:
        line = input(prompt)
        if _INPUT_FRAGMENT:
            line = _INPUT_FRAGMENT + line
            _INPUT_FRAGMENT = ""
    return line.removesuffix("\n").removesuffix("\r")


def _read_message(
    prompt: str = "> ",
    *,
    history: InputHistory | None = None,
    commands: Sequence[str] = (),
) -> str:
    """Read one message, keeping pasted lines and manual continuations.

    A trailing backslash continues the message on the next line; ``\\\\`` at the
    end of the last line means a literal backslash instead.
    """
    try:
        interactive = sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, OSError, ValueError):
        interactive = False
    if interactive and os.name == "nt":
        from .highlight.color import _enable_windows_ansi

        interactive = _enable_windows_ansi(sys.stdout)
    if interactive:
        from .terminal_input import read_message

        options: dict[str, Any] = {}
        if history is not None:
            options["history"] = history
        if commands:
            options["commands"] = tuple(commands)
        return read_message(prompt, **options)
    line = _read_input_line(prompt)
    if _PASTE_START in line:
        return _read_paste(line)
    lines = [line]
    while _input_pending():
        lines.append(_read_input_line(""))
    if len(lines) > 1:
        # Pasted lines are literal text: no continuation markers to interpret.
        return "\n".join(lines)
    while lines[-1].endswith("\\") and not lines[-1].endswith("\\\\"):
        lines[-1] = lines[-1][:-1]
        lines.append(_read_input_line("... "))
    if lines[-1].endswith("\\\\"):
        lines[-1] = lines[-1][:-1]
    return "\n".join(lines)


def _vision_enabled(agent: Agent) -> bool:
    client = getattr(agent.tools, "vision_client", None)
    return bool(getattr(client, "enabled", False))


def _read_clipboard_image(agent: Agent) -> tuple[str, bytes] | None:
    """Return the clipboard image when vision can describe it, else None."""
    if not _vision_enabled(agent):
        return None
    from .clipboard import clipboard_image

    try:
        return clipboard_image()
    except KeyboardInterrupt:
        # Cancelling the paste should return to the prompt, not end the REPL.
        print("\nclipboard image cancelled", file=sys.stderr)
        return None
    except (MinimalCodeError, OSError) as exc:
        print(
            f"clipboard image unavailable: {sanitize_terminal_text(str(exc))}",
            file=sys.stderr,
        )
        return None


def _image_message(
    agent: Agent,
    image: tuple[str, bytes],
    text: str,
) -> str | None:
    """Merge a clipboard image into the message via the vision model.

    Returns the text to send, or None when there is nothing left to send.
    """
    client = getattr(agent.tools, "vision_client", None)
    if client is None or not getattr(client, "enabled", False):
        print(
            "clipboard image needs provider vision; enable vision.enabled",
            file=sys.stderr,
        )
        return text or None
    media_type, data = image
    limit = int(getattr(client, "max_image_bytes", 0) or 0)
    if limit and len(data) > limit:
        print(
            f"clipboard image is too large: {len(data)} bytes exceeds "
            f"vision.max_image_bytes ({limit})",
            file=sys.stderr,
        )
        return text or None
    try:
        description = client.describe(media_type, data)
    except KeyboardInterrupt:
        print("\nimage paste cancelled", file=sys.stderr)
        return text or None
    except (MinimalCodeError, OSError) as exc:
        print(
            f"image paste failed: {sanitize_terminal_text(str(exc))}",
            file=sys.stderr,
        )
        return text or None
    note = (
        f"[pasted image from clipboard: {media_type}, {len(data)} bytes]\n"
        f"The vision model described it as follows:\n{description}"
    )
    return f"{text}\n\n{note}" if text else note


def _interactive(
    agent: Agent,
    args: argparse.Namespace,
    settings: Settings,
    store: SessionStore,
    provider_name: str,
    model: str,
) -> int:
    _print_banner(
        provider_name,
        model,
        agent.shell.label,
        agent.provider.thinking,
        agent.session.cwd,
        agent.session,
        vision_enabled=_vision_enabled(agent),
        read_only=getattr(agent.tools, "read_only", False),
    )
    with _bracketed_paste():
        return _chat_loop(agent, args, settings, store)


def _chat_loop(
    agent: Agent,
    args: argparse.Namespace,
    settings: Settings,
    store: SessionStore,
    *,
    history: InputHistory | None = None,
) -> int:
    from .tools import ToolRuntime

    if history is None:
        history = InputHistory(settings.home / "history.jsonl")
    while True:
        try:
            text = _read_message(
                "> ",
                history=history,
                commands=_INTERACTIVE_COMMANDS,
            )
        except EOFError:
            print()
            return 0
        except KeyboardInterrupt:
            # Ctrl-C cancels the current input or an unterminated paste; it
            # must not end the session with a success status.
            _INPUT_LINES.clear()
            _INPUT_FRAGMENT = ""
            print("\ncancelled", file=sys.stderr)
            continue
        image: tuple[str, bytes] | None = None
        if not text.strip():
            # A terminal cannot carry an image through its paste shortcut, so
            # the gesture is paste followed by Enter: the empty line asks for
            # the clipboard image.
            image = _read_clipboard_image(agent)
            if image is None:
                continue
            print(
                "clipboard image attached; type a message to send with it, "
                "or press Enter to describe it",
                file=sys.stderr,
            )
            try:
                text = _read_message(
                    "> ",
                    history=history,
                    commands=_INTERACTIVE_COMMANDS,
                )
            except EOFError:
                print()
                return 0
            except KeyboardInterrupt:
                _INPUT_LINES.clear()
                _INPUT_FRAGMENT = ""
                print("\ncancelled", file=sys.stderr)
                continue
        text = text.strip()
        if not text and image is None:
            continue
        if text:
            history.add(text)
        command = text.lower()
        head = command.split(maxsplit=1)[0] if command else ""
        if command in {"/exit", "/quit"}:
            return 0
        if command in {"/new", "/clear"}:
            save = bool(settings.get("session.save", True)) and not args.no_session
            try:
                session = store.create(
                    agent.session.cwd,
                    provider=agent.provider.name,
                    model=agent.provider.model,
                    save=save,
                )
                agent.new_session(
                    session,
                    ToolRuntime(
                        settings,
                        session.cwd,
                        agent.shell,
                        web_client=agent.tools.web_client,
                        vision_client=agent.tools.vision_client,
                        # `/new` keeps the running provider, so it keeps its
                        # server-side tool set too (see the switch above).
                        server_tools=tuple(getattr(agent.provider, "server_tools", ())),
                        provider_name=agent.provider.name,
                        model=agent.provider.model,
                        thinking=agent.provider.thinking,
                        read_only=getattr(agent.tools, "read_only", False),
                        mcp_manager=getattr(agent.tools, "mcp", None),
                    ),
                )
            except (MinimalCodeError, OSError, ValueError) as exc:
                print(
                    f"new session failed: {sanitize_terminal_text(str(exc))}",
                    file=sys.stderr,
                )
                continue
            print("new session")
            continue
        if command == "/status":
            print(json.dumps(agent.status(), indent=2, ensure_ascii=False))
            continue
        if command == "/compact":
            try:
                changed = agent.compact()
            except (RuntimeError, OSError, ValueError) as exc:
                print(
                    f"compact failed: {sanitize_terminal_text(str(exc))}",
                    file=sys.stderr,
                )
                continue
            print("compacted" if changed else "nothing to compact")
            continue
        if command == "/summary":
            try:
                summary_path = agent.write_summary()
            except (MinimalCodeError, OSError) as exc:
                print(
                    f"summary failed: {sanitize_terminal_text(str(exc))}",
                    file=sys.stderr,
                )
                continue
            print(f"summary written to {sanitize_terminal_text(str(summary_path))}")
            continue
        if command == "/session":
            print(
                sanitize_terminal_text(
                    str(agent.session.path) if agent.session.path else "<memory>"
                )
            )
            continue
        if head == "/effort":
            _handle_effort(agent, text)
            continue
        if head == "/model":
            _handle_model(agent, settings, text)
            continue
        if head == "/mcp":
            _handle_mcp(agent, text)
            continue
        if head == "/attach":
            _handle_attach(agent, text)
            continue
        if head == "/say":
            _handle_say(agent, text)
            continue
        if head == "/listen":
            transcript = _handle_listen(agent, text)
            if transcript is None:
                continue
            # The transcription becomes this turn's message, so a spoken
            # question goes through exactly the same path as a typed one.
            text = transcript
        if command == "/help":
            print(
                "/new  /clear  /compact  /summary  /session  /status  "
                "/model  /effort  /mcp  /attach  /listen  /say  /exit"
            )
            print(
                "multiline: end a line with \\ to continue, paste a block, "
                "or press Ctrl+Enter"
            )
            print(
                "editing: Tab completes commands; Up/Down recalls history; "
                "Ctrl+Left/Right moves by word; Ctrl+U/K trims a line; "
                "Ctrl+W deletes a word"
            )
            print(
                f"image: paste with {_paste_shortcut()}, then Enter "
                "(needs provider vision)"
            )
            print(
                "document: /attach <path> then send the message; "
                "audio: /listen <path>, speech: /say <text>"
            )
            continue
        if text.startswith("/") and "\n" not in text:
            # A pasted block that happens to start with `/` is a prompt, not a
            # mistyped command; only a single line is treated as one.
            print(f"unknown command: {sanitize_terminal_text(text)}", file=sys.stderr)
            continue
        if image is not None:
            composed = _image_message(agent, image, text)
            if composed is None:
                continue
            text = composed
        try:
            result = agent.run(text)
            _ensure_newline(result)
            if not args.quiet:
                _print_usage(result)
        except KeyboardInterrupt:
            print("\ncancelled", file=sys.stderr)
        except (MinimalCodeError, OSError) as exc:
            # A failed turn must not end the session: report and keep reading.
            print(f"error: {sanitize_terminal_text(str(exc))}", file=sys.stderr)


def run(argv: Sequence[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    # `minimalcode -- init` is the prompt "init", not the subcommand: a bare
    # management word is otherwise consumed before argparse ever sees it.
    if "--" not in raw_args:
        managed = _management_command(raw_args)
        if managed is not None:
            return managed

    parser = _parser()
    args = parser.parse_args(raw_args)
    if args.max_turns is not None and not 1 <= args.max_turns <= 10_000:
        parser.error("--max-turns must be from 1 to 10000")
    if args.sandbox_timeout is not None and (
        not math.isfinite(args.sandbox_timeout) or not 1 <= args.sandbox_timeout <= 3600
    ):
        parser.error("--sandbox-timeout must be from 1 to 3600")
    if args.sandbox_max_output is not None and args.sandbox_max_output < 1:
        parser.error("--sandbox-max-output must be at least 1")
    if args.json_output:
        args.print_mode = True
    if args.anthropic_env and args.provider:
        parser.error("--anthropic-env cannot be combined with --provider")

    prompt = " ".join(args.prompt).strip()
    if not prompt and not sys.stdin.isatty():
        prompt = sys.stdin.read().strip()
    if not prompt and args.print_mode:
        parser.error("--print requires a prompt or piped stdin")

    from .agent import Agent
    from .provider import create_provider
    from .session import SessionStore
    from .shell import detect_shell
    from .tools import ToolRuntime
    from .vision import ProviderVisionClient
    from .web import create_web_client

    cwd = _resolve_cwd(args.cwd)
    settings = load_settings(args.home)
    if not settings.source.exists():
        ensure_config(args.home, minimal=True)
        settings = load_settings(args.home, require_file=True)
    _apply_sandbox_overrides(settings, args)
    env_config = _apply_anthropic_env(settings, args) if args.anthropic_env else None
    shell = detect_shell(settings.get("shell.path"))
    provider = None
    web_client = None
    vision_client = None
    media_client = None
    agent = None
    mcp_manager = None
    try:
        store = SessionStore(settings)
        resumed = None
        effective_cwd = cwd
        if args.continue_session or args.session:
            # Load first so a resumed session can restore the provider and
            # model it was recorded with instead of sending the history to a
            # different wire protocol.
            resumed, effective_cwd = _load_or_create_session(
                store, args, settings, cwd, "", ""
            )
        providers = settings.data.get("providers")
        recorded_provider = resumed.provider if resumed is not None else ""
        if (
            resumed is not None
            and recorded_provider
            and not args.provider
            and not args.anthropic_env
            and isinstance(providers, dict)
            and recorded_provider not in providers
        ):
            # The recorded history uses a wire protocol that this settings file
            # cannot reconstruct. Falling back to the default provider would
            # send it to a different protocol (and usually a different model).
            raise ConfigError(
                f"session was recorded with provider {recorded_provider!r}, which "
                "is not configured; pass --provider, --anthropic-env, or a "
                "different --session"
            )
        use_recorded = (
            resumed is not None
            and not args.provider
            and not args.anthropic_env
            and isinstance(providers, dict)
            and recorded_provider in providers
        )
        provider_override = args.provider or (
            recorded_provider if use_recorded else None
        )
        if provider_override is None and env_config is not None:
            # ``--anthropic-env`` installed the provider in memory already; a
            # bare --model must not let catalog inference move the request to
            # another vendor that this run never asked for.
            provider_override = env_config.provider
        model_override = args.model
        if (
            model_override is None
            and use_recorded
            and provider_override == recorded_provider
            and resumed is not None
            and resumed.model
        ):
            model_override = resumed.model
        provider, provider_name, model = create_provider(
            settings,
            provider_name=provider_override,
            model=model_override,
            thinking=args.thinking or (env_config.thinking if env_config else None),
        )
        if resumed is None:
            session, effective_cwd = _load_or_create_session(
                store,
                args,
                settings,
                cwd,
                provider_name,
                model,
            )
        else:
            session = resumed
        if not effective_cwd.is_dir():
            raise ConfigError(f"session workspace no longer exists: {effective_cwd}")
        source_name, source_config = _feature_source(
            settings, provider_name, provider.config
        )
        web_client, _web_route = create_web_client(
            settings, provider_name, provider.config
        )
        vision_client = ProviderVisionClient(
            provider_name, provider.config, model=model
        )
        from .media import ProviderMediaClient

        media_client = ProviderMediaClient(source_name, source_config)
        tools = ToolRuntime(
            settings,
            effective_cwd,
            shell,
            web_client=web_client,
            vision_client=vision_client,
            media_client=media_client,
            server_tools=getattr(provider, "server_tools", ()),
            provider_name=provider_name,
            model=model,
            thinking=provider.thinking,
            read_only=args.read_only,
        )
        # An old settings file asked for the per-call Search/Fetch API; say so
        # once at startup instead of rewriting a working configuration.
        _warn_web_routing(provider.config, quiet=bool(args.quiet or args.json_output))
        from .clawd import create_bridge

        agent = Agent(
            settings=settings,
            provider=provider,
            session=session,
            tool_runtime=tools,
            shell=shell,
            max_turns=args.max_turns,
            quiet=args.quiet or args.json_output,
            stream_output=not args.json_output,
            markdown_highlight=False if args.no_highlight else None,
            clawd=create_bridge(
                settings,
                session_id=session.session_id,
                cwd=session.cwd,
            ),
        )
        agent.session_start()
        for attach_path in args.attach or []:
            # Upload before the first turn so `--attach` works in the same
            # non-interactive runs that cannot use `/attach`.
            try:
                attached = agent.attach(attach_path)
            except (MinimalCodeError, OSError, ValueError) as exc:
                raise ConfigError(f"cannot attach {attach_path}: {exc}") from exc
            if not (args.quiet or args.json_output):
                print(
                    sanitize_terminal_text(
                        f"attached {attached['filename']} as {attached['file_id']}"
                    ),
                    file=sys.stderr,
                )

        if prompt:
            return _run_once(agent, args, prompt)
        return _interactive(
            agent,
            args,
            settings,
            store,
            provider_name,
            model,
        )
    finally:
        # `/model` swaps the provider and its optional clients. Close whatever is
        # active now instead of the objects created before the interactive loop.
        if agent is not None:
            web_client = agent.tools.web_client
            vision_client = agent.tools.vision_client
            media_client = getattr(agent.tools, "media_client", None)
            provider = agent.provider
            mcp_manager = getattr(agent.tools, "mcp", None)
            # Retire the Clawd card and stop its reporter thread; the bridge is
            # fail-open, so a pet that is not running costs nothing here.
            agent.close()
        if web_client is not None:
            web_client.close()
        if vision_client is not None:
            vision_client.close()
        if media_client is not None:
            media_client.close()
        if provider is not None:
            provider.close()
        if mcp_manager is not None:
            # A stdio server is a child process; leaving it behind after the
            # answer is printed would keep its pipes (and possibly a language
            # runtime) alive for no reason.
            mcp_manager.close()


def _standard_stream_is_pipe(stream: object) -> bool:
    """Return True when ``stream`` is backed by a pipe."""
    try:
        return stat.S_ISFIFO(os.fstat(stream.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _reader_closed(exc: OSError) -> bool:
    """Return True when ``exc`` is a write to a pipe whose reader has gone."""
    if exc.filename is not None:
        # A filesystem call failed; only stream writes carry no file name.
        return False
    if exc.errno == errno.EPIPE:
        return True
    if os.name != "nt" or exc.errno != errno.EINVAL:
        return False
    # Windows reports a pipe closed mid-write as ERROR_INVALID_PARAMETER
    # (EINVAL) instead of ERROR_BROKEN_PIPE, so the errno alone is ambiguous.
    # Quietly exiting is confined to a standard stream that really is a pipe;
    # every other EINVAL keeps its error report.
    return any(_standard_stream_is_pipe(stream) for stream in (sys.stdout, sys.stderr))


def _discard_standard_streams() -> None:
    """Point stdout and stderr at the null device after a pipe broke.

    Surviving ``main`` is not enough: CPython flushes the text streams during
    shutdown, that flush fails on the same closed pipe, and the process exits
    with status 120 instead of the code ``main`` returned.
    """
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
    except OSError:
        return
    try:
        for stream in (sys.stdout, sys.stderr):
            try:
                os.dup2(devnull, stream.fileno())
            except (AttributeError, OSError, ValueError):
                continue
    finally:
        try:
            os.close(devnull)
        except OSError:
            pass


def _flush_standard_streams() -> None:
    """Flush stdout and stderr, discarding them when the reader has closed."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError):
            _discard_standard_streams()
            return


def _write_error(message: str) -> None:
    """Write one error line, tolerating a closed or broken stderr."""
    try:
        print(f"error: {sanitize_terminal_text(message)}", file=sys.stderr)
    except (OSError, ValueError):
        _discard_standard_streams()


def _configure_stdio() -> None:
    """Pin stdio to UTF-8 so a pipe cannot decode CJK or emit a surrogate.

    `errors="replace"` alone kept the platform default encoding, which on a
    Windows pipe is the ANSI code page: a task piped into `-p` and the answer
    piped out were silently mangled for every non-ASCII character. The console
    itself is unaffected — Python already talks UTF-16 to it.
    """
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def main(argv: Sequence[str] | None = None) -> int:
    try:
        _configure_stdio()
        return _exit_code(argv)
    finally:
        # Buffered output may only fail here, when the reader is already gone.
        # Flushing (and discarding on failure) keeps the interpreter's shutdown
        # flush from replacing this status with 120. A `finally` also covers
        # argparse's SystemExit for --help, --version, and usage errors.
        _flush_standard_streams()


def _exit_code(argv: Sequence[str] | None) -> int:
    try:
        return run(argv)
    except KeyboardInterrupt:
        try:
            print("\ncancelled", file=sys.stderr)
        except (OSError, ValueError):
            _discard_standard_streams()
        return 130
    except OSError as exc:
        # The reader of a pipe (often `head`) closed it; this is not an error.
        if _reader_closed(exc):
            return 0
        _write_error(str(exc))
        return 2
    except (MinimalCodeError, ValueError) as exc:
        _write_error(str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
