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


def paper_note(key_line: str, body: str = '', closing: str = '---') -> str:
    return (
        f'---\ntype: paper\nproject: demo\ntitle: "Demo"\n{key_line}\n'
        f'linked_knowledge: []\npaper_relationships: []\nupdated: 2026-12-01T00:00:00Z\n{closing}\n'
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

    def test_closing_delimiter_with_trailing_whitespace_reports_duplicate(self) -> None:
        (self.papers / 'Spaces.md').write_text(
            paper_note('zotero_key: AAAAAAAA', closing='---  '), encoding='utf-8',
        )
        (self.papers / 'Tab.md').write_text(
            paper_note('zotero_key: BBBBBBBB', closing='---\t'), encoding='utf-8',
        )
        crlf_tab = paper_note('zotero_key: CCCCCCCC', closing='---\t').replace('\n', '\r\n')
        (self.papers / 'CrlfTab.md').write_bytes(crlf_tab.encode('utf-8'))
        result = self.verify('AAAAAAAA', 'BBBBBBBB', 'CCCCCCCC', strict=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('Covered Zotero keys: 3 / 3', result.stdout)

        (self.papers / 'Plain.md').write_text(paper_note('zotero_key: AAAAAAAA'), encoding='utf-8')
        (self.papers / 'Base.md').write_text(paper_note('zotero_key: BBBBBBBB'), encoding='utf-8')
        duplicate = self.verify('AAAAAAAA', 'BBBBBBBB', 'CCCCCCCC')
        self.assertEqual(duplicate.returncode, 1, duplicate.stdout)
        self.assertIn('Spaces.md: duplicate zotero_key AAAAAAAA also used by Plain.md', duplicate.stdout)
        self.assertIn('Tab.md: duplicate zotero_key BBBBBBBB also used by Base.md', duplicate.stdout)

    def test_frontmatter_closed_at_end_of_file_is_still_checked(self) -> None:
        (self.papers / 'Paper.md').write_text(paper_note('zotero_key: AAAAAAAA'), encoding='utf-8')
        (self.papers / 'Stub.md').write_text('---\nzotero_key: AAAAAAAA\n---', encoding='utf-8')
        result = self.verify('AAAAAAAA')
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn('Stub.md: duplicate zotero_key AAAAAAAA also used by Paper.md', result.stdout)
        self.assertIn('Stub.md: missing headings', result.stdout)

    def test_frontmatter_stops_at_its_first_closing_delimiter(self) -> None:
        (self.papers / 'Paper.md').write_text(paper_note('zotero_key: AAAAAAAA'), encoding='utf-8')
        draft = '---\ntype: paper\ntitle: "Draft"\n'
        body = '# Draft\nzotero_key: AAAAAAAA\n\n---\n\nNotes after a horizontal rule.\n'
        (self.papers / 'Padded.md').write_text(f'{draft}--- \n{body}', encoding='utf-8')
        (self.papers / 'Tabbed.md').write_text(f'{draft}---\t\n{body}', encoding='utf-8')
        (self.papers / 'Empty.md').write_text(f'---\n---\n{body}', encoding='utf-8')
        result = self.verify('AAAAAAAA')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn('duplicate zotero_key', result.stdout)
        self.assertIn('- Padded.md', result.stdout)
        self.assertIn('- Tabbed.md', result.stdout)
        self.assertIn('- Empty.md', result.stdout)

    def test_body_horizontal_rules_without_frontmatter_are_ignored(self) -> None:
        (self.papers / 'Paper.md').write_text(paper_note('zotero_key: AAAAAAAA'), encoding='utf-8')
        no_frontmatter = '# Notes\n\n---\n\nzotero_key: AAAAAAAA\n\n---\n\nNotes after rules.\n'
        (self.papers / 'PlainBody.md').write_text(no_frontmatter, encoding='utf-8')
        result = self.verify('AAAAAAAA')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn('duplicate zotero_key', result.stdout)
        self.assertIn('- PlainBody.md', result.stdout)

        strict = self.verify('AAAAAAAA', strict=True)
        self.assertEqual(strict.returncode, 1, strict.stdout)
        self.assertIn('PlainBody.md: missing zotero_key', strict.stdout)
        self.assertNotIn('duplicate zotero_key', strict.stdout)

    def test_dashes_inside_frontmatter_do_not_end_frontmatter_early(self) -> None:
        note = paper_note('zotero_key: AAAAAAAA').replace('title: "Demo"', 'title: "a --- b"\n----')
        (self.papers / 'Quoted.md').write_text(note, encoding='utf-8')
        result = self.verify('AAAAAAAA', strict=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('Covered Zotero keys: 1 / 1', result.stdout)

    def test_crlf_and_bom_notes_still_work(self) -> None:
        crlf = paper_note('zotero_key: AAAAAAAA').replace('\n', '\r\n')
        (self.papers / 'Crlf.md').write_bytes(crlf.encode('utf-8'))
        (self.papers / 'Bom.md').write_text('\ufeff' + paper_note('zotero_key: BBBBBBBB'), encoding='utf-8')
        result = self.verify('AAAAAAAA', 'BBBBBBBB', strict=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('Covered Zotero keys: 2 / 2', result.stdout)

    def test_real_duplicate_keys_still_fail(self) -> None:
        (self.papers / 'A.md').write_text(paper_note("zotero_key: 'AAAAAAAA'"), encoding='utf-8')
        (self.papers / 'B.md').write_text(paper_note('zotero_key: AAAAAAAA'), encoding='utf-8')
        result = self.verify('AAAAAAAA')
        self.assertEqual(result.returncode, 1)
        self.assertIn('B.md: duplicate zotero_key AAAAAAAA also used by A.md', result.stdout)


if __name__ == '__main__':
    unittest.main()
