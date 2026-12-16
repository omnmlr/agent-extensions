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
from agent_extensions.memory._handoff import StagingCleanupError, _cleanup_stage
from agent_extensions.memory._store import _APP_ID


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

    def test_legacy_read_is_inert_and_normal_write_sets_identity(self):
        starting = self.a.remember("Keep this decision.", kind="decision")
        with closing(sqlite3.connect(self.a.path)) as db, db:
            self.assertEqual(db.execute("PRAGMA application_id").fetchone()[0], _APP_ID)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            db.execute("PRAGMA application_id = 0")  # Known earlier header, same schema.
        prior = self.a.path.read_bytes()
        self.assertEqual(self.a.recall()["records"][0]["id"], starting["id"])
        self.assertEqual(self.a.path.read_bytes(), prior)
        self.assertEqual(self.a.remember("Keep this decision.", kind="decision"),
                         {"id": starting["id"], "created": False})
        with closing(sqlite3.connect(self.a.path)) as db:
            self.assertEqual(db.execute("PRAGMA application_id").fetchone()[0], _APP_ID)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT id, text FROM notes").fetchall(),
                             [(starting["id"], "Keep this decision.")])

    def test_unknown_identity_or_legacy_format_is_not_read_or_overwritten(self):
        self.a.remember("An untouched local record.")
        for label, commands in (
            ("other application", ["PRAGMA application_id = 77"]),
            ("different legacy format", ["PRAGMA application_id = 0",
                                         "CREATE TABLE schedules(note TEXT)"]),
        ):
            with self.subTest(label=label):
                with closing(sqlite3.connect(self.a.path)) as db, db:
                    for command in commands:
                        db.execute(command)
                before = self.a.path.read_bytes()
                for operation in (self.a.recall, lambda: self.a.remember("No write.")):
                    with self.assertRaisesRegex(ValueError, "preserve the original"):
                        operation()
                self.assertEqual(self.a.path.read_bytes(), before)

    def test_legacy_identity_stamp_rolls_back_with_failed_note(self):
        self.a.remember("Existing fixture.")
        with closing(sqlite3.connect(self.a.path)) as db, db:
            db.execute("PRAGMA application_id = 0")
        before = self.a.path.read_bytes()
        with patch.object(self.a, "_save", side_effect=RuntimeError("fixture failure")):
            with self.assertRaisesRegex(RuntimeError, "fixture failure"):
                self.a.remember("Do not save this fixture.")
        self.assertEqual(self.a.path.read_bytes(), before)

    def test_conflicting_decision_does_not_migrate_old_store(self):
        first = self.a.remember("Use direct delivery.", "decision", ["queue"])["id"]
        self.a.remember("Use a durable queue.", "decision", ["queue"])
        before = self.a.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "active decision already"):
            self.a.revise_decision(first, "Use a durable queue.")
        self.assertEqual(self.a.path.read_bytes(), before)
        with closing(sqlite3.connect(self.a.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertIsNone(db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='decision_revisions'"
            ).fetchone())
        self.assertEqual(len(self.a.recall()["records"]), 2)

    def test_one_concurrent_revision_wins_and_archived_note_does_not_revive(self):
        first = self.a.remember("Use direct delivery.", "decision", ["queue"])["id"]

        def revise(text):
            try:
                return self.a.revise_decision(first, text)
            except ValueError as exc:
                self.assertIn("current local decision ID", str(exc))
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            chosen = [r for r in workers.map(revise, ("Use a durable queue.", "Keep retry state.")) if r]
        self.assertEqual(len(chosen), 1)
        active = chosen[0]["id"]
        self.assertEqual([row["id"] for row in self.a.recall()["records"]], [active])
        self.assertEqual([row["current"] for row in self.a.decision_history(first)["records"]], [True, False])
        with self.assertRaisesRegex(ValueError, "exact decision is archived"):
            self.a.remember("Use direct delivery.", "decision", ["queue"])
        self.assertEqual(self.a.forget(active), {"deleted": True})
        self.assertEqual(self.a.recall()["records"], [])
        history, = self.a.decision_history(first)["records"]
        self.assertFalse(history["current"])
        self.assertEqual(self.a.forget_decision_history(first), {"deleted_count": 1})
        with closing(sqlite3.connect(self.a.path)) as db:
            self.assertEqual(db.execute("SELECT * FROM decision_revisions").fetchall(), [])
            self.assertEqual(db.execute("SELECT * FROM notes").fetchall(), [])

    def test_explicit_revert_creates_new_version_and_exact_deletion_leaves_no_reference(self):
        original = "Use direct delivery."
        first = self.a.remember(original, "decision", ["queue"])["id"]
        second = self.a.revise_decision(first, "Use a durable queue.")["id"]
        third = self.a.revise_decision(second, original)
        self.assertEqual(third["revision"], 3)
        self.assertNotEqual(third["id"], first)
        self.assertEqual(self.a.remember(original, "decision", ["queue"]),
                         {"id": third["id"], "created": False})
        self.assertTrue(self.a.forget(second)["deleted"])
        self.assertFalse(self.a.decision_history(second)["records"])
        history = self.a.decision_history(third["id"], max_chars=8, limit=1)
        self.assertEqual(history["next_offset"], 1)
        self.assertEqual(history["records"][0]["revision"], 3)
        self.assertEqual(history["records"][0]["text"], original[:8])
        self.assertTrue(history["records"][0]["truncated"])
        self.assertEqual([r["revision"] for r in self.a.decision_history(first, offset=1)["records"]], [1])
        with closing(sqlite3.connect(self.a.path)) as db:
            self.assertIsNone(db.execute(
                "SELECT note_id FROM decision_revisions WHERE note_id=?", (second,),
            ).fetchone())
        self.assertEqual(self.a.forget_decision_history(first), {"deleted_count": 2})

    def test_nondecision_missing_foreign_and_credential_inputs_do_not_create_revision_state(self):
        missing = "a" * 16
        self.assertEqual(self.a.decision_history(missing)["records"], [])
        with self.assertRaises(ValueError):
            self.a.revise_decision(missing, "A new decision")
        self.assertFalse(self.a.path.exists())
        ordinary = self.a.remember("An ordinary note")["id"]
        foreign = self.b.remember("A different project decision", "decision")["id"]
        local = self.a.remember("A local decision", "decision")["id"]
        for unavailable in (ordinary, foreign):
            self.assertEqual(self.a.decision_history(unavailable)["records"], [])
            with self.assertRaises(ValueError):
                self.a.revise_decision(unavailable, "Another decision")
        with self.assertRaisesRegex(ValueError, "Possible credential"):
            self.a.revise_decision(local, "token: abcxyznotforsharing")
        with closing(sqlite3.connect(self.a.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)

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

    def test_query_excerpt_is_exact_stored_unicode_slice_at_nearby_line(self):
        body = ("A cafe\u0301 note with architecture context 🧪. " * 5
                + "\r\nRule: STRAßE replay waits for the existing checkpoint."
                + " Conditions on this synthetic record are not a real deployment." * 2)
        item = self.a.remember(body, "decision")
        read_before = self.a.path.read_bytes()
        base = self.a.recall("strasse replay", max_chars=64)
        result = self.a.recall("strasse replay", max_chars=64, excerpt=True)
        full = self.a.recall(record_id=item["id"])["records"][0]["text"]
        read_after = self.a.path.read_bytes()
        self.assertEqual(read_before, read_after)
        self.assertNotIn("excerpt_warning", base)
        self.assertEqual(base["records"][0]["text"], full[:64])
        record = result["records"][0]
        self.assertEqual(record["id"], item["id"])
        self.assertIs(record["truncated"], True)
        self.assertEqual(result["shown_chars"], 64)
        info = record["excerpt"]
        start = full.index("Rule:")
        self.assertEqual(info, {
            "status": "query_matched", "basis": "stored_unicode_codepoints",
            "start": start, "end_exclusive": start + 64, "source_chars": len(full),
        })
        self.assertEqual(record["text"], full[start:start + 64])
        self.assertIn("STRAßE replay", record["text"])
        self.assertIn("café", full)
        self.assertIn("omit qualifiers", result["excerpt_warning"])
        self.assertIn("full note by ID", result["excerpt_warning"])

    def test_excerpt_metadata_only_does_not_fill_the_page_with_extra_records(self):
        second = self.a.remember("Short current status.", tags=["checkpoint"])
        first = self.a.remember("Long context from a synthetic run. " * 8, tags=["checkpoint"])
        query = "checkpoint"
        normal = self.a.recall(query, max_chars=32)
        preview = self.a.recall(query, max_chars=32, excerpt=True)
        self.assertEqual([r["id"] for r in preview["records"]], [first["id"]])
        self.assertEqual(preview["next_offset"], normal["next_offset"])
        self.assertEqual(preview["next_offset"], 1)
        self.assertEqual(preview["shown_chars"], 0)
        record = preview["records"][0]
        self.assertEqual(record["text"], "")
        self.assertTrue(record["truncated"])
        self.assertEqual(record["excerpt"]["status"], "no_contiguous_body_match")
        self.assertEqual((record["excerpt"]["start"], record["excerpt"]["end_exclusive"]), (0, 0))
        rest = self.a.recall(query, offset=preview["next_offset"], max_chars=32, excerpt=True)
        self.assertEqual(rest, self.a.recall(query, offset=1, max_chars=32))
        self.assertEqual(rest["records"][0]["id"], second["id"])

    def test_excerpt_uncertain_matches_are_metadata_only(self):
        item = self.a.remember("A short checkpoint transition waits for the file fence.")
        for query, expected in (
            ("checkpoint fence", "no_contiguous_body_match"),
            ("checkpoint transition", "match_wider_than_budget"),
        ):
            with self.subTest(query=query):
                result = self.a.recall(query, max_chars=5, excerpt=True)
                self.assertEqual(result["shown_chars"], 0)
                self.assertEqual(len(result["records"]), 1)
                record = result["records"][0]
                self.assertEqual(record["id"], item["id"])
                self.assertEqual(record["text"], "")
                self.assertEqual(record["excerpt"]["status"], expected)
                self.assertEqual((record["excerpt"]["start"],
                                  record["excerpt"]["end_exclusive"]), (0, 0))

        for query, opt in (("", True), (" ", True), ("checkpoint fence", "true")):
            with self.subTest(query=query, opt=opt), self.assertRaises(ValueError):
                self.a.recall(query, excerpt=opt)

    def test_excerpt_away_from_qualifier_is_not_claimed_complete(self):
        qualifier = "Only apply after two independent receipt checks."
        directive = "Queue checkpoint: preserve the previous record."
        full_body = qualifier + " Intermediate work. " * 20 + "\n" + directive
        item = self.a.remember(full_body)
        report = self.a.recall("Queue checkpoint", max_chars=60, excerpt=True)
        preview = report["records"][0]
        self.assertIn(directive, preview["text"])
        self.assertNotIn(qualifier, preview["text"])
        self.assertTrue(preview["truncated"])
        self.assertIn("before relying", report["excerpt_warning"])
        self.assertEqual(self.a.recall(record_id=item["id"])["records"][0]["text"], full_body)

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

    def test_reserved_runtime_marker_rejected_at_each_handoff_boundary(self):
        # Deliberately malformed and nonfunctional even without a runtime store.
        marker = "ae_lease_fixture-not-a-credential"
        for body, tags in ((f"Private scratch: {marker}", ()), ("summary", ("ae_lease_inert",))):
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, "safe summary") as err:
                self.a.remember(body, tags=tags)
            self.assertNotIn(marker, str(err.exception))
        self.assertFalse(self.a.path.exists())

        # Paths can also outlive the CLI call on disk; do not create a file named for a lease.
        with self.assertRaisesRegex(ValueError, "without a reserved runtime lease marker") as err:
            self.a.export_handoff(self.root / f"{marker}.json", objective="safe")
        self.assertNotIn(marker, str(err.exception))
        self.assertFalse(list(self.root.iterdir()))

        self.a.export_handoff(self.file, objective="verify")
        base = self.a.preview_handoff(self.file)["handoff"]
        bad = {"objective": f"Adjacent text/{marker}"}
        for field in ("constraints", "completed", "remaining", "evidence", "failures", "next_steps"):
            bad[field] = [f"Visible text {marker}"]
        bad["files"] = [f"notes/{marker}.md"]
        for key, value in bad.items():
            with self.subTest(field=key):
                kwargs = {"objective": "verify", key: value}
                out = self.root / "new.json"
                with self.assertRaisesRegex(ValueError, "safe summary") as err:
                    self.a.export_handoff(out, **kwargs)
                self.assertNotIn(marker, str(err.exception))
                self.assertFalse(out.exists())
        for key, value in [*bad.items(), ("records", [
            {"kind": "note", "text": "safe", "tags": ["ae_lease_inert"]},
        ]), ("records", [{"kind": "note", "text": marker, "tags": []}])]:
            with self.subTest(field=key):
                raw = json.dumps({**base, key: value}).encode().replace(b"ae_lease_", b"ae_lease\\u005f")
                self.file.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, "safe summary") as err:
                    Memory.preview_handoff(self.file)
                self.assertNotIn(marker, str(err.exception))
                with self.assertRaisesRegex(ValueError, "safe summary") as err:
                    self.b.import_handoff(self.file, confirm_digest=hashlib.sha256(raw).hexdigest())
                self.assertNotIn(marker, str(err.exception))
                self.assertFalse(self.b.path.exists())

    def test_older_marker_rows_redacted_without_losing_safe_records_or_ids(self):
        local = self.a.remember("one local body", tags=["safe"])
        healthy = self.a.remember("affected lease tracking stays local")
        snapshot = self.a.export_handoff(self.file, objective="checkpoint")
        imported = self.a.import_handoff(self.file, confirm_digest=snapshot["sha256"])
        # Populate ordinary older-row fixtures only. Do not mint any lease.
        marker = "ae_lease_fixture-not-a-credential"
        tag = "ae_lease_inert"
        with closing(sqlite3.connect(self.a.path)) as conn, conn:
            conn.execute("UPDATE notes SET text=? WHERE id=?", (f"one local body {marker}", local["id"]))
            conn.execute("UPDATE notes SET tags=? WHERE id=?", (json.dumps([tag]), imported["ids"][0]))
        first = self.a.recall(record_id=local["id"])["records"][0]
        second = self.a.recall(handoff=snapshot["sha256"])["records"][0]
        self.assertEqual([first["id"], second["id"]], [local["id"], imported["ids"][0]])
        self.assertEqual([first["origin"], second["origin"]], ["local", "imported"])
        for record in (first, second):
            self.assertIs(record["withheld"], True)
            self.assertEqual(record["text"], "")
            self.assertEqual(record["tags"], [])
            self.assertNotIn("ae_lease_", json.dumps(record))
        surviving = self.a.recall("lease", include_imported=True)["records"]
        self.assertEqual([r["id"] for r in surviving], [healthy["id"]])
        self.assertFalse(self.a.recall("local body", include_imported=True)["records"])
        self.assertFalse(self.a.recall("checkpoint", include_imported=True)["records"])
        page = self.a.recall(limit=1, include_imported=True)
        self.assertEqual(page["records"][0]["id"], healthy["id"])
        self.assertEqual(page["next_offset"], 1)
        page = self.a.recall(offset=page["next_offset"], limit=1, include_imported=True)
        self.assertIs(page["records"][0]["withheld"], True)
        self.assertEqual(page["records"][0]["id"], local["id"])
        self.assertEqual(page["shown_chars"], 0)
        self.assertEqual(page["next_offset"], 2)
        self.assertEqual(self.a.recall(offset=page["next_offset"], limit=1, include_imported=True)
                         ["records"][0]["id"], imported["ids"][0])
        with self.assertRaisesRegex(ValueError, "safe summary") as err:
            self.a.export_handoff(self.root / "next.json", objective="safe", record_ids=[local["id"]])
        self.assertNotIn("ae_lease_", str(err.exception))
        self.assertFalse((self.root / "next.json").exists())
        self.assertTrue(self.a.forget(first["id"])["deleted"])
        self.assertTrue(self.a.forget(second["id"])["deleted"])
        self.assertEqual([r["id"] for r in self.a.recall(include_imported=True)["records"]], [healthy["id"]])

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

    def test_published_export_survives_failed_staging_cleanup(self):
        with patch.object(Path, "unlink", side_effect=PermissionError("private fixture detail")):
            result = self.a.export_handoff(self.file, objective="benign local test")
        self.assertIs(result["published"], True)
        self.assertEqual(result["cleanup"]["status"], "pending")
        self.assertIn("Do not retry", result["warning"])
        self.assertNotIn(str(self.root), json.dumps(result))
        self.assertNotIn("benign local test", json.dumps(result))
        self.assertNotIn("private fixture detail", json.dumps(result))
        stage = self.root / result["cleanup"]["name"]
        self.assertTrue(stage.name.startswith(".handoff-"))
        self.assertTrue(stage.samefile(self.file))
        self.assertEqual(result["sha256"], self.a.preview_handoff(self.file)["sha256"])
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.a.export_handoff(self.file, objective="not published")
        stage.unlink()
        self.assertEqual(list(self.root.iterdir()), [self.file])
        self.assertEqual(self.a.preview_handoff(self.file)["handoff"]["objective"], "benign local test")

    def test_failed_publication_reports_staging_separately_without_touching_destination(self):
        self.file.write_text("previous object", encoding="utf-8")
        with patch.object(Path, "unlink", side_effect=PermissionError("private fixture detail")):
            with self.assertRaises(StagingCleanupError) as failure:
                self.a.export_handoff(self.file, objective="benign local test")
        result = failure.exception.result()
        self.assertIs(result["published"], False)
        self.assertEqual(result["exit_code"], 2)
        self.assertEqual(result["cleanup"]["status"], "pending")
        self.assertIn("already exists", result["error"])
        self.assertNotIn("private fixture detail", json.dumps(result))
        self.assertEqual(self.file.read_text(encoding="utf-8"), "previous object")
        stage = self.root / result["cleanup"]["name"]
        self.assertFalse(stage.samefile(self.file))
        stage.unlink()
        self.assertEqual(list(self.root.iterdir()), [self.file])

    def test_cleanup_does_not_consume_an_unrelated_path(self):
        original, unrelated = self.root / "original", self.root / "other"
        original.write_text("first", encoding="utf-8")
        unrelated.write_text("second", encoding="utf-8")
        result = _cleanup_stage(unrelated, original.stat())
        self.assertEqual(result, {"status": "identity_unverified", "name": "other"})
        self.assertEqual(unrelated.read_text(encoding="utf-8"), "second")
        self.assertEqual(original.read_text(encoding="utf-8"), "first")
        self.assertIsNone(_cleanup_stage(self.root / "missing", original.stat()))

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

    def test_explicit_network_spellings_rejected_before_io(self):
        # Text fixtures only. No network path lookup can be performed by this test.
        with (patch.object(Path, "lstat") as stat_path, patch.object(Path, "mkdir") as mkdir,
              patch("os.open") as open_path, patch("tempfile.mkstemp") as staged):
            with self.assertRaisesRegex(ValueError, "local state directory"):
                Memory(r"\\share.invalid\fixtures\state", "a")
            for spelling in (r"\\share.invalid\fixtures\handoff.json", r"\\?\C:\tmp\handoff.json",
                             r"\/share.invalid/fixtures/handoff.json"):
                with self.subTest(spelling=spelling):
                    with self.assertRaisesRegex(ValueError, "local .json path"):
                        self.a.preview_handoff(spelling)
                    with self.assertRaisesRegex(ValueError, "local .json path"):
                        self.a.export_handoff(spelling, objective="safe synthetic fixture")
            for mock in (stat_path, mkdir, open_path, staged):
                mock.assert_not_called()

    def test_managed_state_preflight_runs_before_database_or_directory_access(self):
        self.a.remember("existing project record")
        with (patch("agent_extensions.memory._store.windows_path_ok", return_value=False) as guard,
              patch.object(Path, "mkdir") as mkdir, patch("sqlite3.connect") as connect):
            for op in (lambda: self.a.recall(), lambda: self.a.remember("not persisted")):
                with self.assertRaisesRegex(ValueError, "without filesystem redirects"):
                    op()
            self.assertEqual([call.args[0] for call in guard.call_args_list], [self.a.path, self.a.path])
            mkdir.assert_not_called()
            connect.assert_not_called()
        self.assertEqual(self.a.recall()["records"][0]["text"], "existing project record")

    def test_reparse_metadata_with_regular_mode_does_not_pass_paths(self):
        self.a.remember("kept")
        self.a.export_handoff(self.file, objective="be deliberate")
        original = Path.lstat

        class FixtureStat:
            st_file_attributes = stat.FILE_ATTRIBUTE_REPARSE_POINT

            def __init__(self, existing):
                self.existing = existing

            def __getattr__(self, field):
                return getattr(self.existing, field)

        def pretend(target):
            return patch.object(Path, "lstat", new=lambda path: (
                FixtureStat(original(path)) if path == target else original(path)
            ))

        for state_component in (self.a.state_dir, self.a.path.parent, self.a.path):
            with self.subTest(component=state_component), pretend(state_component):
                with patch("sqlite3.connect") as connect:
                    with self.assertRaises(ValueError):
                        self.a.recall()
                connect.assert_not_called()

        with pretend(self.file), patch("os.open") as open_path:
            with self.assertRaises(ValueError):
                self.a.preview_handoff(self.file)
            open_path.assert_not_called()

        with pretend(self.root), patch("tempfile.mkstemp") as staged:
            with self.assertRaises(ValueError):
                self.a.export_handoff(self.root / "base.json", objective="safe synthetic fixture")
            staged.assert_not_called()
        self.assertFalse((self.root / "base.json").exists())
        self.assertEqual(self.a.recall()["records"][0]["text"], "kept")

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
