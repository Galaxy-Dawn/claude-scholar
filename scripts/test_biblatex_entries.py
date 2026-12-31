#!/usr/bin/env python3
import importlib.util
import io
import runpy
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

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


class FormatCheckerAuthorTest(unittest.TestCase):
    @staticmethod
    def load_checker():
        bibtexparser = types.ModuleType('bibtexparser')
        bparser = types.ModuleType('bibtexparser.bparser')
        bparser.BibTexParser = object
        bibtexparser.bparser = bparser
        stubs = {'bibtexparser': bibtexparser, 'bibtexparser.bparser': bparser}
        spec = importlib.util.spec_from_file_location('format_checker', SCRIPTS / 'format-checker.py')
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, stubs), redirect_stdout(io.StringIO()):
            spec.loader.exec_module(module)
        return module

    def test_and_others_does_not_trigger_inconsistent_author_warning(self):
        checker = self.load_checker()
        for author in (
            'Vaswani, Ashish and Shazeer, Noam and others',
            'Vaswani, Ashish and Shazeer, Noam and Others',
            'Ashish Vaswani and Noam Shazeer and others',
            'Vaswani, Ashish and\n  Shazeer, Noam and others',
        ):
            with self.subTest(author=author):
                errors = checker.check_field_formats({'ID': 'k', 'ENTRYTYPE': 'misc', 'author': author})
                self.assertEqual(errors, [])

    def test_braced_corporate_author_does_not_trigger_inconsistent_author_warning(self):
        checker = self.load_checker()
        for author in (
            'Doe, Jane and {National Institute of Standards and Technology}',
            'Doe, Jane and {Research and Development}',
            'John Smith and {World Health Organization}',
            '{National Institute of Standards and Technology} and Doe, Jane',
        ):
            with self.subTest(author=author):
                errors = checker.check_field_formats({'ID': 'k', 'ENTRYTYPE': 'misc', 'author': author})
                self.assertEqual(errors, [])

    def test_cross_entry_consistency_skips_others_and_braced_authors(self):
        checker = self.load_checker()
        entries = [
            {'ID': 'k1', 'ENTRYTYPE': 'misc', 'author': '{Research and Development} and Doe, Jane'},
            {'ID': 'k2', 'ENTRYTYPE': 'misc', 'author': 'Smith, John and others'},
            {'ID': 'k3', 'ENTRYTYPE': 'misc', 'author': '{National Institute of Standards and Technology}'},
        ]
        self.assertEqual(checker.check_consistency(entries), [])

    def test_cross_entry_consistency_ignores_single_authors(self):
        checker = self.load_checker()
        entries = [{'ID': 'k1', 'ENTRYTYPE': 'misc', 'author': 'Vaswani, Ashish and Shazeer, Noam'}]
        for author in ('OpenAI', 'John Smith'):
            with self.subTest(author=author):
                single = {'ID': 'k2', 'ENTRYTYPE': 'misc', 'author': author}
                self.assertEqual(checker.check_consistency([*entries, single]), [])
        mixed = {'ID': 'k3', 'ENTRYTYPE': 'misc', 'author': 'John Smith and Jane Doe'}
        self.assertEqual(len(checker.check_consistency([*entries, mixed])), 1)

    def test_genuinely_mixed_author_formats_still_warn(self):
        checker = self.load_checker()
        for author in (
            'Doe, Jane and John Smith',
            '{de la} Cruz, Maria and John Smith',
            '{National Institute} of {Technology} and Doe, Jane',
        ):
            with self.subTest(author=author):
                errors = checker.check_field_formats({'ID': 'k', 'ENTRYTYPE': 'misc', 'author': author})
                self.assertEqual([(e.level.value, e.message) for e in errors], [('warning', '作者名格式不一致')])

        cross_entries = [
            {'ID': 'k1', 'ENTRYTYPE': 'misc', 'author': 'Doe, Jane and Smith, John'},
            {'ID': 'k2', 'ENTRYTYPE': 'misc', 'author': 'Alice Brown and Bob Lee'},
        ]
        self.assertEqual(
            [(e.level.value, e.message) for e in checker.check_consistency(cross_entries)],
            [('warning', '不同条目使用了不同的作者名格式')],
        )


if __name__ == '__main__':
    unittest.main()
