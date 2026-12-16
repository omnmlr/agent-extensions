"""Compare externally specified requirements to immutable-in-memory artifact snapshots."""

from collections.abc import Iterable, Iterator
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from ._input import ArtifactNotFound, InputError, LABEL, MIB, SHA256, matches, read_file, require, strict_json

_MAX_ARTIFACT = 8 * MIB
_MAX_TOTAL = 32 * MIB
# Even [0,0,...] takes 2n + 1 bytes for n > 0.
_MAX_ARRAY_LENGTH = (MIB - 1) // 2
_ARTIFACT_SCHEME = "ae.verify.artifacts.v1"


def _is_number(value: object) -> bool:
    # JSON integers are int and fractional/exponent forms are Decimal. A
    # bool or a string containing digits is not a numeric observation.
    return type(value) is int or (type(value) is Decimal and value.is_finite())


def validate_check(item: dict) -> None:
    require(isinstance(item, dict) and matches(LABEL, item.get("id")),
            "each check needs a valid id")
    require(matches(LABEL, item.get("file")), "each check needs a flat filename")
    keys = item.keys() - {"id", "file"}
    require(keys == {"sha256"} or keys - {"sha256"} in (
        {"at", "equals"}, {"at", "array_length"}, {"at", "number_range"},
    ), "use sha256 and/or at with exactly one of equals, array_length or number_range")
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
        elif "number_range" in item:
            bounds = item["number_range"]
            require(isinstance(bounds, dict) and bool(bounds) and
                    bounds.keys() <= {"min", "max"} and all(map(_is_number, bounds.values())),
                    "number_range requires finite numeric min, max or both")
            require(not ({"min", "max"} <= bounds.keys()) or bounds["min"] <= bounds["max"],
                    "number_range min must not exceed max")
        else:
            require(not isinstance(item["equals"], (dict, list)), "equals must be a JSON scalar")


def _assert_json(check: dict, value: object) -> tuple[str, str]:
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
    elif "number_range" in check:
        if not _is_number(value):
            return "fail", "not_number"
        bounds = check["number_range"]
        if "min" in bounds and value < bounds["min"]:
            return "fail", "number_below_min"
        if "max" in bounds and value > bounds["max"]:
            return "fail", "number_above_max"
    else:
        expected = check["equals"]
        if type(value) is not type(expected) or value != expected:
            return "fail", "value_mismatch"
    return "pass", "matched"


def _decode(data: bytes) -> tuple[object, tuple[str, str] | None]:
    if len(data) > MIB:
        return None, ("unknown", "json_limit")
    try:
        return strict_json(data), None
    except InputError:
        return None, ("fail", "invalid_json")


def _without_json(check: dict, digest: str) -> tuple[str, str] | None:
    if "sha256" in check and digest != check["sha256"]:
        return "fail", "digest_mismatch"
    return None if "at" in check else ("pass", "matched")


def evaluate(check: dict, data: bytes, digest: str) -> tuple[str, str]:
    result = _without_json(check, digest)
    if result is not None:
        return result
    value, problem = _decode(data)
    return problem if problem is not None else _assert_json(check, value)


def _verdicts(checks: Iterable[dict], data: bytes, digest: str) -> Iterator[tuple[str, str]]:
    """Reuse JSON only within this exact snapshot and only after the check's hash gate."""
    decoded = None
    for check in checks:
        result = _without_json(check, digest)
        if result is not None:
            yield result
        else:
            if decoded is None:
                decoded = _decode(data)
            value, problem = decoded
            yield problem if problem is not None else _assert_json(check, value)


def _artifact_receipt(hashes: dict[str, str], expected: int, not_found: int) -> dict:
    observed = len(hashes)
    complete = observed == expected
    digest = None
    if complete:
        aggregate = sha256(_ARTIFACT_SCHEME.encode("ascii") + b"\0")
        for name, fingerprint in sorted(hashes.items()):
            # Portable flat ASCII name, then an unambiguous separator and fixed-width hash.
            aggregate.update(name.encode("ascii") + b"\0" + bytes.fromhex(fingerprint))
        digest = aggregate.hexdigest()
    return {"scheme": _ARTIFACT_SCHEME, "sha256": digest,
            "coverage": "complete" if complete else "partial" if observed else "none",
            "expected": expected, "read": observed, "not_found": not_found,
            "unavailable": expected - observed - not_found}


def prepare_manifest(manifest: Path, pin: str | None, *, trusted_parent: bool = False):
    """Pin and validate a bounded immutable-in-use manifest snapshot before reading artifacts."""
    raw = (read_file(Path(manifest.name), MIB, root=manifest.parent)
           if trusted_parent else read_file(manifest, MIB))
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

    return digest, pin is not None, checks, by_file


def verify(manifest: Path, root: Path, pin: str | None = None, *, evidence_digest: bool = False,
           expect_evidence_sha256: str | None = None) -> dict:
    """No commands, remote operations, directory traversal or other executable checks."""
    if expect_evidence_sha256 is not None:
        require(matches(SHA256, expect_evidence_sha256), "expected lowercase SHA-256 for the artifact snapshot")
        require(matches(SHA256, pin), "expected evidence requires a valid manifest --pin")
    return verify_prepared(prepare_manifest(manifest, pin), root, evidence_digest=evidence_digest,
                           expect_evidence_sha256=expect_evidence_sha256)


def verify_prepared(prepared, root: Path, *, evidence_digest: bool = False,
                    expect_evidence_sha256: str | None = None, guard=None,
                    distinguish_missing: bool = False) -> dict:
    digest, pinned, checks, by_file = prepared
    results = {}
    hashes = {} if evidence_digest or expect_evidence_sha256 is not None else None
    not_found = 0
    allowance = _MAX_TOTAL
    for name, items in by_file.items():
        if guard is not None:
            guard()
        try:
            data = read_file(Path(name), min(_MAX_ARTIFACT, allowance), root=root)
        except InputError as error:
            if hashes is not None and isinstance(error, ArtifactNotFound):
                not_found += 1
            reason = ("missing_artifact" if distinguish_missing and isinstance(error, ArtifactNotFound)
                      else "unavailable_or_unsafe")
            for item in items:
                results[item["id"]] = ("unknown", reason)
            continue
        allowance -= len(data)
        artifact_hash = sha256(data).hexdigest()
        if hashes is not None:
            hashes[name] = artifact_hash
        if len(items) == 1:
            item = items[0]
            results[item["id"]] = evaluate(item, data, artifact_hash)
        else:
            for item, verdict in zip(items, _verdicts(items, data, artifact_hash), strict=True):
                results[item["id"]] = verdict
        del data
    if guard is not None:
        guard()
    rows = [{"id": item["id"], "verdict": results[item["id"]][0],
             "reason": results[item["id"]][1]} for item in checks]
    states = {row["verdict"] for row in rows}
    criteria = "fail" if "fail" in states else "unknown" if "unknown" in states else "pass"
    verdict = criteria
    receipt = None
    evidence_match = None
    if hashes is not None:
        receipt = _artifact_receipt(hashes, len(by_file), not_found)
        if expect_evidence_sha256 is not None:
            observed = receipt["sha256"]
            if observed is None:
                evidence_match = "unavailable"
                if verdict != "fail":
                    verdict = "unknown"
            elif observed == expect_evidence_sha256:
                evidence_match = "match"
            else:
                evidence_match = "mismatch"
                verdict = "fail"
    result = {"verdict": verdict, "checks": rows, "manifest_sha256": digest,
              "manifest_pinned": pinned, "exit_code": {"pass": 0, "fail": 1, "unknown": 2}[verdict]}
    if receipt is not None:
        result["evidence"] = receipt
    if evidence_match is not None:
        result.update(criteria_verdict=criteria, evidence_match=evidence_match)
    return result
