"""Exercise the actual entry point in separate processes and private temp directories."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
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
