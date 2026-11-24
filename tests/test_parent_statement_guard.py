"""Pins for the M068/S02 statement equality guard at the mint seam (D215).

``resolve_child_identity_suffix_for_parent_conflict`` used to compare the
fact's parent pair to the recorded parents as NODE ID sets, so a repeat
mention whose pair differed only by *which duplicate node* resolved minted
a second identity even though the row stated exactly what was already
recorded (the Alide failure: three re-reads resolved one row's parent names
to three different node sets).

The guard compares STATEMENTS instead when both sides are complete: the
canonical (variant-table resolved) parent names plus the birth data the row
itself states for each parent.  The cases below pin the shipped contract:

- a node-only difference (equal statements, different ids) mints nothing and
  logs one name-free ``[parent-statement]`` ledger line;
- a statement difference is a genuinely different parent pair and splits
  under a statement-keyed ``statement-<letters>`` suffix (never a stated
  year: a 3-4 digit run in a suffix is read as a birth year); two
  different same-named couples therefore mint distinct identities (S03);
- an incomplete fact or recorded side falls back to the pre-M068 node-id
  comparison exactly (absence of evidence never becomes a refusal);
- a vital conflict still splits through the untouched conflict branch;
- ``parent_statement_identity_guard=False`` restores the node-id mint;
- the statement-mode rejoin finds an already-minted split whose recorded
  statements (not ids) match the fact's.

INV-05: every name and value is from the committed synthetic pool
(Mustermann / Tannberg / Rehberg / Kessler / Alt Arcis).
"""

from __future__ import annotations

import logging

from odessa_tool.graph import (
    PersonGraph,
    Relationship,
    _extract_year,
    _statement_identity_suffix,
    build_parent_statement,
)
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table, normalize_name

VARIANTS = load_variant_table()
DEPTH = 1

FATHER = ("Bernhard", "Tannberg")
MOTHER = ("Rosina", "Rehberg")
OTHER_MOTHER = ("Magdalene", "Kessler")

FATHER_STATEMENT = build_parent_statement(*FATHER, "1850", "Alt Arcis", VARIANTS)
MOTHER_STATEMENT = build_parent_statement(*MOTHER, "1852", "Alt Arcis", VARIANTS)
OTHER_MOTHER_STATEMENT = build_parent_statement(
    *OTHER_MOTHER, "1854", "Alt Arcis", VARIANTS,
)
assert FATHER_STATEMENT is not None
assert MOTHER_STATEMENT is not None
assert OTHER_MOTHER_STATEMENT is not None

RECORDED_PAIR_STATEMENTS = (FATHER_STATEMENT, MOTHER_STATEMENT)


def _evidence() -> Evidence:
    return Evidence(
        document_url="https://example.invalid/synthetic/document-parent-statement",
        search_name="",
        category="",
        snippet_text="fixture",
        pattern_name="synthetic",
    )


def _person(graph: PersonGraph, given: str, surname: str, suffix: str | None = None):
    return graph.get_or_create_person(
        given, surname, VARIANTS, 0, identity_suffix=suffix,
    )


def _duplicate(graph: PersonGraph, name: tuple[str, str], tag: str):
    """A same-named, different Person node -- what a re-read's identity
    resolution produces when the duplicate parent names split earlier."""
    return _person(graph, *name, suffix=tag)


def _link(graph: PersonGraph, parent, child, statement=None) -> None:
    graph.add_relationship(Relationship(
        type="parent-child",
        person_a=parent.id,
        person_b=child.id,
        confidence=0.9,
        evidence=_evidence(),
        parent_statement=statement,
    ))


def _recorded_child(graph: PersonGraph, parents=()):
    child = graph.get_or_create_person("Emil", "Mustermann", VARIANTS, DEPTH)
    graph.merge_person_attrs(child.id, birth_year="1880", birth_place="Alt Arcis")
    for parent, statement in parents:
        _link(graph, parent, child, statement)
    return child


def _name_keyed_suffix(graph: PersonGraph, people) -> str:
    pair_names = sorted(
        normalize_name(f"{person.primary_given} {person.primary_surname}")
        for person in people
    )
    return "parents-" + "-".join(pair_names)


def _resolve(graph: PersonGraph, parent_id: str, **kwargs):
    return graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", VARIANTS, parent_id,
        kwargs.pop("birth_year", "1880"),
        kwargs.pop("birth_place", "Alt Arcis"),
        **kwargs,
    )


def _parent_statement_lines(caplog) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "odessa_tool.graph"
        and record.getMessage().startswith("[parent-statement]")
    ]


# --------------------------------------------------------------------------
# (a) node-only equal statement -> None with no mint
# --------------------------------------------------------------------------

def test_node_only_difference_refuses_to_mint(caplog):
    """The Alide shape: the row states the same two parents, but each cell
    resolved to a duplicate node.  Nothing new is stated, so nothing is
    minted -- and the ledger line names only ids (INV-05)."""
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph = PersonGraph()
    father = _person(graph, *FATHER)
    mother = _person(graph, *MOTHER)
    father_dup = _duplicate(graph, FATHER, "1850")
    mother_dup = _duplicate(graph, MOTHER, "1852")
    assert father_dup.id != father.id and mother_dup.id != mother.id
    child = _recorded_child(graph, (
        (father, FATHER_STATEMENT), (mother, MOTHER_STATEMENT),
    ))
    assert graph._recorded_parent_statements(child.id) == frozenset(
        RECORDED_PAIR_STATEMENTS
    )

    suffix = _resolve(
        graph, father_dup.id,
        parent_pair_ids=(father_dup.id, mother_dup.id),
        parent_pair_statements=RECORDED_PAIR_STATEMENTS,
    )

    assert suffix is None, "a node-only difference must mint no identity"
    assert graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=suffix,
    ).id == child.id

    lines = _parent_statement_lines(caplog)
    assert lines == [
        "[parent-statement] action=refuse-mint reason=node-only "
        f"person={child.id} parent={father_dup.id}"
    ]
    assert "Tannberg" not in lines[0] and "Bernhard" not in lines[0]
    assert "Mustermann" not in lines[0] and "Emil" not in lines[0]


# --------------------------------------------------------------------------
# (b) statement-differing -> splits with the statement-keyed suffix
# --------------------------------------------------------------------------

def test_statement_differing_pair_splits_with_statement_keyed_suffix():
    graph = PersonGraph()
    father = _person(graph, *FATHER)
    mother = _person(graph, *MOTHER)
    other_mother = _person(graph, *OTHER_MOTHER)
    _recorded_child(graph, ((father, FATHER_STATEMENT), (mother, MOTHER_STATEMENT)))

    suffix = _resolve(
        graph, other_mother.id,
        parent_pair_ids=(father.id, other_mother.id),
        parent_pair_statements=(FATHER_STATEMENT, OTHER_MOTHER_STATEMENT),
    )

    assert isinstance(suffix, str)
    assert suffix.startswith("statement-")
    # The token must never be misread as a birth year: _canonical_identity_suffix
    # reads the first 3-4 digit run as one, so the suffix must carry none.
    assert _extract_year(suffix) is None
    assert not any(char.isdigit() for char in suffix)
    # INV-05: no canonical name or stated year may leak into the token.
    for leaked in ("Tannberg", "Kessler", "Bernhard", "Magdalene"):
        assert leaked.lower() not in suffix
    for leaked_year in ("1850", "1852", "1854"):
        assert leaked_year not in suffix


def test_statement_differing_only_in_stated_parent_birth_splits():
    """The comparison is the whole statement, not just the names: a row
    that states different birth data for the same named parents is a
    different statement about that pair (D214's split kept).  A duplicate
    mother node supplies the third distinct parent the mint gate requires."""
    graph = PersonGraph()
    father = _person(graph, *FATHER)
    mother = _person(graph, *MOTHER)
    mother_dup = _duplicate(graph, MOTHER, "1852")
    _recorded_child(graph, ((father, FATHER_STATEMENT), (mother, MOTHER_STATEMENT)))
    restated_father = build_parent_statement(*FATHER, "1851", "Alt Arcis", VARIANTS)
    assert restated_father is not None

    suffix = _resolve(
        graph, mother_dup.id,
        parent_pair_ids=(father.id, mother_dup.id),
        parent_pair_statements=(restated_father, MOTHER_STATEMENT),
    )

    assert isinstance(suffix, str)
    assert suffix.startswith("statement-")
    assert _extract_year(suffix) is None
    assert "1851" not in suffix
    # Same names as the recorded pair, yet a different statement -- the
    # suffix is keyed on the statement, not the names.
    assert suffix != _name_keyed_suffix(graph, (father, mother_dup))


def test_two_same_named_couples_mint_distinct_suffixes():
    """Roadmap criterion #3 (M068/S03): two genuinely different same-named
    couples -- identical canonical parent names, different stated birth data
    -- must not collide on the split suffix.  Each split rejoins its own
    identity through ``_recorded_parent_statements``."""
    graph = PersonGraph()
    father = _person(graph, *FATHER)
    mother = _person(graph, *MOTHER)
    other_mother = _person(graph, *OTHER_MOTHER)
    _recorded_child(graph, ((father, FATHER_STATEMENT), (mother, MOTHER_STATEMENT)))

    restated_father = build_parent_statement(*FATHER, "1851", "Alt Arcis", VARIANTS)
    restated_other_mother = build_parent_statement(
        *OTHER_MOTHER, "1855", "Alt Arcis", VARIANTS,
    )
    assert restated_father is not None
    assert restated_other_mother is not None

    first = _resolve(
        graph, other_mother.id,
        parent_pair_ids=(father.id, other_mother.id),
        parent_pair_statements=(FATHER_STATEMENT, OTHER_MOTHER_STATEMENT),
    )
    assert first is not None
    assert first.startswith("statement-")
    first_split = graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=first,
    )
    _link(graph, father, first_split, FATHER_STATEMENT)
    _link(graph, other_mother, first_split, OTHER_MOTHER_STATEMENT)

    other_mother_dup = _duplicate(graph, OTHER_MOTHER, "1855")
    second = _resolve(
        graph, other_mother_dup.id,
        parent_pair_ids=(father.id, other_mother_dup.id),
        parent_pair_statements=(restated_father, restated_other_mother),
    )
    assert second is not None
    assert second.startswith("statement-")

    assert second != first, (
        "two different same-named couples must not share one split suffix"
    )
    second_split = graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=second,
    )
    assert second_split.id != first_split.id

    # Each repeated mention rejoins its own identity by its own statements.
    # (The rejoin returns the identity's stored, canonical suffix, so compare
    # the resolved identity rather than the raw string.)
    rejoin_first = _resolve(
        graph, other_mother.id,
        parent_pair_ids=(father.id, other_mother.id),
        parent_pair_statements=(FATHER_STATEMENT, OTHER_MOTHER_STATEMENT),
    )
    rejoin_second = _resolve(
        graph, other_mother_dup.id,
        parent_pair_ids=(father.id, other_mother_dup.id),
        parent_pair_statements=(restated_father, restated_other_mother),
    )
    assert graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=rejoin_first,
    ).id == first_split.id
    assert graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=rejoin_second,
    ).id == second_split.id


def test_statement_mode_rejoin_finds_the_already_minted_split():
    """The rejoin is statement-vs-statement too: a second mention whose
    cells resolved to yet another node set but whose row states the split
    identity's pair rejoins that identity instead of minting a third."""
    graph = PersonGraph()
    father = _person(graph, *FATHER)
    mother = _person(graph, *MOTHER)
    other_mother = _person(graph, *OTHER_MOTHER)
    _recorded_child(graph, ((father, FATHER_STATEMENT), (mother, MOTHER_STATEMENT)))

    first = _resolve(
        graph, other_mother.id,
        parent_pair_ids=(father.id, other_mother.id),
        parent_pair_statements=(FATHER_STATEMENT, OTHER_MOTHER_STATEMENT),
    )
    assert first is not None
    split = graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=first,
    )
    _link(graph, father, split, FATHER_STATEMENT)
    _link(graph, other_mother, split, OTHER_MOTHER_STATEMENT)

    father_dup = _duplicate(graph, FATHER, "1850")
    other_mother_dup = _duplicate(graph, OTHER_MOTHER, "1854")
    second = _resolve(
        graph, other_mother_dup.id,
        parent_pair_ids=(father_dup.id, other_mother_dup.id),
        parent_pair_statements=(FATHER_STATEMENT, OTHER_MOTHER_STATEMENT),
    )

    assert second is not None
    second_node = graph.get_or_create_person(
        "Emil", "Mustermann", VARIANTS, DEPTH, identity_suffix=second,
    )
    assert second_node.id == split.id, (
        "the repeat statement must rejoin the already-minted identity"
    )


def test_statement_identity_suffix_is_deterministic_and_year_free():
    """Boundary: a statement without a birth year sits beside one with a
    year under the SAME canonical name (a real same-named-parent pair), so
    the serializer must sort string parts -- never compare None with an int
    -- and stay deterministic between calls."""
    yearless = build_parent_statement(*FATHER, None, None, VARIANTS)
    assert yearless is not None
    statements = frozenset((FATHER_STATEMENT, yearless))

    first = _statement_identity_suffix(statements)
    second = _statement_identity_suffix(statements)

    assert first == second
    assert first.startswith("statement-")
    assert _extract_year(first) is None
    assert not any(char.isdigit() for char in first)
    assert "tannberg" not in first and "bernhard" not in first


# --------------------------------------------------------------------------
# (c) incomplete side -> exact pre-M068 node-id fallback
# --------------------------------------------------------------------------

def test_incomplete_fact_side_falls_back_to_node_ids_and_mints():
    graph = PersonGraph()
    father = _person(graph, *FATHER)
    mother = _person(graph, *MOTHER)
    other_mother = _person(graph, *OTHER_MOTHER)
    _recorded_child(graph, ((father, FATHER_STATEMENT), (mother, MOTHER_STATEMENT)))

    suffix = _resolve(
        graph, other_mother.id,
        parent_pair_ids=(father.id, other_mother.id),
    )

    assert suffix == _name_keyed_suffix(graph, (father, other_mother))


def test_incomplete_fact_side_with_equal_ids_still_merges():
    graph = PersonGraph()
    father = _person(graph, *FATHER)
    mother = _person(graph, *MOTHER)
    _recorded_child(graph, ((father, FATHER_STATEMENT), (mother, MOTHER_STATEMENT)))

    assert _resolve(
        graph, mother.id, parent_pair_ids=(father.id, mother.id),
    ) is None


def test_recorded_side_without_statements_falls_back_to_node_ids():
    graph = PersonGraph()
    father = _person(graph, *FATHER)
    mother = _person(graph, *MOTHER)
    other_mother = _person(graph, *OTHER_MOTHER)
    child = _recorded_child(graph, ((father, None), (mother, None)))
    assert graph._recorded_parent_statements(child.id) is None

    suffix = _resolve(
        graph, other_mother.id,
        parent_pair_ids=(father.id, other_mother.id),
        parent_pair_statements=(FATHER_STATEMENT, OTHER_MOTHER_STATEMENT),
    )

    assert suffix == _name_keyed_suffix(graph, (father, other_mother))


def test_recorded_side_partially_stated_falls_back_to_node_ids():
    """One statement-less edge is enough to make the recorded side
    unprovable -- the guard must not refuse from the half it can read."""
    graph = PersonGraph()
    father = _person(graph, *FATHER)
    mother = _person(graph, *MOTHER)
    child = _recorded_child(graph, (
        (father, FATHER_STATEMENT), (mother, None),
    ))
    assert graph._recorded_parent_statements(child.id) is None

    assert _resolve(
        graph, mother.id,
        parent_pair_ids=(father.id, mother.id),
        parent_pair_statements=RECORDED_PAIR_STATEMENTS,
    ) is None


# --------------------------------------------------------------------------
# (d) vital conflict still splits
# --------------------------------------------------------------------------

def test_vital_conflict_still_splits_when_statements_agree():
    graph = PersonGraph()
    father = _person(graph, *FATHER)
    mother = _person(graph, *MOTHER)
    other_mother = _person(graph, *OTHER_MOTHER)
    _recorded_child(graph, ((father, FATHER_STATEMENT), (mother, MOTHER_STATEMENT)))

    suffix = _resolve(
        graph, other_mother.id,
        birth_year="1950",
        parent_pair_ids=(father.id, mother.id),
        parent_pair_statements=RECORDED_PAIR_STATEMENTS,
    )

    assert suffix == "1950"


# --------------------------------------------------------------------------
# (e) the graph-side rollback restores the node-id mint
# --------------------------------------------------------------------------

def test_guard_off_restores_the_node_id_mint():
    graph = PersonGraph(parent_statement_identity_guard=False)
    father = _person(graph, *FATHER)
    mother = _person(graph, *MOTHER)
    father_dup = _duplicate(graph, FATHER, "1850")
    mother_dup = _duplicate(graph, MOTHER, "1852")
    _recorded_child(graph, ((father, FATHER_STATEMENT), (mother, MOTHER_STATEMENT)))

    suffix = _resolve(
        graph, father_dup.id,
        parent_pair_ids=(father_dup.id, mother_dup.id),
        parent_pair_statements=RECORDED_PAIR_STATEMENTS,
    )

    assert suffix == _name_keyed_suffix(graph, (father_dup, mother_dup))
