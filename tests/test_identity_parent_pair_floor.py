"""Sound-contract pins for the M067 identity key (D214).

The real-corpus floor gate is the arbiter: a same-named person whose stated
parent pair differs from the identity already recorded is a different family,
even when the birth data agrees.  The parent-insensitive merge measured red
at the floor (same-name, same-birth, different-parent identities lost their
reviewer-correct marriage and parent-child facts), so the pre-M067 pair split
is the shipped contract.  These tests pin that contract at the production
seam without any operator corpus or warm cache, in four shapes:

- a complete stated pair that differs from the recorded pair splits, even
  when birth year and place agree -- whether one parent or both differ;
- a repeat mention of that pair rejoins the identity it minted;
- a shifted/blank cell (no pair, or a one-parent pair) that names an already
  recorded parent still merges onto the one identity;
- a stated vital that conflicts with the record still splits (the conflict
  guard's own reach is unchanged).

The caller must pass ``parent_pair_ids`` for the pair signal to exist at
all: without it the helper keeps the pre-M042 rejection, which is why the
production call site in ``crawl`` passes the record's own pair.

INV-05: every name and value here is from the committed synthetic pool
(Mustermann / pooled fixture names); no real personal data is touched.
"""

from __future__ import annotations

import logging

from odessa_tool.graph import (
    PersonGraph,
    Relationship,
    build_parent_statement,
)
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()
DEPTH = 1


def _evidence() -> Evidence:
    return Evidence(
        document_url="https://example.invalid/synthetic/document-parent-pair",
        search_name="",
        category="",
        snippet_text="fixture",
        pattern_name="synthetic",
    )


def _link_parent(graph: PersonGraph, parent, child) -> None:
    graph.add_relationship(Relationship(
        type="parent-child",
        person_a=parent.id,
        person_b=child.id,
        confidence=0.9,
        evidence=_evidence(),
    ))


def _child_with_parents(graph: PersonGraph, given: str, surname: str, birth: str, parents):
    child = graph.get_or_create_person(given, surname, VARIANTS, DEPTH)
    graph.merge_person_attrs(
        child.id, birth_year=birth, birth_place="Alt Arcis",
    )
    for parent in parents:
        _link_parent(graph, parent, child)
    return child


def test_complete_different_parent_pair_splits_even_when_vitals_agree():
    """The two Emil Mustermanns: same name and birth, different complete
    parent pairs.  The pair is positive evidence of two families, so the
    second mention must land on its own identity -- the reviewer's judged
    facts for the second family are otherwise dropped with the merge."""
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    mother_one = graph.get_or_create_person("Rosina", "Rehberg", VARIANTS, 0)
    mother_two = graph.get_or_create_person("Magdalene", "Kessler", VARIANTS, 0)

    elder = _child_with_parents(
        graph, "Emil", "Mustermann", "1880", (father, mother_one),
    )
    graph.merge_person_attrs(elder.id, death_year="1950")

    suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, mother_two.id,
        "1880", "Alt Arcis",
        parent_pair_ids=(father.id, mother_two.id),
    )

    assert suffix is not None, "a complete different parent pair must split"
    assert suffix.startswith("parents-")
    younger = graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=suffix,
    )
    graph.merge_person_attrs(
        younger.id, birth_year="1880", birth_place="Alt Arcis", death_year="1919",
    )
    _link_parent(graph, father, younger)
    _link_parent(graph, mother_two, younger)

    emils = [
        person for person in graph.people()
        if (person.primary_given, person.primary_surname)
        == ("Emil", "Mustermann")
    ]
    assert len(emils) == 2
    assert {person.death_year for person in emils} == {"1950", "1919"}
    assert {person.birth_year for person in emils} == {"1880"}


def test_repeat_mention_rejoins_the_pair_specific_identity():
    """A second statement of the same parent pair is the same child, not a
    third node: the suffix is bounded to one identity per (name, pair)."""
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    mother_one = graph.get_or_create_person("Rosina", "Rehberg", VARIANTS, 0)
    mother_two = graph.get_or_create_person("Magdalene", "Kessler", VARIANTS, 0)

    _child_with_parents(
        graph, "Emil", "Mustermann", "1880", (father, mother_one),
    )
    first = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, mother_two.id,
        "1880", "Alt Arcis",
        parent_pair_ids=(father.id, mother_two.id),
    )
    assert first is not None
    split = graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=first,
    )
    _link_parent(graph, father, split)
    _link_parent(graph, mother_two, split)

    second = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, mother_two.id,
        "1880", "Alt Arcis",
        parent_pair_ids=(father.id, mother_two.id),
    )
    assert second is not None
    second_node = graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=second,
    )
    assert second_node.id == split.id, (
        "the repeat mention must rejoin the same identity"
    )


def test_shifted_cell_naming_a_recorded_parent_still_merges():
    """The parent-cell-shift shape the milestone targeted: a blank/shifted
    cell that re-names an already recorded parent adds no new family, so the
    mention stays on the one identity."""
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    mother = graph.get_or_create_person("Rosina", "Rehberg", VARIANTS, 0)
    child = _child_with_parents(
        graph, "Emil", "Mustermann", "1880", (father, mother),
    )

    suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, father.id, "1880", "Alt Arcis",
    )
    assert suffix is None
    merged = graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=suffix,
    )
    assert merged.id == child.id


def test_complete_pair_with_no_shared_parent_splits():
    """The pair signal is not about the second parent slot alone: when both
    stated parents differ from the recorded pair, the mention is another
    family's statement about the name and must land on its own identity."""
    graph = PersonGraph()
    father_one = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    mother_one = graph.get_or_create_person("Rosina", "Rehberg", VARIANTS, 0)
    father_two = graph.get_or_create_person("Gottlieb", "Tannberg", VARIANTS, 0)
    mother_two = graph.get_or_create_person("Magdalene", "Kessler", VARIANTS, 0)

    elder = _child_with_parents(
        graph, "Emil", "Mustermann", "1880", (father_one, mother_one),
    )
    suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, father_two.id,
        "1880", "Alt Arcis",
        parent_pair_ids=(father_two.id, mother_two.id),
    )

    assert suffix is not None, "a disjoint complete pair must split"
    assert suffix.startswith("parents-")
    split = graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=suffix,
    )
    assert split.id != elder.id
    _link_parent(graph, father_two, split)
    _link_parent(graph, mother_two, split)
    assert set(graph.parents_of(split.id)) == {father_two.id, mother_two.id}
    assert set(graph.parents_of(elder.id)) == {father_one.id, mother_one.id}


def test_incomplete_stated_pair_naming_a_recorded_parent_still_merges():
    """The blank/shifted second parent cell supplies a ONE-parent pair.  An
    incomplete pair is never a pair (absence of evidence), and the one id it
    names is already recorded, so the mention stays on the one identity."""
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    mother = graph.get_or_create_person("Rosina", "Rehberg", VARIANTS, 0)
    child = _child_with_parents(
        graph, "Emil", "Mustermann", "1880", (father, mother),
    )

    suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, father.id, "1880", "Alt Arcis",
        parent_pair_ids=(father.id,),
    )
    assert suffix is None
    merged = graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=suffix,
    )
    assert merged.id == child.id


def test_incomplete_stated_pair_naming_a_new_parent_still_merges():
    """A one-parent statement naming an unrecorded parent is also not a
    pair: it keeps the old would_exceed_max_parents rejection (the parent is
    left unlinked) instead of minting a same-named identity from absence of
    evidence, which is INV-02's conservative side."""
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    mother = graph.get_or_create_person("Rosina", "Rehberg", VARIANTS, 0)
    third = graph.get_or_create_person("Magdalene", "Kessler", VARIANTS, 0)
    child = _child_with_parents(
        graph, "Emil", "Mustermann", "1880", (father, mother),
    )

    suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, third.id, "1880", "Alt Arcis",
        parent_pair_ids=(third.id,),
    )
    assert suffix is None
    merged = graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=suffix,
    )
    assert merged.id == child.id
    assert set(graph.parents_of(child.id)) == {father.id, mother.id}, (
        "the unproven third parent must stay unlinked"
    )


def test_conflicting_vital_still_splits():
    """The conflict guard's own reach is unchanged: a stated vital that
    disagrees with the recorded identity splits the mention."""
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    mother = graph.get_or_create_person("Rosina", "Rehberg", VARIANTS, 0)
    third = graph.get_or_create_person("Magdalene", "Kessler", VARIANTS, 0)
    _child_with_parents(graph, "Emil", "Mustermann", "1880", (father, mother))
    suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, third.id,
        "1950", "Alt Arcis",
    )
    assert suffix == "1950"


def test_node_only_parent_difference_mints_no_identity(caplog):
    """M068/S02 at the production seam: when both sides state the same
    complete parent statements (canonical names + row-stated birth data)
    and the pair differs only by which duplicate node resolved, the mention
    is not a new family -- no identity is minted, and one name-free
    ``[parent-statement]`` ledger line records the refusal."""
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    mother = graph.get_or_create_person("Rosina", "Rehberg", VARIANTS, 0)
    father_dup = graph.get_or_create_person(
        "Bernhard", "Tannberg", VARIANTS, 0, identity_suffix="1850",
    )
    mother_dup = graph.get_or_create_person(
        "Rosina", "Rehberg", VARIANTS, 0, identity_suffix="1852",
    )
    assert father_dup.id != father.id and mother_dup.id != mother.id
    statement_father = build_parent_statement(
        "Bernhard", "Tannberg", "1850", "Alt Arcis", VARIANTS,
    )
    statement_mother = build_parent_statement(
        "Rosina", "Rehberg", "1852", "Alt Arcis", VARIANTS,
    )
    assert statement_father is not None and statement_mother is not None

    child = graph.get_or_create_person("Emil", "Mustermann", VARIANTS, DEPTH)
    graph.merge_person_attrs(child.id, birth_year="1880", birth_place="Alt Arcis")
    for parent, statement in (
        (father, statement_father), (mother, statement_mother),
    ):
        graph.add_relationship(Relationship(
            type="parent-child",
            person_a=parent.id,
            person_b=child.id,
            confidence=0.9,
            evidence=_evidence(),
            parent_statement=statement,
        ))

    suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, father_dup.id,
        "1880", "Alt Arcis",
        parent_pair_ids=(father_dup.id, mother_dup.id),
        parent_pair_statements=(statement_father, statement_mother),
    )

    assert suffix is None, "a node-only difference must mint no identity"
    assert graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=suffix,
    ).id == child.id
    ledger = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("[parent-statement]")
    ]
    assert ledger == [
        "[parent-statement] action=refuse-mint reason=node-only "
        f"person={child.id} parent={father_dup.id}"
    ]
