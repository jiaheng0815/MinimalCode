"""Platform-neutral data structures for GUI observation and input."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Rect:
    """A rectangle in desktop screen coordinates."""

    x: int
    y: int
    width: int
    height: int

    def as_dict(self) -> dict[str, int]:
        return {
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
        }


@dataclass(frozen=True, slots=True)
class WindowInfo:
    """One targetable top-level window."""

    id: int
    app: str
    process_id: int
    title: str
    bounds: Rect

    def as_dict(self) -> dict[str, object]:
        return {
            "window_id": self.id,
            "app": self.app,
            "process_id": self.process_id,
            "title": self.title,
            "bounds": self.bounds.as_dict(),
        }


@dataclass(frozen=True, slots=True)
class ElementReference:
    """One accessibility element from a window observation."""

    index: int
    runtime_id: tuple[int, ...]
    name: str
    control_type: str
    bounds: Rect | None
    patterns: tuple[str, ...] = ()
    password: bool = False


@dataclass(frozen=True, slots=True)
class ComputerObservation:
    """A point-in-time screenshot and accessibility snapshot."""

    window: WindowInfo
    screenshot: bytes
    screenshot_width: int
    screenshot_height: int
    tree: str
    focused_element: str
    selected_text: str
    elements: dict[int, ElementReference] = field(default_factory=dict)
    tree_truncated: bool = False


class ComputerBackend(Protocol):
    """Native operations required by the ``computer`` tool."""

    def list_windows(self) -> list[WindowInfo]: ...

    def get_window(self, window_id: int) -> WindowInfo: ...

    def open_url(self, url: str) -> None: ...

    def observe(
        self,
        window_id: int,
        *,
        max_depth: int,
        max_nodes: int,
        screenshot: bool = True,
    ) -> ComputerObservation: ...

    def activate(self, window_id: int) -> None: ...

    def element_bounds(
        self,
        window_id: int,
        runtime_id: tuple[int, ...],
    ) -> Rect | None: ...

    def invoke_element(
        self,
        window_id: int,
        runtime_id: tuple[int, ...],
        *,
        set_value: str | None = None,
    ) -> tuple[str, Rect | None]: ...

    def click(
        self,
        window_id: int,
        x: int,
        y: int,
        *,
        click_count: int = 1,
        mouse_button: str = "left",
    ) -> None: ...

    def move(self, window_id: int, x: int, y: int) -> None: ...

    def type_text(self, window_id: int, text: str) -> None: ...

    def press_key(self, window_id: int, key: str) -> None: ...

    def scroll(
        self,
        window_id: int,
        x: int,
        y: int,
        scroll_x: int,
        scroll_y: int,
    ) -> None: ...

    def drag(
        self,
        window_id: int,
        from_x: int,
        from_y: int,
        to_x: int,
        to_y: int,
    ) -> None: ...
