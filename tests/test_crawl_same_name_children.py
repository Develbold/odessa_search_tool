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


# ---------------------------------------------------------------------------
# M080/S03: a DATELESS same-named child that resolves to its own parent.
#
# The baseline closure carried a father-as-own-child pair -- two
# INDI with the same name, the same birth year and place and the same death
# data, one recorded as the other's child (identical _STID, E6).  The
# measured source shape is a family sheet whose husband states his birth
# data (b. 1841) and whose children list carries a DATELESS row with the
# same given name; the record names one canonical person on both sides of
# one of its own parent-child facts, so the two sides cannot be one node.
# The crawl's degenerate same-name last resort now splits that dateless
# child regardless of death data (it previously required the child row to
# state death data), so the child keeps its own (empty) identity and never
# inherits the parent's birth year.
#
# INV-05: every name is drawn from SYNTHETIC_POOL; no real personal data.
# ---------------------------------------------------------------------------

_DATELESS_CHILD_URL = "https://example.invalid/ehrenhold-dateless-child-sheet.txt"
_DATELESS_CHILD_SHEET = (
    "husband:   Ehrenhold       Gottlieb            9 Nov 1841 Lichtental            "
    "m. 12 Nov 1864 in Lichtental, d. 1908 in Lichtental\n"
    "wife:      Moosbeck        Rosina             22 Nov 1844 Lichtental            "
    "d. 1926 in Lichtental\n"
    "children:                  Christian                      Lichtental            "
    "m. Christina Winteraue\n"
    "                           Gottlieb                       Lichtental            "
    "m. Rosina Achterberg\n"
    "                           Sophia                         Lichtental            "
    "m. Christina Moosbeck\n"
    "father:    Ehrenhold       Gottlieb           10 Apr 1792 Kleebronn             "
    "d. in Lichtental\n"
    "mother:    Winteraue       Maria Juliana     10 Apr 1806 Stetten               "
    "d. in Lichtental\n"
)

_SYNTHETIC_NAME_TOKENS = ("Gottlieb", "Ehrenhold", "Lichtental", "Moosbeck")


def _run_dateless_child_crawl(monkeypatch):
    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Gottlieb", "Ehrenhold"):
            return [SearchHit(document_url=_DATELESS_CHILD_URL, snippet="")]
        return []

    def fake_fetch_document(session, url, logger):
        return _DATELESS_CHILD_SHEET if url == _DATELESS_CHILD_URL else ""

    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Gottlieb",
        surname="Ehrenhold",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
        use_cache=False,
        cache_dir=None,
    )
    return crawl.run_crawl(config, _LOG)


def _gottliebs(graph):
    return [
        p for p in graph.people()
        if p.primary_given == "Gottlieb" and p.primary_surname == "Ehrenhold"
    ]


def test_dateless_same_named_child_splits_and_keeps_no_parent_birth_year(monkeypatch):
    """The record's own parent-child fact names one canonical person on both
    sides; the dateless child side must become its own identity, and that
    identity must not carry the parent's birth year/place or death data."""
    graph = _run_dateless_child_crawl(monkeypatch)

    identities = _gottliebs(graph)
    parent = max(identities, key=lambda p: p.birth_year or "")
    assert parent.birth_year == "9 Nov 1841", (
        f"the sheet's own husband row must keep its birth year, got "
        f"{[(p.id, p.birth_year) for p in identities]}"
    )
    assert parent.death_year == "1908"

    child_edges = {
        rel.person_b for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_a == parent.id
    }
    children = [p for p in identities if p.id in child_edges]
    assert len(children) == 1, (
        "the dateless same-named child must be one distinct child identity, "
        f"got {[(p.id, p.birth_year) for p in identities]}"
    )
    child = children[0]
    assert child.id != parent.id
    assert child.birth_year is None, (
        "the dateless child must not inherit the parent's birth year, got "
        f"{child.birth_year!r}"
    )
    assert child.death_year is None and child.death_place is None, (
        "the dateless child must not inherit the parent's death data, got "
        f"{child.death_year!r}/{child.death_place!r}"
    )
    # The pair is no longer an identical-_STID duplicate (E6): the child's
    # content id differs from the adult's.
    assert graph.person_stable_id(child) != graph.person_stable_id(parent)
    # The split is reviewable on the child identity.
    assert any("Identity kept distinct" in note for note in child.notes)


def test_dateless_same_named_child_is_one_child_of_both_parents(monkeypatch):
    """M080/S03: a family sheet states every child under BOTH parents. The
    mother-side fact of a dateless same-named child resolves the child cell
    to the default identity the father-side fact used (the father himself),
    so without the co-parent arm the mother edge stays on the father node
    and the FAM re-renders the father as his own child. Both parent edges
    must land on the SAME distinct child identity, and that identity must
    carry only the row's place -- never the father's birth year or death."""
    graph = _run_dateless_child_crawl(monkeypatch)

    identities = _gottliebs(graph)
    father = max(identities, key=lambda p: p.birth_year or "")
    mother = next(
        p for p in graph.people()
        if p.primary_given == "Rosina" and p.primary_surname == "Moosbeck"
    )

    parent_child = [
        (rel.person_a, rel.person_b)
        for rel in graph.relationships() if rel.type == "parent-child"
    ]
    children_of_father = {b for a, b in parent_child if a == father.id}
    children_of_mother = {b for a, b in parent_child if a == mother.id}
    same_named_children = {
        p.id for p in identities
        if p.id in children_of_father and p.id != father.id
    }
    assert len(same_named_children) == 1, (
        "the dateless same-named child must be exactly one identity, got "
        f"{same_named_children}"
    )
    assert same_named_children <= children_of_mother, (
        "the mother's edge must land on the same same-named child identity, "
        f"father={children_of_father} mother={children_of_mother}"
    )

    child = graph.get_person(next(iter(same_named_children)))
    assert child.id != father.id
    assert child.birth_year is None, (
        "the child must not inherit the father's birth year, got "
        f"{child.birth_year!r}"
    )
    assert child.death_year is None and child.death_place is None
    assert child.birth_place == "Lichtental", (
        "the child row's own stated place is legitimate data and must be kept, "
        f"got {child.birth_place!r}"
    )
    # The father is not present as his own child: the child's content id
    # differs, so the E4b same-_STID parent+child shape cannot form.
    assert graph.person_stable_id(child) != graph.person_stable_id(father)


def test_dateless_same_name_split_emits_a_name_free_debug_line(monkeypatch, caplog):
    """Slice observability contract: the dateless-same-name child split logs
    one DEBUG line carrying the parent id and the machinery's distinct-from
    suffix -- no name, place or document text (INV-05)."""
    bare_sheet = (
        "husband:   Ehrenhold       Gottlieb            9 Nov 1841 Lichtental            "
        "m. 12 Nov 1864 in Lichtental, d. 1908 in Lichtental\n"
        "wife:      Moosbeck        Rosina             22 Nov 1844 Lichtental            "
        "d. 1926 in Lichtental\n"
        "children:                  Christian                      Lichtental            "
        "m. Christina Winteraue\n"
        "                           Gottlieb\n"
        "father:    Ehrenhold       Gottlieb           10 Apr 1792 Kleebronn             "
        "d. in Lichtental\n"
        "mother:    Winteraue       Maria Juliana     10 Apr 1806 Stetten               "
        "d. in Lichtental\n"
    )

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Gottlieb", "Ehrenhold"):
            return [SearchHit(document_url=_DATELESS_CHILD_URL, snippet="")]
        return []

    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(
        crawl, "fetch_document",
        lambda session, url, logger: bare_sheet if url == _DATELESS_CHILD_URL else "",
    )

    config = CrawlConfig(
        given_name="Gottlieb", surname="Ehrenhold",
        max_tree_search_depth=1, max_requests=50,
        contact="test@example.invalid", use_cache=False, cache_dir=None,
    )
    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)

    lines = [
        record.getMessage() for record in caplog.records
        if "[degenerate-split]" in record.getMessage()
    ]
    assert lines, "the dateless same-name split must emit one [degenerate-split] DEBUG line"
    line = lines[0]
    assert "reason=dateless-same-name-child" in line
    assert "source=person_fact" in line
    parent = next(
        p for p in _gottliebs(graph)
        if p.birth_year == "9 Nov 1841"
    )
    assert f"parent={parent.id}" in line
    assert f"child_suffix=distinct-from-{parent.id}" in line
    for token in _SYNTHETIC_NAME_TOKENS + (_DATELESS_CHILD_URL,):
        assert token not in line, f"the split ledger line leaked {token!r}: {line!r}"


# ---------------------------------------------------------------------------
# The default identity under the child's name can be an UNRELATED
# same-named person from an earlier document. In that shape the child's
# stated birth place conflicts with the default and the mother-side fact can
# route the child to a place-suffixed node while the father-side fact mints
# ``distinct-from-{father}``. Both parent facts must converge on the same
# distinct child, and the sibling clique must follow it.
#
# INV-05: every name is synthetic (the existing Quellenfeld/Moosbeck/
# Lichtental/Kleebrunn pool); no real personal data.
# ---------------------------------------------------------------------------

_UNRELATED_DEFAULT_URL = "https://example.invalid/unrelated-default-sheet.txt"
_UNRELATED_DEFAULT_DOC = (
    "husband:   Quellenfeld    August             1 Jan 1930 Kleebrunn\n"
    "wife:      Winteraue      Christina          1 Jan 1932 Kleebrunn\n"
)

_DATELESS_COPARENT_URL = "https://example.invalid/dateless-coparent-sheet.txt"
_DATELESS_COPARENT_DOC = (
    "husband:   Quellenfeld    August             9 Nov 1841 Lichtental            "
    "m. 12 Nov 1864 in Lichtental, d. 1908 in Lichtental\n"
    "wife:      Moosbeck       Rosina             22 Nov 1844 Lichtental            "
    "d. 1926 in Lichtental\n"
    "children:  Christian                           Lichtental            "
    "m. Christina Winteraue\n"
    "                           August                        Lichtental\n"
    "father:    Quellenfeld    Gottlieb           10 Apr 1792 Kleebrunn             "
    "d. in Lichtental\n"
    "mother:    Winteraue      Maria Juliana      10 Apr 1806 Stetten               "
    "d. in Lichtental\n"
)


def _run_dateless_coparent_with_unrelated_default(monkeypatch):
    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("August", "Quellenfeld"):
            return [
                SearchHit(document_url=_UNRELATED_DEFAULT_URL, snippet=""),
                SearchHit(document_url=_DATELESS_COPARENT_URL, snippet=""),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        if url == _UNRELATED_DEFAULT_URL:
            return _UNRELATED_DEFAULT_DOC
        if url == _DATELESS_COPARENT_URL:
            return _DATELESS_COPARENT_DOC
        return ""

    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="August",
        surname="Quellenfeld",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
        use_cache=False,
        cache_dir=None,
    )
    return crawl.run_crawl(config, _LOG)


def _augusts(graph):
    return [
        p for p in graph.people()
        if p.primary_given == "August" and p.primary_surname == "Quellenfeld"
    ]


def test_dateless_same_named_child_converges_when_default_is_unrelated(monkeypatch):
    """The default August is a 1930 Kleebrunn person; the family sheet's
    father is 1841 Lichtental and lists a dateless August. The child must be
    ONE distinct node carrying both parent edges and the sibling clique --
    never a father-only node plus a mother/sibling-only node."""
    graph = _run_dateless_coparent_with_unrelated_default(monkeypatch)

    aug = _augusts(graph)
    father = next((p for p in aug if p.birth_year == "9 Nov 1841"), None)
    assert father is not None, f"the family-sheet father is missing: {[(p.id, p.birth_year, p.birth_place) for p in aug]}"
    mother = next(
        p for p in graph.people()
        if p.primary_given == "Rosina" and p.primary_surname == "Moosbeck"
    )
    unrelated_default = next(
        (p for p in aug if p.birth_year == "1 Jan 1930"), None,
    )
    assert unrelated_default is not None, (
        "the unrelated default August must exist from the first document: "
        f"{[(p.id, p.birth_year, p.birth_place) for p in aug]}"
    )

    parent_child = [
        (rel.person_a, rel.person_b)
        for rel in graph.relationships() if rel.type == "parent-child"
    ]
    children_of_father = {b for a, b in parent_child if a == father.id}
    children_of_mother = {b for a, b in parent_child if a == mother.id}
    same_named_children = {
        p.id for p in aug
        if p.id in children_of_father and p.id != father.id
    }

    assert len(same_named_children) == 1, (
        "the dateless same-named child must be exactly one identity, got "
        f"{[(p.id, p.primary_given, p.primary_surname, p.birth_year, p.birth_place) for p in graph.people() if p.primary_given == 'August']} "
        f"father={children_of_father} mother={children_of_mother}"
    )
    child = graph.get_person(next(iter(same_named_children)))
    assert child.id != father.id
    assert child.id != unrelated_default.id
    assert child in [graph.get_person(i) for i in children_of_mother], (
        "the mother edge must land on the same same-named child identity, "
        f"father={children_of_father} mother={children_of_mother}"
    )
    assert child.birth_year is None, (
        "the dateless child must not inherit any parent's birth year, got "
        f"{child.birth_year!r}"
    )
    assert child.death_year is None and child.death_place is None
    assert child.birth_place == "Lichtental", (
        "the child row's own stated place is legitimate data and must be kept, "
        f"got {child.birth_place!r}"
    )

    # The sibling clique must use the same child node, not a second
    # place-suffixed August.
    christian = next(
        p for p in graph.people()
        if p.primary_given == "Christian" and p.primary_surname == "Quellenfeld"
    )
    sibling_ids = {
        rel.person_b for rel in graph.relationships()
        if rel.type == "sibling" and rel.person_a == christian.id
    } | {
        rel.person_a for rel in graph.relationships()
        if rel.type == "sibling" and rel.person_b == christian.id
    }
    assert child.id in sibling_ids, (
        "the dateless same-named child must carry the sibling edge, got "
        f"christian siblings={sorted(sibling_ids)} child={child.id}"
    )

    # No second dateless August left behind.
    dateless_augusts = [
        p for p in aug
        if p.birth_year is None and p.death_year is None
    ]
    assert len(dateless_augusts) == 1, (
        "the crawl must not leave a second dateless August identity, got "
        f"{[(p.id, p.birth_place) for p in dateless_augusts]}"
    )
