"""End-to-end crawl tests for the couple-summary death remark (M047/S02, T03).

A family-group-sheet child row like::

    children:   Rosine   1 Apr 1886 Wittenberg   m. Johann Morgenbach, d. Dec 1929

states the CHILD's marriage and the *spouse's* death. T01 stopped the death
from landing on the child row and T02 resolved the remark name against the
sheet's husband/wife rows; this test pins the user-visible outcome through
the real crawl orchestrator (the S01 stubbed-transport harness): the final
``PersonGraph`` lands the death on the named spouse and never on the child,
and withholds it entirely when the name resolves to no sheet spouse.

All names and places here are synthetic (INV-05)."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_SHEET_URL = "https://example.invalid/tannenfeld_compiled_sheet.txt"

# A compiled multi-couple sheet: the first couple's child Rosine carries the
# couple-summary remark; the second couple is Rosine's own marriage, with her
# husband Johann Morgenbach as a husband row -- the one person the remark names.
_SHEET_TEXT = (
    "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
    "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
    "children:                 Rosine       1 Apr 1886 Wittenberg   m. Johann Morgenbach, d. Dec 1929\n"
    "husband:   Morgenbach     Johann       10 Jan 1884 Wittenberg\n"
    "wife:      Tannenfeld     Rosine       1 Apr 1886 Wittenberg\n"
)

# The same first couple, but the remark names someone this sheet never lists
# as a husband or wife -- no target, so the death must be withheld.
_ZERO_MATCH_SHEET_TEXT = (
    "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
    "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
    "children:                 Rosine       1 Apr 1886 Wittenberg   m. Johann Morgenbach, d. Dec 1929\n"
)


def _run(monkeypatch, text: str, logger_name: str):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Gottlieb", "Tannenfeld"):
            return [SearchHit(document_url=_SHEET_URL, snippet=text)]
        return []

    def fake_fetch_document(session, url, logger):
        return text if url == _SHEET_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Gottlieb",
        surname="Tannenfeld",
        max_tree_search_depth=1,
        max_requests=20,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, logging.getLogger(logger_name))


def _named(graph, given: str, surname: str):
    return [
        p for p in graph.people()
        if p.primary_given == given and p.primary_surname == surname
    ]


def test_spouse_remark_death_lands_on_the_spouse_not_the_child(monkeypatch):
    graph = _run(monkeypatch, _SHEET_TEXT, "test_crawl_spouse_death_remark_match")

    spouses = _named(graph, "Johann", "Morgenbach")
    assert spouses, [p.display_name() for p in graph.people()]
    assert spouses[0].death_year == "Dec 1929"
    assert spouses[0].death_place is None

    # Every rendition of the child stays death-free: the remark is the
    # husband's death, never the child's.
    children = _named(graph, "Rosine", "Tannenfeld")
    assert children
    assert all(child.death_year is None for child in children), [
        (c.display_name(), c.death_year) for c in children
    ]
    assert all(child.death_place is None for child in children)

    # Nor does the attributed death leak onto the subject.
    subjects = _named(graph, "Gottlieb", "Tannenfeld")
    assert subjects
    assert all(subject.death_year is None for subject in subjects)


def test_zero_match_spouse_remark_death_is_withheld(monkeypatch):
    graph = _run(monkeypatch, _ZERO_MATCH_SHEET_TEXT, "test_crawl_spouse_death_remark_zero_match")

    # The named spouse is not on this sheet, so no person receives the death
    # and the child's own death stays empty (INV-03: withhold, never guess).
    assert all(p.death_year != "Dec 1929" for p in graph.people()), [
        (p.display_name(), p.death_year) for p in graph.people()
    ]
    children = _named(graph, "Rosine", "Tannenfeld")
    assert children
    assert all(child.death_year is None for child in children)
