"""Linux supervisor lifecycle using detached synthetic executable fixtures."""

import hashlib
import json
import os
import sqlite3
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from agent_extensions.runtime import _native_background
from agent_extensions.runtime._queue import Runtime
from agent_extensions.runtime._store import StorageContention, transaction


_FIXTURE = """#!/usr/bin/env python3
import json, pathlib, sys, time
root = pathlib.Path.cwd()
sid = "12345678-1234-1234-1234-123456789abc"
resume = "resume" in sys.argv
if resume:
    assert sys.argv[-2] == sid
prompt = sys.stdin.read()
assert "Implement a filename normalizer" in prompt and "owner-acceptance.json" not in prompt
if resume and (root / "structured").exists() and not (root / "first-structured-pass").exists():
    assert "Rule correct-count: number_above_max" in prompt
with (root / "trace").open("a") as fp:
    fp.write(("resume" if resume else "start") + "\\n")
print(json.dumps({"type":"thread.started", "thread_id":sid}), flush=True)
if (root / "block").exists():
    time.sleep(30)
if (root / "provider-error").exists():
    print(json.dumps({"type":"turn.failed", "error":{"message":"synthetic quota"}}))
    raise SystemExit(1)
content = "incorrect\\n" if (root / "wrong-first").exists() and not resume else "normalized\\n"
(root / "output").write_text(content)
if (root / "structured").exists():
    (root / "result.json").write_text(json.dumps({"count": 2 if resume or (root / "first-structured-pass").exists() else 9000}))
print(json.dumps({"type":"turn.completed","usage":{"input_tokens":8,"output_tokens":4}}))
"""

_CHILD = """
import sys
from pathlib import Path
from agent_extensions.runtime import _native_background as bg, _native_turn as adapter
adapter._SYSTEM_CODEX_ROOT = Path(sys.argv.pop(1))
bg._installed_executable = lambda **kw: Path(sys.executable)
raise SystemExit(bg.main(sys.argv[1:]))
"""

_PARENT = """
import json, os, subprocess, sys
from pathlib import Path
from types import SimpleNamespace
from agent_extensions.runtime import _native_background as bg, _native_turn as adapter
from agent_extensions.runtime._queue import Runtime
from agent_extensions.runtime._store import StorageContention
system, state, project, child, packed = sys.argv[1:]
adapter._SYSTEM_CODEX_ROOT = Path(system)
bg._installed_executable = lambda **kw: Path(sys.executable)
runtime = Runtime(state, project=project)
def spawn(runtime, rid, env):
    env = dict(env)
    env["PYTHONPATH"] = os.environ["PYTHONPATH"]
    return subprocess.Popen([sys.executable, "-B", "-c", child, system, state, project, rid],
        env=env, cwd=project, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True, bufsize=0)
result = bg.launch(runtime, SimpleNamespace(**json.loads(packed)), spawn=spawn)
print(json.dumps(result))
raise SystemExit(result.get("exit_code", 0))
"""


@unittest.skipUnless(sys.platform == "linux" and hasattr(os, "WNOWAIT"), "Linux native supervisor")
class NativeBackgroundTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.project = root / "project"
        self.project.mkdir()
        (self.project / ".git").mkdir()
        self.state = root / "state"
        self.system = root / "system"
        self.system.mkdir()
        self.codex = root / "codex-fixture"
        self.codex.write_text(_FIXTURE)
        self.codex.chmod(0o700)
        home = root / "userhome"
        home.mkdir()
        self.env = {"HOME": str(home), "CODEX_HOME": str(root / "codex-home"),
                    "PATH": os.defpath, "LC_ALL": "C.UTF-8"}
        self.area = root
        self.runtime = Runtime(self.state, project=self.project)
        self.task = self.runtime.persist("Implement a filename normalizer", profile="faster")["task_id"]
        self.gate = self.runtime.check(self.task, "output", kind="sha256",
                                       expected=hashlib.sha256(b"normalized\n").hexdigest())["job_id"]
        self.addCleanup(self.ensure_stopped)

    def ensure_stopped(self):
        try:
            self.runtime.stop(self.task)
        except ValueError:
            pass

    def options(self):
        return SimpleNamespace(task_id=self.task, codex=str(self.codex), require_check=[self.gate],
                               receipt_id=uuid.uuid4().hex, max_turns=3, max_seconds=5)

    def result(self, options, *, confirmed=None):
        with patch.dict(os.environ, self.env, clear=True), patch(
            "agent_extensions.runtime._native_turn._SYSTEM_CODEX_ROOT", self.system,
        ):
            return _native_background._checked(self.runtime, options, confirmed=confirmed)

    def approve(self, options):
        options.confirm_plan = self.result(options)["plan_sha256"]

    def launch(self, options, *, child=_CHILD):
        env = dict(self.env, PYTHONPATH=str(Path(_native_background.__file__).resolve().parents[2]))
        p = subprocess.run(
            [sys.executable, "-B", "-c", _PARENT, str(self.system), str(self.state),
             str(self.project), child, json.dumps(vars(options))],
            env=env, cwd=self.project, stdin=subprocess.DEVNULL, capture_output=True, timeout=4, text=True,
        )
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        return json.loads(p.stdout)

    def public(self, *args):
        env = dict(self.env, PYTHONPATH=str(Path(_native_background.__file__).resolve().parents[2]))
        result = subprocess.run(
            [sys.executable, "-B", "-m", "agent_extensions", "--state-dir", str(self.state),
             "runtime", *args], env=env, cwd=self.project, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=5, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def observe(self, read, ready, *, max_seconds=7, clock=time.monotonic, sleep=time.sleep):
        # Only replay the read callback. The CLI correctly exposes typed
        # SQLite contention, including read-connection PRAGMA contention.
        until = clock() + max_seconds
        latest = None
        busy = 0
        while clock() < until:
            try:
                latest = read()
            except StorageContention:
                busy += 1
            else:
                if clock() < until and ready(latest):
                    return latest
            remaining = until - clock()
            if remaining > 0:
                sleep(min(.03, remaining))
        self.fail(f"supervisor observation timed out after {busy} busy reads: {latest}")

    def wait_for(self, options, phases):
        return self.observe(lambda: _native_background.receipt(self.runtime, options.receipt_id),
                            lambda result: result["phase"] in phases)

    def trace(self):
        return (self.project / "trace").read_text().splitlines()

    def structured_options(self, *, retain_sha=False):
        opts = self.options()
        if not retain_sha:
            opts.require_check = []
        opts.max_turns = 1
        path = self.area / "owner-acceptance.json"
        path.write_text(json.dumps({"schema": "ae.verify.v1", "checks": [
            {"id": "correct-count", "file": "result.json", "at": ["count"],
             "number_range": {"min": 2, "max": 2}},
        ]}))
        opts.acceptance_manifest = str(path)
        opts.acceptance_sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
        return opts, path

    def test_reviewed_deferred_start_waits_then_launches_once(self):
        due = self.runtime.schedule(self.task, after=3)["due"]
        opts = self.options()
        with self.assertRaisesRegex(ValueError, "scheduled for later"):
            self.result(opts)
        opts.defer_until_due = True
        review = self.result(opts)
        self.assertEqual(review["plan"]["schema"], "ae.native-background.v3")
        self.assertEqual(review["plan"]["due"], due)
        opts.confirm_plan = review["plan_sha256"]
        self.launch(opts)
        early = self.wait_for(opts, {"waiting"})
        self.assertEqual((early["recorded_phase"], early["native_children_started"]), ("issued", 0))
        self.assertEqual(early["proof_state"], "not_reusable")
        self.assertFalse((self.project / "trace").exists())
        with self.assertRaisesRegex(ValueError, "already used"):
            self.result(opts, confirmed=opts.confirm_plan)
        done = self.wait_for(opts, {"finished", "denied"})
        self.assertEqual(done["outcome"], "verified")
        self.assertEqual(done["native_children_started"], 1)
        self.assertEqual(done["approved_due_s"], due)
        self.assertGreaterEqual(time.time(), due)
        self.assertEqual(self.trace(), ["start"])

    def test_deferred_pause_resume_revokes_approved_wait(self):
        self.runtime.schedule(self.task, after=3)
        opts = self.options()
        opts.defer_until_due = True
        self.approve(opts)
        self.launch(opts)
        self.wait_for(opts, {"waiting"})
        self.runtime.pause(self.task)
        self.runtime.resume(self.task)
        done = self.wait_for(opts, {"finished", "denied"})
        self.assertEqual((done["phase"], done["native_children_started"]), ("denied", 0))
        self.assertFalse((self.project / "trace").exists())

    def test_deferred_profile_change_restored_between_polls_still_revokes(self):
        self.runtime.schedule(self.task, after=3)
        opts = self.options()
        opts.defer_until_due = True
        self.approve(opts)
        self.launch(opts)
        self.wait_for(opts, {"waiting"})
        self.runtime.profile(self.task, "normal")
        self.runtime.profile(self.task, "faster")
        done = self.wait_for(opts, {"finished", "denied"})
        self.assertEqual((done["phase"], done["native_children_started"]), ("denied", 0))
        self.assertFalse((self.project / "trace").exists())

    def test_deferred_refuses_first_native_launch_after_slow_preverification(self):
        child = _CHILD.replace("raise SystemExit", """
import time
from agent_extensions.runtime import _native
bg._DUE_GRACE = 0.5
real_inspect = _native.inspect_file
def slow_inspect(*args, **kwargs):
    time.sleep(0.8)
    return real_inspect(*args, **kwargs)
_native.inspect_file = slow_inspect
raise SystemExit""")
        self.runtime.schedule(self.task, after=3)
        opts = self.options()
        opts.defer_until_due = True
        self.approve(opts)
        self.launch(opts, child=child)
        done = self.wait_for(opts, {"finished", "denied"})
        self.assertEqual((done["phase"], done["outcome"], done["native_children_started"]),
                         ("finished", "interrupted", 0))
        self.assertFalse((self.project / "trace").exists())

    def test_deferred_structured_pin_rechecked_before_admission(self):
        self.runtime.schedule(self.task, after=3)
        opts, path = self.structured_options()
        opts.defer_until_due = True
        self.approve(opts)
        self.launch(opts)
        self.wait_for(opts, {"waiting"})
        path.write_bytes(path.read_bytes() + b"\n")
        done = self.wait_for(opts, {"finished", "denied"})
        self.assertEqual((done["phase"], done["native_children_started"]), ("denied", 0))
        self.assertFalse((self.project / "trace").exists())

    def test_deferred_uses_both_clocks_and_refuses_late_or_discontinuous_wake(self):
        issue = {"issued": 900.0, "expires_steady": 120.0}
        policy = _native_background._defer_remaining
        self.assertAlmostEqual(policy(issue, 903, (903, 102.9, 92.9)), 0.1)
        self.assertEqual(policy(issue, 903, (903, 103, 93)), 0)
        for clocks, armed in [
            ((901, 103, 93), None),  # wall rollback
            ((905, 103, 93), None),  # wall advance
            ((909, 109, 99), None),  # late wake
            ((903, 103, 92), (901, 101, 91)),  # suspend while armed
        ]:
            with self.subTest(clocks=clocks), self.assertRaises(ValueError):
                policy(issue, 903, clocks, armed)

    def test_detached_structured_correction_requires_new_proof_and_reuses_session(self):
        prior = self.result(self.options())["plan"]
        self.assertEqual(prior["schema"], "ae.native-background.v1")
        self.assertNotIn("structured_acceptance", prior)
        first, manifest_path = self.structured_options()
        (self.project / "structured").touch()
        preview = self.result(first)
        self.assertEqual(preview["plan"]["schema"], "ae.native-background.v2")
        self.assertEqual(preview["plan"]["gates"], [])
        self.assertEqual(preview["plan"]["structured_acceptance"],
                         {"manifest_path": str(manifest_path), "manifest_sha256": first.acceptance_sha256})
        first.confirm_plan = preview["plan_sha256"]
        self.launch(first)
        terminal = self.wait_for(first, {"finished", "denied"})
        self.assertEqual(terminal["outcome"], "turn_limit")
        self.assertEqual(terminal["native_children_started"], 1)
        self.assertEqual(terminal["current_artifact_verification"], "not_checked")
        self.assertNotIn(str(manifest_path), json.dumps(terminal))
        failed = self.public("agent-status", self.task)["last_native_receipt"]["acceptance"]
        self.assertEqual(failed["phase"], "after_completed_turn")
        self.assertEqual(failed["checks"], [
            {"id": "correct-count", "reason": "number_above_max", "verdict": "fail"},
        ])
        self.assertEqual(self.trace(), ["start"])

        with self.assertRaisesRegex(ValueError, "pinned native executable, profile and gates"):
            self.result(self.options())
        second, _ = self.structured_options()
        self.approve(second)
        self.launch(second)
        done = self.wait_for(second, {"finished", "denied"})
        self.assertEqual(done["outcome"], "verified")
        self.assertEqual(done["native_children_started"], 1)
        self.assertEqual(done["acceptance_manifest_sha256"], second.acceptance_sha256)
        self.assertEqual(done["current_artifact_verification"], "not_checked")
        self.assertEqual(self.trace(), ["start", "resume"])
        self.assertEqual(self.public("agent-status", self.task)["last_native_receipt"]["acceptance"]["verdict"],
                         "pass")
        self.assertEqual(self.wait_for(first, {"finished"})["outcome"], "turn_limit")

    def test_successful_manifest_cannot_replace_a_failed_sha_gate(self):
        opts, _ = self.structured_options(retain_sha=True)
        for marker in ("structured", "wrong-first", "first-structured-pass"):
            (self.project / marker).touch()
        self.approve(opts)
        self.launch(opts)
        terminal = self.wait_for(opts, {"finished", "denied"})
        self.assertEqual(terminal["outcome"], "turn_limit")
        native = self.public("agent-status", self.task)["last_native_receipt"]
        self.assertFalse(native["verified"])
        self.assertEqual(native["acceptance"]["verdict"], "pass")
        self.assertFalse(native["gates"][0]["passed"])
        self.assertEqual(self.trace(), ["start"])

    def test_structured_plan_rejects_substitution_at_start_and_before_child_admission(self):
        opts, path = self.structured_options(retain_sha=True)
        raw = path.read_bytes()
        self.approve(opts)
        derivative = self.area / "replacement.json"
        derivative.write_bytes(raw)
        original = opts.acceptance_manifest
        opts.acceptance_manifest = str(derivative)
        with self.assertRaisesRegex(ValueError, "plan changed"):
            self.result(opts, confirmed=opts.confirm_plan)
        with self.assertRaisesRegex(ValueError, "no matching"):
            _native_background.receipt(self.runtime, opts.receipt_id)
        opts.acceptance_manifest = original
        rid, proof, _ = self.result(opts, confirmed=opts.confirm_plan)
        with transaction(self.runtime._path) as db:
            db.execute("UPDATE native_background_requests SET supervisor_spawned=1 WHERE request_id=?", (rid,))
        path.write_bytes(raw + b"\n")
        with patch.dict(os.environ, self.env, clear=True), patch(
            "agent_extensions.runtime._native_turn._SYSTEM_CODEX_ROOT", self.system,
        ):
            self.assertEqual(_native_background.supervise(self.runtime, rid, proof), 2)
        declined = _native_background.receipt(self.runtime, rid)
        self.assertEqual(declined["phase"], "denied")
        self.assertEqual(declined["native_children_started"], 0)
        self.assertFalse((self.project / "trace").exists())

    def test_rejects_changed_binary_profile_or_budget_before_recording(self):
        for name in ("binary", "profile", "budget"):
            with self.subTest(name=name):
                opts = self.options()
                self.approve(opts)
                if name == "binary":
                    with self.codex.open("a") as fp:
                        fp.write("\n# changed by fixture\n")
                elif name == "profile":
                    self.runtime.profile(self.task, "normal")
                else:
                    opts.max_seconds += 1
                with self.assertRaisesRegex(ValueError, "plan changed"):
                    self.result(opts, confirmed=opts.confirm_plan)
                with self.assertRaisesRegex(ValueError, "no matching"):
                    _native_background.receipt(self.runtime, opts.receipt_id)
        self.assertFalse((self.project / "trace").exists())

    def test_detached_supervisor_survives_launcher_exit_and_resumes_exact_session(self):
        (self.project / "block").touch()
        first = self.options()
        self.approve(first)
        result = self.launch(first)  # Launcher exits before fixture is released.
        self.assertTrue(result["supervisor_spawn_observed"])
        self.observe(lambda: _native_background._native.status(self.runtime, self.task),
                     lambda status: status["native_session_saved"])
        self.assertEqual(self.trace(), ["start"])
        self.assertEqual(_native_background.receipt(self.runtime, first.receipt_id)["phase"], "admitted")
        self.public("pause", self.task)
        stopped = self.wait_for(first, {"finished"})
        self.assertEqual(stopped["outcome"], "interrupted")
        self.assertEqual(stopped["native_children_started"], 1)
        self.assertEqual(stopped["task_state"], "paused")
        # Approval only made eligible again. An already consumed receipt
        # cannot be reissued and resumption never silently launches anything.
        self.public("resume", self.task)
        with self.assertRaisesRegex(ValueError, "receipt ID already used"):
            self.result(first, confirmed=first.confirm_plan)
        self.assertEqual(self.trace(), ["start"])
        (self.project / "block").unlink()
        second = self.options()
        self.approve(second)
        self.launch(second)
        finished = self.wait_for(second, {"finished"})
        self.assertEqual(finished["outcome"], "verified")
        self.assertEqual(finished["native_children_started"], 1)
        self.assertEqual(self.trace(), ["start", "resume"])

    def test_provider_error_ends_job_without_another_turn_or_hidden_retry(self):
        (self.project / "provider-error").touch()
        opts = self.options()
        self.approve(opts)
        self.launch(opts)
        finished = self.wait_for(opts, {"finished"})
        self.assertEqual(finished["outcome"], "failed")
        self.assertEqual(finished["native_children_started"], 1)
        self.assertEqual(self.trace(), ["start"])

    def test_wrong_proof_cannot_consume_pending_receipt(self):
        opts = self.options()
        self.approve(opts)
        rid, proof, _ = self.result(opts, confirmed=opts.confirm_plan)
        self.assertEqual(_native_background.supervise(self.runtime, rid, b"0" * 32), 2)
        self.assertEqual(_native_background.receipt(self.runtime, rid)["phase"], "issued")
        self.assertEqual(_native_background.receipt(self.runtime, rid)["native_children_started"], 0)
        self.assertFalse((self.project / "trace").exists())
        self.assertNotIn(proof.hex(), json.dumps(_native_background.receipt(self.runtime, rid)))

    def test_profile_change_fences_current_background_turn(self):
        (self.project / "block").touch()
        opts = self.options()
        self.approve(opts)
        self.launch(opts)
        self.observe(lambda: _native_background._native.status(self.runtime, self.task),
                     lambda status: status["native_session_saved"])
        self.public("profile", self.task, "slower")
        finished = self.wait_for(opts, {"finished"})
        self.assertEqual(finished["outcome"], "interrupted")
        self.assertEqual(finished["native_children_started"], 1)
        self.assertEqual(self.trace(), ["start"])

    def test_installed_public_launch_on_unmanaged_runner_only(self):
        try:
            _native_background._installed_executable()
        except ValueError:
            self.skipTest("installed virtual environment required for the genuine launcher")
        with patch.dict(os.environ, self.env, clear=True):
            try:
                _native_background.review_workspace(self.project, self.codex)
            except ValueError:
                self.skipTest("genuine launcher needs an unmanaged clean Codex environment")
        opts = self.options()
        args = (self.task, "--receipt-id", opts.receipt_id, "--codex", opts.codex,
                "--require-check", str(self.gate), "--max-turns", "1", "--max-seconds", "5")
        plan = self.public("agent-background", "plan", *args)
        result = self.public("agent-background", "start", *args, "--confirm-plan", plan["plan_sha256"])
        self.assertTrue(result["supervisor_spawn_observed"])
        final = self.wait_for(opts, {"finished"})
        self.assertEqual(final["outcome"], "verified")
        self.assertEqual(final["native_children_started"], 1)
        self.assertEqual(self.trace(), ["start"])

    def test_correct_proof_is_single_use_even_when_the_gate_needs_no_model(self):
        opts = self.options()
        self.approve(opts)
        rid, proof, _ = self.result(opts, confirmed=opts.confirm_plan)
        (self.project / "output").write_text("normalized\n")
        with _native_background.transaction(self.runtime._path) as db:
            db.execute("UPDATE native_background_requests SET supervisor_spawned=1 WHERE request_id=?", (rid,))
        with patch.dict(os.environ, self.env, clear=True), patch(
            "agent_extensions.runtime._native_turn._SYSTEM_CODEX_ROOT", self.system,
        ):
            self.assertEqual(_native_background.supervise(self.runtime, rid, proof), 0)
            self.assertEqual(_native_background.supervise(self.runtime, rid, proof), 2)
        receipt = _native_background.receipt(self.runtime, rid)
        (self.project / "output").write_text("changed after the observed pass")
        historical = _native_background.receipt(self.runtime, rid)
        self.assertEqual(receipt, historical)
        self.assertEqual(historical["outcome"], "verified")
        self.assertEqual(historical["current_artifact_verification"], "not_checked")
        self.assertEqual(historical["native_child_start"], "not_observed")
        self.assertFalse((self.project / "trace").exists())

    def test_stopped_task_cannot_be_planned_again(self):
        self.public("stop", self.task)
        with self.assertRaisesRegex(ValueError, "not active"):
            self.result(self.options())
        self.assertFalse((self.project / "trace").exists())

    def test_executable_change_fences_a_live_background_turn(self):
        (self.project / "block").touch()
        opts = self.options()
        self.approve(opts)
        self.launch(opts)
        self.observe(lambda: _native_background._native.status(self.runtime, self.task),
                     lambda status: status["native_session_saved"])
        with self.codex.open("a") as fp:
            fp.write("\n# changed during supervised run\n")
        finished = self.wait_for(opts, {"finished"})
        self.assertEqual(finished["outcome"], "interrupted")
        self.assertEqual(finished["native_children_started"], 1)
        self.assertEqual(self.trace(), ["start"])

    def test_refuses_supervisor_installation_controlled_by_worktree_before_receipt(self):
        opts = self.options()
        self.approve(opts)
        inside = self.project / "python"
        inside.touch()
        alias = self.area / "external-alias"
        alias.symlink_to(inside)
        for executable in (inside, alias):
            with patch.object(_native_background, "_installed_executable", return_value=executable):
                with self.assertRaisesRegex(ValueError, "outside the worktree"):
                    _native_background.launch(self.runtime, opts)
        with patch.object(_native_background, "_installed_executable", return_value=Path(sys.executable)):
            with patch.object(_native_background.sys, "prefix", str(self.project / "venv")):
                with self.assertRaisesRegex(ValueError, "outside the worktree"):
                    _native_background.launch(self.runtime, opts)
        with self.assertRaisesRegex(ValueError, "no matching"):
            _native_background.receipt(self.runtime, opts.receipt_id)

    def test_approval_cannot_run_changed_executable_between_native_turns(self):
        self.runtime.profile(self.task, "normal")
        (self.project / "wrong-first").touch()
        opts = self.options()
        self.approve(opts)
        self.launch(opts)
        self.observe(lambda: _native_background._native.status(self.runtime, self.task)["last_native_receipt"],
                     lambda record: record and record["outcome"] == "turn_finished")
        with self.codex.open("a") as fp:
            fp.write("\n# executable drift before turn 2\n")
        finished = self.wait_for(opts, {"finished"})
        self.assertEqual(finished["outcome"], "interrupted")
        self.assertEqual(finished["native_children_started"], 1)
        self.assertEqual(self.trace(), ["start"])

    def test_missing_supervisor_or_reboot_is_not_completion_or_retry_authority(self):
        opts = self.options()
        self.approve(opts)
        rid, proof, _ = self.result(opts, confirmed=opts.confirm_plan)
        # Capture the identity of a genuine, owned process; stop it without
        # ever using a provider or starting a native child.
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            observed, ticks = _native_background._process_identity(p.pid)
            self.assertEqual(observed, "present")
            with _native_background.transaction(self.runtime._path) as db:
                db.execute("UPDATE native_background_requests SET phase='admitted',supervisor_spawned=1,"
                           "supervisor_pid=?,supervisor_start_ticks=? WHERE request_id=?", (p.pid, ticks, rid))
            present = _native_background.receipt(self.runtime, rid)
            self.assertEqual(present["phase"], "admitted")
            with patch.object(_native_background, "_boot_id", return_value="different-boot"):
                self.assertEqual(_native_background.receipt(self.runtime, rid)["phase"], "terminal_unobserved")
        finally:
            p.terminate()
            p.wait(timeout=5)
        gone = _native_background.receipt(self.runtime, rid)
        self.assertEqual(gone["recorded_phase"], "admitted")
        self.assertEqual(gone["phase"], "terminal_unobserved")
        self.assertEqual(gone["proof_state"], "stale")
        self.assertEqual(_native_background.supervise(self.runtime, rid, proof), 2)
        self.assertIsNone(gone["outcome"])
        self.assertEqual(gone["current_artifact_verification"], "not_checked")
        self.assertFalse((self.project / "trace").exists())

    def test_read_only_observation_retries_typed_configure_contention_within_bound(self):
        busy = StorageContention("configure", sqlite3.SQLITE_BUSY, 1000, False)
        snapshot = {"phase": "finished"}
        now = [0.0]

        def sleep(delay):
            now[0] += delay

        with patch.object(_native_background, "receipt", side_effect=[busy, snapshot]) as read:
            self.assertEqual(self.observe(
                lambda: read(self.runtime, "fixture-id"), lambda r: r["phase"] == "finished",
                max_seconds=.05, clock=lambda: now[0], sleep=sleep,
            ), snapshot)
            self.assertEqual(read.call_count, 2)
        now[0] = 0
        with patch.object(_native_background, "receipt", side_effect=busy) as read:
            with self.assertRaisesRegex(AssertionError, "2 busy reads"):
                self.observe(lambda: read(self.runtime, "fixture-id"), lambda _: True,
                             max_seconds=.05, clock=lambda: now[0], sleep=sleep)
            self.assertEqual(read.call_count, 2)

    def test_start_read_contention_preserves_receipt_correlation_without_replay(self):
        opts = self.options()
        self.approve(opts)
        busy = StorageContention("configure", sqlite3.SQLITE_BUSY, 1000, False)
        read_fd, write_fd = os.pipe()
        child = SimpleNamespace(stdin=os.fdopen(write_fd, "wb", buffering=0))
        try:
            with patch.dict(os.environ, self.env, clear=True), patch(
                "agent_extensions.runtime._native_turn._SYSTEM_CODEX_ROOT", self.system,
            ), patch.object(_native_background, "_supervisor_install", return_value=Path(sys.executable)), patch.object(
                _native_background, "receipt", side_effect=busy,
            ), patch.object(_native_background, "_spawn", return_value=child) as spawn:
                reply = _native_background.launch(self.runtime, opts, spawn=spawn)
            self.assertEqual(spawn.call_count, 1)
            self.assertEqual(len(os.read(read_fd, 64)), 32)
            self.assertEqual(reply["receipt_id"], opts.receipt_id)
            self.assertEqual(reply["inspect"], "receipt")
            self.assertEqual(reply["admission"], "not_observed")
            self.assertEqual(reply["cancellation"], "not_requested")
            self.assertEqual(reply["storage_contention"]["transaction_outcome"], "not_started")
            receipt = _native_background.receipt(self.runtime, opts.receipt_id)
            self.assertTrue(receipt["supervisor_spawn_observed"])
            self.assertEqual(receipt["phase"], "issued")
        finally:
            child.stdin.close()
            os.close(read_fd)
