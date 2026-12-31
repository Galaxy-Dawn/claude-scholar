"""Test merge-base diff sizing in skills/code-review-excellence/scripts/pr-analyzer.py."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PR_ANALYZER = (
    Path(__file__).resolve().parents[1]
    / 'skills/code-review-excellence/scripts/pr-analyzer.py'
)


class PrAnalyzerTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '--quiet', '-b', 'main')
        self.git('config', 'user.name', 'Test User')
        self.git('config', 'user.email', 'test@example.com')
        self.git('config', 'commit.gpgsign', 'false')

    def git(self, *args: str, cwd: Path | None = None) -> str:
        result = subprocess.run(
            ['git', '-C', str(cwd or self.repo), *args],
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout

    def commit_file(self, rel_path: str, content: str | bytes, message: str) -> None:
        path = self.repo / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding='utf-8')
        self.git('add', rel_path)
        self.git('commit', '--quiet', '-m', message)

    def run_analyzer(self, *args: str, repo: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, '-B', str(PR_ANALYZER), '--repo', str(repo or self.repo), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def parse_output(self, output: str) -> dict[str, int]:
        parsed: dict[str, int] = {}
        for line in output.strip().splitlines():
            key, value = line.split('=', 1)
            parsed[key] = int(value)
        return parsed

    def test_moved_base_uses_merge_base(self) -> None:
        self.commit_file('README.md', 'hello\n', 'initial')
        self.git('checkout', '--quiet', '-b', 'feature')
        self.commit_file('feature.py', "print('hi')\n", 'add feature')

        self.git('checkout', '--quiet', 'main')
        big_content = '\n'.join(f'line {i}' for i in range(500)) + '\n'
        self.commit_file('big.txt', big_content, 'main adds big file')

        result = self.run_analyzer('--base', 'main', '--head', 'feature')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.parse_output(result.stdout), {'files': 1, 'added': 1, 'deleted': 0})

    def test_unmoved_base_matches_direct_diff(self) -> None:
        self.commit_file('a.txt', 'one\ntwo\nthree\n', 'add a')
        self.commit_file('b.txt', 'keep\n', 'add b')
        self.git('checkout', '--quiet', '-b', 'feature')
        self.commit_file('a.txt', 'one\nchanged\n', 'edit a')
        self.commit_file('c.txt', 'new1\nnew2\n', 'add c')

        result = self.run_analyzer('--base', 'main', '--head', 'feature')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.parse_output(result.stdout), {'files': 2, 'added': 3, 'deleted': 2})

    def test_defaults_on_linear_history(self) -> None:
        self.commit_file('a.txt', 'line1\nline2\n', 'c1')
        self.commit_file('b.txt', 'b1\n', 'c2')
        (self.repo / 'a.txt').write_text('line1\n', encoding='utf-8')
        (self.repo / 'c.txt').write_text('c1\nc2\n', encoding='utf-8')
        self.git('add', 'a.txt', 'c.txt')
        self.git('commit', '--quiet', '-m', 'c3')

        result = self.run_analyzer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.parse_output(result.stdout), {'files': 2, 'added': 2, 'deleted': 1})

    def test_rename_file(self) -> None:
        self.commit_file('before.txt', 'one\ntwo\nthree\nfour\nfive\n', 'add before')
        self.git('checkout', '--quiet', '-b', 'feature')
        self.git('mv', 'before.txt', 'after.txt')
        self.git('commit', '--quiet', '-m', 'rename file')

        result = self.run_analyzer('--base', 'main', '--head', 'feature')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.parse_output(result.stdout), {'files': 1, 'added': 0, 'deleted': 0})

    def test_rename_with_edit(self) -> None:
        self.commit_file('before.txt', 'one\ntwo\nthree\nfour\nfive\n', 'add before')
        self.git('checkout', '--quiet', '-b', 'feature')
        self.git('mv', 'before.txt', 'after.txt')
        self.commit_file('after.txt', 'one\ntwo\nthree\nfour\nfive\nsix\n', 'rename and edit')

        result = self.run_analyzer('--base', 'main', '--head', 'feature')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.parse_output(result.stdout), {'files': 1, 'added': 1, 'deleted': 0})

    def test_binary_file(self) -> None:
        self.commit_file('existing.bin', b'\x00\x01\x02\x03', 'add binary')
        self.git('checkout', '--quiet', '-b', 'feature')
        self.commit_file('existing.bin', b'\x00\x01\x02\xff\xfe', 'modify binary')
        self.commit_file('added.bin', b'\xff\x00\xab', 'add binary')

        result = self.run_analyzer('--base', 'main', '--head', 'feature')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.parse_output(result.stdout), {'files': 2, 'added': 0, 'deleted': 0})

    def test_filenames_with_spaces_and_non_ascii(self) -> None:
        self.commit_file('README.md', 'base\n', 'initial')
        self.git('checkout', '--quiet', '-b', 'feature')
        self.commit_file('notes with spaces.txt', 's1\ns2\n', 'add spaced file')
        self.commit_file('研究笔记.md', '第一行\n第二行\n第三行\n', 'add utf8 file')

        result = self.run_analyzer('--base', 'main', '--head', 'feature')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.parse_output(result.stdout), {'files': 2, 'added': 5, 'deleted': 0})

    def test_no_merge_base_exits_nonzero_with_message(self) -> None:
        self.commit_file('a.txt', 'a\n', 'main init')

        other = self.root / 'other'
        other.mkdir()
        self.git('init', '--quiet', '-b', 'main', cwd=other)
        self.git('config', 'user.name', 'Test User', cwd=other)
        self.git('config', 'user.email', 'test@example.com', cwd=other)
        self.git('config', 'commit.gpgsign', 'false', cwd=other)
        (other / 'b.txt').write_text('b1\nb2\n', encoding='utf-8')
        self.git('add', 'b.txt', cwd=other)
        self.git('commit', '--quiet', '-m', 'unrelated init', cwd=other)

        self.git('fetch', '--quiet', str(other), 'main:unrelated')

        result = self.run_analyzer('--base', 'main', '--head', 'unrelated')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no merge base', result.stdout.lower())

    def test_shallow_repository_without_merge_base_reports_shallow_hint(self) -> None:
        self.commit_file('base.txt', 'base\n', 'c1')
        self.git('checkout', '--quiet', '-b', 'feature')
        self.commit_file('feat.txt', 'feat1\nfeat2\n', 'c2')
        self.git('checkout', '--quiet', 'main')
        self.commit_file('main.txt', 'main\n', 'c3')
        # Cut the history at both tips, as a clone with --depth 1 does.
        tips = self.git('rev-parse', 'main', 'feature')
        (self.repo / '.git/shallow').write_text(tips, encoding='utf-8')

        result = self.run_analyzer('--base', 'main', '--head', 'feature')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no merge base', result.stdout.lower())
        self.assertIn('shallow', result.stdout.lower())

    def test_head_behind_base_returns_zero_changes(self) -> None:
        self.commit_file('README.md', 'base\n', 'initial')
        self.git('branch', 'feature')
        self.commit_file('main.txt', 'main\n', 'main ahead')

        result = self.run_analyzer('--base', 'main', '--head', 'feature')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.parse_output(result.stdout), {'files': 0, 'added': 0, 'deleted': 0})

    def test_help_describes_merge_base_comparison(self) -> None:
        result = self.run_analyzer('--help')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('merge base', result.stdout.lower())


if __name__ == '__main__':
    unittest.main(verbosity=2)
