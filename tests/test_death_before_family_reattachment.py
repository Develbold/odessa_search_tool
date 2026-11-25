"""Unit mechanics for the death-before-family reattachment pass (M060/S06 T02).

The pass runs inside ``PersonGraph.reconcile_family_consistency`` after the
duplicate merge and before the child birth/death link. It moves a family off a
death-correct same-named identity onto the adult the source records for it --
the shape where an infant's birth-and-death row and an adult's
marriage/children resolve onto one Person because the name is the same.

These tests build the states directly on a ``PersonGraph`` and assert both the
returned ``FamilyConsistencyChange`` records and the resulting graph. Every
name here is from the committed synthetic pool (INV-05); the ledger assertions
require that no name or document text reaches a log line.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence, SearchHit
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_death_before_family_reattachment")
_URL = "https://example.invalid/synthetic-family.txt"


def _person(graph: PersonGraph, given: str, surname: str, **attrs):
    suffix = attrs.pop("suffix", None)
    person = graph.get_or_create_person(
        given, surname, _VARIANTS, 0, identity_suffix=suffix,
    )
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str) -> None:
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


def _has_edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str) -> bool:
    return any(
        rel.type == rel_type and rel.person_a == a_id and rel.person_b == b_id
        for rel in graph.relationships()
    )


def _changes(changes, action):
    return [change for change in changes if change.action == action]


def _infant_and_adult(graph: PersonGraph):
    """The 1848 infant/adult shape: one identity states birth AND death in
    1848 and holds a family recorded from 1875 on; a same-named adult holds
    the rest of the children and the same husband."""
    parent_father = _person(
        graph, "Gottlieb", "Kienholz", birth_year="1809", sex="M",
    )
    parent_mother = _person(
        graph, "Rosine", "Quellmoor", birth_year="1812", sex="F",
    )
    infant = _person(
        graph, "Anna", "Kienholz",
        birth_year="22 Feb 1848", birth_place="Neu Arcis",
        death_year="14 Aug 1848", death_place="Neu Arcis", sex="F",
    )
    _edge(graph, parent_father.id, infant.id, "parent-child")
    _edge(graph, parent_mother.id, infant.id, "parent-child")

    adult = _person(
        graph, "Anna", "Kienholz", suffix="1835",
        birth_year="1835", birth_place="Neu Arcis", sex="F",
    )
    husband = _person(graph, "Ludwig", "Kienholz", birth_year="1815", sex="M")
    _edge(graph, adult.id, husband.id, "spouse")
    _edge(graph, infant.id, husband.id, "spouse")
    graph.record_marriage(infant.id, husband.id, "1875", "Neu Arcis")

    first_child = _person(graph, "Christiana", "Kienholz", birth_year="1876")
    second_child = _person(graph, "Sterbweiderich", "Kienholz", birth_year="1879")
    grown_child = _person(graph, "Gustav", "Kienholz", birth_year="1882")
    _edge(graph, infant.id, first_child.id, "parent-child")
    _edge(graph, infant.id, second_child.id, "parent-child")
    _edge(graph, adult.id, grown_child.id, "parent-child")
    return {
        "infant": infant,
        "adult": adult,
        "husband": husband,
        "father": parent_father,
        "mother": parent_mother,
        "children": (first_child, second_child),
        "grown_child": grown_child,
    }


# ---------------------------------------------------------------------------
# 1. The family moves to the adult; the infant keeps its own facts
# ---------------------------------------------------------------------------

def test_family_moves_to_the_identified_adult():
    graph = PersonGraph()
    fixture = _infant_and_adult(graph)
    infant, adult, husband = fixture["infant"], fixture["adult"], fixture["husband"]

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    reattached = _changes(changes, "reattach-family")
    assert len(reattached) == 1
    assert reattached[0].reason == "death-before-family"
    assert reattached[0].person_id == infant.id
    assert adult.id in reattached[0].related_ids
    assert reattached[0].death_year == "1848"

    # The whole family is the adult's now -- the two withheld-in-life children
    # AND the marriage recorded 27 years after the infant's death.
    assert graph.children_of(adult.id) == sorted(
        [child.id for child in fixture["children"]] + [fixture["grown_child"].id],
        key=lambda pid: int(pid[1:]),
    )
    assert graph.children_of(infant.id) == []
    assert graph._marriages.get(frozenset({adult.id, husband.id})) == (
        "1875", "Neu Arcis",
    )
    assert frozenset({infant.id, husband.id}) not in graph._marriages

    # The infant keeps only its own facts and its parents.
    assert graph.spouses_of(infant.id) == []
    assert sorted(graph.parents_of(infant.id)) == sorted(
        [fixture["father"].id, fixture["mother"].id]
    )
    assert infant.birth_year == "22 Feb 1848"
    assert infant.death_year == "14 Aug 1848"

    # Both identities survive: the family moved, nobody was merged away.
    assert infant.id in graph._people
    assert adult.id in graph._people

    # Both identities carry a reviewable note; the ledger line is name-free.
    assert any("moved this person's recorded marriage" in n for n in infant.notes)
    assert any("moved" in n for n in adult.notes)


def test_second_reconcile_call_finds_nothing_to_move():
    graph = PersonGraph()
    fixture = _infant_and_adult(graph)
    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    people_before = len(graph._people)
    edges_before = sorted(
        (rel.type, rel.person_a, rel.person_b) for rel in graph.relationships()
    )
    marriages_before = dict(graph._marriages)

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "reattach-family") == []
    assert _changes(changes, "withhold-family") == []
    assert len(graph._people) == people_before
    assert sorted(
        (rel.type, rel.person_a, rel.person_b) for rel in graph.relationships()
    ) == edges_before
    assert graph._marriages == marriages_before
    assert graph.children_of(fixture["adult"].id) and graph.children_of(
        fixture["infant"].id
    ) == []


def test_hollow_same_name_fragment_becomes_the_adult():
    """The real-corpus shape: the adult is a name-only fragment that states
    nothing at all, so neither the source rows nor the birth data can
    identify it. It is still the right home for the family (nothing about it
    contradicts), and using it beats minting a third identity. The fragment
    must also survive the duplicate merge that runs first -- merging it into
    the death-correct person would put the family back where it cannot go."""
    graph = PersonGraph()
    infant = _person(
        graph, "Anna", "Kienholz",
        birth_year="22 Feb 1848", death_year="14 Aug 1848", sex="F",
    )
    fragment = _person(graph, "Anna", "Kienholz", suffix="1835")
    husband = _person(graph, "Ludwig", "Kienholz", birth_year="1815", sex="M")
    _edge(graph, infant.id, husband.id, "spouse")
    graph.record_marriage(infant.id, husband.id, "1875", "Neu Arcis")
    child = _person(graph, "Christiana", "Kienholz", birth_year="1876")
    _edge(graph, infant.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    reattached = _changes(changes, "reattach-family")
    assert len(reattached) == 1
    assert reattached[0].related_ids == (fragment.id,)
    assert _changes(changes, "merge-identity") == []
    assert len(graph._people) == 4
    assert graph.children_of(fragment.id) == [child.id]
    assert graph.spouses_of(fragment.id) == [husband.id]
    assert graph._marriages[frozenset({fragment.id, husband.id})] == (
        "1875", "Neu Arcis",
    )
    # Nothing was invented for the fragment: it still states no vital facts.
    assert fragment.birth_year is None
    assert fragment.death_year is None


# ---------------------------------------------------------------------------
# 2. Two candidate adults: withhold the family, keep every person
# ---------------------------------------------------------------------------

def test_ambiguous_adult_withholds_the_family_with_a_note():
    graph = PersonGraph()
    infant = _person(
        graph, "Anna", "Kienholz",
        birth_year="22 Feb 1848", death_year="14 Aug 1848", sex="F",
    )
    first_adult = _person(graph, "Anna", "Kienholz", suffix="1835", birth_year="1835")
    second_adult = _person(graph, "Anna", "Kienholz", suffix="1836", birth_year="1836")
    husband = _person(graph, "Ludwig", "Kienholz", birth_year="1815", sex="M")
    for adult in (first_adult, second_adult):
        _edge(graph, adult.id, husband.id, "spouse")
    _edge(graph, infant.id, husband.id, "spouse")
    graph.record_marriage(infant.id, husband.id, "1875", "Neu Arcis")
    child = _person(graph, "Christiana", "Kienholz", birth_year="1876")
    _edge(graph, infant.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    withheld = _changes(changes, "withhold-family")
    assert len(withheld) == 1
    assert withheld[0].reason == "ambiguous-target"
    assert withheld[0].person_id == infant.id
    assert set(withheld[0].related_ids) == {first_adult.id, second_adult.id}
    assert _changes(changes, "reattach-family") == []

    # INV-03 shape: the edges are rejected, no person is dropped.
    assert not _has_edge(graph, infant.id, child.id, "parent-child")
    assert not _has_edge(graph, infant.id, husband.id, "spouse")
    for person in (infant, first_adult, second_adult):
        assert person.id in graph._people
    assert all(
        any("withheld" in note for note in person.notes)
        for person in (infant, first_adult, second_adult)
    )
    # The withheld family leaves no child behind in an exported family.
    assert graph.children_of(infant.id) == []


# ---------------------------------------------------------------------------
# 2b. The measured corpus shape: the marriage is RECORDED, the spouse edge was
#     refused, and the only child edge states no birth year.
# ---------------------------------------------------------------------------

def test_a_recorded_marriage_without_a_spouse_edge_still_moves_the_family():
    """The real 1848 pair's shape, reproduced exactly.

    The per-document gate refuses the spouse edge (the marriage year follows
    the infant's death), so ``_marriages`` holds the union while
    ``spouses_of`` is empty; the one child edge is a death record with no
    stated birth. Reading only linked spouses made the pass blind to this --
    the measured corpus has 27 years between the death and the recorded
    marriage and nothing else to judge. The recorded union is the source's
    own statement that names this person as a participant, so it is a dated
    family event and its partner is the corroborating spouse."""
    graph = PersonGraph()
    infant = _person(
        graph, "Anna", "Kienholz",
        birth_year="22 Feb 1848", death_year="14 Aug 1848", sex="F",
    )
    # The only child edge states a death, never a birth.
    child = _person(graph, "Christiana", "Kienholz", death_year="3 Sep 1878")
    _edge(graph, infant.id, child.id, "parent-child")
    # The same-named adult fragment states no facts of its own and holds the
    # rest of the family; the source's marriage rows name both marriages.
    adult = _person(graph, "Anna", "Kienholz", suffix="1848")
    first = _person(graph, "Sterbweiderich", "Kienholz", birth_year="1886")
    second = _person(graph, "Wilhelm", "Kienholz", birth_year="1881")
    _edge(graph, adult.id, first.id, "parent-child")
    _edge(graph, adult.id, second.id, "parent-child")
    husband = _person(graph, "Ludwig", "Kienholz", birth_year="1815", sex="M")
    graph.record_marriage(infant.id, husband.id, "1875", "Neu Arcis")
    graph.record_marriage(adult.id, husband.id, "1875", "Neu Arcis")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    reattached = _changes(changes, "reattach-family")
    assert len(reattached) == 1, changes
    assert reattached[0].person_id == infant.id
    assert reattached[0].related_ids == (adult.id,)
    assert _changes(changes, "withhold-family") == []

    # The infant keeps its own facts and loses the family entirely.
    assert graph.spouses_of(infant.id) == []
    assert graph.children_of(infant.id) == []
    assert infant.death_year == "14 Aug 1848"
    # The adult owns every child plus the marriage the source records.
    assert sorted(graph.children_of(adult.id), key=lambda pid: int(pid[1:])) == sorted(
        [child.id, first.id, second.id], key=lambda pid: int(pid[1:]),
    )
    assert graph._marriages[frozenset({adult.id, husband.id})] == ("1875", "Neu Arcis")
    # A second call is a no-op (the infant no longer holds a family).
    assert _changes(graph.reconcile_family_consistency(_VARIANTS, _LOG), "reattach-family") == []


# ---------------------------------------------------------------------------
# 2c. One impossible edge must not shield the family the death contradicts.
#     The coupled Michael shape: a b.1799 adult attached as the 1848 infant's
#     child from a death row of the same name. Its own dates make it
#     impossible, so it is not evidence that part of the family is the
#     infant's -- without this the whole family was skipped and only the
#     chronological withhold pass ever touched it.
# ---------------------------------------------------------------------------

def test_an_impossible_pre_birth_child_does_not_shield_the_family():
    graph = PersonGraph()
    infant = _person(
        graph, "Anna", "Kienholz",
        birth_year="22 Feb 1848", death_year="14 Aug 1848", sex="F",
    )
    husband = _person(graph, "Ludwig", "Kienholz", birth_year="1815", sex="M")
    _edge(graph, infant.id, husband.id, "spouse")
    graph.record_marriage(infant.id, husband.id, "1875", "Neu Arcis")
    child = _person(graph, "Christiana", "Kienholz", birth_year="1876")
    _edge(graph, infant.id, child.id, "parent-child")
    # The coupled misattribution: born 49 years before the "parent" and 76
    # years before the family's own marriage, from a same-named death row.
    misattached = _person(graph, "Michael", "Kienholz", birth_year="1799", sex="M")
    _edge(graph, infant.id, misattached.id, "parent-child")
    adult = _person(graph, "Anna", "Kienholz", suffix="1835", birth_year="1835")
    _edge(graph, adult.id, husband.id, "spouse")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    reattached = _changes(changes, "reattach-family")
    assert len(reattached) == 1, changes
    assert reattached[0].person_id == infant.id
    assert reattached[0].related_ids == (adult.id,)
    # The plausible family moved; the impossible edge did not travel with it
    # and was rejected on its own arithmetic (INV-03: edge rejected, person
    # kept), so it cannot ride onto a dateless adult and survive there.
    assert _has_edge(graph, adult.id, child.id, "parent-child")
    assert not _has_edge(graph, infant.id, child.id, "parent-child")
    assert not _has_edge(graph, adult.id, misattached.id, "parent-child")
    assert not _has_edge(graph, infant.id, misattached.id, "parent-child")
    assert misattached.id in graph._people
    assert graph.children_of(adult.id) == [child.id]
    assert any(
        change.person_id == misattached.id
        for change in _changes(changes, "withhold-edge")
    ), changes
    assert _changes(graph.reconcile_family_consistency(_VARIANTS, _LOG), "reattach-family") == []


# ---------------------------------------------------------------------------
# 2d. The measured adult fragment: same name, no vital facts, and its own
#     child recorded as a SIBLING of one of the family's children. The source
#     states the two families are one, so the family moves there.
# ---------------------------------------------------------------------------

def _same_family_fixture(graph: PersonGraph, *, with_sibling_link: bool):
    infant = _person(
        graph, "Anna", "Kienholz",
        birth_year="22 Feb 1848", death_year="14 Aug 1848", sex="F",
    )
    husband = _person(graph, "Ludwig", "Kienholz", birth_year="1815", sex="M")
    graph.record_marriage(infant.id, husband.id, "1875", "Neu Arcis")
    first_child = _person(graph, "Christiana", "Kienholz", birth_year="1876")
    second_child = _person(graph, "Sterbweiderich", "Kienholz", birth_year="1879")
    for child in (first_child, second_child):
        _edge(graph, infant.id, child.id, "parent-child")
        _edge(graph, husband.id, child.id, "parent-child")
    adult = _person(
        graph, "Anna", "Kienholz", suffix="1848", birth_place="Paris",
    )
    sibling_child = _person(graph, "Euphrosina", "Kienholz", birth_year="1876")
    _edge(graph, adult.id, sibling_child.id, "parent-child")
    if with_sibling_link:
        _edge(graph, sibling_child.id, first_child.id, "sibling")
    return {
        "infant": infant,
        "adult": adult,
        "husband": husband,
        "children": (first_child, second_child),
        "sibling_child": sibling_child,
    }


def test_same_family_adult_fragment_is_identified_by_a_sibling_link():
    graph = PersonGraph()
    fixture = _same_family_fixture(graph, with_sibling_link=True)
    infant, adult, husband = fixture["infant"], fixture["adult"], fixture["husband"]
    first_child, second_child = fixture["children"]

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    reattached = _changes(changes, "reattach-family")
    assert len(reattached) == 1, changes
    assert reattached[0].person_id == infant.id
    assert reattached[0].related_ids == (adult.id,)
    assert _changes(changes, "withhold-family") == []

    # The infant keeps its own facts only; the adult owns the marriage and
    # every child of the family, alongside the child it already held.
    assert graph.spouses_of(infant.id) == []
    assert graph.children_of(infant.id) == []
    assert infant.death_year == "14 Aug 1848"
    assert set(graph.children_of(adult.id)) == {
        first_child.id, second_child.id, fixture["sibling_child"].id,
    }
    assert graph._marriages[frozenset({adult.id, husband.id})] == ("1875", "Neu Arcis")
    assert frozenset({infant.id, husband.id}) not in graph._marriages
    assert _changes(graph.reconcile_family_consistency(_VARIANTS, _LOG), "reattach-family") == []


def test_a_separate_family_with_the_same_name_is_still_withheld():
    """The tier is a source link, never a guess: without the sibling row the
    same-named adult is a different family and the edges are withheld."""
    graph = PersonGraph()
    fixture = _same_family_fixture(graph, with_sibling_link=False)
    infant, adult = fixture["infant"], fixture["adult"]
    first_child, second_child = fixture["children"]

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "reattach-family") == []
    withheld = _changes(changes, "withhold-family")
    assert len(withheld) == 1, changes
    assert withheld[0].person_id == infant.id
    assert set(withheld[0].related_ids) == {adult.id}
    assert not _has_edge(graph, infant.id, first_child.id, "parent-child")
    assert not _has_edge(graph, infant.id, second_child.id, "parent-child")
    assert infant.id in graph._people and adult.id in graph._people
    # The adult's own family is untouched by the refusal.
    assert graph.children_of(adult.id) == [fixture["sibling_child"].id]


def test_the_recorded_union_follows_the_person_even_when_it_names_another_id():
    """The measured corpus ordering: the 1875 union names the infant and the
    1837-death Ludwig fragment at move time, while the adult Ludwig is the id
    its partner actually holds. The union must follow the PERSON, not the
    partner id the snapshot happened to name, or the export keeps a 27-years-
    after-death marriage on the infant."""
    graph = PersonGraph()
    infant = _person(
        graph, "Anna", "Kienholz",
        birth_year="22 Feb 1848", death_year="14 Aug 1848", sex="F",
    )
    child = _person(graph, "Christiana", "Kienholz", birth_year="1876")
    _edge(graph, infant.id, child.id, "parent-child")
    # The union's other endpoint is the DEATH holder, not the adult the pass
    # Siedkamp identify (the id the snapshot reads).
    dead_ludwig = _person(
        graph, "Ludwig", "Kienholz", suffix="1837",
        birth_year="10 Jan 1837", death_year="1837", sex="M",
    )
    graph.record_marriage(infant.id, dead_ludwig.id, "1875", "Neu Arcis")
    adult = _person(graph, "Anna", "Kienholz", suffix="1848")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    reattached = _changes(changes, "reattach-family")
    infant_move = [
        change for change in reattached if change.person_id == infant.id
    ]
    assert len(infant_move) == 1, changes
    assert infant_move[0].related_ids == (adult.id,)
    assert graph.children_of(infant.id) == []
    # No union names the infant any more; the year moved with it.
    assert not any(infant.id in key for key in graph._marriages)
    moved = [
        (key, value) for key, value in graph._marriages.items() if adult.id in key
    ]
    assert len(moved) == 1, moved
    assert moved[0][1][0] == "1875"


# ---------------------------------------------------------------------------
# 3. No identifiable adult: mint a distinct dateless identity
# ---------------------------------------------------------------------------

def test_no_adult_identity_mints_a_dateless_adult():
    graph = PersonGraph()
    infant = _person(
        graph, "Anna", "Kienholz",
        birth_year="22 Feb 1848", death_year="14 Aug 1848", sex="F",
    )
    husband = _person(graph, "Ludwig", "Kienholz", birth_year="1815", sex="M")
    _edge(graph, infant.id, husband.id, "spouse")
    graph.record_marriage(infant.id, husband.id, "1875", "Neu Arcis")
    child = _person(graph, "Christiana", "Kienholz", birth_year="1876")
    _edge(graph, infant.id, child.id, "parent-child")
    people_before = len(graph._people)

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    reattached = _changes(changes, "reattach-family")
    assert len(reattached) == 1
    new_id = reattached[0].related_ids[0]
    assert new_id != infant.id
    assert len(graph._people) == people_before + 1

    adult = graph._people[new_id]
    assert adult.primary_given == infant.primary_given
    assert adult.primary_surname == infant.primary_surname
    assert adult.birth_year is None
    assert adult.death_year is None
    assert graph.children_of(new_id) == [child.id]
    assert graph.spouses_of(new_id) == [husband.id]
    assert graph._marriages[frozenset({new_id, husband.id})] == ("1875", "Neu Arcis")
    assert graph.children_of(infant.id) == []
    assert infant.death_year == "14 Aug 1848"

    # And a second call is still a no-op: the merge guard keeps the pair apart.
    people_after = len(graph._people)
    assert _changes(graph.reconcile_family_consistency(_VARIANTS, _LOG), "reattach-family") == []
    assert len(graph._people) == people_after


# ---------------------------------------------------------------------------
# 4. A mixed family is not this shape and is left alone
# ---------------------------------------------------------------------------

def test_family_that_starts_before_the_death_is_left_alone():
    """A father who died in 1850 with a child born in 1845 and one born in
    1852 is a data problem for the chronological checks, not a reattachment:
    moving the pre-death child onto a same-named adult would corrupt a real
    family."""
    graph = PersonGraph()
    father = _person(
        graph, "Anna", "Kienholz",
        birth_year="1810", death_year="1850", sex="F",
    )
    adult = _person(graph, "Anna", "Kienholz", suffix="1835", birth_year="1835")
    husband = _person(graph, "Ludwig", "Kienholz", birth_year="1808", sex="M")
    _edge(graph, father.id, husband.id, "spouse")
    # Dated before the death: not a candidate at all.
    early_child = _person(graph, "Christiana", "Kienholz", birth_year="1845")
    late_child = _person(graph, "Sterbweiderich", "Kienholz", birth_year="1852")
    _edge(graph, father.id, early_child.id, "parent-child")
    _edge(graph, father.id, late_child.id, "parent-child")
    _edge(graph, adult.id, husband.id, "spouse")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "reattach-family") == []
    assert _changes(changes, "withhold-family") == []
    # The pre-death child stays with its real mother; the post-death one is the
    # ordinary chronological case the withhold pass already owns.
    assert graph.children_of(father.id) == [early_child.id]


def test_an_adults_late_child_edge_is_not_this_shape():
    """A person who died at 55 with one child born four years later was old
    enough for the rest of their family, so the late edge is the ordinary
    chronological case (edge withheld, both people kept) -- never a family
    moved onto a same-named adult."""
    graph = PersonGraph()
    adult = _person(
        graph, "Anna", "Kienholz",
        birth_year="1809", death_year="1864", sex="F",
    )
    same_named = _person(graph, "Anna", "Kienholz", suffix="1835", birth_year="1835")
    child = _person(graph, "Christiana", "Kienholz", birth_year="1868")
    _edge(graph, adult.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "reattach-family") == []
    assert _changes(changes, "withhold-family") == []
    withheld = _changes(changes, "withhold-edge")
    assert len(withheld) == 1
    assert withheld[0].person_id == child.id
    assert same_named.id in graph._people and child.id in graph._people


def test_a_death_without_a_birth_year_is_never_enough():
    """A death alone cannot say whether the person was ever old enough to have
    the family, so the pass stays out of it (silence is not evidence)."""
    graph = PersonGraph()
    person = _person(graph, "Anna", "Kienholz", death_year="1848", sex="F")
    husband = _person(graph, "Ludwig", "Kienholz", birth_year="1815", sex="M")
    _edge(graph, person.id, husband.id, "spouse")
    graph.record_marriage(person.id, husband.id, "1875", "Neu Arcis")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "reattach-family") == []
    assert _changes(changes, "withhold-family") == []
    assert graph.spouses_of(person.id) == [husband.id]


def test_a_half_name_is_not_an_identity_to_move_between():
    """A name missing one of its two parts is not matchable (D-08), so the
    engine cannot identify any adult for it -- the pass leaves the family
    alone rather than minting another half-name."""
    graph = PersonGraph()
    person = _person(
        graph, "Anna", "",
        birth_year="22 Feb 1848", death_year="14 Aug 1848", sex="F",
    )
    husband = _person(graph, "Ludwig", "Kienholz", birth_year="1815", sex="M")
    _edge(graph, person.id, husband.id, "spouse")
    graph.record_marriage(person.id, husband.id, "1875", "Neu Arcis")
    people_before = len(graph._people)

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "reattach-family") == []
    assert len(graph._people) == people_before
    assert graph.spouses_of(person.id) == [husband.id]


# ---------------------------------------------------------------------------
# 5. The ledger is name-free
# ---------------------------------------------------------------------------

def test_ledger_line_carries_ids_and_years_but_no_names(caplog):
    graph = PersonGraph()
    _infant_and_adult(graph)

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph.reconcile_family_consistency(_VARIANTS, _LOG)

    lines = [
        record.getMessage()
        for record in caplog.records
        if "action=reattach-family" in record.getMessage()
    ]
    assert len(lines) == 1
    line = lines[0]
    assert "reason=death-before-family" in line
    assert "person=P" in line and "related=P" in line
    for name in ("Anna", "Kienholz", "Ludwig", "Christiana", "Gustav", "Rosine"):
        assert name not in line
    assert "synthetic-family" not in line and "example.invalid" not in line


@pytest.mark.parametrize("death_year", ["1848", "14 Aug 1848"])
def test_candidate_predicate_accepts_both_death_shapes(death_year):
    """The pass reads the death through ``parse_date``, so a year-only and a
    full-date death are the same predicate -- never a string comparison."""
    graph = PersonGraph()
    infant = _person(
        graph, "Anna", "Kienholz", birth_year="22 Feb 1848",
        death_year=death_year, sex="F",
    )
    husband = _person(graph, "Ludwig", "Kienholz", birth_year="1815", sex="M")
    _edge(graph, infant.id, husband.id, "spouse")
    graph.record_marriage(infant.id, husband.id, "1875", "Neu Arcis")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert len(_changes(changes, "reattach-family")) == 1


# ---------------------------------------------------------------------------
# 6. The field rollback (M060/S06/T04)
# ---------------------------------------------------------------------------

def test_rollback_skips_the_reattachment_sub_pass():
    """``reattach_death_before_family=False`` restores the pre-M060/S06 shape
    exactly: the family stays on the death-correct identity (sub-pass 9 then
    withholds the impossible child edges), no adult is minted, and the ledger
    carries no reattach-family line."""
    graph = PersonGraph()
    fixture = _infant_and_adult(graph)
    infant, adult, husband = fixture["infant"], fixture["adult"], fixture["husband"]
    people_before = len(graph._people)

    changes = graph.reconcile_family_consistency(
        _VARIANTS, _LOG, reattach_death_before_family=False,
    )

    assert _changes(changes, "reattach-family") == []
    assert _changes(changes, "withhold-family") == []
    assert len(graph._people) == people_before
    # The contradictory shape is preserved, not repaired: the infant still
    # holds the marriage recorded 27 years after its death...
    assert graph.spouses_of(infant.id) == [husband.id]
    assert graph._marriages[frozenset({infant.id, husband.id})] == ("1875", "Neu Arcis")
    # ...and the same-named adult fragment never receives the family.
    assert graph.children_of(adult.id) == [fixture["grown_child"].id]
    assert infant.death_year == "14 Aug 1848"


def test_rollback_does_not_disable_the_chronological_withhold():
    """Turning the reattachment off must not stop INV-03's withhold pass: an
    impossible child edge is still rejected with a note, never kept."""
    graph = PersonGraph()
    fixture = _infant_and_adult(graph)
    infant = fixture["infant"]
    children = fixture["children"]

    changes = graph.reconcile_family_consistency(
        _VARIANTS, _LOG, reattach_death_before_family=False,
    )

    withheld = _changes(changes, "withhold-edge")
    assert withheld, changes
    for child in children:
        assert not _has_edge(graph, infant.id, child.id, "parent-child")
    assert any("withheld" in note for note in infant.notes)


# ---------------------------------------------------------------------------
# 7. Crawl-level plumbing: the flag reaches the consistency pass
# ---------------------------------------------------------------------------

_HEADER = (
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge"
)
_URL_BIRTH = "https://example.invalid/e2e-birth.txt"
_URL_DEATH = "https://example.invalid/e2e-death.txt"
_URL_SHEET = "https://example.invalid/e2e-sheet.txt"
_URL_ADULT = "https://example.invalid/e2e-adult.txt"


def _reg_row(name, day_month, year_place, father, mother, film="2766533/1", pge="14"):
    """One REG-FM data row at the parser's own column starts."""
    return (
        f"{name:<30}{day_month:<7}{year_place:<19}{father:<16}{mother:<25}"
        f"{film:<10}{pge}"
    )


def _register(title, rows):
    return "\n".join([title, "", _HEADER, *rows]) + "\n"


# The infant's own birth and death rows plus two children whose mother cell
# names her: the shape where the recorded marriage and children land on the
# 1848 infant because both names are Anna Kienholz.
_E2E_BIRTH = _register(
    "Neu Arcis Birth Records, 1860-1880 (R. Vennhaus)",
    [
        _reg_row("Kienholz, Anna", "22 Feb", "1848 Neu Arcis", "Karl", "Quellmoor, Rosine"),
        _reg_row("Kienholz, Magdalene", "3 Jul", "1872 Neu Arcis", "Ludwig", "Kienholz, Anna"),
        _reg_row("Kienholz, Gustav", "1 Jan", "1882 Neu Arcis", "Ludwig", "Kienholz, Anna"),
        _reg_row("Dornfeld, Jakob", "28 Dec", "1861 Neu Arcis", "Johann", "Quellmoor, Eva"),
        _reg_row("Weber, Otto", "2 Mar", "1864 Arzis", "Sterbweiderich", "Mueller, Christina"),
    ],
)
_E2E_DEATH = _register(
    "Neu Arcis Death Records, 1860-1880 (R. Vennhaus)",
    [
        _reg_row("Kienholz, Anna", "14 Aug", "1848 Neu Arcis", "", ""),
        _reg_row("Dornfeld, Jakob", "28 Dec", "1871 Neu Arcis", "Johann", "Quellmoor, Eva"),
        _reg_row("Kessler, Magdalene", "15 Jul", "1870 Arzis", "Sterbweiderich", "Weber, Christina"),
        _reg_row("Weber, Otto", "2 Mar", "1874 Arzis", "Sterbweiderich", "Mueller, Christina"),
        _reg_row("Weber, Ida", "2 Mar", "1876 Arzis", "Sterbweiderich", "Mueller, Christina"),
    ],
)
# The family sheet: a name-only wife row (no birth data of its own), so the
# couple resolves onto the default Anna -- the infant.
_E2E_SHEET = (
    "husband:  Kienholz     Ludwig     1 Jan 1815 Sarata\n"
    "wife:     Kienholz     Anna                      m. 1875 in Neu Arcis\n"
    "children:              Christiana 1 Jan 1876 Neu Arcis\n"
    "                       Sterbweiderich  1 Jan 1879 Neu Arcis\n"
)
# The same-named adult fragment: the source states her birth separately.
_E2E_ADULT = (
    "husband:  Kienholz     Ludwig     1 Jan 1815 Sarata\n"
    "wife:     Kienholz     Anna       1 Jan 1830 Neu Arcis   m. 1875 in Neu Arcis\n"
)
_E2E_DOCS = {
    _URL_BIRTH: _E2E_BIRTH,
    _URL_DEATH: _E2E_DEATH,
    _URL_SHEET: _E2E_SHEET,
    _URL_ADULT: _E2E_ADULT,
}


def _run_crawl(monkeypatch, caplog, tmp_path, *, reattach: bool):
    """Drive the real orchestrator through stubbed transport.

    ``output_dir`` is the test's own tmp dir: the crawl writes its kinship
    files there, never into the shared (symlinked) ``odessa_results``.
    """

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Anna", "Kienholz"):
            return [
                SearchHit(document_url=_URL_BIRTH, snippet=_E2E_BIRTH),
                SearchHit(document_url=_URL_DEATH, snippet=_E2E_DEATH),
                SearchHit(document_url=_URL_SHEET, snippet=_E2E_SHEET),
            ]
        if (given, surname) == ("Ludwig", "Kienholz"):
            return [SearchHit(document_url=_URL_ADULT, snippet=_E2E_ADULT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _E2E_DOCS.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Anna",
        surname="Kienholz",
        max_tree_search_depth=2,
        max_requests=80,
        contact="test@example.invalid",
        output_dir=tmp_path,
        reattach_death_before_family=reattach,
    )
    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        return crawl.run_crawl(config, _LOG)


def _annas(graph):
    return [person for person in graph.people() if person.primary_given == "Anna"]


def test_crawl_moves_the_family_when_the_flag_is_on(monkeypatch, caplog, tmp_path):
    graph = _run_crawl(monkeypatch, caplog, tmp_path, reattach=True)

    annas = _annas(graph)
    infant = next(person for person in annas if person.death_year)
    adults = [person for person in annas if person.id != infant.id]
    assert len(adults) == 1, [(p.id, p.birth_year, p.death_year) for p in annas]
    adult = adults[0]

    assert "1848" in infant.birth_year and "1848" in infant.death_year
    assert graph.spouses_of(infant.id) == []
    assert graph.children_of(infant.id) == []

    ludwigs = [p for p in graph.people() if p.primary_given == "Ludwig"]
    assert len(ludwigs) == 1
    ludwig = ludwigs[0]
    assert graph.spouses_of(adult.id) == [ludwig.id]
    assert graph._marriages[frozenset({adult.id, ludwig.id})] == ("1875", "Neu Arcis")
    owned = {graph._people[child_id].primary_given for child_id in graph.children_of(adult.id)}
    # The two register children whose mother cell names the adult.  The sheet's
    # own children rows are dated (1876/1879), so their edges are withheld from
    # the 1848 infant by the chronology check (INV-03) instead of being parked
    # on it and moved -- the defect the pass exists for no longer manufactures
    # an undated, digit-tainted sheet child to move.
    assert owned == {"Magdalene", "Gustav"}, owned
    assert len(graph.children_of(adult.id)) == 2
    # M071/S05 T02: the sheet's fused name-cell child is now a clean person with
    # its own birth data, so nothing exported is digit-tainted.
    for person in graph.people():
        name = f"{person.primary_given or ''} {person.primary_surname or ''}".strip()
        assert not any(ch.isdigit() for ch in name), name

    # The infant keeps its own facts and its parents only.
    parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == infant.id
    }
    assert {p.primary_given for p in graph.people() if p.id in parents} == {"Karl", "Rosine"}

    lines = [
        record.getMessage()
        for record in caplog.records
        if "action=reattach-family" in record.getMessage()
    ]
    assert len(lines) == 1, lines
    assert "reason=death-before-family" in lines[0]
    assert f"person={infant.id}" in lines[0]
    assert f"related={adult.id}" in lines[0]
    for name in ("Anna", "Kienholz", "Ludwig", "Magdalene"):
        assert name not in lines[0]


def test_crawl_keeps_the_contradictory_split_when_the_flag_is_off(monkeypatch, caplog, tmp_path):
    graph = _run_crawl(monkeypatch, caplog, tmp_path, reattach=False)

    annas = _annas(graph)
    # Still one identity: with the pass skipped no adult fragment is minted.
    infant = next(person for person in annas if person.death_year)
    assert len(annas) == 1, [(p.id, p.birth_year, p.death_year) for p in annas]

    # The contradictory shape survives exactly: the 1848 infant holds the
    # 1875 marriage -- which is what the rollback is for.
    ludwigs = [p for p in graph.people() if p.primary_given == "Ludwig"]
    assert len(ludwigs) == 1
    ludwig = ludwigs[0]
    assert graph.spouses_of(infant.id) == [ludwig.id]
    assert graph._marriages[frozenset({infant.id, ludwig.id})] == ("1875", "Neu Arcis")

    messages = [record.getMessage() for record in caplog.records]
    assert not any("action=reattach-family" in message for message in messages)
    # The chronological withhold still runs (INV-03): the impossible child
    # edges are rejected with a note rather than kept.
    assert any("action=withhold-edge" in message for message in messages)


def test_crawl_default_moves_the_family(monkeypatch, caplog, tmp_path):
    """The config default and the parser default agree: both move."""
    from odessa_tool import cli

    assert cli.build_arg_parser().parse_args(
        ["--given", "Anna", "--surname", "Kienholz", "--contact", "test@example.invalid"]
    ).reattach_death_before_family is True

    graph = _run_crawl(monkeypatch, caplog, tmp_path, reattach=True)
    assert any(
        "action=reattach-family" in record.getMessage() for record in caplog.records
    )
