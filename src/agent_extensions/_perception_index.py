"""Resumable local navigation from bounded Perception watch receipts."""

from decimal import Decimal, InvalidOperation
from hashlib import sha256
from hmac import compare_digest
import json
import os
from pathlib import Path
import re
import stat

from . import perception as p
from ._perception_output import output_directory, pinned_outputs_supported

_SCHEMA = "agent-extensions.perception/navigation-index/v1"
_MAX_CHECKPOINT = 512 * 1024
_MAX_WINDOWS = 64
_MAX_BATCH = 8
_ORDINARY_MOVING_MEDIA = {".mov", ".mp4", ".m4v", ".mkv", ".webm", ".gif"}
_SHA = re.compile(r"[0-9a-f]{64}")


def _ms(value, minimum, maximum):
    try:
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,3})?", value):
            raise ValueError
        result = int(Decimal(value) * 1000)
    except (ValueError, InvalidOperation):
        raise p.MediaError("index time values require seconds with at most three decimal places") from None
    if not minimum <= result <= maximum:
        raise p.MediaError("index time outside its allowed range")
    return result


def _plan(args):
    start = _ms(args.start, 0, 86_400_000)
    end = _ms(args.end, 50, 86_400_000)
    window = _ms(args.window, 1000, 60_000)
    overlap = _ms(args.overlap, 125, 30_000)
    if end - start < 50 or overlap * args.hz < 1000 or overlap * 2 > window:
        raise p.MediaError("index needs a 50 ms interval and overlap of one probe bucket to half a window")
    pairs = []
    position = start
    while position < end:
        stop = min(position + window, end)
        pairs.append([position, stop])
        if len(pairs) > args.max_windows:
            raise p.MediaError("index plan exceeds the explicit window cap; narrow the interval or raise the cap")
        if stop == end:
            break
        position = stop - overlap
    spec = {"start_ms": start, "end_ms": end, "window_ms": window,
            "overlap_ms": overlap, "hz": args.hz, "preview_selection_frames": 6,
            "max_windows": args.max_windows}
    return spec, pairs


def _sig(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mode,
            info.st_mtime_ns, info.st_ctime_ns, info.st_nlink)


def _read_file(path, cap, *, keep=False, private=False):
    """Bound I/O, reject linked leaves, and verify same file before and after."""
    before = path.lstat()
    if (not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= cap
            or (private and (before.st_nlink != 1 or before.st_uid != os.geteuid()
                             or before.st_mode & 0o077))):
        raise p.MediaError("unexpected input size or file type, or checkpoint is not private")
    digest = sha256()
    data = bytearray()
    size = 0
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if _sig(before) != _sig(os.fstat(stream.fileno())):
            raise p.MediaError("index input changed while opening")
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if size > cap:
                raise p.MediaError("index input exceeded its read limit")
            digest.update(chunk)
            if keep:
                data.extend(chunk)
        if (size != before.st_size or _sig(before) != _sig(os.fstat(stream.fileno()))
                or _sig(before) != _sig(path.lstat())):
            raise p.MediaError("index input changed during read")
    return (_sig(before), digest.hexdigest(), bytes(data))


def _algorithm():
    # Content pins qualify this local code and executables, not their whole dependency closure.
    paths = [(name, Path(p._tool(name)).resolve(strict=True)) for name in ("ffmpeg", "ffprobe")]
    paths += [("perception", Path(p.__file__).resolve()), ("index", Path(__file__).resolve())]
    pins, identities = {}, {}
    for name, path in paths:
        identity, pin, _ = _read_file(path, 128 * 1024 * 1024)
        pins[name] = pin
        identities[name] = (path, identity)
    return pins, identities


def _unchanged(source, requested, signature, tools):
    if _sig(source.lstat()) != signature or _sig(requested.lstat()) != signature:
        raise p.MediaError("index source changed; preserve the existing checkpoints")
    for name, (path, original) in tools.items():
        if (_sig(path.lstat()) != original or
                (name in ("ffmpeg", "ffprobe") and Path(p._tool(name)).resolve(strict=True) != path)):
            raise p.MediaError("index decoder or algorithm changed; preserve the existing checkpoints")


def _number(value):
    return (type(value) is int or type(value) is float) and 0 <= value <= 86_400


def _candidate(row, first, last):
    return (isinstance(row, list) and len(row) == 4
            and _number(row[0]) and _number(row[1])
            and first <= row[0] < row[1] <= last
            and type(row[2]) is bool
            and (row[3] is None or (isinstance(row[3], list) and len(row[3]) == 4
                 and all(type(i) is int for i in row[3])
                 and 0 <= row[3][0] < row[3][2] <= 64 and 0 <= row[3][1] < row[3][3] <= 36)))


def _record_valid(record, span, hz):
    if not isinstance(record, dict):
        return False
    if record == {"state": "failed", "reason": "window_inspection_failed"}:
        return True
    keys = {"state", "first_s", "last_s", "probes", "largest_probe_gap_s",
            "candidates", "omitted_candidates"}
    if set(record) != keys or record["state"] != "sampled":
        return False
    first, last, probes, gap, events, omitted = (
        record["first_s"], record["last_s"], record["probes"], record["largest_probe_gap_s"],
        record["candidates"], record["omitted_candidates"],
    )
    return (_number(first) and _number(last) and span[0] / 1000 <= first <= last < span[1] / 1000
            and type(probes) is int and 1 <= probes <= ((span[1] - span[0]) * hz + 999) // 1000
            and (gap is None if probes == 1 else isinstance(gap, list) and len(gap) == 2
                 and all(_number(t) for t in gap) and first <= gap[0] < gap[1] <= last)
            and type(omitted) is int and 0 <= omitted < probes
            and isinstance(events, list) and len(events) <= 12 and len(events) + omitted < probes
            and all(_candidate(row, first, last) for row in events))


def _collect(source, span, hz):
    try:
        result = p.inspect_media(source, start=span[0] / 1000, seconds=(span[1] - span[0]) / 1000,
                                 hz=hz, frames=6, sampling_gaps=True, timeline=True)
    except p.MediaError:
        return {"state": "failed", "reason": "window_inspection_failed"}
    visual = result["visual"]
    probes = visual["sampling_gaps"]["probes"]
    timeline = visual["timeline"]
    gap = probes["largest_between"]
    return {
        "state": "sampled", "first_s": probes["first_s"], "last_s": probes["last_s"],
        "probes": visual["probe_count"],
        "largest_probe_gap_s": [gap["after_s"], gap["before_s"]] if gap else None,
        "omitted_candidates": timeline["omitted_candidates"],
        "candidates": [
            [event["after_s"], event["observed_s"], event["global_candidate"],
             event["approximate_region_grid"]]
            for event in timeline["candidates"]
        ],
    }


def _resume(path, pin, binding, windows, hz):
    if (path is None) != (pin is None) or (pin is not None and not _SHA.fullmatch(pin)):
        raise p.MediaError("resume requires both a private checkpoint and its reviewed SHA-256")
    if path is None:
        return [None] * len(windows)
    requested = Path(path).absolute()
    resolved = p._local(path)
    folder = resolved.parent.lstat()
    if folder.st_uid != os.geteuid() or folder.st_mode & 0o077:
        raise p.MediaError("resume checkpoint folder must be private and owned")
    identity, observed, blob = _read_file(resolved, _MAX_CHECKPOINT, keep=True, private=True)
    if (_sig(requested.lstat()) != identity or _sig(resolved.parent.lstat()) != _sig(folder)
            or not compare_digest(pin, observed)):
        raise p.MediaError("resume checkpoint does not match reviewed SHA-256 or path")
    try:
        document = json.loads(blob)
    except (ValueError, RecursionError):
        raise p.MediaError("invalid navigation checkpoint") from None
    if (not isinstance(document, dict) or document.get("schema") != _SCHEMA
            or document.get("binding") != binding or not isinstance(document.get("windows"), list)
            or len(document["windows"]) != len(windows)):
        raise p.MediaError("checkpoint does not bind this source, plan and local algorithm")
    records = document["windows"]
    if not all(row is None or _record_valid(row, span, hz) for row, span in zip(records, windows)):
        raise p.MediaError("invalid navigation checkpoint observations")
    return records


def _summary(records, windows):
    groups = {}
    coverage = []
    for index, (record, span) in enumerate(zip(records, windows), 1):
        entry = {"window": index, "requested_ms": span, "state": "pending"}
        coverage.append(entry)
        if record is None:
            continue
        entry.update({key: val for key, val in record.items() if key != "candidates"})
        for row in record.get("candidates", []):
            key = (row[0], row[1], row[2], tuple(row[3]) if row[3] is not None else None)
            found = groups.setdefault(key, {"last_before_s": row[0], "first_observed_s": row[1],
                                           "kind": "global" if row[2] else "localized",
                                           "region_grid_xyxy": row[3], "source_windows": []})
            if index not in found["source_windows"]:
                found["source_windows"].append(index)
    counts = {state: sum(row["state"] == state for row in coverage)
              for state in ("sampled", "failed", "pending")}
    return {"counts": counts, "coverage": coverage,
            "candidates": sorted(groups.values(), key=lambda event: (event["last_before_s"],
                                                                     event["first_observed_s"]))}


def _index(args):
    if not pinned_outputs_supported() or not hasattr(os, "O_NONBLOCK"):
        raise p.MediaError("navigation index requires checked directory descriptors")
    spec, windows = _plan(args)
    requested = Path(args.media_path).absolute()
    source = p._local(args.media_path)
    if source.suffix.lower() not in _ORDINARY_MOVING_MEDIA:
        raise p.MediaError("navigation index requires a supported local video")
    destination = p._local(args.output)
    if destination.exists() or not destination.parent.is_dir():
        raise p.MediaError("index output must be a new directory below a trusted folder")
    parent = destination.parent.lstat()
    identity, source_hash, _ = _read_file(source, p._MAX_BYTES)
    pins, tools = _algorithm()
    binding = {"source_sha256": source_hash, "source_suffix": source.suffix.lower(),
               "plan": spec, "algorithm": pins}
    records = _resume(args.resume, args.resume_sha256, binding, windows, args.hz)
    _unchanged(source, requested, identity, tools)
    pending = [i for i, row in enumerate(records) if row is None][:args.batch]
    interrupted = False
    latest = None
    performed = 0
    with output_directory(destination, Path(args.output).absolute(), require_pinned=True,
                          expected_parent=parent) as writer:
        def save(step, observed):
            state = {"schema": _SCHEMA, "binding": binding, "windows": observed,
                     "resumed_from_sha256": args.resume_sha256}
            data = (json.dumps(state, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()
            if len(data) > _MAX_CHECKPOINT:
                raise p.MediaError("navigation checkpoint exceeds its byte limit")
            return writer.write(f"checkpoint-{step:02}.json", data)

        latest = save(0, records)
        try:
            for step, index in enumerate(pending, 1):
                _unchanged(source, requested, identity, tools)
                row = _collect(source, windows[index], args.hz)
                _unchanged(source, requested, identity, tools)
                if not _record_valid(row, windows[index], args.hz):
                    raise p.MediaError("decoder produced inconsistent navigation evidence")
                observed = records.copy()
                observed[index] = row
                receipt = save(step, observed)
                records, latest, performed = observed, receipt, step
        except KeyboardInterrupt:
            interrupted = True
        _unchanged(source, requested, identity, tools)
    report = _summary(records, windows)
    counts = report["counts"]
    status = ("interrupted" if interrupted else "partial_failures" if counts["failed"]
              else "pending" if counts["pending"] else "sampled_plan")
    return {"schema": _SCHEMA, "checkpoint": latest, "processed_this_call": performed,
            "status": status, "native_model_analysis": False,
            "exit_code": 130 if interrupted else 1 if counts["failed"] else 0, **report}


def register(modes):
    parser = modes.add_parser("index", help="Build or resume a bounded video review shortlist.",
                              allow_abbrev=False)
    parser.add_argument("media_path", metavar="VIDEO")
    parser.add_argument("--start", required=True, help="First requested second on the media clock.")
    parser.add_argument("--end", required=True, help="Exclusive end second on the media clock.")
    parser.add_argument("--window", required=True, help="Maximum seconds per window (1..60).")
    parser.add_argument("--overlap", required=True, help="Seconds of overlap at each seam.")
    parser.add_argument("--hz", required=True, type=int, choices=range(1, 9))
    parser.add_argument("--max-windows", required=True, type=int, choices=range(1, _MAX_WINDOWS + 1),
                        metavar="1..64", help="Refuse plans that need more windows.")
    parser.add_argument("--batch", required=True, type=int, choices=range(1, _MAX_BATCH + 1),
                        metavar="1..8", help="Maximum pending windows to inspect in this run.")
    parser.add_argument("--output", required=True, metavar="NEW_DIR")
    parser.add_argument("--resume", metavar="CHECKPOINT")
    parser.add_argument("--resume-sha256", metavar="DIGEST")

    def handle(args):
        try:
            return _index(args)
        except p.MediaError as exc:
            return {"error": str(exc), "exit_code": 2}
        except (OSError, RuntimeError):
            return {"error": "navigation index unavailable; check trusted paths and permissions",
                    "exit_code": 2}

    parser.set_defaults(handler=handle)
