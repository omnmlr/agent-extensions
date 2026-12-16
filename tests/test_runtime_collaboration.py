"""One real local executable fixture, no provider requests or candidate execution."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import agent_extensions
from agent_extensions import briefing
from agent_extensions.memory import Memory
from agent_extensions.runtime import LostLease, Runtime, RuntimeProblem, _collaboration, _native_turn
from agent_extensions.runtime._collaboration import dispatch


_ORIGINAL = b"def invoice_total(amount, discount):\n    return amount\n"
_CHANGED = b"def invoice_total(amount, discount):\n    return amount - discount\n"
_WORKER = r'''
import json
import os
from pathlib import Path
import sys
import time

prompt = sys.stdin.read()
assert "Subtract the discount before returning the invoice total" in prompt
assert "current owner-selected requirement" in prompt
assert "QUEUE_PRIVATE_OBJECTIVE" not in prompt and "QUEUE_LABEL_PRIVATE" not in prompt
assert "MEMORY_OMITTED_MARKER" not in prompt and "ae_lease_" not in prompt
assert "OPENAI_API_KEY" not in os.environ
assert sys.argv[1] == "exec" and sys.argv[-1] == "-"
assert 'approval_policy="never"' in sys.argv
assert "sandbox_workspace_write.network_access=false" in sys.argv
assert "sandbox_workspace_write.writable_roots=[]" in sys.argv
assert "--trust" not in sys.argv and "resume" not in sys.argv
root = Path.cwd()
Path("fixture-launched").touch()
print(json.dumps({"type":"thread.started","thread_id":"12345678-1234-1234-1234-123456789abc"}), flush=True)
if Path("fixture-pause").exists():
    while True:
        time.sleep(0.025)
if Path("fixture-barrier").exists():
    while not Path("fixture-release").exists():
        time.sleep(0.025)
if not Path("fixture-nochange").exists():
    path = root / "totals.py"
    text = path.read_text()
    assert text == "def invoice_total(amount, discount):\n    return amount\n"
    path.write_text(text.replace("return amount", "return amount - discount"))
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"PRIVATE_RAW_OUTPUT"}}))
print(json.dumps({"type":"turn.completed","usage":{"input_tokens":12,"output_tokens":4}}))
'''


@unittest.skipUnless(sys.platform == "linux" and hasattr(os, "WNOWAIT")
                     and Path("/usr/bin/git").is_file() and " " not in sys.executable,
                     "linked Git worktrees and Linux native subprocess supervision required")
class CollaborationDispatchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.area = Path(tmp.name).resolve()
        self.parent = self.area / "coordinator"
        self.worker = self.area / "worker"
        self.peer = self.area / "other-worker"
        self.parent.mkdir()
        self.git(self.parent, "init", "-q")
        (self.parent / "totals.py").write_bytes(_ORIGINAL)
        self.git(self.parent, "add", "totals.py")
        self.git(self.parent, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qm", "Synthetic starting point")
        self.revision = self.git(self.parent, "rev-parse", "HEAD")
        self.git(self.parent, "worktree", "add", "-qb", "fixture-worker", str(self.worker))
        self.git(self.parent, "worktree", "add", "-qb", "fixture-other", str(self.peer))

        system = self.area / "empty-system"
        home = self.area / "isolated-home"
        for item in (system, home):
            item.mkdir()
        self.exe = self.area / "codex-fixture"
        self.exe.write_text(f"#!{sys.executable}\n" + _WORKER)
        self.exe.chmod(0o700)
        for patcher in (
            patch.object(_native_turn, "_SYSTEM_CODEX_ROOT", system),
            patch.dict(os.environ, {"HOME": str(home), "CODEX_HOME": str(home / "codex"),
                                    "OPENAI_API_KEY": "synthetic-key-not-for-child",
                                    "PATH": "/usr/bin:/bin"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.now = 100.0
        self.runtime = Runtime(self.area / "state", project=self.parent,
                               clock=lambda: self.now, lease_seconds=10)
        self.task, self.claim = self.assign("invoice-worker")
        source = self.area / "source.json"
        memory = Memory(self.area / "memory", "fixture")
        memory.export_handoff(source, objective="Subtract the discount before returning the invoice total",
                              remaining=["current owner-selected requirement", "MEMORY_OMITTED_MARKER"])
        plan = briefing.plan(source, project="fixture", recipient="codex",
                             selected=["objective", "remaining:1"])
        prepared = briefing.prepare(
            source, project="fixture", recipient="codex",
            selected=["objective", "remaining:1"], reviewed_digest=plan["brief_sha256"],
            reviewed_source_sha256=plan["source_sha256"], work_dir=self.area, allow_worktree=True,
        )
        self.brief = self.area / prepared["relative_path"]
        self.pin = prepared["brief_sha256"]

    @staticmethod
    def git(cwd, *args):
        return subprocess.run(
            ["/usr/bin/git", *args], cwd=cwd, capture_output=True, text=True, check=True, timeout=8,
            env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": os.devnull,
                 "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_COUNT": "1",
                 "GIT_CONFIG_KEY_0": "core.hooksPath", "GIT_CONFIG_VALUE_0": os.devnull},
        ).stdout.strip()

    def assign(self, worker):
        task = self.runtime.persist("QUEUE_PRIVATE_OBJECTIVE", profile="faster")["task_id"]
        self.runtime.delegate(task, "QUEUE_LABEL_PRIVATE", worker=worker)
        claim = self.runtime.claim(task, worker)
        self.assertTrue(claim["claimed"])
        return task, claim

    def launch(self, task=None, claim=None, **overrides):
        task = self.task if task is None else task
        claim = self.claim if claim is None else claim
        return dispatch(self.runtime, task, claim["job_id"], claim["lease"], **{
            "worker": claim["worker"], "worktree": self.worker, "expected_commit": self.revision,
            "executable": self.exe, "brief_file": self.brief, "brief_sha256": self.pin,
            "artifact": "totals.py", "max_seconds": 5, "allow_agent": True,
            "confirm_reviewed_readable_environment": True, **overrides,
        })

    def unchanged_peers(self):
        self.assertEqual((self.parent / "totals.py").read_bytes(), _ORIGINAL)
        self.assertEqual((self.peer / "totals.py").read_bytes(), _ORIGINAL)
        for tree in (self.parent, self.peer):
            self.assertFalse((tree / "fixture-launched").exists())

    def test_actual_worker_repairs_code_and_submits_for_distinct_review(self):
        with (
            patch.dict(os.environ, {"GIT_CONFIG_PARAMETERS": "not valid Git syntax",
                                    "GIT_DIR": "/not-the-fixture", "GIT_TRACE": "untrusted"}),
            patch.object(_collaboration.subprocess, "run", wraps=subprocess.run) as invocations,
        ):
            receipt = self.launch()
        self.assertEqual(invocations.call_count, 3)
        for call in invocations.call_args_list:
            argv = call.args[0]
            self.assertEqual(Path(argv[0]), Path("/usr/bin/git").resolve())
            self.assertEqual(argv[1:4], ["--no-lazy-fetch", "--no-replace-objects", "rev-parse"])
            self.assertEqual(call.kwargs["env"], {"LANG": "C", "GIT_CONFIG_NOSYSTEM": "1",
                                                "GIT_CONFIG_GLOBAL": os.devnull, "GIT_OPTIONAL_LOCKS": "0"})
        self.assertEqual((receipt["outcome"], receipt["submitted"], receipt["verified"]),
                         ("submitted", True, False))
        self.assertTrue((self.worker / "fixture-launched").exists())
        self.unchanged_peers()
        work = self.worker / "totals.py"
        self.assertEqual(work.read_bytes(), _CHANGED)  # Test owns exact expected bytes.
        reference = receipt["artifact"]
        self.assertEqual(reference["artifact_sha256"], sha256(_CHANGED).hexdigest())
        self.assertEqual(reference["prior_artifact_sha256"], sha256(_ORIGINAL).hexdigest())
        self.assertEqual(reference["base_commit"], self.revision)
        row, = self.runtime.status(self.task)["jobs"]
        self.assertEqual(row["state"], "submitted")
        self.assertEqual(json.loads(row["result"]), reference)
        encoded = json.dumps({"receipt": receipt, "events": self.runtime.events(self.task)})
        for private in (str(self.area), "PRIVATE_RAW_OUTPUT", "current owner-selected requirement",
                        self.claim["lease"], "MEMORY_OMITTED_MARKER"):
            self.assertNotIn(private, encoded)
        with self.assertRaisesRegex(RuntimeProblem, "cannot review"):
            self.runtime.review(self.task, 1, 1, "invoice-worker", "Inspected the bytes", accept=True)
        accepted = self.runtime.review(self.task, 1, 1, "independent-review",
                                       "Compared the isolated file to independent expected bytes", accept=True)
        self.assertEqual(accepted["state"], "accepted")

    def test_approval_exact_brief_assignee_and_linked_worktree_fail_before_execution(self):
        rogue = self.area / "not-registered"
        rogue.mkdir()
        (rogue / ".git").write_bytes((self.worker / ".git").read_bytes())
        for override in (
            {"allow_agent": False}, {"brief_sha256": "f" * 64},
            {"confirm_reviewed_readable_environment": False},
            {"worker": "other-worker"}, {"worktree": self.parent}, {"worktree": rogue},
            {"expected_commit": "f" * 40}, {"artifact": "../totals.py"},
        ):
            with self.subTest(override=override), self.assertRaises(RuntimeProblem):
                self.launch(**override)
        self.assertFalse((self.worker / "fixture-launched").exists())
        self.unchanged_peers()
        self.assertEqual(self.runtime.status(self.task)["jobs"][0]["state"], "running")

    def test_expired_lease_never_launches(self):
        self.now = self.claim["expires"]
        with self.assertRaises(LostLease):
            self.launch()
        self.assertFalse((self.worker / "fixture-launched").exists())

    def test_one_admission_per_attempt_even_in_another_worktree(self):
        (self.worker / "fixture-nochange").touch()
        first = self.launch()
        self.assertEqual(first["outcome"], "no_changed_artifact")
        self.assertFalse(first["submitted"])
        with self.assertRaisesRegex(RuntimeProblem, "already admitted"):
            self.launch(worktree=self.peer)
        self.unchanged_peers()
        self.assertEqual(self.runtime.status(self.task)["jobs"][0]["state"], "running")

    def test_active_turn_excludes_other_lease_in_same_workspace_and_honors_pause(self):
        (self.worker / "fixture-pause").touch()
        second_task, claim = self.assign("parallel-worker")
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.launch)
            marker = self.worker / "fixture-launched"
            until = time.monotonic() + 3
            while not marker.exists() and not future.done() and time.monotonic() < until:
                time.sleep(0.025)
            self.assertTrue(marker.exists())
            with self.assertRaisesRegex(RuntimeProblem, "owns this worktree"):
                self.launch(task=second_task, claim=claim)
            self.runtime.pause(self.task)
            result = future.result(timeout=4)
        self.assertEqual(result["outcome"], "interrupted")
        self.assertFalse(result["submitted"])
        self.assertEqual((self.worker / "totals.py").read_bytes(), _ORIGINAL)
        self.assertEqual(self.runtime.status(self.task)["jobs"][0]["state"], "queued")
        self.unchanged_peers()

    def test_two_distinct_workers_can_run_concurrently_in_separate_worktrees(self):
        self.runtime.delegate(self.task, "QUEUE_LABEL_PRIVATE", worker="second-worker")
        second = self.runtime.claim(self.task, "second-worker")
        self.assertTrue(second["claimed"])
        for tree in (self.worker, self.peer):
            (tree / "fixture-barrier").touch()
        with ThreadPoolExecutor(max_workers=2) as pool:
            work = [pool.submit(self.launch),
                    pool.submit(self.launch, claim=second, worktree=self.peer)]
            until = time.monotonic() + 3
            while (not all((tree / "fixture-launched").exists() for tree in (self.worker, self.peer))
                   and not any(f.done() for f in work) and time.monotonic() < until):
                time.sleep(0.025)
            for tree in (self.worker, self.peer):
                (tree / "fixture-release").touch()
                self.assertTrue((tree / "fixture-launched").exists())
            results = [f.result(timeout=5) for f in work]
        self.assertEqual([x["outcome"] for x in results], ["submitted", "submitted"])
        self.assertNotEqual(*[x["artifact"]["worktree_sha256"] for x in results])
        self.assertEqual((self.parent / "totals.py").read_bytes(), _ORIGINAL)
        self.assertEqual([r["state"] for r in self.runtime.status(self.task)["jobs"]],
                         ["submitted", "submitted"])

    def test_pause_just_before_submit_refuses_even_an_existing_artifact(self):
        finish = self.runtime.finish

        def revoke(*args):
            self.runtime.pause(self.task)
            return finish(*args)

        with patch.object(self.runtime, "finish", side_effect=revoke) as called:
            receipt = self.launch()
        called.assert_called_once()
        self.assertEqual(receipt["outcome"], "interrupted")
        self.assertFalse(receipt["submitted"])
        self.assertNotIn("artifact", receipt)
        self.assertEqual((self.worker / "totals.py").read_bytes(), _CHANGED)
        self.assertEqual(self.runtime.status(self.task)["jobs"][0]["state"], "queued")
        self.unchanged_peers()

    def test_public_cli_submits_only_after_exact_opt_in_and_stdin_claim(self):
        # Point only the subprocess's test system-config root at a fixture.
        # Production's CLI exposes no switch or environment configuration for it.
        code = (
            "from pathlib import Path; import sys;"
            "from agent_extensions.runtime import _native_turn;"
            "_native_turn._SYSTEM_CODEX_ROOT = Path(sys.argv.pop(1));"
            "from agent_extensions.__main__ import main; raise SystemExit(main())"
        )
        base = [sys.executable, "-B", "-c", code, str(self.area / "empty-system"),
                "--state-dir", str(self.area / "state"), "runtime"]

        def call(*args, pipe=""):
            modules = Path(agent_extensions.__file__).resolve().parents[1]
            return subprocess.run(base + list(args), cwd=self.parent, input=pipe,
                                  env={**os.environ, "PYTHONPATH": str(modules)},
                                  capture_output=True, text=True, timeout=9)

        opened = call("persist", "QUEUE_PRIVATE_OBJECTIVE", "--profile", "faster")
        self.assertEqual(opened.returncode, 0, opened.stderr)
        tid = json.loads(opened.stdout)["task_id"]
        self.assertEqual(call("delegate", tid, "QUEUE_LABEL_PRIVATE", "--worker",
                              "cli-worker").returncode, 0)
        claim = call("claim", tid, "cli-worker")
        self.assertEqual(claim.returncode, 0, claim.stderr)
        lease = json.loads(claim.stdout)["lease"]
        args = (
            "dispatch", tid, "1", "--worker", "cli-worker", "--worktree", str(self.worker),
            "--expect-commit", self.revision, "--codex", str(self.exe), "--brief-file",
            str(self.brief), "--brief-sha256", self.pin, "--artifact", "totals.py",
            "--max-seconds", "5",
        )
        data_approval = "--confirm-reviewed-readable-environment"
        for flags, pipe in [
            ((), claim.stdout), (("--allow-agen", data_approval), claim.stdout),
            (("--allow-agent",), claim.stdout),
            (("--allow-agent", "--confirm-reviewed-readable"), claim.stdout),
            (("--allow-agent", data_approval), "not an active lease"),
        ]:
            failed = call(*args, *flags, pipe=pipe)
            self.assertEqual(failed.returncode, 2, failed.stdout + failed.stderr)
            self.assertNotIn(lease, failed.stdout + failed.stderr)
            self.assertFalse((self.worker / "fixture-launched").exists())

        run = call(*args, "--allow-agent", data_approval, pipe=claim.stdout)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotIn(lease, run.stdout + run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual((report["outcome"], report["verified"]), ("submitted", False))
        self.assertEqual(report["artifact"]["artifact_sha256"], sha256(_CHANGED).hexdigest())
        self.assertEqual((self.worker / "totals.py").read_bytes(), _CHANGED)
        self.unchanged_peers()
        status = call("status", tid)
        self.assertEqual(json.loads(status.stdout)["jobs"][0]["state"], "submitted")
        review = call("review", tid, "1", "1", "operator-review",
                      "Independent expected fixture bytes matched", "--accept")
        self.assertEqual(review.returncode, 0, review.stderr)
        self.assertEqual(json.loads(review.stdout)["state"], "accepted")

    def test_reschedule_defers_future_admission_not_the_active_assignment(self):
        (self.worker / "fixture-barrier").touch()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.launch)
            self.wait_for_launch(self.worker, future)
            self.runtime.schedule(self.task, after=120)
            (self.worker / "fixture-release").touch()
            result = future.result(timeout=5)
        self.assertEqual(result["outcome"], "submitted")
        self.assertEqual(self.runtime.status(self.task)["due"], self.now + 120)
        self.assertEqual(self.runtime.status(self.task)["jobs"][0]["state"], "submitted")

    def test_stop_and_expiry_interrupt_active_worker_without_submission(self):
        cases = [(self.worker, "stop"), (self.peer, "expiry")]
        for worktree, action in cases:
            with self.subTest(action=action):
                tid, claim = self.assign("other-" + action)
                (worktree / "fixture-barrier").touch()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(self.launch, task=tid, claim=claim, worktree=worktree)
                    self.wait_for_launch(worktree, future)
                    if action == "stop":
                        self.runtime.stop(tid)
                    else:
                        self.now = claim["expires"]
                    result = future.result(timeout=5)
                self.assertEqual(result["outcome"], "interrupted")
                self.assertFalse(result["submitted"])
                self.assertEqual(self.runtime.status(tid)["jobs"][0]["state"],
                                 "cancelled" if action == "stop" else "expired")
                self.assertEqual((worktree / "totals.py").read_bytes(), _ORIGINAL)

    def wait_for_launch(self, worktree, future):
        marker = worktree / "fixture-launched"
        until = time.monotonic() + 3
        while not marker.exists() and not future.done() and time.monotonic() < until:
            time.sleep(0.025)
        self.assertTrue(marker.exists())
