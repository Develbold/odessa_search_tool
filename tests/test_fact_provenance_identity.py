"""Provenance guard: a fact may only describe the person its own source row
names (M060/S02).

Extraction is the layer that decides who a document row is about, and it is
correct on the recorded reproduction (``bes186xd`` yields the 1861 death only
for subject Gottlieb). The misattribution M060 fixes is a post-crawl move
(``PersonGraph._reassign_impossible_death_events``, guarded in T01), but a
future path could merge a ``PersonFact`` whose own cited source row names a
different person. This module pins the defence in depth:
``PersonFact.row_name_is_fact_subject`` marks a fact built from a row's own
name cell, and ``crawl.process_search_hit`` compares that row's leading
``Surname, Given`` cell against the fact's canonical identity before merging.
A mismatch withholds the fact's vital fields (the person node stays, with an
INV-03 note) and records one name-free ledger line. Parent-cell facts are
exempt by construction: their evidence row is the child's row.

Every name here is from the committed synthetic pool (INV-05); the tests use
stubbed/synthetic document text only.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.extraction import ExtractionResult, PersonFact
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_fact_provenance_identity")
_URL = "https://example.invalid/synthetic-provenance.txt"

# Synthetic register-shaped source lines: a death row naming Gottlieb, and
# the same event written for Johann. The leading ``Surname, Given`` cell is
# followed by the register's own column gutter (2+ spaces).
_DEATH_ROW_NAMING_GOTTLIEB = (
    "Kienholz, Gottlieb            28 Dec 1861 Sterbweideenstal"
)
_DEATH_ROW_NAMING_JOHANN = (
    "Kienholz, Johann              28 Dec 1861 Sterbweideenstal"
)


def _subject(graph: PersonGraph, given: str = "Johann", surname: str = "Kienholz"):
    return graph.get_or_create_person(given, surname, _VARIANTS, 0)


def _process_hit(
    graph: PersonGraph,
    person,
    extraction: ExtractionResult,
    monkeypatch,
    *,
    given: str = "Johann",
    surname: str = "Kienholz",
    text: str = "",
) -> None:
    """Run the real ``process_search_hit`` against a stubbed extraction
    result, so the person-facts loop under test is the shipping one."""
    monkeypatch.setattr(crawl, "extract_relatives", lambda *a, **k: extraction)
    crawl.process_search_hit(
        graph, person, given, surname, text, _URL, 0, None, _VARIANTS, _LOG,
    )


def _withhold_notes(person) -> list[str]:
    return [note for note in person.notes if note.startswith("Withheld ")]


# ---------------------------------------------------------------------------
# 1. A death row naming Gottlieb never lands on Johann
# ---------------------------------------------------------------------------

def test_death_row_naming_another_person_never_lands_on_the_subject(
    monkeypatch, caplog,
):
    graph = PersonGraph()
    person = _subject(graph)
    poisoned = PersonFact(
        raw_name="Johann Kienholz",
        death_year="28 Dec 1861",
        death_place="Sterbweideenstal",
        document_url=_URL,
        evidence={
            "death_year": _DEATH_ROW_NAMING_GOTTLIEB,
            "death_place": _DEATH_ROW_NAMING_GOTTLIEB,
        },
    )

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        _process_hit(graph, person, ExtractionResult(person_facts=[poisoned]), monkeypatch)

    # The source row names Gottlieb, so none of its death data may reach
    # Johann -- and the guard's own comparison must not be satisfied by the
    # fact's name alone.
    assert person.death_year is None
    assert person.death_place is None
    assert "death_year" not in person.fact_provenance
    assert "death_place" not in person.fact_provenance


# ---------------------------------------------------------------------------
# 2. A row that does name the fact's subject still merges
# ---------------------------------------------------------------------------

def test_matching_row_still_merges(monkeypatch):
    graph = PersonGraph()
    person = _subject(graph)
    honest = PersonFact(
        raw_name="Johann Kienholz",
        death_year="28 Dec 1861",
        death_place="Sterbweideenstal",
        document_url=_URL,
        evidence={
            "death_year": _DEATH_ROW_NAMING_JOHANN,
            "death_place": _DEATH_ROW_NAMING_JOHANN,
        },
    )

    _process_hit(graph, person, ExtractionResult(person_facts=[honest]), monkeypatch)

    assert person.death_year == "28 Dec 1861"
    assert person.death_place == "Sterbweideenstal"
    assert person.fact_provenance["death_year"].document_url == _URL
    assert person.fact_provenance["death_year"].evidence_text == _DEATH_ROW_NAMING_JOHANN
    assert _withhold_notes(person) == []


# ---------------------------------------------------------------------------
# 3. A parent-cell fact is exempt (its evidence row is the child's)
# ---------------------------------------------------------------------------

def test_parent_cell_sex_fact_is_unaffected(monkeypatch):
    graph = PersonGraph()
    # The Father column's sex fact for Johann, cited from Gottlieb's row --
    # the register's normal shape: the row names the child, the fact names
    # the parent.
    parent_cell_fact = PersonFact(
        raw_name="Johann Kienholz",
        sex="M",
        document_url=_URL,
        evidence={"sex": _DEATH_ROW_NAMING_GOTTLIEB},
        row_name_is_fact_subject=False,
    )
    johann = _subject(graph)

    _process_hit(
        graph, johann, ExtractionResult(person_facts=[parent_cell_fact]), monkeypatch,
    )

    assert johann.sex == "M"
    assert _withhold_notes(johann) == []


def test_parent_cell_flag_is_false_for_a_register_parent_fact():
    """The register's parent-cell PersonFact carries the False flag (the
    only construction site that is not a row's own mention)."""
    from odessa_tool.registers import register_candidates

    result = register_candidates(
        _DEATH_REGISTER_DOC, "Otto", "Weber", _URL,
        subject_birth_year=None, subject_birth_place=None,
    )
    flags = {
        (fact.raw_name, fact.row_name_is_fact_subject) for fact in result.person_facts
    }
    assert ("Otto Weber", True) in flags
    assert ("Sterbweiderich Weber", False) in flags


# ---------------------------------------------------------------------------
# 4. INV-03: the person node survives, with a note naming field and source
# ---------------------------------------------------------------------------

def test_person_node_survives_with_a_field_and_source_note(monkeypatch):
    graph = PersonGraph()
    person = _subject(graph)
    existing_id = person.id
    poisoned = PersonFact(
        raw_name="Johann Kienholz",
        death_year="28 Dec 1861",
        death_place="Sterbweideenstal",
        document_url=_URL,
        evidence={"death_year": _DEATH_ROW_NAMING_GOTTLIEB},
    )

    _process_hit(graph, person, ExtractionResult(person_facts=[poisoned]), monkeypatch)

    kept = graph.get_person(existing_id)
    assert kept is not None, "the person node must never be dropped (INV-03)"
    assert kept.primary_given == "Johann" and kept.primary_surname == "Kienholz"
    notes = _withhold_notes(kept)
    assert len(notes) == 1, kept.notes
    assert "death_year" in notes[0]
    assert _URL in notes[0]


def test_withheld_fact_writes_a_name_free_ledger_line(monkeypatch, caplog):
    graph = PersonGraph()
    person = _subject(graph)
    poisoned = PersonFact(
        raw_name="Johann Kienholz",
        death_year="28 Dec 1861",
        death_place="Sterbweideenstal",
        document_url=_URL,
        evidence={
            "death_year": _DEATH_ROW_NAMING_GOTTLIEB,
            "death_place": _DEATH_ROW_NAMING_GOTTLIEB,
        },
    )

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        _process_hit(graph, person, ExtractionResult(person_facts=[poisoned]), monkeypatch)

    ledger = [
        record.getMessage()
        for record in caplog.records
        if "[fact-provenance]" in record.getMessage()
    ]
    withheld = [line for line in ledger if "action=withhold" in line]
    assert withheld, ledger
    line = withheld[0]
    assert "reason=source-row-names-other-person" in line
    assert "person=" + person.id in line
    assert "fields=death_year,death_place" in line
    for name in ("Gottlieb", "Kienholz", "Johann", "Sterbweideenstal"):
        assert name not in line
    assert "http" not in line.lower()


# ---------------------------------------------------------------------------
# 5. Real register extraction still merges (the guard must not misfire)
# ---------------------------------------------------------------------------

_DEATH_REGISTER_DOC = "\n".join([
    "Neu Arcis Death Records, 1850-1860 (R. Vennhaus)",
    "",
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge",
    "Weber, Sterbweiderich             29 Sep 1853 Arzis         Sterbweiderich       "
    "Mueller, Christina      1766533/1 14",
    "Weber, Otto                   2 Mar 1854 Arzis         Sterbweiderich       "
    "Mueller, Christina      1766533/1 14",
    "Weber, Amalie                14 Nov 1855 Arzis         Sterbweiderich       "
    "Mueller, Christina      1766533/1 14",
    "Dornbrunn, Jakob             28 Dec 1856 Arzis         Adam            "
    "Quellmoor, Eva          1766532/1 109",
    "Steinmark, Magdalene         18 Jan 1858 Arzis         Sterbweiderich       "
    "Quellenfeld, Christiana 2766533/1 14",
]) + "\n"


def test_real_register_death_row_still_merges_and_parent_sex_lands():
    """Through the real parser: the subject's own death row merges (the
    guard sees its leading cell name the subject), while the Father column's
    parent-cell sex fact -- cited from rows naming other people -- still
    lands on the father."""
    graph = PersonGraph()
    otto = _subject(graph, "Otto", "Weber")

    crawl.process_search_hit(
        graph, otto, "Otto", "Weber",
        _DEATH_REGISTER_DOC, _URL, 0, None, _VARIANTS, _LOG,
    )

    assert otto.death_year == "2 Mar 1854"
    assert otto.death_place == "Arzis"
    assert _withhold_notes(otto) == []

    father = next(
        person for person in graph.people()
        if person.primary_given == "Sterbweiderich" and person.primary_surname == "Weber"
    )
    assert father.sex == "M", father.notes
    assert _withhold_notes(father) == []


def test_unparseable_leading_cell_is_not_agreement(monkeypatch):
    """A row whose leading cell does not parse is silence, not a mismatch:
    the guard cannot act on it, so the fact merges (the same rule the
    birth-data agreement test applies to a missing datum)."""
    graph = PersonGraph()
    person = _subject(graph)
    fact = PersonFact(
        raw_name="Johann Kienholz",
        sex="M",
        document_url=_URL,
        evidence={"sex": "husband:   Kienholz        Johann            1 Mar 1850"},
    )

    _process_hit(graph, person, ExtractionResult(person_facts=[fact]), monkeypatch)

    assert person.sex == "M"
    assert _withhold_notes(person) == []
