"""DeepSeek-API-only features: gating, wire declarations, blocks, and routes.

The interesting failures here are silent: a server tool declared at an endpoint
that does not implement it, a search card that never reaches the page, or a read
link whose `signature` is dropped so the next turn forgets the page.
"""

from __future__ import annotations

import json
import unittest
from typing import Any

import httpx2

from minimalcode.deepseek import features, server_tools
from minimalcode.errors import ProviderError
from minimalcode.provider import OpenAICompatibleProvider

_API = "https://api.deepseek.com/v1"
_SERVER_TOOLS = {"enabled": True, "web_search": True, "read_url": True}
_MEDIA = {
    "enabled": True,
    "base_url": "https://api.deepseek.com",
    "ocr_path": "v1/tools/ocr",
    "asr_path": "v1/tools/asr",
    "tts_path": "v1/tools/tts",
    "files_path": "files",
}
_WEB_TOOLS = {
    "enabled": True,
    "base_url": "https://api.deepseek.com/v1/tools",
    "search_path": "search",
    "fetch_path": "fetch",
    "timeout_seconds": 30,
    "default_count": 5,
    "max_count": 50,
    "max_content_chars": 1000,
    "default_need_content": False,
    "min_rerank_score": 0,
    "headers": {},
}


def _config(**overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "protocol": "openai_chat",
        "base_url": _API,
        "api_key": "secret",
        "server_tools": dict(_SERVER_TOOLS),
        # These tests exercise the explicit conversation-only server path.
        # The agent default uses the standalone block and is covered separately.
        "web_tools": {**_WEB_TOOLS, "enabled": False},
        "media": dict(_MEDIA),
        "safety_check": {"level": "high"},
        "session_title": {"enabled": True},
    }
    config.update(overrides)
    return config


class MalformedContainerTests(unittest.TestCase):
    def test_chat_server_tool_containers_are_ignored(self) -> None:
        from minimalcode.provider.server_tools import chat_blocks

        for steps in (7, {"calls": 7}):
            with self.subTest(steps=steps):
                self.assertEqual(chat_blocks({"server_tool_calls": steps}), [])
        for calls in (7, {"call": {"type": "deepseek_web_search"}}):
            with self.subTest(calls=calls):
                self.assertEqual(
                    chat_blocks({"server_tool_calls": [{"calls": calls}]}), []
                )

    def test_citation_containers_are_ignored(self) -> None:
        from minimalcode.provider.server_tools import (
            anthropic_citations,
            responses_citations,
        )

        for raw in (7, {"url": "https://example.com"}):
            with self.subTest(raw=raw):
                self.assertEqual(
                    anthropic_citations([{"type": "text", "citations": raw}]), []
                )
                self.assertEqual(
                    responses_citations([{"content": [{"annotations": raw}]}]),
                    [],
                )
        self.assertEqual(responses_citations(7), [])
        self.assertEqual(responses_citations({"annotations": 7}), [])

    def test_chat_replay_ignores_a_non_object_page(self) -> None:
        from minimalcode.provider.server_tools import chat_replay

        for page in (7, "not a page", []):
            with self.subTest(page=page):
                replayed = chat_replay(
                    [
                        {
                            "id": "rl1",
                            "kind": "read_link",
                            "page": page,
                            "signature": "sig-1",
                        }
                    ]
                )
                call = replayed[0]["calls"][0]
                self.assertEqual(call["action"]["url"], "")
                self.assertEqual(call["page"], {})

    def test_malformed_source_containers_do_not_abort_activity(self) -> None:
        from minimalcode.provider.server_tools import activity

        for sources in (7, {"url": "https://example.com"}):
            with self.subTest(sources=sources):
                self.assertEqual(
                    activity({"kind": "search", "sources": sources}), "search"
                )


class CapabilityTests(unittest.TestCase):
    def test_another_endpoint_gets_none_of_it(self) -> None:
        config = _config(base_url="https://api.openai.com/v1")
        result = features(config)
        self.assertFalse(result["available"])
        self.assertIn("api.deepseek.com", result["reason"])
        self.assertEqual(server_tools(config), ())

    def test_the_documented_api_gets_the_whole_set(self) -> None:
        result = features(_config())
        self.assertTrue(result["available"])
        self.assertTrue(result["web_search"])
        self.assertTrue(result["read_url"])
        self.assertTrue(result["documents"])
        self.assertTrue(result["ocr"])
        self.assertTrue(result["asr"])
        self.assertTrue(result["tts"])
        self.assertFalse(result["search_api"])
        self.assertFalse(result["fetch_api"])
        self.assertTrue(result["safety"])

    def test_the_two_server_tools_switch_independently(self) -> None:
        config = _config(server_tools={"enabled": True, "web_search": False})
        self.assertEqual(server_tools(config), ("deepseek_read_url",))
        self.assertFalse(features(config)["web_search"])

    def test_an_untouched_media_block_reports_no_capability(self) -> None:
        result = features(_config(media={"enabled": False}))
        self.assertFalse(result["ocr"])
        self.assertFalse(result["documents"])


def _chat_reply() -> dict[str, Any]:
    return {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": "冰岛人口约 39.4 万。",
                    "annotations": [
                        {
                            "type": "url_citation",
                            "url_citation": {
                                "url": "https://example.com/a",
                                "title": "Statistics Iceland",
                                "start_index": 0,
                                "end_index": 4,
                            },
                        }
                    ],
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
                                        "queries": ["Iceland population"],
                                    },
                                    "status": "completed",
                                    "sources": [
                                        {
                                            "type": "url",
                                            "url": "https://example.com/r",
                                            "title": "Result",
                                            "snippet": "snip",
                                        }
                                    ],
                                },
                                {
                                    "index": 1,
                                    "id": "srvtoolu_rl_1",
                                    "type": "deepseek_read_url",
                                    "kind": "read_link",
                                    "action": {
                                        "type": "read_link",
                                        "url": "https://example.com/a",
                                    },
                                    "status": "completed",
                                    "page": {
                                        "url": "https://example.com/a",
                                        "title": "Statistics Iceland",
                                        "published_at": None,
                                    },
                                    "signature": "sig-1",
                                },
                            ],
                        }
                    ],
                },
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 3},
    }


class ChatServerToolTests(unittest.TestCase):
    def _provider(self, config: dict[str, Any], handler) -> OpenAICompatibleProvider:
        provider = OpenAICompatibleProvider(
            name="deepseek",
            config=config,
            model="deepseek-flash",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        self.addCleanup(provider.close)
        return provider

    def test_declarations_ride_after_the_function_tools(self) -> None:
        seen: list[dict[str, Any]] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(json.loads(request.content))
            return httpx2.Response(200, json=_chat_reply())

        provider = self._provider(_config(stream=False), handler)
        reply = provider.stream_chat(
            [{"role": "user", "content": "hi"}],
            tools=[
                {
                    "type": "function",
                    "function": {"name": "read", "parameters": {"type": "object"}},
                }
            ],
        )
        declarations = [tool for tool in seen[0]["tools"] if "function" not in tool]
        self.assertEqual(
            declarations,
            [
                {"type": "deepseek_web_search"},
                {"type": "deepseek_read_url"},
            ],
        )
        self.assertEqual(seen[0]["tool_choice"], "auto")
        kinds = [block["kind"] for block in reply.server_tools]
        self.assertEqual(kinds, ["search", "read_link"])
        self.assertEqual(reply.server_tools[0]["sources"][0]["title"], "Result")
        self.assertEqual(reply.citations[0]["url"], "https://example.com/a")

    def test_the_transcript_keeps_the_blocks_and_the_citation(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(200, json=_chat_reply())

        provider = self._provider(_config(stream=False), handler)
        reply = provider.stream_chat([{"role": "user", "content": "hi"}], tools=[])
        message = reply.as_message()
        self.assertIn("server_tools", message)
        self.assertIn("citations", message)

    def test_only_read_links_are_replayed(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            raise AssertionError("no request expected")

        provider = self._provider(_config(stream=False), handler)
        blocks = [
            {"id": "s1", "kind": "search", "action": {"type": "search"}},
            {
                "id": "r1",
                "kind": "read_link",
                "action": {"type": "read_link", "url": "https://example.com/a"},
                "page": {"url": "https://example.com/a", "title": "A"},
                "signature": "sig-1",
            },
        ]
        messages = provider._chat_messages(
            [
                {
                    "role": "assistant",
                    "content": "answer",
                    "server_tools": blocks,
                    "citations": [{"url": "https://example.com/a"}],
                }
            ]
        )
        replayed = messages[0]["server_tool_calls"]
        calls = replayed[0]["calls"]
        self.assertEqual([call["id"] for call in calls], ["r1"])
        self.assertEqual(calls[0]["signature"], "sig-1")
        self.assertNotIn("server_tools", messages[0])
        self.assertNotIn("citations", messages[0])

    def test_a_plain_completion_never_declares_them(self) -> None:
        seen: list[dict[str, Any]] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(json.loads(request.content))
            return httpx2.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": "summary"},
                        }
                    ]
                },
            )

        provider = self._provider(_config(stream=False), handler)
        provider.complete([{"role": "user", "content": "summarize"}])
        self.assertNotIn("tools", seen[0])

    def test_a_non_deepseek_endpoint_refuses_the_switch(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            raise AssertionError("no request expected")

        provider = self._provider(
            _config(base_url="https://api.openai.com/v1", stream=False), handler
        )
        self.assertEqual(provider.server_tools, ())
        with self.assertRaisesRegex(ProviderError, "api.deepseek.com"):
            provider.set_server_tools(["deepseek_web_search"])


class AnthropicServerToolTests(unittest.TestCase):
    def _provider(self, handler) -> OpenAICompatibleProvider:
        provider = OpenAICompatibleProvider(
            name="deepseek-anthropic",
            config=_config(protocol="anthropic_messages", stream=False),
            model="deepseek-flash",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        self.addCleanup(provider.close)
        return provider

    def test_blocks_and_citations_are_merged(self) -> None:
        seen: list[dict[str, Any]] = []
        body = {
            "content": [
                {
                    "type": "server_tool_use",
                    "id": "c1",
                    "name": "deepseek_web_search",
                    "input": {"action": "search", "queries": ["x"]},
                    "caller": {"type": "direct"},
                    "kind": "deep_search",
                },
                {
                    "type": "web_search_tool_result",
                    "tool_use_id": "c1",
                    "content": [
                        {
                            "type": "web_search_result",
                            "title": "T",
                            "url": "https://e.com/1",
                            "snippet": "s",
                        }
                    ],
                    "kind": "deep_search",
                },
                {
                    "type": "text",
                    "text": "答案",
                    "citations": [
                        {
                            "type": "web_search_result_location",
                            "url": "https://e.com/1",
                            "title": "T",
                        }
                    ],
                },
            ],
            "stop_reason": "end_turn",
        }

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(json.loads(request.content))
            return httpx2.Response(200, json=body)

        provider = self._provider(handler)
        reply = provider.stream_chat([{"role": "user", "content": "hi"}], tools=[])
        self.assertEqual(len(reply.server_tools), 1)
        block = reply.server_tools[0]
        self.assertEqual(block["status"], "completed")
        self.assertEqual(block["sources"][0]["url"], "https://e.com/1")
        self.assertEqual(reply.citations[0]["url"], "https://e.com/1")
        self.assertEqual(
            seen[0]["tools"],
            [
                {"type": "deepseek_web_search", "name": "deepseek_web_search"},
                {"type": "deepseek_read_url", "name": "deepseek_read_url"},
            ],
        )
        # A `file_id` document needs this beta on the same endpoint.
        self.assertEqual(provider.headers["anthropic-beta"], "files-api-2025-04-14")

    def test_a_read_link_is_replayed_with_its_signature(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            raise AssertionError("no request expected")

        provider = self._provider(handler)
        _, converted = provider._anthropic_messages(
            [
                {
                    "role": "assistant",
                    "content": "answer",
                    "server_tools": [
                        {
                            "id": "rl1",
                            "kind": "read_link",
                            "action": {
                                "type": "read_link",
                                "url": "https://example.com/a",
                            },
                            "page": {
                                "url": "https://example.com/a",
                                "title": "A",
                                "published_at": "2026-01-02",
                            },
                            "signature": "sig-1",
                        }
                    ],
                }
            ]
        )
        types = [block["type"] for block in converted[0]["content"]]
        self.assertEqual(types, ["server_tool_use", "web_fetch_tool_result", "text"])
        self.assertEqual(converted[0]["content"][1]["signature"], "sig-1")
        self.assertEqual(
            converted[0]["content"][0]["input"],
            {"action": "read_link", "url": "https://example.com/a"},
        )

    def test_raw_blocks_do_not_hide_a_replayed_read_link(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            raise AssertionError("no request expected")

        provider = self._provider(handler)
        _, converted = provider._anthropic_messages(
            [
                {
                    "role": "assistant",
                    "content": None,
                    "provider_content": [
                        {"type": "text", "text": "answer"},
                        {
                            "type": "tool_use",
                            "id": "toolu_1",
                            "name": "read",
                            "input": {"path": "README.md"},
                        },
                    ],
                    "tool_calls": [
                        {
                            "id": "toolu_1",
                            "type": "function",
                            "function": {
                                "name": "read",
                                "arguments": '{"path":"README.md"}',
                            },
                        }
                    ],
                    "server_tools": [
                        {
                            "id": "rl1",
                            "kind": "read_link",
                            "action": {
                                "type": "read_link",
                                "url": "https://example.com/a",
                            },
                            "page": {
                                "url": "https://example.com/a",
                                "title": "A",
                            },
                            "signature": "sig-1",
                        }
                    ],
                }
            ]
        )

        blocks = converted[0]["content"]
        self.assertEqual(
            [block["type"] for block in blocks],
            [
                "server_tool_use",
                "web_fetch_tool_result",
                "text",
                "tool_use",
            ],
        )
        self.assertEqual(blocks[1]["signature"], "sig-1")

    def test_malformed_replay_metadata_does_not_break_the_request(self) -> None:
        from minimalcode.provider.server_tools import (
            anthropic_replay,
            responses_replay,
        )

        blocks = [
            {
                "id": "rl1",
                "kind": "read_link",
                "action": [],
                "page": "not a page",
                "signature": "sig-1",
            }
        ]

        anthropic = anthropic_replay(blocks)
        responses = responses_replay(blocks)

        self.assertEqual(anthropic[0]["input"]["url"], "")
        self.assertEqual(responses[0]["action"]["url"], "")

    def test_malformed_server_tool_fields_do_not_abort_display(self) -> None:
        from minimalcode.provider.server_tools import activity, anthropic_blocks

        blocks = anthropic_blocks(
            [
                {
                    "type": "server_tool_use",
                    "id": "srvtoolu_1",
                    "name": "search",
                    "input": {"queries": ["kept"]},
                },
                {
                    "type": "web_search_tool_result",
                    "tool_use_id": "srvtoolu_1",
                    "content": [{"type": 7}],
                },
            ]
        )

        self.assertEqual(blocks[0]["status"], "completed")
        malformed = {
            "kind": "search",
            "action": {"queries": [None, {"nested": True}, "kept"]},
        }
        self.assertEqual(activity(malformed), "search: kept")


class ResponsesServerToolTests(unittest.TestCase):
    def test_items_are_parsed_and_declared(self) -> None:
        seen: list[dict[str, Any]] = []
        body = {
            "status": "completed",
            "output": [
                {
                    "type": "web_search_call",
                    "id": "ws1",
                    "status": "completed",
                    "kind": "read_link",
                    "action": {"type": "open_page", "url": "https://example.com/a"},
                    "page": {"url": "https://example.com/a", "title": "A"},
                    "signature": "sig-1",
                },
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "答案",
                            "annotations": [
                                {
                                    "type": "url_citation",
                                    "url": "https://example.com/a",
                                    "title": "A",
                                    "start_index": 0,
                                    "end_index": 2,
                                }
                            ],
                        }
                    ],
                },
            ],
        }

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(json.loads(request.content))
            return httpx2.Response(200, json=body)

        provider = OpenAICompatibleProvider(
            name="deepseek",
            config=_config(protocol="openai_responses", stream=False),
            model="deepseek-flash",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        self.addCleanup(provider.close)
        reply = provider.stream_chat([{"role": "user", "content": "hi"}], tools=[])
        self.assertEqual(reply.server_tools[0]["kind"], "read_link")
        self.assertEqual(reply.citations[0]["url"], "https://example.com/a")
        self.assertEqual(
            [tool for tool in seen[0]["tools"] if "function" not in tool],
            [{"type": "deepseek_web_search"}, {"type": "deepseek_read_url"}],
        )
        # Replaying puts the call item back before the answer.
        items = provider._responses_input(
            [
                {
                    "role": "assistant",
                    "content": "答案",
                    "server_tools": reply.server_tools,
                }
            ]
        )
        self.assertEqual(items[0]["type"], "web_search_call")
        self.assertEqual(items[0]["signature"], "sig-1")
        self.assertEqual(items[-1]["type"], "message")
        self.assertEqual(items[-1]["role"], "assistant")
