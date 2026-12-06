"""Tests for the CHRONICLE narrative-index detection (M082/S01/T01).

A village-chronicle compilation states its rows **given-first**: a full name
with **no comma** between the name tokens, then ``, born``.  That anchor is
disjoint from the PROSE layout's ``Surname, Given`` comma anchor
(:mod:`odessa_tool.parsers_prose_spouse_land`), so a PROSE obituary row never
matches -- the property that lets detection claim CHRONICLE ahead of the
generic PROSE fallback without re-bucketing an obituary.

The fixtures are synthetic (INV-05): every name comes from the committed
synthetic pool (Mustermann / Mueller / Weber / Adler / Kessler / Vogt /
Rehberg) and every place is invented (``Testdorf``, ``Alt Arcis``); the title
line is a ``<place> village chronicle, <period>`` front-matter line the scan
skips when reporting the first row.
"""

from __future__ import annotations

import pytest

from odessa_tool import parsers_chronicle as chronicle
from odessa_tool.parsers_chronicle import (
    CHRONICLE_FORMAT,
    REFUSAL_CHRONICLE_AMBIGUOUS,
    REFUSAL_CHRONICLE_LAYOUT,
    REFUSAL_CHRONICLE_ROW,
    ChronicleDetection,
    ChronicleEdge,
    ChroniclePerson,
    ChronicleRecord,
    ChronicleRefusal,
    detect_chronicle_layout,
    is_chronicle_document,
)

# ---------------------------------------------------------------------------
# The synthetic fixtures
# ---------------------------------------------------------------------------

#: A chronicle with a leading title line the detector must skip.  Every row is
#: given-first ``Given Surname, born ...`` -- no comma between the name tokens.
CHRONICLE_TEXT = "\n".join(
    [
        "Testdorf village chronicle, 1880-1920 (T. Example)",
        "",
        "Anna Mustermann, born 12 Oct 1888 in Testdorf, son of Johann Mustermann and Maria Weber",
        "Johann Adler, born 3 Mar 1890 in Alt Arcis, son of Georg Adler and Anna Kessler",
        "Maria Weber, born 7 Jul 1894 in Testdorf, daughter of Karl Weber and Anna Vogt",
        "Georg Kessler, born 21 Jan 1897 in Alt Arcis, son of Friedrich Kessler and Maria Rehberg",
    ]
)

#: The PROSE obituary shape: ``Surname, Given`` comma rows.  None of these
#: lines may be claimed by the chronicle grammar.
PROSE_OBITUARY_TEXT = "\n".join(
    [
        "Testdorf Obituary Notes, 1950-1960",
        "",
        "Mustermann, Karl - 12 Aug 1888 - 3 Mar 1956, age 67, sp. Mueller, Anna",
        "Weber, Johann - died 9 Aug 1931, age 84, son of Kessler, Friedrich",
        "Adler, Maria - 1897/1916, wife of Rehberg, Wilhelm",
    ]
)

#: Two chronicle rows -- one below :data:`_MIN_CHRONICLE_ROWS`.
TOO_FEW_ROWS_TEXT = "\n".join(
    [
        "Testdorf village chronicle, 1880-1920",
        "",
        "Anna Mustermann, born 12 Oct 1888 in Testdorf",
        "Johann Adler, born 3 Mar 1890 in Alt Arcis",
    ]
)

#: A mixed narrative+table compilation: chronicle rows plus a fixed-width
#: columnar table header.  The detector must refuse by name rather than guess
#: where the narrative section ends and the table begins.
MIXED_COMPILATION_TEXT = "\n".join(
    [
        "Testdorf village chronicle, 1880-1920",
        "Name              Born        Place             Father",
        "",
        "Anna Mustermann, born 12 Oct 1888 in Testdorf, son of Johann Mustermann",
        "Johann Adler, born 3 Mar 1890 in Alt Arcis, son of Georg Adler",
        "Maria Weber, born 7 Jul 1894 in Testdorf, daughter of Karl Weber",
    ]
)


# ---------------------------------------------------------------------------
# Contracts
# ---------------------------------------------------------------------------


def test_module_exposes_its_contract_names() -> None:
    """The constants, dataclass, detector and helper are all importable."""
    assert CHRONICLE_FORMAT == "CHRONICLE"
    assert REFUSAL_CHRONICLE_LAYOUT == "chronicle-layout-unreadable"
    assert REFUSAL_CHRONICLE_AMBIGUOUS == "chronicle-layout-ambiguous"
    assert chronicle._MIN_CHRONICLE_ROWS == 3
    detection = detect_chronicle_layout(CHRONICLE_TEXT)
    assert isinstance(detection, ChronicleDetection)
    assert isinstance(chronicle.is_chronicle_document, object)


def test_detection_dataclass_is_frozen() -> None:
    """A detection is a value: mutation is a programming error."""
    detection = ChronicleDetection(format=CHRONICLE_FORMAT)
    with pytest.raises(Exception):
        detection.format = None  # type: ignore[misc]


def test_chronicle_rows_are_detected_with_the_first_row_index() -> None:
    """The title line is skipped; the header index is the first row."""
    detection = detect_chronicle_layout(CHRONICLE_TEXT)
    assert detection.format == CHRONICLE_FORMAT
    assert detection.reason is None
    lines = CHRONICLE_TEXT.splitlines()
    assert detection.header_line_index == 2
    assert lines[detection.header_line_index].startswith("Anna Mustermann")


def test_prose_obituary_is_not_claimed() -> None:
    """A ``Surname, Given`` obituary has no given-first ``born`` anchor."""
    detection = detect_chronicle_layout(PROSE_OBITUARY_TEXT)
    assert detection.format is None
    assert detection.reason == REFUSAL_CHRONICLE_LAYOUT


def test_none_and_blank_text_are_empty_documents() -> None:
    """Empty input is the reused ``empty-document`` refusal name."""
    for blank in (None, "", "   \n\t\n"):
        detection = detect_chronicle_layout(blank)
        assert detection.format is None
        assert detection.reason == "empty-document"


def test_fewer_than_the_floor_refuses_by_name() -> None:
    """Two rows are front matter or a format this module cannot read."""
    detection = detect_chronicle_layout(TOO_FEW_ROWS_TEXT)
    assert detection.format is None
    assert detection.reason == REFUSAL_CHRONICLE_LAYOUT


def test_mixed_compilation_refuses_as_ambiguous() -> None:
    """Chronicle rows beside a columnar header cannot be sectioned."""
    detection = detect_chronicle_layout(MIXED_COMPILATION_TEXT)
    assert detection.format is None
    assert detection.reason == REFUSAL_CHRONICLE_AMBIGUOUS


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (CHRONICLE_TEXT, True),
        (PROSE_OBITUARY_TEXT, False),
        (TOO_FEW_ROWS_TEXT, False),
        (MIXED_COMPILATION_TEXT, False),
        (None, False),
    ],
)
def test_is_chronicle_document_matches_the_detector(
    text: str | None, expected: bool
) -> None:
    """The boolean helper is exactly ``format is not None``."""
    assert is_chronicle_document(text) is expected
    assert is_chronicle_document(text) is (
        detect_chronicle_layout(text).format is not None
    )


# ---------------------------------------------------------------------------
# The persons-and-edges row model (M082/S02/T01)
# ---------------------------------------------------------------------------


def test_record_model_dataclasses_are_importable_and_frozen() -> None:
    """The record model is a value: mutation is a programming error.

    ``None`` on a field means "the row did not state it", so a default-built
    person and edge are valid (not placeholders for blank cells).
    """
    assert REFUSAL_CHRONICLE_ROW == "chronicle-row-unreliable"

    person = ChroniclePerson(name="Anna Mustermann", role="person")
    assert person.sex is None
    assert person.birth_date is None
    assert person.birth_place is None
    with pytest.raises(Exception):
        person.role = "parent"  # type: ignore[misc]

    edge = ChronicleEdge(
        kind="parent-child",
        role="parent",
        anchor="Johann Mustermann",
        relative="Anna Mustermann",
    )
    assert edge.event_date is None
    with pytest.raises(Exception):
        edge.anchor = "Maria Weber"  # type: ignore[misc]

    record = ChronicleRecord(row_index=0, raw_line="raw", kind="person")
    assert record.persons == ()
    assert record.edges == ()
    assert record.notes == ()
    with pytest.raises(Exception):
        record.kind = "birth"  # type: ignore[misc]

    refusal = ChronicleRefusal(REFUSAL_CHRONICLE_ROW)
    assert refusal.reason == REFUSAL_CHRONICLE_ROW
    assert isinstance(refusal, Exception)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("12 Oct 1888", 1888),
        ("3 Mar 1890", 1890),
        ("1888", 1888),
        ("born 7 Jul 1894 in Testdorf", 1894),
        (None, None),
        ("", None),
        ("no year here", None),
        ("12345", None),
    ],
)
def test_year_int_extracts_the_four_digit_year(
    value: str | None, expected: int | None
) -> None:
    """A verbatim date yields its 4-digit year; absence and noise yield None."""
    assert chronicle._year_int(value) == expected


def test_usable_given_first_name_accepts_a_full_name_only() -> None:
    """A given-first full name is usable; a bare token or digits are not."""
    assert chronicle._usable_given_first_name("Anna Mustermann")
    assert chronicle._usable_given_first_name("Johann Karl Mustermann")
    assert not chronicle._usable_given_first_name("Anna")
    assert not chronicle._usable_given_first_name("Anna 2 Mustermann")
    assert not chronicle._usable_given_first_name("Anna2 Mustermann")
    # The chronicle row is given-first; the PROSE ``Surname, Given`` comma
    # form is never this layout's anchor.
    assert not chronicle._usable_given_first_name("Mustermann, Anna")
    assert not chronicle._usable_given_first_name("")
    assert not chronicle._usable_given_first_name(None)


def test_identity_of_reads_a_key_or_refuses_an_unusable_name() -> None:
    """The INV-02 identity key comes only from a name with both parts.

    A given-first full name resolves through ``person_identity_key``; a bare
    token (no surname half) is not an identity and yields ``None``.  No two
    spellings are compared here -- that is the T03 guard.
    """
    key = chronicle._identity_of("Anna Mustermann")
    assert key is not None
    assert key.is_matchable
    assert chronicle._identity_of("Anna") is None


@pytest.mark.parametrize(
    ("rest", "birth_date", "birth_place", "relation_rest"),
    [
        (
            "12 Oct 1888 in Testdorf, son of Johann Mustermann and Maria Weber",
            "12 Oct 1888",
            "Testdorf",
            "son of Johann Mustermann and Maria Weber",
        ),
        ("1888 in Testdorf, daughter of Karl Weber", "1888", "Testdorf", "daughter of Karl Weber"),
        ("12 Oct 1888, son of Johann Mustermann", "12 Oct 1888", None, "son of Johann Mustermann"),
        ("in Testdorf", None, "Testdorf", ""),
    ],
)
def test_parse_born_clause_extracts_stated_date_and_place(
    rest: str,
    birth_date: str | None,
    birth_place: str | None,
    relation_rest: str,
) -> None:
    """Date, place and the remaining relation clause each stay verbatim."""
    assert chronicle._parse_born_clause(rest) == (
        birth_date,
        birth_place,
        relation_rest,
    )


def test_parse_born_clause_never_invents_a_date_or_place() -> None:
    """A clause stating neither keeps both ``None`` and drops nothing."""
    assert chronicle._parse_born_clause("son of Johann Mustermann") == (
        None,
        None,
        "son of Johann Mustermann",
    )
    assert chronicle._parse_born_clause("") == (None, None, "")
