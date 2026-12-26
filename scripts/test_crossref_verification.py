#!/usr/bin/env python3
import importlib.util
import io
import sys
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / 'skills/citation-verification/scripts/verify-citations.py'
# Trimmed from https://api.crossref.org/works/10.1038/nature14539
CROSSREF = {
    'status': 'ok',
    'message-type': 'work',
    'message': {
        'DOI': '10.1038/nature14539', 'type': 'journal-article',
        'title': ['Deep learning'], 'container-title': ['Nature'],
        'issued': {'date-parts': [[2015, 5, 27]]}, 'published': {'date-parts': [[2015, 5, 27]]},
        'author': [
            {'given': 'Yann', 'family': 'LeCun', 'sequence': 'first'},
            {'given': 'Yoshua', 'family': 'Bengio', 'sequence': 'additional'},
            {'given': 'Geoffrey', 'family': 'Hinton', 'sequence': 'additional'},
        ],
    },
}
# Fields of the BibTeX that https://doi.org/10.1038/nature14539 returns for application/x-bibtex
ENTRY = {
    'ENTRYTYPE': 'article', 'ID': 'LeCun_2015', 'title': 'Deep learning', 'journal': 'Nature',
    'author': 'LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey', 'year': '2015',
    'doi': '10.1038/nature14539', 'volume': '521', 'number': '7553', 'pages': '436–444',
}
ARGS = types.SimpleNamespace(api_only=False, format_only=False, threshold=0.85)


def load():
    bibtexparser = types.ModuleType('bibtexparser')
    bparser = types.ModuleType('bibtexparser.bparser')
    bparser.BibTexParser = object
    bibtexparser.bparser = bparser
    requests = types.ModuleType('requests')
    requests.get = None
    stubs = {'bibtexparser': bibtexparser, 'bibtexparser.bparser': bparser, 'requests': requests}
    spec = importlib.util.spec_from_file_location('verify_citations', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs), redirect_stdout(io.StringIO()):
        spec.loader.exec_module(module)
    return module


class CrossRefVerificationTest(unittest.TestCase):
    def verify(self, entry):
        module = load()
        response = types.SimpleNamespace(status_code=200, json=lambda: CROSSREF)
        with patch.object(module.requests, 'get', return_value=response) as get:
            result = module.verify_citation(entry, ARGS)
        get.assert_called_once_with('https://api.crossref.org/works/10.1038/nature14539', timeout=10)
        return result

    def test_doi_record_matches_its_bibtex(self):
        result = self.verify(ENTRY)
        self.assertEqual((result.status, result.api_source, result.match_score), ('verified', 'crossref', 1.0))

    def test_multiline_authors_match_without_discarding_given_names(self):
        entry = dict(ENTRY, author='LeCun, Yann and\n  Bengio, Yoshua and\n Hinton, Geoffrey')
        self.assertEqual(self.verify(entry).match_score, 1.0)
        entry['author'] = 'LeCun, Alice and Bengio, Bob and Hinton, Claire'
        self.assertLess(self.verify(entry).match_score, 0.7)

    def test_group_author_and_publication_date_fallback(self):
        module = load()
        work = {'DOI': '10.1234/example', 'issued': {'date-parts': [[]]},
                'published': {'date-parts': [[2022]]}, 'author': [{'name': 'Research and Development'}]}
        self.assertEqual(module.normalize_crossref_work(work), {
            'authors': ['Research and Development'], 'year': 2022,
        })
        self.assertEqual(module.split_bibtex_authors('{Research and Development} and\n Doe, Jane'),
                         ['{Research and Development}', 'Doe, Jane'])

    def test_group_author_matches_without_bibtex_grouping_braces(self):
        module = load()
        work = module.normalize_crossref_work({'author': [{'name': 'Research and Development'}]})
        entry = {'author': '{Research and Development}'}
        self.assertEqual(module.calculate_match_score(entry, work, 0.85), 1.0)
        entry['author'] = '{Research and Education}'
        self.assertEqual(module.calculate_match_score(entry, work, 0.85), 0.0)

    def test_year_alone_cannot_verify_a_paper(self):
        module = load()
        work = {'DOI': ENTRY['doi'], 'issued': {'date-parts': [[2015]]}}
        response = types.SimpleNamespace(status_code=200, json=lambda: {'message': work})
        with patch.object(module.requests, 'get', return_value=response), patch.object(
            module, 'verify_with_semantic_scholar', return_value=None
        ) as fallback:
            result = module.verify_citation(ENTRY, ARGS)
        self.assertNotEqual(result.status, 'verified')
        fallback.assert_called_once()

    def test_crossref_needs_a_field_in_common_besides_the_year(self):
        module = load()
        book = dict(ENTRYTYPE='book', ID='manual', title='Manual', publisher='Press',
                    year='2015', doi=ENTRY['doi'])
        work = {'author': [{'name': 'Unrelated'}], 'issued': {'date-parts': [[2015]]}}
        response = types.SimpleNamespace(status_code=200, json=lambda: {'message': work})
        with patch.object(module.requests, 'get', return_value=response), patch.object(
            module, 'verify_with_semantic_scholar', return_value=None
        ) as fallback:
            result = module.verify_citation(book, ARGS)
        self.assertNotEqual(result.status, 'verified')
        fallback.assert_called_once()

    def test_empty_work_falls_through_to_other_sources(self):
        module = load()
        work = {'DOI': ENTRY['doi'], 'title': [''], 'issued': {'date-parts': [[None]]}}
        response = types.SimpleNamespace(status_code=200, json=lambda: {'message': work})
        with patch.object(module.requests, 'get', return_value=response):
            self.assertIsNone(module.verify_with_crossref(ENTRY['doi']))

    def test_doi_attached_to_another_paper_fails(self):
        entry = dict(ENTRY, ID='vaswani2017attention', title='Attention is all you need', year='2017',
                     author='Vaswani, Ashish and Shazeer, Noam and Parmar, Niki')
        result = self.verify(entry)
        self.assertEqual((result.status, result.api_source), ('failed', 'crossref'))
        self.assertLess(result.match_score, 0.5)


if __name__ == '__main__':
    unittest.main()
