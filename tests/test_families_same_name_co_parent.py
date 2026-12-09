"""``PersonGraph.families()`` must not export a same-named pair as a couple.

A same-named identity split (INV-02) leaves two Person nodes that both carry one
canonical name but different disambiguating data. If a document names both as a
child's parents (a register father-cell resolving to two generations, or two
same-named people both recorded as a parent), ``families()`` used to group them
into one HUSB+WIFE FAM -- exporting "X married to X", a union no source states.

The guard keeps only the lower-id parent in a parent slot and flags the shape;
differently-named co-parents still form the ordinary couple.

INV-05: every name is from the synthetic pool (Steinmark / Tannberg / Alide).
"""

from __future__ import annotations

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()


def _ev(url: str = "u1") -> Evidence:
    return Evidence(
        document_url=url, search_name="", category="", snippet_text="x", pattern_name="p",
    )


def _parents_fam(graph: PersonGraph, child_id: str):
    fams = [fam for fam in graph.families() if child_id in fam.child_ids]
    assert len(fams) == 1, f"expected exactly one FAM for the child, got {len(fams)}"
    return fams[0]


def test_same_named_co_parents_do_not_form_a_couple():
    graph = PersonGraph()
    parent_a = graph.get_or_create_person("Otto", "Steinmark", _VARIANTS, 0)
    # Same canonical name, distinct split identity (INV-02).
    parent_b = graph.get_or_create_person(
        "Otto", "Steinmark", _VARIANTS, 1, identity_suffix="1851",
    )
    child = graph.get_or_create_person("Alide", "Steinmark", _VARIANTS, 2)
    ev = _ev()
    graph.add_relationship(Relationship("parent-child", parent_a.id, child.id, 0.9, ev))
    graph.add_relationship(Relationship("parent-child", parent_b.id, child.id, 0.9, ev))

    fam = _parents_fam(graph, child.id)
    # One same-named pair is a single person split, not a couple: only one
    # parent slot is written (the lower id), no wife slot.
    assert fam.husb_id == parent_a.id
    assert fam.wife_id is None
    assert any("same canonical name" in note for note in fam.notes)


def test_differently_named_co_parents_still_form_a_couple():
    graph = PersonGraph()
    father = graph.get_or_create_person("Otto", "Steinmark", _VARIANTS, 0)
    mother = graph.get_or_create_person("Alide", "Tannberg", _VARIANTS, 1)
    child = graph.get_or_create_person("Karl", "Steinmark", _VARIANTS, 2)
    ev = _ev()
    graph.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, ev))
    graph.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, ev))

    fam = _parents_fam(graph, child.id)
    # Different names keep the ordinary (sexless, lower-id-first) couple.
    assert fam.husb_id is not None
    assert fam.wife_id is not None
    assert not any("same canonical name" in note for note in fam.notes)


def test_variant_spelled_same_named_co_parents_do_not_form_a_couple():
    # The guard must use the identity machinery's curated variant groups
    # (person_identity_key), not byte-exact spelling: "Rosine" and "Rosina"
    # are one canonical name, so a split pair carrying the two spellings is
    # the same single-person shape, not a couple.
    graph = PersonGraph()
    parent_a = graph.get_or_create_person("Rosine", "Steinmark", _VARIANTS, 0)
    parent_b = graph.get_or_create_person(
        "Rosina", "Steinmark", _VARIANTS, 1, identity_suffix="1851",
    )
    child = graph.get_or_create_person("Alide", "Steinmark", _VARIANTS, 2)
    ev = _ev()
    graph.add_relationship(Relationship("parent-child", parent_a.id, child.id, 0.9, ev))
    graph.add_relationship(Relationship("parent-child", parent_b.id, child.id, 0.9, ev))

    fam = _parents_fam(graph, child.id)
    assert fam.husb_id == parent_a.id
    assert fam.wife_id is None
    assert any("same canonical name" in note for note in fam.notes)
