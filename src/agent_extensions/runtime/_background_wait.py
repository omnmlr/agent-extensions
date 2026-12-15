"""Bounded foreground reading of one existing background receipt."""

from contextlib import closing
from math import ceil
import sqlite3
import time

from ._background import _APP, _ID, _BackgroundPaths, _receipt_snapshot
from ._queue import _number
from ._store import RuntimeProblem

_INTERVAL = 0.5


class _ReadBusy(Exception):
    """A zero-busy SQLite read did not obtain a snapshot."""


def _peek(scope, request_id):
    """Never wait in SQLite, create state, or choose a new project on retry."""
    if scope.scope_loss(scope.identities):
        raise RuntimeProblem("background project or state identity changed")
    try:
        kwargs = {"uri": True, "timeout": 0, "isolation_level": None}
        if hasattr(sqlite3, "LEGACY_TRANSACTION_CONTROL"):
            kwargs["autocommit"] = sqlite3.LEGACY_TRANSACTION_CONTROL
        # The scope constructor has not touched SQLite. Even the initial
        # header/schema read is on this read-only, zero-busy connection.
        with closing(sqlite3.connect(scope._path.as_uri() + "?mode=ro", **kwargs)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("BEGIN")
            app = db.execute("PRAGMA application_id").fetchone()[0]
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if (app, version) != (_APP, 4):
                raise RuntimeProblem("unknown background state; no migration or repair is performed")
            row = db.execute(
                "SELECT i.task_id,i.snapshot,i.spawned,i.admission,i.denial,i.generation,"
                "i.terminal,i.issued_wall,i.issued_steady,i.startup_seconds,i.first_job,i.first_attempt "
                "FROM detach_intent i JOIN tasks t ON t.task_id=i.task_id "
                "WHERE i.request_id=? AND t.project=?",
                (request_id, str(scope.project)),
            ).fetchone()
            if row is None:
                raise RuntimeProblem("unknown launch receipt in this project")
            return _receipt_snapshot(db, scope._clock, request_id, row)
    except sqlite3.Error as exc:
        code = getattr(exc, "sqlite_errorcode", None)
        if type(code) is int and (code & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise _ReadBusy from None
        raise RuntimeProblem("background receipt could not be read safely") from None


def _observe(read, request_id, limit, deadline, *, clock=time.monotonic, sleep=time.sleep):
    latest = None
    reads = busy = 0
    outcome = "timeout"
    code = 1

    try:
        # Explicit bound even if sleep and monotonic progress are unavailable.
        for _ in range(ceil(limit / _INTERVAL) + 1):
            if clock() >= deadline:
                break
            reads += 1
            try:
                receipt = read()
            except _ReadBusy:
                receipt = None
                busy += 1
            remaining = deadline - clock()
            if remaining <= 0:
                break  # A late snapshot does not establish an on-time outcome.
            if receipt is not None:
                latest = receipt
                if receipt["admission"] == "denied":
                    outcome = "admission_denied"
                    break
                terminal = receipt["durable_worker_terminal"]
                if terminal is not None:
                    outcome = "terminal_observed"
                    code = 0 if terminal == "drained" else 1
                    break
            sleep(min(remaining, _INTERVAL))
    except KeyboardInterrupt:
        outcome, code = "interrupted", 130
    if outcome == "timeout" and latest is None and reads > 0 and busy == reads:
        outcome, code = "storage_busy", 2
    return {
        "request_id": request_id, "wait_outcome": outcome, "last_receipt": latest,
        "worker_cancellation": "not_requested", "exit_code": code,
    }


def wait_for_receipt(state_dir, project, request_id, max_seconds):
    limit = _number(max_seconds, 1, 60)
    if not isinstance(request_id, str) or not _ID.fullmatch(request_id):
        raise RuntimeProblem("invalid launch receipt ID")
    deadline = time.monotonic() + limit
    try:
        scope = _BackgroundPaths(state_dir, project=project)  # No database read or create.
    except KeyboardInterrupt:
        return {"request_id": request_id, "wait_outcome": "interrupted", "last_receipt": None,
                "worker_cancellation": "not_requested", "exit_code": 130}
    return _observe(lambda: _peek(scope, request_id), request_id, limit, deadline)
