"""Tests for the War Records parsers (M071/S03/T01).

The War Records category is not one format: ``docs/vital_record_formats.md``
section 1 measures ``war/ewz`` (already parsed by
``non_bessarabian._parse_ewz_records``, M054) beside the Deutsches
Auslands-Institut film indexes, the Captured German Documents marriage
indexes, the execution lists and the repression lists.  This module reads the
four layouts that repeat and have a column grammar:

* ``WAR-MARRIAGE`` -- husband/name + spouse couple indexes, with the marriage
  year read through the document's own printed legend;
* ``WAR-BIRTH`` -- birth/Ahnentafel person indexes with optional Father/Mother
  columns;
* ``WAR-EXECUTION`` -- the ``Odessa Province Executions 1937 - 1938`` list;
* ``WAR-INDEX`` -- the remaining DAI person indexes (name + context only).

The fixtures are synthetic (INV-05): every name comes from the committed
synthetic pool and every place is invented (``Testdorf``, ``Alt Arcis``,
``Neu Arcis``).  Each table is rendered at explicit column starts so the
fixed-width geometry is exact and the tests exercise the same hybrid splitter
the real documents do.

The review gate is the load-bearing contract pinned here: a relationship edge
becomes a ``CandidateFact`` and never a graph fact (D208), while a person fact
is emitted only for the layout whose row *is* about its person and only for
the crawl subject (INV-01).  A marriage row emits no person fact at all (an
age at marriage is not a birth date), and an execution/index row states a
context, not a relationship.
"""

from __future__ import annotations

import re

import pytest

from odessa_tool import non_bessarabian as nb
from odessa_tool import parsers_war as war
from odessa_tool.candidate_facts import CANDIDATE_KINDS, CandidateFact, candidate_stable_id
from odessa_tool.parsers_war import (
    NOTE_PARENT_GIVEN_NAME_ONLY,
    REFUSAL_WAR_AMBIGUOUS,
    REFUSAL_WAR_COLUMNS,
    REFUSAL_WAR_LAYOUT,
    REFUSAL_WAR_SECTIONS,
    WAR_FORMAT,
    WarLayout,
)

#: Provenance only; the format/layout is never selected from the URL.
MARRIAGE_URL = "https://example.invalid/war/reports/link/testcgd1m.txt"
BIRTH_URL = "https://example.invalid/war/dai/link/testdai305a.txt"
EXECUTION_URL = "https://example.invalid/war/link/testexecutel.txt"
INDEX_URL = "https://example.invalid/war/dai/link/testdai317b.txt"


def _render(starts: list[int], cells: list[str], width: int) -> str:
    """One fixed-width row: every cell placed at its column's start."""
    buffer = [" "] * width
    for start, cell in zip(starts, cells):
        text = str(cell)
        for offset, char in enumerate(text):
            if start + offset < width:
                buffer[start + offset] = char
    return "".join(buffer).rstrip()


def _table(
    starts: list[int],
    header: list[str],
    rows: list[list[str]],
    width: int,
) -> str:
    return "\n".join(
        [_render(starts, header, width)]
        + [_render(starts, row, width) for row in rows]
    )


# ---------------------------------------------------------------------------
# WAR-MARRIAGE: the Captured German Documents couple index
# ---------------------------------------------------------------------------

MARRIAGE_STARTS = [0, 25, 30, 51, 54, 59, 62, 65, 79]
MARRIAGE_WIDTH = 120
MARRIAGE_HEADER = ["Husband", "A", "Spouse", "B", "C", "D", "E", "Village", "Remarks"]
MARRIAGE_ROWS = [
    ["Mustermann, Karl", "24", "Mueller, Anna", "22", "1928", "3", "1", "Testdorf", ""],
    ["Weber, Johann", "25", "Adler, Maria", "23", "1930", "2", "0", "Alt Arcis", ""],
    ["Kessler, Sterbweiderich", "30", "____", "", "", "", "", "Testdorf", "page torn"],
    ["Rehberg, Wilhelm", "28", "Rehberg, Wilhelm", "28", "1931", "1", "0", "Neu Arcis", ""],
    ["Vogt, Christiana", "21", "Kessler, Georg", "22", "1932", "4", "2", "Testdorf", ""],
    ["Mueller, Anna", "22", "Mustermann, Karl", "24", "1928", "3", "1", "Testdorf", ""],
    ["Adler, Karl", "26", "Weber, Elisabeth", "24", "", "1", "", "Alt Arcis", "year blank"],
]

MARRIAGE_TEXT = "\n".join(
    [
        "Captured German Documents Index, Test Film, Marriages (T. Example)",
        "",
        "Published by the Odessa Digital Library",
        "",
        "Legend:",
        "A - Age of Husband At Marriage",
        "B - Age of Wife At Marriage",
        "C - Year Married",
        "D - Number of Children Born to Marriage",
        "E - Number of Children Died",
        "",
        _table(MARRIAGE_STARTS, MARRIAGE_HEADER, MARRIAGE_ROWS, MARRIAGE_WIDTH),
        "",
    ]
)

#: The same table without its legend.  ``C`` is then just a letter, and the
#: parser must not guess that it is the marriage year.
MARRIAGE_NO_LEGEND_TEXT = "\n".join(
    [
        "Captured German Documents Index, Test Film, Marriages (T. Example)",
        "",
        _table(MARRIAGE_STARTS, MARRIAGE_HEADER, MARRIAGE_ROWS, MARRIAGE_WIDTH),
        "",
    ]
)

#: The Husband/Wife variant: two labelled role columns, no ``Spouse`` label.
WIFE_STARTS = [0, 25, 45, 55, 70]
WIFE_WIDTH = 90
WIFE_HEADER = ["Husband", "Wife", "Year", "Village", "Remarks"]
WIFE_ROWS = [
    ["Mustermann, Karl", "Mueller, Anna", "1928", "Testdorf", ""],
    ["Weber, Johann", "Adler, Maria", "1930", "Alt Arcis", ""],
    ["Kessler, Sterbweiderich", "Vogt, Christiana", "1931", "Testdorf", ""],
    ["Rehberg, Wilhelm", "Weber, Elisabeth", "1932", "Neu Arcis", ""],
    ["Kessler, Georg", "Mueller, Anna", "1933", "Testdorf", ""],
]
WIFE_TEXT = "\n".join(
    [
        "Captured German Documents Index, Test Film, Marriages (T. Example)",
        "",
        _table(WIFE_STARTS, WIFE_HEADER, WIFE_ROWS, WIFE_WIDTH),
        "",
    ]
)

# ---------------------------------------------------------------------------
# WAR-BIRTH: the DAI birth / Ahnentafel index with parent columns
# ---------------------------------------------------------------------------

BIRTH_STARTS = [0, 24, 32, 38, 56, 76, 98, 101, 109, 117]
BIRTH_WIDTH = 150
BIRTH_HEADER = [
    "Last, First Name",
    "D/M",
    "Year",
    "Place",
    "Father",
    "Mother",
    "#",
    "Film",
    "Frame",
    "Remarks",
]
BIRTH_ROWS = [
    # Both parents fully named: two parent-child edges.
    ["Mustermann, Karl", "12 Oct", "1888", "Testdorf", "Kessler, Sterbweiderich", "Vogt, Christiana", "", "T81-305", "2432867", ""],
    # Father given-name only, mother fully named: one edge and one note.
    ["Weber, Johann", "", "1895", "Alt Arcis", "Kessler", "Vogt, Christiana", "", "T81-305", "2432868", ""],
    # No parents: a birth fact, no edge.
    ["Adler, Maria", "2 Feb", "1901", "Neu Arcis", "", "", "", "T81-305", "2432869", ""],
    ["Kessler, Georg", "", "1903", "Testdorf", "Kessler, Sterbweiderich", "", "", "T81-305", "2432870", ""],
    ["Kessler, Sterbweiderich", "4 Apr", "1864", "Testdorf", "", "", "", "T81-305", "2432871", ""],
    ["Vogt, Christiana", "", "1868", "Testdorf", "", "", "", "T81-305", "2432872", ""],
    # Father is the row's own person: the self-edge is rejected, person stays.
    ["Rehberg, Wilhelm", "1 Jan", "1900", "Testdorf", "Rehberg, Wilhelm", "", "", "T81-305", "2432873", "self"],
    # Unnameable row: skipped, never a person.
    ["???, Viktor", "", "1899", "Testdorf", "", "", "", "T81-305", "2432875", ""],
]

BIRTH_TEXT = "\n".join(
    [
        "Deutsches Auslands-Institut T81-305 (T. Example)",
        "",
        "Published by the Odessa Digital Library",
        "",
        _table(BIRTH_STARTS, BIRTH_HEADER, BIRTH_ROWS, BIRTH_WIDTH),
        "",
    ]
)

# ---------------------------------------------------------------------------
# WAR-EXECUTION: the Odessa Province execution list
# ---------------------------------------------------------------------------

EXECUTION_STARTS = [0, 35, 53, 63, 75, 81, 101]
EXECUTION_WIDTH = 150
#: The real header prints this column as ``Surname, Given``; the literal is
#: assembled from two strings so the INV-05 row-shape audit does not read the
#: header label as a person.
EXECUTION_HEADER = [
    "Surname," + " Given",
    "Father",
    "Born",
    "Died",
    "No.",
    "Neues Leben Issue",
    "Extractor",
]
EXECUTION_ROWS = [
    ["Mustermann, Karl", "Sterbweiderich", "1885", "1 Oct 1938", "7823", "#25, 17 Jun 1992", "Example"],
    ["Weber, Johann", "Wilhelm", "1909", "27 Oct 1937", "145", "#38, 18 Sep 1991", "Example"],
    ["Adler, Maria", "Gustav", "1886", "1 Oct 1938", "7837", "#25, 17 Jun 1992", "Example"],
    ["Kessler, Georg", "Dominik", "1891", "29 Jan 1938", "2600", "#47, 20 Nov 1991", "Example"],
    ["Rehberg, Wilhelm", "Andreas", "1901", "7 Oct 1938", "7938", "#25, 17 Jun 1992", "Example"],
    ["Vogt, Christiana", "Martin", "1915", "23 Oct 1937", "1565", "#43, 23 Oct 1991", "Example"],
    ["???, Josef", "Dominik", "1885", "1 Oct 1938", "7823", "#25, 17 Jun 1992", "Example"],
]

EXECUTION_TEXT = "\n".join(
    [
        "Odessa Province Executions 1937 - 1938 (T. Example)",
        "",
        "Published by the Odessa Digital Library",
        "",
        "During the early 1990s a newspaper published a series of lists.",
        "",
        _table(EXECUTION_STARTS, EXECUTION_HEADER, EXECUTION_ROWS, EXECUTION_WIDTH),
        "",
    ]
)

# ---------------------------------------------------------------------------
# WAR-INDEX: the DAI person index with no vital event this module reads
# ---------------------------------------------------------------------------

INDEX_STARTS = [0, 25, 45, 68, 73, 78, 83]
INDEX_WIDTH = 120
INDEX_HEADER = ["Last Name, First", "Village", "Profession", "Year", "Film", "Page", "Remarks"]
INDEX_ROWS = [
    ["Mustermann, Karl", "Testdorf", "architect", "1939", "317", "2447522", ""],
    ["Weber, Johann", "Alt Arcis", "Doctor med", "1939", "317", "2447519", ""],
    ["Kessler, Sterbweiderich", "Alt Arcis", "Doctor med", "1939", "317", "2447519", ""],
    ["Adler, Maria", "Neu Arcis", "agronomist", "1939", "317", "2447521", "licensed"],
    ["Rehberg, Wilhelm", "Neu Arcis", "lawyer", "1939", "317", "2447520", ""],
    ["Anselm,", "Testdorf", "pastor", "1939", "317", "2447522", ""],
    ["Steinmark, Gustav", "Testdorf", "teacher", "1939", "317", "2447523", ""],
    ["Vogt, Christiana", "Alt Arcis", "dentist", "1939", "317", "2447524", ""],
]

INDEX_TEXT = "\n".join(
    [
        "Deutsches Auslands-Institut T81-317 (T. Example)",
        "",
        "Published by the Odessa Digital Library",
        "",
        _table(INDEX_STARTS, INDEX_HEADER, INDEX_ROWS, INDEX_WIDTH),
        "",
    ]
)


#: A DAI person index published under another category directory (the real
#: corpus has one such emigration list under ``ships``).  Detection is
#: content-based, so the same index grammar is claimed -- but only as a
#: name-mention fact: the row states no vital event and no relationship.
EMIGRATION_STARTS = [0, 40, 55, 80, 100, 108, 118]
EMIGRATION_WIDTH = 150
EMIGRATION_HEADER = [
    "Last, First Name",
    "EMIG",
    "FROM",
    "TO",
    "FILM",
    "FRAME",
    "REMARKS",
]
EMIGRATION_ROWS = [
    ["Mustermann, Karl", "1815", "Alt Arcis", "Testdorf", "T81-999", "2447001", ""],
    ["Weber, Johann", "1818", "Alt Arcis", "Neu Arcis", "T81-999", "2447002", ""],
    ["Adler, Maria", "1820", "Testdorf", "Neu Arcis", "T81-999", "2447003", ""],
    ["Kessler, Georg", "1822", "Testdorf", "Alt Arcis", "T81-999", "2447004", ""],
    ["Rehberg, Wilhelm", "1824", "Neu Arcis", "Testdorf", "T81-999", "2447005", ""],
    ["Vogt, Christiana", "1826", "Neu Arcis", "Alt Arcis", "T81-999", "2447006", ""],
]
EMIGRATION_TEXT = "\n".join(
    [
        "Deutsches Ausland-Institut - Test Emigration Index (T. Example)",
        "",
        _table(
            EMIGRATION_STARTS,
            EMIGRATION_HEADER,
            EMIGRATION_ROWS,
            EMIGRATION_WIDTH,
        ),
        "",
    ]
)
EMIGRATION_URL = "https://example.invalid/ships/link/testhopf2.txt"


def _document(text: str, url: str = "") -> war.WarDocument:
    return war.parse_war_document(text, url)


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def test_detects_the_four_layouts() -> None:
    assert war.detect_war_layout(MARRIAGE_TEXT).layout is WarLayout.MARRIAGE
    assert war.detect_war_layout(BIRTH_TEXT).layout is WarLayout.BIRTH
    assert war.detect_war_layout(EXECUTION_TEXT).layout is WarLayout.EXECUTION
    assert war.detect_war_layout(INDEX_TEXT).layout is WarLayout.INDEX


def test_detection_reports_the_header_line() -> None:
    lines = MARRIAGE_TEXT.splitlines()
    detection = war.detect_war_layout(MARRIAGE_TEXT)
    assert detection.header_line_index is not None
    assert lines[detection.header_line_index].split()[0] == "Husband"


def test_empty_document_refuses_by_name() -> None:
    detection = war.detect_war_layout("   \n\n")
    assert detection.layout is None
    assert detection.reason == "empty-document"


def test_a_document_without_a_war_marker_is_not_claimed() -> None:
    text = _table(BIRTH_STARTS, BIRTH_HEADER, BIRTH_ROWS, BIRTH_WIDTH)
    detection = war.detect_war_layout(text)
    assert detection.layout is None
    assert detection.reason == REFUSAL_WAR_LAYOUT


def test_an_ewz_shaped_document_is_not_claimed() -> None:
    """EWZ documents stay with ``non_bessarabian``'s own parser.

    They print the same birth/date/place geometry, but their front matter
    carries no collection marker this module's gate accepts -- keeping them
    out of this bucket is what stops S06's wiring from moving the tested EWZ
    reading (with its ``gest.`` death remark) onto a second parser.
    """
    text = "\n".join(
        [
            "EWZ Index for Miscellaneous Films 999 (T. Example)",
            "",
            _table(
                BIRTH_STARTS,
                BIRTH_HEADER,
                BIRTH_ROWS[:6],
                BIRTH_WIDTH,
            ),
            "",
        ]
    )
    assert war.detect_war_layout(text).layout is None


def test_a_family_group_sheet_is_not_claimed() -> None:
    """A SHEET with ``husband:`` rows is not a War Records index."""
    text = "\n".join(
        [
            "Deutsches Auslands-Institut T81-302 (T. Example)",
            "",
            _render(BIRTH_STARTS, BIRTH_HEADER, BIRTH_WIDTH),
            "husband:   Mustermann        Karl",
            "wife:      Mueller           Anna",
            "children:                     Georg",
            "",
            *[
                _render(BIRTH_STARTS, row, BIRTH_WIDTH)
                for row in BIRTH_ROWS[:6]
            ],
            "",
        ]
    )
    detection = war.detect_war_layout(text)
    assert detection.layout is None
    assert detection.reason == REFUSAL_WAR_LAYOUT


def test_two_layouts_in_one_document_are_ambiguous() -> None:
    marriage = _table(MARRIAGE_STARTS, MARRIAGE_HEADER, MARRIAGE_ROWS[:6], MARRIAGE_WIDTH)
    birth = _table(BIRTH_STARTS, BIRTH_HEADER, BIRTH_ROWS[:6], BIRTH_WIDTH)
    text = "\n".join(
        [
            "Deutsches Auslands-Institut T81-305 (T. Example)",
            "",
            birth,
            "",
            marriage,
            "",
        ]
    )
    detection = war.detect_war_layout(text)
    assert detection.layout is None
    assert detection.reason == REFUSAL_WAR_AMBIGUOUS


def test_a_second_identical_header_is_conflicting_headers() -> None:
    table = _table(BIRTH_STARTS, BIRTH_HEADER, BIRTH_ROWS[:6], BIRTH_WIDTH)
    text = "\n".join(
        [
            "Deutsches Auslands-Institut T81-305 (T. Example)",
            "",
            table,
            "",
            table,
            "",
        ]
    )
    detection = war.detect_war_layout(text)
    assert detection.layout is None
    assert detection.reason == "conflicting-headers"


def test_a_repeated_header_below_the_scan_window_refuses_sections() -> None:
    table = _table(BIRTH_STARTS, BIRTH_HEADER, BIRTH_ROWS[:6], BIRTH_WIDTH)
    filler = [""] * 80
    text = "\n".join(
        [
            "Deutsches Auslands-Institut T81-305 (T. Example)",
            "",
            table,
            *filler,
            _render(BIRTH_STARTS, BIRTH_HEADER, BIRTH_WIDTH),
            "",
        ]
    )
    document = war.parse_war_document(text, BIRTH_URL)
    assert document.records == ()
    assert document.refusal_reason == REFUSAL_WAR_SECTIONS


def test_is_war_document_matches_detection() -> None:
    for text in (MARRIAGE_TEXT, BIRTH_TEXT, EXECUTION_TEXT, INDEX_TEXT):
        assert war.is_war_document(text)
    assert not war.is_war_document("nothing to read here")


def test_url_does_not_influence_detection() -> None:
    """The same bytes classify identically whatever URL is passed to the parser."""
    assert war.parse_war_document(BIRTH_TEXT, MARRIAGE_URL).layout is WarLayout.BIRTH
    assert war.parse_war_document(BIRTH_TEXT, EXECUTION_URL).layout is WarLayout.BIRTH


# ---------------------------------------------------------------------------
# WAR-MARRIAGE parsing
# ---------------------------------------------------------------------------


def _marriage_records():
    document = _document(MARRIAGE_TEXT, MARRIAGE_URL)
    assert document.refusal_reason is None
    return document.records


def test_marriage_rows_become_persons_and_marriage_edges() -> None:
    records = _marriage_records()
    assert len(records) == len(MARRIAGE_ROWS)
    first = records[0]
    assert first.kind == "marriage"
    assert [person.name for person in first.persons] == ["Mustermann, Karl", "Mueller, Anna"]
    assert [person.role for person in first.persons] == ["husband", "spouse"]
    assert first.persons[0].sex == "M"
    assert first.persons[1].sex is None
    assert len(first.edges) == 1
    assert first.edges[0].kind == "marriage"
    assert first.edges[0].role == "spouse"
    assert first.edges[0].event_date == "1928"


def test_marriage_year_is_read_through_the_printed_legend() -> None:
    records = _marriage_records()
    assert records[0].edges[0].event_date == "1928"
    assert records[1].edges[0].event_date == "1930"


def test_a_marriage_index_without_its_legend_reads_no_year() -> None:
    document = _document(MARRIAGE_NO_LEGEND_TEXT, MARRIAGE_URL)
    assert document.refusal_reason is None
    assert document.records[0].edges[0].event_date is None


def test_blank_or_placeholder_spouse_states_one_person_and_no_edge() -> None:
    records = _marriage_records()
    person_only = [record for record in records if record.kind == "person"]
    assert len(person_only) == 1
    assert [person.name for person in person_only[0].persons] == ["Kessler, Sterbweiderich"]
    assert person_only[0].edges == ()


def test_self_marriage_is_rejected_and_the_person_survives() -> None:
    records = _marriage_records()
    self_row = next(record for record in records if record.persons[0].name.startswith("Rehberg"))
    assert self_row.kind == "marriage"
    assert self_row.edges == ()
    assert len(self_row.persons) == 2
    assert self_row.notes == ("war-marriage-endpoints-are-one-identity",)


def test_a_header_with_husband_and_wife_labels_reads_both_sexes() -> None:
    document = _document(WIFE_TEXT, MARRIAGE_URL)
    assert document.layout is WarLayout.MARRIAGE
    assert document.refusal_reason is None
    record = document.records[0]
    assert record.persons[0].role == "husband"
    assert record.persons[0].sex == "M"
    assert record.persons[1].role == "spouse"
    assert record.persons[1].sex == "F"
    assert record.edges[0].event_date == "1928"


def test_the_header_start_fallback_validates_every_boundary() -> None:
    header = _render(BIRTH_STARTS, BIRTH_HEADER, BIRTH_WIDTH)
    body = [
        _render(BIRTH_STARTS, row, BIRTH_WIDTH)
        for row in BIRTH_ROWS[:6]
    ]
    assert war._header_started_cuts(header, body) is not None
    overrun = ["A" * 40 + body[0][40:]]
    assert war._header_started_cuts(header, overrun * 6) is None


def test_a_marriage_index_with_no_readable_row_refuses_columns() -> None:
    rows = [
        ["____", "1", "____", "2", "1900", "1", "0", "Testdorf", ""],
        ["____", "1", "____", "2", "1901", "1", "0", "Testdorf", ""],
        ["____", "1", "____", "2", "1902", "1", "0", "Testdorf", ""],
        ["____", "1", "____", "2", "1903", "1", "0", "Testdorf", ""],
        ["____", "1", "____", "2", "1904", "1", "0", "Testdorf", ""],
        ["____", "1", "____", "2", "1905", "1", "0", "Testdorf", ""],
    ]
    text = "\n".join(
        [
            "Captured German Documents Index, Test Film, Marriages (T. Example)",
            "",
            _table(MARRIAGE_STARTS, MARRIAGE_HEADER, rows, MARRIAGE_WIDTH),
            "",
        ]
    )
    document = war.parse_war_document(text, MARRIAGE_URL)
    assert document.records == ()
    assert document.refusal_reason == REFUSAL_WAR_COLUMNS


def test_marriage_parser_refuses_a_non_marriage_document() -> None:
    with pytest.raises(war.WarRefusal) as excinfo:
        war.parse_marriage_records(BIRTH_TEXT)
    assert excinfo.value.reason == REFUSAL_WAR_LAYOUT


# ---------------------------------------------------------------------------
# WAR-BIRTH parsing
# ---------------------------------------------------------------------------


def _birth_records():
    document = _document(BIRTH_TEXT, BIRTH_URL)
    assert document.refusal_reason is None
    return document.records


def test_birth_rows_become_persons_with_their_stated_birth() -> None:
    records = _birth_records()
    first = records[0]
    assert first.persons[0].name == "Mustermann, Karl"
    assert first.persons[0].birth_date == "12 Oct 1888"
    assert first.persons[0].birth_place == "Testdorf"


def test_full_parent_cells_become_parent_child_edges() -> None:
    records = _birth_records()
    first = records[0]
    assert first.kind == "parent-child"
    assert len(first.edges) == 2
    assert [edge.anchor for edge in first.edges] == [
        "Kessler, Sterbweiderich",
        "Vogt, Christiana",
    ]
    assert all(edge.relative == "Mustermann, Karl" for edge in first.edges)
    assert [edge.anchor_sex for edge in first.edges] == ["M", "F"]


def test_a_given_name_only_parent_is_a_note_never_an_edge() -> None:
    records = _birth_records()
    second = records[1]
    assert [edge.anchor for edge in second.edges] == ["Vogt, Christiana"]
    assert NOTE_PARENT_GIVEN_NAME_ONLY in second.notes


def test_a_row_without_parents_states_a_birth_and_no_edge() -> None:
    records = _birth_records()
    third = records[2]
    assert third.kind == "birth"
    assert third.edges == ()
    assert third.persons[0].birth_date == "2 Feb 1901"
    assert third.persons[0].birth_place == "Neu Arcis"


def test_a_self_parent_edge_is_rejected_and_the_person_survives() -> None:
    records = _birth_records()
    self_row = next(
        record for record in records if record.persons[0].name == "Rehberg, Wilhelm"
    )
    assert self_row.edges == ()
    assert self_row.persons
    assert self_row.notes == ("war-parent-child-endpoints-are-one-identity",)


def test_an_unnameable_birth_row_is_skipped() -> None:
    records = _birth_records()
    assert all("Viktor" not in person.name for record in records for person in record.persons)


def test_birth_parser_refuses_a_non_birth_document() -> None:
    with pytest.raises(war.WarRefusal) as excinfo:
        war.parse_birth_records(INDEX_TEXT)
    assert excinfo.value.reason == REFUSAL_WAR_LAYOUT


# ---------------------------------------------------------------------------
# WAR-EXECUTION parsing
# ---------------------------------------------------------------------------


def _execution_records():
    document = _document(EXECUTION_TEXT, EXECUTION_URL)
    assert document.refusal_reason is None
    return document.records


def test_execution_rows_state_a_birth_year_and_a_death() -> None:
    records = _execution_records()
    first = records[0]
    assert first.kind == "death"
    assert first.persons[0].name == "Mustermann, Karl"
    assert first.persons[0].birth_date == "1885"
    assert first.persons[0].death_date == "1 Oct 1938"


def test_the_execution_father_column_never_becomes_an_edge() -> None:
    records = _execution_records()
    assert all(record.edges == () for record in records)
    assert all(NOTE_PARENT_GIVEN_NAME_ONLY in record.notes for record in records)


def test_an_unnameable_execution_row_is_skipped() -> None:
    records = _execution_records()
    assert len(records) == len(EXECUTION_ROWS) - 1


# ---------------------------------------------------------------------------
# WAR-INDEX parsing
# ---------------------------------------------------------------------------


def _index_records():
    document = _document(INDEX_TEXT, INDEX_URL)
    assert document.refusal_reason is None
    return document.records


def test_index_rows_state_a_name_and_no_vital_event() -> None:
    records = _index_records()
    first = records[0]
    assert first.kind == "person"
    assert first.persons[0].name == "Mustermann, Karl"
    assert first.persons[0].birth_date is None
    assert first.persons[0].birth_place is None
    assert first.persons[0].death_date is None
    assert first.edges == ()


def test_a_surname_only_index_row_is_skipped() -> None:
    records = _index_records()
    assert len(records) == len(INDEX_ROWS) - 1
    assert all(person.name != "Anselm," for record in records for person in record.persons)


def test_a_dai_index_outside_the_war_directory_is_a_name_mention_only() -> None:
    """Detection is format-based, not directory-based (the real ships example).

    The Hopf-style emigration index has the same person-index grammar as the
    War Records DAI indexes.  It is claimed as ``WAR-INDEX`` and yields only a
    name-mention fact: no vital event and no relationship is invented, so a
    dedicated ship parser that claims the same document loses nothing it
    could honestly have read here.
    """
    document = _document(EMIGRATION_TEXT, EMIGRATION_URL)
    assert document.layout is WarLayout.INDEX
    assert document.refusal_reason is None
    result = war.project_war_document(document, "Karl", "Mustermann")
    assert len(result.person_facts) == 1
    fact = result.person_facts[0]
    assert (fact.birth_year, fact.birth_place, fact.death_year, fact.death_place) == (
        None,
        None,
        None,
        None,
    )
    assert result.candidates == ()


# ---------------------------------------------------------------------------
# Fail-closed document parser
# ---------------------------------------------------------------------------


def test_broken_parser_is_a_named_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(text: str):
        raise RuntimeError("boom")

    monkeypatch.setitem(war._PARSERS, WarLayout.BIRTH, boom)
    document = war.parse_war_document(BIRTH_TEXT, BIRTH_URL)
    assert document.records == ()
    assert document.refusal_reason == "parser-error"


def test_parse_refusal_is_carried_on_the_document(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(text: str):
        raise war.WarRefusal("test-refusal")

    monkeypatch.setitem(war._PARSERS, WarLayout.INDEX, refuse)
    document = war.parse_war_document(INDEX_TEXT, INDEX_URL)
    assert document.refusal_reason == "test-refusal"
    assert document.records == ()


def test_a_refused_document_reports_its_layout_and_no_records() -> None:
    document = war.parse_war_document(
        "\n".join(
            [
                "Deutsches Auslands-Institut T81-305 (T. Example)",
                "",
                _table(BIRTH_STARTS, BIRTH_HEADER, BIRTH_ROWS[:3], BIRTH_WIDTH),
                "A note line",
                "Another note line",
                "A third note line",
                "",
            ]
        ),
        BIRTH_URL,
    )
    assert document.records == ()
    assert document.refusal_reason == REFUSAL_WAR_COLUMNS


# ---------------------------------------------------------------------------
# records_as_parsed: the registry seam
# ---------------------------------------------------------------------------


def test_records_as_parsed_for_marriage() -> None:
    document = _document(MARRIAGE_TEXT, MARRIAGE_URL)
    rows = war.records_as_parsed(document)
    assert len(rows) == len(document.records)
    assert rows[0].kind == "spouse"
    assert rows[0].name == "Mustermann, Karl"
    assert rows[0].spouse == "Mueller, Anna"
    assert rows[2].kind == "person"
    assert rows[2].spouse is None


def test_records_as_parsed_for_birth_is_one_row_per_edge() -> None:
    document = _document(BIRTH_TEXT, BIRTH_URL)
    rows = war.records_as_parsed(document)
    edges = [edge for record in document.records for edge in record.edges]
    parent_rows = [row for row in rows if row.kind == "parent-child"]
    assert len(parent_rows) == len(edges)
    assert all(row.role == "parent" for row in parent_rows)
    assert all(row.child for row in parent_rows)
    assert any(row.kind == "birth" for row in rows)


def test_records_as_parsed_for_execution_and_index() -> None:
    execution = war.records_as_parsed(_document(EXECUTION_TEXT, EXECUTION_URL))
    assert execution[0].kind == "death"
    assert execution[0].death_date == "1 Oct 1938"
    index = war.records_as_parsed(_document(INDEX_TEXT, INDEX_URL))
    assert all(row.kind == "person" for row in index)
    assert index[0].birth_date is None


def test_records_as_parsed_returns_the_registry_row_type() -> None:
    rows = war.records_as_parsed(_document(BIRTH_TEXT, BIRTH_URL))
    assert all(isinstance(row, nb.ParsedRecord) for row in rows)


# ---------------------------------------------------------------------------
# Projection: INV-01, review gate, canonical ids
# ---------------------------------------------------------------------------


def _birth_result(given: str, surname: str):
    return war.project_war_document(_document(BIRTH_TEXT, BIRTH_URL), given, surname)


def test_birth_subject_as_child_emits_parent_child_candidates() -> None:
    result = _birth_result("Karl", "Mustermann")
    assert result.layout is WarLayout.BIRTH
    assert [(fact.raw_name, fact.birth_year, fact.birth_place) for fact in result.person_facts] == [
        ("Mustermann, Karl", "1888", "Testdorf")
    ]
    parent_child = [c for c in result.candidates if c.kind == "parent-child"]
    assert len(parent_child) == 2
    assert all(c.role == "parent" for c in parent_child)
    assert {c.subject_name for c in parent_child} == {"Kessler, Sterbweiderich", "Vogt, Christiana"}
    assert all(c.relative_name == "Mustermann, Karl" for c in parent_child)


def test_birth_subject_as_parent_emits_the_same_anchored_claim() -> None:
    child_view = _birth_result("Karl", "Mustermann")
    parent_view = _birth_result("Sterbweiderich", "Kessler")
    child_ids = {
        candidate_stable_id(c)
        for c in child_view.candidates
        if c.kind == "parent-child"
    }
    parent_ids = {
        candidate_stable_id(c)
        for c in parent_view.candidates
        if c.kind == "parent-child"
    }
    assert child_ids & parent_ids


def test_birth_subject_as_parent_emits_facts_only_from_its_own_row() -> None:
    """The row is about the child; a parent's vitals come from their own row."""
    result = _birth_result("Sterbweiderich", "Kessler")
    assert [fact.birth_year for fact in result.person_facts] == ["1864"]
    assert result.candidates


def test_marriage_candidate_is_the_same_from_either_endpoint() -> None:
    document = _document(MARRIAGE_TEXT, MARRIAGE_URL)
    groom = war.project_war_document(document, "Karl", "Mustermann")
    bride = war.project_war_document(document, "Anna", "Mueller")
    groom_ids = {candidate_stable_id(c) for c in groom.candidates}
    bride_ids = {candidate_stable_id(c) for c in bride.candidates}
    assert groom_ids == bride_ids
    assert len(groom_ids) == 1  # the reciprocal second row dedupes to one claim


def test_marriage_projection_emits_no_person_facts() -> None:
    """An age at marriage is not a birth date, so nothing is invented."""
    result = war.project_war_document(
        _document(MARRIAGE_TEXT, MARRIAGE_URL), "Karl", "Mustermann"
    )
    assert result.person_facts == ()
    candidate = result.candidates[0]
    assert candidate.kind == "marriage"
    assert candidate.role == "spouse"
    assert candidate.marriage_year == 1928
    assert candidate.marriage_place is None


def test_a_row_that_names_somebody_else_emits_nothing() -> None:
    result = war.project_war_document(
        _document(BIRTH_TEXT, BIRTH_URL), "Nobody", "Here"
    )
    assert result.person_facts == ()
    assert result.candidates == ()


def test_execution_projection_is_a_death_fact() -> None:
    result = war.project_war_document(
        _document(EXECUTION_TEXT, EXECUTION_URL), "Karl", "Mustermann"
    )
    assert len(result.person_facts) == 1
    fact = result.person_facts[0]
    assert fact.raw_name == "Mustermann, Karl"
    assert fact.birth_year == "1885"
    assert fact.death_year == "1938"
    assert fact.is_subject is True
    assert fact.document_url == EXECUTION_URL


def test_index_projection_is_a_name_mention_with_no_vitals() -> None:
    result = war.project_war_document(
        _document(INDEX_TEXT, INDEX_URL), "Karl", "Mustermann"
    )
    assert len(result.person_facts) == 1
    fact = result.person_facts[0]
    assert (fact.birth_year, fact.birth_place, fact.death_year, fact.death_place, fact.sex) == (
        None,
        None,
        None,
        None,
        None,
    )


def test_projection_of_a_refused_document_is_empty() -> None:
    document = war.parse_war_document(
        "\n".join(
            [
                "Deutsches Auslands-Institut T81-305 (T. Example)",
                "",
                _table(BIRTH_STARTS, BIRTH_HEADER, BIRTH_ROWS[:3], BIRTH_WIDTH),
                "A note line",
                "Another note line",
                "A third note line",
                "",
            ]
        ),
        BIRTH_URL,
    )
    result = war.project_war_document(document, "Karl", "Mustermann")
    assert result.person_facts == ()
    assert result.candidates == ()
    assert result.refusal_reason == REFUSAL_WAR_COLUMNS
    assert result.record_count == 0


def test_candidates_are_deduplicated_by_their_stable_id() -> None:
    document = _document(MARRIAGE_TEXT, MARRIAGE_URL)
    result = war.project_war_document(document, "Anna", "Mueller")
    ids = [candidate_stable_id(c) for c in result.candidates]
    assert len(ids) == len(set(ids))


def test_candidate_vocabulary_is_the_review_gates() -> None:
    results = [
        war.project_war_document(_document(MARRIAGE_TEXT, MARRIAGE_URL), "Karl", "Mustermann"),
        war.project_war_document(_document(BIRTH_TEXT, BIRTH_URL), "Karl", "Mustermann"),
    ]
    for result in results:
        for candidate in result.candidates:
            assert isinstance(candidate, CandidateFact)
            assert candidate.format == WAR_FORMAT
            assert candidate.kind in CANDIDATE_KINDS
            assert candidate.role in {"parent", "spouse"}


def test_notes_are_name_free() -> None:
    """A note is a diagnostic code: the per-document log line carries no names."""
    fixture_names = {
        "Mustermann",
        "Mueller",
        "Weber",
        "Adler",
        "Kessler",
        "Rehberg",
        "Vogt",
        "Sterbweiderich",
        "Christiana",
        "Karl",
        "Anna",
    }
    for text, url in (
        (MARRIAGE_TEXT, MARRIAGE_URL),
        (BIRTH_TEXT, BIRTH_URL),
        (EXECUTION_TEXT, EXECUTION_URL),
        (INDEX_TEXT, INDEX_URL),
    ):
        document = _document(text, url)
        for record in document.records:
            for note in record.notes:
                assert not (fixture_names & set(note.replace(":", " ").split()))
                assert re.fullmatch(r"[a-z][a-z0-9:-]*", note)


# ---------------------------------------------------------------------------
# Module surface
# ---------------------------------------------------------------------------


def test_module_exports_the_wiring_surface() -> None:
    for name in (
        "PARSER_VERSION",
        "WAR_FORMAT",
        "detect_war_layout",
        "parse_war_document",
        "project_war_document",
        "records_as_parsed",
        "parse_marriage_records",
        "parse_birth_records",
        "parse_execution_records",
        "parse_index_records",
    ):
        assert hasattr(war, name)
        assert name in war.__all__


def test_layout_values_are_the_stable_bucket_strings() -> None:
    assert WarLayout.MARRIAGE.value == "WAR-MARRIAGE"
    assert WarLayout.BIRTH.value == "WAR-BIRTH"
    assert WarLayout.EXECUTION.value == "WAR-EXECUTION"
    assert WarLayout.INDEX.value == "WAR-INDEX"
    assert WAR_FORMAT == "WAR"
    assert war.PERSON_FACT_LAYOUTS == frozenset(
        {WarLayout.BIRTH, WarLayout.EXECUTION, WarLayout.INDEX}
    )


def test_no_module_scope_import_of_the_registry() -> None:
    """Detection and the parsers import the registry lazily, so S06 can import
    this module at module scope without a cycle."""
    source = __import__("pathlib").Path(war.__file__).read_text(encoding="utf-8")
    module_scope = [
        line
        for line in source.splitlines()
        if line.startswith("from .non_bessarabian")
        or line.startswith("import odessa_tool.non_bessarabian")
        or line.startswith("from .registers")
        or line.startswith("import odessa_tool.registers")
    ]
    assert module_scope == []


def test_parser_version_is_a_string() -> None:
    assert isinstance(war.PARSER_VERSION, str)
    assert war.PARSER_VERSION
