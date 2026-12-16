"""Build and test only the installed wheel; run from a reviewed checkout, offline."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]


# Build from an explicit, small source set. In-place setuptools builds may reuse
# newer files left over in build/lib; the checkout may also hold private data.
_METADATA = ("pyproject.toml", "README.md", "LICENSE")
_MODULES = {
    "": "__init__ __main__ _extension_catalog _mcp_verification _paths _perception_cues _perception_index _perception_output _perception_pack _regions _skill_templates briefing host_goal installer mcp perception skill_inspect transcription",
    "evidence": "__init__ __main__ _benchmark_plans _input _sql_suite benchmark detection native_benchmark planning usage verification",
    "memory": "__init__ _content _handoff _store",
    "runtime": "__init__ __main__ _background _background_cli _background_launch _background_wait _checks _collaboration _evidence _handoff _native _native_background _native_evidence _native_turn "
               "_queue _resident _runner _store cli",
}
_SOURCES = tuple(
    Path("agent_extensions", package, stem + ".py")
    for package, modules in _MODULES.items() for stem in modules.split()
)
_TESTS = (
    "array_length background_checks background_wait briefing detection_planning evidence foundation host_goal installer mcp mcp_pinned memory memory_cli native_benchmark perception perception_cues perception_index perception_regions runtime runtime_cli runtime_collaboration runtime_native runtime_native_background runtime_native_evidence runtime_worker skill_inspect transcription transcription_benchmark transcription_fixture windows_paths"
).split()
_EXAMPLES = (
    "examples/resume.py", "benchmarks/transcription.py", "benchmarks/transcription_fixture.py",
    "examples/evidence/manifest.json", "examples/evidence/output/result.json",
    "examples/evidence/claude-code.jsonl", "examples/evidence/codex.jsonl",
    "examples/evidence/opencode.jsonl", "examples/evidence/make_fixture.py",
    "examples/evidence/expected-detection.json",
)

_RUN_FILES = (*_EXAMPLES, "scripts/run_wheel_tests.py")
# Normalized archive time for a repeatability check, not a release date.
_REBUILD_EPOCH = "1700000000"
_REBUILD_INPUT_MODE = 0o644
_REBUILD_CHILD_UMASK = 0o022


def _ordinary(path: Path, directory=False) -> None:
    info = path.lstat()
    ok = stat.S_ISDIR(info.st_mode) if directory else (
        stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    )
    if not ok or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise RuntimeError("Stage only ordinary, non-linked files from a trusted checkout")


def _copy(root: Path, destination: Path, relative: Path) -> None:
    # Paths come from fixed names or a single filename in a checked tests directory.
    source = root
    for directory in relative.parts[:-1]:
        source /= directory
        _ordinary(source, directory=True)
    source /= relative.name
    _ordinary(source)
    output = destination / relative
    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, output)


def stage_source(root: Path, source: Path, *, normalize_modes: bool = False) -> None:
    _ordinary(root, directory=True)
    normalize_modes = normalize_modes and os.name == "posix"
    if normalize_modes:
        parent = source.parent.lstat()
        if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid()
                or stat.S_IMODE(parent.st_mode) & 0o077):
            raise RuntimeError("Repeatable build stages require an owned private parent")
    source.mkdir(mode=0o700 if normalize_modes else 0o777)
    inputs = (*map(Path, _METADATA), *("src" / module for module in _SOURCES))
    for relative in inputs:
        _copy(root, source, relative)
        if normalize_modes:
            # The mode goes into ZIP metadata. This is a copied leaf under a
            # newly created private stage, not a checkout or test fixture.
            (source / relative).chmod(_REBUILD_INPUT_MODE)


def stage(root: Path, source: Path, run: Path, *, normalize_modes: bool = False) -> None:
    stage_source(root, source, normalize_modes=normalize_modes)
    run.mkdir()
    # Fixture subprocesses may add ../src to PYTHONPATH. Keep it absent here.
    _ordinary(root / "tests", directory=True)
    tests = {f"test_{name}.py" for name in _TESTS}
    if {p.name for p in (root / "tests").glob("test_*.py")} != tests:
        raise RuntimeError("Unexpected test file set; check the wheel fixture list")
    for test in sorted(tests):
        _copy(root, run, Path("tests") / test)
    for name in _RUN_FILES:
        _copy(root, run, Path(name))


def verify_wheel(source: Path, wheel: Path) -> dict:
    """Check every importable byte, not just the version or module names."""
    hashes = {}
    total = 0
    with zipfile.ZipFile(wheel) as archive:
        names = sorted(n for n in archive.namelist() if n.startswith("agent_extensions/"))
        if names != sorted(p.as_posix() for p in _SOURCES):
            raise RuntimeError("Unexpected or missing files in the wheel package")
        for name in names:
            expected = (source / "src" / name).read_bytes()
            if archive.read(name) != expected:
                raise RuntimeError(f"Stale wheel contents: {name}")
            hashes[name] = hashlib.sha256(expected).hexdigest()
            total += len(expected)
    records = json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()
    with wheel.open("rb") as stream:
        wheel_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "package_files": len(hashes), "package_bytes": total,
        "source_index_sha256": hashlib.sha256(records).hexdigest(), "wheel_sha256": wheel_hash,
    }


def require_same_archive(first_name: str, first: dict, next_name: str, second: dict) -> None:
    if (first_name != next_name or first["source_index_sha256"] != second["source_index_sha256"]
            or first["wheel_sha256"] != second["wheel_sha256"]):
        raise RuntimeError("Independent normalized wheel builds did not produce identical archives")


def check(folder: Path, *, require_media: bool = False, require_asr_process: bool = False,
          require_repeatable: bool = False) -> int:
    dist, env, run = (folder / name for name in ("dist", "venv", "fixtures"))
    source = folder / "source"
    normalize_modes = require_repeatable and os.name == "posix"
    stage(ROOT, source, run, normalize_modes=normalize_modes)
    second_source = folder / "rebuild-source"
    if require_repeatable:
        # Capture both inputs before either backend runs. Never include build
        # or egg-info caches in the second staging tree.
        stage_source(source, second_source, normalize_modes=normalize_modes)
    binaries = env / ("Scripts" if os.name == "nt" else "bin")
    python = binaries / ("python.exe" if os.name == "nt" else "python")
    cli = binaries / ("agent-extensions.exe" if os.name == "nt" else "agent-extensions")
    child_env = dict(os.environ, PYTHONNOUSERSITE="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    for key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
        child_env.pop(key, None)
    def invoke(*args, capture=False, spawn_env=child_env, **spawn_options):
        return subprocess.run(
            args, cwd=run, env=spawn_env, check=True, timeout=300,
            stdout=subprocess.PIPE if capture else None, **spawn_options,
        ).stdout

    pip = [sys.executable, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check"]
    offline = ["--no-cache-dir", "--no-index", "--no-deps"]
    build_options = {}
    if require_repeatable:
        build_options["spawn_env"] = dict(child_env, SOURCE_DATE_EPOCH=_REBUILD_EPOCH)
    if normalize_modes:
        # Set the umask in this backend subprocess only, never our process.
        build_options["umask"] = _REBUILD_CHILD_UMASK

    def build(build_source: Path, destination: Path):
        invoke(*pip, "wheel", *offline, "--no-build-isolation", "--wheel-dir", destination,
               build_source, **build_options)
        wheel, = destination.glob("*.whl")
        return wheel, verify_wheel(build_source, wheel)

    wheel, report = build(source, dist)
    if require_repeatable:
        second_wheel, second = build(second_source, folder / "rebuild-dist")
        require_same_archive(wheel.name, report, second_wheel.name, second)
        report.update(repeatable_wheel=True, rebuild_source_date_epoch=int(_REBUILD_EPOCH))
    print(json.dumps(report), flush=True)
    invoke(sys.executable, "-I", "-m", "venv", "--without-pip", env)
    invoke(*pip, "--python", python, "install", *offline, wheel)
    invoke(
        python, "-I", "-c",
        "from pathlib import Path; import sys, agent_extensions; "
        "p = Path(agent_extensions.__file__).resolve(); "
        "sys.exit(0 if p.is_relative_to(Path(sys.argv[1]).resolve()) "
        "else 'The tested package did not come from the fresh environment')",
        env,
    )

    capabilities = json.loads(invoke(cli, "capabilities", capture=True))
    required = {"installer", "perception", "runtime", "memory", "evidence", "skill_inspect"}
    if required - capabilities["modules"].keys():
        raise RuntimeError("The wheel is missing required commands")
    print("Installed wheel:", wheel.name, "Modules:", sorted(capabilities["modules"]), flush=True)
    invoke(cli, "verify", "examples/evidence/manifest.json", "--root", "examples/evidence/output")
    invoke(python, "-I", "examples/resume.py")
    fixture_flags = [flag for flag, enabled in (
        ("--require-media", require_media), ("--require-asr-process", require_asr_process),
    ) if enabled]
    try:
        invoke(python, "-I", "scripts/run_wheel_tests.py", *fixture_flags)
    except subprocess.CalledProcessError as failure:
        # The suite already printed a specific diagnosis and any test evidence.
        return max(1, failure.returncode)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-media", action="store_true",
                        help="Require FFmpeg and ffprobe and reject skipped real-media fixtures.")
    parser.add_argument("--require-asr-process", action="store_true",
                        help="Require FFmpeg and ffprobe and reject incomplete fixture recognizer process coverage.")
    parser.add_argument("--require-repeatable", action="store_true",
                        help="Build twice in fresh directories and require identical normalized archives.")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        raise SystemExit(check(Path(temporary).resolve(), require_media=options.require_media,
                               require_asr_process=options.require_asr_process,
                               require_repeatable=options.require_repeatable))
