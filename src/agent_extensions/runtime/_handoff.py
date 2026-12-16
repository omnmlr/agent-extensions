"""Export selected, inert task context through the existing local handoff format."""

from pathlib import Path

from ..memory import _handoff
from ..memory._content import MAX_ITEMS, clean
from ..memory._store import Memory
from ._store import _MAX_JOBS, RuntimeProblem, local_path, read_project


def export(state_dir, task_id, output, *, checkpoint=False, job_ids=(), revision=None,
           memory_project=None, memory_record_ids=()):
    if (memory_project is not None) != bool(memory_record_ids):
        raise RuntimeProblem("use --memory-project together with --include-memory-record")
    if (len(job_ids) > MAX_ITEMS or len(set(job_ids)) != len(job_ids)
            or any(type(jid) is not int or not 1 <= jid <= _MAX_JOBS for jid in job_ids)):
        raise RuntimeProblem("select at most sixteen distinct assignment IDs between 1 and 256")
    project = local_path(Path.cwd()).resolve()
    remaining, completed, evidence = [], [], []
    with read_project(state_dir, project) as db:
        objective_columns = "objective, note" if checkpoint else "objective"
        record = db.execute(
            f"SELECT {objective_columns} FROM tasks WHERE task_id=? AND project=?",
            (task_id, str(project)),
        ).fetchone()
        if record is None:
            raise RuntimeProblem("unknown task in this project")
        if checkpoint:
            if record["note"] is None:
                raise RuntimeProblem("no task checkpoint is saved")
            evidence = [clean(record["note"])]
        for jid in sorted(job_ids):
            selected = db.execute(
                "SELECT label, state FROM jobs WHERE task_id=? AND job_id=? AND kind='assignment'",
                (task_id, jid),
            ).fetchone()
            if selected is None or selected["state"] == "cancelled":
                raise RuntimeProblem("select existing assignments that are not cancelled")
            state = selected["state"]
            field = completed if state == "accepted" else remaining
            field.append(f"Assignment {jid} (recorded {state}): " + clean(selected["label"]))
        objective = record["objective"]
    # The runtime and Memory stores have separate read snapshots; no provider
    # launches here and no local Memory label or IDs enter the portable packet.
    records = (Memory(state_dir, memory_project).select_handoff_records(memory_record_ids)
               if memory_project is not None else [])
    data = _handoff.encode(objective=objective, records=records, revision=revision,
                           remaining=remaining, completed=completed, evidence=evidence)
    return _handoff.write(output, data)
