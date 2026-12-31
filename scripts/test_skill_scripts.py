"""Regression tests for skill-improver/verify-update.sh and skill-quality-reviewer/extract-yaml.sh."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIFY_UPDATE = ROOT / "skills/skill-improver/scripts/verify-update.sh"
EXTRACT_YAML = ROOT / "skills/skill-quality-reviewer/scripts/extract-yaml.sh"

GOOD_DESCRIPTION = (
    "This skill should be used when verifying skill structure, frontmatter, "
    "references, and imperative writing style after updates."
)


def make_skill(
    root: Path,
    name: str,
    skill_md: str | bytes | None,
    *,
    refs: dict[str, str] | None = None,
    scripts: dict[str, int] | None = None,
) -> Path:
    skill_dir = root / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    if skill_md is not None:
        if isinstance(skill_md, bytes):
            (skill_dir / "SKILL.md").write_bytes(skill_md)
        else:
            (skill_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")
    for rel, text in (refs or {}).items():
        path = skill_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    for rel, mode in (scripts or {}).items():
        path = skill_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
        path.chmod(mode)
    return skill_dir


@unittest.skipIf(sys.platform == "win32", "Bash scripts are not run on Windows")
class SkillScriptsTest(unittest.TestCase):
    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory(prefix="scholar-skill-scripts-")
        self.addCleanup(workspace.cleanup)
        self.tmp = Path(workspace.name)

    def run_script(
        self,
        script: Path,
        *args: str,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(script), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )

    def make_stub_yq_env(self, expected: str) -> dict[str, str]:
        bin_dir = self.tmp / "stub-bin"
        bin_dir.mkdir(exist_ok=True)
        expected_file = self.tmp / "expected-yaml.txt"
        expected_file.write_text(expected, encoding="utf-8")
        stub_yq = bin_dir / "yq"
        stub_yq.write_text(
            f"#!{sys.executable}\n"
            "import pathlib, sys\n"
            f"expected = pathlib.Path({str(expected_file)!r}).read_text(encoding='utf-8')\n"
            "if sys.argv[1:] != ['eval', '.']:\n"
            "    sys.exit(2)\n"
            "data = sys.stdin.read()\n"
            "if not data.strip() or data != expected:\n"
            "    sys.exit(1)\n",
            encoding="utf-8",
        )
        stub_yq.chmod(0o755)
        env = os.environ.copy()
        env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
        return env

    def test_valid_skill_passes_and_prints_summary(self) -> None:
        skill_dir = make_skill(
            self.tmp,
            "valid-skill",
            "---\n"
            "name: valid-skill\n"
            f"description: {GOOD_DESCRIPTION}\n"
            "---\n\n"
            "# Valid Skill\n\n"
            "See `references/guide.md` before running.\n",
            refs={"references/guide.md": "# Guide\n"},
            scripts={"scripts/helper.sh": 0o755},
        )
        result = self.run_script(VERIFY_UPDATE, str(skill_dir))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Verification Summary", result.stdout)
        self.assertIn("Passed: 7", result.stdout)
        self.assertIn("Failed: 0", result.stdout)
        self.assertIn("Verification PASSED", result.stdout)

    def test_missing_skill_md_prints_summary(self) -> None:
        skill_dir = make_skill(self.tmp, "empty-dir", None)
        result = self.run_script(VERIFY_UPDATE, str(skill_dir))
        self.assertEqual(result.returncode, 1)
        self.assertIn("SKILL.md not found", result.stdout)
        self.assertIn("Verification Summary", result.stdout)
        self.assertIn("Passed: 0", result.stdout)
        self.assertIn("Failed: 1", result.stdout)

    def test_edge_cases_reach_summary(self) -> None:
        cases = [
            (
                "no-references-dir",
                f"---\nname: a\ndescription: {GOOD_DESCRIPTION}\n---\n\n# Body\n",
                0,
                "references/ not found",
            ),
            (
                "empty-scripts-dir",
                f"---\nname: b\ndescription: {GOOD_DESCRIPTION}\n---\n\n# Body\n",
                0,
                "scripts/ exists",
            ),
            (
                "non-executable-script",
                f"---\nname: c\ndescription: {GOOD_DESCRIPTION}\n---\n\n# Body\n",
                0,
                "0/1 executable",
            ),
            (
                "no-second-person",
                f"---\nname: d\ndescription: {GOOD_DESCRIPTION}\n---\n\n# Body\n\nRun the command directly.\n",
                0,
                "No second-person language found",
            ),
            (
                "many-second-person",
                f"---\nname: e\ndescription: {GOOD_DESCRIPTION}\n---\n\n"
                "You should do A.\nYou need B.\nYou can do C.\nYou must do D.\nYour turn.\n",
                1,
                "5 instances of second-person language",
            ),
            (
                "no-references-mention",
                f"---\nname: f\ndescription: {GOOD_DESCRIPTION}\n---\n\n# Body\n",
                0,
                "No references found in SKILL.md",
            ),
            (
                "no-description",
                "---\nname: g\n---\n\n# Body\n",
                1,
                "No description found in frontmatter",
            ),
            (
                "description-only-in-body",
                f"---\nname: h\n---\n\n```yaml\ndescription: {GOOD_DESCRIPTION}\n```\n",
                1,
                "No description found in frontmatter",
            ),
        ]
        for name, content, expected_rc, expected_text in cases:
            with self.subTest(case=name):
                skill_dir = make_skill(
                    self.tmp,
                    name,
                    content,
                    scripts={"scripts/run.sh": 0o644} if name == "non-executable-script" else None,
                )
                if name == "empty-scripts-dir":
                    (skill_dir / "scripts").mkdir()
                result = self.run_script(VERIFY_UPDATE, str(skill_dir))
                self.assertEqual(result.returncode, expected_rc, result.stdout + result.stderr)
                self.assertIn("Verification Summary", result.stdout)
                self.assertIn(expected_text, result.stdout)

    def test_broken_reference_fails_and_runs_later_checks(self) -> None:
        skill_dir = make_skill(
            self.tmp,
            "broken-ref",
            f"---\nname: broken-ref\ndescription: {GOOD_DESCRIPTION}\n---\n\n"
            "# Body\n\nSee `references/missing.md`.\n",
        )
        result = self.run_script(VERIFY_UPDATE, str(skill_dir))
        self.assertEqual(result.returncode, 1)
        self.assertIn("1 referenced file(s) not found", result.stdout)
        self.assertIn("Check 6: Writing style", result.stdout)
        self.assertIn("Check 7: Description quality", result.stdout)
        self.assertIn("Verification Summary", result.stdout)
        self.assertIn("Passed: 6", result.stdout)
        self.assertIn("Failed: 1", result.stdout)

    def test_nested_and_other_skill_references(self) -> None:
        skill_dir = make_skill(
            self.tmp,
            "nested-refs",
            f"---\nname: nested-refs\ndescription: {GOOD_DESCRIPTION}\n---\n\n# Body\n\n"
            "See `references/guides/setup.md`, [notes](references/notes.md#intro) and references/guides/.\n"
            "Shared rules: `../other-skill/references/rules.md`, `skills/other-skill/references/rules.md`.\n",
            refs={"references/guides/setup.md": "# Setup\n", "references/notes.md": "# Notes\n"},
        )
        result = self.run_script(VERIFY_UPDATE, str(skill_dir))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("references/guides/setup.md exists", result.stdout)
        self.assertNotIn("rules.md", result.stdout)

        (skill_dir / "references/guides/setup.md").unlink()
        result = self.run_script(VERIFY_UPDATE, str(skill_dir))
        self.assertEqual(result.returncode, 1)
        self.assertIn("references/guides/setup.md referenced but not found", result.stdout)
        self.assertIn("1 referenced file(s) not found", result.stdout)

    def test_skill_with_both_optional_directories_has_a_valid_structure(self) -> None:
        skill_dir = make_skill(
            self.tmp,
            "both-dirs",
            f"---\nname: both-dirs\ndescription: {GOOD_DESCRIPTION}\n---\n\n# Body\n",
            refs={"references/a.md": "a\n", "examples/b.md": "b\n"},
        )
        result = self.run_script(VERIFY_UPDATE, str(skill_dir))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Directory structure is valid", result.stdout)
        self.assertNotIn("Optional directories missing", result.stdout)

    def test_verify_update_reads_only_first_frontmatter_block(self) -> None:
        skill_dir = make_skill(
            self.tmp,
            "body-fences",
            "---\n"
            "name: body-fences\n"
            f"description: {GOOD_DESCRIPTION}\n"
            "---\n\n"
            "# Body\n\n"
            "---\n"
            "not: [valid: yaml\n"
            f"description: {GOOD_DESCRIPTION} EXTRA_FROM_BODY\n"
            "---\n",
        )
        expected_fm = f"name: body-fences\ndescription: {GOOD_DESCRIPTION}\n"
        result = self.run_script(VERIFY_UPDATE, str(skill_dir), env=self.make_stub_yq_env(expected_fm))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("YAML frontmatter is valid", result.stdout)
        self.assertIn("Description length is", result.stdout)
        self.assertIn("Verification Summary", result.stdout)

    def test_verify_update_accepts_crlf_frontmatter(self) -> None:
        skill_dir = make_skill(
            self.tmp,
            "crlf-skill",
            f"---\r\nname: crlf-skill\r\ndescription: {GOOD_DESCRIPTION}\r\n---\r\n\r\n# Body\r\n".encode("utf-8"),
        )
        expected_fm = f"name: crlf-skill\ndescription: {GOOD_DESCRIPTION}\n"
        for label, env in [("default", None), ("with-yq", self.make_stub_yq_env(expected_fm))]:
            with self.subTest(mode=label):
                result = self.run_script(VERIFY_UPDATE, str(skill_dir), env=env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("Verification Summary", result.stdout)
                self.assertIn("Description length is", result.stdout)

    def test_verify_update_rejects_missing_fences(self) -> None:
        cases = [
            ("missing-opening", f"name: no-open\ndescription: {GOOD_DESCRIPTION}\n---\n\n# Body\n"),
            ("missing-closing", f"---\nname: no-close\ndescription: {GOOD_DESCRIPTION}\n\n# Body\n"),
            ("empty-file", ""),
        ]
        for name, content in cases:
            with self.subTest(case=name):
                skill_dir = make_skill(self.tmp, name, content)
                result = self.run_script(VERIFY_UPDATE, str(skill_dir))
                self.assertEqual(result.returncode, 1)
                self.assertIn("Verification Summary", result.stdout)
                self.assertIn("YAML frontmatter", result.stdout)
                self.assertIn("No description found in frontmatter", result.stdout)

        empty_fm = make_skill(self.tmp, "empty-frontmatter", "---\n---\n\n# Body\n")
        result = self.run_script(VERIFY_UPDATE, str(empty_fm), env=self.make_stub_yq_env(""))
        self.assertEqual(result.returncode, 1)
        self.assertIn("Verification Summary", result.stdout)
        self.assertIn("Invalid YAML frontmatter", result.stdout)
        self.assertIn("No description found in frontmatter", result.stdout)

    def test_extract_yaml_stops_at_first_closing_fence(self) -> None:
        skill_dir = make_skill(
            self.tmp,
            "extract-body-fences",
            "---\n"
            "name: demo\n"
            "description: Short description.\n"
            "---\n\n"
            "# Body\n\n"
            "---\n"
            "leaked_key: should_not_appear\n"
            "---\n",
        )
        result = self.run_script(EXTRACT_YAML, str(skill_dir))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "name: demo\ndescription: Short description.\n")

    def test_extract_yaml_preserves_normal_and_empty_frontmatter(self) -> None:
        normal = make_skill(
            self.tmp,
            "normal-fm",
            "---\nname: demo\n\ndescription: >-\n  Multiline\n  text.\n---\n\n# Body\n",
        )
        result = self.run_script(EXTRACT_YAML, str(normal))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "name: demo\n\ndescription: >-\n  Multiline\n  text.\n")

        empty = make_skill(self.tmp, "empty-fm", "---\n---\n# Body\n")
        result_empty = self.run_script(EXTRACT_YAML, str(empty))
        self.assertEqual(result_empty.returncode, 0, result_empty.stderr)
        self.assertEqual(result_empty.stdout, "")

    def test_extract_yaml_accepts_crlf_frontmatter(self) -> None:
        skill_dir = make_skill(
            self.tmp,
            "crlf-extract",
            b"---\r\nname: demo\r\ndescription: ok\r\n---\r\n\r\n# Body\r\n---\r\nbody: true\r\n---\r\n",
        )
        result = self.run_script(EXTRACT_YAML, str(skill_dir))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "name: demo\ndescription: ok\n")

    def test_extract_yaml_rejects_missing_opening_or_closing_fence(self) -> None:
        cases = [
            ("no-opening-with-body-fences", "# Heading\n\n---\nfoo: bar\n---\n"),
            ("no-closing-fence", "---\nname: demo\ndescription: unclosed\n# Body\n"),
            ("only-opening-fence", "---\n"),
            ("empty-file", ""),
        ]
        for name, content in cases:
            with self.subTest(case=name):
                skill_dir = make_skill(self.tmp, name, content)
                result = self.run_script(EXTRACT_YAML, str(skill_dir))
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertIn("Error:", result.stderr)


if __name__ == "__main__":
    unittest.main()
