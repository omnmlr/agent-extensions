"""Bounded local worker tests: no providers, network or OS service registration."""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
from threading import Event, local
import time
import unittest
from unittest.mock import patch

from agent_extensions.runtime import LostLease, Runtime, RuntimeProblem
from agent_extensions.runtime import _resident, _runner
from agent_extensions.runtime._store import _APP_ID, _SCHEMA_V1


class WorkerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.now = 100.0
        self.r = Runtime(self.state, project=self.root, clock=lambda: self.now)
        self.t = self.r.persist("Inspect selected files", profile="faster")["task_id"]
        (self.root / "a").write_text("{}")
        (self.root / "b").write_text("{}")
        self.r.check(self.t, "a", kind="json")

    def advance(self, seconds):
        self.now += seconds

    def test_v2_database_upgrades_with_live_lease_and_historical_digest(self):
        # A v2 task can have accepted checks AND a pending manual handoff.
        path, t = self.r._path, self.t
        path.unlink()
        digest = hashlib.sha256(b"{}").hexdigest()
        with closing(sqlite3.connect(path)) as db:
            for statement in _SCHEMA_V1:
                db.execute(statement)
            db.execute("ALTER TABLE jobs ADD COLUMN artifact_sha256 TEXT")
            db.execute(f"PRAGMA application_id = {_APP_ID}")
            db.execute("PRAGMA user_version = 2")
            db.execute(
                "INSERT INTO tasks(task_id,objective,project,state,profile,created,due)"
                " VALUES(?, 'legacy', ?, 'active','faster',0,0)",
                (t, str(self.root.resolve())),
            )
            db.execute(
                "INSERT INTO jobs(task_id,job_id,kind,label,state,attempt,artifact_sha256)"
                " VALUES(?,1,'json','a','accepted',1,?)", (t, digest)
            )
            db.execute(
                "INSERT INTO jobs(task_id,job_id,kind,label,state,attempt,worker,lease_hash,expires)"
                " VALUES(?,2,'assignment','review','running',1,'writer',?,200)",
                (t, hashlib.sha256(("ae_lease_" + "0" * 64).encode()).digest()),
            )
            db.commit()
        path.chmod(0o600)
        r = Runtime(self.state, project=self.root, clock=lambda: self.now)
        self.assertEqual(r.status(t, verify_files=True)["verified_checks"], [1])
        self.assertIsNone(r.status(t)["worker"])
        r.finish(t, 2, "ae_lease_" + "0" * 64, "checked")
        r.review(t, 2, 1, "peer", "accepted", accept=True)
        r.check(t, "b", kind="sha256", expected=digest, depends_on=[2])
        result = r.worker(t, [1, 3], max_seconds=10)
        self.assertEqual(result["skipped"], [1])
        self.assertEqual(result["reason"], "drained")
        self.assertEqual(r.close(t, "all reviewed")["state"], "completed")

    def test_no_implicit_prerequisite_file_execution(self):
        r, t = self.r, self.t
        r.delegate(t, "Manual review", depends_on=[1])
        r.check(t, "b", kind="json", depends_on=[2])
        with self.assertRaisesRegex(RuntimeProblem, "prerequisite file job 1"):
            r.worker(t, [3], max_seconds=2)
        self.assertIsNone(r.status(t)["worker"])
        self.assertEqual([j["attempt"] for j in r.status(t)["jobs"]], [0, 0, 0])

    def test_manual_review_can_unlock_only_selected_files(self):
        r, t = self.r, self.t
        r.worker(t, [1], max_seconds=3)
        r.delegate(t, "Review", depends_on=[1])
        r.check(t, "b", kind="json", depends_on=[2])

        def approve(duration):
            self.assertIn(r.status(t)["worker"]["state"], ("waiting", "working"))
            with self.assertRaisesRegex(RuntimeProblem, "resident"):
                r.recheck(t, 1)
            r.check(t, "future", kind="json")
            first = r.claim(t, "writer")
            r.finish(t, 2, first["lease"], "draft")
            r.review(t, 2, 1, "peer", "needs more work", accept=False)
            second = r.claim(t, "writer")
            r.finish(t, 2, second["lease"], "finished")
            self.assertEqual(r.status(t)["jobs"][1]["review_scope"], "last_rejection")
            r.review(t, 2, 2, "peer", "checked", accept=True)
            self.assertEqual(r.status(t)["jobs"][1]["review_scope"], "current_acceptance")
            self.advance(duration)

        with patch.object(_resident, "_rest", approve):
            result = r.worker(t, [3], max_seconds=3)
        self.assertEqual(result["reason"], "drained")
        self.assertEqual([j["attempt"] for j in r.status(t)["jobs"]], [1, 2, 1, 0])
        self.assertNotIn("nonce", json.dumps(r.status(t)["worker"]))

    def test_new_controller_fences_late_result_even_before_reclaim(self):
        r, t = self.r, self.t
        first, _ = _resident._start(r, t, [1], 60)
        claim = r._claim(t, first.worker, epoch=first.epoch, permit=first)
        self.advance(6)
        second, _ = _resident._start(r, t, [1], 60)
        with self.assertRaises(LostLease):
            r._finish(t, 1, claim["lease"], "late", passed=True, permit=first)
        self.assertTrue(r._claim(t, second.worker, epoch=second.epoch, permit=second)["claimed"])

    def test_deadline_and_error_release_running_jobs(self):
        r, t = self.r, self.t
        monotonic = [0.0]

        def finish_late(*args):
            monotonic[0] += 3
            return True, "stale", "0" * 64

        with patch.object(_resident, "_steady", lambda: monotonic[0]), patch(
            "agent_extensions.runtime._runner.inspect_file", side_effect=finish_late
        ):
            result = r.worker(t, [1], max_seconds=2)
        self.assertEqual(result["reason"], "deadline")
        self.assertEqual(r.status(t)["jobs"][0]["state"], "queued")
        with patch("agent_extensions.runtime._runner.inspect_file", side_effect=RuntimeProblem):
            with self.assertRaises(RuntimeProblem):
                r.worker(t, [1], max_seconds=2)
        self.assertEqual(r.status(t)["worker"]["reason"], "error")
        self.assertEqual(r.status(t)["jobs"][0]["state"], "queued")
        self.assertEqual(r.worker(t, [1], max_seconds=2)["reason"], "drained")

    def test_short_schedule_reports_why_it_is_waiting(self):
        r, t = self.r, self.t
        r.schedule(t, after=20)
        seen = []

        def observe(seconds):
            worker = r.status(t)["worker"]
            seen.append((worker["state"], worker["reason"]))
            self.advance(seconds)

        with patch.object(_resident, "_steady", lambda: self.now), patch.object(
            _resident, "_rest", observe
        ):
            result = r.worker(t, [1], max_seconds=1)
        self.assertEqual(seen, [("waiting", "scheduled")])
        self.assertEqual(result["reason"], "deadline")

    def test_budget_expiring_during_claim_is_not_reported_as_revocation(self):
        r, t = self.r, self.t
        claim = r._claim

        def delayed(*args, **kwargs):
            self.advance(2)
            return claim(*args, **kwargs)

        with patch.object(_resident, "_steady", lambda: self.now), patch.object(r, "_claim", delayed):
            result = r.worker(t, [1], max_seconds=1)
        self.assertEqual(result["reason"], "deadline")
        self.assertEqual(r.status(t)["jobs"][0]["attempt"], 0)

    def test_clock_correction_after_takeover_cannot_revive_an_old_read(self):
        r, t = self.r, self.t
        first, _ = _resident._start(r, t, [1], 30)
        claim = r._claim(t, first.worker, epoch=first.epoch, permit=first)
        self.advance(6)
        successor, _ = _resident._start(r, t, [1], 30)
        self.advance(-2)  # The original job expiry now appears in the future again.
        with patch("agent_extensions.runtime._checks._open", side_effect=AssertionError):
            result = _runner._execute(r, r.project, claim, first)
        self.assertEqual(result["state"], "interrupted")
        self.assertEqual(r.status(t)["worker"]["generation"], successor.generation)

    def test_known_wall_rollback_is_not_expiry_or_permission_to_continue(self):
        r, t = self.r, self.t
        permit, _ = _resident._start(r, t, [1], 20)
        claim = r._claim(t, permit.worker, epoch=permit.epoch, permit=permit)
        self.assertTrue(claim["claimed"])
        self.advance(-2)
        saved = r.status(t)
        self.assertEqual(saved["worker"]["state"], "clock_uncertain")
        self.assertEqual(saved["worker"]["reason"], "clock_moved_backward")
        self.assertEqual(saved["jobs"][0]["state"], "running")
        self.assertEqual(r.recover(t)["expired"], 0)
        self.assertEqual(_resident._pulse(r, permit, "working", "checking"),
                         "clock_moved_backward")
        with patch("agent_extensions.runtime._checks._open", side_effect=AssertionError):
            self.assertEqual(_runner._execute(r, r.project, claim, permit)["state"], "interrupted")
        result = r.run(t)
        self.assertEqual((result["exit_reason"], result["exit_code"]), ("clock_moved_backward", 1))
        self.assertEqual(result["checks"], [])
        self.assertIsNone(r.status(t)["jobs"][0]["result"])

    def test_sampled_rollback_fences_same_permit_after_wall_restoration(self):
        r, t = self.r, self.t
        permit, _ = _resident._start(r, t, [1], 20)
        claim = r._claim(t, permit.worker, epoch=permit.epoch, permit=permit)
        self.assertTrue(claim["claimed"])
        self.advance(-2)
        with patch("agent_extensions.runtime._checks._open", side_effect=AssertionError):
            self.assertEqual(_runner._execute(r, r.project, claim, permit)["state"], "interrupted")
            self.advance(3)
            self.assertEqual(_resident._pulse(r, permit, "working", "checking"),
                             "clock_moved_backward")
            self.assertEqual(_runner._execute(r, r.project, claim, permit)["state"], "interrupted")
        r.pause(t)
        r.resume(t)
        restarted = r.worker(t, [1], max_seconds=3)
        self.assertEqual((restarted["generation"], restarted["reason"]), (2, "drained"))

    def test_foreground_clock_rollback_exits_without_unstarted_work(self):
        r, t = self.r, self.t
        r.schedule(t, after=20)
        with patch.object(_resident, "_rest", lambda _: self.advance(-2)):
            result = r.worker(t, [1], max_seconds=10)
        self.assertEqual((result["reason"], result["exit_code"]), ("clock_moved_backward", 1))
        status = r.status(t)
        self.assertEqual(status["worker"]["reason"], "clock_moved_backward")
        self.assertEqual(status["worker"]["state"], "exited")
        self.assertEqual(status["jobs"][0]["attempt"], 0)
        self.assertEqual(status["jobs"][0]["state"], "queued")
        self.advance(22)
        restarted = r.worker(t, [1], max_seconds=2)
        self.assertEqual((restarted["reason"], restarted["generation"]), ("drained", 2))

    def test_controlled_schedule_waits_longer_than_lease(self):
        self.r.schedule(self.t, after=11)
        with patch.object(_resident, "_steady", lambda: self.now), patch.object(
            _resident, "_rest", self.advance
        ):
            result = self.r.worker(self.t, [1], max_seconds=20)
        self.assertEqual(result["reason"], "drained")
        self.assertEqual(result["exit_code"], 0)
        event = next(e for e in self.r.events(self.t)["events"] if e["event"] == "claimed")
        self.assertEqual(event["at"], 111.0)
        self.assertEqual(self.r.status(self.t)["worker"]["state"], "exited")

    def test_controlled_budget_leaves_the_queue_recoverable(self):
        self.r.schedule(self.t, after=200)
        with patch.object(_resident, "_steady", lambda: self.now), patch.object(
            _resident, "_rest", self.advance
        ):
            result = self.r.worker(self.t, [1], max_seconds=3.25)
        self.assertEqual(result["reason"], "deadline")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(self.now, 103.25)
        self.assertEqual(self.r.status(self.t)["jobs"][0]["attempt"], 0)

    def test_scope_does_not_expand_or_reread_prior_artifacts(self):
        r, t = self.r, self.t
        r.check(t, "b", kind="json")
        r.check(t, "not-in-scope", kind="json")
        r.delegate(t, "Summarize")
        r.worker(t, [1], max_seconds=5)
        (self.root / "a").write_text("changed")
        with patch("agent_extensions.runtime._evidence.inspect_file", side_effect=AssertionError):
            result = r.worker(t, [1, 2], max_seconds=5)
        self.assertEqual(result["skipped"], [1])
        self.assertEqual([c["job_id"] for c in result["checks"]], [2])
        self.assertEqual(r.worker(t, [1, 2], max_seconds=5)["reason"], "already_accepted")
        self.assertEqual([j["attempt"] for j in r.status(t)["jobs"]], [1, 1, 0, 0])
        self.assertEqual(r.status(t, verify_files=True)["stale_checks"], [1])

    def test_manual_unknown_and_blocked_jobs_are_not_authorized(self):
        r, t = self.r, self.t
        r.delegate(t, "Manual review")
        for ids in (None, 1, [], [1, 1], [2], [1, 3], [True], [12345678901234567890]):
            with self.assertRaises(RuntimeProblem):
                r.worker(t, ids, max_seconds=2)
        for budget in (0, 86401, float("nan"), True):
            with self.assertRaises(RuntimeProblem):
                r.worker(t, [1], max_seconds=budget)
        self.assertIsNone(r.status(t)["worker"])
        (self.root / "a").write_text("not JSON")
        self.assertEqual(r.worker(t, [1], max_seconds=2)["reason"], "blocked")
        with self.assertRaises(RuntimeProblem):
            r.worker(t, [1], max_seconds=2)
        r.retry(t, 1)
        (self.root / "a").write_text("{}")
        self.assertEqual(r.worker(t, [1], max_seconds=2)["reason"], "drained")

    def test_inflight_stop_cannot_accept_old_result(self):
        r, t = self.r, self.t

        def stop(*args):
            r.stop(t)
            return True, "obsolete", "0" * 64

        with patch("agent_extensions.runtime._runner.inspect_file", side_effect=stop):
            result = r.worker(t, [1], max_seconds=2)
        self.assertEqual(result["reason"], "revoked")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["checks"][0]["state"], "interrupted")
        saved = r.status(t)
        self.assertEqual(saved["worker"]["reason"], "stopped")
        self.assertEqual(saved["jobs"][0]["state"], "cancelled")

    def test_expired_controller_cannot_claim_or_end_successor(self):
        r, t = self.r, self.t
        first, _ = _resident._start(r, t, [1], 60)
        self.now += 6
        second, _ = _resident._start(r, t, [1], 60)
        self.assertGreater(second.generation, first.generation)
        old = r._claim(t, first.worker, epoch=first.epoch, permit=first)
        self.assertFalse(old["claimed"])
        with _resident.transaction(r._path) as db:
            _resident.end(db, t, self.now, "stale", permit=first)
        self.assertEqual(r.status(t)["worker"]["generation"], second.generation)
        self.assertEqual(r.status(t)["worker"]["state"], "waiting")
        self.assertTrue(r._claim(t, second.worker, epoch=second.epoch, permit=second)["claimed"])

    def test_file_lease_loss_is_not_a_user_interrupt(self):
        # Only this file reader observes a transient clock discontinuity.
        wall = local()
        r = Runtime(self.state, project=self.root, clock=lambda: getattr(wall, "now", 100.0))
        t = self.t

        def check(_root, _claim, guard):
            wall.now = 3700.0
            try:
                guard()
            finally:
                del wall.now
            raise AssertionError("a known lost lease must refuse the check")

        with patch("agent_extensions.runtime._runner.inspect_file", side_effect=check):
            result = r.worker(t, [1], max_seconds=5)
        self.assertEqual((result["reason"], result["exit_code"]), ("lease_lost", 1))
        self.assertEqual([check["state"] for check in result["checks"]], ["interrupted"])
        status = r.status(t)
        self.assertEqual(status["worker"]["reason"], "lease_lost")
        self.assertEqual((status["jobs"][0]["state"], status["jobs"][0]["result"]), ("queued", None))
        self.assertEqual(r.worker(t, [1], max_seconds=5)["reason"], "drained")
        self.assertEqual(r.status(t)["jobs"][0]["attempt"], 2)

    def test_lease_loss_keeps_an_already_accepted_sibling(self):
        wall, completed = local(), Event()
        r = Runtime(self.state, project=self.root, clock=lambda: getattr(wall, "now", 100.0))
        t = self.t
        r.check(t, "b", kind="json")
        r.check(t, "unselected", kind="json")
        inspect, finish = _runner.inspect_file, r._finish

        def read(root, claim, guard):
            if claim["job_id"] == 2:
                return inspect(root, claim, guard)
            if not completed.wait(timeout=3):
                raise AssertionError("the synthetic sibling did not finish")
            wall.now = 3700.0
            try:
                guard()
            finally:
                del wall.now
            raise AssertionError("a known lost lease must refuse the check")

        def accept(tid, jid, *args, **kwargs):
            result = finish(tid, jid, *args, **kwargs)
            if jid == 2:
                completed.set()
            return result

        with patch.object(_runner, "inspect_file", side_effect=read), patch.object(r, "_finish", side_effect=accept):
            result = r.worker(t, [1, 2], max_seconds=6)
        self.assertEqual((result["reason"], result["exit_code"]), ("lease_lost", 1))
        self.assertEqual([item["state"] for item in result["checks"]], ["interrupted", "accepted"])
        jobs = r.status(t)["jobs"]
        self.assertEqual([(job["state"], job["attempt"]) for job in jobs],
                         [("queued", 1), ("accepted", 1), ("queued", 0)])
        result = r.worker(t, [1, 2], max_seconds=5)
        self.assertEqual((result["reason"], result["skipped"]), ("drained", [2]))
        self.assertEqual([job["attempt"] for job in r.status(t)["jobs"]], [2, 1, 0])

    def test_pause_resume_revokes_generation_before_new_dispatch(self):
        r, t = self.r, self.t
        r.schedule(t, after=10)

        def interrupt(_):
            r.pause(t)
            r.resume(t)

        with patch.object(_resident, "_rest", interrupt):
            result = r.worker(t, [1], max_seconds=5)
        self.assertEqual(result["reason"], "revoked")
        self.assertEqual(r.status(t)["worker"]["reason"], "paused")
        self.assertEqual(r.status(t)["jobs"][0]["attempt"], 0)

    def test_keyboard_interrupt_ends_dispatch_without_claiming_manual_work(self):
        r, t = self.r, self.t
        r.schedule(t, after=10)
        with patch.object(_resident, "_rest", side_effect=KeyboardInterrupt):
            result = r.worker(t, [1], max_seconds=5)
        self.assertEqual(result["exit_code"], 130)
        self.assertEqual(r.status(t)["worker"]["reason"], "interrupted")
        self.assertEqual(r.status(t)["jobs"][0]["state"], "queued")


class WorkerProcessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.state = Path(tmp.name), Path(tmp.name) / "state"
        self.env = {k: v for k, v in os.environ.items()
                    if k in ("SYSTEMROOT", "SystemRoot", "WINDIR", "PATH", "TMP", "TEMP")}
        self.env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.cli = [sys.executable, "-P", "-m", "agent_extensions.runtime",
                    "--state-dir", str(self.state), "runtime"]
        self.tid = self.call("persist", "Check selected files", "--profile", "faster")["task_id"]
        (self.root / "a").write_text("{}")
        (self.root / "b").write_text("{}")
        self.call("check", self.tid, "a", "--valid-json")

    def call(self, *argv, code=0, timeout=15):
        result = subprocess.run([*self.cli, *argv], env=self.env, cwd=self.root,
                                check=False, timeout=timeout, text=True, capture_output=True)
        self.assertEqual(result.returncode, code,
                         f"{argv[0]}: stdout={result.stdout!r}; stderr={result.stderr!r}")
        if code == 2:
            self.assertNotIn("Traceback", result.stderr)
            return result.stderr
        return json.loads(result.stdout)

    def test_real_cli_bad_selection_and_time_budget(self):
        self.call("worker", self.tid, "--job", "1", "--job", "2", "--max-seconds", "60", code=2)
        self.call("worker", self.tid, "--job", "1", "--max-seconds", "nan", code=2)
        self.assertIsNone(self.call("status", self.tid)["worker"])
        self.call("schedule", self.tid, "--after", "60")
        result = self.call("worker", self.tid, "--job", "1", "--max-seconds", "1", code=1)
        self.assertEqual(result["reason"], "deadline")
        self.assertEqual(self.call("status", self.tid)["jobs"][0]["attempt"], 0)

    @unittest.skipUnless(os.name == "posix", "requires POSIX child-only SIGINT")
    def test_top_level_cli_returns_interrupted_receipt_and_exit_130(self):
        self.call("schedule", self.tid, "--after", "60")
        # Emulate the foreground signal disposition even if the outer test
        # shell deliberately ignores SIGINT for background processes. Exec
        # keeps the same child PID; no process group is signaled.
        foreground = ("import os, signal, sys; signal.signal(signal.SIGINT, signal.SIG_DFL); "
                      "os.execv(sys.executable, [sys.executable, *sys.argv[1:]])")
        argv = [sys.executable, "-I", "-c", foreground, "-P", "-m", "agent_extensions",
                "--state-dir", str(self.state), "runtime", "worker", self.tid,
                "--job", "1", "--max-seconds", "30"]
        with subprocess.Popen(argv, env=self.env, cwd=self.root, start_new_session=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as child:
            try:
                until = time.monotonic() + 10
                while True:
                    worker = self.call("status", self.tid)["worker"]
                    if worker and worker["state"] == "waiting" and worker["reason"] == "scheduled":
                        break
                    if child.poll() is not None or time.monotonic() >= until:
                        self.fail("disposable worker did not reach the scheduled wait")
                child.send_signal(signal.SIGINT)
                out, err = child.communicate(timeout=7)
                self.assertEqual(child.returncode, 130, err)
                self.assertEqual(err, "")
                receipt = json.loads(out)
                self.assertEqual((receipt["worker_state"], receipt["reason"], receipt["exit_code"]),
                                 ("exited", "interrupted", 130))
                status = self.call("status", self.tid)
                self.assertEqual(status["worker"]["generation"], receipt["generation"])
                self.assertEqual(status["worker"]["reason"], "interrupted")
                self.assertEqual((status["jobs"][0]["state"], status["jobs"][0]["attempt"]),
                                 ("queued", 0))
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)

    def test_real_cli_schedule_singleton_kill_and_recovery(self):
        self.call("schedule", self.tid, "--after", "60")
        # Keep singleton checks independent of the worker's own dispatch
        # deadline. After an actual kill, the heartbeat lease still expires.
        argv = ["worker", self.tid, "--job", "1", "--max-seconds", "30"]
        with subprocess.Popen([*self.cli, *argv], env=self.env, cwd=self.root,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as child:
            try:
                until = time.monotonic() + 15
                while True:
                    worker = self.call("status", self.tid)["worker"]
                    if child.poll() is not None:
                        out, err = child.communicate()
                        self.fail(f"first worker exited before kill: stdout={out!r}; stderr={err!r}")
                    if worker and (worker["state"], worker["reason"]) == ("waiting", "scheduled"):
                        break
                    if time.monotonic() >= until:
                        self.fail(f"first worker did not reach the scheduled wait: {worker!r}")
                    time.sleep(0.05)
                self.assertIn("already holds", self.call(*argv, code=2))
                self.assertEqual(self.call("run", self.tid, code=1)["exit_reason"], "resident_active")
                self.call("check", self.tid, "b", "--valid-json")
                self.assertIsNone(child.poll(), "first worker did not stay alive until abrupt kill")
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=5)
        until = time.monotonic() + 15
        while True:
            worker = self.call("status", self.tid)["worker"]
            if worker and worker["state"] == "expired":
                self.assertEqual((worker["generation"], worker["reason"]), (1, "lease_expired"))
                break
            if time.monotonic() >= until:
                self.fail(f"worker lease did not expire: {worker!r}")
            time.sleep(0.1)
        due = self.call("schedule", self.tid, "--after", "0.4")["due"]
        result = self.call(*argv, timeout=40)
        self.assertEqual(result["reason"], "drained")
        self.assertEqual(result["generation"], 2)
        jobs = self.call("status", self.tid)["jobs"]
        self.assertEqual([j["state"] for j in jobs], ["accepted", "queued"])
        events = self.call("events", self.tid)["events"]
        self.assertGreaterEqual(next(e["at"] for e in events if e["event"] == "claimed"), due)

    def test_abrupt_exit_after_one_result_skips_prior_pass(self):
        rt = Runtime(self.state, project=self.root, clock=lambda: 200.0)
        rt.schedule(self.tid, after=0)
        rt.check(self.tid, "b", kind="json", depends_on=[1])
        child = """
from agent_extensions.runtime import Runtime, _runner
import os
import sys

original = _runner.inspect_file
def check(root, claim, guard):
    if claim["job_id"] == 2:
        os._exit(73)
    return original(root, claim, guard)
_runner.inspect_file = check
Runtime(sys.argv[1], clock=lambda: 200.0).worker(sys.argv[2], [1,2], max_seconds=60)
"""
        proc = subprocess.run([sys.executable, "-P", "-c", child, str(self.state), self.tid],
                              env=self.env, cwd=self.root, text=True, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 73, proc.stderr)
        self.assertEqual([j["state"] for j in rt.status(self.tid)["jobs"]], ["accepted", "running"])
        after = Runtime(self.state, project=self.root, clock=lambda: 206.0)
        result = after.worker(self.tid, [1, 2], max_seconds=10)
        self.assertEqual(result["skipped"], [1])
        self.assertEqual(result["reason"], "drained")
        self.assertEqual([j["attempt"] for j in after.status(self.tid)["jobs"]], [1, 2])
