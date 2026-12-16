from contextlib import redirect_stdout
from io import StringIO
import json
import importlib.util
import sys
import os
import shutil
from pathlib import Path
from functools import partial
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent_extensions.evidence import _sql_suite as suite
from agent_extensions.__main__ import main
from agent_extensions.evidence.native_benchmark import _setup_git, benchmark_history, run_benchmark


class GraderTests(unittest.TestCase):
    def test_reference_queries_work_on_every_fixture(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for case in suite.CASES:
                with self.subTest(case=case.name):
                    (root / "answer.json").write_text(json.dumps({"query": case.expected}))
                    self.assertEqual(suite.grade(case, root), ("pass", "all_datasets_matched"))

    def test_wrong_answer_and_unauthorized_statement_fail(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for query, reason in (
                ("SELECT 1", "wrong_result"),
                ("DROP TABLE orders", "query_rejected_or_exceeded_limit"),
                ("SELECT load_extension('invalid')", "query_rejected_or_exceeded_limit"),
                ("SELECT * FROM sqlite_master", "query_rejected_or_exceeded_limit"),
                ("ATTACH DATABASE ':memory:' AS other", "query_rejected_or_exceeded_limit"),
                ("SELECT 1; SELECT 2", "query_rejected_or_exceeded_limit"),
            ):
                with self.subTest(query=query):
                    (root / "answer.json").write_text(json.dumps({"query": query}))
                    self.assertEqual(suite.grade(suite.CASES[0], root), ("fail", reason))

    def test_missing_answer_does_not_pass(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(suite.grade(suite.CASES[0], Path(tmp)),
                             ("fail", "missing_or_invalid_answer"))

    @unittest.skipUnless(os.name == "posix", "requires POSIX links")
    def test_agent_output_link_not_followed(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "target"
            target.write_text(json.dumps({"query": suite.CASES[0].expected}))
            (root / "answer.json").symlink_to(target)
            self.assertEqual(suite.grade(suite.CASES[0], root),
                             ("fail", "missing_or_invalid_answer"))


class EntryPointTests(unittest.TestCase):
    def test_cli_refuses_without_native_opt_in_and_does_not_create_state(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "history"
            args = ["benchmark-run", "--history", str(target), "--run", "new",
                    "--model", "model-a", "--model-version", "version-a", "--reasoning", "low"]
            stdout = StringIO()
            with redirect_stdout(stdout):
                self.assertEqual(main(args), 2)
            self.assertIn("--allow-native", json.loads(stdout.getvalue())["error"])
            self.assertFalse(target.exists())

    @unittest.skipUnless(sys.platform == "linux", "native benchmark requires Linux")
    def test_rejects_forged_relative_path_git_without_launch(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            fake = p / "git"
            sentinel = p / "ran"
            fake.write_text(f"#!{sys.executable}\nfrom pathlib import Path\n"
                            f"Path({str(sentinel)!r}).touch()\n", encoding="utf-8")
            fake.chmod(0o700)
            target = p / "history"
            args = ["benchmark-run", "--history", str(target), "--run", "new",
                    "--model", "model-a", "--model-version", "version-a", "--reasoning", "low",
                    "--allow-native"]
            previous = Path.cwd()
            try:
                os.chdir(p)
                with patch.dict(os.environ, {"PATH": "."}):
                    for extra in ([], ["--git-exec", "git"]):
                        stdout = StringIO()
                        with redirect_stdout(stdout):
                            self.assertEqual(main([*args, *extra]), 2)
                        self.assertIn("--git-exec", json.loads(stdout.getvalue())["error"])
            finally:
                os.chdir(previous)
            self.assertFalse(sentinel.exists())
            self.assertFalse(target.exists())

    @unittest.skipUnless(sys.platform == "linux", "native benchmark requires Linux")
    def test_explicit_git_initialization_has_minimal_environment(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            fake = p / "fixture-git"
            fake.write_text(f"""#!{sys.executable}
import os
import sys
from pathlib import Path
assert sys.argv[1:] == ["init", "-q", "--template="]
assert os.environ["GIT_CONFIG_NOSYSTEM"] == "1"
assert os.environ["GIT_CONFIG_GLOBAL"] == os.devnull
assert os.environ["GIT_TERMINAL_PROMPT"] == "0"
assert os.environ["PATH"] == os.defpath
assert "AE_TEST_BENCH_SECRET" not in os.environ
assert "OPENAI_API_KEY" not in os.environ
assert "GIT_SSH_COMMAND" not in os.environ
Path("git-fixture-ran").write_text("yes")
""", encoding="utf-8")
            fake.chmod(0o700)
            with patch.dict(os.environ, {"AE_TEST_BENCH_SECRET": "synthetic-canary",
                                         "OPENAI_API_KEY": "synthetic-placeholder",
                                         "GIT_SSH_COMMAND": "synthetic-caller-value", "PATH": "."}):
                _setup_git(fake, p)
            self.assertEqual((p / "git-fixture-ran").read_text(), "yes")


@unittest.skipUnless(sys.platform == "linux" and shutil.which("git"), "requires Linux and Git")
class BenchmarkTests(unittest.TestCase):
    def invoke(self, path, run, turn, hour=0, profile="a" * 64):
        clock = SimpleNamespace(now=lambda _: SimpleNamespace(
            strftime=lambda __: f"2040-01-01T{hour:02d}:00:00Z"))
        with patch("agent_extensions.evidence.native_benchmark.datetime", clock):
            return run_benchmark(path, run, "model-a", "version-a", "low", 1, 20,
                                 allow_native=True, git_exec=Path(shutil.which("git")).resolve(),
                                 profile_sha256=profile, turn=turn)

    def test_fixture_runs_six_independent_trials_and_checks_regression(self):
        workspaces = []

        def fixture(pass_trials):
            def run(**kw):
                workspace = kw["cwd"]
                workspaces.append(workspace)
                self.assertEqual(kw["session_id"], None)
                self.assertEqual(kw["model"], "model-a")
                self.assertTrue((workspace / ".git").is_dir())
                self.assertTrue((workspace / "sample.sql").is_file())
                c = next(c for c in suite.CASES if c.prompt == kw["prompt"])
                q = c.expected if pass_trials else "SELECT 2"
                (workspace / "answer.json").write_text(json.dumps({"query": q}))
                return SimpleNamespace(outcome="completed", returncode=0, usage={"input_tokens": 100})
            return run

        with TemporaryDirectory() as tmp:
            history = Path(tmp) / "history"
            good = self.invoke(history, "baseline", fixture(True))
            bad = self.invoke(history, "current", fixture(False), hour=1)
            self.assertEqual(len(set(workspaces)), 12)
            self.assertTrue(all(not x.exists() for x in workspaces))
            self.assertEqual(good["counts"], {"pass": 6})
            self.assertEqual(bad["counts"], {"fail": 6})
            self.assertEqual(bad["report"]["kind"], "fixture")
            self.assertEqual(bad["comparison"]["verdict"], "matched_descriptive")
            self.assertEqual(bad["comparison"]["pass_count_delta"], -6)
            self.assertNotIn("p_two_sided", bad["comparison"])
            self.assertEqual(bad["comparison"]["cause"], "unknown")
            self.assertEqual(benchmark_history(history, "baseline", "current")["exit_code"], 0)
            self.assertEqual(len(benchmark_history(history)["history"]), 2)
            with self.assertRaisesRegex(ValueError, "already exists"):
                self.invoke(history, "current", fixture(False), hour=1)

    def test_legacy_sql_report_remains_descriptive_without_relabeled_trials(self):
        from copy import deepcopy
        from agent_extensions.evidence.detection import compare

        def fixture(**kw):
            case = next(c for c in suite.CASES if c.prompt == kw["prompt"])
            (kw["cwd"] / "answer.json").write_text(json.dumps({"query": case.expected}))
            return SimpleNamespace(outcome="completed", returncode=0, usage=None)

        with TemporaryDirectory() as tmp:
            result = self.invoke(Path(tmp) / "h", "old", fixture)
            legacy = result["report"]
            self.assertEqual(legacy["suite_sha256"], suite.LEGACY_SUITE_SHA256)
            baseline = deepcopy(legacy)
            current = deepcopy(legacy)
            current["run"], current["recorded_at"] = "new", "2040-01-01T01:00:00Z"
            for case in current["cases"]:
                case["trials"][0]["status"] = "fail"
            frozen = deepcopy(current)
            with patch("agent_extensions.evidence.detection.suite_identity", return_value="b" * 64):
                # Even after a future suite revision, original stored reports remain descriptive.
                desc = compare(baseline, current)
                self.assertEqual(desc["pass_count_delta"], -6)
                self.assertEqual(desc["verdict"], "matched_descriptive")
                self.assertNotIn("p_two_sided", desc)
            self.assertEqual(current, frozen)

    def test_unknown_profile_prevents_comparison_and_limit_is_not_a_wrong_answer(self):
        def fixture(**_):
            return SimpleNamespace(outcome="timeout", returncode=None, usage=None)
        with TemporaryDirectory() as tmp:
            history = Path(tmp) / "history"
            a = self.invoke(history, "one", fixture, profile=None)
            b = self.invoke(history, "two", fixture, hour=1, profile=None)
            self.assertEqual(a["counts"], {"limited": 6})
            self.assertNotIn("comparison", b)
            diff = benchmark_history(history, "one", "two")
            self.assertEqual(diff["verdict"], "incomparable")
            self.assertIn("environment_sha256", diff["mismatches"])

    @unittest.skipUnless(importlib.util.find_spec("agent_extensions.runtime._native_turn"),
                         "run on combined branch with native adapter installed")
    def test_installed_command_routes_to_a_real_fixture_subprocess(self):
        from agent_extensions.runtime._native_turn import run_turn

        with TemporaryDirectory() as tmp:
            history = Path(tmp) / "history"
            fake = Path(tmp) / "codex-fixture"
            answer_for_prompt = {c.prompt: c.expected for c in suite.CASES}
            fake.write_text(f"""#!{sys.executable}
import json
import sys
from pathlib import Path
assert sys.argv[-1] == "-" and "resume" not in sys.argv
assert sys.argv[sys.argv.index("--model") + 1] == "fixture-model"
assert sys.argv[sys.argv.index("--sandbox") + 1] == "workspace-write"
assert "--ignore-user-config" in sys.argv
assert Path("sample.sql").is_file()
query = {answer_for_prompt!r}[sys.stdin.read()]
Path("answer.json").write_text(json.dumps({{"query": query}}))
print(json.dumps({{"type": "thread.started", "thread_id": "01234567-0123-0123-0123-0123456789ab"}}))
print(json.dumps({{"type": "turn.completed", "usage": {{"input_tokens": 100, "output_tokens": 7}}}}))
""")
            fake.chmod(0o700)
            def fixture_turn(**kwargs):
                kwargs["executable"] = fake
                return run_turn(**kwargs)
            argv = ["benchmark-run", "--allow-native", "--git-exec",
                    str(Path(shutil.which("git")).resolve()), "--history", str(history), "--run",
                    "process-fixture", "--model", "fixture-model", "--model-version", "fixture-1",
                    "--reasoning", "low"]
            stdout = StringIO()
            with patch("agent_extensions.evidence.run_benchmark", partial(run_benchmark, turn=fixture_turn)), \
                    patch("agent_extensions.runtime._native_turn._SYSTEM_CODEX_ROOT",
                          Path(tmp) / "fixture-system-config", create=True), \
                    patch.dict(os.environ, {"CODEX_HOME": str(Path(tmp) / "fixture-home")}), \
                    redirect_stdout(stdout):
                self.assertEqual(main(argv), 0, stdout.getvalue())
            result = json.loads(stdout.getvalue())
            self.assertEqual(result["report"]["kind"], "fixture")
            self.assertEqual(result["counts"], {"pass": 6})
            self.assertEqual(result["trials"][0]["usage"]["output_tokens"], 7)

    def test_native_failure_stops_and_does_not_become_a_failed_answer(self):
        with TemporaryDirectory() as tmp:
            def fixture(**_):
                return SimpleNamespace(outcome="failed", returncode=7, usage=None)
            r = self.invoke(Path(tmp) / "h", "failed-native", fixture)
            self.assertEqual(r["counts"], {"unknown": 6})
            self.assertEqual(len(r["trials"]), 1)
            self.assertEqual(r["exit_code"], 2)
