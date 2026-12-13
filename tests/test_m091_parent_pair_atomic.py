"""Pins for the M091/S02 pair-atomic entry gate (counter 19).

A register row emits two ``ParentChildFact`` objects about one child -- a
father-side fact and a mother-side fact, each carrying the row's whole parent
pair.  ``resolve_child_identity_suffix_for_parent_conflict`` used to gate on
the fact's SINGLE parent id (``would_exceed_max_parents``), so for a row
whose father was already a recorded parent of the default identity the
father-side fact returned None (stay on the default) while the mother-side
fact (her id not yet recorded) split onto a pair-keyed identity: one couple
scattered across two same-named child nodes.

These tests pin the pair-atomic gate at the production seam:

- a COMPLETE stated pair that differs from the default identity's
  COMPLETE recorded parent set falls through to the pair-keyed split even
  when the single ``parent_id`` is already recorded, so the father-side
  and mother-side facts of one row resolve to the SAME suffix and both
  edges land on one node;
- a complete pair that EQUALS the recorded parents still merges, and a
  complete pair on a child holding only one recorded parent is that child
  being completed, not contradicted (no duplicate node);
- an absent pair, an incomplete (one-id) pair, and a pair naming an id the
  graph never minted keep the historic single-parent gate exactly --
  absence of evidence is never a split.

INV-05: every name and value is from the committed synthetic pool
(Mustermann / Tannberg / Rehberg / Kessler / Alt Arcis); no real personal
data is touched.
"""

from __future__ import annotations

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()
DEPTH = 1


def _evidence() -> Evidence:
    return Evidence(
        document_url="https://example.invalid/synthetic/document-pair-atomic",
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


def _child_with_parents(graph: PersonGraph, birth: str, parents):
    child = graph.get_or_create_person("Emil", "Mustermann", VARIANTS, DEPTH)
    graph.merge_person_attrs(child.id, birth_year=birth, birth_place="Alt Arcis")
    for parent in parents:
        _link_parent(graph, parent, child)
    return child


def _mint_split(graph: PersonGraph, suffix: str, birth: str, parents):
    """What the crawl caller does with a resolved suffix: create the split
    identity and link the row's stated parents to it."""
    person = graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=suffix,
    )
    graph.merge_person_attrs(
        person.id, birth_year=birth, birth_place="Alt Arcis",
    )
    for parent in parents:
        _link_parent(graph, parent, person)
    return person


def test_father_side_and_mother_side_facts_resolve_to_one_node():
    """One row, two facts, one child node.

    The default identity already records {father, other} as the child's
    parents, so the father-side fact's single parent is ALREADY recorded --
    the historic gate returned None there, while the mother-side fact split.
    The pair-atomic gate makes both facts resolve to the same pair-keyed
    suffix, and both edges land on that one split node."""
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    other = graph.get_or_create_person("Magdalene", "Kessler", VARIANTS, 0)
    mother = graph.get_or_create_person("Rosina", "Rehberg", VARIANTS, 0)
    child = _child_with_parents(graph, "1880", (father, other))

    pair = (father.id, mother.id)

    # Father-side fact: its own parent id is already recorded on the default.
    father_suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, father.id,
        "1880", "Alt Arcis",
        parent_pair_ids=pair,
    )
    assert father_suffix is not None, (
        "a complete pair that differs from the recorded parents must split, "
        "even when the fact's single parent is already recorded"
    )
    assert father_suffix.startswith("parents-")
    split = _mint_split(graph, father_suffix, "1880", (father, mother))

    # Mother-side fact for the SAME row: the pair is unchanged, so it must
    # rejoin the identity the father-side fact just minted.  The rejoin
    # branch returns the identity index's canonical form of that same
    # pair key (hyphens folded by ``normalize_name``), so the equality
    # that matters is the resolved node -- exactly what the pre-existing
    # floor test asserts for a repeat mention.
    mother_suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, mother.id,
        "1880", "Alt Arcis",
        parent_pair_ids=pair,
    )
    assert mother_suffix is not None
    assert mother_suffix.startswith("parents"), (
        "the mother-side fact must resolve to the same pair-keyed family"
    )
    rejoined = graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH,
        identity_suffix=mother_suffix,
    )
    assert rejoined.id == split.id, (
        "the father-side and mother-side facts of one register row must "
        "resolve to the SAME pair-keyed child identity"
    )
    _link_parent(graph, mother, rejoined)

    assert split.id != child.id
    assert set(graph.parents_of(split.id)) == {father.id, mother.id}, (
        "both parents of the row must share a single child node"
    )
    assert set(graph.parents_of(child.id)) == {father.id, other.id}, (
        "the default identity keeps exactly the recorded couple"
    )
    emils = [
        person for person in graph.people()
        if (person.primary_given, person.primary_surname)
        == ("Emil", "Mustermann")
    ]
    assert len(emils) == 2


def test_pair_keyed_suffix_is_order_independent():
    """The crawl links only the fact's own parent edge, so the row's two
    facts can be resolved in either order (and the split identity may hold
    just one parent when the second fact arrives).  Because the suffix is
    keyed on the ROW's pair rather than on the single parent that triggered
    the split, the mother-first order converges on the same node too."""
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    other = graph.get_or_create_person("Magdalene", "Kessler", VARIANTS, 0)
    mother = graph.get_or_create_person("Rosina", "Rehberg", VARIANTS, 0)
    child = _child_with_parents(graph, "1880", (father, other))

    pair = (father.id, mother.id)

    # Mother-side fact first: it takes the historic third-parent gate and
    # mints the pair-keyed identity with only the mother edge linked.
    mother_suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, mother.id, "1880", "Alt Arcis",
        parent_pair_ids=pair,
    )
    assert mother_suffix is not None
    split = _mint_split(graph, mother_suffix, "1880", (mother,))

    # Father-side fact second: its own parent is already recorded on the
    # default, and the pair-atomic gate must still route it to that node.
    father_suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, father.id, "1880", "Alt Arcis",
        parent_pair_ids=pair,
    )
    assert father_suffix is not None
    same = graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=father_suffix,
    )
    assert same.id == split.id
    _link_parent(graph, father, same)

    assert set(graph.parents_of(split.id)) == {father.id, mother.id}
    assert set(graph.parents_of(child.id)) == {father.id, other.id}


def test_complete_pair_equal_to_recorded_parents_still_merges():
    """The pair-atomic gate never splits on a pair the identity already
    records: the row states the same couple, so the mention stays on the
    default identity."""
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    mother = graph.get_or_create_person("Rosina", "Rehberg", VARIANTS, 0)
    child = _child_with_parents(graph, "1880", (father, mother))

    suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, father.id, "1880", "Alt Arcis",
        parent_pair_ids=(father.id, mother.id),
    )
    assert suffix is None
    assert graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=suffix,
    ).id == child.id


def test_absent_pair_keeps_the_single_parent_gate():
    """No pair on the fact: the historic single-parent gate decides, and an
    already-recorded parent merges."""
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    other = graph.get_or_create_person("Magdalene", "Kessler", VARIANTS, 0)
    child = _child_with_parents(graph, "1880", (father, other))

    suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, father.id, "1880", "Alt Arcis",
    )
    assert suffix is None
    assert graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=suffix,
    ).id == child.id


def test_complete_pair_on_a_partly_recorded_child_still_merges():
    """A child that records only the father and a row stating {father,
    mother} is one family being completed, not contradicted: the pair-atomic
    gate only fires when the identity already holds a COMPLETE couple, so
    this mention must stay on the default identity instead of minting a
    duplicate node for the same child."""
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    mother = graph.get_or_create_person("Rosina", "Rehberg", VARIANTS, 0)
    child = _child_with_parents(graph, "1880", (father,))

    suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, father.id, "1880", "Alt Arcis",
        parent_pair_ids=(father.id, mother.id),
    )
    assert suffix is None
    assert graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=suffix,
    ).id == child.id


def test_pair_naming_an_unknown_id_is_not_a_pair():
    """A pair id this graph never minted is not a resolved Person, so the
    pair is incomplete by construction: the mention merges on the historic
    single-parent gate and the resolver never raises."""
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    other = graph.get_or_create_person("Magdalene", "Kessler", VARIANTS, 0)
    child = _child_with_parents(graph, "1880", (father, other))

    suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, father.id, "1880", "Alt Arcis",
        parent_pair_ids=(father.id, "Pn-never-minted"),
    )
    assert suffix is None
    assert graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=suffix,
    ).id == child.id


def test_incomplete_pair_keeps_the_single_parent_gate():
    """A one-id pair is not a pair: with the named parent already recorded
    the mention still merges, exactly as before the pair-atomic gate."""
    """A one-id pair is not a pair: with the named parent already recorded
    the mention still merges, exactly as before the pair-atomic gate."""
    graph = PersonGraph()
    father = graph.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    other = graph.get_or_create_person("Magdalene", "Kessler", VARIANTS, 0)
    mother = graph.get_or_create_person("Rosina", "Rehberg", VARIANTS, 0)
    child = _child_with_parents(graph, "1880", (father, other))

    for pair in ((father.id,), (mother.id,), ()):
        suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
            "Emil", "Mustermann", VARIANTS, father.id, "1880", "Alt Arcis",
            parent_pair_ids=pair,
        )
        assert suffix is None, f"incomplete pair {pair} must not split"
    assert graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=None,
    ).id == child.id
