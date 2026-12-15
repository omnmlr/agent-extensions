"""Foreground, opt-in worker for a frozen set of file checks. Not a service."""

from __future__ import annotations

import json
import re
import secrets
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from threading import Event

from ._checks import validate_path
from ._store import _MAX_JOBS, LostLease, RuntimeProblem, job, record, task, transaction

# Use wall time for recoverable leases and a second, monotonic dispatch budget.
_LEASE_SECONDS = 5
_HEARTBEAT_SECONDS = 2
_POLL_SECONDS = 0.5
_steady = time.monotonic
_rest = time.sleep


@dataclass(frozen=True)
class Permit:
    task_id: str
    generation: int
    epoch: int
    jobs: tuple[int, ...]
    definitions: frozenset[tuple[int, str, str, str | None]]
    nonce: bytes
    until: float
    attachment: object = field(default=None, compare=False, repr=False)
    # Readers and the dispatcher share this generation. Don't revive the
    # permit if the wall clock recovers before the dispatcher next polls.
    clock_rollback: Event = field(default_factory=Event, compare=False, repr=False)

    @property
    def worker(self):
        return f"resident-{self.generation}"

    def validate(self, row):
        if _definition(row) not in self.definitions:
            raise RuntimeProblem("selected file check changed; inspect the task before retrying")

    def guard(self, db, now):
        if admission(db, self.task_id, now, self):
            raise LostLease("worker ownership or time budget lost")


def _row(db, tid):
    return db.execute("SELECT * FROM residents WHERE task_id=?", (tid,)).fetchone()


def _live(row, now):
    return row is not None and row["nonce"] is not None and row["expires"] > now


def _clock_moved_backward(row, now):
    # Reuse a durable, transaction-ordered heartbeat, not a process-specific
    # monotonic timestamp that would be ambiguous on the next machine boot.
    return row is not None and row["nonce"] is not None and now < row["heartbeat"]


def _ours(row, permit):
    return row is not None and row["nonce"] == permit.nonce and row["generation"] == permit.generation


def describe(db, tid, now):
    row = _row(db, tid)
    if row is None:
        return None
    public = {k: row[k] for k in ("generation", "state", "reason", "started", "expires", "deadline")}
    public["job_ids"] = json.loads(row["job_ids"])
    if _clock_moved_backward(row, now):
        public.update(state="clock_uncertain", reason="clock_moved_backward")
    elif row["state"] != "exited" and not _live(row, now):
        public.update(state="expired", reason="lease_expired")
    return public


def reserve(db, tid, now, affected):
    """Do not change an authorized input chain underneath a resident."""
    row = _row(db, tid)
    if _live(row, now) and affected.intersection(json.loads(row["job_ids"])):
        raise RuntimeProblem("selected job has a resident worker; pause and resume before revising")


def _loss(row, permit, now):
    if not _ours(row, permit):
        return "revoked"
    if _clock_moved_backward(row, now):
        permit.clock_rollback.set()
    if permit.clock_rollback.is_set():
        return "clock_moved_backward"
    if _steady() >= permit.until or row["deadline"] <= now:
        return "deadline"
    if not _live(row, now):
        return "lease_expired"
    return None


def admission(db, tid, now, permit):
    """Use the same generation and time checks on claim, read and commit."""
    row = _row(db, tid)
    if permit is None:
        if _clock_moved_backward(row, now):
            return "clock_moved_backward"
        return "resident_active" if _live(row, now) else None
    loss = _loss(row, permit, now)
    if loss is None and permit.attachment is not None:
        loss = permit.attachment.observe(db, now, permit, row)
    return loss


def _definition(row):
    return row["job_id"], row["kind"], row["label"], row["expected"]


def _require_reachable(db, tid, selected, *, background=False):
    # A live resident excludes other local dispatchers. Never silently add an
    # unselected file dependency, or wait on one no dispatcher can now run.
    ancestors = set(selected)
    for child, parent in db.execute(
        "SELECT job_id,prerequisite FROM dependencies WHERE task_id=? ORDER BY job_id DESC",
        (tid,),
    ):
        if child in ancestors:
            ancestors.add(parent)
    for jid, state in db.execute(
        "SELECT job_id,state FROM jobs WHERE task_id=? AND kind!='assignment' AND state!='accepted'",
        (tid,),
    ):
        if jid in ancestors and jid not in selected:
            if background and state == "blocked":
                raise RuntimeProblem("blocked prerequisite; preserve history and enroll a fresh check set")
            raise RuntimeProblem(f"pending prerequisite file job {jid} requires explicit selection")


def _require_selection(ids):
    if not isinstance(ids, (list, tuple)) or not 1 <= len(ids) <= _MAX_JOBS:
        raise RuntimeProblem("select one or more file job IDs")


def _prepare_start(db, runtime, tid, ids, now, *, background=False):
    """Validate the same admission gates inside a caller-held transaction."""
    _require_selection(ids)
    t = task(db, tid, active=True)
    if str(runtime.project) != t["project"]:
        raise RuntimeProblem("worker must run in the original project")
    prior = _row(db, tid)
    if _live(prior, now):
        raise RuntimeProblem("a worker already holds this task")
    selected, skipped, definitions = set(), set(), set()
    for jid in ids:
        row = job(db, tid, jid)
        if row["kind"] not in ("sha256", "json"):
            raise RuntimeProblem("worker accepts only SHA-256 and JSON checks")
        if jid in selected or jid in skipped:
            raise RuntimeProblem("select each job only once")
        validate_path(row["label"])
        if row["kind"] == "sha256":
            digest = row["expected"]
            if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
                raise RuntimeProblem("expected a valid SHA-256 digest for a worker check")
        elif row["expected"] is not None:
            raise RuntimeProblem("invalid JSON job definition")
        if row["state"] == "accepted":
            skipped.add(jid)
        elif row["state"] == "queued" or (row["state"] == "running" and row["expires"] <= now):
            selected.add(jid)
            definitions.add(_definition(row))
        else:
            if background and row["state"] == "blocked":
                raise RuntimeProblem("blocked check; preserve history and enroll a fresh check set")
            raise RuntimeProblem("selected job is busy or blocked; inspect status before retrying")
    if selected:
        _require_reachable(db, tid, selected, background=background)
    if selected and db.execute(
        "SELECT 1 FROM jobs WHERE task_id=? AND kind!='assignment' "
        "AND state='running' AND expires>? LIMIT 1", (tid, now)
    ).fetchone():
        raise RuntimeProblem("a local file check is already running")
    return t, prior, selected, sorted(skipped), definitions


def _bind_start(db, tid, now, limit, prepared, *, attachment=None):
    t, prior, selected, skipped, definitions = prepared
    if not selected:
        return None, skipped
    generation = 1 if prior is None else prior["generation"] + 1
    if prior is not None and prior["state"] != "exited":
        record(db, tid, now, "worker_expired", detail=str(prior["generation"]))
    permit = Permit(tid, generation, t["epoch"], tuple(sorted(selected)),
                    frozenset(definitions), secrets.token_bytes(32), _steady() + limit, attachment)
    deadline = now + limit
    db.execute(
        "INSERT OR REPLACE INTO residents "
        "(task_id,generation,nonce,job_ids,state,reason,started,deadline,expires,heartbeat)"
        " VALUES(?,?,?,?,'waiting','starting',?,?,?,?)",
        (tid, generation, permit.nonce, json.dumps(permit.jobs), now, deadline,
         min(deadline, now + _LEASE_SECONDS), now),
    )
    record(db, tid, now, "worker_started", detail=json.dumps(
        {"generation": generation, "jobs": permit.jobs, "deadline": deadline}
    ))
    return permit, skipped


def _start(runtime, tid, ids, limit):
    _require_selection(ids)  # keep malformed foreground requests out of a writer transaction
    with transaction(runtime._path) as db:
        now = runtime._clock()
        prepared = _prepare_start(db, runtime, tid, ids, now)
        return _bind_start(db, tid, now, limit, prepared)


def end(db, tid, now, reason, *, permit=None):
    row = _row(db, tid)
    if row is None or row["state"] == "exited" or (permit and not _ours(row, permit)):
        return
    if permit is not None and permit.attachment is not None:
        reason = permit.attachment.terminal(db, permit, row, now, reason)
        if reason == "state_identity_changed":
            return reason
    db.execute(
        "UPDATE jobs SET state='queued',lease_hash=NULL,expires=NULL "
        "WHERE task_id=? AND worker=? AND state='running' AND kind!='assignment'",
        (tid, f"resident-{row['generation']}"),
    )
    db.execute(
        "UPDATE residents SET state='exited',reason=?,nonce=NULL,expires=NULL WHERE task_id=?",
        (reason, tid),
    )
    record(db, tid, now, "worker_exited", detail=f"{row['generation']}: {reason}")
    return reason


def _pulse(runtime, permit, phase, reason):
    """Never resurrect an expired generation, including after a long machine sleep."""
    tid = permit.task_id
    with transaction(runtime._path) as db:
        now = runtime._clock()
        row = _row(db, tid)
        if reason_lost := _loss(row, permit, now):
            return reason_lost
        if permit.attachment is not None:
            if reason_lost := permit.attachment.observe(db, now, permit, row):
                return reason_lost
        states = {
            state for jid, state in db.execute(
                "SELECT job_id,state FROM jobs WHERE task_id=?", (tid,)
            ) if jid in permit.jobs
        }
        if states == {"accepted"}:
            if permit.attachment is not None and not permit.attachment.provenance(db, permit):
                return "acceptance_unattributed"
            return "drained"
        if "blocked" in states:
            return "blocked"
        changed = row["state"] != phase or row["reason"] != reason
        if changed or now - row["heartbeat"] >= _HEARTBEAT_SECONDS:
            expires = min(row["deadline"], now + _LEASE_SECONDS)
            db.execute(
                "UPDATE residents SET state=?,reason=?,expires=?,heartbeat=? WHERE task_id=?",
                (phase, reason, expires, now, tid),
            )
            db.execute(
                "UPDATE jobs SET expires=? WHERE task_id=? AND worker=? "
                "AND state='running' AND kind!='assignment' AND expires>?",
                (expires, tid, permit.worker, now),
            )
        return None


def work(runtime, tid, ids, limit):
    permit, skipped = _start(runtime, tid, ids, limit)
    if permit is None:
        return {"task_id": tid, "worker_state": "exited", "reason": "already_accepted",
                "skipped": skipped, "checks": [], "exit_code": 0}
    return _drive(runtime, permit, skipped)


def _drive(runtime, permit, skipped):
    # No new path for actual read/check/result logic.
    from ._queue import PROFILES
    from ._runner import _execute

    tid = permit.task_id
    reason = "error"
    pending = set()
    results = []
    slots = max(cap for cap, _ in PROFILES.values())
    phase, detail = "waiting", "starting"
    with ThreadPoolExecutor(max_workers=slots) as pool:
        try:
            while True:
                for future in tuple(pending):
                    if future.done():
                        results.append(future.result())
                        pending.remove(future)
                outcome = _pulse(runtime, permit, phase, detail)
                if outcome:
                    reason = outcome
                    break
                if any(item["state"] == "interrupted" for item in results):
                    # The file guard lost authority; no user interrupt was
                    # received. Preserve the specific control reason above.
                    reason = "lease_lost"
                    break
                sleep_for = _POLL_SECONDS
                previous = phase, detail
                if len(pending) < slots:
                    claim = runtime._claim(tid, permit.worker, epoch=permit.epoch, permit=permit)
                    if claim["claimed"]:
                        if permit.attachment is not None:
                            loss = permit.attachment.before_submit(permit, claim)
                            if loss is not None:
                                reason = loss
                                break
                        pending.add(pool.submit(_execute, runtime, runtime.project, claim, permit))
                        phase, detail = "working", "checking"
                        continue
                    detail = claim["reason"]
                    if detail in ("inactive", "revoked", "deadline", "lease_expired",
                                  "clock_moved_backward", "startup_expired",
                                  "detached_authority_lost", "project_identity_changed",
                                  "state_identity_changed"):
                        reason = "revoked" if detail == "inactive" else detail
                        break
                    if detail == "no_eligible_jobs":
                        detail = "dependencies"
                    if detail == "scheduled" and not pending:
                        sleep_for = _HEARTBEAT_SECONDS
                    sleep_for = min(sleep_for, claim.get("wait_seconds", _POLL_SECONDS))
                phase, detail = ("working", "checking") if pending else ("waiting", detail)
                # Save the reason before sleeping, even for sub-heartbeat waits.
                if (phase, detail) != previous:
                    outcome = _pulse(runtime, permit, phase, detail)
                    if outcome:
                        reason = outcome
                        break
                sleep_for = min(sleep_for, max(0, permit.until - _steady()))
                if pending:
                    wait(pending, timeout=sleep_for, return_when=FIRST_COMPLETED)
                else:
                    _rest(sleep_for)
        except KeyboardInterrupt:
            reason = "interrupted"
        finally:
            with transaction(runtime._path) as db:
                ended = end(db, tid, runtime._clock(), reason, permit=permit)
                if permit.attachment is not None and ended is not None:
                    reason = ended
        for future in pending:
            results.append(future.result())
    return {
        "task_id": tid, "worker_state": "exited", "reason": reason,
        "generation": permit.generation, "skipped": skipped,
        "checks": sorted(results, key=lambda r: r["job_id"]),
        "exit_code": 0 if reason == "drained" else (130 if reason == "interrupted" else 1),
    }
