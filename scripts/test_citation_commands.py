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
        self.assertEqual(set(module.extract_latex_citations(TEX)), KEYS)

    def test_verify_citations_reads_natbib_and_biblatex_commands(self) -> None:
        module = load('verify-citations')
        with tempfile.TemporaryDirectory() as tmp:
            tex = Path(tmp) / 'paper.tex'
            tex.write_text(TEX, encoding='utf-8')
            keys = set(module.extract_latex_citations(str(tex)))
        self.assertEqual(keys, KEYS)
        bib_keys = KEYS - {'gamma2022'} | {'unused2026'}
        self.assertEqual(
            module.check_citation_consistency(sorted(keys), sorted(bib_keys)),
            {'undefined': ['gamma2022'], 'unused': ['unused2026']},
        )


if __name__ == '__main__':
    unittest.main()
