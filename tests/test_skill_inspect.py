"""Benign frontmatter and single-file scope controls; never a native skill run."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_extensions import __main__ as cli
from agent_extensions import skill_inspect as inspect
from agent_extensions._skill_templates import EXTENSIONS, render_skill


_MINIMAL = "name: table-recap\ndescription: Summarize a table for a meeting\n"


class InspectSkillTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.parent = self.root / "table-recap"
        self.parent.mkdir()
        self.file = self.parent / "SKILL.md"

    def evaluate(self, source=_MINIMAL, body=b"Draft a recap for the team.\n", eol=b"\n"):
        header = b"---\n" + source.encode() + b"---\n"
        self.file.write_bytes(header.replace(b"\n", eol) + body)
        return inspect.inspect_skill(str(self.file))

    def test_minimum_quoted_delimiter_and_crlf(self):
        for source, eol in ((_MINIMAL, b"\n"), (_MINIMAL, b"\r\n"),
                            ('name: "table-recap"\ndescription: "Compare draft --- final"\n', b"\n"),
                            ('name: table-recap\ndescription: "Prépare un résumé"\n', b"\n")):
            with self.subTest(source=source, eol=eol):
                report = self.evaluate(source, body=b"\xff\tignored body\n", eol=eol)
                self.assertEqual(report["assessment"], "recognized_metadata_subset")
                self.assertEqual((report["issues"], report["exit_code"]), ([], 0))
                self.assertIn("skill_body", report["not_checked"])
                self.assertNotIn("table-recap", json.dumps(report))
                self.assertNotIn("résumé", json.dumps(report, ensure_ascii=False))

    def test_all_toolkit_template_headers_are_recognized(self):
        for extension in EXTENSIONS:
            folder = self.root / f"ae-{extension}"
            folder.mkdir()
            path = folder / "SKILL.md"
            path.write_bytes(render_skill(extension))
            self.assertEqual(inspect.inspect_skill(str(path))["exit_code"], 0, extension)

    def test_closing_separator_stops_prefix_reader_at_body(self):
        header = b"---\n" + _MINIMAL.encode() + b"---\n"
        stream = io.BytesIO(header + b"NOT PART OF THE HEADER")
        inspect._header(stream)
        self.assertEqual(stream.tell(), len(header))

    def test_cli_does_not_consult_state_or_modify_fixture(self):
        self.evaluate(_MINIMAL + "license: MIT\n")
        before = self.file.read_bytes()
        sibling = self.parent / "agents" / "openai.yaml"
        sibling.parent.mkdir()
        sibling.write_text("Companion remains uninspected", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        bad_state = "//demo.invalid/no-state"
        with patch.dict(os.environ, AGENT_EXTENSIONS_STATE_DIR=bad_state), redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["inspect-skill", str(self.file)])
        self.assertEqual((code, err.getvalue()), (0, ""))
        result = json.loads(out.getvalue())
        self.assertEqual(result["host_advisories"]["codex"], "invocation_policy_companion_not_inspected")
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(sibling.read_text(encoding="utf-8"), "Companion remains uninspected")
        for raw in (str(self.file), "MIT", "table-recap", "Companion", bad_state):
            self.assertNotIn(raw, out.getvalue())

    def test_native_markers_are_advisory_and_v2_precedence_is_explicit(self):
        report = self.evaluate(_MINIMAL + "disable-model-invocation: true\nuser-invocable: false\n"
                               "metadata:\n  opencode/autoinvoke: true\n")
        hosts = report["host_advisories"]
        self.assertEqual(hosts["claude-code"], {
            "model_invocation": "disable_marker_present",
            "user_invocation": "hide_marker_present",
        })
        self.assertEqual(hosts["opencode-v2"], "advertisement_marker_takes_precedence")
        self.assertEqual(hosts["codex"], "invocation_policy_companion_not_inspected")
        self.assertIn("do_not_establish", hosts["opencode-v1"])
        for extra, expected in (
            ("disable-model-invocation: true\n", "compatible_suppression_marker_present"),
            ("disable-model-invocation: false\nmetadata:\n  opencode/autoinvoke: false\n",
             "suppression_marker_present"),
            ("metadata:\n  opencode/autoinvoke: true\n", "advertisement_marker_present"),
            ("", "no_suppression_marker_observed"),
        ):
            with self.subTest(extra=extra):
                self.assertEqual(self.evaluate(_MINIMAL + extra)["host_advisories"]["opencode-v2"], expected)

    def test_ordinary_optional_scalars_and_metadata_are_not_displayed(self):
        extra = ("license: MIT\ncompatibility: Requires local spreadsheets\nallowed-tools: Read Grep\n"
                 'metadata:\n  author: Example Team\n  version: "released-version"\n'
                 '  short-description: "A short summary"\n')
        report = self.evaluate(_MINIMAL + extra)
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(report["observations"], [
            "tool_declaration_requires_host_review", "requirements_and_license_are_declarations_only",
        ])
        for raw in ("MIT", "Requires local spreadsheets", "Read Grep", "Example Team", "released-version"):
            self.assertNotIn(raw, json.dumps(report))

    def test_known_metadata_mismatches(self):
        cases = (
            ("description: Summarize a table\n", "missing_name"),
            ("name: table-recap\n", "missing_description"),
            ("name: other-skill\ndescription: Summarize a table\n", "name_does_not_match_parent"),
            ('name: "Table Recap"\ndescription: Summarize a table\n', "ascii_portability_name_required"),
            ('name: "révision"\ndescription: Summarize a table\n', "ascii_portability_name_required"),
            ("name: " + "a" * 65 + "\ndescription: Summarize a table\n", "ascii_portability_name_required"),
            ('name: table-recap\ndescription: "  "\n', "description_length_outside_common_range"),
            ("name: table-recap\ndescription: " + "R" * 1025 + "\n", "description_length_outside_common_range"),
            (_MINIMAL + "compatibility: " + "R" * 501 + "\n", "compatibility_length_outside_common_range"),
        )
        for source, reason in cases:
            with self.subTest(reason=reason):
                report = self.evaluate(source)
                self.assertEqual((report["assessment"], report["exit_code"]), ("known_common_metadata_mismatch", 1))
                self.assertEqual(report["issues"][0]["code"], reason)
                self.assertNotIn("host_advisories", report)

    def test_deliberately_unassessed_yaml_has_no_advisory(self):
        for source, reason in (
            ("name: table-recap\ndescription: >\n  Read tables for weekly meetings\n", "unsupported_scalar"),
            ("name: table-recap\ndescription: |\n  Summarize a table\n", "unsupported_scalar"),
            ("name: on\ndescription: Summarize a table\n", "unsupported_scalar"),
            ("name: 123\ndescription: Summarize a table\n", "unsupported_scalar"),
            (_MINIMAL + "description: Review a ledger\n", "duplicate_key"),
            (_MINIMAL + "metadata:\n  author: Team\n  author: Group\n", "duplicate_key"),
            (_MINIMAL + "metadata:\n  project-data: Table summaries\n", "unrecognized_metadata_key"),
            (_MINIMAL + "metadata: {author: Team}\n", "unsupported_metadata_shape"),
            (_MINIMAL + "metadata:\n", "unsupported_empty_metadata_mapping"),
            (_MINIMAL + 'disable-model-invocation: "true"\n', "unsupported_marker"),
            (_MINIMAL + "context: fork\n", "unrecognized_header_key"),
            (_MINIMAL + "metadata:\n   author: Team\n", "unsupported_indentation"),
            (_MINIMAL + "description: Read examples # comment\n", "duplicate_key"),
            (_MINIMAL + "compatibility: Read examples # comment\n", "unsupported_scalar"),
            ("name: table-recap\ndescription: !label Plain sample\n", "unsupported_scalar"),
            ("name: table-recap\ndescription: &label Plain sample\n", "unsupported_scalar"),
            ('name: table-recap\ndescription: "Read\\nnotes"\n', "unsupported_scalar"),
        ):
            with self.subTest(reason=reason):
                report = self.evaluate(source)
                self.assertEqual((report["assessment"], report["exit_code"]), ("not_assessed", 2))
                self.assertEqual(report["issues"][0]["code"], reason)
                self.assertNotIn("host_advisories", report)

    def test_quoted_yaml_word_can_be_plain_string(self):
        folder = self.root / "on"
        folder.mkdir()
        skill = folder / "SKILL.md"
        skill.write_bytes(b"---\nname: 'on'\ndescription: Review a meeting note\n---\n")
        self.assertEqual(inspect.inspect_skill(str(skill))["exit_code"], 0)

    def test_file_and_header_limits(self):
        fixtures = (
            (b"---\n" + _MINIMAL.encode() + b"---\n" + b"b" * inspect._MAX_FILE, "file_size_limit"),
            (b"---\n#" + b"b" * inspect._MAX_HEADER, "header_byte_limit"),
            (b"---\n" + b"# New section\n" * inspect._MAX_LINES, "header_line_limit"),
            (b"---\n\xff\n---\n", "header_is_not_utf8"),
            (b"\n---\n" + _MINIMAL.encode() + b"---\n", "opening_delimiter_must_be_first_line"),
            (b"\xef\xbb\xbf---\n" + _MINIMAL.encode() + b"---\n", "opening_delimiter_must_be_first_line"),
            (b"---\n" + _MINIMAL.encode(), "closing_delimiter_missing"),
        )
        for source, reason in fixtures:
            with self.subTest(reason=reason):
                self.file.write_bytes(source)
                report = inspect.inspect_skill(str(self.file))
                self.assertEqual(report["exit_code"], 2)
                self.assertEqual(report["issues"][0]["code"], reason)

    def test_explicit_share_refused_without_using_file_reader(self):
        with patch.object(inspect, "_read_at", side_effect=AssertionError("no opening remote path")) as not_read:
            for spelling in ("//demo.invalid/share/SKILL.md", r"\\demo.invalid\share\SKILL.md"):
                report = inspect.inspect_skill(spelling)
                self.assertEqual(report["issues"], [{"code": "ordinary_local_skill_path_required"}])
            not_read.assert_not_called()

    def test_non_file_lexical_paths_not_normalized_into_file(self):
        self.evaluate()
        for spelling in (str(self.file) + "/", str(self.file) + "/.", str(self.parent / ".." / self.parent.name / "SKILL.md")):
            report = inspect.inspect_skill(spelling)
            self.assertEqual(report["exit_code"], 2)
            self.assertNotIn(str(self.file), json.dumps(report))
        self.assertEqual(inspect.inspect_skill(str(self.parent))["exit_code"], 2)

    @unittest.skipUnless(os.name == "posix", "owned POSIX link fixture")
    def test_symbolic_hardlink_and_symlink_ancestor_refused(self):
        self.evaluate()
        src = self.file.rename(self.parent / "source.txt")
        for maker in (lambda: self.file.symlink_to(src), lambda: self.file.hardlink_to(src)):
            maker()
            self.assertEqual(inspect.inspect_skill(str(self.file))["exit_code"], 2)
            self.file.unlink()
        src.rename(self.file)
        ancestor = self.root / "alias"
        ancestor.symlink_to(self.parent, target_is_directory=True)
        self.assertEqual(inspect.inspect_skill(str(ancestor / "SKILL.md"))["exit_code"], 2)
