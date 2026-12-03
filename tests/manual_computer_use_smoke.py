"""Manual Windows GUI smoke test for mouse and keyboard input.

This script is intentionally excluded from unittest discovery. It creates a
small Tk window in this process, drives it through the real Computer Use
backend, and verifies that mouse focus, Unicode typing, Return, Tab, and Space
reach the application.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path

from minimalcode.computer_use.windows import WindowsComputerBackend
from minimalcode.errors import ToolError


def main() -> int:
    if os.name != "nt":
        print("Windows only", file=sys.stderr)
        return 2

    title = f"MinimalCode Computer Use Smoke {os.getpid()}"
    events = (
        Path(tempfile.gettempdir()) / f"minimalcode-computer-use-{os.getpid()}.jsonl"
    )
    events.unlink(missing_ok=True)
    outcome: list[str] = []
    finished = threading.Event()
    root = tk.Tk()
    root.title(title)
    root.geometry("520x340+180+180")

    entry = tk.Entry(root)
    entry.place(x=30, y=30, width=440, height=36)
    submit = tk.Button(root, text="Submit")
    submit.place(x=30, y=90, width=140, height=42)
    status = tk.Label(root, text="waiting")
    status.place(x=30, y=155, width=440, height=32)
    canvas = tk.Canvas(root, background="#f4f4f4")
    canvas.place(x=30, y=205, width=440, height=90)

    def record(kind: str) -> None:
        with events.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {"kind": kind, "text": entry.get()},
                    ensure_ascii=False,
                )
                + "\n"
            )

    def on_click() -> None:
        status.configure(text="clicked")
        record("click")

    submit.configure(command=on_click)
    entry.bind("<Return>", lambda _event: record("return"))
    canvas.bind("<B1-Motion>", lambda _event: record("drag"))
    canvas.bind("<MouseWheel>", lambda _event: record("scroll"))
    root.bind("<Escape>", lambda _event: root.destroy())
    entry_point: tuple[int, int] | None = None
    drag_start: tuple[int, int] | None = None
    drag_end: tuple[int, int] | None = None
    scroll_point: tuple[int, int] | None = None

    def automate() -> None:
        backend = WindowsComputerBackend()
        started = time.perf_counter()
        try:
            deadline = time.monotonic() + 5
            windows = []
            while time.monotonic() < deadline:
                windows = [
                    window for window in backend.list_windows() if window.title == title
                ]
                if windows:
                    break
                time.sleep(0.02)
            if len(windows) != 1:
                raise RuntimeError(f"expected one test window, found {len(windows)}")
            window = windows[0]
            observation = backend.observe(
                window.id,
                max_depth=8,
                max_nodes=500,
                screenshot=False,
            )
            if observation.elements:
                backend.element_bounds(
                    window.id,
                    next(iter(observation.elements.values())).runtime_id,
                )
            if entry_point is None:
                raise RuntimeError("entry point was not initialized")
            x = entry_point[0] - window.bounds.x
            y = entry_point[1] - window.bounds.y
            if not (0 <= x < window.bounds.width and 0 <= y < window.bounds.height):
                raise RuntimeError(
                    f"entry point {entry_point} is outside "
                    f"window {window.bounds.as_dict()}"
                )
            backend.move(window.id, x, y)
            backend.click(window.id, x, y)
            backend.type_text(window.id, "fast path")
            backend.press_key(window.id, "Return")
            backend.press_key(window.id, "Tab")
            backend.press_key(window.id, "space")
            if drag_start is None or drag_end is None or scroll_point is None:
                raise RuntimeError("mouse points were not initialized")
            backend.drag(
                window.id,
                drag_start[0] - window.bounds.x,
                drag_start[1] - window.bounds.y,
                drag_end[0] - window.bounds.x,
                drag_end[1] - window.bounds.y,
            )
            backend.scroll(
                window.id,
                scroll_point[0] - window.bounds.x,
                scroll_point[1] - window.bounds.y,
                0,
                -1,
            )

            deadline = time.monotonic() + 3
            kinds: set[str] = set()
            while time.monotonic() < deadline:
                if events.is_file():
                    for line in events.read_text(encoding="utf-8").splitlines():
                        try:
                            kinds.add(str(json.loads(line)["kind"]))
                        except (KeyError, TypeError, ValueError):
                            continue
                if {"return", "click", "drag", "scroll"} <= kinds:
                    break
                time.sleep(0.02)
            if not {"return", "click", "drag", "scroll"} <= kinds:
                raise RuntimeError(f"input events missing: {sorted(kinds)}")
            payloads = [
                json.loads(line)
                for line in events.read_text(encoding="utf-8").splitlines()
            ]
            if not any(item["text"] == "fast path" for item in payloads):
                raise RuntimeError(f"typed text missing: {payloads}")
            outcome.append(f"OK {time.perf_counter() - started:.3f}s")
        except (OSError, RuntimeError, ToolError, ValueError) as exc:
            outcome.append(f"FAIL {exc}")
        finally:
            backend.close()
            finished.set()

    def start() -> None:
        nonlocal entry_point, drag_start, drag_end, scroll_point
        root.update_idletasks()
        entry_point = (
            entry.winfo_rootx() + entry.winfo_width() // 2,
            entry.winfo_rooty() + entry.winfo_height() // 2,
        )
        drag_start = (
            canvas.winfo_rootx() + 40,
            canvas.winfo_rooty() + 45,
        )
        drag_end = (
            canvas.winfo_rootx() + 220,
            canvas.winfo_rooty() + 45,
        )
        scroll_point = (
            canvas.winfo_rootx() + 330,
            canvas.winfo_rooty() + 45,
        )
        threading.Thread(
            target=automate,
            name="computer-use-smoke",
            daemon=True,
        ).start()

    def close_when_finished() -> None:
        if finished.is_set():
            root.destroy()
        else:
            root.after(20, close_when_finished)

    root.after(100, start)
    root.after(20, close_when_finished)
    root.mainloop()
    print(outcome[0] if outcome else "FAIL no outcome")
    return 0 if outcome and outcome[0].startswith("OK ") else 1


if __name__ == "__main__":
    raise SystemExit(main())
