"""Tests for the EWZ resettlement-index parser and its projection (M054/S01/T02).

``parse_document`` reads an EWZ document into one person record per data row,
and ``non_bessarabian_candidates`` projects *only the crawl subject's* row into
a birth/death ``PersonFact`` (INV-01).  This file pins that behaviour against a
fixture typeset to the real geometry surveyed in
``docs/vital_record_formats.md`` section 3a:

* fixed-width bands -- 30-wide ``Last, First``, 7-wide ``D/M``, 48-wide
  ``Year Birth Place``, 16-wide ``Film`` and a ``Frame Remarks`` band -- with
  runs of 2+ spaces between the wide bands (the column sniffer's own
  geometry);
* the real header's single-space tokens ``Year Birth Place`` and
  ``Frame Remarks``: the gutter between ``Year`` and ``Birth Place`` is a
  single space because ``Year`` is a right-aligned numeric column (MEM440),
  which is exactly the shape a naive ``_split_fields`` misreads;
* the ``Frame`` number right-aligned in its four-column slot (MEM440).

The fixture is synthetic per INV-05: names come from the committed synthetic
pool (``scripts/scan_personal_data.py``) and the places are the invented
``Testdorf`` / ``Alt Arcis`` / ``Neu Arcis`` used throughout the suite.  The
file deliberately includes rows with and without a day/month and remarks with
and without a ``gest.`` death, because those are the two shape variations the
parser's field mapping has to survive.  Names are never a subject of matching
beyond exact identity: the truncated row below is a distinct person (INV-02).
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
#: format.  A ``war/ewz`` URL is used because that is where these files live.
EWZ_URL = "https://example.invalid/war/ewz/link/ewzms999.txt"

# ---------------------------------------------------------------------------
# The synthetic fixture, typeset to the survey's real geometry
# ---------------------------------------------------------------------------

#: The real header (docs/vital_record_formats.md section 3a) re-spelled with
#: synthetic names: five bands, with ``Year Birth Place`` and
#: ``Frame Remarks`` written as single-space tokens.  ``D/M`` starts one
#: column later than its data (the header token is not left-aligned with the
#: right-aligned numeric band), which is the reason the parser derives cuts
#: from the data rather than trusting header offsets.
EWZ_HEADER = (
    "Last, First".ljust(31)
    + "D/M".ljust(6)
    + "Year Birth Place".ljust(48)
    + "Film".ljust(16)
    + "Frame Remarks"
)

#: One data row: name band 30 wide, day/month 7 wide (the year starts at
#: column 37), year+place 48 wide, film 16 wide, then a right-aligned frame
#: number and the free-text remarks.  Every wide gutter is 2+ spaces, and the
#: only single-space separations are inside ``24 Mar 1902`` and
#: ``Frame Remarks`` -- the two the hybrid splitter exists for.
def _ewz_row(name, day_month, year_place, film, frame, remarks):
    return (
        name.ljust(30)
        + day_month.ljust(7)
        + year_place.ljust(48)
        + film.ljust(16)
        + f"{frame:>4}  {remarks}"
    )


#: Six rows: a day/month+year birth, a day/month birth with a ``gest.`` death,
#: a year-only birth (blank D/M) whose remarks hold a ``geb.`` maiden name
#: only, two plain rows, and a name truncated at its column edge
#: (``Christiana`` -> ``Christian``, docs section 3b) that must stay verbatim.
#: Every surname/given name is in the synthetic pool and every place is
#: invented; no row states a parent or a spouse.
EWZ_ROWS = [
    ("Mustermann, Anna", "24 Mar", "1902 Testdorf", "A3342EWZ50-E062", "2578", "geb. Falion"),
    (
        "Mueller, Johann", "15 Aug", "1871 Alt Arcis", "A3342EWZ50-E061", "1698",
        "geb. Vogt, gest. 1916 Alt Arcis",
    ),
    ("Weber, Maria", "", "1884 Testdorf", "A3342EWZ50-E060", "1228", "geb. Adler, Michael's wife"),
    ("Adler, Karl", "7 May", "1833 Neu Arcis", "A3342EWZ50-E059", "1200", "note"),
    ("Vogt, Christian", "23 Jun", "1881 Testdorf", "A3342EWZ50-E058", "1199", "gest. 1920 Testdorf"),
    ("Kessler, Christian", "2 Feb", "1890 Neu Arcis", "A3342EWZ50-E057", "988", "geb. Weber"),
]

EWZ_BODY = [_ewz_row(*row) for row in EWZ_ROWS]

EWZ_TEXT = "\n".join(
    ["Testdorf Resettlement Index", "", EWZ_HEADER, "", *EWZ_BODY]
) + "\n"

#: Three data rows are too few for the hybrid splitter to establish gutters
#: (``registers._MIN_DATA_ROWS``), so the document must refuse rather than
#: guess -- the M044/MEM582 non-vacuity failure mode guarded at its source.
EWZ_TOO_SHORT_TEXT = "\n".join(
    ["Testdorf Resettlement Index", "", EWZ_HEADER, "", *EWZ_BODY[:3]]
) + "\n"

#: A table whose columns are perfectly established but whose header never
#: names a year: detection still calls it EWZ (film + frame + birth + name),
#: yet there is no band the birth year may be read from, so the parser must
#: refuse instead of emitting a person with a guessed date.
EWZ_NO_YEAR_HEADER = (
    "Last, First".ljust(31)
    + "D/M".ljust(6)
    + "Birth Place".ljust(48)
    + "Film".ljust(16)
    + "Frame Remarks"
)
EWZ_NO_YEAR_BODY = [
    name.ljust(30) + dm.ljust(7) + place.ljust(48) + film.ljust(16)
    + f"{frame:>4}  {remarks}"
    for name, dm, place, film, frame, remarks in (
        ("Mustermann, Anna", "24 Mar", "Testdorf", "A3342EWZ50-E062", "2578", "geb. Falion"),
        ("Mueller, Johann", "15 Aug", "Alt Arcis", "A3342EWZ50-E061", "1698", "geb. Vogt"),
        ("Weber, Maria", "", "Testdorf", "A3342EWZ50-E060", "1228", "note"),
        ("Adler, Karl", "7 May", "Neu Arcis", "A3342EWZ50-E059", "1200", "note"),
        ("Vogt, Christian", "23 Jun", "Testdorf", "A3342EWZ50-E058", "1199", "geb. Adler"),
    )
]
EWZ_NO_YEAR_TEXT = "\n".join(
    ["Testdorf Resettlement Index", "", EWZ_NO_YEAR_HEADER, "", *EWZ_NO_YEAR_BODY]
) + "\n"

#: The same EWZ rows with the person column removed.  Detection must refuse
#: this as ``missing-roles`` before any parser runs: a film/frame index with
#: no name column has no person to attribute.
EWZ_NO_NAME_HEADER = (
    "D/M".ljust(7)
    + "Year Birth Place".ljust(48)
    + "Film".ljust(16)
    + "Frame Remarks"
)
EWZ_NO_NAME_TEXT = "\n".join(
    ["Testdorf Resettlement Index", "", EWZ_NO_NAME_HEADER, ""]
    + [
        dm.ljust(7) + place.ljust(48) + film.ljust(16) + f"{frame:>4}  {remarks}"
        for dm, place, film, frame, remarks in (
            ("24 Mar", "1902 Testdorf", "A3342EWZ50-E062", "2578", "geb. Falion"),
            ("15 Aug", "1871 Alt Arcis", "A3342EWZ50-E061", "1698", "geb. Vogt"),
            ("", "1884 Testdorf", "A3342EWZ50-E060", "1228", "note"),
            ("7 May", "1833 Neu Arcis", "A3342EWZ50-E059", "1200", "note"),
            ("23 Jun", "1881 Testdorf", "A3342EWZ50-E058", "1199", "geb. Adler"),
        )
    ]
) + "\n"


# ---------------------------------------------------------------------------
# Geometry: the fixture really is five fixed-width bands (non-vacuity guard)
# ---------------------------------------------------------------------------


def test_fixture_recovers_the_five_real_bands():
    """The fixture's own geometry is asserted, not assumed.

    If the fixture drifts (a wider surname, a missing gutter), ``_column_cuts``
    would still return *something* and the parse tests below could pass while
    reading misaligned cells -- the M044/MEM582 failure mode.  Pinning the
    recovered labels proves the year and place bands stayed whole and that no
    row's fields fused.
    """
    cuts, labels = registers._column_cuts(EWZ_HEADER, EWZ_BODY)
    assert labels == [
        "Last, First",
        "D/M",
        "Year Birth Place",
        "Film",
        "Frame Remarks",
    ]
    assert cuts[0] == 0
    # Every row yields all five cells, so no wide cell has swallowed its
    # neighbour (a name would otherwise carry the day/month, or the year the
    # place).
    for raw, row in zip(EWZ_BODY, EWZ_ROWS):
        fields = registers._cut(raw, cuts)
        assert len(fields) == 5
        assert fields[0] == row[0]
        assert fields[1] == row[1]
        assert fields[2] == row[2]
        assert fields[4].endswith(row[5]) or fields[4].startswith(row[4])


# ---------------------------------------------------------------------------
# Parsing: one record per row, with the row's own birth/death facts
# ---------------------------------------------------------------------------


def test_ewz_document_parses_into_one_record_per_row():
    parsed = nb.parse_document(EWZ_TEXT, EWZ_URL)
    assert parsed.format is DocumentFormat.EWZ
    assert parsed.refusal_reason is None
    assert [record.name for record in parsed.records] == [row[0] for row in EWZ_ROWS]
    assert [record.row_index for record in parsed.records] == list(range(len(EWZ_ROWS)))
    assert all(record.kind == "birth" for record in parsed.records)
    assert all(record.role == "person" for record in parsed.records)


def test_birth_date_joins_the_day_month_cell_and_the_leading_year():
    records = nb.parse_document(EWZ_TEXT, EWZ_URL).records
    by_name = {record.name: record for record in records}

    anna = by_name["Mustermann, Anna"]
    assert (anna.birth_date, anna.birth_place) == ("24 Mar 1902", "Testdorf")

    johann = by_name["Mueller, Johann"]
    assert (johann.birth_date, johann.birth_place) == ("15 Aug 1871", "Alt Arcis")


def test_row_without_a_day_month_keeps_the_year():
    """A blank D/M cell narrows the birth date to its year; it never drops
    the row's birth data or shifts the following bands."""
    weber = {record.name: record for record in nb.parse_document(EWZ_TEXT, EWZ_URL).records}[
        "Weber, Maria"
    ]
    assert (weber.birth_date, weber.birth_place) == ("1884", "Testdorf")


def test_gest_remarks_supply_a_death_and_geb_names_never_do():
    records = {record.name: record for record in nb.parse_document(EWZ_TEXT, EWZ_URL).records}

    # gest. <date> <place> is the death reading.
    johann = records["Mueller, Johann"]
    assert (johann.death_date, johann.death_place) == ("1916", "Alt Arcis")
    christian = records["Vogt, Christian"]
    assert (christian.death_date, christian.death_place) == ("1920", "Testdorf")

    # A geb. maiden name is not a death: it belongs to the existing de_geb
    # self-alias pattern, never to death_date/death_place.
    anna = records["Mustermann, Anna"]
    assert (anna.death_date, anna.death_place) == (None, None)
    weber = records["Weber, Maria"]
    assert (weber.death_date, weber.death_place) == (None, None)
    assert all(
        record.death_place != "Adler" and record.death_place != "Vogt"
        for record in records.values()
    )


def test_every_record_keeps_its_verbatim_row_as_evidence():
    for raw, record in zip(EWZ_BODY, nb.parse_document(EWZ_TEXT, EWZ_URL).records):
        assert record.raw_line == raw


# ---------------------------------------------------------------------------
# Projection: subject-relative birth/death facts with row provenance (INV-01)
# ---------------------------------------------------------------------------


def test_projection_emits_the_subjects_birth_and_death_with_evidence():
    result = nb.non_bessarabian_candidates(EWZ_TEXT, "Johann", "Mueller", EWZ_URL)

    assert result.format is DocumentFormat.EWZ
    assert result.refusal_reason is None
    assert len(result.person_facts) == 1

    fact = result.person_facts[0]
    assert fact.raw_name == "Mueller, Johann"
    assert fact.is_subject is True
    assert fact.birth_year == "1871"
    assert fact.birth_place == "Alt Arcis"
    assert fact.death_year == "1916"
    assert fact.death_place == "Alt Arcis"
    assert fact.document_url == EWZ_URL
    # Row-level provenance: each stated field cites the document's own line.
    assert fact.evidence["birth_year"] == EWZ_BODY[1]
    assert fact.evidence["birth_place"] == EWZ_BODY[1]
    assert fact.evidence["death_year"] == EWZ_BODY[1]
    assert fact.evidence["death_place"] == EWZ_BODY[1]


def test_projection_leaves_death_unset_when_the_row_states_none():
    result = nb.non_bessarabian_candidates(EWZ_TEXT, "Maria", "Weber", EWZ_URL)

    assert len(result.person_facts) == 1
    fact = result.person_facts[0]
    assert (fact.birth_year, fact.birth_place) == ("1884", "Testdorf")
    assert (fact.death_year, fact.death_place) == (None, None)
    assert "death_year" not in fact.evidence


def test_projection_emits_only_the_subjects_own_row():
    result = nb.non_bessarabian_candidates(EWZ_TEXT, "Anna", "Mustermann", EWZ_URL)

    assert [fact.raw_name for fact in result.person_facts] == ["Mustermann, Anna"]
    assert result.person_facts[0].is_subject is True


def test_a_stranger_in_the_document_emits_nothing():
    """INV-01: rows about other people are never replayed as the subject's
    facts, including when the subject is absent from the document entirely."""
    result = nb.non_bessarabian_candidates(EWZ_TEXT, "Lydia", "Farnwald", EWZ_URL)

    assert result.format is DocumentFormat.EWZ
    assert result.refusal_reason is None
    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.marriages == []


def test_ewz_rows_never_emit_parent_child_or_marriage_facts():
    """The document states one person per row.  Consecutive rows sharing a
    film+frame number are a household only by inference, so the parser sets
    no father/mother/spouse fields and the projection emits no edges."""
    parsed = nb.parse_document(EWZ_TEXT, EWZ_URL)
    assert all(
        record.father is None and record.mother is None and record.spouse is None
        for record in parsed.records
    )

    for given, surname in (("Anna", "Mustermann"), ("Johann", "Mueller"), ("Karl", "Adler")):
        result = nb.non_bessarabian_candidates(EWZ_TEXT, given, surname, EWZ_URL)
        assert result.parent_child_facts == []
        assert result.marriages == []


# ---------------------------------------------------------------------------
# Fail closed: a named refusal and no facts
# ---------------------------------------------------------------------------


def test_unalignable_columns_refuse_by_name_and_emit_no_facts():
    parsed = nb.parse_document(EWZ_TOO_SHORT_TEXT, EWZ_URL)
    assert parsed.format is DocumentFormat.EWZ
    assert parsed.records == ()
    assert parsed.refusal_reason == nb.REFUSAL_EWZ_COLUMNS

    result = nb.non_bessarabian_candidates(EWZ_TOO_SHORT_TEXT, "Anna", "Mustermann", EWZ_URL)
    assert result.refusal_reason == nb.REFUSAL_EWZ_COLUMNS
    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.marriages == []


def test_a_table_without_a_year_band_refuses_by_name():
    """Detection can name EWZ from film/frame/birth/name alone; the parser
    then finds no band the birth year may come from and refuses rather than
    inventing the date."""
    parsed = nb.parse_document(EWZ_NO_YEAR_TEXT, EWZ_URL)
    assert parsed.format is DocumentFormat.EWZ
    assert parsed.records == ()
    assert parsed.refusal_reason == nb.REFUSAL_EWZ_COLUMNS

    result = nb.non_bessarabian_candidates(EWZ_NO_YEAR_TEXT, "Anna", "Mustermann", EWZ_URL)
    assert result.refusal_reason == nb.REFUSAL_EWZ_COLUMNS
    assert result.person_facts == []


def test_a_table_without_a_name_column_is_refused_at_detection():
    """The other half of the same contract: with no person column there is
    nothing to attribute, and detection refuses before a parser is reached."""
    detection = nb.detect_document_format_details(EWZ_NO_NAME_TEXT)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_MISSING_ROLES

    result = nb.non_bessarabian_candidates(EWZ_NO_NAME_TEXT, "Anna", "Mustermann", EWZ_URL)
    assert result.format is DocumentFormat.UNKNOWN
    assert result.refusal_reason == REFUSAL_MISSING_ROLES
    assert result.person_facts == []


# ---------------------------------------------------------------------------
# INV-02: a truncated name is a distinct person, never a fuzzy match
# ---------------------------------------------------------------------------


def test_truncated_name_is_emitted_verbatim():
    records = {record.name: record for record in nb.parse_document(EWZ_TEXT, EWZ_URL).records}
    # The fixture's sixth row carries "Kessler, Christian", the column-edge
    # truncation of "Christiana" (docs section 3b: no ellipsis, no repair).
    assert "Kessler, Christian" in records
    assert records["Kessler, Christian"].birth_date == "2 Feb 1890"


def test_truncated_name_is_never_fuzzy_merged_with_the_full_name():
    """INV-02: merging two real people is worse than leaving duplicates, so
    the truncated spelling matches only itself."""
    truncated = nb.non_bessarabian_candidates(EWZ_TEXT, "Christiana", "Kessler", EWZ_URL)
    assert truncated.person_facts == []

    exact = nb.non_bessarabian_candidates(EWZ_TEXT, "Christian", "Kessler", EWZ_URL)
    assert [fact.raw_name for fact in exact.person_facts] == ["Kessler, Christian"]


# ---------------------------------------------------------------------------
# No guessing beyond the row: the document's format is carried through
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "given, surname",
    [("Anna", "Mustermann"), ("Maria", "Weber"), ("Karl", "Adler")],
)
def test_projection_reports_the_detected_format_and_no_refusal(given, surname):
    result = nb.non_bessarabian_candidates(EWZ_TEXT, given, surname, EWZ_URL)
    assert result.format is DocumentFormat.EWZ
    assert result.refusal_reason is None
