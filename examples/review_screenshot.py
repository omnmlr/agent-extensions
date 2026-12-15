"""Opt-in offline producer/reviewer example; use only its generated fixture."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
import multiprocessing as mp
import os
from pathlib import Path
from secrets import token_hex
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import zlib

WIDTH, HEIGHT = 96, 64
EDITS = ((4, 6, 7, 8), (69, 42, 71, 45))
# Review these expectations independently of the producer. Never derive them
# or this pin from the report being judged.
POLICY = """{
  "schema": "ae.verify.v1",
  "checks": [
    {"id":"method","file":"receipt.json","at":["comparison","method"],"equals":"decoded-rgba8"},
    {"id":"pixels","file":"receipt.json","at":["comparison","changed_pixels"],"equals":12},
    {"id":"dimensions","file":"receipt.json","at":["comparison","pixel_count"],"equals":6144},
    {"id":"right-edge","file":"receipt.json","at":["comparison","bounds_xyxy_exclusive",2],"equals":71},
    {"id":"groups","file":"receipt.json","at":["comparison","region_map","region_count"],"equals":2},
    {"id":"render","file":"receipt.json","at":["comparison","mask","file"],"equals":"changes.png"},
    {"id":"no-model-analysis","file":"receipt.json","at":["native_model_analysis"],"equals":false}
  ]
}
"""
POLICY_SHA256 = "08403978805bc25417a991adb3564d7f6509960269158ce3e79308b2d9ca47da"
_CLI_SECONDS = 30
_ACTOR_SECONDS = 90
_deadline, _cancelled = None, None


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(data):
    return sha256(data).hexdigest()


def cli(project, *args, code=0, stdin=None):
    """Each command is a fresh ordinary installed CLI process, without host access."""
    if _cancelled is not None and _cancelled.is_set():
        raise TimeoutError("Actor no longer starts CLI commands")
    budget = min(_CLI_SECONDS, _deadline - monotonic()) if _deadline is not None else _CLI_SECONDS
    if budget <= 0:
        raise TimeoutError("Actor CLI time budget expired")
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR") if key in os.environ}
    env.update(HOME=str(project.parent), USERPROFILE=str(project.parent))
    args = tuple(map(str, args))
    supplied_input = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
    try:
        execution = subprocess.run(
            [sys.executable, "-I", "-B", "-m", "agent_extensions", "--state-dir",
             str(project.parent / "state"), *args],
            cwd=project, env=env, capture_output=True, encoding="utf-8", timeout=budget, **supplied_input,
        )
    except subprocess.TimeoutExpired:
        raise TimeoutError("Local CLI exceeded its time budget") from None
    require(execution.returncode == code,
            f"{args[0]}: expected exit {code}, observed {execution.returncode}")
    # Never print arbitrary CLI output, in particular a runtime claim lease.
    return json.loads(execution.stdout or execution.stderr)


def png(path, patches):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    rgba = bytearray(b"\x24\x35\x68\xff") * (WIDTH * HEIGHT)
    for x0, y0, x1, y1 in patches:
        for y in range(y0, y1):
            rgba[4*(y*WIDTH+x0):4*(y*WIDTH+x1)] = b"\xed\x89\x3e\xff" * (x1-x0)
    rows = b"".join(b"\0" + rgba[i:i+4*WIDTH] for i in range(0, len(rgba), 4*WIDTH))
    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 6, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def producer(project, private, task):
    claim = cli(project, "runtime", "claim", task, "fixture-producer")
    require(claim["claimed"], "The producer did not obtain its assignment")
    before, after = private / "before.png", private / "after.png"
    png(before, ())
    png(after, EDITS)
    report = cli(project, "perception", "compare", before, after,
                 "--regions", "32", "--mask-output", "mask")
    (project / "mask" / "receipt.json").write_text(json.dumps(report), encoding="utf-8")
    submitted = cli(project, "runtime", "submit", task, claim["job_id"],
                    "Generated synthetic render receipt and mask", stdin=json.dumps(claim))
    require(submitted["state"] == "submitted", "Submission did not await independent review")
    return os.getpid()


def expected_mask_rows():
    # Independent pixel decision from the reviewed geometry, not a model judge
    # or a second call to the same comparator.
    return b"".join(bytes([0] + [
        255 if (4 <= x < 7 and 6 <= y < 8) or (69 <= x < 71 and 42 <= y < 45) else 0
        for x in range(96)
    ]) for y in range(64))


def inspect_fixture_mask(payload):
    require(payload.startswith(b"\x89PNG\r\n\x1a\n"), "Not a PNG mask")
    parts, offset = [], 8
    while offset < len(payload):
        length, kind = struct.unpack_from(">I4s", payload, offset)
        parts.append((kind, payload[offset+8:offset+8+length]))
        offset += 12 + length
    require([name for name, _ in parts] == [b"IHDR", b"IDAT", b"IEND"],
            "Unexpected chunks in the generated fixture")
    require(parts[0][1] == struct.pack(">IIBBBBB", 96, 64, 8, 0, 0, 0, 0)
            and zlib.decompress(parts[1][1]) == expected_mask_rows(), "Mask geometry did not match")


def reviewer(project, brief, brief_digest, policy, task):
    approval = cli(project, "handoff-brief", "verify", brief, "--sha256", brief_digest)
    require(approval["verified"] and "Review the synthetic mask" in brief.read_text("utf-8"),
            "Reviewed brief did not match")
    evidence = cli(project, "verify", policy, "--root", "mask", "--pin", POLICY_SHA256)
    require(evidence["manifest_pinned"] and evidence["verdict"] == "pass",
            "The separate reviewed requirements did not pass")
    raw = (project / "mask" / "receipt.json").read_bytes()
    report = json.loads(raw)
    bitmap = (project / "mask" / "changes.png").read_bytes()
    require(sha(bitmap) == report["comparison"]["mask"]["sha256"], "Mask/receipt digests disagree")
    inspect_fixture_mask(bitmap)
    submitted = cli(project, "runtime", "status", task)["jobs"][0]
    require(submitted["state"] == "submitted", "The producer has not submitted this assignment")
    accepted = cli(project, "runtime", "review", task, submitted["job_id"], submitted["attempt"],
                   "fixture-reviewer", "Checked pinned policy, mask digest and known geometry", "--accept")
    require(accepted["state"] == "accepted", "Reviewer sign-off not recorded")
    names = ("mask/receipt.json", "mask/changes.png")
    for name, fingerprint in zip(names, (sha(raw), sha(bitmap)), strict=True):
        cli(project, "runtime", "check", task, name, "--sha256", fingerprint,
            "--after", submitted["job_id"])
    worker = cli(project, "runtime", "worker", task, "--job", 2, "--job", 3, "--max-seconds", 10)
    require(worker["reason"] == "drained", "Scoped local artifact checks did not complete")
    return os.getpid(), len(evidence["checks"])


def _start_role(deadline, cancelled):
    global _deadline, _cancelled
    _deadline, _cancelled = deadline, cancelled


def role(actor, *args, max_seconds=_ACTOR_SECONDS):
    # Graceful executor shutdown joins the actor rather than terminating it
    # while it still owns a CLI process. This is not process-tree supervision.
    spawn = mp.get_context("spawn")
    cancelled = spawn.Event()
    deadline = monotonic() + max_seconds
    with ProcessPoolExecutor(max_workers=1, mp_context=spawn,
                             initializer=_start_role, initargs=(deadline, cancelled)) as worker:
        result = worker.submit(actor, *args)
        try:
            return result.result(timeout=max(0, deadline - monotonic()))
        except (KeyboardInterrupt, TimeoutError):
            cancelled.set()
            raise


def demonstrate(root, stale=False):
    project, private, review = (root / name for name in ("project", "producer-only", "review"))
    for folder in (project, private, review):
        folder.mkdir(mode=0o700)
    fixed = POLICY.encode("ascii")
    require(sha(fixed) == POLICY_SHA256, "Included policy changed; review and pin it separately")
    policy = review / "reviewed-policy.json"
    policy.write_bytes(fixed)
    task = cli(project, "runtime", "persist", "Review the synthetic mask", "--profile", "faster")["task_id"]
    cli(project, "runtime", "delegate", task, "Generate the synthetic render artifact",
        "--worker", "fixture-producer")
    producer_pid = role(producer, project, private, task)

    unreviewed = cli(project, "runtime", "status", task)
    require(not unreviewed["ready_to_close"], "Unreviewed submission was incorrectly ready to close")
    cli(project, "runtime", "close", task, "Check that unreviewed completion is refused", code=2)
    full = private / "full-handoff.json"
    unselected = "Unrelated synthetic producer note " + token_hex(8)
    cli(project, "handoff", "export", full, "--project", "demo", "--objective",
        "Review the synthetic mask", "--completed", unselected,
        "--file", "mask/receipt.json", "--remaining", "Check approved geometry before accepting")
    selectors = (full, "--project", "demo", "--recipient", "codex",
                 "--include", "objective", "--include", "files:1", "--include", "remaining:1")
    plan = cli(project, "handoff-brief", "plan", *selectors)
    # This opt-in is only for the TemporaryDirectory the example itself made.
    prepared = cli(project, "handoff-brief", "prepare", *selectors, "--work-dir", review,
                   "--allow-worktree", "--reviewed-digest", plan["brief_sha256"],
                   "--source-sha256", plan["source_sha256"])
    brief = review / prepared["relative_path"]
    require(unselected.encode() in full.read_bytes() and unselected.encode() not in brief.read_bytes()
            and plan["source_sha256"].encode() not in brief.read_bytes(),
            "Projection disclosed data outside the review scope")
    reviewer_pid, criteria = role(reviewer, project, brief, prepared["brief_sha256"], policy, task)
    require(producer_pid != reviewer_pid, "Distinct actor processes were not used")
    good = cli(project, "runtime", "status", task, "--verify-files")
    require(good["ready_to_close"] and good["verified_checks"] == [2, 3],
            "The reviewed outcome did not pass exact-byte re-verification")
    if stale:
        report = project / "mask" / "receipt.json"
        original = report.read_bytes()
        altered = json.loads(original)
        altered["comparison"]["changed_pixels"] = 0
        report.write_text(json.dumps(altered), encoding="utf-8")
        policy_result = cli(project, "verify", policy, "--root", "mask", "--pin", POLICY_SHA256, code=1)
        stale_status = cli(project, "runtime", "status", task, "--verify-files", code=1)
        require(stale_status["stale_checks"] == [2] and not stale_status["ready_to_close"]
                and policy_result["verdict"] == "fail", "The changed receipt was not rejected")
        cli(project, "runtime", "close", task, "Check that stale completion is refused", code=2)
        # Restore only the demo's known reviewed bytes, then re-run only the failed check.
        report.write_bytes(original)
        cli(project, "verify", policy, "--root", "mask", "--pin", POLICY_SHA256)
        cli(project, "runtime", "recheck", task, 2)
        retry = cli(project, "runtime", "worker", task, "--job", 2, "--max-seconds", 10)
        require([row["job_id"] for row in retry["checks"]] == [2], "Recovery expanded its scope")
        resumed = cli(project, "runtime", "status", task, "--verify-files")
        require(resumed["verified_checks"] == [2, 3]
                and [job["attempt"] for job in resumed["jobs"]] == [1, 2, 1],
                "The known artifact did not recover without repeating unrelated work")
    closed = cli(project, "runtime", "close", task, "Independently verified synthetic mask")
    require(closed["state"] == "completed", "Reviewed task did not close")
    return {"outcome": "completed_after_stale_control" if stale else "completed",
            "pinned_policy_checks": criteria, "verified_artifact_checks": [2, 3],
            "stale_receipt_refused_and_rechecked": stale,
            "unreviewed_close_refused": True, "unselected_note_omitted": True,
            "distinct_local_actor_processes": True, "model_or_identity_verified": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stale-receipt", action="store_true", help="Exercise the stale-output control")
    args = parser.parse_args()
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        raise SystemExit("Install trusted FFmpeg and ffprobe before running this opt-in example.")
    try:
        with TemporaryDirectory(prefix="ae-review-demo-") as disposable:
            print(json.dumps(demonstrate(Path(disposable), args.stale_receipt), indent=2))
    except KeyboardInterrupt:
        raise SystemExit("Example interrupted; no successful outcome reported.") from None
    except TimeoutError:
        raise SystemExit("Local example time budget exceeded; no successful outcome reported.") from None
