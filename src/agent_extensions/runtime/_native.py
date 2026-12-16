"""Opt-in foreground native agent runs over existing task control and gates."""

from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import tempfile
import time

from ..evidence._input import SHA256, matches
from ..evidence.verification import prepare_manifest, verify_prepared

from . import _native_evidence
from ._checks import inspect_file
from ._native_turn import _usage, review_workspace, run_turn
from ._queue import _number
from ._store import LostLease, RuntimeProblem, job, record, task, transaction


# Minimum elapsed wall time from the prior turn's end to the next turn.
# Changing profile affects new admissions, never model inference.
_NATIVE_SPACING = {"slower": 10.0, "normal": 2.0, "faster": 0.0}


@contextmanager
def _lock(runtime):
    if os.name != "posix":
        raise RuntimeProblem("native Codex runs require POSIX supervision")
    import fcntl

    # Worktree-wide across task IDs and state directories. No lockfile inside
    # the project; a real advisory lock applies to the shared directory inode.
    fd = os.open(runtime.project, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeProblem("another native runner owns this worktree; use an isolated worktree") from None
        # Pass the descriptor to the trusted CLI so a crash before cleanup
        # does not make a still-live child eligible for concurrent replay.
        yield fd
    finally:
        os.close(fd)


def _row(db, tid):
    return db.execute("SELECT * FROM native_runs WHERE task_id=?", (tid,)).fetchone()


_PHASES = {
    "native_turn_admitted": "admitted_unobserved",
    "native_turn_started": "launched_unobserved",
    "native_admission_no_launch": "proven_not_launched",
    "native_admission_result_observed": "launched_result_observed",
    "native_admission_launch_unknown": "launch_unresolved",
}
_RECOVERY_GUIDANCE = (
    "Previous native work may have started without a saved session. Inspect agent-status "
    "and preserve the worktree and task history. After a manual checkpoint and review, "
    "start a separate task only if you intend a new native session."
)


def _admission_phase(db, tid, native):
    if native is None or native["turns_admitted"] == 0:
        return "none"
    placeholders = ",".join("?" for _ in _PHASES)
    event = db.execute(
        f"SELECT event FROM events WHERE task_id=? AND event IN ({placeholders}) "
        "ORDER BY event_id DESC LIMIT 1", (tid, *_PHASES),
    ).fetchone()
    return _PHASES[event["event"]] if event is not None else "legacy_unresolved"


def _fresh_start_blocked(db, tid, native):
    return (native is not None and not native["session_id"]
            and _admission_phase(db, tid, native) not in {"none", "proven_not_launched"})


def status(runtime, tid):
    with transaction(runtime._path, write=False) as db:
        task_row = task(db, tid)
        native = _row(db, tid)
        scope = json.loads(native["gate_jobs"]) if native else []
        result = {
            "task_id": tid, "task_state": task_row["state"], "profile": task_row["profile"],
            "provider": "codex" if native is not None else None,
            "native_turns_admitted": native["turns_admitted"] if native is not None else 0,
            "native_turns_started": native["turns_started"] if native is not None else 0,
            "native_session_saved": bool(native and native["session_id"]),
            "last_native_admission_phase": _admission_phase(db, tid, native),
            "native_fresh_start_blocked": _fresh_start_blocked(db, tid, native),
            "required_sha256_jobs": scope["sha256_jobs"] if isinstance(scope, dict) else scope,
            "last_native_receipt": json.loads(native["receipt"]) if native and native["receipt"] else None,
        }

        if isinstance(scope, dict):
            result["required_manifest_sha256"] = scope["manifest_sha256"]
        return result


def _manifest_scope(project, filename, pin):
    if filename is None and pin is None:
        return None, None
    if filename is None or not matches(SHA256, pin):
        raise RuntimeProblem("acceptance requires an absolute manifest and its lowercase SHA-256 pin")
    path = Path(filename)
    if not path.is_absolute() or path.is_relative_to(project):
        raise RuntimeProblem("acceptance manifest must be outside the writable worktree")
    try:
        # Refuse aliases so the durable binding always uses the exact reviewed path.
        if path != path.resolve(strict=True):
            raise RuntimeProblem("acceptance manifest must use a canonical non-link path")
        prepared = prepare_manifest(path, pin, trusted_parent=True)
    except (OSError, ValueError, RuntimeError):
        raise RuntimeProblem("acceptance manifest unavailable, unsafe, invalid, or pin mismatch") from None
    return str(path), prepared


def _gate_binding(ids, manifest):
    # Keep legacy SHA-only bindings exactly as stored before Manifest support.
    return ids if manifest is None else {"sha256_jobs": ids, **manifest}


def _prepare_gates(project, gate_jobs, filename, pin):
    ids = sorted(set(gate_jobs))
    if len(ids) > 16 or (not ids and filename is None):
        raise RuntimeProblem("pin one to sixteen separately trusted SHA-256 jobs or a structured manifest")
    path, prepared = _manifest_scope(project, filename, pin)
    return ids, None if path is None else {"manifest_path": path, "manifest_sha256": pin}, prepared


def _observe_completed_usage(policy, turn, *, resumed):
    """After-turn local decision; never sum a resumed report or guess coverage."""
    if policy is None or turn.outcome != "completed":
        return None
    usage = _usage({"usage": turn.usage})
    if resumed or usage is None:
        policy.update(
            decision="usage_unqualified",
            unqualified_reason=("resumed_counter_scope_unknown" if resumed else "missing_or_invalid_report"),
        )
        return "observed_usage_unqualified"
    # There can be only one fresh completed turn in an invocation: subsequent
    # turns always reuse the session ID observed during the first.
    total = usage["input_tokens"] + usage["output_tokens"]
    policy["qualified_fresh_reported_tokens"] = total
    if total >= policy["ceiling"]:
        policy["decision"] = "ceiling_reached"
        return "observed_token_ceiling_reached"
    policy["decision"] = "qualified_usage_below_ceiling"
    return None


_MAX_IMAGE_BYTES = 8 * 1024 * 1024


def _read_reviewed_png(path, pin):
    if not isinstance(path, str) or not path.startswith("/") or any(
            part in ("", ".", "..") for part in path.split("/")[1:]):
        raise RuntimeProblem("use an absolute, literal PNG path without aliases")
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_NONBLOCK"):
        raise RuntimeProblem("reviewed image opening requires POSIX no-follow support")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        fd = os.open("/", flags)
        try:
            *parents, leaf = path.split("/")[1:]
            for name in parents:
                child = os.open(name, flags, dir_fd=fd)
                os.close(fd)
                fd = child
            with os.fdopen(os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                   dir_fd=fd), "rb") as source:
                before = os.fstat(source.fileno())
                if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                        or not 33 <= before.st_size <= _MAX_IMAGE_BYTES):
                    raise RuntimeProblem("use one ordinary PNG within the 8 MiB attachment limit")
                data = source.read(_MAX_IMAGE_BYTES + 1)
                after = os.fstat(source.fileno())
            attrs = lambda f: (f.st_size, f.st_nlink, f.st_mtime_ns, f.st_ctime_ns)
            if len(data) != before.st_size or attrs(before) != attrs(after):
                raise RuntimeProblem("reviewed image changed during the snapshot")
        finally:
            os.close(fd)
    except RuntimeProblem:
        raise
    except (OSError, ValueError):
        raise RuntimeProblem("could not open the reviewed image without following links") from None
    if sha256(data).hexdigest() != pin:
        raise RuntimeProblem("reviewed image digest does not match")
    if data[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
        raise RuntimeProblem("the reviewed attachment must have a PNG header")
    width, height = (int.from_bytes(data[start:start + 4], "big") for start in (16, 20))
    if not 1 <= width <= 4096 or not 1 <= height <= 4096 or width * height > 8_000_000:
        raise RuntimeProblem("PNG dimensions exceed the reviewed attachment limit")
    return data


@contextmanager
def _stage_image(runtime, path, pin):
    data = _read_reviewed_png(path, pin)
    with tempfile.TemporaryDirectory(prefix="reviewed-image-", dir=runtime._path.parent) as folder:
        staged = Path(folder) / "reviewed.png"
        with staged.open("xb") as target:
            os.fchmod(target.fileno(), 0o400)
            target.write(data)
        yield staged, pin


def execute(runtime, tid, *, executable, gate_jobs, max_turns, max_seconds, allow_agent,
            admit=None, launched=None, scope_current=None, manifest=None, manifest_sha256=None,
            observed_token_ceiling=None, images=(), image_pins=(), allow_image_upload=False):
    if not allow_agent:
        raise RuntimeProblem("native runs can consume model usage; explicitly pass --allow-agent")
    if not isinstance(max_turns, int):
        raise RuntimeProblem("max_turns must be an integer")
    if observed_token_ceiling is not None:
        if type(observed_token_ceiling) is not int:
            raise RuntimeProblem("observed token ceiling must be a positive integer")
        _number(observed_token_ceiling, 1, 2**53 - 1)
        if any(item is not None for item in (admit, launched, scope_current)):
            raise RuntimeProblem("observed token ceiling is only available for reviewed foreground runs")
    wants_image = bool(images or image_pins or allow_image_upload)
    if wants_image and (len(images) != 1 or len(image_pins) != 1
                        or not matches(SHA256, image_pins[0]) or allow_image_upload is not True
                        or max_turns != 1 or any(f is not None for f in (admit, launched, scope_current))):
        raise RuntimeProblem("image input requires one --image, one --image-sha256, "
                             "--allow-image-upload and --max-turns 1 in a foreground run")
    _number(max_turns, 1, 16)
    _number(max_seconds, 1, 86400)
    _, executable, env = review_workspace(runtime.project, executable)
    executable = str(executable)
    if runtime._path.is_relative_to(runtime.project):
        raise RuntimeProblem("native run storage must be outside the agent's writable workspace")
    callbacks = (admit, launched, scope_current)
    if manifest is not None and any(f is not None for f in callbacks) and not all(map(callable, callbacks)):
        raise RuntimeProblem("structured detached acceptance requires the complete reviewed supervisor boundary")
    ids, manifest_binding, prepared = _prepare_gates(runtime.project, gate_jobs, manifest, manifest_sha256)
    packed = json.dumps(_gate_binding(ids, manifest_binding))
    with transaction(runtime._path, write=False) as db:
        task(db, tid, active=True)
    attachment = _stage_image(runtime, images[0], image_pins[0]) if wants_image else nullcontext()
    with _lock(runtime) as fd, attachment as image:
        return _run(runtime, tid, executable, env["CODEX_HOME"], ids, max_turns, max_seconds, fd,
                    packed=packed, prepared=prepared, admit=admit, launched=launched, scope_current=scope_current,
                    observed_token_ceiling=observed_token_ceiling, image=image)


def _run(runtime, tid, executable, codex_home, ids, max_turns, max_seconds, fd, *,
         packed, prepared, admit=None, launched=None, scope_current=None, observed_token_ceiling=None,
         image=None):
    deadline = time.monotonic() + max_seconds
    with transaction(runtime._path) as db:
        original = task(db, tid, active=True)
        if original["due"] > runtime._clock():
            raise RuntimeProblem("task is scheduled for later; no native work was started")
        checks = [dict(job(db, tid, jid)) for jid in ids]
        if any(c["kind"] != "sha256" or not c["expected"] for c in checks):
            raise RuntimeProblem("native completion requires existing pinned SHA-256 jobs")
        native = _row(db, tid)
        if image is not None and native is not None and native["session_id"] is not None:
            raise RuntimeProblem("reviewed image input requires a fresh native session")
        if admit is not None:
            admit(db)
        if native is None:
            db.execute(
                "INSERT INTO native_runs(task_id,executable,codex_home,gate_jobs) VALUES(?,?,?,?)",
                (tid, executable, codex_home, packed),
            )
            record(db, tid, runtime._clock(), "native_configured")
        elif (native["executable"] != executable or native["codex_home"] != codex_home
              or native["gate_jobs"] != packed):
            raise RuntimeProblem("keep the original native executable, Codex home and gates for this task")

    def view():
        with transaction(runtime._path, write=False) as db:
            return task(db, tid), _row(db, tid)

    def revoked(current):
        return (current["state"] != "active" or current["epoch"] != original["epoch"]
                or (admit is not None and (current["profile"] != original["profile"]
                                           or current["due"] != original["due"]))
                or (scope_current is not None and not scope_current()))

    def stopped():
        current, _ = view()
        return revoked(current)

    def guard():
        if stopped() or time.monotonic() >= deadline:
            raise LostLease("native verification interrupted")

    def verify(*, after_completed_turn=False):
        results = []
        for check in checks:
            passed, reason, _ = inspect_file(runtime.project, check, guard)
            results.append({"job_id": check["job_id"], "path": check["label"],
                            "passed": passed, "reason": reason})
        acceptance = None
        if prepared is not None:
            acceptance = verify_prepared(prepared, runtime.project, guard=guard, distinguish_missing=True)
            acceptance.update(
                scope="historical_artifact_snapshot",
                phase="after_completed_turn" if after_completed_turn else "before_turn",
                completed_turns_at_snapshot=len(result["turns"]) if after_completed_turn else 0,
            )
        guard()
        # Replace both observations only after the whole sampling pass survives
        # the final fence. A failed/interrupted pass keeps its prior provenance.
        result["gates"] = results
        if acceptance is not None:
            result["acceptance"] = acceptance

    def accepted():
        return (all(g["passed"] for g in result["gates"])
                and (prepared is None or result["acceptance"]["verdict"] == "pass"))

    def save_session(sid):
        with transaction(runtime._path) as db:
            if _row(db, tid)["session_id"] is None:
                db.execute("UPDATE native_runs SET session_id=? WHERE task_id=?", (sid, tid))
                record(db, tid, runtime._clock(), "native_session_saved")

    def save_launch():
        with transaction(runtime._path) as db:
            db.execute("UPDATE native_runs SET turns_started=turns_started+1 WHERE task_id=?", (tid,))
            now = runtime._clock()
            record(db, tid, now, "native_turn_started")
            _native_evidence.launched(db, tid, now, ordinal)
            if launched is not None:
                launched(db)

    def save_receipt(receipt, *, finished_turn=None):
        with transaction(runtime._path) as db:
            if finished_turn is not None:
                now = runtime._clock()
                db.execute("UPDATE native_runs SET min_next_turn=? WHERE task_id=?", (now, tid))
                _native_evidence.ended(db, tid, now, ordinal, finished_turn)
                phase_event = {
                    "not_started": "native_admission_no_launch",
                    "started": "native_admission_result_observed",
                }.get(finished_turn.launch_observation, "native_admission_launch_unknown")
                record(db, tid, now, phase_event)
            db.execute("UPDATE native_runs SET receipt=? WHERE task_id=?", (json.dumps(receipt), tid))
            record(db, tid, runtime._clock(), "native_" + receipt["outcome"])

    result = {"task_id": tid, "provider": "codex", "turns": [], "gates": [],
              "verified": False, "exit_code": 1}

    policy = None
    if observed_token_ceiling is not None:
        policy = {"scope": "this_invocation_completed_local_turn_observations", "billing_enforced": False,
                  "ceiling": observed_token_ceiling, "qualified_fresh_reported_tokens": None,
                  "decision": "no_completed_turn"}
        result["observed_token_policy"] = policy

    def finish(outcome, *, after_turn=False):
        if outcome == "verified":
            # Final control fence precedes acceptance publication.
            with transaction(runtime._path) as db:
                current = task(db, tid)
                if revoked(current):
                    outcome = "interrupted"
                result.update(outcome=outcome, verified=outcome == "verified",
                              exit_code=0 if outcome == "verified" else 1)
                db.execute("UPDATE native_runs SET receipt=? WHERE task_id=?", (json.dumps(result), tid))
                now = runtime._clock()
                record(db, tid, now, "native_" + outcome)
                if outcome == "verified" and after_turn:
                    _native_evidence.gated(db, tid, now, ordinal, True)
                return result
        result.update(outcome=outcome)
        save_receipt(result)
        return result

    try:
        # Check once before charging a turn and after each completed turn.
        verify()
        if accepted():
            return finish("verified")
        for index in range(max_turns):
            while True:
                current, native = view()
                if stopped():
                    return finish("interrupted")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return finish("timeout")
                if current["due"] > runtime._clock():
                    return finish("scheduled")
                wait = native["min_next_turn"] + _NATIVE_SPACING[current["profile"]] - runtime._clock()
                if wait <= 0:
                    break
                time.sleep(min(0.2, remaining, wait))
            needs = [f"{g['path']}: {g['reason']}" for g in result["gates"] if not g["passed"]]
            if prepared is not None:
                failed = [check for check in result["acceptance"]["checks"] if check["verdict"] != "pass"]
                needs.extend(f"Rule {check['id']}: {check['reason']}" for check in failed[:8])
                if len(failed) > 8:
                    needs.append(f"{len(failed) - 8} additional rules were not satisfied.")
            work = (
                "Continue this local coding objective. Inspect existing work before repeating it. "
                "Use only the reviewed workspace and respect all restrictions. "
                "Do not edit validation tooling or fabricate evidence.\n\n"
                f"Objective:\n{original['objective']}\n\n"
                f"Operator-pinned acceptance artifacts not yet matching:\n" + "\n".join(needs)
            )
            with transaction(runtime._path) as db:
                active = task(db, tid)
                if revoked(active):
                    raise LostLease("native admission interrupted")
                if active["profile"] != current["profile"] or active["due"] != current["due"]:
                    # A concurrent admission-policy update must not admit one extra turn.
                    raise LostLease("native admission policy changed")
                # This is inside the original worktree lock and the same write transaction
                # as admission; a stale status read cannot authorize a fresh session.
                native = _row(db, tid)
                if _fresh_start_blocked(db, tid, native):
                    # Leave the prior receipt untouched, including when it was absent.
                    return {**result, "outcome": "recovery_required",
                            "recovery": _RECOVERY_GUIDANCE, "exit_code": 2}
                if image is not None:
                    if native["session_id"] is not None:
                        raise RuntimeProblem("reviewed image input requires a fresh native session")
                    _read_reviewed_png(str(image[0]), image[1])
                db.execute("UPDATE native_runs SET turns_admitted=turns_admitted+1 WHERE task_id=?", (tid,))
                ordinal = _row(db, tid)["turns_admitted"]
                now = runtime._clock()
                record(db, tid, now, "native_turn_admitted", detail=active["profile"])
                _native_evidence.admitted(db, tid, now, ordinal, active["profile"], index == 0,
                                          native["session_id"] is not None)
            turn = run_turn(
                executable=executable, cwd=runtime.project, prompt=work,
                session_id=native["session_id"], deadline=deadline,
                should_stop=stopped, on_session=save_session, lock_fd=fd, on_launch=save_launch,
                expected_home=codex_home,
                **({"image": image[0]} if image is not None else {}),
            )
            result["turns"].append({
                "profile": current["profile"], "outcome": turn.outcome,
                "returncode": turn.returncode, "duration_seconds": round(turn.duration_seconds, 3),
                "usage": turn.usage,
            })
            result["outcome"] = turn.outcome if turn.outcome != "completed" else "turn_finished"
            usage_stop = _observe_completed_usage(policy, turn, resumed=native["session_id"] is not None)
            save_receipt(result, finished_turn=turn)
            if turn.outcome != "completed":
                return finish(turn.outcome)
            verify(after_completed_turn=True)
            if accepted():
                return finish("verified", after_turn=True)
            with transaction(runtime._path) as db:
                _native_evidence.gated(db, tid, runtime._clock(), ordinal, False)
            if usage_stop is not None:
                return finish(usage_stop)
        return finish("turn_limit")
    except LostLease:
        return finish("timeout" if time.monotonic() >= deadline and not stopped() else "interrupted")
    except KeyboardInterrupt:
        return finish("interrupted")
