"""Bounded local media observations; no downloads, model calls or semantic guesses."""

from __future__ import annotations

import argparse
import array
import hashlib
import io
import json
import math
import os
import re
import statistics
import struct
import subprocess
import sys
import time
import wave
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path

from ._perception_output import output_directory, pinned_outputs_supported
from ._perception_pack import make_manifest, make_sheet
from ._paths import has_network_path_prefix, windows_path_ok
from ._regions import TILE_SIZES, RegionMap

_SCHEMA = "agent-extensions.perception/v1"
# Pin the demuxer instead of trusting an extension *or* allowing playlist probing.
# In particular, use pipe demuxers for stills: image2 expands filename patterns.
_FORMATS = {
    ".mp4": "mov", ".m4v": "mov", ".mov": "mov", ".m4a": "mov",
    ".mkv": "matroska", ".webm": "matroska", ".mka": "matroska",
    ".wav": "wav", ".flac": "flac", ".mp3": "mp3", ".ogg": "ogg",
    ".opus": "ogg", ".aac": "aac", ".png": "png_pipe", ".jpg": "jpeg_pipe",
    ".jpeg": "jpeg_pipe", ".webp": "webp_pipe", ".bmp": "bmp_pipe", ".gif": "gif",
}
_MAX_BYTES = 2 * 1024**3
_MAX_PIXELS = 16_777_216
_MAX_STREAMS = 16
_MAX_SECONDS = 60
_MAX_FRAMES = 12
_PREVIEW_EDGE = 960
_DETAIL_PREVIEW_EDGE = 1600
_DETAIL_MAX_FRAMES = 3
_GRID_WIDTH, _GRID_HEIGHT = 64, 36
_GRID_BYTES = _GRID_WIDTH * _GRID_HEIGHT * 3
_TILE_WIDTH, _TILE_HEIGHT = 8, 6
_LOCAL_THRESHOLD = 0.14
_RATE = 16000
_BLOCK = _RATE // 2
_DEADLINE_S = 45
_AUDIO_JITTER_MS = 2
_PROBE_FIELDS = (
    "stream=index,codec_type,codec_name,width,height,sample_rate,channels:"
    "stream_disposition=attached_pic:format=format_name,duration"
)


class MediaError(ValueError):
    """A CLI-safe diagnostic: never interpolate user input or native tool output."""


def _tool(name: str) -> str:
    # Skip implicit/current-directory lookup, including on Windows.
    program = name + (".exe" if os.name == "nt" else "")
    for item in os.get_exec_path():
        if has_network_path_prefix(item):
            continue
        directory = Path(item)
        candidate = directory / program
        if not directory.is_absolute() or not windows_path_ok(candidate):
            continue
        try:
            # No PATHEXT search for a script adjacent to the requested .exe.
            if not candidate.is_file() or not os.access(candidate, os.X_OK):
                continue
            current = Path.cwd()
            if not windows_path_ok(current):
                continue
            here = current.resolve()
            if directory.resolve() != here and candidate.resolve().parent != here:
                return str(candidate)
        except (OSError, RuntimeError):
            continue
    raise MediaError(f"{name} not found; install FFmpeg with ffprobe on your trusted PATH")


def _run(name: str, arguments: list[str], max_output: int, deadline: float,
         max_log: int = 128 * 1024) -> tuple[bytes, bytes]:
    """Drain both pipes concurrently, abort on overflow and never echo tool diagnostics."""
    executable = _tool(name)
    if deadline <= time.monotonic():
        raise MediaError("media inspection timed out; try a shorter interval")
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ}
    env["LC_ALL"] = "C"
    try:
        process = subprocess.Popen(
            [executable, "-v", "error", "-max_alloc", "134217728", *arguments],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, shell=False,
        )
    except OSError as exc:
        raise MediaError(f"could not start {name}") from exc

    def read(pipe, limit):
        data = pipe.read(limit + 1)
        if len(data) > limit:
            process.kill()
            raise MediaError(f"{name} output exceeded safety limit")
        return data

    with process, ThreadPoolExecutor(max_workers=2) as pool:
        out = pool.submit(read, process.stdout, max_output)
        err = pool.submit(read, process.stderr, max_log)
        try:
            process.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired as exc:
            raise MediaError("media inspection timed out; try a shorter interval") from exc
        finally:
            if process.poll() is None:
                process.kill()
        raw, messages = out.result(), err.result()
    if process.returncode:
        raise MediaError(f"{name} failed; check media integrity, format and FFmpeg build")
    return raw, messages


def _local(value: str | Path) -> Path:
    # Preserve raw prefixes that pathlib might normalize before we can refuse them.
    raw = os.fsdecode(value)
    if not windows_path_ok(raw):
        raise MediaError("expected a local filesystem path without symlinks or junctions")
    path = Path(raw)
    if ":" in raw[len(path.drive):] or path.is_symlink():
        raise MediaError("URLs, streams and symlinks are not accepted")
    resolved = path.resolve()
    if has_network_path_prefix(resolved):
        raise MediaError("network paths are not supported")
    return resolved


@dataclass(frozen=True)
class _Source:
    path: Path
    demuxer: str
    identity: tuple[int, ...]
    info: dict

    def unchanged(self):
        if self.identity != _fingerprint(self.path):
            raise MediaError("input changed during inspection; retry with a stable file")

    def args(self) -> list[str]:
        return [
            "-threads", "1", "-max_streams", str(_MAX_STREAMS), "-max_pixels", str(_MAX_PIXELS),
            "-probesize", "4194304", "-analyzeduration", "2000000",
            "-protocol_whitelist", "file", "-f", self.demuxer,
        ]

    def decode(self, kind, start, seconds, filters, output, limit, deadline):
        self.unchanged()
        seek = ["-ss", f"{start:.6f}"] if start else []
        spec = self.info[kind]
        args = [
            "-nostdin", "-xerror", "-filter_threads", "1", *self.args(),
            *seek, "-t", f"{seconds:.6f}", "-i", str(self.path),
            "-map", f"0:{spec['index']}", "-threads", "1",
            "-vf" if kind == "video" else "-af", filters, *output, "pipe:1",
        ]
        if kind == "audio":
            return _run("ffmpeg", args, limit, deadline, max_log=3 * 1024**2)
        data, log = _run("ffmpeg", args, limit, deadline)
        return data, _times(log, start, seconds, 1_000_000)


def _fingerprint(path: Path) -> tuple[int, ...]:
    stat = path.stat()
    if not path.is_file() or not 0 < stat.st_size <= _MAX_BYTES:
        raise MediaError("expected a nonempty regular file up to 2 GiB")
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _audio_spec(stream):
    rate = stream.get("sample_rate")
    if isinstance(rate, str) and re.fullmatch(r"[0-9]{1,10}", rate):
        rate = int(rate)
    channels = stream.get("channels")
    return {
        "index": stream["index"], "codec": stream.get("codec_name"),
        "sample_rate_hz": rate if type(rate) is int else None,
        "channels": channels if type(channels) is int else None,
    }


def _within_signal_limits(spec):
    rate, channels = spec["sample_rate_hz"], spec["channels"]
    return (rate is not None and channels is not None
            and 0 < rate <= 384000 and 0 < channels <= 16)


def _probe(path, deadline, *, audio_stream=None, audio_streams=False):
    path = _local(path)
    demuxer = _FORMATS.get(path.suffix.lower())
    if not demuxer:
        raise MediaError("unsupported media suffix; see Perception documentation")
    source = _Source(path, demuxer, _fingerprint(path), {})
    data, errors = _run("ffprobe", [
        *source.args(), "-show_entries", _PROBE_FIELDS, "-print_format", "json",
        "-i", str(path),
    ], 64 * 1024, deadline)
    if errors:
        raise MediaError("ffprobe reported errors; inspect the original media")
    probe = json.loads(data)
    duration = probe.get("format", {}).get("duration")
    value = float(duration) if duration is not None else None
    info = source.info
    info.update({
        "bytes": source.identity[2],
        "format": probe["format"]["format_name"],
        "duration_s": value if value and math.isfinite(value) and value > 0 else None,
    })
    streams = probe.get("streams", [])
    if audio_streams or audio_stream is not None:
        # The exact native stream index, not its ordinal among audio streams.
        indices = [stream.get("index") for stream in streams]
        if (len(indices) > _MAX_STREAMS
                or any(type(i) is not int or not 0 <= i < _MAX_STREAMS for i in indices)
                or len(set(indices)) != len(indices)):
            raise MediaError("unexpected or ambiguous stream indices")
        if audio_stream is not None:
            if audio_stream not in indices:
                raise MediaError("requested audio stream index is not present")
            stream = streams[indices.index(audio_stream)]
            if (stream.get("codec_type") != "audio"
                    or stream.get("disposition", {}).get("attached_pic")):
                raise MediaError("requested stream index is not an audio stream")
    inventory = None
    if audio_streams:
        inventory = []
        for stream in streams:
            if (stream.get("codec_type") == "audio"
                    and not stream.get("disposition", {}).get("attached_pic")):
                spec = _audio_spec(stream)
                inventory.append({**spec, "within_signal_limits": _within_signal_limits(spec)})

    for stream in streams:
        kind = stream.get("codec_type")
        if kind == "audio" and audio_stream is not None and stream["index"] != audio_stream:
            continue
        if kind not in ("video", "audio") or kind in info:
            continue
        if stream.get("disposition", {}).get("attached_pic"):
            continue
        item = {"index": stream["index"], "codec": stream.get("codec_name")}
        if kind == "video":
            w, h = stream.get("width", 0), stream.get("height", 0)
            if min(w, h) <= 0 or max(w, h) > 8192 or w * h > _MAX_PIXELS:
                raise MediaError("invalid or excessive video dimensions")
            item.update(width=w, height=h)
        elif inventory is not None:
            # Technical inventory may describe an unsupported first track.
            # Keep the default descriptor only for that first track, never
            # imply that a later track has been chosen automatically.
            first = inventory[0]
            if stream["index"] != first["index"] or not first["within_signal_limits"]:
                continue
            item.update(sample_rate_hz=first["sample_rate_hz"], channels=first["channels"])
        else:
            rate, channels = int(stream.get("sample_rate", 0)), stream.get("channels", 0)
            if not 0 < rate <= 384000 or not 0 < channels <= 16:
                raise MediaError("invalid or excessive audio format")
            item.update(sample_rate_hz=rate, channels=channels)
        info[kind] = item
    if "video" not in info and "audio" not in info and not inventory:
        raise MediaError("no usable video or audio stream")
    if inventory is not None:
        info["audio_streams"] = inventory
    source.unchanged()
    return source


def _stamp():
    # Strip frame tags before emitting a single controlled timestamp marker.
    return ("metadata=mode=delete,metadata=mode=add:key=ae_sample:value=1,"
            "metadata=mode=print:key=ae_sample:file='pipe\\:2'")


def _records(log):
    lines = log.splitlines()
    if len(lines) % 2:
        raise MediaError("unexpected decoder diagnostics")
    for n in range(0, len(lines), 2):
        match = re.fullmatch(rb"frame:(\d+)\s+pts:(-?\d+)\s+pts_time:\S+\s*", lines[n])
        if not match or int(match[1]) != n // 2:
            raise MediaError("unrecognized FFmpeg timing evidence; check the decoder build")
        yield int(match[2]), lines[n + 1]


def _times(log, start, seconds, rate):
    pts = []
    for ticks, marker in _records(log):
        if marker != b"ae_sample=1":
            raise MediaError("unrecognized FFmpeg video marker")
        instant = ticks / rate
        timestamp = round(start + instant, 6)
        if not 0 <= instant < seconds or (pts and timestamp <= pts[-1]):
            raise MediaError("ambiguous or out-of-window media timing")
        pts.append(timestamp)
    return pts


def _audio_runs(log, seconds, sample_count):
    """Group adjacent decoded frames, retaining a timeline break before reblocking."""
    tolerance = _RATE * _AUDIO_JITTER_MS // 1000
    runs = []
    last_ticks = -1
    total = 0
    for ticks, marker in _records(log):
        count = re.fullmatch(rb"lavfi\.astats\.Overall\.Number_of_samples=(\d+)(?:\.0+)?", marker)
        if not count or not last_ticks < ticks < seconds * _RATE or int(count[1]) < 1:
            raise MediaError("ambiguous or out-of-window audio timing")
        length = int(count[1])
        if not runs or abs(ticks - sum(runs[-1])) > tolerance:
            runs.append((ticks, length))
            if len(runs) > 64:
                raise MediaError("too many audio timing breaks; shorten the interval")
        else:
            origin, size = runs[-1]
            runs[-1] = origin, size + length
        last_ticks = ticks
        total += length
    if total != sample_count:
        raise MediaError("audio data and timing disagree")
    return runs


def _grid(seconds, hz):
    return (
        f"trim=start=0:end={seconds:.6f},settb=AVTB,"
        f"select=isnan(prev_selected_t)+gt(floor(t*{hz}+0.000001)\\,"
        f"floor(prev_selected_t*{hz}+0.000001))"
    )


def _select(times, scores, count):
    """Anchor the first image, prioritize strong changes, then cover temporal gaps."""
    changes = []
    for i, score in enumerate(scores[1:], 1):
        neighbors = scores[max(1, i - 3):i] + scores[i + 1:i + 4]
        baseline = statistics.median(neighbors) if neighbors else 0
        if score >= 0.12 and (score >= 0.45 or score >= 1.8 * baseline):
            changes.append(i)
    ranked = sorted(changes, key=lambda i: -scores[i])
    chosen = {0: "first"}
    for i in ranked[:count - 1]:
        chosen[i] = "change"
    # A flurry of cuts at the beginning must not consume the entire budget.
    # Preserve the strongest change for a two-frame request; larger selections
    # also include a probe from the final quarter of the observed span.
    late = times[0] + 0.75 * (times[-1] - times[0])
    if count >= 3 and times[max(chosen)] < late:
        if len(chosen) == count:
            chosen.popitem()
        tail = next((i for i in ranked if times[i] >= late), len(times) - 1)
        chosen[tail] = "change" if tail in ranked else "coverage"
    while len(chosen) < min(count, len(times)):
        i = max(range(len(times)), key=lambda j: min(abs(times[j] - times[k]) for k in chosen))
        chosen[i] = "coverage"
    return sorted(chosen.items()), ranked


def _sampling_gaps(probe_times, selected_times, start, seconds):
    # The decoded timestamps and requested bounds already have microsecond
    # precision; integer arithmetic makes equal-gap tie-breaking predictable.
    scale = 1_000_000
    start_tick = round(start * scale)
    end_tick = start_tick + round(seconds * scale)

    def describe(times):
        ticks = [round(t * scale) for t in times]
        widest = max(zip(ticks, ticks[1:]), key=lambda span: span[1] - span[0],
                    default=None)
        return {
            "first_s": times[0],
            "last_s": times[-1],
            "before_first_seconds": (ticks[0] - start_tick) / scale,
            "after_last_seconds": (end_tick - ticks[-1]) / scale,
            "largest_between": (
                None if widest is None else {
                    "after_s": widest[0] / scale,
                    "before_s": widest[1] / scale,
                    "duration_s": (widest[1] - widest[0]) / scale,
                }
            ),
        }

    return {
        "basis": "decoded-frame-timestamps-only",
        "boundary_scope": "requested-window-not-source-extent",
        "requested_start_s": start_tick / scale,
        "requested_end_s_exclusive": end_tick / scale,
        "probes": describe(probe_times),
        "selected_frames": describe(selected_times),
    }


def _local_change(left, right):
    """Find the strongest coarse UI region without discarding background context."""
    sums = {}
    for y in range(0, _GRID_HEIGHT, _TILE_HEIGHT):
        for x in range(0, _GRID_WIDTH, _TILE_WIDTH):
            delta = 0
            for row in range(y, y + _TILE_HEIGHT):
                first = (row * _GRID_WIDTH + x) * 3
                last = first + _TILE_WIDTH * 3
                delta += sum(abs(a - b) for a, b in zip(left[first:last], right[first:last]))
            sums[(x, y)] = delta
    area = 255 * _TILE_WIDTH * _TILE_HEIGHT * 3
    top = max(sums, key=sums.get)
    score = sums[top] / area
    if score < _LOCAL_THRESHOLD:
        return None
    # Adjacent hot tiles nearby form a single context region. Threshold against
    # the peak to avoid joining unrelated weak changes across the viewport.
    threshold = max(_LOCAL_THRESHOLD, 0.5 * score) * area
    active = {p for p, total in sums.items() if total >= threshold}
    queue, connected = [top], {top}
    while queue:
        x, y = queue.pop()
        for point in ((x - _TILE_WIDTH, y), (x + _TILE_WIDTH, y),
                      (x, y - _TILE_HEIGHT), (x, y + _TILE_HEIGHT)):
            if point in active and point not in connected:
                connected.add(point)
                queue.append(point)
    xs, ys = zip(*connected)
    return score, [min(xs), min(ys), max(xs) + _TILE_WIDTH, max(ys) + _TILE_HEIGHT]


def _timeline_selection(times, scores, probes, frames, global_candidates):
    """Budget the first/last frame and replay complete before/after pairs."""
    global_candidates = set(global_candidates)
    candidates = []
    for i, (a, b) in enumerate(zip(probes, probes[1:]), 1):
        if a == b:
            continue
        change = _local_change(a, b)
        if i not in global_candidates and change is None:
            continue
        local, box = change if change is not None else (None, None)
        candidates.append({
            "before_probe_index": i - 1, "after_probe_index": i,
            "after_s": times[i - 1], "observed_s": times[i],
            "global_candidate": i in global_candidates,
            "global_score": round(scores[i], 5),
            "local_peak_score": None if local is None else round(local, 5),
            "approximate_region_grid": box,
        })
    # Localized candidates get priority for UI debugging. Within each class,
    # prefer a clear signal and deterministic earliest tie-breaks.
    candidates.sort(key=lambda event: (
        event["global_candidate"],
        -(event["global_score"] if event["global_candidate"] else event["local_peak_score"]),
        event["after_probe_index"],
    ))
    selected = {0: "first"}
    if frames >= 3:
        selected.setdefault(len(times) - 1, "coverage")
    for event in candidates:
        before, after = event["before_probe_index"], event["after_probe_index"]
        if len(selected.keys() | {before, after}) <= frames:
            selected.setdefault(before, "before-change")
            selected.setdefault(after, "after-change")
    while len(selected) < min(frames, len(times)):
        i = max(range(len(times)),
                key=lambda k: min(abs(times[k] - times[j]) for j in selected))
        selected[i] = "coverage"
    # Keep chosen pairs ahead of any unpictured cues, then present chronologically.
    prioritized = sorted(candidates, key=lambda e: not (
        e["before_probe_index"] in selected and e["after_probe_index"] in selected))
    ordered = sorted(prioritized[:_MAX_FRAMES], key=lambda e: e["after_probe_index"])
    return sorted(selected.items()), {
        "method": "global-brackets-plus-local-grid",
        "grid_pixels": [_GRID_WIDTH, _GRID_HEIGHT],
        "region_order": "left-top-right-bottom-exclusive",
        "candidate_count": len(candidates),
        "omitted_candidates": len(candidates) - len(ordered),
        "candidates": ordered,
    }


def _connect_timeline(timeline, visual, signal):
    frames = {frame["probe_index"]: frame for frame in visual["frames"]}
    windows = [] if signal is None else signal["windows"]
    timeline["audio_status"] = (
        "missing-track" if signal is None else "measured" if windows else "no-samples")
    for event in timeline["candidates"]:
        for side in ("before", "after"):
            index = event[f"{side}_probe_index"]
            frame = frames.get(index)
            event[f"{side}_frame"] = None if frame is None else {
                "probe_index": index, "time_s": frame["time_s"],
                **({"file": frame["file"]} if "file" in frame else {}),
            }
        # Existing windows describe measured blocks, not sound events.
        # Include only positive overlap, not a block just touching an endpoint.
        event["overlapping_audio_blocks"] = [
            {"window_index": index, "start_s": window["start_s"],
             "end_s_exclusive": end, "rms_dbfs": window["rms_dbfs"],
             "digital_zero": window["digital_zero"]}
            for index, window in enumerate(windows)
            if (end := round(window["start_s"] + window["samples"]
                            / signal["sample_rate_hz"], 6)) > event["after_s"]
            and window["start_s"] < event["observed_s"]
        ]


def _focus_box(value):
    """A bounded box in per-mille of oriented display width/height; no filter syntax."""
    if isinstance(value, str):
        if not re.fullmatch(r"[0-9]{1,4}(,[0-9]{1,4}){3}", value):
            raise MediaError("--region requires LEFT,TOP,RIGHT,BOTTOM in 0..1000")
        value = tuple(map(int, value.split(",")))
    if (not isinstance(value, (tuple, list)) or len(value) != 4
            or any(type(x) is not int or not 0 <= x <= 1000 for x in value)):
        raise MediaError("--region requires LEFT,TOP,RIGHT,BOTTOM in 0..1000")
    left, top, right, bottom = value
    if right - left < 50 or bottom - top < 50:
        raise MediaError("--region must span at least 50 units on each axis")
    return tuple(value)


def _visual_probes(source, start, seconds, hz, deadline, focus=None, *, allow_empty=False):
    maximum = math.ceil(seconds * hz)
    filters = _grid(seconds, hz)
    if focus is not None:
        left, top, right, bottom = focus
        # Use ceil/floor so small sources still contain at least one visible
        # pixel. exact=1 prevents chroma alignment shifting the intended ROI.
        x, y = f"floor(iw*{left}/1000)", f"floor(ih*{top}/1000)"
        w, h = f"ceil(iw*{right}/1000)-{x}", f"ceil(ih*{bottom}/1000)-{y}"
        filters += f",crop=w={w}:h={h}:x={x}:y={y}:exact=1"
    filters += f",scale=64:36:flags=area,format=rgb24,{_stamp()}"
    data, times = source.decode(
        "video", start, seconds, filters,
        ["-fps_mode", "passthrough", "-frames:v", str(maximum), "-f", "rawvideo"],
        maximum * _GRID_BYTES, deadline,
    )
    if (not times and not allow_empty) or len(data) != len(times) * _GRID_BYTES:
        raise MediaError("no reliable video frame in this interval; check --start")
    probes = [data[i:i + _GRID_BYTES] for i in range(0, len(data), _GRID_BYTES)]
    return times, probes


def _visual(source, start, seconds, hz, count, deadline, *, sampling_gaps=False, timeline=False,
            focus=None):
    times, probes = _visual_probes(source, start, seconds, hz, deadline, focus)
    scores = [0.0]
    for left, right in zip(probes, probes[1:]):
        scores.append(sum(abs(x - y) for x, y in zip(left, right)) / (255 * _GRID_BYTES))
    selected, ranked = _select(times, scores, count)
    timeline_report = None
    if timeline:
        selected, timeline_report = _timeline_selection(times, scores, probes, count, ranked)
        if focus is not None:
            timeline_report["probe_focus_per_mille"] = list(focus)
            timeline_report["score_scope"] = "requested-focus-only"
    frames = []
    for i, reason in selected:
        rgb = [round(sum(probes[i][c::3]) / (_GRID_BYTES // 3)) for c in range(3)]
        frames.append({"time_s": times[i], "reason": reason, "mean_rgb": rgb,
                       "probe_index": i})
    result = {
        "method": "sampled-rgb-difference", "max_probes_per_second": hz,
        "probe_count": len(times), "last_probe_s": times[-1],
        "candidate_count": len(ranked),
        "strongest_changes": [
            {"after_s": times[i - 1], "observed_s": times[i], "score": round(scores[i], 5)}
            for i in sorted(ranked[:_MAX_FRAMES])
        ],
        "frames": frames,
    }
    if sampling_gaps:
        result["sampling_gaps"] = _sampling_gaps(
            times, [frame["time_s"] for frame in frames], start, seconds,
        )
    if timeline_report is not None:
        result["timeline"] = timeline_report
    return result


_ONSET_SAMPLES = _RATE // 100  # 10 ms of resampled PCM.
_ONSET_QUIET_BLOCKS = 2
_ONSET_MAX_SECONDS = 8
_ONSET_MAX_CANDIDATES = 64


def _onsets(samples, runs, start, threshold):
    """Find measured level transitions within uninterrupted PCM runs."""
    candidates, coverage = [], []
    position = candidate_count = suppressed_count = 0

    def seconds(ticks):
        return round(start + ticks / _RATE, 6)

    for ticks, count in runs:
        bins, remainder = divmod(count, _ONSET_SAMPLES)
        preceding_below = 0
        previous_above = False
        first_above = None
        for index in range(bins):
            offset = index * _ONSET_SAMPLES
            block = samples[position + offset:position + offset + _ONSET_SAMPLES]
            energy = sum(sample * sample for sample in block)
            # Use the same numeric dBFS value for classification and the receipt.
            # Rounding the displayed value could place it below the threshold.
            dbfs = 10 * math.log10(energy / (_ONSET_SAMPLES * 32768**2)) if energy else None
            above = dbfs is not None and dbfs >= threshold
            instant = ticks + offset
            if index == 0:
                first_above = above
            if above and not previous_above:
                if preceding_below >= _ONSET_QUIET_BLOCKS:
                    candidate_count += 1
                    if len(candidates) < _ONSET_MAX_CANDIDATES:
                        candidates.append({
                            "last_below_bin_s": [seconds(instant - _ONSET_SAMPLES), seconds(instant)],
                            "first_at_or_above_bin_s": [seconds(instant), seconds(instant + _ONSET_SAMPLES)],
                            "first_at_or_above_bin_rms_dbfs": dbfs,
                            "run_index": len(coverage),
                        })
                else:
                    suppressed_count += 1
            preceding_below = 0 if above else preceding_below + 1
            previous_above = above
        coverage.append({"start_s": seconds(ticks), "full_bins_end_s_exclusive": seconds(
            ticks + bins * _ONSET_SAMPLES), "discarded_tail_samples": remainder,
            "initial_bin_at_or_above_threshold": first_above})
        position += count
    return {
        "method": "measured-rms-upcrossing-candidates",
        "threshold_dbfs": threshold,
        "bin_ms": 10,
        "required_preceding_below_bins": _ONSET_QUIET_BLOCKS,
        "contiguous_run_tolerance_ms": _AUDIO_JITTER_MS,
        "runs": coverage,
        "candidate_count": candidate_count,
        "omitted_candidates": candidate_count - len(candidates),
        "suppressed_without_quiet_baseline": suppressed_count,
        "candidates": candidates,
    }


def _signal(source, start, seconds, deadline, destination, *, onset_threshold_dbfs=None):
    # Preserve each resampled frame's start AND sample count. Reblocking before
    # this step can hide a complete drop-out inside a half-second output block.
    filters = (
        f"atrim=start=0:end={seconds:.6f},aresample={_RATE},"
        f"aformat=sample_fmts=s16:channel_layouts=mono,asettb=1/{_RATE},"
        "ametadata=mode=delete,astats=metadata=1:reset=1:measure_perchannel=none:"
        "measure_overall=Number_of_samples,ametadata=mode=print:"
        "key=lavfi.astats.Overall.Number_of_samples:file='pipe\\:2'"
    )
    raw, log = source.decode(
        "audio", start, seconds, filters, ["-f", "s16le"],
        2 * (math.ceil(seconds * _RATE) + 4), deadline,
    )
    samples = array.array("h", raw)
    if sys.byteorder != "little":
        samples.byteswap()
    runs = _audio_runs(log, seconds, len(samples))
    windows = []

    def db(level):
        return round(20 * math.log10(level / 32768), 2) if level else None

    position = 0
    for ticks, count in runs:
        for offset in range(0, count, _BLOCK):
            chunk = samples[position:position + min(count - offset, _BLOCK)]
            position += len(chunk)
            rms = math.sqrt(sum(v * v for v in chunk) / len(chunk))
            windows.append({
                "start_s": round(start + (ticks + offset) / _RATE, 6),
                "samples": len(chunk), "rms_dbfs": db(rms),
                "peak_dbfs": db(max(map(abs, chunk))), "digital_zero": rms == 0,
            })
    jumps = max(0, len(runs) - 1)
    signal = {
        "method": "mono-pcm", "sample_rate_hz": _RATE, "windows": windows,
        "timing_jumps": jumps, "timing_tolerance_ms": _AUDIO_JITTER_MS,
    }
    if onset_threshold_dbfs is not None:
        signal["onsets"] = _onsets(samples, runs, start, onset_threshold_dbfs)
    if jumps:
        signal["warning"] = "discontinuous audio: block times do not form one continuous clip"
    if destination is not None and runs:
        # Never turn discontinuous samples into a deceptively continuous clip.
        if jumps:
            raise MediaError("discontinuous audio; refusing to export a joined clip")
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as clip:
            clip.setparams((1, 2, _RATE, 0, "NONE", "not compressed"))
            clip.writeframes(raw)
        source.unchanged()
        destination.mkdir(mode=0o700, exist_ok=False)
        signal["clip"] = _write_file(destination, "audio.wav", buffer.getvalue())
    return signal


_PAM = re.compile(
    rb"P7\nWIDTH (\d+)\nHEIGHT (\d+)\nDEPTH 4\nMAXVAL 255\nTUPLTYPE RGB_ALPHA\nENDHDR\n"
)


def _pictures(source, start, seconds, selection, count, deadline, *, preview, detail=False):
    # The P7 image pipe carries explicit dimensions, including after autorotation.
    filters = selection
    if preview:
        bound = _DETAIL_PREVIEW_EDGE if detail else _PREVIEW_EDGE
        filters += (f",scale=min({bound}\\,iw):min({bound}\\,ih):"
                    "force_original_aspect_ratio=decrease:flags=area")
    filters += f",format=rgba,{_stamp()}"
    limit = bound**2 if preview else _MAX_PIXELS
    data, times = source.decode(
        "video", start, seconds, filters,
        ["-fps_mode", "passthrough", "-frames:v", str(count), "-c:v", "pam",
         "-f", "image2pipe"], count * (limit * 4 + 256), deadline,
    )
    if len(times) != count:
        raise MediaError("missing requested frame; check the selected interval")
    pictures = []
    offset = 0
    for stamp in times:
        header = _PAM.match(data, offset)
        if not header:
            raise MediaError("unsupported FFmpeg pixel format")
        w, h = int(header[1]), int(header[2])
        offset = header.end() + w * h * 4
        if w * h > limit or w * h < 1 or offset > len(data):
            raise MediaError("invalid frame dimensions")
        pictures.append((stamp, w, h, memoryview(data)[header.end():offset]))
    if offset != len(data):
        raise MediaError("extra video data after last timestamp")
    return pictures


def _png(width, height, pixels, *, grayscale=False):
    """Lossless RGBA or 8-bit gray encoding; do not propagate any source metadata."""
    def chunk(name, payload):
        data = name + payload
        return struct.pack(">I", len(payload)) + data + struct.pack(">I", zlib.crc32(data))

    stride = width if grayscale else width * 4
    scanlines = b"".join(b"\x00" + pixels[i:i + stride] for i in range(0, len(pixels), stride))
    header = struct.pack(">2I5B", width, height, 8, 0 if grayscale else 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(scanlines, 3)) + chunk(b"IEND", b""))


def _write_file(destination, name, content):
    with (destination / name).open("xb") as output:
        output.write(content)
    return {"file": name, "sha256": hashlib.sha256(content).hexdigest()}


def _focus_pair(timeline, by_index, writer, *, collect=False):
    requested_focus = timeline.get("probe_focus_per_mille")
    possible = [
        event for event in timeline["candidates"]
        if (requested_focus is not None or
            (not event["global_candidate"] and event["approximate_region_grid"] is not None))
        and event["before_probe_index"] in by_index and event["after_probe_index"] in by_index
    ]
    if not possible:
        return {}
    focus = max(possible, key=lambda event: event["local_peak_score"] or event["global_score"])
    left, top, right, bottom = focus["approximate_region_grid"] or (0, 0, _GRID_WIDTH, _GRID_HEIGHT)
    left, right = max(0, left - _TILE_WIDTH), min(_GRID_WIDTH, right + _TILE_WIDTH)
    top, bottom = max(0, top - _TILE_HEIGHT), min(_GRID_HEIGHT, bottom + _TILE_HEIGHT)
    u0, v0, u1, v1 = requested_focus or (0, 0, 1000, 1000)

    def edge(size, start, stop, tick, dimension):
        return size * (start * dimension + (stop - start) * tick) / (1000 * dimension)
    pair, samples = {}, {}
    for side in ("before", "after"):
        stamp, w, h, rgba = by_index[focus[f"{side}_probe_index"]]
        x0 = math.floor(edge(w, u0, u1, left, _GRID_WIDTH))
        x1 = math.ceil(edge(w, u0, u1, right, _GRID_WIDTH))
        y0 = math.floor(edge(h, v0, v1, top, _GRID_HEIGHT))
        y1 = math.ceil(edge(h, v0, v1, bottom, _GRID_HEIGHT))
        pixels = b"".join(rgba[(row * w + x0) * 4:(row * w + x1) * 4]
                          for row in range(y0, y1))
        png = _png(x1 - x0, y1 - y0, pixels)
        pair[side] = {
            **writer.write(f"focus-{side}.png", png),
            "time_s": stamp, "preview_bounds": [x0, y0, x1, y1],
        }
        if collect:
            samples[side] = (pair[side] | {"probe_index": focus[f"{side}_probe_index"]},
                             (stamp, x1 - x0, y1 - y0, pixels))
    focus["focus_pair"] = pair
    return samples


@contextmanager
def _export(source, start, seconds, hz, frames, destination, requested, parent_identity, deadline, *, timeline=None,
            review_pack=False, detail=False):
    indices = "+".join(f"eq(n\\,{f['probe_index']})" for f in frames)
    pictures = _pictures(
        source, start, seconds, f"{_grid(seconds, hz)},select={indices}",
        len(frames), deadline, preview=True, detail=detail,
    )
    if [p[0] for p in pictures] != [f["time_s"] for f in frames]:
        raise MediaError("preview pass timestamps differ from analysis; refusing output")
    source.unchanged()
    with output_directory(destination, requested, require_pinned=review_pack,
                          expected_parent=parent_identity) as writer:
        for i, (frame, (_, w, h, rgba)) in enumerate(zip(frames, pictures), 1):
            name = f"frame-{i:03d}.png"
            png = _png(w, h, rgba)
            frame.update(width=w, height=h, **writer.write(name, png))
        focus_pictures = {}
        if timeline is not None:
            focus_pictures = _focus_pair(
                timeline, {f["probe_index"]: image for f, image in zip(frames, pictures)},
                writer, collect=review_pack,
            )
        yield pictures, focus_pictures, writer


def _export_pack(source, result, pictures, focus_pictures, writer, deadline):
    def check():
        if time.monotonic() >= deadline:
            raise MediaError("media inspection timed out; try a shorter interval")

    sheet, tiles, frame_ids, focus_ids = make_sheet(result["visual"], pictures, focus_pictures, check)
    width, height, pixels = sheet
    overview = {"width": width, "height": height,
                **writer.write("overview.png", _png(width, height, pixels))}
    manifest = make_manifest(result, overview, tiles, frame_ids, focus_ids)
    payload = (json.dumps(manifest, indent=2, allow_nan=False) + "\n").encode()
    check()
    source.unchanged()
    return writer.write("review.json", payload)


def _compare_pixels(sources, start, seconds, deadline, *, regions, include_mask):
    pictures = []
    for source in sources:
        if "video" not in source.info:
            raise MediaError("compare requires two visual streams")
        (picture,) = _pictures(
            source, start, seconds, f"trim=start=0:end={seconds:.6f},settb=AVTB,select=eq(n\\,0)",
            1, deadline, preview=False,
        )
        pictures.append(picture)
    (ta, width, height, left), (tb, wb, hb, right) = pictures
    if (width, height) != (wb, hb):
        raise MediaError("compare requires equal decoded dimensions; no implicit resizing")
    if (regions is not None or include_mask) and max(width, height) > 8192:
        raise MediaError("excessive decoded dimensions for change mapping")
    grid = RegionMap(regions) if regions is not None else None
    mask = bytearray(width * height) if include_mask else None
    a, b = left.cast("I"), right.cast("I")
    changed = 0
    xmin, ymin, xmax, ymax = width, height, -1, -1
    for y in range(height):
        row = slice(width * y, width * (y + 1))
        if a[row] == b[row]:
            continue
        xs = [x for x, (u, v) in enumerate(zip(a[row], b[row])) if u != v]
        changed += len(xs)
        if grid is not None:
            grid.add_row(y, xs)
        if mask is not None:
            offset = y * width
            for x in xs:
                mask[offset + x] = 255
        xmin, xmax = min(xmin, xs[0]), max(xmax, xs[-1])
        ymin, ymax = min(ymin, y), y
    result = {
        "method": "decoded-rgba8", "times_s": [ta, tb], "width": width, "height": height,
        "changed_pixels": changed, "pixel_count": width * height,
        "bounds_xyxy_exclusive": [xmin, ymin, xmax + 1, ymax + 1] if changed else None,
    }
    if grid is not None:
        result["region_map"] = grid.report()
    return result, mask


def _compare(sources, start, seconds, deadline, *, regions=None, mask_output=None):
    # Release both full-size source frames before encoding the optional mask.
    result, mask = _compare_pixels(
        sources, start, seconds, deadline, regions=regions, include_mask=mask_output is not None,
    )
    if mask is not None:
        png = _png(result["width"], result["height"], mask, grayscale=True)
        for source in sources:
            source.unchanged()
        mask_output.mkdir(mode=0o700, exist_ok=False)
        # A file can outlive a failed write or the final source checks. The
        # caller only receives a usable digest if all checks succeed.
        result["mask"] = {"encoding": "png-gray8", "unchanged": 0, "changed": 255,
                          **_write_file(mask_output, "changes.png", png)}
    return result


_ALIGN_HZ = 4
_ALIGN_SKEW_MS = 62.5
_ALIGN_MAX_SECONDS = 20


def _aligned_visual(sources, starts, seconds, deadline, *, focus=None):
    if any("video" not in source.info for source in sources):
        raise MediaError("aligned compare requires two visual streams")
    sizes = [(source.info["video"]["width"], source.info["video"]["height"]) for source in sources]
    if sizes[0] != sizes[1]:
        raise MediaError("aligned compare requires equal input video dimensions")
    buckets = []
    for source, start in zip(sources, starts):
        times, probes = _visual_probes(
            source, start, seconds, _ALIGN_HZ, deadline, focus=focus, allow_empty=True,
        )
        bucket_map = {}
        for t, pixels in zip(times, probes):
            bucket = math.floor((round(t - start, 6) + 0.0000005) * _ALIGN_HZ)
            if bucket in bucket_map:
                raise MediaError("ambiguous aligned video bucket")
            bucket_map[bucket] = (t, pixels)
        buckets.append(bucket_map)
    unpaired = []
    pairs = []
    beginnings = []
    previous = None
    for bucket in range(math.ceil(seconds * _ALIGN_HZ)):
        values = [probe.get(bucket) for probe in buckets]
        times = [item[0] if item is not None else None for item in values]
        skew = 0
        if None not in times:
            skew = round(1000 * ((times[1] - starts[1]) - (times[0] - starts[0])), 3)
        if None in times or abs(skew) > _ALIGN_SKEW_MS:
            unpaired.append({"bucket": bucket, "times_s": times,
                             "reason": "missing-probe" if None in times else "timestamp-skew"})
            previous = None
            continue
        left, right = (item[1] for item in values)
        different = left != right
        score = sum(abs(a - b) for a, b in zip(left, right)) / (_GRID_BYTES * 255)
        local = _local_change(left, right) if different else None
        entry = {"bucket": bucket, "times_s": times, "skew_ms": skew,
                 "sampled_rgb_equal": not different, "mean_absolute_rgb_delta": round(score, 6)}
        if local is not None:
            entry["approximate_region_grid_xyxy"] = local[1]
        pairs.append(entry)
        if different and previous is not None and previous["sampled_rgb_equal"]:
            beginnings.append({"last_matching_times_s": previous["times_s"],
                               "first_differing_times_s": times})
        previous = entry
    report = {
        "method": "paired-sampled-rgb", "grid": [_GRID_WIDTH, _GRID_HEIGHT],
        "max_probes_per_second": _ALIGN_HZ, "max_pair_skew_ms": _ALIGN_SKEW_MS,
        "status": "paired" if pairs and not unpaired else "partial" if pairs else "unpaired",
        "pairs": pairs, "unpaired_buckets": unpaired, "difference_brackets": beginnings,
    }
    if focus is not None:
        report.update(probe_focus_per_mille=list(focus), score_scope="requested-focus-only")
    return report


def _aligned_audio(sources, starts, seconds, deadline):
    signals = [_signal(source, start, seconds, deadline, None) if "audio" in source.info else None
               for source, start in zip(sources, starts)]
    sides = []
    windows = []
    for source, start, signal in zip(sources, starts, signals):
        measured = signal["windows"] if signal else []
        sides.append({"stream_index": source.info.get("audio", {}).get("index"),
                      "measured_block_count": len(measured),
                      "timing_jumps": signal["timing_jumps"] if signal else None})
        # Match exact measured starts and complete block lengths only. No interpolation.
        full = {}
        for window in measured:
            if window["samples"] != _BLOCK:
                continue
            key = round((window["start_s"] - start) * 1_000_000)
            if key in full:
                raise MediaError("ambiguous aligned audio block")
            if key >= 0 and key + 500_000 <= round(seconds * 1_000_000):
                full[key] = window
        windows.append(full)
    common = sorted(windows[0].keys() & windows[1].keys())
    for side, signal, start in zip(sides, signals, starts):
        side["unpaired_block_starts_s"] = [
            window["start_s"] for window in signal["windows"]
            if (window["samples"] != _BLOCK or
                round((window["start_s"] - start) * 1_000_000) not in common)
        ] if signal else []
    pairs = []
    for key in common:
        left, right = (mapping[key] for mapping in windows)
        a, b = left["rms_dbfs"], right["rms_dbfs"]
        pairs.append({"starts_s": [left["start_s"], right["start_s"]],
                      "duration_s": 0.5, "rms_dbfs": [a, b],
                      "other_minus_reference_db": round(b - a, 2) if None not in (a, b) else None,
                      "digital_zero": [left["digital_zero"], right["digital_zero"]]})
    all_blocks_accounted = all(not side["unpaired_block_starts_s"] and side["timing_jumps"] == 0
                               for side in sides)
    covers_window = (len(pairs) * 0.5 == seconds
                     and common == list(range(0, round(seconds * 1_000_000), 500_000)))
    status = "unpaired" if not pairs else "paired" if covers_window and all_blocks_accounted else "partial"
    return {"method": "aligned-mono-pcm-rms", "status": status, "sample_rate_hz": _RATE,
            "contiguous_run_tolerance_ms": _AUDIO_JITTER_MS,
            "reference": sides[0], "other": sides[1], "pairs": pairs}


def _compare_aligned(sources, starts, seconds, deadline, *, focus=None):
    return {"method": "manual-clock-alignment", "starts_s": list(starts),
            "other_clock_offset_s": round(starts[1] - starts[0], 6),
            "visual": _aligned_visual(sources, starts, seconds, deadline, focus=focus),
            "audio": _aligned_audio(sources, starts, seconds, deadline)}


def _validate_audio_stream_index(index):
    if index is not None and (type(index) is not int or not 0 <= index < _MAX_STREAMS):
        raise MediaError(f"--audio-stream requires a global input stream index from 0 to {_MAX_STREAMS - 1}")


def inspect_media(path, *, mode="watch", other=None, start=0.0, seconds=20.0,
                  hz=4, frames=6, output=None, regions=None, mask_output=None,
                  sampling_gaps=False, audio_stream=None, audio_streams=False, timeline=False,
                  focus=None, review_pack=False, aligned=False, offset=None, onset_threshold_dbfs=None,
                  detail=False) -> dict:
    """Return timestamped JSON-compatible evidence. No processing runs on import."""
    if mode not in ("inspect", "watch", "listen", "compare"):
        raise MediaError("unknown perception mode")
    if (mode == "compare") != (other is not None):
        raise MediaError("only compare takes a second input")
    if mode != "compare" and (regions is not None or mask_output is not None):
        raise MediaError("only compare supports --regions and --mask-output")
    if regions is not None and (type(regions) is not int or regions not in TILE_SIZES):
        raise MediaError("--regions requires a tile size of 32, 64, 128 or 256 pixels")
    if type(sampling_gaps) is not bool or (sampling_gaps and mode != "watch"):
        raise MediaError("only watch supports --sampling-gaps")
    if type(timeline) is not bool or (timeline and mode != "watch"):
        raise MediaError("only watch supports --timeline")
    if type(detail) is not bool or (detail and (
            mode != "watch" or output is None or type(frames) is not int
            or not 1 <= frames <= _DETAIL_MAX_FRAMES)):
        raise MediaError("--detail requires watch with --output and --frames 1..3")
    if type(review_pack) is not bool or (review_pack and (mode != "watch" or output is None)):
        raise MediaError("--review-pack requires watch with a new --output directory")
    if review_pack and not pinned_outputs_supported():
        raise MediaError("--review-pack requires checked directory descriptors on this platform")
    timeline = timeline or review_pack
    if type(audio_streams) is not bool or (audio_streams and mode != "inspect"):
        raise MediaError("only inspect supports --audio-streams")
    if audio_stream is not None:
        if mode != "listen":
            raise MediaError("only listen supports --audio-stream")
        _validate_audio_stream_index(audio_stream)
    if output is not None and mode not in ("watch", "listen"):
        raise MediaError("only watch and listen can export media")
    if not 0 <= start <= 86400 or not 0.05 <= seconds <= _MAX_SECONDS:
        raise MediaError("--start must be 0..86400 and --seconds must be 0.05..60")
    if (type(hz) is not int or type(frames) is not int
            or not 1 <= hz <= 8 or not 1 <= frames <= _MAX_FRAMES):
        raise MediaError("--hz must be 1..8 and --frames must be 1..12")
    if type(aligned) is not bool or (aligned and mode != "compare"):
        raise MediaError("only compare supports --aligned")
    if focus is not None:
        if not ((mode == "watch" and timeline) or (mode == "compare" and aligned)):
            raise MediaError("--region requires a watch timeline/review pack or compare --aligned")
        focus = _focus_box(focus)
    if offset is not None and not aligned:
        raise MediaError("--offset requires compare --aligned")
    if aligned and (regions is not None or mask_output is not None):
        raise MediaError("aligned compare does not export masks or use screenshot regions")
    if aligned and (type(offset) not in (int, float) or not -86400 <= offset <= 86400 or
                    not 0 <= start + offset <= 86400):
        raise MediaError("aligned compare requires explicit --offset and a valid second start")
    if aligned and seconds > _ALIGN_MAX_SECONDS:
        raise MediaError("aligned compare requires --seconds from 0.05 to 20")
    if onset_threshold_dbfs is not None:
        if not ((mode == "listen" and output is None) or review_pack):
            raise MediaError("--onset-threshold-dbfs requires listen without --output or watch --review-pack")
        if (type(onset_threshold_dbfs) not in (int, float)
                or not -90 <= onset_threshold_dbfs <= -3):
            raise MediaError("--onset-threshold-dbfs must be from -90 to -3")
        if seconds > _ONSET_MAX_SECONDS:
            raise MediaError("onset inspection requires --seconds from 0.05 to 8")
    start, seconds = round(start, 6), round(seconds, 6)
    deadline = time.monotonic() + _DEADLINE_S
    try:
        target = mask_output if mode == "compare" else output
        destination = _local(target) if target is not None else None
        if destination is not None and (destination.exists() or not destination.parent.is_dir()):
            option = "--mask-output" if mode == "compare" else "--output"
            raise MediaError(f"{option} must name a new directory below an existing folder")
        requested_output = Path(os.fsdecode(output)).absolute() if mode == "watch" and output is not None else None
        parent_identity = destination.parent.lstat() if requested_output is not None else None
        source = _probe(path, deadline, audio_stream=audio_stream, audio_streams=audio_streams)
        result = {
            "schema": _SCHEMA, "mode": mode, "media": source.info,
            "native_model_analysis": False, "transcription": False,
        }
        if mode == "inspect":
            return result
        result["window"] = {
            "start_s": start, "requested_seconds": seconds, "origin": "media-start",
        }
        if mode == "compare":
            second = _probe(other, deadline)
            result["other_media"] = second.info
            if aligned:
                result["comparison"] = _compare_aligned(
                    (source, second), (start, round(start + offset, 6)), seconds, deadline,
                    focus=focus,
                )
            else:
                result["comparison"] = _compare(
                    (source, second), start, seconds, deadline, regions=regions, mask_output=destination,
                )
            second.unchanged()
        if mode == "watch":
            if "video" not in source.info:
                raise MediaError("no visual stream; use listen for audio")
            result["visual"] = _visual(
                source, start, seconds, hz, frames, deadline, sampling_gaps=sampling_gaps or review_pack, timeline=timeline,
                focus=focus,
            )
        if mode == "listen" or (mode == "watch" and "audio" in source.info):
            if "audio" not in source.info:
                raise MediaError("no audio stream")
            result["signal"] = _signal(
                source, start, seconds, deadline, destination if mode == "listen" else None,
                onset_threshold_dbfs=onset_threshold_dbfs,
            )
            if not result["signal"]["windows"]:
                if mode == "listen":
                    raise MediaError("no audio samples in the requested interval")
                result["signal"]["warning"] = "no audio samples in the requested interval"
        evidence_files = nullcontext((None, None, None))
        if mode == "watch" and destination is not None:
            evidence_files = _export(
                source, start, seconds, hz, result["visual"]["frames"], destination,
                requested_output, parent_identity, deadline, timeline=result["visual"].get("timeline"),
                review_pack=review_pack, detail=detail,
            )
        with evidence_files as (pictures, focus_pictures, writer):
            if timeline:
                _connect_timeline(result["visual"]["timeline"], result["visual"], result.get("signal"))
            if review_pack:
                result["review_pack"] = _export_pack(
                    source, result, pictures, focus_pictures, writer, deadline,
                )
            source.unchanged()
        return result
    except (OSError, RuntimeError) as exc:
        raise MediaError("media file inaccessible or output not writable; check paths and permissions") from exc


def _handle(args):
    try:
        return inspect_media(
            args.media_path, mode=args.media_mode, other=getattr(args, "media_other", None),
            start=getattr(args, "start", 0.0), seconds=getattr(args, "seconds", 20.0),
            hz=getattr(args, "hz", 4), frames=getattr(args, "frames", 6),
            output=getattr(args, "output", None), regions=getattr(args, "regions", None),
            mask_output=getattr(args, "mask_output", None),
            sampling_gaps=getattr(args, "sampling_gaps", False),
            timeline=getattr(args, "timeline", False), focus=getattr(args, "focus", None),
            review_pack=getattr(args, "review_pack", False),
            detail=getattr(args, "detail", False),

            aligned=getattr(args, "aligned", False), offset=getattr(args, "offset", None),
            audio_stream=getattr(args, "audio_stream", None),
            onset_threshold_dbfs=getattr(args, "onset_threshold_dbfs", None),
            audio_streams=getattr(args, "audio_streams", False),
        )
    except MediaError as exc:
        return {"error": str(exc), "exit_code": 2}


def _commands(parser):
    modes = parser.add_subparsers(dest="media_mode", required=True)
    descriptions = {
        "inspect": "Probe media metadata only.",
        "watch": "Sample images or video, detect changes and measure audio.",
        "listen": "Measure audio levels in half-second blocks; not transcription.",
        "compare": "Compare two equal-size frames or opt in to aligned clip samples.",
    }
    for mode, description in descriptions.items():
        p = modes.add_parser(mode, help=description, description=description)
        p.set_defaults(handler=_handle)
        p.add_argument("media_path", metavar="FILE")
        if mode == "compare":
            p.allow_abbrev = False
            p.add_argument("media_other", metavar="OTHER")
            p.add_argument("--aligned", action="store_true",
                           help="Compare aligned visual samples and measured audio blocks (up to 20s).")
            p.add_argument("--offset", type=float,
                           help="Required with --aligned: OTHER clock minus FILE clock in seconds.")
            p.add_argument("--region", dest="focus", metavar="LEFT,TOP,RIGHT,BOTTOM",
                           help="Compare the same display region in each clip (0..1000 per axis); "
                                "requires --aligned.")
            p.add_argument("--regions", type=int, choices=TILE_SIZES,
                           help="Group changes by shared-edge tiles at this size in pixels.")
            p.add_argument("--mask-output", metavar="NEW_DIR",
                           help="Write a black/white change map. Trust it only with a matching "
                                "digest returned by a successful command.")
        if mode == "inspect":
            p.add_argument("--audio-streams", action="store_true",
                           help="List input audio stream indices and technical fields.")
        if mode != "inspect":
            p.add_argument("--start", type=float, default=0.0, help="Offset in seconds (0..86400).")
            p.add_argument("--seconds", type=float, default=20.0, help="Window length (0.05..60).")
        if mode == "watch":
            p.add_argument("--hz", type=int, default=4, help="Probe buckets per second (1..8).")
            p.add_argument("--frames", type=int, default=6, help="Maximum selected frames (1..12).")
            p.add_argument("--timeline", action="store_true",
                           help="Prioritize localized UI changes and pair frames with audio blocks.")
            p.add_argument("--region", dest="focus", metavar="LEFT,TOP,RIGHT,BOTTOM",
                           help="Reinspect a display region, in 0..1000 per axis; requires --timeline or --review-pack.")
            p.add_argument("--review-pack", action="store_true",
                           help="Export timeline, contact sheet and compact evidence index; requires a new --output directory.")
            p.add_argument("--sampling-gaps", action="store_true",
                           help="Report gaps between actual sample times, not event coverage.")
            p.add_argument("--detail", action="store_true",
                           help="Re-decode selected previews at up to 1600 pixels on the long edge; "
                                "requires --output and --frames 1..3.")
            p.add_argument("--output", help="New directory for timestamp-matched PNGs.")
        if mode in ("watch", "listen"):
            p.add_argument("--onset-threshold-dbfs", type=float,
                           help="Measure 10 ms RMS upcrossings over up to 8 seconds (-90..-3 dBFS); watch requires --review-pack.")
        if mode == "listen":
            p.add_argument("--audio-stream", metavar="INDEX", type=int,
                           help="Use this global input audio index from inspect --audio-streams.")
            p.add_argument("--output", help="New directory for a 16 kHz mono WAV excerpt.")

    from .transcription import register_transcribe
    register_transcribe(modes)
    from ._perception_index import register as register_index
    register_index(modes)
    from ._perception_cues import register as register_cues
    register_cues(modes)


def register(subparsers):
    """Register the perception family with the shared CLI."""
    _commands(subparsers.add_parser("perception", help="Inspect local media with FFmpeg."))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    _commands(parser)
    args = parser.parse_args(argv)
    try:
        result = args.handler(args)
    except ValueError:
        parser.error("Invalid media data; check format and decoder.")
    print(json.dumps(result, allow_nan=False, indent=2))
    return result.get("exit_code", 0)


if __name__ == "__main__":
    raise SystemExit(main())
