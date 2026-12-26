#!/usr/bin/env python3
"""Offline checks for the bioRxiv details endpoint."""

import importlib.util
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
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


if __name__ == "__main__":
    unittest.main()
