"""Tests for the CEM cemetery-listing parser and its projection (M054/S03/T02).

``parse_document`` reads a cemetery listing into one burial record per data
row, and ``non_bessarabian_candidates`` projects *only the crawl subject's*
row into a death ``PersonFact`` (INV-01).  This file pins that behaviour
against a fixture typeset to the geometry surveyed in
``docs/vital_record_formats.md`` section 3a:

* fixed-width bands -- 24-wide ``Last, First``, 14-wide ``Death``, 14-wide
  ``Cemetery``, 10-wide ``Section``, a right-aligned numeric ``Lot`` and a
  right-aligned numeric ``Row`` -- with runs of 2+ spaces between the wide
  bands (the column sniffer's own geometry);
* right-aligned numeric plot coordinates, which is exactly the shape a naive
  ``_split_fields`` misreads (MEM440: the header token start is not the data
  column's left edge).

The fixture is synthetic per INV-05: names come from the committed synthetic
pool (``scripts/scan_personal_data.py``) and the places are the invented
``Testdorf`` / ``Alt Arcis`` / ``Neu Arcis`` used throughout the suite.  The
rows deliberately include a day/month death, a year-only death, an empty
death cell (a name-only burial record) and an empty cemetery cell, because
those are the shape variations the field mapping has to survive.  Names are
never a subject of matching beyond exact identity: the truncated row below is
a distinct person from the full spelling (INV-02).

No row states a parent or a spouse: a cemetery listing has no such columns,
and the parser sets no such fields, so no parent-child or marriage edge can be
inferred from burial data.
"""

from __future__ import annotations

import pytest

from odessa_tool import non_bessarabian as nb
from odessa_tool import registers
from odessa_tool.non_bessarabian import (
    DocumentFormat,
    REFUSAL_MISSING_ROLES,
)

#: The crawled document's URL is provenance only; it never selects the
#: format.  A ``cem`` URL is used because that is where these files live.
CEM_URL = "https://example.invalid/cem/list/link/cem1.txt"

# ---------------------------------------------------------------------------
# The synthetic fixture, typeset to the survey's real geometry
# ---------------------------------------------------------------------------

#: The header re-spelled with synthetic names: a name band, a burial/death
#: date band, a cemetery band and three plot bands.  ``Lot`` and ``Row`` are
#: right-aligned numerics, so their header tokens do not sit at their data's
#: left edge -- the reason the parser derives cuts from the data.
CEM_HEADER = (
    "Last, First".ljust(24)
    + "Death".ljust(14)
    + "Cemetery".ljust(14)
    + "Section".ljust(10)
    + "Lot".rjust(6)
    + "  "
    + "Row".rjust(4)
)


def _cem_row(name, death, cemetery, section, lot, row):
    """One data row: fixed-width bands with 2+ space gutters throughout."""
    return (
        name.ljust(24)
        + death.ljust(14)
        + cemetery.ljust(14)
        + section.ljust(10)
        + f"{lot:>6}"
        + "  "
        + f"{row:>4}"
    )


#: Seven rows: a day/month death, a year-only death, two more day/month
#: deaths, an empty death cell (name-only burial record), an empty cemetery
#: cell, and both spellings of the column-edge-truncated ``Christian`` /
#: ``Christiana`` (docs section 3b: no ellipsis, no repair -- INV-02).
#: Every surname and given name is in the synthetic pool, every place is
#: invented, and no row states a parent or a spouse.
CEM_ROWS = [
    ("Mustermann, Anna", "1 Jan 1950", "Testdorf", "A", "12", "3"),
    ("Mueller, Johann", "2 Feb 1951", "Testdorf", "A", "13", "4"),
    ("Weber, Maria", "1952", "Testdorf", "B", "14", "5"),
    ("Adler, Karl", "7 May 1933", "Alt Arcis", "B", "15", "6"),
    ("Vogt, Christian", "", "Neu Arcis", "C", "16", "7"),
    ("Kessler, Christian", "4 Apr 1890", "", "C", "17", "8"),
    ("Kessler, Christiana", "12 Dec 1901", "Testdorf", "D", "18", "9"),
]

CEM_BODY = [_cem_row(*row) for row in CEM_ROWS]

CEM_TEXT = "\n".join(
    ["Testdorf Cemetery Listings", "", CEM_HEADER, "", *CEM_BODY]
) + "\n"

#: Four data rows are too few for the hybrid splitter to establish gutters
#: (``registers._MIN_DATA_ROWS``), so the document must refuse rather than
#: guess -- the M044/MEM582 non-vacuity failure mode guarded at its source.
CEM_TOO_SHORT_TEXT = "\n".join(
    ["Testdorf Cemetery Listings", "", CEM_HEADER, "", *CEM_BODY[:4]]
) + "\n"

#: A cemetery listing with no burial/death band.  Detection still calls it
#: CEM (name + cemetery/section/lot/row), yet there is no band a death date
#: may be read from, so the parser must refuse instead of inventing one.
CEM_NO_DEATH_HEADER = (
    "Last, First".ljust(24)
    + "Cemetery".ljust(14)
    + "Section".ljust(10)
    + "Lot".ljust(6)
    + "  Row"
)
CEM_NO_DEATH_BODY = [
    name.ljust(24) + cemetery.ljust(14) + section.ljust(10) + f"{lot:>6}"
    + f"  {row}"
    for name, cemetery, section, lot, row in (
        ("Mustermann, Anna", "Testdorf", "A", "12", "3"),
        ("Mueller, Johann", "Testdorf", "A", "13", "4"),
        ("Weber, Maria", "Testdorf", "B", "14", "5"),
        ("Adler, Karl", "Alt Arcis", "B", "15", "6"),
        ("Vogt, Christian", "Neu Arcis", "C", "16", "7"),
    )
]
CEM_NO_DEATH_TEXT = "\n".join(
    [
        "Testdorf Cemetery Listings",
        "",
        CEM_NO_DEATH_HEADER,
        "",
        *CEM_NO_DEATH_BODY,
    ]
) + "\n"

#: The same listing with the person column removed.  Detection must refuse
#: this as ``missing-roles`` before any parser runs: a cemetery table with no
#: name column has no person to attribute.
CEM_NO_NAME_HEADER = (
    "Death".ljust(14)
    + "Cemetery".ljust(14)
    + "Section".ljust(10)
    + "Lot".ljust(6)
    + "  Row"
)
CEM_NO_NAME_TEXT = "\n".join(
    [
        "Testdorf Cemetery Listings",
        "",
        CEM_NO_NAME_HEADER,
        "",
        *[
            death.ljust(14) + cemetery.ljust(14) + section.ljust(10)
            + f"{lot:>6}" + f"  {row}"
            for death, cemetery, section, lot, row in (
                ("1 Jan 1950", "Testdorf", "A", "12", "3"),
                ("2 Feb 1951", "Testdorf", "A", "13", "4"),
                ("1952", "Testdorf", "B", "14", "5"),
                ("7 May 1933", "Alt Arcis", "B", "15", "6"),
                ("4 Apr 1890", "Neu Arcis", "C", "16", "7"),
            )
        ],
    ]
) + "\n"


# ---------------------------------------------------------------------------
# Geometry: the fixture really is six fixed-width bands (non-vacuity guard)
# ---------------------------------------------------------------------------


def test_fixture_recovers_the_six_real_bands():
    """The fixture's own geometry is asserted, not assumed.

    If the fixture drifts (a wider surname, a missing gutter), ``_column_cuts``
    would still return *something* and the parse tests below could pass while
    reading misaligned cells -- the M044/MEM582 failure mode.  Pinning the
    recovered labels proves the death and cemetery bands stayed whole and that
    no row's fields fused.
    """
    cuts, labels = registers._column_cuts(CEM_HEADER, CEM_BODY)
    assert labels == [
        "Last, First",
        "Death",
        "Cemetery",
        "Section",
        "Lot",
        "Row",
    ]
    assert cuts[0] == 0
    # Every row yields the same cells, so no wide cell has swallowed its
    # neighbour (a name would otherwise carry the death date, or the date the
    # cemetery).
    for raw, row in zip(CEM_BODY, CEM_ROWS):
        fields = registers._cut(raw, cuts)
        assert len(fields) == 6
        assert fields[0] == row[0]
        assert fields[1] == row[1]
        assert fields[2] == row[2]


# ---------------------------------------------------------------------------
# Parsing: one burial record per row, with the row's own death facts
# ---------------------------------------------------------------------------


def test_cem_document_parses_into_one_record_per_row():
    parsed = nb.parse_document(CEM_TEXT, CEM_URL)
    assert parsed.format is DocumentFormat.CEM
    assert parsed.refusal_reason is None
    assert [record.name for record in parsed.records] == [row[0] for row in CEM_ROWS]
    assert [record.row_index for record in parsed.records] == list(
        range(len(CEM_ROWS))
    )
    assert all(record.kind == "burial" for record in parsed.records)
    assert all(record.role == "person" for record in parsed.records)


def test_the_death_date_and_cemetery_are_read_verbatim():
    records = {record.name: record for record in nb.parse_document(CEM_TEXT, CEM_URL).records}

    anna = records["Mustermann, Anna"]
    assert (anna.death_date, anna.death_place) == ("1 Jan 1950", "Testdorf")

    johann = records["Mueller, Johann"]
    assert (johann.death_date, johann.death_place) == ("2 Feb 1951", "Testdorf")


def test_a_year_only_death_keeps_the_precision_the_source_states():
    weber = {record.name: record for record in nb.parse_document(CEM_TEXT, CEM_URL).records}[
        "Weber, Maria"
    ]
    assert (weber.death_date, weber.death_place) == ("1952", "Testdorf")


def test_an_empty_death_cell_is_a_name_only_burial_record():
    """Absence is honest: a blank death cell narrows the record, it never
    drops the row and never borrows a neighbour's date."""
    records = {record.name: record for record in nb.parse_document(CEM_TEXT, CEM_URL).records}
    vogt = records["Vogt, Christian"]
    assert vogt.death_date is None
    assert vogt.death_place == "Neu Arcis"


def test_an_empty_cemetery_cell_leaves_the_place_unset():
    records = {record.name: record for record in nb.parse_document(CEM_TEXT, CEM_URL).records}
    kessler = records["Kessler, Christian"]
    assert kessler.death_date == "4 Apr 1890"
    assert kessler.death_place is None


def test_every_record_keeps_its_verbatim_row_as_evidence():
    for raw, record in zip(CEM_BODY, nb.parse_document(CEM_TEXT, CEM_URL).records):
        assert record.raw_line == raw.rstrip()


def test_burial_records_never_state_birth_or_family_fields():
    """A cemetery listing has no parent, spouse or birth columns; emitting
    none of those fields is what makes an inferred edge impossible."""
    for record in nb.parse_document(CEM_TEXT, CEM_URL).records:
        assert record.birth_date is None
        assert record.birth_place is None
        assert record.father is None
        assert record.mother is None
        assert record.spouse is None
        assert record.child is None


# ---------------------------------------------------------------------------
# Projection: subject-relative death facts with row provenance (INV-01)
# ---------------------------------------------------------------------------


def test_projection_emits_the_subjects_death_with_evidence():
    result = nb.non_bessarabian_candidates(CEM_TEXT, "Johann", "Mueller", CEM_URL)

    assert result.format is DocumentFormat.CEM
    assert result.refusal_reason is None
    assert len(result.person_facts) == 1

    fact = result.person_facts[0]
    assert fact.raw_name == "Mueller, Johann"
    assert fact.is_subject is True
    assert fact.birth_year is None
    assert fact.birth_place is None
    assert fact.death_year == "1951"
    assert fact.death_place == "Testdorf"
    assert fact.document_url == CEM_URL
    # Row-level provenance: each stated field cites the document's own line.
    assert fact.evidence["death_year"] == CEM_BODY[1]
    assert fact.evidence["death_place"] == CEM_BODY[1]


def test_projection_leaves_an_unstated_field_out_of_the_evidence():
    """A name-only burial row projects the place it states and nothing for
    the date it does not -- no blank evidence entry, no borrowed date."""
    result = nb.non_bessarabian_candidates(CEM_TEXT, "Christian", "Vogt", CEM_URL)

    assert len(result.person_facts) == 1
    fact = result.person_facts[0]
    assert (fact.death_year, fact.death_place) == (None, "Neu Arcis")
    assert "death_year" not in fact.evidence
    assert fact.evidence["death_place"] == CEM_BODY[4]


def test_projection_emits_only_the_subjects_own_row():
    result = nb.non_bessarabian_candidates(CEM_TEXT, "Anna", "Mustermann", CEM_URL)

    assert [fact.raw_name for fact in result.person_facts] == ["Mustermann, Anna"]
    assert result.person_facts[0].is_subject is True


def test_a_stranger_in_the_document_emits_nothing():
    """INV-01: rows about other people are never replayed as the subject's
    facts, including when the subject is absent from the document entirely."""
    result = nb.non_bessarabian_candidates(CEM_TEXT, "Lydia", "Farnwald", CEM_URL)

    assert result.format is DocumentFormat.CEM
    assert result.refusal_reason is None
    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.marriages == []


@pytest.mark.parametrize(
    "given, surname",
    [
        ("Anna", "Mustermann"),
        ("Johann", "Mueller"),
        ("Maria", "Weber"),
        ("Karl", "Adler"),
        ("Christian", "Vogt"),
        ("Lydia", "Farnwald"),
    ],
)
def test_burial_rows_never_emit_parent_child_or_marriage_facts(given, surname):
    """The document states one person per row and names no relatives, so the
    projection's edge lists stay empty on every path."""
    result = nb.non_bessarabian_candidates(CEM_TEXT, given, surname, CEM_URL)
    assert result.parent_child_facts == []
    assert result.marriages == []


# ---------------------------------------------------------------------------
# Fail closed: a named refusal and no facts
# ---------------------------------------------------------------------------


def test_a_too_short_table_refuses_by_name_and_emits_no_facts():
    parsed = nb.parse_document(CEM_TOO_SHORT_TEXT, CEM_URL)
    assert parsed.format is DocumentFormat.CEM
    assert parsed.records == ()
    assert parsed.refusal_reason == nb.REFUSAL_CEM_COLUMNS
    assert parsed.refusal_reason not in nb._UNCACHEABLE_REFUSALS

    result = nb.non_bessarabian_candidates(CEM_TOO_SHORT_TEXT, "Anna", "Mustermann", CEM_URL)
    assert result.refusal_reason == nb.REFUSAL_CEM_COLUMNS
    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.marriages == []


def test_a_table_without_a_death_band_refuses_by_name():
    """Detection can name CEM from the name plus the plot bands alone; the
    parser then finds no band the death date may come from and refuses rather
    than inventing the date."""
    parsed = nb.parse_document(CEM_NO_DEATH_TEXT, CEM_URL)
    assert parsed.format is DocumentFormat.CEM
    assert parsed.records == ()
    assert parsed.refusal_reason == nb.REFUSAL_CEM_COLUMNS

    result = nb.non_bessarabian_candidates(CEM_NO_DEATH_TEXT, "Anna", "Mustermann", CEM_URL)
    assert result.refusal_reason == nb.REFUSAL_CEM_COLUMNS
    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.marriages == []


def test_a_table_without_a_name_column_is_refused_at_detection():
    """The other half of the same contract: with no person column there is
    nothing to attribute, and detection refuses before a parser is reached."""
    detection = nb.detect_document_format_details(CEM_NO_NAME_TEXT)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_MISSING_ROLES

    result = nb.non_bessarabian_candidates(CEM_NO_NAME_TEXT, "Anna", "Mustermann", CEM_URL)
    assert result.format is DocumentFormat.UNKNOWN
    assert result.refusal_reason == REFUSAL_MISSING_ROLES
    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.marriages == []


# ---------------------------------------------------------------------------
# INV-02: a truncated name is a distinct person, never a fuzzy match
# ---------------------------------------------------------------------------


def test_truncated_name_is_emitted_verbatim():
    records = {record.name: record for record in nb.parse_document(CEM_TEXT, CEM_URL).records}
    # The fixture's sixth row carries "Kessler, Christian", the column-edge
    # truncation of "Christiana" (docs section 3b: no ellipsis, no repair).
    assert "Kessler, Christian" in records
    assert records["Kessler, Christian"].death_date == "4 Apr 1890"


def test_truncated_name_is_never_fuzzy_merged_with_the_full_name():
    """INV-02: merging two real people is worse than leaving duplicates, so
    each spelling matches only itself even though both rows are present."""
    truncated = nb.non_bessarabian_candidates(CEM_TEXT, "Christian", "Kessler", CEM_URL)
    assert [fact.raw_name for fact in truncated.person_facts] == ["Kessler, Christian"]

    full = nb.non_bessarabian_candidates(CEM_TEXT, "Christiana", "Kessler", CEM_URL)
    assert [fact.raw_name for fact in full.person_facts] == ["Kessler, Christiana"]


# ---------------------------------------------------------------------------
# No guessing beyond the row: the document's format is carried through
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "given, surname",
    [("Anna", "Mustermann"), ("Maria", "Weber"), ("Karl", "Adler")],
)
def test_projection_reports_the_detected_format_and_no_refusal(given, surname):
    result = nb.non_bessarabian_candidates(CEM_TEXT, given, surname, CEM_URL)
    assert result.format is DocumentFormat.CEM
    assert result.refusal_reason is None
