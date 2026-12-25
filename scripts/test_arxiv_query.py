#!/usr/bin/env python3
import importlib.util
import io
import sys
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

SCRIPT = Path(__file__).resolve().parents[1] / "skills/daily-paper-generator/scripts/arxiv_search.py"
feedparser = types.ModuleType("feedparser")
feedparser.parse = None
spec = importlib.util.spec_from_file_location("arxiv_search", SCRIPT)
search = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"feedparser": feedparser}):
    spec.loader.exec_module(search)


def arxiv_query(query, categories=None):
    feed = types.SimpleNamespace(entries=[])
    with patch.object(feedparser, "parse", return_value=feed) as parse, redirect_stdout(io.StringIO()):
        search.search_arxiv(query, max_results=10, categories=categories)
    return parse_qs(urlsplit(parse.call_args.args[0]).query)["search_query"][0]


class ArxivQueryTest(unittest.TestCase):
    def test_requires_every_word_within_categories(self):
        self.assertEqual(
            arxiv_query("test-time adaptation for medical imaging", ["cs.CV", "q-bio.NC"]),
            "(cat:cs.CV OR cat:q-bio.NC) AND "
            "(all:test-time AND all:adaptation AND all:medical AND all:imaging)",
        )

    def test_keyword_template_without_categories(self):
        self.assertEqual(
            arxiv_query("test-time adaptation + medical imaging + robustness"),
            "(all:test-time AND all:adaptation AND all:medical AND all:imaging AND all:robustness)",
        )

    def test_keeps_quoted_phrase(self):
        self.assertEqual(
            arxiv_query('"protein language model" interpretability'),
            '(all:"protein language model" AND all:interpretability)',
        )

    def test_operators_inside_a_phrase_are_literal(self):
        self.assertEqual(arxiv_query('"AND gate" circuit'), '(all:"AND gate" AND all:circuit)')

    def test_hyphenated_benchmark_name_is_not_a_boolean_operator(self):
        self.assertEqual(arxiv_query("OR-Bench evaluation", ["cs.CL"]),
                         "(cat:cs.CL) AND (all:OR-Bench AND all:evaluation)")

    def test_explicit_arxiv_expressions_are_grouped_but_not_rewritten(self):
        for query in ('diffusion OR flow matching', 'transformers ANDNOT vision',
                      '(diffusion OR "flow matching") protein', 'ti:transformers AND au:vaswani'):
            with self.subTest(query=query):
                self.assertEqual(arxiv_query(query, ["cs.AI"]), f"(cat:cs.AI) AND ({query})")

    def test_empty_terms_do_not_expand_to_the_entire_category(self):
        with patch.object(feedparser, "parse") as parse, redirect_stdout(io.StringIO()):
            self.assertEqual(search.search_arxiv("the + for", categories=["cs.AI"]), [])
            parse.assert_not_called()

    def test_api_error_is_not_a_paper(self):
        error = types.SimpleNamespace(id="https://arxiv.org/api/errors#query", summary="Invalid query")
        feed = types.SimpleNamespace(entries=[error])
        with patch.object(feedparser, "parse", return_value=feed), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(search.search_arxiv("ti:example"), [])
        self.assertIn(error.summary, out.getvalue())


if __name__ == "__main__":
    unittest.main()
