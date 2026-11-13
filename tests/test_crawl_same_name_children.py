"""End-to-end crawl regression for same-named children of one family sheet
(M050/S02).

A family sheet can state two children with the same given name -- the common
shape is an infant who died young and a later child named after them, but a
second marriage's child on a multi-couple sheet has the same effect. Until
S02 the extraction-side collision suffix (``_collision_suffix_for``) only
compared a child row against the husband, wife and grandparents, so two
same-named children of the SAME couple both carried ``identity_suffix=None``
and ``PersonGraph.get_or_create_person`` merged them into one node: the
infant's death and the later child's birth data landed on the same Person.

S02 extends the helper to detect a same-named child among the selected
couple's own children and disambiguate each row by its own stated vital data
(birth year, else death year), so the crawl builds two nodes, each keeping
its own birth/death data.

This test drives the real ``run_crawl`` orchestrator against stubbed
transport (the same shape as tests/test_crawl_family_linking.py and
tests/test_crawl_structural.py) and asserts the resulting graph. The
document is the git-tracked synthetic fixture
``tests/fixtures/relationship_identity/same_name_children_sheet.txt``; all
names are SYNTHETIC_POOL names (INV-05).
"""

from __future__ import annotations

import logging
from pathlib import Path

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_LOG = logging.getLogger("test_crawl_same_name_children")

_DOC_URL = "https://example.invalid/same-name-children-sheet.txt"
_DOC_TEXT = (
    Path(__file__).parent
    / "fixtures"
    / "relationship_identity"
    / "same_name_children_sheet.txt"
).read_text(encoding="utf-8")

_SUBJECT = ("August", "Quellenfeld")


def _run_stubbed_crawl(monkeypatch):
    """Run the real orchestrator with the fixture as the only document."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == _SUBJECT:
            return [SearchHit(document_url=_DOC_URL, snippet=_DOC_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _DOC_TEXT if url == _DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=_SUBJECT[0],
        surname=_SUBJECT[1],
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, _LOG)


def _ottos(graph):
    return [
        p for p in graph.people()
        if p.primary_given == "Otto" and p.primary_surname == "Quellenfeld"
    ]


def _data_bearing_ottos(graph):
    """The child nodes the family sheet created -- nodes carrying any of
    the sheet's stated birth/death data.

    The crawl also mints a bare, edge-less node for the queued search entry
    ``Otto Quellenfeld`` (the queue-pop path creates the person before the
    search runs, and the stubbed search finds nothing for them), exactly as
    it does for any discovered relative whose own search yields nothing.
    That node is not a child of the sheet and carries no data; the
    assertions below key on the parent-linked, data-bearing children.
    """
    return [p for p in _ottos(graph) if p.birth_year or p.death_year]


def _parent_ids(graph, child):
    return {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == child.id
    }


def test_same_named_children_become_two_nodes_with_their_own_data(monkeypatch):
    """The 1883 infant and the 1888 adult must be two distinct nodes, each
    keeping its own birth/death data -- never one node blending both."""
    graph = _run_stubbed_crawl(monkeypatch)

    ottos = _data_bearing_ottos(graph)
    assert len(ottos) == 2, (
        "two same-named children of one sheet must stay two Person nodes, "
        f"got {[(p.id, p.birth_year, p.death_year) for p in ottos]}"
    )

    infant = next((p for p in ottos if p.birth_year == "3 Jan 1883"), None)
    adult = next((p for p in ottos if p.birth_year == "12 May 1888"), None)
    assert infant is not None, (
        f"the 1883 infant's birth data was lost: {[(p.birth_year, p.death_year) for p in ottos]}"
    )
    assert adult is not None, (
        f"the 1888 adult's birth data was lost: {[(p.birth_year, p.death_year) for p in ottos]}"
    )
    assert infant.id != adult.id

    # Each node keeps exactly its own data -- the infant's death must never
    # poison the later child (the pre-S02 merged shape).
    assert infant.birth_place == "Arzis"
    assert (infant.death_year, infant.death_place) == ("5 Jun 1883", "Arzis")
    assert adult.birth_place == "Arzis"
    assert adult.death_year is None, (
        "the 1883 infant's death must not land on the 1888 child"
    )

    # The split is visible for a reviewer on the disambiguated identity.
    assert any("kept distinct" in note for note in adult.notes)


def test_same_named_children_both_link_to_both_parents(monkeypatch):
    """The split must not orphan either child: both same-named children
    stay attached to the sheet's husband and wife."""
    graph = _run_stubbed_crawl(monkeypatch)

    august = next(
        p for p in graph.people()
        if p.primary_given == "August" and p.primary_surname == "Quellenfeld"
    )
    marta = next(
        p for p in graph.people()
        if p.primary_given == "Marta" and p.primary_surname == "Moosbeck"
    )
    expected_parent_ids = {august.id, marta.id}

    child_ottos = {p.id: p for p in _ottos(graph) if _parent_ids(graph, p)}
    assert set(child_ottos) == {
        p.id for p in _data_bearing_ottos(graph)
    }, (
        "every parent-linked Otto child must be one of the two data-bearing "
        f"nodes, got {[(p.id, p.birth_year) for p in child_ottos.values()]}"
    )
    for otto in child_ottos.values():
        assert _parent_ids(graph, otto) == expected_parent_ids, (
            f"{otto.display_name()} ({otto.birth_year}) must keep both parents, "
            f"got {_parent_ids(graph, otto)}"
        )
