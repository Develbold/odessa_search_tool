"""Death-before-marriage spouse-edge reassignment (M091).

A spouse edge resolved onto a same-named default whose dated death precedes
the union's recorded marriage year cannot be that marriage partner. The
birth-data reassignment (M060/S03) cannot see this -- the endpoint states no
birth year to contradict the candidate's data -- but the dated death does.
``PersonGraph.reconcile_family_consistency`` now re-decides such an edge from
the recorded marriage year:

- the endpoint must state a dated death BEFORE the recorded marriage year;
- exactly one same-named identity must be positively alive at the marriage
  year (a stated birth before it, no stated death before it), and the edge
  plus its recorded marriage move there;
- zero or several alive identities leave the edge for a human (INV-02).

All names are drawn from the committed synthetic pool (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_death_before_marriage_reassignment")
_URL = "https://example.invalid/death-before-marriage.txt"


def _person(graph, given, surname, *, suffix=None, **attrs):
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0, identity_suffix=suffix)
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _evidence(endpoint_id):
    return Evidence(
        document_url=_URL,
        search_name="",
        category="",
        snippet_text="synthetic row",
        pattern_name="family_sheet_grandparent_spouse",
        candidate_person_id=endpoint_id,
        candidate_birth_year="1885",
        candidate_birth_place=None,
    )


def _spouse_edge(graph, partner_id, endpoint_id):
    a_id, b_id = sorted((partner_id, endpoint_id), key=lambda pid: int(pid[1:]))
    graph.add_relationship(Relationship(
        type="spouse", person_a=a_id, person_b=b_id, confidence=0.85,
        evidence=_evidence(endpoint_id),
    ))


def _add_parent(graph, child_id, given, surname):
    parent = _person(graph, given, surname)
    graph.add_relationship(Relationship(
        type="parent-child", person_a=parent.id, person_b=child_id,
        confidence=0.85,
        evidence=Evidence(
            document_url=_URL, search_name="", category="", snippet_text="",
            pattern_name="family_sheet_parent_child_fact",
        ),
    ))
    return parent


def _has_spouse_edge(graph, a_id, b_id):
    pair = frozenset({a_id, b_id})
    return any(
        rel.type == "spouse" and frozenset({rel.person_a, rel.person_b}) == pair
        for rel in graph.relationships()
    )


def _run_sub_pass(graph):
    changes = []
    graph._reassign_death_before_marriage_spouse_edges(_VARIANTS, changes, _LOG)
    return changes


def _reassign_changes(changes):
    return [
        c for c in changes
        if c.action == "reassign-spouse" and c.reason == "death-before-marriage"
    ]


# ---------------------------------------------------------------------------
# Happy path, through the full consistency pass (so sub-pass 10's
# child-birth-death linker must NOT undo the move -- the real identities
# differ by parent pair).
# ---------------------------------------------------------------------------

def test_death_before_marriage_reassigns_to_the_alive_same_named_identity():
    graph = PersonGraph()
    partner = _person(graph, "Karl", "Tannberg", birth_year="1883")
    default = _person(graph, "Maria", "Dornbrunn", death_year="1897", death_place="Leipzig")
    split_off = _person(graph, "Maria", "Dornbrunn", suffix="1885", birth_year="1885")
    # The b.1885 identity is a child of Friedrich+Anna; the d.1897 identity
    # has no recorded parents -- so the child-birth-death linker (sub-pass 10)
    # must keep them apart.
    _add_parent(graph, split_off.id, "Friedrich", "Dornbrunn")
    _add_parent(graph, split_off.id, "Anna", "Bergholz")
    _spouse_edge(graph, partner.id, default.id)
    graph.record_marriage(default.id, partner.id, "7 Jan 1910", "Kloestitz")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _has_spouse_edge(graph, partner.id, split_off.id), (
        "the edge must move to the same-named identity alive at the marriage"
    )
    assert not _has_spouse_edge(graph, partner.id, default.id), (
        "the death-before-marriage default must keep its node but lose the edge"
    )
    assert default.id in {p.id for p in graph.people()}
    moves = _reassign_changes(changes)
    assert len(moves) == 1
    assert moves[0].person_id == split_off.id
    assert set(moves[0].related_ids) == {default.id, partner.id}
    assert moves[0].birth_year == "1910"
    moved = next(
        rel for rel in graph.relationships()
        if rel.type == "spouse" and {rel.person_a, rel.person_b} == {partner.id, split_off.id}
    )
    assert moved.evidence.document_url == _URL
    assert moved.evidence.pattern_name == "family_sheet_grandparent_spouse"
    assert moved.evidence.candidate_person_id == split_off.id
    assert moved.confidence == 0.85
    assert graph._marriages.get(frozenset({partner.id, split_off.id})) == ("7 Jan 1910", "Kloestitz")


# ---------------------------------------------------------------------------
# Guards, tested at the sub-pass level (isolated from the other sub-passes).
# ---------------------------------------------------------------------------

def _fused_graph():
    graph = PersonGraph()
    partner = _person(graph, "Karl", "Tannberg", birth_year="1883")
    default = _person(graph, "Maria", "Dornbrunn", death_year="1897", death_place="Leipzig")
    split_off = _person(graph, "Maria", "Dornbrunn", suffix="1885", birth_year="1885")
    _spouse_edge(graph, partner.id, default.id)
    graph.record_marriage(default.id, partner.id, "7 Jan 1910", "Kloestitz")
    return graph, partner, default, split_off


def test_two_alive_same_named_identities_leave_the_edge_untouched():
    graph, partner, default, split_off = _fused_graph()
    _person(graph, "Maria", "Dornbrunn", suffix="1884", birth_year="1884")

    changes = _run_sub_pass(graph)

    assert _has_spouse_edge(graph, partner.id, default.id), (
        "two plausible targets is a guess between real people; the edge stays"
    )
    assert not _has_spouse_edge(graph, partner.id, split_off.id)
    assert _reassign_changes(changes) == []


def test_death_at_or_after_the_marriage_does_not_reassign():
    graph = PersonGraph()
    partner = _person(graph, "Karl", "Tannberg", birth_year="1883")
    endpoint = _person(graph, "Maria", "Dornbrunn", death_year="1910")
    _person(graph, "Maria", "Dornbrunn", suffix="1885", birth_year="1885")
    _spouse_edge(graph, partner.id, endpoint.id)
    graph.record_marriage(endpoint.id, partner.id, "1910", None)

    changes = _run_sub_pass(graph)

    assert _has_spouse_edge(graph, partner.id, endpoint.id)
    assert _reassign_changes(changes) == []


def test_no_recorded_marriage_year_does_not_reassign():
    graph, partner, default, _ = _fused_graph()
    graph._marriages.pop(frozenset({default.id, partner.id}), None)

    changes = _run_sub_pass(graph)

    assert _has_spouse_edge(graph, partner.id, default.id)
    assert _reassign_changes(changes) == []


def test_no_death_on_the_endpoint_does_not_reassign():
    graph, partner, default, _ = _fused_graph()
    # Remove the endpoint's death: the signal is gone.
    graph._people[default.id].death_year = None
    graph._people[default.id].death_place = None

    changes = _run_sub_pass(graph)

    assert _has_spouse_edge(graph, partner.id, default.id)
    assert _reassign_changes(changes) == []
