"""Export selected, inert task context through the existing local handoff format."""

from pathlib import Path

from ..memory import _handoff
from ..memory._content import MAX_ITEMS, clean
from ._store import _MAX_JOBS, RuntimeProblem, local_path, read_project


def export(state_dir, task_id, output, *, checkpoint=False, job_ids=(), revision=None):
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
        data = _handoff.encode(
            objective=record["objective"], records=[], revision=revision,
            remaining=remaining, completed=completed, evidence=evidence,
        )
    return _handoff.write(output, data)
