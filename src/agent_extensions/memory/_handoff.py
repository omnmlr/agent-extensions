"""Portable snapshot I/O. No command execution, transcript loading or provider calls."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path

from .._paths import is_link, windows_path_ok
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
    if not windows_path_ok(path):
        raise ValueError("Use a local .json path without filesystem redirects.")
    path = Path(path)
    if path.suffix != ".json":
        raise ValueError("Use a local .json path for the handoff.")
    if has_runtime_lease_marker(str(path)):
        raise ValueError("Use a local handoff path without a reserved runtime lease marker.")
    return path


def preview(path: Path) -> dict:
    """Open a regular file once and bind the validated preview to its exact bytes."""
    path = _path(path)
    try:
        info = path.lstat()
        if is_link(info) or not stat.S_ISREG(info.st_mode):
            raise ValueError("Handoff must be a regular, non-symlink file.")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as handle:
            current = os.fstat(handle.fileno())
            if is_link(current) or not stat.S_ISREG(current.st_mode) or not os.path.samestat(info, current):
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


class StagingCleanupError(ValueError):
    """This export did not publish, and removal of its private staging file was not verified."""

    def __init__(self, message: str, cleanup: dict[str, str]):
        super().__init__(message)
        self.cleanup = cleanup

    def result(self) -> dict:
        return {
            "error": str(self), "published": False, "exit_code": 2, "cleanup": self.cleanup,
            "warning": (
                "Inspect the named staging entry in your private output directory. "
                "Do not remove an existing destination."
            ),
        }


def _cleanup_stage(temporary: Path, original: os.stat_result | None) -> dict[str, str] | None:
    """Only remove a matching staging entry in the caller's trusted directory."""
    status = None
    try:
        current = temporary.lstat()
        if (original is None or is_link(current) or not stat.S_ISREG(current.st_mode)
                or not os.path.samestat(original, current)):
            status = "identity_unverified"
        else:
            temporary.unlink()
    except FileNotFoundError:
        pass  # No staging entry remains at the generated path.
    except OSError:
        status = "pending"
    return {"status": status, "name": temporary.name} if status else None


def write(path: Path, data: bytes) -> dict:
    """Use a private staging inode and atomic, no-clobber publication."""
    path = _path(path)
    io_error = "Use a writable local directory with hard-link support."
    try:
        parent = path.parent.lstat()
        if is_link(parent) or not stat.S_ISDIR(parent.st_mode):
            raise ValueError("Choose a regular handoff output directory.")
        fd, staging_name = tempfile.mkstemp(prefix=".handoff-", dir=path.parent)
    except OSError:
        raise ValueError(io_error) from None
    temporary = Path(staging_name)
    original, failure = None, None
    try:
        with os.fdopen(fd, "wb") as handle:
            original = os.fstat(handle.fileno())
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            failure = "Handoff destination already exists; choose a new file."
    except OSError:
        failure = io_error
    finally:
        cleanup = _cleanup_stage(temporary, original)
    if failure:
        if cleanup:
            raise StagingCleanupError(failure, cleanup) from None
        raise ValueError(failure) from None
    result = {"schema": SCHEMA, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
              "warning": "Plaintext. Use handoff preview before sharing."}
    if cleanup:
        result.update(
            published=True, cleanup=cleanup,
            warning=("Handoff exported in plaintext. Do not retry or remove the destination. "
                     "Inspect the named staging entry in your private output directory."),
        )
    return result


def entries(doc: dict):
    yield "objective", note(doc["objective"], "objective", (), local=False)
    if doc["revision"] is not None:
        yield "revision", note(doc["revision"], "revision", (), local=False)
    for field, kind in FIELDS.items():
        for value in doc[field]:
            yield field, note(value, kind, (), local=False)
    for record in doc["records"]:
        yield "records", record
