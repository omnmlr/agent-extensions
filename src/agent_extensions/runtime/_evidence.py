"""Point-in-time checks for historical file results. No write lock during I/O."""

from dataclasses import dataclass

from ._checks import inspect_file
from ._store import LostLease, task, transaction


@dataclass(frozen=True)
class Snapshot:
    task_id: str
    state: str
    epoch: int
    revision: int
    jobs: tuple[tuple[int, str, int], ...]
    files: tuple[tuple[int, str, str | None], ...]

    @property
    def accepted(self):
        return bool(self.jobs) and all(state == "accepted" for _, state, _ in self.jobs)


def snapshot(db, tid):
    t = task(db, tid)
    rows = db.execute(
        "SELECT job_id,state,attempt,kind,label,artifact_sha256 "
        "FROM jobs WHERE task_id=? ORDER BY job_id", (tid,)
    ).fetchall()
    # Use the transaction-ordered task history, not timestamps. Checkpoints
    # can revise a task without changing the job graph or control epoch.
    revision = db.execute(
        "SELECT coalesce(max(event_id),0) FROM events WHERE task_id=?", (tid,)
    ).fetchone()[0]
    return Snapshot(
        tid, t["state"], t["epoch"], revision,
        tuple((r["job_id"], r["state"], r["attempt"]) for r in rows),
        tuple(
            (r["job_id"], r["label"], r["artifact_sha256"])
            for r in rows if r["kind"] != "assignment" and r["state"] == "accepted"
        ),
    )


def readiness(runtime, view, *, verify_files):
    """Never equate a historical pass with fresh evidence or an atomic snapshot."""
    response = {"ready_to_close": False, "readiness": "incomplete", "stale_checks": []}
    if view.state != "active":
        response["readiness"] = view.state
        return response
    if not view.accepted and not (verify_files and view.files):
        return response
    if view.files and not verify_files:
        response["readiness"] = "verification_required"
        return response

    def guard():
        with transaction(runtime._path, write=False) as db:
            row = task(db, view.task_id)
            if row["epoch"] != view.epoch:
                raise LostLease("verification interrupted")

    # Deduplicate identical checks in this pass only. Each input was explicitly
    # selected by the operator; no file paths from assignment text are opened.
    observed = {}
    try:
        for jid, name, expected in view.files:
            key = (name, expected)
            if expected is not None and key not in observed:
                check = {"kind": "sha256", "label": name, "expected": expected}
                observed[key] = inspect_file(runtime.project, check, guard)[0]
            if not observed.get(key):
                response["stale_checks"].append(jid)
        with transaction(runtime._path, write=False) as db:
            if snapshot(db, view.task_id) != view:
                raise LostLease("task changed during verification")
    except LostLease:
        response.update(readiness="changed_during_verification", exit_code=1)
        return response
    if verify_files:
        response["verified_checks"] = [
            jid for jid, _, _ in view.files if jid not in response["stale_checks"]
        ]
    if response["stale_checks"]:
        response.update(readiness="stale", exit_code=1)
    elif view.accepted:
        response.update(readiness="ready", ready_to_close=True)
    return response
