#!/usr/bin/env python3
import runpy
import subprocess
import sys
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/citation-verification/scripts'
VERIFIER = SCRIPTS / 'verify-citations.py'
CONTROLS = """@CONTROL{apsrev42Control, author="08", title="0", pages="1", year="1"}
@IEEEtranBSTCTL{style, CTLuse_forced_etal = "yes"}
"""
MIXED = """@string{label = "Project site"}
@misc{paper, title = {A paper}}
@Online{web, title = label}
@DATASET{data, title = {Measurements}, xdata = {common}}
@xdata{common, year = {2025}}
@artcle{typo, title = {Typo}}
""" + CONTROLS


@unittest.skipUnless(find_spec('bibtexparser'), 'requires bibtexparser')
class BibLaTeXEntriesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bib = Path(tmp.name) / 'references.bib'

    def check_reader(self, load):
        for source, expected in [
            (CONTROLS, []),
            (MIXED, [('paper', 'misc', 'A paper'), ('web', 'online', 'Project site'),
                     ('data', 'dataset', 'Measurements')]),
            ('@CONTROL{style, author=unknown}\n@booklet{guide, title={Guide}}',
             [('guide', 'booklet', 'Guide')]),
        ]:
            with self.subTest(source=source):
                self.bib.write_text(source, encoding='utf-8')
                entries = load(str(self.bib))
                self.assertEqual([(e['ID'], e['ENTRYTYPE'], e.get('title')) for e in entries], expected)

    def test_format_checker_reads_only_references(self):
        checker = runpy.run_path(str(SCRIPTS / 'format-checker.py'))
        self.check_reader(checker['load_bibtex_file'])

    @unittest.skipUnless(find_spec('requests'), 'requires requests')
    def test_verifier_reads_only_references(self):
        self.check_reader(runpy.run_path(str(VERIFIER))['load_bibtex'])

    def verify(self, bib, tex):
        self.bib.write_text(bib, encoding='utf-8')
        self.bib.with_suffix('.tex').write_text(tex, encoding='utf-8')
        return subprocess.run(
            [sys.executable, '-X', 'utf8', '-B', str(VERIFIER), self.bib.name,
             '--format-only', '--check-latex', '--output', self.bib.with_suffix('.md').name],
            cwd=self.bib.parent, capture_output=True, encoding='utf-8',
        )

    @unittest.skipUnless(find_spec('requests'), 'requires requests')
    def test_mixed_library_checks_only_citation_keys(self):
        result = self.verify(MIXED, r'\cite{paper,web,missing}')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('找到 3 个引用条目', result.stdout)
        self.assertIn('未定义的引用 (1): missing', result.stdout)
        self.assertIn('未使用的引用 (1): data', result.stdout)

    @unittest.skipUnless(find_spec('requests'), 'requires requests')
    def test_style_controls_alone_do_not_produce_a_report(self):
        result = self.verify(CONTROLS, '')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('找到 0 个引用条目', result.stdout)
        self.assertFalse(self.bib.with_suffix('.md').exists())


if __name__ == '__main__':
    unittest.main()
