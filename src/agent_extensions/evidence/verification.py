"""Compare externally specified requirements to immutable-in-memory artifact snapshots."""

from hashlib import sha256
from pathlib import Path

from ._input import InputError, LABEL, MIB, SHA256, matches, read_file, require, strict_json

_MAX_ARTIFACT = 8 * MIB
_MAX_TOTAL = 32 * MIB
# Even [0,0,...] takes 2n + 1 bytes for n > 0.
_MAX_ARRAY_LENGTH = (MIB - 1) // 2


def validate_check(item: dict) -> None:
    require(isinstance(item, dict) and matches(LABEL, item.get("id")),
            "each check needs a valid id")
    require(matches(LABEL, item.get("file")), "each check needs a flat filename")
    keys = item.keys() - {"id", "file"}
    require(keys == {"sha256"} or keys - {"sha256"} in ({"at", "equals"}, {"at", "array_length"}),
            "use sha256 and/or at with exactly one of equals or array_length")
    if "sha256" in item:
        require(matches(SHA256, item["sha256"]), "expected lowercase SHA-256")
    if "at" in item:
        require(isinstance(item["at"], list) and len(item["at"]) <= 32,
                "at must be an array with at most 32 keys or indices")
        for key in item["at"]:
            require((isinstance(key, str) and len(key) <= 256) or
                    (type(key) is int and 0 <= key < 2**31), "invalid JSON lookup key")
        if "array_length" in item:
            length = item["array_length"]
            require(type(length) is int and 0 <= length <= _MAX_ARRAY_LENGTH,
                    "array_length must be a nonnegative integer within the JSON size limit")
        else:
            require(not isinstance(item["equals"], (dict, list)), "equals must be a JSON scalar")


def evaluate(check: dict, data: bytes, digest: str) -> tuple[str, str]:
    if "sha256" in check and digest != check["sha256"]:
        return "fail", "digest_mismatch"
    if "at" in check:
        if len(data) > MIB:
            return "unknown", "json_limit"
        try:
            value = strict_json(data)
        except InputError:
            return "fail", "invalid_json"
        for key in check["at"]:
            if isinstance(value, dict) and key in value:
                value = value[key]
            elif isinstance(value, list) and type(key) is int and key < len(value):
                value = value[key]
            else:
                return "fail", "missing_field"
        if "array_length" in check:
            if not isinstance(value, list):
                return "fail", "not_array"
            if len(value) != check["array_length"]:
                return "fail", "array_length_mismatch"
            return "pass", "matched"
        expected = check["equals"]
        if type(value) is not type(expected) or value != expected:
            return "fail", "value_mismatch"
    return "pass", "matched"


def verify(manifest: Path, root: Path, pin: str | None = None) -> dict:
    """No commands, remote operations, directory traversal or other executable checks."""
    raw = read_file(manifest, MIB)
    digest = sha256(raw).hexdigest()
    if pin is not None:
        require(matches(SHA256, pin) and pin == digest, "manifest pin mismatch")
    spec = strict_json(raw)
    require(isinstance(spec, dict) and spec.keys() == {"schema", "checks"} and
            spec["schema"] == "ae.verify.v1", "expected an ae.verify.v1 manifest")
    checks = spec["checks"]
    require(isinstance(checks, list) and 1 <= len(checks) <= 64, "require 1 to 64 checks")
    by_file = {}
    for item in checks:
        validate_check(item)
        by_file.setdefault(item["file"], []).append(item)
    require(len({item["id"] for item in checks}) == len(checks), "duplicate check id")

    results = {}
    allowance = _MAX_TOTAL
    for name, items in by_file.items():
        try:
            data = read_file(Path(name), min(_MAX_ARTIFACT, allowance), root=root)
        except InputError:
            for item in items:
                results[item["id"]] = ("unknown", "unavailable_or_unsafe")
            continue
        allowance -= len(data)
        artifact_hash = sha256(data).hexdigest()
        for item in items:
            results[item["id"]] = evaluate(item, data, artifact_hash)
    rows = [{"id": item["id"], "verdict": results[item["id"]][0],
             "reason": results[item["id"]][1]} for item in checks]
    states = {row["verdict"] for row in rows}
    verdict = "fail" if "fail" in states else "unknown" if "unknown" in states else "pass"
    return {"verdict": verdict, "checks": rows, "manifest_sha256": digest,
            "manifest_pinned": pin is not None, "exit_code": {"pass": 0, "fail": 1, "unknown": 2}[verdict]}
