"""No agents, network, provider accounts or personal state required."""

import hashlib
import json
import os
import sqlite3
import stat
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from agent_extensions.memory import Memory


class MemoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.a = Memory(self.root / "state", "a")
        self.b = Memory(self.root / "state", "b")
        self.file = self.root / "transfer.json"

    def test_durable_normalized_dedup_and_deletion_by_project(self):
        self.assertFalse(self.a.recall()["records"])
        self.assertFalse(self.a.path.exists())
        first = self.a.remember(" cafe\u0301\r\nstep ", "decision", ["App", "core"])
        reopened = Memory(self.root / "state", "a")
        same = reopened.remember("café\nstep", "decision", ["core", "app", "app"])
        self.assertTrue(first["created"])
        self.assertEqual(same, {"id": first["id"], "created": False})
        self.assertNotEqual(self.b.remember("café\nstep")["id"], first["id"])
        self.assertFalse(self.b.forget(first["id"])["deleted"])
        self.assertEqual(reopened.recall("CAFÉ")["records"][0]["text"], "café\nstep")
        self.assertTrue(reopened.forget(first["id"])["deleted"])
        self.assertFalse(self.a.forget(first["id"])["deleted"])
        self.assertFalse(self.a.recall()["records"])
        self.assertEqual(len(self.b.recall()["records"]), 1)

    def test_concurrent_first_writes(self):
        with ThreadPoolExecutor(max_workers=6) as workers:
            results = list(workers.map(lambda _: self.a.remember("one note"), range(24)))
        self.assertEqual(sum(r["created"] for r in results), 1)
        self.assertEqual(len({r["id"] for r in results}), 1)

    def test_typed_retrieval_lexical_rank_exact_tags_no_wildcards(self):
        exact = self.a.remember("Queue replay", "decision", ["db", "worker"])
        partial = self.a.remember("Check queue replay before publish", tags=["db2"])
        terms = self.a.remember("Replay tests on queue")
        self.a.remember("Queue only")
        self.b.remember("Queue replay")
        hits = self.a.recall("queue REPLAY")["records"]
        self.assertEqual([h["id"] for h in hits], [r["id"] for r in (exact, partial, terms)])
        self.assertEqual(self.a.recall("queue", tag="DB", kind="decision")["records"], hits[:1])
        self.assertEqual(self.a.recall("worker replay")["records"], hits[:1])
        for query in ("never-seen", "%", "' OR 1=1"):
            self.assertFalse(self.a.recall(query)["records"])

    def test_page_and_text_budgets(self):
        for name in ("first", "second", "third"):
            self.a.remember(name)
        page = self.a.recall(max_chars=7)
        self.assertEqual(page["shown_chars"], 5)
        self.assertEqual(page["next_offset"], 1)
        page = self.a.recall(limit=1, offset=page["next_offset"], max_chars=3)
        self.assertEqual(page["records"][0]["text"], "sec")
        self.assertTrue(page["records"][0]["truncated"])
        full = self.a.recall(record_id=page["records"][0]["id"])
        self.assertEqual(full["records"][0]["text"], "second")
        self.assertIsNone(self.a.recall(offset=page["next_offset"])["next_offset"])
        for args in ({"max_chars": 0}, {"limit": 51}, {"offset": -1}, {"limit": True},
                     {"max_chars": 16_385}, {"kind": "any"}, {"tag": "foo/bar"},
                     {"record_id": "1"}, {"handoff": "local"}, {"query": "a" * 257}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.a.recall(**args)

    def test_sensitive_values_rejected_without_echo(self):
        samples = (
            "password=fixture", "example_API_KEY : abcdefgh", "Bearer abcdefghi",
            "-----BEGIN PRIVATE KEY-----", "https://someone:pass@example.invalid",
            "assistant: Test\nuser: Response", "hello@example.invalid",
            "export INTERNAL_URL=abc", "C:\\Users\\test\\key", "/home/test/file",
            "hidden\u202etext", "bad\x1b[33m", "ghp_" + "x" * 25,
        )
        for value in samples:
            with self.subTest(marker=value[:4]), self.assertRaises(ValueError) as exc:
                self.a.remember(value)
            self.assertNotIn(value, str(exc.exception))
        for text in ("", "   ", 1, "t" * 2049, "\ud801"):
            with self.assertRaises(ValueError):
                self.a.remember(text)
        for tags in (["x"] * 9, ["secret=credential"], "text"):
            with self.assertRaises(ValueError):
                self.a.remember("ok", tags=tags)
        with self.assertRaises(ValueError):
            Memory(self.root, "../another")
        self.assertFalse(self.a.path.exists())

    def test_scoped_export_and_untrusted_import(self):
        record = self.a.remember("Keep the queue transactional.", "decision", ["db"])
        self.a.remember("unrelated text")
        data = self.a.export_handoff(
            self.file, objective="Finish queue replay", revision="a12b34c",
            record_ids=[record["id"]], constraints=["No network"], completed=["Worker added"],
            remaining=["Retry policy"], files=["src/never-read.py"], failures=["Timeout"],
            evidence=["Test suite passed locally"], next_steps=["Re-run retry tests"],
        )
        self.assertNotIn("unrelated", self.file.read_text(encoding="utf-8"))
        self.assertNotIn(record["id"], self.file.read_text(encoding="utf-8"))
        digest = hashlib.sha256(self.file.read_bytes()).hexdigest()
        self.assertEqual(data["sha256"], digest)
        self.assertEqual(data["bytes"], self.file.stat().st_size)
        dest = Memory(self.root / "different-device", "destination")
        self.assertEqual(dest.preview_handoff(self.file)["sha256"], digest)
        self.assertFalse(dest.path.exists())
        result = dest.import_handoff(self.file, confirm_digest=digest)
        self.assertEqual(result["created"], 10)
        self.assertFalse(dest.recall()["records"])
        self.assertEqual(dest.import_handoff(self.file, confirm_digest=digest)["created"], 0)
        got = dest.recall(handoff=digest, limit=20)["records"]
        self.assertEqual([r["kind"] for r in got], [
            "objective", "revision", "constraint", "completed", "remaining",
            "file", "evidence", "failure", "next_step", "decision",
        ])
        self.assertTrue(all(r["origin"] == "imported" and r["handoff"] == digest for r in got))
        self.assertEqual(dest.recall("db", include_imported=True)["records"], [got[-1]])
        self.assertTrue(dest.forget(got[-1]["id"])["deleted"])
        self.assertFalse(dest.recall("db", include_imported=True)["records"])
        self.assertEqual(self.a.recall("db")["records"][0]["id"], record["id"])

    def test_no_implicit_exports_or_reexport_of_imports(self):
        record = self.a.remember("Selected by id only")
        for ids in ([record["id"]] * 2, [self.b.remember("other project")["id"]], ["abc"]):
            with self.assertRaises(ValueError):
                self.a.export_handoff(self.file, objective="test", record_ids=ids)
            self.assertFalse(self.file.exists())
        detail = self.a.export_handoff(self.file, objective="minimal")
        self.assertEqual(self.a.preview_handoff(self.file)["handoff"]["records"], [])
        result = self.b.import_handoff(self.file, confirm_digest=detail["sha256"])
        with self.assertRaises(ValueError):
            self.b.export_handoff(self.root / "next.json", objective="test", record_ids=result["ids"])

    def test_repeated_steps_restore_order_and_batch_removal_is_scoped(self):
        info = self.a.export_handoff(self.file, objective="task", next_steps=["one", "two", "one"])
        sha = info["sha256"]
        self.a.import_handoff(self.file, confirm_digest=sha)
        self.b.remember("local")
        ids = self.b.import_handoff(self.file, confirm_digest=sha)["ids"]
        self.assertEqual(len(set(ids)), 4)
        self.b.forget(ids[1])
        self.assertEqual(self.b.import_handoff(self.file, confirm_digest=sha)["created"], 1)
        restored = self.b.recall(handoff=sha)["records"]
        self.assertEqual([r["text"] for r in restored], ["task", "one", "two", "one"])
        self.assertEqual([r["position"] for r in restored], [0, 1, 2, 3])
        self.assertEqual(restored[1]["field"], "next_steps")
        with self.assertRaises(ValueError):
            self.b.forget_handoff("local")
        self.assertEqual(self.b.forget_handoff(sha)["deleted_count"], 4)
        self.assertEqual(self.b.forget_handoff(sha)["deleted_count"], 0)
        self.assertEqual(len(self.a.recall(handoff=sha)["records"]), 4)
        self.assertEqual(len(self.b.recall(include_imported=True)["records"]), 1)
        self.assertTrue(self.file.exists())

    def test_bytes_must_match_preview(self):
        before = self.a.export_handoff(self.file, objective="test")
        with self.file.open("ab") as handle:
            handle.write(b" ")
        with self.assertRaisesRegex(ValueError, "Digest mismatch"):
            self.b.import_handoff(self.file, confirm_digest=before["sha256"])
        self.assertFalse(self.b.path.exists())

    def test_interrupted_import_rolls_back(self):
        original = self.b.remember("Preserve prior local work")
        data = self.a.export_handoff(self.file, objective="one", completed=["two"])
        save = self.b._save

        def interrupt(db, entry, source, **kwargs):
            if entry["kind"] == "completed":
                raise KeyboardInterrupt
            return save(db, entry, source, **kwargs)

        with patch.object(self.b, "_save", interrupt), self.assertRaises(KeyboardInterrupt):
            self.b.import_handoff(self.file, confirm_digest=data["sha256"])
        recovered = self.b.recall(include_imported=True)["records"]
        self.assertEqual([r["id"] for r in recovered], [original["id"]])
        self.assertEqual(self.b.import_handoff(self.file, confirm_digest=data["sha256"])["created"], 2)

    def test_schema_and_size_rejected_before_insert(self):
        self.a.export_handoff(self.file, objective="review")
        base = self.a.preview_handoff(self.file)["handoff"]
        invalid = [
            b"\xff", b"[" * 1200 + b"]" * 1200, b" " * 65537,
            self.file.read_bytes().replace(b'"objective":', b'"objective": "copy", "objective":'),
        ]
        for change in ({"extra": "bad"}, {"schema": "v2"}, {"revision": False},
                       {"constraints": "not-array"}, {"files": ["../../a"]},
                       {"remaining": ["x"] * 17}, {"objective": "secret=x"},
                       {"records": [{"kind": "note", "text": "test", "tags": [], "extra": 1}]},
                       {"objective": "\ud801"}, {"records": [{"kind": "preference"}]}):
            invalid.append(json.dumps({**base, **change}).encode())
        for content in invalid:
            self.file.write_bytes(content)
            with self.assertRaises(ValueError):
                self.b.import_handoff(self.file, confirm_digest=hashlib.sha256(content).hexdigest())
            self.assertFalse(self.b.path.exists())

    def test_unshareable_file_references_and_oversize_export(self):
        for path in ("/root/file", "C:/temp/file", "../task", ".git/config", ".env.local",
                     "a/.ssh/id", "../../out", "https://example.invalid", "id.key", "./file"):
            with self.assertRaises(ValueError):
                self.a.export_handoff(self.file, objective="test", files=[path])
        with self.assertRaises(ValueError):
            self.a.export_handoff(self.file, objective="test", constraints=["繁" * 2048] * 16)
        self.assertFalse(self.file.exists())

    def test_no_clobber_private_mode_and_clean_write_failure(self):
        self.file.write_text("do not touch", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.a.export_handoff(self.file, objective="test")
        self.assertEqual(self.file.read_text(encoding="utf-8"), "do not touch")
        with patch("os.link", side_effect=OSError), self.assertRaises(ValueError):
            self.a.export_handoff(self.root / "new.json", objective="test")
        self.assertEqual(list(self.root.iterdir()), [self.file])
        if os.name == "posix":
            self.a.remember("plain")
            new = self.root / "private.json"
            self.a.export_handoff(new, objective="test")
            for path in (new, self.a.path, self.a.path.parent):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o077, 0)

    @unittest.skipUnless(os.name == "posix", "POSIX metadata and links")
    def test_links_and_nonregular_inputs(self):
        target = self.root / "target"
        target.mkdir()
        self.a.state_dir.mkdir()
        self.a.path.parent.symlink_to(target)
        with self.assertRaises(ValueError):
            self.a.remember("test")
        self.file.symlink_to(target / "absent")
        with self.assertRaises(ValueError):
            self.a.preview_handoff(self.file)
        with self.assertRaises(ValueError):
            self.a.export_handoff(self.file, objective="test")
        self.assertFalse(list(target.iterdir()))
        named_pipe = self.root / "pipe.json"
        os.mkfifo(named_pipe)
        with self.assertRaises(ValueError):
            self.a.preview_handoff(named_pipe)

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_loose_or_linked_database_rejected(self):
        self.a.remember("exists")
        self.a.path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.a.recall()
        self.a.path.chmod(0o600)
        os.link(self.a.path, self.root / "other")
        with self.assertRaises(ValueError):
            self.a.recall()

    def test_unknown_database_version_not_migrated(self):
        self.a.remember("preserve")
        with closing(sqlite3.connect(self.a.path)) as conn:
            conn.execute("PRAGMA user_version = 4")
        with self.assertRaisesRegex(ValueError, "version"):
            self.a.remember("should not persist")
        with closing(sqlite3.connect(self.a.path)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 4)
            self.assertEqual(conn.execute("SELECT text FROM notes").fetchall(), [("preserve",)])


if __name__ == "__main__":
    unittest.main()
