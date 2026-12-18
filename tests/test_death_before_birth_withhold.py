"""R192 (M097/S05): a death DATE that precedes the birth DATE is withheld
from the export while the person survives (INV-03).

The year-level impossibility (death 1867 vs birth 1877) was already withheld
by ``PersonGraph._withhold_death_before_birth``. The defect this task pins is
the SAME-YEAR shape, which the year-only comparison cannot see:

    birth 14 Dec 1907, death 2 Jan 1907

Both parse to 1907, so ``death < birth`` is false, ``check_lifespan`` says
nothing and the terminal withhold pass leaves the death on the person -- the
GEDCOM then exports ``BIRT 14 DEC 1907`` beside ``DEAT 2 JAN 1907`` for one
impossible life. These tests pin the full-date comparison through the real
seams: ``sanity.check_lifespan`` (the flag) and
``PersonGraph.reconcile_family_consistency`` + ``gedcom_export.write_gedcom``
(the withhold, seen from the export).

Absence of evidence is not evidence of absence (the ``sanity`` module's own
rule): a year-only birth beside a dated death, or a same-month pair with no
days, states nothing positive about the order and must never fire. All names
are from the committed synthetic pool (INV-05); no document text or URL
enters a ledger line.
"""

from __future__ import annotations

import logging
from pathlib import Path

from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Person, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.sanity import check_lifespan

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_death_before_birth_withhold")
_URL = "https://example.invalid/synthetic-family.txt"


def _person(graph, given, surname, *, suffix=None, **attrs):
    person = graph.get_or_create_person(
        given, surname, _VARIANTS, 0, identity_suffix=suffix,
    )
    if attrs:
        graph.merge_person_attrs(
            person.id, **attrs,
            fact_sources={
                field: FactSource(_URL, f"synthetic {field}")
                for field in attrs
            },
        )
    return person


def _reconcile(graph):
    return graph.reconcile_family_consistency(_VARIANTS, _LOG)


def _changes(changes, action):
    return [change for change in changes if change.action == action]


def _indi_block(text: str, person_id: str) -> str:
    """The raw lines of one INDI record, located by its ``_SID`` handle
    (``person.id``), from ``0 @I1@ INDI`` to the next ``0 `` record."""
    blocks = [
        "0 " + part
        for part in text.split("\n0 ")
        if part.startswith("@") and " INDI" in part.split("\n", 1)[0]
    ]
    for block in blocks:
        if f"\n1 _SID {person_id}\n" in block + "\n":
            return block
    raise AssertionError(f"no INDI record for {person_id} in export")


# ---------------------------------------------------------------------------
# The flag: check_lifespan sees a same-year death-before-birth DATE pair
# ---------------------------------------------------------------------------

def _bare(birth_year: str | None, death_year: str | None) -> Person:
    return Person(
        id="P1", primary_given="Christian", primary_surname="Kienholz",
        birth_year=birth_year, death_year=death_year,
    )


def test_check_lifespan_flags_a_same_year_death_before_birth():
    violation = check_lifespan(_bare("14 Dec 1907", "2 Jan 1907"))
    assert violation is not None
    assert "precedes" in violation.reason


def test_check_lifespan_flags_a_month_before_the_birth_month():
    # Month precision alone is positive evidence: January cannot follow
    # December inside one life.
    violation = check_lifespan(_bare("Dec 1907", "Jan 1907"))
    assert violation is not None
    assert "precedes" in violation.reason


def test_check_lifespan_keeps_a_same_year_date_after_the_birth():
    assert check_lifespan(_bare("2 Jan 1907", "14 Dec 1907")) is None


def test_check_lifespan_keeps_the_same_day():
    assert check_lifespan(_bare("14 Dec 1907", "14 Dec 1907")) is None


def test_check_lifespan_keeps_a_later_day_in_the_same_month():
    assert check_lifespan(_bare("2 Dec 1907", "14 Dec 1907")) is None


def test_check_lifespan_keeps_a_year_only_birth_beside_a_dated_death():
    # The birth states no month, so the month order is not evidence of
    # anything -- absence of evidence is not evidence of absence.
    assert check_lifespan(_bare("1907", "2 Jan 1907")) is None


def test_check_lifespan_keeps_a_same_month_pair_without_days():
    assert check_lifespan(_bare("Dec 1907", "Dec 1907")) is None


def test_check_lifespan_still_flags_a_death_year_before_the_birth_year():
    # The year-level regression stays exactly as it was.
    violation = check_lifespan(_bare("1877", "1867"))
    assert violation is not None
    assert "precedes" in violation.reason


# ---------------------------------------------------------------------------
# The withholder: a same-year impossible death leaves the person
# ---------------------------------------------------------------------------

def test_same_year_death_before_birth_is_withheld():
    graph = PersonGraph()
    person = _person(
        graph, "Christian", "Kienholz",
        birth_year="14 Dec 1907", birth_place="Leipzig",
        death_year="2 Jan 1907", death_place="Leipzig",
        sex="M",
    )

    changes = _reconcile(graph)

    # The fact is rejected ...
    assert person.death_year is None
    assert person.death_place is None
    # ... the person is kept (INV-03) with the birth fact intact ...
    assert person.birth_year == "14 Dec 1907"
    assert graph.get_person(person.id) is not None
    assert person.notes and any(
        "withheld this person's stated death (1907)" in note
        for note in person.notes
    )
    withheld = _changes(changes, "withhold-death")
    assert len(withheld) == 1
    assert withheld[0].reason == "death-before-birth"
    assert withheld[0].person_id == person.id


def test_same_year_withhold_is_idempotent():
    graph = PersonGraph()
    person = _person(
        graph, "Christian", "Kienholz",
        birth_year="14 Dec 1907", death_year="2 Jan 1907",
    )

    _reconcile(graph)
    changes_again = _reconcile(graph)

    assert person.death_year is None
    assert _changes(changes_again, "withhold-death") == []


def test_same_year_death_after_the_birth_date_is_kept():
    graph = PersonGraph()
    person = _person(
        graph, "Christian", "Kienholz",
        birth_year="2 Jan 1907", death_year="14 Dec 1907", sex="M",
    )

    changes = _reconcile(graph)

    assert person.death_year == "14 Dec 1907"
    assert _changes(changes, "withhold-death") == []


def test_a_year_only_birth_never_withholds_a_dated_death():
    graph = PersonGraph()
    person = _person(
        graph, "Christian", "Kienholz",
        birth_year="1907", death_year="2 Jan 1907", sex="M",
    )

    changes = _reconcile(graph)

    assert person.death_year == "2 Jan 1907"
    assert _changes(changes, "withhold-death") == []


# ---------------------------------------------------------------------------
# The export: the impossible DEAT line is absent, the INDI is not
# ---------------------------------------------------------------------------

def _export(graph, tmp_path: Path) -> str:
    out_path = tmp_path / "synthetic.ged"
    write_gedcom(graph, out_path, min_confidence_for_structural_fam=0.5)
    return out_path.read_text(encoding="utf-8")


def test_same_year_impossible_death_is_absent_from_the_gedcom(tmp_path):
    graph = PersonGraph()
    person = _person(
        graph, "Christian", "Kienholz",
        birth_year="14 Dec 1907", birth_place="Leipzig",
        death_year="2 Jan 1907", death_place="Leipzig",
        sex="M",
    )
    # A control identity whose plausible death must survive the same export.
    control = _person(
        graph, "Gottlieb", "Ehrenhold",
        birth_year="1877", death_year="1945", sex="M",
    )

    _reconcile(graph)
    text = _export(graph, tmp_path)

    impossible = _indi_block(text, person.id)
    assert "1 NAME Christian /Kienholz/" in impossible
    assert "1 BIRT" in impossible
    assert "2 DATE 14 DEC 1907" in impossible
    assert "1 DEAT" not in impossible
    assert "2 DATE 2 JAN 1907" not in impossible

    plausible = _indi_block(text, control.id)
    assert "1 DEAT" in plausible
    assert "2 DATE 1945" in plausible


def test_same_year_plausible_death_reaches_the_gedcom(tmp_path):
    # The negative half of the export check: the new comparison must not
    # withhold an ordinary same-year life.
    graph = PersonGraph()
    person = _person(
        graph, "Christian", "Kienholz",
        birth_year="2 Jan 1907", death_year="14 Dec 1907", sex="M",
    )

    _reconcile(graph)
    text = _export(graph, tmp_path)

    block = _indi_block(text, person.id)
    assert "1 DEAT" in block
    assert "2 DATE 14 DEC 1907" in block


def test_year_level_impossible_death_is_still_absent_from_the_gedcom(tmp_path):
    # The regression guard for the class this task extends: the year-level
    # pair keeps its existing withhold, seen from the export.
    graph = PersonGraph()
    person = _person(
        graph, "Christian", "Kienholz",
        birth_year="23 Jul 1877", death_year="1867", sex="M",
    )

    _reconcile(graph)
    text = _export(graph, tmp_path)

    block = _indi_block(text, person.id)
    assert "1 BIRT" in block
    assert "1 DEAT" not in block


# ---------------------------------------------------------------------------
# A withheld death must not cost the person their surviving structure
# ---------------------------------------------------------------------------

def test_a_withheld_death_keeps_the_persons_spouse_and_child_edges():
    graph = PersonGraph()
    father = _person(
        graph, "Christian", "Kienholz",
        birth_year="14 Dec 1907", death_year="2 Jan 1907", sex="M",
    )
    mother = _person(graph, "Anna", "Quellmoor", birth_year="1909", sex="F")
    child = _person(graph, "Gottlieb", "Kienholz", birth_year="1930", sex="M")

    for other, rel_type in ((mother, "spouse"), (child, "parent-child")):
        graph.add_relationship(Relationship(
            type=rel_type,
            person_a=father.id,
            person_b=other.id,
            confidence=1.0,
            evidence=Evidence(
                document_url=_URL,
                search_name="",
                category="",
                snippet_text="synthetic row",
                pattern_name="synthetic",
            ),
        ))

    _reconcile(graph)

    assert father.death_year is None
    edge_pairs = {(rel.person_a, rel.person_b, rel.type) for rel in graph.relationships()}
    assert (father.id, mother.id, "spouse") in edge_pairs
    assert (father.id, child.id, "parent-child") in edge_pairs
