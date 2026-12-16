"""Exercise the actual entry point in separate processes and private temp directories."""

import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from agent_extensions import memory


class MemoryCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cwd = Path(temp.name)
        self.state_dir = self.cwd / "local state"

    def cli(self, *args, stdin="", expect_success=True):
        env = dict(os.environ, HOME=str(self.cwd), USERPROFILE=str(self.cwd), PYTHONUTF8="1",
                   PYTHONPATH=str(Path(memory.__file__).resolve().parents[2]),
                   AGENT_EXTENSIONS_STATE_DIR=str(self.cwd / "wrong-state"),
                   TEST_MEMORY_DO_NOT_CAPTURE="synthetic marker must remain private")
        run = subprocess.run(
            [sys.executable, "-m", "agent_extensions", "--state-dir", str(self.state_dir), *args],
            input=stdin, cwd=self.cwd, env=env, capture_output=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(run.returncode == 0, expect_success, (run.stdout, run.stderr))
        if expect_success:
            return json.loads(run.stdout)
        self.assertNotIn("Traceback", run.stderr)
        return run.stderr + run.stdout

    def test_context_recall_recovers_current_decision_in_a_fresh_process(self):
        project = ("--project", "delivery")
        decision = ("--kind", "decision")
        def store(body, scope=project):
            return self.cli("remember", body, *scope, *decision)["id"]

        old = store("Delivery queue checkpoint deployment: acknowledge before saving.")
        current = self.cli("revise-decision", old, "Save the delivery queue checkpoint before acknowledging.",
                           *project)["id"]
        noisy = store("Queue queue queue rehearsal: schedule a meeting.")
        lower_overlap = store("Queue checkpoint infrastructure is under separate review.")
        unrelated = store("Decide how to paint the public demo.")
        other = store("Deployment delivery queue checkpoint policy: discard duplicate records.",
                      ("--project", "another"))
        query = "Could you tell me what we decided for delivery queue checkpoint deployment?"
        exact = self.cli("recall", query, *project, *decision)
        self.assertEqual(exact["records"], [])
        recent = self.cli("recall", *project, *decision, "--limit", "1")
        self.assertEqual([r["id"] for r in recent["records"]], [unrelated])
        result = self.cli("recall", query, "--context", *project, *decision, "--max-chars", "55")
        self.assertEqual([r["id"] for r in result["records"]], [current])
        self.assertLessEqual(result["shown_chars"], 55)
        self.assertEqual(result["next_offset"], 1)
        page = self.cli("recall", query, "--context", *project, *decision, "--offset", "1")
        self.assertEqual([r["id"] for r in page["records"]], [lower_overlap])
        self.assertFalse({old, noisy, other, unrelated} & {r["id"] for r in (*result["records"], *page["records"])})
        self.assertFalse((self.cwd / "wrong-state").exists())
        decision_with_accents = store("Déjà queue behavior is a distinct decision.")
        chosen = self.cli("recall", "De\u0301ja\u0300 queue?", "--context", *project, *decision)
        self.assertEqual([r["id"] for r in chosen["records"]], [decision_with_accents])
        self.cli("recall", "could you?", "--context", *project, expect_success=False)
        self.cli("recall", query, "--context", "--excerpt", *project, expect_success=False)

    def test_cli_revises_v1_decision_preserves_local_history_and_respects_deletion(self):
        first = self.cli("remember", "Deliver directly", "--project", "dev", "--kind", "decision",
                         "--tag", "routing")["id"]
        self.cli("remember", "Keep the test fixture", "--project", "dev")
        database = self.state_dir / "memory" / "notes.sqlite3"
        # This is the exact v1 schema with the earlier development app-id value.
        with closing(sqlite3.connect(database)) as db, db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            db.execute("PRAGMA application_id=0")
        before = database.read_bytes()
        single = self.cli("decision-history", first, "--project", "dev")["records"]
        self.assertEqual([(x["revision"], x["current"]) for x in single], [(1, True)])
        self.assertEqual(before, database.read_bytes())

        revised = self.cli("revise-decision", first, "--project", "dev", "--stdin",
                           stdin="Deliver through a durable queue\n")
        current = revised["id"]
        self.assertEqual((revised["superseded_id"], revised["revision"]), (first, 2))
        self.assertNotEqual(first, current)
        rows = self.cli("recall", "--project", "dev", "--kind", "decision")["records"]
        self.assertEqual([(x["id"], x["tags"]) for x in rows], [(current, ["routing"])])
        self.assertFalse(self.cli("recall", "Deliver directly", "--project", "dev")["records"])
        self.assertFalse(self.cli("recall", "--id", first, "--project", "dev")["records"])
        self.assertFalse(self.cli("decision-history", current, "--project", "elsewhere")["records"])
        stale = self.cli("revise-decision", first, "Incorrect second change", "--project", "dev",
                         expect_success=False)
        self.assertNotIn("Incorrect second change", stale)
        history = self.cli("decision-history", first, "--project", "dev")["records"]
        self.assertEqual([(x["id"], x["revision"], x["current"]) for x in history],
                         [(current, 2, True), (first, 1, False)])

        self.cli("handoff", "export", "stale.json", "--record", first, "--objective", "Current work",
                 "--project", "dev", expect_success=False)
        self.assertFalse((self.cwd / "stale.json").exists())
        self.cli("handoff", "export", "current.json", "--record", current, "--objective", "Current work",
                 "--project", "dev")
        data = (self.cwd / "current.json").read_text()
        self.assertIn("Deliver through a durable queue", data)
        self.assertNotIn("Deliver directly", data)
        self.assertNotIn(first, data)
        digest = self.cli("handoff", "preview", "current.json")["sha256"]
        self.cli("handoff", "import", "current.json", "--confirm-digest", digest, "--project", "dev")
        imported, = self.cli("recall", "--kind", "decision", "--handoff", digest, "--project", "dev")["records"]
        self.assertEqual(imported["origin"], "imported")
        self.cli("revise-decision", imported["id"], "No inherited trust", "--project", "dev",
                 expect_success=False)

        self.assertTrue(self.cli("forget", current, "--project", "dev")["deleted"])
        self.assertFalse(self.cli("recall", "--kind", "decision", "--project", "dev")["records"])
        self.assertFalse(self.cli("decision-history", current, "--project", "dev")["records"])
        archived, = self.cli("decision-history", first, "--project", "dev")["records"]
        self.assertEqual((archived["id"], archived["current"]), (first, False))
        self.assertEqual(self.cli("forget", "--decision-history", first, "--project", "dev"),
                         {"deleted_count": 1})
        self.assertFalse(self.cli("decision-history", first, "--project", "dev")["records"])
        self.assertTrue((self.cwd / "current.json").exists())
        with closing(sqlite3.connect(database)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT * FROM decision_revisions").fetchall(), [])
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(db.execute("SELECT count(*) FROM notes WHERE source='local'").fetchone()[0], 1)

    def test_portable_context_and_delete(self):
        first = self.cli("remember", "--project", "dev", "--kind", "decision", "--tag", "db",
                         "--stdin", stdin="Use transactional queues.\n")
        self.assertTrue(first["created"])
        self.assertTrue((self.state_dir / "memory" / "notes.sqlite3").is_file())
        self.assertFalse((self.cwd / "wrong-state" / "memory" / "notes.sqlite3").exists())
        self.cli("remember", "Leave this out", "--project", "dev")
        self.assertEqual(self.cli("recall", "queues", "--project", "dev", "--limit", "1")
                         ["records"][0]["id"], first["id"])
        self.cli("handoff", "export", "task.json", "--project", "dev", "--record", first["id"],
                 "--objective", "Migrate queue", "--remaining", "Test resume",
                 "--file", "src/queue.py", "--next-step", "Check test evidence")
        exported = (self.cwd / "task.json").read_text(encoding="utf-8")
        self.assertNotIn("Leave this out", exported)
        self.assertNotIn("synthetic marker", exported)
        self.assertNotIn(str(self.state_dir), exported)
        self.state_dir = self.cwd / "receiver state"
        snapshot = self.cli("handoff", "preview", "task.json")
        self.assertFalse((self.state_dir / "memory" / "notes.sqlite3").exists())
        self.assertEqual(snapshot["handoff"]["files"], ["src/queue.py"])
        accept = ["handoff", "import", "task.json", "--project", "review", "--confirm-digest"]
        self.cli(*accept, "f" * 64, expect_success=False)
        sha = snapshot["sha256"]
        self.assertEqual(self.cli(*accept, sha)["created"], 5)
        self.assertEqual(self.cli(*accept, sha)["created"], 0)
        self.assertFalse(self.cli("recall", "--project", "review")["records"])
        imported = self.cli("recall", "--project", "review", "--handoff", sha)["records"]
        self.assertEqual(imported[-1]["text"], "Use transactional queues.")
        self.assertTrue(self.cli("forget", imported[-1]["id"], "--project", "review")["deleted"])
        self.assertFalse(self.cli("recall", "queues", "--project", "review",
                                  "--include-imported")["records"])

        self.assertEqual(self.cli("forget", "--handoff", sha, "--project", "review")
                         ["deleted_count"], 4)
        self.assertTrue((self.cwd / "task.json").exists())

    def test_query_excerpt_and_exact_whole_local_and_imported_note(self):
        suffix = "\nQueue checkpoint: wait for the separately reviewed receipt."
        body = "x" * (2048 - len(suffix)) + suffix
        record_id = self.cli("remember", "--project", "origin", "--stdin", stdin=body)["id"]
        common = ("recall", "queue checkpoint", "--project", "origin", "--max-chars", "80")
        prefix = self.cli(*common)
        excerpt = self.cli(*common, "--excerpt")
        prior, shown = prefix["records"][0], excerpt["records"][0]
        self.assertEqual(prior["id"], shown["id"])
        self.assertNotIn("Queue checkpoint", prior["text"])
        self.assertIn(suffix.strip(), shown["text"])
        self.assertTrue(shown["truncated"])
        self.assertEqual(excerpt["shown_chars"], 80)
        self.assertEqual(self.cli("recall", "--project", "origin", "--id", record_id,
                                  "--max-chars", "2048")["records"][0]["text"], body)
        error = self.cli("recall", "--project", "origin", "--excerpt", expect_success=False)
        self.assertEqual(json.loads(error)["exit_code"], 2)
        self.assertEqual(json.loads(error)["help"], "agent-extensions recall --help")
        self.cli("handoff", "export", "excerpt-note.json", "--project", "origin",
                 "--objective", "Review the same note", "--record", record_id)
        digest = self.cli("handoff", "preview", "excerpt-note.json")["sha256"]
        self.cli("handoff", "import", "excerpt-note.json", "--project", "other",
                 "--confirm-digest", digest)
        imported = self.cli("recall", "queue checkpoint", "--project", "other",
                            "--handoff", digest, "--max-chars", "80", "--excerpt")["records"][0]
        self.assertEqual(imported["origin"], "imported")
        self.assertEqual(imported["handoff"], digest)
        self.assertTrue(imported["truncated"])
        self.assertIn(suffix.strip(), imported["text"])
        got = self.cli("recall", "--project", "other", "--id", imported["id"],
                       "--handoff", digest, "--max-chars", "2048")["records"][0]
        self.assertEqual(got["text"], body)
        self.assertIs(got["truncated"], False)
        self.assertNotIn("excerpt", got)

    def test_cli_distinguishes_no_publish_from_pending_staging_cleanup(self):
        from agent_extensions.__main__ import main

        destination = self.cwd / "exists.json"
        destination.write_text("existing", encoding="utf-8")
        reply = io.StringIO()
        with redirect_stdout(reply), patch.object(Path, "unlink", side_effect=PermissionError("private fixture")):
            code = main(["--state-dir", str(self.state_dir), "handoff", "export", str(destination),
                         "--project", "dev", "--objective", "benign local test"])
        self.assertEqual(code, 2)
        result = json.loads(reply.getvalue())
        self.assertIs(result["published"], False)
        self.assertEqual(result["cleanup"]["status"], "pending")
        for private in ("private fixture", "benign local test", str(self.cwd)):
            self.assertNotIn(private, reply.getvalue())
        self.assertEqual(destination.read_text(encoding="utf-8"), "existing")

    def test_unsafe_input_rejected_without_echo_or_database_write(self):
        bad = "API_TOKEN=fixture_only_999"
        message = self.cli("remember", "--project", "a", "--stdin", stdin=bad, expect_success=False)
        self.assertNotIn(bad, message)
        fake_lease = "ae_lease_fixture-not-a-credential"
        message = self.cli("remember", "--project", "a", "--stdin", stdin=fake_lease,
                           expect_success=False)
        self.assertNotIn(fake_lease, message)
        self.assertEqual(json.loads(message)["exit_code"], 2)
        self.cli("remember", "unscoped", expect_success=False)
        self.cli("remember", "--project", "a", "--stdin", stdin="x" * 3000, expect_success=False)
        self.cli("handoff", "import", "missing.json", "--project", "a", expect_success=False)
        self.assertFalse((self.state_dir / "memory" / "notes.sqlite3").exists())


if __name__ == "__main__":
    unittest.main()
