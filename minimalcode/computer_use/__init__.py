"""Windows Computer Use backend.

The package is intentionally internal. The public surface is the ``computer``
tool exposed by :class:`minimalcode.tools.ToolRuntime`.
"""

from __future__ import annotations

import os

from .backend import (
    ComputerBackend,
    ComputerObservation,
    ElementReference,
    Rect,
    WindowInfo,
)

__all__ = [
    "ComputerBackend",
    "ComputerObservation",
    "ElementReference",
    "Rect",
    "WindowInfo",
    "create_backend",
]


def create_backend(
    *,
    max_screenshot_width: int = 1600,
) -> ComputerBackend | None:
    """Return the native backend for this platform, if one is available."""
    if os.name != "nt":
        return None
    from .windows import WindowsComputerBackend

    return WindowsComputerBackend(max_screenshot_width=max_screenshot_width)
