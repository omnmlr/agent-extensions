"""Executable invariants for task ownership, recovery, dispatch and review."""

import concurrent.futures
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import sqlite3
import stat
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent_extensions.runtime import LostLease, Runtime, RuntimeProblem, _runner, _store, cli
from agent_extensions.runtime._checks import inspect_file
from agent_extensions.runtime._evidence import snapshot
from agent_extensions.runtime._store import _SCHEMA_V1, _directory, initialize, transaction


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.now = 1000.0
        self.r = self.open()
        self.t = self.r.persist("Validate manifests", project=self.root, profile="faster")["task_id"]

    def open(self):
        return Runtime(self.state, project=self.root, clock=lambda: self.now, lease_seconds=10)

    def run_files(self):
        return self.r.run(self.t, project=self.root)

    def test_runtime_transaction_opens_only_existing_database_and_quotes_path(self):
        path = self.root / "test state # %25.db"
        for write in (False, True):
            with self.assertRaisesRegex(RuntimeProblem, "storage unavailable"), transaction(path, write=write):
                self.fail("missing database was implicitly opened")
            self.assertFalse(path.exists())
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE local_probe(value INTEGER)")
            db.execute("INSERT INTO local_probe VALUES (17)")
            db.commit()
        with transaction(path, write=False) as db:
            self.assertEqual(db.execute("SELECT value FROM local_probe").fetchone()[0], 17)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [self.state.name, path.name])

    def test_readonly_runtime_setup_reports_safe_cli_outcome(self):
        from agent_extensions.__main__ import main
        from contextlib import redirect_stdout
        from io import StringIO

        fresh = self.root / "unavailable"
        output = StringIO()
        with patch.object(_store, "_directory", side_effect=PermissionError("private diagnostic path")), \
                redirect_stdout(output):
            code = main(["--state-dir", str(fresh), "runtime", "persist", "Repair fixture"])
        self.assertEqual(code, 2)
        view = json.loads(output.getvalue())
        self.assertEqual(view["status"], "state_read_only")
        self.assertIn("authorized writable local state", view["error"])
        self.assertNotIn("private diagnostic path", output.getvalue())
        self.assertFalse(fresh.exists())

    def test_sqlite_readonly_write_is_distinguished_from_lock_or_missing_storage(self):
        refused = sqlite3.OperationalError("private sqlite diagnostic")
        refused.sqlite_errorcode = sqlite3.SQLITE_READONLY
        with patch.object(sqlite3, "connect", side_effect=refused):
            with self.assertRaisesRegex(_store.RuntimeStateReadOnly, "not writable"):
                with transaction(self.r._path):
                    self.fail("unexpected writable transaction")
            with self.assertRaisesRegex(RuntimeProblem, "storage unavailable"):
                with transaction(self.r._path, write=False):
                    self.fail("unexpected readable transaction")

    def test_project_isolation_with_a_shared_state_directory(self):
        other = self.root / "second"
        other.mkdir()
        foreign = Runtime(self.state, project=other)
        self.assertEqual(foreign.status()["tasks"], [])
        with self.assertRaises(RuntimeProblem):
            foreign.status(self.t)
        with self.assertRaises(RuntimeProblem):
            foreign.claim(self.t, "w")
        with self.assertRaises(RuntimeProblem):
            foreign.persist("mixup", project=self.root)
        self.assertNotEqual(foreign._path, self.r._path)

    def test_explicit_network_state_prefixes_rejected_before_filesystem_access(self):
        with patch.object(Path, "mkdir", side_effect=AssertionError), patch.object(
            Path, "lstat", side_effect=AssertionError
        ), patch.object(Path, "resolve", side_effect=AssertionError):
            for path in ("//server/share", PureWindowsPath(r"\\server\share\folder"),
                         PureWindowsPath(r"\\?\C:\folder"), PureWindowsPath(r"\\.\C:\folder")):
                with self.subTest(path=path), self.assertRaisesRegex(RuntimeProblem, "local path"):
                    initialize(path, self.root)

    def test_explicit_project_prefixes_rejected_without_resolving(self):
        path = PureWindowsPath(r"\\server\share\project")
        with patch.object(Path, "resolve", side_effect=AssertionError), patch.object(
            Path, "mkdir", side_effect=AssertionError
        ), patch.object(Path, "lstat", side_effect=AssertionError):
            with self.assertRaisesRegex(RuntimeProblem, "local path"):
                Runtime(self.state, project=path)
            with self.assertRaisesRegex(RuntimeProblem, "local path"):
                self.r.persist("Check", project=path)
            with self.assertRaisesRegex(RuntimeProblem, "local path"):
                self.r.run(self.t, project=path)

    def test_unknown_home_does_not_reach_storage(self):
        with patch.object(Path, "expanduser", side_effect=RuntimeError), patch.object(
            Path, "mkdir", side_effect=AssertionError
        ), self.assertRaisesRegex(RuntimeProblem, "cannot expand"):
            initialize(self.state, self.root)

    def test_synthetic_reparse_directories_are_rejected(self):
        info = SimpleNamespace(
            st_mode=stat.S_IFDIR | 0o700, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT
        )
        with patch.object(Path, "lstat", return_value=info), patch.object(
            Path, "mkdir", side_effect=AssertionError
        ):
            for path in (self.state, self.state / "runtime"):
                with self.assertRaisesRegex(RuntimeProblem, "without links"):
                    _directory(path)

    def test_copied_state_cannot_be_rebound_to_another_project(self):
        other = self.root / "second"
        other.mkdir()
        foreign = Runtime(self.state, project=other)
        shutil.copyfile(self.r._path, foreign._path)
        with self.assertRaises(RuntimeProblem):
            Runtime(self.state, project=other)

    def test_deferred_jobs_report_unfinished_state(self):
        r, t = self.r, self.t
        r.check(t, "manifest", kind="json")
        r.schedule(t, after=60)
        result = self.run_files()
        self.assertEqual(result["exit_reason"], "scheduled")
        self.assertEqual(result["deferred_seconds"], 60)
        self.assertEqual(result["job_counts"], {"queued": 1})
        self.assertFalse(result["ready_to_close"])
        self.assertEqual(result["checks"], [])

    def test_task_cursor_with_equal_timestamps(self):
        identifiers = {self.t}
        for _ in range(100):
            identifiers.add(self.r.persist("Another item")["task_id"])
        first = self.r.status()
        second = self.r.status(before=first["next_before"])
        last = self.r.status(before=second["next_before"])
        self.assertFalse(last["more"])
        self.assertEqual(len(last["tasks"]), 1)
        combined = first["tasks"] + second["tasks"] + last["tasks"]
        self.assertEqual({entry["task_id"] for entry in combined}, identifiers)

    def test_refuse_nonempty_unrelated_database_without_writes(self):
        other = self.root / "unrelated"
        other.mkdir()
        path = Runtime(self.state, project=other)._path
        path.unlink()
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE saved_notes(note TEXT)")
            db.execute("INSERT INTO saved_notes VALUES('keep')")
            db.commit()
        path.chmod(0o600)
        old = path.read_bytes()
        with self.assertRaisesRegex(RuntimeProblem, "unknown"):
            Runtime(self.state, project=other)
        self.assertEqual(path.read_bytes(), old)

    def test_v1_migration_preserves_results_but_requires_recheck(self):
        path = self.r._path
        path.unlink()
        with closing(sqlite3.connect(path)) as db:
            for statement in _SCHEMA_V1:
                db.execute(statement)
            db.execute(
                "INSERT INTO tasks(task_id,objective,project,state,profile,created,due)"
                " VALUES(?, 'legacy', ?, 'active','faster',0,0)",
                (self.t, str(self.root.resolve())),
            )
            db.execute(
                "INSERT INTO jobs(task_id,job_id,kind,label,state,result,attempt)"
                " VALUES(?,1,'json','old.json','accepted','prior pass',1)", (self.t,)
            )
            db.commit()
        path.chmod(0o600)
        (self.root / "old.json").write_text("{}")
        r = self.open()
        self.assertEqual(r.status(self.t)["jobs"][0]["result"], "prior pass")
        with self.assertRaisesRegex(RuntimeProblem, "stale"):
            r.close(self.t, "No digest")
        r.recheck(self.t, 1)
        self.assertTrue(r.run(self.t)["ready_to_close"])
        self.assertEqual(self.open().close(self.t, "Reviewed")["state"], "completed")

    def test_recheck_fences_only_transitive_dependants(self):
        r, t = self.r, self.t
        (self.root / "file").write_text("{}")
        r.check(t, "file", kind="json")
        r.delegate(t, "Write", worker="a", depends_on=[1])
        r.delegate(t, "Summarize", worker="b", depends_on=[2])
        r.delegate(t, "Publish review", worker="c", depends_on=[2])
        r.delegate(t, "Unrelated", worker="d")
        self.run_files()
        author = r.claim(t, "a")
        r.finish(t, 2, author["lease"], "Version one")
        r.review(t, 2, 1, "peer", "checked", accept=True)
        submission = r.claim(t, "b")
        r.finish(t, 3, submission["lease"], "Draft")
        pending = r.claim(t, "c")
        unrelated = r.claim(t, "d")
        old = r.events(t)["events"]
        self.assertEqual(r.recheck(t, 1)["requeued"], [1, 2, 3, 4])
        self.assertEqual(r.events(t)["events"][:len(old)], old)
        with self.assertRaises(LostLease):
            r.finish(t, 4, pending["lease"], "obsolete")
        with self.assertRaises(RuntimeProblem):
            r.review(t, 3, 1, "peer", "obsolete", accept=True)
        r.finish(t, 5, unrelated["lease"], "independent")
        self.assertFalse(r.claim(t, "a")["claimed"])
        self.assertEqual([j["state"] for j in r.status(t)["jobs"]], ["queued"]*4 + ["submitted"])

    def test_interrupt_during_final_rehash_pauses_without_replay(self):
        r, t = self.r, self.t
        (self.root / "file").write_text("{}")
        r.check(t, "file", kind="json")
        with patch("agent_extensions.runtime._evidence.inspect_file", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_files()
        saved = self.open().status(t)
        self.assertEqual(saved["state"], "paused")
        self.assertEqual(saved["jobs"][0]["state"], "accepted")
        r.resume(t)
        result = self.run_files()
        self.assertEqual(result["checks"], [])
        self.assertTrue(result["ready_to_close"])

    def test_final_rehash_interrupt_must_not_pause_replacement_epoch(self):
        r, t = self.r, self.t
        (self.root / "file").write_text("{}")
        r.check(t, "file", kind="json")

        def replace(*args):
            other = self.open()
            other.pause(t)
            other.resume(t)
            raise KeyboardInterrupt

        with patch("agent_extensions.runtime._evidence.inspect_file", replace):
            with self.assertRaises(KeyboardInterrupt):
                self.run_files()
        saved = self.open().status(t)
        self.assertEqual(saved["state"], "active")
        self.assertEqual(saved["epoch"], 2)
        self.assertEqual(self.run_files()["checks"], [])

    def test_ordinary_status_never_opens_an_artifact(self):
        r, t = self.r, self.t
        (self.root / "file").write_text("{}")
        r.check(t, "file", kind="json")
        self.run_files()
        with patch("agent_extensions.runtime._evidence.inspect_file", side_effect=AssertionError):
            self.assertIn("tasks", r.status())
            self.assertEqual(r.status(t)["readiness"], "verification_required")
            with self.assertRaises(RuntimeProblem):
                r.status(verify_files=True)

    def test_task_change_during_file_revalidation_prevents_close(self):
        r, t = self.r, self.t
        (self.root / "file").write_text("{}")
        r.check(t, "file", kind="json")
        self.run_files()

        def revise(*args):
            result = inspect_file(*args)
            self.open().delegate(t, "New review")
            return result

        with patch("agent_extensions.runtime._evidence.inspect_file", revise):
            with self.assertRaises(RuntimeProblem):
                r.close(t, "Premature")
        self.assertEqual(r.status(t)["state"], "active")

    def test_checkpoint_during_rehash_invalidates_close_only_for_its_task(self):
        r, t = self.r, self.t
        other = r.persist("Independent")["task_id"]
        (self.root / "file").write_text("{}")
        r.check(t, "file", kind="json")
        self.run_files()

        def revise(*args):
            result = inspect_file(*args)
            self.open().checkpoint(target, "Pending revision")
            return result

        with patch("agent_extensions.runtime._evidence.inspect_file", revise):
            target = t
            with self.assertRaisesRegex(RuntimeProblem, "task changed"):
                r.close(t, "Premature")
            self.assertEqual(self.open().status(t)["note"], "Pending revision")
            self.assertEqual(r.status(t)["state"], "active")
            target = other
            self.assertEqual(r.close(t, "Reconsidered")["state"], "completed")

    def test_checkpoint_between_rehash_and_commit_fences_signoff(self):
        r, t = self.r, self.t
        (self.root / "file").write_text("{}")
        r.check(t, "file", kind="json")
        self.run_files()
        transition = r._transition

        def revise(*args, **kwargs):
            self.open().checkpoint(t, "Updated requirement")
            return transition(*args, **kwargs)

        with patch.object(r, "_transition", revise):
            with self.assertRaisesRegex(RuntimeProblem, "task changed"):
                r.close(t, "Premature")
        self.assertEqual(self.open().status(t)["state"], "active")
        self.assertEqual(self.open().events(t)["events"][-1]["detail"], "Updated requirement")
        self.assertEqual(r.close(t, "Reviewed again")["state"], "completed")

    def test_event_pagination(self):
        r, t = self.r, self.t
        for i in range(100):
            r.checkpoint(t, f"progress {i}")
        first = r.events(t)
        second = r.events(t, since=first["events"][-1]["event_id"])
        self.assertTrue(first["more"])
        self.assertFalse(second["more"])
        self.assertEqual([e["detail"] for e in second["events"]], ["progress 99"])

    def test_durable_dependency_review_correction_and_close(self):
        r, t = self.r, self.t
        r.delegate(t, "Review unit outcomes", worker="Alpha")
        r.delegate(t, "Summarize", worker="Beta", depends_on=[1, 1])
        self.assertFalse(r.claim(t, "beta")["claimed"])
        r.checkpoint(t, "Contract version 1")
        first = r.claim(t, "alpha")
        self.assertEqual(first["task_note"], "Contract version 1")
        r.finish(t, 1, first["lease"], "no evidence")
        self.assertFalse(r.claim(t, "beta")["claimed"])
        with self.assertRaises(RuntimeProblem):
            r.close(t, "we are done")
        with self.assertRaises(RuntimeProblem):
            r.review(t, 1, 1, "ALPHA", "accept", accept=True)
        r.review(t, 1, 1, "reviewer", "Provide suite evidence", accept=False)
        second = self.open().claim(t, "alpha")
        self.assertEqual(second["feedback"], "Provide suite evidence")
        r.finish(t, 1, second["lease"], "three cases")
        with self.assertRaises(RuntimeProblem):
            r.review(t, 1, 1, "reviewer", "obsolete", accept=True)
        r.review(t, 1, 2, "reviewer", "checked three cases", accept=True)
        next_claim = self.open().claim(t, "beta")
        self.assertEqual(next_claim["prerequisites"], [{"job_id": 1, "result": "three cases"}])
        r.finish(t, 2, next_claim["lease"], "all cases accounted for")
        r.review(t, 2, 1, "reviewer", "checked summary", accept=True)
        self.assertTrue(self.open().status(t)["ready_to_close"])
        self.assertEqual(r.close(t, "scope covered")["state"], "completed")
        with self.assertRaises(RuntimeProblem):
            r.resume(t)
        with self.assertRaises(RuntimeProblem):
            r.delegate(t, "late")

    def test_lost_lease_and_renewal(self):
        r, t = self.r, self.t
        r.delegate(t, "Write")
        first = r.claim(t, "author")
        self.now += 7
        r.checkpoint(t, "outline", job_id=1, lease=first["lease"])
        with self.assertRaises(RuntimeProblem):
            r.checkpoint(t, "outline", job_id=1, lease=first["lease"])
        self.now += 3
        self.assertFalse(self.open().claim(t, "other")["claimed"])
        self.now += 7  # exactly at the renewed lease boundary
        self.assertEqual(r.status(t)["jobs"][0]["state"], "expired")
        with self.assertRaises(LostLease):
            r.finish(t, 1, first["lease"], "late")
        second = self.open().claim(t, "other")
        self.assertEqual(second["note"], "outline")
        self.assertNotEqual(first["lease"], second["lease"])
        with self.assertRaises(LostLease):
            r.checkpoint(t, "old checkpoint", job_id=1, lease=first["lease"])
        r.finish(t, 1, second["lease"], "ready")

    def test_repeated_interruptions_block_until_retry(self):
        r, t = self.r, self.t
        r.delegate(t, "Draft")
        for attempt in range(1, 4):
            claim = self.open().claim(t, "w")
            self.assertEqual(claim["attempt"], attempt)
            self.now += 11
        self.assertEqual(r.recover(t)["expired"], 1)
        self.assertEqual(r.status(t)["jobs"][0]["state"], "blocked")
        self.assertFalse(r.claim(t, "w")["claimed"])
        r.retry(t, 1)
        self.assertEqual(r.claim(t, "w")["attempt"], 4)

    def test_task_id_scope_and_cycle_rejection(self):
        r, t = self.r, self.t
        for dependency in (0, 1, 2, -1, True):
            with self.assertRaises(RuntimeProblem):
                r.delegate(t, "self or future", depends_on=[dependency])
        r.delegate(t, "A")
        other = r.persist("Elsewhere", project=self.root)["task_id"]
        with self.assertRaises(RuntimeProblem):
            r.delegate(other, "B", depends_on=[1])
        r.delegate(other, "C")
        first = r.claim(t, "agent")
        r.claim(other, "agent")
        with self.assertRaises(LostLease):
            r.finish(other, 1, first["lease"], "mix-up")
        self.assertEqual(len(r.status()["tasks"]), 2)

    def test_parallel_claims_serialize_and_respect_capacity(self):
        r, t = self.r, self.t
        for _ in range(8):
            r.delegate(t, "Review")
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            claims = list(pool.map(lambda n: self.open().claim(t, f"w{n}"), range(16)))
        claimed = [item for item in claims if item["claimed"]]
        self.assertEqual(len(claimed), 4)
        self.assertEqual({c["job_id"] for c in claimed}, {1, 2, 3, 4})
        self.assertEqual({c["reason"] for c in claims if not c["claimed"]}, {"capacity"})
        r.profile(t, "slower")
        self.now += 3
        self.assertEqual(r.claim(t, "w")["reason"], "capacity")

    def test_profile_spacing_and_schedule(self):
        r, t = self.r, self.t
        for _ in range(4):
            r.delegate(t, "Review")
        r.schedule(t, after=5)
        r.profile(t, "slower")
        self.assertEqual(r.claim(t, "w")["reason"], "scheduled")
        self.now += 5
        first = r.claim(t, "w")
        r.finish(t, 1, first["lease"], "ready")
        self.assertEqual(r.claim(t, "w")["wait_seconds"], 2)
        r.profile(t, "normal")
        self.assertEqual(r.claim(t, "w")["wait_seconds"], 0.25)
        self.now += 0.25
        self.assertTrue(r.claim(t, "w")["claimed"])
        r.profile(t, "faster")
        self.assertTrue(r.claim(t, "w")["claimed"])

    def test_live_faster_to_slower_keeps_running_checks_and_paces_new_leases(self):
        r, t = self.r, self.t
        started_at = self.now
        fixtures = []
        for n in range(1, 7):
            label = f"switch-{n}.bin"
            sample = bytes([n]) * 1024
            (self.root / label).write_bytes(sample)
            digest = hashlib.sha256(sample).hexdigest()
            r.check(t, label, kind="sha256", expected=digest)
            fixtures.append((label, digest))

        epoch = r.status(t)["epoch"]

        def claim():
            # A distinct Runtime connection exercises actual persisted admission.
            return self.open()._claim(t, "local-check", epoch=epoch)

        held = [claim() for _ in range(4)]  # Tokens stay in-process.
        self.assertEqual([item["job_id"] for item in held], [1, 2, 3, 4])
        self.assertEqual([item["task_leases"] for item in held], [1, 2, 3, 4])
        entered = [threading.Event() for _ in held]
        release = [threading.Event() for _ in held]

        def guarded_check(root, current, guard):
            n = current["job_id"] - 1
            guard()  # Real ownership passed before the controller switches.
            entered[n].set()
            if not release[n].wait(10):
                raise AssertionError("test did not release the local check")
            return inspect_file(root, current, guard)

        with patch.object(_runner, "inspect_file", guarded_check), \
                concurrent.futures.ThreadPoolExecutor(4) as pool:
            futures = [pool.submit(_runner._execute, r, self.root, item) for item in held]
            try:
                for entry in entered:
                    self.assertTrue(entry.wait(10))
                self.now = started_at + 0.5
                slower = self.open().profile(t, "slower")
                self.assertEqual((slower["concurrency"], slower["spacing_seconds"]), (1, 2.0))
                status = r.status(t)
                self.assertEqual(status["epoch"], epoch)
                self.assertEqual([j["state"] for j in status["jobs"]], ["running"] * 4 + ["queued"] * 2)
                self.assertEqual([j["expires"] for j in status["jobs"][:4]], [j["expires"] for j in held])
                self.assertEqual(claim(), {"claimed": False, "reason": "capacity"})

                self.now = started_at + 1.5
                for event, future in zip(release[:3], futures[:3]):
                    event.set()
                    self.assertEqual(future.result(timeout=10)["state"], "accepted")
                self.assertEqual(claim(), {"claimed": False, "reason": "capacity"})

                self.now = started_at + 1.75
                release[3].set()
                self.assertEqual(futures[3].result(timeout=10)["state"], "accepted")
                self.assertEqual(claim(), {"claimed": False, "reason": "paced", "wait_seconds": 0.25})
            finally:
                for event in release:
                    event.set()

        self.now = started_at + 2.0
        fifth = claim()
        self.assertEqual((fifth["job_id"], fifth["task_leases"]), (5, 1))
        self.assertEqual(claim(), {"claimed": False, "reason": "capacity"})
        self.now = started_at + 4.0  # Pacing has elapsed, but fifth still owns the slot.
        self.assertEqual(claim(), {"claimed": False, "reason": "capacity"})
        self.assertEqual(_runner._execute(r, self.root, fifth)["state"], "accepted")
        sixth = claim()
        self.assertEqual((sixth["job_id"], sixth["task_leases"]), (6, 1))
        self.assertEqual(_runner._execute(r, self.root, sixth)["state"], "accepted")
        report = r.run(t)
        self.assertEqual(report["checks"], [])  # Freshness only; no replay or discarded work.
        self.assertEqual(report["verified_checks"], list(range(1, 7)))
        self.assertEqual(report["stale_checks"], [])
        self.assertTrue(report["ready_to_close"])
        self.assertEqual(report["exit_code"], 0)
        jobs = r.status(t)["jobs"]
        self.assertEqual([(j["state"], j["attempt"], j["result"]) for j in jobs],
                         [("accepted", 1, "sha256 passed; 1024 bytes")] * 6)
        with transaction(r._path, write=False) as db:
            self.assertEqual(snapshot(db, t).files,
                             tuple((jid, label, digest)
                                   for jid, (label, digest) in enumerate(fixtures, 1)))
        events = r.events(t)["events"]
        self.assertFalse({"expired", "requeued", "paused"} & {event["event"] for event in events})
        self.assertEqual(
            [(row["job_id"], row["at"] - started_at) for row in events if row["event"] == "claimed"],
            [(1, 0), (2, 0), (3, 0), (4, 0), (5, 2), (6, 4)],
        )

    def test_pause_resume_and_terminal_stop_fence_claims(self):
        r, t = self.r, self.t
        r.delegate(t, "Draft")
        first = r.claim(t, "w")
        r.pause(t)
        self.assertFalse(self.open().claim(t, "w")["claimed"])
        r.resume(t)
        second = self.open().claim(t, "w")
        with self.assertRaises(LostLease):
            r.finish(t, 1, first["lease"], "old")
        r.stop(t)
        with self.assertRaises(LostLease):
            r.finish(t, 1, second["lease"], "late")
        with self.assertRaises(RuntimeProblem):
            r.resume(t)
        self.assertEqual(self.open().status(t)["jobs"][0]["state"], "cancelled")

    def test_no_cleartext_lease_in_status_events_or_database(self):
        r, t = self.r, self.t
        r.delegate(t, "Draft")
        token = r.claim(t, "w")["lease"]
        with self.assertRaises(RuntimeProblem):
            r.checkpoint(t, token)
        self.assertNotIn(token, json.dumps(r.status(t)))
        self.assertNotIn(token, json.dumps(r.events(t)))
        self.assertNotIn(token.encode(), r._path.read_bytes())
        if os.name == "posix":
            self.assertEqual(r._path.stat().st_mode & 0o777, 0o600)

    def test_file_jobs_do_not_execute_assignments(self):
        r, t = self.r, self.t
        payload = b'{"name": 1}'
        path = self.root / "manifest.json"
        path.write_bytes(payload)
        r.check(t, "manifest.json", kind="json")
        r.check(t, "manifest.json", kind="sha256", expected=hashlib.sha256(payload).hexdigest(),
                depends_on=[1])
        r.delegate(t, "Review details", depends_on=[2])
        self.assertEqual([c["state"] for c in self.run_files()["checks"]], ["accepted"] * 2)
        self.assertEqual(self.run_files()["checks"], [])
        self.assertEqual(r.status(t)["jobs"][2]["state"], "queued")
        self.assertEqual(r.claim(t, "reviewer")["job_id"], 3)
        with self.assertRaises(RuntimeProblem):
            r.run(t, project=self.state)

    def test_bounded_checks_block_without_echoing_contents(self):
        r, t = self.r, self.t
        for i, data in enumerate((b'{"dup":1,"dup":2}', b'NaN', b'1e999', b'NOT_PRIVATE_OUTPUT',
                                  b'"' + b'a'*1048576 + b'"', b'['*5000)):
            name = f"{i}.json"
            (self.root / name).write_bytes(data)
            r.check(t, name, kind="json")
        r.check(t, "3.json", kind="sha256", expected="0"*64)
        self.assertEqual([j["state"] for j in self.run_files()["checks"]], ["blocked"] * 7)
        self.assertNotIn("NOT_PRIVATE_OUTPUT", json.dumps(r.events(t)))
        r.retry(t, 1)
        (self.root / "0.json").write_text("{}")
        self.assertEqual(self.run_files()["checks"][0]["state"], "accepted")

    def test_busy_start_of_finish_is_reported_without_changing_the_lease(self):
        r,t = self.r,self.t
        r.delegate(t, "Review a synthetic artifact")
        claim = r.claim(t, "reviewer")
        real_connect = sqlite3.connect

        def short_wait(path, **kwargs):
            return real_connect(path, **dict(kwargs, timeout=0.05))

        args = SimpleNamespace(runtime_action="submit", state_dir=self.state,
                               task_id=t, job_id=claim["job_id"], result="Local receipt text")
        with closing(real_connect(r._path, isolation_level=None)) as holder:
            holder.execute("BEGIN IMMEDIATE")
            with patch.object(_store.sqlite3, "connect", side_effect=short_wait), \
                    patch.object(cli, "Runtime", return_value=r), \
                    patch.object(cli, "_read_lease", return_value=claim["lease"]):
                response = cli._handle(args)
            holder.rollback()
        self.assertEqual(response["exit_code"], 2)
        recorded = response["storage_contention"]
        self.assertEqual((recorded["phase"], recorded["sqlite_result"], recorded["transaction_outcome"]),
                         ("begin", "SQLITE_BUSY", "not_started"))
        self.assertGreaterEqual(recorded["phase_elapsed_ms"], 0)
        self.assertEqual(recorded["sqlite_errorcode"] & 0xff, sqlite3.SQLITE_BUSY)
        self.assertNotIn(str(self.state), json.dumps(response))
        self.assertNotIn(claim["lease"], json.dumps(response))
        latest = r.status(t)["jobs"][0]
        self.assertEqual((latest["state"], latest["expires"], latest["result"]),
                         ("running", claim["expires"], None))
        self.assertEqual(r.recover(t)["expired"], 0)
        self.now += 11
        self.assertEqual(r.recover(t)["expired"], 1)

    def test_busy_commit_rolls_back_one_body_without_replaying(self):
        r,t = self.r,self.t
        real_connect = sqlite3.connect
        calls = []

        def short_wait(path, **kwargs):
            return real_connect(path, **dict(kwargs, timeout=0.05))

        with closing(real_connect(r._path, isolation_level=None)) as reader:
            reader.execute("BEGIN")
            before = reader.execute("SELECT objective FROM tasks WHERE task_id=?", (t,)).fetchone()[0]
            with patch.object(_store.sqlite3, "connect", side_effect=short_wait):
                with self.assertRaises(_store.StorageContention) as raised:
                    with transaction(r._path) as db:
                        calls.append("body")
                        db.execute("UPDATE tasks SET objective='uncommitted fixture' WHERE task_id=?", (t,))
            reader.rollback()
        report = raised.exception.receipt()["storage_contention"]
        self.assertEqual((report["phase"], report["sqlite_result"], report["transaction_outcome"]),
                         ("commit", "SQLITE_BUSY", "rolled_back"))
        self.assertEqual(calls, ["body"])
        self.assertEqual(r.status(t)["objective"], before)

    def test_json_depth_limit_ignores_quoted_brackets(self):
        r, t = self.r, self.t
        for index, depth in enumerate((128, 129)):
            content = "[" * depth + json.dumps('"[' * 500) + "]" * depth
            name = f"{index}.json"
            (self.root / name).write_text(content)
            r.check(t, name, kind="json")
        checks = self.run_files()["checks"]
        self.assertEqual([j["state"] for j in checks], ["accepted", "blocked"])

    def test_guarded_paths_and_types(self):
        r, t = self.r, self.t
        for name in ("", "../out", "/root", "sub/.env", "a//b", "NUL.txt", "COM1", "a/"*32 + "b", "C:foo", "a\\b"):
            with self.assertRaises(RuntimeProblem):
                r.check(t, name, kind="json")
        for kind in ("unrecognized", "sha256"):
            with self.assertRaises(RuntimeProblem):
                r.check(t, "file", kind=kind)
        for value in (-1, True, float("inf"), float("nan")):
            with self.assertRaises(RuntimeProblem):
                r.schedule(t, after=value)

    @unittest.skipUnless(os.name == "posix", "POSIX file semantics")
    def test_link_and_non_regular_checks(self):
        r, t = self.r, self.t
        valid = self.root / "valid"
        valid.write_text("{}")
        (self.root / "link").symlink_to(valid)
        (self.root / "dir").symlink_to(self.root, target_is_directory=True)
        os.mkfifo(self.root / "fifo")
        for name in ("link", "dir/valid", "fifo"):
            r.check(t, name, kind="json")
        self.assertEqual([c["state"] for c in self.run_files()["checks"]], ["blocked"]*3)

    @unittest.skipUnless(os.name == "posix", "POSIX file semantics")
    def test_private_store_rejects_links_and_wrong_version(self):
        link = self.root / "linked"
        link.symlink_to(self.state, target_is_directory=True)
        with self.assertRaises(RuntimeProblem):
            Runtime(link)
        with sqlite3.connect(self.r._path) as db:
            db.execute("PRAGMA user_version=999")
        db.close()
        with self.assertRaises(RuntimeProblem):
            self.open()

    def test_old_runner_cannot_dispatch_after_fast_pause_resume(self):
        r, t = self.r, self.t
        r.profile(t, "slower")
        (self.root / "manifest").write_text("{}")
        for _ in range(2):
            r.check(t, "manifest", kind="json")
        started, restart = threading.Event(), threading.Event()

        def delayed(*args):
            started.set()
            self.assertTrue(restart.wait(5))
            return inspect_file(*args)

        with patch("agent_extensions.runtime._runner.inspect_file", delayed):
            with concurrent.futures.ThreadPoolExecutor(1) as pool:
                result = pool.submit(self.run_files)
                self.assertTrue(started.wait(5))
                self.open().pause(t)
                self.open().resume(t)
                self.now += 5
                restart.set()
                self.assertEqual(result.result(timeout=5)["checks"][0]["state"], "interrupted")
        jobs = r.status(t)["jobs"]
        self.assertEqual([j["state"] for j in jobs], ["queued", "queued"])
        self.assertEqual([j["attempt"] for j in jobs], [1, 0])

    def test_parallel_local_jobs_really_overlap(self):
        r, t = self.r, self.t
        (self.root / "manifest").write_text("{}")
        for _ in range(4):
            r.check(t, "manifest", kind="json")
        barrier = threading.Barrier(4, timeout=5)

        def parallel(*args):
            barrier.wait()
            return inspect_file(*args)

        with patch("agent_extensions.runtime._runner.inspect_file", parallel):
            self.assertEqual(len(self.run_files()["checks"]), 4)
        self.assertTrue(r.status(t, verify_files=True)["ready_to_close"])
