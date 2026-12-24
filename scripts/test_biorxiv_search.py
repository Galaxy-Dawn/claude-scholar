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

    def test_no_results(self):
        self.assertEqual(self.search_pages([]), ([], [0]))


if __name__ == "__main__":
    unittest.main()
