"""State/plan regression tests; installed Linux process qualification is separate."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sys
import time
import unittest
from unittest.mock import patch

from agent_extensions.runtime import _background, _background_cli, _resident
from agent_extensions.runtime._queue import Runtime
from agent_extensions.runtime._store import LostLease, RuntimeProblem, transaction


class BackgroundAvailabilityTests(unittest.TestCase):
    def test_platform_refusal_precedes_any_state_access(self):
        with TemporaryDirectory() as folder:
            absent = Path(folder) / "background-state"
            with patch.object(_background.sys, "platform", "win32"):
                with self.assertRaisesRegex(RuntimeProblem, "only.*Linux"):
                    _background.BackgroundRuntime(absent, project=folder, create=True)
            self.assertFalse(absent.exists())

    @unittest.skipUnless(sys.platform in ("linux", "darwin", "win32"), "requires Linux, macOS or Windows")
    def test_public_cli_background_plans_on_linux_or_refuses_on_native_non_linux(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve(strict=True)
            project, home, state = (root / name for name in ("project", "home", "background-state"))
            project.mkdir()
            home.mkdir()
            artifact = project / "fixture.json"
            original = b'{"fixture":true}\n'
            artifact.write_bytes(original)
            env = {
                "HOME": str(home), "USERPROFILE": str(home), "PATH": str(home),
                "PYTHONNOUSERSITE": "1",
                # Detached wheel CI has no checkout source and loads the installed copy.
                "PYTHONPATH": str(Path(_background.__file__).resolve().parents[2]),
            }
            if os.name == "nt" and (system_root := os.environ.get("SystemRoot")):
                env["SystemRoot"] = system_root
            command = (sys.executable, "-P", "-B", "-m", "agent_extensions", "--state-dir",
                       str(state), "runtime", "background", "--project", str(project))
            def invoke(*args, expected=0):
                result = subprocess.run(
                    [*command, *args], cwd=project, env=env, stdin=subprocess.DEVNULL,
                    capture_output=True, encoding="utf-8", timeout=15,
                )
                self.assertEqual(result.returncode, expected, (result.stdout, result.stderr))
                self.assertEqual(result.stderr, "")
                return json.loads(result.stdout)

            if sys.platform == "linux":
                tid = invoke("create", "Synthetic background plan fixture")["task_id"]
                selected = invoke("check", tid, artifact.name, "--valid-json")["job_id"]
                other = project / "unselected.json"
                other.write_bytes(b'{"fixture":false}\n')
                invoke("check", tid, other.name, "--valid-json")

                def snapshot():
                    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}

                before = snapshot()
                database, = state.rglob("*.sqlite3")
                self.assertTrue(database.is_relative_to(state / "background-checks-v4"))
                self.assertEqual(set(before), {
                    artifact.relative_to(root), other.relative_to(root), database.relative_to(root),
                })
                plan = invoke("plan", tid, "--job", str(selected), "--max-seconds", "5")
                self.assertEqual(plan["plan_status"], "qualified_for_confirmation")
                self.assertEqual(plan["mode"], "read_only_plan")
                self.assertEqual(plan["requested_checks"], [{
                    "job_id": selected, "relative_file": artifact.name, "check": "json",
                    "expected_sha256": None, "disposition": "would_check",
                }])
                self.assertIs(plan["launch_authorized"], False)
                self.assertIs(plan["artifact_contents_read"], False)
                self.assertRegex(plan["confirm_plan_sha256"], r"^[0-9a-f]{64}$")
                self.assertEqual(invoke("receipts", tid)["receipts"], [])
                self.assertEqual(snapshot(), before)
                return

            synthetic_id = "0" * 32
            for args in (
                ("create", "Synthetic refused background check"),
                ("start", synthetic_id, "--job", "1", "--max-seconds", "5",
                 "--confirm-plan", "0" * 64, "--receipt-id", synthetic_id),
                ("wait", synthetic_id, "--max-seconds", "1"),
            ):
                with self.subTest(verb=args[0]):
                    self.assertFalse(state.exists())
                    self.assertEqual(invoke(*args, expected=2), {
                        "error": "background file checks are qualified only on supported Linux installations",
                        "exit_code": 2,
                    })
                    self.assertEqual({p.name for p in root.iterdir()}, {"home", "project"})
                    self.assertFalse(list(home.iterdir()))
                    self.assertEqual(list(project.iterdir()), [artifact])
                    self.assertEqual(artifact.read_bytes(), original)


@unittest.skipUnless(sys.platform == "linux", "background state/control feature is Linux-only")
class BackgroundScopeTests(unittest.TestCase):
    def setUp(self):
        self.area = TemporaryDirectory()
        self.addCleanup(self.area.cleanup)
        self.root = Path(self.area.name)
        self.project = self.root / "project"
        self.project.mkdir(mode=0o755)
        self.state = self.root / "state"
        self.runtime = _background.BackgroundRuntime(self.state, project=self.project, create=True)
        self.task = self.runtime.persist("synthetic output check")["task_id"]
        self.runtime.check(self.task, "not-read.json", kind="json")
        self.runtime.check(self.task, "not-read.bin", kind="sha256", expected="1"*64, depends_on=[1])

    def test_plan_is_non_mutating_and_binds_dependencies_scope_budget_and_epoch(self):
        unplanned = self.runtime._path.read_bytes()
        with self.assertRaisesRegex(RuntimeProblem, "requires explicit selection"):
            _background.plan(self.runtime, self.task, [2], 5)
        first = _background.plan(self.runtime, self.task, [2,1], 5)
        self.assertEqual(first, _background.plan(self.runtime, self.task, [1,2], 5.0))
        self.assertNotEqual(first, _background.plan(self.runtime, self.task, [1,2], 6))
        self.assertEqual(first["plan_status"], "qualified_for_confirmation")
        self.assertFalse(first["launch_authorized"])
        self.assertFalse(first["artifact_contents_read"])
        self.assertEqual(self.runtime._path.read_bytes(), unplanned)
        self.runtime.pause(self.task)
        self.runtime.resume(self.task)
        with self.assertRaisesRegex(RuntimeProblem, "plan changed"):
            _background.issue(self.runtime, self.task, [1,2], 5,
                              confirmed_plan=first["confirm_plan_sha256"])
        self.assertFalse(_background.receipts(self.runtime, self.task)["receipts"])

    def test_namespace_does_not_create_or_adopt_foreground_state(self):
        ordinary = Runtime(self.state, project=self.project)
        tid = ordinary.persist("ordinary synthetic task")["task_id"]
        exact = ordinary._path.read_bytes()
        self.assertNotEqual(ordinary._path, self.runtime._path)
        with self.assertRaisesRegex(RuntimeProblem, "unknown task"):
            self.runtime.pause(tid)
        with self.assertRaisesRegex(RuntimeProblem, "unknown task"):
            ordinary.stop(self.task)
        self.runtime.stop(self.task)
        self.assertEqual(self.runtime.status(self.task)["state"], "stopped")
        self.assertEqual(ordinary._path.read_bytes(), exact)

    def test_current_v4_schema_refuses_repair_and_permissions(self):
        with transaction(self.runtime._path) as db:
            db.execute("PRAGMA user_version=3")
        exact = self.runtime._path.read_bytes()
        with self.assertRaisesRegex(RuntimeProblem, "no migration or repair"):
            _background.BackgroundRuntime(self.state, project=self.project, create=True)
        self.assertEqual(self.runtime._path.read_bytes(), exact)
        os.chmod(self.runtime._path, 0o644)
        with self.assertRaisesRegex(RuntimeProblem, "must be private"):
            _background.BackgroundRuntime(self.state, project=self.project, create=True)
        self.assertEqual(self.runtime._path.stat().st_mode & 0o777, 0o644)

    def test_catalog_refuses_cross_task_cursor_and_keeps_one_issued_record(self):
        f = _background.plan(self.runtime, self.task, [1], 5)["confirm_plan_sha256"]
        known = "a"*32
        ticket = _background.issue(self.runtime, self.task, [1], 5, confirmed_plan=f, request_id=known)
        with self.assertRaisesRegex(RuntimeProblem, "inspect it instead"):
            _background.issue(self.runtime, self.task, [1], 5, confirmed_plan=f, request_id=known)
        other = self.runtime.persist("different task")["task_id"]
        baseline = self.runtime._path.read_bytes()
        with self.assertRaisesRegex(RuntimeProblem, "not from this task"):
            _background.receipts(self.runtime, other, before=known)
        queued = _background.receipts(self.runtime, self.task)
        self.assertEqual([r["request_id"] for r in queued["receipts"]], [known])
        report = _background.receipt(self.runtime, known)
        self.assertEqual((report["admission"], report["spawn_observed"], report["generation"]),
                         ("issued", False, None))
        self.assertNotIn(ticket.proof.hex(), json.dumps([report, queued]))
        self.assertEqual(self.runtime._path.read_bytes(), baseline)


    def test_background_status_labels_verification_not_signoff(self):
        tid = self.runtime.persist("single checked result")["task_id"]
        (self.project / "one.json").write_text('{"ok":true}', encoding="utf-8")
        self.runtime.check(tid, "one.json", kind="json")
        reviewed = _background.plan(self.runtime, tid, [1], 12)
        ticket = _background.issue(self.runtime, tid, [1], 12,
                                   confirmed_plan=reviewed["confirm_plan_sha256"])
        _background.observe_spawn(self.runtime, ticket.request_id)
        denial, permit, skipped = _background.admit(self.runtime, ticket.request_id, ticket.proof)
        self.assertIsNone(denial)
        self.assertEqual(_resident._drive(self.runtime, permit, skipped)["reason"], "drained")
        args = SimpleNamespace(background_action="status", state_dir=self.state,
                               project=self.project, task_id=tid, verify_files=False)
        historical = _background_cli.handle(args)
        self.assertFalse(historical["all_enrolled_checks_verified"])
        self.assertEqual(historical["readiness"], "verification_required")
        args.verify_files = True
        fresh = _background_cli.handle(args)
        self.assertNotIn("ready_to_close", fresh)
        self.assertTrue(fresh["all_enrolled_checks_verified"])
        self.assertEqual(fresh["verified_checks"], [1])
        self.assertEqual(fresh["state"], "active")

    def test_replaced_expired_authority_leaves_a_truthful_old_receipt(self):
        clock = [time.time(), time.monotonic()]
        self.runtime._clock = lambda: clock[0]

        def admit_one():
            reviewed = _background.plan(self.runtime, self.task, [1], 12)
            ticket = _background.issue(self.runtime, self.task, [1], 12,
                                       confirmed_plan=reviewed["confirm_plan_sha256"])
            _background.observe_spawn(self.runtime, ticket.request_id)
            denial, permit, _ = _background.admit(self.runtime, ticket.request_id, ticket.proof)
            self.assertIsNone(denial)
            return ticket, permit

        with patch.object(_background.time, "monotonic", side_effect=lambda: clock[1]):
            first, old = admit_one()
            clock[0] += 6
            clock[1] += 6
            self.assertEqual(_background.receipt(self.runtime, first.request_id)["resident_observation"],
                             "expired")
            second, new = admit_one()
            self.assertEqual(new.generation, old.generation + 1)
            prior = _background.receipt(self.runtime, first.request_id)
            self.assertEqual(prior["durable_worker_terminal"], "superseded")
            self.assertEqual(prior["os_process_exit"], "not_observed")
            self.assertIsNone(prior["first_claim"])
            self.assertIsNone(_background.receipt(self.runtime, second.request_id)["durable_worker_terminal"])
            self.assertEqual(_background.receipts(self.runtime, self.task)["receipts"][1]
                             ["durable_worker_terminal"], "superseded")

    def test_slow_final_metadata_check_expires_before_admission(self):
        clock = [time.time(), time.monotonic()]
        self.runtime._clock = lambda: clock[0]
        with patch.object(_background.time, "monotonic", side_effect=lambda: clock[1]):
            review = _background.plan(self.runtime, self.task, [1], 12)
            ticket = _background.issue(self.runtime, self.task, [1], 12,
                                       confirmed_plan=review["confirm_plan_sha256"])
            _background.observe_spawn(self.runtime, ticket.request_id)
            original = self.runtime.scope_loss
            calls = []

            def delay_last_check(identities):
                result = original(identities)
                calls.append(result)
                if len(calls) == 2:
                    clock[0] += 3.1
                    clock[1] += 3.1
                return result

            with patch.object(self.runtime, "scope_loss", side_effect=delay_last_check):
                denial, permit, skipped = _background.admit(self.runtime, ticket.request_id, ticket.proof)
            self.assertEqual(calls, [None, None])
            self.assertEqual((denial, permit, skipped), ("startup_expired", None, []))
            after = _background.receipt(self.runtime, ticket.request_id)
            self.assertEqual(after["admission"], "denied")
            self.assertIsNone(after["generation"])
            self.assertIsNone(after["first_claim"])
            self.assertEqual(self.runtime.status(self.task)["jobs"][0]["attempt"], 0)

    def test_waiting_during_scope_does_not_accept_a_late_check(self):
        for operation in ("submit_first", "finish"):
            with self.subTest(operation=operation):
                clock = [time.time(), time.monotonic()]
                self.runtime._clock = lambda: clock[0]
                tid = self.runtime.persist("short synthetic scope")["task_id"]
                self.runtime.check(tid, "selected.json", kind="json")
                with patch.object(_background.time, "monotonic", side_effect=lambda: clock[1]):
                    review = _background.plan(self.runtime, tid, [1], 1)
                    ticket = _background.issue(self.runtime, tid, [1], 1,
                                               confirmed_plan=review["confirm_plan_sha256"])
                    _background.observe_spawn(self.runtime, ticket.request_id)
                    denial, permit, _ = _background.admit(self.runtime, ticket.request_id, ticket.proof)
                    self.assertIsNone(denial)
                    claim = self.runtime._claim(tid, permit.worker, epoch=permit.epoch, permit=permit)
                    self.assertTrue(claim["claimed"])
                    real_scope = self.runtime.scope_loss

                    def slow_scope(identities):
                        result = real_scope(identities)
                        clock[0] += 1.1
                        clock[1] += 1.1
                        return result

                    with patch.object(self.runtime, "scope_loss", side_effect=slow_scope):
                        if operation == "submit_first":
                            self.assertEqual(permit.attachment.before_submit(permit, claim), "deadline")
                        else:
                            with self.assertRaises(LostLease):
                                self.runtime._finish(tid, 1, claim["lease"], "checked",
                                                     passed=True, digest="7"*64, permit=permit)
                    self.assertFalse(_background.receipt(self.runtime, ticket.request_id)
                                     ["accepted_this_generation"])

    def test_blocked_scope_reports_fresh_enrollment_without_changed_history(self):
        with transaction(self.runtime._path) as db:
            db.execute("UPDATE jobs SET state='blocked' WHERE task_id=? AND job_id=1", (self.task,))
        original = self.runtime._path.read_bytes()
        for ids in ([1], [2], [1, 2]):
            with self.subTest(ids=ids), self.assertRaisesRegex(RuntimeProblem, "enroll a fresh check set"):
                _background.plan(self.runtime, self.task, ids, 5)
        self.assertEqual(original, self.runtime._path.read_bytes())
        self.assertEqual(_background.receipts(self.runtime, self.task)["receipts"], [])

    def test_expired_unsettled_claim_needs_explicit_pause_resume_and_new_plan(self):
        wall = time.time()
        self.runtime._clock = lambda: wall
        first = _background.plan(self.runtime, self.task, [1], 12)
        ticket = _background.issue(self.runtime, self.task, [1], 12,
                                   confirmed_plan=first["confirm_plan_sha256"])
        # Synthetic observation only; this unit test starts no process.
        _background.observe_spawn(self.runtime, ticket.request_id)
        refused, permit, _ = _background.admit(self.runtime, ticket.request_id, ticket.proof)
        self.assertIsNone(refused)
        claim = self.runtime._claim(self.task, permit.worker, epoch=permit.epoch, permit=permit)
        self.assertTrue(claim["claimed"])
        wall += 6.0
        report = self.runtime.status(self.task)
        self.assertEqual(report["jobs"][0]["state"], "expired")
        with self.assertRaisesRegex(RuntimeProblem, "pause and resume expired work"):
            _background.plan(self.runtime, self.task, [1], 12)
        self.runtime.pause(self.task)
        self.runtime.resume(self.task)
        renewed = _background.plan(self.runtime, self.task, [1], 12)
        self.assertEqual(renewed["plan_status"], "qualified_for_confirmation")
        self.assertNotEqual(renewed["confirm_plan_sha256"], first["confirm_plan_sha256"])
        current = self.runtime.status(self.task)
        self.assertEqual((current["jobs"][0]["state"], current["jobs"][0]["attempt"]), ("queued", 1))
        self.assertEqual(_background.receipt(self.runtime, ticket.request_id)["durable_worker_terminal"], "paused")
