"""Offline SQL walkthrough using an explicit synthetic native CLI; no provider."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
from shutil import which
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agent_extensions.__main__ import main as ae

import kit


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


def _turn_fixture(path, expected, partial):
    path.write_text(f"""#!{sys.executable}
import json
import os
from pathlib import Path
import sys

assert "OPENAI_API_KEY" not in os.environ and "ANTHROPIC_API_KEY" not in os.environ
assert sys.argv[1] == "exec" and sys.argv[-1] == "-" and "--json" in sys.argv
prompt = sys.stdin.read()
assert "Do not edit validation tooling" in prompt and "sql-acceptance.json" not in prompt
sid = "12345678-1234-1234-1234-123456789abc"
print(json.dumps({{"type": "thread.started", "thread_id": sid}}))
if "resume" in sys.argv:
    assert sys.argv[-3:-1] == ["resume", sid]
    assert "Rule complete-row-count: array_length_mismatch" in prompt
    assert "Rule first-city-total: number_above_max" in prompt
    Path("result.json").write_bytes({expected!r})
    Path("solution.sql").write_text({kit.REFERENCE!r}, encoding="utf-8")
else:
    Path("result.json").write_bytes({partial!r})
print(json.dumps({{"type": "item.completed", "item": {{"type": "agent_message", "text": "Complete"}}}}))
print(json.dumps({{"type": "turn.completed", "usage": {{"input_tokens": 8, "output_tokens": 4}}}}))
""", encoding="utf-8")
    path.chmod(0o700)


def run():
    git = which("git")
    _require(sys.platform == "linux" and git is not None and " " not in sys.executable,
             "requires installed Agent Extensions with Manifest support, Linux and local Git")
    with TemporaryDirectory(prefix="ae-structured-sql-") as temporary:
        base = Path(temporary).resolve()
        area = base / "fixture"
        setup = kit.stage(area, Path(git).resolve())
        expected = kit._expect()
        rows = json.loads(expected)["rows"]
        _require(len(rows) > 1, "expected multiple SQL fixture rows")
        first_city_total = rows[0][2]
        partial = json.dumps({"rows": [[*rows[0][:2], first_city_total + 1]]}).encode()
        manifest = base / "sql-acceptance.json"
        spec = {"schema": "ae.verify.v1", "checks": [
            {"id": "complete-row-count", "file": "result.json", "at": ["rows"], "array_length": len(rows)},
            {"id": "first-city-total", "file": "result.json", "at": ["rows", 0, 2],
             "number_range": {"min": first_city_total, "max": first_city_total}},
        ]}
        manifest.write_text(json.dumps(spec), encoding="utf-8")
        manifest.chmod(0o600)
        pin = sha256(manifest.read_bytes()).hexdigest()
        fake = base / "synthetic-codex"
        _turn_fixture(fake, expected, partial)
        home = base / "fixture-home"
        home.mkdir()
        cwd = Path.cwd()

        def cli(*args):
            stdout = StringIO()
            with redirect_stdout(stdout):
                code = ae(["--state-dir", str(area / "state"), "runtime", *args])
            return code, json.loads(stdout.getvalue())

        try:
            os.chdir(area / "work")
            # Test-only subprocess policy root; never use it for a live route.
            with patch("agent_extensions.runtime._native_turn._SYSTEM_CODEX_ROOT", base / "fixture-system"), \
                    patch.dict(os.environ, {"PATH": os.defpath, "HOME": str(home),
                                            "CODEX_HOME": str(home / "codex")}, clear=True):
                code, created = cli("persist", setup["objective"], "--profile", "faster")
                _require(code == 0, "could not create the offline fixture task")
                task = created["task_id"]
                params = (
                    task, "--codex", str(fake), "--allow-agent", "--max-turns", "1", "--max-seconds", "5",
                    "--acceptance-manifest", str(manifest), "--acceptance-sha256", pin,
                )
                code, first = cli("agent-run", *params)
                _require(code == 1 and first["outcome"] == "turn_limit" and not first["verified"],
                         "a synthetic completion claim must not accept wrong rows")
                _require(first["turns"][0]["outcome"] == "completed" and first["gates"] == [],
                         "expected completed fixture turn and the structured gate alone")
                failures = {r["id"]: r["reason"] for r in first["acceptance"]["checks"]}
                _require(failures == {"complete-row-count": "array_length_mismatch",
                                      "first-city-total": "number_above_max"},
                         "expected both independently pinned rule failures")
                _require(not kit.check(area)["verified"], "partial output cannot pass the source grade")
                code, second = cli("agent-run", *params)
                _require(code == 0 and second["verified"] and second["acceptance"]["verdict"] == "pass"
                         and second["acceptance"]["manifest_pinned"], "exact resumed correction did not pass")
                code, profile = cli("agent-evidence", task)
                observations = profile["cohorts"][0]["observations"]
                _require(code == 0 and len(observations) == 2 and observations[1]["resumed_saved_session"],
                         "expected one start and a second turn on the exact saved session")
                _require(kit.check(area)["verified"], "independent multi-dataset SQL grade did not pass")
        finally:
            os.chdir(cwd)

    return {"evidence_kind": "synthetic_local_cli_fixture", "provider_called": False,
            "first_turn": "claimed_completion_but_rejected", "failed_rules": failures,
            "second_turn": "exact_session_resumed_and_verified",
            "independent_read_only_sql_grade": "passed", "cost_inferred": False}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
