"""Bounded foreground dispatch. Control-plane changes fence existing workers."""

import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from ._checks import inspect_file
from ._evidence import readiness, snapshot
from ._queue import PROFILES, _MAX_JOBS, _owned
from ._store import LostLease, RuntimeProblem, task, transaction


def _execute(runtime, root, claim, permit=None):
    tid, jid, lease = claim["task_id"], claim["job_id"], claim["lease"]

    def guard():
        with transaction(runtime._path, write=False) as db:
            now = runtime._clock()
            _owned(db, tid, jid, lease, now)
            if permit is not None:
                permit.guard(db, now)

    try:
        ok, detail, digest = inspect_file(root, claim, guard)
        return runtime._finish(tid, jid, lease, detail, passed=ok, digest=digest, permit=permit)
    except LostLease:
        return {"task_id": tid, "job_id": jid, "state": "interrupted"}


def run_checks(runtime, tid, root, wait_seconds):
    with transaction(runtime._path, write=False) as db:
        current = task(db, tid, active=True)
        if root != runtime.project or str(root) != current["project"]:
            raise RuntimeProblem("run file checks from the original project directory")
        epoch = current["epoch"]
    pending = set()
    results = []
    peak = 0
    next_wait = None
    wait_until = time.monotonic() + wait_seconds
    pace_until = None
    slots = max(n for n, _ in PROFILES.values())

    def collect(timeout=None):
        done, _ = wait(pending, timeout=timeout, return_when=FIRST_COMPLETED)
        for future in done:
            results.append(future.result())
        pending.difference_update(done)

    with ThreadPoolExecutor(max_workers=slots) as pool:
        try:
            while True:
                if any(result["state"] == "interrupted" for result in results):
                    reason = "interrupted"
                    break
                if len(results) + len(pending) >= _MAX_JOBS:
                    reason = "batch_limit"
                    break
                if len(pending) >= slots:
                    collect()
                    continue
                claim = runtime._claim(tid, "local-check", epoch=epoch)
                if claim["claimed"]:
                    pace_until = None
                    pending.add(pool.submit(_execute, runtime, root, claim))
                    peak = max(peak, claim["task_leases"])
                    continue
                reason = claim["reason"]
                if pending:
                    timeout = min(0.2, claim["wait_seconds"]) if reason == "paced" else None
                    collect(timeout)
                    continue
                if reason == "paced" and claim["wait_seconds"] <= 2.0:
                    # Bound automatic waiting even if the wall clock stops or
                    # another dispatcher continuously consumes every slot.
                    if pace_until is None:
                        pace_until = time.monotonic() + 2.5
                    if time.monotonic() < pace_until:
                        time.sleep(min(0.2, claim["wait_seconds"]))
                        continue
                if reason in ("scheduled", "paced"):
                    remaining = wait_until - time.monotonic()
                    if remaining > 0:
                        time.sleep(min(0.25, remaining, claim["wait_seconds"]))
                        continue
                    next_wait = claim["wait_seconds"]
                break
            while pending:
                collect()
            return _report(runtime, tid, results, reason, peak, next_wait)
        except KeyboardInterrupt:
            runtime._transition(tid, "paused", epoch=epoch)
            raise


def _report(runtime, tid, results, reason, peak, next_wait):
    results.sort(key=lambda r: r["job_id"])
    with transaction(runtime._path, write=False) as db:
        view = snapshot(db, tid)
        counts = dict(db.execute(
            "SELECT state,count(*) FROM jobs WHERE task_id=? GROUP BY state", (tid,)
        ))
    evidence = readiness(runtime, view, verify_files=view.accepted)
    blocked = counts.get("blocked", 0)
    adverse = evidence.get("exit_code") or blocked or reason in (
        "interrupted", "inactive", "resident_active", "clock_moved_backward",
    ) or any(row["state"] != "accepted" for row in results)
    return {
        "task_id": tid, "state": view.state, "checks": results, "exit_reason": reason,
        "peak_task_leases": peak, "deferred_seconds": next_wait, "job_counts": counts,
        **evidence,
        "blocked": blocked, "exit_code": 1 if adverse else 0,
    }
