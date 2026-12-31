#!/usr/bin/env python3
"""Offline date-window checks for the daily paper search."""

import importlib.util
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "skills/daily-paper-generator/scripts/arxiv_search.py"
spec = importlib.util.spec_from_file_location("arxiv_search", SCRIPT)
search = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"feedparser": SimpleNamespace(parse=None)}):
    spec.loader.exec_module(search)


class FixedClock(datetime):
    instant = datetime.fromisoformat("2026-01-15T12:30:00+00:00")

    @classmethod
    def now(cls, tz=None):
        return cls.instant.astimezone(tz) if tz else cls.instant.replace(tzinfo=None)


@patch.object(search, "datetime", FixedClock)
class PaperWindowTest(unittest.TestCase):
    def arxiv(self, timestamps):
        entries = [
            SimpleNamespace(
                id=f"https://arxiv.org/abs/2512.0000{i}",
                published_parsed=datetime.fromisoformat(stamp).utctimetuple(),
                title="Ranking",
                summary="Search",
            )
            for i, stamp in enumerate(timestamps)
        ]
        feed = SimpleNamespace(entries=entries)
        with patch.object(search.feedparser, "parse", return_value=feed), redirect_stdout(io.StringIO()):
            return [p["published"] for p in search.search_arxiv("ranking", months=1)]

    def test_arxiv_includes_the_entire_first_utc_day(self):
        stamps = ["2025-12-15T23:59:59", "2025-12-16T00:00:00", "2025-12-16T23:59:59",
                  "2026-01-15T00:00:00", "2026-01-16T00:00:00"]
        self.assertEqual(self.arxiv(stamps), ["2025-12-16", "2025-12-16", "2026-01-15"])

    def test_arxiv_when_utc_is_already_tomorrow(self):
        with patch.object(FixedClock, "instant", datetime.fromisoformat("2026-01-15T23:30:00-08:00")):
            stamps = ["2026-01-16T07:05:00", "2025-12-16T02:00:00"]
            self.assertEqual(self.arxiv(stamps), ["2026-01-16"])

    def test_arxiv_when_utc_is_still_yesterday(self):
        with patch.object(FixedClock, "instant", datetime.fromisoformat("2026-01-15T00:30:00+08:00")):
            stamps = ["2025-12-16T00:05:00+08:00", "2026-01-15T08:00:00+08:00"]
            self.assertEqual(self.arxiv(stamps), ["2025-12-15"])

    def biorxiv(self, dates, months=1, unavailable=0):
        intervals = []

        def fetch(url, timeout):
            intervals.append("/".join(url.split("/")[-3:-1]))
            if len(intervals) <= unavailable:
                payload = {"messages": [{"status": "not available at this time"}]}
            else:
                payload = {
                    "messages": [{"status": "ok", "total": len(dates)}],
                    "collection": [{"title": "Ranking", "date": d} for d in dates],
                }
            return io.BytesIO(json.dumps(payload).encode())

        with patch.object(search, "urlopen", fetch), redirect_stdout(io.StringIO()):
            papers = search.search_biorxiv("ranking", months=months)
        return [p["published"] for p in papers], intervals

    def test_biorxiv_includes_both_dates_in_the_request(self):
        dates = ["2025-12-15", "2025-12-16", "2026-01-15", "2026-01-16"]
        results, intervals = self.biorxiv(dates)
        self.assertEqual(set(intervals), {"2025-12-16/2026-01-15"})
        self.assertEqual(results, dates[1:3])

    def test_biorxiv_requests_the_same_utc_dates_as_arxiv(self):
        with patch.object(FixedClock, "instant", datetime.fromisoformat("2026-01-15T23:30:00-08:00")):
            results, intervals = self.biorxiv(["2025-12-16", "2025-12-17", "2026-01-16"])
            self.assertEqual(set(intervals), {"2025-12-17/2026-01-16"})
            self.assertEqual(results, ["2025-12-17", "2026-01-16"])

    def test_unavailable_month_does_not_substitute_earlier_years(self):
        for unavailable, old in [(1, "2025-01-15"), (8, "2017-12-18")]:
            with self.subTest(unavailable=unavailable):
                results, intervals = self.biorxiv([old], unavailable=unavailable)
                self.assertEqual(results, [])
                self.assertEqual(intervals, ["2025-12-16/2026-01-15"])

    def test_overlapping_retry_respects_the_original_start_date(self):
        dates = ["2023-12-22", "2024-12-20", "2024-12-21", "2025-01-15", "", "unknown"]
        results, intervals = self.biorxiv(dates, months=13, unavailable=1)
        self.assertEqual(intervals[:2], ["2024-12-21/2026-01-15", "2023-12-22/2025-01-15"])
        self.assertEqual(results, ["2024-12-21", "2025-01-15"])


@patch.object(search, "datetime", FixedClock)
class MergedPaperOrderTest(unittest.TestCase):
    def merged(self, arxiv_stamps, biorxiv_dates, max_results=10, months=1):
        entries = [
            SimpleNamespace(
                id=f"https://arxiv.org/abs/2601.0000{i}",
                published_parsed=datetime.fromisoformat(stamp).utctimetuple(),
                title=f"arXiv {stamp[:10]}",
                summary="Ranking",
            )
            for i, stamp in enumerate(arxiv_stamps)
        ]
        feed = SimpleNamespace(entries=entries)
        records = [
            {"title": f"Ranking bioRxiv {d!r}", "doi": f"10.1101/{i}", "date": d}
            for i, d in enumerate(biorxiv_dates)
        ]

        def fetch(url, timeout):
            payload = {
                "messages": [{"status": "ok", "total": str(len(records))}],
                "collection": records,
            }
            return io.BytesIO(json.dumps(payload).encode())

        with patch.object(search.feedparser, "parse", return_value=feed), \
                patch.object(search, "urlopen", fetch), \
                redirect_stdout(io.StringIO()):
            return search.search_papers("ranking", "both", max_results, months, None)

    def test_merged_null_date_does_not_crash_and_sorts_last(self):
        papers = self.merged(
            ["2026-01-14T09:00:00", "2026-01-10T09:00:00"],
            ["2026-01-12", None],
        )
        self.assertEqual(
            [p["title"] for p in papers],
            ["arXiv 2026-01-14", "Ranking bioRxiv '2026-01-12'", "arXiv 2026-01-10", "Ranking bioRxiv None"],
        )
        self.assertIsNone(papers[-1]["published"])

    def test_merged_free_text_dates_sort_last_in_original_order(self):
        papers = self.merged(
            ["2026-01-14T09:00:00", "2026-01-10T09:00:00"],
            ["2026-01-12", "unknown", "not-a-date"],
        )
        self.assertEqual(
            [p["title"] for p in papers],
            [
                "arXiv 2026-01-14",
                "Ranking bioRxiv '2026-01-12'",
                "arXiv 2026-01-10",
                "Ranking bioRxiv 'unknown'",
                "Ranking bioRxiv 'not-a-date'",
            ],
        )
        self.assertEqual(
            [p["published"] for p in papers],
            ["2026-01-14", "2026-01-12", "2026-01-10", "unknown", "not-a-date"],
        )

    def test_merged_non_padded_date_sorts_by_parsed_date(self):
        papers = self.merged(
            ["2026-01-14T09:00:00", "2026-01-10T09:00:00"],
            ["2026-1-9", "2026-01-12", "2026-01-11T08:00:00Z"],
        )
        self.assertEqual(
            [p["title"] for p in papers],
            [
                "arXiv 2026-01-14",
                "Ranking bioRxiv '2026-01-12'",
                "Ranking bioRxiv '2026-01-11T08:00:00Z'",
                "arXiv 2026-01-10",
                "Ranking bioRxiv '2026-1-9'",
            ],
        )
        self.assertEqual(papers[-1]["published"], "2026-1-9")

    def test_merged_max_results_keeps_newest_dated_papers_over_bad_dates(self):
        for bad_dates in (["2026-01-12", "unknown"], ["2026-01-12", None]):
            with self.subTest(bad_dates=bad_dates):
                papers = self.merged(
                    ["2026-01-14T09:00:00", "2026-01-10T09:00:00"],
                    bad_dates,
                    max_results=2,
                )
                self.assertEqual(
                    [p["published"] for p in papers],
                    ["2026-01-14", "2026-01-12"],
                )

    def test_merged_all_dated_order_matches_base(self):
        papers = self.merged(
            ["2026-01-14T09:00:00", "2026-01-12T09:00:00", "2026-01-10T09:00:00"],
            ["2026-01-12", "2026-01-11", "2026-01-10"],
        )
        self.assertEqual(
            [(p["source"], p["published"]) for p in papers],
            [
                ("arxiv", "2026-01-14"),
                ("arxiv", "2026-01-12"),
                ("biorxiv", "2026-01-12"),
                ("biorxiv", "2026-01-11"),
                ("arxiv", "2026-01-10"),
                ("biorxiv", "2026-01-10"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
