"""Early path checks, not a sandbox or proof that a drive is physically local."""

import os
from pathlib import PureWindowsPath
import re
import stat

_DEVICE = re.compile(r"(?:CON(?:IN\$|OUT\$)?|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³])", re.IGNORECASE)
_INVALID = re.compile(r'[:*?"<>|\x00-\x1f\x7f]')


def has_network_path_prefix(value) -> bool:
    """Reject explicit UNC and Win32 namespace prefixes before calling Path.resolve()."""
    return os.fsdecode(value)[:2].replace("\\", "/") == "//"


def is_link(info: os.stat_result) -> bool:
    """Use with non-following stat. Windows junctions need not be symbolic links."""
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def valid_windows_spelling(value) -> bool:
    """Pure lexical policy for an ordinary drive-qualified or relative Windows path."""
    raw = os.fsdecode(value)
    if not raw or has_network_path_prefix(raw):
        return False
    path = PureWindowsPath(raw)
    if path.anchor and not (path.is_absolute() and re.fullmatch(r"[a-zA-Z]:", path.drive)):
        return False
    parts = path.parts[1:] if path.anchor else path.parts
    return all(
        not part.endswith((" ", "."))
        and not _INVALID.search(part)
        and not _DEVICE.fullmatch(part.partition(".")[0].rstrip())
        for part in parts
    )


def windows_path_ok(value) -> bool:
    """Check before resolve/open/mkdir. A missing tail is allowed for new paths.

    On POSIX, preserve normal POSIX names except explicit share/device prefixes.
    On Windows assume stable, trusted drives and fail closed on denied ancestors.
    Keep the caller's own ownership, file type and open-time checks.
    """
    raw = os.fsdecode(value)
    if not raw or "\x00" in raw or has_network_path_prefix(raw):
        return False
    if os.name != "nt":
        return True
    if not valid_windows_spelling(raw):
        return False
    try:
        path = PureWindowsPath(raw)
        if not path.is_absolute():
            cwd = os.getcwd()
            if not valid_windows_spelling(cwd):
                return False
            path = PureWindowsPath(cwd) / path
        if not path.is_absolute():
            return False
        current = PureWindowsPath(path.anchor)
        for i, part in enumerate(path.parts):
            if i:
                current /= part
            try:
                info = os.lstat(current)
            except FileNotFoundError:
                # No '..' segments are permitted, so no descendant can exist.
                return i != 0
            if is_link(info) or (i + 1 < len(path.parts) and not stat.S_ISDIR(info.st_mode)):
                return False
        return True
    except (OSError, ValueError):
        return False
