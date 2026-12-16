"""Bounded, redacted local observations from native foreground turns."""

import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
import time

from ._native_turn import _usage
from ._store import RuntimeProblem, record, task, transaction


_EVENT = "native_profile_evidence_v1"
_PROFILES = ("slower", "normal", "faster")
_OUTCOMES = frozenset((
    "completed", "failed", "launch_failed", "timeout", "interrupted", "protocol_error", "output_limit",
))
_MAX_HISTORY = 500


def _observed_number(value):
    return type(value) in (float, int) and math.isfinite(value) and 0 <= value < 2**53


def admitted(db, tid, at, ordinal, profile, first, resumed):
    _record(db, tid, at, ordinal, "admitted", profile=profile, first_in_invocation=first,
            resumed=bool(resumed))


def _namespace_identity(path):
    # Validate both the procfs link type and the followed kernel identity.
    try:
        match = re.fullmatch(r"time:\[([1-9][0-9]{0,19})\]", os.readlink(path))
        info = path.stat()
    except OSError:
        return None
    if match is None or int(match[1]) != info.st_ino or info.st_dev < 0:
        return None
    return info.st_dev, info.st_ino


def _time_namespace_identity():
    current = Path("/proc/self/ns/time")
    children = Path("/proc/self/ns/time_for_children")
    active = _namespace_identity(current)
    # Linux reports timens_offsets for the child namespace. Do not attach
    # those offsets to CLOCK_MONOTONIC unless they describe this process too.
    if active is None or _namespace_identity(children) != active:
        return None
    try:
        with Path("/proc/self/timens_offsets").open("rb") as stream:
            text = stream.read(257)
    except OSError:
        return None
    if len(text) > 256:
        return None
    offsets = {}
    for line in text.splitlines():
        parts = re.fullmatch(rb"(monotonic|boottime)[ \t]+(-?[0-9]{1,19})[ \t]+([0-9]{1,9})[ \t]*", line)
        if parts is None or parts[1] in offsets:
            return None
        seconds, nanos = int(parts[2]), int(parts[3])
        if not -(2**63) <= seconds < 2**63:
            return None
        offsets[parts[1]] = (seconds, nanos)
    if (offsets.keys() != {b"monotonic", b"boottime"} or _namespace_identity(current) != active
            or _namespace_identity(children) != active):
        return None
    return (*active, *offsets[b"monotonic"])


def _steady_stamp():
    try:
        source = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
        boot = (hashlib.sha256(source.encode("ascii")).hexdigest()
                if re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", source) else None)
    except (OSError, UnicodeError):
        boot = None
    identity = _time_namespace_identity() if boot is not None else None
    domain = (hashlib.sha256(":".join(map(str, (boot, *identity))).encode("ascii")).hexdigest()
              if identity is not None else None)
    # Retain the boot-only field for same-invocation observations and for
    # journal compatibility. It is never enough to join separate invocations.
    return {"boot_clock_domain": boot, "namespace_clock_domain": domain, "steady": time.monotonic()}


def launched(db, tid, at, ordinal):
    _record(db, tid, at, ordinal, "launched", **_steady_stamp())


def ended(db, tid, at, ordinal, result):
    # The CLI adapter has already normalized usage. Re-whitelist at the
    # persistence boundary and keep missing/invalid usage as null, never zero.
    _record(db, tid, at, ordinal, "ended",
            outcome=result.outcome if result.outcome in _OUTCOMES else None,
            duration_seconds=round(result.duration_seconds, 6) if _observed_number(result.duration_seconds) else None,
            usage=_usage({"usage": result.usage}), **_steady_stamp())


def gated(db, tid, at, ordinal, passed):
    _record(db, tid, at, ordinal, "gated", passed=bool(passed))


def _record(db, tid, at, ordinal, phase, **fields):
    record(db, tid, at, _EVENT, detail=json.dumps(
        {"turn": ordinal, "phase": phase, **fields}, ensure_ascii=True, allow_nan=False,
    ))


def _is_domain(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _steady_value(value):
    boot, stamp = value.get("boot_clock_domain"), value.get("steady")
    if not _is_domain(boot) or not _observed_number(stamp):
        return None
    domain = value.get("namespace_clock_domain")
    return boot, domain if _is_domain(domain) else None, stamp


def _gap(launch, end, across_invocations):
    if launch is None or end is None:
        return None
    launch_boot, launch_domain, launch_time = launch
    end_boot, end_domain, end_time = end
    if launch_boot != end_boot or launch_time < end_time:
        return None
    if across_invocations and (launch_domain is None or end_domain is None):
        return None  # Includes historical boot-only observations.
    if launch_domain is not None and end_domain is not None and launch_domain != end_domain:
        return None
    return round(launch_time - end_time, 3)


def _value(row):
    try:
        source = row["detail"]
        if not isinstance(source, str) or len(source) > 1024 or not _observed_number(row["at"]):
            return None
        value = json.loads(source)
        if not isinstance(value, dict) or type(value.get("turn")) is not int:
            return None
        turn = value["turn"]
        if not 1 <= turn < 2**53:
            return None
        kind = value.get("phase")
        if (kind == "admitted" and value.get("profile") in _PROFILES
                and type(value.get("first_in_invocation")) is bool and type(value.get("resumed")) is bool):
            return turn, kind, {"profile": value["profile"], "invocation_start": value["first_in_invocation"],
                                "resumed_saved_session": value["resumed"]}
        if kind == "launched":
            return turn, kind, {"launched_at_unix": row["at"], "_launch_clock": _steady_value(value)}
        if kind == "ended":
            outcome = value.get("outcome")
            duration = value.get("duration_seconds")
            return turn, kind, {
                "outcome": outcome if isinstance(outcome, str) and outcome in _OUTCOMES else None,
                "duration_seconds": duration if _observed_number(duration) else None,
                "reported_usage": _usage({"usage": value.get("usage")}),
                "result_saved_at_unix": row["at"], "_result_clock": _steady_value(value),
            }
        if kind == "gated" and type(value.get("passed")) is bool:
            return turn, kind, {"artifact_gate": "verified_at_run" if value["passed"] else "unmet_at_run"}
    except (ValueError, RecursionError, TypeError, OverflowError):
        pass
    return None


def _series(values):
    return {
        "samples": len(values), "min": min(values) if values else None,
        "median": statistics.median(values) if values else None,
        "max": max(values) if values else None,
    }


def _summary(rows):
    summary = {}
    for profile in _PROFILES:
        subset = [row for row in rows if row["profile"] == profile]
        if not subset:
            continue
        actual = [row for row in subset if row["launched_at_unix"] is not None]
        reported = [row for row in actual if row["reported_usage"] is not None]
        # Exec emits a CLI usage summary, not the raw server running counter.
        # On resume we cannot independently establish whether its initial
        # baseline is empty, so preserve those reports but do not sum them.
        aggregable = [row for row in reported if not row["resumed_saved_session"]]
        rated = [row for row in aggregable if row["duration_seconds"] is not None]
        within, across, omitted = [], [], 0
        for earlier, later in zip(rows, rows[1:]):
            if (earlier["profile"] != profile or later["profile"] != profile
                    or earlier["launched_at_unix"] is None or later["launched_at_unix"] is None
                    or earlier["result_saved_at_unix"] is None):
                continue
            different_invocation = later["invocation_start"]
            if earlier["_ordinal"] + 1 != later["_ordinal"]:
                omitted += 1
                continue
            gap = _gap(later.get("_launch_clock"), earlier.get("_result_clock"), different_invocation)
            if gap is None:
                omitted += 1
            else:
                (across if different_invocation else within).append(gap)
        seconds = sum(row["duration_seconds"] for row in rated)
        used = sum(row["reported_usage"]["input_tokens"] + row["reported_usage"]["output_tokens"]
                   for row in rated)
        rate = 3600 * used / seconds if seconds >= 0.000001 else None
        outcomes = {}
        for row in subset:
            name = row["outcome"] or "not_observed"
            outcomes[name] = outcomes.get(name, 0) + 1
        summary[profile] = {
            "admissions": len(subset), "confirmed_local_launches": len(actual),
            "native_turns_completed": sum(row["outcome"] == "completed" for row in actual),
            "artifact_gates_verified_at_run": sum(row["artifact_gate"] == "verified_at_run" for row in actual),
            "outcomes": outcomes,
            "local_launch_duration_seconds": _series([row["duration_seconds"] for row in actual
                                                       if row["duration_seconds"] is not None]),
            "same_invocation_inter_turn_gap_seconds": _series(within),
            "cross_invocation_inter_turn_gap_seconds": _series(across),
            "omitted_unaligned_gap_samples": omitted,
            "turns_with_reported_usage": len(reported),
            "launched_turns_without_reported_usage": len(actual) - len(reported),
            "fresh_session_usage_turns": len(aggregable),
            "resume_usage_reports_excluded_from_aggregates": len(reported) - len(aggregable),
            "fresh_session_reported_input_tokens": sum(r["reported_usage"]["input_tokens"] for r in aggregable)
                                                   if aggregable else None,
            "fresh_session_reported_output_tokens": sum(r["reported_usage"]["output_tokens"] for r in aggregable)
                                                    if aggregable else None,
            "fresh_session_timed_usage_turns": len(rated),
            "fresh_session_reported_tokens_per_active_turn_hour": round(rate, 2) if rate is not None else None,
        }
    return summary


def _cohort(db, tid, limit):
    task(db, tid)
    # Maximum four observations per admission. Read one additional attempt
    # so the result can tell the caller the bounded view is truncated.
    journal_limit = 16 * (limit + 1)
    # Bound the indexed task scan even when a long tail contains only
    # unrelated queue events. The outer limit also bounds decoded samples.
    source = db.execute(
        """SELECT at,detail FROM (
            SELECT event_id,at,event,detail FROM events WHERE task_id=?
            ORDER BY event_id DESC LIMIT ?
        ) WHERE event=? ORDER BY event_id DESC LIMIT ?""",
        (tid, journal_limit, _EVENT, 4 * (limit + 1)),
    ).fetchall()
    turns = {}
    for row in reversed(source):
        parsed = _value(row)
        if parsed is None:
            continue
        ordinal, phase, fields = parsed
        if phase == "admitted":
            turns[ordinal] = {
                **fields, "_ordinal": ordinal, "admitted_at_unix": row["at"], "launched_at_unix": None,
                "result_saved_at_unix": None, "outcome": None, "duration_seconds": None,
                "reported_usage": None, "artifact_gate": "not_observed",
            }
        elif ordinal in turns:
            turns[ordinal].update(fields)
    rows = list(turns.values())[-limit:]
    native = db.execute("SELECT turns_admitted FROM native_runs WHERE task_id=?", (tid,)).fetchone()
    outstanding = max(0, native[0] - len(rows)) if native is not None else 0
    summary = _summary(rows)
    public_rows = [{k: v for k, v in row.items() if not k.startswith("_")} for row in rows]
    for observation in public_rows:
        observation["usage_scope"] = (
            "unknown" if observation["reported_usage"] is None
            else "resumed_turn_report_not_qualified_for_aggregation" if observation["resumed_saved_session"]
            else "fresh_session_turn_report"
        )
    return {
        "observation_window": {
            "limit": limit, "max_recent_journal_rows": journal_limit, "sampled_admissions": len(rows),
            "excluded_older_or_uninstrumented_admissions": outstanding,
            "first_admitted_at_unix": rows[0]["admitted_at_unix"] if rows else None,
            "last_admitted_at_unix": rows[-1]["admitted_at_unix"] if rows else None,
        },
        "observations": public_rows, "profiles": summary,
    }


def report(runtime, tid, *, against=None, limit=120):
    if type(limit) is not int or not 1 <= limit <= _MAX_HISTORY:
        raise RuntimeProblem(f"evidence limit must be between 1 and {_MAX_HISTORY}")
    if against == tid:
        raise RuntimeProblem("choose a different task when comparing separate histories")
    with transaction(runtime._path, write=False) as db:
        cohorts = [_cohort(db, tid, limit)]
        if against is not None:
            cohorts.append(_cohort(db, against, limit))
    return {
        "schema": "ae.native.profile-evidence.v1", "scope": "unattested_local_cli_events",
        "cohorts": cohorts, "current_artifact_verification": "not_checked",
        "model_performance_inferred": False, "cost_estimated": False,
    }
