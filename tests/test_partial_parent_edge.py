"""Partially-named parent edges, anchored on a name-independent identifier.

docs/open_tasks.md section 12 withdrew the parent edge from a
partially-named parent row (one name cell usable) because a placeholder
cannot safely name an identity.  Its documented reopening condition is "a
column that identifies the child by film number or register line,
independent of their name".  The family-sheet equivalent is the block's
document order plus the row's ordinal within the parsed sheet: an opaque,
name-free anchor that every fact from one source row shares.

These tests pin both halves:

* the extraction contract -- a partial side carries explicit ``(given,
  surname)`` parts plus its row anchor, two placeholder siblings carry
  two different anchors, and a fully-named sheet gains nothing;
* the graph contract -- the same anchor resolves to one Person, distinct
  anchors stay distinct (so two placeholder children are two nodes), and
  the end-to-end crawl links the partially-named wife to both of her
  placeholder children without minting duplicate placeholder nodes.

Synthetic fixtures only (INV-05): the surnames and places are the fixture
pool's own same-shape names, never real family data.
"""

from __future__ import annotations

import logging

from gedcom.parser import Parser

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.extraction import extract_relatives
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_partial_parent_edge")

_DOC = "https://example.invalid/partial_parent_edge.txt"

# One family: a fully-named husband, a wife whose given-name cell is the
# "?" placeholder (surname only), and two children whose given-name cells
# are the "Unknown" placeholder (inherited family surname only).  The two
# children cannot be told apart by name -- only by their own row (and the
# birth data that row happens to state).
_TEXT = (
    "husband:   Kessler         Wilhelm          1865 Arzis\n"
    "wife:      Kessler         ?                1870 Arzis\n"
    "children:  Unknown         1898 Arzis\n"
    "           Unknown         1902 Arzis\n"
)

_PARTIAL_SURNAME = "Kessler"
_FULL_PARENT = ("Wilhelm", "Kessler")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _run_crawl(monkeypatch, text: str = _TEXT, url: str = _DOC) -> PersonGraph:
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None
    ):
        if (g, s) == _FULL_PARENT:
            return [SearchHit(document_url=url, snippet=text)]
        return []

    def fake_fetch_document(session, doc_url, logger):
        return text if doc_url == url else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=_FULL_PARENT[0],
        surname=_FULL_PARENT[1],
        max_tree_search_depth=0,
        max_requests=10,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, _LOG)


def _partial_people(graph: PersonGraph, surname: str = _PARTIAL_SURNAME):
    """Every Person whose canonical name is missing a part."""
    return [
        p for p in graph.people()
        if (not p.primary_given or not p.primary_surname)
        and p.primary_surname == surname
    ]


# ---------------------------------------------------------------------------
# Extraction contract
# ---------------------------------------------------------------------------


def test_partial_parent_fact_carries_parts_and_a_name_free_anchor():
    result = extract_relatives(_TEXT, *_FULL_PARENT, _DOC)
    partial_parent_facts = [
        f for f in result.parent_child_facts if f.parent_explicit_parts is not None
    ]
    assert partial_parent_facts, "the partially-named wife must source parent edges"
    for fact in partial_parent_facts:
        assert fact.parent_explicit_parts == ("", _PARTIAL_SURNAME)
        assert fact.parent_identity_anchor is not None
        # The anchor is a source-row position, never the name text: URL,
        # block content scope, block order and row ordinal.
        assert fact.parent_identity_anchor.startswith(_DOC + "#family-sheet:")
        assert _PARTIAL_SURNAME not in fact.parent_identity_anchor


def test_each_placeholder_child_fact_gets_its_own_row_anchor():
    result = extract_relatives(_TEXT, *_FULL_PARENT, _DOC)
    child_anchors = {
        f.child_identity_anchor
        for f in result.parent_child_facts
        if f.child_explicit_parts is not None
    }
    # Two placeholder children -> two distinct row anchors (no name is
    # available to separate them; the row is the identifier).
    assert len(child_anchors) == 2
    assert all(anchor and _PARTIAL_SURNAME not in anchor for anchor in child_anchors)


def test_same_row_text_in_two_documents_keeps_two_anchors():
    """The anchor is document-scoped: identical block text under two URLs
    names two different source rows, so it must never cross-link them."""
    first = extract_relatives(_TEXT, *_FULL_PARENT, _DOC)
    second = extract_relatives(_TEXT, *_FULL_PARENT, _DOC + ".other")
    first_anchors = {
        f.child_identity_anchor for f in first.parent_child_facts
        if f.child_identity_anchor
    }
    second_anchors = {
        f.child_identity_anchor for f in second.parent_child_facts
        if f.child_identity_anchor
    }
    assert first_anchors and second_anchors
    assert first_anchors.isdisjoint(second_anchors)


def test_a_repeated_parse_of_the_same_text_reproduces_the_same_anchors():
    """Two equal (not identical) document strings describe the same source
    rows, so their anchors must agree."""
    first = extract_relatives(_TEXT, *_FULL_PARENT, _DOC)
    second = extract_relatives(_TEXT[:], *_FULL_PARENT, _DOC)
    assert {
        f.child_identity_anchor for f in first.parent_child_facts
        if f.child_identity_anchor
    } == {
        f.child_identity_anchor for f in second.parent_child_facts
        if f.child_identity_anchor
    }


def test_fully_named_sheet_carries_no_parts_and_no_anchor():
    text = (
        "husband:   Kessler         Wilhelm          1865 Arzis\n"
        "wife:      Kessler         Katharina        1870 Arzis\n"
        "children:  Emma             1898 Arzis\n"
    )
    result = extract_relatives(text, *_FULL_PARENT, _DOC)
    assert result.parent_child_facts
    for fact in result.parent_child_facts:
        assert fact.parent_explicit_parts is None
        assert fact.child_explicit_parts is None
        assert fact.parent_identity_anchor is None
        assert fact.child_identity_anchor is None


def test_row_with_no_usable_name_cell_emits_no_edge():
    text = (
        "husband:   Kessler         Wilhelm          1865 Arzis\n"
        "wife:      unknown         none             1870 Arzis\n"
        "children:  Emma             1898 Arzis\n"
    )
    result = extract_relatives(text, *_FULL_PARENT, _DOC)
    # The unusable wife row names nobody, so it sources no parent edge and
    # no partial person (the child keeps only the husband's edge).
    assert all(
        f.parent_identity_anchor is None for f in result.parent_child_facts
    )
    assert all(
        pf.explicit_parts != ("", "unknown") and pf.explicit_parts != ("none", "")
        for pf in result.person_facts
    )


# ---------------------------------------------------------------------------
# Graph anchor semantics
# ---------------------------------------------------------------------------


def test_anchorless_partial_identities_never_merge():
    graph = PersonGraph()
    table = load_variant_table()
    first = graph.get_or_create_person("", _PARTIAL_SURNAME, table, 0)
    second = graph.get_or_create_person("", _PARTIAL_SURNAME, table, 0)
    assert first.id != second.id


def test_same_anchor_resolves_to_one_partial_identity():
    graph = PersonGraph()
    table = load_variant_table()
    first = graph.get_or_create_person(
        "", _PARTIAL_SURNAME, table, 0, identity_anchor="row-1",
    )
    again = graph.get_or_create_person(
        "", _PARTIAL_SURNAME, table, 0, identity_anchor="row-1",
    )
    other = graph.get_or_create_person(
        "", _PARTIAL_SURNAME, table, 0, identity_anchor="row-2",
    )
    assert first.id == again.id
    assert first.id != other.id


def test_anchor_is_document_scoped_so_two_documents_do_not_merge():
    graph = PersonGraph()
    table = load_variant_table()
    first = graph.get_or_create_person(
        "", _PARTIAL_SURNAME, table, 0, identity_anchor="doc-a#family-sheet:0:1",
    )
    second = graph.get_or_create_person(
        "", _PARTIAL_SURNAME, table, 0, identity_anchor="doc-b#family-sheet:0:1",
    )
    assert first.id != second.id


# ---------------------------------------------------------------------------
# End-to-end: the demo
# ---------------------------------------------------------------------------


def test_partially_named_wife_gains_edges_to_both_placeholder_children(monkeypatch):
    graph = _run_crawl(monkeypatch)
    partials = _partial_people(graph)
    # Wife + exactly two children.  No extra node per parent-child fact:
    # the anchor reuses each row's own Person node.
    assert len(partials) == 3
    wife = next(p for p in partials if p.sex == "F")
    children_ids = graph.children_of(wife.id)
    assert len(children_ids) == 2
    assert {graph.get_person(cid).birth_year for cid in children_ids} == {"1898", "1902"}
    for child_id in children_ids:
        child = graph.get_person(child_id)
        assert child.primary_given == ""
        assert child.primary_surname == _PARTIAL_SURNAME
        assert wife.id in graph.parents_of(child_id)


def test_placeholder_children_stay_separate_and_keep_their_own_birth_data(monkeypatch):
    graph = _run_crawl(monkeypatch)
    partials = _partial_people(graph)
    children = [p for p in partials if p.sex != "F"]
    assert len({p.id for p in children}) == 2
    assert {p.birth_year for p in children} == {"1898", "1902"}
    # Each child row's own birth year must not be merged onto its sibling.
    for child in children:
        assert child.birth_year in {"1898", "1902"}


def test_both_parents_link_each_placeholder_child(monkeypatch):
    graph = _run_crawl(monkeypatch)
    husband = next(
        p for p in graph.people()
        if (p.primary_given, p.primary_surname) == _FULL_PARENT
    )
    wife = next(p for p in _partial_people(graph) if p.sex == "F")
    husband_children = set(graph.children_of(husband.id))
    wife_children = set(graph.children_of(wife.id))
    assert husband_children == wife_children
    assert len(husband_children) == 2


def test_given_only_partially_named_parent_also_sources_the_edge(monkeypatch):
    """The other partial direction: a wife whose surname cell is the
    placeholder (given name usable) anchors on her own row too."""
    text = (
        "husband:   Kessler         Wilhelm          1865 Arzis\n"
        "wife:      unknown         Katharina        1870 Arzis\n"
        "children:  Unknown         1898 Arzis\n"
    )
    graph = _run_crawl(monkeypatch, text=text)
    wife = next(p for p in graph.people() if p.primary_given == "Katharina")
    assert wife.primary_surname == ""
    child_ids = graph.children_of(wife.id)
    assert len(child_ids) == 1
    child = graph.get_person(child_ids[0])
    assert child.primary_given == "" and child.primary_surname == _PARTIAL_SURNAME
    assert wife.id in graph.parents_of(child.id)


def test_gedcom_round_trip_keeps_three_partial_names_and_no_dangling_pointers(monkeypatch, tmp_path):
    graph = _run_crawl(monkeypatch)
    out = tmp_path / "partial_parent_edge.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
    text = out.read_text(encoding="utf-8")
    # D-10: one partially-named line per partial person (wife + 2 children).
    assert text.count(f"1 NAME /{_PARTIAL_SURNAME}/") == 3

    parser = Parser()
    parser.parse_file(str(out), strict=False)
    root = parser.get_root_child_elements()
    fam_pointers = {e.get_pointer() for e in root if e.get_tag() == "FAM"}
    for indi in (e for e in root if e.get_tag() == "INDI"):
        for child in indi.get_child_elements():
            if child.get_tag() in ("FAMC", "FAMS"):
                assert child.get_value() in fam_pointers


# ---------------------------------------------------------------------------
# Robustness / negative surface
# ---------------------------------------------------------------------------


def test_undated_placeholder_child_still_gains_its_anchored_edge(monkeypatch):
    text = (
        "husband:   Kessler         Wilhelm          1865 Arzis\n"
        "wife:      Kessler         ?                1870 Arzis\n"
        "children:  Unknown\n"
    )
    graph = _run_crawl(monkeypatch, text=text)
    wife = next(p for p in _partial_people(graph) if p.sex == "F")
    children_ids = graph.children_of(wife.id)
    assert len(children_ids) == 1
    assert graph.get_person(children_ids[0]).birth_year is None


def test_empty_document_creates_no_partial_people_or_edges(monkeypatch):
    graph = _run_crawl(monkeypatch, text="")
    assert _partial_people(graph) == []
    assert all(rel.type != "parent-child" for rel in graph.relationships())


def test_malformed_sheet_line_is_ignored_without_raising(monkeypatch):
    text = (
        "husband:   Kessler         Wilhelm          1865 Arzis\n"
        "children:  Unknown\n"
        "           not a name        1898 Arzis\n"
    )
    graph = _run_crawl(monkeypatch, text=text)
    # The lower-case continuation line is not a child row; the one parsed
    # placeholder child still exists as its own person (no crash, no
    # fabricated second child).
    partials = _partial_people(graph)
    assert len(partials) == 1
