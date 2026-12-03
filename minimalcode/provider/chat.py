"""OpenAI Chat Completions payloads, streams, and response parsing."""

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
    stream_event_error,
    strip_sse_bom,
    tool_arguments,
)
from .types import ProviderReply, ToolCall, _validate_tool_call_ids


class ChatProtocolMixin:
    """Chat Completions wire format for the provider client."""

    # Attributes supplied by OpenAICompatibleProvider.
    config: dict[str, Any]
    model: str
    thinking: str
    stream_enabled: bool
    include_usage: bool
    send_reasoning_effort: bool
    extensions: dict[str, Any]

    def _open(self, payload: dict[str, Any]) -> httpx2.Response:
        raise NotImplementedError

    @staticmethod
    def _chat_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Drop the fields that belong to another protocol's history format."""
        from .server_tools import chat_replay

        converted: list[dict[str, Any]] = []
        for message in messages:
            if not isinstance(message, dict) or not isinstance(
                message.get("role"), str
            ):
                continue
            clean = {
                key: value
                for key, value in message.items()
                if key not in {"provider_content", "attachments", "citations"}
                and key != "server_tools"
            }
            if clean.get("role") == "assistant":
                # Only read links are replayed: their signature is what puts the
                # page back into the next turn's context.
                replayed = chat_replay(message.get("server_tools"))
                if replayed:
                    clean["server_tool_calls"] = replayed
                if not isinstance(clean.get("tool_calls"), list):
                    # Reasoning belongs to the tool step that produced it. A
                    # finished answer's `reasoning_content` is ignored by the
                    # next request, and some servers reject it outright.
                    clean.pop("reasoning_content", None)
            converted.append(clean)
        return converted

    def _chat_payload(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        """Build the Chat Completions request body."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": self._chat_messages(messages),
            "stream": self.stream_enabled,
        }
        declarations = self._server_tool_declarations() if tools is not None else []
        if tools or declarations:
            payload["tools"] = [*(tools or []), *declarations]
            payload["tool_choice"] = "auto"
        if self.stream_enabled and self.include_usage:
            payload["stream_options"] = {"include_usage": True}
        if self.send_reasoning_effort:
            effort = self.thinking.strip().lower()
            if effort == "none":
                payload["thinking"] = {"type": "disabled"}
            elif effort:
                payload["reasoning_effort"] = effort
        extra = self.config.get("extra_body")
        if isinstance(extra, dict):
            # Never let extra_body override protocol-critical fields.
            reserved = {"model", "messages", "stream", "tools", "tool_choice"}
            payload.update(
                {key: value for key, value in extra.items() if key not in reserved}
            )
        # Applied after extra_body: a preset turns these on, and a free-form
        # override must not be able to reshape a documented extension.
        payload.update(self.extensions)
        return payload

    def _chat_stream_request(
        self,
        payload: dict[str, Any],
        *,
        on_text: Callable[[str], None] | None,
        on_thinking: Callable[[str], None] | None,
    ) -> ProviderReply:
        """Request a streaming reply, tolerating JSON when SSE is misconfigured."""
        response = self._open(payload)
        try:
            if not is_event_stream(response):
                body = self._read_body(response)
                parsed, data = decode_json_body(body)
                if parsed:
                    return self._parse_chat_payload(
                        data, on_text=on_text, on_thinking=on_thinking
                    )
                text = body.decode("utf-8", errors="replace")
                if "data:" not in text:
                    raise ProviderError("provider returned an invalid response")
                lines: Iterable[str] = text.splitlines()
            else:
                lines = response.iter_lines()
            return self._parse_chat_stream(
                lines, on_text=on_text, on_thinking=on_thinking
            )
        finally:
            response.close()

    def _parse_chat_stream(
        self,
        lines: Iterable[str],
        *,
        on_text: Callable[[str], None] | None,
        on_thinking: Callable[[str], None] | None,
    ) -> ProviderReply:
        """Accumulate content, tool-call fragments, usage, and finish state."""
        content_parts: list[str] = []
        # Calls arrive as fragments keyed by `index`: id and name are sent once,
        # while the arguments JSON string is split across many chunks, so each
        # entry accumulates instead of being overwritten.
        calls: dict[int, dict[str, str]] = {}
        last_call_index = -1
        finish_reason: str | None = None
        saw_terminal = False
        usage: dict[str, int] = {}
        # The conversation title arrives once, in the final chunk's delta. It is
        # kept on the instance because this method returns the reply, not the
        # title, and the caller reads it after the stream ends. Reasoning is
        # accumulated beside it: a tool-call step has to send it back, and the
        # deltas are already being handed to the display callback.
        self._reply_title = None
        self._reply_reasoning = ""

        try:
            for data in self._sse_events(lines):
                # The assembler strips a line-leading BOM; a payload that
                # carries one after `data: ` is stripped here.
                data = strip_sse_bom(data).strip()
                if not data:
                    continue
                if data == "[DONE]":
                    saw_terminal = True
                    continue
                try:
                    event = json.loads(data)
                except (ValueError, RecursionError):
                    # Unknown SSE fields are ignored; malformed JSON is not a
                    # protocol event and must not abort an otherwise valid stream.
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("error"):
                    raise stream_event_error(event)

                raw_usage = event.get("usage")
                if isinstance(raw_usage, dict):
                    parsed_usage = normalize_usage(raw_usage)
                    if parsed_usage:
                        usage = parsed_usage

                choices = event.get("choices")
                if not isinstance(choices, list) or not choices:
                    continue
                choice = choices[0]
                if not isinstance(choice, dict):
                    continue
                delta = choice.get("delta")
                if not isinstance(delta, dict):
                    delta = {}
                text = content_text(delta.get("content")) or content_text(
                    delta.get("refusal")
                )
                if text:
                    content_parts.append(text)
                    if on_text is not None:
                        on_text(text)
                raw_title = delta.get("title")
                if isinstance(raw_title, str) and raw_title.strip():
                    self._reply_title = " ".join(raw_title.split())

                # Server-side web tools. The live event is announced while the
                # step runs; the complete list (with signatures) rides on the
                # last chunk's delta, so it is what the transcript keeps.
                from .server_tools import (
                    chat_annotations,
                    chat_blocks,
                    chat_event_block,
                )

                raw_server_event = choice.get("server_tool_event")
                if isinstance(raw_server_event, dict):
                    live = chat_event_block(raw_server_event)
                    if live is not None:
                        self._emit_server_tool([live])
                raw_server_steps = delta.get("server_tool_calls")
                if isinstance(raw_server_steps, list):
                    self._server_steps = chat_blocks(
                        {"server_tool_calls": raw_server_steps}
                    )
                raw_annotations = delta.get("annotations")
                if isinstance(raw_annotations, list):
                    self._server_citations = chat_annotations(raw_annotations)

                # DeepSeek/Qwen stream `reasoning_content`; OpenRouter uses
                # `reasoning`. Neither belongs in `content`: reasoning is kept
                # out of the answer text and only replays with a tool call.
                reasoning = content_text(
                    delta.get("reasoning_content")
                ) or content_text(delta.get("reasoning"))
                if reasoning:
                    self._reply_reasoning += reasoning
                    if on_thinking is not None:
                        on_thinking(reasoning)

                raw_calls = delta.get("tool_calls")
                if isinstance(raw_calls, list):
                    for raw_call in raw_calls:
                        if not isinstance(raw_call, dict):
                            continue
                        try:
                            index = int(raw_call["index"])
                        except (KeyError, TypeError, ValueError):
                            # Some OpenAI-compatible servers omit `index`. A
                            # fragment belongs to the call whose id it repeats,
                            # so two interleaved parallel calls must be matched
                            # by id: opening a new entry per fragment left the
                            # earlier call with half its arguments and dropped
                            # the rest with the unnamed entry.
                            incoming_id = str(raw_call.get("id") or "")
                            matched = next(
                                (
                                    position
                                    for position, state in calls.items()
                                    if incoming_id and state["id"] == incoming_id
                                ),
                                None,
                            )
                            if matched is not None:
                                index = matched
                            elif last_call_index >= 0 and (
                                # An unlabelled continuation of the call that
                                # just streamed, or the fragment that supplies
                                # the id of a call whose first fragment had
                                # none. Opening a new entry here truncated the
                                # arguments of the common "id once, arguments in
                                # many chunks" frame.
                                not incoming_id
                                or not calls[last_call_index]["id"]
                                or calls[last_call_index]["id"] == incoming_id
                            ):
                                index = last_call_index
                            else:
                                index = max(calls, default=-1) + 1
                        else:
                            # A non-conforming server can reuse an index for a
                            # new call id. Treat that as a new call instead of
                            # overwriting the first one and concatenating its
                            # arguments into invalid JSON. Each slot records the
                            # wire index it belongs to, so the unlabelled
                            # continuation fragments follow the replacement call
                            # rather than falling back to the first one.
                            wire_index = int(raw_call["index"])
                            index = next(
                                (
                                    position
                                    for position in reversed(calls)
                                    if calls[position].get("wire") == str(wire_index)
                                ),
                                wire_index,
                            )
                            existing = calls.get(index)
                            incoming_id = str(raw_call.get("id") or "")
                            if (
                                existing is not None
                                and incoming_id
                                and existing["id"]
                                and incoming_id != existing["id"]
                            ):
                                index = max(calls, default=-1) + 1
                            calls.setdefault(
                                index,
                                {"id": "", "name": "", "arguments": ""},
                            )["wire"] = str(wire_index)
                        last_call_index = index
                        entry = calls.setdefault(
                            index,
                            {"id": "", "name": "", "arguments": ""},
                        )
                        if raw_call.get("id"):
                            entry["id"] = str(raw_call["id"])
                        function = raw_call.get("function")
                        if isinstance(function, dict):
                            if function.get("name"):
                                entry["name"] = str(function["name"])
                            arguments = function.get("arguments")
                            if isinstance(arguments, str):
                                if entry.get("object_arguments"):
                                    # The call was already completed as an
                                    # object; appending a stray fragment would
                                    # produce `{"a":1}{"a":1}`.
                                    continue
                                entry["arguments"] += arguments
                            elif arguments is not None:
                                # A whole-object argument value is complete on
                                # its own, so it replaces any partial string
                                # earlier chunks accumulated: keeping the
                                # fragment left invalid JSON behind.
                                entry["arguments"] = tool_arguments(arguments)
                                entry["object_arguments"] = True
                if choice.get("finish_reason"):
                    finish_reason = str(choice["finish_reason"])
                    saw_terminal = True
        except httpx2.HTTPError as exc:
            raise ProviderError(f"provider stream interrupted: {exc}") from exc

        tool_calls: list[ToolCall] = []
        # Sorting by stream index replays the calls in the order the model emitted
        # them; dict insertion order can differ when a later chunk fills in an
        # earlier index.
        for index in sorted(calls):
            entry = calls[index]
            if not entry["name"]:
                continue
            tool_calls.append(
                ToolCall(
                    id=entry["id"] or f"call_{index}",
                    name=entry["name"],
                    arguments=entry["arguments"] or "{}",
                )
            )
        if not saw_terminal:
            # The connection closed before the provider sent finish_reason or
            # [DONE]. Treating that as a normal stop silently truncates answers
            # and can execute a half-received tool call.
            finish_reason = "incomplete"
        elif finish_reason is None:
            finish_reason = "tool_calls" if tool_calls else "stop"
        if not content_parts and not tool_calls and not saw_terminal:
            # `saw_terminal` is re-read here on purpose: a stream that terminated
            # cleanly with no content is a legal empty answer, while one that died
            # without a terminal event is a broken response.
            raise ProviderError("provider returned an empty stream")
        _validate_tool_call_ids(tool_calls)
        return ProviderReply(
            content="".join(content_parts),
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            usage=usage,
            title=self._reply_title,
            reasoning=self._reply_reasoning,
            server_tools=self._server_steps,
            citations=self._server_citations,
        )

    def _parse_chat_payload(
        self,
        data: Any,
        *,
        on_text: Callable[[str], None] | None,
        on_thinking: Callable[[str], None] | None,
    ) -> ProviderReply:
        """Parse one non-streaming Chat Completions response body."""
        if not isinstance(data, dict):
            raise ProviderError("provider response must be an object")
        if data.get("error"):
            raise ProviderError(f"provider response failed: {data['error']}")
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderError("provider response has no choices")
        choice = choices[0]
        if not isinstance(choice, dict):
            raise ProviderError("provider response choice must be an object")
        message = choice.get("message")
        if not isinstance(message, dict):
            raise ProviderError("provider response has no message")
        content = content_text(message.get("content")) or content_text(
            message.get("refusal")
        )
        if content and on_text is not None:
            on_text(content)
        reasoning = content_text(message.get("reasoning_content")) or content_text(
            message.get("reasoning")
        )
        if reasoning and on_thinking is not None:
            on_thinking(reasoning)
        calls: list[ToolCall] = []
        raw_calls = message.get("tool_calls")
        if isinstance(raw_calls, list):
            for index, raw_call in enumerate(raw_calls):
                if not isinstance(raw_call, dict):
                    continue
                function = raw_call.get("function")
                if not isinstance(function, dict):
                    continue
                name = str(function.get("name") or "")
                if not name:
                    continue
                calls.append(
                    ToolCall(
                        id=str(raw_call.get("id") or f"call_{index}"),
                        name=name,
                        arguments=tool_arguments(function.get("arguments")),
                    )
                )
        finish_reason = choice.get("finish_reason")
        raw_title = message.get("title")
        from .server_tools import chat_annotations, chat_blocks

        server_blocks = chat_blocks(message)
        if server_blocks:
            # A non-streaming response has no live events to miss: the whole
            # list is available at once.
            self._emit_server_tool(server_blocks)
        _validate_tool_call_ids(calls)
        return ProviderReply(
            content=content,
            tool_calls=calls,
            # An empty string is a missing reason, not a reason: the stream path
            # already ignores it, and keeping `""` made the agent report a
            # complete answer as unfinished and `/summary` refuse with
            # "finish reason ''".
            finish_reason=str(finish_reason) if finish_reason else None,
            usage=normalize_usage(data.get("usage")),
            title=(
                " ".join(raw_title.split())
                if isinstance(raw_title, str) and raw_title.strip()
                else None
            ),
            reasoning=reasoning,
            server_tools=server_blocks,
            citations=chat_annotations(message.get("annotations")),
        )

    def _chat_regular_request(
        self,
        payload: dict[str, Any],
        *,
        on_text: Callable[[str], None] | None,
        on_thinking: Callable[[str], None] | None,
    ) -> ProviderReply:
        """Request a non-streaming reply, accepting SSE if the server sends it."""
        response = self._open(payload)
        try:
            # Some gateways ignore `stream: false` and answer with SSE anyway, so
            # the content type, not the request flag, selects the parser.
            if is_event_stream(response):
                return self._parse_chat_stream(
                    response.iter_lines(), on_text=on_text, on_thinking=on_thinking
                )
            parsed, data = decode_json_body(self._read_body(response))
            if not parsed:
                raise ProviderError("provider returned invalid JSON")
        finally:
            response.close()
        return self._parse_chat_payload(data, on_text=on_text, on_thinking=on_thinking)
