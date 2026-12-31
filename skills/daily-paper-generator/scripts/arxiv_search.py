#!/usr/bin/env python3
"""
Research paper search helper for arXiv and bioRxiv.

Usage:
    python arxiv_search.py --query "test-time adaptation" --source both --max-results 30
    python arxiv_search.py --keywords multimodal representation learning --source arxiv
    python arxiv_search.py --query "protein language model" --source biorxiv --months 6
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote_plus
from urllib.request import urlopen

import feedparser


def _safe_parse_date(value: str) -> Optional[datetime]:
    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(value[:19], fmt)
        except ValueError:
            continue
    return None


def _utc_today() -> date:
    # feedparser normalizes published_parsed to UTC.
    return datetime.now(timezone.utc).date()


def _date_window(months: int, today: Optional[date]) -> Tuple[date, date]:
    end = today or _utc_today()
    return end - timedelta(days=months * 30), end


def _token_match(text: str, query: str) -> bool:
    query_tokens = [t.lower() for t in query.split() if t != "+"]
    if not query_tokens:
        return not query.strip()
    hay = text.lower()
    return all(tok in hay for tok in query_tokens)


# Requiring common connective words such as "for" can exclude otherwise matching papers.
ARXIV_STOP_WORDS = {"a", "an", "and", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with"}


def _arxiv_terms(query: str) -> str:
    # Keep explicit arXiv expressions intact. The API joins unqualified free text with OR.
    unquoted = re.sub(r'"[^"]*"', "", query)
    if re.search(r"(?:^|\s)(?:ANDNOT|AND|OR)(?=\s|$)|[()]|(?:^|\s)\w+:", unquoted):
        return query
    terms = []
    for phrase, word in re.findall(r'"([^"]+)"|(\S+)', query):
        if phrase.strip():
            terms.append(f'all:"{phrase.strip()}"')
        elif re.search(r"\w", word) and word.lower() not in ARXIV_STOP_WORDS:
            terms.append(f"all:{word}")
    return " AND ".join(terms)


def search_arxiv(
    query: str,
    max_results: int = 50,
    categories: Optional[List[str]] = None,
    months: int = 3,
    *,
    today: Optional[date] = None,
) -> List[Dict]:
    base_url = "https://export.arxiv.org/api/query?"

    clauses = []
    if categories:
        clauses.append(" OR ".join([f"cat:{cat}" for cat in categories]))
    terms = _arxiv_terms(query)
    if not terms:
        print("[arXiv] no search terms")
        return []
    clauses.append(terms)
    search_query = "search_query=" + quote_plus(" AND ".join(f"({c})" for c in clauses))

    params = f"&start=0&max_results={max_results}&sortBy=submittedDate&sortOrder=descending"
    url = base_url + search_query + params

    print(f"[arXiv] searching: {url}")
    start_date, end_date = _date_window(months, today)
    feed = feedparser.parse(url)
    papers: List[Dict] = []

    for entry in feed.entries:
        if re.match(r"https?://arxiv\.org/api/errors(?:#|$)", entry.id):
            print(f"[arXiv] {entry.summary}")
            return []
        published = datetime(*entry.published_parsed[:6])
        if not start_date <= published.date() <= end_date:
            continue

        authors = [author.name for author in entry.authors] if getattr(entry, "authors", None) else []
        first_author = authors[0] if authors else "Unknown"
        arxiv_id = entry.id.split("/abs/")[-1]
        arxiv_link = f"https://arxiv.org/abs/{arxiv_id}"
        summary = re.sub(r"\s+", " ", entry.summary).strip()

        papers.append(
            {
                "source": "arxiv",
                "title": entry.title.strip(),
                "authors": authors,
                "first_author": first_author,
                "summary": summary,
                "published": published.strftime("%Y-%m-%d"),
                "id": arxiv_id,
                "arxiv_id": arxiv_id,
                "link": arxiv_link,
                "arxiv_link": arxiv_link,
                "pdf_link": f"https://arxiv.org/pdf/{arxiv_id}.pdf",
                "categories": [tag.term for tag in getattr(entry, "tags", [])],
            }
        )

    print(f"[arXiv] found {len(papers)} papers in last {months} month(s)")
    return papers


# bioRxiv lists a few hundred records a day, 30 per page. A search that needs several
# times that many pages for its date range is not going to finish.
BIORXIV_MAX_PAGES_PER_DAY = 50


def search_biorxiv(
    query: str, max_results: int = 50, months: int = 3, *, today: Optional[date] = None
) -> List[Dict]:
    start_date, end_date = _date_window(months, today)

    cursor = 0
    papers: List[Dict] = []

    # Retry unavailable ranges only while they overlap the requested dates.
    shift_days = 0
    while True:
        probe_start = start_date - timedelta(days=shift_days)
        probe_end = end_date - timedelta(days=shift_days)
        window_url = (
            "https://api.biorxiv.org/details/biorxiv/"
            f"{probe_start.isoformat()}/{probe_end.isoformat()}"
        )
        with urlopen(f"{window_url}/0", timeout=30) as response:
            probe_payload = json.loads(response.read().decode("utf-8"))
        message = (probe_payload.get("messages") or [{}])[0]
        status = message.get("status", "").strip().lower()
        if status != "not available at this time":
            break
        shift_days += 365
        if shift_days > min(365 * 8, (end_date - start_date).days):
            print("[bioRxiv] API unavailable for the requested date range.")
            return []

    if shift_days:
        print(
            f"[bioRxiv] API accepted {probe_start} to {probe_end}. "
            f"Keeping only papers dated {start_date} to {end_date}."
        )

    # The successful probe already contains the first page of results.
    seen_versions = set()
    seen_pages = set()
    max_pages = BIORXIV_MAX_PAGES_PER_DAY * ((end_date - start_date).days + 1)
    pages = 0
    stopped_early = ""
    payload = probe_payload
    while len(papers) < max_results:
        message = (payload.get("messages") or [{}])[0]
        # A replay of an earlier page must not contribute duplicate papers.
        if message.get("cursor") is not None and str(message["cursor"]) != str(cursor):
            stopped_early = f"the API returned offset {message['cursor']} instead"
            break
        collection = payload.get("collection", [])
        if not collection:
            break
        if message.get("cursor") is None:
            # Without a cursor, a page seen before means the service is cycling.
            digest = hashlib.sha256(json.dumps(collection, sort_keys=True).encode()).digest()
            if digest in seen_pages:
                stopped_early = "the API repeated an earlier page"
                break
            seen_pages.add(digest)
        pages += 1

        for item in collection:
            title = item.get("title", "").strip()
            abstract = re.sub(r"\s+", " ", item.get("abstract", "")).strip()
            merged_text = f"{title} {abstract}"
            if not _token_match(merged_text, query):
                continue

            published = item.get("date", "")
            parsed = _safe_parse_date(published)
            if parsed is None:
                # An undated result from a shifted range may predate the request.
                if shift_days:
                    continue
            elif not start_date <= parsed.date() <= end_date:
                continue

            author_text = item.get("authors") or ""
            authors = [a.strip() for a in author_text.split(";") if a.strip()]
            first_author = authors[0] if authors else "Unknown"

            doi = item.get("doi", "").strip()
            version = str(item.get("version", "1")).strip() or "1"
            if doi:
                if (doi, version) in seen_versions:
                    continue
                seen_versions.add((doi, version))
                link = f"https://www.biorxiv.org/content/{doi}v{version}"
            else:
                link = item.get("url", "")

            papers.append(
                {
                    "source": "biorxiv",
                    "title": title,
                    "authors": authors,
                    "first_author": first_author,
                    "summary": abstract,
                    "published": published,
                    "id": doi or item.get("title", "")[:80],
                    "doi": doi,
                    "link": link,
                    "pdf_link": f"{link}.full.pdf" if link else "",
                    "categories": [item.get("category", "")],
                }
            )

            if len(papers) >= max_results:
                break

        if len(papers) >= max_results:
            break
        cursor += len(collection)
        try:
            total = int(message["total"])
        except (KeyError, TypeError, ValueError):
            # Without a total, only a full details page suggests more records.
            if len(collection) < 30:
                break
        else:
            if cursor >= total:
                break
        if pages >= max_pages:
            stopped_early = f"reached the limit of {max_pages} pages for this date range"
            break

        url = f"{window_url}/{cursor}"
        print(f"[bioRxiv] fetching: {url}")
        with urlopen(url, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))

    if stopped_early:
        print(
            f"[bioRxiv] stopped early at record offset {cursor}: {stopped_early}. "
            "Results may be incomplete."
        )
    print(f"[bioRxiv] found {len(papers)} papers in last {months} month(s)")
    return papers


def search_papers(
    query: str,
    source: str,
    max_results: int,
    months: int,
    categories: Optional[List[str]],
) -> List[Dict]:
    if source == "arxiv":
        return search_arxiv(query=query, max_results=max_results, categories=categories, months=months)
    if source == "biorxiv":
        return search_biorxiv(query=query, max_results=max_results, months=months)

    # Use the same UTC day even if the first request spans midnight.
    today = _utc_today()
    per_source = max(10, max_results)
    arxiv = search_arxiv(
        query=query, max_results=per_source, categories=categories, months=months, today=today
    )
    biorxiv = search_biorxiv(query=query, max_results=per_source, months=months, today=today)

    merged = arxiv + biorxiv
    merged.sort(key=lambda x: x.get("published", ""), reverse=True)
    return merged[:max_results]


def print_papers(papers: List[Dict], limit: int = 10) -> None:
    print(f"\n=== Top {min(limit, len(papers))} paper(s) ===\n")
    for i, paper in enumerate(papers[:limit], start=1):
        print(f"[{i}] ({paper.get('source', 'unknown')}) {paper.get('title', 'Untitled')}")
        print(f"    Authors: {paper.get('first_author', 'Unknown')} et al.")
        print(f"    Date: {paper.get('published', 'Unknown')}")
        print(f"    Link: {paper.get('link', '')}")
        summary = paper.get("summary", "")
        print(f"    Abstract: {summary[:150]}...")
        print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Search papers from arXiv and bioRxiv")
    parser.add_argument("--query", "-q", type=str, help="search query")
    parser.add_argument("--keywords", "-k", nargs="+", help="keyword list")
    parser.add_argument("--source", "-s", choices=["arxiv", "biorxiv", "both"], default="both")
    parser.add_argument("--max-results", "-n", type=int, default=50, help="max number of returned papers")
    parser.add_argument(
        "--categories",
        "-c",
        nargs="+",
        default=["cs.CV", "cs.LG", "cs.AI", "q-bio.NC"],
        help="arXiv categories (used only when source includes arxiv)",
    )
    parser.add_argument(
        "--months", "-m", type=int, default=3,
        help="only keep papers from 30 x N days ago through today (UTC, both dates included)",
    )
    parser.add_argument("--output", "-o", type=str, help="output JSON path")

    args = parser.parse_args()

    if args.query:
        query = args.query.strip()
    elif args.keywords:
        query = " ".join(args.keywords).strip()
    else:
        query = "machine learning"

    papers = search_papers(
        query=query,
        source=args.source,
        max_results=args.max_results,
        months=args.months,
        categories=args.categories,
    )

    print_papers(papers, limit=10)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(papers, f, ensure_ascii=False, indent=2)
        print(f"\nSaved results to: {args.output}")


if __name__ == "__main__":
    main()
