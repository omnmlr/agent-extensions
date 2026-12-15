"""Bounded, read-only input. Fail closed on ambiguous JSON and untrusted file types."""

from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import stat

from .._paths import windows_path_ok

MIB = 1 << 20
SHA256 = re.compile(r"[a-f0-9]{64}")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")


class InputError(ValueError):
    """Safe to display. Never interpolate arbitrary input or OS errors."""


class ArtifactNotFound(InputError):
    """Initial metadata lookup of the selected artifact reported it missing."""


def require(condition: object, message: str) -> None:
    if not condition:
        raise InputError(message)


def matches(regex: re.Pattern, value: object) -> bool:
    return isinstance(value, str) and regex.fullmatch(value) is not None


def strict_json(raw: bytes) -> object:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise InputError("duplicate JSON key")
            result[key] = value
        return result

    def number(s):
        value = Decimal(s)
        if not value.is_finite():
            raise InputError("non-finite number")
        return value

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                          parse_float=number, parse_constant=number)
    except (ValueError, OverflowError, RecursionError, InvalidOperation):
        raise InputError("expected unambiguous UTF-8 JSON") from None


def _local(st: os.stat_result) -> bool:
    return not (stat.S_ISLNK(st.st_mode) or
                getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _key(st: os.stat_result) -> tuple:
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _matches_open(before: os.stat_result, opened: os.stat_result) -> bool:
    if not (os.path.samestat(before, opened) and before.st_size == opened.st_size
            and before.st_mtime_ns == opened.st_mtime_ns):
        return False
    if os.name == "nt":
        # CPython #157671: path ctime can mean birth time while fstat ctime
        # means change time. Match birth times when exposed (3.12+) instead.
        return getattr(before, "st_birthtime_ns", None) == getattr(opened, "st_birthtime_ns", None)
    return before.st_ctime_ns == opened.st_ctime_ns


def _read_at(path: Path, limit: int, directory: int | None, artifact: bool) -> bytes:
    try:
        before = os.stat(path, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        if artifact:
            raise ArtifactNotFound("file missing or inaccessible") from None
        raise
    require(_local(before) and stat.S_ISREG(before.st_mode), "expected a regular non-link file")
    if artifact:
        require(before.st_nlink == 1, "artifact hardlinks are not allowed")
    require(before.st_size <= limit, "file exceeds input limit")
    flags = (os.O_RDONLY | getattr(os, "O_BINARY", 0) |
             getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(os.open(path, flags, dir_fd=directory), "rb") as stream:
        opened = os.fstat(stream.fileno())
        require(_local(opened) and stat.S_ISREG(opened.st_mode) and _matches_open(before, opened),
                "file changed during open")
        if artifact:
            require(opened.st_nlink == 1, "artifact hardlinks are not allowed")
        data = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
        require(len(data) <= limit and len(data) == opened.st_size
                and _local(after) and stat.S_ISREG(after.st_mode)
                and (not artifact or after.st_nlink == 1)
                and _key(opened) == _key(after), "file changed during read")
    return data


def read_file(path: Path, limit: int, *, root: Path | None = None) -> bytes:
    """When root is supplied, path must be one flat, portable artifact filename."""
    try:
        if root is None:
            require(windows_path_ok(path), "expected an ordinary local input path")
            return _read_at(path, limit, None, False)
        require(matches(LABEL, str(path)) and not str(path).endswith(".")
                and path.stem.split(".")[0].upper() not in _RESERVED,
                "expected a portable artifact filename")
        require(windows_path_ok(root), "unsafe artifact root")
        before = root.lstat()
        require(_local(before) and stat.S_ISDIR(before.st_mode), "unsafe artifact root")
        if os.open in os.supports_dir_fd and os.stat in os.supports_dir_fd:
            directory = os.open(root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) |
                                getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            try:
                require(os.path.samestat(before, os.fstat(directory)), "artifact root changed")
                return _read_at(path, limit, directory, True)
            finally:
                os.close(directory)
        data = _read_at(root / path, limit, None, True)
        require(os.path.samestat(before, root.lstat()), "artifact root changed")
        return data
    except (OSError, UnicodeError):
        raise InputError("file missing or inaccessible") from None


_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    f"{prefix}{i}" for prefix in ("COM", "LPT") for i in range(10)
}
