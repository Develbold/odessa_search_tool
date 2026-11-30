"""M075/S02/T02: pin the cross-year day/month-same duplicate collapse and
every refusal that must survive it.

``docs/open_tasks.md`` section 86 item 1 records one person written twice --
b. 18 Dec 1910 on his own sheet and b. 18 Dec 1911 on his father's children
list -- with the same recorded wife. The ordinary duplicate merge refuses any
pair whose stated birth YEARS differ (M060/S05), so the pair stayed two nodes.
T01 added the narrow licence inside ``PersonGraph._duplicate_merge_allowed``:
same day, same month, exactly one year of drift, and a shared recorded spouse.

These tests pin the contract through the public surface only --
``get_or_create_person`` / ``merge_person_attrs`` / ``add_relationship`` /
``reconcile_family_consistency`` -- never by touching private state:

* the licensed pair collapses to ONE node; both stated years survive in the
  statement store, exactly one is the winner (the losing year stays a
  reviewable non-winning claim) and a value-free review note records why;
* the collapse is reported in the change ledger and is idempotent -- a second
  reconcile neither re-splits nor repeats the note, and the shared spouse
  keeps exactly one edge to the survivor;
* a pair that differs in day, in month, in spouse, by more than the one-year
  threshold, in a stated birth place, or whose date is only partially stated
  still REFUSES, and neither node is altered;
* the fused-spouse generation marker still outranks the licence.

Every name is drawn from the committed synthetic pool in
``scripts/scan_personal_data.py`` (INV-05): the defect is name-agnostic and no
fixture here has a real-world referent.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table, normalize_place

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_cross_year_day_month")

_SURNAME = "Dornbrunn"
_GIVEN = "Karl"

_WIFE_GIVEN = "Elisabetha"
_WIFE_SURNAME = "Dornfeld"
_WIFE_BIRTH = "7 Mar 1914"
_OTHER_WIFE_GIVEN = "Johanna"
_OTHER_WIFE_SURNAME = "Braun"
_OTHER_WIFE_BIRTH = "2 Feb 1915"
# A wife a full generation older than the shared one: her stated year
# conflicts with _WIFE_BIRTH under CONFLICTING_YEAR_GAP_THRESHOLD, which is
# the fused-spouse marker's signal.
_OLD_WIFE_GIVEN = "Magdalena"
_OLD_WIFE_SURNAME = "Kienholz"
_OLD_WIFE_BIRTH = "20 Oct 1825"

_FIRST_DATE = "18 Dec 1910"
_SECOND_DATE = "18 Dec 1911"
# Two places that normalize to different spellings, chosen from the shipped
# place vocabulary (the curated groups are the only place comparison).
_FIRST_PLACE = "Arzis"
_SECOND_PLACE = "Friedenstal"

# The review note's value-free marker phrase; the test also asserts the note
# names no digit, so no stated year can leak into a tracked fixture.
_REVIEW_NOTE_MARKER = "one-year birth-date discrepancy"

_URL = "https://example.invalid/m075_cross_year.txt"


def _evidence() -> Evidence:
    return Evidence(
        document_url=_URL,
        search_name="",
        category="",
        snippet_text="synthetic row",
        pattern_name="synthetic",
    )


def _suffix_for(birth_year: str) -> str:
    """The identity suffix the crawl would derive for this stated date: its
    year, which is exactly what ``_canonical_identity_suffix`` indexes."""
    return birth_year.split()[-1]


def _person(
    graph: PersonGraph,
    given: str,
    surname: str,
    *,
    birth_year: str | None = None,
    birth_place: str | None = None,
    suffix: str | None = None,
):
    """Mint-or-reuse one identity and record its stated birth data."""
    person = graph.get_or_create_person(
        given, surname, _VARIANTS, 0, identity_suffix=suffix,
    )
    attrs: dict[str, str] = {}
    if birth_year is not None:
        attrs["birth_year"] = birth_year
    if birth_place is not None:
        attrs["birth_place"] = birth_place
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _marry(graph: PersonGraph, first, second) -> None:
    graph.add_relationship(Relationship(
        type="spouse",
        person_a=first.id,
        person_b=second.id,
        confidence=1.0,
        evidence=_evidence(),
    ))


def _cross_year_graph(
    first_date: str = _FIRST_DATE,
    second_date: str = _SECOND_DATE,
    *,
    first_place: str | None = None,
    second_place: str | None = None,
    share_wife: bool = True,
    other_wife: tuple[str, str, str] | None = None,
    old_wife: bool = False,
) -> PersonGraph:
    """Two same-named identities whose stated dates differ only by year,
    with the measured shape's shared recorded wife unless overridden."""
    graph = PersonGraph()
    first = _person(
        graph, _GIVEN, _SURNAME,
        birth_year=first_date, birth_place=first_place,
        suffix=_suffix_for(first_date),
    )
    second = _person(
        graph, _GIVEN, _SURNAME,
        birth_year=second_date, birth_place=second_place,
        suffix=_suffix_for(second_date),
    )
    wife = _person(graph, _WIFE_GIVEN, _WIFE_SURNAME, birth_year=_WIFE_BIRTH)
    _marry(graph, first, wife)
    if share_wife:
        _marry(graph, second, wife)
    if other_wife is not None:
        other = _person(
            graph, other_wife[0], other_wife[1], birth_year=other_wife[2],
        )
        _marry(graph, second, other)
    if old_wife:
        old = _person(
            graph, _OLD_WIFE_GIVEN, _OLD_WIFE_SURNAME, birth_year=_OLD_WIFE_BIRTH,
        )
        _marry(graph, second, old)
    return graph


def _subject_nodes(graph: PersonGraph):
    return [
        person for person in graph.people()
        if person.primary_given == _GIVEN and person.primary_surname == _SURNAME
    ]


def _node_with(graph: PersonGraph, given: str, surname: str):
    matches = [
        person for person in graph.people()
        if person.primary_given == given and person.primary_surname == surname
    ]
    assert len(matches) == 1, f"expected exactly one {given} {surname} node"
    return matches[0]


def _birth_year_claims(person) -> set[str]:
    return {
        statement.value
        for statement in person.statements.values()
        if statement.field == "birth_year"
    }


def _review_notes(person) -> list[str]:
    return [note for note in person.notes if _REVIEW_NOTE_MARKER in note]


@pytest.mark.parametrize(
    "first_date, second_date",
    [
        (_FIRST_DATE, _SECOND_DATE),
        (_SECOND_DATE, _FIRST_DATE),
    ],
)
def test_cross_year_same_day_month_shared_spouse_collapses_to_one_node(
    first_date: str, second_date: str,
) -> None:
    """The licensed shape: one node, both years kept, one winner, one note."""
    graph = _cross_year_graph(first_date, second_date)
    original_ids = {
        graph.person_stable_id(person) for person in _subject_nodes(graph)
    }
    assert len(original_ids) == 2, "the two identities start with distinct ids"

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    nodes = _subject_nodes(graph)
    assert len(nodes) == 1, "the cross-year day/month-same pair must collapse"
    survivor = nodes[0]

    # The collapse keeps one existing content id; it never mints a third.
    assert graph.person_stable_id(survivor) in original_ids

    # Both stated years survive as claims; exactly one of them wins.
    assert _birth_year_claims(survivor) == {_FIRST_DATE, _SECOND_DATE}
    winning = next(
        statement for statement in survivor.statements.values()
        if statement.statement_id == survivor.winner["birth_year"]
    )
    assert winning.value in {_FIRST_DATE, _SECOND_DATE}
    losing = _birth_year_claims(survivor) - {winning.value}
    assert len(losing) == 1, "the losing year must remain a non-winning claim"
    assert survivor.birth_year == winning.value
    assert survivor.birth_year != next(iter(losing))

    # One review note, value-free (INV-05): it names no stated year.
    notes = _review_notes(survivor)
    assert len(notes) == 1
    assert not any(character.isdigit() for character in notes[0])

    # The collapse is visible in the change ledger, attributed to the keeper.
    merges = [change for change in changes if change.reason == "duplicate-identity"]
    assert len(merges) == 1
    assert merges[0].person_id == survivor.id


def test_cross_year_merge_is_idempotent_and_keeps_one_spouse_edge() -> None:
    """A re-run neither re-splits the pair nor repeats the note, and the
    shared spouse ends up with exactly one edge -- to the survivor."""
    graph = _cross_year_graph()

    graph.reconcile_family_consistency(_VARIANTS, _LOG)
    survivor = _subject_nodes(graph)[0]
    wife = _node_with(graph, _WIFE_GIVEN, _WIFE_SURNAME)
    assert graph.spouses_of(wife.id) == [survivor.id]
    assert graph.spouses_of(survivor.id) == [wife.id]

    again = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert [change for change in again if change.reason == "duplicate-identity"] == []
    assert len(_subject_nodes(graph)) == 1
    assert len(_review_notes(survivor)) == 1
    assert graph.spouses_of(wife.id) == [survivor.id]


@pytest.mark.parametrize("second_date", ["19 Dec 1911", "18 Nov 1911"])
def test_differing_day_or_month_still_refuses(second_date: str) -> None:
    """A different day or month is a different stated date, not a typo."""
    graph = _cross_year_graph(second_date=second_date)

    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    nodes = _subject_nodes(graph)
    assert len(nodes) == 2
    assert {person.birth_year for person in nodes} == {_FIRST_DATE, second_date}
    assert not any(_review_notes(person) for person in nodes)


def test_different_spouse_still_refuses() -> None:
    """Same day/month and one year apart, but each wife is a different
    person: the only shared partner evidence is missing, so it refuses."""
    graph = _cross_year_graph(
        share_wife=False,
        other_wife=(_OTHER_WIFE_GIVEN, _OTHER_WIFE_SURNAME, _OTHER_WIFE_BIRTH),
    )

    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    nodes = _subject_nodes(graph)
    assert len(nodes) == 2
    assert {person.birth_year for person in nodes} == {_FIRST_DATE, _SECOND_DATE}
    assert not any(_review_notes(person) for person in nodes)


@pytest.mark.parametrize("second_date", ["18 Dec 1912", "18 Dec 1916"])
def test_wider_year_gap_still_refuses(second_date: str) -> None:
    """The licence is exactly one year wide; two or more is the M060/S05
    refusal, however well the day, month and spouse agree."""
    graph = _cross_year_graph(second_date=second_date)

    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert len(_subject_nodes(graph)) == 2


def test_contradicting_birth_place_still_refuses() -> None:
    """Same date apart from the year and the same wife, but two stated
    places that are not the same place: refuses."""
    # The fixture premise: the two places really do normalize apart.
    assert normalize_place(_FIRST_PLACE) != normalize_place(_SECOND_PLACE)
    graph = _cross_year_graph(
        first_place=_FIRST_PLACE, second_place=_SECOND_PLACE,
    )

    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert len(_subject_nodes(graph)) == 2


def test_partial_date_is_silence_not_agreement() -> None:
    """A month-and-year statement is not a complete date: it cannot agree on
    the day, so the pair is left as the M060/S05 refusal."""
    graph = _cross_year_graph(second_date="Dec 1911")

    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    nodes = _subject_nodes(graph)
    assert len(nodes) == 2
    assert {person.birth_year for person in nodes} == {_FIRST_DATE, "Dec 1911"}


def test_generation_conflicting_spouses_outrank_the_licence() -> None:
    """The licensed pair plus a second, generation-conflicting wife is the
    fused-spouse shape: the marker guard runs first and keeps the split."""
    graph = _cross_year_graph(old_wife=True)

    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    nodes = _subject_nodes(graph)
    assert len(nodes) == 2, "a generation-conflicting union must outrank the licence"
    assert {person.birth_year for person in nodes} == {_FIRST_DATE, _SECOND_DATE}
    assert not any(_review_notes(person) for person in nodes)
    # Neither recorded union was dropped by the refusal.
    wife = _node_with(graph, _WIFE_GIVEN, _WIFE_SURNAME)
    old_wife = _node_with(graph, _OLD_WIFE_GIVEN, _OLD_WIFE_SURNAME)
    assert any(wife.id in graph.spouses_of(person.id) for person in nodes)
    assert any(old_wife.id in graph.spouses_of(person.id) for person in nodes)
