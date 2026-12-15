"""One human-configured artifact-digest snapshot, with no caller access to files."""

from hashlib import sha256
from pathlib import Path
import stat

from ._paths import has_network_path_prefix, is_link, valid_windows_spelling, windows_path_ok
from .evidence._input import InputError, LABEL, SHA256, matches, read_file, strict_json

MANIFEST = "manifest.json"
MAX_MANIFEST = 16 * 1024
MAX_CHECKS = 8
MAX_ARTIFACT = 256 * 1024


def _directory(value: str) -> Path:
    if (not isinstance(value, str) or not 1 <= len(value) <= 2048
            or has_network_path_prefix(value) or "\x00" in value):
        raise InputError("invalid local verification root")
    root = Path(value)
    if (not root.is_absolute() or root.parent == root or len(root.parts) > 32
            or ".." in root.parts or not windows_path_ok(value)):
        raise InputError("invalid local verification root")
    return root


def _ancestors(root: Path) -> tuple:
    """Check from the drive root before following any caller-configured directory."""
    identity = []
    for folder in (*reversed(root.parents), root):
        info = folder.lstat()
        if is_link(info) or not stat.S_ISDIR(info.st_mode):
            raise InputError("invalid local verification root")
        identity.append((info.st_dev, info.st_ino))
    return tuple(identity)


def _checks(raw: bytes) -> list[dict]:
    specification = strict_json(raw)
    if (not isinstance(specification, dict) or set(specification) != {"schema", "checks"}
            or specification["schema"] != "ae.verify.v1"
            or not isinstance(specification["checks"], list)
            or not 1 <= len(specification["checks"]) <= MAX_CHECKS):
        raise InputError("invalid hash-only verification manifest")
    checks = specification["checks"]
    seen_ids, seen_names = set(), {MANIFEST}
    for check in checks:
        if (not isinstance(check, dict) or set(check) != {"id", "file", "sha256"}
                or not matches(LABEL, check["id"]) or not matches(LABEL, check["file"])
                or not matches(SHA256, check["sha256"])
                or not valid_windows_spelling(check["file"])):
            raise InputError("invalid hash-only verification manifest")
        key, name = check["id"].casefold(), check["file"].casefold()
        if key in seen_ids or name in seen_names:
            raise InputError("ambiguous hash-only verification manifest")
        seen_ids.add(key)
        seen_names.add(name)
    return checks


def freeze(root_value: str, expected: str) -> dict:
    """Prepare plain counters only. No file handles, paths or digests escape this call."""
    if not matches(SHA256, expected):
        raise InputError("invalid manifest SHA-256")
    root = _directory(root_value)
    baseline = _ancestors(root)
    raw = read_file(Path(MANIFEST), MAX_MANIFEST, root=root)
    if sha256(raw).hexdigest() != expected:
        raise InputError("manifest SHA-256 mismatch")
    checks = _checks(raw)
    counts = {"pass": 0, "fail": 0, "unknown": 0}
    for check in checks:
        # Verify the selected directory before each read. The existing evidence
        # reader also checks the file and opens it relative to a directory fd
        # where supported. Neither check is an OS sandbox.
        if _ancestors(root) != baseline:
            raise InputError("verification root changed")
        try:
            data = read_file(Path(check["file"]), MAX_ARTIFACT, root=root)
        except InputError:
            verdict = "unknown"
        else:
            verdict = "pass" if sha256(data).hexdigest() == check["sha256"] else "fail"
        counts[verdict] += 1
    if _ancestors(root) != baseline or read_file(Path(MANIFEST), MAX_MANIFEST, root=root) != raw:
        raise InputError("verification root or manifest changed")
    return {
        "schema": "agent-extensions.mcp-verification/v1",
        "observation": "startup_snapshot",
        "verdict": "fail" if counts["fail"] else "unknown" if counts["unknown"] else "pass",
        "counts": counts,
    }
