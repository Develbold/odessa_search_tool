"""Crawl-level integration tests for family-sheet attribution (M004/S01/T03).

Proves that the whole crawl->graph path correctly attributes parent/spouse
edges when a document contains multiple families (T02 extraction fix), so
that cross-family grandparent edges and wrong-couple spouse links are absent
in the resulting PersonGraph.

Uses the established offline stub-transport convention: monkeypatch
crawl.discover_form, crawl.search_all_categories, crawl.fetch_document.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

# ---------------------------------------------------------------------------
# Shared fixture text (same logical shapes as T01 extraction fixtures)
# ---------------------------------------------------------------------------

# Three-family compilation — same content as THREE_FAMILY_SHEET in
# test_extraction_family_sheet_emission.py; repeated here so the crawl
# tests are self-contained and have no import dependency on extraction tests.
_THREE_FAMILY_DOC_URL = "https://example.invalid/three_family.txt"
_THREE_FAMILY_TEXT = (
    "husband:  Mueller      Johann    1880 Sterbweideenstal\n"
    "wife:     Braun        Anna      1884 Arzis\n"
    "children: Karl                   1905\n"
    "father:   Mueller      Peter     1850 Sterbweideenstal\n"
    "mother:   Weber        Maria     1855 Arzis\n"
    "husband:  Mueller      Sterbweiderich  1878 Tarutino\n"
    "wife:     Dornbrunn    Emma       1882 Tarutino\n"
    "father:   Mueller      Wilhelm   1845 Sterbweideenstal\n"
    "mother:   Woltdammholz     Sophie    1848 Sterbweideenstal\n"
    "husband:  Mueller      Jakob     1875 Arzis\n"
    "wife:     Quellenfeld  Rosina    1879 Arzis\n"
    "father:   Mueller      Andreas   1840 Tarutino\n"
    "mother:   Ahornbeck    Katharina  1843 Tarutino\n"
)

# Crowded same-named cluster — two Johann Mueller entries with different birth
# data in the same compilation block.
_CROWDED_DOC_URL = "https://example.invalid/crowded_names.txt"
_CROWDED_TEXT = (
    "husband:  Mueller      Johann    1870 Sterbweideenstal\n"
    "wife:     Woltdammholz     Anna      1872 Sterbweideenstal\n"
    "husband:  Mueller      Johann    1880 Tarutino\n"
    "wife:     Winteraue    Sophie    1882 Tarutino\n"
)

_LOGGER = logging.getLogger("test_crawl_family_attribution")


# ---------------------------------------------------------------------------
# Shared stub-transport helpers
# ---------------------------------------------------------------------------

def _stub_three_family(monkeypatch, subject_given: str, subject_surname: str):
    """Wire stub transport so the crawl returns only _THREE_FAMILY_TEXT."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None
    ):
        if (given, surname) == (subject_given, subject_surname):
            return [SearchHit(document_url=_THREE_FAMILY_DOC_URL, snippet=_THREE_FAMILY_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _THREE_FAMILY_TEXT if url == _THREE_FAMILY_DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)


def _run_crawl(given: str, surname: str, depth: int = 1):
    config = CrawlConfig(
        given_name=given,
        surname=surname,
        max_tree_search_depth=depth,
        max_requests=50,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, _LOGGER)


# ---------------------------------------------------------------------------
# Helper: people index
# ---------------------------------------------------------------------------

def _people_by_name(graph):
    index: dict[tuple[str, str], list] = {}
    for p in graph.people():
        index.setdefault((p.primary_given, p.primary_surname), []).append(p)
    return index


def _one(index, given: str, surname: str):
    matches = index.get((given, surname), [])
    assert len(matches) == 1, (
        f"Expected exactly one {given} {surname}, got {len(matches)}: {matches}"
    )
    return matches[0]


def _parents_of(graph, person_id: str) -> set[str]:
    return {
        rel.person_a
        for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == person_id
    }


def _spouses_of(graph, person_id: str) -> set[str]:
    return {
        (rel.person_b if rel.person_a == person_id else rel.person_a)
        for rel in graph.relationships()
        if rel.type == "spouse" and person_id in (rel.person_a, rel.person_b)
    }


# ===========================================================================
# Test group 1: three-family compilation, subject = Johann Mueller
# ===========================================================================

def test_three_family_johann_parents_are_peter_and_maria(monkeypatch):
    """Johann Mueller's parents in the graph must be Peter Mueller and Maria Weber.

    Regression: T02 fixed extraction-level attribution; this test proves the
    fix survives the full crawl->graph path including resolve_identity_suffix.
    """
    _stub_three_family(monkeypatch, "Johann", "Mueller")
    graph = _run_crawl("Johann", "Mueller")
    idx = _people_by_name(graph)

    johann = _one(idx, "Johann", "Mueller")
    peter = _one(idx, "Peter", "Mueller")
    maria = _one(idx, "Maria", "Weber")

    parents = _parents_of(graph, johann.id)
    assert peter.id in parents, (
        f"Peter Mueller must be Johann's parent. Johann's parent IDs: {parents}"
    )
    assert maria.id in parents, (
        f"Maria Weber must be Johann's parent. Johann's parent IDs: {parents}"
    )


def test_three_family_no_cross_family_grandparent_edge_to_anna(monkeypatch):
    """Wilhelm Mueller and Sophie Woltdammholz must NOT appear as Anna Braun's parents.

    The pre-T02 engine positionally assigned parent_pairs[1] (Sterbweiderich's
    parents) as wife_father/wife_mother, producing a cross-family edge to
    Anna Braun (wives[0]). This test asserts the edge is absent in the graph.
    """
    _stub_three_family(monkeypatch, "Johann", "Mueller")
    graph = _run_crawl("Johann", "Mueller")
    idx = _people_by_name(graph)

    anna = _one(idx, "Anna", "Braun")
    anna_parent_ids = _parents_of(graph, anna.id)

    # Resolve to person objects for readable error messages
    all_people = {p.id: p for p in graph.people()}
    anna_parent_names = [
        f"{all_people[pid].primary_given} {all_people[pid].primary_surname}"
        for pid in anna_parent_ids
        if pid in all_people
    ]

    assert not any("Wilhelm" in n for n in anna_parent_names), (
        f"Wilhelm Mueller (Sterbweiderich's father) must not be linked to Anna Braun. "
        f"Anna's parents: {anna_parent_names}"
    )
    assert not any("Sophie" in n or "Woltdammholz" in n for n in anna_parent_names), (
        f"Sophie Woltdammholz (Sterbweiderich's mother) must not be linked to Anna Braun. "
        f"Anna's parents: {anna_parent_names}"
    )


def test_three_family_johann_has_exactly_one_spouse(monkeypatch):
    """Johann Mueller must have exactly one spouse (Anna Braun), not Emma or Rosina.

    The pre-T02 engine emitted all sheet.wives as spouse candidates for any
    is_husband match — this verifies only the correct couple's wife is linked.
    """
    _stub_three_family(monkeypatch, "Johann", "Mueller")
    graph = _run_crawl("Johann", "Mueller")
    idx = _people_by_name(graph)

    johann = _one(idx, "Johann", "Mueller")
    anna = _one(idx, "Anna", "Braun")
    spouse_ids = _spouses_of(graph, johann.id)

    assert anna.id in spouse_ids, (
        f"Anna Braun must be Johann's spouse. Spouse IDs: {spouse_ids}"
    )
    assert len(spouse_ids) == 1, (
        f"Johann Mueller must have exactly one spouse, got {len(spouse_ids)}: {spouse_ids}"
    )


def test_three_family_jakob_parents_are_linked_in_graph(monkeypatch):
    """Andreas Mueller and Ahornbeck Katharina must appear as Jakob Mueller's parents.

    The pre-T02 engine dropped parent_pairs[2] entirely (only [0] and [1]
    were read). This asserts the third family's parent pair reaches the graph
    when the crawl visits Jakob's document at depth 1.
    """
    # Crawl rooted at Jakob so he is the subject and his couple is matched.
    _stub_three_family(monkeypatch, "Jakob", "Mueller")
    graph = _run_crawl("Jakob", "Mueller")
    idx = _people_by_name(graph)

    jakob = _one(idx, "Jakob", "Mueller")
    andreas = _one(idx, "Andreas", "Mueller")
    katharina = _one(idx, "Katharina", "Ahornbeck")

    parents = _parents_of(graph, jakob.id)
    assert andreas.id in parents, (
        f"Andreas Mueller must be Jakob's parent. Jakob's parent IDs: {parents}"
    )
    assert katharina.id in parents, (
        f"Ahornbeck Katharina must be Jakob's parent. Jakob's parent IDs: {parents}"
    )


# ===========================================================================
# Test group 2: subject-relativity (INV-01) at crawl level
# ===========================================================================

def test_three_family_Sterbweiderich_only_emma_as_spouse_in_graph(monkeypatch):
    """For subject Sterbweiderich Mueller, only Emma Dornbrunn is his spouse in the graph.

    INV-01 at crawl level: the same document text must yield only Sterbweiderich's
    couple when the crawl root is Sterbweiderich Mueller.
    """
    _stub_three_family(monkeypatch, "Sterbweiderich", "Mueller")
    graph = _run_crawl("Sterbweiderich", "Mueller")
    idx = _people_by_name(graph)

    Sterbweiderich = _one(idx, "Sterbweiderich", "Mueller")
    emma = _one(idx, "Emma", "Dornbrunn")
    spouse_ids = _spouses_of(graph, Sterbweiderich.id)

    assert emma.id in spouse_ids, (
        f"Emma Dornbrunn must be Sterbweiderich's spouse. Spouse IDs: {spouse_ids}"
    )
    assert len(spouse_ids) == 1, (
        f"Sterbweiderich Mueller must have exactly one spouse, got {len(spouse_ids)}: "
        f"{spouse_ids}"
    )


def test_three_family_Sterbweiderich_parents_are_wilhelm_and_sophie_in_graph(monkeypatch):
    """For subject Sterbweiderich Mueller, Wilhelm Mueller and Sophie Woltdammholz are his parents.

    INV-01: the same document yields different grandparent attribution per subject.
    """
    _stub_three_family(monkeypatch, "Sterbweiderich", "Mueller")
    graph = _run_crawl("Sterbweiderich", "Mueller")
    idx = _people_by_name(graph)

    Sterbweiderich = _one(idx, "Sterbweiderich", "Mueller")
    wilhelm = _one(idx, "Wilhelm", "Mueller")
    sophie = _one(idx, "Sophie", "Woltdammholz")

    parents = _parents_of(graph, Sterbweiderich.id)
    assert wilhelm.id in parents, (
        f"Wilhelm Mueller must be Sterbweiderich's parent. Sterbweiderich's parents: {parents}"
    )
    assert sophie.id in parents, (
        f"Sophie Woltdammholz must be Sterbweiderich's parent. Sterbweiderich's parents: {parents}"
    )


# ===========================================================================
# Test group 3: crowded same-named cluster at graph level
# ===========================================================================

def test_crowded_same_named_cluster_distinct_person_nodes(monkeypatch):
    """Two Johann Mueller entries with different birth years must be distinct nodes.

    The pre-T02 engine merged them via facts_by_key first-wins semantics.
    After T02 per-couple grouping each Johann is in a distinct couple, so
    identity_suffix prevents the merge and both birth years appear.
    """

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None
    ):
        if (given, surname) == ("Johann", "Mueller"):
            return [SearchHit(document_url=_CROWDED_DOC_URL, snippet=_CROWDED_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _CROWDED_TEXT if url == _CROWDED_DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Johann",
        surname="Mueller",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    graph = crawl.run_crawl(config, _LOGGER)
    idx = _people_by_name(graph)

    johanns = idx.get(("Johann", "Mueller"), [])
    birth_years = {p.birth_year for p in johanns if p.birth_year}

    assert "1870" in birth_years, (
        f"Johann Mueller 1870 (Sterbweideenstal) must appear as a distinct node. "
        f"Found birth years: {birth_years}"
    )
    assert "1880" in birth_years, (
        f"Johann Mueller 1880 (Tarutino) must appear as a distinct node (not merged "
        f"into the 1870 entry). Found birth years: {birth_years}"
    )


def test_crowded_same_named_cluster_own_spouses(monkeypatch):
    """Each Johann Mueller node must be linked only to his own spouse.

    Johann 1870 -> Anna Woltdammholz; Johann 1880 -> Sophie Winteraue.
    Neither must hold the other couple's wife as a spouse.
    """

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None
    ):
        if (given, surname) == ("Johann", "Mueller"):
            return [SearchHit(document_url=_CROWDED_DOC_URL, snippet=_CROWDED_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _CROWDED_TEXT if url == _CROWDED_DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Johann",
        surname="Mueller",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    graph = crawl.run_crawl(config, _LOGGER)
    idx = _people_by_name(graph)

    anna = idx.get(("Anna", "Woltdammholz"), [])
    sophie = idx.get(("Sophie", "Winteraue"), [])

    # We need at least these wives present
    assert anna, "Anna Woltdammholz must appear as a person in the graph"
    assert sophie, "Sophie Winteraue must appear as a person in the graph"

    # Neither Johann should be married to both wives
    for j in idx.get(("Johann", "Mueller"), []):
        spouse_ids = _spouses_of(graph, j.id)
        anna_ids = {p.id for p in anna}
        sophie_ids = {p.id for p in sophie}
        both = (spouse_ids & anna_ids) and (spouse_ids & sophie_ids)
        assert not both, (
            f"Johann Mueller {j.birth_year} must not be linked to both Anna Woltdammholz "
            f"AND Sophie Winteraue. Spouse IDs: {spouse_ids}"
        )
