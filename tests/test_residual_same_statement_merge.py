"""M068/S03: the residual same-statement duplicate merge and the fused-spouse
marker refusal.

``_duplicate_merge_allowed`` compares a same-named pair's parent sets by
resolved NODE id. Two children whose family rows state exactly the same two
parents, but whose parent names resolved to duplicate nodes, therefore look
like "different parents" and stay split forever -- the residual duplicates
S02's mint guard now prevents but which already exist in a corpus.

This pins the shipped contract over the real ``PersonGraph``:

1. equal complete parent statements + different parent node ids collapse as
   ``reason=duplicate-identity``;
2. ``residual_same_statement_merge=False`` restores the pre-S03 refusal
   exactly (the same pair stays split);
3. an incomplete statement side (a statement-less edge -> None) stays split,
   because absence of evidence must never become a merge;
4. a fused-spouse pair stays split even with the flag on -- the marker guard
   outranks the relaxation and is unconditional;
5. a concurrent-union pair stays split with the flag on;
6. a subset difference (not equal statements) still obeys the pre-S03
   node-id subset rule.

INV-05: every name and value here is from the committed synthetic pool
(Mustermann / Tannberg / Rehberg / Alt Arcis / Dornbrunn / Vennhorst / Zimmer /
Kienholz / Quellmoor / Heidegrund).
"""

from __future__ import annotations

import logging

from odessa_tool.graph import (
    MAX_PARENTS_PER_CHILD,
    PersonGraph,
    Relationship,
    build_parent_statement,
)
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_residual_same_statement_merge")
_URL = "https://example.invalid/synthetic-residual-same-statement.txt"

GIVEN, SURNAME = "Emil", "Mustermann"
PLACE = "Alt Arcis"

FATHER = ("Bernhard", "Tannberg")
MOTHER = ("Rosina", "Rehberg")

FATHER_STATEMENT = build_parent_statement(*FATHER, "1850", PLACE, VARIANTS)
MOTHER_STATEMENT = build_parent_statement(*MOTHER, "1852", PLACE, VARIANTS)
assert FATHER_STATEMENT is not None
assert MOTHER_STATEMENT is not None


def _evidence() -> Evidence:
    return Evidence(
        document_url=_URL,
        search_name="",
        category="",
        snippet_text="synthetic row",
        pattern_name="synthetic",
    )


def _person(graph: PersonGraph, given: str, surname: str, *, suffix=None, **attrs):
    person = graph.get_or_create_person(
        given, surname, VARIANTS, 0, identity_suffix=suffix,
    )
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _link(graph: PersonGraph, parent_id: str, child_id: str, *, statement=None,
          rel_type: str = "parent-child") -> None:
    graph.add_relationship(Relationship(
        type=rel_type,
        person_a=parent_id,
        person_b=child_id,
        confidence=0.9,
        evidence=_evidence(),
        parent_statement=statement,
    ))


def _merges(changes) -> list:
    return [
        change for change in changes
        if change.action == "merge-identity" and change.reason == "duplicate-identity"
    ]


def _survivors(graph: PersonGraph, given: str, surname: str) -> list:
    return [
        person for person in graph.people()
        if person.primary_given == given and person.primary_surname == surname
    ]


def _keeper_and_duplicate(*, duplicate_statements=True, with_keeper_family=True):
    """The measured residual shape: one child node with its own family, beside
    a restatement node that carries the SAME stated parent pair resolved to
    DUPLICATE parent nodes, so the two parent-id sets disagree."""
    graph = PersonGraph()
    father = _person(graph, *FATHER)
    mother = _person(graph, *MOTHER)
    father_dup = _person(graph, *FATHER, suffix="1850")
    mother_dup = _person(graph, *MOTHER, suffix="1852")

    keeper = _person(
        graph, GIVEN, SURNAME, birth_year="1880", birth_place=PLACE,
    )
    _link(graph, father.id, keeper.id, statement=FATHER_STATEMENT)
    _link(graph, mother.id, keeper.id, statement=MOTHER_STATEMENT)
    if with_keeper_family:
        wife = _person(graph, "Katharina", "Heidegrund", birth_year="1884")
        _link(graph, keeper.id, wife.id, rel_type="spouse")
        for given, year in (("Marta", "1903"), ("Christiana", "1905")):
            child = _person(graph, given, SURNAME, suffix=year, birth_year=year)
            _link(graph, keeper.id, child.id)

    duplicate = _person(
        graph, GIVEN, SURNAME, suffix="dup",
        birth_year="1880", birth_place=PLACE,
    )
    duplicate_pair = (
        (father_dup.id, FATHER_STATEMENT),
        (mother_dup.id, MOTHER_STATEMENT if duplicate_statements else None),
    )
    for parent_id, statement in duplicate_pair:
        _link(graph, parent_id, duplicate.id, statement=statement)
    return graph, keeper, duplicate


# ---------------------------------------------------------------------------
# 1. Equal complete statements + different parent node ids -> merge
# ---------------------------------------------------------------------------

def test_equal_statements_with_duplicate_parent_nodes_merge():
    graph, keeper, duplicate = _keeper_and_duplicate()

    # The parent-id sets differ; the statements do not.
    assert set(graph.parents_of(keeper.id)) != set(graph.parents_of(duplicate.id))
    assert graph._recorded_parent_statements_agree(keeper.id, duplicate.id) is True
    assert len(graph._recorded_parent_statements(keeper.id)) >= MAX_PARENTS_PER_CHILD
    assert graph._duplicate_merge_allowed(
        keeper.id, duplicate.id, [keeper.id, duplicate.id],
    ) is True

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    merges = _merges(changes)
    assert len(merges) == 1, [change.action for change in changes]
    assert merges[0].person_id == keeper.id
    assert merges[0].related_ids == (duplicate.id,)
    survivors = _survivors(graph, GIVEN, SURNAME)
    assert len(survivors) == 1, [person.display_name() for person in survivors]
    assert survivors[0].id == keeper.id
    # The survivor keeps the family the restatement never had.
    assert graph.children_of(keeper.id)
    assert graph.spouses_of(keeper.id)


def test_merge_ledger_line_is_name_free(caplog):
    graph, keeper, duplicate = _keeper_and_duplicate()

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph.reconcile_family_consistency(VARIANTS, _LOG)

    lines = [
        record.getMessage() for record in caplog.records
        if "action=merge-identity" in record.getMessage()
        and "reason=duplicate-identity" in record.getMessage()
    ]
    assert len(lines) == 1, lines
    line = lines[0]
    assert f"person={keeper.id}" in line
    assert f"related={duplicate.id}" in line
    for forbidden in (GIVEN, SURNAME, PLACE, "example.invalid", "Tannberg"):
        assert forbidden not in line, line


# ---------------------------------------------------------------------------
# 2. The field rollback restores the pre-S03 refusal exactly
# ---------------------------------------------------------------------------

def test_flag_off_restores_the_node_id_refusal():
    graph, keeper, duplicate = _keeper_and_duplicate()

    assert graph._duplicate_merge_allowed(
        keeper.id, duplicate.id, [keeper.id, duplicate.id],
        residual_same_statement_merge=False,
    ) is False

    changes = graph.reconcile_family_consistency(
        VARIANTS, _LOG, residual_same_statement_merge=False,
    )

    assert _merges(changes) == []
    assert {person.id for person in _survivors(graph, GIVEN, SURNAME)} == {
        keeper.id, duplicate.id,
    }


# ---------------------------------------------------------------------------
# 3. A statement-less edge: the legacy refusal, the evidence route's merge
# ---------------------------------------------------------------------------

def test_statement_less_edge_merges_by_parent_name_but_the_rollback_refuses():
    """M077: the same-content evidence compares parent NAME keys, so a
    parent edge that lost its row statement is missing statement detail, not
    a different parent. The legacy predicate (and its field rollback) still
    refuses the pair -- that contract stays pinned -- while the default
    evidence route collapses it."""
    graph, keeper, duplicate = _keeper_and_duplicate(duplicate_statements=False)

    assert graph._recorded_parent_statements(duplicate.id) is None
    assert graph._recorded_parent_statements_agree(keeper.id, duplicate.id) is False
    assert graph._duplicate_merge_allowed(
        keeper.id, duplicate.id, [keeper.id, duplicate.id],
        variant_table=VARIANTS, same_content_duplicate_merge=False,
    ) is False
    assert graph._duplicate_merge_allowed(
        keeper.id, duplicate.id, [keeper.id, duplicate.id],
        variant_table=VARIANTS,
    ) is True

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert len(_merges(changes)) == 1
    assert len(_survivors(graph, GIVEN, SURNAME)) == 1


# ---------------------------------------------------------------------------
# 4. The fused-spouse marker refusal is unconditional
# ---------------------------------------------------------------------------

def _fused_spouse_pair():
    graph = PersonGraph()
    keeper = _person(graph, "Karl", "Dornbrunn", birth_year="1850")
    duplicate = _person(graph, "Karl", "Dornbrunn", suffix="gen", birth_year="1850")
    older = _person(graph, "Katharina", "Vennhorst", birth_year="1854")
    younger = _person(graph, "Katharina", "Zimmer", birth_year="1878")
    _link(graph, keeper.id, older.id, rel_type="spouse")
    _link(graph, duplicate.id, younger.id, rel_type="spouse")
    return graph, keeper, duplicate, older, younger


def test_fused_spouse_copies_stay_split_with_the_flag_on():
    graph, keeper, duplicate, older, younger = _fused_spouse_pair()

    assert graph._holds_fused_spouse_evidence(keeper.id, duplicate.id) is True
    assert graph._duplicate_merge_allowed(
        keeper.id, duplicate.id, [keeper.id, duplicate.id],
    ) is False

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _merges(changes) == []
    assert {person.id for person in _survivors(graph, "Karl", "Dornbrunn")} == {
        keeper.id, duplicate.id,
    }
    # Each identity keeps its own generation's union.
    assert graph.spouses_of(keeper.id) == [older.id]
    assert graph.spouses_of(duplicate.id) == [younger.id]


def test_fused_spouse_guard_needs_both_years_stated():
    """A spouse with no stated year conflicts with nothing: the ordinary
    remarriage shape is never refused by the marker guard."""
    graph = PersonGraph()
    keeper = _person(graph, "Karl", "Dornbrunn", birth_year="1850")
    duplicate = _person(graph, "Karl", "Dornbrunn", suffix="gen", birth_year="1850")
    older = _person(graph, "Katharina", "Vennhorst", birth_year="1854")
    younger = _person(graph, "Katharina", "Zimmer")
    _link(graph, keeper.id, older.id, rel_type="spouse")
    _link(graph, duplicate.id, younger.id, rel_type="spouse")

    assert graph._holds_fused_spouse_evidence(keeper.id, duplicate.id) is False


# ---------------------------------------------------------------------------
# 5. The concurrent-union marker refusal survives the relaxation
# ---------------------------------------------------------------------------

def _concurrent_union_pair():
    graph = PersonGraph()
    keeper = _person(graph, "Ludwig", "Kienholz", sex="M")
    duplicate = _person(graph, "Ludwig", "Kienholz", suffix="union", sex="M")
    juliana = _person(graph, "Anna", "Kienholz", sex="F")
    dorothea = _person(graph, "Christine", "Quellmoor", sex="F")
    _link(graph, keeper.id, juliana.id, rel_type="spouse")
    _link(graph, duplicate.id, dorothea.id, rel_type="spouse")
    for index, year in enumerate(("1877", "1881", "1885")):
        child = _person(graph, f"Gottlieb{index}", "Kienholz", birth_year=year)
        _link(graph, keeper.id, child.id)
        _link(graph, juliana.id, child.id)
    for index, year in enumerate(("1879", "1883", "1887")):
        child = _person(graph, f"Euphrosina{index}", "Kienholz", birth_year=year)
        _link(graph, duplicate.id, child.id)
        _link(graph, dorothea.id, child.id)
    return graph, keeper, duplicate


def test_concurrent_union_pair_stays_split_with_the_flag_on():
    graph, keeper, duplicate = _concurrent_union_pair()

    assert graph._holds_concurrent_union_evidence(keeper.id, duplicate.id) is True
    assert graph._duplicate_merge_allowed(
        keeper.id, duplicate.id, [keeper.id, duplicate.id],
    ) is False

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _merges(changes) == []
    assert {person.id for person in _survivors(graph, "Ludwig", "Kienholz")} == {
        keeper.id, duplicate.id,
    }


# ---------------------------------------------------------------------------
# 6. A subset difference is not an equal statement: the pre-S03 rule stands
# ---------------------------------------------------------------------------

def test_subset_parent_difference_still_obeys_the_node_id_rule():
    graph = PersonGraph()
    father = _person(graph, *FATHER)
    mother = _person(graph, *MOTHER)

    keeper = _person(graph, GIVEN, SURNAME, birth_year="1880", birth_place=PLACE)
    _link(graph, father.id, keeper.id, statement=FATHER_STATEMENT)
    _link(graph, mother.id, keeper.id, statement=MOTHER_STATEMENT)
    wife = _person(graph, "Katharina", "Heidegrund", birth_year="1884")
    _link(graph, keeper.id, wife.id, rel_type="spouse")

    duplicate = _person(
        graph, GIVEN, SURNAME, suffix="half",
        birth_year="1880", birth_place=PLACE,
    )
    # Only the father side resolved for this row: a strict subset, and its
    # single statement can never satisfy the completeness bar.
    _link(graph, father.id, duplicate.id, statement=FATHER_STATEMENT)
    child = _person(graph, "Marta", "Mustermann", suffix="1903", birth_year="1903")
    _link(graph, duplicate.id, child.id)

    assert set(graph.parents_of(duplicate.id)) < set(graph.parents_of(keeper.id))
    assert graph._recorded_parent_statements_agree(keeper.id, duplicate.id) is False
    # Both sides are data-bearing and the subset rule requires one hollow
    # side, so the pre-S03 refusal stands untouched by the S03 flag.
    assert graph._duplicate_merge_allowed(
        keeper.id, duplicate.id, [keeper.id, duplicate.id],
    ) is False
    assert _merges(graph.reconcile_family_consistency(VARIANTS, _LOG)) == []
    assert {person.id for person in _survivors(graph, GIVEN, SURNAME)} == {
        keeper.id, duplicate.id,
    }
