"""OpenAI Responses API payloads, streams, and response parsing."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from typing import Any

import httpx2

from ..errors import ProviderError
from .common import (
    content_text,
    decode_json_body,
    is_event_stream,
    normalize_usage,
    strip_sse_bom,
    tool_arguments,
)
from .types import ProviderReply, ToolCall, _validate_tool_call_ids


class ResponsesProtocolMixin:
    """Responses API wire format for the provider client."""

    # Attributes supplied by OpenAICompatibleProvider.
    model: str
    thinking: str
    stream_enabled: bool
    send_reasoning_effort: bool
    config: dict[str, Any]
    extensions: dict[str, Any]

    def _open(self, payload: dict[str, Any]) -> httpx2.Response:
        raise NotImplementedError

    def _responses_input(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Convert stored Chat-style messages into Responses input items."""
        from .server_tools import responses_replay

        items: list[dict[str, Any]] = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            if not isinstance(role, str):
                # Session history is user-editable; a non-string role cannot be
                # sent as an input item and must not raise AttributeError.
                continue
            content = message.get("content")
            if role == "tool":
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": str(message.get("tool_call_id") or ""),
                        "output": content if isinstance(content, str) else "",
                    }
                )
                continue
            if role == "assistant":
                # A read link goes back as the call item it arrived as: its
                # signature is what restores the page into this turn's context.
                items.extend(responses_replay(message.get("server_tools")))
            if role == "assistant" and isinstance(message.get("tool_calls"), list):
                if content:
                    items.append(
                        {
                            "type": "message",
                            "role": "assistant",
                            "content": content,
                        }
                    )
                for call in message["tool_calls"]:
                    if not isinstance(call, dict):
                        continue
                    function = call.get("function") or {}
                    if not isinstance(function, dict):
                        continue
                    items.append(
                        {
                            "type": "function_call",
                            "call_id": str(call.get("id") or ""),
                            "name": str(function.get("name") or ""),
                            "arguments": tool_arguments(function.get("arguments")),
                        }
                    )
                continue
            if content is None or content == "":
                # Transport items with an empty payload are rejected by strict
                # Responses-compatible servers; there is nothing to send.
                continue
            items.append(
                {
                    "type": "message",
                    "role": role,
                    "content": content,
                }
            )
        return items

    @staticmethod
    def _responses_tools(
        tools: list[dict[str, Any]] | None,
    ) -> list[dict[str, Any]] | None:
        """Flatten Chat-style function schemas into Responses tool objects."""
        if not tools:
            return None
        result: list[dict[str, Any]] = []
        for tool in tools:
            function = tool.get("function") if isinstance(tool, dict) else None
            if not isinstance(function, dict):
                continue
            result.append(
                {
                    "type": "function",
                    "name": function.get("name", ""),
                    "description": function.get("description", ""),
                    "parameters": function.get("parameters", {"type": "object"}),
                }
            )
        return result

    def _responses_payload(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        """Build the Responses request body."""
        payload: dict[str, Any] = {
            "model": self.model,
            "input": self._responses_input(messages),
            "stream": self.stream_enabled,
        }
        response_tools = self._responses_tools(tools)
        declarations = self._server_tool_declarations() if tools is not None else []
        if response_tools or declarations:
            payload["tools"] = [*(response_tools or []), *declarations]
            payload["tool_choice"] = "auto"
        if self.send_reasoning_effort:
            effort = self.thinking.strip().lower()
            if effort:
                payload["reasoning"] = {"effort": effort}
        extra = self.config.get("extra_body")
        if isinstance(extra, dict):
            # Never let extra_body override protocol-critical fields.
            reserved = {"model", "input", "stream", "tools", "tool_choice"}
            payload.update(
                {key: value for key, value in extra.items() if key not in reserved}
            )
        # Applied after extra_body: a preset turns these on, and a free-form
        # override must not be able to reshape a documented extension.
        payload.update(self.extensions)
        return payload

    @staticmethod
    def _parse_responses_output(
        output: Any,
    ) -> tuple[str, list[ToolCall]]:
        """Extract text and function calls from a Responses ``output`` list."""
        if not isinstance(output, list):
            return "", []
        content_parts: list[str] = []
        calls: list[ToolCall] = []
        for item in output:
            if not isinstance(item, dict):
                continue
            item_type = item.get("type")
            if not isinstance(item_type, str):
                # Providers and gateways do send non-string types. Comparing one
                # against a set raises TypeError and would abort the whole turn
                # instead of ignoring the unusable item, which is what an
                # unknown type already does.
                continue
            if item_type == "message":
                text = content_text(item.get("content"))
                if text:
                    content_parts.append(text)
            elif item_type in {"output_text", "text"}:
                text = content_text(item)
                if text:
                    content_parts.append(text)
            elif item_type == "function_call":
                name = str(item.get("name") or "")
                if name:
                    calls.append(
                        ToolCall(
                            id=str(item.get("call_id") or item.get("id") or ""),
                            name=name,
                            arguments=tool_arguments(item.get("arguments")),
                        )
                    )
        for index, call in enumerate(calls):
            if not call.id:
                call.id = f"call_{index}"
        return "".join(content_parts), calls

    @staticmethod
    def _merge_response_tool_calls(
        output_calls: list[ToolCall], stream_calls: list[ToolCall]
    ) -> list[ToolCall]:
        """Reconcile completed output with calls already assembled from SSE."""
        remaining = list(stream_calls)
        merged: list[ToolCall] = []
        for call in output_calls:
            arguments_usable = bool(call.arguments.strip()) and (
                call.arguments.strip() != "{}"
            )
            match_index = next(
                (
                    index
                    for index, streamed in enumerate(remaining)
                    if streamed.id == call.id
                ),
                None,
            )
            if match_index is None and not arguments_usable:
                by_name = [
                    index
                    for index, streamed in enumerate(remaining)
                    if streamed.name == call.name
                ]
                if len(by_name) == 1:
                    match_index = by_name[0]
            if match_index is not None:
                match = remaining.pop(match_index)
                if call.id != match.id:
                    call.id = match.id
                if not arguments_usable:
                    call.arguments = match.arguments
            merged.append(call)
        merged.extend(remaining)
        return merged

    @staticmethod
    def _response_finish(response: dict[str, Any], has_calls: bool) -> str:
        """Map a Responses status object to a finish reason."""
        status = str(response.get("status") or "")
        if status == "incomplete":
            details = response.get("incomplete_details")
            if isinstance(details, dict) and details.get("reason"):
                return str(details["reason"])
            return "incomplete"
        if status == "failed":
            return "failed"
        if status and status != "completed":
            return status
        return "tool_calls" if has_calls else "stop"

    @staticmethod
    def _response_error(event: dict[str, Any]) -> ProviderError:
        """Build a ProviderError from a Responses failure event."""
        response = event.get("response")
        if isinstance(response, dict) and response.get("error"):
            error = response["error"]
        else:
            error = event.get("error") or event.get("message") or event
        return ProviderError(f"provider response failed: {error}")

    def _responses_stream_request(
        self,
        payload: dict[str, Any],
        *,
        on_text: Callable[[str], None] | None,
        on_thinking: Callable[[str], None] | None,
    ) -> ProviderReply:
        """Consume Responses SSE events and assemble the final reply."""
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        fallback_text: list[str] = []
        call_states: dict[str, dict[str, str]] = {}
        # Events address an item either by `item_id` or by `output_index`,
        # depending on the implementation; this alias map lets both spellings
        # resolve to the same accumulated state.
        output_keys: dict[str, str] = {}
        final_response: dict[str, Any] = {}
        usage: dict[str, int] = {}

        def state_for(key: str) -> dict[str, str]:
            """Return mutable call state for an item id or output index."""
            return call_states.setdefault(
                key,
                {"id": "", "name": "", "arguments": "", "index": str(len(call_states))},
            )

        def merge_arguments(state: dict[str, str], arguments: Any) -> None:
            """Apply a whole arguments value on top of accumulated deltas."""
            if isinstance(arguments, str):
                # Whole-string events (`output_item.*`, `arguments.done`) carry the
                # finished JSON string, so they replace streamed deltas; an empty
                # string only stands in when nothing was streamed at all.
                if arguments or not state["arguments"]:
                    state["arguments"] = arguments
            elif isinstance(arguments, dict):
                state["arguments"] = tool_arguments(arguments)

        def update_call(item: dict[str, Any], key: str) -> None:
            """Merge a function-call item into its accumulated state."""
            state = state_for(key)
            if item.get("call_id"):
                state["id"] = str(item["call_id"])
            elif item.get("id"):
                state["id"] = str(item["id"])
            if item.get("name"):
                state["name"] = str(item["name"])
            merge_arguments(state, item.get("arguments"))

        def add_fallback_text(text: str) -> None:
            """Remember completed text for servers that omit delta events."""
            # Several implementations stream only `output_text.done` and then
            # repeat the same text in the completed message item; dedupe so the
            # fallback path cannot print the answer twice.
            if text and (not fallback_text or fallback_text[-1] != text):
                fallback_text.append(text)

        response = self._open(payload)
        try:
            if not is_event_stream(response):
                body = self._read_body(response)
                parsed, data = decode_json_body(body)
                if parsed:
                    return self._parse_responses_payload(
                        data, on_text=on_text, on_thinking=on_thinking
                    )
                text = body.decode("utf-8", errors="replace")
                if "data:" not in text:
                    raise ProviderError("provider returned an invalid response")
                lines: Iterable[str] = text.splitlines()
            else:
                lines = response.iter_lines()
            try:
                for data in self._sse_events(lines):
                    # The assembler strips a line-leading BOM; a payload that
                    # carries one after `data: ` is stripped here.
                    data = strip_sse_bom(data).strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        event = json.loads(data)
                    except (ValueError, RecursionError):
                        continue
                    if not isinstance(event, dict):
                        continue

                    event_type = str(event.get("type") or "")
                    if not event_type and event.get("error"):
                        raise self._response_error(event)
                    if event_type == "response.output_text.delta":
                        text = content_text(event.get("delta"))
                        if text:
                            content_parts.append(text)
                            if on_text is not None:
                                on_text(text)
                        continue
                    if event_type == "response.output_text.done":
                        add_fallback_text(content_text(event.get("text")))
                        continue
                    if event_type in {
                        "response.reasoning_summary_text.delta",
                        "response.reasoning_text.delta",
                    }:
                        # Reasoning summaries arrive as their own items; they are
                        # display-only and never part of the assistant content.
                        text = content_text(event.get("delta"))
                        if text:
                            reasoning_parts.append(text)
                            if on_thinking is not None:
                                on_thinking(text)
                        continue
                    if event_type == "response.output_item.added":
                        item = event.get("item")
                        if (
                            isinstance(item, dict)
                            and item.get("type") == "function_call"
                        ):
                            key = str(item.get("id") or event.get("output_index", "0"))
                            if "output_index" in event:
                                output_keys[str(event["output_index"])] = key
                            update_call(item, key)
                        elif (
                            isinstance(item, dict)
                            and item.get("type") == "web_search_call"
                        ):
                            # A server-side search or page open; the completed
                            # item (with sources or a signature) arrives later.
                            from .server_tools import responses_block

                            live = responses_block(item)
                            if live is not None:
                                self._emit_server_tool([live])
                        continue
                    if event_type == "response.function_call_arguments.delta":
                        raw_key = str(
                            event.get("item_id") or event.get("output_index", "0")
                        )
                        key = output_keys.get(raw_key, raw_key)
                        state = state_for(key)
                        delta = event.get("delta")
                        if isinstance(delta, str):
                            state["arguments"] += delta
                        elif delta is not None:
                            state["arguments"] = tool_arguments(delta)
                        continue
                    if event_type == "response.function_call_arguments.done":
                        raw_key = str(
                            event.get("item_id") or event.get("output_index", "0")
                        )
                        key = output_keys.get(raw_key, raw_key)
                        state = state_for(key)
                        # `merge_arguments` handles both forms: a finished JSON
                        # string replaces the deltas, and an object payload is
                        # serialized the same way an item's arguments are.
                        merge_arguments(state, event.get("arguments"))
                        continue
                    if event_type == "response.output_item.done":
                        item = event.get("item")
                        if not isinstance(item, dict):
                            continue
                        raw_key = str(item.get("id") or event.get("output_index", "0"))
                        # Resolve through `output_keys` in both directions: the
                        # `added` item usually has no `id`, so its deltas are
                        # accumulated under the `output_index`. A `done` item that
                        # arrives *with* an `id` must map back to that state;
                        # otherwise the same call was reported twice and the tool
                        # ran a second time.
                        key = output_keys.get(raw_key) or output_keys.get(
                            str(event.get("output_index", "0"))
                        )
                        key = key or raw_key
                        if "output_index" in event:
                            output_keys[str(event["output_index"])] = key
                        if item.get("type") == "function_call":
                            update_call(item, key)
                        elif item.get("type") == "web_search_call":
                            # The completed item carries the sources, the opened
                            # page, or the read link's signature.
                            from .server_tools import responses_block

                            live = responses_block(item)
                            if live is not None:
                                self._emit_server_tool([live])
                        elif item.get("type") == "message":
                            add_fallback_text(content_text(item.get("content")))
                        elif item.get("type") == "reasoning" and not reasoning_parts:
                            # Servers that stream no reasoning delta still repeat
                            # the finished summary here; emit it exactly once.
                            text = content_text(item.get("summary")) or content_text(
                                item.get("content")
                            )
                            if text and on_thinking is not None:
                                reasoning_parts.append(text)
                                on_thinking(text)
                        continue
                    if event_type == "response.output_text.annotation.added":
                        from .server_tools import anthropic_citation_delta

                        # Both protocols carry the same citation shape; the
                        # normalize helper only reads url/title.
                        citation = anthropic_citation_delta(event.get("annotation"))
                        if citation is not None:
                            self._server_citations.append(citation)
                        continue
                    if event_type in {"response.completed", "response.incomplete"}:
                        completed = event.get("response")
                        if isinstance(completed, dict):
                            final_response = completed
                            parsed_usage = normalize_usage(completed.get("usage"))
                            if parsed_usage:
                                usage = parsed_usage
                        continue
                    if event_type in {"response.failed", "error"}:
                        raise self._response_error(event)
            except httpx2.HTTPError as exc:
                raise ProviderError(f"provider stream interrupted: {exc}") from exc
        finally:
            response.close()

        output = final_response.get("output")
        if not isinstance(output, list):
            output = []
        output_text, output_calls = self._parse_responses_output(output)
        if output_text and not content_parts:
            content_parts.append(output_text)
            if on_text is not None:
                on_text(output_text)
        elif not content_parts and fallback_text:
            text = "".join(fallback_text)
            content_parts.append(text)
            if on_text is not None:
                on_text(text)
        if not reasoning_parts:
            for item in output:
                if not isinstance(item, dict) or item.get("type") != "reasoning":
                    continue
                reasoning = content_text(item.get("summary")) or content_text(
                    item.get("content")
                )
                if reasoning:
                    reasoning_parts.append(reasoning)
                    if on_thinking is not None:
                        on_thinking(reasoning)

        stream_calls: list[ToolCall] = []
        for index, state in enumerate(call_states.values()):
            if not state["name"]:
                continue
            stream_calls.append(
                ToolCall(
                    id=state["id"] or f"call_{index}",
                    name=state["name"],
                    arguments=state["arguments"] or "{}",
                )
            )
        tool_calls = self._merge_response_tool_calls(output_calls, stream_calls)

        if final_response:
            finish_reason = self._response_finish(final_response, bool(tool_calls))
        else:
            # Neither `response.completed` nor `response.incomplete` arrived, so
            # the stream was cut short; reporting a clean stop here would let a
            # truncated answer or half-received tool call through, as with Chat.
            finish_reason = "incomplete"
        from .server_tools import responses_blocks, responses_citations

        server_blocks = responses_blocks(output)
        if server_blocks and not self._server_steps:
            self._server_steps = server_blocks
        if not self._server_citations:
            # Fall back to the completed message's annotations when the server
            # streamed no annotation events.
            self._server_citations = responses_citations(
                [
                    item
                    for item in output
                    if isinstance(item, dict) and item.get("type") == "message"
                ]
            )
        _validate_tool_call_ids(tool_calls)
        return ProviderReply(
            content="".join(content_parts),
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            usage=usage,
            title=self._response_title(final_response),
            server_tools=server_blocks or self._server_steps,
            citations=self._server_citations,
            reasoning="".join(reasoning_parts),
        )

    def _parse_responses_payload(
        self,
        data: Any,
        *,
        on_text: Callable[[str], None] | None,
        on_thinking: Callable[[str], None] | None,
    ) -> ProviderReply:
        """Parse one non-streaming Responses payload."""
        if not isinstance(data, dict):
            raise ProviderError("provider response must be an object")
        if data.get("status") == "failed" or data.get("error"):
            detail = (
                data.get("error") or data.get("incomplete_details") or "unknown error"
            )
            raise ProviderError(f"provider response failed: {detail}")
        output = data.get("output")
        if "output" not in data and not isinstance(data.get("output_text"), str):
            raise ProviderError("provider response has no output")
        if not isinstance(output, list):
            output = []
        content, calls = self._parse_responses_output(output)
        if not content and isinstance(data.get("output_text"), str):
            content = data["output_text"]
        if content and on_text is not None:
            on_text(content)
        reasoning_parts: list[str] = []
        for item in output:
            if not isinstance(item, dict) or item.get("type") != "reasoning":
                continue
            reasoning = content_text(item.get("summary")) or content_text(
                item.get("content")
            )
            if reasoning:
                reasoning_parts.append(reasoning)
                if on_thinking is not None:
                    on_thinking(reasoning)
        from .server_tools import responses_blocks, responses_citations

        server_blocks = responses_blocks(output)
        if server_blocks:
            self._emit_server_tool(server_blocks)
        _validate_tool_call_ids(calls)
        return ProviderReply(
            content=content,
            tool_calls=calls,
            finish_reason=self._response_finish(data, bool(calls)),
            usage=normalize_usage(data.get("usage")),
            title=self._response_title(data),
            server_tools=server_blocks,
            citations=responses_citations(
                [
                    item
                    for item in output
                    if isinstance(item, dict) and item.get("type") == "message"
                ]
            ),
            reasoning="".join(reasoning_parts),
        )

    @staticmethod
    def _response_title(data: Any) -> str | None:
        """Return the conversation title carried by a Responses payload."""
        if not isinstance(data, dict):
            return None
        title = data.get("title")
        if not isinstance(title, str) or not title.strip():
            return None
        return " ".join(title.split())

    def _parse_responses_sse_body(
        self,
        response: httpx2.Response,
        *,
        on_text: Callable[[str], None] | None,
        on_thinking: Callable[[str], None] | None,
    ) -> ProviderReply:
        """Parse an SSE body received for a non-streaming request."""
        body = self._read_body(response)
        text = body.decode("utf-8", errors="replace")
        if "data:" not in text:
            raise ProviderError("provider returned an invalid response")
        content_parts: list[str] = []
        fallback_text: list[str] = []
        reasoning_parts: list[str] = []
        call_states: dict[str, dict[str, str]] = {}
        output_keys: dict[str, str] = {}
        final_response: dict[str, Any] = {}
        usage: dict[str, int] = {}

        def state_for(key: str) -> dict[str, str]:
            return call_states.setdefault(key, {"id": "", "name": "", "arguments": ""})

        def update_call(item: dict[str, Any], key: str) -> None:
            state = state_for(key)
            if item.get("call_id"):
                state["id"] = str(item["call_id"])
            elif item.get("id"):
                state["id"] = str(item["id"])
            if item.get("name"):
                state["name"] = str(item["name"])
            arguments = item.get("arguments")
            if isinstance(arguments, str):
                if arguments or not state["arguments"]:
                    state["arguments"] = arguments
            elif isinstance(arguments, dict):
                state["arguments"] = tool_arguments(arguments)

        def add_fallback(text: str) -> None:
            if text and (not fallback_text or fallback_text[-1] != text):
                fallback_text.append(text)

        def emit_thinking(text: str) -> None:
            # Recorded so the finished reasoning item is not emitted twice.
            reasoning_parts.append(text)
            if on_thinking is not None:
                on_thinking(text)

        for data in self._sse_events(text.splitlines()):
            data = strip_sse_bom(data).strip()
            if not data or data == "[DONE]":
                continue
            try:
                event = json.loads(data)
            except (ValueError, RecursionError):
                continue
            if not isinstance(event, dict):
                continue
            event_type = str(event.get("type") or "")
            if not event_type and event.get("error"):
                raise self._response_error(event)
            if event_type in {
                "response.reasoning_summary_text.delta",
                "response.reasoning_text.delta",
            }:
                # The streaming parser handles these; without the branch a
                # gateway that ignored `stream: false` dropped every thinking
                # delta, because the completed response carried no `output`.
                reasoning = content_text(event.get("delta"))
                if reasoning:
                    emit_thinking(reasoning)
            elif event_type == "response.output_text.delta":
                delta = content_text(event.get("delta"))
                if delta:
                    content_parts.append(delta)
                    if on_text is not None:
                        on_text(delta)
            elif event_type in {
                "response.output_item.added",
                "response.output_item.done",
            }:
                item = event.get("item")
                if isinstance(item, dict) and item.get("type") == "function_call":
                    raw_key = str(item.get("id") or event.get("output_index", "0"))
                    # Same resolution as the streaming parser: `added` rarely
                    # carries an `id`, so a `done` item that adds one has to map
                    # back to the state its deltas were accumulated into.
                    key = output_keys.get(raw_key) or output_keys.get(
                        str(event.get("output_index", "0"))
                    )
                    key = key or raw_key
                    if "output_index" in event:
                        output_keys[str(event["output_index"])] = key
                    update_call(item, key)
                elif isinstance(item, dict) and item.get("type") == "message":
                    add_fallback(content_text(item.get("content")))
            elif event_type == "response.function_call_arguments.delta":
                raw_key = str(event.get("item_id") or event.get("output_index", "0"))
                state = state_for(output_keys.get(raw_key, raw_key))
                delta = event.get("delta")
                if isinstance(delta, str):
                    state["arguments"] += delta
                elif delta is not None:
                    state["arguments"] = tool_arguments(delta)
            elif event_type == "response.function_call_arguments.done":
                raw_key = str(event.get("item_id") or event.get("output_index", "0"))
                state = state_for(output_keys.get(raw_key, raw_key))
                arguments = event.get("arguments")
                if isinstance(arguments, str) and (arguments or not state["arguments"]):
                    state["arguments"] = arguments
            elif event_type in {"response.completed", "response.incomplete"}:
                completed = event.get("response")
                if isinstance(completed, dict):
                    final_response = completed
                    parsed_usage = normalize_usage(completed.get("usage"))
                    if parsed_usage:
                        usage = parsed_usage
            elif event_type in {"response.failed", "error"}:
                raise self._response_error(event)

        stream_calls: list[ToolCall] = []
        for index, state in enumerate(call_states.values()):
            if not state["name"]:
                continue
            stream_calls.append(
                ToolCall(
                    id=state["id"] or f"call_{index}",
                    name=state["name"],
                    arguments=state["arguments"] or "{}",
                )
            )

        def finish_content(reply_content: str = "") -> str:
            content = "".join(content_parts)
            if content:
                return content
            if fallback_text:
                content = "".join(fallback_text)
            elif reply_content:
                content = reply_content
            if content and on_text is not None and not content_parts:
                on_text(content)
            return content

        if final_response:
            output = final_response.get("output")
            if not isinstance(output, list):
                output = []
            has_output = "output" in final_response or isinstance(
                final_response.get("output_text"), str
            )
            reply = None
            if has_output:
                reply = self._parse_responses_payload(
                    final_response,
                    on_text=None,
                    # The deltas above already spoke for this thinking text; the
                    # finished item repeats the same summary.
                    on_thinking=None if reasoning_parts else on_thinking,
                )
            if reply is not None:
                tool_calls = self._merge_response_tool_calls(
                    list(reply.tool_calls), stream_calls
                )
                finish_reason = reply.finish_reason
                if tool_calls and not reply.tool_calls:
                    # The tool call came from SSE events rather than `output`, so
                    # the payload parser did not know to report `tool_calls`.
                    finish_reason = self._response_finish(final_response, True)
                _validate_tool_call_ids(tool_calls)
                return ProviderReply(
                    content=finish_content(reply.content),
                    tool_calls=tool_calls,
                    finish_reason=finish_reason,
                    usage=reply.usage or usage,
                    provider_content=reply.provider_content,
                    server_tools=reply.server_tools or self._server_steps,
                    citations=reply.citations or self._server_citations,
                    title=reply.title,
                    reasoning="".join(reasoning_parts) or reply.reasoning,
                )
            content = finish_content()
            if content or stream_calls:
                from .server_tools import responses_blocks, responses_citations

                server_tools = responses_blocks(output)
                _validate_tool_call_ids(stream_calls)
                return ProviderReply(
                    content=content,
                    tool_calls=stream_calls,
                    finish_reason=self._response_finish(
                        final_response, bool(stream_calls)
                    ),
                    usage=usage,
                    server_tools=server_tools or self._server_steps,
                    citations=self._server_citations or responses_citations(output),
                    title=self._response_title(final_response),
                    reasoning="".join(reasoning_parts),
                )
            raise ProviderError("provider response has no output")
        content = finish_content()
        if not content and not stream_calls:
            raise ProviderError("provider returned an empty stream")
        _validate_tool_call_ids(stream_calls)
        return ProviderReply(
            content=content,
            tool_calls=stream_calls,
            finish_reason="incomplete",
            server_tools=self._server_steps,
            citations=self._server_citations,
            reasoning="".join(reasoning_parts),
        )

    def _responses_regular_request(
        self,
        payload: dict[str, Any],
        *,
        on_text: Callable[[str], None] | None,
        on_thinking: Callable[[str], None] | None,
    ) -> ProviderReply:
        """Request a non-streaming Responses reply."""
        response = self._open(payload)
        try:
            # Some gateways ignore `stream: false` and answer with SSE anyway,
            # so the content type, not the request flag, selects the parser.
            if is_event_stream(response):
                return self._parse_responses_sse_body(
                    response, on_text=on_text, on_thinking=on_thinking
                )
            parsed, data = decode_json_body(self._read_body(response))
            if not parsed:
                raise ProviderError("provider returned invalid JSON")
        finally:
            response.close()
        return self._parse_responses_payload(
            data, on_text=on_text, on_thinking=on_thinking
        )
