"""CLI contract, feature isolation and privacy tests."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agent_extensions import __main__ as cli
from agent_extensions import __version__


class CommandTests(unittest.TestCase):
    def invoke(self, *argv):
        output = io.StringIO()
        errors = io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            try:
                code = cli.main(list(argv))
            except SystemExit as error:
                code = error.code
        return code, output.getvalue(), errors.getvalue()

    def fake(self, handler, probe=None):
        def register(commands):
            parser = commands.add_parser("example")
            parser.add_argument("--command")
            parser.set_defaults(handler=handler)

        fake = SimpleNamespace(register=register, capabilities=probe)
        self.enterContext(patch.object(cli, "_MODULES", ("installer",)))
        self.enterContext(patch.object(cli, "find_spec", return_value=True))
        self.enterContext(patch.object(cli, "import_module", return_value=fake))

    def test_cli_works_from_clean_project_without_creating_state(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "private"
            env = {
                **os.environ,
                "PYTHONPATH": str(root / "src"),
                "AGENT_EXTENSIONS_STATE_DIR": str(state),
            }
            for mode in ("--help", "--version", "capabilities"):
                result = subprocess.run(
                    [sys.executable, "-B", "-m", "agent_extensions", mode],
                    capture_output=True,
                    cwd=directory,
                    env=env,
                    timeout=15,
                    check=True,
                )
                self.assertNotIn(bytes(state), result.stdout)
                self.assertFalse(state.exists())
                if mode == "capabilities":
                    data = json.loads(result.stdout)
                    self.assertEqual(data["version"], __version__)
                    self.assertIn("mcp", data["commands"])
                    self.assertEqual(len(set(data["commands"])), len(data["commands"]))

    def test_interrupt_before_or_during_dispatch_is_not_a_task_result(self):
        def interrupt(_args):
            raise KeyboardInterrupt("private task")

        self.fake(interrupt)
        self.assertEqual(self.invoke("example"), (130, "", ""))
        with patch.object(cli, "build_parser", side_effect=KeyboardInterrupt):
            self.assertEqual(self.invoke("example"), (130, "", ""))

    def test_disconnected_caller_keeps_ownership_of_its_stream(self):
        class Disconnected(io.StringIO):
            def flush(self):
                raise BrokenPipeError

        output = Disconnected()
        with redirect_stdout(output):
            self.assertEqual(cli.main(["capabilities"]), 1)
        self.assertFalse(output.closed)

    @unittest.skipUnless(os.name == "posix", "POSIX broken-pipe exit status")
    def test_closed_output_pipe_is_quiet_even_for_buffered_responses(self):
        env = {**os.environ, "PYTHONPATH": str(Path(cli.__file__).resolve().parents[1])}
        for mode in ("capabilities", "--help", "--version", "mcp"):
            with self.subTest(mode=mode):
                reader, writer = os.pipe()
                os.close(reader)  # No race: the consumer has left before process start.
                with os.fdopen(writer, "wb") as sink:
                    result = subprocess.run(
                        [sys.executable, "-P", "-B", "-m", "agent_extensions", mode],
                        env=env, stdout=sink, stderr=subprocess.PIPE, timeout=15,
                        input=b'{"jsonrpc":"2.0","id":7,"method":"ping"}\n',
                    )
                self.assertEqual((result.returncode, result.stderr), (1, b""))

    def test_defaults_and_user_overrides(self):
        self.fake(lambda args: {"location": str(args.state_dir)})
        with patch.dict(os.environ):
            os.environ.pop("AGENT_EXTENSIONS_STATE_DIR", None)
            self.assertEqual(
                Path(json.loads(self.invoke("example")[1])["location"]),
                Path.home() / ".agent-extensions",
            )
            os.environ["AGENT_EXTENSIONS_STATE_DIR"] = "env-dir"
            self.assertEqual(json.loads(self.invoke("example")[1]), {"location": "env-dir"})
            invocation = self.invoke("--state-dir", "cli-dir", "example")
            self.assertEqual(json.loads(invocation[1]), {"location": "cli-dir"})
            self.assertEqual(self.invoke("--state-dir", "", "example")[0], 2)

    def test_registered_handlers_may_use_command_as_a_parameter(self):
        self.fake(lambda args: {"value": args.command, "is_path": isinstance(args.state_dir, Path)})
        code, out, err = self.invoke("example", "--command", "value")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), {"value": "value", "is_path": True})

    def test_module_registration_is_repeatable_and_does_not_swallow_import_failures(self):
        self.fake(lambda args: {})
        self.assertEqual(self.invoke("capabilities"), self.invoke("capabilities"))
        with patch.object(cli, "import_module", side_effect=ModuleNotFoundError("broken dependency")):
            with self.assertRaisesRegex(ModuleNotFoundError, "broken dependency"):
                cli.build_parser()

    def test_discovery_whitelists_non_sensitive_fields(self):
        fake_report = {
            "agents": {"codex": {"on_path": True, "binary": "/secret"}, "secret": {"on_path": True}},
            "dependencies": {"ffmpeg": False, "secret": "/secret"},
            "environment": "secret",
        }
        self.fake(lambda args: {}, probe=lambda: fake_report)
        code, out, err = self.invoke("capabilities")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertEqual(data["agents_on_path"], {"codex": True})
        self.assertEqual(data["dependencies_on_path"], {"ffmpeg": False})
        self.assertEqual(data["modules"], {"installer": ["example"]})
        self.assertNotIn("secret", out)

    def test_only_valid_exit_codes_are_propagated(self):
        self.fake(lambda args: result)
        for code in (0, 1, 2):
            result = {"exit_code": code}
            observed, out, err = self.invoke("example")
            self.assertEqual((observed, json.loads(out), err), (code, result, ""))
        for result in (None, True, {"exit_code": 42}, {"exit_code": False}, {"exit_code": "1"}):
            observed, out, err = self.invoke("example")
            self.assertEqual((observed, out, json.loads(err)["exit_code"]), (2, "", 2))

    def test_redacts_input_and_exception_details(self):
        def fail(args):
            raise exception("sensitive")

        self.fake(fail)
        for exception in (ValueError, PermissionError):
            for argv in (("example",), ("example", "--sensitive"), ("sensitive",)):
                code, out, err = self.invoke(*argv)
                self.assertEqual((code, out, json.loads(err)["exit_code"]), (2, "", 2))
                self.assertNotIn("sensitive", err)
