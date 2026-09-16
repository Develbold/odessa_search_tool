"""A document is mined per *subject*, not once per crawl.

Family-sheet extraction is subject-relative: `_family_sheet_candidates`
only emits facts from sheets where the current subject is the husband,
wife, a child, or a grandparent. One multi-family Koblenz file therefore
yields completely different facts depending on who is being searched, so
skipping it for later subjects silently drops whole families.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_URL = "https://example.invalid/leipzig.txt"

# Two families on one page, sharing a set of grandparents. The crawl root
# matches the first sheet; only Adam Ahrensfeld matches the second.
_DOC = (
    "husband:   Ahrensfeld          Johann            24 Feb 1898 Leipzig\n"
    "wife:      Steinmark        Magdalena         25 Dec 1894 Sterbweideenstal\n"
    "father:    Ahrensfeld          Adam               7 Dec 1870 Leipzig\n"
    "mother:    Woltdammholz       Maria              8 Jun 1875 Kulm\n"
    "\n"
    "husband:   Ahrensfeld          Daniel            14 Dec 1909 Leipzig    m. 12 Nov 1933 in Leipzig\n"
    "wife:      Quirlbach            Maria             23 May 1909 Leipzig\n"
    "children:                  Arnold            23 Apr 1935 Leipzig\n"
    "father:    Ahrensfeld          Adam               7 Dec 1870 Leipzig\n"
    "mother:    Woltdammholz       Maria              8 Jun 1875 Kulm\n"
)
# What the search result alone shows -- the matched line, not the sheet.
_SNIPPET = "father:    Ahrensfeld          Adam               7 Dec 1870 Leipzig\n"


def _run(monkeypatch):
    fetches: list[str] = []

    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})
    monkeypatch.setattr(
        crawl, "search_all_categories",
        lambda session, fc, given, surname, logger, vf, mh, state=None: [
            SearchHit(document_url=_URL, snippet=_SNIPPET)
        ],
    )

    def fake_fetch_document(session, url, logger):
        fetches.append(url)
        return _DOC

    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Johann", surname="Ahrensfeld",
        max_tree_search_depth=3, max_requests=100, contact="test@example.invalid",
        use_cache=False, cache_dir=None,
    )
    graph = crawl.run_crawl(config, logging.getLogger("test_crawl_document_reuse"))
    return graph, fetches


def test_a_second_subject_still_sees_the_whole_document(monkeypatch):
    graph, _ = _run(monkeypatch)
    names = {p.display_name() for p in graph.people()}
    # Adam Ahrensfeld is reached from the first sheet, then searched himself;
    # his own second family lives further down the same document.
    assert "Adam Ahrensfeld" in names
    assert "Daniel Ahrensfeld" in names, "the second sheet's husband was never created"
    assert "Arnold Ahrensfeld" in names, "and neither were his children"


def test_reusing_a_document_costs_no_extra_fetch(monkeypatch):
    _, fetches = _run(monkeypatch)
    assert fetches.count(_URL) == 1, "the document must be fetched once and then reused"
