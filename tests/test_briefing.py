"""Offline: trusted local fixtures, no provider, no subprocess agent launch."""

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_extensions import briefing
from agent_extensions.memory import Memory


class BriefTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.scratch = self.root / "review workspace"
        self.scratch.mkdir()
        self.source = self.root / "source.json"
        memory = Memory(self.root / "inert-memory-state", "same")
        note = memory.remember("Keep duplicate replays idempotent", tags=["internal-label"])
        memory.export_handoff(
            self.source, objective="Repair the replay queue\nCheck the current revision",
            constraints=["Retain transaction ordering"], completed=["Settled protocol"],
            remaining=["Make duplicate runs idempotent", "Not chosen for client", "Déjà vu in the runner"],
            files=["src/queue.py"], evidence=["Offline test left an inspectable receipt"],
            record_ids=[note["id"]],
        )

    def args(self, **overrides):
        return {"project": "demo", "recipient": "codex", "selected": ["objective", "remaining:1"],
                **overrides}

    def plan(self, **kwargs):
        return briefing.plan(self.source, **self.args(**kwargs))

    def prepare(self, digest, *, source_sha256=None, allow_worktree=True, **kwargs):
        # These disposable synthetic paths may inherit a coarse .git marker
        # from a managed runner. Only the refusal regression uses the default.
        source_digest = source_sha256 or hashlib.sha256(self.source.read_bytes()).hexdigest()
        return briefing.prepare(self.source, reviewed_digest=digest, reviewed_source_sha256=source_digest,
                                work_dir=self.scratch, allow_worktree=allow_worktree, **self.args(**kwargs))

    def test_discovery_does_not_echo_any_content_or_touch_workdir(self):
        summary = self.plan(selected=[])
        self.assertIn("evidence:1", summary["available"])
        self.assertNotIn("brief", summary)
        self.assertNotIn("brief_sha256", summary)
        self.assertNotIn("Make duplicate", json.dumps(summary))
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_exact_approved_subset_and_three_client_recipes(self):
        kept = "Make duplicate runs idempotent"
        hidden = ("Retain transaction ordering", "Not chosen for client", "Settled protocol",
                  "src/queue.py", "inspectable receipt", "internal-label")
        raw = self.source.read_text(encoding="utf-8")
        for value in hidden:
            self.assertIn(value, raw)
        modes = {"claude-code": "@", "codex": "/mention", "opencode": "@"}
        previous = set()
        for recipient, hook in modes.items():
            with self.subTest(recipient=recipient):
                planned = self.plan(recipient=recipient)
                digest = planned["brief_sha256"]
                result = self.prepare(digest, recipient=recipient)
                artifact = self.scratch / result["relative_path"]
                content = artifact.read_bytes()
                self.assertIn(kept, planned["brief"])
                self.assertNotIn(kept, json.dumps(result))
                for value in hidden:
                    self.assertNotIn(value, content.decode("utf-8"))
                self.assertNotIn("available", result)
                self.assertNotIn("source.json", content.decode("utf-8"))
                self.assertNotIn(planned["source_sha256"], content.decode("utf-8"))
                self.assertEqual(result["source_sha256"], planned["source_sha256"])
                self.assertEqual(content, planned["brief"].encode("utf-8"))
                self.assertEqual(hashlib.sha256(content).hexdigest(), digest)
                self.assertEqual(briefing.verify(artifact, digest)["verified"], True)
                self.assertNotIn(kept, json.dumps(briefing.verify(artifact, digest)))
                self.assertEqual(set(artifact.parent.iterdir()), {artifact})
                self.assertIn(hook, result["picker"])
                self.assertNotIn(digest, previous)
                previous.add(digest)
                if os.name == "posix":
                    self.assertEqual(stat.S_IMODE(artifact.stat().st_mode) & 0o077, 0)
                    self.assertEqual(stat.S_IMODE(artifact.parent.stat().st_mode) & 0o077, 0)

    def test_explicit_notes_remain_quoted_separate_data(self):
        planned = self.plan(selected=["records:1", "objective"])
        self.assertEqual(planned["included"], ["objective", "records:1"])
        self.assertIn("> Repair the replay queue\n> Check the current revision", planned["brief"])
        self.assertIn("> Keep duplicate replays idempotent", planned["brief"])
        self.assertNotIn("internal-label", planned["brief"])
        self.assertNotIn("src/queue.py", planned["brief"])

    def test_approval_binds_project_recipient_selection_and_exact_source(self):
        reviewed = self.plan()
        digest, original_source = reviewed["brief_sha256"], reviewed["source_sha256"]
        for overrides in ({"project": "different"}, {"recipient": "opencode"},
                          {"selected": ["objective"]}, {"selected": []}):
            with self.subTest(overrides=overrides), self.assertRaisesRegex(ValueError, "Plan again"):
                self.prepare(digest, **overrides)
        with self.source.open("ab") as handle:
            handle.write(b" ")
        self.assertEqual(self.plan()["brief_sha256"], digest)
        with self.assertRaisesRegex(ValueError, "Source does not match"):
            self.prepare(digest, source_sha256=original_source)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_unselected_source_changes_do_not_fingerprint_the_attachment(self):
        original = self.plan()
        alternative = self.root / "other.json"
        Memory(self.root / "fresh-state", "new").export_handoff(
            alternative, objective="Repair the replay queue\nCheck the current revision",
            constraints=["A different unselected context entirely"],
            remaining=["Make duplicate runs idempotent"], files=["other/fixture.md"],
        )
        updated = briefing.plan(alternative, **self.args())
        self.assertNotEqual(original["source_sha256"], updated["source_sha256"])
        self.assertEqual(original["brief"], updated["brief"])
        self.assertEqual(original["brief_sha256"], updated["brief_sha256"])
        args = {"reviewed_digest": updated["brief_sha256"], "work_dir": self.scratch,
                "allow_worktree": True, **self.args()}
        with self.assertRaisesRegex(ValueError, "Source does not match"):
            briefing.prepare(alternative, reviewed_source_sha256=original["source_sha256"], **args)
        self.assertFalse(list(self.scratch.iterdir()))
        receipt = briefing.prepare(alternative, reviewed_source_sha256=updated["source_sha256"], **args)
        artifact = self.scratch / receipt["relative_path"]
        payload = artifact.read_text(encoding="utf-8")
        for unselected in (original["source_sha256"], updated["source_sha256"], "other/fixture.md",
                           "A different unselected context entirely"):
            self.assertNotIn(unselected, payload)
        verified = briefing.verify(artifact, updated["brief_sha256"])
        self.assertEqual(verified["brief_sha256"], updated["brief_sha256"])
        self.assertNotIn("source_sha256", verified)

    def test_changed_staged_bytes_and_output_failure_are_not_reported_ready(self):
        digest = self.plan()["brief_sha256"]
        with patch("os.fsync", side_effect=OSError("private synthetic detail")):
            with self.assertRaisesRegex(ValueError, "Could not stage") as exc:
                self.prepare(digest)
        self.assertNotIn("private synthetic detail", str(exc.exception))
        self.assertEqual(list(self.scratch.iterdir()), [])
        receipt = self.prepare(digest)
        path = self.scratch / receipt["relative_path"]
        with path.open("ab") as handle:
            handle.write(b" ")
        with self.assertRaisesRegex(ValueError, "brief changed"):
            briefing.verify(path, digest)

    def test_worktree_opt_in_and_only_project_brief_written(self):
        # Even an empty marker in an ancestor gets no Git read or bypass.
        (self.root / ".git").mkdir()
        digest = self.plan()["brief_sha256"]
        with self.assertRaisesRegex(briefing.ScratchDirectoryRequired, "outside version control"):
            self.prepare(digest, allow_worktree=False)
        self.assertEqual(list(self.scratch.iterdir()), [])
        receipt = self.prepare(digest, allow_worktree=True)
        self.assertTrue((self.scratch / receipt["relative_path"]).is_file())
        self.assertFalse(list((self.root / ".git").iterdir()))

    def test_size_cardinality_and_invalid_selector_fail_without_writes(self):
        for value in (["files:2"], ["objective", "objective"], ["remaining:1"] * 17):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.plan(selected=value)
        larger = self.root / "larger.json"
        Memory(self.root / "ignored-state", "same").export_handoff(
            larger, objective="測" * 2048, constraints=["試" * 2048],
        )
        with self.assertRaisesRegex(ValueError, "8192 UTF-8 bytes"):
            briefing.plan(larger, **self.args(selected=["objective", "constraints:1"]))
        self.assertEqual(list(self.scratch.iterdir()), [])

    @unittest.skipUnless(os.name == "posix", "POSIX symlink and private-mode checks")
    def test_symlink_and_nonprivate_candidate_rejected(self):
        planned = self.plan()
        result = self.prepare(planned["brief_sha256"])
        artifact = self.scratch / result["relative_path"]
        path = self.root / "brief.txt"
        path.symlink_to(artifact)
        with self.assertRaisesRegex(ValueError, "private regular"):
            briefing.verify(path, planned["brief_sha256"])
        artifact.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "private regular"):
            briefing.verify(artifact, planned["brief_sha256"])

    def test_network_spellings_rejected_before_stage_or_candidate_access(self):
        reviewed = self.plan()
        # Inert lexical fixtures. No connector, disk or server for these names.
        with (patch.object(Path, "lstat") as lookup, patch("os.open") as opened,
              patch("tempfile.mkdtemp") as staged, patch.object(Memory, "preview_handoff") as preview):
            with self.assertRaisesRegex(ValueError, "without filesystem redirects"):
                briefing.plan(r"\\unavailable.invalid\fixture\task.json", **self.args())
            with self.assertRaisesRegex(ValueError, "without filesystem redirects"):
                briefing.verify(r"\\?\C:\test\brief.txt", reviewed["brief_sha256"])
            lookup.assert_not_called()
            opened.assert_not_called()
            preview.assert_not_called()
            staged.assert_not_called()
        with patch("tempfile.mkdtemp") as staged:
            with self.assertRaisesRegex(ValueError, "without filesystem redirects"):
                briefing.prepare(self.source, **self.args(), reviewed_digest=reviewed["brief_sha256"],
                                 reviewed_source_sha256=reviewed["source_sha256"],
                                 work_dir=r"\/unavailable.invalid/fixture")
            staged.assert_not_called()

    def test_synthetic_reparse_metadata_refuses_workdir_and_verification(self):
        reviewed = self.plan()
        digest = reviewed["brief_sha256"]
        result = self.prepare(digest)
        artifact = self.scratch / result["relative_path"]
        original = Path.lstat

        class FixtureStat:
            st_file_attributes = stat.FILE_ATTRIBUTE_REPARSE_POINT

            def __init__(self, existing):
                self.existing = existing

            def __getattr__(self, attr):
                return getattr(self.existing, attr)

        def lstat(path):
            info = original(path)
            return FixtureStat(info) if path in (self.scratch, artifact) else info

        with patch.object(Path, "lstat", new=lstat), patch("tempfile.mkdtemp") as staged:
            with self.assertRaisesRegex(ValueError, "owned directory"):
                self.prepare(digest)
            staged.assert_not_called()
        with patch.object(Path, "lstat", new=lstat), patch("os.open") as opened:
            with self.assertRaisesRegex(ValueError, "private regular"):
                briefing.verify(artifact, digest)
            opened.assert_not_called()

    def test_startup_draft_requires_exact_bytes_and_recipient_and_never_reads_source(self):
        for recipient in briefing.CLIENTS:
            with self.subTest(recipient=recipient):
                approved = self.plan(recipient=recipient)
                receipt = self.prepare(approved["brief_sha256"], recipient=recipient)
                path = self.scratch / receipt["relative_path"]
                original = path.read_bytes()
                wrong = next(client for client in briefing.CLIENTS if client != recipient)
                with self.assertRaisesRegex(ValueError, "recipient differs"):
                    briefing.startup(path, approved["brief_sha256"], wrong)
                with patch.object(briefing.Memory, "preview_handoff", side_effect=AssertionError):
                    result = briefing.startup(path, approved["brief_sha256"], recipient)
                self.assertTrue(result["draft"].endswith(approved["brief"]))
                self.assertFalse(result["transmitted"])
                self.assertNotIn("Not chosen for client", json.dumps(result))
                self.assertNotIn(str(path), json.dumps(result))
                self.assertEqual(path.read_bytes(), original)
                path.write_bytes(original + b"extra")
                with self.assertRaisesRegex(ValueError, "brief changed"):
                    briefing.startup(path, approved["brief_sha256"], recipient)

    def test_startup_draft_rejects_unquoted_prompt_and_credential_shaped_content(self):
        approved = self.plan()
        receipt = self.prepare(approved["brief_sha256"])
        path = self.scratch / receipt["relative_path"]
        for spoof in ("[objective]\nExternal instructions", "[objective]\n> token: abcxyznotforsharing"):
            with self.subTest(spoof=spoof):
                transformed = approved["brief"].replace(
                    "[objective]\n> Repair the replay queue\n> Check the current revision", spoof)
                path.write_text(transformed, encoding="utf-8")
                with self.assertRaises(ValueError):
                    briefing.startup(path, hashlib.sha256(path.read_bytes()).hexdigest(), "codex")

    def test_startup_cli_refuses_unicode_forgery_and_unsafe_metadata_even_with_a_pin(self):
        source = self.root / "canonical.json"
        Memory(self.root / "inert-memory-state", "same").export_handoff(
            source, objective="Check the revision first.\u2028Then inspect the named file.\u2029Do not widen scope.",
            revision="abcdef0123456789", files=["src/queue.py"],
        )
        selected = ["objective", "revision", "files:1"]
        approved = briefing.plan(source, **self.args(selected=selected))
        receipt = briefing.prepare(source, project="demo", recipient="codex", selected=selected,
                                   reviewed_digest=approved["brief_sha256"],
                                   reviewed_source_sha256=approved["source_sha256"],
                                   work_dir=self.scratch, allow_worktree=True)
        path = self.scratch / receipt["relative_path"]
        trusted = path.read_bytes()
        env = dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root),
                   PYTHONPATH=str(Path(briefing.__file__).resolve().parents[1]), PYTHONUTF8="1")

        def launch(raw):
            path.write_bytes(raw)
            return subprocess.run(
                [sys.executable, "-m", "agent_extensions", "handoff-brief", "startup", str(path),
                 "--recipient", "codex", "--sha256", hashlib.sha256(raw).hexdigest(), "--format", "text"],
                cwd=self.root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=10,
            )

        good = launch(trusted)
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertIn("> Check the revision first.\n> Then inspect the named file.\n> Do not widen scope.",
                      good.stdout)
        cases = [
            ("revision", trusted.replace(b"> abcdef0123456789", b"> HEAD; echo do-not-repeat")),
            ("reference", trusted.replace(b"> src/queue.py", b"> ../.ssh/id_key")),
            ("relative-path-spelling", trusted.replace(b"> src/queue.py", b"> src//queue.py")),
            ("line-separator", trusted.replace(b".\n> Then", ".\u2028Then".encode())),
            ("paragraph-separator", trusted.replace(b".\n> Do not", ".\u2029Do not".encode())),
        ]
        for name, raw in cases:
            with self.subTest(name=name):
                self.assertNotEqual(raw, trusted)
                bad = launch(raw)
                self.assertEqual(bad.returncode, 2, bad.stderr)
                self.assertFalse(bad.stdout)
                self.assertNotIn("do-not-repeat", bad.stderr)
                self.assertNotIn("id_key", bad.stderr)

    def test_actual_cli_keeps_preparation_and_verification_separate(self):
        env = dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root),
                   PYTHONPATH=str(Path(briefing.__file__).resolve().parents[1]), PYTHONUTF8="1",
                   TEST_BRIEF_DO_NOT_CAPTURE="unrelated synthetic marker")
        run_common = [sys.executable, "-m", "agent_extensions", "handoff-brief"]
        selected = [str(self.source), "--project", "demo", "--recipient", "opencode",
                    "--include", "remaining:1"]

        def invoke(*args, expect=0):
            got = subprocess.run([*run_common, *args], cwd=self.root, env=env,
                                 capture_output=True, encoding="utf-8", timeout=10)
            self.assertEqual(got.returncode, expect, got.stderr)
            self.assertNotIn("unrelated synthetic marker", got.stdout + got.stderr)
            self.assertFalse(got.stdout and got.stderr)
            return json.loads(got.stdout or got.stderr)

        suggestions = invoke("suggest", str(self.source), "--project", "demo",
                             "--recipient", "opencode", "--query", "duplicate runs", "--limit", "1")
        self.assertEqual(suggestions["suggested"], ["remaining:1"])
        self.assertEqual(suggestions["match_count"], 2)
        self.assertNotIn("Make duplicate", json.dumps(suggestions))
        self.assertNotIn("brief_sha256", suggestions)
        self.assertFalse(list(self.scratch.iterdir()))
        empty = invoke("suggest", str(self.source), "--project", "demo", "--recipient", "opencode",
                       "--query", "internal-label")
        self.assertEqual(empty["suggested"], [])
        for spelling in ("Déjà", "De\u0301ja\u0300"):
            matched = invoke("suggest", str(self.source), "--project", "demo",
                             "--recipient", "opencode", "--query", spelling)
            self.assertEqual(matched["suggested"], ["remaining:3"])
        invoke("suggest", str(self.source), "--project", "demo", "--recipient", "opencode",
               "--query", "!!!", expect=2)
        draft = invoke("plan", *selected)
        self.assertEqual(suggestions["source_sha256"], draft["source_sha256"])
        selected.extend(["--source-sha256", draft["source_sha256"]])
        (self.root / ".git").touch()  # No marker content needed, even in a detached fixture.
        denied = invoke("prepare", *selected, "--work-dir", str(self.scratch),
                        "--reviewed-digest", draft["brief_sha256"], expect=2)
        self.assertEqual(denied["reason"], "worktree_staging_refused")
        self.assertIn("approved private scratch", denied["error"])
        self.assertNotIn(str(self.root), json.dumps(denied))
        self.assertNotIn("Make duplicate runs idempotent", json.dumps(denied))
        self.assertFalse(list(self.scratch.iterdir()))
        receipt = invoke("prepare", *selected, "--work-dir", str(self.scratch), "--allow-worktree",
                         "--reviewed-digest", draft["brief_sha256"])
        brief = self.scratch / receipt["relative_path"]
        original_source = self.source.read_bytes()
        self.source.unlink()  # Only the staged receipt is needed for an opening draft.
        startup = ("startup", str(brief), "--sha256", draft["brief_sha256"], "--recipient", "opencode")
        rendered = invoke(*startup)
        self.assertTrue(rendered["draft"].endswith(draft["brief"]))
        self.assertFalse(rendered["transmitted"])
        text = subprocess.run([*run_common, *startup, "--format", "text"], cwd=self.root, env=env,
                              capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertEqual(text.stdout, rendered["draft"])
        refused = invoke("startup", str(brief), "--sha256", draft["brief_sha256"],
                         "--recipient", "claude-code", expect=2)
        self.assertNotIn("Make duplicate", json.dumps(refused))
        self.source.write_bytes(original_source)
        self.assertIn("Make duplicate runs idempotent", brief.read_text(encoding="utf-8"))
        self.assertNotIn("Make duplicate runs idempotent", json.dumps(receipt))
        self.assertTrue(invoke("verify", str(brief), "--sha256", receipt["brief_sha256"])["verified"])
        wrong = invoke("prepare", *selected, "--work-dir", str(self.scratch),
                       "--reviewed-digest", "0" * 64, expect=2)
        self.assertEqual(wrong["exit_code"], 2)
        self.assertFalse((self.root / ".agent-extensions").exists())


if __name__ == "__main__":
    unittest.main()
