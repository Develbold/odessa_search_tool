"""Integration test: when the request budget runs out mid-search for one
person, the crawl should finish that person's own search/document-fetch
pass (rather than leaving them partially searched) and only then stop --
never starting a new person afterward."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.http_client import RequestBudgetExceeded
from odessa_tool.models import SearchHit

_DOC_URL = "https://example.invalid/otto_family.txt"
_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)


def test_run_crawl_finishes_current_persons_search_before_stopping_on_budget(monkeypatch):
    search_calls: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        search_calls.append((given, surname))
        if (given, surname) == ("Otto", "Weber"):
            # Simulate the budget having just run out mid-search: the
            # first attempt fails, and only succeeds once crawl.py has
            # set allow_over_budget after catching the exception.
            if not session.allow_over_budget:
                raise RequestBudgetExceeded("budget exhausted mid-search")
            return [SearchHit(document_url=_DOC_URL, snippet=_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _TEXT if url == _DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=2,
        max_requests=1,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_budget")
    graph = crawl.run_crawl(config, logger)

    # Otto's own search was retried and completed despite the budget
    # having already run out -- his family was fully discovered.
    people_by_given = {p.primary_given: p for p in graph.people()}
    assert "Anna" in people_by_given
    assert "Karl" in people_by_given

    # But no new person's search started after Otto: Anna and Karl were
    # both discovered/enqueued, yet neither was ever searched themselves
    # (Otto himself is searched twice -- the failed attempt, then the
    # retry that completes once allow_over_budget is set).
    assert set(search_calls) == {("Otto", "Weber")}
