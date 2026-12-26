#!/usr/bin/env python3
import subprocess
import sys
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'skills/citation-verification/scripts/verify-citations.py'


@unittest.skipUnless(find_spec('bibtexparser') and find_spec('requests'),
                     'requires bibtexparser and requests')
class CitationInputsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def verify(self, path):
        return subprocess.run(
            [sys.executable, '-X', 'utf8', '-B', str(SCRIPT), str(path), '--format-only', '--check-latex'],
            capture_output=True, encoding='utf-8',
        )

    def test_tex_input_loads_the_matching_bibliography(self):
        tex = self.root / 'paper.tex'
        tex.write_text(r'\cite{found,missing}', encoding='utf-8')
        tex.with_suffix('.bib').write_text(
            '@misc{found, title={One}}\n@misc{unused, title={Two}}', encoding='utf-8')
        result = self.verify(tex)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('未定义的引用 (1): missing', result.stdout)
        self.assertIn('未使用的引用 (1): unused', result.stdout)

    def test_bib_input_only_replaces_the_last_suffix(self):
        bib = self.root / 'old.bib.files' / 'paper.v2.bib'
        bib.parent.mkdir()
        bib.write_text('@misc{found, title={One}}', encoding='utf-8')
        bib.with_suffix('.tex').write_text(r'\cite{found}', encoding='utf-8')
        result = self.verify(bib)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('LaTeX 引用与 BibTeX 完全一致', result.stdout)

    def test_missing_companion_is_not_silently_skipped(self):
        for name, content, missing in [('first.bib', '@misc{x, title={X}}', 'first.tex'),
                                       ('second.tex', r'\cite{x}', 'second.bib')]:
            with self.subTest(name=name):
                path = self.root / name
                path.write_text(content, encoding='utf-8')
                result = self.verify(path)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(missing, result.stdout + result.stderr)
                self.assertNotIn('Traceback', result.stderr)

    def test_no_entries_does_not_report_success_or_divide_by_zero(self):
        bib = self.root / 'empty.bib'
        bib.write_text('% No records', encoding='utf-8')
        bib.with_suffix('.tex').write_text(r'\cite{missing}', encoding='utf-8')
        result = self.verify(bib)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('未定义的引用 (1): missing', result.stdout)
        self.assertNotIn('Traceback', result.stderr)


if __name__ == '__main__':
    unittest.main()
