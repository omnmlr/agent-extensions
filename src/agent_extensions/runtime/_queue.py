"""A single-user durable work queue with fenced, expiring leases."""

from __future__ import annotations

import hashlib
import hmac
import math
import re
import secrets
import time
from pathlib import Path
from uuid import uuid4

from . import _resident
from ._checks import validate_path
from ._evidence import readiness, snapshot
from ._store import (
    _MAX_JOBS, LostLease, RuntimeProblem, initialize, job, local_path, record, task, transaction,
)

# Maximum simultaneous leases per task and minimum seconds between dispatches.
PROFILES = {"slower": (1, 2.0), "normal": (2, 0.25), "faster": (4, 0.0)}
_MAX_INTERRUPTS = 3


def _text(value, limit=4096):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or re.search(r"[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff]|ae_lease_", value)
    ):
        raise RuntimeProblem(f"expected non-secret text of 1 to {limit} characters")
    return value.strip()


def _worker(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value):
        raise RuntimeProblem("use a simple worker name, e.g. reviewer-1")
    return value.lower()


def _number(value, lo, hi):
    if type(value) not in (float, int) or not lo <= value <= hi or not math.isfinite(value):
        raise RuntimeProblem(f"expected a number between {lo} and {hi}")
    return value


def _profile(name):
    if not isinstance(name, str) or name not in PROFILES:
        raise RuntimeProblem("profile must be slower, normal or faster")
    return name


def _fingerprint(token):
    if not isinstance(token, str) or not re.fullmatch(r"ae_lease_[0-9a-f]{64}", token):
        raise LostLease("invalid lease")
    return hashlib.sha256(token.encode("ascii")).digest()


def _owned(db, tid, jid, lease, now):
    row = job(db, tid, jid)
    if (
        row["state"] != "running"
        or now >= row["expires"]
        or not hmac.compare_digest(row["lease_hash"], _fingerprint(lease))
    ):
        raise LostLease("job lease expired or revoked; claim again")
    return row


def _expire(db, tid, now, *, selected=None):
    rows = db.execute(
        "SELECT job_id,interruptions FROM jobs "
        "WHERE task_id=? AND state='running' AND expires<=?",
        (tid, now),
    ).fetchall()
    count = 0
    for row in rows:
        jid = row["job_id"]
        if selected is not None and jid not in selected:
            continue
        count += 1
        state = "blocked" if row["interruptions"] + 1 >= _MAX_INTERRUPTS else "queued"
        db.execute(
            "UPDATE jobs SET state=?, lease_hash=NULL, expires=NULL, "
            "interruptions=interruptions+1 WHERE task_id=? AND job_id=?",
            (state, tid, jid),
        )
        record(db, tid, now, "expired", jid, state)
    return count


def _dispatch_window(db, t, now):
    if t["due"] > now:
        return {"reason": "scheduled", "wait_seconds": t["due"] - now}, 0
    slots, spacing = PROFILES[t["profile"]]
    active = db.execute(
        "SELECT count(*) FROM jobs WHERE task_id=? AND state='running' AND expires>?",
        (t["task_id"], now),
    ).fetchone()[0]
    if active >= slots:
        return {"reason": "capacity"}, active
    if t["dispatched"] is not None:
        wait = t["dispatched"] + spacing - now
        if wait > 0:
            return {"reason": "paced", "wait_seconds": wait}, active
    return None, active


def _grant_lease(db, tid, jid, worker, now, expires):
    token = "ae_lease_" + secrets.token_hex(32)
    db.execute(
        "UPDATE jobs SET state='running',worker=?,lease_hash=?,expires=?,"
        "attempt=attempt+1 WHERE task_id=? AND job_id=?",
        (worker, _fingerprint(token), expires, tid, jid),
    )
    db.execute("UPDATE tasks SET dispatched=? WHERE task_id=?", (now, tid))
    record(db, tid, now, "claimed", jid, worker)
    return token


def _dependencies(db, tid, jid):
    return [
        r[0]
        for r in db.execute(
            "SELECT prerequisite FROM dependencies WHERE task_id=? AND job_id=? "
            "ORDER BY prerequisite", (tid, jid)
        )
    ]


class Runtime:
    """A local queue, not a model, daemon, or permission broker."""

    def __init__(self, state_dir: Path, *, project=None, clock=time.time, lease_seconds=900):
        self._lease_seconds = _number(lease_seconds, 1, 86400)
        self._clock = clock
        self.project = local_path(Path.cwd() if project is None else project).resolve()
        if not self.project.is_dir():
            raise RuntimeProblem("project must be an existing local directory")
        self._path = initialize(state_dir, self.project)

    def persist(self, objective, *, profile="normal", project=None):
        tid = uuid4().hex
        if project is not None and local_path(project).resolve() != self.project:
            raise RuntimeProblem("project differs from runtime scope")
        with transaction(self._path) as db:
            now = self._clock()
            db.execute(
                "INSERT INTO tasks(task_id,objective,project,state,profile,created,due) "
                "VALUES(?,?,?,'active',?,?,?)",
                (tid, _text(objective), str(self.project), _profile(profile), now, now),
            )
            record(db, tid, now, "created", detail=profile)
        return {"task_id": tid, "state": "active", "profile": profile}

    def status(self, task_id=None, *, before=None, verify_files=False):
        with transaction(self._path, write=False) as db:
            if task_id is None:
                if verify_files:
                    raise RuntimeProblem("--verify-files requires a task ID")
                query = "SELECT task_id,objective,created,state,profile FROM tasks "
                params = ()
                if before is not None:
                    cursor = task(db, before)
                    query += "WHERE (created,task_id) < (?,?) "
                    params = (cursor["created"], before)
                rows = db.execute(
                    query + "ORDER BY created DESC,task_id DESC LIMIT 51", params
                ).fetchall()
                listing = {"tasks": [dict(r) for r in rows[:50]], "more": len(rows) > 50}
                if listing["more"]:
                    listing["next_before"] = rows[49]["task_id"]
                return listing
            if before is not None:
                raise RuntimeProblem("--before is only for listing tasks")
            view = snapshot(db, task_id)
            summary = dict(task(db, task_id))
            del summary["project"]
            now = self._clock()
            summary["worker"] = _resident.describe(db, task_id, now)
            jobs = []
            for r in db.execute(
                "SELECT job_id,kind,label,assignee,worker,state,attempt,interruptions,expires,"
                "note,result,reviewer,feedback FROM jobs WHERE task_id=? ORDER BY job_id",
                (task_id,),
            ):
                entry = dict(r)
                if entry["reviewer"] is not None:
                    entry["review_scope"] = (
                        "current_acceptance" if entry["state"] == "accepted" else "last_rejection"
                    )
                if entry["state"] == "running" and entry["expires"] <= now:
                    entry["state"] = "expired"  # Read-only; recover during a claim.
                entry["depends_on"] = _dependencies(db, task_id, entry["job_id"])
                jobs.append(entry)
            summary["jobs"] = jobs
            summary["concurrency"], summary["spacing_seconds"] = PROFILES[summary["profile"]]
        summary.update(readiness(self, view, verify_files=verify_files))
        return summary

    def events(self, task_id, *, since=0):
        with transaction(self._path, write=False) as db:
            task(db, task_id)
            rows = db.execute(
                "SELECT event_id,at,event,job_id,detail FROM events "
                "WHERE task_id=? AND event_id>? ORDER BY event_id LIMIT 101",
                (task_id, _number(since, 0, 2**63 - 1)),
            ).fetchall()
            return {"events": [dict(r) for r in rows[:100]], "more": len(rows) > 100}

    def delegate(self, task_id, label, *, worker=None, depends_on=()):
        """Assign inert instructions. Only the intended local worker should claim them."""
        worker = _worker(worker) if worker is not None else None
        return self._add(task_id, "assignment", _text(label, 1024), depends_on, worker=worker)

    def check(self, task_id, path, *, kind, expected=None, depends_on=()):
        validate_path(path)
        if kind == "sha256":
            if not isinstance(expected, str) or not re.fullmatch("[0-9a-fA-F]{64}", expected):
                raise RuntimeProblem("SHA-256 check requires a 64-digit hex digest")
            expected = expected.lower()
        elif kind != "json" or expected is not None:
            raise RuntimeProblem("select json or sha256 with an expected digest")
        return self._add(task_id, kind, path, depends_on, expected=expected)

    def _add(self, tid, kind, label, depends_on, *, worker=None, expected=None):
        with transaction(self._path) as db:
            task(db, tid, active=True)
            jid = db.execute(
                "SELECT count(*)+1 FROM jobs WHERE task_id=?", (tid,)
            ).fetchone()[0]
            if jid > _MAX_JOBS:
                raise RuntimeProblem("task has reached its 256-job limit")
            deps = set()
            for dep in depends_on:
                if type(dep) is not int or not 0 < dep < jid:
                    raise RuntimeProblem("prerequisite must be an earlier job in this task")
                deps.add(dep)
            db.execute(
                "INSERT INTO jobs(task_id,job_id,kind,label,assignee,expected,state) "
                "VALUES(?,?,?,?,?,?,'queued')", (tid, jid, kind, label, worker, expected)
            )
            db.executemany(
                "INSERT INTO dependencies VALUES(?,?,?)",
                [(tid, jid, dep) for dep in sorted(deps)],
            )
            record(db, tid, self._clock(), "queued", jid, kind)
        return {"task_id": tid, "job_id": jid, "state": "queued", "kind": kind}

    def profile(self, task_id, name):
        slots, spacing = PROFILES[_profile(name)]
        with transaction(self._path) as db:
            task(db, task_id, active=True)
            db.execute("UPDATE tasks SET profile=? WHERE task_id=?", (name, task_id))
            record(db, task_id, self._clock(), "profile", detail=name)
        return {"task_id": task_id, "profile": name,
                "concurrency": slots, "spacing_seconds": spacing}

    def schedule(self, task_id, *, after):
        """Defer future claims. Scheduling does not start a daemon."""
        with transaction(self._path) as db:
            task(db, task_id, active=True)
            now = self._clock()
            due = now + _number(after, 0, 365 * 86400)
            db.execute("UPDATE tasks SET due=? WHERE task_id=?", (due, task_id))
            record(db, task_id, now, "scheduled", detail=str(due))
        return {"task_id": task_id, "due": due}

    def recover(self, task_id):
        with transaction(self._path) as db:
            task(db, task_id, active=True)
            count = _expire(db, task_id, self._clock())
        return {"task_id": task_id, "expired": count}

    def retry(self, task_id, job_id):
        with transaction(self._path) as db:
            task(db, task_id, active=True)
            if job(db, task_id, job_id)["state"] != "blocked":
                raise RuntimeProblem("only blocked jobs can be retried")
            _resident.reserve(db, task_id, self._clock(), {job_id})
            db.execute(
                "UPDATE jobs SET state='queued',interruptions=0,result=NULL "
                "WHERE task_id=? AND job_id=?", (task_id, job_id)
            )
            record(db, task_id, self._clock(), "retry", job_id)
        return {"task_id": task_id, "job_id": job_id, "state": "queued"}

    def recheck(self, task_id, job_id):
        """Revoke and requeue a file check and all its dependent work, atomically."""
        with transaction(self._path) as db:
            task(db, task_id, active=True)
            row = job(db, task_id, job_id)
            if row["kind"] == "assignment" or row["state"] != "accepted":
                raise RuntimeProblem("recheck requires an accepted file job")
            affected = {job_id}
            # Dependencies can reference only smaller job IDs, so one ascending
            # traversal gives their full transitive closure.
            for child, parent in db.execute(
                "SELECT job_id,prerequisite FROM dependencies WHERE task_id=? ORDER BY job_id",
                (task_id,),
            ):
                if parent in affected:
                    affected.add(child)
            now = self._clock()
            _resident.reserve(db, task_id, now, affected)
            for jid in sorted(affected):
                db.execute(
                    "UPDATE jobs SET state='queued',worker=NULL,lease_hash=NULL,expires=NULL,"
                    "interruptions=0,note=NULL,result=NULL,reviewer=NULL,feedback=NULL,"
                    "artifact_sha256=NULL WHERE task_id=? AND job_id=?", (task_id, jid)
                )
                record(db, task_id, now, "requeued", jid, f"recheck job {job_id}")
        return {"task_id": task_id, "requeued": sorted(affected)}

    def pause(self, task_id):
        return self._transition(task_id, "paused")

    def resume(self, task_id):
        return self._transition(task_id, "active")

    def stop(self, task_id):
        return self._transition(task_id, "stopped")

    def close(self, task_id, decision):
        """Sign off only after re-reading accepted file bytes, outside a write lock."""
        decision = _text(decision)
        with transaction(self._path, write=False) as db:
            view = snapshot(db, task_id)
        result = readiness(self, view, verify_files=view.accepted)
        if result["readiness"] == "changed_during_verification":
            raise RuntimeProblem("task changed during verification; review again")
        if result["stale_checks"]:
            ids = ", ".join(str(j) for j in result["stale_checks"])
            raise RuntimeProblem(f"stale file check(s): {ids}; use runtime recheck TASK JOB")
        if not result["ready_to_close"]:
            raise RuntimeProblem("task must be active and every job accepted before completion")
        return self._transition(task_id, "completed", decision, closing=view)

    def _transition(self, tid, state, decision=None, *, epoch=None, closing=None):
        with transaction(self._path) as db:
            row = task(db, tid)
            old = row["state"]
            if epoch is not None and epoch != row["epoch"]:
                return {"task_id": tid, "state": old}
            if old in ("stopped", "completed") or (
                state != "stopped" and old != ("paused" if state == "active" else "active")
            ):
                raise RuntimeProblem(f"cannot transition from {old} to {state}")
            if state == "completed" and snapshot(db, tid) != closing:
                raise RuntimeProblem("task changed during verification; review again")
            if state == "paused":
                db.execute(
                    "UPDATE jobs SET state='queued',lease_hash=NULL,expires=NULL "
                    "WHERE task_id=? AND state='running'", (tid,)
                )
            elif state == "stopped":
                db.execute(
                    "UPDATE jobs SET state='cancelled',lease_hash=NULL,expires=NULL "
                    "WHERE task_id=? AND state!='accepted'", (tid,)
                )
            db.execute(
                "UPDATE tasks SET state=?,epoch=epoch+1,decision=? WHERE task_id=?",
                (state, decision, tid),
            )
            _resident.end(db, tid, self._clock(), state)
            record(db, tid, self._clock(), state, detail=decision)
        return {"task_id": tid, "state": state}

    def claim(self, task_id, worker):
        """Return a lease once. Keep it private and out of process arguments."""
        return self._claim(task_id, _worker(worker))

    def _claim(self, tid, worker, *, epoch=None, permit=None):
        # A run() caller supplies its starting epoch. A pause followed by a quick
        # resume must never let that old process consume newly authorized jobs.
        local = epoch is not None
        with transaction(self._path) as db:
            t = task(db, tid)
            now = self._clock()
            if t["state"] != "active" or (local and t["epoch"] != epoch):
                return {"claimed": False, "reason": "inactive"}
            if local and (reason := _resident.admission(db, tid, now, permit)):
                return {"claimed": False, "reason": reason}
            selected = permit.jobs if permit is not None else None
            _expire(db, tid, now, selected=selected)
            matches = db.execute(
                """SELECT j.* FROM jobs j
                   WHERE j.task_id=? AND j.state='queued'
                     AND (j.kind='assignment')=?
                     AND (j.assignee IS NULL OR j.assignee=?)
                     AND NOT EXISTS (
                        SELECT 1 FROM dependencies d JOIN jobs p
                          ON p.task_id=d.task_id AND p.job_id=d.prerequisite
                        WHERE d.task_id=j.task_id AND d.job_id=j.job_id
                          AND p.state!='accepted')
                   ORDER BY j.job_id""", (tid, not local, worker)
            )
            row = next((m for m in matches if selected is None or m["job_id"] in selected), None)
            if row is None:
                return {"claimed": False, "reason": "no_eligible_jobs"}
            if permit is not None:
                permit.validate(row)
            refusal, active = _dispatch_window(db, t, now)
            if refusal is not None:
                return {"claimed": False, **refusal}

            jid = row["job_id"]
            first_detached = False
            if permit is not None and permit.attachment is not None:
                fresh = self._clock()
                if fresh < now:
                    permit.clock_rollback.set()
                    return {"claimed": False, "reason": "clock_moved_backward"}
                if reason := _resident.admission(db, tid, fresh, permit):
                    return {"claimed": False, "reason": reason}
                now = fresh
                first_detached = permit.attachment.claimed(db, jid, row["attempt"] + 1)
            expires = now + (min(self._lease_seconds, 30) if local else self._lease_seconds)
            if permit is not None:
                expires = db.execute("SELECT expires FROM residents WHERE task_id=?", (tid,)).fetchone()[0]
            token = _grant_lease(db, tid, jid, worker, now, expires)
            claim = {
                "claimed": True, "task_id": tid, "job_id": jid, "worker": worker,
                "label": row["label"], "kind": row["kind"], "lease": token,
                "expires": expires, "attempt": row["attempt"] + 1, "note": row["note"],
                "feedback": row["feedback"],
            }
            if first_detached:
                claim["_first_detached"] = True
            if local:
                claim["expected"] = row["expected"]
                claim["task_leases"] = active + 1
            else:
                claim["objective"] = t["objective"]
                claim["task_note"] = t["note"]
                # Bound automatic context. The complete approved results remain
                # available via status, not a truncated or misleading summary.
                budget = 4096
                claim["prerequisites"] = []
                for dep in _dependencies(db, tid, jid):
                    result = job(db, tid, dep)["result"]
                    item = {"job_id": dep}
                    if len(result) <= budget:
                        item["result"] = result
                        budget -= len(result)
                    else:
                        item["omitted"] = True
                    claim["prerequisites"].append(item)
            return claim

    def _claim_selected_assignment(self, db, t, jid, worker, now):
        """Grant one exact named queued job inside the caller's admission transaction."""
        tid = t["task_id"]
        row = job(db, tid, jid)
        if row["kind"] != "assignment" or row["assignee"] != worker:
            return None, {"reason": "not_named_assignment"}
        if row["state"] != "queued":
            # Never auto-recover/reclaim an expired or already admitted worker.
            return None, {"reason": "not_queued"}
        if any(job(db, tid, dep)["state"] != "accepted" for dep in _dependencies(db, tid, jid)):
            return None, {"reason": "prerequisite_unaccepted"}
        refusal, _ = _dispatch_window(db, t, now)
        if refusal is not None:
            return None, refusal
        lease = _grant_lease(db, tid, jid, worker, now, now + self._lease_seconds)
        return lease, None

    def checkpoint(self, task_id, note, *, job_id=None, lease=None):
        note = _text(note)
        with transaction(self._path) as db:
            t = task(db, task_id, active=True)
            now = self._clock()
            out = {"task_id": task_id, "checkpoint_at": now}
            if job_id is None:
                if lease is not None or t["note"] == note:
                    raise RuntimeProblem("provide a new task checkpoint without a job lease")
                db.execute("UPDATE tasks SET note=? WHERE task_id=?", (note, task_id))
            else:
                row = _owned(db, task_id, job_id, lease, now)
                if row["kind"] != "assignment" or row["note"] == note:
                    raise RuntimeProblem("provide a new progress note for an assignment")
                expires = now + self._lease_seconds
                db.execute(
                    "UPDATE jobs SET note=?,expires=? WHERE task_id=? AND job_id=?",
                    (note, expires, task_id, job_id),
                )
                out.update(job_id=job_id, expires=expires)
            record(db, task_id, now, "checkpoint", job_id, note)
            return out

    def finish(self, task_id, job_id, lease, result):
        """An assignment submission still requires a different review label."""
        return self._finish(task_id, job_id, lease, _text(result))

    def _finish(self, tid, jid, lease, result, *, passed=None, digest=None, permit=None, guard=None):
        with transaction(self._path) as db:
            now = self._clock()
            row = _owned(db, tid, jid, lease, now)
            if permit is not None and _resident.admission(db, tid, now, permit):
                raise LostLease("resident ownership lost")
            if permit is not None and permit.attachment is not None:
                fresh = self._clock()
                if fresh < now:
                    permit.clock_rollback.set()
                if _resident._loss(_resident._row(db, tid), permit, fresh):
                    raise LostLease("resident ownership lost")
                row = _owned(db, tid, jid, lease, fresh)
                now = fresh
            if guard is not None and not guard(db):
                raise LostLease("review source no longer matches the approved submission")
            if (row["kind"] == "assignment") != (passed is None):
                raise RuntimeProblem("wrong result type for job")
            state = "submitted" if passed is None else ("accepted" if passed else "blocked")
            db.execute(
                "UPDATE jobs SET state=?,result=?,lease_hash=NULL,expires=NULL,"
                "artifact_sha256=? WHERE task_id=? AND job_id=?", (state, result, digest, tid, jid)
            )
            if state == "accepted" and permit is not None and permit.attachment is not None:
                permit.attachment.accepted(db, row, digest)
            record(db, tid, now, state, jid, result)
            return {"task_id": tid, "job_id": jid, "state": state, "attempt": row["attempt"]}

    def review(self, task_id, job_id, attempt, reviewer, evidence, *, accept):
        reviewer, evidence = _worker(reviewer), _text(evidence)
        if not isinstance(accept, bool) or type(attempt) is not int:
            raise RuntimeProblem("specify the submission attempt and a review decision")
        with transaction(self._path) as db:
            task(db, task_id, active=True)
            row = job(db, task_id, job_id)
            if row["state"] != "submitted" or row["attempt"] != attempt:
                raise RuntimeProblem("no current matching submission")
            if reviewer == row["worker"]:
                raise RuntimeProblem("the submitting worker cannot review this assignment")
            state = "accepted" if accept else "queued"
            db.execute(
                "UPDATE jobs SET state=?,reviewer=?,feedback=?,result=?,artifact_sha256=? "
                "WHERE task_id=? AND job_id=?",
                (state, reviewer, evidence, row["result"] if accept else None,
                 row["artifact_sha256"] if accept else None, task_id, job_id),
            )
            record(db, task_id, self._clock(), "approved" if accept else "changes_requested",
                   job_id, f"{reviewer}: {evidence}")
        return {"task_id": task_id, "job_id": job_id, "state": state, "reviewer": reviewer}

    def worker(self, task_id, job_ids, *, max_seconds):
        """Wait and dispatch a fixed local selection under a revocable lease."""
        return _resident.work(self, task_id, job_ids, _number(max_seconds, 1, 86400))

    def run(self, task_id, *, project=None, wait_seconds=0):
        """Drain only eligible, explicitly queued file checks, never assignments."""
        from ._runner import run_checks

        root = self.project if project is None else local_path(project)
        return run_checks(self, task_id, root.resolve(), _number(wait_seconds, 0, 86400))
