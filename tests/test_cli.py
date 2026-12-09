from __future__ import annotations

import argparse
import errno
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from minimalcode.agent import AgentResult
from minimalcode.cli import (
    _discard_standard_streams,
    _interactive,
    _print_usage,
    _read_message,
    _reader_closed,
    _standard_stream_is_pipe,
    run,
)
from minimalcode.config import (
    DEFAULT_SETTINGS,
    EFFORT_LEVELS,
    ConfigError,
    ensure_config,
    load_settings,
)
from minimalcode.provider import ProviderError, ProviderReply
from minimalcode.session import SessionStore


class FakeCliProvider:
    name = "fake"
    model = "fake-model"
    thinking = "high"
    context_window = 1000

    def __init__(self) -> None:
        self.closed = False
        self.config: dict = {}
        self.messages: list[dict] = []

    def stream_chat(self, messages, *, tools=None, on_text=None, on_thinking=None):
        self.messages = messages
        if on_text:
            on_text("completed")
        return ProviderReply(
            content="completed",
            finish_reason="stop",
            usage={"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
        )

    def complete_text(self, messages):
        return "summary"

    def close(self) -> None:
        self.closed = True


class FakeClosingClient:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class UsagePrintTests(unittest.TestCase):
    def test_zero_run_usage_does_not_fall_back_to_session_total(self) -> None:
        result = AgentResult(
            text="",
            completed=True,
            usage={
                "prompt_tokens": 9,
                "completion_tokens": 4,
                "total_tokens": 13,
            },
            run_usage={},
        )
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            _print_usage(result)
        self.assertEqual(stderr.getvalue(), "")

    def test_token_speed_is_appended_when_measured(self) -> None:
        result = AgentResult(
            text="done",
            completed=True,
            run_usage={"completion_tokens": 5, "total_tokens": 10},
            tokens_per_second=12.5,
        )
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            _print_usage(result)
        self.assertIn("12.5 tok/s", stderr.getvalue())

    def test_token_speed_is_omitted_when_unmeasured(self) -> None:
        result = AgentResult(
            text="done",
            completed=True,
            run_usage={"completion_tokens": 5, "total_tokens": 10},
        )
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            _print_usage(result)
        self.assertNotIn("tok/s", stderr.getvalue())


class StubVisionClient:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.enabled = True
        self.max_image_bytes = 1024
        self.error = error
        self.calls: list[tuple[str, bytes, str | None]] = []

    def describe(
        self,
        media_type: str,
        data: bytes,
        *,
        question: str | None = None,
    ) -> str:
        self.calls.append((media_type, data, question))
        if self.error is not None:
            raise self.error
        return "A tiny screenshot."


class StubAgent:
    """Minimal stand-in for the interactive loop's agent contract."""

    def __init__(
        self,
        cwd: Path,
        *,
        failures: int = 0,
        vision_client: StubVisionClient | None = None,
    ) -> None:
        self.shell = SimpleNamespace(label="stub-shell")
        self.session = SimpleNamespace(cwd=cwd, path=None)
        self.provider = FakeCliProvider()
        self.tools = SimpleNamespace(
            web_client=None,
            vision_client=vision_client,
            thinking="high",
            subagent_enabled=True,
        )
        self.prompts: list[str] = []
        self._failures = failures

    def switch_runtime(self, provider, tools) -> None:
        self.provider = provider
        self.tools = tools

    def new_session(self, session, tools) -> None:
        self.session = session
        self.tools = tools

    def run(self, text: str) -> SimpleNamespace:
        self.prompts.append(text)
        if self._failures:
            self._failures -= 1
            raise OSError("simulated failure")
        return SimpleNamespace(
            text="done\n",
            completed=True,
            usage={"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9},
        )

    def status(self) -> dict:
        return {}

    def compact(self) -> bool:
        return False

    def write_summary(self) -> Path:
        target = self.session.cwd / "AGENTS.md"
        target.write_text("summary\n", encoding="utf-8")
        return target


class CliTests(unittest.TestCase):
    def test_json_one_shot(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            provider = FakeCliProvider()
            stdout = io.StringIO()
            with (
                patch(
                    "minimalcode.provider.create_provider",
                    return_value=(provider, "fake", "fake-model"),
                ),
                redirect_stdout(stdout),
            ):
                code = run(
                    [
                        "--json",
                        "--no-session",
                        "--home",
                        str(home),
                        "--cwd",
                        str(workspace),
                        "say completed",
                    ]
                )
            self.assertEqual(code, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["text"], "completed")
            self.assertTrue(payload["completed"])
            self.assertIsNone(payload["session"])
            self.assertTrue(provider.closed)
            self.assertEqual(payload["usage"]["prompt_tokens"], 5)
            self.assertEqual(payload["usage"]["completion_tokens"], 1)
            self.assertEqual(payload["usage"]["total_tokens"], 6)
            self.assertEqual(payload["session_usage"], payload["usage"])
            self.assertFalse(payload["usage_estimated"])

    def test_resumed_session_uses_requested_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            original = root / "original"
            requested = root / "requested"
            original.mkdir()
            requested.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            session = SessionStore(settings).create(
                original,
                provider="fake",
                model="fake-model",
                save=True,
            )
            provider = FakeCliProvider()
            with (
                patch(
                    "minimalcode.provider.create_provider",
                    return_value=(provider, "fake", "fake-model"),
                ),
                redirect_stdout(io.StringIO()),
            ):
                code = run(
                    [
                        "--json",
                        "--home",
                        str(home),
                        "--session",
                        session.session_id,
                        "--provider",
                        "fake",
                        "--cwd",
                        str(requested),
                        "say completed",
                    ]
                )
            self.assertEqual(code, 0)
            system_message = next(
                message["content"]
                for message in provider.messages
                if message["role"] == "system"
            )
            self.assertIn(str(requested.resolve()), system_message)

    def test_resumed_session_with_unconfigured_provider_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            session = SessionStore(settings).create(
                workspace,
                provider="anthropic-env",
                model="claude",
                save=True,
            )
            with self.assertRaisesRegex(ConfigError, "not configured"):
                run(
                    [
                        "--json",
                        "--home",
                        str(home),
                        "--session",
                        session.session_id,
                        "hello",
                    ]
                )

    def test_resumed_session_restores_its_recorded_provider_and_model(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            session = SessionStore(settings).create(
                workspace,
                provider="deepseek",
                model="deepseek-flash",
                save=True,
            )
            provider = FakeCliProvider()
            with (
                patch(
                    "minimalcode.provider.create_provider",
                    return_value=(provider, "deepseek", "deepseek-flash"),
                ) as create,
                redirect_stdout(io.StringIO()),
            ):
                code = run(
                    [
                        "--json",
                        "--home",
                        str(home),
                        "--session",
                        session.session_id,
                        "say completed",
                    ]
                )
            self.assertEqual(code, 0)
            self.assertEqual(create.call_args.kwargs["provider_name"], "deepseek")
            self.assertEqual(create.call_args.kwargs["model"], "deepseek-flash")

    def test_session_path_must_be_a_jsonl_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            notes = root / "notes.txt"
            notes.write_text("important\n", encoding="utf-8")
            provider = FakeCliProvider()
            with (
                patch(
                    "minimalcode.provider.create_provider",
                    return_value=(provider, "fake", "fake-model"),
                ),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
                self.assertRaises(ValueError),
            ):
                run(
                    [
                        "--json",
                        "--home",
                        str(home),
                        "--cwd",
                        str(workspace),
                        "--session",
                        str(notes),
                        "say completed",
                    ]
                )
            self.assertEqual(notes.read_text(encoding="utf-8"), "important\n")

    def test_max_effort_is_accepted_and_forwarded(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            path = ensure_config(home)
            data = json.loads(path.read_text(encoding="utf-8"))
            data["thinking"] = "max"
            path.write_text(json.dumps(data), encoding="utf-8")
            settings = load_settings(home, require_file=True)
            self.assertEqual(settings.get("thinking"), "max")

    def test_double_dash_keeps_subcommand_words_as_a_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            provider = FakeCliProvider()
            stdout = io.StringIO()
            with (
                patch(
                    "minimalcode.provider.create_provider",
                    return_value=(provider, "fake", "fake-model"),
                ),
                patch("minimalcode.cli._management_command") as managed,
                redirect_stdout(stdout),
            ):
                code = run(
                    [
                        "--json",
                        "--no-session",
                        "--home",
                        str(home),
                        "--cwd",
                        str(workspace),
                        "--",
                        "init",
                        "config",
                        "show",
                    ]
                )
            self.assertEqual(code, 0)
            managed.assert_not_called()
            prompt = next(
                message["content"]
                for message in provider.messages
                if message["role"] == "user"
            )
            self.assertEqual(prompt, "init config show")

    def test_config_set_model_and_provider(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / ".MinimalCode"
            ensure_config(home)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(
                    run(["config", "set-model", "new-model", "--home", str(home)]),
                    0,
                )
                self.assertEqual(
                    run(["config", "set-provider", "deepseek", "--home", str(home)]),
                    0,
                )
            settings = load_settings(home, require_file=True)
            self.assertEqual(settings.get("model"), "new-model")
            self.assertEqual(settings.get("provider"), "deepseek")

    def test_config_set_model_updates_the_active_provider_model(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / ".MinimalCode"
            ensure_config(home)
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                run(
                    [
                        "config",
                        "set-provider",
                        "deepseek-anthropic",
                        "--home",
                        str(home),
                    ]
                )
                run(["config", "set-model", "new-model", "--home", str(home)])
            settings = load_settings(home, require_file=True)
            self.assertEqual(settings.get("model"), "new-model")
            self.assertEqual(
                settings.data["providers"]["deepseek-anthropic"]["model"],
                "new-model",
            )

    def test_config_set_model_infers_provider_and_context(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / ".MinimalCode"
            ensure_config(home)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(
                    run(
                        [
                            "config",
                            "set-model",
                            "gpt-4.1",
                            "--home",
                            str(home),
                        ]
                    ),
                    0,
                )
            settings = load_settings(home, require_file=True)
            self.assertEqual(settings.get("provider"), "openai")
            self.assertEqual(settings.get("model"), "gpt-4.1")
            block = settings.data["providers"]["openai"]
            self.assertEqual(block["model"], "gpt-4.1")
            self.assertEqual(block["context_window"], 1_047_576)
            self.assertIs(block["context_window_auto"], True)
            self.assertEqual(block["context_window_model"], "gpt-4.1")

    def test_config_add_provider_defines_and_selects_an_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / ".MinimalCode"
            ensure_config(home)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(
                    run(
                        [
                            "config",
                            "add-provider",
                            "my-gateway",
                            "--base-url",
                            "https://gateway.example.com/v1",
                            "--model",
                            "house-model",
                            "--api-key-env",
                            "MY_GATEWAY_KEY",
                            "--home",
                            str(home),
                        ]
                    ),
                    0,
                )
            settings = load_settings(home, require_file=True)
            self.assertEqual(settings.get("provider"), "my-gateway")
            self.assertEqual(settings.get("model"), "house-model")
            block = settings.data["providers"]["my-gateway"]
            self.assertEqual(block["base_url"], "https://gateway.example.com/v1")
            self.assertEqual(block["protocol"], "openai_chat")
            self.assertEqual(block["api_key_env"], "MY_GATEWAY_KEY")

    def test_config_add_provider_derives_a_known_model_window(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / ".MinimalCode"
            ensure_config(home)
            with redirect_stdout(io.StringIO()):
                run(
                    [
                        "config",
                        "add-provider",
                        "gateway",
                        "--base-url",
                        "https://gateway.example.com/v1",
                        "--model",
                        "gpt-4.1",
                        "--api-key",
                        "secret",
                        "--home",
                        str(home),
                    ]
                )
            block = load_settings(home, require_file=True).data["providers"]["gateway"]
            self.assertEqual(block["context_window"], 1_047_576)
            self.assertIs(block["context_window_auto"], True)
            self.assertEqual(block["context_window_model"], "gpt-4.1")

    def test_config_add_provider_refuses_a_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / ".MinimalCode"
            ensure_config(home)
            with self.assertRaisesRegex(ConfigError, "already exists"):
                run(
                    [
                        "config",
                        "add-provider",
                        "ollama",
                        "--base-url",
                        "https://gateway.example.com/v1",
                        "--home",
                        str(home),
                    ]
                )

    def test_config_add_provider_requires_a_base_url(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / ".MinimalCode"
            ensure_config(home)
            with self.assertRaisesRegex(ConfigError, "base-url"):
                run(["config", "add-provider", "gateway", "--home", str(home)])

    def test_read_message_keeps_text_after_a_bracketed_paste(self) -> None:
        pasted = "run \x1b[200~pytest -q\x1b[201~ now"
        with patch("builtins.input", lambda prompt="": pasted):
            self.assertEqual(_read_message(), "run pytest -q now")

    def test_interactive_terminal_uses_the_multiline_editor(self) -> None:
        with (
            patch.object(sys.stdin, "isatty", return_value=True),
            patch.object(sys.stdout, "isatty", return_value=True),
            patch(
                "minimalcode.highlight.color._enable_windows_ansi",
                return_value=True,
            ),
            patch(
                "minimalcode.terminal_input.read_message",
                return_value="edited",
            ) as editor,
        ):
            self.assertEqual(_read_message("> "), "edited")
        editor.assert_called_once_with("> ")

    def test_feature_source_borrows_the_deepseek_block(self) -> None:
        from minimalcode.cli import _feature_source

        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / ".MinimalCode"
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test-key"}):
                name, config = _feature_source(
                    settings, "ollama", {"base_url": "http://localhost:11434/v1"}
                )
        self.assertEqual(name, "deepseek")
        self.assertEqual(config["base_url"], "https://api.deepseek.com/v1")

    def test_feature_source_falls_back_to_the_chat_provider(self) -> None:
        from minimalcode.cli import _feature_source

        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / ".MinimalCode"
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            config = {"base_url": "http://localhost:11434/v1"}
            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
                name, resolved = _feature_source(settings, "ollama", config)
        self.assertEqual(name, "ollama")
        self.assertIs(resolved, config)

    def test_provider_credential_rejects_an_unexpanded_placeholder(self) -> None:
        from minimalcode.cli import _provider_credential

        label, available = _provider_credential({"api_key": "${MISSING_KEY}"})
        self.assertFalse(available)
        self.assertIn("unresolved", label)

    def test_interactive_effort_command(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace)
            stub.provider = SimpleNamespace(thinking="high")
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(
                [
                    "/effort",
                    "/effort LOW",
                    "/effort none",
                    "/effort minimal",
                    "/effort xhigh",
                    "/effort ULTRA",
                    "/effort max",
                    "/effort turbo",
                    "/exit",
                ]
            )
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                patch("builtins.input", lambda prompt="": next(answers)),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                code = _interactive(stub, args, settings, store, "fake", "model")

            self.assertEqual(code, 0)
            self.assertEqual(stub.provider.thinking, "max")
            self.assertEqual(stub.tools.thinking, "max")
            self.assertEqual(stub.prompts, [])
            self.assertIn("| stub-shell | effort high", stdout.getvalue())
            for level in EFFORT_LEVELS:
                self.assertIn(level, stdout.getvalue())
            self.assertIn("effort: high", stdout.getvalue())
            self.assertIn("effort: low", stdout.getvalue())
            self.assertIn("effort: none", stdout.getvalue())
            self.assertIn("effort: ultra", stdout.getvalue())
            self.assertIn("effort: max", stdout.getvalue())
            self.assertIn("unknown effort: turbo", stderr.getvalue())

    def test_interactive_model_command_switches_provider(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace)
            old_provider = stub.provider
            old_web = FakeClosingClient()
            old_vision = FakeClosingClient()
            stub.tools.web_client = old_web
            stub.tools.vision_client = old_vision
            args = argparse.Namespace(
                no_session=False,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(
                ["/model", "/model openai/gpt-test", "/new", "/model", "/exit"]
            )
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}),
                patch("builtins.input", lambda prompt="": next(answers)),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                code = _interactive(stub, args, settings, store, "fake", "fake-model")

            self.assertEqual(code, 0)
            self.assertTrue(old_provider.closed)
            self.assertTrue(old_web.closed)
            self.assertTrue(old_vision.closed)
            self.assertEqual(stub.provider.name, "openai")
            self.assertEqual(stub.provider.model, "gpt-test")
            self.assertEqual(stub.provider.thinking, "high")
            self.assertEqual(stub.tools.provider_name, "openai")
            self.assertEqual(stub.tools.model, "gpt-test")
            self.assertEqual(stub.tools.thinking, "high")
            output = stdout.getvalue()
            self.assertIn("model: fake/fake-model", output)
            self.assertIn("providers with detected credentials", output)
            self.assertIn("OPENAI_API_KEY (set)", output)
            self.assertIn("no key required", output)
            self.assertNotIn("(missing)", output)
            self.assertIn("model: openai/gpt-test", output)
            self.assertEqual(stderr.getvalue(), "")

            rows = store.list()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["provider"], "openai")
            self.assertEqual(rows[0]["model"], "gpt-test")
            persisted = load_settings(home, require_file=True)
            self.assertEqual(persisted.get("provider"), DEFAULT_SETTINGS["provider"])
            self.assertEqual(persisted.get("model"), DEFAULT_SETTINGS["model"])

            stub.provider.close()
            for client in (stub.tools.web_client, stub.tools.vision_client):
                if client is not None:
                    client.close()

    def test_interactive_bare_model_infers_its_provider(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace)
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(["/model gpt-test", "/exit"])
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                patch.dict(
                    os.environ,
                    {"OPENAI_API_KEY": "test-key"},
                    clear=False,
                ),
                patch("builtins.input", lambda prompt="": next(answers)),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                code = _interactive(
                    stub,
                    args,
                    settings,
                    store,
                    "fake",
                    "fake-model",
                )

            self.assertEqual(code, 0)
            self.assertEqual(stub.provider.name, "openai", stderr.getvalue())
            self.assertEqual(stub.provider.model, "gpt-test")
            self.assertIn("model: openai/gpt-test", stdout.getvalue())
            self.assertEqual(stderr.getvalue(), "")

            stub.provider.close()
            for client in (stub.tools.web_client, stub.tools.vision_client):
                if client is not None:
                    client.close()

    def test_interactive_model_listing_shows_only_detected_providers(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace)
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(["/model", "/exit"])
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True),
                patch("builtins.input", lambda prompt="": next(answers)),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                code = _interactive(stub, args, settings, store, "fake", "fake-model")

            self.assertEqual(code, 0)
            output = stdout.getvalue()
            keyless = sum(
                provider.get("require_api_key") is False
                for provider in settings.data["providers"].values()
            )
            # One hosted provider with a key plus every keyless local preset.
            self.assertIn(
                f"providers with detected credentials ({keyless + 1}):",
                output,
            )
            self.assertIn("openai  -  OPENAI_API_KEY (set)", output)
            self.assertEqual(output.count("no key required"), keyless)
            self.assertNotIn("deepseek", output)
            self.assertNotIn("ANTHROPIC_API_KEY", output)
            self.assertEqual(stderr.getvalue(), "")

            stub.provider.close()
            for client in (stub.tools.web_client, stub.tools.vision_client):
                if client is not None:
                    client.close()

    def test_interactive_model_command_uses_provider_default_model(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace)
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(["/model deepseek-anthropic", "/exit"])
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test-key"}),
                patch("builtins.input", lambda prompt="": next(answers)),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                code = _interactive(stub, args, settings, store, "fake", "fake-model")

            self.assertEqual(code, 0)
            self.assertEqual(stub.provider.name, "deepseek-anthropic")
            self.assertEqual(stub.provider.model, "deepseek-flash")
            self.assertIn("model: deepseek-anthropic/deepseek-flash", stdout.getvalue())
            self.assertEqual(stderr.getvalue(), "")

            stub.provider.close()
            for client in (stub.tools.web_client, stub.tools.vision_client):
                if client is not None:
                    client.close()

    def test_interactive_model_command_keeps_provider_when_key_is_missing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace)
            old_provider = stub.provider
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(["/model", "/model openai/gpt-test", "/exit"])
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                patch.dict(os.environ, {"OPENAI_API_KEY": ""}),
                patch("builtins.input", lambda prompt="": next(answers)),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                code = _interactive(stub, args, settings, store, "fake", "fake-model")

            self.assertEqual(code, 0)
            self.assertIs(stub.provider, old_provider)
            self.assertFalse(old_provider.closed)
            self.assertNotIn("(missing)", stdout.getvalue())
            self.assertIn("model switch failed", stderr.getvalue())
            self.assertIn("OPENAI_API_KEY", stderr.getvalue())

    def test_interactive_model_command_rejects_bad_selectors(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace)
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(
                [
                    "/model deepseek",
                    "/model missing/model",
                    "/model deepseek/",
                    "/exit",
                ]
            )
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                patch("builtins.input", lambda prompt="": next(answers)),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                code = _interactive(stub, args, settings, store, "fake", "fake-model")

            self.assertEqual(code, 0)
            self.assertEqual(stub.provider.name, "fake")
            self.assertNotIn("model: ", stdout.getvalue())
            errors = stderr.getvalue()
            self.assertIn("has no default model", errors)
            self.assertIn("unknown provider: missing", errors)
            self.assertIn("usage: /model [provider/model]", errors)

    def test_interactive_loop_survives_a_failed_turn(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace, failures=1)
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(["first", "second", "/exit"])
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                patch("builtins.input", lambda prompt="": next(answers)),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                code = _interactive(stub, args, settings, store, "fake", "model")

            self.assertEqual(code, 0)
            self.assertEqual(stub.prompts, ["first", "second"])
            self.assertIn("simulated failure", stderr.getvalue())

    def test_one_shot_prints_token_usage(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            provider = FakeCliProvider()
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                patch(
                    "minimalcode.provider.create_provider",
                    return_value=(provider, "fake", "fake-model"),
                ),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                code = run(
                    [
                        "--no-session",
                        "--home",
                        str(home),
                        "--cwd",
                        str(workspace),
                        "say completed",
                    ]
                )
            self.assertEqual(code, 0)
            self.assertIn("completed", stdout.getvalue())
            self.assertIn("[usage]", stderr.getvalue())
            self.assertIn("5 prompt", stderr.getvalue())
            self.assertIn("1 completion", stderr.getvalue())
            self.assertIn("6 total", stderr.getvalue())

    def test_quiet_one_shot_hides_token_usage(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            provider = FakeCliProvider()
            stderr = io.StringIO()
            with (
                patch(
                    "minimalcode.provider.create_provider",
                    return_value=(provider, "fake", "fake-model"),
                ),
                redirect_stdout(io.StringIO()),
                redirect_stderr(stderr),
            ):
                code = run(
                    [
                        "--quiet",
                        "--no-session",
                        "--home",
                        str(home),
                        "--cwd",
                        str(workspace),
                        "say completed",
                    ]
                )
            self.assertEqual(code, 0)
            self.assertNotIn("[usage]", stderr.getvalue())

    def test_interactive_summary_command_writes_agents_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace)
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(["/help", "/summary", "/exit"])
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                patch("builtins.input", lambda prompt="": next(answers)),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                code = _interactive(stub, args, settings, store, "fake", "model")

            self.assertEqual(code, 0)
            self.assertEqual(stub.prompts, [])
            self.assertEqual(stderr.getvalue(), "")
            self.assertIn("/summary", stdout.getvalue())
            self.assertIn("/model", stdout.getvalue())
            self.assertIn("summary written to", stdout.getvalue())
            self.assertEqual(
                (workspace / "AGENTS.md").read_text(encoding="utf-8"), "summary\n"
            )

    def test_interactive_summary_failure_keeps_the_session(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace)
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(["/summary", "after failure", "/exit"])
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                patch.object(
                    stub,
                    "write_summary",
                    side_effect=ProviderError("provider is down"),
                ),
                patch("builtins.input", lambda prompt="": next(answers)),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                code = _interactive(stub, args, settings, store, "fake", "model")

            self.assertEqual(code, 0)
            self.assertEqual(stub.prompts, ["after failure"])
            self.assertIn("summary failed: provider is down", stderr.getvalue())

    def test_interactive_prints_token_usage_after_each_turn(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace)
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=False,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(["first", "second", "/exit"])
            stderr = io.StringIO()
            with (
                patch("builtins.input", lambda prompt="": next(answers)),
                redirect_stdout(io.StringIO()),
                redirect_stderr(stderr),
            ):
                code = _interactive(stub, args, settings, store, "fake", "model")

            self.assertEqual(code, 0)
            self.assertEqual(stderr.getvalue().count("[usage]"), 2)
            self.assertIn("9 total", stderr.getvalue())

    def test_read_message_joins_backslash_continuations(self) -> None:
        answers = iter(["first line \\", "second line"])
        prompts: list[str] = []

        def ask(prompt: str = "") -> str:
            prompts.append(prompt)
            return next(answers)

        with patch("builtins.input", ask):
            text = _read_message()

        self.assertEqual(text, "first line \nsecond line")
        self.assertEqual(prompts, ["> ", "... "])

    def test_read_message_keeps_an_escaped_trailing_backslash(self) -> None:
        with patch("builtins.input", lambda prompt="": "path C:\\\\"):
            self.assertEqual(_read_message(), "path C:\\")

    def test_read_message_unwraps_a_bracketed_paste(self) -> None:
        answers = iter(["\x1b[200~def f():"])
        rest = io.StringIO("\n    return 1\x1b[201~")
        with (
            patch("builtins.input", lambda prompt="": next(answers)),
            patch("sys.stdin", rest),
        ):
            text = _read_message()

        self.assertEqual(text, "def f():\n    return 1")

    def test_read_message_keeps_text_typed_before_a_paste(self) -> None:
        pasted = "run \x1b[200~pytest -q\x1b[201~"
        with patch("builtins.input", lambda prompt="": pasted):
            self.assertEqual(_read_message(), "run pytest -q")

    def test_read_message_drains_a_paste_without_bracket_markers(self) -> None:
        answers = iter(["line one", "line two", "line three"])
        with (
            patch("builtins.input", lambda prompt="": next(answers)),
            patch("minimalcode.cli._input_pending", side_effect=[True, True, False]),
        ):
            text = _read_message()

        self.assertEqual(text, "line one\nline two\nline three")

    def test_interactive_pastes_a_clipboard_image_with_a_message(self) -> None:
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            vision = StubVisionClient()
            stub = StubAgent(workspace, vision_client=vision)
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(["", "what is this?", "/exit"])
            stderr = io.StringIO()
            with (
                patch("builtins.input", lambda prompt="": next(answers)),
                patch(
                    "minimalcode.clipboard.clipboard_image",
                    return_value=("image/png", png),
                ),
                redirect_stdout(io.StringIO()),
                redirect_stderr(stderr),
            ):
                code = _interactive(stub, args, settings, store, "fake", "model")

            self.assertEqual(code, 0)
            self.assertEqual(vision.calls, [("image/png", png, None)])
            self.assertEqual(len(stub.prompts), 1)
            self.assertIn("what is this?", stub.prompts[0])
            self.assertIn("[pasted image from clipboard: image/png", stub.prompts[0])
            self.assertIn("A tiny screenshot.", stub.prompts[0])
            self.assertIn("clipboard image attached", stderr.getvalue())

    def test_interactive_describes_a_pasted_image_without_text(self) -> None:
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace, vision_client=StubVisionClient())
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(["", "", "/exit"])
            with (
                patch("builtins.input", lambda prompt="": next(answers)),
                patch(
                    "minimalcode.clipboard.clipboard_image",
                    return_value=("image/png", png),
                ),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                code = _interactive(stub, args, settings, store, "fake", "model")

            self.assertEqual(code, 0)
            self.assertEqual(len(stub.prompts), 1)
            self.assertTrue(stub.prompts[0].startswith("[pasted image from clipboard:"))

    def test_interactive_ignores_an_empty_clipboard(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace, vision_client=StubVisionClient())
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(["", "hello", "/exit"])
            with (
                patch("builtins.input", lambda prompt="": next(answers)),
                patch("minimalcode.clipboard.clipboard_image", return_value=None),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                code = _interactive(stub, args, settings, store, "fake", "model")

            self.assertEqual(code, 0)
            self.assertEqual(stub.prompts, ["hello"])

    def test_interactive_does_not_read_clipboard_without_vision(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace)
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(["", "hello", "/exit"])
            with (
                patch("builtins.input", lambda prompt="": next(answers)),
                patch("minimalcode.clipboard.clipboard_image") as read,
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                code = _interactive(stub, args, settings, store, "fake", "model")

            self.assertEqual(code, 0)
            read.assert_not_called()
            self.assertEqual(stub.prompts, ["hello"])

    def test_interactive_keeps_the_message_when_the_image_fails(self) -> None:
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            vision = StubVisionClient(error=ProviderError("vision is down"))
            stub = StubAgent(workspace, vision_client=vision)
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(["", "keep this", "/exit"])
            stderr = io.StringIO()
            with (
                patch("builtins.input", lambda prompt="": next(answers)),
                patch(
                    "minimalcode.clipboard.clipboard_image",
                    return_value=("image/png", png),
                ),
                redirect_stdout(io.StringIO()),
                redirect_stderr(stderr),
            ):
                code = _interactive(stub, args, settings, store, "fake", "model")

            self.assertEqual(code, 0)
            self.assertEqual(stub.prompts, ["keep this"])
            self.assertIn("image paste failed: vision is down", stderr.getvalue())

    def test_interactive_forwards_a_multiline_message(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)
            stub = StubAgent(workspace)
            args = argparse.Namespace(
                no_session=True,
                max_turns=None,
                quiet=True,
                json_output=False,
                no_highlight=False,
            )
            answers = iter(["first \\", "second", "/exit"])
            with (
                patch("builtins.input", lambda prompt="": next(answers)),
                patch("minimalcode.cli._input_pending", return_value=False),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                code = _interactive(stub, args, settings, store, "fake", "model")

            self.assertEqual(code, 0)
            self.assertEqual(stub.prompts, ["first \nsecond"])

    def test_management_command_after_a_home_option(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / ".MinimalCode"
            ensure_config(home)
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = run(["--home", str(home), "config", "path"])
            self.assertEqual(code, 0)
            self.assertEqual(
                stdout.getvalue().strip(), str(home.resolve() / "settings.json")
            )

            # The word "config" used to become a prompt (a paid model turn that
            # also ran tools), so the only substitute for a management command
            # was a full model request.
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                self.assertEqual(run([f"--home={home}", "sessions"]), 0)
            self.assertEqual(stdout.getvalue(), "")

    def test_other_leading_options_still_make_a_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            provider = FakeCliProvider()
            stdout = io.StringIO()
            with (
                patch(
                    "minimalcode.provider.create_provider",
                    return_value=(provider, "fake", "fake-model"),
                ),
                redirect_stdout(stdout),
            ):
                code = run(
                    [
                        "--json",
                        "--no-session",
                        "--home",
                        str(home),
                        "--cwd",
                        str(workspace),
                        "sessions",
                    ]
                )
            self.assertEqual(code, 0)
            prompt = next(
                message["content"]
                for message in provider.messages
                if message["role"] == "user"
            )
            self.assertEqual(prompt, "sessions")

    def test_closed_stdout_pipe_exits_zero_without_noise(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / ".MinimalCode"
            ensure_config(home)
            command = [
                sys.executable,
                "-m",
                "minimalcode",
                "--home",
                str(home),
                "config",
                "show",
            ]
            baseline = subprocess.run(
                command, capture_output=True, check=False, cwd=str(repo_root)
            )
            self.assertEqual(baseline.returncode, 0)
            # The output has to exceed the 8 KiB stream buffer, otherwise the
            # broken pipe would only be noticed by the shutdown flush.
            self.assertGreater(len(baseline.stdout), 8192)

            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=str(repo_root),
            )
            try:
                assert process.stdout is not None
                process.stdout.close()
                assert process.stderr is not None
                stderr = process.stderr.read()
                code = process.wait(timeout=120)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=30)
                if process.stderr is not None:
                    process.stderr.close()

        # Windows reports this as EINVAL rather than EPIPE. The old handler
        # printed `error: [Errno 22] Invalid argument` and exited 2, then the
        # shutdown flush failed again and replaced the status with 120.
        self.assertEqual(code, 0)
        self.assertEqual(stderr, b"")

    def test_reader_closed_recognizes_a_broken_pipe(self) -> None:
        self.assertTrue(_reader_closed(OSError(errno.EPIPE, "broken pipe")))
        self.assertFalse(_reader_closed(OSError(errno.ENOENT, "missing", "file.txt")))
        self.assertFalse(_reader_closed(OSError(errno.EINVAL, "bad", "C:/x<y")))

    @unittest.skipUnless(
        os.name == "nt", "Windows reports a closed pipe as EINVAL, not EPIPE"
    )
    def test_reader_closed_accepts_windows_einval_only_for_a_pipe(self) -> None:
        read_fd, write_fd = os.pipe()
        stream = os.fdopen(write_fd, "w", encoding="utf-8")
        try:
            self.assertTrue(_standard_stream_is_pipe(stream))
            with patch.object(sys, "stdout", stream):
                self.assertTrue(_reader_closed(OSError(errno.EINVAL, "invalid")))
            with (
                patch.object(sys, "stdout", io.StringIO()),
                patch.object(sys, "stderr", io.StringIO()),
            ):
                self.assertFalse(_reader_closed(OSError(errno.EINVAL, "invalid")))
        finally:
            stream.close()
            os.close(read_fd)

    def test_discard_standard_streams_redirects_a_broken_pipe(self) -> None:
        read_fd, write_fd = os.pipe()
        stream = os.fdopen(write_fd, "w", encoding="utf-8")
        try:
            os.close(read_fd)
            with (
                patch.object(sys, "stdout", stream),
                patch.object(sys, "stderr", stream),
            ):
                _discard_standard_streams()
            # The descriptor now points at the null device, so neither the
            # explicit write nor the interpreter's final flush can fail.
            stream.write("discarded\n")
            stream.flush()
        finally:
            stream.close()

    @unittest.skipUnless(
        hasattr(os, "set_blocking"), "os.set_blocking needs Python 3.12 on Windows"
    )
    def test_buffered_partial_line_is_not_treated_as_a_message(self) -> None:
        from minimalcode import cli

        class FakeStdin:
            def __init__(self, fd: int, lines: list[str]) -> None:
                self.fd = fd
                self.lines = lines

            def fileno(self) -> int:
                return self.fd

            def readline(self) -> str:
                return self.lines.pop(0)

        read_fd, write_fd = os.pipe()
        fake = FakeStdin(read_fd, ["half", " line\n"])
        previous_fragment = cli._INPUT_FRAGMENT
        cli._INPUT_FRAGMENT = ""
        try:
            with patch.object(sys, "stdin", fake):
                self.assertIsNone(cli._read_buffered_line())
                self.assertEqual(cli._INPUT_FRAGMENT, "half")
                self.assertEqual(cli._read_buffered_line(), "half line\n")
            cli._INPUT_FRAGMENT = "half"
            with patch("builtins.input", return_value=" line"):
                self.assertEqual(cli._read_input_line(), "half line")
        finally:
            cli._INPUT_FRAGMENT = previous_fragment
            os.close(read_fd)
            os.close(write_fd)

    def test_buffered_line_degrades_without_set_blocking(self) -> None:
        # Windows before Python 3.12 has no ``os.set_blocking``; the console
        # probe uses ``msvcrt.kbhit`` there, so peeking must return "nothing
        # buffered" instead of raising AttributeError. ``create=True`` because
        # the attribute is absent on exactly the platforms this guards.
        from minimalcode import cli

        read_fd, write_fd = os.pipe()
        try:
            with patch.object(cli.os, "set_blocking", None, create=True):
                self.assertIsNone(cli._read_buffered_line())
        finally:
            os.close(read_fd)
            os.close(write_fd)


if __name__ == "__main__":
    unittest.main()


class StdioEncodingTests(unittest.TestCase):
    def test_stdio_is_pinned_to_utf8_for_pipes(self) -> None:
        # A Windows pipe defaults to the ANSI code page, which mangled every
        # non-ASCII task piped into `-p` and every answer piped out.
        recorded: list[dict[str, str]] = []

        class Stream:
            def reconfigure(self, **kwargs: str) -> None:
                recorded.append(kwargs)

        from minimalcode.cli import _configure_stdio

        fake = Stream()
        with (
            patch.object(sys, "stdin", fake),
            patch.object(sys, "stdout", fake),
            patch.object(sys, "stderr", fake),
        ):
            _configure_stdio()
        self.assertEqual(len(recorded), 3)
        for kwargs in recorded:
            self.assertEqual(kwargs, {"encoding": "utf-8", "errors": "replace"})


class SlashLikePasteTests(unittest.TestCase):
    def test_multiline_paste_starting_with_slash_reaches_the_model(self) -> None:
        # `/dev/null 相关脚本` typed or pasted into the REPL used to be dropped
        # as an unknown command instead of being sent to the model.
        prompts: list[str] = []

        class FakeAgent:
            session = SimpleNamespace(path=None)

            def run(self, text: str) -> AgentResult:
                prompts.append(text)
                return AgentResult(text="ok", completed=True)

        args = SimpleNamespace(quiet=True, json_output=False, no_session=True)
        from minimalcode.cli import _chat_loop

        pasted = "/dev/null 说明\n第二行"
        with (
            patch(
                "minimalcode.cli._read_message",
                side_effect=[pasted, EOFError()],
            ),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            _chat_loop(FakeAgent(), args, self._settings_for_agent(), None)
        self.assertEqual(prompts, [pasted])

    def _settings_for_agent(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return load_settings(Path(temp.name) / ".MinimalCode")


class WebModeTests(unittest.TestCase):
    """`--web` hands the same settings to the browser instead of the terminal."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / ".MinimalCode"

    def _run(self, argv: list[str]) -> int:
        with patch.object(sys.stdin, "isatty", return_value=True):
            return run([*argv, "--home", str(self.home)])

    def test_web_mode_serves_the_page_instead_of_a_turn(self) -> None:
        calls: list[tuple] = []

        def fake_serve(settings, workspace, **kwargs):
            calls.append((settings, workspace, kwargs))
            return 0

        with patch("minimalcode.webui.serve", fake_serve):
            code = self._run(["--web", "--model", "some-model"])
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        settings, workspace, kwargs = calls[0]
        self.assertEqual(workspace, Path.cwd().resolve())
        self.assertEqual(kwargs["model"], "some-model")
        self.assertIsNone(kwargs["thinking"])
        self.assertEqual(kwargs["host"], "127.0.0.1")
        self.assertEqual(kwargs["port"], 8090)
        self.assertFalse(kwargs["read_only"])
        self.assertTrue((self.home / "settings.json").exists())
        # ``home_dir`` resolves the home, and the CI temp directory is spelled
        # differently before and after that: macOS resolves ``/var`` to
        # ``/private/var`` and Windows resolves the 8.3 ``RUNNER~1`` to the long
        # ``runneradmin``. Compare against the same canonical spelling instead of
        # the path the test happened to build.
        self.assertEqual(settings.source, self.home.resolve() / "settings.json")

    def test_web_mode_forwards_the_thinking_override(self) -> None:
        calls: list[tuple] = []

        def fake_serve(settings, workspace, **kwargs):
            calls.append((settings, workspace, kwargs))
            return 0

        with patch("minimalcode.webui.serve", fake_serve):
            code = self._run(["--web", "--thinking", "high"])

        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][2]["thinking"], "high")

    def test_web_mode_rejects_a_prompt_or_a_session(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self._run(["--web", "hello"])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self._run(["--web", "--session", "abc"])

    def test_web_port_is_validated(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self._run(["--web", "--web-port", "70000"])
