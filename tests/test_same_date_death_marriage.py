"""Same-date death+marriage retraction (M091: the d./m. transcription error).

One grandparent row transcribed as "d. 7 Jan 1910" in one sheet and
"m. 7 Jan 1910" in another states the SAME full date as both a death and a
marriage. A person cannot die and marry on one day, so one reading is a
transcription error -- and the marriage is the one the person's own children
corroborate (born after it). ``PersonGraph.reconcile_family_consistency`` now
withholds that death, so the deferred parent-child claims restore.

The gate is narrow: a single-statement death whose FULL date (year + month +
day) equals a recorded marriage's full date. A year-only overlap is ordinary
source noise, and a death restated by a second document is corroborated and
never outvoted.

All names are drawn from the committed synthetic pool (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence, FactSource
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_same_date_death_marriage")


def _person(graph, given, surname, **attrs):
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0)
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _source(doc):
    return FactSource(doc, "synthetic row")


def _run(graph):
    changes = []
    graph._retract_same_date_death_as_marriage(changes, _LOG)
    return changes


def _withheld(changes):
    return [
        c for c in changes
        if c.action == "withhold-death" and c.reason == "same-date-as-marriage"
    ]


def _child(graph, parent_id, given, surname, birth_year):
    child = _person(graph, given, surname, birth_year=birth_year)
    graph.add_relationship(Relationship(
        type="parent-child", person_a=parent_id, person_b=child.id,
        confidence=0.85,
        evidence=Evidence(document_url="https://example.invalid/p.txt",
                          search_name="", category="", snippet_text="",
                          pattern_name="pcf"),
    ))
    return child


def test_same_full_date_death_and_marriage_withholds_the_death():
    graph = PersonGraph()
    person = _person(graph, "Karl", "Tannberg", death_year="7 Jan 1910", death_place="Kloestitz")
    spouse = _person(graph, "Maria", "Dornbrunn", birth_year="1885")
    graph.record_marriage(person.id, spouse.id, "7 Jan 1910", "Kloestitz")
    _child(graph, person.id, "Anna", "Tannberg", "1912")

    changes = _run(graph)

    assert graph.get_person(person.id).death_year is None, (
        "a death on the same full date as the person's own marriage is a "
        "d./m. transcription error and must be withheld"
    )
    assert len(_withheld(changes)) == 1
    assert _withheld(changes)[0].person_id == person.id
    assert _withheld(changes)[0].death_year == "1910"


def test_same_date_death_and_marriage_without_a_post_date_child_is_not_withheld():
    """No child born after the date means the 'married' reading is not
    corroborated; the d./m. ambiguity is left for a human."""
    graph = PersonGraph()
    person = _person(graph, "Karl", "Tannberg", death_year="7 Jan 1910", death_place="Kloestitz")
    spouse = _person(graph, "Maria", "Dornbrunn", birth_year="1885")
    graph.record_marriage(person.id, spouse.id, "7 Jan 1910", "Kloestitz")

    changes = _run(graph)

    assert graph.get_person(person.id).death_year == "7 Jan 1910"
    assert _withheld(changes) == []


def test_year_only_death_does_not_match_a_full_date_marriage():
    graph = PersonGraph()
    person = _person(graph, "Karl", "Tannberg", death_year="1910")
    spouse = _person(graph, "Maria", "Dornbrunn", birth_year="1885")
    graph.record_marriage(person.id, spouse.id, "7 Jan 1910", "Kloestitz")

    changes = _run(graph)

    assert graph.get_person(person.id).death_year == "1910"
    assert _withheld(changes) == []


def test_different_full_dates_do_not_withhold():
    graph = PersonGraph()
    person = _person(graph, "Karl", "Tannberg", death_year="8 Jan 1910", death_place="Kloestitz")
    spouse = _person(graph, "Maria", "Dornbrunn", birth_year="1885")
    graph.record_marriage(person.id, spouse.id, "7 Jan 1910", "Kloestitz")

    changes = _run(graph)

    assert graph.get_person(person.id).death_year == "8 Jan 1910"
    assert _withheld(changes) == []


def test_corroborated_death_is_not_withdrawn():
    """A death restated by a second document is corroborated; the same-date
    marriage cannot outvote it by coincidence."""
    graph = PersonGraph()
    person = _person(
        graph, "Karl", "Tannberg",
        death_year="7 Jan 1910", death_place="Kloestitz",
        fact_sources={"death_year": _source("https://example.invalid/a.txt")},
    )
    graph.merge_person_attrs(
        person.id,
        death_year="7 Jan 1910",
        fact_sources={"death_year": _source("https://example.invalid/b.txt")},
    )
    spouse = _person(graph, "Maria", "Dornbrunn", birth_year="1885")
    graph.record_marriage(person.id, spouse.id, "7 Jan 1910", "Kloestitz")

    changes = _run(graph)

    assert graph.get_person(person.id).death_year == "7 Jan 1910"
    assert _withheld(changes) == []


def test_reconcile_calls_the_same_date_retraction():
    """The d./m. retraction is wired into the consistency pass, not just the
    sub-pass (the call is what the reviewer flagged as untested)."""
    graph = PersonGraph()
    person = _person(graph, "Karl", "Tannberg", death_year="7 Jan 1910", death_place="Kloestitz")
    spouse = _person(graph, "Maria", "Dornbrunn", birth_year="1885")
    graph.record_marriage(person.id, spouse.id, "7 Jan 1910", "Kloestitz")
    _child(graph, person.id, "Anna", "Tannberg", "1912")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert graph.get_person(person.id).death_year is None
    assert any(
        c.action == "withhold-death" and c.reason == "same-date-as-marriage"
        for c in changes
    )
