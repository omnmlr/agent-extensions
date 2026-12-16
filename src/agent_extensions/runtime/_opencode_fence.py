"""Private fixture admission journal. A transaction never calls the endpoint."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import astuple, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3

from ._store import _private, RuntimeProblem

_APP_ID = 0x41454F46  # AEOF
_MAX_INTENTS = 64
_TERMINALS = {"completed", "failed", "cancelled", "not_found", "conflict"}
_SCHEMA = (
    """CREATE TABLE profile (
        singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
        nonce TEXT NOT NULL
    )""",
    """CREATE TABLE scope (
        session TEXT PRIMARY KEY,
        digest BLOB NOT NULL CHECK(length(digest) = 32)
    )""",
    """CREATE TABLE admissions (
        session TEXT NOT NULL REFERENCES scope(session),
        message TEXT NOT NULL,
        payload BLOB NOT NULL CHECK(length(payload) = 32),
        outcome TEXT NOT NULL CHECK(outcome IN (
            'unresolved','completed','failed','cancelled','not_found','conflict')),
        terminal TEXT,
        CHECK((terminal IS NOT NULL) = (outcome IN ('completed','failed','cancelled'))),
        PRIMARY KEY(session, message)
    )""",
    """CREATE UNIQUE INDEX one_unresolved
        ON admissions(session) WHERE outcome = 'unresolved'""",
)


class FenceProblem(ValueError):
    """Sanitized storage error; never use as permission to fall back to POST."""


@dataclass(frozen=True)
class Pending:
    message: str
    payload: bytes


def _scope_digest(scope):
    return sha256(json.dumps(astuple(scope), separators=(",", ":")).encode()).digest()


class AdmissionFence:
    """All processes owning this fixture session must use the same private journal."""

    def __init__(self, directory, profile, *, provision=False):
        if not isinstance(directory, Path) or not directory.is_absolute():
            raise FenceProblem("select a trusted absolute private fence directory")
        if type(provision) is not bool:
            raise FenceProblem("fence provisioning must be explicit")
        self.directory = directory
        self.path = directory / "opencode-fixture-fence.sqlite3"
        self.profile = profile
        try:
            self._folder()
            if provision:
                # Must never reset a prior ledger through the fresh-state path.
                descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.close(descriptor)
            with self._transaction(write=provision, initializing=provision) as db:
                if provision:
                    for statement in _SCHEMA:
                        db.execute(statement)
                    db.execute("INSERT INTO profile(singleton, nonce) VALUES (1, ?)", (profile,))
                    db.execute(f"PRAGMA application_id = {_APP_ID}")
                    db.execute("PRAGMA user_version = 1")
        except (OSError, RuntimeProblem, sqlite3.Error) as exc:
            raise FenceProblem("fixture fence unavailable or cannot be provisioned") from exc

    def _folder(self):
        if self.directory.resolve(strict=True) != self.directory:
            raise FenceProblem("fixture fence folder must not traverse links")
        _private(self.directory.lstat(), folder=True)

    @contextmanager
    def _transaction(self, *, write=False, initializing=False):
        try:
            self._folder()
            _private(self.path.lstat(), folder=False)
            for suffix in ("-journal", "-wal", "-shm"):
                try:
                    info = Path(str(self.path) + suffix).lstat()
                except FileNotFoundError:
                    continue
                _private(info, folder=False)
                if suffix != "-journal":
                    raise FenceProblem("unexpected fixture fence journal mode")
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True,
                                         timeout=0.05, isolation_level=None)) as db:
                db.execute("PRAGMA trusted_schema = OFF")
                db.execute("PRAGMA foreign_keys = ON")
                db.execute("PRAGMA synchronous = EXTRA")
                if db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                    raise FenceProblem("unexpected fixture fence journal mode")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                if not initializing:
                    schema = {row[0] for row in db.execute(
                        "SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL"
                    )}
                    if (db.execute("PRAGMA application_id").fetchone()[0] != _APP_ID
                            or db.execute("PRAGMA user_version").fetchone()[0] != 1
                            or schema != set(_SCHEMA)
                            or db.execute("SELECT * FROM profile").fetchall() != [(1, self.profile)]):
                        raise FenceProblem("fixture fence schema or profile does not match")
                yield db
                db.commit()
        except (OSError, RuntimeProblem, sqlite3.Error) as exc:
            raise FenceProblem("fixture fence unavailable or contended") from exc

    def _check_scope(self, db, scope, *, insert=False):
        if scope.profile_id != self.profile:
            raise FenceProblem("fixture fence profile does not match")
        row = db.execute("SELECT digest FROM scope WHERE session=?", (scope.session_id,)).fetchone()
        exact = _scope_digest(scope)
        if row is None and insert:
            db.execute("INSERT INTO scope VALUES (?, ?)", (scope.session_id, exact))
        elif row is not None and row[0] != exact:
            raise FenceProblem("fixture fence refuses a changed session scope")

    def _decide(self, db, sid, message, digest):
        if db.execute(
            "SELECT 1 FROM admissions WHERE session=? AND outcome='unresolved'", (sid,),
        ).fetchone():
            return "fenced"
        old = db.execute(
            "SELECT payload FROM admissions WHERE session=? AND message=?", (sid, message),
        ).fetchone()
        if old is not None:
            return "duplicate_no_delivery" if old[0] == digest else "conflict"
        count = db.execute("SELECT count(*) FROM admissions").fetchone()[0]
        return "new" if count < _MAX_INTENTS else "conflict"

    def inspect(self, scope, message, digest):
        with self._transaction() as db:
            self._check_scope(db, scope)
            return self._decide(db, scope.session_id, message, digest)

    def reserve(self, scope, message, digest):
        with self._transaction(write=True) as db:
            self._check_scope(db, scope, insert=True)
            verdict = self._decide(db, scope.session_id, message, digest)
            if verdict == "new":
                # The commit must finish before the caller considers a POST.
                db.execute("INSERT INTO admissions VALUES (?, ?, ?, 'unresolved', NULL)",
                           (scope.session_id, message, digest))
            return verdict

    def pending(self, scope):
        with self._transaction() as db:
            self._check_scope(db, scope)
            row = db.execute("SELECT message, payload FROM admissions "
                             "WHERE session=? AND outcome='unresolved'", (scope.session_id,)).fetchone()
            return Pending(*row) if row is not None else None

    def settle(self, scope, message, digest, outcome, terminal=None):
        if outcome not in _TERMINALS:
            raise FenceProblem("invalid fixture fence settlement")
        with self._transaction(write=True) as db:
            self._check_scope(db, scope)
            identity = (scope.session_id, message, digest)
            current = db.execute("SELECT outcome, terminal FROM admissions "
                                 "WHERE session=? AND message=? AND payload=?", identity).fetchone()
            if current == (outcome, terminal):
                return  # Another read-only reconciliation observed the same result.
            if current != ("unresolved", None):
                raise FenceProblem("fixture fence settlement does not match reserved intent")
            db.execute("UPDATE admissions SET outcome=?, terminal=? "
                       "WHERE session=? AND message=? AND payload=?", (outcome, terminal, *identity))
