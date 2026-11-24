"""The parent-statement representation and its persistence seam (M068/S02).

The identity split's parent-pair comparison used to read node ids, which
drifted when one record row's parent names were re-read onto different
duplicate nodes (the Alide failure).  S02 moves the comparison to the
record's own STATEMENT about each parent cell, so the recorded side has to
be captured as the row states it at record time and survive every re-point.

These tests pin the machinery that makes that possible, without a crawl:

- ``build_parent_statement`` canonicalizes exactly as identity resolution
  does (INV-02 vocabulary) and refuses a non-matchable name (D-08);
- ``add_relationship`` persists the statement on the parent-child index
  edge and ``_recorded_parent_statements`` reads it back;
- the re-pointing paths (a duplicate parent-node merge, and the
  reassign-parent helper) carry the statement across the move; and
- ``withhold_relationship`` removes the statement with the edge (INV-03:
  the edge is rejected, not the person).

INV-05: every name and value here is from the committed synthetic pool
(Mustermann / pooled fixture names); no real personal data is touched.
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph, build_parent_statement
from odessa_tool.models import Evidence, ParentStatement, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()
DEPTH = 1


def _evidence(url: str = "https://example.invalid/synthetic/document-parent-statement") -> Evidence:
    return Evidence(
        document_url=url,
        search_name="",
        category="",
        snippet_text="fixture",
        pattern_name="synthetic",
    )


def _link_parent(
    graph: PersonGraph,
    parent,
    child,
    statement: ParentStatement | None = None,
    url: str = "https://example.invalid/synthetic/document-parent-statement",
) -> None:
    graph.add_relationship(Relationship(
        type="parent-child",
        person_a=parent.id,
        person_b=child.id,
        confidence=0.9,
        evidence=_evidence(url),
        parent_statement=statement,
    ))


def _father_statement() -> ParentStatement:
    statement = build_parent_statement(
        "Bernhard", "Tannberg", "12 Oct 1880", "Alt Arcis", VARIANTS,
    )
    assert statement is not None, "precondition: the synthetic father name is matchable"
    return statement


# ---------------------------------------------------------------------------
# (a) the builder: canonical name + stated birth, or None when unmatchable
# ---------------------------------------------------------------------------


def test_builder_canonicalizes_name_and_stated_birth():
    statement = _father_statement()
    assert statement == ParentStatement(
        given="bernhard",
        surname="tannberg",
        birth_year=1880,
        birth_place="alt arcis",
    )
    # Idempotent and case-insensitive: the variant table's comparison
    # vocabulary, not the source spelling, is what is stored.
    assert build_parent_statement(
        "BERNHARD", "TANNBERG", "1880", "Alt Arcis", VARIANTS,
    ) == statement


def test_builder_normalizes_a_noisy_birth_year_to_the_stated_year():
    statement = build_parent_statement(
        "Rosina", "Rehberg", "b. 12 Oct 1880", None, VARIANTS,
    )
    assert statement is not None
    assert statement.birth_year == 1880
    assert statement.birth_place is None


def test_builder_returns_none_for_a_non_matchable_name():
    """D-08: a name missing either part cannot be identity-matched, so it
    cannot participate in statement identity either."""
    assert build_parent_statement("Bernhard", "", "1880", "Alt Arcis", VARIANTS) is None
    assert build_parent_statement("", "Tannberg", "1880", "Alt Arcis", VARIANTS) is None
    assert build_parent_statement("   ", "   ", None, None, VARIANTS) is None


def test_builder_omits_absent_birth_data():
    statement = build_parent_statement("Rosina", "Rehberg", None, "", VARIANTS)
    assert statement is not None
    # The name is stored in the variant table's canonical spelling.
    assert statement.surname == "rehberg"
    assert statement.birth_year is None
    assert statement.birth_place is None


# ---------------------------------------------------------------------------
# (b) persistence at the record seam
# ---------------------------------------------------------------------------


def test_add_relationship_persists_and_reads_back_the_statement():
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    child = graph.get_or_create_person("Emil", "Mustermann", VARIANTS, DEPTH)
    statement = _father_statement()

    _link_parent(graph, father, child, statement=statement)

    assert graph._recorded_parent_statements(child.id) == frozenset({statement})
    # The Relationship itself carries the field too (the export-facing edge).
    recorded = [rel for rel in graph.relationships() if rel.type == "parent-child"]
    assert recorded[0].parent_statement == statement


def test_recorded_parent_statements_is_none_when_the_statement_side_is_incomplete():
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    no_pcg_node = graph.get_or_create_person("Emil", "Mustermann", VARIANTS, DEPTH)

    # No parent edge at all: absence of a pcg node is "unknown", never
    # "zero parents" -- the caller keeps the id-based fallback.
    assert graph._recorded_parent_statements(no_pcg_node.id) is None

    child = graph.get_or_create_person("Otto", "Mustermann", VARIANTS, DEPTH)
    _link_parent(graph, father, child, statement=None)
    # An edge recorded without a statement leaves the whole side unknown.
    assert graph._recorded_parent_statements(child.id) is None


def test_recorded_parent_statements_is_none_when_any_parent_edge_lacks_a_statement():
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    mother = graph.get_or_create_person("Rosina", "Rehberg", VARIANTS, 0)
    child = graph.get_or_create_person("Emil", "Mustermann", VARIANTS, DEPTH)
    statement = _father_statement()

    _link_parent(graph, father, child, statement=statement)
    _link_parent(graph, mother, child, statement=None, url="https://example.invalid/synthetic/document-mother")

    assert graph._recorded_parent_statements(child.id) is None


# ---------------------------------------------------------------------------
# (c) the statement survives every re-pointing path
# ---------------------------------------------------------------------------


def test_merge_identity_carries_the_statement_onto_the_surviving_parent_edge():
    """The Alide failure's shape: one row's parent cell resolves to a
    duplicate node that a later merge collapses into the surviving identity.
    The statement -- what the ROW said -- must not change or vanish."""
    graph = PersonGraph()
    keeper = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    duplicate = graph.get_or_create_person("Bernard", "Tannberg", VARIANTS, 0)
    child = graph.get_or_create_person("Emil", "Mustermann", VARIANTS, DEPTH)
    statement = _father_statement()

    _link_parent(graph, duplicate, child, statement=statement)
    assert graph._recorded_parent_statements(child.id) == frozenset({statement})

    graph._merge_identity(
        keeper.id, duplicate.id, "test-merge", [], logging.getLogger("test"),
    )

    assert duplicate.id not in graph._people
    parents = graph._recorded_parents(child.id)
    assert keeper.id in parents
    assert graph._recorded_parent_statements(child.id) == frozenset({statement})


def test_move_child_edge_carries_the_statement_onto_the_repointed_edge():
    graph = PersonGraph()
    old_parent = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    new_parent = graph.get_or_create_person("Bernard", "Tannberg", VARIANTS, 0)
    child = graph.get_or_create_person("Emil", "Mustermann", VARIANTS, DEPTH)
    statement = _father_statement()

    _link_parent(graph, old_parent, child, statement=statement)
    graph._move_child_edge(old_parent.id, new_parent.id, child.id)

    assert graph._recorded_parent_statements(child.id) == frozenset({statement})
    moved = [
        rel for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_a == new_parent.id
    ]
    assert moved and moved[0].parent_statement == statement


def test_repoint_parent_edges_carries_the_statement_onto_the_repointed_edge():
    graph = PersonGraph()
    old_parent = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    new_parent = graph.get_or_create_person("Bernard", "Tannberg", VARIANTS, 0)
    child = graph.get_or_create_person("Emil", "Mustermann", VARIANTS, DEPTH)
    statement = _father_statement()

    _link_parent(graph, old_parent, child, statement=statement)

    assert graph._repoint_parent_edges(old_parent.id, new_parent.id, child.id) is True
    assert graph._recorded_parent_statements(child.id) == frozenset({statement})


# ---------------------------------------------------------------------------
# (d) withholding the edge drops the statement with it
# ---------------------------------------------------------------------------


def test_withhold_relationship_drops_the_statement_with_the_edge():
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    child = graph.get_or_create_person("Emil", "Mustermann", VARIANTS, DEPTH)
    statement = _father_statement()

    _link_parent(graph, father, child, statement=statement)
    assert graph._recorded_parent_statements(child.id) == frozenset({statement})

    removed = graph.withhold_relationship(
        father.id, child.id, "parent-child", "impossible chronology",
    )

    assert removed == 1
    # The pcg node survives (INV-03: the person stays) but carries no
    # parent edge, so no statement survives either -- the empty set is the
    # caller's own concern, exactly like _recorded_parents.
    assert graph._recorded_parent_statements(child.id) == frozenset()
    assert graph._recorded_parents(child.id) == frozenset()
    assert not graph._parent_child_graph.has_edge(father.id, child.id)
    assert graph._parent_child_graph.edges.get((father.id, child.id)) is None
    # INV-03: both Person nodes stay, each with the explanatory note.
    assert graph.get_person(father.id) is father
    assert "impossible chronology" in graph.get_person(child.id).notes


def test_statement_equality_is_value_equality_not_identity():
    """Two separately-built statements from the same row state compare
    equal -- the guard's whole comparison is a frozenset equality."""
    first = build_parent_statement("Bernhard", "Tannberg", "1880", "Alt Arcis", VARIANTS)
    second = build_parent_statement("BERNHARD", "TANNBERG", "12 Oct 1880", "alt arcis", VARIANTS)
    assert first is not None and second is not None
    assert first is not second
    assert first == second
    assert frozenset({first}) == frozenset({second})
