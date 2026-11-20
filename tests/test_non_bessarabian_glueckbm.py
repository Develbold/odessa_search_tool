"""Tests for the OTHERH glueckbm parent-and-couple parser (M055/S04/T01).

``docs/vital_record_formats.md`` section 1 names
``stpete/gluc/link/glueckbm.txt`` -- 21,062 rows, 18,025 naming a father, a
mother and their child -- as "the single richest unparsed document in the
cache".  It is a fixed-width table with six bands::

    FATHER (GROOM)   MOTHER (BRIDE)   CHILD (MARRIAGE)   DATE   PLACE   SOURCE

The parenthesised alternates are load-bearing.  A **birth row** uses the
first vocabulary (father, mother, child); a **marriage row** uses the second
(groom, bride) and puts the literal ``--- marriage ---`` sentinel in the
child band instead of a child's name.  The row states its own kind, so the
parser reads both vocabularies without guessing.

This file pins the parser's half of the S04 contract:

* content-sniffed detection of the six-band header as ``OTHERH`` (the bucket
  itself), and the named multi-section refusal at detection;
* one record per readable data row: birth rows carry the child as their
  subject plus both parents and the stated birth data; marriage rows carry
  both endpoints and the stated marriage data; every record keeps its
  data-row index and verbatim line;
* the label-driven band mapping (a document whose place/date bands are
  swapped still reads correctly), so roles are never assumed from position;
* fail-closed refusals: a non-glueckbm ``OTHERH`` table, an unestablished
  band set, no readable row, a section rule, a repeated section header and a
  mangled marriage marker each refuse by name and write no records;
* a row that states no readable child/parent cell is skipped and counted,
  never repaired -- refusing a real 21k-row document over one such row would
  discard every other row, the lesson the Sterbhagen battery records.

The fixture is synthetic per INV-05: every surname and given name is in the
committed pool (``scripts/scan_personal_data.py``) and every place is one of
the invented places the suite already uses.  The column widths mirror the
published document's header; no real family row is copied.

T01 deliberately does **not** register the parser.  A glueckbm record states
parent and couple relationships, and the generic projection would turn the
parent cells into ``ParentChildFact`` edges -- pre-review graph state.  The
format gate, the candidate projection and the registration are T02's work,
which is why the last section pins that the production registry still has no
OTHERH entry.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import non_bessarabian as nb
from odessa_tool.non_bessarabian import (
    DocumentFormat,
    ParsedRecord,
    REFUSAL_GLUECKBM_COLUMNS,
    REFUSAL_GLUECKBM_SECTIONS,
    REFUSAL_OTHERH_LAYOUT,
)

#: The crawled document's URL is provenance only; it never selects the
#: format.  A ``stpete`` URL is used because that is where the index lives.
GLUECKBM_URL = "https://example.invalid/stpete/gluc/link/glueckbm.txt"

#: The six-band header, typeset to the published document's own offsets
#: (0, 27, 54, 76, 88, 101).  The labels are the document's, not names.
GLUECKBM_HEADER = (
    "FATHER (GROOM)".ljust(27)
    + "MOTHER (BRIDE)".ljust(27)
    + "CHILD (MARRIAGE)".ljust(22)
    + "DATE".ljust(12)
    + "PLACE".ljust(13)
    + "SOURCE"
)


def _glueckbm_row(father, mother, child, date, place, source):
    """One data row at the published document's fixed-width column offsets."""
    return (
        father.ljust(27)
        + mother.ljust(27)
        + child.ljust(22)
        + date.ljust(12)
        + place.ljust(13)
        + source
    )


#: Six rows covering the shapes the parser has to survive: plain birth rows, a
#: blank place cell, a child descriptor rather than a given name, and one
#: marriage row flagged by the document's own sentinel.  Every name is in the
#: synthetic pool; every place is an invented one the suite uses.
GLUECKBM_ROWS = [
    _glueckbm_row(
        "Mustermann, Johann", "Mueller, Anna", "Christina",
        "1 Jan 1880", "Testdorf", "1234567-1-001-002",
    ),
    _glueckbm_row(
        "Weber, Karl", "Kessler, Magdalena", "Sterbweiderich",
        "2 Feb 1881", "Testdorf", "1234567-1-001-003",
    ),
    _glueckbm_row(
        "Adler, Gustav", "Vogt, Christine", "stillborn son",
        "3 Mar 1882", "", "1234567-1-001-004",
    ),
    _glueckbm_row(
        "Dornfeld, Jakob", "Ehrenhold, Ida", "Elisabetha",
        "4 Apr 1883", "Alt Arcis", "1234567-1-001-005",
    ),
    _glueckbm_row(
        "Brenner, Johann", "Ahlberg, Anna", "--- marriage ---",
        "5 May 1884", "Testdorf", "1234567-1-001-006",
    ),
    _glueckbm_row(
        "Kessler, Wilhelm", "Weber, Christina", "Karl",
        "6 Jun 1885", "Neu Arcis", "1234567-1-001-007",
    ),
]

GLUECKBM_TEXT = "\n".join(
    [
        "Testdorf Glueckstal Births and Marriages, 1833-1900",
        "",
        "        Published by the Odessa Digital Library - 5 Jan 1997",
        "",
        "        This document may be freely used for personal, nonprofit",
        "        purposes.",
        "",
        GLUECKBM_HEADER,
        "",
        *GLUECKBM_ROWS,
        "",
    ]
) + "\n"

#: The same rows with the PLACE and DATE bands swapped in the header and in
#: the data.  The bands must be read by label, never by position.
GLUECKBM_SWAPPED_HEADER = (
    "FATHER (GROOM)".ljust(27)
    + "MOTHER (BRIDE)".ljust(27)
    + "CHILD (MARRIAGE)".ljust(22)
    + "PLACE".ljust(13)
    + "DATE".ljust(12)
    + "SOURCE"
)


def _glueckbm_swapped_row(father, mother, child, place, date, source):
    return (
        father.ljust(27)
        + mother.ljust(27)
        + child.ljust(22)
        + place.ljust(13)
        + date.ljust(12)
        + source
    )


GLUECKBM_SWAPPED_TEXT = "\n".join(
    [
        "Testdorf Glueckstal Births and Marriages, 1833-1900",
        "",
        GLUECKBM_SWAPPED_HEADER,
        "",
        *[
            _glueckbm_swapped_row(
                "Mustermann, Johann", "Mueller, Anna", "Christina",
                "Testdorf", "1 Jan 1880", f"1234567-1-001-00{index}",
            )
            for index in range(1, 7)
        ],
        "",
    ]
) + "\n"

#: A glueckbm-shaped header with only three data rows: below the hybrid
#: splitter's five-row floor, so no column geometry is established.
GLUECKBM_TOO_FEW_ROWS_TEXT = "\n".join(
    [
        "Testdorf Glueckstal Births and Marriages, 1833-1900",
        "",
        GLUECKBM_HEADER,
        "",
        *GLUECKBM_ROWS[:3],
        "",
    ]
) + "\n"

#: Six data rows, every child cell blank: the bands were claimed but no row
#: states a relationship, so nothing was established in practice.
GLUECKBM_NO_CHILD_TEXT = "\n".join(
    [
        "Testdorf Glueckstal Births and Marriages, 1833-1900",
        "",
        GLUECKBM_HEADER,
        "",
        *[
            _glueckbm_row(
                "Mustermann, Johann", "Mueller, Anna", "",
                "1 Jan 1880", "Testdorf", f"1234567-1-001-00{index}",
            )
            for index in range(1, 7)
        ],
        "",
    ]
) + "\n"

#: Six data rows, one of which states no child: the row is skipped and counted
#: while the other five still parse.
GLUECKBM_ONE_SKIPPED_ROW_TEXT = "\n".join(
    [
        "Testdorf Glueckstal Births and Marriages, 1833-1900",
        "",
        GLUECKBM_HEADER,
        "",
        *GLUECKBM_ROWS[:1],
        _glueckbm_row(
            "Weber, Karl", "Kessler, Magdalena", "",
            "2 Feb 1881", "Testdorf", "1234567-1-001-003",
        ),
        *GLUECKBM_ROWS[2:],
        "",
    ]
) + "\n"

#: The documented layout, then a bare rule naming a section.  The rows after
#: it switch the row grammar, and this parser cannot establish where that
#: section ends -- the same refusal the child-index document needed in M053.
GLUECKBM_SECTION_RULE_TEXT = "\n".join(
    [
        "Testdorf Glueckstal Births and Marriages, 1833-1900",
        "",
        GLUECKBM_HEADER,
        "",
        *GLUECKBM_ROWS[:3],
        "",
        "--- marriage ---",
        "",
        *GLUECKBM_ROWS[3:],
        "",
    ]
) + "\n"

#: A child cell that opens and closes like the sentinel but does not spell it:
#: reading it as a child named "marriage" (or as a marriage) would be a guess.
GLUECKBM_MANGLED_MARKER_TEXT = "\n".join(
    [
        "Testdorf Glueckstal Births and Marriages, 1833-1900",
        "",
        GLUECKBM_HEADER,
        "",
        *GLUECKBM_ROWS[:4],
        _glueckbm_row(
            "Brenner, Johann", "Ahlberg, Anna", "--- marriage",
            "5 May 1884", "Testdorf", "1234567-1-001-006",
        ),
        GLUECKBM_ROWS[5],
        "",
    ]
) + "\n"

#: A generic OTHERH table (the bucket's other ~25 layouts): a household index
#: with no role grammar this parser reads.  Two data rows keep the data lines
#: below detection's columnar-header floor, so the document is the OTHERH
#: bucket as the registry classifies it.
GENERIC_OTHERH_TEXT = "\n".join(
    [
        "Testdorf Household Index",
        "",
        "House No    Family    Persons    Notes",
        "",
        "12          one       3          note",
        "13          two       4          note",
        "",
    ]
) + "\n"


@pytest.fixture
def glueckbm_parser(monkeypatch):
    """Pin the parser under test explicitly.

    T01 leaves OTHERH unregistered so no pre-review edge can be derived from
    the production dispatch table; the parse-level tests that need dispatch
    (the cache, the seam's log line) name the parser here instead.
    """
    monkeypatch.setitem(nb._PARSERS, DocumentFormat.OTHERH, nb._parse_glueckbm_records)
    return nb._parse_glueckbm_records


# ---------------------------------------------------------------------------
# The fixture really is the document's six-band shape (non-vacuity guard)
# ---------------------------------------------------------------------------


def test_fixture_is_a_six_band_table_with_the_sentinels_spelling():
    """Assert the fixture's own shape before asserting behaviour on it.

    A fixture that drifted into a narrower table would still parse and could
    pass the tests below while no longer exercising the real geometry.
    """
    lines = GLUECKBM_TEXT.splitlines()
    header_index = lines.index(GLUECKBM_HEADER)
    assert header_index > 0
    assert len(GLUECKBM_ROWS) == 6
    assert sum(1 for row in GLUECKBM_ROWS if "--- marriage ---" in row) == 1
    # Every data row is one physical line of exactly the six bands.
    for row in GLUECKBM_ROWS:
        assert len(row) >= 101
    # The sentinel sits in the child band (columns 54..76), not in a name.
    marriage_row = next(row for row in GLUECKBM_ROWS if "--- marriage ---" in row)
    assert marriage_row[54:76].strip() == "--- marriage ---"
    assert "FATHER (GROOM)" in GLUECKBM_HEADER
    assert "CHILD (MARRIAGE)" in GLUECKBM_HEADER


# ---------------------------------------------------------------------------
# Detection: OTHERH, from content alone
# ---------------------------------------------------------------------------


def test_the_six_band_header_is_detected_as_otherh():
    detection = nb.detect_document_format_details(GLUECKBM_TEXT)
    assert detection.format is DocumentFormat.OTHERH
    assert detection.reason is None
    assert (
        GLUECKBM_TEXT.splitlines()[detection.header_line_index] == GLUECKBM_HEADER
    )
    assert nb.detect_document_format(GLUECKBM_TEXT) is DocumentFormat.OTHERH


def test_the_url_never_selects_the_format(glueckbm_parser):
    under_stpete = nb.parse_document(GLUECKBM_TEXT, GLUECKBM_URL)
    under_war = nb.parse_document(
        GLUECKBM_TEXT, "https://example.invalid/war/ewz/link/other.txt"
    )
    assert under_stpete.format is under_war.format is DocumentFormat.OTHERH
    assert under_stpete.records == under_war.records


def test_two_glueckbm_headers_are_a_named_multi_section_refusal():
    """One header claims one row grammar.  A second header of the same shape
    is a compilation whose sections this parser cannot establish, so
    detection refuses by name rather than reading the second as the first."""
    text = "\n".join(
        [
            "Testdorf Glueckstal Births and Marriages, 1833-1900",
            "",
            GLUECKBM_HEADER,
            "",
            *GLUECKBM_ROWS[:3],
            "",
            GLUECKBM_HEADER,
            "",
            *GLUECKBM_ROWS[3:],
            "",
        ]
    ) + "\n"
    detection = nb.detect_document_format_details(text)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == nb.REFUSAL_CONFLICTING_HEADERS


def test_a_glueckbm_header_beside_a_known_family_header_conflicts():
    text = "\n".join(
        [
            "Testdorf Combined Volume",
            "",
            GLUECKBM_HEADER,
            "",
            *GLUECKBM_ROWS[:3],
            "",
            "Last, First        Date        Year   Place      Father     Mother",
            "",
            "Mustermann, Anna   1 Jan 1905  1905   Testdorf   Johann     Mueller, Maria",
            "Mueller, Johann    2 Feb 1906  1906   Testdorf   Karl       Weber, Anna",
            "",
        ]
    ) + "\n"
    detection = nb.detect_document_format_details(text)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == nb.REFUSAL_CONFLICTING_HEADERS


def test_a_father_only_header_still_refuses_as_missing_roles():
    """The detection change claims the three-role triple only; the generic
    father-without-mother refusal is untouched."""
    text = "\n".join(
        [
            "Testdorf Fragment",
            "",
            "Last, First        Date        Year   Place      Father",
            "",
            "Mustermann, Anna   1 Jan 1905  1905   Testdorf   Johann",
            "Mueller, Johann    2 Feb 1906  1906   Testdorf   Karl",
            "Weber, Maria       3 Mar 1907  1907   Testdorf   Gustav",
            "",
        ]
    ) + "\n"
    detection = nb.detect_document_format_details(text)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == nb.REFUSAL_MISSING_ROLES


# ---------------------------------------------------------------------------
# Parsing: one record per readable row, roles read from the labels
# ---------------------------------------------------------------------------


def test_one_record_per_readable_row_with_both_vocabularies(glueckbm_parser):
    parsed = nb.parse_document(GLUECKBM_TEXT, GLUECKBM_URL)

    assert parsed.format is DocumentFormat.OTHERH
    assert parsed.refusal_reason is None
    assert len(parsed.records) == 6
    assert [record.row_index for record in parsed.records] == list(range(6))
    assert [record.kind for record in parsed.records] == [
        "birth",
        "birth",
        "birth",
        "birth",
        "marriage",
        "birth",
    ]
    assert [record.role for record in parsed.records] == [
        "child",
        "child",
        "child",
        "child",
        "spouse",
        "child",
    ]


def test_a_birth_row_carries_the_child_the_parents_and_the_stated_birth(glueckbm_parser):
    first = nb.parse_document(GLUECKBM_TEXT, GLUECKBM_URL).records[0]

    assert first.name == "Christina"
    assert first.father == "Mustermann, Johann"
    assert first.mother == "Mueller, Anna"
    assert (first.birth_date, first.birth_place) == ("1 Jan 1880", "Testdorf")
    # A birth row states no couple and no event of its own.
    assert first.spouse is None
    assert first.child is None
    assert first.event_date is None
    assert first.event_place is None
    assert first.sex is None


def test_a_marriage_row_carries_both_endpoints_and_the_stated_marriage(glueckbm_parser):
    marriage = nb.parse_document(GLUECKBM_TEXT, GLUECKBM_URL).records[4]

    # The first two cells are the GROOM and BRIDE the header's alternates name.
    assert marriage.name == "Brenner, Johann"
    assert marriage.spouse == "Ahlberg, Anna"
    assert marriage.kind == "marriage"
    assert marriage.role == "spouse"
    assert (marriage.event_date, marriage.event_place) == ("5 May 1884", "Testdorf")
    # A marriage row states no child and no parent cells of its own.
    assert marriage.child is None
    assert marriage.father is None
    assert marriage.mother is None
    assert marriage.birth_date is None
    assert marriage.birth_place is None


def test_a_blank_place_cell_is_absence_not_an_invented_place(glueckbm_parser):
    third = nb.parse_document(GLUECKBM_TEXT, GLUECKBM_URL).records[2]
    assert (third.birth_date, third.birth_place) == ("3 Mar 1882", None)
    # A stated child descriptor is evidence, kept verbatim as the child.
    assert third.name == "stillborn son"


def test_every_record_keeps_its_row_index_and_verbatim_line(glueckbm_parser):
    parsed = nb.parse_document(GLUECKBM_TEXT, GLUECKBM_URL)
    for index, record in enumerate(parsed.records):
        assert record.row_index == index
        assert record.raw_line == GLUECKBM_ROWS[index]
        assert record.raw_line in GLUECKBM_TEXT


def test_the_bands_are_read_by_label_not_by_position(glueckbm_parser):
    """A header whose PLACE and DATE bands are swapped still reads correctly,
    because the mapping follows the labels rather than the column order."""
    parsed = nb.parse_document(GLUECKBM_SWAPPED_TEXT, GLUECKBM_URL)
    assert parsed.refusal_reason is None
    assert len(parsed.records) == 6
    first = parsed.records[0]
    assert (first.birth_date, first.birth_place) == ("1 Jan 1880", "Testdorf")


def test_a_variant_spelling_stays_a_distinct_person(glueckbm_parser):
    """INV-02: no fuzzy repair.  Two rows differing by one letter are two
    people for a human to merge, never an auto-merged identity."""
    text = "\n".join(
        [
            "Testdorf Glueckstal Births and Marriages, 1833-1900",
            "",
            GLUECKBM_HEADER,
            "",
            *GLUECKBM_ROWS[:4],
            _glueckbm_row(
                "Kessler, Wilhelm", "Weber, Christine", "Karl",
                "6 Jun 1885", "Neu Arcis", "1234567-1-001-008",
            ),
            _glueckbm_row(
                "Kessler, Wilhelm", "Weber, Christina", "Karl",
                "6 Jun 1885", "Neu Arcis", "1234567-1-001-009",
            ),
            "",
        ]
    ) + "\n"
    records = nb.parse_document(text, GLUECKBM_URL).records
    assert [record.mother for record in records[-2:]] == [
        "Weber, Christine",
        "Weber, Christina",
    ]


# ---------------------------------------------------------------------------
# Fail-closed refusals: named, document-deterministic, cacheable
# ---------------------------------------------------------------------------


def test_a_non_glueckbm_otherh_table_refuses_as_the_bucket(glueckbm_parser):
    """The OTHERH bucket holds ~25 one-off layouts.  This parser reads one of
    them, so another is named as a bucket-level refusal -- never mislabelled
    with the glueckbm grammar's own codes."""
    parsed = nb.parse_document(GENERIC_OTHERH_TEXT, GLUECKBM_URL)
    assert parsed.format is DocumentFormat.OTHERH
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_OTHERH_LAYOUT


def test_a_table_below_the_splitter_floor_refuses_by_name(glueckbm_parser):
    """Three data rows cannot establish six fixed-width bands."""
    parsed = nb.parse_document(GLUECKBM_TOO_FEW_ROWS_TEXT, GLUECKBM_URL)
    assert parsed.format is DocumentFormat.OTHERH
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_GLUECKBM_COLUMNS


def test_a_band_set_that_cannot_be_mapped_refuses(glueckbm_parser, monkeypatch):
    """The splitter succeeded but the labels do not name a child band: the
    row semantics are not establishable, so nothing is read."""
    monkeypatch.setattr(
        "odessa_tool.registers._column_cuts",
        lambda header, body: (
            [0, 27, 54, 76, 88],
            ["FATHER (GROOM)", "MOTHER (BRIDE)", "DATE", "PLACE", "SOURCE"],
        ),
    )
    parsed = nb.parse_document(GLUECKBM_TEXT, GLUECKBM_URL)
    assert parsed.format is DocumentFormat.OTHERH
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_GLUECKBM_COLUMNS


def test_a_document_with_no_readable_row_refuses(glueckbm_parser):
    parsed = nb.parse_document(GLUECKBM_NO_CHILD_TEXT, GLUECKBM_URL)
    assert parsed.format is DocumentFormat.OTHERH
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_GLUECKBM_COLUMNS


def test_a_section_rule_refuses_the_document(glueckbm_parser):
    """A standalone rule naming a section means the row grammar switches
    mid-document; this parser reads the kind per row and cannot establish the
    boundary, so it refuses rather than stamping the wrong kind."""
    parsed = nb.parse_document(GLUECKBM_SECTION_RULE_TEXT, GLUECKBM_URL)
    assert parsed.format is DocumentFormat.OTHERH
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_GLUECKBM_SECTIONS


def test_a_repeated_section_header_refuses_the_document(glueckbm_parser, monkeypatch):
    """A second header beyond detection's scan window is still a section
    boundary the parser must refuse, not read through."""
    text = "\n".join(
        [
            GLUECKBM_HEADER,
            "",
            *GLUECKBM_ROWS[:3],
            "",
            GLUECKBM_HEADER,
            "",
            *GLUECKBM_ROWS[3:],
            "",
        ]
    ) + "\n"
    monkeypatch.setattr(
        nb,
        "detect_document_format_details",
        lambda _text: nb.FormatDetection(DocumentFormat.OTHERH, 0),
    )
    with pytest.raises(nb.ParsingRefusal) as excinfo:
        tuple(nb._parse_glueckbm_records(text))
    assert excinfo.value.reason == REFUSAL_GLUECKBM_SECTIONS


def test_a_mangled_marker_is_never_a_child_called_marriage(glueckbm_parser):
    parsed = nb.parse_document(GLUECKBM_MANGLED_MARKER_TEXT, GLUECKBM_URL)
    assert parsed.format is DocumentFormat.OTHERH
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_GLUECKBM_SECTIONS


def test_a_sentinel_variant_is_still_the_couple_marker(glueckbm_parser):
    """The dash count and case vary in the corpus; the marker is the same
    statement, so it is read as a marriage rather than refused."""
    text = "\n".join(
        [
            "Testdorf Glueckstal Births and Marriages, 1833-1900",
            "",
            GLUECKBM_HEADER,
            "",
            *GLUECKBM_ROWS[:4],
            _glueckbm_row(
                "Brenner, Johann", "Ahlberg, Anna", "---- MARRIAGE ----",
                "5 May 1884", "Testdorf", "1234567-1-001-006",
            ),
            GLUECKBM_ROWS[5],
            "",
        ]
    ) + "\n"
    parsed = nb.parse_document(text, GLUECKBM_URL)
    assert parsed.refusal_reason is None
    assert parsed.records[4].kind == "marriage"
    assert parsed.records[4].spouse == "Ahlberg, Anna"


def test_a_row_with_no_child_is_skipped_and_counted(glueckbm_parser, caplog):
    """One unreadable row must not discard the document: it is skipped, its
    index is left as a gap, and the count is logged without a name."""
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        parsed = nb.parse_document(GLUECKBM_ONE_SKIPPED_ROW_TEXT, GLUECKBM_URL)
    assert parsed.refusal_reason is None
    assert [record.row_index for record in parsed.records] == [0, 2, 3, 4, 5]
    assert "1 of 6" in caplog.text
    assert "Mustermann" not in caplog.text
    assert "Mueller" not in caplog.text


def test_the_refusals_are_document_deterministic_and_cacheable():
    for reason in (
        REFUSAL_OTHERH_LAYOUT,
        REFUSAL_GLUECKBM_COLUMNS,
        REFUSAL_GLUECKBM_SECTIONS,
    ):
        assert reason not in nb._UNCACHEABLE_REFUSALS


def test_the_parser_never_re_dispatches_on_its_own():
    """A parser runs *after* detection; handed a document that is not an
    OTHERH table it refuses by name rather than parsing it as one."""
    with pytest.raises(nb.ParsingRefusal) as excinfo:
        tuple(nb._parse_glueckbm_records("A prose history with no table.\n"))
    assert excinfo.value.reason == REFUSAL_OTHERH_LAYOUT


# ---------------------------------------------------------------------------
# Parsed-document cache: the new record shape round-trips
# ---------------------------------------------------------------------------


def test_glueckbm_records_round_trip_through_the_parsed_cache(glueckbm_parser, tmp_path):
    first, first_hit = nb.parse_document_cached(
        GLUECKBM_TEXT, GLUECKBM_URL, cache_dir=tmp_path
    )
    assert first_hit is False
    assert first.format is DocumentFormat.OTHERH
    assert len(first.records) == 6

    second, second_hit = nb.parse_document_cached(
        GLUECKBM_TEXT, GLUECKBM_URL, cache_dir=tmp_path
    )
    assert second_hit is True
    assert second.format is first.format
    assert second.records == first.records
    assert all(isinstance(record, ParsedRecord) for record in second.records)
    # The parent cells and the marriage data survive the round trip.
    assert second.records[0].father == "Mustermann, Johann"
    assert second.records[4].event_date == "5 May 1884"
    assert second.records[4].spouse == "Ahlberg, Anna"


# ---------------------------------------------------------------------------
# Observability: the seam's per-document line names format/rows/refusal
# ---------------------------------------------------------------------------


def test_the_seam_logs_format_rows_and_the_named_refusal(glueckbm_parser, caplog):
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        nb.non_bessarabian_candidates(
            GLUECKBM_SECTION_RULE_TEXT, "Anna", "Mustermann", GLUECKBM_URL
        )
    text = caplog.text
    assert "format=OTHERH" in text
    assert "rows=0" in text
    assert "candidates=0" in text
    assert f"refusal={REFUSAL_GLUECKBM_SECTIONS}" in text
    assert "Mustermann" not in text
    assert "Anna" not in text


# ---------------------------------------------------------------------------
# T01 leaves the parser unregistered: the review gate is T02's work
# ---------------------------------------------------------------------------


def test_the_parser_is_deliberately_unregistered_in_this_task():
    """A glueckbm record states parent and couple relationships; registering
    it before the format gate exists would let the generic projection create
    pre-review edges.  T02 adds the gate, the candidates and the entry."""
    assert DocumentFormat.OTHERH not in nb.registered_formats()

    parsed = nb.parse_document(GLUECKBM_TEXT, GLUECKBM_URL)
    assert parsed.format is DocumentFormat.OTHERH
    assert parsed.records == ()
    assert parsed.refusal_reason == nb.REFUSAL_NO_PARSER
