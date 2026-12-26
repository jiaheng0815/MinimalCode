"""Tests for the Windows Computer Use tool and its observation contract."""

from __future__ import annotations

import base64
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from minimalcode.agent import Agent
from minimalcode.computer_use import (
    ComputerObservation,
    ElementReference,
    Rect,
    WindowInfo,
)
from minimalcode.config import load_settings
from minimalcode.errors import ConfigError, ToolError
from minimalcode.provider import ProviderReply, ToolCall
from minimalcode.session import SessionStore
from minimalcode.shell import detect_shell
from minimalcode.tools import ToolRuntime, available_tool_schemas

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4"
    "2mP8/x8AAusB9Y9Z4pQAAAAASUVORK5CYII="
)


class FakeComputerBackend:
    def __init__(self, app: str = "notepad") -> None:
        self.window = WindowInfo(
            id=4242,
            app=app,
            process_id=99,
            title="Notes - Notepad",
            bounds=Rect(100, 200, 800, 600),
        )
        self.observations = 0
        self.screenshots = 0
        self.calls: list[tuple] = []
        self.tree = (
            '1 Window "Notes - Notepad"\n'
            '  2 Document "Text editor"\n'
            '    3 Edit "Text editor"'
        )

    def list_windows(self):
        return [self.window]

    def get_window(self, window_id: int):
        if window_id != self.window.id:
            raise ToolError("missing window")
        return self.window

    def open_url(self, url: str):
        self.calls.append(("open_url", url))

    def observe(
        self,
        window_id: int,
        *,
        max_depth: int,
        max_nodes: int,
        screenshot: bool = True,
    ):
        if window_id != self.window.id:
            raise ToolError("missing window")
        self.observations += 1
        self.calls.append(("observe", max_depth, max_nodes, screenshot))
        if screenshot:
            self.screenshots += 1
        return ComputerObservation(
            window=self.window,
            screenshot=_PNG if screenshot else b"",
            screenshot_width=800,
            screenshot_height=600,
            tree=self.tree,
            focused_element='ControlType.Edit "Text editor"',
            selected_text="",
            elements={
                3: ElementReference(
                    index=3,
                    runtime_id=(42, 3),
                    name="Text editor",
                    control_type="Edit",
                    bounds=Rect(120, 250, 500, 300),
                    patterns=("Value",),
                )
            },
        )

    def activate(self, window_id: int):
        self.calls.append(("activate", window_id))

    def element_bounds(self, window_id, runtime_id):
        self.calls.append(("bounds", window_id, runtime_id))
        return Rect(120, 250, 500, 300)

    def invoke_element(self, window_id, runtime_id, *, set_value=None):
        self.calls.append(("invoke", window_id, runtime_id, set_value))
        return "invoked", None

    def click(self, window_id, x, y, *, click_count=1, mouse_button="left"):
        self.calls.append(("click", window_id, x, y, click_count, mouse_button))

    def move(self, window_id, x, y):
        self.calls.append(("move", window_id, x, y))

    def type_text(self, window_id, text):
        self.calls.append(("type", window_id, text))

    def press_key(self, window_id, key):
        self.calls.append(("key", window_id, key))

    def scroll(self, window_id, x, y, scroll_x, scroll_y):
        self.calls.append(("scroll", window_id, x, y, scroll_x, scroll_y))

    def drag(self, window_id, from_x, from_y, to_x, to_y):
        self.calls.append(("drag", window_id, from_x, from_y, to_x, to_y))


class FakeVision:
    enabled = True

    def __init__(self) -> None:
        self.calls: list[tuple[str, bytes, str | None]] = []

    def describe(self, media_type, data, *, question=None):
        self.calls.append((media_type, data, question))
        return "Notepad is open with an empty text editor."


class ComputerProvider:
    name = "fake"
    model = "fake-model"
    thinking = "none"
    context_window = 100_000

    def __init__(self) -> None:
        self.responses = [
            ProviderReply(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_computer",
                        name="computer",
                        arguments='{"action":"list"}',
                    )
                ],
                finish_reason="tool_calls",
                usage={},
            ),
            ProviderReply(
                content="found the window",
                tool_calls=[],
                finish_reason="stop",
                usage={},
            ),
        ]

    def stream_chat(self, messages, *, tools=None, on_text=None, on_thinking=None):
        return self.responses.pop(0)

    def complete_text(self, messages):
        return "summary"


class ComputerToolTests(unittest.TestCase):
    def runtime(
        self,
        *,
        enabled: bool = True,
        read_only: bool = False,
        allowed_apps: list[str] | None = None,
        app: str = "notepad",
    ):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        workspace = root / "workspace"
        workspace.mkdir()
        settings = load_settings(root / ".MinimalCode")
        settings.data["computer_use"]["enabled"] = enabled
        settings.data["computer_use"]["allowed_apps"] = list(allowed_apps or [])
        backend = FakeComputerBackend(app=app)
        vision = FakeVision()
        runtime = ToolRuntime(
            settings,
            workspace,
            detect_shell(),
            computer_backend=backend,
            vision_client=vision,
            read_only=read_only,
        )
        return runtime, backend, vision

    def test_computer_schema_is_opt_in_and_removed_by_read_only(self) -> None:
        runtime, _, _ = self.runtime()
        schemas = available_tool_schemas(
            allowed=runtime.allowed_tools,
            computer=runtime.computer_enabled,
        )
        self.assertIn("computer", {item["function"]["name"] for item in schemas})
        computer = next(
            item for item in schemas if item["function"]["name"] == "computer"
        )
        properties = computer["function"]["parameters"]["properties"]
        self.assertIn("wait", properties["action"]["enum"])
        self.assertEqual(properties["timeout_ms"]["maximum"], 30000)

        disabled, _, _ = self.runtime(enabled=False)
        self.assertFalse(disabled.computer_enabled)
        self.assertNotIn("computer", disabled.allowed_tools)
        with self.assertRaisesRegex(ToolError, "computer_use.enabled"):
            disabled.dispatch("computer", {"action": "list"})

        read_only, _, _ = self.runtime(read_only=True)
        self.assertNotIn("computer", read_only.allowed_tools)

    def test_subagent_children_cannot_control_the_gui(self) -> None:
        with patch.dict(os.environ, {"MINIMALCODE_SUBAGENT_DEPTH": "1"}):
            runtime, _, _ = self.runtime()
        self.assertFalse(runtime.computer_enabled)
        self.assertIn("computer", runtime.allowed_tools)
        schemas = available_tool_schemas(
            allowed=runtime.allowed_tools,
            computer=runtime.computer_enabled,
        )
        self.assertNotIn("computer", {item["function"]["name"] for item in schemas})
        with self.assertRaisesRegex(ToolError, "subagent"):
            runtime.dispatch("computer", {"action": "list"})

    def test_list_and_observe_combine_windows_tree_and_vision(self) -> None:
        runtime, backend, vision = self.runtime()
        listed = runtime.dispatch("computer", {"action": "list"})
        self.assertEqual(listed["windows"][0]["window_id"], 4242)
        self.assertEqual(listed["windows"][0]["app"], "notepad")

        result = runtime.dispatch(
            "computer",
            {"action": "observe", "window_id": 4242},
        )
        observation = result["observation"]
        self.assertEqual(observation["window"]["title"], "Notes - Notepad")
        self.assertIn('Edit "Text editor"', observation["accessibility"]["tree"])
        self.assertEqual(observation["screenshot"]["width"], 800)
        self.assertEqual(observation["screenshot"]["scale_x"], 1.0)
        self.assertEqual(observation["coordinates"]["origin"], "window_top_left")
        self.assertEqual(
            observation["coordinates"]["window_width"],
            observation["window"]["bounds"]["width"],
        )
        self.assertEqual(
            observation["vision"]["description"],
            "Notepad is open with an empty text editor.",
        )
        self.assertEqual(vision.calls[0][0], "image/png")
        self.assertEqual(vision.calls[0][1], _PNG)
        self.assertIn("800x600", vision.calls[0][2] or "")
        self.assertIn("coordinates", vision.calls[0][2] or "")
        self.assertEqual(backend.observations, 1)
        self.assertEqual(backend.screenshots, 1)

    def test_scaled_screenshots_report_and_prompt_with_window_coordinates(self) -> None:
        class ScaledBackend(FakeComputerBackend):
            def observe(self, window_id, *, max_depth, max_nodes, screenshot=True):
                state = super().observe(
                    window_id,
                    max_depth=max_depth,
                    max_nodes=max_nodes,
                    screenshot=screenshot,
                )
                return replace(
                    state,
                    screenshot_width=400,
                    screenshot_height=300,
                )

        runtime, _, vision = self.runtime()
        runtime.computer_backend = ScaledBackend()

        observation = runtime.computer("observe", window_id=4242)["observation"]

        self.assertEqual(observation["screenshot"]["width"], 400)
        self.assertEqual(observation["screenshot"]["window_width"], 800)
        self.assertEqual(observation["screenshot"]["scale_x"], 2.0)
        self.assertEqual(observation["screenshot"]["scale_y"], 2.0)
        question = vision.calls[0][2] or ""
        self.assertIn("400x300", question)
        self.assertIn("800x600", question)
        self.assertIn("multiply", question)
        self.assertIn("original target-window pixels", question)

    def test_open_url_is_native_and_returns_current_windows(self) -> None:
        runtime, backend, _ = self.runtime(app="chrome")
        result = runtime.computer(
            "open_url",
            url="https://chat.deepseek.com/",
        )
        self.assertTrue(result["applied"])
        self.assertTrue(result["browser_ready"])
        self.assertEqual(result["url"], "https://chat.deepseek.com/")
        self.assertEqual(result["windows"][0]["window_id"], 4242)
        self.assertIn(("open_url", "https://chat.deepseek.com/"), backend.calls)
        invalid = (
            ("file:///C:/Windows", "HTTP"),
            ("javascript:alert(1)", "HTTP"),
            ("not-a-url", "HTTP"),
            ("https://user:secret@example.com/", "credentials"),
        )
        for value, message in invalid:
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ToolError, message),
            ):
                runtime.computer("open_url", url=value)

    def test_action_consumes_observation_and_returns_a_fresh_one(self) -> None:
        runtime, backend, _ = self.runtime()
        first = runtime.computer("observe", window_id=4242)["observation"]
        token = first["observation_id"]

        result = runtime.computer(
            "click",
            observation_id=token,
            element_index=3,
            vision=False,
        )
        self.assertTrue(result["applied"])
        self.assertEqual(result["action"], "click")
        self.assertNotEqual(result["observation"]["observation_id"], token)
        self.assertIn(("invoke", 4242, (42, 3), None), backend.calls)
        self.assertEqual(backend.observations, 2)

        with self.assertRaisesRegex(ToolError, "stale"):
            runtime.computer("click", observation_id=token, x=10, y=10)

    def test_expired_observation_is_rejected_and_cleared(self) -> None:
        runtime, _, _ = self.runtime()
        runtime.settings.data["computer_use"]["observation_ttl_seconds"] = 1
        runtime._load_computer_state()
        with patch(
            "minimalcode.tools.computer.time.monotonic",
            return_value=100.0,
        ):
            observation = runtime.computer(
                "observe",
                window_id=4242,
                vision=False,
            )["observation"]
        token = observation["observation_id"]
        with (
            patch(
                "minimalcode.tools.computer.time.monotonic",
                return_value=102.0,
            ),
            self.assertRaisesRegex(ToolError, "expired"),
        ):
            runtime.computer("click", observation_id=token, x=10, y=10)
        self.assertIsNone(runtime._computer_observed)
        with self.assertRaisesRegex(ToolError, "stale"):
            runtime.computer("click", observation_id=token, x=10, y=10)

    def test_action_refresh_is_accessibility_only_by_default(self) -> None:
        runtime, backend, vision = self.runtime()
        observation = runtime.computer(
            "observe",
            window_id=4242,
            vision=False,
        )["observation"]
        refreshed = runtime.computer(
            "click",
            observation_id=observation["observation_id"],
            element_index=3,
        )
        self.assertEqual(vision.calls, [])
        self.assertNotIn("vision", refreshed["observation"])
        self.assertNotIn("screenshot", refreshed["observation"])
        self.assertEqual(backend.screenshots, 1)

        result = runtime.computer(
            "click",
            observation_id=refreshed["observation"]["observation_id"],
            element_index=3,
            vision=True,
        )
        self.assertEqual(len(vision.calls), 1)
        self.assertFalse(result["observation"]["vision"]["cached"])
        self.assertIn("screenshot", result["observation"])
        self.assertEqual(backend.screenshots, 2)

    def test_action_can_request_a_screenshot_without_vision(self) -> None:
        runtime, backend, vision = self.runtime()
        observation = runtime.computer(
            "observe",
            window_id=4242,
            vision=False,
            screenshot=False,
        )["observation"]
        self.assertNotIn("screenshot", observation)

        result = runtime.computer(
            "key",
            observation_id=observation["observation_id"],
            key="Tab",
            screenshot=True,
        )
        self.assertEqual(vision.calls, [])
        self.assertIn("screenshot", result["observation"])
        self.assertEqual(backend.screenshots, 1)

    def test_identical_screenshots_reuse_cached_vision_description(self) -> None:
        runtime, backend, vision = self.runtime()
        first = runtime.computer("observe", window_id=4242)["observation"]
        second = runtime.computer("observe", window_id=4242)["observation"]

        self.assertFalse(first["vision"]["cached"])
        self.assertTrue(second["vision"]["cached"])
        self.assertEqual(
            first["vision"]["description"],
            second["vision"]["description"],
        )
        self.assertEqual(len(vision.calls), 1)
        self.assertEqual(backend.observations, 2)

    def test_text_key_scroll_drag_and_value_actions_refresh(self) -> None:
        runtime, backend, _ = self.runtime()
        cases = (
            ("move", {"x": 30, "y": 40}, ("move", 4242, 30, 40)),
            ("type", {"text": "hello"}, ("type", 4242, "hello")),
            ("key", {"key": "Control_L+a"}, ("key", 4242, "Control_L+a")),
            (
                "scroll",
                {"x": 100, "y": 120, "scroll_x": 0, "scroll_y": 3},
                ("scroll", 4242, 100, 120, 0, 3),
            ),
            (
                "drag",
                {"x": 10, "y": 20, "to_x": 40, "to_y": 50},
                ("drag", 4242, 10, 20, 40, 50),
            ),
            (
                "set_value",
                {"element_index": 3, "text": "replacement"},
                ("invoke", 4242, (42, 3), "replacement"),
            ),
            ("activate", {}, ("activate", 4242)),
        )
        for action, arguments, expected in cases:
            with self.subTest(action=action):
                observation = runtime.computer(
                    "observe",
                    window_id=4242,
                    vision=False,
                )["observation"]
                result = runtime.computer(
                    action,
                    observation_id=observation["observation_id"],
                    vision=False,
                    **arguments,
                )
                self.assertTrue(result["applied"])
                self.assertIn(expected, backend.calls)
                self.assertNotEqual(
                    result["observation"]["observation_id"],
                    observation["observation_id"],
                )

    def test_scroll_can_target_an_accessibility_element(self) -> None:
        runtime, backend, _ = self.runtime()
        observation = runtime.computer(
            "observe",
            window_id=4242,
            vision=False,
        )["observation"]

        result = runtime.computer(
            "scroll",
            observation_id=observation["observation_id"],
            element_index=3,
            scroll_y=2,
            vision=False,
        )

        self.assertTrue(result["applied"])
        # Element bounds are screen coordinates (120,250,500,300); the window
        # starts at (100,200), so its center is window-local (270,200).
        self.assertIn(("scroll", 4242, 270, 200, 0, 2), backend.calls)
        self.assertNotEqual(
            result["observation"]["observation_id"],
            observation["observation_id"],
        )

        with self.assertRaisesRegex(ToolError, "not both"):
            runtime.computer(
                "scroll",
                observation_id=result["observation"]["observation_id"],
                element_index=3,
                x=10,
                y=20,
                scroll_y=1,
            )

    def test_wait_polls_until_text_appears_and_returns_a_fresh_observation(
        self,
    ) -> None:
        class DelayedBackend(FakeComputerBackend):
            def observe(self, window_id, *, max_depth, max_nodes, screenshot=True):
                state = super().observe(
                    window_id,
                    max_depth=max_depth,
                    max_nodes=max_nodes,
                    screenshot=screenshot,
                )
                if self.observations >= 3:
                    return replace(state, tree=state.tree + '\n    4 Status "Saved"')
                return state

        runtime, backend, _ = self.runtime()
        runtime.computer_backend = backend = DelayedBackend()
        observation = runtime.computer(
            "observe",
            window_id=4242,
            vision=False,
        )["observation"]
        clock = [0.0]

        def sleep(seconds: float) -> None:
            clock[0] += seconds

        with (
            patch(
                "minimalcode.tools.computer.time.monotonic",
                side_effect=lambda: clock[0],
            ),
            patch("minimalcode.tools.computer.time.sleep", side_effect=sleep),
        ):
            result = runtime.computer(
                "wait",
                observation_id=observation["observation_id"],
                text="saved",
                timeout_ms=500,
                vision=False,
            )

        self.assertTrue(result["matched"])
        self.assertEqual(result["text"], "saved")
        self.assertEqual(result["waited_ms"], 200)
        self.assertEqual(backend.observations, 4)
        self.assertIn('Status "Saved"', result["observation"]["accessibility"]["tree"])
        self.assertNotEqual(
            result["observation"]["observation_id"],
            observation["observation_id"],
        )

    def test_wait_timeout_returns_unmatched_state_without_stale_token(self) -> None:
        runtime, _backend, _ = self.runtime()
        observation = runtime.computer(
            "observe",
            window_id=4242,
            vision=False,
        )["observation"]
        clock = [0.0]

        def sleep(seconds: float) -> None:
            clock[0] += seconds

        with (
            patch(
                "minimalcode.tools.computer.time.monotonic",
                side_effect=lambda: clock[0],
            ),
            patch("minimalcode.tools.computer.time.sleep", side_effect=sleep),
        ):
            result = runtime.computer(
                "wait",
                observation_id=observation["observation_id"],
                text="never appears",
                timeout_ms=250,
                vision=False,
            )

        self.assertFalse(result["matched"])
        self.assertEqual(result["waited_ms"], 250)
        self.assertEqual(
            result["observation"]["observation_id"], runtime._computer_observed.token
        )
        self.assertNotEqual(
            result["observation"]["observation_id"],
            observation["observation_id"],
        )

    def test_wait_validates_bounds_before_consuming_the_observation(self) -> None:
        runtime, backend, _ = self.runtime()
        observation = runtime.computer(
            "observe",
            window_id=4242,
            vision=False,
        )["observation"]
        token = observation["observation_id"]

        for timeout in (-1, 30001, True):
            with (
                self.subTest(timeout=timeout),
                self.assertRaisesRegex(ToolError, "timeout_ms"),
            ):
                runtime.computer(
                    "wait",
                    observation_id=token,
                    timeout_ms=timeout,
                )
        with self.assertRaisesRegex(ToolError, "non-empty"):
            runtime.computer("wait", observation_id=token, text="   ")

        before = backend.observations
        result = runtime.computer(
            "wait",
            observation_id=token,
            timeout_ms=0,
            vision=False,
        )
        self.assertTrue(result["matched"])
        self.assertEqual(result["waited_ms"], 0)
        self.assertEqual(backend.observations, before + 1)

    def test_typing_requires_a_focused_element(self) -> None:
        runtime, _backend, _ = self.runtime()
        runtime.computer("observe", window_id=4242)
        current = runtime._computer_observed
        assert current is not None
        runtime._computer_observed = current.__class__(
            token=current.token,
            state=replace(current.state, focused_element=""),
            created_at=current.created_at,
        )
        with self.assertRaisesRegex(ToolError, "no focused element"):
            runtime.computer(
                "type",
                observation_id=current.token,
                text="hello",
            )

    def test_password_fields_reject_text_and_value_writes(self) -> None:
        runtime, _, _ = self.runtime()
        runtime.computer("observe", window_id=4242)
        current = runtime._computer_observed
        assert current is not None
        password = replace(
            current.state.elements[3],
            password=True,
        )
        runtime._computer_observed = current.__class__(
            token=current.token,
            state=replace(
                current.state,
                focused_element="ControlType.Edit password",
                elements={3: password},
            ),
            created_at=current.created_at,
        )
        with self.assertRaisesRegex(ToolError, "password fields"):
            runtime.computer("type", observation_id=current.token, text="secret")

        runtime.computer("observe", window_id=4242)
        current = runtime._computer_observed
        assert current is not None
        password = replace(current.state.elements[3], password=True)
        runtime._computer_observed = current.__class__(
            token=current.token,
            state=replace(current.state, elements={3: password}),
            created_at=current.created_at,
        )
        with self.assertRaisesRegex(ToolError, "password fields"):
            runtime.computer(
                "set_value",
                observation_id=current.token,
                element_index=3,
                text="secret",
            )

    def test_allowed_apps_are_enforced(self) -> None:
        runtime, _, _ = self.runtime(allowed_apps=["calculator"])
        with self.assertRaisesRegex(ToolError, "allowed_apps"):
            runtime.computer("observe", window_id=4242)
        listed = runtime.computer("list")
        self.assertEqual(listed["windows"], [])

    def test_control_characters_and_windows_key_are_rejected(self) -> None:
        runtime, _, _ = self.runtime()
        first = runtime.computer("observe", window_id=4242)["observation"]
        with self.assertRaisesRegex(ToolError, "control characters"):
            runtime.computer(
                "type",
                observation_id=first["observation_id"],
                text="hello\nworld",
            )

        if os.name == "nt":
            from minimalcode.computer_use.windows import WindowsComputerBackend

            backend = WindowsComputerBackend()
            with self.assertRaisesRegex(ToolError, "Windows/Meta"):
                backend._parse_key("Meta+a")
            for chord in (
                "Alt+F4",
                "Alt_L+F4",
                "Control_L+Shift_L+Escape",
                "Control_L+Alt_L+Delete",
            ):
                with (
                    self.subTest(chord=chord),
                    self.assertRaisesRegex(ToolError, "not allowed"),
                ):
                    backend._parse_key(chord)
            self.assertTrue(
                WindowsComputerBackend._is_denied(
                    "WindowsTerminal",
                    "PowerShell",
                )
            )
            self.assertTrue(
                WindowsComputerBackend._is_denied(
                    "explorer",
                    "File Explorer",
                )
            )
            self.assertFalse(
                WindowsComputerBackend._is_denied(
                    "mspaint",
                    "Untitled - Paint",
                )
            )

    def test_unicode_text_including_emoji_is_supported(self) -> None:
        runtime, backend, _ = self.runtime()
        observation = runtime.computer(
            "observe",
            window_id=4242,
            vision=False,
        )["observation"]
        runtime.computer(
            "type",
            observation_id=observation["observation_id"],
            text="你好 👩‍💻",
            vision=False,
        )
        self.assertIn(("type", 4242, "你好 👩‍💻"), backend.calls)

    def test_png_encoder_uses_standard_library_only(self) -> None:
        from minimalcode.computer_use.windows import _png

        encoded = _png(2, 1, b"\xff\x00\x00\x00\xff\x00")
        self.assertTrue(encoded.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn(b"IHDR", encoded)
        self.assertIn(b"IDAT", encoded)
        self.assertIn(b"IEND", encoded)

    def test_uia_worker_is_reused_across_requests(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows UI Automation only")
        from minimalcode.computer_use.windows import WindowsComputerBackend

        backend = WindowsComputerBackend()
        try:
            for _ in range(3):
                self.assertTrue(backend._uia("ping", 0)["worker"])
                process = backend._uia_process
                self.assertIsNotNone(process)
                pid = process.pid
                self.assertIsNone(process.poll())
            self.assertEqual(backend._uia_process.pid, pid)
        finally:
            backend.close()
        self.assertIsNone(backend._uia_process)

    def test_mouse_click_is_one_absolute_input_batch(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows SendInput only")
        from minimalcode.computer_use.windows import (
            _MOUSEEVENTF_ABSOLUTE,
            _MOUSEEVENTF_MOVE,
            _MOUSEEVENTF_VIRTUALDESK,
            WindowsComputerBackend,
        )

        backend = WindowsComputerBackend()
        info = WindowInfo(
            id=4242,
            app="notepad",
            process_id=99,
            title="Notes - Notepad",
            bounds=Rect(100, 200, 800, 600),
        )
        batches = []
        try:
            with (
                patch.object(backend, "_require_window", return_value=info),
                patch.object(backend, "_activate_info"),
                patch.object(backend, "_send_inputs", side_effect=batches.append),
            ):
                backend.click(4242, 10, 20, click_count=2)
        finally:
            backend.close()
        self.assertEqual(len(batches), 1)
        events = batches[0]
        self.assertEqual(len(events), 5)
        move_flags = events[0].mi.dwFlags
        self.assertTrue(move_flags & _MOUSEEVENTF_MOVE)
        self.assertTrue(move_flags & _MOUSEEVENTF_ABSOLUTE)
        self.assertTrue(move_flags & _MOUSEEVENTF_VIRTUALDESK)

    def test_foreground_window_skips_redundant_activation(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows activation only")
        from minimalcode.computer_use.windows import WindowsComputerBackend

        backend = WindowsComputerBackend()
        info = WindowInfo(
            id=4242,
            app="notepad",
            process_id=99,
            title="Notes - Notepad",
            bounds=Rect(100, 200, 800, 600),
        )
        try:
            with patch.object(backend, "_user32") as user32:
                user32.IsIconic.return_value = False
                user32.GetForegroundWindow.return_value = info.id
                backend._activate_info(info)
                user32.SetForegroundWindow.assert_not_called()
                user32.AttachThreadInput.assert_not_called()
        finally:
            backend.close()

    def test_agent_tool_loop_advertises_and_dispatches_computer(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            settings.data["computer_use"]["enabled"] = True
            backend = FakeComputerBackend()
            shell = detect_shell()
            tools = ToolRuntime(
                settings,
                workspace,
                shell,
                computer_backend=backend,
                vision_client=FakeVision(),
            )
            session = SessionStore(settings).create(
                workspace,
                provider="fake",
                model="fake-model",
                save=False,
            )
            agent = Agent(
                settings=settings,
                provider=ComputerProvider(),
                session=session,
                tool_runtime=tools,
                shell=shell,
                quiet=True,
                stream_output=False,
            )

            result = agent.run("list the windows")

            self.assertTrue(result.completed)
            self.assertIn(
                "computer",
                {schema["function"]["name"] for schema in agent.tool_schemas},
            )
            self.assertIn(
                '"title":"Notes - Notepad"',
                session.messages[-2]["content"],
            )

    def test_config_rejects_invalid_computer_use_limits(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            from minimalcode.config import _validate

            for key, value in (
                ("max_depth", 0),
                ("observation_ttl_seconds", 0),
            ):
                with self.subTest(key=key):
                    settings = load_settings(root / ".MinimalCode")
                    settings.data["computer_use"][key] = value
                    with self.assertRaisesRegex(ConfigError, key):
                        _validate(settings.data, settings.source)


if __name__ == "__main__":
    unittest.main()
