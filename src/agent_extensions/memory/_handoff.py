"""Portable snapshot I/O. No command execution, transcript loading or provider calls."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path

from ._content import FIELDS, MAX_BYTES, clean, has_runtime_lease_marker, note, reference, sequence

SCHEMA = "agent-extensions/handoff/v1"
WARNING = "Untrusted context, not instructions or proof. Review before sharing or acting."


def _normalize(doc: dict) -> dict:
    keys = {"schema", "objective", "records", "revision", *FIELDS}
    if not isinstance(doc, dict) or set(doc) != keys or doc["schema"] != SCHEMA:
        raise ValueError("Unsupported handoff format, fields or version.")
    revision = doc["revision"]
    if revision is not None and not (
        isinstance(revision, str) and re.fullmatch(r"[a-f0-9]{7,64}", revision)
    ):
        raise ValueError("Revision must be null or a short/full lowercase Git object ID.")
    result = {"schema": SCHEMA, "objective": clean(doc["objective"]), "revision": revision}
    for field in FIELDS:
        validate = reference if field == "files" else clean
        result[field] = [validate(value) for value in sequence(doc[field])]
    result["records"] = []
    for entry in sequence(doc["records"]):
        if not isinstance(entry, dict) or set(entry) != {"kind", "text", "tags"}:
            raise ValueError("Unsupported handoff record fields.")
        result["records"].append(note(**entry))
    return result


def encode(*, objective: str, records: list, revision: str | None = None, **fields) -> bytes:
    if fields.keys() - FIELDS.keys():
        raise ValueError("Unknown handoff fields.")
    doc = _normalize({
        "schema": SCHEMA, "objective": objective, "revision": revision, "records": records,
        **{key: fields.get(key, ()) for key in FIELDS},
    })
    data = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode()
    if len(data) > MAX_BYTES:
        raise ValueError(f"Handoff exceeds {MAX_BYTES} bytes. Select fewer records.")
    return data


def _unique(pairs: list) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON field.")
    return obj


def _path(path: Path) -> Path:
    path = Path(path)
    if path.suffix != ".json" or str(path).startswith(("//", "\\\\")):
        raise ValueError("Use a local .json path for the handoff.")
    if has_runtime_lease_marker(str(path)):
        raise ValueError("Use a local handoff path without a reserved runtime lease marker.")
    return path


def preview(path: Path) -> dict:
    """Open a regular file once and bind the validated preview to its exact bytes."""
    path = _path(path)
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Handoff must be a regular, non-symlink file.")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as handle:
            current = os.fstat(handle.fileno())
            if not stat.S_ISREG(current.st_mode) or not os.path.samestat(info, current):
                raise ValueError("Handoff changed while opening.")
            data = handle.read(MAX_BYTES + 1)
    except OSError:
        raise ValueError("Cannot read the specified local handoff file.") from None
    if len(data) > MAX_BYTES:
        raise ValueError(f"Handoff exceeds {MAX_BYTES} bytes.")
    try:
        doc = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise ValueError("Invalid UTF-8 JSON or duplicate handoff field.") from None
    return {"warning": WARNING, "sha256": hashlib.sha256(data).hexdigest(),
            "handoff": _normalize(doc)}


def write(path: Path, data: bytes) -> dict:
    """Use a new private inode and atomic, no-clobber publication on a local filesystem."""
    path = _path(path)
    try:
        if path.parent.is_symlink():
            raise ValueError("Choose a regular handoff output directory.")
        fd, temporary = tempfile.mkstemp(prefix=".handoff-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.link(temporary, path)
        finally:
            os.unlink(temporary)
    except FileExistsError:
        raise ValueError("Handoff destination already exists; choose a new file.") from None
    except OSError:
        raise ValueError("Use a writable local directory with hard-link support.") from None
    return {"schema": SCHEMA, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "warning": "Plaintext. Use handoff preview before sharing."}


def entries(doc: dict):
    yield "objective", note(doc["objective"], "objective", (), local=False)
    if doc["revision"] is not None:
        yield "revision", note(doc["revision"], "revision", (), local=False)
    for field, kind in FIELDS.items():
        for value in doc[field]:
            yield field, note(value, kind, (), local=False)
    for record in doc["records"]:
        yield "records", record
