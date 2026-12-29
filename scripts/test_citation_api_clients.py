"""Offline checks for the standalone citation API manager."""
import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


SCRIPT = Path(__file__).resolve().parents[1] / 'skills/citation-verification/scripts/api-clients.py'


def paper(title, **ids):
    return SimpleNamespace(title=title, authors=[], year=2023, paperId='example', externalIds=ids)


class CitationAPIClientTest(unittest.TestCase):
    def setUp(self):
        self.search = Mock()
        self.scholar = Mock()
        self.scholar.search_paper.return_value = []
        self.requests = Mock()
        self.requests.get.return_value.json.return_value = {}
        stubs = {
            'requests': self.requests,
            'arxiv': SimpleNamespace(Search=self.search),
            'semanticscholar': SimpleNamespace(SemanticScholar=lambda: self.scholar),
        }
        spec = importlib.util.spec_from_file_location('api_clients', SCRIPT)
        clients = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, stubs):
            spec.loader.exec_module(clients)
            clients.RateLimiter.wait_if_needed = Mock()
            self.manager = clients.CitationAPIManager()

    def arxiv_result(self, identifier, doi=None):
        result = SimpleNamespace(
            entry_id='https://arxiv.org/abs/' + identifier, title='Sample', authors=[],
            published=SimpleNamespace(year=2007), summary='', pdf_url=None, doi=doi,
        )
        self.search.return_value.results.return_value = iter([result])

    def test_note_merges_preprint_doi_and_arxiv_versions(self):
        note = 'arXiv:2411.10867, doi:10.48550/arXiv.2411.10867v1'
        self.arxiv_result('2411.10867v2')
        self.assertEqual(self.manager.verify_citation({'note': note}), (False, None, None))
        self.search.assert_called_once_with(id_list=['2411.10867v1'])
        self.arxiv_result('2411.10867v1')
        self.assertTrue(self.manager.verify_citation({'note': note})[0])

    def test_note_conflicts_stop_before_search(self):
        for note in ('arXiv:2411.10867v2; doi:10.48550/arXiv.2411.10868v1',
                     'arXiv:2411.10867v2; arXiv:2411.10867v3',
                     'doi:10.48550/arXiv.2411.10867v2; doi:10.48550/arXiv.2411.10867v1'):
            with self.subTest(note=note):
                self.assertEqual(self.manager.verify_citation({'note': note, 'title': 'Sample'}), (False, None, None))
                self.assertIsNone(self.manager.arxiv.extract_arxiv_id(note))
        self.search.assert_not_called()
        self.scholar.search_paper.assert_not_called()

    def test_note_preserves_version_in_request(self):
        self.scholar.search_paper.return_value = [paper('Sample', ArXiv='2411.10868')]
        for note in ('参见 arXiv:2411.10867v11的补充材料。', '参见arXiv：2411.10867v11的摘要',
                     'https://arxiv.org/html/2411.10867v11#S2',
                     'doi:10.5555/arXiv.2411.10868; arXiv:2411.10867v11',
                     'doi:10.48550/arXiv.2411.10867v11'):
            with self.subTest(note=note):
                self.search.reset_mock()
                self.arxiv_result('2411.10867v11')
                found, source, data = self.manager.verify_citation({'note': note, 'title': 'Sample'})
                self.search.assert_called_once_with(id_list=['2411.10867v11'])
                self.assertEqual((found, source, data['arxiv_id']), (True, 'arxiv', '2411.10867v11'))

    def test_conflicting_arxiv_ids_fail_before_crossref(self):
        doi = '10.48550/arXiv.2411.10867v11'
        self.requests.get.return_value.json.return_value = {'message': {'DOI': doi}}
        for fields in ({'arxiv_id': '2411.10868'}, {'arxiv_id': '2411.10867v1'},
                       {'note': 'arXiv:2411.10868v11'}, {'note': '2411.10867v1'}):
            with self.subTest(fields=fields):
                self.assertEqual(self.manager.verify_citation({'doi': doi, **fields}), (False, None, None))
        self.requests.get.assert_not_called()
        self.search.assert_not_called()

    def test_arxiv_doi_respects_the_more_specific_version_and_allows_journal_doi(self):
        for doi_id, explicit in [('2411.10867', '2411.10867v11'), ('2411.10867v11', '2411.10867')]:
            with self.subTest(doi_id=doi_id):
                self.search.reset_mock()
                self.arxiv_result('2411.10867v11', doi='10.1234/journal')
                citation = {'doi': '10.48550/ARXIV.' + doi_id, 'arxiv_id': explicit}
                work = {'DOI': citation['doi']} if doi_id == '2411.10867' else {}
                self.requests.get.return_value.json.return_value = {'message': work}
                self.assertEqual(self.manager.verify_citation(citation)[:2], (True, 'arxiv'))
                self.search.assert_called_once_with(id_list=['2411.10867v11'])

    def test_arxiv_doi_tracks_the_preprint_on_title_fallback(self):
        self.arxiv_result('2411.10868')
        self.scholar.search_paper.return_value = [
            paper('Sample', DOI='10.48550/arXiv.2411.10868', ArXiv='2411.10867'),
            paper('Sample', DOI='10.1234/journal', ArXiv='2411.10868'),
            paper('Sample', DOI='10.1234/journal', ArXiv='2411.10867v2'),
        ]
        citation = {'doi': '10.48550/arXiv.2411.10867', 'title': 'Sample'}
        found, source, data = self.manager.verify_citation(citation)
        self.assertEqual((found, source, data['arxiv_id']), (True, 'semantic_scholar', '2411.10867v2'))

    def test_bad_versions_cannot_match(self):
        for requested, returned in [('2411.10867', '2411.10867v0'), ('2411.10867v11', '2411.10867v11v2')]:
            with self.subTest(returned=returned):
                self.arxiv_result(returned)
                self.assertIsNone(self.manager.arxiv.search_by_id(requested))

    def test_malformed_candidates_do_not_stop_or_extend_iteration(self):
        self.manager.arxiv = None
        rows = iter([
            SimpleNamespace(), paper(['Sample']), SimpleNamespace(title='Other', authors=[None]),
            paper('Sample', ArXiv=['2411.10867']),
            SimpleNamespace(title='Sample', externalIds={'ArXiv': '2411.10867v2'}),
            paper('Unused'),
        ])
        self.scholar.search_paper.return_value = rows
        citation = {'title': 'Sample', 'arxiv_id': '2411.10867'}
        found, source, data = self.manager.verify_citation(citation)
        self.assertEqual((found, source, data['arxiv_id']), (True, 'semantic_scholar', '2411.10867v2'))
        self.assertEqual((data['authors'], data['year'], data['paperId']), ([], None, None))
        self.assertEqual(next(rows).title, 'Unused')

    def test_direct_crossref_rejects_another_work(self):
        self.requests.get.return_value.json.return_value = {'message': {'DOI': '10.1234/other'}}
        self.assertIsNone(self.manager.crossref.search(doi='10.1234/example'))

    def test_invalid_doi_types_and_missing_journal_doi_cannot_match(self):
        citation = {'doi': '10.1234/example', 'arxiv_id': '2411.10867', 'title': 'Sample'}
        self.requests.get.return_value.json.return_value = {'message': {'DOI': [citation['doi']]}}
        self.scholar.search_paper.return_value = [paper('Sample', DOI=[], ArXiv='2411.10867')]
        for value in (None, [], [citation['doi']]):
            with self.subTest(value=value):
                self.arxiv_result('2411.10867', doi=value)
                self.assertEqual(self.manager.verify_citation(citation), (False, None, None))

    def test_invalid_input_ids_do_not_turn_into_title_only_queries(self):
        self.scholar.search_paper.return_value = [paper('Sample')]
        for fields in ({'doi': []}, {'arxiv_id': ['2411.10867']}, {'arxiv_id': '2411.10867v0'}):
            with self.subTest(fields=fields):
                result = self.manager.verify_citation({'title': 'Sample', **fields})
                self.assertEqual(result, (False, None, None))
        self.scholar.search_paper.assert_not_called()

    def test_legacy_url_keeps_archive_and_accepts_latest_version(self):
        self.arxiv_result('cs/0703001v2?source=test#page')
        found, source, data = self.manager.verify_citation({'note': 'https://arxiv.org/abs/cs/0703001'})
        self.search.assert_called_once_with(id_list=['cs/0703001'])
        self.assertEqual((found, source, data['arxiv_id']), (True, 'arxiv', 'cs/0703001v2'))

    def test_wrong_version_is_not_a_match(self):
        self.arxiv_result('hep-th/9801234v3')
        self.assertIsNone(self.manager.arxiv.search_by_id('hep-th/9801234v2'))

    def test_arxiv_links_take_priority_over_other_numbers(self):
        note = 'See 0704.0001 and https://arxiv.org/pdf/hep-th/9801234v3.pdf'
        self.assertEqual(self.manager.arxiv.extract_arxiv_id(note), 'hep-th/9801234v3')
        self.assertEqual(self.manager.arxiv.extract_arxiv_id('See 0704.0001.'), '0704.0001')

    def test_ignore_doi_fragments_and_overlong_ids(self):
        notes = ('doi:10.5555/arXiv:2301.12345', 'doi:10.1234/2301.12345',
                 'doi:10.5555/arXiv.2301.12345', 'doi:10.5555/(2301.12345)',
                 'arXiv:2301.123456', 'arXiv:cs/07030011', 'arXiv:2301.12345v', 'arXiv:2301.12345v0')
        self.assertEqual([self.manager.arxiv.extract_arxiv_id(n) for n in notes], [None] * len(notes))

    def test_title_verification_uses_a_later_match(self):
        self.scholar.search_paper.return_value = [
            paper('Unrelated'), paper('Synthetic Signals', DOI='10.1234/example'),
        ]
        found, source, data = self.manager.verify_citation({'title': 'SYNTHETIC  signals'})
        self.assertEqual((found, source, data['doi']), (True, 'semantic_scholar', '10.1234/example'))

    def test_title_verification_rejects_unrelated_hits(self):
        self.scholar.search_paper.return_value = [paper(None), paper('Unrelated')]
        self.assertEqual(self.manager.verify_citation({'title': 'Sample'}), (False, None, None))

    def test_title_verification_stops_at_the_query_limit(self):
        self.scholar.search_paper.return_value = [paper('Unrelated')] * 5 + [paper('Sample')]
        self.assertEqual(self.manager.verify_citation({'title': 'Sample'}), (False, None, None))
        self.scholar.search_paper.assert_called_once_with('Sample', limit=5)

    def test_blank_fields_do_not_trigger_requests(self):
        citation = {'doi': ' ', 'arxiv_id': '', 'note': '', 'title': '\t'}
        self.assertEqual(self.manager.verify_citation(citation), (False, None, None))
        self.requests.get.assert_not_called()
        self.search.assert_not_called()
        self.scholar.search_paper.assert_not_called()

    def test_fallback_cannot_substitute_a_different_identifier(self):
        self.arxiv_result('2301.12345v3')
        self.scholar.search_paper.return_value = [paper('Sample', ArXiv='2301.12345v3')]
        citation = {'arxiv_id': '2301.12345v2', 'title': 'Sample'}
        self.assertEqual(self.manager.verify_citation(citation), (False, None, None))

    def test_doi_priority_and_case_insensitive_match(self):
        self.requests.get.return_value.json.return_value = {'message': {'DOI': '10.1234/Example'}}
        citation = {'doi': '10.1234/example', 'title': 'Sample', 'arxiv_id': '2301.12345'}
        found, source, data = self.manager.verify_citation(citation)
        self.assertEqual((found, source, data['doi']), (True, 'crossref', '10.1234/Example'))
        self.search.assert_not_called()
        self.scholar.search_paper.assert_not_called()

    def test_title_fallback_checks_the_requested_doi(self):
        self.requests.get.return_value.json.return_value = {'message': {'DOI': '10.1234/wrong'}}
        self.scholar.search_paper.return_value = [
            paper('Sample', DOI='10.1234/other'), paper('Sample', DOI='10.1234/Example'),
        ]
        found, source, data = self.manager.verify_citation({'doi': '10.1234/example', 'title': 'Sample'})
        self.assertEqual((found, source, data['doi']), (True, 'semantic_scholar', '10.1234/Example'))

    def test_arxiv_fallback_rejects_a_conflicting_doi(self):
        self.arxiv_result('cs/0703001v2', doi='10.1234/other')
        citation = {'doi': '10.1234/example', 'arxiv_id': 'cs/0703001v2'}
        self.assertEqual(self.manager.verify_citation(citation), (False, None, None))

    def test_discovery_keeps_the_first_hit(self):
        rows = iter([paper('Top result'), paper('Sample')])
        self.scholar.search_paper.return_value = rows
        self.assertEqual(self.manager.semantic_scholar.search_by_title('Sample')['title'], 'Top result')
        self.assertEqual(next(rows).title, 'Sample')


if __name__ == '__main__':
    unittest.main()
