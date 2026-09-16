"""Integration test for a real bug found reviewing Gramps' import of a
live crawl: two different real people sharing the same two names across
generations (a grandson named after his grandfather) got merged by
name-only identity matching into just two Person nodes, which then
ended up recorded as *each other's* parent -- a cycle. Gramps displayed
this as "son and father of the same person," which is impossible."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_KARL_DOC_URL = "https://example.invalid/karl.txt"
_JAKOB_DOC_URL = "https://example.invalid/jakob.txt"

# Real source pattern (bipart3.txt): a flat census-index list where
# "Karl" (b. 1859) is son of an elder "Jakob", and years later that same
# elder Jakob's own grandson is *also* named "Jakob" (b. 1889) and is
# son of Karl -- two distinct real "Jakob Tannberg"s, collapsed into
# one Person by the tool's name-only matching.
_KARL_TEXT = "Karl Tannberg, born 1861, son of Jakob Tannberg."
_JAKOB_TEXT = "Jakob Tannberg, born 1891, son of Karl Tannberg."


def test_run_crawl_rejects_parent_child_edge_that_would_create_a_cycle(monkeypatch):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Karl", "Tannberg"):
            return [SearchHit(document_url=_KARL_DOC_URL, snippet=_KARL_TEXT)]
        if (given, surname) == ("Jakob", "Tannberg"):
            return [SearchHit(document_url=_JAKOB_DOC_URL, snippet=_JAKOB_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return {_KARL_DOC_URL: _KARL_TEXT, _JAKOB_DOC_URL: _JAKOB_TEXT}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Karl",
        surname="Tannberg",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_cycle")
    graph = crawl.run_crawl(config, logger)

    people_by_given = {p.primary_given: p for p in graph.people()}
    karl = people_by_given["Karl"]
    jakob = people_by_given["Jakob"]

    parent_child_pairs = {
        (rel.person_a, rel.person_b) for rel in graph.relationships() if rel.type == "parent-child"
    }
    # Jakob -> Karl (established first) must survive...
    assert (jakob.id, karl.id) in parent_child_pairs
    # ...but Karl -> Jakob must NOT also be recorded -- that would be a cycle.
    assert (karl.id, jakob.id) not in parent_child_pairs

    # the rejected candidate (Karl, as the "relative" named in Jakob's own
    # "son of Karl" mention) gets a note explaining why it wasn't linked
    assert any("ancestor" in note for note in karl.notes)
