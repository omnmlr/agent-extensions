"""Offline control for accurate long-recording review recipes, not event semantics."""

from collections import Counter
import json
from pathlib import Path
import statistics
import subprocess
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from agent_extensions import perception as p

FPS, DURATION, W, H = 16, 176, 64, 36
FRAMES = FPS * DURATION
CUTS = (60.0, 118.5, 120.0)
SHORT = 142.0625
PALETTE = [bytes(pixel) * (W * H) for pixel in ((0, 0, 0), (255, 255, 255), (255, 0, 0))]
PLANS = {
    "contiguous": [(0, 60), (60, 60), (120, 56)],
    "one_second_overlap": [(0, 60), (59, 60), (118, 58)],
}


def make_clip(folder):
    path = folder / "long-control.mkv"
    raw = bytearray()
    for i in range(FRAMES):
        t = i / FPS
        # A bright short pulse lies entirely between 4 Hz probes in both plans.
        colour = 1 if t == SHORT else 2 if 118.5 <= t < 120 else 1 if 60 <= t < 118.5 else 0
        raw.extend(PALETTE[colour])
    subprocess.run([
        p._tool("ffmpeg"), "-nostdin", "-v", "error", "-f", "rawvideo",
        "-pixel_format", "rgb24", "-video_size", f"{W}x{H}", "-framerate", str(FPS),
        "-i", "pipe:0", "-c:v", "ffv1", "-threads", "1", "-g", "16", str(path),
    ], input=bytes(raw), check=True, timeout=35)
    whole = subprocess.check_output([
        p._tool("ffmpeg"), "-nostdin", "-v", "error", "-i", str(path),
        "-pix_fmt", "rgb24", "-fps_mode", "passthrough", "-threads", "1", "-f", "rawvideo", "pipe:1",
    ], timeout=30)
    if whole != raw:
        raise RuntimeError("independent complete local decode did not recover authored RGB frames")
    return path


def evaluate(path, repeats=3):
    result, elapsed = {}, {name: [] for name in PLANS}
    for order in range(repeats):
        by_order = list(PLANS.items())[::(-1 if order % 2 else 1)]
        for name, plan in by_order:
            records = []
            t0 = time.perf_counter()
            for start, duration in plan:
                with patch.object(p, "_run", wraps=p._run) as calls:
                    observed = p.inspect_media(path, start=start, seconds=duration,
                                               hz=4, frames=6, sampling_gaps=True)["visual"]
                records.append({
                    "start_s": start, "requested_seconds": duration,
                    "native_program_calls": dict(Counter(call.args[0] for call in calls.call_args_list)),
                    "probes": observed["probe_count"],
                    "selected_t": [f["time_s"] for f in observed["frames"]],
                    "longest_internal_probe_interval": observed["sampling_gaps"]["probes"]["largest_between"],
                    "last_probe_to_request_end_seconds": observed[
                        "sampling_gaps"]["probes"]["after_last_seconds"],
                    "candidate_brackets": observed["strongest_changes"],
                })
            elapsed[name].append((time.perf_counter() - t0) * 1000)
            if name in result and result[name]["windows"] != records:
                raise RuntimeError("time/evidence results differ across fixture repetitions")
            witnesses = {t: sum(
                bracket["after_s"] < t <= bracket["observed_s"]
                for row in records for bracket in row["candidate_brackets"]
            ) for t in (*CUTS, SHORT, SHORT + 1 / FPS)}
            result[name] = {"windows": records, "ground_truth_timestamp_brackets": witnesses,
                            "requested_seconds_total_including_overlap": sum(d for _, d in plan),
                            "requested_seconds_union": DURATION,
                            "probe_count_total": sum(row["probes"] for row in records)}
    for name, ms in elapsed.items():
        result[name]["three_interleaved_run_times_ms"] = [round(item, 2) for item in ms]
        result[name]["median_ms"] = round(statistics.median(ms), 2)
    return result


def seam_replay(path):
    result = []
    for boundary in (60, 120):
        with patch.object(p, "_run", wraps=p._run) as calls:
            report = p.inspect_media(path, start=boundary - 0.25, seconds=0.5,
                                     hz=4, frames=2, sampling_gaps=True)["visual"]
        brackets = report["strongest_changes"]
        if len(brackets) != 1 or not brackets[0]["after_s"] < boundary <= brackets[0]["observed_s"]:
            raise RuntimeError("the focused seam control did not bracket the known cut")
        result.append({
            "reviewed_boundary_s": boundary,
            "requested_seconds": 0.5,
            "observed_frame_times_s": [f["time_s"] for f in report["frames"]],
            "candidate_brackets": brackets,
            "native_program_calls": dict(Counter(call.args[0] for call in calls.call_args_list)),
        })
    return result


def timestamp_offset_control(path, root):
    shift = root / "same-frames-plus-start-offset.mkv"
    subprocess.run([
        p._tool("ffmpeg"), "-nostdin", "-v", "error", "-i", str(path),
        "-map", "0", "-c", "copy", "-output_ts_offset", "5", str(shift),
    ], check=True, timeout=20)
    records = []
    for input_path in (path, shift):
        probe = subprocess.check_output([
            p._tool("ffprobe"), "-v", "error", "-select_streams", "v:0",
            "-show_packets", "-show_format", "-show_entries",
            "format=start_time,duration:packet=pts_time,duration_time",
            "-of", "json", str(input_path),
        ], timeout=20)
        independent = json.loads(probe)
        fmt = {key: float(independent["format"][key]) for key in ("start_time", "duration")}
        packets = independent["packets"]
        first = min(float(row["pts_time"]) for row in packets)
        last_end = max(float(row["pts_time"]) + float(row["duration_time"]) for row in packets)
        metadata = p.inspect_media(input_path, mode="inspect")["media"]["duration_s"]
        returned = p.inspect_media(input_path, start=175, seconds=1, frames=1, sampling_gaps=True)
        try:
            past = p.inspect_media(input_path, start=176.5, seconds=4.25, frames=1)
            past = {"status": "frames_returned", "frame_count": len(past["visual"]["frames"])}
        except p.MediaError as exc:
            past = {"status": "refused", "reason": str(exc)}
        records.append({
            "ffprobe_format": fmt,
            "first_packet_pts_s": first, "last_packet_end_s": round(last_end, 6),
            "packet_span_seconds": round(last_end - first, 6),
            "inspect_duration_s": metadata,
            "seek_175_first_normalized_frame_s": returned["visual"]["frames"][0]["time_s"],
            "seek_176_5": past,
        })
    return records


def main():
    with TemporaryDirectory(prefix="ae-long-review-") as name:
        root = Path(name)
        path = make_clip(root)
        result = {
            "kind": "generated local review workflow observations",
            "ffmpeg": subprocess.check_output(
                [p._tool("ffmpeg"), "-version"], text=True, timeout=10).splitlines()[0],
            "media": {"encoded_bytes": path.stat().st_size, "seconds": DURATION,
                      "reference_decoded_frames": FRAMES, "width": W, "height": H, "fps": FPS},
            "plans": evaluate(path), "seam_only_replay": seam_replay(path),
            "offset_control": timestamp_offset_control(path, root),
        }
    first = result["plans"]["contiguous"]["ground_truth_timestamp_brackets"]
    overlapping = result["plans"]["one_second_overlap"]["ground_truth_timestamp_brackets"]
    if list(first.values()) != [0, 1, 0, 0, 0] or list(overlapping.values()) != [1, 2, 1, 0, 0]:
        raise RuntimeError("clip did not separate seam and off-grid controls")
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
