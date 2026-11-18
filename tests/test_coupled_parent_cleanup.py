"""Unit mechanics for the coupled same-name cleanups (M060/S06 T03).

Two shapes that sit beside the death-before-family reattachment, both measured
on the same corpus:

* **the borrowed death.** An adult holds a death that cannot be his -- every
  dated family event follows it by more than a generation, or the stated
  lifespan is past the plausible maximum -- while a same-named child owns that
  death year. The death moves to the child (or is withheld with a note when no
  child can be identified), which also lets the duplicate merge collapse the
  adult with its hollow same-named fragment.

* **the coupled parent edge.** A same-named "child" whose stated birth is
  decades older than the parent's own recorded children cannot be that
  parent's child: the row that produced the edge is a death of a different
  same-named person. The edge is withheld (INV-03) and both people stay.

These tests build the states directly on a ``PersonGraph`` and assert the
returned ``FamilyConsistencyChange`` records and the resulting graph. Every
name is from the committed synthetic pool (INV-05); the ledger assertions
require that no name or document text reaches a log line.
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_coupled_parent_cleanup")
_URL = "https://example.invalid/synthetic-coupled.txt"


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


# ---------------------------------------------------------------------------
# 1. The borrowed death moves onto the same-named child who owns it
# ---------------------------------------------------------------------------

def _ludwig_with_a_child_owner(graph: PersonGraph):
    """The measured Ludwig shape: an adult whose recorded marriage and
    children all postdate the 1837 death it carries (the death of a different
    same-named child), beside the child identity whose stated birth makes
    1837 a plausible age at death for it."""
    adult = _person(
        graph, "Ludwig", "Kienholz",
        birth_year="10 Jan 1805", death_year="1837", sex="M",
    )
    child = _person(
        graph, "Ludwig", "Kienholz", suffix="10 Mar 1837",
        birth_year="10 Mar 1837", sex="M",
    )
    wife = _person(graph, "Christine", "Quellmoor", sex="F")
    second_wife = _person(graph, "Euphrosina", "Quellmoor", suffix="2", sex="F")
    _edge(graph, adult.id, wife.id, "spouse")
    graph.record_marriage(adult.id, wife.id, "28 May 1857", "Neu Arcis")
    _edge(graph, adult.id, second_wife.id, "spouse")
    graph.record_marriage(adult.id, second_wife.id, "1876", "Neu Arcis")
    first_child = _person(graph, "Christiana", "Kienholz", birth_year="15 Jul 1871")
    second_child = _person(graph, "Sophie", "Kienholz", birth_year="3 Sep 1878")
    _edge(graph, adult.id, first_child.id, "parent-child")
    _edge(graph, adult.id, second_child.id, "parent-child")
    return {
        "adult": adult,
        "child": child,
        "wife": wife,
        "second_wife": second_wife,
        "children": (first_child, second_child),
    }


def test_1837_death_moves_to_the_same_named_child_and_one_adult_survives():
    graph = PersonGraph()
    fixture = _ludwig_with_a_child_owner(graph)
    adult, child = fixture["adult"], fixture["child"]

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    relocated = _changes(changes, "relocate-death")
    assert len(relocated) == 1
    assert relocated[0].reason == "death-after-family"
    assert relocated[0].person_id == adult.id
    assert relocated[0].related_ids == (child.id,)
    assert relocated[0].death_year == "1837"

    # The death is the child's now; the adult carries none.
    assert child.death_year == "1837"
    assert adult.death_year is None
    assert adult.birth_year == "10 Jan 1805"

    # The adult keeps the whole family it was holding -- the death left, the
    # marriages and children did not.
    assert sorted(graph.children_of(adult.id)) == sorted(
        [c.id for c in fixture["children"]], key=lambda pid: int(pid[1:]),
    )
    assert sorted(graph.spouses_of(adult.id)) == sorted(
        [fixture["wife"].id, fixture["second_wife"].id],
        key=lambda pid: int(pid[1:]),
    )
    assert graph._marriages[frozenset({adult.id, fixture["wife"].id})] == (
        "28 May 1857", "Neu Arcis",
    )
    assert graph._marriages[frozenset({adult.id, fixture["second_wife"].id})] == (
        "1876", "Neu Arcis",
    )
    # The child who owns the death keeps no family (it is a child).
    assert graph.children_of(child.id) == []
    assert graph.spouses_of(child.id) == []
    # Both identities carry a reviewable note; nothing was silently dropped.
    assert any("moved this person's stated death" in n for n in adult.notes)
    assert any("moved" in n and "stated death" in n for n in child.notes)


def test_borrowed_death_cleanup_is_idempotent():
    graph = PersonGraph()
    _ludwig_with_a_child_owner(graph)
    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    people_before = len(graph._people)
    edges_before = sorted(
        (rel.type, rel.person_a, rel.person_b) for rel in graph.relationships()
    )
    marriages_before = dict(graph._marriages)

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "relocate-death") == []
    assert _changes(changes, "withhold-death") == []
    assert len(graph._people) == people_before
    assert sorted(
        (rel.type, rel.person_a, rel.person_b) for rel in graph.relationships()
    ) == edges_before
    assert graph._marriages == marriages_before


# ---------------------------------------------------------------------------
# 2. No identifiable owner: withhold the death with a note, keep the person
# ---------------------------------------------------------------------------

def test_unidentified_death_owner_withholds_the_death_and_keeps_one_adult():
    graph = PersonGraph()
    adult = _person(
        graph, "Ludwig", "Kienholz",
        birth_year="10 Jan 1805", death_year="1837", sex="M",
    )
    fragment = _person(graph, "Ludwig", "Kienholz", suffix="dup")
    wife = _person(graph, "Christine", "Quellmoor", sex="F")
    _edge(graph, adult.id, wife.id, "spouse")
    graph.record_marriage(adult.id, wife.id, "28 May 1857", "Neu Arcis")
    child = _person(graph, "Christiana", "Kienholz", birth_year="15 Jul 1871")
    _edge(graph, adult.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    withheld = _changes(changes, "withhold-death")
    assert len(withheld) == 1
    assert withheld[0].reason == "death-after-family"
    assert withheld[0].person_id == adult.id
    assert withheld[0].death_year == "1837"
    assert _changes(changes, "relocate-death") == []

    # INV-03 shape: the fact is rejected, the person and the family stay.
    # The hollow same-named fragment then collapses into the adult, so the
    # shape ends as ONE adult holding the marriages and children with no 1837
    # death.
    assert fragment.id not in graph._people
    survivor = adult.id
    assert adult.birth_year == "10 Jan 1805"
    assert graph.children_of(survivor) == [child.id]
    assert graph.spouses_of(survivor) == [wife.id]
    survivor_person = graph._people[survivor]
    assert survivor_person.death_year is None
    note = next(n for n in survivor_person.notes if "withheld this person's stated death" in n)
    assert "1837" in note
    assert "no same-named identity" in note


def test_two_candidate_owners_are_not_guessed():
    graph = PersonGraph()
    adult = _person(
        graph, "Ludwig", "Kienholz",
        birth_year="10 Jan 1805", death_year="1837", sex="M",
    )
    first = _person(
        graph, "Ludwig", "Kienholz", suffix="1837", birth_year="1837", sex="M",
    )
    second = _person(
        graph, "Ludwig", "Kienholz", suffix="1836", birth_year="1836", sex="M",
    )
    wife = _person(graph, "Christine", "Quellmoor", sex="F")
    _edge(graph, adult.id, wife.id, "spouse")
    graph.record_marriage(adult.id, wife.id, "28 May 1857", "Neu Arcis")
    child = _person(graph, "Christiana", "Kienholz", birth_year="15 Jul 1871")
    _edge(graph, adult.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "relocate-death") == []
    withheld = _changes(changes, "withhold-death")
    assert len(withheld) == 1
    assert set(withheld[0].related_ids) == {first.id, second.id}
    assert first.death_year is None and second.death_year is None
    assert adult.death_year is None
    note = next(n for n in adult.notes if "withheld this person's stated death" in n)
    assert "2 same-named identities" in note


def test_death_only_a_few_years_before_the_family_is_left_alone():
    """A handful of years past a death is date noise (a posthumous birth, a
    mistyped year), not a borrowed death: only a one-generation gap is proof
    that the family cannot be the dead person's."""
    graph = PersonGraph()
    adult = _person(
        graph, "Ludwig", "Kienholz",
        birth_year="1805", death_year="1866", sex="M",
    )
    wife = _person(graph, "Christine", "Quellmoor", sex="F")
    _edge(graph, adult.id, wife.id, "spouse")
    graph.record_marriage(adult.id, wife.id, "1868", "Neu Arcis")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "relocate-death") == []
    assert _changes(changes, "withhold-death") == []
    assert adult.death_year == "1866"
    assert graph.spouses_of(adult.id) == [wife.id]


def test_child_edges_without_a_dated_marriage_leave_the_death_alone():
    """A death-event identity whose only family is bare child edges may be
    the wrong side of the contradiction: a child edge can be a name-only
    father cell borrowed from another person's register. Without a dated
    marriage naming this person as a participant, nothing is moved or
    withheld -- the death event stays on its own identity (the guard
    tests/test_death_move_identity_guard.py pins)."""
    graph = PersonGraph()
    adult = _person(
        graph, "Ludwig", "Kienholz", death_year="1861", sex="M",
    )
    first = _person(graph, "Christiana", "Kienholz", birth_year="1883")
    second = _person(graph, "Sophie", "Kienholz", birth_year="1888")
    _edge(graph, adult.id, first.id, "parent-child")
    _edge(graph, adult.id, second.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "relocate-death") == []
    assert _changes(changes, "withhold-death") == []
    assert adult.death_year == "1861"


def test_marriage_before_the_death_keeps_the_family_and_the_death():
    """A family with an event before the death is not the borrow shape: the
    person demonstrably lived part of it, so the rest is the ordinary
    chronological case for a human."""
    graph = PersonGraph()
    adult = _person(
        graph, "Ludwig", "Kienholz",
        birth_year="10 Jan 1805", death_year="1850", sex="M",
    )
    first_wife = _person(graph, "Christine", "Quellmoor", sex="F")
    _edge(graph, adult.id, first_wife.id, "spouse")
    graph.record_marriage(adult.id, first_wife.id, "1830", "Neu Arcis")
    _person(graph, "Ludwig", "Kienholz", suffix="1837", birth_year="1837", sex="M")
    child = _person(graph, "Christiana", "Kienholz", birth_year="1845")
    late = _person(graph, "Sophie", "Kienholz", birth_year="1880")
    _edge(graph, adult.id, child.id, "parent-child")
    _edge(graph, adult.id, late.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "relocate-death") == []
    assert _changes(changes, "withhold-death") == []
    assert adult.death_year == "1850"
    assert graph.spouses_of(adult.id) == [first_wife.id]


def test_lifespan_impossible_death_is_withheld_not_guessed():
    """A death 127 years after the stated birth cannot be that person's, and
    nothing in the graph says which same-named person owns it, so it is
    withheld with a note rather than moved."""
    graph = PersonGraph()
    adult = _person(
        graph, "Michael", "Kienholz",
        birth_year="1799", death_year="1926", sex="M",
    )
    first_wife = _person(graph, "Eva", "Quellmoor", sex="F")
    second_wife = _person(graph, "Justine", "Quellmoor", suffix="2", sex="F")
    _edge(graph, adult.id, first_wife.id, "spouse")
    _edge(graph, adult.id, second_wife.id, "spouse")
    first_child = _person(graph, "Michael", "Kienholz", suffix="1824", birth_year="1824")
    second_child = _person(graph, "Michael", "Kienholz", suffix="1847", birth_year="1847")
    _edge(graph, adult.id, first_child.id, "parent-child")
    _edge(graph, adult.id, second_child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    withheld = _changes(changes, "withhold-death")
    assert len(withheld) == 1
    assert withheld[0].reason == "death-beyond-lifespan"
    assert adult.death_year is None
    assert adult.birth_year == "1799"
    assert adult.id in graph._people
    note = next(n for n in adult.notes if "withheld this person's stated death" in n)
    assert "1926" in note
    # The family stays: only the impossible fact was rejected.
    assert len(graph.spouses_of(adult.id)) == 2
    assert len(graph.children_of(adult.id)) == 2
    assert _changes(graph.reconcile_family_consistency(_VARIANTS, _LOG), "withhold-death") == []


# ---------------------------------------------------------------------------
# 3. The coupled parent edge: a "child" older than the parent's own family
# ---------------------------------------------------------------------------

def _michael_coupled_parent(graph: PersonGraph, *, death_on_parent: bool):
    """The measured Michael shape: a mother whose children are born 1881-1892,
    and a same-named adult (b. 1799, two wives, children 1821-1849) attached
    as her child from a 1926 death row that names a different Michael."""
    mother = _person(graph, "Euphrosina", "Kienholz", sex="F")
    children = [
        _person(graph, "Wilhelm", "Kienholz", birth_year="1881"),
        _person(graph, "Sterbweiderich", "Kienholz", birth_year="1886"),
        _person(graph, "Gustav", "Kienholz", birth_year="1892"),
    ]
    for child in children:
        _edge(graph, mother.id, child.id, "parent-child")
    same_named = _person(
        graph, "Michael", "Kienholz",
        birth_year="1799",
        death_year="1926" if death_on_parent else None,
        sex="M",
    )
    first_wife = _person(graph, "Eva", "Quellmoor", suffix="1799", sex="F")
    second_wife = _person(graph, "Justine", "Quellmoor", suffix="1799", sex="F")
    _edge(graph, same_named.id, first_wife.id, "spouse")
    _edge(graph, same_named.id, second_wife.id, "spouse")
    for year in ("1821", "1824", "1847"):
        child = _person(
            graph, "Michael", "Kienholz", suffix=f"s{year}", birth_year=year,
        )
        _edge(graph, same_named.id, child.id, "parent-child")
    # The coupled edge, in the direction the corpus produced it: the mother's
    # row names a son Michael whose 1926 death belongs to a different man.
    _edge(graph, mother.id, same_named.id, "parent-child")
    return {"mother": mother, "same_named": same_named, "children": children}


def test_coupled_parent_edge_is_withheld_and_the_1926_record_stays_off_the_adult():
    graph = PersonGraph()
    fixture = _michael_coupled_parent(graph, death_on_parent=True)
    mother, same_named = fixture["mother"], fixture["same_named"]

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    # The edge is rejected (INV-03), both people stay.
    assert not _has_edge(graph, mother.id, same_named.id, "parent-child")
    assert mother.id in graph._people and same_named.id in graph._people
    withheld_edge = _changes(changes, "withhold-edge")
    assert len(withheld_edge) == 1
    assert withheld_edge[0].reason == "child-predates-parent-family"
    assert withheld_edge[0].person_id == same_named.id
    assert withheld_edge[0].related_ids == (mother.id,)
    assert any(
        "withheld the parent-child edge" in n and "1881" not in n
        for n in same_named.notes
    )

    # The 1926 record is not attached to the b.1799 adult; it survives only
    # as the withheld-death note naming its year.
    withheld_death = _changes(changes, "withhold-death")
    assert len(withheld_death) == 1
    assert withheld_death[0].reason == "death-beyond-lifespan"
    assert same_named.death_year is None
    assert same_named.birth_year == "1799"
    note = next(n for n in same_named.notes if "withheld this person's stated death" in n)
    assert "1926" in note

    # The adult keeps its own family untouched.
    assert len(graph.spouses_of(same_named.id)) == 2
    assert len(graph.children_of(same_named.id)) == 3
    assert len(graph.children_of(mother.id)) == 3


def test_coupled_parent_edge_is_withheld_when_the_death_is_not_on_the_adult():
    """The real export's shape: the lifespan check already kept the 1926 death
    off the b.1799 adult, so only the parent edge has to be rejected."""
    graph = PersonGraph()
    fixture = _michael_coupled_parent(graph, death_on_parent=False)
    mother, same_named = fixture["mother"], fixture["same_named"]

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "withhold-death") == []
    assert not _has_edge(graph, mother.id, same_named.id, "parent-child")
    withheld = _changes(changes, "withhold-edge")
    assert len(withheld) == 1
    assert withheld[0].reason == "child-predates-parent-family"
    assert same_named.death_year is None
    assert len(graph.children_of(same_named.id)) == 3
    assert len(graph.children_of(mother.id)) == 3


def test_coupled_parent_cleanup_is_idempotent():
    graph = PersonGraph()
    _michael_coupled_parent(graph, death_on_parent=True)
    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    people_before = len(graph._people)
    edges_before = sorted(
        (rel.type, rel.person_a, rel.person_b) for rel in graph.relationships()
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "withhold-edge") == []
    assert _changes(changes, "withhold-death") == []
    assert _changes(changes, "relocate-death") == []
    assert len(graph._people) == people_before
    assert sorted(
        (rel.type, rel.person_a, rel.person_b) for rel in graph.relationships()
    ) == edges_before


def test_child_within_the_parents_own_family_window_keeps_its_edge():
    """A child born inside the parent's own recorded childbearing window is
    not the coupled-parent shape: the arithmetic must stay silent."""
    graph = PersonGraph()
    mother = _person(graph, "Euphrosina", "Kienholz", sex="F")
    first = _person(graph, "Wilhelm", "Kienholz", birth_year="1881")
    second = _person(graph, "Gustav", "Kienholz", birth_year="1886")
    late = _person(graph, "Sterbweiderich", "Kienholz", birth_year="1884")
    for child in (first, second, late):
        _edge(graph, mother.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "withhold-edge") == []
    assert sorted(graph.children_of(mother.id)) == sorted(
        [c.id for c in (first, second, late)], key=lambda pid: int(pid[1:]),
    )


def test_child_without_a_birth_year_is_not_judged():
    """The coupled-parent arithmetic needs a stated birth on the child: a
    missing date is silence, never a rejection."""
    graph = PersonGraph()
    mother = _person(graph, "Euphrosina", "Kienholz", sex="F")
    first = _person(graph, "Wilhelm", "Kienholz", birth_year="1881")
    _edge(graph, mother.id, first.id, "parent-child")
    unknown = _person(graph, "Michael", "Kienholz")
    _edge(graph, mother.id, unknown.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "withhold-edge") == []
    assert _has_edge(graph, mother.id, unknown.id, "parent-child")


# ---------------------------------------------------------------------------
# 4. The ledger is name-free
# ---------------------------------------------------------------------------

def test_ledger_lines_for_both_cleanups_carry_ids_and_years_but_no_names(caplog):
    graph = PersonGraph()
    _ludwig_with_a_child_owner(graph)
    _michael_coupled_parent(graph, death_on_parent=True)

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph.reconcile_family_consistency(_VARIANTS, _LOG)

    lines = [
        record.getMessage()
        for record in caplog.records
        if "[family-consistency]" in record.getMessage()
    ]
    assert any("action=relocate-death" in line for line in lines)
    assert any("action=withhold-edge reason=child-predates-parent-family" in line
               for line in lines)
    for line in lines:
        assert "person=P" in line
        for name in ("Ludwig", "Kienholz", "Michael", "Euphrosina", "Christine",
                     "Wilhelm", "Sterbweiderich", "Gustav", "Christiana", "Sophie"):
            assert name not in line
        assert "synthetic-coupled" not in line and "example.invalid" not in line
