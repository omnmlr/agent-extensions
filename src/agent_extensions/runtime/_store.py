"""Private, single-machine SQLite storage. A transaction never runs a job."""

from __future__ import annotations

import errno
import hashlib
import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path
from time import monotonic_ns

from .._paths import is_link, windows_path_ok

# Explicit statements: executescript() can commit a pending transaction.
_MAX_JOBS = 256
_APP_ID = 0x41455852  # AEXR
_SCHEMA_V1 = (
    """CREATE TABLE tasks (
        task_id TEXT PRIMARY KEY, objective TEXT NOT NULL, project TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('active','paused','stopped','completed')),
        profile TEXT NOT NULL, created REAL NOT NULL, due REAL NOT NULL,
        dispatched REAL, epoch INTEGER NOT NULL DEFAULT 0, note TEXT, decision TEXT
    )""",
    """CREATE TABLE jobs (
        task_id TEXT NOT NULL REFERENCES tasks, job_id INTEGER NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('assignment','sha256','json')),
        label TEXT NOT NULL, expected TEXT, assignee TEXT, worker TEXT,
        state TEXT NOT NULL CHECK(state IN
            ('queued','running','submitted','accepted','blocked','cancelled')),
        attempt INTEGER NOT NULL DEFAULT 0, interruptions INTEGER NOT NULL DEFAULT 0,
        lease_hash BLOB, expires REAL, note TEXT, result TEXT,
        reviewer TEXT, feedback TEXT,
        PRIMARY KEY(task_id, job_id),
        CHECK((state='running') = (lease_hash IS NOT NULL)),
        CHECK((state='running') = (expires IS NOT NULL))
    )""",
    """CREATE TABLE dependencies (
        task_id TEXT NOT NULL, job_id INTEGER NOT NULL, prerequisite INTEGER NOT NULL,
        PRIMARY KEY(task_id,job_id,prerequisite),
        CHECK(prerequisite < job_id),
        FOREIGN KEY(task_id, job_id) REFERENCES jobs,
        FOREIGN KEY(task_id, prerequisite) REFERENCES jobs
    )""",
    """CREATE TABLE events (
        event_id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks,
        at REAL NOT NULL, event TEXT NOT NULL, job_id INTEGER, detail TEXT
    )""",
    "CREATE INDEX events_by_task ON events(task_id, event_id)",
    "PRAGMA user_version = 1",
)


class RuntimeProblem(ValueError):
    """The requested operation is invalid in the current queue state."""


class RuntimeStateReadOnly(RuntimeProblem):
    """An explicit local write restriction, not a reason to choose another path silently."""

    def __init__(self):
        super().__init__("Runtime state is not writable in this environment. "
                         "Use an authorized writable local state directory.")


class LostLease(RuntimeProblem):
    """A previous claim no longer owns the job."""


class StorageContention(RuntimeProblem):
    """SQLite BUSY/LOCKED with a sanitized transaction-local observation."""

    def __init__(self, phase, code, elapsed_ns, rolled_back):
        super().__init__("Runtime storage is locked. Inspect task status before retrying.")
        self.phase = phase
        self.code = code
        self.elapsed_ms = round(elapsed_ns / 1_000_000, 3)
        self.outcome = (
            "not_started" if phase in ("open", "configure", "begin")
            else "rolled_back" if rolled_back else "unknown"
        )

    def receipt(self):
        return {
            "error": str(self), "exit_code": 2,
            "storage_contention": {
                "phase": self.phase, "sqlite_errorcode": self.code,
                "sqlite_result": {sqlite3.SQLITE_BUSY: "SQLITE_BUSY",
                                  sqlite3.SQLITE_LOCKED: "SQLITE_LOCKED"}[self.code & 0xff],
                "phase_elapsed_ms": self.elapsed_ms, "transaction_outcome": self.outcome,
            },
        }


def local_path(value):
    if not windows_path_ok(value):
        raise RuntimeProblem("use a local path, not a network or device namespace")
    return Path(value)


def _directory(path, *, parents=False, create=True):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if not create:
            raise
        path.mkdir(parents=parents, mode=0o700, exist_ok=True)
        info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or is_link(info):
        raise RuntimeProblem("runtime storage must be a local directory without links")
    return info


def _private(info, *, folder: bool) -> None:
    if folder:
        ok = stat.S_ISDIR(info.st_mode)
    else:
        ok = stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if is_link(info):
        ok = False
    if os.name == "posix":
        ok = ok and info.st_uid == os.getuid() and not info.st_mode & 0o077
    if not ok:
        raise RuntimeProblem("runtime storage must be private, owned and not a link")


def _store_path(state_dir: Path, project: Path, *, create: bool) -> Path:
    raw = local_path(state_dir)
    try:
        state_dir = raw.expanduser()
    except RuntimeError as exc:
        raise RuntimeProblem("cannot expand the state directory's home") from exc
    if state_dir != raw:
        local_path(state_dir)
    info = _directory(state_dir, parents=True, create=create)
    if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o022):
        raise RuntimeProblem("use a trusted, local state directory")
    directory = state_dir.resolve() / "runtime"
    _private(_directory(directory, create=create), folder=True)
    key = hashlib.sha256(os.fsencode(os.path.normcase(project))).hexdigest()
    return directory / f"{key}.sqlite3"


def initialize(state_dir: Path, project: Path) -> Path:
    """Require a trusted local parent; never chmod or repair another user's files."""
    try:
        path = _store_path(state_dir, project, create=True)
        try:
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            pass
        _private(path.lstat(), folder=False)
        with transaction(path) as db:
            _initialize_schema(db, project)
        return path
    except OSError as exc:
        if isinstance(exc, PermissionError) or exc.errno == errno.EROFS:
            raise RuntimeStateReadOnly() from None
        raise


@contextmanager
def read_project(state_dir: Path, project: Path):
    """Open an existing project database without creating or migrating it."""
    try:
        path = _store_path(state_dir, project, create=False)
        _private(path.lstat(), folder=False)
    except FileNotFoundError as exc:
        raise RuntimeProblem("unknown task in this project") from exc
    with transaction(path, write=False, readonly=True) as db:
        if (db.execute("PRAGMA user_version").fetchone()[0] not in (2, 3, 4, 5)
                or db.execute("PRAGMA application_id").fetchone()[0] != _APP_ID):
            raise RuntimeProblem("unsupported runtime database version; update the toolkit")
        yield db


def _initialize_schema(db, project, *, native_background=True):
    """Install the original Runtime schema on a caller-checked local store."""
    version = db.execute("PRAGMA user_version").fetchone()[0]
    app_id = db.execute("PRAGMA application_id").fetchone()[0]
    if version == 0:
        if app_id or db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
            raise RuntimeProblem("refusing to initialize a nonempty, unknown database")
        for statement in _SCHEMA_V1:
            db.execute(statement)
        version = 1
    if version == 1:
        # Only migrate this toolkit's precise first schema. Historical checks
        # have no bound digest: preserve them but require explicit rechecking.
        definitions = {r[0] for r in db.execute("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL")}
        if app_id or definitions != set(_SCHEMA_V1[:-1]):
            raise RuntimeProblem("unknown runtime storage schema")
        db.execute("ALTER TABLE jobs ADD COLUMN artifact_sha256 TEXT")
        db.execute(f"PRAGMA application_id = {_APP_ID}")
        version = 2
    elif version not in (2, 3, 4, 5) or app_id != _APP_ID:
        raise RuntimeProblem("unsupported runtime database version; update the toolkit")
    if version == 2:
        db.execute(
            """CREATE TABLE residents (
                task_id TEXT PRIMARY KEY REFERENCES tasks,
                generation INTEGER NOT NULL, nonce BLOB, job_ids TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('waiting','working','exited')),
                reason TEXT NOT NULL, started REAL NOT NULL, deadline REAL NOT NULL,
                expires REAL, heartbeat REAL NOT NULL,
                CHECK((state='exited')=(nonce IS NULL)),
                CHECK((state='exited')=(expires IS NULL))
            )"""
        )
        db.execute("PRAGMA user_version = 3")
        version = 3
    if version == 3:
        db.execute("""CREATE TABLE native_runs (
            task_id TEXT PRIMARY KEY REFERENCES tasks,
            executable TEXT NOT NULL, codex_home TEXT NOT NULL, gate_jobs TEXT NOT NULL,
            session_id TEXT,
            turns_admitted INTEGER NOT NULL DEFAULT 0, turns_started INTEGER NOT NULL DEFAULT 0,
            receipt TEXT, min_next_turn REAL NOT NULL DEFAULT 0
        )""")
        db.execute("PRAGMA user_version = 4")
        version = 4
    if native_background and version == 4:
        db.execute("""CREATE TABLE native_background_requests (
            request_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks,
            plan_hash TEXT NOT NULL UNIQUE, scope TEXT NOT NULL, proof_hash BLOB NOT NULL,
            issued REAL NOT NULL, expires_steady REAL NOT NULL,
            phase TEXT NOT NULL DEFAULT 'issued'
                CHECK(phase IN ('issued','denied','admitted','finished')),
            supervisor_spawned INTEGER NOT NULL DEFAULT 0,
            supervisor_pid INTEGER, supervisor_start_ticks TEXT,
            native_children_started INTEGER NOT NULL DEFAULT 0,
            outcome TEXT
        )""")
        db.execute("PRAGMA user_version = 5")
    if db.execute(
        "SELECT 1 FROM tasks WHERE project != ? LIMIT 1", (str(project),)
    ).fetchone():
        raise RuntimeProblem("runtime state belongs to another project")


@contextmanager
def transaction(path: Path, *, write: bool = True, readonly: bool = False):
    """One connection per operation; no replay of a failed transaction."""
    if readonly and write:
        raise ValueError("read-only database cannot begin a write transaction")
    phase, started = "open", monotonic_ns()
    failure_elapsed = None
    rolled_back = False
    try:
        kwargs = {"timeout": 5.0, "isolation_level": None}
        if hasattr(sqlite3, "LEGACY_TRANSACTION_CONTROL"):
            kwargs["autocommit"] = sqlite3.LEGACY_TRANSACTION_CONTROL
        mode = "ro" if readonly else "rw"
        with closing(sqlite3.connect(path.as_uri() + f"?mode={mode}", uri=True, **kwargs)) as db:
            phase, started = "configure", monotonic_ns()
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("PRAGMA synchronous = FULL")
            phase, started = "begin", monotonic_ns()
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                phase, started = "body", monotonic_ns()
                yield db
                phase, started = "commit", monotonic_ns()
                db.commit()
            except BaseException:
                failed_phase, original_elapsed = phase, monotonic_ns() - started
                active = db.in_transaction
                phase, started = "rollback", monotonic_ns()
                db.rollback()
                rolled_back = active and not db.in_transaction
                phase, failure_elapsed = failed_phase, original_elapsed
                raise
            phase, started = "close", monotonic_ns()
    except sqlite3.Error as exc:
        code = getattr(exc, "sqlite_errorcode", None)
        if type(code) is int and (code & 0xff) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            elapsed = failure_elapsed if failure_elapsed is not None else monotonic_ns() - started
            raise StorageContention(phase, code, elapsed, rolled_back) from exc
        if write and type(code) is int and (code & 0xff) in (sqlite3.SQLITE_READONLY, sqlite3.SQLITE_PERM):
            raise RuntimeStateReadOnly() from None
        raise RuntimeProblem("runtime storage unavailable; check locks and disk space") from exc


def record(db, tid, now, event, job_id=None, detail=None):
    db.execute(
        "INSERT INTO events(task_id,at,event,job_id,detail) VALUES (?,?,?,?,?)",
        (tid, now, event, job_id, detail),
    )


def task(db, tid, *, active=False):
    row = db.execute("SELECT * FROM tasks WHERE task_id=?", (tid,)).fetchone()
    if row is None:
        raise RuntimeProblem("unknown task")
    if active and row["state"] != "active":
        raise RuntimeProblem("task is not active")
    return row


def job(db, tid, jid):
    if type(jid) is not int or not 1 <= jid <= _MAX_JOBS:
        raise RuntimeProblem(f"job ID must be between 1 and {_MAX_JOBS}")
    row = db.execute(
        "SELECT * FROM jobs WHERE task_id=? AND job_id=?", (tid, jid)
    ).fetchone()
    if row is None:
        raise RuntimeProblem("unknown job in this task")
    return row
