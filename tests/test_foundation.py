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
from unittest.mock import Mock, call, patch

from agent_extensions import __main__ as cli
from agent_extensions import __version__, _paths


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

    def test_raw_share_and_device_state_dir_is_rejected_before_io(self):
        handler = Mock(side_effect=AssertionError("handler must not run"))
        self.fake(handler)
        expansion = Mock(side_effect=AssertionError("unexpected home expansion"))
        env = {}
        platform = SimpleNamespace(name="nt", environ=env, path=SimpleNamespace(expanduser=expansion))
        filesystem = SimpleNamespace(
            name="nt", fsdecode=os.fsdecode,
            lstat=Mock(side_effect=AssertionError("unexpected stat")),
            getcwd=Mock(side_effect=AssertionError("unexpected cwd")),
        )
        with patch.object(cli, "os", platform), patch.object(_paths, "os", filesystem), \
                patch.object(cli, "Path", side_effect=AssertionError("unexpected path coercion")):
            for value in ("//demo.invalid/share", r"\\demo.invalid\share", "/\\demo.invalid/share",
                          r"\/demo.invalid/share", r"\\?\C:\state", r"\\.\NUL",
                          "C:state", r"\state", "NUL.txt", "state:stream", "state."):
                for argv in (("--state-dir", value, "example"), ("example",)):
                    with self.subTest(value=value, argv=argv):
                        env["AGENT_EXTENSIONS_STATE_DIR"] = value
                        code, out, err = self.invoke(*argv)
                        self.assertEqual((code, out), (2, ""))
                        self.assertEqual(json.loads(err), {
                            "error": "Invalid state directory. Check --state-dir or AGENT_EXTENSIONS_STATE_DIR.",
                            "help": "agent-extensions --help",
                            "exit_code": 2,
                        })
                        self.assertNotIn(value, err)
        expansion.assert_not_called()
        filesystem.lstat.assert_not_called()
        filesystem.getcwd.assert_not_called()
        handler.assert_not_called()

    def test_expanded_home_is_checked_before_path_creation(self):
        handler = Mock(side_effect=AssertionError("handler must not run"))
        self.fake(handler)
        expansion = Mock(return_value=r"\\demo.invalid\profiles\state")
        platform = SimpleNamespace(
            name="nt", environ={}, path=SimpleNamespace(expanduser=expansion),
        )
        filesystem = SimpleNamespace(
            name="nt", fsdecode=os.fsdecode,
            lstat=Mock(side_effect=AssertionError("unexpected stat")),
            getcwd=Mock(side_effect=AssertionError("unexpected cwd")),
        )
        with patch.object(cli, "os", platform), patch.object(_paths, "os", filesystem), \
                patch.object(cli, "Path", side_effect=AssertionError("unexpected path coercion")):
            for argv in (("example",), ("--state-dir", "~/other-state", "example")):
                code, out, err = self.invoke(*argv)
                self.assertEqual((code, out, json.loads(err)["exit_code"]), (2, "", 2))
                self.assertNotIn("demo.invalid", err)
        self.assertEqual(expansion.call_args_list, [call("~/.agent-extensions"), call("~/other-state")])
        filesystem.lstat.assert_not_called()
        filesystem.getcwd.assert_not_called()
        handler.assert_not_called()

    def test_discovery_does_not_validate_or_open_a_state_path(self):
        self.fake(lambda _args: {})
        with patch.object(cli, "_state_dir", side_effect=AssertionError("unexpected state lookup")):
            self.assertEqual(self.invoke("--state-dir", "//demo.invalid/share", "capabilities")[0], 0)
            self.assertEqual(self.invoke("--state-dir", "//demo.invalid/share", "--help")[0], 0)

    @unittest.skipUnless(os.name == "posix", "POSIX filename rules")
    def test_state_dir_preserves_ordinary_posix_spelling(self):
        self.fake(lambda args: {"location": str(args.state_dir)})
        for value in ("../dir", "contains:colon", "aux.txt", "space dir", "ends-in-dot."):
            with self.subTest(value=value):
                code, out, err = self.invoke("--state-dir", value, "example")
                self.assertEqual((code, json.loads(out), err), (0, {"location": value}, ""))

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

    def test_extension_catalog_is_static_and_does_not_probe_installation(self):
        from agent_extensions import installer
        from agent_extensions._skill_templates import EXTENSIONS

        cli.build_parser()  # Warm fixed package and standard-library imports.
        prevented = AssertionError("catalog must not inspect or spawn a host")
        with (patch.object(installer, "capabilities", side_effect=prevented),
              patch.object(installer, "_windows_policy", side_effect=prevented),
              patch.object(installer.shutil, "which", side_effect=prevented),
              patch.object(cli, "_state_dir", side_effect=prevented),
              patch.object(os, "getcwd", side_effect=prevented),
              patch.object(subprocess, "Popen", side_effect=prevented)):
            code, out, err = self.invoke("--state-dir", "unused-private-state", "capabilities", "--extensions")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("unused-private-state", out)
        data = json.loads(out)
        self.assertEqual(set(data), {"schema", "version", "observation", "environment_probed", "extensions"})
        self.assertEqual(data["schema"], "agent-extensions.extension-catalog/v1")
        self.assertEqual(data["version"], __version__)
        self.assertEqual(data["observation"], "static_package_catalog")
        self.assertIs(data["environment_probed"], False)
        self.assertEqual([row["id"] for row in data["extensions"]], list(EXTENSIONS))
        route_by_argv = {}
        for row in data["extensions"]:
            self.assertEqual(set(row), {"id", "skill", "description", "registered_commands"})
            self.assertEqual(row["skill"], "ae-" + row["id"])
            self.assertEqual(row["description"], EXTENSIONS[row["id"]][0])
            self.assertTrue(row["registered_commands"])
            for command in row["registered_commands"]:
                argv = tuple(command["argv"])
                self.assertNotIn(argv, route_by_argv)
                route_by_argv[argv] = command
        self.assertEqual(route_by_argv["perception", "inspect"]["requires"], ["ffprobe"])
        self.assertEqual(route_by_argv["perception", "listen"]["requires"], ["ffmpeg", "ffprobe"])
        background = route_by_argv["runtime", "background", "start"]
        self.assertEqual(background["platforms"], ["linux"])
        self.assertEqual(background["activation"], "explicit_opt_in")
        self.assertEqual(background["noninteractive_required_options"], ["--receipt-id"])
        wait = route_by_argv["runtime", "background", "wait"]
        self.assertEqual(wait["requires"], ["existing_local_receipt"])
        self.assertEqual(wait["platforms"], ["linux"])
        self.assertEqual(wait["required_options"], ["--max-seconds"])
        self.assertEqual(route_by_argv["mcp",]["tool"], "ae_verify_pinned")
        self.assertEqual(route_by_argv["mcp",]["activation"], "explicit_opt_in")

    def test_extension_catalog_routes_and_options_match_the_registered_parser(self):
        code, stdout, err = self.invoke("capabilities", "--extensions")
        self.assertEqual((code, err), (0, ""))
        data = json.loads(stdout)
        parser = cli.build_parser()
        for row in data["extensions"]:
            for command in row["registered_commands"]:
                argv = command["argv"]
                with self.subTest(extension=row["id"], argv=argv):
                    output = io.StringIO()
                    with redirect_stdout(output), self.assertRaises(SystemExit) as caught:
                        parser.parse_args([*argv, "--help"])
                    self.assertEqual(caught.exception.code, 0)
                    self.assertIn("usage:", output.getvalue())
                    for field in ("required_options", "noninteractive_required_options"):
                        for option in command.get(field, []):
                            self.assertIn(option, output.getvalue())

    def test_extension_catalog_does_not_advertise_commands_missing_from_the_build(self):
        probe = Mock(side_effect=AssertionError("not an environment report"))
        self.fake(lambda _: {}, probe=probe)
        code, out, err = self.invoke("capabilities", "--extensions")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(json.loads(out)["extensions"]), 7)
        self.assertTrue(all(not row["registered_commands"] for row in json.loads(out)["extensions"]))
        probe.assert_not_called()

    def test_only_valid_exit_codes_are_propagated(self):
        self.fake(lambda args: result)
        for code in (0, 1, 2, 130):
            result = {"exit_code": code}
            observed, out, err = self.invoke("example")
            self.assertEqual((observed, json.loads(out), err), (code, result, ""))
        for result in (None, True, {"exit_code": 42}, {"exit_code": 131}, {"exit_code": False}, {"exit_code": "1"}):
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
