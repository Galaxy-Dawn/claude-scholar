#!/usr/bin/env python3
"""Regression tests for linked skill resources and pr-analyzer merge-base diffing."""

import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PR_ANALYZER = ROOT / "skills/code-review-excellence/scripts/pr-analyzer.py"

RESOURCE_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])"
    r"((?:references|scripts|examples|assets)/[A-Za-z0-9._/-]+)"
)

SKILLS_WITH_BUNDLED_RESOURCES = [
    "skills/bug-detective/SKILL.md",
    "skills/code-review-excellence/SKILL.md",
    "skills/writing-anti-ai/SKILL.md",
]

ADDED_RESOURCE_FILES = [
    "skills/bug-detective/references/debugging-tools.md",
    "skills/bug-detective/references/javascript-errors.md",
    "skills/code-review-excellence/assets/pr-review-template.md",
    "skills/code-review-excellence/assets/review-checklist.md",
    "skills/code-review-excellence/references/code-review-best-practices.md",
    "skills/code-review-excellence/references/common-bugs-checklist.md",
    "skills/code-review-excellence/references/security-review-guide.md",
    "skills/code-review-excellence/scripts/pr-analyzer.py",
    "skills/writing-anti-ai/references/phrases-to-cut.md",
    "skills/writing-anti-ai/references/wikipedia-source.md",
]


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )


class SkillResourcesTest(unittest.TestCase):
    def test_linked_resource_files_exist(self) -> None:
        missing: list[str] = []
        for rel_skill in SKILLS_WITH_BUNDLED_RESOURCES:
            skill_md = ROOT / rel_skill
            text = skill_md.read_text(encoding="utf-8")
            found = set()
            for match in RESOURCE_PATH_RE.finditer(text):
                rel_path = match.group(1).rstrip(".,;:)'\"`")
                found.add(rel_path)
            self.assertTrue(found, f"expected resource links in {rel_skill}")
            for rel_path in sorted(found):
                if not (skill_md.parent / rel_path).is_file():
                    missing.append(f"{rel_skill}: {rel_path}")
        self.assertEqual(missing, [])

    def test_installer_copies_added_skill_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            project.mkdir()
            result = subprocess.run(
                ["node", str(ROOT / "scripts/install.cjs"), "install", str(project)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            opencode_dir = project / ".opencode"
            manifest = set(
                (opencode_dir / ".opencode-scholar-manifest.txt")
                .read_text(encoding="utf-8")
                .splitlines()
            )
            for rel in ADDED_RESOURCE_FILES:
                installed = opencode_dir / rel
                self.assertTrue(installed.is_file(), f"missing installed file: {rel}")
                self.assertIn(rel, manifest, f"missing from manifest: {rel}")
            installed_analyzer = (
                opencode_dir / "skills/code-review-excellence/scripts/pr-analyzer.py"
            )
            if os.name == "posix":
                mode = installed_analyzer.stat().st_mode
                self.assertTrue(mode & stat.S_IXUSR, "pr-analyzer.py should be executable")

    def test_pr_analyzer_ignores_commits_on_base_after_branch_point(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            git(repo, "init", "-q", "-b", "main")
            git(repo, "config", "user.name", "Test User")
            git(repo, "config", "user.email", "test@example.com")

            (repo / "a.txt").write_text("line1\n", encoding="utf-8")
            git(repo, "add", "a.txt")
            git(repo, "commit", "-q", "-m", "initial")

            git(repo, "checkout", "-q", "-b", "feat")
            (repo / "a.txt").write_text("line1\nline2\n", encoding="utf-8")
            git(repo, "add", "a.txt")
            git(repo, "commit", "-q", "-m", "feat adds one line")

            git(repo, "checkout", "-q", "main")
            (repo / "b.txt").write_text(
                "\n".join(f"base {i}" for i in range(500)) + "\n",
                encoding="utf-8",
            )
            git(repo, "add", "b.txt")
            git(repo, "commit", "-q", "-m", "main adds 500 lines after branch")

            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(PR_ANALYZER),
                    "--repo",
                    str(repo),
                    "--base",
                    "main",
                    "--head",
                    "feat",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                result.stdout.strip().splitlines(),
                ["files=1", "added=1", "deleted=0"],
            )

    def test_pr_analyzer_linear_and_noop_diffs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            git(repo, "init", "-q", "-b", "main")
            git(repo, "config", "user.name", "Test User")
            git(repo, "config", "user.email", "test@example.com")

            (repo / "a.txt").write_text("one\ntwo\n", encoding="utf-8")
            git(repo, "add", "a.txt")
            git(repo, "commit", "-q", "-m", "first")

            (repo / "a.txt").write_text("one\nthree\n", encoding="utf-8")
            git(repo, "add", "a.txt")
            git(repo, "commit", "-q", "-m", "second")

            linear = subprocess.run(
                [sys.executable, "-B", str(PR_ANALYZER), "--repo", str(repo)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(linear.returncode, 0, linear.stderr)
            self.assertEqual(
                linear.stdout.strip().splitlines(),
                ["files=1", "added=1", "deleted=1"],
            )

            noop = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(PR_ANALYZER),
                    "--repo",
                    str(repo),
                    "--base",
                    "HEAD",
                    "--head",
                    "HEAD",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(noop.returncode, 0, noop.stderr)
            self.assertEqual(
                noop.stdout.strip().splitlines(),
                ["files=0", "added=0", "deleted=0"],
            )

            help_result = subprocess.run(
                [sys.executable, "-B", str(PR_ANALYZER), "--help"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(help_result.returncode, 0, help_result.stderr)
            self.assertIn("merge base", help_result.stdout.lower())


if __name__ == "__main__":
    unittest.main()
