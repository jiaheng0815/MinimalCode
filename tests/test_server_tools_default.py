"""Agent-vs-Chatbot web routing for DeepSeek providers.

DeepSeek documents ``deepseek_web_search`` / ``deepseek_read_url`` for Chatbot
conversations. MinimalCode supplies client-side function tools, so its presets
use the standalone Search/Fetch APIs. These tests pin the precedence down: an
enabled ``web_tools`` block keeps the local pair visible, while an explicit
server-only configuration still bypasses the standalone client.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

import httpx2

from minimalcode.config import DEFAULT_SETTINGS, load_settings
from minimalcode.deepseek import declarations, features, migration_notice
from minimalcode.errors import ToolError
from minimalcode.provider import OpenAICompatibleProvider
from minimalcode.shell import detect_shell
from minimalcode.tools import ToolRuntime, available_tool_schemas
from minimalcode.tools.schemas import build_server_tool_schemas
from minimalcode.web import ProviderWebClient

_DEEPSEEK = DEFAULT_SETTINGS["providers"]["deepseek"]
_SEARCH_REQUEST = "/v1/tools/search"


def _web_block(*, enabled: bool) -> dict[str, Any]:
    """A complete ``web_tools`` block; the client rejects a partial one."""
    return {
        "enabled": enabled,
        "base_url": "https://api.deepseek.com/v1/tools",
        "search_path": "search",
        "fetch_path": "fetch",
        "timeout_seconds": 30,
        "default_count": 5,
        "max_count": 5,
        "max_content_chars": 100,
        "headers": {},
    }


def _wire_config(**overrides: Any) -> dict[str, Any]:
    """A DeepSeek provider config that never reaches the network."""
    config: dict[str, Any] = {
        "protocol": "openai_chat",
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "secret",
        "stream": False,
        "server_tools": {"enabled": True, "web_search": True, "read_url": True},
        "web_tools": _web_block(enabled=False),
    }
    config.update(overrides)
    return config


def _reply_with_search() -> dict[str, Any]:
    """A Chat reply in which the service searched on the model's behalf."""
    return {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": "冰岛人口约 39.4 万。",
                    "server_tool_calls": [
                        {
                            "index": 0,
                            "reasoning_content": "",
                            "calls": [
                                {
                                    "index": 0,
                                    "id": "srvtoolu_s_1",
                                    "type": "deepseek_web_search",
                                    "kind": "search",
                                    "action": {
                                        "type": "search",
                                        "queries": ["Iceland"],
                                    },
                                    "status": "completed",
                                    "sources": [
                                        {
                                            "type": "url",
                                            "url": "https://example.com/a",
                                            "title": "Statistics Iceland",
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                },
            }
        ]
    }


class AllowListTests(unittest.TestCase):
    def test_allowing_only_web_search_does_not_look_like_a_typo(self) -> None:
        """`tools.allow: [web_search]` stays valid even with server tools on.

        The name is still a dispatcher tool, so the allowlist resolves without a
        configuration error; the local schema is simply replaced by the
        server-side one, which needs no entry in `tools.allow`.
        """
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / "home"
            workspace = Path(temp) / "project"
            workspace.mkdir()
            home.mkdir()
            (home / "settings.json").write_text(
                json.dumps({"tools": {"allow": ["web_search", "read"]}}),
                encoding="utf-8",
            )
            settings = load_settings(home)
            client = ProviderWebClient("deepseek", _wire_config())
            try:
                runtime = ToolRuntime(
                    settings,
                    workspace,
                    detect_shell(),
                    web_client=client,
                    server_tools=("deepseek_web_search", "deepseek_read_url"),
                )
                allowed = runtime.allowed_tools
                names = {
                    tool["function"]["name"]
                    for tool in available_tool_schemas(
                        runtime.web_client,
                        allowed=allowed,
                        server_tools=runtime.server_tools,
                    )
                }
            finally:
                client.close()
        self.assertEqual(allowed, frozenset({"web_search", "read"}))
        self.assertEqual(names, {"read"})


class DefaultConfigTests(unittest.TestCase):
    def test_deepseek_defaults_use_the_top_level_web_provider(self) -> None:
        # Web search lives outside the chat provider now. DeepSeek is the
        # first auto candidate; a DeepSeek chat resolves to the built-in free
        # server tools while another chat provider pays for the standalone API.
        self.assertNotIn("web_tools", _DEEPSEEK)
        root = DEFAULT_SETTINGS["web_tools"]
        self.assertEqual(root["provider"], "auto")
        self.assertTrue(root["providers"]["deepseek"]["enabled"])
        server = _DEEPSEEK["server_tools"]
        self.assertTrue(server["enabled"])
        self.assertTrue(server["web_search"])
        self.assertTrue(server["read_url"])

        capability = features(_DEEPSEEK)
        self.assertTrue(capability["web_search"])
        self.assertTrue(capability["read_url"])
        self.assertFalse(capability["search_api"])
        self.assertFalse(capability["fetch_api"])

    def test_deepseek_server_tools_cover_the_free_web_path(self) -> None:
        """Server-side tools are the free default even beside a legacy block."""
        config = _wire_config(web_tools=_web_block(enabled=True))
        self.assertEqual(
            declarations(config),
            [{"type": "deepseek_web_search"}, {"type": "deepseek_read_url"}],
        )
        self.assertEqual(
            build_server_tool_schemas(config),
            [{"type": "deepseek_web_search"}, {"type": "deepseek_read_url"}],
        )

        capability = features(config)
        self.assertTrue(capability["web_search"])
        self.assertTrue(capability["read_url"])
        self.assertTrue(capability["search_api"])
        self.assertTrue(capability["fetch_api"])

    def test_declarations_are_tool_entries_not_function_schemas(self) -> None:
        config = _wire_config(web_tools=_web_block(enabled=False))
        self.assertEqual(
            declarations(config),
            [{"type": "deepseek_web_search"}, {"type": "deepseek_read_url"}],
        )
        self.assertEqual(
            build_server_tool_schemas(config),
            [{"type": "deepseek_web_search"}, {"type": "deepseek_read_url"}],
        )

    def test_a_provider_without_server_tools_declares_nothing(self) -> None:
        for name in ("openrouter", "groq"):
            config = DEFAULT_SETTINGS["providers"][name]
            self.assertEqual(declarations(config), [], name)
            self.assertFalse(features(config)["web_search"], name)


class SchemaSelectionTests(unittest.TestCase):
    def _names(self, config: dict[str, Any]) -> set[str]:
        client = ProviderWebClient("deepseek", config)
        try:
            return {
                tool["function"]["name"]
                for tool in available_tool_schemas(
                    client,
                    server_tools=tuple(
                        entry["type"] for entry in build_server_tool_schemas(config)
                    ),
                )
            }
        finally:
            client.close()

    def test_server_tools_hide_the_local_web_pair(self) -> None:
        names = self._names(_wire_config())
        self.assertNotIn("web_search", names)
        self.assertNotIn("web_fetch", names)

    def test_the_top_level_deepseek_block_advertises_the_local_web_pair(self) -> None:
        config = dict(DEFAULT_SETTINGS["web_tools"]["providers"]["deepseek"])
        config["api_key"] = "secret"
        names = self._names(config)
        self.assertIn("web_search", names)
        self.assertIn("web_fetch", names)
        names = self._names(config)
        self.assertIn("web_search", names)
        self.assertIn("web_fetch", names)

    def test_explicitly_enabling_web_tools_brings_the_pair_back(self) -> None:
        config = _wire_config(
            server_tools={"enabled": False},
            web_tools=_web_block(enabled=True),
        )
        self.assertEqual(build_server_tool_schemas(config), [])
        names = self._names(config)
        self.assertIn("web_search", names)
        self.assertIn("web_fetch", names)

    def test_an_openai_chat_provider_keeps_its_local_tools(self) -> None:
        config = {
            "protocol": "openai_chat",
            "base_url": "https://openrouter.ai/api/v1",
            "api_key": "secret",
            "web_tools": _web_block(enabled=True),
        }
        self.assertEqual(build_server_tool_schemas(config), [])
        self.assertIn("web_search", self._names(config))


class NoLocalRequestTests(unittest.TestCase):
    def test_a_server_side_search_never_posts_to_the_search_api(self) -> None:
        seen: list[str] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(request.url.path)
            return httpx2.Response(200, json=_reply_with_search())

        provider = OpenAICompatibleProvider(
            name="deepseek",
            config=_wire_config(),
            model="deepseek-flash",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        self.addCleanup(provider.close)
        reply = provider.stream_chat([{"role": "user", "content": "hi"}], tools=[])
        self.assertEqual(reply.server_tools[0]["kind"], "search")
        self.assertEqual(seen, ["/v1/chat/completions"])
        self.assertNotIn(_SEARCH_REQUEST, seen)

    def test_dispatch_refuses_a_replayed_local_call(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            workspace = Path(temp)
            settings = load_settings(workspace / ".MinimalCode")
            # The standalone client is on here to prove the refusal is about the
            # server-side tool, not about a missing endpoint.
            client = ProviderWebClient(
                "deepseek", _wire_config(web_tools=_web_block(enabled=True))
            )
            try:
                runtime = ToolRuntime(
                    settings,
                    workspace,
                    detect_shell(),
                    web_client=client,
                    server_tools=("deepseek_web_search", "deepseek_read_url"),
                )
                self.assertTrue(runtime.web_enabled)
                for name, arguments in (
                    ("web_search", {"query": "iceland"}),
                    ("web_fetch", {"url": "https://example.com"}),
                ):
                    with (
                        self.subTest(tool=name),
                        self.assertRaisesRegex(ToolError, "server-side tool"),
                    ):
                        runtime.dispatch(name, arguments)
            finally:
                client.close()

    def test_without_server_tools_the_local_call_still_works(self) -> None:
        seen: list[str] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(request.url.path)
            return httpx2.Response(
                200, json={"results": [{"title": "R", "url": "https://example.com"}]}
            )

        with tempfile.TemporaryDirectory() as temp:
            workspace = Path(temp)
            settings = load_settings(workspace / ".MinimalCode")
            client = ProviderWebClient(
                "custom",
                {
                    "base_url": "https://provider.test",
                    "api_key": "secret",
                    "web_tools": _web_block(enabled=True),
                },
                transport=httpx2.MockTransport(handler),
            )
            try:
                runtime = ToolRuntime(
                    settings, workspace, detect_shell(), web_client=client
                )
                result = runtime.dispatch("web_search", {"query": "x", "count": 1})
            finally:
                client.close()
        self.assertEqual(result["results"][0]["title"], "R")
        self.assertEqual(seen, [_SEARCH_REQUEST])


class MigrationNoticeTests(unittest.TestCase):
    def test_old_and_new_web_paths_are_both_silent(self) -> None:
        # Server-side tools are the free default now, and provider-scoped
        # legacy blocks are translated at route time; nothing needs a notice.
        self.assertIsNone(
            migration_notice(
                _wire_config(
                    server_tools={"enabled": True}, web_tools={"enabled": False}
                )
            )
        )
        self.assertIsNone(migration_notice(_DEEPSEEK))
        self.assertIsNone(
            migration_notice(_wire_config(web_tools=_web_block(enabled=True)))
        )
        self.assertIsNone(
            migration_notice(
                {
                    "protocol": "openai_chat",
                    "base_url": "https://openrouter.ai/api/v1",
                    "web_tools": {"enabled": True},
                }
            )
        )


class ChatPayloadTests(unittest.TestCase):
    def test_the_agent_path_does_not_attach_server_tool_declarations(self) -> None:
        payloads: list[dict[str, Any]] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            payloads.append(json.loads(request.content))
            return httpx2.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": "ok"},
                        }
                    ]
                },
            )

        provider = OpenAICompatibleProvider(
            name="deepseek",
            config=_wire_config(web_tools=_web_block(enabled=True)),
            model="deepseek-flash",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        self.addCleanup(provider.close)
        provider.stream_chat(
            [{"role": "user", "content": "hi"}],
            tools=[
                {
                    "type": "function",
                    "function": {"name": "read", "parameters": {"type": "object"}},
                }
            ],
        )
        self.assertEqual(
            [tool for tool in payloads[0]["tools"] if "function" not in tool],
            [{"type": "deepseek_web_search"}, {"type": "deepseek_read_url"}],
        )


class WarningTests(unittest.TestCase):
    """The old startup notice is obsolete and stays silent."""

    def _capture(self, config: dict[str, Any], *, quiet: bool = False) -> str:
        import io

        from minimalcode.cli import _warn_web_routing

        stream = io.StringIO()
        _warn_web_routing(config, quiet=quiet, stream=stream)
        return stream.getvalue()

    def test_legacy_and_default_configurations_stay_silent(self) -> None:
        text = self._capture(
            _wire_config(server_tools={"enabled": True}, web_tools={"enabled": False})
        )
        self.assertEqual(text, "")
        self.assertEqual(self._capture(_DEEPSEEK), "")
        old = _wire_config(server_tools={"enabled": True}, web_tools={"enabled": False})
        self.assertEqual(self._capture(old, quiet=True), "")
