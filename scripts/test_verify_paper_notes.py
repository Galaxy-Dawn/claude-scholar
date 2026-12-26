#!/usr/bin/env python3
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

VERIFY = Path(__file__).resolve().parents[1] / 'skills/zotero-obsidian-bridge/scripts/verify_paper_notes.py'
SECTIONS = ''.join(f'\n## {heading}\n' for heading in (
    'Claim', 'Method', 'Evidence', 'Limitation', 'Direct relevance to repo', 'Relation to other papers',
))


def paper_note(key_line: str, body: str = '') -> str:
    return (
        f'---\ntype: paper\nproject: demo\ntitle: "Demo"\n{key_line}\n'
        'linked_knowledge: []\npaper_relationships: []\nupdated: 2026-12-01T00:00:00Z\n---\n'
        f'# Demo\n{SECTIONS}{body}'
    )


class VerifyPaperNotesTest(unittest.TestCase):
    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory(prefix='scholar-verify-')
        self.addCleanup(workspace.cleanup)
        self.papers = Path(workspace.name) / 'Sources' / 'Papers'
        self.papers.mkdir(parents=True)

    def verify(self, *keys: str, strict: bool = False) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, '-B', str(VERIFY), '--papers-dir', str(self.papers),
             '--expected-zotero-keys', ','.join(keys),
             *(['--strict-missing-zotero-key'] if strict else [])],
            capture_output=True, text=True, encoding='utf-8',
        )

    def test_yaml_quote_styles_and_bom_count_as_coverage(self) -> None:
        (self.papers / 'Single.md').write_text(paper_note("zotero_key: 'AAAAAAAA'"), encoding='utf-8')
        (self.papers / 'Double.md').write_text(paper_note('zotero_key: "BBBBBBBB"'), encoding='utf-8')
        (self.papers / 'Plain.md').write_text(paper_note('zotero_key: CCCCCCCC  # imported'), encoding='utf-8')
        (self.papers / 'Bom.md').write_text('\ufeff' + paper_note('zotero_key: DDDDDDDD'), encoding='utf-8')
        result = self.verify('AAAAAAAA', 'BBBBBBBB', 'CCCCCCCC', 'DDDDDDDD')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('Covered Zotero keys: 4 / 4', result.stdout)

    def test_key_quoted_in_the_body_is_not_a_second_identity(self) -> None:
        (self.papers / 'Paper.md').write_text(paper_note('zotero_key: "AAAAAAAA"'), encoding='utf-8')
        quoted = paper_note('zotero_key: "BBBBBBBB"', '\n```yaml\nzotero_key: "AAAAAAAA"\n```\n')
        (self.papers / 'Follow-up.md').write_text(quoted, encoding='utf-8')
        draft = '---\ntype: paper\ntitle: "Draft"\n---\n# Draft\nzotero_key: "AAAAAAAA"\n'
        (self.papers / 'Draft.md').write_text(draft, encoding='utf-8')
        result = self.verify('AAAAAAAA', 'BBBBBBBB')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn('duplicate zotero_key', result.stdout)
        self.assertIn('- Draft.md', result.stdout)

        strict = self.verify('AAAAAAAA', 'BBBBBBBB', strict=True)
        self.assertEqual(strict.returncode, 1)
        self.assertIn('Draft.md: missing zotero_key', strict.stdout)

    def test_real_duplicate_keys_still_fail(self) -> None:
        (self.papers / 'A.md').write_text(paper_note("zotero_key: 'AAAAAAAA'"), encoding='utf-8')
        (self.papers / 'B.md').write_text(paper_note('zotero_key: AAAAAAAA'), encoding='utf-8')
        result = self.verify('AAAAAAAA')
        self.assertEqual(result.returncode, 1)
        self.assertIn('B.md: duplicate zotero_key AAAAAAAA also used by A.md', result.stdout)


if __name__ == '__main__':
    unittest.main()
