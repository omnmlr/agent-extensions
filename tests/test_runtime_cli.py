"""Process-level tests exercise the CLI, durable leases and abrupt process exit."""

import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from agent_extensions.runtime import Runtime


class RuntimeProcessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        # Keep tests on the source tree, not an unrelated installed package.
        self.env = {
            key: value for key, value in os.environ.items()
            if key in ("SystemRoot", "SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP")
        }
        self.env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def call(self, *args, stdin="", expected=0, cwd=None):
        result = subprocess.run(
            [sys.executable, "-P", "-m", "agent_extensions.runtime", "--state-dir",
             str(self.state), "runtime", *map(str, args)],
            cwd=cwd or self.root, env=self.env, text=True, input=stdin,
            capture_output=True, timeout=15, check=False,
        )
        self.assertEqual(result.returncode, expected, result.stderr)
        if expected == 2:
            self.assertNotIn("Traceback", result.stderr)
            return result.stderr
        return json.loads(result.stdout)

    def test_empty_state_does_not_fall_back_to_working_tree(self):
        self.state = ""
        self.assertIn("local path", self.call("status", expected=2))
        self.assertFalse((self.root / "runtime").exists())

    def test_cli_workflow_and_lease_on_stdin(self):
        tid = self.call("persist", "Review artifacts", "--profile", "faster")["task_id"]
        (self.root / "manifest.json").write_text("{}")
        self.call("check", tid, "manifest.json", "--valid-json")
        self.call("delegate", tid, "Review manifest", "--worker", "claude", "--after", 1)
        self.assertFalse(self.call("claim", tid, "claude")["claimed"])
        self.assertEqual(self.call("run", tid)["checks"][0]["state"], "accepted")
        claim = self.call("claim", tid, "claude")
        self.call("checkpoint", tid, "Inspected schema", "--job", 2, stdin=json.dumps(claim))
        self.call("submit", tid, 2, "No lease", expected=2)
        self.call("submit", tid, 2, "Schema reviewed", stdin=claim["lease"])
        self.call("review", tid, 2, 1, "codex", "Inspected schema separately", "--accept")
        self.call("close", tid, "Scope reviewed")
        status = self.call("status", tid)
        self.assertEqual(status["state"], "completed")
        self.assertNotIn(claim["lease"], str(status))
        self.assertNotIn(claim["lease"], str(self.call("events", tid)))

    def test_cli_failed_check_and_explicit_retry(self):
        tid = self.call("persist", "Ensure valid file", "--profile", "faster")["task_id"]
        self.call("check", tid, "output", "--valid-json")
        (self.root / "output").write_text("not JSON")
        self.assertEqual(self.call("run", tid, expected=1)["blocked"], 1)
        self.call("close", tid, "Cannot close", expected=2)
        (self.root / "output").write_text('{"ok":true}')
        self.call("retry", tid, 1)
        self.assertEqual(self.call("run", tid)["checks"][0]["attempt"], 2)
        self.call("pause", tid)
        self.call("resume", tid)
        self.call("stop", tid)
        self.call("resume", tid, expected=2)

    def test_shared_state_is_scoped_to_current_project_on_cli(self):
        one, two = self.root / "one", self.root / "two"
        one.mkdir()
        two.mkdir()
        first = self.call("persist", "Private from one", cwd=one)["task_id"]
        self.call("delegate", first, "Private handoff", cwd=one)
        self.assertEqual(self.call("status", cwd=two)["tasks"], [])
        second = self.call("persist", "Private from two", cwd=two)["task_id"]
        for src, own, foreign in ((one, first, second), (two, second, first)):
            listed = self.call("status", cwd=src)
            self.assertEqual([row["task_id"] for row in listed["tasks"]], [own])
            for args in (("status", foreign), ("events", foreign), ("claim", foreign, "w"),
                         ("status", "--before", foreign)):
                message = self.call(*args, cwd=src, expected=2)
                self.assertIn("unknown task", message)
                self.assertNotIn("Private", message)

    def test_explicit_partial_preflight_before_manual_work(self):
        tid = self.call("persist", "Preflight", "--profile", "faster")["task_id"]
        manifest = self.root / "manifest.json"
        manifest.write_text('{"v":1}')
        self.call("check", tid, manifest.name, "--valid-json")
        self.call("delegate", tid, "Review", "--worker", "peer", "--after", 1)
        self.call("run", tid)
        partial = self.call("status", tid, "--verify-files")
        self.assertEqual(partial["verified_checks"], [1])
        self.assertEqual(partial["readiness"], "incomplete")
        self.assertFalse(partial["ready_to_close"])
        manifest.write_text('{"v":2}')
        self.assertEqual(self.call("status", tid)["readiness"], "incomplete")
        stale = self.call("status", tid, "--verify-files", expected=1)
        self.assertEqual(stale["verified_checks"], [])
        self.assertEqual(stale["stale_checks"], [1])
        self.assertFalse(stale["ready_to_close"])
        self.assertEqual(self.call("recheck", tid, 1)["requeued"], [1, 2])
        self.assertFalse(self.call("claim", tid, "peer")["claimed"])

    def test_file_regeneration_breaks_stale_pass(self):
        tid = self.call("persist", "Review outputs", "--profile", "faster")["task_id"]
        a, b = self.root / "a.json", self.root / "b.json"
        a.write_text('{"v":1}')
        b.write_text("pending")
        self.call("check", tid, a.name, "--valid-json")
        self.call("check", tid, b.name, "--valid-json")
        self.call("run", tid, expected=1)
        a.write_text('{"v":2}')  # Different bytes but still valid and same length.
        b.write_text("{}")
        self.call("retry", tid, 2)
        result = self.call("run", tid, expected=1)
        self.assertEqual(result["stale_checks"], [1])
        self.assertFalse(result["ready_to_close"])
        self.assertEqual(self.call("status", tid)["readiness"], "verification_required")
        self.assertEqual(self.call("status", tid, "--verify-files", expected=1)["stale_checks"], [1])
        self.assertIn("stale", self.call("close", tid, "sign-off", expected=2))
        self.assertEqual(self.call("recheck", tid, 1)["requeued"], [1])
        checks = self.call("run", tid)
        self.assertTrue(checks["ready_to_close"])
        self.assertEqual([j["job_id"] for j in checks["checks"]], [1])
        a.write_text("no longer JSON")
        self.assertIn("stale", self.call("close", tid, "sign-off", expected=2))

    def test_long_job_id_is_a_cli_usage_error(self):
        tid = self.call("persist", "Review")["task_id"]
        self.assertIn("job ID", self.call("retry", tid, 12345678901234567890, expected=2))

    def test_only_one_process_claims_the_single_open_job(self):
        tid = self.call("persist", "Review", "--profile", "faster")["task_id"]
        self.call("delegate", tid, "First")
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            workers = [f"w{i}" for i in range(6)]
            claims = list(pool.map(lambda w: self.call("claim", tid, w), workers))
        self.assertEqual(sum(c["claimed"] for c in claims), 1)
        self.assertEqual(self.call("status", tid)["jobs"][0]["attempt"], 1)

    def test_large_unicode_claim_stays_bounded_and_can_be_piped(self):
        runtime = Runtime(self.state, project=self.root)
        note = "🎼" * 4096
        tid = runtime.persist(note, profile="faster")["task_id"]
        runtime.checkpoint(tid, note)
        for job_id in range(1, 4):
            runtime.delegate(tid, "Review")
            lease = runtime.claim(tid, "agent")["lease"]
            runtime.finish(tid, job_id, lease, note)
            runtime.review(tid, job_id, 1, "reviewer", "Checked", accept=True)
        runtime.delegate(tid, "Combine", depends_on=[1, 2, 3])
        claim = self.call("claim", tid, "finalizer")
        self.assertEqual(claim["prerequisites"][0]["result"], note)
        self.assertTrue(claim["prerequisites"][1]["omitted"])
        self.assertLess(len(json.dumps(claim)), 512 * 1024)
        self.call("submit", tid, 4, "Done", stdin=json.dumps(claim))

    def test_abrupt_exit_after_claim_recovers_only_unfinished_work(self):
        # Freeze only the wall clock. All database, process and file operations are real.
        queue = Runtime(self.state, project=self.root, clock=lambda: 100.0)
        tid = queue.persist("Verify two files", profile="faster")["task_id"]
        (self.root / "a").write_text("{}")
        (self.root / "b").write_text("{}")
        queue.check(tid, "a", kind="json")
        queue.check(tid, "b", kind="json", depends_on=[1])
        queue.checkpoint(tid, "Prepared manifests")
        child = """
import os
import sys
from agent_extensions.runtime import Runtime, _runner

def check_or_exit(root, claim, guard):
    if claim["job_id"] == 2:
        os._exit(72)
    return original(root, claim, guard)

original = _runner.inspect_file
_runner.inspect_file = check_or_exit
Runtime(sys.argv[1], clock=lambda: 100.0).run(sys.argv[2])
"""
        result = subprocess.run(
            [sys.executable, "-P", "-c", child, str(self.state), tid],
            cwd=self.root, env=self.env, text=True, capture_output=True, timeout=15, check=False,
        )
        self.assertEqual(result.returncode, 72, result.stderr)
        before = queue.status(tid)
        self.assertEqual([j["state"] for j in before["jobs"]], ["accepted", "running"])
        self.assertEqual(before["note"], "Prepared manifests")
        self.assertEqual(queue.run(tid)["checks"], [])
        restarted = Runtime(self.state, project=self.root, clock=lambda: 130.0)
        checks = restarted.run(tid)["checks"]
        self.assertEqual([(j["job_id"], j["attempt"]) for j in checks], [(2, 2)])
        self.assertTrue(restarted.status(tid, verify_files=True)["ready_to_close"])
        self.assertEqual([j["attempt"] for j in restarted.status(tid)["jobs"]], [1, 2])
