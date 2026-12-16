"""Run a bounded native Codex evaluation and keep local comparable reports."""

from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time

from .._paths import is_link, windows_path_ok
from . import _benchmark_plans as plans, _sql_suite
from ._input import InputError, MIB, SHA256, matches, read_file, require, strict_json
from .detection import compare, matching_differences, validate_report

_RUN = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
_SCOPE = "public developer tasks; compare only identical plan and model settings"
_HISTORY_SCAN_LIMIT = 512
_VISIBLE_BASELINES_PER_GROUP = 12


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _code_digest(*modules):
    return _digest([sha256(Path(m.__file__).read_bytes()).hexdigest() for m in modules])


def _root(path, create=False):
    require(windows_path_ok(path), "unsafe history path")
    if create:
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass
        except OSError:
            raise InputError("cannot create local benchmark history") from None
    try:
        info = path.lstat()
    except OSError:
        raise InputError("benchmark history not found") from None
    require(stat.S_ISDIR(info.st_mode) and not is_link(info), "expected ordinary history directory")
    if os.name == "posix":
        require(info.st_uid == os.geteuid() and not info.st_mode & 0o077,
                "benchmark history must be owned and private (chmod 700)")
    return path


def _read_run(root, name):
    require(isinstance(name, str) and _RUN.fullmatch(name), "invalid run name")
    run = _root(root / name)
    result = strict_json(read_file(Path("report.json"), MIB, root=run))
    validate_report(result)
    require(result["run"] == name, "run name does not match stored report")
    return result


def _history_results(root):
    try:
        with os.scandir(root) as listing:
            names = sorted(x.name for _, x in zip(range(_HISTORY_SCAN_LIMIT), listing)
                           if _RUN.fullmatch(x.name) and x.is_dir(follow_symlinks=False))
    except OSError:
        raise InputError("cannot read local benchmark history") from None
    for name in names:
        try:
            yield _read_run(root, name)
        except ValueError:
            continue  # Unreadable, malformed or non-owned records are not comparable evidence.


def _history_summary(report):
    plan = plans.known_plan(report)
    return {"run": report["run"], "recorded_at": report["recorded_at"], "kind": report["kind"],
            "plan": plan.name if plan else "unknown", "model": report["settings"]["model"],
            "model_version": report["settings"]["model_version"],
            "outcomes": dict(Counter(t["status"] for c in report["cases"] for t in c["trials"]))}


def _known_inputs_pinned(report):
    plan = plans.known_plan(report)
    if plan is not None and plan.name != "sql":
        try:
            plans.family_summary(report, plan)
        except InputError:
            return False
    return True


def _baseline_report(path, selected, reports):
    target = _history_summary(selected)
    target_outcomes = target["outcomes"]
    selected_complete = not (target_outcomes.get("limited") or target_outcomes.get("unknown"))
    selected_pinned = _known_inputs_pinned(selected)
    eligible, blocked = [], []
    for report in reports:
        if report["run"] == selected["run"]:
            continue
        summary = {**_history_summary(report), "reasoning": report["settings"]["reasoning"]}
        reasons = matching_differences(report, selected)
        if not selected_pinned:
            reasons.append("candidate_unpinned_plan_inputs")
        if not _known_inputs_pinned(report):
            reasons.append("baseline_unpinned_plan_inputs")
        if not selected_complete:
            reasons.append("candidate_incomplete_trials")
        outcomes = summary["outcomes"]
        if outcomes.get("limited") or outcomes.get("unknown"):
            reasons.append("baseline_incomplete_trials")
        (blocked if reasons else eligible).append({**summary, "blocked_by": reasons})

    recommended = eligible[0]["run"] if eligible else None
    return {
        "inspection": "baseline-eligibility", "scope": _SCOPE,
        "candidate": {**target, "reasoning": selected["settings"]["reasoning"]},
        "entry_scan_limit": _HISTORY_SCAN_LIMIT, "visible_per_group": _VISIBLE_BASELINES_PER_GROUP,
        "other_valid_records_scanned": len(eligible) + len(blocked),
        "eligible_in_scan": len(eligible), "blocked_in_scan": len(blocked),
        "eligible_baselines": eligible[:_VISIBLE_BASELINES_PER_GROUP],
        "blocked_runs": blocked[:_VISIBLE_BASELINES_PER_GROUP],
        "recommended_baseline_in_scan": recommended,
        "compare_argv": (["agent-extensions", "benchmark-history", f"--history={path}",
                          "--baseline", recommended, "--candidate", selected["run"]]
                         if recommended else None),
        "interpretation": "Identity and trial coverage only, not a comparison or provider attestation.",
        "exit_code": 0,
    }


def benchmark_history(path, baseline=None, candidate=None, *, for_run=None):
    require(for_run is None or (baseline is None and candidate is None),
            "--for-run cannot be combined with --baseline or --candidate")
    root = _root(path)
    if baseline is not None or candidate is not None:
        require(baseline is not None and candidate is not None,
                "supply both --baseline and --candidate")
        return compare(_read_run(root, baseline), _read_run(root, candidate))
    selected = _read_run(root, for_run) if for_run is not None else None
    reports = sorted(_history_results(root), key=lambda r: (r["recorded_at"], r["run"]), reverse=True)
    if selected is not None:
        return _baseline_report(path, selected, reports)
    return {"scope": _SCOPE, "history": [_history_summary(r) for r in reports],
            "entry_scan_limit": _HISTORY_SCAN_LIMIT, "exit_code": 0}


def _tool_version(executable, cwd):
    # Fixed trusted command only, no model turn or user prompt.
    env = {"PATH": os.defpath, "LANG": "C", "LC_ALL": "C"}
    try:
        result = subprocess.run([str(executable), "--version"], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                text=True, check=True, timeout=5)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise InputError("cannot identify the installed Codex CLI") from None
    version = result.stdout.strip()
    require(re.fullmatch(r"codex-cli [A-Za-z0-9._+-]{1,64}", version),
            "unexpected Codex CLI version")
    return version


def _binary_identity(executable, *, label="Codex"):
    try:
        with executable.open("rb") as f:
            info = os.fstat(f.fileno())
            checksum = sha256()
            for block in iter(lambda: f.read(MIB), b""):
                checksum.update(block)
        current = executable.stat()
    except OSError:
        raise InputError(f"cannot read selected {label} executable") from None
    fingerprint = _file_identity(info)
    require(fingerprint == _file_identity(current), f"selected {label} executable changed during discovery")
    return checksum.hexdigest(), fingerprint


def _file_identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _trusted_git(path):
    require(path is not None and windows_path_ok(path) and path.is_absolute(),
            "supply --git-exec with the absolute path to the trusted Git executable")
    try:
        executable = path.resolve(strict=True)
        require(stat.S_ISREG(executable.stat().st_mode) and os.access(executable, os.X_OK),
                "cannot use selected Git executable")
    except (OSError, RuntimeError):
        raise InputError("cannot use selected Git executable") from None
    return executable


def _setup_git(git, cwd):
    # Git needs no inherited credentials, configuration, PATH, or user environment
    # to initialize this worktree. No templates, hooks, remotes, or shell startup.
    env = {"PATH": os.defpath, "LANG": "C", "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"}
    try:
        subprocess.run([str(git), "init", "-q", "--template="], cwd=cwd, env=env,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        raise InputError("cannot initialize isolated benchmark workspace") from None


def _write(path, payload):
    # The run directory is fresh and private; never overwrite existing reports.
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, allow_nan=False, sort_keys=True, indent=2)
            f.write("\n")
    except OSError:
        raise InputError("could not save local benchmark record") from None


def _normalize(model, model_version, reasoning, repeats, seconds, plan_name):
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,95}", model), "invalid model identifier")
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/+@-]{0,95}", model_version),
            "invalid model-version label")
    require(reasoning in ("minimal", "low", "medium", "high", "xhigh"),
            "unsupported reasoning effort")
    require(plan_name in plans.PLANS, "unknown bundled benchmark plan")
    plan = plans.PLANS[plan_name]
    if plan.name != "sql":
        require(repeats is None and seconds is None, "named family plans have fixed limits")
        repeats, seconds = plan.repetitions, plan.turn_seconds
    else:
        repeats, seconds = 1 if repeats is None else repeats, 30 if seconds is None else seconds
    require(type(repeats) is int and 1 <= repeats <= 3, "repetitions must be 1–3")
    require(type(seconds) is int and 5 <= seconds <= 120, "turn seconds must be 5–120")
    return plan, repeats, seconds


def _new_report(root, run, model, model_version, reasoning, plan, repeats, seconds,
                profile_sha256, kind, tools_sha256):
    return {
        "schema": "ae.eval.v1", "kind": kind, "run": run,
        "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "suite_sha256": plan.identity, "repetitions": repeats,
        "settings": {
            "agent": "codex", "provider": "openai", "model": model, "model_version": model_version,
            "reasoning": reasoning, "tools_sha256": tools_sha256,
            "sampler_sha256": _digest("not-exposed-by-codex"),
            "harness_sha256": _code_digest(sys.modules[__name__]),
            "environment_sha256": _digest([platform.system(), platform.release(), platform.machine(),
                                          platform.python_version(), sqlite3.sqlite_version,
                                          profile_sha256 or ["unknown-profile", run, str(root.resolve())]]),
            "limits_sha256": _digest([seconds, repeats, len(plan.tasks)]),
            "grader_sha256": _code_digest(_sql_suite, plans),
        },
        "cases": [{
            "id": c.name, "prompt_sha256": _digest(c.prompt),
            "context_sha256": _digest(c.input_text if plan.name == "sql" else [c.input_name, c.input_text]),
            "trials": [{"status": "unknown", "elapsed_ms": None} for _ in range(repeats)],
        } for c in plan.tasks],
    }


def benchmark_preflight(path, baseline, run, model, model_version, reasoning, repeats, seconds, *,
                        profile_sha256=None, plan_name="sql"):
    """Check a proposed run on this host without starting any subprocess."""
    require(sys.platform.startswith("linux"), "historical benchmark preflight is Linux-only")
    require(_RUN.fullmatch(run), "use a lowercase, portable run name")
    plan, repeats, seconds = _normalize(model, model_version, reasoning, repeats, seconds, plan_name)
    require(profile_sha256 is None or matches(SHA256, profile_sha256), "invalid profile digest")
    root = _root(path)
    previous = _read_run(root, baseline)
    proposed = _new_report(root, run, model, model_version, reasoning, plan, repeats, seconds,
                           profile_sha256, "measurement", "0" * 64)
    reasons = [key for key in matching_differences(previous, proposed) if key != "tools_sha256"]
    if profile_sha256 is None:
        reasons = [key for key in reasons if key != "environment_sha256"]
        reasons.append("missing_profile_sha256")
    if not _known_inputs_pinned(previous):
        reasons.append("baseline_unpinned_plan_inputs")
    if any(t["status"] in {"unknown", "limited"} for c in previous["cases"] for t in c["trials"]):
        reasons.append("baseline_incomplete_trials")
    try:
        (root / run).lstat()
    except FileNotFoundError:
        pass
    except OSError:
        reasons.append("cannot_inspect_run_destination")
    else:
        reasons.append("run_destination_exists")
    return {"baseline": baseline, "status": "blocked" if reasons else "no_checked_mismatch",
            "blocked_by": reasons,
            "not_checked": ["tools_sha256", "effective_native_profile", "provider_model_revision",
                            "future_launch_environment_and_trial_coverage"]}


def run_benchmark(path, run, model, model_version, reasoning, repeats, seconds, *,
                  allow_native, executable=None, git_exec=None, profile_sha256=None, plan_name="sql", turn=None):
    """Private test seam: injected turn callback is always labeled fixture."""
    require(allow_native is True, "native benchmark requires --allow-native")
    require(_RUN.fullmatch(run), "use a lowercase, portable run name")
    plan, repeats, seconds = _normalize(model, model_version, reasoning, repeats, seconds, plan_name)
    require(sys.platform.startswith("linux"), "native benchmark execution is currently Linux-only")
    require(profile_sha256 is None or matches(SHA256, profile_sha256), "invalid profile digest")
    git = _trusted_git(git_exec)
    git_hash, git_fingerprint = _binary_identity(git, label="Git")
    fixture = turn is not None
    if fixture:
        executable, version, native_hash, binary_hash = Path("fixture"), "fixture", _digest("fixture"), None
    else:
        try:
            from ..runtime import _native_turn
        except ImportError:
            raise InputError("native Codex adapter is not installed") from None
        native_hash = _code_digest(_native_turn)
        turn = _native_turn.run_turn
        require(executable is not None, "supply --codex-exec with the absolute path to the trusted Codex CLI")
        try:
            executable = _native_turn.trusted_executable(executable)
        except (ValueError, OSError):
            raise InputError("cannot use selected Codex executable") from None
        binary_hash, fingerprint = _binary_identity(executable)
        with tempfile.TemporaryDirectory(prefix="ae-benchmark-version-") as temp:
            isolated = Path(temp).resolve()
            _setup_git(git, isolated)
            try:
                _native_turn.review_workspace(isolated, executable)
            except ValueError as exc:
                # The shared preflight uses fixed, non-secret errors.
                raise InputError(str(exc)) from None
            except OSError:
                raise InputError("cannot inspect the native benchmark workspace") from None
            version = _tool_version(executable, isolated)
    root = _root(path, create=True)
    directory = root / run
    try:
        directory.mkdir(mode=0o700)
    except OSError:
        raise InputError("run directory already exists or is inaccessible; choose a new name") from None
    suite_hash = plan.identity
    report = _new_report(root, run, model, model_version, reasoning, plan, repeats, seconds,
                         profile_sha256, "fixture" if fixture else "measurement",
                         _digest([version, native_hash, binary_hash, git_hash]))
    validate_report(report)
    metrics = []
    try:
        for index in range(repeats):
            for case, result_case in zip(plan.tasks, report["cases"]):
                with tempfile.TemporaryDirectory(prefix="ae-benchmark-case-") as temp:
                    cwd = Path(temp).resolve()
                    started = time.monotonic()
                    try:
                        if git_fingerprint != _file_identity(git.stat()):
                            raise OSError("changed Git executable")
                        _setup_git(git, cwd)
                        case.setup(cwd)
                        if not fixture and fingerprint != _file_identity(executable.stat()):
                            raise OSError("changed executable")
                        result = turn(executable=executable, cwd=cwd, prompt=case.prompt,
                                      session_id=None, deadline=started + seconds,
                                      should_stop=lambda: False, on_session=lambda _: None,
                                      model=model, reasoning=reasoning)
                    except (ValueError, OSError):
                        metrics.append({"case": case.name, "repetition": index + 1,
                                        "outcome": "native_preflight_failed", "usage": None})
                        raise _StopRun from None
                    elapsed = round((time.monotonic() - started) * 1000)
                    if result.outcome == "completed" and result.returncode == 0:
                        verdict, reason = case.grade(cwd)
                    else:
                        verdict = "limited" if result.outcome in {"timeout", "output_limit"} else "unknown"
                        reason = result.outcome
                    result_case["trials"][index] = {"status": verdict, "elapsed_ms": elapsed}
                    metrics.append({"case": case.name, "repetition": index + 1,
                                    "outcome": reason, "usage": result.usage})
                    # Do not repeatedly contact an unavailable provider/installation.
                    if result.outcome in {"launch_failed", "protocol_error", "failed", "interrupted"}:
                        raise _StopRun
    except (KeyboardInterrupt, _StopRun):
        pass  # Unattempted outcomes remain unknown, never treated as failed answers.
    validate_report(report)
    counts = Counter(t["status"] for c in report["cases"] for t in c["trials"])
    outcome = {
        "schema": "ae.native-benchmark.result.v1", "scope": plan.scope, "native_cli": version,
        "plan": {"name": plan.name, "suite_sha256": suite_hash,
                 "repetitions": repeats, "turn_seconds": seconds,
                 "tasks": [{"id": t.name, "family": t.family, "rule": t.rule,
                            "task_sha256": _digest(t.identity)} for t in plan.tasks]},
        "families": plans.family_summary(report, plan),
        "model_version_source": "operator-supplied; provider revision not independently verified",
        "profile_matching": ("operator-reviewed fingerprint" if profile_sha256 else
                             "profile unknown; comparisons disabled"),
        "native_cli_sha256": binary_hash, "git_sha256": git_hash,
        "evidence_boundary": ("controlled local fixture; no provider execution" if fixture else
                              "observed local CLI events; provider execution not attested"),
        "cost": "unknown", "counts": dict(counts), "trials": metrics,
        "exit_code": 2 if counts["unknown"] or counts["limited"] else 1 if counts["fail"] else 0,
    }
    # Select the most recent complete *matched* report, not the most favorable result.
    previous = sorted(_history_results(root), key=lambda r: (r["recorded_at"], r["run"]), reverse=True)
    for record in previous:
        if record["recorded_at"] >= report["recorded_at"] or any(
            t["status"] not in {"pass", "fail"} for c in record["cases"] for t in c["trials"]
        ):
            continue
        assessment = compare(record, report)
        if assessment["verdict"] != "incomparable":
            outcome["comparison"] = {"baseline_run": record["run"], **assessment}
            break
    _write(directory / "execution.json", outcome)
    _write(directory / "report.json", report)
    return {**outcome, "report": report, "report_path": str(directory / "report.json")}


class _StopRun(Exception):
    pass
