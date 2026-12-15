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
    "": "__init__ __main__ _mcp_verification _paths _regions _skill_templates briefing installer mcp perception transcription",
    "evidence": "__init__ __main__ _input benchmark detection usage verification",
    "memory": "__init__ _content _handoff _store",
    "runtime": "__init__ __main__ _checks _evidence _queue _resident _runner _store cli",
}
_SOURCES = tuple(
    Path("agent_extensions", package, stem + ".py")
    for package, modules in _MODULES.items() for stem in modules.split()
)
_TESTS = (
    "array_length briefing evidence foundation installer mcp mcp_pinned memory memory_cli perception perception_regions runtime runtime_cli runtime_worker transcription transcription_benchmark transcription_fixture windows_paths"
).split()
_EXAMPLES = (
    "examples/resume.py", "benchmarks/transcription.py", "benchmarks/transcription_fixture.py",
    "examples/evidence/manifest.json", "examples/evidence/output/result.json",
    "examples/evidence/claude-code.jsonl", "examples/evidence/codex.jsonl",
    "examples/evidence/opencode.jsonl", "examples/evidence/make_fixture.py",
    "examples/evidence/expected-detection.json",
)

_RUN_FILES = (*_EXAMPLES, "scripts/run_wheel_tests.py")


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


def stage(root: Path, source: Path, run: Path) -> None:
    _ordinary(root, directory=True)
    source.mkdir()
    run.mkdir()
    for name in _METADATA:
        _copy(root, source, Path(name))
    for module in _SOURCES:
        _copy(root, source, "src" / module)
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


def check(folder: Path, *, require_media: bool = False) -> int:
    dist, env, run = (folder / name for name in ("dist", "venv", "fixtures"))
    source = folder / "source"
    stage(ROOT, source, run)
    binaries = env / ("Scripts" if os.name == "nt" else "bin")
    python = binaries / ("python.exe" if os.name == "nt" else "python")
    cli = binaries / ("agent-extensions.exe" if os.name == "nt" else "agent-extensions")
    child_env = dict(os.environ, PYTHONNOUSERSITE="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    for key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
        child_env.pop(key, None)

    def invoke(*args, capture=False):
        return subprocess.run(
            args, cwd=run, env=child_env, check=True, timeout=300,
            stdout=subprocess.PIPE if capture else None,
        ).stdout

    pip = [sys.executable, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check"]
    offline = ["--no-cache-dir", "--no-index", "--no-deps"]
    invoke(*pip, "wheel", *offline, "--no-build-isolation", "--wheel-dir", dist, source)
    wheel, = dist.glob("*.whl")
    print(json.dumps(verify_wheel(source, wheel)), flush=True)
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
    required = {"installer", "perception", "runtime", "memory", "evidence"}
    if required - capabilities["modules"].keys():
        raise RuntimeError("The wheel is missing required commands")
    print("Installed wheel:", wheel.name, "Modules:", sorted(capabilities["modules"]), flush=True)
    invoke(cli, "verify", "examples/evidence/manifest.json", "--root", "examples/evidence/output")
    invoke(python, "-I", "examples/resume.py")
    media_flags = ("--require-media",) if require_media else ()
    try:
        invoke(python, "-I", "scripts/run_wheel_tests.py", *media_flags)
    except subprocess.CalledProcessError as failure:
        # The suite already printed a specific diagnosis and any test evidence.
        return max(1, failure.returncode)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-media", action="store_true",
                        help="Require FFmpeg and ffprobe and reject skipped real-media fixtures.")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        raise SystemExit(check(Path(temporary).resolve(), require_media=options.require_media))
