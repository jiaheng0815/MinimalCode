from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from minimalcode.config import ensure_config, load_settings
from minimalcode.session import Session, SessionStore, _workspace_key


class SessionTests(unittest.TestCase):
    def test_create_append_load_and_compact(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / ".MinimalCode"
            workspace = root / "workspace"
            workspace.mkdir()
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            store = SessionStore(settings)

            session = store.create(
                workspace,
                provider="test",
                model="model",
                save=True,
            )
            session.append_message({"role": "user", "content": "first"})
            session.append_message({"role": "assistant", "content": "second"})
            session.replace_messages(
                [{"role": "user", "content": "summary"}],
                summary="summary",
                dropped_messages=2,
            )

            loaded = store.latest(workspace)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.session_id, session.session_id)
            self.assertEqual(loaded.messages, [{"role": "user", "content": "summary"}])
            self.assertEqual(loaded.cwd, workspace.resolve())

    def test_memory_session(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            settings = load_settings(root / ".MinimalCode")
            store = SessionStore(settings)
            session = store.create(
                root,
                provider="test",
                model="model",
                save=False,
            )
            session.append_message({"role": "user", "content": "hello"})
            self.assertIsNone(session.path)
            self.assertEqual(len(session.messages), 1)

    def test_delete_removes_only_files_the_store_owns(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="test", model="model", save=True)
            assert session.path is not None
            session.append_message({"role": "user", "content": "hello"})
            self.assertTrue(session.path.is_file())

            store.delete(session.path)
            self.assertFalse(session.path.exists())
            self.assertEqual(store.list(), [])

            outsider = root / "notes.jsonl"
            outsider.write_text('{"type": "meta"}\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                store.delete(outsider)
            self.assertTrue(outsider.is_file())

    def test_compaction_rewrites_a_bloated_session_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="test", model="model", save=True)
            assert session.path is not None
            filler = "x" * 40_000
            for index in range(6):
                session.append_message({"role": "user", "content": f"{filler}{index}"})
            size_before = session.path.stat().st_size

            session.replace_messages(
                [{"role": "user", "content": filler}],
                summary="everything so far",
                dropped_messages=6,
            )

            size_after = session.path.stat().st_size
            # The compact event carries the whole replacement history, so
            # appending it to a file that already holds that history doubles
            # the file and `--continue` replays both copies.
            self.assertLess(size_after, size_before / 2)
            loaded = store.load(session.path)
            self.assertEqual(loaded.session_id, session.session_id)
            self.assertEqual(loaded.messages, [{"role": "user", "content": filler}])
            latest = store.latest(workspace)
            self.assertIsNotNone(latest)
            assert latest is not None
            self.assertEqual(latest.session_id, session.session_id)

    def test_prune_keeps_the_provider_from_a_later_meta_switch(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="alpha", model="m1", save=True)
            assert session.path is not None
            session.append_event({"type": "meta", "provider": "beta", "model": "m2"})
            filler = "x" * 40_000
            for index in range(6):
                session.append_message({"role": "user", "content": f"{filler}{index}"})
            session.replace_messages(
                [{"role": "user", "content": filler}],
                summary="summary",
                dropped_messages=6,
            )

            # The compact rewrite used to keep only the first meta line, so a
            # session that switched providers resumed on the original one.
            loaded = store.load(session.path)
            self.assertEqual((loaded.provider, loaded.model), ("beta", "m2"))
            first = json.loads(session.path.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(first["session_id"], session.session_id)

    def test_list_uses_the_provider_from_a_later_meta_switch(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="alpha", model="m1", save=True)
            session.append_event(
                {
                    "type": "meta",
                    "provider": "beta",
                    "model": "m2",
                    "workspace": str(workspace),
                }
            )

            loaded = store.load(session.path)
            row = store.list()[0]

            self.assertEqual(
                (row["provider"], row["model"]),
                (loaded.provider, loaded.model),
            )
            self.assertEqual((loaded.provider, loaded.model), ("beta", "m2"))

    def test_list_finds_a_title_after_the_fast_scan_window(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="test", model="model", save=True)
            for index in range(70):
                session.append_message({"role": "user", "content": f"message {index}"})
            session.set_title("late title")

            row = store.list()[0]

            self.assertEqual(row["title"], "late title")
            self.assertEqual(store.load(session.path).title, "late title")

    def test_malformed_later_meta_does_not_override_the_header(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="alpha", model="m1", save=True)
            session.append_event(
                {
                    "type": "meta",
                    "provider": None,
                    "model": [],
                    "workspace": "",
                }
            )

            row = store.list()[0]
            loaded = store.load(session.path)

            self.assertEqual((row["provider"], row["model"]), ("alpha", "m1"))
            self.assertEqual((loaded.provider, loaded.model), ("alpha", "m1"))
        self.assertEqual(row["workspace"], str(workspace.resolve()))

    def test_deeply_nested_transcript_lines_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="test", model="model", save=True)
            nested = "[" * 2_000 + "0" + "]" * 2_000
            first_line = session.path.read_text(encoding="utf-8").splitlines()[0]
            session.path.write_text(
                first_line + '\n{"type":"message","message":' + nested + "}\n",
                encoding="utf-8",
            )

            loaded = store.load(session.path)
            row = store.list()[0]

            self.assertEqual(loaded.messages, [])
            self.assertEqual(row["session_id"], session.session_id)

    def test_prune_keeps_the_recorded_title(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="test", model="model", save=True)
            assert session.path is not None
            session.set_title("文件整理与发布")
            filler = "x" * 40_000
            for index in range(6):
                session.append_message({"role": "user", "content": f"{filler}{index}"})
            session.replace_messages(
                [{"role": "user", "content": filler}],
                summary="summary",
                dropped_messages=6,
            )

            # The title event sits near the top of the file, so a rewrite that
            # keeps only meta + state drops the conversation's name for good:
            # `sessions` falls back to the first prompt and the agent asks the
            # provider for a new title on every later run.
            loaded = store.load(session.path)
            self.assertEqual(loaded.title, "文件整理与发布")
            self.assertEqual(store.list()[0]["title"], "文件整理与发布")

    def test_a_failed_title_write_keeps_the_old_title(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="test", model="model", save=True)
            session.set_title("first")

            with patch.object(
                Session, "append_event", side_effect=OSError("disk full")
            ):
                session.set_title("second")

            # A title that never reached the file must not look recorded, or the
            # next turn stops asking the provider for one.
            self.assertEqual(session.title, "first")

    def test_small_session_compaction_stays_append_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="test", model="model", save=True)
            assert session.path is not None
            session.append_message({"role": "user", "content": "first"})
            session.append_message({"role": "assistant", "content": "second"})
            session.replace_messages(
                [{"role": "user", "content": "summary"}],
                summary="summary",
                dropped_messages=2,
            )
            lines = session.path.read_text(encoding="utf-8").splitlines()
        # meta, two messages, compact: below the rewrite threshold the file
        # keeps its append-only shape.
        self.assertEqual(
            [json.loads(line)["type"] for line in lines],
            [
                "meta",
                "message",
                "message",
                "compact",
            ],
        )

    def test_latest_uses_modification_time_not_filename(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            first = store.create(workspace, provider="test", model="model", save=True)
            second = store.create(workspace, provider="test", model="model", save=True)
            assert first.path is not None and second.path is not None

            older = first.path.with_name("29991231T235959Z-zzzz.jsonl")
            newer = second.path.with_name("20000101T000000Z-aaaa.jsonl")
            os.replace(first.path, older)
            os.replace(second.path, newer)
            os.utime(older, (1_000, 1_000))
            os.utime(newer, (2_000, 2_000))

            latest = store.latest(workspace)

            self.assertIsNotNone(latest)
            assert latest is not None
            self.assertEqual(latest.session_id, second.session_id)

    @unittest.skipIf(os.name == "nt", "Windows paths are case-insensitive")
    def test_workspace_key_keeps_case_on_case_sensitive_platforms(self) -> None:
        self.assertNotEqual(
            _workspace_key(Path("/tmp/Foo")), _workspace_key(Path("/tmp/foo"))
        )

    def test_latest_skips_sessions_without_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            valid = store.create(workspace, provider="test", model="model", save=True)
            broken = store.create(workspace, provider="test", model="model", save=True)
            assert valid.path is not None and broken.path is not None
            broken.path.write_text("not json\n", encoding="utf-8")
            os.utime(valid.path, (1_000, 1_000))
            os.utime(broken.path, (2_000, 2_000))

            latest = store.latest(workspace)

            self.assertIsNotNone(latest)
            assert latest is not None
            self.assertEqual(latest.session_id, valid.session_id)

    def test_resolve_finds_a_session_from_another_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first_workspace = root / "first"
            second_workspace = root / "second"
            first_workspace.mkdir()
            second_workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            first = store.create(
                first_workspace, provider="test", model="model", save=True
            )
            store.create(second_workspace, provider="test", model="model", save=True)

            loaded = store.resolve(first.session_id, second_workspace)

            self.assertEqual(loaded.session_id, first.session_id)
            self.assertEqual(loaded.cwd, first_workspace.resolve())

    def test_resolve_accepts_full_recorded_session_id(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            store = SessionStore(settings)
            session = store.create(
                workspace,
                provider="test",
                model="model",
                save=True,
            )

            resolved = store.resolve(session.session_id, workspace)

            self.assertEqual(resolved.session_id, session.session_id)
            self.assertEqual(resolved.path, session.path)

    def test_metadata_less_session_uses_the_requested_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="test", model="model", save=True)
            assert session.path is not None
            session.path.write_text(
                '{"type":"message","message":{"role":"user","content":"hi"}}\n',
                encoding="utf-8",
            )
            loaded = store.resolve(str(session.path), workspace)
            self.assertEqual(loaded.cwd, workspace.resolve())

    def test_corrupt_session_metadata_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            settings = load_settings(root / ".MinimalCode")
            store = SessionStore(settings)
            session = store.create(
                workspace,
                provider="test",
                model="model",
                save=True,
            )
            assert session.path is not None
            lines = session.path.read_text(encoding="utf-8").splitlines(keepends=True)
            for broken in ("[]\n", '"meta"\n', "null\n", "not json\n"):
                with self.subTest(broken=broken):
                    session.path.write_text(
                        broken + "".join(lines[1:]), encoding="utf-8"
                    )
                    resolved = store.resolve(session.path.stem, workspace)
                    self.assertEqual(resolved.path, session.path)
                    self.assertFalse(
                        any(
                            row["path"] == str(session.path)
                            and row["session_id"] == session.session_id
                            for row in store.list()
                        )
                    )

    def test_non_session_file_is_rejected_before_it_is_appended_to(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            notes = root / "notes.txt"
            notes.write_text("keep me\n", encoding="utf-8")

            with self.assertRaises(ValueError):
                store.resolve(str(notes), workspace)
            with self.assertRaises(ValueError):
                store.load(notes, default_workspace=workspace)

            self.assertEqual(notes.read_text(encoding="utf-8"), "keep me\n")

    def test_recorded_workspace_outside_the_store_is_not_trusted(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            elsewhere = root / "elsewhere"
            elsewhere.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="test", model="model", save=True)
            assert session.path is not None
            lines = session.path.read_text(encoding="utf-8").splitlines(keepends=True)
            meta = json.loads(lines[0])
            meta["workspace"] = str(elsewhere)
            relocated = root / "relocated.jsonl"
            relocated.write_text(
                json.dumps(meta) + "\n" + "".join(lines[1:]), encoding="utf-8"
            )

            loaded = store.load(relocated, default_workspace=workspace)

            self.assertEqual(loaded.cwd, workspace.resolve())
            self.assertNotEqual(loaded.cwd, elsewhere.resolve())

    def test_recorded_workspace_inside_the_store_is_trusted(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="test", model="model", save=True)
            assert session.path is not None

            loaded = store.load(session.path, default_workspace=root)

            self.assertEqual(loaded.cwd, workspace.resolve())

    def test_usage_write_failure_does_not_abort_the_turn(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="test", model="model", save=True)

            with patch.object(
                Session, "append_event", side_effect=OSError("disk full")
            ):
                session.append_usage({"prompt_tokens": 1})
                with self.assertRaises(OSError):
                    session.append_message({"role": "user", "content": "kept"})
            self.assertEqual(session.messages, [])

    def test_non_string_metadata_is_coerced(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="test", model="model", save=True)
            assert session.path is not None
            lines = session.path.read_text(encoding="utf-8").splitlines(keepends=True)
            meta = json.loads(lines[0])
            meta["session_id"] = 5
            meta["workspace"] = 1
            meta["provider"] = None
            session.path.write_text(
                json.dumps(meta) + "\n" + "".join(lines[1:]), encoding="utf-8"
            )

            rows = store.list()

            self.assertEqual(rows[0]["session_id"], "5")
            self.assertEqual(rows[0]["workspace"], "1")
            self.assertEqual(rows[0]["provider"], "")

    @unittest.skipIf(os.name == "nt", "POSIX permission bits only")
    def test_session_file_is_created_private(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            store = SessionStore(load_settings(root / ".MinimalCode"))
            session = store.create(workspace, provider="test", model="model", save=True)
            assert session.path is not None
            self.assertEqual(stat.S_IMODE(session.path.stat().st_mode) & 0o077, 0)
            self.assertEqual(
                stat.S_IMODE(session.path.parent.stat().st_mode) & 0o077, 0
            )

    @unittest.skipIf(os.name == "nt", "POSIX permission bits only")
    def test_external_session_directory_keeps_its_permissions(self) -> None:
        # `--session <path>` may point at a directory the user owns; appending
        # must not silently tighten it.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            external = root / "shared"
            external.mkdir()
            external.chmod(0o755)
            path = external / "chat.jsonl"
            session = Session(session_id="chat", path=path, cwd=root)
            session.append_message({"role": "user", "content": "hi"})
            self.assertEqual(stat.S_IMODE(external.stat().st_mode), 0o755)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o077, 0)

    def test_a_file_without_a_trailing_newline_is_not_fused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "chat.jsonl"
            path.write_text('{"type":"meta","session_id":"chat"}', encoding="utf-8")
            session = Session(session_id="chat", path=path, cwd=root)
            session.append_message({"role": "user", "content": "hi"})
            loaded = SessionStore(load_settings(root / ".MinimalCode")).load(path)
            self.assertEqual(loaded.messages, [{"role": "user", "content": "hi"}])

    def test_a_lone_surrogate_does_not_abort_the_append(self) -> None:
        # A provider can emit an unpaired `\udXXX` escape; it has no UTF-8
        # encoding, and raising here dropped the message that produced it.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "chat.jsonl"
            session = Session(session_id="chat", path=path, cwd=root)
            session.append_message({"role": "assistant", "content": "a\ud800b"})
            self.assertEqual(len(session.messages), 1)
            loaded = SessionStore(load_settings(root / ".MinimalCode")).load(path)
            self.assertEqual(
                loaded.messages, [{"role": "assistant", "content": "a\ud800b"}]
            )


if __name__ == "__main__":
    unittest.main()
