#!/usr/bin/env python3
"""Offline checks for the bioRxiv details endpoint."""

import importlib.util
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "skills/daily-paper-generator/scripts/arxiv_search.py"
spec = importlib.util.spec_from_file_location("arxiv_search", SCRIPT)
search = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"feedparser": object()}):
    spec.loader.exec_module(search)


class BiorxivSearchTest(unittest.TestCase):
    def search_pages(self, records, limit=5):
        cursors = []

        def fetch(url, timeout):
            cursor = int(url.rsplit("/", 1)[1])
            cursors.append(cursor)
            page = records[cursor:cursor + 30]
            payload = {
                "messages": [{"status": "ok", "cursor": cursor, "total": str(len(records))}],
                "collection": page,
            }
            return io.BytesIO(json.dumps(payload).encode())

        with patch.object(search, "urlopen", fetch), redirect_stdout(io.StringIO()):
            results = search.search_biorxiv("ranking", max_results=limit)
        return results, cursors

    def test_match_after_two_full_pages(self):
        results, cursors = self.search_pages([{"title": "Unrelated"}] * 64 + [{"title": "Ranking models"}])
        self.assertEqual([p["title"] for p in results], ["Ranking models"])
        self.assertEqual(cursors, [0, 30, 60])

    def test_preserves_author_initials_and_stops_at_limit(self):
        record = {"title": "Ranking models", "authors": "Rivera, A. B.; Okafor, C."}
        results, cursors = self.search_pages([record] * 45, limit=1)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["authors"], ["Rivera, A. B.", "Okafor, C."])
        self.assertEqual(results[0]["first_author"], "Rivera, A. B.")
        self.assertEqual(cursors, [0])

    def test_replayed_cursor_does_not_repeat_results(self):
        page = {
            "messages": [{"status": "ok", "cursor": "0", "total": 2}],
            "collection": [{"title": "Ranking models", "doi": "10.1/test"}],
        }
        replies = [io.BytesIO(json.dumps(page).encode()) for _ in range(2)]
        with patch.object(search, "urlopen", side_effect=replies), redirect_stdout(io.StringIO()):
            results = search.search_biorxiv("ranking")
        self.assertEqual([paper["doi"] for paper in results], ["10.1/test"])

    def test_empty_messages_still_processes_the_collection(self):
        page = {"messages": [], "collection": [{"title": "Ranking models"}]}
        reply = io.BytesIO(json.dumps(page).encode())
        with patch.object(search, "urlopen", return_value=reply), redirect_stdout(io.StringIO()):
            results = search.search_biorxiv("ranking")
        self.assertEqual([paper["title"] for paper in results], ["Ranking models"])

    def test_keyword_separator_does_not_change_literal_pluses(self):
        self.assertTrue(search._token_match("Ranking models", "ranking + models"))
        self.assertFalse(search._token_match("Ranking models", "ranking + images"))
        self.assertFalse(search._token_match("C library", "C++ library"))

    def test_repeated_full_page_without_metadata_stops(self):
        page = {"collection": [{"doi": str(i), "title": "Other"} for i in range(30)]}
        replies = [io.BytesIO(json.dumps(page).encode()) for _ in range(2)]
        with patch.object(search, "urlopen", side_effect=replies), redirect_stdout(io.StringIO()):
            self.assertEqual(search.search_biorxiv("ranking"), [])

    def test_overlapping_pages_count_each_version_once(self):
        item = {"title": "Ranking models", "doi": "10.1101/123", "version": "1"}
        records = [{"title": "Other"}] * 29 + [item, item, dict(item, version="2")]
        results, cursors = self.search_pages(records, limit=2)
        self.assertEqual(cursors, [0, 30])
        self.assertEqual([p["link"][-2:] for p in results], ["v1", "v2"])

    def test_separators_alone_do_not_match_every_paper(self):
        self.assertFalse(search._token_match("Ranking models", "+ +"))
        self.assertTrue(search._token_match("Ranking models", ""))

    def test_no_results(self):
        self.assertEqual(self.search_pages([]), ([], [0]))

    def _run_paging_script(self, replies_fn, *, max_results=1, months=3, today=None, request_limit=200):
        cursors = []

        def fetch(url, timeout):
            cursors.append(int(url.rsplit("/", 1)[1]))
            if len(cursors) > request_limit:
                raise AssertionError(f"exceeded {request_limit} requests")
            payload = replies_fn(len(cursors) - 1, cursors[-1])
            return io.BytesIO(json.dumps(payload).encode())

        out = io.StringIO()
        with patch.object(search, "urlopen", fetch), redirect_stdout(out):
            results = search.search_biorxiv("ranking", max_results=max_results, months=months, today=today)
        return results, cursors, out.getvalue()

    def test_alternating_pages_without_metadata_stops_and_warns(self):
        pages = [
            [{"doi": f"10.1101/a{i}", "title": "Unrelated"} for i in range(30)],
            [{"doi": f"10.1101/b{i}", "title": "Unrelated"} for i in range(30)],
        ]
        results, cursors, out = self._run_paging_script(lambda idx, _cur: {"collection": pages[idx % 2]})
        self.assertEqual(results, [])
        self.assertEqual(cursors, [0, 30, 60])
        self.assertLessEqual(len(cursors), 3)
        self.assertIn("stopped early", out)
        self.assertIn("Results may be incomplete", out)

    def test_three_page_cycle_without_metadata_stops(self):
        pages = [
            [{"doi": f"10.1101/p{page}_{i}", "title": "Unrelated"} for i in range(30)]
            for page in ("a", "b", "c")
        ]
        results, cursors, out = self._run_paging_script(lambda idx, _cur: {"collection": pages[idx % 3]})
        self.assertEqual(results, [])
        self.assertEqual(cursors, [0, 30, 60, 90])
        self.assertIn("stopped early", out)
        self.assertIn("repeated an earlier page", out)
        self.assertIn("Results may be incomplete", out)

    def test_normal_paginated_service_fetches_all_pages_without_warning(self):
        records = [
            {"doi": f"10.1101/{i}", "title": f"Ranking model {i}", "date": "2026-01-10"}
            for i in range(75)
        ]

        def reply(_idx, cursor):
            return {
                "messages": [{"status": "ok", "cursor": cursor, "total": str(len(records))}],
                "collection": records[cursor:cursor + 30],
            }

        results, cursors, out = self._run_paging_script(
            reply,
            max_results=100,
            months=1,
            today=date(2026, 1, 15),
        )
        self.assertEqual(len(results), 75)
        self.assertEqual(cursors, [0, 30, 60])
        self.assertNotIn("stopped early", out)

    def test_distinct_pages_without_total_stop_at_page_cap(self):
        def reply(idx, _cur):
            return {
                "collection": [
                    {"doi": f"10.1101/p{idx}_{i}", "title": "Unrelated"}
                    for i in range(30)
                ]
            }

        with patch.object(search, "BIORXIV_MAX_PAGES_PER_DAY", 4, create=True):
            results, cursors, out = self._run_paging_script(
                reply,
                max_results=10,
                months=1,
                today=date(2026, 1, 15),
            )
        self.assertEqual(results, [])
        self.assertEqual(len(cursors), 4 * 31)
        self.assertIn(f"reached the limit of {4 * 31} pages", out)
        self.assertIn("Results may be incomplete", out)

    def test_max_results_reached_on_first_page_makes_one_request(self):
        page = {
            "collection": [
                {"doi": f"10.1101/{i}", "title": f"Ranking model {i}", "date": "2026-01-10"}
                for i in range(30)
            ]
        }
        results, cursors, out = self._run_paging_script(
            lambda _idx, _cur: page,
            max_results=1,
            months=1,
            today=date(2026, 1, 15),
        )
        self.assertEqual(len(results), 1)
        self.assertEqual(cursors, [0])
        self.assertNotIn("stopped early", out)


if __name__ == "__main__":
    unittest.main()
