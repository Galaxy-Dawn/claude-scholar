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

    def test_crossref_and_fallback_require_the_requested_doi(self):
        module = load()
        for returned in ('10.1234/other', None, [ENTRY['doi']]):
            work = dict(CROSSREF['message'], DOI=returned)
            response = types.SimpleNamespace(status_code=200, json=lambda: {'message': work})
            other = dict(module.normalize_crossref_work(work), doi=returned)
            with self.subTest(returned=returned), patch.object(module.requests, 'get', return_value=response), \
                    patch.object(module, 'verify_with_arxiv', return_value=other), \
                    patch.object(module, 'verify_with_semantic_scholar', return_value=other):
                self.assertIsNone(module.verify_with_crossref(ENTRY['doi']))
                result = module.verify_citation(dict(ENTRY, eprint='2401.12345'), ARGS)
                self.assertEqual(result.status, 'not_found')

    def test_doi_match_allows_case_whitespace_and_verified_fallback(self):
        module = load()
        work = dict(CROSSREF['message'], DOI='  ' + ENTRY['doi'].upper() + '  ')
        response = types.SimpleNamespace(status_code=200, json=lambda: {'message': work})
        with patch.object(module.requests, 'get', return_value=response):
            self.assertEqual(module.verify_citation(ENTRY, ARGS).status, 'verified')
        fallback = dict(module.normalize_crossref_work(work), doi=work['DOI'])
        with patch.object(module, 'verify_with_crossref', return_value=None), \
                patch.object(module, 'verify_with_semantic_scholar', return_value=fallback):
            self.assertEqual(module.verify_citation(ENTRY, ARGS).status, 'verified')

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

    def test_arxiv_doi_verifies_against_arxiv_record(self):
        module = load()
        not_found = types.SimpleNamespace(status_code=404, json=lambda: {})
        entry = {
            'ENTRYTYPE': 'misc', 'ID': 'vaswani2017',
            'title': 'Attention Is All You Need', 'year': '2017',
            'doi': '10.48550/arXiv.1706.03762', 'eprint': '1706.03762', 'archiveprefix': 'arXiv',
        }
        arxiv_record = {
            'title': 'Attention Is All You Need', 'authors': [], 'year': 2017,
            'arxiv_id': '1706.03762v7', 'doi': None,
        }
        with patch.object(module.requests, 'get', return_value=not_found) as get, \
                patch.object(module, 'verify_with_arxiv', return_value=arxiv_record) as arxiv_lookup, \
                patch.object(module, 'verify_with_semantic_scholar', return_value=None):
            result = module.verify_citation(entry, ARGS)
        self.assertEqual((result.status, result.api_source, result.match_score), ('verified', 'arxiv', 1.0))
        get.assert_not_called()
        arxiv_lookup.assert_called_once_with('1706.03762')

        doi_only = {k: v for k, v in entry.items() if k not in ('eprint', 'archiveprefix')}
        with patch.object(module.requests, 'get', return_value=not_found) as get, \
                patch.object(module, 'verify_with_arxiv', return_value=arxiv_record) as arxiv_lookup, \
                patch.object(module, 'verify_with_semantic_scholar', return_value=None):
            result = module.verify_citation(doi_only, ARGS)
        self.assertEqual((result.status, result.api_source, result.match_score), ('verified', 'arxiv', 1.0))
        get.assert_not_called()
        arxiv_lookup.assert_called_once_with('1706.03762')

    def test_arxiv_doi_case_insensitive_and_version_suffix(self):
        module = load()
        cases = [
            ('10.48550/ARXIV.1706.03762', None, '1706.03762', '1706.03762'),
            ('10.48550/arxiv.1706.03762v2', None, '1706.03762v2', '1706.03762v7'),
            ('10.48550/ArXiv.1706.03762V2', None, '1706.03762v2', '1706.03762'),
            ('10.48550/arXiv.1706.03762', '1706.03762v2', '1706.03762v2', '1706.03762v7'),
            ('10.48550/arXiv.cs/0703001v2', None, 'cs/0703001v2', 'cs/0703001v3'),
        ]
        for doi, eprint, requested_id, returned_id in cases:
            with self.subTest(doi=doi, eprint=eprint, returned_id=returned_id):
                entry = {
                    'ENTRYTYPE': 'misc', 'ID': 'arxiv_case',
                    'title': 'Attention Is All You Need', 'year': '2017', 'doi': doi,
                }
                if eprint is not None:
                    entry['eprint'] = eprint
                arxiv_record = {
                    'title': 'Attention Is All You Need', 'authors': [], 'year': 2017,
                    'arxiv_id': returned_id, 'doi': None,
                }
                with patch.object(module.requests, 'get') as get, \
                        patch.object(module, 'verify_with_arxiv', return_value=arxiv_record) as arxiv_lookup, \
                        patch.object(module, 'verify_with_semantic_scholar', return_value=None):
                    result = module.verify_citation(entry, ARGS)
                self.assertEqual((result.status, result.api_source), ('verified', 'arxiv'))
                get.assert_not_called()
                arxiv_lookup.assert_called_once_with(requested_id)

    def test_arxiv_doi_with_different_title_or_mismatched_id_is_not_verified(self):
        module = load()
        entry = {
            'ENTRYTYPE': 'misc', 'ID': 'wrong_title',
            'title': 'Attention Is All You Need', 'year': '2017',
            'doi': '10.48550/arXiv.1706.03762',
        }
        unrelated = {
            'title': 'Completely Unrelated Paper About Quantum Dots', 'authors': [], 'year': 2017,
            'arxiv_id': '1706.03762v1', 'doi': None,
        }
        with patch.object(module.requests, 'get') as get, \
                patch.object(module, 'verify_with_arxiv', return_value=unrelated), \
                patch.object(module, 'verify_with_semantic_scholar', return_value=None):
            result = module.verify_citation(entry, ARGS)
        get.assert_not_called()
        self.assertEqual((result.status, result.api_source), ('failed', 'arxiv'))
        self.assertLess(result.match_score, 0.5)

        wrong_paper = dict(unrelated, title='Attention Is All You Need', arxiv_id='1706.09999v1')
        with patch.object(module.requests, 'get') as get, \
                patch.object(module, 'verify_with_arxiv', return_value=wrong_paper), \
                patch.object(module, 'verify_with_semantic_scholar', return_value=None):
            result = module.verify_citation(entry, ARGS)
        get.assert_not_called()
        self.assertEqual((result.status, result.api_source), ('not_found', None))

    def test_arxiv_doi_with_conflicting_eprint_is_not_verified(self):
        module = load()
        for doi, eprint in [
            ('10.48550/arXiv.1706.03762', '2401.12345'),
            ('10.48550/arXiv.1706.03762v2', '1706.03762v1'),
            ('10.48550/arXiv.1706.03762', 'not-an-arxiv-id'),
        ]:
            with self.subTest(doi=doi, eprint=eprint):
                entry = {
                    'ENTRYTYPE': 'misc', 'ID': 'conflict',
                    'title': 'Attention Is All You Need', 'year': '2017',
                    'doi': doi, 'eprint': eprint,
                }
                matching = {
                    'title': 'Attention Is All You Need', 'authors': [], 'year': 2017,
                    'arxiv_id': '1706.03762', 'doi': None,
                }
                with patch.object(module.requests, 'get') as get, \
                        patch.object(module, 'verify_with_arxiv', return_value=matching) as arxiv_lookup, \
                        patch.object(module, 'verify_with_semantic_scholar', return_value=matching) as s2_lookup:
                    result = module.verify_citation(entry, ARGS)
                self.assertEqual((result.status, result.api_source), ('not_found', None))
                get.assert_not_called()
                arxiv_lookup.assert_not_called()
                s2_lookup.assert_not_called()

    def test_non_arxiv_doi_404_keeps_existing_fallback_rules(self):
        module = load()
        not_found = types.SimpleNamespace(status_code=404, json=lambda: {})
        entry = dict(ENTRY, doi='10.1038/does-not-exist')
        title_hit = {
            'title': 'Deep learning',
            'authors': ['Yann LeCun', 'Yoshua Bengio', 'Geoffrey Hinton'],
            'year': 2015,
            'arxiv_id': '1505.00001',
            'doi': None,
        }
        with patch.object(module.requests, 'get', return_value=not_found) as get, \
                patch.object(module, 'verify_with_arxiv', return_value=title_hit), \
                patch.object(module, 'verify_with_semantic_scholar', return_value=title_hit):
            result = module.verify_citation(entry, ARGS)
        get.assert_called_once_with('https://api.crossref.org/works/10.1038/does-not-exist', timeout=10)
        self.assertEqual((result.status, result.api_source), ('not_found', None))

    def test_entry_with_only_eprint_verifies_as_before(self):
        module = load()
        entry = {
            'ENTRYTYPE': 'misc', 'ID': 'vaswani2017',
            'title': 'Attention Is All You Need', 'year': '2017',
            'eprint': '1706.03762', 'archiveprefix': 'arXiv',
        }
        arxiv_record = {
            'title': 'Attention Is All You Need', 'authors': [], 'year': 2017,
            'doi': None,
        }
        with patch.object(module.requests, 'get') as get, \
                patch.object(module, 'verify_with_arxiv', return_value=arxiv_record) as arxiv_lookup, \
                patch.object(module, 'verify_with_semantic_scholar', return_value=None):
            result = module.verify_citation(entry, ARGS)
        get.assert_not_called()
        arxiv_lookup.assert_called_once_with('1706.03762')
        self.assertEqual((result.status, result.api_source, result.match_score), ('verified', 'arxiv', 1.0))

    def test_verify_with_arxiv_uses_resolved_entry_id(self):
        module = load()
        fake_arxiv = types.ModuleType('arxiv')
        paper = types.SimpleNamespace(
            entry_id='http://arxiv.org/abs/1706.03762v7',
            title='Attention Is All You Need',
            authors=[],
            published=types.SimpleNamespace(year=2017),
            doi=None,
        )
        fake_arxiv.Search = lambda id_list: types.SimpleNamespace(results=lambda: iter([paper]))
        with patch.object(module, 'arxiv', fake_arxiv, create=True):
            data = module.verify_with_arxiv('1706.03762')
        self.assertEqual(data['arxiv_id'], '1706.03762v7')


if __name__ == '__main__':
    unittest.main()
