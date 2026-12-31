#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import io
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/citation-verification/scripts'
TEX = r'''
\citestyle{plainnat}
Prior work \citep{alpha2024,beta2023} and \citet[p.~3]{gamma2022} disagree \citep[see][Ch.~2]{delta2021}.
\parencite{epsilon2020} \textcite*{zeta2019} \cite{eta2018} \citeauthor{theta2017}
\nocite{*}
'''
KEYS = {'alpha2024', 'beta2023', 'gamma2022', 'delta2021', 'epsilon2020', 'zeta2019', 'eta2018', 'theta2017'}


def load(name: str):
    bibtexparser = types.ModuleType('bibtexparser')
    bparser = types.ModuleType('bibtexparser.bparser')
    bparser.BibTexParser = object
    bibtexparser.bparser = bparser
    stubs = {'bibtexparser': bibtexparser, 'bibtexparser.bparser': bparser,
             'requests': types.ModuleType('requests')}
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), SCRIPTS / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs), redirect_stdout(io.StringIO()):
        spec.loader.exec_module(module)
    return module


class CitationCommandTest(unittest.TestCase):
    def test_comments_and_escaped_percent_in_both_readers(self) -> None:
        tex = (r"% \citep{old}" "\n"
               r"See \citet{live}. % \parencite{gone}" "\n"
               r"50\% \cite{kept} \\% \cite{ignored}" "\n"
               r"\citep% note" "\n" r"{next}")
        expected = {"live", "kept", "next"}
        self.assertEqual(set(load('format-checker').extract_latex_citations(tex)), expected)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'paper.tex'
            path.write_text(tex, encoding='utf-8')
            self.assertEqual(set(load('verify-citations').extract_latex_citations(str(path))), expected)

    def test_format_checker_reads_natbib_and_biblatex_commands(self) -> None:
        module = load('format-checker')
        self.assertEqual(set(module.extract_latex_citations(TEX)), KEYS | {'*'})

    def test_verify_citations_reads_natbib_and_biblatex_commands(self) -> None:
        module = load('verify-citations')
        with tempfile.TemporaryDirectory() as tmp:
            tex = Path(tmp) / 'paper.tex'
            tex.write_text(TEX, encoding='utf-8')
            keys = set(module.extract_latex_citations(str(tex)))
        self.assertEqual(keys, KEYS | {'*'})
        bib_keys = KEYS - {'gamma2022'} | {'unused2026'}
        self.assertEqual(
            module.check_citation_consistency(sorted(keys), sorted(bib_keys)),
            {'undefined': ['gamma2022'], 'unused': []},
        )

    def _extract_both(self, tex: str) -> tuple[set[str], set[str]]:
        fmt = load('format-checker')
        ver = load('verify-citations')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'paper.tex'
            path.write_text(tex, encoding='utf-8')
            ver_keys = set(ver.extract_latex_citations(str(path)))
        return set(fmt.extract_latex_citations(tex)), ver_keys

    def test_nocite_single_and_multi_keys_are_not_unused(self) -> None:
        fmt = load('format-checker')
        ver = load('verify-citations')

        single = r'\cite{a} \nocite{b}'
        multi = '\\cite{a} \\nocite{ b ,\n  c , }'
        for tex, expected_keys, bib_keys, expected_unused in [
            (single, {'a', 'b'}, ['a', 'b'], []),
            (multi, {'a', 'b', 'c'}, ['a', 'b', 'c', 'd'], ['d']),
        ]:
            with self.subTest(tex=tex):
                fmt_keys, ver_keys = self._extract_both(tex)
                self.assertEqual(fmt_keys, expected_keys)
                self.assertEqual(ver_keys, expected_keys)
                consistency = ver.check_citation_consistency(sorted(ver_keys), bib_keys)
                self.assertEqual(consistency['undefined'], [])
                self.assertEqual(sorted(consistency['unused']), expected_unused)
                fmt_errors = fmt.check_latex_consistency(sorted(fmt_keys), bib_keys)
                self.assertEqual(
                    [(e.level.value, e.field) for e in fmt_errors],
                    [('warning', k) for k in expected_unused],
                )

    def test_nocite_star_marks_all_bibliography_entries_used(self) -> None:
        fmt = load('format-checker')
        ver = load('verify-citations')
        for tex, bib_keys, expected_undefined in [
            (r'\cite{a} \nocite{*}', ['a', 'b', 'c'], []),
            ('\\nocite{*}\n\\cite{missing}', ['a', 'b'], ['missing']),
            (r'\nocite{ * }', ['a'], []),
        ]:
            with self.subTest(tex=tex):
                fmt_keys, ver_keys = self._extract_both(tex)
                consistency = ver.check_citation_consistency(sorted(ver_keys), bib_keys)
                self.assertEqual(sorted(consistency['undefined']), expected_undefined)
                self.assertEqual(consistency['unused'], [])
                fmt_errors = fmt.check_latex_consistency(sorted(fmt_keys), bib_keys)
                self.assertEqual(
                    [(e.level.value, e.field) for e in fmt_errors],
                    [('error', k) for k in expected_undefined],
                )

    def test_nocite_missing_key_is_undefined(self) -> None:
        fmt = load('format-checker')
        ver = load('verify-citations')
        tex = r'\cite{a} \nocite{missing}'
        fmt_keys, ver_keys = self._extract_both(tex)
        self.assertEqual(fmt_keys, {'a', 'missing'})
        self.assertEqual(ver_keys, {'a', 'missing'})
        consistency = ver.check_citation_consistency(sorted(ver_keys), ['a', 'b'])
        self.assertEqual(consistency['undefined'], ['missing'])
        self.assertEqual(consistency['unused'], ['b'])
        fmt_errors = fmt.check_latex_consistency(sorted(fmt_keys), ['a', 'b'])
        self.assertEqual(
            [(e.level.value, e.field) for e in fmt_errors],
            [('error', 'missing'), ('warning', 'b')],
        )

    def test_commented_nocite_is_ignored_while_escaped_percent_keeps_it(self) -> None:
        fmt = load('format-checker')
        ver = load('verify-citations')
        tex = (
            r'\cite{a}' "\n"
            r'% \nocite{old}' "\n"
            r'% \nocite{*}' "\n"
            r'50\% \nocite{kept} \\% \nocite{ignored}'
        )
        fmt_keys, ver_keys = self._extract_both(tex)
        expected = {'a', 'kept'}
        self.assertEqual(fmt_keys, expected)
        self.assertEqual(ver_keys, expected)
        consistency = ver.check_citation_consistency(sorted(ver_keys), ['a', 'b', 'kept'])
        self.assertEqual(consistency['undefined'], [])
        self.assertEqual(consistency['unused'], ['b'])
        fmt_errors = fmt.check_latex_consistency(sorted(fmt_keys), ['a', 'b', 'kept'])
        self.assertEqual([(e.level.value, e.field) for e in fmt_errors], [('warning', 'b')])

    def test_plain_cite_behavior_unchanged(self) -> None:
        fmt = load('format-checker')
        ver = load('verify-citations')
        tex = r'\cite{a,b}'
        fmt_keys, ver_keys = self._extract_both(tex)
        self.assertEqual(fmt_keys, {'a', 'b'})
        self.assertEqual(ver_keys, {'a', 'b'})
        consistency = ver.check_citation_consistency(sorted(ver_keys), ['a', 'b', 'c'])
        self.assertEqual(consistency['undefined'], [])
        self.assertEqual(consistency['unused'], ['c'])
        fmt_errors = fmt.check_latex_consistency(sorted(fmt_keys), ['a', 'b', 'c'])
        self.assertEqual([(e.level.value, e.field) for e in fmt_errors], [('warning', 'c')])


if __name__ == '__main__':
    unittest.main()
