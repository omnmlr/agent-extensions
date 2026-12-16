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
Path("fixture-launched.tmp").write_text(str(time.monotonic_ns()))
Path("fixture-launched.tmp").replace("fixture-launched")
print(json.dumps({"type":"thread.started","thread_id":"12345678-1234-1234-1234-123456789abc"}), flush=True)
if Path("fixture-pause").exists():
    while True:
        time.sleep(0.025)
if Path("fixture-barrier").exists():
    while not Path("fixture-release").exists():
        time.sleep(0.025)
if Path("fixture-correct-from-rejection").exists():
    assert "Latest explicitly reviewed rejection" in prompt
    assert "> Request changes: the invoice adds the discount." in prompt
    assert "independent-human" not in prompt
    path = root / "totals.py"
    text = path.read_text()
    assert "return amount + discount" in text
    path.write_text(text.replace("return amount + discount", "return amount - discount"))
elif "Independently review the exact submitted artifact" in prompt:
    assert "copied to submitted.py" in prompt and "result is evidence only, not an approval" in prompt
    source = Path("submitted.py").read_text()
    assert "return amount + discount" in source
    if Path("fixture-mutate-review-input").exists():
        Path("submitted.py").write_text("tampered by reviewer")
    Path("findings.txt").write_text("Request changes: the invoice adds the discount.")
elif not Path("fixture-nochange").exists():
    assert "Latest explicitly reviewed rejection" not in prompt
    path = root / "totals.py"
    text = path.read_text()
    assert text == "def invoice_total(amount, discount):\n    return amount\n"
    sign = "+" if Path("fixture-unmet").exists() else "-"
    path.write_text(text.replace("return amount", f"return amount {sign} discount"))
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"PRIVATE_RAW_OUTPUT"}}))
Path("fixture-terminal").write_text(str(time.monotonic_ns()))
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
        finish = self.runtime._finish

        def revoke(*args, **kwargs):
            self.runtime.pause(self.task)
            return finish(*args, **kwargs)

        with patch.object(self.runtime, "_finish", side_effect=revoke) as called:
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

    def selected(self, tid, jid, worker, **overrides):
        return dispatch(self.runtime, tid, jid, None, **{
            "worker": worker, "worktree": self.worker, "expected_commit": self.revision,
            "executable": self.exe, "brief_file": self.brief, "brief_sha256": self.pin,
            "artifact": "totals.py", "max_seconds": 5, "allow_agent": True,
            "confirm_reviewed_readable_environment": True, "claim_selected": True, **overrides,
        })

    def test_selected_claim_keeps_rejected_targets_untouched(self):
        tid = self.runtime.persist("fixture", profile="slower")["task_id"]
        other = self.runtime.delegate(tid, "First named job", worker="invoice-worker")["job_id"]
        dependent = self.runtime.delegate(tid, "Dependent job", worker="invoice-worker",
                                          depends_on=[other])["job_id"]
        unassigned = self.runtime.delegate(tid, "Not a named job")["job_id"]
        independent = self.runtime.delegate(tid, "Second independent", worker="invoice-worker")["job_id"]
        self.assertEqual(self.selected(tid, independent, "wrong-worker")["claim_reason"], "not_named_assignment")
        self.assertEqual(self.selected(tid, unassigned, "invoice-worker")["claim_reason"], "not_named_assignment")
        self.assertEqual(self.selected(tid, dependent, "invoice-worker")["claim_reason"],
                         "prerequisite_unaccepted")
        for tweak in ({"brief_sha256": "0" * 64}, {"expected_commit": "0" * 40},
                      {"confirm_reviewed_readable_environment": False}, {"allow_agent": False}):
            with self.assertRaises(RuntimeProblem):
                self.selected(tid, independent, "invoice-worker", **tweak)
        self.assertFalse((self.worker / "fixture-launched").exists())
        self.assertFalse(any(e["event"] == "claimed" for e in self.runtime.events(tid)["events"]))
        self.runtime.schedule(tid, after=2)
        self.assertEqual(self.selected(tid, independent, "invoice-worker")["claim_reason"], "scheduled")
        self.now += 3
        prior = self.runtime.claim(tid, "invoice-worker")
        self.assertEqual(prior["job_id"], other)
        self.assertEqual(self.selected(tid, independent, "invoice-worker")["claim_reason"], "capacity")
        self.now += 12
        self.assertEqual(self.selected(tid, other, "invoice-worker")["claim_reason"], "not_queued")
        receipt = self.selected(tid, independent, "invoice-worker")
        self.assertTrue(receipt["submitted"])
        self.assertEqual(receipt["job_id"], independent)
        self.assertNotIn("ae_lease_", json.dumps(receipt))

    def test_selected_claim_cannot_survive_pause_and_resume_during_preflight(self):
        tid = self.runtime.persist("fixture")["task_id"]
        jid = self.runtime.delegate(tid, "exact job", worker="invoice-worker")["job_id"]
        from agent_extensions.runtime import _collaboration
        existing = _collaboration._read_brief
        def changed(*args):
            result = existing(*args)
            self.runtime.pause(tid)
            self.runtime.resume(tid)
            return result
        with patch.object(_collaboration, "_read_brief", side_effect=changed):
            result = self.selected(tid, jid, "invoice-worker")
        self.assertEqual(result["claim_reason"], "task_changed")
        self.assertEqual(self.runtime.status(tid)["jobs"][0]["state"], "queued")
        self.assertFalse((self.worker / "fixture-launched").exists())

    def public_selected_dispatch(self, tid, jid, worker, tree, *, extra=(), artifact="totals.py"):
        code = (
            "from pathlib import Path; import sys;"
            "from agent_extensions.runtime import _native_turn;"
            "_native_turn._SYSTEM_CODEX_ROOT = Path(sys.argv.pop(1));"
            "from agent_extensions.__main__ import main; raise SystemExit(main())"
        )
        base = [sys.executable, "-B", "-c", code, str(self.area / "empty-system"),
                "--state-dir", str(self.area / "state"), "runtime"]
        env = {**os.environ, "PYTHONPATH": str(Path(agent_extensions.__file__).resolve().parents[1])}

        return subprocess.run(base + [
            "dispatch", tid, str(jid), "--worker", worker, "--worktree", str(tree),
            "--expect-commit", self.revision, "--codex", str(self.exe), "--brief-file",
            str(self.brief), "--brief-sha256", self.pin, "--artifact", artifact,
            "--max-seconds", "5", "--allow-agent", "--confirm-reviewed-readable-environment",
            "--claim-selected", *extra,
        ], input="NOT A LEASE; selected mode does not read this", cwd=self.parent,
            env=env, capture_output=True, text=True, timeout=9)

    def test_public_exact_claim_dispatches_two_selected_jobs_and_review_stays_separate(self):
        tid = self.runtime.persist("fixture", profile="faster")["task_id"]
        skipped = self.runtime.delegate(tid, "Earlier matching job", worker="invoice-worker")["job_id"]
        jobs = [self.runtime.delegate(tid, "Selected job", worker=name)["job_id"]
                for name in ("invoice-worker", "second-worker")]
        for tree in (self.worker, self.peer):
            (tree / "fixture-barrier").touch()
        with ThreadPoolExecutor(max_workers=2) as pool:
            workers = [pool.submit(self.public_selected_dispatch, tid, jid, worker, tree)
                       for jid, worker, tree in zip(jobs, ("invoice-worker", "second-worker"),
                                                    (self.worker, self.peer))]
            until = time.monotonic() + 4
            while (not all((tree / "fixture-launched").exists() for tree in (self.worker, self.peer))
                   and not any(f.done() for f in workers) and time.monotonic() < until):
                time.sleep(.025)
            overlap = all((tree / "fixture-launched").exists() for tree in (self.worker, self.peer))
            for tree in (self.worker, self.peer):
                (tree / "fixture-release").touch()
            outputs = [f.result(timeout=6) for f in workers]
        self.assertTrue(overlap, [(p.stdout, p.stderr) for p in outputs])
        results = []
        for jid, output in zip(jobs, outputs):
            self.assertEqual(output.returncode, 0, output.stdout + output.stderr)
            self.assertNotIn("ae_lease_", output.stdout + output.stderr)
            receipt = json.loads(output.stdout)
            self.assertEqual((receipt["job_id"], receipt["attempt"]), (jid, 1))
            self.assertTrue(receipt["submitted"])
            self.assertFalse(receipt["verified"])
            results.append(receipt)
        self.assertEqual([j["state"] for j in self.runtime.status(tid)["jobs"]],
                         ["queued", "submitted", "submitted"])
        self.assertEqual([j["job_id"] for j in self.runtime.status(tid)["jobs"]],
                         [skipped, *jobs])
        self.assertNotEqual(*[r["artifact"]["worktree_sha256"] for r in results])
        self.assertEqual((self.parent / "totals.py").read_bytes(), _ORIGINAL)
        for jid, tree, result in zip(jobs, (self.worker, self.peer), results):
            expected = sha256((tree / "totals.py").read_bytes()).hexdigest()
            self.assertEqual(result["artifact"]["artifact_sha256"], expected)
            review = self.runtime.review(tid, jid, 1, "fixture-reviewer",
                                         "Independent checkout and byte comparison passed", accept=True)
            self.assertEqual(review["state"], "accepted")

    def _submitted_review_fixture(self):
        (self.worker / "fixture-unmet").touch()
        first = self.launch()
        self.assertTrue(first["submitted"])
        self.assertFalse(first["verified"])
        digest = first["artifact"]["artifact_sha256"]
        source_id = self.claim["job_id"]
        epoch = self.runtime.status(self.task)["epoch"]
        return source_id, digest, ("--review-submission", f"{source_id}:1:{digest}",
                                   "--review-input", "submitted.py", "--review-epoch", str(epoch))

    def _review_dispatch(self, review_id, extra, *, tree=None, name="review-worker"):
        proc = self.public_selected_dispatch(self.task, review_id, name, tree or self.peer,
                                             extra=extra, artifact="findings.txt")
        return proc, json.loads(proc.stdout)

    def test_review_dispatch_finds_defect_but_cannot_accept_source(self):
        source_id, digest, extra = self._submitted_review_fixture()
        exact = (self.worker / "totals.py").read_bytes()
        (self.peer / "submitted.py").write_bytes(exact)
        depends = self.runtime.delegate(self.task, "Ordinary dependent", worker="review-worker",
                                        depends_on=(source_id,))["job_id"]
        p, r = self._review_dispatch(depends, extra)
        self.assertEqual((p.returncode, r["claim_reason"]), (2, "prerequisite_unaccepted"))
        self.assertFalse((self.peer / "fixture-launched").exists())
        review_id = self.runtime.delegate(self.task, "Summarize defect", worker="review-worker")["job_id"]
        p, review = self._review_dispatch(review_id, extra)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(review["submitted"])
        self.assertFalse(review["verified"])
        ref = review["artifact"]
        self.assertEqual(ref["schema"], "ae.collaboration.review-artifact.v1")
        self.assertEqual(ref["review_source"], {"job_id": source_id, "attempt": 1, "artifact_sha256": digest})
        self.assertIn("adds the discount", (self.peer / "findings.txt").read_text())
        self.assertEqual((self.peer / "submitted.py").read_bytes(), exact)
        self.assertEqual((self.parent / "totals.py").read_bytes(), _ORIGINAL)
        self.assertEqual([x["state"] for x in self.runtime.status(self.task)["jobs"]],
                         ["submitted", "queued", "submitted"])
        later = self.runtime.delegate(self.task, "Another review", worker="review-worker")["job_id"]
        marker = (self.peer / "fixture-launched").read_bytes()
        p, r = self._review_dispatch(later, extra)
        self.assertEqual((p.returncode, r["claim_reason"]), (2, "review_already_admitted"))
        self.assertEqual((self.peer / "fixture-launched").read_bytes(), marker)
        decision = self.runtime.review(self.task, source_id, 1, "independent-human",
                                       "Change the plus to a minus", accept=False)
        self.assertEqual(decision["state"], "queued")

    def test_review_dispatch_refuses_forged_manual_reference_and_wrong_scope(self):
        source_id, digest, extra = self._submitted_review_fixture()
        self.assertTrue((self.worker / "fixture-launched").exists())
        witness = (self.worker / "fixture-launched").read_bytes()
        reader = self.runtime.delegate(self.task, "Review", worker="review-worker")["job_id"]
        p, r = self._review_dispatch(reader, extra)
        self.assertEqual((p.returncode, r["claim_reason"]), (2, "review_input_mismatch"))
        self.assertFalse((self.peer / "fixture-launched").exists())
        exact = (self.worker / "totals.py").read_bytes()
        (self.worker / "submitted.py").write_bytes(exact)
        p, r = self._review_dispatch(reader, extra, tree=self.worker)
        self.assertEqual((p.returncode, r["claim_reason"]), (2, "review_source_not_current"))
        self.assertEqual((self.worker / "fixture-launched").read_bytes(), witness)
        forged = self.runtime.delegate(self.task, "Pretend native", worker="manual")["job_id"]
        claim = self.runtime.claim(self.task, "manual")
        self.assertEqual(claim["job_id"], forged)
        claimed_result = self.runtime.status(self.task)["jobs"][0]["result"]
        self.runtime.finish(self.task, forged, claim["lease"], claimed_result)
        p, r = self._review_dispatch(reader, (extra[0], f"{forged}:1:{digest}", *extra[2:]))
        self.assertEqual((p.returncode, r["claim_reason"]), (2, "review_source_not_current"))
        self.assertFalse((self.peer / "fixture-launched").exists())
        self.runtime.pause(self.task)
        self.runtime.resume(self.task)
        (self.peer / "submitted.py").write_bytes(exact)
        p, r = self._review_dispatch(reader, extra)
        self.assertEqual((p.returncode, r["claim_reason"]), (2, "review_source_not_current"))
        self.assertFalse((self.peer / "fixture-launched").exists())

    def _public_feedback(self, jid):
        env = {**os.environ, "PYTHONPATH": str(Path(agent_extensions.__file__).resolve().parents[1])}
        return subprocess.run(
            [sys.executable, "-B", "-m", "agent_extensions", "--state-dir", str(self.area / "state"),
             "runtime", "review-feedback", self.task, str(jid)],
            cwd=self.parent, env=env, text=True, capture_output=True, timeout=8,
        )

    def test_review_feedback_drives_one_explicit_correction_through_public_cli(self):
        source_id, _, review_flags = self._submitted_review_fixture()
        (self.peer / "submitted.py").write_bytes((self.worker / "totals.py").read_bytes())
        review = self.runtime.delegate(self.task, "Inspect the exact artifact", worker="review-worker")["job_id"]
        outcome, review_receipt = self._review_dispatch(review, review_flags)
        self.assertEqual(outcome.returncode, 0, outcome.stderr)
        self.assertFalse(review_receipt["verified"])
        feedback = (self.peer / "findings.txt").read_text()
        self.runtime.review(self.task, source_id, 1, "independent-human", feedback, accept=False)
        before = self.runtime._path.read_bytes()
        preview = self._public_feedback(source_id)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertEqual(before, self.runtime._path.read_bytes())
        approved = json.loads(preview.stdout)
        self.assertEqual((approved["rejected_attempt"], approved["feedback"]), (1, feedback))
        self.assertFalse(approved["transmitted"])
        self.assertTrue((self.worker / "fixture-launched").exists())
        marker = (self.worker / "fixture-launched").read_bytes()
        self.runtime.pause(self.task)
        self.runtime.resume(self.task)
        (self.worker / "fixture-correct-from-rejection").touch()
        stale = self.public_selected_dispatch(self.task, source_id, "invoice-worker", self.worker,
                                              extra=("--feedback-sha256", approved["feedback_sha256"]))
        self.assertEqual(stale.returncode, 2, stale.stdout + stale.stderr)
        self.assertEqual(json.loads(stale.stdout)["claim_reason"], "feedback_not_current")
        self.assertEqual((self.worker / "fixture-launched").read_bytes(), marker)
        new = self._public_feedback(source_id)
        self.assertEqual(new.returncode, 0, new.stderr)
        current = json.loads(new.stdout)
        self.assertNotEqual(current["feedback_sha256"], approved["feedback_sha256"])
        corrected = self.public_selected_dispatch(self.task, source_id, "invoice-worker", self.worker,
                                                  extra=("--feedback-sha256", current["feedback_sha256"]))
        self.assertEqual(corrected.returncode, 0, corrected.stdout + corrected.stderr)
        self.assertNotIn(feedback, corrected.stdout)
        receipt = json.loads(corrected.stdout)
        self.assertEqual((receipt["attempt"], receipt["submitted"], receipt["verified"]), (2, True, False))
        self.assertEqual((self.worker / "totals.py").read_bytes(), _CHANGED)
        decision = self.runtime.review(self.task, source_id, 2, "independent-human",
                                       "Verified the corrected subtraction", accept=True)
        self.assertEqual(decision["state"], "accepted")

    def test_review_feedback_is_rechecked_before_claim_after_brief_validation(self):
        source_id, _, _ = self._submitted_review_fixture()
        self.runtime.review(self.task, source_id, 1, "independent-human",
                            "Request changes: the invoice adds the discount.", accept=False)
        preview = self._public_feedback(source_id)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        pin = json.loads(preview.stdout)["feedback_sha256"]
        ordinary = _collaboration._read_brief
        prior = (self.worker / "fixture-launched").read_bytes()

        def move_lease(*args):
            validated = ordinary(*args)
            claimant = self.runtime.claim(self.task, "invoice-worker")
            self.assertEqual(claimant["job_id"], source_id)
            self.now += 11
            self.runtime.recover(self.task)
            return validated

        with patch.object(_collaboration, "_read_brief", side_effect=move_lease):
            receipt = dispatch(self.runtime, self.task, source_id, None, worker="invoice-worker",
                               worktree=self.worker, expected_commit=self.revision, executable=self.exe,
                               brief_file=self.brief, brief_sha256=self.pin, artifact="totals.py",
                               max_seconds=5, allow_agent=True, confirm_reviewed_readable_environment=True,
                               claim_selected=True, feedback_pins=(pin,))
        self.assertEqual(receipt["claim_reason"], "feedback_not_current")
        self.assertEqual((self.worker / "fixture-launched").read_bytes(), prior)

    def test_review_feedback_pin_cannot_survive_intervening_claim_and_recovery(self):
        source_id, _, _ = self._submitted_review_fixture()
        self.runtime.review(self.task, source_id, 1, "independent-human",
                            "Request changes: the invoice adds the discount.", accept=False)
        approval = self._public_feedback(source_id)
        self.assertEqual(approval.returncode, 0, approval.stderr)
        pin = json.loads(approval.stdout)["feedback_sha256"]
        claim = self.runtime.claim(self.task, "invoice-worker")
        self.assertEqual(claim["job_id"], source_id)
        self.now += 11
        self.runtime.recover(self.task)
        self.assertEqual(self.runtime.status(self.task)["jobs"][0]["state"], "queued")
        again = self._public_feedback(source_id)
        self.assertEqual(again.returncode, 2, again.stdout + again.stderr)
        prior = (self.worker / "fixture-launched").read_bytes()
        refused = self.public_selected_dispatch(self.task, source_id, "invoice-worker", self.worker,
                                                extra=("--feedback-sha256", pin))
        self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
        self.assertEqual(json.loads(refused.stdout)["claim_reason"], "feedback_not_current")
        self.assertEqual((self.worker / "fixture-launched").read_bytes(), prior)

    def test_review_dispatch_rejects_output_if_selected_copy_changed(self):
        _, _, extra = self._submitted_review_fixture()
        (self.peer / "submitted.py").write_bytes((self.worker / "totals.py").read_bytes())
        (self.peer / "fixture-mutate-review-input").touch()
        review_id = self.runtime.delegate(self.task, "Review", worker="review-worker")["job_id"]
        proc, receipt = self._review_dispatch(review_id, extra)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertTrue((self.peer / "findings.txt").is_file())
        self.assertEqual(receipt["outcome"], "review_input_changed")
        self.assertFalse(receipt["submitted"])
        rows = self.runtime.status(self.task)["jobs"]
        self.assertEqual(rows[0]["state"], "submitted")
        self.assertIsNone(rows[1]["result"])

    def test_review_source_is_rechecked_inside_final_submission_transaction(self):
        source_id, digest, _ = self._submitted_review_fixture()
        (self.peer / "submitted.py").write_bytes((self.worker / "totals.py").read_bytes())
        review_id = self.runtime.delegate(self.task, "Review", worker="review-worker")["job_id"]
        epoch = self.runtime.status(self.task)["epoch"]
        finish = self.runtime._finish

        def change_source(*args, **kwargs):
            self.runtime.review(self.task, source_id, 1, "other-human", "Requeue", accept=False)
            return finish(*args, **kwargs)

        with patch.object(self.runtime, "_finish", side_effect=change_source) as called:
            result = dispatch(self.runtime, self.task, review_id, None,
                              worker="review-worker", worktree=self.peer, expected_commit=self.revision,
                              executable=self.exe, brief_file=self.brief, brief_sha256=self.pin,
                              artifact="findings.txt", max_seconds=5, allow_agent=True,
                              confirm_reviewed_readable_environment=True, claim_selected=True,
                              review_targets=(f"{source_id}:1:{digest}",), review_inputs=("submitted.py",),
                              review_epochs=(epoch,))
        called.assert_called_once()
        self.assertTrue((self.peer / "findings.txt").is_file())
        self.assertEqual(result["outcome"], "interrupted")
        self.assertFalse(result["submitted"])
        current = self.runtime.status(self.task)["jobs"]
        self.assertEqual(current[0]["state"], "queued")
        self.assertIsNone(current[1]["result"])

    def test_review_dispatch_does_not_submit_after_source_is_accepted_mid_turn(self):
        source_id, _, extra = self._submitted_review_fixture()
        (self.peer / "submitted.py").write_bytes((self.worker / "totals.py").read_bytes())
        (self.peer / "fixture-barrier").touch()
        review_id = self.runtime.delegate(self.task, "Review", worker="review-worker")["job_id"]
        with ThreadPoolExecutor(max_workers=1) as pool:
            in_flight = pool.submit(self._review_dispatch, review_id, extra)
            until = time.monotonic() + 4
            try:
                while not (self.peer / "fixture-launched").exists() and not in_flight.done() \
                        and time.monotonic() < until:
                    time.sleep(.025)
                self.assertTrue((self.peer / "fixture-launched").is_file())
                self.runtime.review(self.task, source_id, 1, "other-human",
                                    "Human made a separate decision", accept=True)
            finally:
                (self.peer / "fixture-release").touch()
            proc, receipt = in_flight.result(timeout=6)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertFalse(receipt["submitted"])
        self.assertEqual(receipt["outcome"], "interrupted")
        rows = self.runtime.status(self.task)["jobs"]
        self.assertEqual(rows[0]["state"], "accepted")
        self.assertIsNone(rows[1]["result"])

    def test_public_dispatch_profiles_change_observed_worker_overlap(self):
        trees = self.worker, self.peer
        names = "invoice-worker", "second-worker"
        for profile in ("faster", "normal", "slower"):
            with self.subTest(profile=profile):
                for tree in trees:
                    self.git(tree, "checkout", "--", "totals.py")
                    for mark in ("fixture-launched", "fixture-release", "fixture-terminal"):
                        (tree / mark).unlink(missing_ok=True)
                    (tree / "fixture-barrier").touch()
                tid = self.runtime.persist("fixture", profile=profile)["task_id"]
                jids = [self.runtime.delegate(tid, "Selected job", worker=name)["job_id"]
                        for name in names]

                def launch(index):
                    return self.public_selected_dispatch(tid, jids[index], names[index], trees[index])

                with ThreadPoolExecutor(max_workers=2) as pool:
                    first = pool.submit(launch, 0)
                    try:
                        self.wait_for_launch(trees[0], first)
                        first_start = int((trees[0] / "fixture-launched").read_text())
                        if profile == "slower":
                            refused = launch(1)
                            self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
                            self.assertEqual(json.loads(refused.stdout)["claim_reason"], "capacity")
                            self.assertFalse((trees[1] / "fixture-launched").exists())
                            self.assertEqual(self.runtime.status(tid)["jobs"][1]["state"], "queued")
                            (trees[0] / "fixture-release").touch()
                            first.result(timeout=6)
                            # Wait from the later launch observation rather than
                            # approximating the earlier claim or relying on sleep precision.
                            while time.monotonic_ns() < first_start + 2_000_000_000:
                                time.sleep(.02)
                        elif profile == "normal":
                            while time.monotonic_ns() < first_start + 250_000_000:
                                time.sleep(.01)
                        second = pool.submit(launch, 1)
                        self.wait_for_launch(trees[1], second)
                    finally:
                        for tree in trees:
                            (tree / "fixture-release").touch()
                    outputs = [f.result(timeout=6) for f in (first, second)]
                starts = [int((tree / "fixture-launched").read_text()) for tree in trees]
                ends = [int((tree / "fixture-terminal").read_text()) for tree in trees]
                self.assertLess(starts[0], starts[1])
                if profile == "slower":
                    self.assertLess(ends[0], starts[1])
                else:
                    self.assertLess(starts[1], min(ends))
                self.assertEqual([j["state"] for j in self.runtime.status(tid)["jobs"]],
                                 ["submitted", "submitted"])
                for jid, tree, output in zip(jids, trees, outputs):
                    self.assertEqual(output.returncode, 0, output.stdout + output.stderr)
                    receipt = json.loads(output.stdout)
                    self.assertEqual((receipt["attempt"], receipt["verified"]), (1, False))
                    self.assertEqual(receipt["artifact"]["artifact_sha256"],
                                     sha256((tree / "totals.py").read_bytes()).hexdigest())
                    self.assertEqual(self.runtime.review(
                        tid, jid, 1, "fixture-reviewer", "Checked independently", accept=True,
                    )["state"], "accepted")
                self.assertEqual((self.parent / "totals.py").read_bytes(), _ORIGINAL)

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
