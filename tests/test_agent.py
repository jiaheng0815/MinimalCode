from __future__ import annotations

import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from minimalcode.agent import Agent, estimate_text_tokens, estimate_tokens
from minimalcode.config import load_settings
from minimalcode.highlight import strip_ansi
from minimalcode.prompt import SUMMARY_START, build_system_prompt
from minimalcode.provider import (
    OpenAICompatibleProvider,
    ProviderError,
    ProviderReply,
    ToolCall,
)
from minimalcode.session import SessionStore
from minimalcode.shell import detect_shell
from minimalcode.tools import ToolError, ToolRuntime


class FakeProvider:
    def __init__(self):
        self.name = "fake"
        self.model = "fake-model"
        self.context_window = 100_000
        self.responses = [
            ProviderReply(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_1",
                        name="write",
                        arguments=json.dumps({"path": "result.txt", "content": "ok\n"}),
                    )
                ],
                finish_reason="tool_calls",
                usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            ),
            ProviderReply(
                content="done",
                tool_calls=[],
                finish_reason="stop",
                usage={"prompt_tokens": 20, "completion_tokens": 2, "total_tokens": 22},
            ),
        ]

    def stream_chat(self, messages, *, tools=None, on_text=None, on_thinking=None):
        reply = self.responses.pop(0)
        if reply.content and on_text:
            on_text(reply.content)
        return reply

    def complete_text(self, messages):
        return "summary"


class BurstToolProvider:
    name = "fake"
    model = "fake-model"
    context_window = 100_000

    def stream_chat(self, messages, *, tools=None, on_text=None, on_thinking=None):
        return ProviderReply(
            content="",
            tool_calls=[
                ToolCall(
                    id=f"call_{index}",
                    name="write",
                    arguments=json.dumps(
                        {"path": f"burst-{index}.txt", "content": "nope\n"}
                    ),
                )
                for index in range(40)
            ],
            finish_reason="tool_calls",
            usage={},
        )


class MarkdownProvider(FakeProvider):
    text = "# Result\n\n**done**\n"

    def __init__(self):
        self.name = "fake"
        self.model = "fake-model"
        self.context_window = 100_000

    def stream_chat(self, messages, *, tools=None, on_text=None, on_thinking=None):
        if on_text:
            on_text(self.text[:8])
            on_text(self.text[8:])
        return ProviderReply(
            content=self.text,
            tool_calls=[],
            finish_reason="stop",
            usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        )


class ThinkingProvider(MarkdownProvider):
    def __init__(self) -> None:
        self.name = "fake"
        self.model = "fake-model"
        self.context_window = 100_000

    def stream_chat(self, messages, *, tools=None, on_text=None, on_thinking=None):
        if on_thinking:
            on_thinking("checking files")
        if on_text:
            on_text("done")
        return ProviderReply(
            content="done",
            tool_calls=[],
            finish_reason="stop",
            usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        )


class ShellProvider(FakeProvider):
    def __init__(self) -> None:
        self.name = "fake"
        self.model = "fake-model"
        self.context_window = 100_000
        self.responses = [
            ProviderReply(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_shell",
                        name="shell",
                        arguments=json.dumps({"command": "show output"}),
                    )
                ],
                finish_reason="tool_calls",
                usage={"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
            ),
            ProviderReply(
                content="done",
                tool_calls=[],
                finish_reason="stop",
                usage={"prompt_tokens": 20, "completion_tokens": 1, "total_tokens": 21},
            ),
        ]


class DelegatingProvider(FakeProvider):
    """Ask for a fixed batch of tool calls, then finish with plain text."""

    def __init__(self, calls: list[ToolCall]) -> None:
        self.name = "fake"
        self.model = "fake-model"
        self.context_window = 100_000
        self.responses = [
            ProviderReply(
                content="",
                tool_calls=calls,
                finish_reason="tool_calls",
                usage={},
            ),
            ProviderReply(
                content="done", tool_calls=[], finish_reason="stop", usage={}
            ),
        ]


class TwoTurnProvider(FakeProvider):
    def __init__(self) -> None:
        self.name = "fake"
        self.model = "fake-model"
        self.context_window = 100_000
        self.responses = [
            ProviderReply(
                content="first",
                tool_calls=[],
                finish_reason="stop",
                usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            ),
            ProviderReply(
                content="second",
                tool_calls=[],
                finish_reason="stop",
                usage={"prompt_tokens": 20, "completion_tokens": 2, "total_tokens": 22},
            ),
        ]


class TtyBuffer(io.StringIO):
    def isatty(self) -> bool:
        return True


class RecordingProvider(FakeProvider):
    """Return a plain stop reply and keep every request it received."""

    def __init__(self) -> None:
        self.name = "fake"
        self.model = "fake-model"
        self.context_window = 100_000
        self.requests: list[list[dict]] = []

    def stream_chat(self, messages, *, tools=None, on_text=None, on_thinking=None):
        self.requests.append([dict(message) for message in messages])
        if on_text:
            on_text("ok")
        return ProviderReply(
            content="ok",
            tool_calls=[],
            finish_reason="stop",
            usage={"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
        )


class BadArgumentsProvider(ShellProvider):
    """Ask for a tool with a malformed optional argument."""

    def __init__(self) -> None:
        super().__init__()
        self.responses[0].tool_calls = [
            ToolCall(
                id="call_bad",
                name="grep",
                arguments=json.dumps({"pattern": "x", "glob": 5}),
            )
        ]


class DeepArgumentsProvider(FakeProvider):
    def __init__(self) -> None:
        self.name = "fake"
        self.model = "fake-model"
        self.context_window = 100_000
        self.responses = [
            ProviderReply(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_deep",
                        name="read",
                        arguments='{"x":' * 20_000 + "0" + "}" * 20_000,
                    )
                ],
                finish_reason="tool_calls",
                usage={},
            ),
            ProviderReply(
                content="done",
                tool_calls=[],
                finish_reason="stop",
                usage={},
            ),
        ]


class TruncatedToolProvider(FakeProvider):
    def __init__(self, finish_reason: str = "length") -> None:
        self.name = "fake"
        self.model = "fake-model"
        self.context_window = 100_000
        self.responses = [
            ProviderReply(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_partial",
                        name="write",
                        arguments='{"path":"partial.txt","content":"',
                    )
                ],
                finish_reason=finish_reason,
            )
        ]


class EmptyReplyProvider(FakeProvider):
    def __init__(self) -> None:
        self.name = "fake"
        self.model = "fake-model"
        self.context_window = 100_000
        self.responses = [
            ProviderReply(content="", tool_calls=[], finish_reason="stop", usage={}),
        ]


class FilteredReplyProvider(FakeProvider):
    def __init__(self) -> None:
        self.name = "fake"
        self.model = "fake-model"
        self.context_window = 100_000
        self.responses = [
            ProviderReply(
                content="partial answer",
                tool_calls=[],
                finish_reason="content_filter",
                usage={},
            ),
        ]


class AgentTests(unittest.TestCase):
    def test_responses_skips_new_and_historical_reminders(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace, provider="fake", model="fake-model", save=False
            )
            history = [
                {"role": "system", "content": "stored system"},
                {"role": "latest_reminder", "content": "stale reminder"},
                {"role": "user", "content": "earlier"},
                {"role": "assistant", "content": "answer"},
            ]
            for message in history:
                session.append_message(message)
            provider = RecordingProvider()
            provider.protocol = "openai_chat"
            provider.latest_reminder_enabled = True
            agent = Agent(
                settings=settings,
                provider=provider,
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            provider.protocol = "openai_responses"

            self.assertIsNone(agent._reminder_message())
            agent.run("continue")

            self.assertEqual(len(provider.requests), 1)
            request = provider.requests[0]
            self.assertEqual(request[0]["role"], "system")
            self.assertEqual(
                request[1:],
                [
                    history[0],
                    *history[2:],
                    {"role": "user", "content": "continue"},
                ],
            )
            self.assertEqual(session.messages[: len(history)], history)
            self.assertEqual(
                [message["role"] for message in session.messages],
                [
                    "system",
                    "latest_reminder",
                    "user",
                    "assistant",
                    "user",
                    "assistant",
                ],
            )

    def test_supported_protocols_receive_new_reminders(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            for protocol in ("openai_chat", "anthropic_messages"):
                with self.subTest(protocol=protocol):
                    session = SessionStore(settings).create(
                        workspace, provider="fake", model="fake-model", save=False
                    )
                    provider = RecordingProvider()
                    provider.protocol = protocol
                    provider.latest_reminder_enabled = True
                    agent = Agent(
                        settings=settings,
                        provider=provider,
                        session=session,
                        tool_runtime=ToolRuntime(settings, workspace, shell),
                        shell=shell,
                        quiet=True,
                        stream_output=False,
                    )

                    result = agent.run("hello")

                    self.assertTrue(result.completed)
                    self.assertEqual(len(provider.requests), 1)
                    request = provider.requests[0]
                    self.assertEqual(
                        [message["role"] for message in request],
                        ["system", "latest_reminder", "user"],
                    )
                    reminder, user_message = request[-2:]
                    self.assertEqual(reminder["role"], "latest_reminder")
                    self.assertTrue(reminder["content"])
                    self.assertEqual(user_message, {"role": "user", "content": "hello"})
                    self.assertEqual(
                        [message["role"] for message in session.messages],
                        ["latest_reminder", "user", "assistant"],
                    )

    def test_a_burst_of_tool_calls_is_refused_without_executing_any(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(home)
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace, provider="fake", model="fake-model", save=False
            )
            agent = Agent(
                settings=settings,
                provider=BurstToolProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            result = agent.run("write everything")
        self.assertFalse(result.completed)
        self.assertEqual(list(workspace.glob("burst-*.txt")), [])
        tool_messages = [
            message for message in session.messages if message["role"] == "tool"
        ]
        self.assertEqual(len(tool_messages), 40)
        self.assertIn("limit is", tool_messages[0]["content"])

    def test_each_model_request_announces_one_round(self) -> None:
        """A front end needs one block per request to keep the order 思考→正文→工具."""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace, provider="fake", model="fake-model", save=False
            )
            rounds: list[int] = []

            class RoundRecordingAgent(Agent):
                def _begin_round(self) -> None:
                    rounds.append(len(rounds) + 1)

            agent = RoundRecordingAgent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            result = agent.run("write result.txt")
        # A tool round followed by a final answer is two model requests.
        self.assertTrue(result.completed)
        self.assertEqual(rounds, [1, 2])

    def test_tool_loop_writes_file_and_records_session(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(home)
            shell = detect_shell()
            store = SessionStore(settings)
            session = store.create(
                workspace,
                provider="fake",
                model="fake-model",
                save=True,
            )
            provider = FakeProvider()
            agent = Agent(
                settings=settings,
                provider=provider,
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            result = agent.run("write result.txt")
            self.assertEqual(agent.max_turns, 1000)
            self.assertTrue(result.completed)
            self.assertEqual(result.turns, 2)
            self.assertEqual(
                (workspace / "result.txt").read_text(encoding="utf-8"), "ok\n"
            )
            self.assertEqual(session.messages[0]["role"], "user")
            self.assertEqual(session.messages[1]["role"], "assistant")
            self.assertEqual(session.messages[2]["role"], "tool")
            self.assertEqual(session.messages[3]["role"], "assistant")

    def test_adjacent_subagent_calls_run_concurrently(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            provider = DelegatingProvider(
                [
                    ToolCall(
                        id="call_a",
                        name="subagent",
                        arguments=json.dumps({"task": "review a"}),
                    ),
                    ToolCall(
                        id="call_b",
                        name="subagent",
                        arguments=json.dumps({"task": "review b"}),
                    ),
                ]
            )
            tools = ToolRuntime(settings, workspace, shell)
            barrier = threading.Barrier(2, timeout=10)

            def fake_subagent(
                task: str,
                cwd: str = ".",
                timeout: float | None = None,
                max_turns: int | None = None,
            ) -> dict[str, object]:
                # Both children must be in flight at once; a sequential loop
                # leaves the first one here until the barrier times out.
                barrier.wait()
                return {"status": "success", "exit_code": 0, "stdout": task}

            tools.subagent = fake_subagent
            agent = Agent(
                settings=settings,
                provider=provider,
                session=session,
                tool_runtime=tools,
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            result = agent.run("delegate both")
        self.assertTrue(result.completed)
        tool_messages = [
            message for message in session.messages if message["role"] == "tool"
        ]
        self.assertEqual(
            [message["tool_call_id"] for message in tool_messages],
            ["call_a", "call_b"],
        )
        self.assertIn("review a", tool_messages[0]["content"])
        self.assertIn("review b", tool_messages[1]["content"])

    def test_subagents_separated_by_another_tool_stay_sequential(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            provider = DelegatingProvider(
                [
                    ToolCall(
                        id="call_a",
                        name="subagent",
                        arguments=json.dumps({"task": "a"}),
                    ),
                    ToolCall(
                        id="call_shell",
                        name="shell",
                        arguments=json.dumps({"command": "step"}),
                    ),
                    ToolCall(
                        id="call_b",
                        name="subagent",
                        arguments=json.dumps({"task": "b"}),
                    ),
                ]
            )
            tools = ToolRuntime(settings, workspace, shell)
            events: list[str] = []

            def fake_subagent(
                task: str,
                cwd: str = ".",
                timeout: float | None = None,
                max_turns: int | None = None,
            ) -> dict[str, object]:
                events.append(f"subagent:{task}")
                return {"status": "success", "exit_code": 0, "stdout": task}

            def fake_shell(
                command: str,
                timeout: float | None = None,
                cwd: str = ".",
            ) -> dict[str, object]:
                events.append(f"shell:{command}")
                return {"status": "success", "exit_code": 0, "stdout": ""}

            tools.subagent = fake_subagent
            tools.shell = fake_shell
            agent = Agent(
                settings=settings,
                provider=provider,
                session=session,
                tool_runtime=tools,
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            result = agent.run("delegate around a command")
        self.assertTrue(result.completed)
        # A subagent group never overlaps its neighbours: the shell command
        # between the two calls keeps the request order observable.
        self.assertEqual(events, ["subagent:a", "shell:step", "subagent:b"])

    def test_adjacent_read_only_calls_run_concurrently(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            tools = ToolRuntime(settings, workspace, shell)
            tools.write("a.txt", "alpha\n")
            tools.write("b.txt", "beta\n")
            provider = DelegatingProvider(
                [
                    ToolCall(
                        id="call_a",
                        name="read",
                        arguments=json.dumps({"path": "a.txt"}),
                    ),
                    ToolCall(
                        id="call_b",
                        name="read",
                        arguments=json.dumps({"path": "b.txt"}),
                    ),
                ]
            )
            barrier = threading.Barrier(2, timeout=10)
            plain_read = tools.read

            def fake_read(
                path: str, start_line: int = 1, end_line: int | None = None
            ) -> dict[str, object]:
                # Both reads must be in flight at once; a sequential loop leaves
                # the first one here until the barrier times out.
                barrier.wait()
                return plain_read(path, start_line, end_line)

            tools.read = fake_read
            agent = Agent(
                settings=settings,
                provider=provider,
                session=session,
                tool_runtime=tools,
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            result = agent.run("read both")
        self.assertTrue(result.completed)
        tool_messages = [
            message for message in session.messages if message["role"] == "tool"
        ]
        self.assertEqual(
            [message["tool_call_id"] for message in tool_messages],
            ["call_a", "call_b"],
        )
        self.assertIn("alpha", tool_messages[0]["content"])
        self.assertIn("beta", tool_messages[1]["content"])

    def test_a_group_larger_than_the_limit_still_runs_every_call(self) -> None:
        # `max_parallel: 1` used to run only the first call of an adjacent
        # group and skip the rest, leaving their tool messages missing.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            settings.data["tools"]["max_parallel"] = 1
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            tools = ToolRuntime(settings, workspace, shell)
            tools.write("a.txt", "alpha\n")
            provider = DelegatingProvider(
                [
                    ToolCall(
                        id="call_a",
                        name="read",
                        arguments=json.dumps({"path": "a.txt"}),
                    ),
                    ToolCall(
                        id="call_b",
                        name="read",
                        arguments=json.dumps({"path": "a.txt"}),
                    ),
                ]
            )
            agent = Agent(
                settings=settings,
                provider=provider,
                session=session,
                tool_runtime=tools,
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            result = agent.run("read twice")
        self.assertTrue(result.completed)
        tool_messages = [
            message for message in session.messages if message["role"] == "tool"
        ]
        self.assertEqual(
            [message["tool_call_id"] for message in tool_messages],
            ["call_a", "call_b"],
        )
        self.assertIn("alpha", tool_messages[0]["content"])
        self.assertIn("alpha", tool_messages[1]["content"])

    def test_a_write_between_reads_keeps_them_sequential(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            tools = ToolRuntime(settings, workspace, shell)
            tools.write("a.txt", "alpha\n")
            provider = DelegatingProvider(
                [
                    ToolCall(
                        id="call_a",
                        name="read",
                        arguments=json.dumps({"path": "a.txt"}),
                    ),
                    ToolCall(
                        id="call_write",
                        name="write",
                        arguments=json.dumps({"path": "c.txt", "content": "c\n"}),
                    ),
                    ToolCall(
                        id="call_b",
                        name="read",
                        arguments=json.dumps({"path": "a.txt"}),
                    ),
                ]
            )
            events: list[str] = []
            plain_read = tools.read

            def fake_read(
                path: str, start_line: int = 1, end_line: int | None = None
            ) -> dict[str, object]:
                events.append(f"{path}:{threading.current_thread().name}")
                return plain_read(path, start_line, end_line)

            tools.read = fake_read
            agent = Agent(
                settings=settings,
                provider=provider,
                session=session,
                tool_runtime=tools,
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            result = agent.run("read around a write")
        self.assertTrue(result.completed)
        # A read next to a write must not be moved to a worker: the write could
        # otherwise land between the read's path check and its open.
        self.assertEqual(events, [f"a.txt:{threading.main_thread().name}"] * 2)

    def test_disabled_tools_are_not_advertised(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            settings.data["tools"]["allow"] = ["read", "grep"]
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )
        names = {schema["function"]["name"] for schema in agent.tool_schemas}
        self.assertEqual(names, {"read", "grep"})
        self.assertEqual(sorted(agent.tools.allowed_tools), ["grep", "read"])

    def test_switch_runtime_and_new_session_reset_model_state(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            agent.last_prompt_tokens = 123

            provider = FakeProvider()
            provider.name = "other"
            provider.model = "other-model"
            provider.thinking = "low"
            provider.context_window = 4096
            runtime = ToolRuntime(
                settings,
                workspace,
                shell,
                provider_name="other",
                model="other-model",
                thinking="low",
            )
            agent.switch_runtime(provider, runtime)

            self.assertIs(agent.provider, provider)
            self.assertIs(agent.tools, runtime)
            self.assertEqual(agent.last_prompt_tokens, 0)
            self.assertEqual(agent.status()["model"], "other-model")

            agent.total_usage["total_tokens"] = 9
            agent.last_prompt_tokens = 321
            agent.estimated_turns = 2
            agent._system_prompt = "cached"
            next_session = SessionStore(settings).create(
                workspace,
                provider="other",
                model="other-model",
                save=False,
            )
            agent.new_session(next_session, runtime)

            self.assertIs(agent.session, next_session)
            self.assertEqual(agent.total_usage["total_tokens"], 0)
            self.assertEqual(agent.last_prompt_tokens, 0)
            self.assertEqual(agent.estimated_turns, 0)
            self.assertIsNone(agent._system_prompt)

    def test_run_usage_is_per_turn_while_usage_accumulates(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            agent = Agent(
                settings=settings,
                provider=TwoTurnProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            first = agent.run("one")
            second = agent.run("two")

            self.assertEqual(first.run_usage["total_tokens"], 15)
            self.assertEqual(second.run_usage["total_tokens"], 22)
            self.assertEqual(second.usage["total_tokens"], 37)
            self.assertFalse(first.usage_estimated)
            self.assertFalse(second.usage_estimated)

    def test_missing_usage_is_estimated_and_flagged(self) -> None:
        class NoUsageProvider(FakeProvider):
            def __init__(self) -> None:
                self.name = "fake"
                self.model = "fake-model"
                self.thinking = "high"
                self.context_window = 100_000
                self.responses = [
                    ProviderReply(
                        content="一个中文的回答",
                        tool_calls=[],
                        finish_reason="stop",
                        usage={},
                    )
                ]

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace, provider="fake", model="fake-model", save=False
            )
            agent = Agent(
                settings=settings,
                provider=NoUsageProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            result = agent.run("answer")

            self.assertTrue(result.completed)
            self.assertTrue(result.usage_estimated)
            self.assertGreater(result.run_usage["completion_tokens"], 0)
            self.assertEqual(
                result.run_usage["total_tokens"],
                result.run_usage["prompt_tokens"]
                + result.run_usage["completion_tokens"],
            )
            self.assertTrue(agent.status()["usage_estimated"])

    def test_tokens_per_second_measures_model_request_time(self) -> None:
        class StreamingProvider(FakeProvider):
            thinking = "high"

            def stream_chat(
                self, messages, *, tools=None, on_text=None, on_thinking=None
            ):
                if on_text:
                    on_text("done")
                    time.sleep(0.05)
                return ProviderReply(
                    content="done",
                    tool_calls=[],
                    finish_reason="stop",
                    usage={
                        "prompt_tokens": 10,
                        "completion_tokens": 5,
                        "total_tokens": 15,
                    },
                )

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace, provider="fake", model="fake-model", save=False
            )
            agent = Agent(
                settings=settings,
                provider=StreamingProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            result = agent.run("how fast")

            # The provider holds the request open for 0.05 s after the delta,
            # so the measured request time cannot be near zero; assert a
            # plausible rate instead of pinning wall-clock behavior.
            self.assertGreater(result.tokens_per_second, 0.0)
            self.assertLess(result.tokens_per_second, 500.0)
            self.assertGreater(agent.status()["tokens_per_second"], 0.0)

    def test_a_fast_stream_still_reports_a_speed(self) -> None:
        class FastProvider(FakeProvider):
            thinking = "high"

            def stream_chat(
                self, messages, *, tools=None, on_text=None, on_thinking=None
            ):
                if on_text:
                    on_text("done")
                return ProviderReply(
                    content="done",
                    tool_calls=[],
                    finish_reason="stop",
                    usage={
                        "prompt_tokens": 10,
                        "completion_tokens": 5,
                        "total_tokens": 15,
                    },
                )

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace, provider="fake", model="fake-model", save=False
            )
            agent = Agent(
                settings=settings,
                provider=FastProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            result = agent.run("how fast")

            # Windows ``time.monotonic`` ticks at 15.625 ms, so a request that
            # finishes inside one tick would measure 0 s and report 0 tok/s
            # unless the duration comes from the fine-grained ``perf_counter``
            # clock. A fast response must still produce a rate.
            self.assertGreater(result.tokens_per_second, 0.0)
            self.assertEqual(
                result.tokens_per_second,
                agent.status()["tokens_per_second"],
            )

    def test_tool_only_rounds_do_not_inflate_tokens_per_second(self) -> None:
        class FakeClock:
            def __init__(self) -> None:
                self.now = 0.0

            def perf_counter(self) -> float:
                return self.now

        class ToolLoopProvider(FakeProvider):
            thinking = "high"

            def __init__(self, clock: FakeClock) -> None:
                self.name = "fake"
                self.model = "fake-model"
                self.context_window = 100_000
                self.clock = clock
                self.turn = 0

            def stream_chat(
                self, messages, *, tools=None, on_text=None, on_thinking=None
            ):
                self.turn += 1
                if self.turn <= 3:
                    # A tool-call-only turn produces completion tokens without
                    # any text or reasoning delta. Its request time must still
                    # be paired with those tokens instead of piling them onto
                    # the next visible stream and inflating the rate.
                    self.clock.now += 2.0
                    return ProviderReply(
                        content="",
                        tool_calls=[
                            ToolCall(
                                id=f"call_{self.turn}",
                                name="write",
                                arguments=json.dumps(
                                    {
                                        "path": f"tool-{self.turn}.txt",
                                        "content": "ok\n",
                                    }
                                ),
                            )
                        ],
                        finish_reason="tool_calls",
                        usage={
                            "prompt_tokens": 10,
                            "completion_tokens": 100,
                            "total_tokens": 110,
                        },
                    )
                self.clock.now += 1.0
                if on_text:
                    on_text("done")
                self.clock.now += 1.0
                return ProviderReply(
                    content="done",
                    tool_calls=[],
                    finish_reason="stop",
                    usage={
                        "prompt_tokens": 10,
                        "completion_tokens": 20,
                        "total_tokens": 30,
                    },
                )

            def complete_text(self, messages) -> str:
                return "summary"

        clock = FakeClock()
        with (
            tempfile.TemporaryDirectory() as temp,
            patch("minimalcode.agent.time", clock),
        ):
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace, provider="fake", model="fake-model", save=False
            )
            agent = Agent(
                settings=settings,
                provider=ToolLoopProvider(clock),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            result = agent.run("do the work")

        self.assertEqual(result.turns, 4)
        self.assertEqual(result.run_usage["completion_tokens"], 320)
        self.assertAlmostEqual(result.tokens_per_second, 40.0)
        self.assertEqual(agent.status()["tokens_per_second"], result.tokens_per_second)

    def test_non_streaming_response_uses_full_request_time(self) -> None:
        class FakeClock:
            def __init__(self) -> None:
                self.now = 0.0

            def perf_counter(self) -> float:
                return self.now

        class NonStreamingProvider(FakeProvider):
            def __init__(self, clock: FakeClock) -> None:
                self.name = "fake"
                self.model = "fake-model"
                self.context_window = 100_000
                self.clock = clock

            def stream_chat(
                self, messages, *, tools=None, on_text=None, on_thinking=None
            ):
                # A non-streaming provider invokes the callback once after the
                # full response has arrived. Timing only that callback would
                # measure ~0 s and report an absurdly high rate.
                self.clock.now += 3.0
                if on_text:
                    on_text("done")
                return ProviderReply(
                    content="done",
                    tool_calls=[],
                    finish_reason="stop",
                    usage={
                        "prompt_tokens": 10,
                        "completion_tokens": 15,
                        "total_tokens": 25,
                    },
                )

        clock = FakeClock()
        with (
            tempfile.TemporaryDirectory() as temp,
            patch("minimalcode.agent.time", clock),
        ):
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace, provider="fake", model="fake-model", save=False
            )
            agent = Agent(
                settings=settings,
                provider=NonStreamingProvider(clock),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            result = agent.run("how fast")

        self.assertAlmostEqual(result.tokens_per_second, 5.0)

    def test_tokens_per_second_is_zero_without_elapsed_time(self) -> None:
        class FakeClock:
            def perf_counter(self) -> float:
                return 0.0

        with (
            tempfile.TemporaryDirectory() as temp,
            patch("minimalcode.agent.time", FakeClock()),
        ):
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace, provider="fake", model="fake-model", save=False
            )
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            result = agent.run("how fast")

        self.assertEqual(result.tokens_per_second, 0.0)

    def test_malformed_tool_argument_does_not_escape_the_loop(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            agent = Agent(
                settings=settings,
                provider=BadArgumentsProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            result = agent.run("search")

            self.assertTrue(result.completed)
            tool_message = session.messages[2]
            self.assertEqual(tool_message["role"], "tool")
            self.assertIn("invalid arguments", tool_message["content"])

    def test_truncated_tool_call_is_not_executed(self) -> None:
        for finish_reason in ("length", "incomplete"):
            with (
                self.subTest(finish_reason=finish_reason),
                tempfile.TemporaryDirectory() as temp,
            ):
                root = Path(temp)
                workspace = root / "workspace"
                workspace.mkdir()
                settings = load_settings(root / ".MinimalCode")
                shell = detect_shell()
                session = SessionStore(settings).create(
                    workspace,
                    provider="fake",
                    model="fake-model",
                    save=False,
                )
                agent = Agent(
                    settings=settings,
                    provider=TruncatedToolProvider(finish_reason),
                    session=session,
                    tool_runtime=ToolRuntime(settings, workspace, shell),
                    shell=shell,
                    quiet=True,
                    stream_output=False,
                )

                result = agent.run("write it")

                self.assertFalse(result.completed)
                self.assertFalse((workspace / "partial.txt").exists())
                self.assertEqual(session.messages[-1]["role"], "tool")
                self.assertIn("not executed", session.messages[-1]["content"])

    def test_invalid_tool_call_ids_fail_before_any_tool_side_effect(self) -> None:
        for ids in (("",), ("call_dup", "call_dup")):
            with self.subTest(ids=ids), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                workspace = root / "workspace"
                workspace.mkdir()
                settings = load_settings(root / ".MinimalCode")
                shell = detect_shell()
                session = SessionStore(settings).create(
                    workspace,
                    provider="fake",
                    model="fake-model",
                    save=False,
                )
                provider = FakeProvider()
                provider.responses = [
                    ProviderReply(
                        content="",
                        tool_calls=[
                            ToolCall(
                                id=call_id,
                                name="write",
                                arguments=json.dumps(
                                    {
                                        "path": "should-not-exist.txt",
                                        "content": "nope",
                                    }
                                ),
                            )
                            for call_id in ids
                        ],
                        finish_reason="tool_calls",
                    )
                ]
                agent = Agent(
                    settings=settings,
                    provider=provider,
                    session=session,
                    tool_runtime=ToolRuntime(settings, workspace, shell),
                    shell=shell,
                    quiet=True,
                    stream_output=False,
                )

                with self.assertRaisesRegex(ProviderError, "empty|duplicate"):
                    agent.run("write it")

                self.assertFalse((workspace / "should-not-exist.txt").exists())
                self.assertEqual(
                    [message["role"] for message in session.messages], ["user"]
                )

    def test_repair_keeps_tool_results_in_call_order(self) -> None:
        from minimalcode.agent import _repair_tool_history

        messages = [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "a", "function": {"name": "read"}},
                    {"id": "b", "function": {"name": "read"}},
                ],
            },
            {"role": "tool", "tool_call_id": "b", "name": "read", "content": "b"},
        ]
        repaired, changed = _repair_tool_history(messages)
        self.assertTrue(changed)
        ids = [
            message["tool_call_id"] for message in repaired if message["role"] == "tool"
        ]
        self.assertEqual(ids, ["a", "b"])

        repaired, changed = _repair_tool_history(
            [
                messages[0],
                {"role": "tool", "tool_call_id": "a", "name": "read", "content": "a"},
            ]
        )
        self.assertTrue(changed)
        ids = [
            message["tool_call_id"] for message in repaired if message["role"] == "tool"
        ]
        self.assertEqual(ids, ["a", "b"])

    def test_repair_recovers_interrupted_tool_turn(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            store = SessionStore(settings)
            session = store.create(
                workspace,
                provider="fake",
                model="fake-model",
                save=True,
            )
            session.append_message({"role": "user", "content": "write it"})
            session.append_message(
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_lost",
                            "type": "function",
                            "function": {"name": "write", "arguments": "{}"},
                        }
                    ],
                }
            )

            Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            self.assertEqual(session.messages[-1]["role"], "tool")
            self.assertEqual(session.messages[-1]["tool_call_id"], "call_lost")
            self.assertIn("interrupted", session.messages[-1]["content"])
            reloaded = store.load(session.path)
            self.assertEqual(reloaded.messages[-1]["role"], "tool")
            self.assertIn("interrupted", reloaded.messages[-1]["content"])

    def test_repair_drops_orphan_and_duplicate_tool_results(self) -> None:
        from minimalcode.agent import _repair_tool_history

        messages = [
            {"role": "tool", "tool_call_id": "ghost", "name": "read", "content": "x"},
            {"role": "user", "content": "go"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [{"id": "a", "function": {"name": "read"}}],
            },
            {"role": "tool", "tool_call_id": "a", "name": "read", "content": "1"},
            {"role": "tool", "tool_call_id": "a", "name": "read", "content": "2"},
            {"role": "tool", "tool_call_id": "unknown", "name": "read", "content": "3"},
        ]
        repaired, changed = _repair_tool_history(messages)
        self.assertTrue(changed)
        self.assertEqual(
            [item["role"] for item in repaired], ["user", "assistant", "tool"]
        )
        self.assertEqual(repaired[-1]["content"], "1")

    def test_unexpected_tool_failure_becomes_a_tool_result(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            runtime = ToolRuntime(settings, workspace, shell)
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=runtime,
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            with patch.object(runtime, "dispatch", side_effect=RuntimeError("boom")):
                result = agent.run("write result.txt")

            self.assertTrue(result.completed)
            tool_message = session.messages[2]
            self.assertEqual(tool_message["role"], "tool")
            self.assertIn("boom", tool_message["content"])

    def test_deeply_nested_tool_json_becomes_a_tool_result(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            agent = Agent(
                settings=settings,
                provider=DeepArgumentsProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            result = agent.run("read it")

            self.assertTrue(result.completed)
            self.assertEqual(session.messages[2]["role"], "tool")
            self.assertIn("too deeply nested", session.messages[2]["content"])

    def test_compaction_finds_a_boundary_without_a_user_message(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            settings.data["context"]["keep_messages"] = 4
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            for index in range(8):
                session.append_message(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"id": f"c{index}", "function": {"name": "read"}}
                        ],
                    }
                )
                session.append_message(
                    {
                        "role": "tool",
                        "tool_call_id": f"c{index}",
                        "name": "read",
                        "content": "r",
                    }
                )
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            self.assertTrue(agent._compact(force=False))
            self.assertEqual(session.messages[0]["role"], "user")
            self.assertNotEqual(session.messages[2]["role"], "tool")

    def test_compaction_never_grows_the_history(self) -> None:
        """A cut that drops one message and adds the summary pair grows it.

        ``_compaction_boundaries`` falls back to index 1 when the only user
        message sits right after the head, so accepting any boundary that is
        "not the summary pair" made every compaction one message longer.
        """
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            settings.data["context"]["keep_messages"] = 4
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            session.append_message({"role": "assistant", "content": "head"})
            session.append_message({"role": "user", "content": "go"})
            for index in range(6):
                session.append_message(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"id": f"c{index}", "function": {"name": "read"}}
                        ],
                    }
                )
                session.append_message(
                    {
                        "role": "tool",
                        "tool_call_id": f"c{index}",
                        "name": "read",
                        "content": "r",
                    }
                )
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            before = len(session.messages)
            self.assertTrue(agent._compact(force=False))
            self.assertLessEqual(len(session.messages), before)
            self.assertEqual(session.messages[0]["role"], "user")

    def test_switching_provider_keeps_the_retry_notice_hook(self) -> None:
        """A switched provider must report retries the way ``__init__`` does.

        The two install sites used to disagree: the retry notice also feeds the
        desktop pet, and after a `/model` style switch that bubble went silent.
        """
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            tools = ToolRuntime(settings, workspace, shell)
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=tools,
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            class RetryingProvider(FakeProvider):
                notify = None

            replacement = RetryingProvider()
            agent.switch_runtime(replacement, tools)

            self.assertEqual(replacement.notify, agent._provider_notice)

    def test_a_failed_user_message_append_keeps_the_attachments(self) -> None:
        """An upload is queued once; a failed append must not eat it."""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            agent.pending_attachments = [
                {"file_id": "file-1", "filename": "notes.pdf", "purpose": "text"}
            ]

            with (
                patch(
                    "minimalcode.session.Session.append_message",
                    side_effect=OSError("disk full"),
                ),
                self.assertRaises(OSError),
            ):
                agent.run("read the document")

            self.assertEqual(
                [item["file_id"] for item in agent.pending_attachments], ["file-1"]
            )

    def test_repair_fills_null_content_behind_an_empty_tool_call_list(self) -> None:
        from minimalcode.agent import _repair_tool_history

        repaired, changed = _repair_tool_history(
            [{"role": "assistant", "content": None, "tool_calls": []}]
        )

        self.assertTrue(changed)
        self.assertEqual(repaired[0]["content"], "")

    def test_repair_tolerates_a_non_object_function(self) -> None:
        from minimalcode.agent import _repair_tool_history

        messages = [
            {"role": "user", "content": "go"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "a", "function": "read"},
                    {"id": "b", "function": {"name": "read"}},
                ],
            },
            {"role": "tool", "tool_call_id": "b", "name": "read", "content": "b"},
        ]
        repaired, changed = _repair_tool_history(messages)
        self.assertTrue(changed)
        self.assertEqual(
            [item.get("tool_call_id") for item in repaired if item["role"] == "tool"],
            ["a", "b"],
        )
        calls = repaired[1]["tool_calls"]
        self.assertEqual(
            [call["function"] for call in calls],
            [
                {"name": "read", "arguments": "{}"},
                {"name": "read", "arguments": "{}"},
            ],
        )

    def test_repaired_tool_history_is_valid_on_every_protocol(self) -> None:
        from minimalcode.agent import _repair_tool_history

        repaired, changed = _repair_tool_history(
            [
                {"role": "user", "content": "go"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {"id": "call_bad", "function": "read"},
                        {
                            "id": "call_good",
                            "type": "function",
                            "function": {
                                "name": "read",
                                "arguments": '{"path":"README.md"}',
                            },
                        },
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "call_bad",
                    "name": "read",
                    "content": "bad",
                },
                {
                    "role": "tool",
                    "tool_call_id": "call_good",
                    "name": "read",
                    "content": "good",
                },
            ]
        )
        self.assertTrue(changed)
        calls = repaired[1]["tool_calls"]
        self.assertTrue(all(isinstance(call["function"], dict) for call in calls))

        provider = OpenAICompatibleProvider(
            name="test",
            config={"base_url": "https://provider.test/v1"},
            model="model",
            thinking="none",
        )
        self.addCleanup(provider.close)

        chat_messages = provider._chat_payload(repaired, None)["messages"]
        chat_calls = chat_messages[1]["tool_calls"]
        self.assertTrue(all(isinstance(call["function"], dict) for call in chat_calls))

        responses_input = provider._responses_payload(repaired, None)["input"]
        response_types = [item.get("type") for item in responses_input]
        self.assertEqual(response_types.count("function_call"), 2)
        self.assertEqual(response_types.count("function_call_output"), 2)

        _, anthropic_messages = provider._anthropic_messages(repaired)
        assistant_blocks = anthropic_messages[1]["content"]
        tool_ids = {
            block["id"] for block in assistant_blocks if block.get("type") == "tool_use"
        }
        result_ids = {
            block["tool_use_id"]
            for message in anthropic_messages[2:]
            for block in message["content"]
            if block.get("type") == "tool_result"
        }
        self.assertEqual(tool_ids, {"call_bad", "call_good"})
        self.assertEqual(result_ids, tool_ids)

    def test_compaction_makes_progress_after_a_long_tool_loop(self) -> None:
        """A tool loop with no user boundary must not re-summarize the summary."""

        class RecordingCompactProvider(FakeProvider):
            def __init__(self) -> None:
                super().__init__()
                self.transcripts: list[str] = []

            def complete_text(self, messages):
                self.transcripts.append(str(messages[-1]["content"]))
                return "fresh summary"

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            settings.data["context"]["keep_messages"] = 4
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace, provider="fake", model="fake-model", save=False
            )
            # The state after an earlier compaction, followed by one long tool
            # loop: the nearest user message before the boundary is the summary
            # itself, so cutting there would summarize the summary again.
            session.append_message(
                {
                    "role": "user",
                    "content": (
                        "[Earlier conversation compacted. Continue from this "
                        "state.]\n\nprevious summary"
                    ),
                }
            )
            session.append_message(
                {"role": "assistant", "content": "Context received."}
            )
            session.append_message({"role": "user", "content": "run the tests"})
            for index in range(6):
                session.append_message(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": f"c{index}",
                                "function": {"name": "read", "arguments": "{}"},
                            }
                        ],
                    }
                )
                session.append_message(
                    {
                        "role": "tool",
                        "tool_call_id": f"c{index}",
                        "name": "read",
                        "content": f"result {index}",
                    }
                )
            provider = RecordingCompactProvider()
            agent = Agent(
                settings=settings,
                provider=provider,
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            before = len(session.messages)
            self.assertTrue(agent._compact(force=False))

            # The cut moved past the boundary that would not shrink anything,
            # and the transcript covers every message that was dropped.
            self.assertLess(len(session.messages), before - 1)
            self.assertEqual(session.messages[0]["role"], "user")
            self.assertIn("result 3", provider.transcripts[0])
            self.assertNotIn("result 5", provider.transcripts[0])

    def test_compaction_summarizes_large_early_messages(self) -> None:
        """Two big messages are worth replacing with a summary on their own."""
        transcripts: list[str] = []

        class RecordingCompactProvider(FakeProvider):
            def complete_text(self, messages):
                transcripts.append(str(messages[-1]["content"]))
                return "fresh summary"

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            settings.data["context"]["keep_messages"] = 4
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace, provider="fake", model="fake-model", save=False
            )
            session.append_message({"role": "user", "content": "open the first issue"})
            session.append_message({"role": "assistant", "content": "opened it"})
            for index in range(3):
                session.append_message(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": f"d{index}",
                                "function": {"name": "read", "arguments": "{}"},
                            }
                        ],
                    }
                )
                session.append_message(
                    {
                        "role": "tool",
                        "tool_call_id": f"d{index}",
                        "name": "read",
                        "content": f"output {index}",
                    }
                )
            agent = Agent(
                settings=settings,
                provider=RecordingCompactProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            # The only boundary drops the first user message and its answer,
            # which is still worth summarizing even though the head pair that
            # replaces them keeps the message count unchanged.
            self.assertTrue(agent._compact(force=False))
            self.assertEqual(len(transcripts), 1)
            self.assertIn("open the first issue", transcripts[0])
            self.assertEqual(session.messages[0]["role"], "user")

    def test_should_compact_prefers_reported_prompt_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            agent.last_prompt_tokens = 90_000
            with patch("minimalcode.agent.estimate_tokens") as estimate:
                self.assertTrue(agent.should_compact())
            estimate.assert_not_called()

            agent.last_prompt_tokens = 0
            with patch("minimalcode.agent.estimate_tokens", return_value=1) as estimate:
                self.assertFalse(agent.should_compact())
            estimate.assert_called_once()

    def test_failed_compaction_is_not_retried_until_history_grows(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            for index in range(30):
                session.messages.append(
                    {"role": "user", "content": f"message {index} " + "x" * 200}
                )
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            agent.last_prompt_tokens = 90_000
            with patch.object(
                agent, "_complete_text", side_effect=ProviderError("down")
            ) as complete:
                self.assertFalse(agent._compact(force=False))
            complete.assert_called_once()
            # The next turn must not send the same failed summary request.
            self.assertFalse(agent.should_compact())
            session.messages.append({"role": "user", "content": "new work"})
            self.assertTrue(agent.should_compact())

    def test_write_summary_creates_the_workspace_agents_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            session.append_message({"role": "user", "content": "add a test"})
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            target = agent.write_summary()

            self.assertEqual(target, (workspace / "AGENTS.md").resolve())
            text = target.read_text(encoding="utf-8")
            self.assertIn("summary", text)
            self.assertNotIn("add a test", text)

    def test_write_summary_is_refused_in_a_read_only_session(self) -> None:
        # The summary used to call `tools.write` directly, which bypassed the
        # `--read-only` and `tools.allow` enforcement in `dispatch`.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            session.append_message({"role": "user", "content": "add a test"})
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell, read_only=True),
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            with self.assertRaisesRegex(ToolError, "disabled by --read-only"):
                agent.write_summary()
            self.assertFalse((workspace / "AGENTS.md").exists())

    def test_write_summary_replaces_a_previous_block_and_keeps_prose(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            session.append_message({"role": "user", "content": "add a test"})
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            existing = "# Notes\n\nkeep me\n"
            (workspace / "AGENTS.md").write_text(existing, encoding="utf-8")

            target = agent.write_summary()
            with patch.object(
                agent.provider, "complete_text", return_value="second summary"
            ):
                agent.write_summary()

            text = target.read_text(encoding="utf-8")
            self.assertTrue(text.startswith(existing))
            self.assertEqual(text.count("second summary"), 1)
            # The block written by the first call must be gone, not duplicated.
            self.assertNotIn(f"{SUMMARY_START}\nsummary\n", text)

    def test_write_summary_refuses_an_empty_provider_reply(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            with (
                patch.object(agent.provider, "complete_text", return_value="  "),
                self.assertRaises(ProviderError),
            ):
                agent.write_summary()

            self.assertFalse((workspace / "AGENTS.md").exists())

    def test_write_summary_refuses_an_unreadable_agents_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            target = workspace / "AGENTS.md"
            target.write_bytes(b"# Notes\n\xff\xfe broken\n")

            with self.assertRaises(ToolError):
                agent.write_summary()

            self.assertEqual(target.read_bytes(), b"# Notes\n\xff\xfe broken\n")

    def test_streamed_markdown_is_highlighted_on_a_tty(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            output = TtyBuffer()
            with patch(
                "minimalcode.highlight.color._supports_color", return_value=True
            ):
                agent = Agent(
                    settings=settings,
                    provider=MarkdownProvider(),
                    session=session,
                    tool_runtime=ToolRuntime(settings, workspace, shell),
                    shell=shell,
                    output=output,
                    error_output=io.StringIO(),
                    quiet=True,
                )
                agent.run("show markdown")

            rendered = output.getvalue()
            self.assertIn("\x1b[", rendered)
            self.assertEqual(strip_ansi(rendered), "Result\n\ndone\n")

    def test_reasoning_is_rendered_in_the_h6_heading_style(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            output = TtyBuffer()
            with patch(
                "minimalcode.highlight.color._supports_color", return_value=True
            ):
                agent = Agent(
                    settings=settings,
                    provider=ThinkingProvider(),
                    session=session,
                    tool_runtime=ToolRuntime(settings, workspace, shell),
                    shell=shell,
                    output=output,
                    error_output=io.StringIO(),
                    quiet=True,
                )
                agent.run("look around")

            rendered = output.getvalue()
            self.assertIn("\x1b[2;38;5;245mchecking files\x1b[0m", rendered)
            self.assertEqual(strip_ansi(rendered), "checking files\ndone")

    def test_reasoning_is_not_written_without_ansi_support(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            output = io.StringIO()
            agent = Agent(
                settings=settings,
                provider=ThinkingProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                output=output,
                error_output=io.StringIO(),
                quiet=True,
            )
            agent.run("look around")

            self.assertEqual(output.getvalue(), "done")

    def test_instructions_are_re_read_at_the_start_of_each_run(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            with patch(
                "minimalcode.agent.build_system_prompt",
                wraps=build_system_prompt,
            ) as build:
                agent = Agent(
                    settings=settings,
                    provider=TwoTurnProvider(),
                    session=session,
                    tool_runtime=ToolRuntime(settings, workspace, shell),
                    shell=shell,
                    quiet=True,
                    stream_output=False,
                )
                agent.run("first")
                agent.run("second")

            self.assertEqual(build.call_count, 2)

    def test_each_run_starts_with_the_current_agents_and_claude_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            (workspace / "AGENTS.md").write_text("ALPHA-RULE\n", encoding="utf-8")
            provider = RecordingProvider()
            agent = Agent(
                settings=settings,
                provider=provider,
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            agent.run("first")
            (workspace / "AGENTS.md").write_text("GAMMA-RULE\n", encoding="utf-8")
            (workspace / "CLAUDE.md").write_text("BETA-RULE\n", encoding="utf-8")
            agent.run("second")

            first_system = provider.requests[0][0]
            second_system = provider.requests[1][0]
            self.assertEqual(first_system["role"], "system")
            self.assertIn("ALPHA-RULE", first_system["content"])
            self.assertNotIn("BETA-RULE", first_system["content"])
            self.assertEqual(second_system["role"], "system")
            self.assertIn("GAMMA-RULE", second_system["content"])
            self.assertIn("BETA-RULE", second_system["content"])
            self.assertNotIn("ALPHA-RULE", second_system["content"])

    def test_runs_without_instruction_files_still_start(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            provider = RecordingProvider()
            agent = Agent(
                settings=settings,
                provider=provider,
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            result = agent.run("hello")

            self.assertTrue(result.completed)
            system = provider.requests[0][0]["content"]
            self.assertIn("MinimalCode", system)
            self.assertNotIn("Repository instructions", system)

    def test_empty_completion_is_reported_as_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            errors = io.StringIO()
            agent = Agent(
                settings=settings,
                provider=EmptyReplyProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                output=io.StringIO(),
                error_output=errors,
                stream_output=False,
            )

            result = agent.run("say something")

            self.assertFalse(result.completed)
            self.assertEqual(result.text, "")
            self.assertIn("empty response", errors.getvalue())

    def test_finish_reason_is_reported_for_a_stopped_turn(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            errors = io.StringIO()
            agent = Agent(
                settings=settings,
                provider=FilteredReplyProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                output=io.StringIO(),
                error_output=errors,
                stream_output=False,
            )

            result = agent.run("say something")

            self.assertFalse(result.completed)
            self.assertEqual(result.text, "partial answer")
            self.assertIn("partial answer", errors.getvalue())
            self.assertIn("content_filter", errors.getvalue())

    def test_finish_reason_is_reported_when_the_last_allowed_turn_stops_early(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            errors = io.StringIO()
            agent = Agent(
                settings=settings,
                provider=FilteredReplyProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                max_turns=1,
                output=io.StringIO(),
                error_output=errors,
                stream_output=False,
            )

            result = agent.run("say something")

            self.assertFalse(result.completed)
            self.assertIn("partial answer", errors.getvalue())
            self.assertIn("content_filter", errors.getvalue())
            self.assertNotIn("Reached max turns", errors.getvalue())

    def test_compaction_accounts_for_its_own_provider_usage(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            for index in range(8):
                session.append_message({"role": "user", "content": f"question {index}"})
                session.append_message(
                    {"role": "assistant", "content": f"answer {index}"}
                )
            agent = Agent(
                settings=settings,
                provider=FakeProvider(),
                session=session,
                tool_runtime=ToolRuntime(settings, workspace, shell),
                shell=shell,
                quiet=True,
                stream_output=False,
            )
            reply = ProviderReply(
                content="summary",
                finish_reason="stop",
                usage={
                    "prompt_tokens": 101,
                    "completion_tokens": 7,
                    "total_tokens": 108,
                },
            )
            with patch.object(
                agent.provider, "complete", return_value=reply, create=True
            ):
                self.assertTrue(agent.compact())

            self.assertEqual(agent.total_usage["prompt_tokens"], 101)
            self.assertEqual(agent.total_usage["total_tokens"], 108)
            self.assertEqual(agent.last_prompt_tokens, 0)

    def test_shell_output_is_shown_in_tool_activity(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            runtime = ToolRuntime(settings, workspace, shell)
            activity = TtyBuffer()
            agent = Agent(
                settings=settings,
                provider=ShellProvider(),
                session=session,
                tool_runtime=runtime,
                shell=shell,
                output=io.StringIO(),
                error_output=activity,
                stream_output=False,
            )
            result = {
                "status": "success",
                "shell": shell.label,
                "exit_code": 0,
                "stdout": "first line\nsecond line",
                "stderr": "warning text",
                "truncated": False,
            }

            with (
                patch.object(runtime, "dispatch", return_value=result),
                patch("minimalcode.highlight.color._supports_color", return_value=True),
            ):
                completed = agent.run("run shell")

            self.assertTrue(completed.completed)
            rendered = activity.getvalue()
            self.assertIn("\x1b[38;5;114m[shell]\x1b[0m show output", rendered)
            plain = strip_ansi(rendered)
            self.assertIn("exit 0", plain)
            self.assertIn("stdout:\nfirst line\nsecond line", plain)
            self.assertIn("stderr:\nwarning text", plain)
            self.assertEqual(session.messages[-2]["role"], "tool")

    def test_long_shell_output_is_clipped_in_tool_activity(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            shell = detect_shell()
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            runtime = ToolRuntime(settings, workspace, shell)
            activity = io.StringIO()
            agent = Agent(
                settings=settings,
                provider=ShellProvider(),
                session=session,
                tool_runtime=runtime,
                shell=shell,
                output=io.StringIO(),
                error_output=activity,
                stream_output=False,
            )
            stdout = "\n".join(f"line-{number}" for number in range(1, 401))
            result = {
                "status": "success",
                "shell": shell.label,
                "exit_code": 0,
                "stdout": stdout,
                "stderr": "",
                "truncated": False,
            }

            with patch.object(runtime, "dispatch", return_value=result):
                agent.run("run shell")

            rendered = activity.getvalue()
            self.assertIn("line-1\n", rendered)
            self.assertIn("line-400", rendered)
            self.assertNotIn("line-200\n", rendered)
            self.assertIn("lines omitted", rendered)
            self.assertLess(len(rendered), len(stdout))


class TokenEstimateTests(unittest.TestCase):
    def test_cjk_text_counts_more_tokens_than_ascii_of_equal_length(self) -> None:
        cjk = "中" * 400
        ascii_text = "a" * 400
        self.assertGreater(
            estimate_text_tokens(cjk), estimate_text_tokens(ascii_text) * 3
        )
        self.assertGreater(
            estimate_tokens([{"role": "user", "content": cjk}]),
            estimate_tokens([{"role": "user", "content": ascii_text}]) * 3,
        )

    def test_estimate_is_never_zero(self) -> None:
        self.assertEqual(estimate_tokens([]), 1)
        self.assertEqual(estimate_text_tokens(""), 0)


if __name__ == "__main__":
    unittest.main()
