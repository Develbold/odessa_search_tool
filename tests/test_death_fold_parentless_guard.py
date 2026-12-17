"""Unit pins for the death-fold parent-corroboration guard (M094 review
required change 1).

The origin-corroborated disjoint arm of
``PersonGraph._birth_death_parent_corroboration`` exists for a b-less death
identity whose recorded parents all belong to a DIFFERENT family than the
birth identity's -- the register's wrong-family mother edge, or the
grandparent couple a father-generation resolution picked early. It must NOT
fire when the death identity states no parents at all: a parentless,
b-less, same-named death whose origin/event place equals the birth place
would otherwise fold on name + 18-year window + place equality alone (the
grandfather-onto-grandson and father-onto-son self-loop classes the review
reproduced).

Synthetic-pool names only (INV-05). These tests exercise the corroboration
method directly; the window arithmetic and the merge itself are pinned
elsewhere (``test_crawl_infant_fold.py``).
"""

from __future__ import annotations

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_URL = "https://example.invalid/fold.txt"


def _add_parent(graph, child_id: str, given: str, surname: str):
    parent = graph.get_or_create_person(given, surname, _VARIANTS, 0)
    graph.add_relationship(Relationship(
        type="parent-child", person_a=parent.id, person_b=child_id,
        confidence=0.85,
        evidence=Evidence(
            document_url=_URL, search_name="", category="",
            snippet_text="", pattern_name="pcf",
        ),
    ))
    return parent


def _birth_identity(graph) -> str:
    """A dated, death-less birth identity with a recorded parent pair and a
    recorded birth place (the fold's survivor side)."""
    birth = graph.get_or_create_person(
        "Peter", "Steinmark", _VARIANTS, 0, identity_suffix="1844",
    )
    graph.merge_person_attrs(
        birth.id, birth_year="15 May 1844", birth_place="Neu Arcis",
    )
    _add_parent(graph, birth.id, "Friedrich", "Steinmark")
    _add_parent(graph, birth.id, "Rosina", "Quellmoor")
    return birth.id


def test_parentless_death_identity_does_not_fold_on_place_equality():
    """A b-less death identity stating NO parents must not corroborate a
    parented birth identity on place equality alone."""
    graph = PersonGraph()
    birth_id = _birth_identity(graph)

    death = graph.get_or_create_person(
        "Peter", "Steinmark", _VARIANTS, 0, identity_suffix="death",
    )
    graph.merge_person_attrs(
        death.id, death_year="28 Dec 1864", death_origin_place="Neu Arcis",
    )
    assert death.id != birth_id
    assert graph.parents_of(death.id) == []

    assert graph._birth_death_parent_corroboration(birth_id, death.id) is None


def test_parentless_birth_identity_does_not_fold_on_place_equality():
    """The mirror shape: a birth identity stating NO parents is equally not
    a corroborated fold partner for a parented death identity."""
    graph = PersonGraph()
    birth = graph.get_or_create_person(
        "Peter", "Steinmark", _VARIANTS, 0, identity_suffix="1844",
    )
    graph.merge_person_attrs(
        birth.id, birth_year="15 May 1844", birth_place="Neu Arcis",
    )
    assert graph.parents_of(birth.id) == []

    death = graph.get_or_create_person(
        "Peter", "Steinmark", _VARIANTS, 0, identity_suffix="death",
    )
    graph.merge_person_attrs(
        death.id, death_year="28 Dec 1864", death_origin_place="Neu Arcis",
    )
    _add_parent(graph, death.id, "Konrad", "Kienholz")

    assert graph._birth_death_parent_corroboration(birth.id, death.id) is None


def test_disjoint_parented_death_identity_still_corroborates_via_origin():
    """Positive control: a b-less death identity WITH a recorded disjoint
    parent still corroborates through the origin arm, returning the wrong
    parent to withhold before the merge."""
    graph = PersonGraph()
    birth_id = _birth_identity(graph)

    death = graph.get_or_create_person(
        "Peter", "Steinmark", _VARIANTS, 0, identity_suffix="death",
    )
    graph.merge_person_attrs(
        death.id, death_year="28 Dec 1864", death_origin_place="Neu Arcis",
    )
    wrong_parent = _add_parent(graph, death.id, "Konrad", "Kienholz")

    result = graph._birth_death_parent_corroboration(birth_id, death.id)
    assert result == (wrong_parent.id,)


def test_death_identity_whose_recorded_parent_is_the_birth_identity_refuses():
    """The degenerate father/son shape stays two people: a death identity
    whose only recorded parent IS the birth identity is never a fold."""
    graph = PersonGraph()
    birth_id = _birth_identity(graph)

    death = graph.get_or_create_person(
        "Peter", "Steinmark", _VARIANTS, 0, identity_suffix="death",
    )
    graph.merge_person_attrs(
        death.id, death_year="28 Dec 1864", death_origin_place="Neu Arcis",
    )
    # The death identity's recorded parent is the birth identity itself.
    graph.add_relationship(Relationship(
        type="parent-child", person_a=birth_id, person_b=death.id,
        confidence=0.85,
        evidence=Evidence(
            document_url=_URL, search_name="", category="",
            snippet_text="", pattern_name="pcf",
        ),
    ))

    assert graph._birth_death_parent_corroboration(birth_id, death.id) is None
