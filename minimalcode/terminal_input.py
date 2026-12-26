"""A small multiline terminal editor for the interactive prompt.

Python's built-in ``input()`` edits one physical line at a time. Once a long
line wraps, Backspace at the visual line start cannot reach the preceding row.
This editor keeps the whole message in one buffer, renders hard wraps itself,
and therefore joins visual or logical lines with one Backspace.

The editor stays dependency-free and plain-text: it adds persistent history,
slash-command completion, word/line editing keys, and terminal-aware redraws
without introducing a TUI framework. The non-interactive path in
``cli._read_message`` remains unchanged.
"""

from __future__ import annotations

import codecs
import json
import os
import sys
import unicodedata
from collections import deque
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

_PASTE_START = "[200~"
_PASTE_END = "[201~"
_MAX_PASTE = 1_000_000
_CONTROL_PREFIXES = frozenset({"\x00", "\xe0"})
_HISTORY_LIMIT = 500
_HISTORY_ENTRY_CHARS = 20_000


def _windows_modifier_down(virtual_key: int) -> bool:
    """Return True while a Windows modifier key is physically held."""
    if os.name != "nt":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.user32.GetAsyncKeyState(virtual_key) & 0x8000)
    except (AttributeError, OSError):
        return False


@dataclass(slots=True)
class InputBuffer:
    """Editable message text and its cursor as a character offset."""

    text: str = ""
    cursor: int = 0

    def insert(self, value: str) -> None:
        value = value.replace("\r\n", "\n").replace("\r", "\n")
        self.text = self.text[: self.cursor] + value + self.text[self.cursor :]
        self.cursor += len(value)

    def backspace(self) -> bool:
        if self.cursor <= 0:
            return False
        self.text = self.text[: self.cursor - 1] + self.text[self.cursor :]
        self.cursor -= 1
        return True

    def move_left(self) -> bool:
        if self.cursor <= 0:
            return False
        self.cursor -= 1
        return True

    def move_right(self) -> bool:
        if self.cursor >= len(self.text):
            return False
        self.cursor += 1
        return True

    def move_home(self) -> None:
        self.cursor = self.text.rfind("\n", 0, self.cursor) + 1

    def move_end(self) -> None:
        end = self.text.find("\n", self.cursor)
        self.cursor = len(self.text) if end < 0 else end

    def delete(self) -> bool:
        """Delete the character at the cursor."""
        if self.cursor >= len(self.text):
            return False
        self.text = self.text[: self.cursor] + self.text[self.cursor + 1 :]
        return True

    def move_word_left(self) -> bool:
        """Move to the start of the previous word."""
        if self.cursor <= 0:
            return False
        position = self.cursor
        while position > 0 and not _is_word_char(self.text[position - 1]):
            position -= 1
        while position > 0 and _is_word_char(self.text[position - 1]):
            position -= 1
        changed = position != self.cursor
        self.cursor = position
        return changed

    def move_word_right(self) -> bool:
        """Move past the end of the current or next word."""
        if self.cursor >= len(self.text):
            return False
        position = self.cursor
        while position < len(self.text) and not _is_word_char(self.text[position]):
            position += 1
        while position < len(self.text) and _is_word_char(self.text[position]):
            position += 1
        changed = position != self.cursor
        self.cursor = position
        return changed

    def delete_word_backward(self) -> bool:
        """Delete from the cursor back to the start of the previous word."""
        previous = self.cursor
        if not self.move_word_left():
            return False
        self.text = self.text[: self.cursor] + self.text[previous:]
        return True

    def delete_word_forward(self) -> bool:
        """Delete from the cursor through the end of the next word."""
        previous = self.cursor
        if not self.move_word_right():
            return False
        self.text = self.text[:previous] + self.text[self.cursor :]
        self.cursor = previous
        return True

    def kill_to_start(self) -> bool:
        """Delete from the start of the logical line to the cursor."""
        start = self.text.rfind("\n", 0, self.cursor) + 1
        if start == self.cursor:
            return False
        self.text = self.text[:start] + self.text[self.cursor :]
        self.cursor = start
        return True

    def kill_to_end(self) -> bool:
        """Delete from the cursor to the end of the logical line."""
        end = self.text.find("\n", self.cursor)
        if end < 0:
            end = len(self.text)
        if end == self.cursor:
            return False
        self.text = self.text[: self.cursor] + self.text[end:]
        return True

    def move_up_line(self) -> bool:
        """Move to the previous logical line, keeping the column when possible."""
        line_start = self.text.rfind("\n", 0, self.cursor) + 1
        if line_start == 0:
            return False
        previous_end = line_start - 1
        previous_start = self.text.rfind("\n", 0, previous_end) + 1
        column = self.cursor - line_start
        self.cursor = min(previous_start + column, previous_end)
        return True

    def move_down_line(self) -> bool:
        """Move to the next logical line, keeping the column when possible."""
        line_end = self.text.find("\n", self.cursor)
        if line_end < 0:
            return False
        line_start = self.text.rfind("\n", 0, self.cursor) + 1
        next_start = line_end + 1
        next_end = self.text.find("\n", next_start)
        if next_end < 0:
            next_end = len(self.text)
        column = self.cursor - line_start
        self.cursor = min(next_start + column, next_end)
        return True


def _is_word_char(char: str) -> bool:
    return char.isalnum() or char == "_"


class InputHistory:
    """Bounded, persistent prompt history stored outside session transcripts.

    Each entry is one JSON string per line, so multiline prompts round-trip
    without a delimiter collision. History is convenience state: storage
    failures are ignored and an unreadable file starts empty instead of
    preventing the interactive session from opening.
    """

    def __init__(
        self,
        path: Path | None = None,
        *,
        limit: int = _HISTORY_LIMIT,
        max_entry_chars: int = _HISTORY_ENTRY_CHARS,
    ) -> None:
        self.path = Path(path) if path is not None else None
        self.limit = max(1, limit)
        self.max_entry_chars = max(1, max_entry_chars)
        self._entries: list[str] = []
        self._load()

    @property
    def entries(self) -> tuple[str, ...]:
        return tuple(self._entries)

    def add(self, text: str) -> None:
        """Remember one submitted prompt and persist the bounded history."""
        if not isinstance(text, str):
            return
        normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not normalized or len(normalized) > self.max_entry_chars:
            return
        if normalized in self._entries:
            self._entries.remove(normalized)
        self._entries.append(normalized)
        if len(self._entries) > self.limit:
            del self._entries[: len(self._entries) - self.limit]
        self._save()

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            return
        entries: list[str] = []
        for line in lines[-self.limit :]:
            try:
                value = json.loads(line)
            except (TypeError, ValueError, RecursionError):
                continue
            if not isinstance(value, str):
                continue
            value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
            if not value or len(value) > self.max_entry_chars:
                continue
            if value in entries:
                entries.remove(value)
            entries.append(value)
        self._entries = entries[-self.limit :]

    def _save(self) -> None:
        if self.path is None:
            return
        temporary = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with temporary.open("w", encoding="utf-8", newline="\n") as handle:
                for entry in self._entries:
                    handle.write(json.dumps(entry, ensure_ascii=False))
                    handle.write("\n")
            try:
                os.chmod(temporary, 0o600)
            except OSError:
                pass
            os.replace(temporary, self.path)
        except OSError:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _char_width(char: str) -> int:
    """Return the terminal cell width of one printable character."""
    if char == "\t":
        return 4
    if unicodedata.combining(char):
        return 0
    if unicodedata.east_asian_width(char) in {"F", "W"}:
        return 2
    if ord(char) < 32 or ord(char) == 127:
        return 0
    return 1


def _text_width(text: str) -> int:
    return sum(_char_width(char) for char in text)


def _visible(char: str) -> str:
    """Keep terminal controls out of the redraw buffer."""
    if char == "\t":
        return "    "
    if ord(char) < 32 or ord(char) == 127:
        return ""
    return char


def _fit_prefix(prefix: str, width: int) -> str:
    """Trim a prompt so even a one-cell terminal keeps the cursor in bounds."""
    fitted: list[str] = []
    used = 0
    for char in prefix:
        char_width = _char_width(char)
        if char_width and used + char_width > width:
            break
        fitted.append(char)
        used += char_width
    return "".join(fitted)


def _fit_hint(text: str, width: int) -> str:
    """Clip an unobtrusive completion hint to the terminal width."""
    if width <= 0 or not text:
        return ""
    if _text_width(text) <= width:
        return text
    if width <= 3:
        return "." * width
    fitted: list[str] = []
    used = 0
    for char in text:
        cell_width = _char_width(char)
        if used + cell_width > width - 3:
            break
        fitted.append(char)
        used += cell_width
    return "".join(fitted).rstrip() + "..."


def completion_candidates(
    text: str,
    commands: Sequence[str],
) -> tuple[str, ...]:
    """Return sorted slash-command candidates for the current first token."""
    if (
        not text.startswith("/")
        or not text
        or "\n" in text
        or any(char.isspace() for char in text)
    ):
        return ()
    prefix = text.casefold()
    return tuple(
        sorted(
            {
                command
                for command in commands
                if isinstance(command, str)
                and command.startswith("/")
                and command.casefold().startswith(prefix)
            },
            key=str.casefold,
        )
    )


def _completion_hint(text: str, commands: Sequence[str]) -> str:
    candidates = completion_candidates(text, commands)
    if not candidates or candidates == (text,):
        return ""
    shown = candidates[:8]
    suffix = "  ..." if len(candidates) > len(shown) else ""
    return f"Tab  {'  '.join(shown)}{suffix}"


@dataclass(slots=True)
class _Layout:
    rows: list[str]
    cursor_row: int
    cursor_column: int


def layout(
    buffer: InputBuffer,
    columns: int,
    *,
    prompt: str,
    continuation: str,
    hint: str = "",
) -> _Layout:
    """Lay out hard-wrapped terminal rows and map the cursor into them."""
    width = max(1, columns - 1)
    rows: list[str] = []
    cursor_row = 0
    cursor_column = 0
    source_position = 0
    newline_count = buffer.text.count("\n")

    for line_index, line in enumerate(buffer.text.split("\n")):
        prefix = _fit_prefix(prompt if line_index == 0 else continuation, width)
        rows.append(prefix)
        row_index = len(rows) - 1
        column = _text_width(prefix)
        if source_position == buffer.cursor:
            cursor_row, cursor_column = row_index, column

        for char in line:
            cell_width = _char_width(char)
            if cell_width and column + cell_width > width:
                rows.append("")
                row_index += 1
                column = 0
                if source_position == buffer.cursor:
                    cursor_row, cursor_column = row_index, column
            shown = _visible(char)
            rows[row_index] += shown
            column += cell_width
            source_position += 1
            if source_position == buffer.cursor:
                cursor_row, cursor_column = row_index, column

        if line_index < newline_count:
            source_position += 1

    if hint:
        rows.append(_fit_hint(hint, width))
    if not rows:
        rows = [prompt]
    return _Layout(rows, cursor_row, cursor_column)


class _Output:
    def __init__(self, height: int) -> None:
        self.height = max(1, height)
        self.rows = 0
        self.cursor_row = 0
        self.started = False

    @staticmethod
    def _write(text: str) -> None:
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
        except (OSError, ValueError):
            pass

    def render(self, value: _Layout) -> None:
        start = max(0, len(value.rows) - self.height)
        start = min(start, value.cursor_row)
        visible = value.rows[start : start + self.height]
        cursor_row = value.cursor_row - start
        if self.started:
            self._write("\r")
            if self.cursor_row:
                self._write(f"\x1b[{self.cursor_row}A")
            self._write("\x1b[J")
        self._write("\n".join(visible))

        bottom = len(visible) - 1
        if bottom > cursor_row:
            self._write(f"\x1b[{bottom - cursor_row}A")
        self._write("\r")
        if value.cursor_column:
            self._write(f"\x1b[{value.cursor_column}C")
        self.rows = len(visible)
        self.cursor_row = cursor_row
        self.started = True

    def finish(self) -> None:
        if not self.started:
            return
        bottom = self.rows - 1
        if bottom > self.cursor_row:
            self._write(f"\x1b[{bottom - self.cursor_row}B")
        self._write("\r\n")
        self.started = False

    def clear(self) -> None:
        if not self.started:
            return
        self._write("\r")
        if self.cursor_row:
            self._write(f"\x1b[{self.cursor_row}A")
        self._write("\x1b[J")
        self.started = False


class _Keys:
    """Read semantic key events from a raw terminal."""

    def __init__(self) -> None:
        self._pending: deque[str] = deque()
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    def push(self, value: str) -> None:
        self._pending.extendleft(reversed(value))

    def input_ready(self, timeout: float = 0.02) -> bool:
        """Return True when the terminal has more characters queued."""
        if self._pending:
            return True
        if os.name == "nt":
            try:
                import msvcrt
                import time
            except ImportError:
                return False
            deadline = time.monotonic() + timeout
            while True:
                if msvcrt.kbhit():
                    return True
                if time.monotonic() >= deadline:
                    return False
                time.sleep(0.002)
        try:
            import select
        except ImportError:
            return False
        try:
            readable, _, _ = select.select([sys.stdin], [], [], timeout)
        except (OSError, ValueError):
            return False
        return bool(readable)

    def _read_char(self) -> str:
        if self._pending:
            return self._pending.popleft()
        if os.name == "nt":
            import msvcrt

            return msvcrt.getwch()
        raw = os.read(sys.stdin.fileno(), 1)
        while raw:
            decoded = self._decoder.decode(raw)
            if decoded:
                return decoded
            raw = os.read(sys.stdin.fileno(), 1)
        raise EOFError

    def read(self) -> tuple[str, str]:
        """Return ``(kind, value)`` for one key, paste, interrupt, or EOF."""
        char = self._read_char()
        if os.name == "nt" and char in _CONTROL_PREFIXES:
            return "key", {
                "H": "up",
                "P": "down",
                "M": "right",
                "K": "left",
                "G": "home",
                "O": "end",
                "S": "delete",
            }.get(self._read_char(), "ignore")
        if char == "\x03":
            return "interrupt", ""
        if char == "\x04":
            return "eof", ""
        if char == "\t":
            return "key", "tab"
        control_keys = {
            "\x01": "home",
            "\x02": "left",
            "\x05": "end",
            "\x06": "right",
            "\x0b": "kill-end",
            "\x0c": "redraw",
            "\x15": "kill-start",
            "\x17": "delete-word",
        }
        if char in control_keys:
            return "key", control_keys[char]
        if char == "\r":
            if os.name == "nt" and (
                _windows_modifier_down(0x11) or _windows_modifier_down(0x10)
            ):
                return "newline", ""
            if self.input_ready():
                following = self._read_char()
                if following != "\n":
                    self.push(following)
                return "newline", ""
            return "enter", ""
        if char == "\n":
            return "newline", ""
        if char in {"\x08", "\x7f"}:
            return "backspace", ""
        if char != "\x1b":
            return "text", char

        sequence = ""
        for _ in range(16):
            if not self.input_ready(timeout=0.02):
                break
            nxt = self._read_char()
            sequence += nxt
            if nxt.isalpha() or nxt == "~":
                break
        if sequence == _PASTE_START:
            return "paste", self._read_paste()
        if sequence in {
            "[13;2u",
            "[13;5u",
            "[27;2;13~",
            "[27;5;13~",
        }:
            return "newline", ""
        arrows = {
            "[A": "up",
            "[B": "down",
            "[C": "right",
            "[D": "left",
            "[1;5C": "word-right",
            "[1;3C": "word-right",
            "[1;5D": "word-left",
            "[1;3D": "word-left",
            "[H": "home",
            "[F": "end",
            "OH": "home",
            "OF": "end",
            "[1~": "home",
            "[4~": "end",
            "[3~": "delete",
            "[Z": "backtab",
            "b": "word-left",
            "f": "word-right",
        }
        return "key", arrows.get(sequence, "ignore")

    def _read_paste(self) -> str:
        chars: list[str] = []
        tail = ""
        while len(chars) < _MAX_PASTE:
            char = self._read_char()
            tail = (tail + char)[-len(_PASTE_END) :]
            if tail == _PASTE_END:
                return "".join(chars[: -len(_PASTE_END)])
            chars.append(char)
        return "".join(chars)


@contextmanager
def _raw_terminal() -> Iterator[None]:
    if os.name == "nt":
        yield
        return
    import termios
    import tty

    descriptor = sys.stdin.fileno()
    previous = termios.tcgetattr(descriptor)
    tty.setraw(descriptor)
    try:
        yield
    finally:
        termios.tcsetattr(descriptor, termios.TCSADRAIN, previous)


def editable_terminal() -> bool:
    """Return True when the prompt can use the multiline editor."""
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, OSError, ValueError):
        return False


def _automatically_continues(buffer: InputBuffer) -> bool:
    """Consume one continuation Backslash at the cursor's logical line end."""
    line_start = buffer.text.rfind("\n", 0, buffer.cursor) + 1
    line = buffer.text[line_start : buffer.cursor]
    if not line.endswith("\\") or line.endswith("\\\\"):
        return False
    buffer.cursor -= 1
    buffer.text = buffer.text[: buffer.cursor] + buffer.text[buffer.cursor + 1 :]
    buffer.insert("\n")
    return True


def read_message(
    prompt: str = "> ",
    *,
    continuation: str = "... ",
    history: InputHistory | None = None,
    commands: Sequence[str] = (),
) -> str:
    """Read one message with multiline editing, history, and command hints."""
    try:
        terminal_size = os.get_terminal_size(sys.stdout.fileno())
        columns = max(2, terminal_size.columns)
        lines = max(1, terminal_size.lines)
    except (AttributeError, OSError, ValueError):
        columns = 80
        lines = 24
    buffer = InputBuffer()
    output = _Output(lines)
    keys = _Keys()
    command_list = tuple(commands)
    history_index = len(history.entries) if history is not None else 0
    history_draft = ""
    cycle_candidates: tuple[str, ...] = ()
    cycle_index = -1

    def redraw(*, show_hint: bool = True) -> None:
        output.render(
            layout(
                buffer,
                columns,
                prompt=prompt,
                continuation=continuation,
                hint=(_completion_hint(buffer.text, command_list) if show_hint else ""),
            )
        )

    def reset_completion() -> None:
        nonlocal cycle_candidates, cycle_index
        cycle_candidates = ()
        cycle_index = -1

    def reset_history_navigation() -> None:
        nonlocal history_index, history_draft
        history_index = len(history.entries) if history is not None else 0
        history_draft = ""

    def navigate_history(direction: int) -> bool:
        nonlocal history_index, history_draft
        if history is None:
            return False
        entries = history.entries
        history_index = min(history_index, len(entries))
        if direction < 0:
            if history_index == 0:
                return False
            if history_index == len(entries):
                history_draft = buffer.text
            history_index -= 1
            replacement = entries[history_index]
        else:
            if history_index >= len(entries):
                return False
            history_index += 1
            replacement = (
                history_draft
                if history_index == len(entries)
                else entries[history_index]
            )
        buffer.text = replacement
        buffer.cursor = len(replacement)
        return True

    def complete(direction: int) -> bool:
        nonlocal cycle_candidates, cycle_index
        if not cycle_candidates:
            candidates = completion_candidates(buffer.text, command_list)
            if not candidates:
                return False
            cycle_candidates = candidates
            cycle_index = -1
            if direction > 0 and len(candidates) > 1:
                prefix = candidates[0]
                for candidate in candidates[1:]:
                    while prefix and not candidate.startswith(prefix):
                        prefix = prefix[:-1]
                if len(prefix) > len(buffer.text):
                    buffer.text = prefix
                    buffer.cursor = len(prefix)
                    return True
                # First Tab only exposes the shared prefix. A second Tab cycles
                # instead of silently choosing an arbitrary command.
                return False
        if direction > 0:
            cycle_index = (cycle_index + 1) % len(cycle_candidates)
        elif cycle_index < 0:
            cycle_index = len(cycle_candidates) - 1
        else:
            cycle_index = (cycle_index - 1) % len(cycle_candidates)
        buffer.text = cycle_candidates[cycle_index]
        buffer.cursor = len(buffer.text)
        return True

    output._write("\x1b[?7l")
    try:
        redraw()
        with _raw_terminal():
            while True:
                kind, value = keys.read()
                if kind == "interrupt":
                    output.clear()
                    raise KeyboardInterrupt
                if kind == "eof":
                    if not buffer.text:
                        output.clear()
                        raise EOFError
                    if buffer.delete():
                        reset_completion()
                        reset_history_navigation()
                        redraw()
                    continue
                if kind == "enter":
                    if _automatically_continues(buffer):
                        reset_completion()
                        reset_history_navigation()
                        redraw()
                        continue
                    line_start = buffer.text.rfind("\n", 0, buffer.cursor) + 1
                    if buffer.text[line_start : buffer.cursor].endswith("\\\\"):
                        buffer.backspace()
                    # Remove the completion hint before committing the input so
                    # it never remains behind as a fake transcript line.
                    redraw(show_hint=False)
                    output.finish()
                    return buffer.text
                if kind == "newline":
                    buffer.insert("\n")
                    reset_completion()
                    reset_history_navigation()
                    redraw()
                    continue
                if kind in {"text", "paste"}:
                    buffer.insert(value)
                    reset_completion()
                    reset_history_navigation()
                    redraw()
                    continue
                if kind == "backspace":
                    if buffer.backspace():
                        reset_completion()
                        reset_history_navigation()
                        redraw()
                    continue
                if kind == "key":
                    if value == "left":
                        changed = buffer.move_left()
                    elif value == "right":
                        changed = buffer.move_right()
                    elif value == "word-left":
                        changed = buffer.move_word_left()
                    elif value == "word-right":
                        changed = buffer.move_word_right()
                    elif value == "home":
                        buffer.move_home()
                        changed = True
                    elif value == "end":
                        buffer.move_end()
                        changed = True
                    elif value == "up":
                        reset_completion()
                        changed = buffer.move_up_line()
                        if not changed:
                            changed = navigate_history(-1)
                    elif value == "down":
                        reset_completion()
                        changed = buffer.move_down_line()
                        if not changed:
                            changed = navigate_history(1)
                    elif value == "delete":
                        changed = buffer.delete()
                        if changed:
                            reset_history_navigation()
                    elif value == "delete-word":
                        changed = buffer.delete_word_backward()
                        if changed:
                            reset_history_navigation()
                    elif value == "kill-start":
                        changed = buffer.kill_to_start()
                        if changed:
                            reset_history_navigation()
                    elif value == "kill-end":
                        changed = buffer.kill_to_end()
                        if changed:
                            reset_history_navigation()
                    elif value in {"tab", "backtab"}:
                        changed = complete(1 if value == "tab" else -1)
                        if changed:
                            reset_history_navigation()
                        else:
                            continue
                    elif value == "redraw":
                        redraw()
                        continue
                    else:
                        continue
                    if value not in {"up", "down", "tab", "backtab"}:
                        reset_completion()
                    if changed:
                        redraw()
    finally:
        output._write("\x1b[?7h")
