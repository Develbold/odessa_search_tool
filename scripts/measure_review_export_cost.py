"""Measure the per-document truncation budget for the review documents
store (R036, D022's "measured truncation budget"; same method as
scripts/measure_evidence_cost.py for R019).

This script is OFFLINE and CACHE-FREE by construction: it never touches
.odessa_cache, never constructs an HTTP session, and never opens a
network connection (tests/test_measure_review_export_cost.py pins both
by monkeypatching socket and by asserting no cache/http import).  It
builds a deterministic synthetic corpus of 60 documents (sizes anchored
to the committed cache anchors: smallest ~5 KB, median ~175 KB, largest
3.3 MB -- scripts/measure_evidence_cost.py constants, docs/open_tasks.md
sections 5-6), builds a graph citing every corpus URL, and runs the REAL
odessa_tool.review_export.export_review into a temporary directory at
each candidate cap.  Nothing is written outside a temp dir.

Measured numbers (2026-09-21, 60-document corpus, 35,161,670 corpus
chars total; see docs/open_tasks.md section 15):

    cap 50000    store  2,500,407 bytes    42 truncated     7.0% retained
    cap 100000   store  4,431,818 bytes    35 truncated    12.4% retained
    cap 200000   store  7,640,140 bytes    29 truncated    21.4% retained
    cap 400000   store 12,702,190 bytes    22 truncated    35.6% retained
    cap 0        store 35,693,214 bytes     0 truncated   100.0% retained

    Chosen default: 200000 -- the smallest candidate cap that stores the
    anchor-corpus median document (174,680 chars) whole, capping only the
    outliers above it.  The numbers do not argue for a smaller cap (the
    median document would be truncated) or a larger one (the 3.3 MB tail
    would cost ~5 MB more stored bytes for evidence that is mostly
    repeated row text beyond 200k chars).

Usage:
  python scripts/measure_review_export_cost.py
  python scripts/measure_review_export_cost.py --documents 8   # quick smoke-check
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
from pathlib import Path

# Always import the odessa_tool that ships next to this script: an editable
# install (pip install -e .) can map the package name to a different
# checkout, and scripts/measure_review_export_cost.py must measure the
# code it lives with -- never a stale installed copy.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import export_review

# Candidate caps: {50_000, 100_000, 200_000, 400_000, 0 (unlimited)}.
_CANDIDATE_CAPS = (50_000, 100_000, 200_000, 400_000, 0)

# Corpus anchors mirrored from scripts/measure_evidence_cost.py /
# docs/open_tasks.md sections 5-6 (committed .odessa_cache census):
# smallest cached document ~5 KB, median ~175 KB, largest 3.3 MB.
_N_DOCUMENTS = 60
_SMALLEST_DOC_CHARS = 5_000
_LARGEST_DOC_CHARS = 3_300_000
_LADDER_EXPONENT = 0.87  # chosen so the 60-doc median lands at ~174,680 chars

# Synthetic repeated row text (same shape as measure_evidence_cost.py's
# calibration sheet): plain ASCII, no real names, no real data.
_DOCUMENT_SHEET = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
    "                           Elise             3 Jun 1925 Waldheim\n"
)
_EVIDENCE_SNIPPET = _DOCUMENT_SHEET.splitlines()[0]


def _document_sizes(n: int = _N_DOCUMENTS) -> list[int]:
    """Deterministic size ladder: n documents from ~5 KB to 3.3 MB whose
    median lands near the committed 175 KB anchor (see module docstring)."""
    ratio = _LARGEST_DOC_CHARS / _SMALLEST_DOC_CHARS
    return [
        round(_SMALLEST_DOC_CHARS * ratio ** ((i / (n - 1)) ** _LADDER_EXPONENT))
        for i in range(n)
    ]


def _document_text(target_chars: int) -> str:
    """Synthetic repeated row text of exactly target_chars characters."""
    reps = -(-target_chars // len(_DOCUMENT_SHEET))  # ceil division
    return (_DOCUMENT_SHEET * reps)[:target_chars]


def _build_corpus(n: int) -> tuple[list[str], dict[str, str]]:
    """Return (urls, document_texts) -- the synthetic corpus the crawl
    'processed' (all fetched full text, so no snippet fallback applies)."""
    sizes = _document_sizes(n)
    urls = [f"https://example.invalid/doc_{i:04d}.txt" for i in range(n)]
    return urls, {url: _document_text(size) for url, size in zip(urls, sizes)}


def _build_graph(urls: list[str]) -> PersonGraph:
    """A graph citing every corpus URL (one person per URL, three cited
    facts each) -- the citation load the real review export sees."""
    variants = load_variant_table()
    graph = PersonGraph()
    for i, url in enumerate(urls):
        person = graph.get_or_create_person(f"Given{i:04d}", f"Surname{i:04d}", variants, 0)
        graph.merge_person_attrs(
            person.id,
            fact_sources={
                "birth_year": FactSource(url, _EVIDENCE_SNIPPET),
                "birth_place": FactSource(url, _EVIDENCE_SNIPPET),
                "sex": FactSource(url, _EVIDENCE_SNIPPET),
            },
            birth_year=str(1850 + (i % 100)),
            birth_place=f"Village{i % 50}",
            sex="M" if i % 2 == 0 else "F",
        )
    return graph


def _measure_cap(graph: PersonGraph, document_texts: dict[str, str], cap: int) -> dict:
    """Run the REAL export_review at one cap in a fresh temp dir; return
    the measured row: documents-store bytes, truncated-document count, and
    percent of corpus characters retained (read back from the index, so
    the numbers describe what export_review actually stored)."""
    corpus_chars = sum(len(text) for text in document_texts.values())
    with tempfile.TemporaryDirectory() as tmpdir:
        base = Path(tmpdir)
        index_path = base / "Karl_Stumpp_review.json"
        documents_dir = base / "Karl_Stumpp_review_documents"
        counts = export_review(
            graph,
            document_texts,
            {},  # every corpus document is fetched full text; no snippets
            index_path,
            documents_dir,
            subject_given="Karl",
            subject_surname="Stumpp",
            max_document_chars=cap,
        )
        store_bytes = sum(path.stat().st_size for path in documents_dir.iterdir())
        entries = json.loads(index_path.read_text(encoding="utf-8"))["documents"]
        stored = sum(entry["stored_chars"] or 0 for entry in entries)
        full = sum(entry["full_chars"] or 0 for entry in entries)
    retained_pct = round(stored / corpus_chars * 100, 1) if full else 0.0
    return {
        "store_bytes": store_bytes,
        "truncated": counts["truncated"],
        "stored_chars": stored,
        "full_chars": full,
        "retained_pct": retained_pct,
    }


def _recommend_default() -> tuple[int, int]:
    """The measured recommendation: the smallest candidate cap that stores
    the anchor-corpus (60-document) median document whole.  Derived from
    the numbers, not asserted -- if the anchors move, this moves and the
    config/tests must be updated to match (see docs/open_tasks.md §15)."""
    anchor_sizes = sorted(_document_sizes(_N_DOCUMENTS))
    median_chars = statistics.median(anchor_sizes)
    for cap in sorted(_CANDIDATE_CAPS):
        if cap != 0 and cap >= median_chars:
            return cap, median_chars
    return 0, median_chars  # no candidate keeps the median whole


def _fmt_int(value: int) -> str:
    return f"{value:,}"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Measure per-document truncation budgets for the review documents "
            "store (R036). Offline, cache-free, synthetic data, temp dir only."
        ),
    )
    parser.add_argument(
        "--documents", type=int, default=_N_DOCUMENTS,
        help=f"Number of synthetic documents (default {_N_DOCUMENTS}; the "
             f"recommendation is always derived from the full anchor corpus)",
    )
    args = parser.parse_args(argv)
    n = args.documents

    urls, document_texts = _build_corpus(n)
    graph = _build_graph(urls)
    corpus_chars = sum(len(text) for text in document_texts.values())

    sizes = sorted(len(document_texts[url]) for url in urls)
    print(f"Synthetic corpus: {n:,} documents, {_fmt_int(corpus_chars)} chars total")
    print(f"  sizes: min {_fmt_int(sizes[0])}, median {_fmt_int(round(statistics.median(sizes)))}, "
          f"max {_fmt_int(sizes[-1])} chars")
    print(f"  anchors (committed cache census): ~5 KB smallest, ~175 KB median, "
          f"3.3 MB largest")
    print()

    header = (f"{'cap':>12}  {'docs-store bytes':>18}  {'truncated':>10}  "
              f"{'% corpus chars retained':>24}")
    print(header)
    print("-" * len(header))
    for cap in _CANDIDATE_CAPS:
        row = _measure_cap(graph, document_texts, cap)
        label = f"{cap:,}" if cap else "0 (unlimited)"
        print(f"{label:>12}  {_fmt_int(row['store_bytes']):>18}  "
              f"{row['truncated']:>10,}  {row['retained_pct']:>23.1f}%")
    print()

    chosen, anchor_median = _recommend_default()
    rationale = (
        f"smallest candidate cap storing the anchor-corpus median document "
        f"({_fmt_int(round(anchor_median))} chars) whole"
        if chosen else
        "no candidate keeps the anchor-corpus median document whole"
    )
    print(
        f"Recommendation: chosen default --review-max-document-chars = {chosen:,}"
        f" ({rationale}); CrawlConfig.review_document_max_chars must match."
    )


if __name__ == "__main__":
    main()