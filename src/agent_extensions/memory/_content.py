"""Shared validation for explicit local notes and portable, untrusted data."""

from __future__ import annotations

import re
import unicodedata
from pathlib import PurePosixPath

KINDS = ("note", "decision", "failure", "preference", "outcome", "evidence", "reference")
FIELDS = {
    "constraints": "constraint", "completed": "completed", "remaining": "remaining",
    "files": "file", "evidence": "evidence", "failures": "failure", "next_steps": "next_step",
}
ALL_KINDS = tuple(dict.fromkeys((*KINDS, "objective", "revision", *FIELDS.values())))
MAX_TEXT = 2048
MAX_ITEMS = 16
MAX_BYTES = 65_536

# Keep the literal ASCII reservation aligned with runtime's local lease guard.
# Reject incomplete markers too; a user may have copied only part of a lease.
_RUNTIME_LEASE_PREFIX = "ae_lease_"


def has_runtime_lease_marker(value: str) -> bool:
    return _RUNTIME_LEASE_PREFIX in value

# A last line of defence, not a guarantee that arbitrary text is safe to share.
_SENSITIVE = re.compile(
    r"-----BEGIN [^\n]*PRIVATE KEY-----|"
    r"\b(?:sk-[\w-]{12,}|gh[pousr]_\w{12,}|github_pat_\w{12,}|AKIA[A-Z0-9]{16}|"
    r"xox[baprs]-[\w-]{10,}|AIza[\w-]{25,}|eyJ[\w-]{6,}\.[\w-]{6,}\.[\w-]{6,})|"
    r"\bbearer\s+[\w~+./=-]{6,}|\bBasic\s+[A-Za-z0-9+/]{16,}=*|"
    r"(?<![\w.-])[\w.-]*(?:api[ _-]?key|access[ _-]?key|secret|token|password|passwd|"
    r"cookie|authorization|private[ _-]?key)['\"]?\s*[:=]\s*\S|"
    r"(?-i:(?:^|\s)(?:export\s+)?[A-Z][A-Z0-9_]{2,}=\S)|"
    r"\b\w+://[^\s/]+@|(?<![\w.+-])[\w.+-]+@[\w.-]+\.\w+|"
    r"(?:/home/|/Users/|[a-z]:[\\/]Users[\\/])\S|^[ \t]*(?:assistant|system|user|developer|tool)\s*:",
    re.I | re.M,
)


def clean(value: str, length: int = MAX_TEXT) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= length:
        raise ValueError(f"Expected 1 to {length} characters.")
    if any(c not in "\n\r\t" and unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in value):
        raise ValueError("Unsupported control, invisible formatting or surrogate character.")
    result = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if not result or len(result) > length:
        raise ValueError("Expected nonblank text within the size limit.")
    if has_runtime_lease_marker(result) or _SENSITIVE.search(result):
        raise ValueError("Possible credential, personal detail or transcript. Use a safe summary.")
    return result


def label(value: str, *, project: bool = False) -> str:
    value = clean(value, 64 if project else 24)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
        raise ValueError("Use a project or tag label made of letters, digits, ., _ and -.")
    return value if project else value.lower()


def checked_id(value: str, *, digest: bool = False) -> str:
    size = 64 if digest else 16
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{%d}" % size, value) is None:
        raise ValueError(f"Expected {size} lowercase hexadecimal characters.")
    return value


def sequence(values, limit: int = MAX_ITEMS):
    if not isinstance(values, (list, tuple)) or len(values) > limit:
        raise ValueError(f"Expected up to {limit} items.")
    return values


def note(text: str, kind: str, tags, *, local: bool = True) -> dict:
    if kind not in (KINDS if local else ALL_KINDS):
        raise ValueError("Unsupported memory kind.")
    return {"kind": kind, "text": clean(text), "tags": sorted({label(t) for t in sequence(tags, 8)})}



def revision(value: str) -> str:
    """Validate an inert user-supplied Git object label without invoking Git."""
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{7,64}", value):
        raise ValueError("Revision must be null or a short/full lowercase Git object ID.")
    return value

def reference(value: str) -> str:
    """A path is an inert reference. Do not resolve or open it."""
    value = clean(value, 256)
    if (PurePosixPath(value).is_absolute() or any(c in value for c in ":\\\n\t")
            or any(p in ("", ".", "..", "~") or p.lower().startswith(".env")
                   or p.lower() in {".git", ".ssh", ".aws", ".npmrc", ".netrc"}
                   or p.lower().endswith((".pem", ".p12", ".key"))
                   for p in value.split("/"))):
        raise ValueError("Only share nonsensitive repository-relative file references.")
    return value
