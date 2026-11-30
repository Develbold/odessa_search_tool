"""Battery for the M076/S02 shifted-parent-cell re-attribution.

``docs/open_tasks.md`` section 87 records the "cell-shift" half of the
parent-cell residual: one person's records put a parent name in the wrong
cell -- the mother's name in the father cell, or the father's in the mother
cell.  A parent cell's role is the sex its labelled column states (``M`` from
a Father column / ``husband:`` / ``father:`` row, ``F`` from a Mother column /
``wife:`` / ``mother:`` row; sex is never guessed from the name -- D-14), and
sex is a statement-backed field, so a shifted cell leaves the parent node
holding **both** values while only the merge winner -- whichever document
arrived first -- decides the exported HUSB/WIFE slot.

``PersonGraph.reconcile_family_consistency`` now runs sub-pass 5c
(``reattribute_shifted_parent_cells``, rolled back field-side by
``--no-parent-cell-reattribution``).  This module pins the contract through
the shipped public surface -- ``get_or_create_person`` /
``merge_person_attrs`` / ``add_relationship`` then
``reconcile_family_consistency`` -- the same surface the crawl writes
through:

* the shifted name is re-attributed to its correct cell (the slice demo: a
  node whose father column names the mother exports her in the mother slot,
  and the father in the father slot);
* the move is gated on the source's own testimony -- only a document that
  states the complete, complementary parent pair corroborates a cell, while
  a document naming only the one cell (the shifted row) corroborates
  nothing;
* an ambiguous or unstated shape never moves: both cells corroborated,
  neither corroborated, one document stating both cell roles for the same
  name, a parent with a single stated cell, a child without both recorded
  parents, and a genuinely different parent name all leave every node exactly
  as it was (INV-02: never a guess);
* no edge is added, removed or re-pointed and no person is dropped -- only
  the recorded cell role (the sex winner) changes, with its statement store
  keeping both claims;
* the one-line ``[family-consistency]`` ledger entry names ids and years
  only, and the pass is idempotent;
* the field rollback leaves the wrong cell exactly as the crawl recorded it.

The before/after census over the real corpus is an operator measurement and
is not reproducible here, so this battery builds the shape directly at graph
level rather than re-deriving it from a crawl.

INV-05: every person, surname and place here is synthetic.  The surnames are
committed ``scripts/scan_personal_data.py`` ``SYNTHETIC_POOL`` entries
(``dornbrunn``, ``winteraue``, ``kienholz``) and the given names are pooled
too.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_parent_cell_shift")

# Synthetic pool names only (INV-05).
SUBJECT = ("Wilhelm", "Dornbrunn")
WIFE = ("Katharina", "Kienholz")
MOTHER = ("Elisabeth", "Winteraue")
FATHER = ("Johann", "Winteraue")

#: The document that states the SHIFTED cell (one cell only) and the document
#: that states the complete, complementary parent pair.
_SHIFT_DOC = "https://example.invalid/parent_cell_shift_shifted.txt"
_PAIR_DOC = "https://example.invalid/parent_cell_shift_pair.txt"

_REATTRIBUTED_NOTE_FRAGMENT = "re-attributed from another document"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _evidence(url: str) -> Evidence:
    return Evidence(
        document_url=url,
        search_name="",
        category="",
        snippet_text="fixture",
        pattern_name="synthetic",
    )


def _person(graph: PersonGraph, name: tuple[str, str], birth_year: str | None = None):
    given, surname = name
    person = graph.get_or_create_person(given, surname, VARIANTS, 1)
    if birth_year:
        graph.merge_person_attrs(person.id, birth_year=birth_year)
    return person


def _state_cell(graph: PersonGraph, person, sex: str, url: str) -> None:
    """Record one labelled CELL role for ``person`` as that document states
    it -- exactly what a ``father:`` / ``mother:`` row or a register column
    does through the crawl (sex is a statement-backed field, so the claim and
    its document survive even when a later claim wins the merge)."""
    graph.merge_person_attrs(
        person.id,
        sex=sex,
        fact_sources={"sex": FactSource(url, "fixture row", note="")},
    )


def _link_parent(graph: PersonGraph, parent, child, url: str = _PAIR_DOC) -> None:
    graph.add_relationship(Relationship(
        type="parent-child",
        person_a=parent.id,
        person_b=child.id,
        confidence=0.9,
        evidence=_evidence(url),
    ))


def _marry(graph: PersonGraph, first, second) -> None:
    graph.add_relationship(Relationship(
        type="spouse",
        person_a=first.id,
        person_b=second.id,
        confidence=0.9,
        evidence=_evidence(_PAIR_DOC),
    ))


def _family_slots(graph: PersonGraph, child_id: str) -> tuple[str | None, str | None]:
    """The child's exported ``(father, mother)`` person ids -- the HUSB/WIFE
    slots ``families()`` derives from the parents' recorded sex, which is
    what the CSV's father/mother columns and GEDCOM's HUSB/WIFE print."""
    for family in graph.families(min_confidence=0.0):
        if child_id in family.child_ids:
            return family.husb_id, family.wife_id
    raise AssertionError(f"no family group for child {child_id}")


def _build(graph: PersonGraph, *, shift_sex: str, pair_sex: str):
    """One child with a complete pair recorded, where the shifted document
    labels ONE parent name with the wrong cell role.

    ``shift_sex`` is the role the shifted document states for the first
    parent; ``pair_sex`` the role the complete-pair document states for it.
    """
    child = _person(graph, SUBJECT, "1867")
    wife = _person(graph, WIFE, "1870")
    shifted_parent = _person(graph, MOTHER, "1842")
    co_parent = _person(graph, FATHER, "1840")
    _marry(graph, child, wife)
    # The shifted document names only the one cell (that is what makes it a
    # shifted row), and the complete-pair document states the pair.
    _state_cell(graph, shifted_parent, shift_sex, _SHIFT_DOC)
    _state_cell(graph, shifted_parent, pair_sex, _PAIR_DOC)
    _state_cell(graph, co_parent, "F" if pair_sex == "M" else "M", _PAIR_DOC)
    _link_parent(graph, shifted_parent, child)
    _link_parent(graph, co_parent, child, _SHIFT_DOC if shift_sex else _PAIR_DOC)
    return {
        "child": child,
        "wife": wife,
        "shifted_parent": shifted_parent,
        "co_parent": co_parent,
    }


def _reattribution_changes(changes) -> list:
    return [change for change in changes if change.action == "reattribute-parent"]


# ---------------------------------------------------------------------------
# The slice demo: a shifted name moves to its correct cell
# ---------------------------------------------------------------------------


def test_mother_in_father_cell_is_re_attributed_to_the_mother_cell():
    """The demo: the father column names the mother, so she exports as the
    mother and the record's real father takes the father slot."""
    graph = PersonGraph()
    nodes = _build(graph, shift_sex="M", pair_sex="F")

    graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert nodes["shifted_parent"].sex == "F"
    husb_id, wife_id = _family_slots(graph, nodes["child"].id)
    assert wife_id == nodes["shifted_parent"].id, "the mother must sit in the wife slot"
    assert husb_id == nodes["co_parent"].id, "the father must sit in the husband slot"


def test_father_in_mother_cell_is_re_attributed_to_the_father_cell():
    """The mirror shape: the mother column names the father."""
    graph = PersonGraph()
    nodes = _build(graph, shift_sex="F", pair_sex="M")

    graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert nodes["shifted_parent"].sex == "M"
    husb_id, wife_id = _family_slots(graph, nodes["child"].id)
    assert husb_id == nodes["shifted_parent"].id
    assert wife_id == nodes["co_parent"].id


def test_re_attribution_records_one_name_free_change_with_a_review_note():
    """One ledger row, ids and years only, and one INV-03 note on the
    corrected person -- both statements stay in the store."""
    graph = PersonGraph()
    nodes = _build(graph, shift_sex="M", pair_sex="F")

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    reattributed = _reattribution_changes(changes)
    assert len(reattributed) == 1
    change = reattributed[0]
    assert change.reason == "shifted-parent-cell"
    assert change.person_id == nodes["shifted_parent"].id
    assert change.related_ids[0] == nodes["child"].id
    # Name-free: the ledger payload carries ids and stated years only.
    assert not any(
        token in change.reason for token in ("Elisabeth", "Johann", "Winteraue")
    )
    assert any(
        _REATTRIBUTED_NOTE_FRAGMENT in note
        for note in nodes["shifted_parent"].notes
    )
    # Nothing is lost: both cell claims stay in the statement store.
    stated = sorted(
        statement.value
        for statement in nodes["shifted_parent"].statements_for("sex")
    )
    assert stated == ["F", "M"]


def test_re_attribution_adds_no_edge_and_drops_no_person():
    """The repair changes a cell role only: the parent set and the person
    count are exactly what the sources resolved."""
    graph = PersonGraph()
    nodes = _build(graph, shift_sex="M", pair_sex="F")
    people_before = {person.id for person in graph.people()}
    parents_before = set(graph.parents_of(nodes["child"].id))
    edges_before = len(list(graph.relationships()))

    graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert {person.id for person in graph.people()} == people_before
    assert set(graph.parents_of(nodes["child"].id)) == parents_before
    assert len(list(graph.relationships())) == edges_before


def test_re_attribution_is_idempotent():
    """A second reconcile finds the corroborated value already winning."""
    graph = PersonGraph()
    nodes = _build(graph, shift_sex="M", pair_sex="F")
    graph.reconcile_family_consistency(VARIANTS, _LOG)

    second = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _reattribution_changes(second) == []
    husb_id, wife_id = _family_slots(graph, nodes["child"].id)
    assert (husb_id, wife_id) == (nodes["co_parent"].id, nodes["shifted_parent"].id)


# ---------------------------------------------------------------------------
# Negative surface: nothing is guessed, nothing genuinely different moves
# ---------------------------------------------------------------------------


def test_genuinely_different_parent_name_never_moves():
    """A parent name the record never pairs complementarily stays put.

    The child's parents are recorded as a same-sex pair by the only document
    that states both (two ``father:`` cells), so no complete complementary
    couple exists and the shifted-looking name is not re-attributed.
    """
    graph = PersonGraph()
    child = _person(graph, SUBJECT, "1867")
    wife = _person(graph, WIFE, "1870")
    first = _person(graph, MOTHER, "1842")
    second = _person(graph, FATHER, "1840")
    _marry(graph, child, wife)
    _state_cell(graph, first, "M", _SHIFT_DOC)
    _state_cell(graph, second, "M", _PAIR_DOC)
    _link_parent(graph, first, child)
    _link_parent(graph, second, child)

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _reattribution_changes(changes) == []
    assert first.sex == "M"


def test_two_records_stating_opposite_complete_pairs_are_left_ambiguous():
    """Both cell roles corroborated: the records disagree about the couple,
    so there is no source testimony to re-attribute from."""
    graph = PersonGraph()
    child = _person(graph, SUBJECT, "1867")
    wife = _person(graph, WIFE, "1870")
    first = _person(graph, MOTHER, "1842")
    second = _person(graph, FATHER, "1840")
    _marry(graph, child, wife)
    # Document one states (first=M, second=F); document two states the
    # opposite complete pair.
    _state_cell(graph, first, "M", _SHIFT_DOC)
    _state_cell(graph, second, "F", _SHIFT_DOC)
    _state_cell(graph, first, "F", _PAIR_DOC)
    _state_cell(graph, second, "M", _PAIR_DOC)
    _link_parent(graph, first, child)
    _link_parent(graph, second, child)

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _reattribution_changes(changes) == []
    assert first.sex == "M"


def test_one_document_stating_both_cell_roles_corroborates_neither():
    """A document naming the same parent name in both cells cannot say which
    cell is right, so it is not evidence for either."""
    graph = PersonGraph()
    child = _person(graph, SUBJECT, "1867")
    wife = _person(graph, WIFE, "1870")
    first = _person(graph, MOTHER, "1842")
    second = _person(graph, FATHER, "1840")
    _marry(graph, child, wife)
    _state_cell(graph, first, "M", _SHIFT_DOC)
    _state_cell(graph, first, "F", _SHIFT_DOC)
    _state_cell(graph, second, "M", _SHIFT_DOC)
    _link_parent(graph, first, child)
    _link_parent(graph, second, child)

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _reattribution_changes(changes) == []
    assert first.sex == "M"


def test_parent_with_a_single_stated_cell_is_not_a_shift():
    """One stated cell role is not a contradiction: there is nothing to
    re-attribute."""
    graph = PersonGraph()
    child = _person(graph, SUBJECT, "1867")
    wife = _person(graph, WIFE, "1870")
    first = _person(graph, MOTHER, "1842")
    second = _person(graph, FATHER, "1840")
    _marry(graph, child, wife)
    _state_cell(graph, first, "M", _SHIFT_DOC)
    _state_cell(graph, second, "M", _PAIR_DOC)
    _link_parent(graph, first, child)
    _link_parent(graph, second, child)

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _reattribution_changes(changes) == []
    assert first.sex == "M"


def test_child_with_only_one_recorded_parent_is_not_a_shift():
    """A one-parent family has no opposite cell to be consistent with -- that
    shape belongs to the missing-parent pass (sub-pass 5b)."""
    graph = PersonGraph()
    child = _person(graph, SUBJECT, "1867")
    wife = _person(graph, WIFE, "1870")
    parent = _person(graph, MOTHER, "1842")
    _marry(graph, child, wife)
    _state_cell(graph, parent, "M", _SHIFT_DOC)
    _state_cell(graph, parent, "F", _PAIR_DOC)
    _link_parent(graph, parent, child)

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _reattribution_changes(changes) == []
    assert parent.sex == "M"


def test_unsexed_co_parent_corroborates_nothing():
    """A co-parent with no stated cell role cannot make the pair complete, so
    the shifted reading is left alone rather than guessed."""
    graph = PersonGraph()
    child = _person(graph, SUBJECT, "1867")
    wife = _person(graph, WIFE, "1870")
    first = _person(graph, MOTHER, "1842")
    second = _person(graph, FATHER, "1840")
    _marry(graph, child, wife)
    _state_cell(graph, first, "M", _SHIFT_DOC)
    _state_cell(graph, first, "F", _PAIR_DOC)
    _link_parent(graph, first, child)
    _link_parent(graph, second, child)

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _reattribution_changes(changes) == []
    assert first.sex == "M"


def test_rollback_switch_keeps_the_wrong_cell():
    """``--no-parent-cell-reattribution`` restores the pre-S02 slotting."""
    graph = PersonGraph()
    nodes = _build(graph, shift_sex="M", pair_sex="F")

    changes = graph.reconcile_family_consistency(
        VARIANTS, _LOG, reattribute_shifted_parent_cells=False,
    )

    assert _reattribution_changes(changes) == []
    assert nodes["shifted_parent"].sex == "M"
    husb_id, _wife_id = _family_slots(graph, nodes["child"].id)
    assert husb_id == nodes["shifted_parent"].id


@pytest.mark.parametrize(
    ("shift_sex", "pair_sex", "expected_sex"),
    [("M", "F", "F"), ("F", "M", "M")],
)
def test_both_shift_directions_resolve_with_the_corroborated_cell(
    shift_sex: str, pair_sex: str, expected_sex: str,
):
    """The two measured directions, parametrized so neither can silently
    become a no-op."""
    graph = PersonGraph()
    nodes = _build(graph, shift_sex=shift_sex, pair_sex=pair_sex)

    graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert nodes["shifted_parent"].sex == expected_sex
