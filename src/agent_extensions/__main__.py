"""Terminal and stdio entry points. Only package-owned modules can register commands."""

import argparse
import json
import os
import sys
from contextlib import suppress
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path

from . import __version__
from ._paths import has_network_path_prefix, valid_windows_spelling, windows_path_ok

_MODULES = ("installer", "perception", "runtime", "memory", "evidence", "briefing", "skill_inspect", "host_goal")


def _error(message: str, command: str = "") -> int:
    # Invalid inputs can contain objectives, private paths or credentials.
    # Do not echo argv, environment variables or raw OS / parser exceptions.
    help_command = f"{command} --help" if command else "agent-extensions --help"
    print(json.dumps({"error": message, "help": help_command, "exit_code": 2}), file=sys.stderr)
    return 2


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs["allow_abbrev"] = False
        super().__init__(*args, **kwargs)

    def error(self, message):
        self.exit(_error("Invalid arguments.", self.prog))


def _state_dir(value: str | None) -> Path:
    if value is None:
        value = os.environ.get("AGENT_EXTENSIONS_STATE_DIR")
    if value is None:
        value = "~/.agent-extensions"
    # Validate the original spelling before pathlib can collapse mixed UNC or
    # device prefixes. Expand the home text before the local ancestor walk so
    # an unsafe home expansion never becomes a filesystem lookup.
    if (not value.strip() or "\x00" in value or has_network_path_prefix(value)
            or (os.name == "nt" and not valid_windows_spelling(value))):
        raise ValueError("Invalid state directory")
    expanded = os.path.expanduser(value)
    if expanded.startswith("~") or not windows_path_ok(expanded):
        raise ValueError("Invalid state directory")
    return Path(expanded)


def build_parser() -> argparse.ArgumentParser:
    parser = Parser(
        prog="agent-extensions",
        description="Local tools for coding agents. Run COMMAND --help for details.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--state-dir",
        metavar="PATH",
        help="State location (default: AGENT_EXTENSIONS_STATE_DIR or ~/.agent-extensions).",
    )
    commands = parser.add_subparsers(dest="_ae_command", required=True, metavar="COMMAND")
    modules = {}
    probe = None
    for name in _MODULES:
        qualified = f"agent_extensions.{name}"
        if find_spec(qualified) is None:
            continue
        # A missing extension is fine. A broken dependency inside one isn't.
        module = import_module(qualified)
        before = set(commands.choices)
        module.register(commands)
        modules[name] = sorted(set(commands.choices) - before)
        if name == "installer":
            probe = getattr(module, "capabilities", None)

    def capabilities(args):
        if getattr(args, "extensions", False):
            from ._extension_catalog import catalog

            return catalog(commands.choices)
        result = {
            "name": "agent-extensions",
            "version": __version__,
            "commands": sorted(commands.choices),
            "modules": modules,
        }
        if probe is not None:
            report = probe()
            # Deliberately omit paths, environments, config contents and identities.
            unknown = report.get("path_probe") == {"mode": "disabled_on_windows", "status": "unknown"}
            if unknown:
                result["path_probe"] = {"mode": "disabled_on_windows", "status": "unknown"}
            result["agents_on_path"] = {
                agent: None if unknown else report["agents"][agent]["on_path"] is True
                for agent in ("claude-code", "codex", "opencode")
                if agent in report["agents"]
            }
            result["dependencies_on_path"] = {
                tool: None if unknown else report["dependencies"][tool] is True
                for tool in ("ffmpeg", "ffprobe", "git")
                if tool in report["dependencies"]
            }
        return result

    discovery = commands.add_parser("capabilities", help="List available commands without running them.")
    discovery.add_argument("--extensions", action="store_true", help="List extension metadata without probing hosts.")
    discovery.set_defaults(handler=capabilities)
    mcp = commands.add_parser("mcp", help="Serve read-only local tools on stdio.")
    mcp.add_argument("--verify-root", metavar="ABSOLUTE_DIRECTORY",
                     help="Opt in at startup to a hash-only manifest in one trusted local folder.")
    mcp.add_argument("--verify-manifest-sha256", metavar="DIGEST",
                     help="Reviewed SHA-256 of manifest.json; required with --verify-root.")
    mcp.set_defaults(handler=capabilities, mcp_stdio=True)
    return parser


def _dispatch(argv) -> int:
    args = build_parser().parse_args(argv)
    if not hasattr(args, "command"):
        args.command = args._ae_command
    help_command = f"agent-extensions {args._ae_command}"
    benchmark_preview = args._ae_command == "benchmark-run" and args.preview
    if not benchmark_preview and args._ae_command not in ("mcp", "capabilities", "inspect-skill", "setup-plan", "host-goal"):
        try:
            args.state_dir = _state_dir(args.state_dir)
        except (ValueError, OSError, RuntimeError):
            return _error("Invalid state directory. Check --state-dir or AGENT_EXTENSIONS_STATE_DIR.")
    verification = None
    if args._ae_command == "mcp" and (
        args.verify_root is not None or args.verify_manifest_sha256 is not None
    ):
        if args.verify_root is None or args.verify_manifest_sha256 is None:
            return _error("Specify both pinned verification options.", help_command)
        try:
            from ._mcp_verification import freeze

            verification = freeze(args.verify_root, args.verify_manifest_sha256)
        except (ImportError, ValueError, OSError, RuntimeError):
            return _error("Pinned verification not started. Check the local folder and reviewed manifest.",
                          help_command)
    try:
        result = args.handler(args)
        if not isinstance(result, dict):
            return _error("Invalid command result.", help_command)
        code = result.get("exit_code", 0)
        # A handler can finish its own interruption cleanup and report it
        # explicitly, rather than raising KeyboardInterrupt into the dispatcher.
        if type(code) is not int or code not in (0, 1, 2, 130):
            return _error("Invalid command exit code.", help_command)
        if getattr(args, "mcp_stdio", False):
            from .mcp import serve

            return serve(sys.stdin.buffer, sys.stdout.buffer, result,
                         verification=verification)
        if emit_result := getattr(args, "_ae_emit_result", None):
            return emit_result(args, result, code)
        print(json.dumps(result, allow_nan=False))
        return code
    except BrokenPipeError:
        return 1
    except (ValueError, OSError):
        return _error("Command failed. Check inputs, access permissions and dependencies.", help_command)


def main(argv=None) -> int:
    try:
        try:
            return _dispatch(argv)
        finally:
            # Includes argparse's --help/--version SystemExit paths. At interpreter
            # shutdown it is too late to handle a buffered write to a closed pipe.
            sys.stdout.flush()
    except KeyboardInterrupt:
        # A foreground interrupt is not evidence of a pause or a rollback.
        return 130
    except BrokenPipeError:
        if sys.stdout is sys.__stdout__:
            # Never close a caller's replacement stream. Closing the real one
            # avoids Python's second flush and its unrelated shutdown status 120.
            with suppress(BrokenPipeError):
                sys.stdout.close()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
