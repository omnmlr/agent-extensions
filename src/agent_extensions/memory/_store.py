"""Project-scoped storage, bounded lexical retrieval and reviewed handoffs."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import stat
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .._paths import is_link, windows_path_ok
from . import _handoff
from ._content import ALL_KINDS, MAX_TEXT, checked_id, clean, has_runtime_lease_marker, label, note, sequence

_APP_ID = 0x4145584D  # AEXM; identifies the storage format, not an owner.
_SCHEMA = """
CREATE TABLE notes(
    id TEXT PRIMARY KEY, project TEXT NOT NULL, source TEXT NOT NULL,
    fingerprint TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL,
    tags TEXT NOT NULL, created TEXT NOT NULL, position INTEGER, field TEXT,
    UNIQUE(project, source, fingerprint)
)
"""


def _check_private(path: Path, *, directory: bool = False):
    info = path.lstat()
    valid = stat.S_ISDIR(info.st_mode) if directory else (
        stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    )
    if os.name == "posix":
        valid = valid and info.st_uid == os.getuid() and not info.st_mode & 0o077
    if not valid or is_link(info):
        raise ValueError("Use a private, owned memory directory and regular database, without links.")


def _withhold(text: str, tags: str) -> bool:
    return has_runtime_lease_marker(text) or has_runtime_lease_marker(tags)


def _identify(db, *, write: bool) -> bool:
    version = db.execute("PRAGMA user_version").fetchone()[0]
    app_id = db.execute("PRAGMA application_id").fetchone()[0]
    if version == 0 and app_id == 0 and not db.execute(
        "SELECT 1 FROM sqlite_master LIMIT 1"
    ).fetchone():
        if not write:
            return False
        db.execute(_SCHEMA)
        db.execute("PRAGMA user_version = 1")
        db.execute(f"PRAGMA application_id = {_APP_ID}")
        return True

    if version != 1 or app_id not in (0, _APP_ID):
        raise ValueError("Unsupported memory database identity or version; preserve the original.")
    # Known older development stores had no application ID. Only the exact
    # shipped schema qualifies; ignore SQLite's automatic indexes (NULL sql).
    definitions = [tuple(row) for row in db.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL"
    )]
    if definitions != [("table", "notes", _SCHEMA.strip())]:
        raise ValueError("Unknown memory database format; preserve the original.")
    if write and not app_id:
        # Version and data layout are unchanged. Record identity only as part
        # of the caller's normal transaction; read-only access stays read-only.
        db.execute(f"PRAGMA application_id = {_APP_ID}")
    return True


def _rank(query: str):
    phrase = query.casefold()
    words = phrase.split()

    def rank(text, tags):
        if not phrase:
            return 1
        if _withhold(text, tags):
            return 0  # A withheld note can be listed, not matched by its body or tags.
        body = text.casefold()
        if phrase == body:
            return 4
        labels = " ".join(json.loads(tags))
        if phrase in body or phrase in labels:
            return 3
        return 2 if all(word in body or word in labels for word in words) else 0

    return rank


_EXCERPT_WARNING = (
    "An excerpt can omit qualifiers or contrary context. "
    "Retrieve the full note by ID before relying on it."
)


def _excerpt(text: str, phrase: str, budget: int) -> tuple[str, dict]:
    """Local verbatim preview of the first contiguous casefolded query match."""
    source_chars = len(text)

    def result(status, start=0, end=0):
        return text[start:end], {
            "status": status, "basis": "stored_unicode_codepoints",
            "start": start, "end_exclusive": end, "source_chars": source_chars,
        }

    if source_chars > MAX_TEXT:
        return result("source_outside_excerpt_limit")
    left_folded = text.casefold().find(phrase) if phrase else -1
    if left_folded < 0:
        return result("no_contiguous_body_match")
    right_folded = left_folded + len(phrase)

    # Casefold can expand a character (e.g. ß → ss); locate the original
    # codepoints so the slice and reported offsets agree with stored text.
    folded_end = left = 0
    for index, char in enumerate(text):
        folded_end += len(char.casefold())
        if folded_end <= left_folded:
            left = index + 1
        if folded_end >= right_folded:
            right = index + 1
            break
    else:
        return result("no_contiguous_body_match")
    if right - left > budget:
        return result("match_wider_than_budget")

    start = max(0, left - min(budget // 4, budget - (right - left)))
    nearby_line = text.rfind("\n", start, left)
    if nearby_line >= start:
        start = nearby_line + 1
    start = min(start, source_chars - budget)
    return result("query_matched", start, start + budget)


class Memory:
    """Use only with a trusted local state directory under the caller's control."""

    def __init__(self, state_dir: Path, project: str):
        if not windows_path_ok(state_dir):
            raise ValueError("Choose a local state directory without filesystem redirects.")
        self.state_dir = Path(state_dir)
        self.project = label(project, project=True)
        self.path = self.state_dir / "memory" / "notes.sqlite3"

    def _prepare(self, write: bool) -> bool:
        if not windows_path_ok(self.path):
            raise ValueError("Choose a local state directory without filesystem redirects.")
        if write:
            self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            root = self.state_dir.lstat()
            if is_link(root) or not stat.S_ISDIR(root.st_mode) or (
                os.name == "posix" and (root.st_uid != os.getuid() or root.st_mode & 0o022)
            ):
                raise ValueError("Choose an owned state directory not writable by others.")
            if write:
                self.path.parent.mkdir(mode=0o700, exist_ok=True)
            _check_private(self.path.parent, directory=True)
            if write:
                try:
                    fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                except FileExistsError:
                    pass
                else:
                    os.close(fd)
            _check_private(self.path)
            return True
        except FileNotFoundError:
            if write:
                raise
            return False

    @contextmanager
    def _db(self, *, write: bool = False):
        try:
            if not self._prepare(write):
                yield None
                return
            # Keep explicit BEGIN semantics even when Python changes its default.
            options = {}
            if hasattr(sqlite3, "LEGACY_TRANSACTION_CONTROL"):
                options["autocommit"] = sqlite3.LEGACY_TRANSACTION_CONTROL
            conn = sqlite3.connect(self.path, isolation_level=None, timeout=5, **options)
            with closing(conn) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA trusted_schema = OFF")
                db.execute("PRAGMA secure_delete = ON")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db if _identify(db, write=write) else None
        except (OSError, sqlite3.Error):
            raise ValueError("Could not access memory. Check local permissions, format or locks.") from None

    def _save(self, db, entry: dict, source: str, *, position=None, field=None) -> tuple[str, bool]:
        # A task can intentionally repeat a step. Deduplicate imports by file and slot.
        identity = entry if position is None else [position, field, entry]
        fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        key = self.project, source, fingerprint
        row = db.execute(
            "SELECT id FROM notes WHERE project=? AND source=? AND fingerprint=?", key
        ).fetchone()
        if row:
            return row["id"], False
        record_id = secrets.token_hex(8)
        db.execute(
            "INSERT INTO notes VALUES(?,?,?,?,?,?,?,?,?,?)",
            (record_id, *key, entry["kind"], entry["text"], json.dumps(entry["tags"]),
             datetime.now(timezone.utc).isoformat(timespec="seconds"), position, field),
        )
        return record_id, True

    def remember(self, text: str, kind: str = "note", tags=()) -> dict:
        entry = note(text, kind, tags)
        with self._db(write=True) as db:
            record_id, created = self._save(db, entry, "local")
        return {"id": record_id, "created": created}

    def recall(self, query: str = "", *, limit: int = 8, max_chars: int = 3000,
               offset: int = 0, kind: str | None = None, tag: str | None = None,
               record_id: str | None = None, include_imported: bool = False,
               handoff: str | None = None, excerpt: bool = False) -> dict:
        if type(excerpt) is not bool or (excerpt and query == ""):
            raise ValueError("--excerpt requires a nonblank query.")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("Use a limit of 1 to 50 records.")
        if type(max_chars) is not int or not 1 <= max_chars <= 16384:
            raise ValueError("Use a text budget of 1 to 16384 characters.")
        if type(offset) is not int or not 0 <= offset <= 2**31 - 1:
            raise ValueError("Invalid recall offset.")
        if query != "":
            query = clean(query, 256)
        excerpt_phrase = query.casefold() if excerpt else ""
        clauses = ["project = ?"]
        params = [self.project]
        if handoff is not None:
            clauses.append("source = ?")
            params.append(checked_id(handoff, digest=True))
        elif not include_imported:
            clauses.append("source = 'local'")
        if kind is not None:
            if kind not in ALL_KINDS:
                raise ValueError("Unsupported memory kind.")
            clauses.append("kind = ?")
            params.append(kind)
        if tag is not None:
            clauses.append("instr(tags, ?) > 0")
            params.append(json.dumps(label(tag)))
        if record_id is not None:
            clauses.append("id = ?")
            params.append(checked_id(record_id))

        # Imported task steps retain source order. Ordinary lists show newest first.
        order = "position ASC" if handoff else "rowid DESC"
        sql = f"""
            SELECT *, relevance(text, tags) AS score FROM notes
             WHERE {' AND '.join(clauses)} AND relevance(text, tags) > 0
             ORDER BY score DESC, (source = 'local') DESC, {order}
             LIMIT ? OFFSET ?
        """
        rows = []
        with self._db() as db:
            if db is not None:
                db.create_function("relevance", 2, _rank(query))
                rows = db.execute(sql, (*params, limit + 1, offset)).fetchall()
        records, available = [], max_chars
        for row in rows[:limit]:
            if not available:
                break
            # Older stores may contain notes from before the marker was reserved.
            # Keep the safe ID so the user can remove the record without echoing it.
            withheld = _withhold(row["text"], row["tags"])
            text = "" if withheld else row["text"]
            # Never split a later record; offer the next page instead.
            if records and len(text) > available:
                break
            allocated = min(len(text), available)
            truncated = len(text) > allocated
            preview, location = (text[:allocated], None)
            if excerpt and truncated:
                preview, location = _excerpt(text, excerpt_phrase, allocated)
            record = {
                "id": row["id"], "kind": row["kind"], "text": preview,
                "tags": [] if withheld else json.loads(row["tags"]), "created": row["created"],
                "truncated": truncated, "origin": "local",
            }
            if location is not None:
                record["excerpt"] = location
            if withheld:
                record["withheld"] = True
            if row["source"] != "local":
                record.update(origin="imported", handoff=row["source"],
                              position=row["position"], field=row["field"])
            records.append(record)
            # Reserve the same prefix budget even if an opt-in preview is
            # ineligible. It must not pull extra records into this page.
            available -= allocated
        result = {"records": records, "shown_chars": sum(len(row["text"]) for row in records),
                  "next_offset": offset + len(records) if len(records) < len(rows) else None,
                  "warning": _handoff.WARNING}
        if any("excerpt" in row for row in records):
            result["excerpt_warning"] = _EXCERPT_WARNING
        return result

    def forget(self, record_id: str) -> dict:
        record_id = checked_id(record_id)
        with self._db(write=True) as db:
            count = db.execute(
                "DELETE FROM notes WHERE id=? AND project=?", (record_id, self.project)
            ).rowcount
        return {"deleted": count == 1}

    def forget_handoff(self, digest: str) -> dict:
        digest = checked_id(digest, digest=True)
        with self._db(write=True) as db:
            count = db.execute(
                "DELETE FROM notes WHERE project=? AND source=?", (self.project, digest)
            ).rowcount
        return {"deleted_count": count}

    def export_handoff(self, path: Path, *, objective: str, record_ids=(), **fields) -> dict:
        ids = [checked_id(value) for value in sequence(record_ids)]
        if len(ids) != len(set(ids)):
            raise ValueError("Do not repeat record IDs.")
        records = []
        if ids:
            with self._db() as db:
                for record_id in ids:
                    row = db.execute(
                        "SELECT kind, text, tags FROM notes WHERE project=? AND id=? AND source='local'",
                        (self.project, record_id),
                    ).fetchone() if db is not None else None
                    if not row:
                        raise ValueError("Selected local record unavailable in this project.")
                    records.append(note(row["text"], row["kind"], json.loads(row["tags"])))
        data = _handoff.encode(objective=objective, records=records, **fields)
        return _handoff.write(path, data)

    preview_handoff = staticmethod(_handoff.preview)

    def import_handoff(self, path: Path, *, confirm_digest: str) -> dict:
        snapshot = self.preview_handoff(path)
        digest = snapshot["sha256"]
        if not hmac.compare_digest(checked_id(confirm_digest, digest=True), digest):
            raise ValueError("Digest mismatch. Preview and review the file again.")
        ids, count = [], 0
        with self._db(write=True) as db:
            for position, (field, entry) in enumerate(_handoff.entries(snapshot["handoff"])):
                record_id, created = self._save(db, entry, digest, position=position, field=field)
                ids.append(record_id)
                count += int(created)
        return {"sha256": digest, "created": count, "ids": ids, "warning": _handoff.WARNING}
