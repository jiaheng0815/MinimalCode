"""Regression tests for the multiline terminal prompt."""

from __future__ import annotations

import io
import os
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from minimalcode.terminal_input import (
    InputBuffer,
    InputHistory,
    _Keys,
    completion_candidates,
    layout,
    read_message,
)


class InputBufferTests(unittest.TestCase):
    def test_backspace_joins_the_previous_logical_line(self) -> None:
        buffer = InputBuffer("first line\n", cursor=len("first line\n"))

        self.assertTrue(buffer.backspace())

        self.assertEqual(buffer.text, "first line")
        self.assertEqual(buffer.cursor, len("first line"))

    def test_backspace_crosses_a_visual_wrap(self) -> None:
        buffer = InputBuffer("abcdefgh", cursor=len("abcdefgh"))

        for _ in range(4):
            self.assertTrue(buffer.backspace())

        self.assertEqual(buffer.text, "abcd")
        positioned = layout(
            buffer,
            5,
            prompt="",
            continuation="",
        )
        self.assertEqual(positioned.rows, ["abcd"])
        self.assertEqual((positioned.cursor_row, positioned.cursor_column), (0, 4))

    def test_home_and_end_stay_on_the_cursor_line(self) -> None:
        buffer = InputBuffer("one\ntwo", cursor=len("one\ntw"))

        buffer.move_home()
        self.assertEqual(buffer.cursor, len("one\n"))

        buffer.move_end()
        self.assertEqual(buffer.cursor, len("one\ntwo"))

    def test_word_navigation_and_deletion_treat_unicode_words_as_one_unit(self) -> None:
        buffer = InputBuffer("检查 alpha_beta 结果", cursor=len("检查 alpha_beta 结果"))

        self.assertTrue(buffer.delete_word_backward())
        self.assertEqual(buffer.text, "检查 alpha_beta ")
        self.assertTrue(buffer.delete_word_backward())
        self.assertEqual(buffer.text, "检查 ")
        self.assertTrue(buffer.delete_word_backward())
        self.assertEqual(buffer.text, "")
        self.assertFalse(buffer.delete_word_backward())

        buffer.text = "one two three"
        buffer.cursor = 0
        self.assertTrue(buffer.move_word_right())
        self.assertEqual(buffer.cursor, len("one"))
        self.assertTrue(buffer.delete_word_forward())
        self.assertEqual(buffer.text, "one three")
        self.assertEqual(buffer.cursor, len("one"))

    def test_delete_and_line_kill_operations_keep_the_cursor_valid(self) -> None:
        buffer = InputBuffer("one\ntwo", cursor=3)
        self.assertTrue(buffer.delete())
        self.assertEqual(buffer.text, "onetwo")
        self.assertEqual(buffer.cursor, 3)

        buffer = InputBuffer("keep drop\nnext", cursor=len("keep drop"))
        self.assertTrue(buffer.kill_to_start())
        self.assertEqual(buffer.text, "\nnext")
        self.assertEqual(buffer.cursor, 0)

        buffer = InputBuffer("keep\ndrop tail", cursor=len("keep\n"))
        self.assertTrue(buffer.kill_to_end())
        self.assertEqual(buffer.text, "keep\n")
        self.assertEqual(buffer.cursor, len("keep\n"))

    def test_up_and_down_move_between_logical_lines(self) -> None:
        buffer = InputBuffer("long\nx\nlast", cursor=2)
        self.assertTrue(buffer.move_down_line())
        self.assertEqual(buffer.cursor, len("long\nx"))
        self.assertTrue(buffer.move_down_line())
        self.assertEqual(buffer.cursor, len("long\nx\nl"))
        self.assertFalse(buffer.move_down_line())

        buffer.cursor = len("long\nx\nla")
        self.assertTrue(buffer.move_up_line())
        self.assertEqual(buffer.cursor, len("long\nx"))
        self.assertTrue(buffer.move_up_line())
        self.assertEqual(buffer.cursor, len("l"))


class HistoryTests(unittest.TestCase):
    def test_history_persists_multiline_entries_and_deduplicates(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "history.jsonl"
            history = InputHistory(path, limit=3)

            for value in ("first", "line one\nline two", "third"):
                history.add(value)
            history.add("first")

            self.assertEqual(
                history.entries,
                ("line one\nline two", "third", "first"),
            )
            self.assertEqual(InputHistory(path, limit=3).entries, history.entries)
            self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 3)

    def test_history_ignores_corrupt_lines_and_oversized_entries(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "history.jsonl"
            path.write_text('"kept"\nnot-json\n{"object":true}\n', encoding="utf-8")
            history = InputHistory(path, max_entry_chars=8)

            history.add("too long for history")
            history.add("fresh")

            self.assertEqual(history.entries, ("kept", "fresh"))

    def test_unwritable_history_never_breaks_input(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp) / "history.jsonl"
            directory.mkdir()
            history = InputHistory(directory)
            history.add("works in memory")
            self.assertEqual(history.entries, ("works in memory",))


class LayoutTests(unittest.TestCase):
    def test_wide_characters_wrap_without_splitting_a_cell(self) -> None:
        buffer = InputBuffer("你好世界", cursor=len("你好世界"))

        positioned = layout(
            buffer,
            5,
            prompt="",
            continuation="",
        )

        self.assertEqual(positioned.rows, ["你好", "世界"])
        self.assertEqual((positioned.cursor_row, positioned.cursor_column), (1, 4))

    def test_cursor_after_a_logical_newline_uses_the_continuation_prompt(self) -> None:
        buffer = InputBuffer("first\n", cursor=len("first\n"))

        positioned = layout(
            buffer,
            80,
            prompt="> ",
            continuation="... ",
        )

        self.assertEqual(positioned.rows, ["> first", "... "])
        self.assertEqual((positioned.cursor_row, positioned.cursor_column), (1, 4))

    def test_prompts_are_clamped_to_a_tiny_terminal(self) -> None:
        buffer = InputBuffer("first\n", cursor=len("first\n"))

        positioned = layout(
            buffer,
            2,
            prompt="> ",
            continuation="... ",
        )

        self.assertLessEqual(max(map(len, positioned.rows)), 1)
        self.assertLessEqual(positioned.cursor_column, 1)

    def test_completion_candidates_are_sorted_and_only_match_the_first_token(
        self,
    ) -> None:
        commands = ("/status", "/clear", "/compact", "/model")
        self.assertEqual(
            completion_candidates("/c", commands),
            ("/clear", "/compact"),
        )
        self.assertEqual(completion_candidates("/model gpt", commands), ())
        self.assertEqual(completion_candidates("/unknown", commands), ())


class KeyReaderTests(unittest.TestCase):
    def test_line_feed_from_ctrl_enter_stays_a_newline(self) -> None:
        keys = _Keys()
        source = iter("\n")

        with patch.object(keys, "_read_char", side_effect=lambda: next(source)):
            kind, value = keys.read()

        self.assertEqual((kind, value), ("newline", ""))

    def test_modified_enter_sequences_insert_a_newline(self) -> None:
        for sequence in ("\x1b[13;5u", "\x1b[13;2u", "\x1b[27;5;13~"):
            with self.subTest(sequence=sequence):
                keys = _Keys()
                remaining = list(sequence)
                with (
                    patch.object(
                        keys,
                        "_read_char",
                        side_effect=lambda remaining=remaining: remaining.pop(0),
                    ),
                    patch.object(
                        keys,
                        "input_ready",
                        side_effect=lambda remaining=remaining, **_: bool(remaining),
                    ),
                ):
                    kind, value = keys.read()
                self.assertEqual((kind, value), ("newline", ""))

    def test_lone_escape_is_ignored_without_blocking(self) -> None:
        keys = _Keys()
        with (
            patch.object(keys, "_read_char", return_value="\x1b") as read,
            patch.object(keys, "input_ready", return_value=False) as ready,
        ):
            self.assertEqual(keys.read(), ("key", "ignore"))
        read.assert_called_once_with()
        ready.assert_called_once_with(timeout=0.02)

    def test_windows_enter_uses_the_held_modifier(self) -> None:
        modifiers = {0x11: True, 0x10: False}
        with (
            patch("minimalcode.terminal_input.os.name", "nt"),
            patch.object(
                _Keys,
                "_read_char",
                return_value="\r",
            ),
            patch(
                "minimalcode.terminal_input._windows_modifier_down",
                side_effect=lambda key: modifiers[key],
            ),
        ):
            kind, value = _Keys().read()

        self.assertEqual((kind, value), ("newline", ""))

    def test_enter_with_queued_paste_text_becomes_a_newline(self) -> None:
        keys = _Keys()
        source = iter("\r\nx")
        with (
            patch.object(keys, "_read_char", side_effect=lambda: next(source)),
            patch.object(keys, "input_ready", return_value=True),
            patch(
                "minimalcode.terminal_input._windows_modifier_down",
                return_value=False,
            ),
        ):
            kind, value = keys.read()
            following = keys.read()

        self.assertEqual((kind, value), ("newline", ""))
        self.assertEqual(following, ("text", "x"))

    def test_enter_without_queued_input_submits(self) -> None:
        keys = _Keys()
        with (
            patch.object(keys, "_read_char", return_value="\r"),
            patch.object(keys, "input_ready", return_value=False),
            patch(
                "minimalcode.terminal_input._windows_modifier_down",
                return_value=False,
            ),
        ):
            kind, value = keys.read()

        self.assertEqual((kind, value), ("enter", ""))

    def test_bracketed_paste_removes_both_markers(self) -> None:
        keys = _Keys()
        remaining = list("\x1b[200~first\nsecond\x1b[201~")

        with (
            patch.object(
                keys,
                "_read_char",
                side_effect=lambda remaining=remaining: remaining.pop(0),
            ),
            patch.object(
                keys,
                "input_ready",
                side_effect=lambda remaining=remaining, **_: bool(remaining),
            ),
        ):
            kind, value = keys.read()

        self.assertEqual(kind, "paste")
        self.assertEqual(value, "first\nsecond")

    def test_common_line_editing_control_keys_become_semantic_actions(self) -> None:
        expected = {
            "\x01": "home",
            "\x05": "end",
            "\x0b": "kill-end",
            "\x15": "kill-start",
            "\x17": "delete-word",
            "\t": "tab",
        }
        for char, action in expected.items():
            with self.subTest(char=repr(char)):
                keys = _Keys()
                with patch.object(keys, "_read_char", return_value=char):
                    self.assertEqual(keys.read(), ("key", action))


class EditorLoopTests(unittest.TestCase):
    def run_editor(
        self,
        events: list[tuple[str, str]],
        *,
        history: InputHistory | None = None,
        commands: tuple[str, ...] = (),
        columns: int = 80,
    ) -> str:
        with (
            patch(
                "minimalcode.terminal_input.os.get_terminal_size",
                return_value=os.terminal_size((columns, 10)),
            ),
            patch(
                "minimalcode.terminal_input._raw_terminal",
                return_value=nullcontext(),
            ),
            patch(
                "minimalcode.terminal_input._Keys.read",
                side_effect=events,
            ),
            redirect_stdout(io.StringIO()),
        ):
            return read_message(history=history, commands=commands)

    def test_ctrl_enter_and_plain_paste_keep_multiple_lines(self) -> None:
        events = [
            *[("text", char) for char in "first"],
            ("newline", ""),
            *[("text", char) for char in "second"],
            ("enter", ""),
        ]
        self.assertEqual(self.run_editor(events), "first\nsecond")

    def test_backspace_walks_back_across_a_visual_wrap(self) -> None:
        events = [
            *[("text", char) for char in "abcdefgh"],
            *[("backspace", "") for _ in range(4)],
            ("enter", ""),
        ]
        self.assertEqual(self.run_editor(events, columns=5), "abcd")

    def test_history_arrows_recall_entries_and_restore_the_draft(self) -> None:
        history = InputHistory()
        history.add("older")
        history.add("newest\nsecond line")
        events = [
            *[("text", char) for char in "draft"],
            ("key", "up"),
            ("key", "up"),
            ("key", "down"),
            ("key", "down"),
            ("enter", ""),
        ]
        self.assertEqual(self.run_editor(events, history=history), "draft")

    def test_tab_extends_a_prefix_then_cycles_command_matches(self) -> None:
        commands = ("/clear", "/compact", "/status")
        events = [
            ("text", "/"),
            ("key", "tab"),
            ("key", "tab"),
            ("key", "tab"),
            ("enter", ""),
        ]
        # The first Tab shows the shared "/" prefix without choosing; the
        # second selects /clear and the third advances to /compact.
        self.assertEqual(self.run_editor(events, commands=commands), "/compact")


if __name__ == "__main__":
    unittest.main()
