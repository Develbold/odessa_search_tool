"""Pins for the M091/S03 statement-atomic entry gate (counter 20).

``resolve_child_identity_suffix_for_parent_conflict``'s M091/S02 pair-atomic
gate keys on the fact's RESOLVED-ID pair (``parent_pair_ids``).  That pair is
asymmetric across one register row's two facts: the co-parent cell can resolve
on one fact and be withheld on the other (``co_parent_person`` is None, so the
fact carries no ``parent_pair_ids``), so the father-side fact fell through to
the pair-keyed split while the mother-side fact merged onto the default
identity -- or vice versa -- leaving the row's couple scattered across two
same-named child nodes (docs/open_tasks.md section 109).

The STATEMENT pair is symmetric: ``crawl.process_search_hit`` builds both
facts' ``parent_pair_statements`` from the row's own two parent-cell names, so
both facts build the same ``frozenset``.  These tests pin the statement-atomic
gate at the production seam:

- (a) a father-side fact whose resolved-id pair is incomplete (co-parent
  withheld) but whose statement pair is complete and differs from the
  recorded statements resolves to a statement-keyed suffix;
- (b) the mother-side fact of the SAME row (id pair complete, same statement
  pair) resolves to the SAME statement-keyed identity -- one child node, both
  edges;
- (c) a complete stated pair that EQUALS the recorded statements still
  merges (no split);
- (d) a complete stated pair on a child holding fewer than two recorded
  parents still merges (the row completes the child);
- (e) an absent pair and an incomplete (one-statement) pair keep the
  historic single-parent gate;
- (f) the ``parent_statement_identity_guard`` rollback keeps the pre-M068
  node-id gate exactly (a statement-only difference cannot split).

INV-05: every name and value is from the committed synthetic pool
(Mustermann / Tannberg / Rehberg / Kessler / Alt Arcis); no real personal
data is touched.
"""

from __future__ import annotations

from odessa_tool.graph import (
    PersonGraph,
    Relationship,
    _extract_year,
    build_parent_statement,
)
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()
DEPTH = 1

FATHER = ("Bernhard", "Tannberg")
MOTHER = ("Rosina", "Rehberg")
OTHER_MOTHER = ("Magdalene", "Kessler")
CHILD = ("Emil", "Mustermann")
PLACE = "Alt Arcis"

FATHER_STATEMENT = build_parent_statement(*FATHER, "1850", PLACE, VARIANTS)
MOTHER_STATEMENT = build_parent_statement(*MOTHER, "1852", PLACE, VARIANTS)
OTHER_MOTHER_STATEMENT = build_parent_statement(*OTHER_MOTHER, "1854", PLACE, VARIANTS)
assert FATHER_STATEMENT is not None
assert MOTHER_STATEMENT is not None
assert OTHER_MOTHER_STATEMENT is not None

ROW_STATEMENTS = (FATHER_STATEMENT, MOTHER_STATEMENT)


def _evidence() -> Evidence:
    return Evidence(
        document_url="https://example.invalid/synthetic/document-statement-atomic",
        search_name="",
        category="",
        snippet_text="fixture",
        pattern_name="synthetic",
    )


def _person(graph: PersonGraph, name: tuple[str, str], suffix: str | None = None):
    return graph.get_or_create_person(
        *name, VARIANTS, 0, identity_suffix=suffix,
    )


def _link(
    graph: PersonGraph, parent, child, statement,
) -> None:
    graph.add_relationship(Relationship(
        type="parent-child",
        person_a=parent.id,
        person_b=child.id,
        confidence=0.9,
        evidence=_evidence(),
        parent_statement=statement,
    ))


def _recorded_child(
    graph: PersonGraph, birth: str, parents,
):
    child = graph.get_or_create_person(*CHILD, VARIANTS, DEPTH)
    graph.merge_person_attrs(child.id, birth_year=birth, birth_place=PLACE)
    for parent, statement in parents:
        _link(graph, parent, child, statement)
    return child


def _mint_split(graph: PersonGraph, suffix: str, birth: str, parents):
    """What the crawl caller does with a resolved suffix: create the split
    identity and link the row's stated parents to it."""
    person = graph.get_or_create_person(
        *CHILD, VARIANTS, DEPTH, identity_suffix=suffix,
    )
    graph.merge_person_attrs(person.id, birth_year=birth, birth_place=PLACE)
    for parent, statement in parents:
        _link(graph, parent, person, statement)
    return person


def _resolve(
    graph: PersonGraph, parent_id: str, *,
    parent_pair_ids=None, parent_pair_statements=None,
    birth_year: str = "1880", birth_place: str = PLACE,
):
    return graph.resolve_child_identity_suffix_for_parent_conflict(
        *CHILD, VARIANTS, parent_id,
        birth_year, birth_place,
        parent_pair_ids=parent_pair_ids,
        parent_pair_statements=parent_pair_statements,
    )


def _default_child_with_father_and_other_mother(graph: PersonGraph):
    father = _person(graph, FATHER)
    other_mother = _person(graph, OTHER_MOTHER)
    child = _recorded_child(graph, "1880", (
        (father, FATHER_STATEMENT),
        (other_mother, OTHER_MOTHER_STATEMENT),
    ))
    return father, other_mother, child


# --------------------------------------------------------------------------
# (a) id-incomplete, statement-complete pair still splits
# --------------------------------------------------------------------------

def test_father_side_fact_with_withheld_co_parent_still_splits():
    """The co-parent cell resolved to nothing on this fact, so
    ``parent_pair_ids`` is incomplete -- the S02 gate alone returned None
    (the father is already recorded).  The row's complete STATEMENT pair
    differs from the recorded statements, so the statement-atomic gate must
    split it onto the statement-keyed identity."""
    graph = PersonGraph()
    father, _other_mother, child = _default_child_with_father_and_other_mother(graph)
    mother = _person(graph, MOTHER)

    suffix = _resolve(
        graph, father.id,
        parent_pair_ids=(father.id,),  # co-parent withheld on this fact
        parent_pair_statements=ROW_STATEMENTS,
    )

    assert suffix is not None, (
        "a complete statement pair that differs from the recorded "
        "statements must split even when the resolved-id pair is incomplete"
    )
    assert suffix.startswith("statement-")
    assert _extract_year(suffix) is None

    split = _mint_split(graph, suffix, "1880", ((father, FATHER_STATEMENT),))
    assert split.id != child.id
    assert set(graph.parents_of(child.id)) == {father.id, _other_mother.id}


# --------------------------------------------------------------------------
# (b) the mother-side fact of the same row joins that one node
# --------------------------------------------------------------------------

def test_mother_side_fact_of_the_same_row_resolves_to_the_same_identity():
    """Same row, mother-side fact: the resolved-id pair IS complete here
    (the co-parent resolved), and the statement pair is identical -- both
    facts must resolve to one child node."""
    graph = PersonGraph()
    father, other_mother, child = _default_child_with_father_and_other_mother(graph)
    mother = _person(graph, MOTHER)

    father_suffix = _resolve(
        graph, father.id,
        parent_pair_ids=(father.id,),
        parent_pair_statements=ROW_STATEMENTS,
    )
    assert father_suffix is not None
    split = _mint_split(
        graph, father_suffix, "1880", ((father, FATHER_STATEMENT),),
    )

    mother_suffix = _resolve(
        graph, mother.id,
        parent_pair_ids=(father.id, mother.id),
        parent_pair_statements=ROW_STATEMENTS,
    )
    assert mother_suffix is not None
    rejoined = graph.get_or_create_person(
        *CHILD, VARIANTS, DEPTH, identity_suffix=mother_suffix,
    )
    assert rejoined.id == split.id, (
        "the father-side and mother-side facts of one register row must "
        "resolve to the SAME child identity"
    )

    _link(graph, mother, rejoined, MOTHER_STATEMENT)
    assert set(graph.parents_of(split.id)) == {father.id, mother.id}, (
        "both parents of the row must share a single child node"
    )
    assert set(graph.parents_of(child.id)) == {father.id, other_mother.id}
    assert len([
        person for person in graph.people()
        if (person.primary_given, person.primary_surname) == CHILD
    ]) == 2


# --------------------------------------------------------------------------
# (c) equal statement pair still merges
# --------------------------------------------------------------------------

def test_complete_statement_pair_equal_to_recorded_statements_still_merges():
    """The row states exactly the couple already recorded: nothing new is
    stated, so no identity is minted -- even though this fact's resolved-id
    pair is incomplete."""
    graph = PersonGraph()
    father = _person(graph, FATHER)
    mother = _person(graph, MOTHER)
    child = _recorded_child(graph, "1880", (
        (father, FATHER_STATEMENT),
        (mother, MOTHER_STATEMENT),
    ))

    suffix = _resolve(
        graph, father.id,
        parent_pair_ids=(father.id,),
        parent_pair_statements=ROW_STATEMENTS,
    )

    assert suffix is None
    assert graph.get_or_create_person(
        *CHILD, VARIANTS, DEPTH, identity_suffix=None,
    ).id == child.id


# --------------------------------------------------------------------------
# (d) a complete stated pair completes a partly recorded child
# --------------------------------------------------------------------------

def test_complete_statement_pair_on_a_partly_recorded_child_still_merges():
    """The child records only the father; the row states {father, mother}.
    That is one family being completed, not contradicted -- the gate only
    fires against a COMPLETE recorded parent set, so neither side may mint
    a duplicate node."""
    graph = PersonGraph()
    father = _person(graph, FATHER)
    mother = _person(graph, MOTHER)
    child = _recorded_child(graph, "1880", ((father, FATHER_STATEMENT),))

    for parent_id in (father.id, mother.id):
        suffix = _resolve(
            graph, parent_id,
            parent_pair_ids=(father.id, mother.id),
            parent_pair_statements=ROW_STATEMENTS,
        )
        assert suffix is None, (
            "a complete stated pair on a child holding fewer than two "
            "recorded parents must merge, never duplicate"
        )

    assert graph.get_or_create_person(
        *CHILD, VARIANTS, DEPTH, identity_suffix=None,
    ).id == child.id
    assert len(graph.people()) == 3  # father, mother, child


# --------------------------------------------------------------------------
# (e) absent and one-statement pairs keep the historic gate
# --------------------------------------------------------------------------

def test_absent_pair_keeps_the_single_parent_gate():
    graph = PersonGraph()
    father, _other_mother, child = _default_child_with_father_and_other_mother(graph)

    suffix = _resolve(graph, father.id)

    assert suffix is None
    assert graph.get_or_create_person(
        *CHILD, VARIANTS, DEPTH, identity_suffix=None,
    ).id == child.id


def test_one_statement_pair_keeps_the_single_parent_gate():
    """A single matchable parent statement is not a pair (absence of
    evidence, INV-02): with an incomplete id pair the historic single-parent
    gate decides, and the already-recorded father merges."""
    graph = PersonGraph()
    father, _other_mother, child = _default_child_with_father_and_other_mother(graph)

    suffix = _resolve(
        graph, father.id,
        parent_pair_ids=(father.id,),
        parent_pair_statements=(MOTHER_STATEMENT,),
    )

    assert suffix is None
    assert graph.get_or_create_person(
        *CHILD, VARIANTS, DEPTH, identity_suffix=None,
    ).id == child.id


# --------------------------------------------------------------------------
# (f) the guard-off rollback keeps the pre-M068 node-id gate
# --------------------------------------------------------------------------

def test_guard_off_does_not_split_on_a_statement_only_difference():
    graph = PersonGraph(parent_statement_identity_guard=False)
    father, _other_mother, child = _default_child_with_father_and_other_mother(graph)

    suffix = _resolve(
        graph, father.id,
        parent_pair_ids=(father.id,),
        parent_pair_statements=ROW_STATEMENTS,
    )

    assert suffix is None
    assert graph.get_or_create_person(
        *CHILD, VARIANTS, DEPTH, identity_suffix=None,
    ).id == child.id
