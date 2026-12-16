"""Offline lifecycle demo using the public CLI of an installed Agent Extensions wheel."""

from argparse import ArgumentParser
from collections import Counter
from importlib.metadata import PackageNotFoundError, distribution
from importlib.util import find_spec
import json
import os
from pathlib import Path
import platform
import re
import stat
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

HOSTS = {
    "claude-code": ".claude/skills",
    "codex": ".agents/skills",
    "opencode": ".opencode/skills",
}
EXTENSIONS = (
    "perception", "persistence", "memory", "collaboration",
    "verification", "observability", "interoperability",
)
CANARY = b"# SYNTHETIC_OWNER_CANARY; never a real profile\n"
EDIT = b"\nSYNTHETIC_OWNER_EDIT; not managed by the package\n"


class CheckFailed(Exception):
    pass


def require(condition, message):
    if not condition:
        raise CheckFailed(message)


def installed_version():
    require(sys.flags.isolated and sys.flags.dont_write_bytecode and sys.prefix != sys.base_prefix,
            "use a fresh venv interpreter with -I -B and the reviewed wheel installed")
    try:
        dist = distribution("agent-extensions")
    except PackageNotFoundError:
        raise CheckFailed("install the reviewed wheel in this venv first") from None
    name = "agent_extensions/__init__.py"
    files = {entry.as_posix() for entry in dist.files or ()}
    spec = find_spec("agent_extensions")
    origin = Path(spec.origin).resolve() if spec and spec.origin else None
    require(dist.read_text("WHEEL") and name in files and origin is not None
            and origin == Path(dist.locate_file(name)).resolve()
            and origin.is_relative_to(Path(sys.prefix).resolve()),
            "selected package must come from a non-editable wheel inside the venv")
    return dist.version


def snapshot(root, *, stable=False):
    """Capture the complete synthetic tree, not only the files reported by the installer."""
    entries = {}
    for path in (root, *root.rglob("*")):
        info = path.lstat()
        require(not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
                and (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)),
                "unexpected link or special file in the disposable tree")
        payload = path.read_bytes() if stat.S_ISREG(info.st_mode) else None
        row = (info.st_mode, payload)
        if stable:
            row += (info.st_dev, info.st_ino, info.st_mtime_ns)
        entries[path.relative_to(root).as_posix()] = row
    return entries


def managed(host, extension):
    folder = f"{HOSTS[host]}/ae-{extension}"
    return {f"{folder}/SKILL.md"} | ({f"{folder}/agents/openai.yaml"} if host == "codex" else set())


class Fixture:
    def __init__(self, root, git):
        self.project = root / "fresh project"
        self.home = root / "synthetic-home"
        self.state = root / "synthetic-state"
        empty_bin = root / "empty-path"
        for directory in (self.project, self.home, self.state, empty_bin):
            directory.mkdir(mode=0o700)
        scratch = self.home / "tmp"
        scratch.mkdir(mode=0o700)
        self.env = {
            key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ
        }
        self.env.update({
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"), "PATH": str(empty_bin),
            "TMPDIR": str(scratch), "TMP": str(scratch), "TEMP": str(scratch),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull, "GIT_TERMINAL_PROMPT": "0",
        })
        self.steps = []
        self.command = [
            os.path.abspath(sys.executable), "-I", "-B", "-m", "agent_extensions",
            "--state-dir", str(self.state),
        ]

        git_init = self.run([str(git), "-c", "protocol.allow=never", "init", "-q", "--template="])
        require(git_init.returncode == 0 and (self.project / ".git/HEAD").is_file(),
                "the trusted local Git executable did not initialize a repository")
        for directory, paths in (
            (self.project, (".mcp.json", ".claude/settings.json", ".codex/config.toml", "opencode.jsonc",
                            *(f"{folder}/owner-only/SKILL.md" for folder in HOSTS.values()))),
            (self.home, (".claude/settings.json", ".codex/config.toml", ".config/opencode/opencode.jsonc")),
            (self.state, ("unrelated-state",)),
        ):
            for relative in paths:
                file = directory / relative
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(CANARY)
        self.owner_before = self.owner()

    def owner(self):
        return snapshot(self.home, stable=True), snapshot(self.state, stable=True)

    def run(self, argv):
        return subprocess.run(argv, cwd=self.project, env=self.env, check=False, timeout=20,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def cli(self, step, *args, code=0):
        started = perf_counter()
        process = self.run([*self.command, *args])
        elapsed = (perf_counter() - started) * 1000
        require(process.returncode == code and not process.stderr, f"{step}: unexpected CLI outcome")
        require(CANARY.split(b";")[0] not in process.stdout and EDIT.strip() not in process.stdout,
                f"{step}: installer echoed synthetic private input")
        result = json.loads(process.stdout)
        require(isinstance(result, dict) and result.get("exit_code", 0) == code,
                f"{step}: invalid CLI receipt")
        require(self.owner() == self.owner_before, f"{step}: changed synthetic home or state")
        self.steps.append({
            "step": step, "exit_code": code, "ms": round(elapsed, 3),
            "actions": dict(Counter(row["action"] for row in result.get("files", ()))),
        })
        return result

    def unchanged(self, step, *args, code=0):
        before = snapshot(self.project, stable=True)
        result = self.cli(step, *args, code=code)
        require(snapshot(self.project, stable=True) == before, f"{step}: changed the project")
        return result


def trial(git):
    with TemporaryDirectory(prefix="ae-installer-lifecycle-") as directory:
        fixture = Fixture(Path(directory), git)
        root = fixture.project
        baseline = snapshot(root)
        doctor = fixture.unchanged("doctor-empty-client-path", "doctor")
        unknown = doctor.get("path_probe") == {"mode": "disabled_on_windows", "status": "unknown"}
        require(set(doctor["agents"]) == set(HOSTS)
                and unknown == (os.name == "nt")
                and all(record["on_path"] is (None if unknown else False)
                        for record in doctor["agents"].values()),
                "unexpected client discovery result in the disposable CLI")
        expected = set().union(*(managed(host, ext) for host in HOSTS for ext in EXTENSIONS))
        plan = fixture.unchanged("preview", "init", "--agent", "all", "--show-content")
        require(plan.get("applied") is False and plan.get("requires_confirmation")
                and set(plan.get("templates", {})) == expected
                and {row["path"] for row in plan["files"] if row["action"] == "create"} == expected,
                "preview did not expose exactly the intended fresh plan")

        for label, flag in (("unknown-reader-refused", ()), ("legacy-reader-refused", ("--opencode-major", "1"))):
            refused = fixture.unchanged(label, "init", "--agent", "all", "--apply", *flag, code=2)
            require(refused.get("applied") is False and refused.get("requires_confirmation"),
                    f"{label}: missing OpenCode reader-policy refusal")

        reviewed_command = ("init", "--agent", "all", "--opencode-major", "2")
        reviewed = fixture.unchanged("reviewed-digest", *reviewed_command,
                                    "--show-content", "--plan-digest")
        approved_sha = reviewed.get("plan_sha256", "")
        require(re.fullmatch("[a-f0-9]{64}", approved_sha)
                and reviewed["files"] == plan["files"] and reviewed["templates"] == plan["templates"],
                "approved-reader preview did not fingerprint the same intended fresh files")

        # Use exact generated bytes for the drift, not a conflict or an unsafe file.
        # The revised plan would safely keep this file but still write other files.
        drift_path, = managed("opencode", "memory")
        drift = root / drift_path
        drift.parent.mkdir()
        drift.write_bytes(reviewed["templates"][drift_path].encode("utf-8"))
        changed = fixture.unchanged("drifted-preview", *reviewed_command, "--plan-digest")
        changed_sha = changed.get("plan_sha256", "")
        require(re.fullmatch("[a-f0-9]{64}", changed_sha) and changed_sha != approved_sha
                and {row["path"] for row in changed["files"] if row["action"] == "keep"} == {drift_path}
                and {row["path"] for row in changed["files"] if row["action"] == "create"}
                == expected - {drift_path}, "benign plan drift did not change the reviewed fingerprint")
        refused = fixture.unchanged("stale-pin-refused", *reviewed_command, "--apply",
                                    "--expect-plan", approved_sha, code=2)
        require(refused.get("applied") is False and not refused.get("blocked")
                and refused.get("error") == "Reviewed plan no longer matches. No changes.",
                "stale pin was not the actual reason for refusing changes")
        drift.unlink()
        drift.parent.rmdir()
        require(snapshot(root) == baseline, "fixture did not restore the original reviewed state")

        applied = fixture.cli("apply", *reviewed_command, "--apply", "--expect-plan", approved_sha)
        current = snapshot(root)
        actual = {path for path, (_, data) in current.items() if data is not None} - baseline.keys()
        require(applied.get("applied") is True and applied.get("plan_sha256") == approved_sha
                and applied["files"] == reviewed["files"] and actual == expected,
                "apply did not install exactly the reviewed paths")
        new_parents = {p.as_posix() for path in expected for p in Path(path).parents}
        require(set(current) == set(baseline) | expected | new_parents,
                "apply created an unexpected directory")
        require(all(current[key] == item for key, item in baseline.items()), "owner or Git canary changed")
        for relative in expected:
            payload = (root / relative).read_bytes()
            require(payload == plan["templates"][relative].encode("utf-8"), "preview and disk bytes differ")
            marker = (b"disable-model-invocation: true\n" if relative.endswith("SKILL.md")
                      else b"allow_implicit_invocation: false\n")
            require(marker in payload, "installed explicit-invocation metadata is missing")

        noop = fixture.unchanged("no-op", "init", "--agent", "all", "--apply")
        require(noop.get("applied") is True and len(noop["files"]) == 28
                and all(row["action"] == "keep" for row in noop["files"]), "repeat apply was not a no-op")

        for host in HOSTS:
            selected = managed(host, "memory")
            removed = fixture.cli(f"{host}:selective-remove", "uninstall", "--agent", host,
                                  "--extension", "memory", "--apply")
            after = snapshot(root)
            require(removed.get("applied") is True
                    and {path for path, (_, data) in current.items() if data is not None and path not in after}
                    == selected
                    and all(key in current and current[key] == value for key, value in after.items()),
                    "selective uninstall changed a different file")
            if host == "opencode":
                doctor = fixture.unchanged("opencode:compatibility-advisory", "doctor", "--agent", host,
                                           "--extension", "memory")
                require(not doctor["skills"] and set(doctor["compatibility_roots"]) == {
                    HOSTS["claude-code"], HOSTS["codex"]
                } and all(row == {"managed_copies": 1, "unverified_paths": 0}
                          for row in doctor["compatibility_roots"].values()),
                          "OpenCode advisory missed the preserved compatible copies")
            repaired = fixture.cli(f"{host}:repair", "repair", "--agent", host, "--extension", "memory",
                                  "--opencode-major", "2", "--apply")
            require(repaired.get("applied") is True and snapshot(root) == current, "repair did not restore bytes")

        missing, = managed("claude-code", "memory")
        fixture.cli("prepare-batch-conflict", "uninstall", "--agent", "claude-code",
                    "--extension", "memory", "--apply")
        edited, = managed("opencode", "memory")
        saved = (root / edited).read_bytes()
        (root / edited).write_bytes(saved + EDIT)
        for op in ("init", "repair", "uninstall"):
            result = fixture.unchanged(f"edited-batch-refused:{op}", op, "--agent", "all", "--extension",
                                       "memory", "--opencode-major", "2", "--apply", code=2)
            work = {"create", "update", "remove"}
            require(result.get("applied") is False and result.get("blocked") == [edited]
                    and any(row["path"] != edited and row["action"] in work for row in result["files"])
                    and not (root / missing).exists(), "edited-file gate did not block a real whole batch")
        (root / edited).write_bytes(saved)  # restore our known synthetic edit, not a user file
        fixture.cli("restore-fixture-skill", "repair", "--agent", "claude-code", "--extension", "memory",
                    "--opencode-major", "2", "--apply")
        require(snapshot(root) == current, "setup did not restore the original managed set")

        final = fixture.cli("uninstall", "uninstall", "--agent", "all", "--apply")
        require(final.get("applied") is True and snapshot(root) == baseline,
                "uninstall did not restore the complete original tree")
        return fixture.steps


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--git", type=Path, help="Trusted absolute Git executable (Linux default: /usr/bin/git).")
    parser.add_argument("--trials", type=int, default=3, choices=range(1, 8))
    options = parser.parse_args()
    try:
        version = installed_version()
        git = options.git or (Path("/usr/bin/git") if sys.platform.startswith("linux") else None)
        require(git is not None and git.is_absolute(), "provide a trusted absolute --git path")
        if os.name == "nt":
            require(git.suffix.lower() == ".exe" and git.drive and git.drive[0].isalpha(),
                    "use a local Git .exe, not a shell wrapper or network share")
        require(git.is_file() and os.access(git, os.X_OK), "trusted local Git executable unavailable")
        rows = [trial(git) for _ in range(options.trials)]
    except (CheckFailed, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print("Lifecycle not qualified: " + (str(exc) if isinstance(exc, CheckFailed)
                                             else "offline fixture could not run"), file=sys.stderr)
        return 2
    keys = [step["step"] for step in rows[0]]
    print(json.dumps({
        "platform": platform.system(), "machine": platform.machine(),
        "python": platform.python_version(), "package": version, "trials": options.trials,
        "managed_files": {"claude-code": 7, "codex": 14, "opencode": 7},
        "cli_calls": sum(len(run) for run in rows),
        "median_ms": {key: round(median(next(step["ms"] for step in run if step["step"] == key)
                                        for run in rows), 3) for key in keys},
        "runs": rows,
        "scope": "Real installed CLI, local Git and file effects only; no client, login or provider calls.",
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
