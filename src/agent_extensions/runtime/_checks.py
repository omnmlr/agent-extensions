"""Bounded, local read-only jobs. Never run a command supplied by a job."""

from __future__ import annotations

import hashlib
import json
import math
import ntpath
import os
import re
import stat
from contextlib import ExitStack, contextmanager
from pathlib import Path

from ._store import RuntimeProblem

_LIMITS = {"sha256": 256 * 1024 * 1024, "json": 1024 * 1024}


_DEVICE = re.compile(
    r"(?:CON(?:IN\$|OUT\$)?|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³])", re.IGNORECASE
)


class _Invalid(Exception):
    pass


def validate_path(name: str) -> None:
    """Use a single portable, non-hidden, relative-path grammar."""
    if (
        not isinstance(name, str)
        or not 1 <= len(name) <= 1024
        or name.count("/") >= 32
        or (hasattr(ntpath, "isreserved") and ntpath.isreserved(name))
        or re.search(r'[\\:*?"<>|\x00-\x1f\x7f]', name)
        or any(
            not part
            or part.startswith(".")
            or part.endswith((" ", "."))
            or _DEVICE.fullmatch(part.partition(".")[0].rstrip())
            for part in name.split("/")
        )
    ):
        raise RuntimeProblem("use a relative, non-hidden file path with forward slashes")


def _plain(info, *, directory=False) -> None:
    ok = stat.S_ISDIR(info.st_mode) if directory else (
        stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    )
    if not ok or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise _Invalid("expected an ordinary local file without links")


@contextmanager
def _open(root: Path, name: str):
    validate_path(name)
    parts = name.split("/")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    with ExitStack() as stack:
        if os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW"):
            directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            folder = os.open(root, directory_flags)
            stack.callback(os.close, folder)
            for part in parts[:-1]:
                folder = os.open(part, directory_flags, dir_fd=folder)
                stack.callback(os.close, folder)
            fd = os.open(parts[-1], flags | os.O_NOFOLLOW, dir_fd=folder)
        else:
            # Portable fallback assumes a trusted workspace with stable directories.
            path = root
            for part in parts[:-1]:
                path /= part
                _plain(path.lstat(), directory=True)
            path /= parts[-1]
            _plain(path.lstat())
            fd = os.open(path, flags)
        stack.callback(os.close, fd)
        info = os.fstat(fd)
        _plain(info)
        yield fd, info


def _version(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _bounded_text(buf):
    """Reject deeply nested containers before entering the recursive decoder."""
    text = buf.decode("utf-8")
    quoted = escaped = False
    depth = 0
    for char in text:
        if escaped:
            escaped = False
        elif quoted and char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif not quoted and char in "[{":
            depth += 1
            if depth > 128:
                raise ValueError("too deeply nested")
        elif not quoted and char in "]}":
            depth -= 1
            if depth < 0:
                raise ValueError("unbalanced container")
    return text


def _distinct(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _finite(token):
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("non-finite number")
    return value


def inspect_file(root: Path, claim: dict, guard) -> tuple[bool, str, str | None]:
    """Never retain file contents, unexpected digests or parser output in job state."""
    kind, name = claim["kind"], claim["label"]
    if kind not in _LIMITS:
        raise RuntimeProblem("not an approved file check")
    size_limit = _LIMITS[kind]
    digest = hashlib.sha256()
    buf = bytearray()
    total = 0
    try:
        guard()
        with _open(root, name) as (fd, before):
            if before.st_size > size_limit:
                raise _Invalid("file exceeds check size limit")
            while block := os.read(fd, 1024 * 1024):
                total += len(block)
                if total > size_limit:
                    raise _Invalid("file exceeds check size limit")
                digest.update(block)
                if kind == "json":
                    buf.extend(block)
                if total % (8 * 1024 * 1024) < len(block):
                    guard()
            with _open(root, name) as (_, after):
                if total != before.st_size or _version(before) != _version(after):
                    raise _Invalid("file changed during check")
        if kind == "sha256":
            if digest.hexdigest() != claim["expected"]:
                raise _Invalid("SHA-256 mismatch")
        else:
            try:
                json.loads(
                    _bounded_text(buf),
                    object_pairs_hook=_distinct,
                    parse_constant=_finite,
                    parse_float=_finite,
                )
            except (ValueError, RecursionError) as exc:
                raise _Invalid("expected bounded UTF-8 JSON with distinct keys") from exc
        return True, f"{kind} passed; {total} bytes", digest.hexdigest()
    except _Invalid as exc:
        return False, str(exc), None
    except OSError:
        return False, "cannot inspect file; check its path, permissions and links", None
