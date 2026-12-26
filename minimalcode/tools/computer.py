"""Agent tool for observing and controlling Windows GUI applications."""

from __future__ import annotations

import hashlib
import secrets
import time
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from ..computer_use import (
    ComputerBackend,
    ComputerObservation,
    ElementReference,
    WindowInfo,
    create_backend,
)
from ..errors import ToolError

_ACTIONS = frozenset(
    {
        "list",
        "open_url",
        "observe",
        "activate",
        "move",
        "click",
        "type",
        "key",
        "scroll",
        "drag",
        "set_value",
        "wait",
    }
)
_BROWSER_APPS = frozenset(
    {
        "arc",
        "brave",
        "chrome",
        "firefox",
        "msedge",
        "opera",
        "vivaldi",
    }
)
_VISION_CACHE_SIZE = 16
_WAIT_DEFAULT_MS = 5_000
_WAIT_MAX_MS = 30_000
_WAIT_POLL_SECONDS = 0.1


@dataclass(slots=True)
class _ObservedWindow:
    token: str
    state: ComputerObservation
    created_at: float


class ComputerToolsMixin:
    """Implement the ``computer`` action through a pluggable native backend."""

    computer_backend: ComputerBackend | None
    computer_enabled: bool
    computer_vision: bool
    computer_settle_ms: int
    computer_max_depth: int
    computer_max_nodes: int
    computer_max_tree_chars: int
    computer_observation_ttl: float
    computer_allowed_apps: frozenset[str]
    _computer_vision_cache: OrderedDict[tuple[str, str], str]

    def _load_computer_state(self) -> None:
        settings = self.settings
        self.computer_vision = bool(settings.get("computer_use.vision", True))
        self.computer_settle_ms = int(settings.get("computer_use.settle_ms", 80))
        self.computer_observation_ttl = float(
            settings.get("computer_use.observation_ttl_seconds", 60)
        )
        self.computer_max_depth = int(settings.get("computer_use.max_depth", 10))
        self.computer_max_nodes = int(settings.get("computer_use.max_nodes", 1200))
        self.computer_max_tree_chars = int(
            settings.get("computer_use.max_tree_chars", 60_000)
        )
        allowed = settings.get("computer_use.allowed_apps", [])
        self.computer_allowed_apps = frozenset(
            str(item).strip().casefold().removesuffix(".exe")
            for item in allowed
            if isinstance(item, str) and item.strip()
        )
        self._computer_observed: _ObservedWindow | None = None
        self._computer_vision_cache = OrderedDict()

    def _native_computer(self) -> ComputerBackend:
        if not self.computer_enabled:
            raise ToolError("computer use is disabled; set computer_use.enabled=true")
        if self.computer_backend is None:
            self.computer_backend = create_backend(
                max_screenshot_width=int(
                    self.settings.get("computer_use.max_screenshot_width", 1600)
                )
            )
        if self.computer_backend is None:
            raise ToolError("computer use is available on Windows only")
        return self.computer_backend

    def close_computer(self) -> None:
        """Stop the persistent accessibility worker, if one was started."""
        backend = self.computer_backend
        self.computer_backend = None
        close = getattr(backend, "close", None)
        if callable(close):
            close()

    def _computer_window(self, window_id: int) -> WindowInfo:
        backend = self._native_computer()
        info = backend.get_window(window_id)
        app = info.app.casefold().removesuffix(".exe")
        if self.computer_allowed_apps and app not in self.computer_allowed_apps:
            raise ToolError(f"computer_use.allowed_apps does not include {info.app!r}")
        return info

    def _new_observation(
        self,
        window_id: int,
        *,
        vision: bool,
        vision_prompt: str | None,
        screenshot: bool,
    ) -> dict[str, Any]:
        backend = self._native_computer()
        self._computer_window(window_id)
        state = backend.observe(
            window_id,
            max_depth=self.computer_max_depth,
            max_nodes=self.computer_max_nodes,
            screenshot=screenshot,
        )
        token = secrets.token_urlsafe(12)
        result = self._observation_result(token, state)
        if vision and self.computer_vision:
            result["vision"] = self._describe_computer_screenshot(
                state,
                vision_prompt,
            )
        # Vision can take several seconds. Only start the token lifetime after
        # all processing completes so a slow provider does not make the freshly
        # returned observation already stale.
        self._computer_observed = _ObservedWindow(
            token=token,
            state=state,
            created_at=time.monotonic(),
        )
        return result

    def _observation_result(
        self,
        token: str,
        state: ComputerObservation,
    ) -> dict[str, Any]:
        tree = state.tree
        if len(tree) > self.computer_max_tree_chars:
            tree = tree[: self.computer_max_tree_chars] + "\n<tree truncated>"
        result: dict[str, Any] = {
            "observation_id": token,
            "window": state.window.as_dict(),
            "accessibility": {
                "tree": tree,
                "focused_element": state.focused_element,
                "selected_text": state.selected_text,
                "element_count": len(state.elements),
                "truncated": state.tree_truncated or tree.endswith("<tree truncated>"),
            },
            "coordinates": {
                "origin": "window_top_left",
                "units": "window_pixels",
                "window_width": max(0, state.window.bounds.width),
                "window_height": max(0, state.window.bounds.height),
            },
        }
        if state.screenshot:
            scale_x = (
                state.window.bounds.width / state.screenshot_width
                if state.screenshot_width > 0
                else 1.0
            )
            scale_y = (
                state.window.bounds.height / state.screenshot_height
                if state.screenshot_height > 0
                else 1.0
            )
            result["screenshot"] = {
                "width": state.screenshot_width,
                "height": state.screenshot_height,
                "window_width": state.window.bounds.width,
                "window_height": state.window.bounds.height,
                "scale_x": round(scale_x, 6),
                "scale_y": round(scale_y, 6),
                "sha256": hashlib.sha256(state.screenshot).hexdigest()[:16],
            }
            result["coordinates"]["screenshot_scale_x"] = round(scale_x, 6)
            result["coordinates"]["screenshot_scale_y"] = round(scale_y, 6)
        return result

    def _describe_computer_screenshot(
        self,
        state: ComputerObservation,
        prompt: str | None,
    ) -> dict[str, Any]:
        client = self.vision_client
        if client is None or not getattr(client, "enabled", False):
            return {
                "available": False,
                "error": "vision is not enabled for the active provider",
            }
        instruction = (prompt or "").strip() or (
            "Describe the screen, dialogs, focused control, and visible text. "
            "For controls that are not clear from the accessibility tree, "
            "include approximate [x,y] center coordinates."
        )
        window_width = max(1, state.window.bounds.width)
        window_height = max(1, state.window.bounds.height)
        screenshot_width = max(1, state.screenshot_width)
        screenshot_height = max(1, state.screenshot_height)
        scale_x = window_width / screenshot_width
        scale_y = window_height / screenshot_height
        question = (
            "Inspect this application window as a GUI automation screenshot. "
            f"The supplied image is {screenshot_width}x{screenshot_height} pixels "
            f"and represents a {window_width}x{window_height} target window with "
            "the origin at the top-left. Report any [x,y] coordinates in original "
            "target-window pixels, never scaled screenshot pixels: multiply a "
            f"screenshot coordinate by ({scale_x:.6f}, {scale_y:.6f}) and round "
            f"to the nearest integer inside 0..{window_width - 1} and "
            f"0..{window_height - 1}. {instruction}"
        )
        cache_key = (hashlib.sha256(state.screenshot).hexdigest(), question)
        cached = self._computer_vision_cache.get(cache_key)
        if cached is not None:
            self._computer_vision_cache.move_to_end(cache_key)
            return {
                "available": True,
                "description": cached,
                "cached": True,
            }
        try:
            description = client.describe(
                "image/png",
                state.screenshot,
                question=question,
            )
        except Exception as exc:  # noqa: BLE001 - accessibility remains usable
            return {"available": False, "error": str(exc)}
        self._computer_vision_cache[cache_key] = description
        if len(self._computer_vision_cache) > _VISION_CACHE_SIZE:
            self._computer_vision_cache.popitem(last=False)
        return {"available": True, "description": description, "cached": False}

    def _consume_observation(
        self,
        observation_id: str | None,
        *,
        window_id: int | None = None,
    ) -> ComputerObservation:
        if not isinstance(observation_id, str) or not observation_id:
            raise ToolError("observation_id is required; observe the window first")
        current = self._computer_observed
        if current is None or current.token != observation_id:
            raise ToolError("observation_id is stale; observe the window again")
        self._computer_observed = None
        age = max(0.0, time.monotonic() - current.created_at)
        if age > self.computer_observation_ttl:
            raise ToolError("observation_id has expired; observe the window again")
        if window_id is not None and current.state.window.id != window_id:
            raise ToolError("window_id does not match the observation")
        return current.state

    def _refresh_after_action(
        self,
        action: str,
        state: ComputerObservation,
        *,
        vision: bool,
        vision_prompt: str | None,
        screenshot: bool,
        applied: bool,
    ) -> dict[str, Any]:
        time.sleep(max(0, self.computer_settle_ms) / 1000)
        try:
            observation = self._new_observation(
                state.window.id,
                vision=vision,
                vision_prompt=vision_prompt,
                screenshot=screenshot,
            )
        except Exception as exc:  # noqa: BLE001 - the action may have completed
            return {
                "action": action,
                "applied": applied,
                "observation": None,
                "refresh_error": str(exc),
            }
        return {"action": action, "applied": applied, "observation": observation}

    @staticmethod
    def _matches_observation(state: ComputerObservation, expected: str) -> bool:
        needle = expected.casefold()
        return any(
            needle in value.casefold()
            for value in (
                state.tree,
                state.focused_element,
                state.selected_text,
                state.window.title,
            )
        )

    def _wait_for_observation(
        self,
        backend: ComputerBackend,
        state: ComputerObservation,
        *,
        expected: str | None,
        timeout_ms: int,
        vision: bool,
        vision_prompt: str | None,
        screenshot: bool,
    ) -> dict[str, Any]:
        """Poll accessibility state until text appears or a bounded deadline ends."""
        started = time.monotonic()
        matched = expected is None or self._matches_observation(state, expected)
        deadline = started + timeout_ms / 1000
        while not matched and timeout_ms > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(_WAIT_POLL_SECONDS, remaining))
            state = backend.observe(
                state.window.id,
                max_depth=self.computer_max_depth,
                max_nodes=self.computer_max_nodes,
                screenshot=False,
            )
            if expected is not None and self._matches_observation(state, expected):
                matched = True
                break
        waited_ms = max(0, round((time.monotonic() - started) * 1000))
        observation = self._new_observation(
            state.window.id,
            vision=vision,
            vision_prompt=vision_prompt,
            screenshot=screenshot,
        )
        return {
            "action": "wait",
            "matched": matched,
            "text": expected,
            "waited_ms": waited_ms,
            "observation": observation,
        }

    @staticmethod
    def _require_int(value: Any, label: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ToolError(f"{label} must be an integer")
        return value

    @staticmethod
    def _element_center(
        state: ComputerObservation,
        element: ElementReference,
    ) -> tuple[int, int]:
        bounds = element.bounds
        if bounds is None or bounds.width <= 0 or bounds.height <= 0:
            raise ToolError("accessibility element has no clickable bounds")
        x = bounds.x - state.window.bounds.x + bounds.width // 2
        y = bounds.y - state.window.bounds.y + bounds.height // 2
        return x, y

    def computer(
        self,
        action: str,
        window_id: int | None = None,
        observation_id: str | None = None,
        element_index: int | None = None,
        x: int | None = None,
        y: int | None = None,
        click_count: int = 1,
        mouse_button: str = "left",
        text: str | None = None,
        key: str | None = None,
        scroll_x: int = 0,
        scroll_y: int = 0,
        to_x: int | None = None,
        to_y: int | None = None,
        vision: bool | None = None,
        vision_prompt: str | None = None,
        screenshot: bool | None = None,
        url: str | None = None,
        timeout_ms: int | None = None,
    ) -> dict[str, Any]:
        """Observe or control a Windows application window."""
        if action not in _ACTIONS:
            raise ToolError(f"unknown computer action: {action}")
        backend = self._native_computer()
        if action == "list":
            windows = backend.list_windows()
            if self.computer_allowed_apps:
                windows = [
                    item
                    for item in windows
                    if item.app.casefold() in self.computer_allowed_apps
                ]
            return {
                "windows": [item.as_dict() for item in windows],
                "allowed_apps": sorted(self.computer_allowed_apps),
            }
        if action == "open_url":
            if not isinstance(url, str) or not url.strip():
                raise ToolError("open_url requires a URL")
            url = url.strip()
            if len(url) > 4096:
                raise ToolError("open_url URL exceeds 4096 characters")
            if any(character.isspace() or ord(character) < 32 for character in url):
                raise ToolError(
                    "open_url URL contains whitespace or control characters"
                )
            if self.computer_allowed_apps and not (
                self.computer_allowed_apps & _BROWSER_APPS
            ):
                raise ToolError(
                    "computer_use.allowed_apps does not include a supported browser"
                )
            try:
                parsed = urlsplit(url)
                _ = parsed.port
            except ValueError as exc:
                raise ToolError(f"invalid URL: {exc}") from exc
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ToolError("open_url accepts absolute HTTP or HTTPS URLs")
            if parsed.username is not None or parsed.password is not None:
                raise ToolError("open_url refuses URLs containing credentials")
            backend.open_url(parsed.geturl())
            deadline = time.monotonic() + 5.0
            windows: list[WindowInfo] = []
            ready = False
            while True:
                windows = backend.list_windows()
                if any(
                    item.app.casefold().removesuffix(".exe") in _BROWSER_APPS
                    for item in windows
                ):
                    ready = True
                    break
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
            if self.computer_allowed_apps:
                windows = [
                    item
                    for item in windows
                    if item.app.casefold().removesuffix(".exe")
                    in self.computer_allowed_apps
                ]
            return {
                "action": "open_url",
                "applied": True,
                "browser_ready": ready,
                "url": parsed.geturl(),
                "windows": [item.as_dict() for item in windows],
            }
        if action == "observe":
            window_id = self._require_int(window_id, "window_id")
            should_describe = (
                bool(self.computer_vision if vision is None else vision)
                and self.computer_vision
            )
            should_capture = True if screenshot is None else screenshot
            if screenshot is False and vision is None:
                should_describe = False
            should_capture = should_capture or should_describe
            return {
                "observation": self._new_observation(
                    window_id,
                    vision=should_describe,
                    vision_prompt=vision_prompt,
                    screenshot=should_capture,
                )
            }
        if action == "wait":
            expected = None
            if text is not None:
                if not isinstance(text, str) or not text.strip():
                    raise ToolError(
                        "wait text must be a non-empty string when provided"
                    )
                expected = text.strip()
            wait_timeout = _WAIT_DEFAULT_MS if timeout_ms is None else timeout_ms
            wait_timeout = self._require_int(wait_timeout, "timeout_ms")
            if not 0 <= wait_timeout <= _WAIT_MAX_MS:
                raise ToolError("timeout_ms must be from 0 to 30000")
            state = self._consume_observation(
                observation_id,
                window_id=(
                    self._require_int(window_id, "window_id")
                    if window_id is not None
                    else None
                ),
            )
            should_describe = bool(vision) and self.computer_vision
            should_capture = should_describe or screenshot is True
            return self._wait_for_observation(
                backend,
                state,
                expected=expected,
                timeout_ms=wait_timeout,
                vision=should_describe,
                vision_prompt=vision_prompt,
                screenshot=should_capture,
            )

        state = self._consume_observation(
            observation_id,
            window_id=self._require_int(window_id, "window_id")
            if window_id is not None
            else None,
        )
        # Input actions already return a fresh accessibility tree. A vision
        # request is opt-in per action because it is both slower and billed.
        should_describe = bool(vision) and self.computer_vision
        should_capture = should_describe or screenshot is True
        applied = True

        if action == "activate":
            backend.activate(state.window.id)
        elif action == "move":
            if x is None or y is None:
                raise ToolError("move requires both x and y")
            move_x = self._require_int(x, "x")
            move_y = self._require_int(y, "y")
            backend.move(state.window.id, move_x, move_y)
        elif action == "click":
            if element_index is not None and (x is not None or y is not None):
                raise ToolError("click accepts element_index or x/y, not both")
            if element_index is not None:
                element_index = self._require_int(element_index, "element_index")
                click_count = self._require_int(click_count, "click_count")
                if not 1 <= click_count <= 3:
                    raise ToolError("click_count must be from 1 to 3")
                element = state.elements.get(element_index)
                if element is None:
                    raise ToolError("element_index is not in the current observation")
                if mouse_button.casefold() not in {"left", "l"} or click_count > 1:
                    bounds = backend.element_bounds(
                        state.window.id,
                        element.runtime_id,
                    )
                    if bounds is None:
                        click_x, click_y = self._element_center(state, element)
                    else:
                        click_x = bounds.x + bounds.width // 2
                        click_y = bounds.y + bounds.height // 2
                    backend.click(
                        state.window.id,
                        click_x,
                        click_y,
                        click_count=click_count,
                        mouse_button=mouse_button,
                    )
                else:
                    mode, bounds = backend.invoke_element(
                        state.window.id,
                        element.runtime_id,
                    )
                    if mode == "fallback":
                        if bounds is None:
                            click_x, click_y = self._element_center(state, element)
                        else:
                            click_x = bounds.x + bounds.width // 2
                            click_y = bounds.y + bounds.height // 2
                        backend.click(
                            state.window.id,
                            click_x,
                            click_y,
                            click_count=click_count,
                            mouse_button=mouse_button,
                        )
            else:
                if x is None or y is None:
                    raise ToolError("click requires element_index or both x and y")
                x = self._require_int(x, "x")
                y = self._require_int(y, "y")
                click_count = self._require_int(click_count, "click_count")
                if not 1 <= click_count <= 3:
                    raise ToolError("click_count must be from 1 to 3")
                backend.click(
                    state.window.id,
                    x,
                    y,
                    click_count=click_count,
                    mouse_button=mouse_button,
                )
        elif action == "type":
            if not isinstance(text, str) or not text:
                raise ToolError("type requires non-empty text")
            if any(unicodedata.category(char) in {"Cc", "Cs"} for char in text):
                raise ToolError("type text cannot contain control characters; use key")
            if not state.focused_element:
                raise ToolError("no focused element; click a field and observe again")
            if "password" in state.focused_element.casefold().split():
                raise ToolError("typing into password fields is not allowed")
            backend.type_text(state.window.id, text)
        elif action == "key":
            if not isinstance(key, str) or not key.strip():
                raise ToolError("key requires a non-empty key chord")
            backend.press_key(state.window.id, key)
        elif action == "scroll":
            if element_index is not None and (x is not None or y is not None):
                raise ToolError("scroll accepts element_index or x/y, not both")
            if element_index is not None:
                element_index = self._require_int(element_index, "element_index")
                element = state.elements.get(element_index)
                if element is None:
                    raise ToolError("element_index is not in the current observation")
                x, y = self._element_center(state, element)
            else:
                if x is None or y is None:
                    raise ToolError("scroll requires element_index or both x and y")
                x = self._require_int(x, "x")
                y = self._require_int(y, "y")
            scroll_x = self._require_int(scroll_x, "scroll_x")
            scroll_y = self._require_int(scroll_y, "scroll_y")
            if scroll_x == 0 and scroll_y == 0:
                raise ToolError("scroll_x and scroll_y cannot both be zero")
            backend.scroll(state.window.id, x, y, scroll_x, scroll_y)
        elif action == "drag":
            values = (x, y, to_x, to_y)
            if any(value is None for value in values):
                raise ToolError("drag requires x, y, to_x, and to_y")
            drag_x = self._require_int(x, "x")
            drag_y = self._require_int(y, "y")
            drag_to_x = self._require_int(to_x, "to_x")
            drag_to_y = self._require_int(to_y, "to_y")
            backend.drag(
                state.window.id,
                drag_x,
                drag_y,
                drag_to_x,
                drag_to_y,
            )
        elif action == "set_value":
            if element_index is None or not isinstance(text, str):
                raise ToolError("set_value requires element_index and text")
            element_index = self._require_int(element_index, "element_index")
            element = state.elements.get(element_index)
            if element is None:
                raise ToolError("element_index is not in the current observation")
            if element.password:
                raise ToolError("setting password fields is not allowed")
            mode, bounds = backend.invoke_element(
                state.window.id,
                element.runtime_id,
                set_value=text,
            )
            if mode == "fallback":
                if any(unicodedata.category(char) in {"Cc", "Cs"} for char in text):
                    raise ToolError(
                        "this control needs set_value; fallback typing cannot "
                        "insert control characters"
                    )
                if bounds is None:
                    click_x, click_y = self._element_center(state, element)
                else:
                    click_x = bounds.x + bounds.width // 2
                    click_y = bounds.y + bounds.height // 2
                backend.click(state.window.id, click_x, click_y)
                backend.press_key(state.window.id, "Control_L+a")
                backend.type_text(state.window.id, text)
        return self._refresh_after_action(
            action,
            state,
            vision=should_describe,
            vision_prompt=vision_prompt,
            screenshot=should_capture,
            applied=applied,
        )
