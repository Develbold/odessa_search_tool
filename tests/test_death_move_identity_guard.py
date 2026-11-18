"""The death-move parent harvest requires positive birth-data agreement.

Reproduction (M060/S02): an adult ``Gottlieb`` death-event node with an 1861
Sterbweideenstal death and children born 1883/1888 is impossible for one person, so
the post-crawl pass looks for the parent whose recorded origin matches the
death remark. A *different*, same-named ``Gottlieb`` (b.1914) carries a father
``Johann`` b.1882 Sterbweideenstal. Before the guard, the harvest borrowed that
unrelated child's parent just because the two Gottliebs were same-named and
both stated no birth year -- a missing datum counted as agreement -- and the
1861 death then matched Johann's Sterbweideenstal birth place and moved onto him.

``PersonGraph._same_name_parent_candidates`` now requires the two same-named
identities to POSITIVELY agree on at least one stated birth datum (same
extracted year, or ``normalize_place``-equal birth place). These tests pin the
reproduction (no move) and the legitimate positive-duplicate harvest the
Peter-Siedkamp two-generation regression depends on (move still fires).

Every name here is from the committed synthetic pool (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_death_move_identity_guard")
_URL = "https://example.invalid/synthetic-death-move.txt"


def _person(graph: PersonGraph, given: str, surname: str, *, suffix=None, **attrs):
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
# Reproduction: a same-named child's father must not receive the death
# ---------------------------------------------------------------------------

def test_death_of_an_adult_never_moves_onto_a_same_named_childs_father():
    graph = PersonGraph()
    # The death-event identity: adult Gottlieb, death 1861 Sterbweideenstal, with
    # children born long after the death.
    adult = _person(
        graph, "Gottlieb", "Kienholz", suffix="adult",
        death_year="28 Dec 1861", death_place="Sterbweideenstal", sex="M",
    )
    children = [
        _person(graph, "Christina", "Kienholz", suffix="1883", birth_year="1883", sex="F"),
        _person(graph, "Magdalene", "Kienholz", suffix="1888", birth_year="1888", sex="F"),
    ]
    for child in children:
        _edge(graph, adult.id, child.id, "parent-child")
    # A stated Sterbweideenstal birth place so the same-name group has more than
    # one data-bearing identity: the duplicate merge must not be the thing
    # under test here, and this is the state that also keeps the harvest
    # from silently succeeding.
    adult.birth_place = "Sterbweideenstal"

    # The unrelated same-named Gottlieb: born 1914, no birth year on the
    # child's own identity, whose father Johann b.1882 was born exactly where
    # the 1861 death is recorded. The missing birth year on the child is the
    # datum the old compatible check treated as agreement.
    child_1914 = _person(
        graph, "Gottlieb", "Kienholz", suffix="1914", sex="M",
    )
    johann = _person(
        graph, "Johann", "Kienholz", suffix="1882",
        birth_year="1882", birth_place="Sterbweideenstal", sex="M",
    )
    _edge(graph, johann.id, child_1914.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    # The 1861 death is never reassigned to Johann nor to the b.1914 child.
    moves = _changes(changes, "reassign-death")
    assert moves == [], moves
    assert johann.death_year is None and johann.death_place is None
    assert child_1914.death_year is None
    # It stays on its own death-event identity (or is withheld), never moved.
    assert adult.death_year is not None and "1861" in adult.death_year
    assert adult.death_place == "Sterbweideenstal"


def test_same_named_identity_without_shared_birth_data_yields_no_parents():
    graph = PersonGraph()
    subject = _person(graph, "Gottlieb", "Kienholz", suffix="subject", sex="M")
    other = _person(graph, "Gottlieb", "Kienholz", suffix="other", sex="M")
    stranger = _person(graph, "Johann", "Kienholz", suffix="1882", sex="M")
    _edge(graph, stranger.id, other.id, "parent-child")

    assert subject.id in graph._people
    assert graph._same_name_parent_candidates(subject.id, _VARIANTS) == set()


def test_same_named_identity_with_a_shared_birth_year_yields_its_parents():
    graph = PersonGraph()
    subject = _person(
        graph, "Gottlieb", "Kienholz", suffix="subject", birth_year="1844",
    )
    other = _person(
        graph, "Gottlieb", "Kienholz", suffix="1844", birth_year="15 May 1844",
    )
    father = _person(graph, "Peter", "Kienholz", suffix="1809", sex="M")
    _edge(graph, father.id, other.id, "parent-child")

    assert graph._same_name_parent_candidates(subject.id, _VARIANTS) == {father.id}


def test_own_recorded_parents_are_always_included():
    graph = PersonGraph()
    subject = _person(graph, "Gottlieb", "Kienholz", suffix="subject")
    father = _person(graph, "Peter", "Kienholz", suffix="1809", sex="M")
    _edge(graph, father.id, subject.id, "parent-child")

    assert graph._same_name_parent_candidates(subject.id, _VARIANTS) == {father.id}


# ---------------------------------------------------------------------------
# Observability: the withheld borrow is visible in the name-free ledger
# ---------------------------------------------------------------------------

def test_withheld_parent_borrow_writes_a_name_free_ledger_line(caplog):
    graph = PersonGraph()
    adult = _person(
        graph, "Gottlieb", "Kienholz", suffix="adult",
        death_year="28 Dec 1861", death_place="Sterbweideenstal",
        birth_place="Sterbweideenstal", sex="M",
    )
    child = _person(graph, "Christina", "Kienholz", suffix="1883", birth_year="1883")
    _edge(graph, adult.id, child.id, "parent-child")
    other = _person(graph, "Gottlieb", "Kienholz", suffix="other", sex="M")
    johann = _person(
        graph, "Johann", "Kienholz", suffix="1882",
        birth_year="1882", birth_place="Sterbweideenstal", sex="M",
    )
    _edge(graph, johann.id, other.id, "parent-child")

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph.reconcile_family_consistency(_VARIANTS, _LOG)

    ledger = [
        record.getMessage()
        for record in caplog.records
        if "[family-consistency]" in record.getMessage()
    ]
    withheld = [
        line for line in ledger if "action=withhold-parent-borrow" in line
    ]
    assert withheld, ledger
    assert any("reason=no-shared-birth-datum" in line for line in withheld)
    for line in withheld:
        assert "person=P" in line and "related=P" in line
        for name in ("Gottlieb", "Kienholz", "Johann", "Sterbweideenstal"):
            assert name not in line
        assert "http" not in line.lower()


# ---------------------------------------------------------------------------
# The legitimate positive-duplicate harvest must still move the death
# ---------------------------------------------------------------------------

def test_positive_duplicate_parent_harvest_still_moves_the_death():
    """The Peter-Siedkamp shape at graph level: the b.1844 Peter states the 1864
    death and a child later than it, and his b.1844 duplicate is the only
    holder of the parent edge to the b.1809 father whose recorded origin
    matches the death remark. The two identities agree on the stated birth
    year, so the harvest must still read that father and the death must
    move to him.

    The two suffixes are deliberately NOT birth years: ``identity_suffix``
    is canonicalized to the stated year (``_canonical_identity_suffix``), so
    suffixes ``"1844"`` and ``"1844-duplicate"`` hash to the same index key
    and ``get_or_create_person`` returns ONE identity. That collapse makes
    the father the son's own recorded parent, so the test would assert the
    trivial path and silently stop pinning the borrow. Non-year suffixes
    keep the two identities apart while their merged birth data still
    positively agrees, which is the state the harvest exists for."""
    graph = PersonGraph()
    father = _person(
        graph, "Peter", "Kienholz", suffix="1809",
        birth_year="15 May 1809", birth_place="Sarata", sex="M",
    )
    son = _person(
        graph, "Peter", "Kienholz", suffix="death-row",
        birth_year="15 May 1844",
        death_year="28 Dec 1864", death_place="Sarata", sex="M",
    )
    duplicate = _person(
        graph, "Peter", "Kienholz", suffix="family-sheet",
        birth_year="15 May 1844", sex="M",
    )
    child = _person(graph, "Gottlieb", "Kienholz", birth_year="12 Mar 1868")
    _edge(graph, father.id, duplicate.id, "parent-child")
    _edge(graph, son.id, child.id, "parent-child")

    # Three distinct identities, and the son owns no parent edge of its own:
    # the father is only visible through the duplicate, so this assertion
    # fails if the positive-agreement gate stops borrowing.
    assert len({father.id, son.id, duplicate.id}) == 3
    assert graph.parents_of(son.id) == []
    assert graph._same_name_parent_candidates(son.id, _VARIANTS) == {father.id}

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert son.death_year is None and son.death_place is None
    assert father.death_year == "28 Dec 1864"
    assert father.death_place == "Sarata"
    moves = _changes(changes, "reassign-death")
    assert len(moves) == 1, moves
    assert moves[0].person_id == son.id
    assert moves[0].related_ids == (father.id,)
    # The duplicate merge folds the family-sheet identity into the survivor,
    # so the father edge lands on the son -- the legitimate family structure
    # the harvest must preserve, not drop.
    assert _has_edge(graph, father.id, son.id, "parent-child")
