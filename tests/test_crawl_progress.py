"""What a running crawl publishes for the live status display.

The display is only as honest as what the crawl hands it, so these pin
down that the state object actually tracks the run: who is being
searched now, what is left in the queue, and how far through the current
person's search and document-reading passes it is.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl, site
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit
from odessa_tool.tui import CrawlState

_DOC_URL = "https://example.invalid/otto_family.txt"
_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)

_FORM_CONFIG = {
    "action_url": "https://example.invalid/search.cgi",
    "method": "get",
    "query_field_name": "query",
    "category_field_name": "db",
    "category_map": {"Bessarabian Collection": "bess", "Cemetery Records": "cem"},
}


class _StubSession:
    def __init__(self):
        self.config = CrawlConfig(
            given_name="Karl", surname="Stumpp", contact="test@example.invalid",
        )


def _run(monkeypatch, state: CrawlState | None, max_tree_search_depth: int = 2):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger,
                                   village_filter, max_hits, state=None):
        if (given, surname) == ("Otto", "Weber"):
            return [SearchHit(document_url=_DOC_URL, snippet=_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _TEXT if url == _DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto", surname="Weber", max_tree_search_depth=max_tree_search_depth,
        max_requests=100, contact="test@example.invalid",
    )
    return crawl.run_crawl(config, logging.getLogger("test_crawl_progress"), state=state)


def test_run_crawl_without_state_is_unaffected(monkeypatch):
    graph = _run(monkeypatch, None)
    assert {p.primary_given for p in graph.people()} >= {"Otto", "Anna", "Karl"}


def test_run_crawl_publishes_its_working_set(monkeypatch):
    state = CrawlState()
    graph = _run(monkeypatch, state)

    assert state.graph is graph
    assert state.session is not None
    assert state.queue is not None
    assert state.visited is not None
    assert state.variant_table is not None
    assert state.root_name == "Otto Weber"
    assert state.max_tree_search_depth == 2
    # The root id has to be the Person run_crawl actually created, or the
    # linked count would measure the wrong component.
    assert state.root_id == next(p.id for p in graph.people() if p.primary_given == "Otto")


def test_run_crawl_reports_who_it_is_searching(monkeypatch):
    seen: list[tuple[str, str, int]] = []
    state = CrawlState()

    real_extract = crawl.extract_relatives

    def spy_extract(*args, **kwargs):
        seen.append(state.current)
        return real_extract(*args, **kwargs)

    monkeypatch.setattr(crawl, "extract_relatives", spy_extract)
    _run(monkeypatch, state)

    assert ("Otto", "Weber", 0) in seen


def test_run_crawl_reports_document_reading_progress(monkeypatch):
    phases: list[tuple[str, int, int]] = []
    state = CrawlState()

    real_extract = crawl.extract_relatives

    def spy_extract(*args, **kwargs):
        if state.phase is not None:
            phases.append((state.phase.name, state.phase.done, state.phase.total))
        return real_extract(*args, **kwargs)

    monkeypatch.setattr(crawl, "extract_relatives", spy_extract)
    _run(monkeypatch, state)

    assert ("reading", 1, 1) in phases


def test_search_all_categories_reports_which_category_it_is_on(monkeypatch):
    phases: list[tuple[str, int, int, str]] = []
    state = CrawlState()

    def fake_run_search(session, form_config, name, category_display, category_value, logger):
        phases.append((state.phase.name, state.phase.done, state.phase.total, state.phase.detail))
        return []

    monkeypatch.setattr(site, "run_search", fake_run_search)
    site.search_all_categories(
        _StubSession(), _FORM_CONFIG, "Karl", "Stumpp",
        logging.getLogger("test_crawl_progress"), [], 20, state=state,
    )

    # Both name orders are searched per category, so each category is
    # reported twice -- the count is of categories, not of requests.
    assert phases[0] == ("searching", 1, 2, "Bessarabian Collection")
    assert phases[-1] == ("searching", 2, 2, "Cemetery Records")


def test_search_all_categories_without_state_still_works(monkeypatch):
    monkeypatch.setattr(site, "run_search",
                        lambda session, form_config, name, cd, cv, logger: [])
    assert site.search_all_categories(
        _StubSession(), _FORM_CONFIG, "Karl", "Stumpp",
        logging.getLogger("test_crawl_progress"), [], 20,
    ) == []
