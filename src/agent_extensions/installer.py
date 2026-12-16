"""Explicit, project-only Agent Skills installer and stdio MCP previews.

No client configs are read or changed. The only writable filenames are generated
from the host and extension allowlists. Repository data never grants ownership.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import shlex
import stat
import sys
import unicodedata
from dataclasses import dataclass

from ._paths import is_link, windows_path_ok
from ._skill_templates import EXTENSIONS, render_skill


@dataclass(frozen=True)
class Host:
    binary: str
    skills: str
    config: str | None
    mention: str


HOSTS = {
    "claude-code": Host("claude", ".claude/skills", ".mcp.json", "/"),
    "codex": Host("codex", ".agents/skills", ".codex/config.toml", "$"),
    "opencode": Host("opencode", ".opencode/skills", "opencode.jsonc", "@"),
    "antigravity": Host("agy", ".agents/skills", None, "/"),
}

_MCP_HOSTS = tuple(key for key, host in HOSTS.items() if host.config is not None)

_CODEX_POLICY = (
    b"# Managed by Agent Extensions. Explicit mentions only.\n"
    b"policy:\n  allow_implicit_invocation: false\n"
)
# Only signed-off, path-specific hashes of earlier shipped templates belong here.
# A repository-provided marker or manifest must not authorize replacement.
_PRIOR_FLAGSHIP_SKILLS = {
    # Exact LF bytes emitted by the shipped template used through the
    # preceding flagship version. No supporting-template bytes changed.
    "perception": frozenset({
        "d22c5d2fd68beba3be512a98e3145aab1691e944f9d53ceac7e374494a010559",
        "1986a36eb50451920c6233e31e053609deac99794a03c6a3f054fe35d8cb9770",
    }),
    "persistence": frozenset({
        "24b300262e6be21a4aebcab561b1964a1c089f720909fc7371780c372e6b9f01",
        "1ba2a9c802d00cf8cbdd0d62c2ce57750b7c090f47f154423ae8c7657cbff8c9",
    }),
}
_PRIOR_DIGESTS: dict[str, frozenset[str]] = {
    f"{host.skills}/ae-{extension}/SKILL.md": digests
    for host in HOSTS.values()
    for extension, digests in _PRIOR_FLAGSHIP_SKILLS.items()
}
_MAX_BYTES = 16 * 1024
_DIR_FD = os.name == "posix" and os.open in os.supports_dir_fd
_WARNING = (
    "Only managed project skills are changed. OpenCode can also discover .claude "
    "and .agents skills. MCP setup is separate. Use a trusted, idle checkout."
)


def _windows_policy() -> bool:
    return os.name == "nt"


def capabilities() -> dict:
    """Report informational presence, never authentication or proven compatibility."""
    windows = _windows_policy()

    def present(binary):
        # A drive-qualified Windows PATH entry can still be mapped. Do not
        # search PATH, PATHEXT or implicit cwd at all under this policy.
        return None if windows else shutil.which(binary) is not None

    result = {
        "platform": "Windows" if windows else platform.system(),
        "python": platform.python_version(),
        "agents": {
            key: {
                "binary": host.binary,
                "on_path": present(host.binary),
                "skills": host.skills,
                "mention": host.mention + "ae-memory",
                "mcp_config": host.config,
            }
            for key, host in HOSTS.items()
        },
        "dependencies": {name: present(name) for name in ("ffmpeg", "ffprobe", "git")},
    }
    if windows:
        result["path_probe"] = {"mode": "disabled_on_windows", "status": "unknown"}
    return result


def _files(agent: str, extension: str) -> dict[Path, bytes]:
    folder = Path(HOSTS[agent].skills) / f"ae-{extension}"
    result = {folder / "SKILL.md": render_skill(extension)}
    if agent in ("codex", "antigravity"):
        result[folder / "agents" / "openai.yaml"] = _CODEX_POLICY
    return result


def _interpreter() -> str | None:
    # Do not resolve: a venv interpreter can be a symlink.
    binary = sys.executable
    if (not binary or not os.path.isabs(binary) or any(
        c in "{}" or unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in binary
    )):
        return None
    return binary


def _isolated_argv(binary: str, argv: list[str]) -> list[str]:
    return [binary, "-I", "-m", "agent_extensions", *argv]


def _setup_shell(argv: list[str]) -> str | None:
    if os.name == "nt":
        # PowerShell recognizes typographic quotation marks as delimiters.
        # Keep unusual paths in structured argv rather than rendering them.
        if any(any("\u2018" <= c <= "\u201f" for c in token) for token in argv):
            return None
        return "& " + " ".join("'" + a.replace("'", "''") + "'" for a in argv)
    return shlex.join(argv)


def _connect(args: argparse.Namespace) -> dict:
    """Render, but never activate, the host's local process configuration."""
    if args.opencode_v1 and args.agent != "opencode":
        return {"exit_code": 2, "error": "--opencode-v1 requires --agent opencode"}
    binary = _interpreter()
    if binary is None:
        return {"exit_code": 2, "error": "Use an absolute, non-templated interpreter path."}
    argv = _isolated_argv(binary, ["mcp"])[1:]
    name = "agent-extensions"
    if args.agent == "codex":
        snippet = (
            f"[mcp_servers.{name}]\n"
            f"command = {json.dumps(binary, ensure_ascii=False)}\n"
            f"args = {json.dumps(argv)}\n"
        )
    else:
        if args.agent == "claude-code":
            config = {"mcpServers": {name: {"command": binary, "args": argv}}}
        else:
            entry = {name: {"type": "local", "command": [binary, *argv]}}
            config = {"mcp": entry if args.opencode_v1 else {"servers": entry}}
        snippet = json.dumps(config, indent=2, ensure_ascii=False)
    return {
        "agent": args.agent, "path": HOSTS[args.agent].config, "applied": False,
        "snippet": snippet,
        **({"opencode_notice": _OPENCODE_NOTICE} if args.agent == "opencode" else {}),
        "notice": "Preview only. Verify the package is installed in this trusted "
                  "interpreter (-I excludes user site, PYTHONPATH and cwd). Merge "
                  "only the server entry after review. Hosts may auto-start it.",
    }



class _Conflict(ValueError):
    """A path is unsafe or has changed since the plan was made."""


def _root(project: str | os.PathLike[str]) -> Path:
    # Validate raw input before pathlib can collapse mixed share or device prefixes.
    if not windows_path_ok(project):
        raise _Conflict("Project path must use an ordinary local spelling.")
    path = Path(project)
    info = path.lstat()
    if is_link(info) or not stat.S_ISDIR(info.st_mode):
        raise _Conflict("Choose a project directory, not a symlink or junction.")
    return path.resolve(strict=True)


@contextlib.contextmanager
def _directory(root: Path, relative: Path, created: list[Path] | None = None):
    """Pin parent directories on POSIX; reject reparse points on Windows."""
    with contextlib.ExitStack() as stack:
        def pin(name, parent=None):
            if not _DIR_FD:
                return None
            fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, fd)
            return fd

        fd = pin(root)
        current = Path()
        for part in relative.parts:
            current /= part
            name = part if fd is not None else root / current
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                if created is None:
                    yield None
                    return
                os.mkdir(name, 0o700, dir_fd=fd)
                created.append(current)
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if is_link(info) or not stat.S_ISDIR(info.st_mode):
                raise _Conflict("A parent is a link, junction or non-directory.")
            fd = pin(name, fd)
        yield (fd, Path() if fd is not None else root / relative)


def _read(fd: int | None, name: Path) -> bytes | None:
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if (is_link(info) or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1 or info.st_size > _MAX_BYTES):
        raise _Conflict("Not a small, unlinked regular file.")
    flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
             | getattr(os, "O_BINARY", 0))
    with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise _Conflict("Changed while reading.")
        return stream.read(_MAX_BYTES + 1)


def _get(root: Path, path: Path) -> bytes | None:
    with _directory(root, path.parent) as parent:
        if parent is None:
            return None
        fd, base = parent
        return _read(fd, base / path.name)


def _matches(actual: bytes | None, expected: bytes) -> bool:
    return actual == expected or actual == expected.replace(b"\n", b"\r\n")


def _foreign_contents(root: Path, folder: Path) -> bool:
    """Don't silently activate foreign scripts or plugin files with a new SKILL."""
    allowed = {"SKILL.md"}
    if folder.parts[0] == ".agents":
        allowed.add("agents")
    checks = [(folder, allowed)]
    if "agents" in allowed:
        checks.append((folder / "agents", {"openai.yaml"}))
    for directory, names in checks:
        with _directory(root, directory) as parent:
            if parent is not None:
                fd, base = parent
                with os.scandir(fd if fd is not None else base) as entries:
                    if any(entry.name not in names for entry in entries):
                        return True
    return False


def _check_companion(root: Path, path: Path, after: bytes | None) -> None:
    if path.parts[0] != ".agents":
        return
    if path.name == "SKILL.md" and after is not None:
        policy = _get(root, path.parent / "agents/openai.yaml")
        if not _matches(policy, _CODEX_POLICY):
            raise _Conflict("Refusing to activate a skill without the expected policy.")
    if path.name == "openai.yaml" and after is None:
        if _get(root, path.parent.parent / "SKILL.md") is not None:
            raise _Conflict("Refusing to remove policy before its skill.")


@dataclass
class _Change:
    path: Path
    before: bytes | None
    after: bytes | None
    mode: int | None = None
    staged: os.stat_result | None = None
    temp: Path | None = None
    attempted: bool = False

    def _discard_stage(self, fd, base):
        if self.temp is None:
            return
        name = base / self.temp.name
        with contextlib.suppress(FileNotFoundError):
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if self.staged is None or not os.path.samestat(self.staged, info):
                raise _Conflict("Temporary file changed.")
            os.unlink(name, dir_fd=fd)
        self.temp = None

    def write(self, root: Path, created: list[Path]) -> None:
        _check_companion(root, self.path, self.after)
        if self.before is None and self.path.name == "SKILL.md":
            if _foreign_contents(root, self.path.parent):
                raise _Conflict("Unmanaged skill contents.")
        with _directory(root, self.path.parent, created) as (fd, base):
            name = base / self.path.name
            if _read(fd, name) != self.before:
                raise _Conflict("Changed before mutation.")
            if self.before is not None:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                self.mode = info.st_mode & 0o777
            if self.after is None:
                self.attempted = True
                os.unlink(name, dir_fd=fd)
                return
            temp = base / (".ae-" + secrets.token_hex(12) + ".tmp")
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            out = os.open(temp, flags, 0o600, dir_fd=fd)
            self.temp = self.path.parent / temp.name
            try:
                with os.fdopen(out, "wb") as stream:
                    self.staged = os.fstat(stream.fileno())
                    stream.write(self.after)
                    stream.flush()
                    if self.mode is not None and hasattr(os, "fchmod"):
                        os.fchmod(stream.fileno(), self.mode)
                    os.fsync(stream.fileno())
                if _read(fd, name) != self.before:
                    raise _Conflict("Changed before installation.")
                _check_companion(root, self.path, self.after)
                self.attempted = True
                if self.before is not None:
                    os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
                elif os.name == "nt":  # Windows rename fails if destination exists.
                    os.rename(temp, name)
                else:  # POSIX rename would silently overwrite a concurrent creation.
                    os.link(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
            finally:
                self._discard_stage(fd, base)

    def rollback(self, root: Path) -> list[str]:
        """Account for the operation interrupted *inside* its final filesystem call."""
        pending = []
        if self.temp is not None:
            try:
                with _directory(root, self.path.parent) as parent:
                    if parent is not None:
                        self._discard_stage(*parent)
            except (OSError, _Conflict):
                pending.append(self.temp.as_posix())
        if not self.attempted:
            return pending
        inverse = _Change(self.path, self.after, self.before, self.mode)
        try:
            if _get(root, self.path) == self.before:
                return pending
            if self.staged is not None:
                with _directory(root, self.path.parent) as parent:
                    if parent is None:
                        raise _Conflict("Missing parent during rollback.")
                    fd, base = parent
                    info = os.stat(base / self.path.name, dir_fd=fd, follow_symlinks=False)
                    if not os.path.samestat(info, self.staged):
                        raise _Conflict("Do not roll back another writer's file.")
            inverse.write(root, [])
        except (OSError, _Conflict):
            pending.append(self.path.as_posix())
            if inverse.temp is not None:
                pending.append(inverse.temp.as_posix())
        return pending


def _prune(root: Path, folders: set[Path]) -> None:
    for folder in sorted(folders, key=lambda p: len(p.parts), reverse=True):
        with contextlib.suppress(OSError, _Conflict):  # never recurse into user content
            with _directory(root, folder.parent) as parent:
                if parent is not None:
                    fd, base = parent
                    os.rmdir(base / folder.name, dir_fd=fd)


def _apply(root: Path, changes: list[_Change]) -> dict:
    attempted: list[_Change] = []
    created: list[Path] = []
    try:
        for item in changes:
            change = _Change(item.path, item.before, item.after)
            if change.before != change.after:
                attempted.append(change)  # register before mutation, not after
                change.write(root, created)
            elif _get(root, change.path) != change.before:
                raise _Conflict("A kept file changed.")
        if any(_get(root, c.path) != c.after for c in changes):
            raise _Conflict("Final state differs from the approved plan.")
    except (OSError, _Conflict, KeyboardInterrupt):
        pending = [p for c in reversed(attempted) for p in c.rollback(root)]
        _prune(root, set(created))
        return {"exit_code": 2, "applied": False, "rollback_incomplete": pending,
                "error": "Write interrupted or project changed. Run doctor before retrying."}
    removed = {c.path.parent for c in attempted if c.after is None}
    _prune(root, removed | {p.parent for p in removed if p.name == "agents"})
    return {"applied": True}


def _status(path: Path, actual: bytes | None, expected: bytes) -> str:
    if actual is None:
        return "missing"
    if _matches(actual, expected):
        return "current"
    prior = _PRIOR_DIGESTS.get(path.as_posix(), ())
    if prior:
        if hashlib.sha256(actual).hexdigest() in prior:
            return "outdated"
        # Treat uniform Git checkout CRLF as an encoding of an exact LF
        # template. Comparison never rewrites the original snapshot used for
        # preflight and rollback, and mixed endings still look like an edit.
        lf = actual.replace(b"\r\n", b"\n")
        if (lf != actual and b"\r" not in lf and _matches(actual, lf)
                and hashlib.sha256(lf).hexdigest() in prior):
            return "outdated"
    return "conflict"


def _plan(root, agents, extensions, operation):
    changes, entries = [], []
    for agent in agents:
        for extension in extensions:
            files = list(_files(agent, extension).items())
            if operation != "uninstall":
                files.reverse()  # install policy first and remove it last
            for path, expected in files:
                try:
                    actual = _get(root, path)
                    status = _status(path, actual, expected)
                    if (actual is None and path.name == "SKILL.md"
                            and operation not in ("doctor", "uninstall")
                            and _foreign_contents(root, path.parent)):
                        status = "conflict"
                except (_Conflict, OSError):
                    actual, status = None, "unsafe"
                action = "keep"
                if status in ("unsafe", "conflict"):
                    action = "blocked"
                elif operation == "uninstall":
                    if actual is not None:
                        action = "remove"
                elif operation != "doctor":
                    action = {"current": "keep", "outdated": "update", "missing": "create"}[status]
                entries.append({"path": path.as_posix(), "status": status, "action": action})
                if action != "blocked":
                    after = {"keep": actual, "remove": None}.get(action, expected)
                    changes.append(_Change(path, actual, after))
    return entries, changes


_OPENCODE_NOTICE = (
    "OpenCode v1 can discover .claude and .agents skills but ignores explicit-only "
    "metadata. Use CLI or explicit MCP only with v1. PATH cannot detect every client."
)


def _opencode_guard(major, agents, changes, *, windows=False, no_readers=False):
    """Require host-owner confirmation; do not execute PATH binaries to infer trust."""
    installs_skill = any(
        c.path.name == "SKILL.md" and c.after is not None and c.before != c.after
        for c in changes
    )
    if not installs_skill or major == "2":
        return None
    if major is not None:
        return "Unsupported OpenCode major for skill installation. " + _OPENCODE_NOTICE
    if windows:
        if no_readers and "opencode" not in agents:
            return None
        if "opencode" in agents:
            return ("Only after confirming all OpenCode readers for this project use v2, "
                    "repeat with --opencode-major 2. Otherwise use the CLI or manual MCP.")
        return ("Windows does not probe PATH. If every OpenCode reader uses v2, "
                "use --opencode-major 2. If no OpenCode client will read this project, "
                "use --no-opencode-readers. If unknown, use the CLI or manual MCP.")
    if "opencode" in agents or shutil.which("opencode") is not None:
        return (
            "Only after confirming all OpenCode clients for this project use v2, "
            "repeat with --opencode-major 2. Otherwise use the CLI or manual MCP."
        )
    return None


def _opencode_compatibility(root, extensions):
    """Count known project skill copies, not the host's effective catalog."""
    summary = {}
    for host in ("claude-code", "codex"):
        counts = {"managed_copies": 0, "unverified_paths": 0}
        for extension in extensions:
            for path, expected in _files(host, extension).items():
                if path.name != "SKILL.md":
                    continue
                try:
                    status = _status(path, _get(root, path), expected)
                except (_Conflict, OSError):
                    status = "unsafe"
                if status in ("current", "outdated"):
                    counts["managed_copies"] += 1
                elif status != "missing":
                    counts["unverified_paths"] += 1
        summary[HOSTS[host].skills] = counts
    return summary


def _plan_digest(root, operation, agents, extensions, opencode_major, changes, *,
                 windows=False, no_readers=False):
    """A scope-and-bytes check, not permission, ownership or an atomic lock."""
    folder = root.lstat()
    if is_link(folder) or not stat.S_ISDIR(folder.st_mode):
        raise _Conflict("Project root is no longer an ordinary directory.")

    def digest(data):
        return hashlib.sha256(data).hexdigest() if data is not None else None

    plan = [
        "agent-extensions.install-plan.v1", os.fspath(root), folder.st_dev, folder.st_ino,
        operation, agents, extensions, opencode_major,
        [[change.path.as_posix(), digest(change.before), digest(change.after)] for change in changes],
    ]
    if windows:
        # Scope a Windows pin to the current read/write policy and explicit
        # user declaration. Keep POSIX plans byte-for-byte in the v1 format.
        plan[0] = "agent-extensions.install-plan.windows.v2"
        plan.append({"no_opencode_readers": no_readers})
    encoded = json.dumps(plan, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def _protected_root(root: Path) -> bool:
    home = os.path.expanduser("~")
    if home == "~" or not windows_path_ok(home):
        raise _Conflict("Cannot safely check the home directory.")
    return root.parent == root or root == Path(home).resolve()


def _manage(args: argparse.Namespace) -> dict:
    operation = args.install_action
    windows = _windows_policy()
    no_readers = getattr(args, "no_opencode_readers", False)
    if no_readers and (not windows or args.agent not in ("claude-code", "codex", "antigravity")):
        return {"exit_code": 2, "error": "Use --no-opencode-readers only on Windows "
                "with an explicit Claude Code, Codex or Antigravity selection."}
    fingerprint = getattr(args, "plan_digest", False)
    expected = getattr(args, "expect_plan", None)
    if expected is not None and (not args.apply or re.fullmatch("[0-9a-f]{64}", expected) is None):
        return {"exit_code": 2, "error": "--expect-plan requires --apply and a reviewed lowercase SHA-256."}
    if fingerprint and args.apply:
        return {"exit_code": 2, "error": "--plan-digest is for preview; use --expect-plan with --apply."}
    try:
        root = _root(args.project)
    except (OSError, _Conflict, RuntimeError):
        return {"exit_code": 2, "error": "Choose an existing project directory with an ordinary local path."}
    if args.apply and args.agent == "antigravity" and expected is None:
        return {"exit_code": 2, "error": "Antigravity apply requires a reviewed --expect-plan digest."}
    if args.apply and not args.agent:
        return {"exit_code": 2, "error": "Choose an explicit --agent before --apply."}
    if args.apply:
        try:
            protected = _protected_root(root)
        except (OSError, _Conflict, RuntimeError):
            return {"exit_code": 2, "error": "Cannot safely check the local home directory."}
        if protected:
            return {"exit_code": 2, "error": "Choose a project, not home or the filesystem root."}
    agents = list(_MCP_HOSTS) if args.agent in (None, "all") else [args.agent]
    extensions = [args.extension] if args.extension else list(EXTENSIONS)
    entries, changes = _plan(root, agents, extensions, operation)
    blocked = [entry["path"] for entry in entries if entry["action"] == "blocked"]
    if operation == "doctor":
        # Hide wholly absent skills, never a missing half of a Codex pair.
        active = {tuple(Path(e["path"]).parts[:3]) for e in entries if e["status"] != "missing"}
        scoped = [e for e in entries if tuple(Path(e["path"]).parts[:3]) in active]
        missing = [e["path"] for e in scoped if e["status"] == "missing"]
        report = {
            **capabilities(), "project": str(root), "blocked": blocked, "skills": scoped,
            "opencode_notice": _OPENCODE_NOTICE,
            "incomplete": missing, "exit_code": 1 if missing or blocked else 0,
            "notice": ("Executable presence is unknown; PATH was not checked. " if windows else
                       "On PATH does not prove version, login or execution. ")
                      + "Skills and exit code cover selected native roots; OpenCode can also "
                        "read .claude and .agents.",
        }
        if args.agent == "opencode":
            report["compatibility_roots"] = _opencode_compatibility(root, extensions)
            report["warning"] = (
                "An empty native list does not mean no skills are visible. Check "
                "compatibility_roots and run agent-extensions doctor without --agent. "
                "Avoid project skills if any OpenCode reader has an unknown version."
            )
        if missing:
            report["warning"] = (
                "Incomplete skill installation. Explicit-only invocation may not hold. "
                "Resolve conflicts and use repair with the affected agent and extension."
            )
        return report
    result = {
        "operation": operation, "project": str(root), "agents": agents,
        "opencode_notice": _OPENCODE_NOTICE,
        "extensions": extensions, "files": entries, "applied": False, "notice": _WARNING,
    }
    if any(agent in ("codex", "antigravity") for agent in agents):
        result["notice"] += (" Codex and Antigravity share the .agents skill copy; "
                             "upgrading or removing it affects both.")
    if args.show_content:
        result["templates"] = {
            c.path.as_posix(): c.after.decode("utf-8") for c in changes
            if c.after is not None and c.before != c.after
        }
    if blocked:
        return {**result, "exit_code": 2, "blocked": blocked,
                "error": "No changes. Back up and resolve unmanaged or unsafe paths manually."}
    guard = _opencode_guard(args.opencode_major, agents, changes,
                            windows=windows, no_readers=no_readers)
    if guard:
        result["requires_confirmation"] = guard
        if args.apply:
            return {**result, "exit_code": 2, "error": "No changes. " + guard}
    else:
        if fingerprint or expected is not None:
            try:
                match = _plan_digest(root, operation, agents, extensions, args.opencode_major,
                                     changes, windows=windows, no_readers=no_readers)
            except (OSError, _Conflict):
                return {**result, "exit_code": 2, "error": "Could not fingerprint this local plan. No changes."}
            if expected is not None and match != expected:
                return {**result, "exit_code": 2, "error": "Reviewed plan no longer matches. No changes."}
            result["plan_sha256"] = match
        if args.apply:
            result.update(_apply(root, changes))
    return result


def _setup_plan(args: argparse.Namespace) -> dict:
    """Guide a human or another agent to one read-only, installer-owned preview."""
    try:
        project = _root(args.project)
        if _protected_root(project):
            return {"exit_code": 2, "error": "Choose a project, not home or the filesystem root."}
    except (OSError, _Conflict, RuntimeError):
        return {"exit_code": 2, "error": "Choose an existing, ordinary local project directory."}

    from ._extension_catalog import _ROUTES

    info = capabilities()
    observed = {name: row["on_path"] for name, row in info["agents"].items()}
    matches_on_path = [name for name, present in observed.items() if present is True]
    agent = args.agent or (matches_on_path[0] if len(matches_on_path) == 1 else None)
    result = {
        "schema": "ae.setup-plan.v1", "extension": args.extension, "applied": False,
        "agent": agent, "agent_selection": ("explicit" if args.agent else
                                           "suggested_from_path" if agent else "none"),
        "agents_on_path": observed, "dependencies_on_path": info["dependencies"],
        "reader_policy": args.readers, "reader_policy_inferred": False,
        "preview_working_directory": "selected-project-root",
        "cli_argv": ["agent-extensions", *_ROUTES[args.extension][0], "--help"],
        "notice": ("Only planned skill paths may be read, not client settings or credentials. "
                   "No host starts. PATH is not proof of version, authorization, or project readers."),
    }
    binary = _interpreter()
    if binary:
        result["installed_cli_argv"] = _isolated_argv(binary, result["cli_argv"][1:])
    if agent is None:
        if len(matches_on_path) > 1:
            message = "More than one host is on PATH. Choose the agent you actually use with --agent."
        elif all(present is None for present in observed.values()):
            message = "PATH detection is disabled. Choose the agent you actually use with --agent."
        else:
            message = "No supported agent found on PATH. Use the CLI, or explicitly select a known host."
        return {**result, "decision": "choose_agent", "message": message}
    if agent == "antigravity":
        result["host_qualification"] = "not_verified"
        result["notice"] += (
            " Antigravity and Codex share one project skill copy; removing it affects both."
            " Antigravity may load the skill automatically; activation grants no permission."
        )
    if agent == "opencode" and args.readers == "none":
        return {**result, "decision": "reader_conflict", "exit_code": 2,
                "message": "OpenCode cannot be the selected skill host when declaring no OpenCode readers."}

    reason = None
    if args.readers == "unknown":
        reason = "Verify who can read this checkout before planning project skills."
    elif args.readers == "v1":
        reason = "An OpenCode v1 reader can ignore explicit-only metadata. Do not install project skills."

    if reason is None:
        windows = info.get("path_probe", {}).get("mode") == "disabled_on_windows"
        no_readers = windows and args.readers == "none"
        major = "2" if args.readers == "v2" else None
        preview = _manage(argparse.Namespace(
            install_action="enable", project=args.project, agent=agent, extension=args.extension,
            apply=False, show_content=True, plan_digest=True, no_opencode_readers=no_readers,
            opencode_major=major,
        ))
        pin = preview.get("plan_sha256")
        if pin is not None:
            preview_argv = ["agent-extensions", "enable", args.extension, "--agent", agent,
                            "--show-content", "--plan-digest"]
            if major:
                preview_argv.extend(("--opencode-major", major))
            elif no_readers:
                preview_argv.append("--no-opencode-readers")
            return {**result, "decision": "review_skill_preview", "skill_preview": {
                "argv": preview_argv, "plan_sha256": pin, "files": preview["files"],
                "templates": preview["templates"],
                **({"installed_argv": _isolated_argv(binary, preview_argv[1:])} if binary else {}),
            }, "message": ("Review the generated contents and exact digest in the selected project. "
                            "This preview does not grant permission to apply it.")}
        reason = preview.get("requires_confirmation") or preview.get("error") or (
            "The installer did not return an eligible preview.")
        if "blocked" in preview:
            result["blocked"] = preview["blocked"]

    if agent == "opencode" and args.readers == "unknown":
        return {**result, "decision": "use_cli", "message": reason + (
            " The OpenCode MCP schema also depends on version; use the CLI until you know it.")}
    if agent == "antigravity":
        return {**result, "decision": "use_cli",
                "message": reason + " Antigravity MCP setup is not managed."}
    legacy = agent == "opencode" and args.readers == "v1"
    mcp = _connect(argparse.Namespace(agent=agent, opencode_v1=legacy))
    if mcp.get("exit_code") == 2:
        return {**result, "decision": "use_cli", "message": reason + " " + mcp["error"]}
    return {**result, "decision": "review_manual_mcp", "message": reason, "mcp_preview": {
        "format": "toml" if agent == "codex" else "json",
        "target": mcp["path"], "snippet": mcp["snippet"],
        "notice": ("Use this preview only with a verified OpenCode v1 target. "
                   if legacy else "") + mcp["notice"],
    }}


def _emit_setup_plan(args, result, code):
    if args.format == "json":
        print(json.dumps(result, allow_nan=False))
    else:
        print(result.get("message") or result.get("error"))
        if "notice" in result:
            print(result["notice"])
            print("Host detection: " + ", ".join(
                f"{name}={'unknown' if seen is None else 'on PATH' if seen else 'not on PATH'}"
                for name, seen in result["agents_on_path"].items()
            ))
            if "blocked" in result:
                print("Blocked managed paths: " + ", ".join(result["blocked"]))
            if preview := result.get("skill_preview"):
                installed = preview.get("installed_argv")
                if installed and (command := _setup_shell(installed)):
                    print("From the selected project root: " + command)
                elif installed:
                    print("Use skill_preview.installed_argv from --format json or activate the "
                          "trusted environment; no shell command was rendered.")
                else:
                    print("With the trusted environment activated, from the project root: "
                          + " ".join(preview["argv"]))
                print("Plan SHA-256: " + preview["plan_sha256"])
                for item in preview["files"]:
                    print(f"{item['action']}: {item['path']}")
                for path, contents in preview["templates"].items():
                    print(f"\nGenerated {path}:\n{contents}")
            if mcp := result.get("mcp_preview"):
                print(f"\nManual {mcp['format'].upper()} preview for {mcp['target']}:\n")
                print(mcp["snippet"].rstrip())
                print(mcp["notice"])
            installed_help = result.get("installed_cli_argv")
            if installed_help and (command := _setup_shell(installed_help)):
                print("Direct CLI help: " + command)
            elif installed_help:
                print("Use installed_cli_argv from --format json for CLI help; "
                      "no shell command was rendered.")
            else:
                print("Direct CLI help (activate the trusted environment): "
                      + " ".join(result["cli_argv"]))
    return code


def register(subparsers) -> None:
    """Install project-scope commands into the main argparse CLI."""
    options = [*HOSTS, "all"]
    for verb, summary in (
        ("doctor", "Report agent binaries, local dependencies and project skill files"),
        ("init", "Preview project Agent Skills (all extensions by default)"),
        ("enable", "Preview a single project skill"),
        ("repair", "Restore a missing or outdated project skill"),
        ("uninstall", "Remove only unmodified managed project skills"),
    ):
        parser = subparsers.add_parser(verb, help=summary, description=summary)
        parser.add_argument("--project", default=".", metavar="PATH",
                            help="Existing project directory with an ordinary local path")
        parser.add_argument("--agent", choices=options, help="Defaults to all for preview")
        if verb == "enable":
            parser.add_argument("extension", choices=EXTENSIONS)
        else:
            parser.add_argument("--extension", choices=EXTENSIONS, required=verb == "repair")
        if verb == "doctor":
            parser.set_defaults(apply=False)
        else:
            readers = parser.add_mutually_exclusive_group()
            readers.add_argument("--opencode-major", metavar="MAJOR",
                                 help="User-confirmed OpenCode major for project skills (v2 only)")
            readers.add_argument("--no-opencode-readers", action="store_true",
                                 help="Windows: declare that no OpenCode "
                                      "client will read this project")
            parser.add_argument("--show-content", action="store_true",
                                help="Include generated text in the plan (not existing contents)")
            parser.add_argument("--apply", action="store_true",
                                help="Apply the plan (requires an explicit --agent)")
            parser.add_argument("--plan-digest", action="store_true",
                                help="Fingerprint the unblocked preview's project, scope and planned file bytes.")
            parser.add_argument("--expect-plan", metavar="SHA256",
                                help="Require the reviewed preview digest before writing (with --apply).")
        parser.set_defaults(handler=_manage, install_action=verb)

    connect = subparsers.add_parser("connect", help="Print a local MCP configuration snippet only")
    connect.add_argument("--agent", choices=_MCP_HOSTS, required=True)
    connect.add_argument("--opencode-v1", action="store_true", help="Legacy OpenCode MCP schema")
    connect.set_defaults(handler=_connect)

    setup = subparsers.add_parser("setup-plan", help="Guide agent setup without writing or launching clients")
    setup.add_argument("extension", choices=EXTENSIONS)
    setup.add_argument("--project", default=".", metavar="PATH", help="Existing local project directory")
    setup.add_argument("--agent", choices=list(HOSTS),
                       help="Select the intended client")
    setup.add_argument("--readers", choices=("unknown", "none", "v1", "v2"), default="unknown",
                       help=("Owner-reviewed OpenCode readers: none, v1 present, all v2, or unknown. "
                             "This is never inferred from PATH."))
    setup.add_argument("--format", choices=("json", "text"), default="json")
    setup.set_defaults(handler=_setup_plan, _ae_emit_result=_emit_setup_plan)
