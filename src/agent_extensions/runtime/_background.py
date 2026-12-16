"""Opt-in Linux deterministic background-check scope; no agent launcher."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from .._paths import is_link

from . import _resident
from ._queue import PROFILES, Runtime, _number
from ._store import _initialize_schema, _private, job, local_path, task, transaction, RuntimeProblem

# A separate path and application ID; ordinary/older runtimes never open
# this file. No existing task, store, checkpoint or receipt is imported.
_APP = 0x41455842  # AEXB: distinct from foreground and the unshipped lab.
_SUBDIR = "background-checks-v4"
_STARTUP = 3.0
_TOKEN_BYTES = 32
_MAX_SECONDS = 600
_ID = re.compile("[0-9a-f]{32}")
_SHA = re.compile("[0-9a-f]{64}")
_SCHEMA = (
    """CREATE TABLE detach_intent (
        request_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks,
        epoch INTEGER NOT NULL, snapshot TEXT NOT NULL, identities TEXT NOT NULL,
        plan_sha256 TEXT NOT NULL,
        proof_hash BLOB NOT NULL, issued_wall REAL NOT NULL, issued_steady REAL NOT NULL,
        startup_seconds REAL NOT NULL, max_seconds REAL NOT NULL,
        spawned INTEGER NOT NULL DEFAULT 0,
        admission TEXT NOT NULL DEFAULT 'issued' CHECK(admission IN ('issued','denied','admitted')),
        denial TEXT, generation INTEGER, first_job INTEGER, first_attempt INTEGER,
        terminal TEXT,
        UNIQUE(task_id,generation),
        CHECK((admission='admitted')=(generation IS NOT NULL)),
        CHECK((admission='denied')=(denial IS NOT NULL)),
        CHECK((first_job IS NULL)=(first_attempt IS NULL))
    )""",
    "CREATE INDEX detach_intent_task_receipt "
    "ON detach_intent(task_id,issued_wall DESC,request_id DESC)",
    """CREATE TABLE detach_accepted (
        request_id TEXT NOT NULL REFERENCES detach_intent,
        job_id INTEGER NOT NULL, attempt INTEGER NOT NULL, artifact_sha256 TEXT NOT NULL,
        PRIMARY KEY(request_id,job_id)
    )""",
    """CREATE TRIGGER detach_scope_immutable
        BEFORE UPDATE OF request_id,task_id,epoch,snapshot,identities,plan_sha256,proof_hash,
        issued_wall,issued_steady,startup_seconds,max_seconds ON detach_intent
        BEGIN SELECT RAISE(ABORT,'immutable launch scope'); END""",
    """CREATE TRIGGER detach_terminal AFTER UPDATE OF state ON residents
        WHEN NEW.state='exited' AND OLD.state!='exited'
        BEGIN UPDATE detach_intent SET terminal=NEW.reason
            WHERE task_id=NEW.task_id AND generation=NEW.generation
            AND terminal IS NULL; END""",
)


def _identity(path, *, folder, private=True):
    info = path.lstat()
    if private or not folder:
        _private(info, folder=folder)
    elif (not stat.S_ISDIR(info.st_mode) or is_link(info) or info.st_uid != os.getuid()
          or info.st_mode & 0o022):
        raise RuntimeProblem("use an owner-controlled local directory without links or shared writes")
    return [info.st_dev, info.st_ino]


def _local_root(value, *, create=False, project=False):
    value = local_path(value)
    try:
        path = local_path(value.expanduser()).absolute()
    except RuntimeError as exc:
        raise RuntimeProblem("cannot expand the local background scope") from exc
    try:
        canonical = path.resolve()
    except RuntimeError as exc:
        raise RuntimeProblem("use a canonical local directory without linked ancestors") from exc
    if canonical != path:
        raise RuntimeProblem("use a canonical local directory without linked ancestors")
    try:
        _identity(path, folder=True, private=False)
    except FileNotFoundError:
        if not create:
            message = ("use an existing owner-controlled background project directory" if project
                       else "background state does not exist; create an explicit task first")
            raise RuntimeProblem(message) from None
        # Creation is explicit and limited to one missing state leaf. No
        # recursively writable parent or permission repair.
        _identity(path.parent, folder=True, private=False)
        path.mkdir(mode=0o700, exist_ok=True)
        _identity(path, folder=True, private=False)
    return path


class _BackgroundPaths:
    """Resolve private background paths without opening a database."""

    def __init__(self, state_dir, *, project=None, create=False):
        if sys.platform != "linux":
            raise RuntimeProblem("background file checks are qualified only on supported Linux installations")
        self._clock = time.time
        self.project = _local_root(project if project is not None else Path.cwd(), project=True)
        self.state_dir = _local_root(state_dir, create=create)
        directory = self.state_dir / _SUBDIR
        self._path = directory / (
            hashlib.sha256(os.fsencode(self.project)).hexdigest() + ".sqlite3"
        )
        if create:
            directory.mkdir(mode=0o700, exist_ok=True)
        try:
            _identity(directory, folder=True)
        except FileNotFoundError:
            raise RuntimeProblem("background state does not exist; create an explicit task first") from None
        new_file = False
        if create:
            try:
                fd = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
                new_file = True
        try:
            self.identities = self._identities()
        except FileNotFoundError:
            raise RuntimeProblem("background state does not exist; create an explicit task first") from None
        self._new_file = new_file

    def _identities(self):
        return [
            _identity(self.project, folder=True, private=False),
            _identity(self.state_dir, folder=True, private=False),
            _identity(self._path.parent, folder=True),
            _identity(self._path, folder=False),
        ]

    def scope_loss(self, identities):
        for index, path in enumerate((self.project, self.state_dir, self._path.parent, self._path)):
            try:
                current = _identity(path, folder=index < 3, private=index >= 2)
            except (OSError, RuntimeProblem):
                current = None
            if current != identities[index]:
                return "project_identity_changed" if index == 0 else "state_identity_changed"
        return None


class BackgroundRuntime(_BackgroundPaths, Runtime):
    """Isolated finite file-check scope, never opened by ordinary Runtime."""

    def __init__(self, state_dir, *, project=None, create=False):
        super().__init__(state_dir, project=project, create=create)
        self._lease_seconds = 900
        new_file = self._new_file
        with transaction(self._path, write=new_file) as db:
            if new_file:
                _initialize_schema(db, self.project, native_background=False)
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute(f"PRAGMA application_id={_APP}")
                db.execute("PRAGMA user_version=4")
            app, version = (db.execute("PRAGMA " + key).fetchone()[0]
                            for key in ("application_id", "user_version"))
            if (app, version) != (_APP, 4):
                raise RuntimeProblem("unknown background state; no migration or repair is performed")
            if db.execute("SELECT 1 FROM tasks WHERE project!=? LIMIT 1", (str(self.project),)).fetchone():
                raise RuntimeProblem("state belongs to another project")


def _json(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _fingerprint(value):
    return hashlib.sha256(_json(value).encode("ascii")).hexdigest()


def _definitions(db, tid, ids):
    """Bound transitive definitions, edges and previously accepted identities."""
    chosen = set(ids)
    closure = set(ids)
    parents = {}
    for child, parent in db.execute(
        "SELECT job_id,prerequisite FROM dependencies WHERE task_id=? ORDER BY job_id DESC,prerequisite",
        (tid,),
    ):
        if child in closure:
            closure.add(parent)
            parents.setdefault(child, []).append(parent)
    definitions = []
    for ident in sorted(closure):
        entry = job(db, tid, ident)
        if entry["kind"] not in ("sha256", "json"):
            raise RuntimeProblem("background tasks accept only first-party file checks")
        accepted = entry["state"] == "accepted"
        if not accepted:
            if entry["state"] == "running":
                raise RuntimeProblem("inspect held checks; pause and resume expired work before making a fresh plan")
            if entry["state"] != "queued":
                raise RuntimeProblem("blocked check; preserve history and enroll a fresh check set")
            if ident not in chosen:
                raise RuntimeProblem("select unresolved prerequisites explicitly")
        digest = entry["artifact_sha256"] if accepted else None
        if accepted and not _SHA.fullmatch(digest or ""):
            raise RuntimeProblem("historical check lacks a bound digest; enroll a fresh check set")
        definition = _fingerprint([entry["kind"], entry["label"], entry["expected"], parents.get(ident, [])])
        definitions.append([ident, ident in chosen, accepted, entry["attempt"], digest, definition])
    return definitions


def _historical(snapshot):
    return [{"job_id": j, "attempt": n, "is_selected": selected}
            for j, selected, historical, n, _, _ in snapshot if historical]


def _request(db, request_id):
    if not isinstance(request_id, str) or not _ID.fullmatch(request_id):
        raise RuntimeProblem("invalid launch receipt ID")
    row = db.execute("SELECT * FROM detach_intent WHERE request_id=?", (request_id,)).fetchone()
    if row is None:
        raise RuntimeProblem("unknown launch receipt")
    return row


@dataclass(frozen=True)
class Ticket:
    request_id: str
    proof: bytes = field(repr=False)


def _check_plan(db, runtime, tid, ids, limit, now):
    prepared = _resident._prepare_start(db, runtime, tid, ids, now, background=True)
    t, _, chosen, skipped, _ = prepared
    snapshot = _definitions(db, tid, ids)
    identities = runtime._identities()
    if identities != runtime.identities:
        raise RuntimeProblem("background project or state identity changed")
    description = {
        "v": "local-background-file-check-plan-1",
        "task": tid, "epoch": t["epoch"], "profile": t["profile"], "due": t["due"],
        "last_dispatch": t["dispatched"], "identities": identities,
        "definitions": snapshot, "budget_seconds": limit,
    }
    slots, spacing = PROFILES[t["profile"]]
    allowed_from = t["due"]
    if t["dispatched"] is not None:
        allowed_from = max(allowed_from, t["dispatched"] + spacing)
    status = "qualified_for_confirmation" if chosen else "nothing_to_start"
    if chosen and allowed_from >= now + _STARTUP:
        status = "currently_deferred_beyond_startup_window"
    return prepared, snapshot, identities, _fingerprint(description), slots, spacing, status


def _budget(tid, limit):
    if not isinstance(tid, str) or not _ID.fullmatch(tid):
        raise RuntimeProblem("invalid background task ID")
    return float(_number(limit, 1, _MAX_SECONDS))


def plan(runtime, tid, ids, limit):
    limit = _budget(tid, limit)
    with transaction(runtime._path, write=False) as db:
        prepared, snapshot, _, plan_sha, slots, spacing, status = _check_plan(
            db, runtime, tid, ids, limit, runtime._clock()
        )
        t, _, _, skipped, _ = prepared
        requested = []
        for jid in sorted(ids):
            j = job(db, tid, jid)
            requested.append({
                "job_id": jid, "relative_file": j["label"], "check": j["kind"],
                "expected_sha256": j["expected"],
                "disposition": "historical_not_rerun" if jid in skipped else "would_check",
            })
    return {
        "mode": "read_only_plan", "task_id": tid, "plan_status": status,
        "requested_checks": requested, "historical_not_revalidated": _historical(snapshot),
        "profile": {"name": t["profile"], "max_leases": slots, "spacing_seconds": spacing},
        "dispatch_budget_seconds": limit, "confirm_plan_sha256": plan_sha,
        "launch_authorized": False, "artifact_contents_read": False,
    }


def issue(runtime, tid, ids, limit, *, confirmed_plan, request_id=None):
    limit = _budget(tid, limit)
    if not isinstance(confirmed_plan, str) or not _SHA.fullmatch(confirmed_plan):
        raise RuntimeProblem("provide the exact reviewed background plan SHA-256")
    if request_id is None:
        request_id = secrets.token_hex(16)
    if not isinstance(request_id, str) or not _ID.fullmatch(request_id):
        raise RuntimeProblem("invalid launch receipt ID")
    ticket = Ticket(request_id, secrets.token_bytes(_TOKEN_BYTES))
    with transaction(runtime._path) as db:
        if db.execute("SELECT 1 FROM detach_intent WHERE request_id=?", (request_id,)).fetchone():
            raise RuntimeProblem("existing launch receipt; inspect it instead of launching again")
        prepared, snapshot, identities, plan_sha, _, _, status = _check_plan(
            db, runtime, tid, ids, limit, runtime._clock()
        )
        if not hmac.compare_digest(plan_sha, confirmed_plan):
            raise RuntimeProblem("the reviewed background plan changed; inspect a fresh plan")
        if status != "qualified_for_confirmation":
            raise RuntimeProblem("the reviewed background plan cannot start now")
        epoch = prepared[0]["epoch"]
        wall, steady = runtime._clock(), time.monotonic()
        db.execute(
            "INSERT INTO detach_intent(request_id,task_id,epoch,snapshot,identities,plan_sha256,proof_hash,"
            "issued_wall,issued_steady,startup_seconds,max_seconds) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (ticket.request_id, tid, epoch, _json(snapshot), _json(identities), plan_sha,
             hashlib.sha256(ticket.proof).digest(), wall, steady, _STARTUP, limit),
        )
    return ticket


def observe_spawn(runtime, request_id):
    with transaction(runtime._path) as db:
        row = _request(db, request_id)
        if row["admission"] == "issued" and not row["spawned"]:
            db.execute("UPDATE detach_intent SET spawned=1 WHERE request_id=?", (request_id,))


def deny(runtime, request_id, reason):
    with transaction(runtime._path) as db:
        _deny(db, request_id, reason)


def _deny(db, request_id, reason):
    db.execute("UPDATE detach_intent SET admission='denied',denial=? "
               "WHERE request_id=? AND admission='issued'", (reason, request_id))
    return reason


def _startup_loss(row, wall, steady):
    if wall < row["issued_wall"] or steady < row["issued_steady"]:
        return "clock_moved_backward"
    if (wall >= row["issued_wall"] + row["startup_seconds"]
            or steady >= row["issued_steady"] + row["startup_seconds"]):
        return "startup_expired"
    return None


def admit(runtime, request_id, proof):
    """One writer transaction binds authorization, snapshot and real generation."""
    if not isinstance(proof, bytes) or len(proof) != _TOKEN_BYTES:
        return "proof_refused", None, []
    verifier = hashlib.sha256(proof).digest()
    with transaction(runtime._path) as db:
        row = _request(db, request_id)
        if not hmac.compare_digest(verifier, row["proof_hash"]):
            return "proof_refused", None, []
        if row["admission"] != "issued":
            return "already_consumed", None, []
        tid = row["task_id"]
        wall = runtime._clock()
        loss = _startup_loss(row, wall, time.monotonic())
        if not row["spawned"]:
            loss = loss or "spawn_unobserved"
        snapshot, identities = json.loads(row["snapshot"]), json.loads(row["identities"])
        if loss is None:
            loss = runtime.scope_loss(identities)
        if loss == "state_identity_changed":
            return loss, None, []
        live_task = task(db, tid)
        if loss is None and (live_task["state"] != "active" or live_task["epoch"] != row["epoch"]):
            loss = "revoked"
        if loss is None:
            ids = [j for j, selected, _, _, _, _ in snapshot if selected]
            try:
                prepared, current, _, plan_sha, _, _, _ = _check_plan(
                    db, runtime, tid, ids, row["max_seconds"], wall
                )
                if _resident._clock_moved_backward(prepared[1], wall):
                    loss = "clock_moved_backward"
                elif snapshot != current or plan_sha != row["plan_sha256"]:
                    loss = "selection_changed"
            except RuntimeProblem:
                loss = "admission_conflict"
        if loss is None:
            # Finish pathname metadata checks before the last pre-bind time
            # sample while the same writer transaction still owns admission.
            loss = runtime.scope_loss(identities)
            if loss == "state_identity_changed":
                return loss, None, []
            if loss is None:
                fresh_wall = runtime._clock()
                loss = ("clock_moved_backward" if fresh_wall < wall else
                        _startup_loss(row, fresh_wall, time.monotonic()))
        if loss is not None:
            return _deny(db, request_id, loss), None, []
        if not prepared[2]:
            return _deny(db, request_id, "nothing_to_run"), None, prepared[3]
        attachment = _Attachment(runtime, request_id, row["epoch"], tid, snapshot, identities)
        permit, skipped = _resident._bind_start(
            db, tid, fresh_wall, row["max_seconds"], prepared, attachment=attachment
        )
        prior = prepared[1]
        if prior is not None and prior["state"] != "exited":
            # Replacing an expired generation is a durable authority change,
            # not evidence that its operating-system process exited.
            db.execute("UPDATE detach_intent SET terminal='superseded' "
                       "WHERE task_id=? AND generation=? AND admission='admitted' AND terminal IS NULL",
                       (tid, prior["generation"]))
        db.execute("UPDATE detach_intent SET admission='admitted',generation=? WHERE request_id=?",
                   (permit.generation, request_id))
    return None, permit, skipped


@dataclass(frozen=True)
class _Attachment:
    runtime: BackgroundRuntime
    request_id: str
    epoch: int
    tid: str
    snapshot: list
    identities: list

    def observe(self, db, now, permit, resident):
        if loss := self.runtime.scope_loss(self.identities):
            return loss
        row = _request(db, self.request_id)
        current = task(db, self.tid)
        if current["state"] != "active" or current["epoch"] != self.epoch:
            return "revoked"
        if row["admission"] != "admitted" or row["terminal"] is not None:
            return "detached_authority_lost"
        # Metadata validation can itself take time. Recheck the same
        # admitted generation after that I/O, without another path probe.
        fresh = self.runtime._clock()
        if fresh < now:
            permit.clock_rollback.set()
        if loss := _resident._loss(resident, permit, fresh):
            return loss
        if row["first_job"] is None:
            return _startup_loss(row, fresh, time.monotonic())
        return None

    def claimed(self, db, jid, attempt):
        changed = db.execute("UPDATE detach_intent SET first_job=?,first_attempt=? "
                             "WHERE request_id=? AND first_job IS NULL",
                             (jid, attempt, self.request_id))
        return changed.rowcount == 1

    def before_submit(self, permit, claim):
        # A claim is not started I/O. A second check covers commit/wake delay
        # before submitting the very first actual Runtime file-check thread.
        if not claim.get("_first_detached"):
            return None
        with transaction(self.runtime._path, write=False) as db:
            wall = self.runtime._clock()
            loss = _resident.admission(db, self.tid, wall, permit)
            if loss is None:
                row = _request(db, self.request_id)
                resident = _resident._row(db, self.tid)
                fresh_wall = self.runtime._clock()
                if fresh_wall < wall:
                    permit.clock_rollback.set()
                loss = (_resident._loss(resident, permit, fresh_wall)
                        or _startup_loss(row, fresh_wall, time.monotonic()))
            return loss

    def accepted(self, db, row, digest):
        expected = {j: a for j, selected, historical, a, _, _ in self.snapshot
                    if selected and not historical}
        jid, attempt = row["job_id"], row["attempt"]
        if (jid not in expected or attempt != expected[jid] + 1
                or not _SHA.fullmatch(digest or "")):
            raise RuntimeProblem("detached check acceptance lacks attributable evidence")
        db.execute("INSERT INTO detach_accepted VALUES(?,?,?,?)",
                   (self.request_id, jid, attempt, digest))

    def provenance(self, db, permit):
        expected = {j: a for j, chosen, historic, a, _, _ in self.snapshot
                    if chosen and not historic}
        recorded = {j: (a, digest) for j, a, digest in db.execute(
            "SELECT job_id,attempt,artifact_sha256 FROM detach_accepted WHERE request_id=?",
            (self.request_id,),
        )}
        if expected.keys() != recorded.keys():
            return False
        for j, _, historical, attempt, digest, _ in self.snapshot:
            now = job(db, self.tid, j)
            if now["state"] != "accepted":
                return False
            if historical:
                if (now["attempt"], now["artifact_sha256"]) != (attempt, digest):
                    return False
            elif (now["worker"] != permit.worker or now["attempt"] != attempt + 1
                    or (now["attempt"], now["artifact_sha256"]) != recorded[j]):
                return False
        return True

    def terminal(self, db, permit, resident, now, reason):
        if self.runtime.scope_loss(self.identities) == "state_identity_changed":
            return "state_identity_changed"
        if reason != "drained":
            return reason
        if loss := (_resident._loss(resident, permit, now)
                    or self.observe(db, now, permit, resident)):
            return loss
        if not self.provenance(db, permit):
            return "acceptance_unattributed"
        fresh = self.runtime._clock()
        if fresh < now:
            permit.clock_rollback.set()
        return _resident._loss(resident, permit, fresh) or "drained"


def _receipt_snapshot(db, clock, request_id, row):
    snapshot = json.loads(row["snapshot"])
    resident = _resident.describe(db, row["task_id"], clock())
    live = resident if resident and resident["generation"] == row["generation"] else None
    return {
        "request_id": request_id, "task_id": row["task_id"],
        "spawn_observed": bool(row["spawned"]),
        "admission": row["admission"], "denial": row["denial"],
        "generation": row["generation"], "durable_worker_terminal": row["terminal"],
        "startup_window_observation": (
            _startup_loss(row, clock(), time.monotonic())
            if row["admission"] == "issued" else None
        ),
        "os_process_exit": "not_observed",
        "first_claim": None if row["first_job"] is None else {
            "job_id": row["first_job"], "attempt": row["first_attempt"]
        },
        "resident_observation": None if live is None else live["state"],
        "selected_job_ids": [j for j, selected, _, _, _, _ in snapshot if selected],
        "historical_accepted_not_revalidated": _historical(snapshot),
        "accepted_this_generation": [
            {"job_id": jid, "attempt": attempt} for jid, attempt in db.execute(
                "SELECT job_id,attempt FROM detach_accepted WHERE request_id=? ORDER BY job_id",
                (request_id,),
            )
        ],
    }


def receipt(runtime, request_id):
    with transaction(runtime._path, write=False) as db:
        return _receipt_snapshot(db, runtime._clock, request_id, _request(db, request_id))


def receipts(runtime, tid, *, before=None):
    """Return one bounded read-only page; no join that could expose proof hashes."""
    if not isinstance(tid, str) or not _ID.fullmatch(tid):
        raise RuntimeProblem("invalid background task ID")
    with transaction(runtime._path, write=False) as db:
        task(db, tid)
        params = [tid]
        predicate = ""
        if before is not None:
            cursor = _request(db, before)
            if cursor["task_id"] != tid:
                raise RuntimeProblem("receipt cursor is not from this task")
            predicate = "AND (issued_wall,request_id) < (?,?) "
            params.extend([cursor["issued_wall"], before])
        rows = db.execute(
            "SELECT request_id,issued_wall,spawned,admission,denial,generation,terminal "
            "FROM detach_intent WHERE task_id=? " + predicate
            + "ORDER BY issued_wall DESC,request_id DESC LIMIT 21",
            params,
        ).fetchall()
    items = [{
        "request_id": row["request_id"], "issued_wall": row["issued_wall"],
        "spawn_observed": bool(row["spawned"]), "admission": row["admission"],
        "denial": row["denial"], "generation": row["generation"],
        "durable_worker_terminal": row["terminal"],
    } for row in rows[:20]]
    return {"task_id": tid, "receipts": items,
            "next_before": items[-1]["request_id"] if len(rows) > 20 else None}
