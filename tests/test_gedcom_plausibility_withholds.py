"""Terminal withhold passes that make the GEDCOM export fully plausible.

Two residual defect classes survive the per-document crawl and reach the
export:

* **death-before-birth** -- a person whose stated death year precedes their
  stated birth year (impossible for one life). The identity-resolution
  policy (M047/S03, M070/S02) deliberately keeps this as a note-only
  disagreement when the death row's birth data agrees with the default, so
  the impossible pair survives on one Person node and the exporter emits
  ``BIRT 1877`` + ``DEAT 1867``. The terminal pass in
  ``reconcile_family_consistency`` withholds the death (INV-03 shape: the
  fact is rejected, the person is kept) -- the same policy the
  death-beyond-lifespan shape already applies.

* **self-as-parent** -- a FAM whose parent and child share the same
  ``person_stable_id`` (identical name key and vital content) renders a
  person as their own parent. The dateless same-named child is split onto
  its own node, but the two nodes' content ids stay byte-identical when no
  record states a distinguishing datum. The terminal pass withholds the
  parent-child edge (INV-03 shape: edge rejected, both people kept, note on
  both), mirroring ``_withhold_same_sex_parent_edges``.

These tests build the states directly on a ``PersonGraph`` and assert the
returned ``FamilyConsistencyChange`` records plus the resulting graph. All
names are from the committed synthetic pool (INV-05); no document text or
URL enters a ledger line.
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence, FactSource
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_gedcom_plausibility_withholds")
_URL = "https://example.invalid/synthetic-family.txt"


def _person(graph, given, surname, *, suffix=None, **attrs):
    person = graph.get_or_create_person(
        given, surname, _VARIANTS, 0, identity_suffix=suffix,
    )
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _edge(graph, a_id, b_id, rel_type):
    graph.add_relationship(Relationship(
        type=rel_type,
        person_a=a_id,
        person_b=b_id,
        confidence=1.0,
        evidence=Evidence(
            document_url=_URL,
            search_name="",
            category="",
            snippet_text="synthetic row",
            pattern_name="synthetic",
        ),
    ))


def _has_edge(graph, a_id, b_id, rel_type):
    return any(
        rel.type == rel_type
        and rel.person_a == a_id
        and rel.person_b == b_id
        for rel in graph.relationships()
    )


def _changes(changes, action):
    return [change for change in changes if change.action == action]


# ---------------------------------------------------------------------------
# Death-before-birth is withheld from the person (INV-03)
# ---------------------------------------------------------------------------

def test_death_year_preceding_birth_year_is_withheld():
    graph = PersonGraph()
    person = _person(
        graph, "Christian", "Kienholz",
        birth_year="23 Jul 1877", birth_place="Leipzig",
        death_year="1867", death_place="Leipzig",
        sex="M",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert person.death_year is None
    assert person.death_place is None
    assert any(
        "withheld this person's stated death (1867)" in note
        for note in person.notes
    )
    withheld = _changes(changes, "withhold-death")
    assert len(withheld) == 1
    assert withheld[0].reason == "death-before-birth"
    assert withheld[0].person_id == person.id
    assert withheld[0].death_year == "1867"


def test_death_before_birth_withhold_is_idempotent():
    graph = PersonGraph()
    person = _person(
        graph, "Christian", "Kienholz",
        birth_year="23 Jul 1877", death_year="1867",
    )

    graph.reconcile_family_consistency(_VARIANTS, _LOG)
    changes_again = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert person.death_year is None
    assert _changes(changes_again, "withhold-death") == []


def test_equal_death_and_birth_year_is_not_withheld():
    graph = PersonGraph()
    person = _person(
        graph, "Gottlieb", "Ehrenhold",
        birth_year="1877", death_year="1877", sex="M",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert person.death_year == "1877"
    assert _changes(changes, "withhold-death") == []


def test_death_after_birth_within_lifespan_is_not_withheld():
    graph = PersonGraph()
    person = _person(
        graph, "Gottlieb", "Ehrenhold",
        birth_year="1877", death_year="1945", sex="M",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert person.death_year == "1945"
    assert _changes(changes, "withhold-death") == []


def test_unparseable_death_year_is_not_withheld():
    graph = PersonGraph()
    person = _person(
        graph, "Gottlieb", "Ehrenhold",
        birth_year="1877", death_year="unstated", sex="M",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert person.death_year == "unstated"
    assert _changes(changes, "withhold-death") == []


# ---------------------------------------------------------------------------
# Self-as-parent: a parent-child edge between identical content ids is
# withheld (INV-03)
# ---------------------------------------------------------------------------

def test_same_content_parent_child_edge_is_withheld():
    graph = PersonGraph()
    # A dateless same-named father and child: both sides state only the
    # name, so their content ids are byte-identical.
    father = _person(graph, "Gottlieb", "Quellmoor", sex="M")
    child = _person(graph, "Gottlieb", "Quellmoor", suffix="distinct")

    _edge(graph, father.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not _has_edge(graph, father.id, child.id, "parent-child")
    assert any(
        "cannot be their own parent" in note
        for note in father.notes + child.notes
    )
    withheld = _changes(changes, "withhold-edge")
    assert any(change.reason == "self-as-parent" for change in withheld)


def test_same_content_parent_child_withhold_is_idempotent():
    graph = PersonGraph()
    father = _person(graph, "Gottlieb", "Quellmoor", sex="M")
    child = _person(graph, "Gottlieb", "Quellmoor", suffix="distinct")

    _edge(graph, father.id, child.id, "parent-child")

    graph.reconcile_family_consistency(_VARIANTS, _LOG)
    changes_again = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes_again, "withhold-edge") == []


def test_parent_child_with_distinct_birth_data_keeps_the_edge():
    graph = PersonGraph()
    father = _person(
        graph, "Jakob", "Kienholz",
        birth_year="9 Nov 1841", birth_place="Lichtental", sex="M",
    )
    child = _person(
        graph, "Jakob", "Kienholz", suffix="1867",
        birth_year="20 Apr 1867", birth_place="Lichtental",
    )

    _edge(graph, father.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _has_edge(graph, father.id, child.id, "parent-child")
    assert _changes(changes, "withhold-edge") == []


def test_self_as_parent_withhold_spares_other_children():
    graph = PersonGraph()
    father = _person(graph, "Gottlieb", "Quellmoor", sex="M")
    same_child = _person(graph, "Gottlieb", "Quellmoor", suffix="distinct")
    other_child = _person(
        graph, "Emma", "Quellmoor", birth_year="15 Jan 1904",
    )

    _edge(graph, father.id, same_child.id, "parent-child")
    _edge(graph, father.id, other_child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not _has_edge(graph, father.id, same_child.id, "parent-child")
    assert _has_edge(graph, father.id, other_child.id, "parent-child")
    assert len(_changes(changes, "withhold-edge")) == 1


# ---------------------------------------------------------------------------
# A fused-spouse split inherits the citing statements behind inherited vitals
# ---------------------------------------------------------------------------

def test_fused_spouse_split_keeps_citing_statements_for_inherited_vitals():
    graph = PersonGraph()
    person = _person(graph, "Karl", "Dornbrunn", sex="M")
    graph.merge_person_attrs(
        person.id,
        birth_year="1 Mar 1858", birth_place="Friedenstal",
        death_year="7 Feb 1921", death_place="Friedenstal",
        fact_sources={
            "birth_year": FactSource(_URL, "father: row"),
            "death_year": FactSource(_URL, "death row"),
        },
    )
    wife_a = _person(graph, "Anna", "Quellmoor", birth_year="1860", sex="F")
    wife_b = _person(graph, "Berta", "Quellmoor", birth_year="1900", sex="F")
    _edge(graph, person.id, wife_a.id, "spouse")
    _edge(graph, person.id, wife_b.id, "spouse")

    known_ids = {person.id for person in graph.people()}

    splits = graph.split_fused_spouses(_VARIANTS)

    assert splits == 1
    new_ids = {person.id for person in graph.people()} - known_ids
    assert len(new_ids) == 1
    split_person = graph.get_person(next(iter(new_ids)))
    # The inherited vitals survive the split ...
    assert split_person.birth_year == "1 Mar 1858"
    assert split_person.death_year == "7 Feb 1921"
    # ... and they keep the citing statements of the identity they were
    # copied from, so the export can cite the document that stated them.
    birth_statements = split_person.statements_for("birth_year")
    assert any(statement.document_url == _URL for statement in birth_statements)
    death_statements = split_person.statements_for("death_year")
    assert any(statement.document_url == _URL for statement in death_statements)


# ---------------------------------------------------------------------------
# A marriage whose stated year precedes a spouse's recorded birth year is
# withheld (INV-03) -- the union cannot be that person's
# ---------------------------------------------------------------------------

def test_marriage_year_preceding_spouse_birth_is_withheld():
    graph = PersonGraph()
    husband = _person(
        graph, "Johann", "Kienholz", suffix="1906",
        birth_year="9 Nov 1906", sex="M",
    )
    wife = _person(graph, "Wilhelmine", "Quellmoor", sex="F")

    _edge(graph, husband.id, wife.id, "spouse")
    graph.record_marriage(husband.id, wife.id, "1892", "Leipzig")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert graph.recorded_marriage(husband.id, wife.id) is None
    assert not _has_edge(graph, husband.id, wife.id, "spouse")
    assert any(
        "withheld the recorded marriage (year 1892)" in note
        for note in husband.notes + wife.notes
    )
    withheld = _changes(changes, "withhold-marriage")
    assert len(withheld) == 1
    assert withheld[0].reason == "marriage-before-birth"
    assert withheld[0].person_id == husband.id
    assert wife.id in withheld[0].related_ids


def test_marriage_before_birth_withhold_is_idempotent():
    graph = PersonGraph()
    husband = _person(
        graph, "Johann", "Kienholz", suffix="1906",
        birth_year="9 Nov 1906", sex="M",
    )
    wife = _person(graph, "Wilhelmine", "Quellmoor", sex="F")

    _edge(graph, husband.id, wife.id, "spouse")
    graph.record_marriage(husband.id, wife.id, "1892", "Leipzig")

    graph.reconcile_family_consistency(_VARIANTS, _LOG)
    changes_again = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes_again, "withhold-marriage") == []


def test_marriage_with_plausible_spouse_age_is_kept():
    graph = PersonGraph()
    husband = _person(
        graph, "Johann", "Kienholz", suffix="1906",
        birth_year="9 Nov 1906", sex="M",
    )
    wife = _person(graph, "Wilhelmine", "Quellmoor", sex="F")

    _edge(graph, husband.id, wife.id, "spouse")
    graph.record_marriage(husband.id, wife.id, "1925", "Leipzig")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert graph.recorded_marriage(husband.id, wife.id) == ("1925", "Leipzig")
    assert _has_edge(graph, husband.id, wife.id, "spouse")
    assert _changes(changes, "withhold-marriage") == []


def test_marriage_with_birthless_spouse_is_kept():
    graph = PersonGraph()
    husband = _person(graph, "Johann", "Kienholz", sex="M")
    wife = _person(graph, "Wilhelmine", "Quellmoor", sex="F")

    _edge(graph, husband.id, wife.id, "spouse")
    graph.record_marriage(husband.id, wife.id, "1892", "Leipzig")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert graph.recorded_marriage(husband.id, wife.id) == ("1892", "Leipzig")
    assert _has_edge(graph, husband.id, wife.id, "spouse")
    assert _changes(changes, "withhold-marriage") == []


# ---------------------------------------------------------------------------
# A spouse edge between two people of the same recorded sex is withheld
# (INV-03) -- exporting it would render a same-sex marriage FAM
# ---------------------------------------------------------------------------

def test_same_sex_spouse_edge_is_withheld():
    graph = PersonGraph()
    husband = _person(graph, "Gottlieb", "Quellmoor", sex="M")
    other = _person(graph, "Peter", "Quellmoor", sex="M")

    _edge(graph, husband.id, other.id, "spouse")
    graph.record_marriage(husband.id, other.id, "1892", "Leipzig")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not _has_edge(graph, husband.id, other.id, "spouse")
    assert graph.recorded_marriage(husband.id, other.id) is None
    assert any(
        "same recorded sex" in note
        for note in husband.notes + other.notes
    )
    withheld = _changes(changes, "withhold-edge")
    assert any(change.reason == "same-sex-spouses" for change in withheld)


def test_same_sex_spouse_withhold_is_idempotent():
    graph = PersonGraph()
    husband = _person(graph, "Gottlieb", "Quellmoor", sex="M")
    other = _person(graph, "Peter", "Quellmoor", sex="M")

    _edge(graph, husband.id, other.id, "spouse")

    graph.reconcile_family_consistency(_VARIANTS, _LOG)
    changes_again = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes_again, "withhold-edge") == []


def test_opposite_sex_spouse_edge_is_kept():
    graph = PersonGraph()
    husband = _person(graph, "Gottlieb", "Quellmoor", sex="M")
    wife = _person(graph, "Wilhelmine", "Quellmoor", sex="F")

    _edge(graph, husband.id, wife.id, "spouse")
    graph.record_marriage(husband.id, wife.id, "1892", "Leipzig")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _has_edge(graph, husband.id, wife.id, "spouse")
    assert graph.recorded_marriage(husband.id, wife.id) == ("1892", "Leipzig")
    assert _changes(changes, "withhold-edge") == []


# ---------------------------------------------------------------------------
# The terminal death-before-birth sweep catches a pair a later merge creates
# ---------------------------------------------------------------------------

def test_terminal_sweep_withholds_a_merge_created_death_before_birth():
    # A birth-dated identity that later gains a death-only same-named
    # fragment through the duplicate merge re-creates the impossible pair
    # AFTER the early death-relocation pass has run; the terminal sweep is
    # the re-check.
    graph = PersonGraph()
    person = _person(
        graph, "Christian", "Kienholz",
        birth_year="23 Jul 1877", birth_place="Leipzig", sex="M",
    )

    graph.merge_person_attrs(
        person.id, death_year="1867", death_place="Leipzig",
        fact_sources={"death_year": FactSource(_URL, "death row")},
    )

    changes: list = []
    graph._withhold_death_before_birth_deaths(changes, _LOG)

    assert person.death_year is None
    assert person.death_place is None
    assert any(
        "withheld this person's stated death (1867)" in note
        for note in person.notes
    )
    withheld = _changes(changes, "withhold-death")
    assert len(withheld) == 1
    assert withheld[0].reason == "death-before-birth"


def test_terminal_sweep_is_idempotent():
    graph = PersonGraph()
    person = _person(
        graph, "Christian", "Kienholz",
        birth_year="23 Jul 1877", death_year="1867",
    )

    graph._withhold_death_before_birth_deaths([], _LOG)
    changes_again: list = []
    graph._withhold_death_before_birth_deaths(changes_again, _LOG)

    assert person.death_year is None
    assert _changes(changes_again, "withhold-death") == []


# ---------------------------------------------------------------------------
# The chronological parent-child re-check withholds an edge a later merge
# created (terminal cluster member, idempotent)
# ---------------------------------------------------------------------------

def test_parent_child_recheck_withholds_an_impossible_birth_gap():
    # A direct call is what the terminal cluster performs after the final
    # merge: a parent born after the child is an impossible edge wherever
    # it was created.
    graph = PersonGraph()
    parent = _person(
        graph, "Gottlieb", "Quellmoor", suffix="1864",
        birth_year="10 Oct 1864", sex="M",
    )
    child = _person(
        graph, "Gottlieb", "Quellmoor", suffix="1848",
        birth_year="1848",
    )

    _edge(graph, parent.id, child.id, "parent-child")

    changes: list = []
    graph._withhold_impossible_parent_child_edges(changes, _LOG)

    assert not _has_edge(graph, parent.id, child.id, "parent-child")
    assert len(_changes(changes, "withhold-edge")) == 1


def test_parent_child_recheck_is_idempotent():
    graph = PersonGraph()
    parent = _person(
        graph, "Gottlieb", "Quellmoor", suffix="1864",
        birth_year="10 Oct 1864", sex="M",
    )
    child = _person(
        graph, "Gottlieb", "Quellmoor", suffix="1848",
        birth_year="1848",
    )

    _edge(graph, parent.id, child.id, "parent-child")

    graph._withhold_impossible_parent_child_edges([], _LOG)
    changes_again: list = []
    graph._withhold_impossible_parent_child_edges(changes_again, _LOG)

    assert _changes(changes_again, "withhold-edge") == []
