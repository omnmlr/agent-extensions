from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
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
    def test_preview_never_invokes_tools_or_creates_history(self):
        with TemporaryDirectory() as tmp, patch(
            "agent_extensions.evidence.run_benchmark",
            side_effect=AssertionError("benchmark runner called during preview"),
        ), patch(
            "agent_extensions.evidence.native_benchmark.subprocess.run",
            side_effect=AssertionError("subprocess called during preview"),
        ):
            root = Path(tmp)
            target = root / "history"
            args = ["benchmark-run", "--preview", "--history", str(target),
                    "--git-exec", str(root / "missing-git"),
                    "--codex-exec", str(root / "missing-codex")]
            for settings, sessions, each, families in (
                ([], 6, 30, {"sql": 6}),
                (["--plan", "lightweight"], 3, 30, {"sql": 1, "configuration": 1, "contract": 1}),
                (["--plan", "standard"], 12, 60, {"sql": 4, "configuration": 4, "contract": 4}),
                (["--repetitions", "3", "--turn-seconds", "120"], 18, 120, {"sql": 18}),
            ):
                with self.subTest(settings=settings):
                    stdout = StringIO()
                    with redirect_stdout(stdout):
                        self.assertEqual(main([*args, *settings]), 0)
                    result = json.loads(stdout.getvalue())
                    self.assertEqual(result["fresh_sessions"], sessions)
                    self.assertEqual(result["turn_seconds"], each)
                    self.assertEqual(result["fresh_sessions_by_family"], families)
                    self.assertEqual(result["maximum_scheduled_turn_seconds"], sessions * each)
                    self.assertEqual(result["host_and_identity_checks"], "not_performed")
                    self.assertEqual(result["cost"], "unknown")
                    self.assertEqual(list(root.iterdir()), [])

    def test_preview_is_independent_of_dispatcher_state_resolution(self):
        with patch.dict(os.environ, {"AGENT_EXTENSIONS_STATE_DIR": "//not-a-host/share"}):
            preview = StringIO()
            with patch(
                "agent_extensions.__main__._state_dir",
                side_effect=AssertionError("dispatcher resolved state during preview"),
            ), redirect_stdout(preview):
                self.assertEqual(main(["benchmark-run", "--preview"]), 0)
            self.assertEqual(json.loads(preview.getvalue())["fresh_sessions"], 6)
            native = StringIO()
            with redirect_stderr(native):
                self.assertEqual(main(["benchmark-run", "--allow-native"]), 2)
            self.assertIn("Invalid state directory", json.loads(native.getvalue())["error"])

    def test_preview_rejects_invalid_limits_without_native_setup(self):
        for extra, expected in (
            (["--plan", "standard", "--repetitions", "2"], "fixed limits"),
            (["--repetitions", "0"], "repetitions"),
            (["--turn-seconds", "121"], "turn seconds"),
        ):
            with self.subTest(extra=extra):
                stdout = StringIO()
                with redirect_stdout(stdout):
                    self.assertEqual(main(["benchmark-run", "--preview", *extra]), 2)
                self.assertIn(expected, json.loads(stdout.getvalue())["error"])

    def test_preview_and_native_opt_in_cannot_be_combined(self):
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            main(["benchmark-run", "--preview", "--allow-native"])
        self.assertEqual(error.exception.code, 2)

    def test_native_execution_still_requires_an_explicit_destination_and_identity(self):
        with patch(
            "agent_extensions.evidence.run_benchmark",
            side_effect=AssertionError("benchmark runner called with omitted settings"),
        ), redirect_stdout(StringIO()) as stdout:
            self.assertEqual(main(["benchmark-run", "--allow-native"]), 2)
        result = json.loads(stdout.getvalue())["error"]
        for flag in ("--history", "--run", "--model", "--model-version", "--reasoning"):
            self.assertIn(flag, result)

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

    def test_history_inspector_recommends_a_matching_complete_older_run_and_explains_rest(self):
        def fixture(**kw):
            case = next(c for c in suite.CASES if c.prompt == kw["prompt"])
            (kw["cwd"] / "answer.json").write_text(json.dumps({"query": case.expected}))
            return SimpleNamespace(outcome="completed", returncode=0, usage=None)

        with TemporaryDirectory() as tmp:
            history = Path(tmp) / "history"
            result = self.invoke(history, "candidate", fixture, hour=6)["report"]
            def put(name, hour, change=None):
                report = deepcopy(result)
                report["run"] = name
                report["recorded_at"] = f"2040-01-01T{hour}:00:00Z"
                if change is not None:
                    change(report)
                directory = history / name
                directory.mkdir(mode=0o700)
                (directory / "report.json").write_text(json.dumps(report), encoding="utf-8")

            put("original", "01")
            put("newest-match", "02")
            put("different-reasoning", "03", lambda r: r["settings"].update(reasoning="high"))
            put("unknown-model", "03", lambda r: r["settings"].update(model_version="unknown"))
            put("incomplete", "04", lambda r: r["cases"][0]["trials"][0].update(status="limited"))
            put("different-suite", "05", lambda r: r.update(suite_sha256="b"*64))
            put("same-second", "06")
            put("future", "07")
            put("malformed-time", "99")
            before = {p.relative_to(history): p.read_bytes() for p in history.rglob("*.json")}
            stdout = StringIO()
            with redirect_stdout(stdout):
                self.assertEqual(main(["benchmark-history", "--history", str(history), "--for-run", "candidate"]), 0)
            result = json.loads(stdout.getvalue())
            self.assertEqual(result["recommended_baseline_in_scan"], "newest-match")
            self.assertEqual([c["run"] for c in result["eligible_baselines"]], ["newest-match", "original"])
            self.assertEqual(result["entry_scan_limit"], 512)
            blocked = {r["run"]: set(r["blocked_by"]) for r in result["blocked_runs"]}
            self.assertIn("reasoning", blocked["different-reasoning"])
            self.assertIn("unpinned_model_version", blocked["unknown-model"])
            self.assertIn("baseline_incomplete_trials", blocked["incomplete"])
            self.assertIn("suite_sha256", blocked["different-suite"])
            self.assertIn("run_order", blocked["same-second"])
            self.assertIn("run_order", blocked["future"])
            self.assertNotIn("malformed-time", blocked)
            self.assertNotIn("p_two_sided", result)
            self.assertEqual(result["candidate"]["kind"], "fixture")
            stdout = StringIO()
            with redirect_stdout(stdout):
                self.assertEqual(main(result["compare_argv"][1:]), 0)
            self.assertEqual(json.loads(stdout.getvalue())["verdict"], "matched_descriptive")
            self.assertEqual({p.relative_to(history): p.read_bytes() for p in history.rglob("*.json")}, before)

            # An option-looking relative history is valid when its value is
            # bound in the same argv token; the suggested invocation must too.
            history.rename(Path(tmp) / "-data")
            prior = os.getcwd()
            try:
                os.chdir(tmp)
                relative = benchmark_history(Path("-data"), for_run="candidate")
                self.assertIn("--history=-data", relative["compare_argv"])
                stdout = StringIO()
                with redirect_stdout(stdout):
                    self.assertEqual(main(relative["compare_argv"][1:]), 0)
                self.assertEqual(json.loads(stdout.getvalue())["verdict"], "matched_descriptive")
            finally:
                os.chdir(prior)

    def test_history_inspector_cannot_recommend_baseline_for_incomplete_selected_run(self):
        def fixture(**_):
            return SimpleNamespace(outcome="timeout", returncode=None, usage=None)

        with TemporaryDirectory() as tmp:
            history = Path(tmp) / "history"
            result = self.invoke(history, "limited", fixture, hour=1)["report"]
            complete = deepcopy(result)
            complete.update(run="older", recorded_at="2040-01-01T00:00:00Z")
            for case in complete["cases"]:
                case["trials"][0]["status"] = "pass"
            path = history / "older"
            path.mkdir(mode=0o700)
            (path / "report.json").write_text(json.dumps(complete))
            inspection = benchmark_history(history, for_run="limited")
            self.assertIsNone(inspection["recommended_baseline_in_scan"])
            self.assertIsNone(inspection["compare_argv"])
            self.assertEqual(inspection["blocked_runs"][0]["blocked_by"], ["candidate_incomplete_trials"])
            with self.assertRaises(ValueError):
                benchmark_history(history, baseline="older", candidate="limited", for_run="limited")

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


class PlanTests(unittest.TestCase):
    def test_plans_pin_order_families_rules_and_limits(self):
        from dataclasses import replace
        from agent_extensions.evidence import _benchmark_plans as plans
        quick, standard = plans.PLANS["lightweight"], plans.PLANS["standard"]
        self.assertEqual((quick.repetitions, quick.turn_seconds, len(quick.tasks)), (1, 30, 3))
        self.assertEqual((standard.repetitions, standard.turn_seconds, len(standard.tasks)), (2, 60, 6))
        self.assertEqual({t.family for t in quick.tasks}, {"sql", "configuration", "contract"})
        self.assertEqual(len({plan.identity for plan in plans.PLANS.values()}), 3)
        self.assertNotEqual(quick.identity, replace(quick, tasks=quick.tasks[::-1]).identity)
        changed = (replace(quick.tasks[0], rule="new-rule"), *quick.tasks[1:])
        self.assertNotEqual(quick.identity, replace(quick, tasks=changed).identity)
        self.assertNotEqual(quick.identity, replace(quick, turn_seconds=31).identity)

    def test_structured_contract_preserves_boolean_types_and_does_not_execute(self):
        from agent_extensions.evidence import _benchmark_plans as plans
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            case = next(t for t in plans.PLANS["standard"].tasks if t.name == "lease-fence")
            answer = json.loads(case.target)
            (path / "answer.json").write_text(json.dumps(answer), encoding="utf-8")
            self.assertEqual(case.grade(path), ("pass", "matches_reviewed_contract"))
            answer["accepted"][0] = 0  # Python considers False == 0; JSON contract does not.
            (path / "answer.json").write_text(json.dumps(answer), encoding="utf-8")
            self.assertEqual(case.grade(path), ("fail", "contract_mismatch"))
            (path / "answer.json").write_text("raise SystemExit(0)", encoding="utf-8")
            self.assertEqual(case.grade(path), ("fail", "missing_or_invalid_answer"))

    def test_named_plan_rejects_selective_limits_before_state_or_launch(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "history"
            args = ["benchmark-run", "--allow-native", "--history", str(target), "--run", "new",
                    "--model", "model-a", "--model-version", "version-a", "--reasoning", "low",
                    "--plan", "standard", "--repetitions", "1"]
            stdout = StringIO()
            with redirect_stdout(stdout):
                self.assertEqual(main(args), 2)
            self.assertIn("fixed limits", json.loads(stdout.getvalue())["error"])
            self.assertFalse(target.exists())


@unittest.skipUnless(sys.platform == "linux" and shutil.which("git") and
                     importlib.util.find_spec("agent_extensions.runtime._native_turn"),
                     "requires Linux, Git and the native Codex adapter")
class FamilyProcessTests(unittest.TestCase):
    def test_real_fixture_launches_show_descriptive_family_deltas_and_plan_mismatch(self):
        from agent_extensions.evidence import _benchmark_plans as plans
        from agent_extensions.runtime._native_turn import run_turn

        with TemporaryDirectory() as tmp:
            history = Path(tmp) / "history"
            fake = Path(tmp) / "codex-fixture"
            rows = {}
            for plan in [plans.PLANS["lightweight"], plans.PLANS["standard"]]:
                rows.update({t.prompt: (t.family, t.input_name, t.input_text,
                                        json.dumps({"query": t.target}) if t.family == "sql" else t.target)
                             for t in plan.tasks})
            fake.write_text(f"""#!{sys.executable}
import json
import sys
from pathlib import Path
assert sys.argv[-1] == "-" and "resume" not in sys.argv
family, name, contents, answer = {rows!r}[sys.stdin.read()]
assert Path(name).read_text() == contents
assert "--ignore-user-config" in sys.argv
bad_family = Path("fixture-mode").read_text()
if family == bad_family:
    answer = "{{}}"
Path("answer.json").write_text(answer)
print(json.dumps({{"type": "thread.started", "thread_id": "01234567-0123-0123-0123-0123456789ab"}}))
print(json.dumps({{"type": "turn.completed", "usage": {{"input_tokens": 100, "output_tokens": 7}}}}))
""", encoding="utf-8")
            fake.chmod(0o700)
            def invoke(tag, plan, hour, bad_family=""):
                def fixture_turn(**kw):
                    (kw["cwd"] / "fixture-mode").write_text(bad_family, encoding="utf-8")
                    return run_turn(**{**kw, "executable": fake})
                clock = SimpleNamespace(now=lambda _: SimpleNamespace(
                    strftime=lambda __: f"2040-01-01T{hour:02d}:00:00Z"))
                argv = ["benchmark-run", "--allow-native", "--git-exec",
                        str(Path(shutil.which("git")).resolve()), "--history", str(history), "--run", tag,
                        "--model", "fixture-model", "--model-version", "fixture-1", "--reasoning", "low",
                        "--plan", plan, "--profile-sha256", "a" * 64]
                stdout = StringIO()
                with patch("agent_extensions.evidence.run_benchmark", partial(run_benchmark, turn=fixture_turn)), \
                        patch("agent_extensions.evidence.native_benchmark.datetime", clock), \
                        patch("agent_extensions.runtime._native_turn._SYSTEM_CODEX_ROOT",
                              Path(tmp) / "fixture-system-config"), \
                        patch.dict(os.environ, {"CODEX_HOME": str(Path(tmp) / "fixture-home")}), \
                        redirect_stdout(stdout):
                    status = main(argv)
                output = json.loads(stdout.getvalue())
                self.assertEqual(status, 1 if bad_family else 0, output)
                self.assertEqual(output["report"]["kind"], "fixture")
                return output

            baseline = invoke("baseline", "lightweight", 0)
            candidate = invoke("candidate", "lightweight", 1, "configuration")
            standard = invoke("standard", "standard", 2)
            self.assertEqual(baseline["counts"], {"pass": 3})
            self.assertEqual(candidate["counts"], {"pass": 2, "fail": 1})
            self.assertEqual(len(standard["trials"]), 12)
            for execution in (baseline, standard):
                name = execution["plan"]["name"]
                stdout = StringIO()
                with redirect_stdout(stdout):
                    self.assertEqual(main(["benchmark-run", "--preview", "--plan", name]), 0)
                preview = json.loads(stdout.getvalue())
                self.assertEqual(preview["fresh_sessions"], len(execution["trials"]))
                for key in ("suite_sha256", "repetitions", "turn_seconds"):
                    self.assertEqual(preview[key], execution["plan"][key])
            self.assertEqual(standard["counts"], {"pass": 12})
            self.assertNotIn("comparison", standard)
            compare_result = candidate["comparison"]
            self.assertEqual(compare_result["baseline_run"], "baseline")
            self.assertEqual(compare_result["verdict"], "matched_descriptive")
            self.assertEqual(compare_result["families"]["configuration"]["pass_count_delta"], -1)
            self.assertEqual(compare_result["families"]["contract"]["pass_count_delta"], 0)
            self.assertNotIn("p_two_sided", compare_result)

            stdout = StringIO()
            with redirect_stdout(stdout):
                self.assertEqual(main(["detect", baseline["report_path"], candidate["report_path"]]), 0)
            self.assertEqual(json.loads(stdout.getvalue())["verdict"], "matched_descriptive")
            stdout = StringIO()
            with redirect_stdout(stdout):
                self.assertEqual(main(["benchmark-history", "--history", str(history),
                                       "--baseline", "baseline", "--candidate", "standard"]), 2)
            self.assertIn("suite_sha256", json.loads(stdout.getvalue())["mismatches"])


class HistoricalPreviewHostTests(unittest.TestCase):
    def test_unsupported_host_refuses_without_history_or_host_probe(self):
        import agent_extensions.evidence.native_benchmark as native

        # Do not patch sys.platform globally; unrelated argparse/platform code
        # must still see the actual runner and its supported filesystem.
        stdout = StringIO()
        with patch.object(native, "sys", SimpleNamespace(platform="win32")), \
                patch.object(native, "_root", side_effect=AssertionError), \
                patch.object(native, "_new_report", side_effect=AssertionError), \
                patch("subprocess.Popen", side_effect=AssertionError), redirect_stdout(stdout):
            self.assertEqual(main(["benchmark-run", "--preview", "--history", "not-read",
                                   "--baseline", "baseline", "--run", "later", "--model", "model-a",
                                   "--model-version", "revision-a", "--reasoning", "low"]), 2)
        refusal = json.loads(stdout.getvalue())
        self.assertIn("historical benchmark preflight is Linux-only", refusal["error"])


@unittest.skipUnless(sys.platform.startswith("linux"), "native benchmark execution is Linux-only")
class HistoricalPreviewTests(unittest.TestCase):
    def test_proposed_configuration_checks_saved_report_without_execution(self):
        from agent_extensions.evidence import native_benchmark as native

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = root / "baseline"
            baseline.mkdir(mode=0o700)
            profile = "a" * 64
            plan = native.plans.PLANS["lightweight"]
            report = native._new_report(root, "baseline", "model-a", "revision-a", "low", plan,
                                        1, 30, profile, "measurement", "1" * 64)
            report["recorded_at"] = "2000-01-01T00:00:00Z"
            for case in report["cases"]:
                case["trials"][0] = {"status": "pass", "elapsed_ms": 100}
            record = baseline / "report.json"
            record.write_text(json.dumps(report), encoding="utf-8")
            original = record.read_bytes()
            args = ["benchmark-run", "--preview", "--history", str(root), "--baseline", "baseline",
                    "--run", "next", "--model", "model-a", "--model-version", "revision-a",
                    "--reasoning", "low", "--plan", "lightweight", "--profile-sha256", profile]

            def check(argv, expected=None):
                stdout = StringIO()
                with patch("agent_extensions.evidence.run_benchmark", side_effect=AssertionError), \
                        patch("subprocess.Popen", side_effect=AssertionError), redirect_stdout(stdout):
                    self.assertEqual(main(argv), 0 if expected is None else 2, stdout.getvalue())
                result = json.loads(stdout.getvalue())["historical_preflight"]
                self.assertIn("tools_sha256", result["not_checked"])
                self.assertNotIn("tools_sha256", result["blocked_by"])
                if expected is None:
                    self.assertEqual(result["status"], "no_checked_mismatch")
                    self.assertEqual(result["blocked_by"], [])
                else:
                    self.assertEqual(result["status"], "blocked")
                    self.assertIn(expected, result["blocked_by"])
                self.assertFalse((root / "next").exists())

            check(args)
            check(args[:-2], "missing_profile_sha256")
            check(args[:-1] + ["b" * 64], "environment_sha256")
            for flag, value, expected in (
                ("--model-version", "unknown", "unpinned_model_version"),
                ("--plan", "standard", "suite_sha256"),
                ("--reasoning", "high", "reasoning"),
                ("--run", "baseline", "run_destination_exists"),
            ):
                changed = list(args)
                changed[changed.index(flag) + 1] = value
                check(changed, expected)
            self.assertEqual(record.read_bytes(), original)
            report["cases"][0]["trials"][0] = {"status": "unknown", "elapsed_ms": None}
            record.write_text(json.dumps(report), encoding="utf-8")
            check(args, "baseline_incomplete_trials")
