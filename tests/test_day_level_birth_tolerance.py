"""M068/S03: the day-level birth tolerance behind a rollback flag.

``_birth_data_compatible`` compares two stated birth dates on
year+month+day, so two sheets that transcribe ONE birth with a day or month
discrepancy look like two people and the duplicate merge refuses the pair.
``day_level_birth_tolerance`` relaxes only the DATE component: the two dates
need agree on the YEAR, so a same-year day/month difference is compatible.

Pinned here over the real ``PersonGraph`` (synthetic names only, INV-05):

1. a same-year different-day pair merges as ``reason=duplicate-identity``
   with the tolerance on;
2. ``day_level_birth_tolerance=False`` refuses the same pair exactly as
   pre-S03 (the flag is the rollback);
3. a different-year pair still refuses even with the tolerance on -- the
   tolerance never widens years;
4. a place conflict still refuses even with the tolerance on -- the place
   comparison is unaffected;
5. a same-year day-differing pair carrying a fused-spouse marker stays split
   -- the marker guard runs before the birth comparison and outranks the
   tolerance.

Every name and place here comes from the committed synthetic pool
(Mustermann / Heidegrund / Lichtenfeld / Alt Arcis / Sarata / Dornbrunn /
Vennhorst / Zimmer).
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_day_level_birth_tolerance")
_URL = "https://example.invalid/synthetic-day-level-birth.txt"

GIVEN, SURNAME = "Gerhard", "Heidegrund"
PLACE = "Alt Arcis"
OTHER_PLACE = "Sarata"
WIFE = ("Katharina", "Lichtenfeld")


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


def _link(graph: PersonGraph, a_id: str, b_id: str, *, rel_type="parent-child") -> None:
    graph.add_relationship(Relationship(
        type=rel_type,
        person_a=a_id,
        person_b=b_id,
        confidence=0.9,
        evidence=_evidence(),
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


def _day_differing_pair(
    *, duplicate_year: str = "14 Mar 1880",
    keeper_place: str = PLACE, duplicate_place: str = PLACE,
    with_duplicate_family: bool = False,
):
    """One birth transcription of a person, restated by a second sheet with a
    differing day within the SAME year. The keeper holds the family; the
    restatement is hollow apart from its birth reading."""
    graph = PersonGraph()
    keeper = _person(
        graph, GIVEN, SURNAME,
        birth_year="1 Jan 1880", birth_place=keeper_place, sex="M",
    )
    wife = _person(graph, *WIFE, birth_year="1884", sex="F")
    _link(graph, keeper.id, wife.id, rel_type="spouse")
    for given, year in (("Marta", "1903"), ("Christiana", "1905")):
        child = _person(graph, given, SURNAME, suffix=year, birth_year=year)
        _link(graph, keeper.id, child.id)

    duplicate = _person(
        graph, GIVEN, SURNAME, suffix="sheet2",
        birth_year=duplicate_year, birth_place=duplicate_place, sex="M",
    )
    if with_duplicate_family:
        other_wife = _person(graph, "Rosina", "Lichtenfeld", suffix="other",
                             birth_year="1886", sex="F")
        _link(graph, duplicate.id, other_wife.id, rel_type="spouse")
    return graph, keeper, duplicate


# ---------------------------------------------------------------------------
# 1. Same year, different day -> merges with the tolerance on
# ---------------------------------------------------------------------------

def test_same_year_different_day_merges_with_tolerance_on():
    graph, keeper, duplicate = _day_differing_pair()

    # The default (rollback) reading is the pre-S03 refusal ...
    assert graph._birth_data_compatible(keeper.id, duplicate.id) is False
    # ... and the tolerance relaxes only the date component.
    assert graph._birth_data_compatible(
        keeper.id, duplicate.id, day_level_birth_tolerance=True,
    ) is True
    assert graph._duplicate_merge_allowed(
        keeper.id, duplicate.id, [keeper.id, duplicate.id],
        day_level_birth_tolerance=True,
    ) is True

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    merges = _merges(changes)
    assert len(merges) == 1, [change.action for change in changes]
    assert merges[0].person_id == keeper.id
    assert merges[0].related_ids == (duplicate.id,)
    survivors = _survivors(graph, GIVEN, SURNAME)
    assert [person.id for person in survivors] == [keeper.id]
    # The survivor keeps the family the transcription never had.
    assert graph.children_of(keeper.id)
    assert graph.spouses_of(keeper.id)


def test_merge_ledger_line_is_name_free(caplog):
    graph, keeper, duplicate = _day_differing_pair()

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph.reconcile_family_consistency(VARIANTS, _LOG)

    lines = [
        record.getMessage() for record in caplog.records
        if "action=merge-identity" in record.getMessage()
        and "reason=duplicate-identity" in record.getMessage()
    ]
    assert len(lines) == 1, lines
    line = lines[0]
    for forbidden in (GIVEN, SURNAME, PLACE, "example.invalid"):
        assert forbidden not in line, line


# ---------------------------------------------------------------------------
# 2. The rollback restores the pre-S03 refusal exactly
# ---------------------------------------------------------------------------

def test_flag_off_refuses_the_same_pair():
    graph, keeper, duplicate = _day_differing_pair()

    assert graph._duplicate_merge_allowed(
        keeper.id, duplicate.id, [keeper.id, duplicate.id],
        day_level_birth_tolerance=False,
    ) is False

    changes = graph.reconcile_family_consistency(
        VARIANTS, _LOG, day_level_birth_tolerance=False,
    )

    assert _merges(changes) == []
    assert {person.id for person in _survivors(graph, GIVEN, SURNAME)} == {
        keeper.id, duplicate.id,
    }


# ---------------------------------------------------------------------------
# 3. The tolerance never widens years
# ---------------------------------------------------------------------------

def test_different_year_still_refuses_with_tolerance_on():
    graph, keeper, duplicate = _day_differing_pair(duplicate_year="14 Mar 1882")

    assert graph._birth_data_compatible(
        keeper.id, duplicate.id, day_level_birth_tolerance=True,
    ) is False
    assert graph._duplicate_merge_allowed(
        keeper.id, duplicate.id, [keeper.id, duplicate.id],
        day_level_birth_tolerance=True,
    ) is False

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _merges(changes) == []
    assert {person.id for person in _survivors(graph, GIVEN, SURNAME)} == {
        keeper.id, duplicate.id,
    }


# ---------------------------------------------------------------------------
# 4. The place comparison is unaffected by the date tolerance
# ---------------------------------------------------------------------------

def test_place_conflict_still_refuses_with_tolerance_on():
    graph, keeper, duplicate = _day_differing_pair(duplicate_place=OTHER_PLACE)

    assert graph._birth_data_compatible(
        keeper.id, duplicate.id, day_level_birth_tolerance=True,
    ) is False
    assert graph._duplicate_merge_allowed(
        keeper.id, duplicate.id, [keeper.id, duplicate.id],
        day_level_birth_tolerance=True,
    ) is False

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _merges(changes) == []
    assert {person.id for person in _survivors(graph, GIVEN, SURNAME)} == {
        keeper.id, duplicate.id,
    }


# ---------------------------------------------------------------------------
# 5. The fused-spouse marker outranks the tolerance
# ---------------------------------------------------------------------------

def test_fused_spouse_pair_stays_split_despite_day_tolerance():
    graph = PersonGraph()
    keeper = _person(graph, "Karl", "Dornbrunn", birth_year="1 Jan 1850")
    duplicate = _person(
        graph, "Karl", "Dornbrunn", suffix="gen", birth_year="14 Mar 1850",
    )
    older = _person(graph, "Katharina", "Vennhorst", birth_year="1854")
    younger = _person(graph, "Katharina", "Zimmer", birth_year="1878")
    _link(graph, keeper.id, older.id, rel_type="spouse")
    _link(graph, duplicate.id, younger.id, rel_type="spouse")

    # The dates alone would be tolerated ...
    assert graph._birth_data_compatible(
        keeper.id, duplicate.id, day_level_birth_tolerance=True,
    ) is True
    # ... but the marker guard runs first and keeps the two generations apart.
    assert graph._holds_fused_spouse_evidence(keeper.id, duplicate.id) is True
    assert graph._duplicate_merge_allowed(
        keeper.id, duplicate.id, [keeper.id, duplicate.id],
        day_level_birth_tolerance=True,
    ) is False

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _merges(changes) == []
    assert {person.id for person in _survivors(graph, "Karl", "Dornbrunn")} == {
        keeper.id, duplicate.id,
    }
    assert graph.spouses_of(keeper.id) == [older.id]
    assert graph.spouses_of(duplicate.id) == [younger.id]
