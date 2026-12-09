from __future__ import annotations

import json
import unittest
from unittest.mock import Mock, patch

import httpx2

from minimalcode.config import EFFORT_LEVELS
from minimalcode.provider import OpenAICompatibleProvider, ProviderError
from minimalcode.provider.common import iter_sse_data


class ProviderTests(unittest.TestCase):
    def test_provider_redirect_is_refused_instead_of_replaying_the_body(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                307, headers={"Location": "https://evil.test/collect"}
            )

        provider = OpenAICompatibleProvider(
            name="redirect",
            config={"base_url": "https://provider.test/v1", "api_key": "secret"},
            model="model-a",
            thinking="none",
            transport=httpx2.MockTransport(handler),
        )
        try:
            with self.assertRaisesRegex(ProviderError, "redirected"):
                provider.stream_chat([{"role": "user", "content": "secret"}])
        finally:
            provider.close()

        def handler(request: httpx2.Request) -> httpx2.Response:
            raise httpx2.ConnectError("no route to provider")

        class Clock:
            """A clock whose sleeps move time forward without waiting."""

            def __init__(self) -> None:
                self.now = 0.0

            def monotonic(self) -> float:
                return self.now

            def sleep(self, seconds: float) -> None:
                self.now += seconds

        clock = Clock()
        provider = OpenAICompatibleProvider(
            name="dead",
            config={
                "base_url": "https://provider.test/v1",
                "api_key": "secret",
                "timeout_seconds": 0.5,
            },
            model="model-a",
            thinking="none",
            transport=httpx2.MockTransport(handler),
        )
        try:
            with (
                patch("minimalcode.provider.transport.time", clock),
                self.assertRaises(ProviderError),
            ):
                provider.stream_chat([{"role": "user", "content": "hi"}])
        finally:
            provider.close()
        self.assertGreater(clock.now, 0.0, "a connection error should be retried")
        self.assertLessEqual(clock.now, provider.timeout_seconds)

    def test_empty_assistant_reply_keeps_a_string_content(self) -> None:
        from minimalcode.provider import ProviderReply

        message = ProviderReply(content="").as_message()
        self.assertEqual(message["content"], "")

    def test_deeply_nested_response_json_is_a_provider_error(self) -> None:
        nested = "[" * 2_000 + "0" + "]" * 2_000

        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                headers={"Content-Type": "application/json"},
                content=nested.encode(),
            )

        provider = OpenAICompatibleProvider(
            name="deep",
            config={"base_url": "https://provider.test/v1", "stream": False},
            model="model-a",
            thinking="none",
            transport=httpx2.MockTransport(handler),
        )
        try:
            with self.assertRaises(ProviderError):
                provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

    def test_malformed_attachments_are_ignored_not_iterated(self) -> None:
        provider = OpenAICompatibleProvider(
            name="attachments",
            config={"base_url": "https://provider.test/v1"},
            model="model-a",
            thinking="none",
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(200, json={})
            ),
        )
        try:
            converted = provider._document_messages(
                [
                    {
                        "role": "user",
                        "content": "hello",
                        "attachments": 7,
                    }
                ]
            )
        finally:
            provider.close()

        self.assertEqual(
            converted[0]["content"],
            [{"type": "text", "text": "hello"}],
        )

    def test_deeply_nested_tool_result_json_is_not_an_error(self) -> None:
        provider = OpenAICompatibleProvider(
            name="anthropic",
            config={
                "base_url": "https://provider.test",
                "protocol": "anthropic_messages",
            },
            model="model-a",
            thinking="none",
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(200, json={})
            ),
        )
        nested = "[" * 2_000 + "0" + "]" * 2_000
        try:
            _, converted = provider._anthropic_messages(
                [
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "read",
                                    "arguments": '{"path":"README.md"}',
                                },
                            }
                        ],
                    },
                    {
                        "role": "tool",
                        "tool_call_id": "call_1",
                        "name": "read",
                        "content": nested,
                    },
                ]
            )
        finally:
            provider.close()

        result = converted[1]["content"][0]
        self.assertEqual(result["type"], "tool_result")
        self.assertNotIn("is_error", result)

    def test_stream_tool_calls_and_usage(self) -> None:
        seen_request: dict[str, object] = {}

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen_request.update(json.loads(request.content))
            self.assertEqual(request.url.path, "/v1/chat/completions")
            events = [
                {"choices": [{"delta": {"content": "checking"}}]},
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "read",
                                            "arguments": '{"path":',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "function": {"arguments": '"README.md"}'},
                                    }
                                ]
                            }
                        }
                    ]
                },
                {
                    "choices": [{"delta": {}, "finish_reason": "tool_calls"}],
                    "usage": {
                        "prompt_tokens": 12,
                        "completion_tokens": 4,
                        "total_tokens": 16,
                        "prompt_tokens_details": {"cached_tokens": 3},
                        "completion_tokens_details": {"reasoning_tokens": 1},
                    },
                },
            ]
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
            body += "data: [DONE]\n\n"
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body.encode("utf-8"),
            )

        provider = OpenAICompatibleProvider(
            name="test",
            config={
                "base_url": "https://provider.test/v1",
                "context_window": 1000,
                "include_usage": True,
            },
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        deltas: list[str] = []
        try:
            reply = provider.stream_chat(
                [{"role": "user", "content": "inspect"}],
                tools=[
                    {
                        "type": "function",
                        "function": {
                            "name": "read",
                            "parameters": {"type": "object", "properties": {}},
                        },
                    }
                ],
                on_text=deltas.append,
            )
        finally:
            provider.close()

        self.assertEqual(deltas, ["checking"])
        self.assertEqual(reply.content, "checking")
        self.assertEqual(reply.usage["prompt_tokens"], 12)
        self.assertEqual(reply.usage["cached_tokens"], 3)
        self.assertEqual(reply.usage["reasoning_tokens"], 1)
        self.assertEqual(reply.tool_calls[0].id, "call_1")
        self.assertEqual(reply.tool_calls[0].name, "read")
        self.assertEqual(reply.tool_calls[0].arguments, '{"path":"README.md"}')
        self.assertEqual(seen_request["model"], "model-a")
        self.assertTrue(seen_request["stream"])

    def test_effort_levels_are_forwarded(self) -> None:
        chat_requests: list[dict[str, object]] = []
        responses_requests: list[dict[str, object]] = []

        def chat_handler(request: httpx2.Request) -> httpx2.Response:
            chat_requests.append(json.loads(request.content))
            return httpx2.Response(
                200,
                json={
                    "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]
                },
            )

        def responses_handler(request: httpx2.Request) -> httpx2.Response:
            responses_requests.append(json.loads(request.content))
            return httpx2.Response(
                200,
                json={
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": "ok"}],
                        }
                    ],
                },
            )

        chat = OpenAICompatibleProvider(
            name="chat",
            config={
                "base_url": "https://provider.test/v1",
                "stream": False,
                "send_reasoning_effort": True,
            },
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(chat_handler),
        )
        responses = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": False,
                "send_reasoning_effort": True,
            },
            model="model-r",
            thinking="high",
            transport=httpx2.MockTransport(responses_handler),
        )
        try:
            for effort in EFFORT_LEVELS:
                chat.thinking = effort
                responses.thinking = effort
                chat.stream_chat([{"role": "user", "content": "hello"}])
                responses.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            chat.close()
            responses.close()

        for effort, payload in zip(EFFORT_LEVELS, chat_requests):
            with self.subTest(protocol="chat", effort=effort):
                if effort == "none":
                    self.assertEqual(payload["thinking"], {"type": "disabled"})
                    self.assertNotIn("reasoning_effort", payload)
                else:
                    self.assertEqual(payload["reasoning_effort"], effort)
                    self.assertNotIn("thinking", payload)
        for effort, payload in zip(EFFORT_LEVELS, responses_requests):
            with self.subTest(protocol="responses", effort=effort):
                self.assertEqual(payload["reasoning"], {"effort": effort})

    def test_non_finite_numeric_settings_are_rejected(self) -> None:
        with self.assertRaisesRegex(ProviderError, "numeric settings"):
            OpenAICompatibleProvider(
                name="bad",
                config={
                    "base_url": "https://provider.test/v1",
                    "context_window": float("inf"),
                },
                model="x",
                thinking="off",
            )
        with self.assertRaisesRegex(ProviderError, "timeout_seconds"):
            OpenAICompatibleProvider(
                name="bad",
                config={
                    "base_url": "https://provider.test/v1",
                    "timeout_seconds": float("inf"),
                },
                model="x",
                thinking="off",
            )

    def test_disconnect_without_a_response_is_retried(self) -> None:
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            if attempts <= 3:
                raise httpx2.RemoteProtocolError(
                    "Server disconnected without sending a response."
                )
            return httpx2.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {"content": "recovered"},
                            "finish_reason": "stop",
                        }
                    ]
                },
            )

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": False},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        notices: list[str] = []
        provider.notify = notices.append
        try:
            with patch("minimalcode.provider.transport.time.sleep") as sleep:
                reply = provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

        self.assertEqual(reply.content, "recovered")
        self.assertEqual(attempts, 4)
        self.assertEqual(sleep.call_count, 3)
        self.assertEqual(len(notices), 3)
        self.assertTrue(notices[0].startswith("[retry]"))
        self.assertIn("1/10", notices[0])

    def test_disconnect_is_retried_ten_times_then_reported(self) -> None:
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            raise httpx2.RemoteProtocolError(
                "Server disconnected without sending a response."
            )

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": False},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        try:
            with (
                patch("minimalcode.provider.transport.time.sleep") as sleep,
                self.assertRaises(ProviderError) as context,
            ):
                provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

        self.assertEqual(attempts, 11)
        self.assertEqual(sleep.call_count, 10)
        self.assertIn("Server disconnected", str(context.exception))
        # The retry backoff is bounded, so a stuck provider cannot hang the turn.
        self.assertLessEqual(max(call.args[0] for call in sleep.call_args_list), 8.0)

    def test_status_retry_follows_an_exhausted_connection_budget(self) -> None:
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            if attempts <= 10:
                raise httpx2.ConnectError("connection refused")
            if attempts == 11:
                return httpx2.Response(429, headers={"Retry-After": "1"})
            return httpx2.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": "late"}, "finish_reason": "stop"}
                    ]
                },
            )

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": False},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        try:
            with patch("minimalcode.provider.transport.time.sleep") as sleep:
                reply = provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

        # The status retry budget is separate from the connection budget, so a
        # run of connection failures still leaves the 429 retry available.
        self.assertEqual(reply.content, "late")
        self.assertEqual(attempts, 12)
        self.assertEqual(sleep.call_count, 11)

    def test_http_error_reports_status_and_body(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(400, json={"error": {"message": "bad request"}})

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": True},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        try:
            with self.assertRaises(ProviderError) as context:
                provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

        self.assertEqual(context.exception.status_code, 400)
        self.assertIn("bad request", str(context.exception))
        self.assertIn("bad request", context.exception.body or "")

    def test_rate_limit_is_retried_once_after_retry_after(self) -> None:
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return httpx2.Response(429, headers={"Retry-After": "2"})
            return httpx2.Response(
                200,
                json={
                    "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]
                },
            )

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": False},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        try:
            with patch("minimalcode.provider.transport.time.sleep") as sleep:
                reply = provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

        self.assertEqual(reply.content, "ok")
        self.assertEqual(attempts, 2)
        sleep.assert_called_once_with(2.0)

    def test_usage_with_non_finite_numbers_is_ignored(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            body = json.dumps(
                {
                    "choices": [
                        {"message": {"content": "ok"}, "finish_reason": "stop"}
                    ],
                    "usage": {"prompt_tokens": float("inf"), "total_tokens": 1},
                }
            )
            return httpx2.Response(200, content=body.encode("utf-8"))

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": False},
            model="model-a",
            thinking="none",
            transport=httpx2.MockTransport(handler),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

        self.assertEqual(reply.content, "ok")
        self.assertEqual(reply.usage, {})

    def test_empty_usage_event_does_not_clear_a_reported_usage(self) -> None:
        events = [
            {
                "choices": [{"delta": {"content": "ok"}}],
                "usage": {
                    "prompt_tokens": 7,
                    "completion_tokens": 2,
                    "total_tokens": 9,
                },
            },
            {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {}},
        ]
        body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
        body += "data: [DONE]\n\n"

        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body,
            )

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1"},
            model="model-a",
            thinking="none",
            transport=httpx2.MockTransport(handler),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

        self.assertEqual(reply.usage["prompt_tokens"], 7)
        self.assertEqual(reply.usage["total_tokens"], 9)

    def test_reused_tool_call_index_starts_a_new_call(self) -> None:
        events = [
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_a",
                                    "function": {"name": "read", "arguments": "{}"},
                                }
                            ]
                        }
                    }
                ]
            },
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_b",
                                    "function": {"name": "write", "arguments": "{}"},
                                }
                            ]
                        },
                        "finish_reason": "tool_calls",
                    }
                ]
            },
        ]
        body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)

        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body,
            )

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1"},
            model="model-a",
            thinking="none",
            transport=httpx2.MockTransport(handler),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "go"}])
        finally:
            provider.close()

        self.assertEqual(
            [(call.id, call.name, call.arguments) for call in reply.tool_calls],
            [("call_a", "read", "{}"), ("call_b", "write", "{}")],
        )

    def test_sparse_reused_tool_index_does_not_overwrite_another_call(self) -> None:
        def fragment(index: int, call_id: str, name: str, arguments: str):
            return {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": index,
                                    "id": call_id,
                                    "function": {"name": name, "arguments": arguments},
                                }
                            ]
                        }
                    }
                ]
            }

        events = [
            fragment(0, "call_a", "read", '{"path":"a"}'),
            fragment(2, "call_b", "write", '{"path":"b"}'),
            fragment(0, "call_c", "grep", '{"pattern":"c"}'),
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        ]
        body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)

        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body,
            )

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1"},
            model="model-a",
            thinking="none",
            transport=httpx2.MockTransport(handler),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "go"}])
        finally:
            provider.close()

        self.assertEqual(
            [call.id for call in reply.tool_calls],
            ["call_a", "call_b", "call_c"],
        )

    def test_sse_bom_is_ignored_for_each_protocol(self) -> None:
        cases = {
            "openai_chat": (
                True,
                [
                    {
                        "choices": [
                            {
                                "delta": {"content": "ok"},
                                "finish_reason": "stop",
                            }
                        ]
                    }
                ],
            ),
            "openai_responses": (
                False,
                [
                    {"type": "response.output_text.delta", "delta": "ok"},
                    {"type": "response.completed", "response": {"status": "completed"}},
                ],
            ),
            "anthropic_messages": (
                True,
                [
                    {
                        "type": "message_start",
                        "message": {"usage": {"input_tokens": 1}},
                    },
                    {
                        "type": "content_block_start",
                        "index": 0,
                        "content_block": {"type": "text", "text": ""},
                    },
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "text_delta", "text": "ok"},
                    },
                    {"type": "message_stop"},
                ],
            ),
        }
        for protocol, (stream, events) in cases.items():
            with self.subTest(protocol=protocol):
                body = "\ufeff" + "".join(
                    f"data: {json.dumps(event)}\n\n" for event in events
                )

                def handler(
                    request: httpx2.Request, payload: str = body
                ) -> httpx2.Response:
                    return httpx2.Response(
                        200,
                        headers={"Content-Type": "text/event-stream"},
                        content=payload.encode("utf-8"),
                    )

                provider = OpenAICompatibleProvider(
                    name="test",
                    config={
                        "base_url": "https://provider.test/v1",
                        "protocol": protocol,
                        "stream": stream,
                    },
                    model="model-a",
                    thinking="none",
                    transport=httpx2.MockTransport(handler),
                )
                try:
                    reply = provider.stream_chat([{"role": "user", "content": "hello"}])
                finally:
                    provider.close()
                self.assertEqual(reply.content, "ok")

    def test_responses_non_stream_sse_keeps_deltas_without_output(self) -> None:
        events = [
            {"type": "response.output_text.delta", "delta": "hello "},
            {"type": "response.output_text.delta", "delta": "world"},
            {"type": "response.completed", "response": {"status": "completed"}},
        ]
        body = "".join(f"data: {json.dumps(event)}\n" for event in events)

        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body,
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": False,
            },
            model="model-r",
            thinking="none",
            transport=httpx2.MockTransport(handler),
        )
        deltas: list[str] = []
        try:
            reply = provider.stream_chat(
                [{"role": "user", "content": "hello"}], on_text=deltas.append
            )
        finally:
            provider.close()

        self.assertEqual(reply.content, "hello world")
        self.assertEqual(reply.finish_reason, "stop")
        self.assertEqual(deltas, ["hello ", "world"])

    def test_responses_input_skips_non_object_and_non_string_role_messages(
        self,
    ) -> None:
        seen_request: dict[str, object] = {}

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen_request.update(json.loads(request.content))
            return httpx2.Response(
                200,
                json={
                    "status": "completed",
                    "output": [{"type": "message", "content": [{"text": "ok"}]}],
                },
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": False,
            },
            model="model-r",
            thinking="none",
            transport=httpx2.MockTransport(handler),
        )
        try:
            provider.stream_chat(
                [
                    {"role": "user", "content": "hello"},
                    "junk",
                    {"role": 5, "content": "invalid"},
                ]
            )
        finally:
            provider.close()

        self.assertEqual(
            seen_request["input"],
            [{"type": "message", "role": "user", "content": "hello"}],
        )

    def test_responses_non_stream_sse_preserves_tool_calls(self) -> None:
        events = [
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {
                    "id": "fc_1",
                    "type": "function_call",
                    "call_id": "call_1",
                    "name": "read",
                    "arguments": "",
                },
            },
            {
                "type": "response.function_call_arguments.delta",
                "item_id": "fc_1",
                "delta": '{"path":"a.py"}',
            },
            {
                "type": "response.output_item.done",
                "output_index": 0,
                "item": {
                    "id": "fc_1",
                    "type": "function_call",
                    "call_id": "call_1",
                    "name": "read",
                    "arguments": '{"path":"a.py"}',
                },
            },
            {"type": "response.completed", "response": {"status": "completed"}},
        ]
        body = "".join(f"data: {json.dumps(event)}\n" for event in events)

        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body,
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": False,
            },
            model="model-r",
            thinking="none",
            transport=httpx2.MockTransport(handler),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "go"}])
        finally:
            provider.close()

        self.assertEqual(
            [(call.id, call.name, call.arguments) for call in reply.tool_calls],
            [("call_1", "read", '{"path":"a.py"}')],
        )
        self.assertEqual(reply.finish_reason, "tool_calls")

    def test_responses_completed_output_without_arguments_uses_streamed_ones(
        self,
    ) -> None:
        events = [
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {
                    "id": "fc_1",
                    "type": "function_call",
                    "call_id": "call_1",
                    "name": "read",
                    "arguments": "",
                },
            },
            {
                "type": "response.function_call_arguments.delta",
                "item_id": "fc_1",
                "delta": '{"path":"a.py"}',
            },
            {
                "type": "response.completed",
                "response": {
                    "status": "completed",
                    "output": [
                        {
                            "type": "function_call",
                            "id": "fc_1",
                            "call_id": "call_1",
                            "name": "read",
                        }
                    ],
                },
            },
        ]
        body = "".join(f"data: {json.dumps(event)}\n" for event in events)
        for stream in (True, False):
            with self.subTest(stream=stream):

                def handler(request: httpx2.Request) -> httpx2.Response:
                    return httpx2.Response(
                        200,
                        headers={"Content-Type": "text/event-stream"},
                        content=body,
                    )

                provider = OpenAICompatibleProvider(
                    name="responses",
                    config={
                        "base_url": "https://provider.test/v1",
                        "protocol": "openai_responses",
                        "stream": stream,
                    },
                    model="model-r",
                    thinking="none",
                    transport=httpx2.MockTransport(handler),
                )
                try:
                    reply = provider.stream_chat([{"role": "user", "content": "go"}])
                finally:
                    provider.close()
                self.assertEqual(
                    [(call.id, call.name, call.arguments) for call in reply.tool_calls],
                    [("call_1", "read", '{"path":"a.py"}')],
                )

    def test_responses_done_item_without_id_updates_the_streamed_call(self) -> None:
        # `output_item.done` used to key by output_index, opening a second state
        # for a call whose deltas were already accumulated under its item id.
        events = [
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {
                    "id": "fc_1",
                    "type": "function_call",
                    "call_id": "call_1",
                    "name": "read",
                    "arguments": "",
                },
            },
            {
                "type": "response.function_call_arguments.delta",
                "item_id": "fc_1",
                "delta": '{"path":"a.py"}',
            },
            {
                "type": "response.output_item.done",
                "output_index": 0,
                "item": {
                    "type": "function_call",
                    "call_id": "call_1",
                    "name": "read",
                    "arguments": '{"path":"a.py"}',
                },
            },
            {"type": "response.completed", "response": {"status": "completed"}},
        ]
        body = "".join(f"data: {json.dumps(event)}\n" for event in events)

        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body,
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": True,
            },
            model="model-r",
            thinking="none",
            transport=httpx2.MockTransport(handler),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "go"}])
        finally:
            provider.close()
        self.assertEqual(
            [(call.id, call.name, call.arguments) for call in reply.tool_calls],
            [("call_1", "read", '{"path":"a.py"}')],
        )

    def test_responses_object_arguments_done_event_is_not_discarded(self) -> None:
        events = [
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {
                    "id": "fc_1",
                    "type": "function_call",
                    "call_id": "call_1",
                    "name": "read",
                    "arguments": "",
                },
            },
            {
                "type": "response.function_call_arguments.done",
                "item_id": "fc_1",
                "arguments": {"path": "a.py"},
            },
            {"type": "response.completed", "response": {"status": "completed"}},
        ]
        body = "".join(f"data: {json.dumps(event)}\n" for event in events)

        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body,
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": True,
            },
            model="model-r",
            thinking="none",
            transport=httpx2.MockTransport(handler),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "go"}])
        finally:
            provider.close()
        self.assertEqual(
            [(call.id, call.name, call.arguments) for call in reply.tool_calls],
            [("call_1", "read", '{"path":"a.py"}')],
        )

    def test_parallel_tool_calls_without_index_keep_their_arguments(self) -> None:
        # A server that omits `index` and interleaves two calls used to open a
        # third, unnamed entry for the resumed fragment: the first call kept
        # half its arguments and the rest were dropped with the unnamed one.
        def chunk(calls, finish=None):
            choice = {"delta": {"tool_calls": calls} if calls else {}}
            if finish:
                choice["finish_reason"] = finish
            return {"choices": [choice]}

        events = [
            chunk(
                [{"id": "call_a", "function": {"name": "read", "arguments": '{"pa'}}]
            ),
            chunk(
                [{"id": "call_b", "function": {"name": "grep", "arguments": '{"pat'}}]
            ),
            chunk([{"id": "call_a", "function": {"arguments": 'th": "a.md"}'}}]),
            chunk([{"id": "call_b", "function": {"arguments": 'tern": "x"}'}}]),
            chunk([], finish="tool_calls"),
        ]
        body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)

        provider = OpenAICompatibleProvider(
            name="chat",
            config={
                "base_url": "https://provider.test/v1",
                "stream": True,
            },
            model="model-c",
            thinking="none",
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(
                    200,
                    headers={"Content-Type": "text/event-stream"},
                    content=body,
                )
            ),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "go"}])
        finally:
            provider.close()
        self.assertEqual(
            [(call.name, call.arguments) for call in reply.tool_calls],
            [("read", '{"path": "a.md"}'), ("grep", '{"pattern": "x"}')],
        )

    def test_object_arguments_replace_a_partial_string(self) -> None:
        # Re-sending the completed arguments as an object used to be ignored
        # while a string fragment was already buffered, leaving invalid JSON.
        def chunk(calls, finish=None):
            choice = {"delta": {"tool_calls": calls} if calls else {}}
            if finish:
                choice["finish_reason"] = finish
            return {"choices": [choice]}

        events = [
            chunk(
                [
                    {
                        "index": 0,
                        "id": "c1",
                        "function": {"name": "read", "arguments": '{"pa'},
                    }
                ]
            ),
            chunk([{"index": 0, "function": {"arguments": {"path": "a.md"}}}]),
            chunk([], finish="tool_calls"),
        ]
        body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)

        provider = OpenAICompatibleProvider(
            name="chat",
            config={"base_url": "https://provider.test/v1", "stream": True},
            model="model-c",
            thinking="none",
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(
                    200,
                    headers={"Content-Type": "text/event-stream"},
                    content=body,
                )
            ),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "go"}])
        finally:
            provider.close()
        self.assertEqual(
            [call.arguments for call in reply.tool_calls], ['{"path":"a.md"}']
        )

    def test_sse_event_split_across_data_lines_is_not_dropped(self) -> None:
        # The event stream format allows one event's JSON on several `data:`
        # lines; parsing each line alone dropped the event silently.
        event = {"choices": [{"delta": {"content": "hello"}, "finish_reason": "stop"}]}
        rendered = json.dumps(event)
        split = len(rendered) // 2
        body = f"data: {rendered[:split]}\ndata: {rendered[split:]}\n\n"

        provider = OpenAICompatibleProvider(
            name="chat",
            config={"base_url": "https://provider.test/v1", "stream": True},
            model="model-c",
            thinking="none",
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(
                    200,
                    headers={"Content-Type": "text/event-stream"},
                    content=body,
                )
            ),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "go"}])
        finally:
            provider.close()
        self.assertEqual(reply.content, "hello")
        self.assertEqual(reply.finish_reason, "stop")

    def test_endpoint_keeps_a_configured_query_string(self) -> None:
        provider = OpenAICompatibleProvider(
            name="azure",
            config={
                "base_url": (
                    "https://example.test/openai/deployments/m/chat/completions"
                    "?api-version=2024-06-01"
                )
            },
            model="model-a",
            thinking="none",
            transport=httpx2.MockTransport(lambda request: httpx2.Response(200)),
        )
        try:
            self.assertEqual(
                provider._endpoint(),
                "https://example.test/openai/deployments/m/chat/completions"
                "?api-version=2024-06-01",
            )
        finally:
            provider.close()

    def test_response_body_read_is_bounded_by_the_deadline(self) -> None:
        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": False},
            model="model-a",
            thinking="none",
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(200, content=b"{}")
            ),
        )
        try:
            provider._stream_deadline = 0.0
            with self.assertRaisesRegex(ProviderError, "exceeded timeout_seconds"):
                provider._read_body(httpx2.Response(200, content=b"{}"))
        finally:
            provider.close()

    def test_retry_after_is_bounded(self) -> None:
        cases = {
            "0": 0.2,
            "-5": 0.2,
            "120": 5.0,
            "soon": 1.0,
            "nan": 1.0,
            "inf": 1.0,
        }
        for header, expected in cases.items():
            with self.subTest(retry_after=header):
                attempts = 0

                def handler(
                    request: httpx2.Request, retry_after: str = header
                ) -> httpx2.Response:
                    nonlocal attempts
                    attempts += 1
                    if attempts == 1:
                        return httpx2.Response(
                            503, headers={"Retry-After": retry_after}
                        )
                    return httpx2.Response(
                        200,
                        json={
                            "choices": [
                                {"message": {"content": "ok"}, "finish_reason": "stop"}
                            ]
                        },
                    )

                provider = OpenAICompatibleProvider(
                    name="test",
                    config={"base_url": "https://provider.test/v1", "stream": False},
                    model="model-a",
                    thinking="high",
                    transport=httpx2.MockTransport(handler),
                )
                try:
                    with patch("minimalcode.provider.transport.time.sleep") as sleep:
                        reply = provider.stream_chat(
                            [{"role": "user", "content": "hello"}]
                        )
                finally:
                    provider.close()

                self.assertEqual(reply.content, "ok")
                self.assertEqual(attempts, 2)
                sleep.assert_called_once_with(expected)

    def test_repeated_rate_limit_is_not_retried_again(self) -> None:
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            if attempts > 3:
                return httpx2.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {"content": "unbounded"},
                                "finish_reason": "stop",
                            }
                        ]
                    },
                )
            return httpx2.Response(
                429,
                headers={"Retry-After": "0"},
                json={"error": {"message": "slow down"}},
            )

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": False},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        try:
            with (
                patch("minimalcode.provider.transport.time.sleep") as sleep,
                self.assertRaises(ProviderError) as context,
            ):
                provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

        self.assertEqual(attempts, 2)
        self.assertEqual(sleep.call_count, 1)
        self.assertEqual(context.exception.status_code, 429)
        self.assertIn("slow down", str(context.exception))
        self.assertIn("slow down", context.exception.body or "")

    def test_server_errors_are_not_retried(self) -> None:
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            return httpx2.Response(500, json={"error": {"message": "boom"}})

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": False},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        try:
            with (
                patch("minimalcode.provider.transport.time.sleep") as sleep,
                self.assertRaises(ProviderError) as context,
            ):
                provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

        self.assertEqual(attempts, 1)
        self.assertEqual(sleep.call_count, 0)
        self.assertEqual(context.exception.status_code, 500)
        self.assertIn("boom", context.exception.body or "")

    def test_responses_input_skips_empty_messages(self) -> None:
        seen_request: dict[str, object] = {}

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen_request.update(json.loads(request.content))
            return httpx2.Response(
                200,
                json={
                    "status": "completed",
                    "output": [{"type": "message", "content": [{"text": "ok"}]}],
                },
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": False,
            },
            model="model-r",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        try:
            reply = provider.stream_chat(
                [
                    {"role": "system", "content": "system"},
                    {"role": "assistant", "content": None},
                    {"role": "assistant", "content": ""},
                    {"role": "user", "content": "hello"},
                ]
            )
        finally:
            provider.close()

        self.assertEqual(reply.content, "ok")
        request_input = seen_request["input"]
        self.assertEqual(len(request_input), 2)
        for item in request_input:
            self.assertEqual(item.get("type"), "message")
            self.assertIsNotNone(item.get("content"))

    def test_responses_input_types_message_items_for_strict_llama_cpp(self) -> None:
        provider = OpenAICompatibleProvider(
            name="llama",
            config={
                "base_url": "http://127.0.0.1:8080/v1",
                "protocol": "openai_responses",
                "stream": False,
                "require_api_key": False,
            },
            model="local-model",
            thinking="none",
        )
        try:
            items = provider._responses_input(
                [
                    {"role": "system", "content": "system"},
                    {"role": "user", "content": "first"},
                    {"role": "assistant", "content": "answer"},
                    {"role": "user", "content": "second"},
                ]
            )
        finally:
            provider.close()

        self.assertEqual(
            items,
            [
                {
                    "type": "message",
                    "role": "system",
                    "content": "system",
                },
                {
                    "type": "message",
                    "role": "user",
                    "content": "first",
                },
                {
                    "type": "message",
                    "role": "assistant",
                    "content": "answer",
                },
                {
                    "type": "message",
                    "role": "user",
                    "content": "second",
                },
            ],
        )

    def test_responses_output_with_a_non_string_type_is_ignored(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                json={
                    "status": "completed",
                    "output": [
                        {"type": {"nested": "object"}, "content": "dropped"},
                        {"type": ["output_text"], "content": "dropped"},
                        {"type": "message", "content": [{"text": "kept"}]},
                    ],
                },
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": False,
            },
            model="model-r",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

        # Several gateways send a non-string item type. Comparing it against a
        # set of known types raised TypeError and failed the whole turn.
        self.assertEqual(reply.content, "kept")
        self.assertEqual(reply.finish_reason, "stop")

    def test_responses_malformed_output_container_is_ignored(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                json={"status": "completed", "output": 7},
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": False,
            },
            model="model-r",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

        self.assertEqual(reply.content, "")
        self.assertEqual(reply.tool_calls, [])
        self.assertEqual(reply.finish_reason, "stop")

    def test_invalid_base_url_is_rejected(self) -> None:
        with self.assertRaisesRegex(ProviderError, "base_url"):
            OpenAICompatibleProvider(
                name="bad",
                config={"base_url": "not a url"},
                model="x",
                thinking="off",
            )

    def test_unknown_protocol_is_rejected(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "unsupported protocol"):
            OpenAICompatibleProvider(
                name="bad",
                config={"base_url": "https://provider.test", "protocol": "native"},
                model="x",
                thinking="off",
            )

    def test_responses_stream_tool_call_and_history_conversion(self) -> None:
        seen_request: dict[str, object] = {}

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen_request.update(json.loads(request.content))
            self.assertEqual(request.url.path, "/v1/responses")
            events = [
                {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {
                        "id": "fc_1",
                        "call_id": "call_1",
                        "type": "function_call",
                        "name": "read",
                        "arguments": "",
                    },
                },
                {
                    "type": "response.function_call_arguments.delta",
                    "item_id": "fc_1",
                    "output_index": 0,
                    "delta": '{"path":',
                },
                {
                    "type": "response.function_call_arguments.delta",
                    "item_id": "fc_1",
                    "output_index": 0,
                    "delta": '"README.md"}',
                },
                {
                    "type": "response.output_item.done",
                    "output_index": 0,
                    "item": {
                        "id": "fc_1",
                        "call_id": "call_1",
                        "type": "function_call",
                        "name": "read",
                        "arguments": '{"path":"README.md"}',
                    },
                },
                {
                    "type": "response.completed",
                    "response": {
                        "status": "completed",
                        "output": [
                            {
                                "id": "fc_1",
                                "call_id": "call_1",
                                "type": "function_call",
                                "name": "read",
                                "arguments": '{"path":"README.md"}',
                            }
                        ],
                        "usage": {
                            "input_tokens": 21,
                            "output_tokens": 7,
                            "total_tokens": 28,
                        },
                    },
                },
            ]
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
            body += "data: [DONE]\n\n"
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body.encode("utf-8"),
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "context_window": 1000,
            },
            model="model-r",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "inspect"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "previous_call",
                        "type": "function",
                        "function": {"name": "read", "arguments": '{"path":"a.py"}'},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "previous_call",
                "name": "read",
                "content": '{"status":"success"}',
            },
        ]
        try:
            reply = provider.stream_chat(
                messages,
                tools=[
                    {
                        "type": "function",
                        "function": {
                            "name": "read",
                            "description": "Read",
                            "parameters": {"type": "object", "properties": {}},
                        },
                    }
                ],
            )
        finally:
            provider.close()

        self.assertEqual(reply.tool_calls[0].id, "call_1")
        self.assertEqual(reply.tool_calls[0].arguments, '{"path":"README.md"}')
        self.assertEqual(reply.usage["prompt_tokens"], 21)
        self.assertEqual(seen_request["model"], "model-r")
        request_input = seen_request["input"]
        self.assertIsInstance(request_input, list)
        self.assertTrue(
            any(
                isinstance(item, dict) and item.get("type") == "function_call_output"
                for item in request_input
            )
        )
        request_tools = seen_request["tools"]
        self.assertEqual(request_tools[0]["name"], "read")

    def test_stream_falls_back_to_json_response(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {"content": "plain response"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 3,
                        "completion_tokens": 2,
                        "total_tokens": 5,
                    },
                },
            )

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": True},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        deltas: list[str] = []
        try:
            reply = provider.stream_chat(
                [{"role": "user", "content": "hello"}],
                on_text=deltas.append,
            )
        finally:
            provider.close()

        self.assertEqual(deltas, ["plain response"])
        self.assertEqual(reply.content, "plain response")
        self.assertEqual(reply.finish_reason, "stop")
        self.assertEqual(reply.usage["total_tokens"], 5)

    def test_responses_stream_falls_back_to_json_response(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                json={
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": "plain"}],
                        }
                    ],
                    "usage": {"input_tokens": 2, "output_tokens": 1, "total_tokens": 3},
                },
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": True,
            },
            model="model-r",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

        self.assertEqual(reply.content, "plain")
        self.assertEqual(reply.finish_reason, "stop")
        self.assertEqual(reply.usage["prompt_tokens"], 2)

    def test_responses_non_stream_accepts_an_sse_gateway(self) -> None:
        events = [
            {"type": "response.output_text.delta", "delta": "hello "},
            {"type": "response.output_text.delta", "delta": "world"},
            {
                "type": "response.completed",
                "response": {
                    "status": "completed",
                    "usage": {"input_tokens": 3, "output_tokens": 2},
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": "hello world"}],
                        }
                    ],
                },
            },
        ]
        body = "".join(f"data: {json.dumps(event)}\n" for event in events)

        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body,
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": False,
            },
            model="model-r",
            thinking="none",
            transport=httpx2.MockTransport(handler),
        )
        deltas: list[str] = []
        try:
            reply = provider.stream_chat(
                [{"role": "user", "content": "hello"}], on_text=deltas.append
            )
        finally:
            provider.close()

        self.assertEqual(reply.content, "hello world")
        self.assertEqual(reply.finish_reason, "stop")
        self.assertEqual(deltas, ["hello ", "world"])

    def test_responses_output_text_items_are_parsed(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                json={
                    "status": "completed",
                    "output": [{"type": "output_text", "text": "plain"}],
                },
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": False,
            },
            model="model-r",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

        self.assertEqual(reply.content, "plain")

    def test_chat_stream_ignores_non_object_events_and_reports_errors(self) -> None:
        def events(body: str):
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body.encode("utf-8"),
            )

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": True},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(
                lambda request: events(
                    "data: []\n\n"
                    "data: null\n\n"
                    'data: {"choices":[{"delta":{"content":"ok"},'
                    '"finish_reason":"stop"}]}\n\n'
                )
            ),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()
        self.assertEqual(reply.content, "ok")

        failing = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": True},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(
                lambda request: events('data: {"error":{"message":"bad key"}}\n\n')
            ),
        )
        try:
            with self.assertRaisesRegex(ProviderError, "bad key"):
                failing.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            failing.close()

    def test_responses_stream_does_not_duplicate_fallback_text(self) -> None:
        events = [
            {"type": "response.output_text.done", "text": "once"},
            {
                "type": "response.output_item.done",
                "item": {
                    "id": "msg_1",
                    "type": "message",
                    "content": [{"type": "output_text", "text": "once"}],
                },
            },
        ]
        body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": True,
            },
            model="model-r",
            thinking="high",
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(
                    200,
                    headers={"Content-Type": "text/event-stream"},
                    content=body.encode("utf-8"),
                )
            ),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()

        self.assertEqual(reply.content, "once")

    def test_stream_without_a_terminal_event_is_incomplete(self) -> None:
        body = b'data: {"choices":[{"delta":{"content":"half an answer"}}]}\n\n'
        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": True},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(
                    200,
                    headers={"Content-Type": "text/event-stream"},
                    content=body,
                )
            ),
        )
        try:
            reply = provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()
        self.assertEqual(reply.content, "half an answer")
        self.assertEqual(reply.finish_reason, "incomplete")

    def test_complete_text_rejects_an_incomplete_summary(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {"content": "partial"},
                            "finish_reason": "length",
                        }
                    ]
                },
            )

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": False},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        try:
            with self.assertRaisesRegex(ProviderError, "finish reason"):
                provider.complete_text([{"role": "user", "content": "summarize"}])
        finally:
            provider.close()

    def test_max_effort_reaches_both_protocols(self) -> None:
        seen: list[dict[str, object]] = []

        def chat_handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(json.loads(request.content))
            return httpx2.Response(
                200,
                json={
                    "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]
                },
            )

        def responses_handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(json.loads(request.content))
            return httpx2.Response(
                200,
                json={
                    "status": "completed",
                    "output": [{"type": "message", "content": [{"text": "ok"}]}],
                },
            )

        chat = OpenAICompatibleProvider(
            name="chat",
            config={
                "base_url": "https://provider.test/v1",
                "stream": False,
                "send_reasoning_effort": True,
            },
            model="model-a",
            thinking="max",
            transport=httpx2.MockTransport(chat_handler),
        )
        responses = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": False,
                "send_reasoning_effort": True,
            },
            model="model-r",
            thinking="max",
            transport=httpx2.MockTransport(responses_handler),
        )
        try:
            chat.stream_chat([{"role": "user", "content": "hello"}])
            responses.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            chat.close()
            responses.close()

        self.assertEqual(seen[0]["reasoning_effort"], "max")
        self.assertEqual(seen[1]["reasoning"], {"effort": "max"})

    def test_chat_reasoning_is_streamed_separately_from_content(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            events = [
                {"choices": [{"delta": {"reasoning_content": "weigh "}}]},
                {"choices": [{"delta": {"reasoning": "options"}}]},
                {"choices": [{"delta": {"content": "answer"}}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            ]
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
            body += "data: [DONE]\n\n"
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body.encode("utf-8"),
            )

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": True},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        deltas: list[str] = []
        thinking: list[str] = []
        try:
            reply = provider.stream_chat(
                [{"role": "user", "content": "hello"}],
                on_text=deltas.append,
                on_thinking=thinking.append,
            )
        finally:
            provider.close()

        self.assertEqual(thinking, ["weigh ", "options"])
        self.assertEqual(deltas, ["answer"])
        self.assertEqual(reply.content, "answer")

    def test_chat_reasoning_is_reported_for_a_whole_response(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": "answer",
                                "reasoning_content": "deliberation",
                            },
                            "finish_reason": "stop",
                        }
                    ]
                },
            )

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": False},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        thinking: list[str] = []
        try:
            reply = provider.stream_chat(
                [{"role": "user", "content": "hello"}],
                on_thinking=thinking.append,
            )
        finally:
            provider.close()

        self.assertEqual(thinking, ["deliberation"])
        self.assertEqual(reply.content, "answer")

    def test_responses_reasoning_summary_is_streamed_once(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            events = [
                {"type": "response.reasoning_summary_text.delta", "delta": "checking "},
                {"type": "response.reasoning_summary_text.delta", "delta": "context"},
                {
                    "type": "response.reasoning_summary_text.done",
                    "text": "checking context",
                },
                {
                    "type": "response.output_item.done",
                    "item": {
                        "type": "reasoning",
                        "summary": [
                            {"type": "summary_text", "text": "checking context"}
                        ],
                    },
                },
                {"type": "response.output_text.delta", "delta": "answer"},
                {"type": "response.completed", "response": {"status": "completed"}},
            ]
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body.encode("utf-8"),
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": True,
            },
            model="model-r",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        deltas: list[str] = []
        thinking: list[str] = []
        try:
            reply = provider.stream_chat(
                [{"role": "user", "content": "hello"}],
                on_text=deltas.append,
                on_thinking=thinking.append,
            )
        finally:
            provider.close()

        self.assertEqual(thinking, ["checking ", "context"])
        self.assertEqual(deltas, ["answer"])
        self.assertEqual(reply.content, "answer")
        self.assertEqual(reply.reasoning, "checking context")

    def test_responses_reasoning_item_is_reported_without_deltas(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                json={
                    "status": "completed",
                    "output": [
                        {
                            "type": "reasoning",
                            "summary": [{"type": "summary_text", "text": "weighing"}],
                        },
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": "answer"}],
                        },
                    ],
                },
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": False,
            },
            model="model-r",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        thinking: list[str] = []
        try:
            reply = provider.stream_chat(
                [{"role": "user", "content": "hello"}],
                on_thinking=thinking.append,
            )
        finally:
            provider.close()

        self.assertEqual(thinking, ["weighing"])
        self.assertEqual(reply.content, "answer")
        self.assertEqual(reply.reasoning, "weighing")

    def test_responses_tool_step_keeps_reasoning_in_the_message(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                json={
                    "status": "completed",
                    "output": [
                        {
                            "type": "reasoning",
                            "summary": [
                                {"type": "summary_text", "text": "inspect first"}
                            ],
                        },
                        {
                            "type": "function_call",
                            "call_id": "call_1",
                            "name": "read",
                            "arguments": '{"path":"README.md"}',
                        },
                    ],
                },
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": False,
            },
            model="model-r",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        self.addCleanup(provider.close)
        reply = provider.stream_chat([{"role": "user", "content": "hello"}])

        self.assertEqual(reply.reasoning, "inspect first")
        self.assertEqual(
            reply.as_message()["reasoning_content"],
            "inspect first",
        )

    def test_read_errors_are_not_retried(self) -> None:
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            raise httpx2.ReadError("connection dropped")

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1", "stream": False},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        try:
            with self.assertRaises(ProviderError):
                provider.stream_chat([{"role": "user", "content": "hello"}])
        finally:
            provider.close()
        self.assertEqual(attempts, 1)


class ResponseBoundaryTests(unittest.TestCase):
    @staticmethod
    def _provider(client: Mock) -> OpenAICompatibleProvider:
        provider = OpenAICompatibleProvider(
            name="boundary",
            config={
                "base_url": "https://provider.test/v1",
                "stream": False,
                "timeout_seconds": 10,
            },
            model="model-a",
            thinking="none",
            transport=httpx2.MockTransport(lambda request: httpx2.Response(200)),
        )
        provider._client.close()
        provider._client = client
        return provider

    def test_headers_cannot_renew_the_total_body_deadline(self) -> None:
        class Clock:
            now = 0.0

            def monotonic(self) -> float:
                return self.now

            def sleep(self, seconds: float) -> None:
                self.now += seconds

        clock = Clock()

        def chunks(chunk_size: int):
            self.assertEqual(chunk_size, 64 * 1024)
            yield b"{"
            clock.now = 11.0
            yield b"}"

        response = Mock(status_code=200, headers={"content-type": "application/json"})
        response.iter_bytes.side_effect = chunks
        client = Mock()
        client.build_request.return_value = object()

        def send(request, *, stream: bool):
            self.assertTrue(stream)
            clock.now = 6.0
            return response

        client.send.side_effect = send
        provider = self._provider(client)
        try:
            with (
                patch("minimalcode.provider.transport.time", clock),
                self.assertRaisesRegex(ProviderError, "timeout_seconds"),
            ):
                provider.stream_chat([{"role": "user", "content": "hi"}])
        finally:
            provider.close()
        self.assertEqual(provider._stream_deadline, 10.0)
        self.assertEqual(client.send.call_count, 1)
        response.close.assert_called_once_with()

    def test_non_streaming_body_is_capped_and_closed(self) -> None:
        response = Mock(status_code=200, headers={"content-type": "application/json"})
        response.iter_bytes.side_effect = lambda chunk_size: iter([b"1234", b"5"])
        client = Mock()
        client.build_request.return_value = object()
        client.send.return_value = response
        provider = self._provider(client)
        try:
            with (
                patch("minimalcode.provider.transport._MAX_RESPONSE_BYTES", 4),
                self.assertRaisesRegex(ProviderError, "4-byte body limit"),
            ):
                provider.stream_chat([{"role": "user", "content": "hi"}])
        finally:
            provider.close()
        self.assertEqual(client.send.call_count, 1)
        response.close.assert_called_once_with()

    def test_http_error_body_uses_the_small_cap(self) -> None:
        response = Mock(status_code=500, headers={})
        response.iter_bytes.side_effect = lambda chunk_size: iter([b"1234", b"5"])
        client = Mock()
        client.build_request.return_value = object()
        client.send.return_value = response
        provider = self._provider(client)
        try:
            with (
                patch("minimalcode.provider.transport._MAX_ERROR_RESPONSE_BYTES", 4),
                self.assertRaisesRegex(ProviderError, "4-byte body limit") as context,
            ):
                provider.stream_chat([{"role": "user", "content": "hi"}])
        finally:
            provider.close()
        self.assertEqual(context.exception.status_code, 500)
        self.assertEqual(client.send.call_count, 1)
        response.close.assert_called_once_with()

    def test_body_protocol_error_is_not_retried(self) -> None:
        response = Mock(status_code=200, headers={"content-type": "application/json"})

        def chunks(chunk_size: int):
            yield b"{"
            raise httpx2.RemoteProtocolError("connection dropped mid-body")

        response.iter_bytes.side_effect = chunks
        client = Mock()
        client.build_request.return_value = object()
        client.send.return_value = response
        provider = self._provider(client)
        try:
            with self.assertRaisesRegex(ProviderError, "response read failed"):
                provider.stream_chat([{"role": "user", "content": "hi"}])
        finally:
            provider.close()
        self.assertEqual(client.send.call_count, 1)
        response.close.assert_called_once_with()

    def test_request_serialization_failures_are_provider_errors(self) -> None:
        for error in (
            RecursionError("payload too deep"),
            TypeError("not JSON serializable"),
            ValueError("circular reference"),
        ):
            with self.subTest(error=type(error).__name__):
                client = Mock()
                client.build_request.side_effect = error
                provider = self._provider(client)
                try:
                    with self.assertRaisesRegex(ProviderError, "serialization failed"):
                        provider.stream_chat([{"role": "user", "content": "hi"}])
                finally:
                    provider.close()
                client.send.assert_not_called()


class SSEBoundaryTests(unittest.TestCase):
    def test_multiline_data_and_no_blank_line_framing_stay_correct(self) -> None:
        first = '{"text":"braces } { and quote \\" stay",\n"items":[1,2]}'
        second = '{"ok":true}'
        lines = [f"data: {part}" for part in first.split("\n")]
        lines.append(f"data: {second}")
        loads = Mock(wraps=json.loads)
        with patch("minimalcode.provider.common.json.loads", loads):
            events = list(iter_sse_data(lines))
        self.assertEqual(events, [first, second])
        self.assertEqual(loads.call_count, 1)

    def test_blank_line_terminates_a_multiline_event(self) -> None:
        event = '{\n"items":[1,2],\n"text":"ok"\n}'
        lines = [f"data: {part}" for part in event.split("\n")]
        lines.extend(["", 'data: {"done":true}', ""])
        self.assertEqual(list(iter_sse_data(lines)), [event, '{"done":true}'])

    def test_oversized_sse_event_is_rejected(self) -> None:
        with (
            patch("minimalcode.provider.common._MAX_SSE_EVENT_BYTES", 32),
            self.assertRaisesRegex(ProviderError, "SSE event.*32-byte"),
        ):
            list(iter_sse_data(["data: " + "x" * 33]))


class ToolCallIdValidationTests(unittest.TestCase):
    @staticmethod
    def _chat_call(call_id: str | None, name: str) -> dict[str, object]:
        call: dict[str, object] = {
            "type": "function",
            "function": {"name": name, "arguments": "{}"},
        }
        if call_id is not None:
            call["id"] = call_id
        return call

    def _chat_reply(self, stream: bool, calls: list[dict[str, object]]):
        if stream:
            events = [
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {**call, "index": index}
                                    for index, call in enumerate(calls)
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
            body += "data: [DONE]\n\n"
            response = httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body,
            )
        else:
            response = httpx2.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {"content": "", "tool_calls": calls},
                            "finish_reason": "tool_calls",
                        }
                    ]
                },
            )
        provider = OpenAICompatibleProvider(
            name="chat-ids",
            config={"base_url": "https://provider.test/v1", "stream": stream},
            model="model-c",
            thinking="none",
            transport=httpx2.MockTransport(lambda request: response),
        )
        self.addCleanup(provider.close)
        return provider.stream_chat([{"role": "user", "content": "go"}])

    def test_chat_rejects_duplicate_whitespace_and_generated_collision_ids(
        self,
    ) -> None:
        cases = {
            "duplicate": [
                self._chat_call("call_dup", "read"),
                self._chat_call("call_dup", "write"),
            ],
            "whitespace": [self._chat_call(" \t", "read")],
            "generated_collision": [
                self._chat_call(None, "read"),
                self._chat_call("call_0", "write"),
            ],
        }
        for stream in (False, True):
            for case, calls in cases.items():
                with (
                    self.subTest(stream=stream, case=case),
                    self.assertRaisesRegex(ProviderError, "empty|duplicate"),
                ):
                    self._chat_reply(stream, calls)

    @staticmethod
    def _responses_call(call_id: str | None, name: str) -> dict[str, object]:
        call: dict[str, object] = {
            "type": "function_call",
            "name": name,
            "arguments": "{}",
        }
        if call_id is not None:
            call["call_id"] = call_id
        return call

    def _responses_reply(self, mode: str, calls: list[dict[str, object]]) -> object:
        if mode == "json":
            response = httpx2.Response(
                200,
                json={"status": "completed", "output": calls},
            )
        else:
            events: list[dict[str, object]] = []
            for index, call in enumerate(calls):
                events.append(
                    {
                        "type": "response.output_item.added",
                        "output_index": index,
                        "item": call,
                    }
                )
            events.append(
                {
                    "type": "response.completed",
                    "response": {"status": "completed"},
                }
            )
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
            response = httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body,
            )
        provider = OpenAICompatibleProvider(
            name="responses-ids",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": mode == "stream",
            },
            model="model-r",
            thinking="none",
            transport=httpx2.MockTransport(lambda request: response),
        )
        self.addCleanup(provider.close)
        return provider.stream_chat([{"role": "user", "content": "go"}])

    def test_responses_rejects_duplicate_whitespace_and_generated_collision_ids(
        self,
    ) -> None:
        cases = {
            "duplicate": [
                self._responses_call("call_dup", "read"),
                self._responses_call("call_dup", "write"),
            ],
            "whitespace": [self._responses_call(" \t", "read")],
            "generated_collision": [
                self._responses_call(None, "read"),
                self._responses_call("call_0", "write"),
            ],
        }
        for mode in ("json", "stream", "sse_fallback"):
            for case, calls in cases.items():
                with (
                    self.subTest(mode=mode, case=case),
                    self.assertRaisesRegex(ProviderError, "empty|duplicate"),
                ):
                    self._responses_reply(mode, calls)


if __name__ == "__main__":
    unittest.main()


class ChatStreamFragments151Tests(unittest.TestCase):
    """Frames that the 1.5.0 assembler split or mis-joined."""

    @staticmethod
    def _reply(events: list[dict]) -> object:
        body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
        provider = OpenAICompatibleProvider(
            name="chat",
            config={"base_url": "https://provider.test/v1", "stream": True},
            model="model-c",
            thinking="none",
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(
                    200,
                    headers={"Content-Type": "text/event-stream"},
                    content=body,
                )
            ),
        )
        try:
            return provider.stream_chat([{"role": "user", "content": "go"}])
        finally:
            provider.close()

    def test_unlabelled_continuation_after_an_id_fragment(self) -> None:
        # The standard frame sends the id once and the arguments in many
        # chunks without `index`; opening a new entry per chunk truncated the
        # first call and dropped the rest.
        reply = self._reply(
            [
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "id": "call_a",
                                        "function": {
                                            "name": "read",
                                            "arguments": '{"pa',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {"function": {"arguments": 'th": "a.md"}'}}
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        )
        self.assertEqual(
            [(call.name, call.arguments) for call in reply.tool_calls],
            [("read", '{"path": "a.md"}')],
        )

    def test_reused_index_continuation_follows_the_replacement_call(self) -> None:
        reply = self._reply(
            [
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_a",
                                        "function": {
                                            "name": "read",
                                            "arguments": '{"path":',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {"index": 0, "function": {"arguments": '"a"}'}}
                                ]
                            }
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_b",
                                        "function": {
                                            "name": "write",
                                            "arguments": '{"path":',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {"index": 0, "function": {"arguments": '"b"}'}}
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        )
        self.assertEqual(
            [(call.name, call.arguments) for call in reply.tool_calls],
            [("read", '{"path":"a"}'), ("write", '{"path":"b"}')],
        )


class ProviderAttemptBudgetTests(unittest.TestCase):
    def test_each_attempt_is_bounded_by_the_request_budget(self) -> None:
        # The backoff was already clamped to `timeout_seconds`, but every send
        # still used the client-level timeout: with a 20s connect timeout, a
        # second attempt overran a 30s budget. Each attempt now carries the
        # remaining time.
        timeouts: list[dict[str, float]] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            timeouts.append(dict(request.extensions.get("timeout") or {}))
            raise httpx2.ConnectError("no route to provider")

        class Clock:
            def __init__(self) -> None:
                self.now = 0.0

            def monotonic(self) -> float:
                return self.now

            def sleep(self, seconds: float) -> None:
                self.now += seconds

        clock = Clock()
        provider = OpenAICompatibleProvider(
            name="dead",
            config={
                "base_url": "https://provider.test/v1",
                "api_key": "secret",
                "timeout_seconds": 2.0,
            },
            model="model-a",
            thinking="none",
            transport=httpx2.MockTransport(handler),
        )
        try:
            with (
                patch("minimalcode.provider.transport.time", clock),
                self.assertRaises(ProviderError),
            ):
                provider.stream_chat([{"role": "user", "content": "hi"}])
        finally:
            provider.close()
        self.assertGreaterEqual(len(timeouts), 2)
        self.assertLess(timeouts[1]["read"], timeouts[0]["read"])
        self.assertLessEqual(clock.now, provider.timeout_seconds)


class ResponsesStreamAssemblyTests(unittest.TestCase):
    """The two Responses parsers must assemble one call from one item."""

    def _reply(self, stream: bool, events: list[dict[str, object]]):
        body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
        body += "data: [DONE]\n\n"

        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=body.encode("utf-8"),
            )

        provider = OpenAICompatibleProvider(
            name="responses",
            config={
                "base_url": "https://provider.test/v1",
                "protocol": "openai_responses",
                "stream": stream,
            },
            model="model-r",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        self.addCleanup(provider.close)
        return provider

    def _chat(self, provider, seen: list[str]):
        return provider.stream_chat(
            [{"role": "user", "content": "inspect"}],
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "read",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ],
            on_thinking=seen.append,
        )

    def test_malformed_completed_output_is_ignored_in_both_stream_parsers(self) -> None:
        events = [
            {
                "type": "response.completed",
                "response": {"status": "completed", "output": 7},
            },
        ]
        for stream in (True, False):
            with self.subTest(stream=stream):
                reply = self._chat(self._reply(stream, events), [])
                self.assertEqual(reply.content, "")
                self.assertEqual(reply.tool_calls, [])
                self.assertEqual(reply.finish_reason, "stop")

    def test_missing_terminal_response_is_incomplete(self) -> None:
        events = [{"type": "response.output_text.delta", "delta": "partial answer"}]
        reply = self._chat(self._reply(True, events), [])
        self.assertEqual(reply.content, "partial answer")
        self.assertEqual(reply.finish_reason, "incomplete")

    def test_late_item_id_does_not_duplicate_the_tool_call(self) -> None:
        # `output_item.added` usually has no `id`, so the deltas accumulate under
        # the `output_index`; a `done` item that arrives *with* an id opened a
        # second state, and the agent then ran the same tool twice.
        events = [
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {"type": "function_call", "name": "read"},
            },
            {
                "type": "response.function_call_arguments.delta",
                "output_index": 0,
                "delta": '{"path":"README.md"}',
            },
            {
                "type": "response.output_item.done",
                "output_index": 0,
                "item": {
                    "type": "function_call",
                    "id": "fc_1",
                    "name": "read",
                    "arguments": '{"path":"README.md"}',
                },
            },
            {"type": "response.completed", "response": {"status": "completed"}},
        ]
        for stream in (True, False):
            with self.subTest(stream=stream):
                reply = self._chat(self._reply(stream, events), [])
                self.assertEqual(
                    [(call.id, call.name, call.arguments) for call in reply.tool_calls],
                    [("fc_1", "read", '{"path":"README.md"}')],
                )

    def test_partial_completed_output_keeps_each_streamed_call_once(self) -> None:
        events = [
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {
                    "id": "fc_read",
                    "type": "function_call",
                    "call_id": "call_read",
                    "name": "read",
                    "arguments": "",
                },
            },
            {
                "type": "response.function_call_arguments.delta",
                "item_id": "fc_read",
                "delta": '{"path":"a.py"}',
            },
            {
                "type": "response.output_item.added",
                "output_index": 1,
                "item": {
                    "id": "fc_write",
                    "type": "function_call",
                    "call_id": "call_write",
                    "name": "write",
                    "arguments": "",
                },
            },
            {
                "type": "response.function_call_arguments.delta",
                "item_id": "fc_write",
                "delta": '{"path":"b.py","content":"new"}',
            },
            {
                "type": "response.completed",
                "response": {
                    "status": "completed",
                    "output": [{"type": "function_call", "name": "read"}],
                },
            },
        ]
        for stream in (True, False):
            with self.subTest(stream=stream):
                reply = self._chat(self._reply(stream, events), [])
                self.assertEqual(
                    [(call.id, call.name, call.arguments) for call in reply.tool_calls],
                    [
                        ("call_read", "read", '{"path":"a.py"}'),
                        ("call_write", "write", '{"path":"b.py","content":"new"}'),
                    ],
                )
                self.assertEqual(reply.finish_reason, "tool_calls")

    def test_reasoning_deltas_surface_in_both_parsers(self) -> None:
        events = [
            {"type": "response.reasoning_summary_text.delta", "delta": "why"},
            {"type": "response.output_text.delta", "delta": "ok"},
            {"type": "response.completed", "response": {"status": "completed"}},
        ]
        for stream in (True, False):
            with self.subTest(stream=stream):
                seen: list[str] = []
                reply = self._chat(self._reply(stream, events), seen)
                self.assertEqual(seen, ["why"])
                self.assertEqual(reply.content, "ok")
                self.assertEqual(reply.reasoning, "why")

    def test_nonstreaming_sse_preserves_extended_reply_fields(self) -> None:
        response = {
            "status": "completed",
            "title": "  Release   audit ",
            "output": [
                {
                    "type": "web_search_call",
                    "id": "ws_1",
                    "status": "completed",
                    "action": {
                        "type": "search",
                        "sources": [
                            {
                                "url": "https://example.test/source",
                                "title": "Source",
                                "snippet": "Evidence",
                            }
                        ],
                    },
                },
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "answer",
                            "annotations": [
                                {
                                    "type": "url_citation",
                                    "url": "https://example.test/source",
                                    "title": "Source",
                                }
                            ],
                        }
                    ],
                },
            ],
            "usage": {
                "input_tokens": 4,
                "output_tokens": 2,
                "total_tokens": 6,
            },
        }
        events = [
            {"type": "response.completed", "response": response},
        ]
        reply = self._chat(self._reply(False, events), [])

        self.assertEqual(reply.title, "Release audit")
        self.assertEqual(reply.server_tools[0]["id"], "ws_1")
        self.assertEqual(reply.citations[0]["url"], "https://example.test/source")
        self.assertEqual(reply.usage["total_tokens"], 6)


class EmptyFinishReasonTests(unittest.TestCase):
    def test_empty_finish_reason_is_treated_as_missing(self) -> None:
        # `""` is not a reason: keeping it made the agent report a finished
        # answer as incomplete and `/summary` refuse with "finish reason ''".
        def handler(request: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(
                200,
                json={"choices": [{"message": {"content": "ok"}, "finish_reason": ""}]},
            )

        provider = OpenAICompatibleProvider(
            name="chat",
            config={"base_url": "https://provider.test/v1", "stream": False},
            model="model-a",
            thinking="high",
            transport=httpx2.MockTransport(handler),
        )
        self.addCleanup(provider.close)
        reply = provider.stream_chat([{"role": "user", "content": "hi"}])
        self.assertIsNone(reply.finish_reason)
        self.assertEqual(reply.content, "ok")
