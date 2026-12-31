#!/usr/bin/env python3
"""Tests for config.toml PreToolUse matcher and hooks/security-guard.sh."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GUARD = REPO_ROOT / 'hooks' / 'security-guard.sh'
CONFIG = REPO_ROOT / 'config.toml'
EXPECTED_MATCHER = '^(Bash|Shell|Write|WriteFile|Edit|StrReplaceFile)$'


def _read_pretool_matcher() -> str:
    text = CONFIG.read_text(encoding='utf-8')
    try:
        import tomllib  # type: ignore[import-not-found]
        data = tomllib.loads(text)
        for hook in data.get('hooks', []):
            if hook.get('event') == 'PreToolUse':
                return str(hook.get('matcher', ''))
        raise AssertionError('PreToolUse hook not found in config.toml')
    except ImportError:
        pass

    in_pretool = False
    for line in text.splitlines():
        s = line.strip()
        if s == '[[hooks]]':
            in_pretool = False
        elif s == 'event = "PreToolUse"':
            in_pretool = True
        elif in_pretool and s.startswith('matcher = '):
            return s.split('=', 1)[1].strip().strip('"').strip("'")
    raise AssertionError('PreToolUse matcher not found in config.toml')


class SecurityGuardTest(unittest.TestCase):
    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory(prefix='scholar-guard-')
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.home = self.root / 'home'
        self.home.mkdir()
        self.repo_in_home = self.home / 'project'
        self.repo_in_home.mkdir()
        subprocess.run(['git', 'init', '--quiet', str(self.repo_in_home)], check=True)

        self.workspace = self.root / 'work'
        self.repo_ext = self.workspace / 'repo'
        self.repo_ext.mkdir(parents=True)
        subprocess.run(['git', 'init', '--quiet', str(self.repo_ext)], check=True)
        self.sibling_ext = self.workspace / 'repo-other'
        self.sibling_ext.mkdir()

        self.sibling_in_home = self.home / 'project-other'
        self.sibling_in_home.mkdir()

        self.repo_meta = self.root / 'proj[1'
        self.repo_meta.mkdir()

        self.repo_space = self.root / 'my repo 论文 (v1)'
        self.repo_space.mkdir()
        subprocess.run(['git', 'init', '--quiet', str(self.repo_space)], check=True)

        self.nongit = self.root / 'plain-dir'
        self.nongit.mkdir()

        # Symlink layout mirroring macOS /var -> /private/var
        self.mac_real = self.root / 'mac-real'
        self.mac_repo = self.mac_real / 'var' / 'folders' / 'ab' / 'repo'
        self.mac_repo.mkdir(parents=True)
        subprocess.run(['git', 'init', '--quiet', str(self.mac_repo)], check=True)
        self.mac_var_link = self.root / 'mac-var-link'
        self.mac_var_link.symlink_to(self.mac_real / 'var')

    def _env(self, home: Path | None = None, tmpdir: str | None = '') -> dict[str, str]:
        env = os.environ.copy()
        env['HOME'] = str(home or self.home)
        env['KIMI_HOME'] = str((home or self.home) / '.kimi-code')
        if tmpdir is None:
            env.pop('TMPDIR', None)
        else:
            env['TMPDIR'] = tmpdir
        return env

    def _run_guard(self, cwd: str, tool_name: str, tool_input: dict,
                   home: Path | None = None, tmpdir: str | None = '') -> subprocess.CompletedProcess:
        payload = {
            'hook_event_name': 'PreToolUse',
            'session_id': 'session_test',
            'cwd': cwd,
            'tool_name': tool_name,
            'tool_input': tool_input,
        }
        return subprocess.run(
            ['bash', str(GUARD)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            encoding='utf-8',
            env=self._env(home=home, tmpdir=tmpdir),
            timeout=10,
        )

    def test_config_matcher_matches_kimi_and_legacy_tools_only(self) -> None:
        matcher = _read_pretool_matcher()
        self.assertEqual(matcher, EXPECTED_MATCHER)

        should_match = ['Bash', 'Shell', 'Write', 'WriteFile', 'Edit', 'StrReplaceFile']
        should_not_match = ['Read', 'Glob', 'Grep', 'BashOutput', 'MyWrite', 'Write2', 'EditFile']

        node = shutil.which('node')
        if node:
            js = (
                'const m = process.argv[1];'
                'const names = JSON.parse(process.argv[2]);'
                'console.log(JSON.stringify(Object.fromEntries('
                'names.map((n) => [n, new RegExp(m).test(n)])'
                ')));'
            )
            res = subprocess.run(
                [node, '-e', js, matcher, json.dumps(should_match + should_not_match)],
                capture_output=True, text=True, check=True,
            )
            matched = json.loads(res.stdout)
            for name in should_match:
                self.assertTrue(matched[name], f'expected matcher to match {name}')
            for name in should_not_match:
                self.assertFalse(matched[name], f'expected matcher not to match {name}')
        else:
            compiled = re.compile(matcher)
            for name in should_match:
                self.assertIsNotNone(compiled.search(name))
            for name in should_not_match:
                self.assertIsNone(compiled.search(name))

    def test_bash_and_shell_system_rm_patterns_blocked(self) -> None:
        blocked_commands = [
            'rm -rf /etc',
            'rm -r /etc',
            'rm -fr /usr/lib',
            'rm -r -f /etc',
            'rm -f /etc/hosts',
            'rm -rf -- /sbin/init',
            'rm -rf /',
            'rm --no-preserve-root -rf /',
            'rm -rf /home/alice',
            'rm -rf /Users/alice',
            'echo start\nrm -rf /etc',
        ]
        for tool in ('Bash', 'Shell'):
            for cmd in blocked_commands:
                with self.subTest(tool=tool, cmd=cmd):
                    res = self._run_guard(str(self.repo_in_home), tool, {'command': cmd})
                    self.assertEqual(res.returncode, 2, res.stderr)
                    self.assertEqual(res.stdout, '')
                    self.assertIn('Catastrophic command detected', res.stderr)

    def test_bash_allow_and_confirm_unchanged(self) -> None:
        for tool in ('Bash', 'Shell'):
            for cmd in ('ls -la', 'git status'):
                with self.subTest(tool=tool, cmd=cmd):
                    res = self._run_guard(str(self.repo_in_home), tool, {'command': cmd})
                    self.assertEqual(res.returncode, 0, res.stderr)
                    self.assertEqual(res.stdout, '')
                    self.assertEqual(res.stderr, '')

        non_system_rm = self._run_guard(str(self.repo_in_home), 'Bash', {'command': 'rm -rf /etc-backup'})
        self.assertEqual(non_system_rm.returncode, 0)
        data = json.loads(non_system_rm.stdout)
        self.assertEqual(data['hookSpecificOutput']['permissionDecision'], 'confirm')

        force_push = self._run_guard(str(self.repo_in_home), 'Bash', {'command': 'git push --force origin main'})
        self.assertEqual(force_push.returncode, 0)
        data = json.loads(force_push.stdout)
        self.assertEqual(data['hookSpecificOutput']['permissionDecision'], 'confirm')

    def test_write_and_edit_system_paths_and_traversal_blocked(self) -> None:
        cases = [
            ('Write', {'path': '/etc/hosts'}),
            ('Edit', {'path': '/etc/hosts'}),
            ('Write', {'path': '/private/etc/hosts'}),
            ('Write', {'path': '/tmp/../etc/hosts'}),
            ('Write', {'path': '../../outside'}),
            ('Edit', {'path': '../../outside'}),
            ('Write', {'path': '/opt/outside.txt'}),
        ]
        for tool, tool_input in cases:
            with self.subTest(tool=tool, tool_input=tool_input):
                res = self._run_guard(str(self.repo_in_home), tool, tool_input)
                self.assertEqual(res.returncode, 2, res.stdout)
                self.assertEqual(res.stdout, '')

        # Sibling prefix outside home and /tmp must be denied (no ^$repo_root prefix bypass)
        res = self._run_guard('/work/repo', 'Write', {'path': '/work/repo-other/file.txt'})
        self.assertEqual(res.returncode, 2, res.stdout)
        self.assertEqual(res.stdout, '')

        # Sibling of a repo inside $HOME must be confirmed as outside repo, not silently allowed
        sib_home = self._run_guard(str(self.repo_in_home), 'Write', {'path': str(self.sibling_in_home / 'file.txt')})
        self.assertEqual(sib_home.returncode, 0, sib_home.stderr)
        data = json.loads(sib_home.stdout)
        self.assertEqual(data['hookSpecificOutput']['permissionDecision'], 'confirm')
        self.assertIn('~/project-other/file.txt', data['hookSpecificOutput']['permissionDecisionReason'])

    def test_write_and_edit_sensitive_files_emit_clean_json(self) -> None:
        for tool in ('Write', 'Edit'):
            res = self._run_guard(str(self.repo_in_home), tool, {'path': '.env'})
            self.assertEqual(res.returncode, 0, res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data['hookSpecificOutput']['permissionDecision'], 'confirm')
            self.assertIn('.env', data['hookSpecificOutput']['permissionDecisionReason'])

    def test_ordinary_work_is_not_false_blocked_and_stdout_stays_clean(self) -> None:
        allow_cases = [
            ('in repo relative', str(self.repo_in_home), {'path': 'notes.md'}),
            ('in repo subdir', str(self.repo_in_home), {'path': 'sub/dir/notes.md'}),
            ('spaces and non-ASCII repo', str(self.repo_space), {'path': 'sub/论文.md'}),
            ('regex metachar in path', str(self.repo_meta), {'path': 'file.txt'}),
            ('new file missing parent', str(self.repo_in_home), {'path': 'newdir/sub/file.txt'}),
            ('repo outside HOME', str(self.repo_ext), {'path': 'notes.md'}),
            ('non-git directory', str(self.nongit), {'path': 'notes.md'}),
            ('macOS /private/var string inside repo', '/private/var/folders/ab/cd/T/repo', {'path': 'notes.md'}),
            ('symlinked cwd to physical repo', str(self.mac_var_link / 'folders' / 'ab' / 'repo'), {'path': 'notes.md'}),
            ('container working directory /', '/', {'path': 'app/main.py'}),
            ('missing path', str(self.repo_in_home), {'content': 'hello'}),
        ]
        for label, cwd, tool_input in allow_cases:
            with self.subTest(case=label):
                res = self._run_guard(cwd, 'Write', tool_input)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(res.stdout, '', f'unexpected stdout for {label}: {res.stdout!r}')
                self.assertEqual(res.stderr, '')

        system_file = self._run_guard('/', 'Write', {'path': 'etc/hosts'})
        self.assertEqual(system_file.returncode, 2, system_file.stdout)

        # File in /tmp from a repo in $HOME should confirm (not hard-block)
        tmp_write = self._run_guard(str(self.repo_in_home), 'Write', {'path': '/tmp/scratch.txt'})
        self.assertEqual(tmp_write.returncode, 0, tmp_write.stderr)
        data = json.loads(tmp_write.stdout)
        self.assertEqual(data['hookSpecificOutput']['permissionDecision'], 'confirm')
        self.assertIn('/tmp/scratch.txt', data['hookSpecificOutput']['permissionDecisionReason'])

        # macOS /private/var sibling path outside repo & home is denied
        mac_sib = self._run_guard('/private/var/folders/ab/cd/T/repo', 'Write', {
            'path': '/private/var/folders/ab/cd/T/repo-other/notes.md',
        })
        self.assertEqual(mac_sib.returncode, 2, mac_sib.stdout)
        self.assertEqual(mac_sib.stdout, '')

    def test_legacy_file_path_fallback_and_invalid_json(self) -> None:
        res = self._run_guard(str(self.repo_in_home), 'WriteFile', {'file_path': '.env'})
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data['hookSpecificOutput']['permissionDecision'], 'confirm')

        res2 = self._run_guard(str(self.repo_in_home), 'StrReplaceFile', {'file_path': 'notes.md'})
        self.assertEqual(res2.returncode, 0, res2.stderr)
        self.assertEqual(res2.stdout, '')

        bad = subprocess.run(
            ['bash', str(GUARD)],
            input='not json',
            capture_output=True,
            text=True,
            encoding='utf-8',
            env=self._env(),
            timeout=10,
        )
        self.assertEqual(bad.returncode, 0)
        self.assertEqual(bad.stdout, '')


if __name__ == '__main__':
    unittest.main()
