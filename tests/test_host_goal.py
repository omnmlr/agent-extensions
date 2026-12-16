import json
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class HostGoalTests(unittest.TestCase):
    def run_goal(self, path, *, host="claude-code", profile="normal", deadline=None, confirm=True):
        deadline = deadline or (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        args = ["--host", host, "--profile", profile, "--until", deadline, "--scope", "local-ui-fix"]
        if confirm:
            args.append("--confirmed-goal-available")
        return subprocess.run(
            [sys.executable, "-m", "agent_extensions", "host-goal", *args], cwd=path,
            env={**os.environ, "AGENT_EXTENSIONS_STATE_DIR": str(Path(path) / "state")},
            capture_output=True, text=True, timeout=5,
        )

    def test_profiles_time_and_host_controls(self):
        with tempfile.TemporaryDirectory() as project:
            results = {}
            for host in ("claude-code", "antigravity"):
                for profile in ("faster", "normal", "slower"):
                    run = self.run_goal(project, host=host, profile=profile)
                    self.assertEqual(run.returncode, 0, run.stderr)
                    result = json.loads(run.stdout)
                    self.assertEqual(result["state"], "preview_only")
                    self.assertEqual(result["cutoff_enforcement"], "advisory_only")
                    self.assertEqual(result["profile"], profile)
                    results[host, profile] = result
            self.assertIn("/goal clear", results["claude-code", "normal"]["controls"]["stop"])
            self.assertNotIn("/goal clear", results["antigravity", "normal"]["controls"]["stop"])
            self.assertEqual(len({tuple(results["claude-code", mode]["strategy"])
                                  for mode in ("faster", "normal", "slower")}), 3)
            self.assertEqual(list(Path(project).iterdir()), [])

    def test_reject_unknown_unconfirmed_and_stale(self):
        with tempfile.TemporaryDirectory() as project:
            for args in ({"host": "opencode"}, {"confirm": False}, {"deadline": "1990-01-01T00:00:00Z"},
                         {"deadline": "2090-01-01T00:00:00Z"}, {"deadline": "2026-01-01T00:00:00"}):
                with self.subTest(args=args):
                    self.assertEqual(self.run_goal(project, **args).returncode, 2)
