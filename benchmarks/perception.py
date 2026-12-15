"""Reproducible synthetic frame-budget comparison. Run from the source checkout."""

import argparse
import bisect
import json
import platform
from pathlib import Path
from random import Random
import statistics
import subprocess
import tempfile
import time

from agent_extensions import perception as p

FPS = 16
SECONDS = 8
HZ = 4
BUDGET = 5
LENGTH = FPS * SECONDS
HARD = [(0, 0, 0), (255, 255, 255), (255, 0, 0), (0, 255, 255), (0, 0, 0)]


def cases():
    rng = Random(621)
    for _ in range(8):
        yield "hard", sorted(rng.sample(range(1, LENGTH), 4)), HARD
    # Brief cues may disappear between probes. Frequent bright changes can crowd
    # out later small ones. Include both failure modes in the denominator.
    yield "subgrid", [1, 2, 67, 68], HARD
    yield "low_contrast", [20, 40, 70, 105], [(v, v, v) for v in (30, 50, 40, 60, 70)]
    yield "front_loaded", [4, 8, 12, 16, 48, 79, 100], HARD + [(v, v, v) for v in (15, 35, 56)]
    # Separate seed/palette: not used to design the terminal coverage guard.
    unseen = Random(20261215)
    for _ in range(8):
        cuts = sorted(unseen.sample(range(1, LENGTH), 4))
        colours = [tuple(unseen.randrange(256) for _ in range(3)) for _ in range(5)]
        yield "held_out", cuts, colours


def fixture(folder, design):
    path = folder / "synthetic.mkv"
    raw = bytearray()
    for _, cuts, colours in design:
        for n in range(LENGTH):
            raw.extend(bytes(colours[bisect.bisect_right(cuts, n)]) * (96 * 54))
    subprocess.run([
        p._tool("ffmpeg"), "-nostdin", "-v", "error", "-f", "rawvideo",
        "-pixel_format", "rgb24", "-video_size", "96x54", "-framerate", str(FPS),
        "-i", "pipe:0", "-threads", "1", "-c:v", "ffv1", "-g", str(FPS), str(path),
    ], input=raw, check=True, timeout=30)
    return path


def uniform(path, start, output):
    # Strong baseline: exact CFR timing is given. It uses the same metadata probe
    # and PNG exporter but skips the entire low-resolution analysis pass.
    deadline = time.monotonic() + 45
    source = p._probe(path, deadline)
    indices = [round(i * (HZ * SECONDS - 1) / (BUDGET - 1)) for i in range(BUDGET)]
    frames = [{"time_s": start + i / HZ, "probe_index": i} for i in indices]
    p._export(source, start, SECONDS, HZ, frames, output, deadline)
    return {"frames": frames}


def adaptive(path, start, output):
    return p.inspect_media(path, start=start, seconds=SECONDS, hz=HZ, frames=BUDGET,
                           output=output)["visual"]


def evaluate(path, design, rounds):
    methods = (adaptive, uniform)
    latency = {f.__name__: [] for f in methods}
    rows = []
    for index, (label, cuts, _) in enumerate(design):
        start = index * SECONDS
        row = {"case": label, "cuts_frame": cuts, "segments": len(cuts) + 1}
        for trial in range(rounds):
            for run in methods[::(-1 if (index + trial) % 2 else 1)]:
                name = run.__name__
                output = path.parent / f"{index}-{trial}-{name}"
                before = time.perf_counter()
                result = run(path, start, output)
                latency[name].append(1000 * (time.perf_counter() - before))
                frames = result["frames"]
                if len(frames) != BUDGET or len(list(output.glob("*.png"))) != BUDGET:
                    raise RuntimeError("unequal export budget")
                sampled = [round((f["time_s"] - start) * FPS) for f in frames]
                if trial and sampled != row[name + "_frame"]:
                    raise RuntimeError("selection differed across trials")
                row[name + "_frame"] = sampled
                row[name] = len({bisect.bisect_right(cuts, n) for n in sampled})
                if run is adaptive:
                    intervals = result["strongest_changes"]
                    row["candidates"] = len(intervals)
                    # Count at most one cut per disjoint candidate bracket.
                    row["matched"] = sum(
                        any(c["after_s"] < start + cut / FPS <= c["observed_s"] for cut in cuts)
                        for c in intervals
                    )
        rows.append(row)
    summary = {}
    for group in ("development", "held_out", "total"):
        selected = [row for row in rows
                    if group == "total" or (group == "held_out") == (row["case"] == "held_out")]
        summary[group] = {k: sum(row[k] for row in selected)
                          for k in ("segments", "adaptive", "uniform", "candidates", "matched")}
        summary[group]["true_cuts"] = sum(len(row["cuts_frame"]) for row in selected)
    return {
        "python": platform.python_version(), "platform": platform.system(),
        "ffmpeg": subprocess.check_output(
            [p._tool("ffmpeg"), "-version"], text=True, timeout=5
        ).splitlines()[0],
        "clip_seconds": SECONDS, "input_fps": FPS, "probe_hz": HZ,
        "frame_budget": BUDGET, "timing_repetitions": rounds,
        **summary,
        "median_ms_per_clip": {k: round(statistics.median(v), 2) for k, v in latency.items()},
        "cases": rows,
    }


def full_hd(folder, rounds):
    """Separate workload; do not combine its timings with frame-budget trials."""
    source = folder / "workload.mp4"
    subprocess.run([
        p._tool("ffmpeg"), "-nostdin", "-v", "error", "-filter_threads", "1",
        "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=6",
        "-f", "lavfi", "-i", "sine=sample_rate=48000:duration=6:frequency=440",
        "-map", "0:v:0", "-map", "1:a:0", "-threads", "1",
        "-c:v", "mpeg4", "-q:v", "5", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source),
    ], timeout=45, check=True)
    times = {op: [] for op in ("inspect", "listen", "watch", "watch_export")}
    for trial in range(rounds):
        for operation in times:
            output = folder / str(trial) if operation == "watch_export" else None
            before = time.perf_counter()
            result = p.inspect_media(source, mode=operation.split("_")[0], output=output)
            times[operation].append(1000 * (time.perf_counter() - before))
    report = {
        "timing_repetitions": rounds, "input_bytes": source.stat().st_size,
        "input_resolution": [1920, 1080], "input_fps": 30, "clip_seconds": 6,
        "actual_probes": result["visual"]["probe_count"],
        "png_bytes": sum(f.stat().st_size for f in output.glob("*.png")),
        "png_count": len(result["visual"]["frames"]),
        "median_ms": {op: round(statistics.median(row), 2) for op, row in times.items()},
    }
    if platform.system() == "Linux":
        import resource
        report["peak_python_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        report["peak_child_rss_kib_including_fixture"] = resource.getrusage(
            resource.RUSAGE_CHILDREN
        ).ru_maxrss
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=3, choices=range(1, 11))
    parser.add_argument("--hd", action="store_true", help="Profile a separate 1080p clip.")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        if args.hd:
            report = full_hd(Path(directory), args.rounds)
        else:
            clips = list(cases())
            report = evaluate(fixture(Path(directory), clips), clips, args.rounds)
        print(json.dumps(report, indent=2))
