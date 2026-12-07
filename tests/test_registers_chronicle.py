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
    PARSER_VERSION,
    REFUSAL_CHRONICLE_AMBIGUOUS,
    REFUSAL_CHRONICLE_LAYOUT,
    REFUSAL_CHRONICLE_ROW,
    ChronicleDetection,
    ChronicleDocument,
    ChronicleEdge,
    ChroniclePerson,
    ChronicleRecord,
    ChronicleRefusal,
    detect_chronicle_layout,
    is_chronicle_document,
    parse_chronicle_document,
    parse_chronicle_records,
    records_as_parsed,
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

#: The narrative grammar fixture (M082/S02/T02): one row states two parents
#: and a marriage with a year, one states a single parent, one states two
#: parents and a marriage with **no** year.  Three rows clears the detector's
#: floor.  Synthetic names/places only (INV-05).
CHRONICLE_GRAMMAR_TEXT = "\n".join(
    [
        "Testdorf village chronicle, 1880-1920",
        "",
        "Anna Mustermann, born 12 Oct 1888 in Testdorf, daughter of Johann "
        "Mustermann and Maria Weber, married Karl Adler in 1910",
        "Johann Adler, born 3 Mar 1890 in Alt Arcis, son of Georg Adler",
        "Maria Weber, born 7 Jul 1894 in Testdorf, daughter of Karl Weber "
        "and Anna Vogt, married Georg Kessler",
    ]
)

#: A chronicle whose rows state no relationship at all: the first states a
#: birth, the last states a name only.
NO_RELATION_TEXT = "\n".join(
    [
        "Testdorf village chronicle, 1880-1920",
        "",
        "Anna Mustermann, born 12 Oct 1888 in Testdorf",
        "Johann Adler, born 3 Mar 1890",
        "Maria Weber, born",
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


# ---------------------------------------------------------------------------
# The narrative-row grammar and parse contract (M082/S02/T02)
# ---------------------------------------------------------------------------


def test_parse_reads_birth_parents_and_marriage() -> None:
    """One row yields the anchor's birth, two parent edges and a marriage."""
    records = parse_chronicle_records(CHRONICLE_GRAMMAR_TEXT)
    assert len(records) == 3

    record = records[0]
    assert record.kind == "parent-child"

    anchor = next(person for person in record.persons if person.role == "person")
    assert anchor.name == "Anna Mustermann"
    assert anchor.sex == "F"
    assert anchor.birth_date == "12 Oct 1888"
    assert anchor.birth_place == "Testdorf"

    parent_edges = [edge for edge in record.edges if edge.kind == "parent-child"]
    assert {edge.anchor for edge in parent_edges} == {
        "Johann Mustermann",
        "Maria Weber",
    }
    assert all(edge.relative == "Anna Mustermann" for edge in parent_edges)
    assert all(
        edge.relative_birth_date == "12 Oct 1888" for edge in parent_edges
    )
    assert all(edge.relative_birth_place == "Testdorf" for edge in parent_edges)
    assert all(edge.relative_sex == "F" for edge in parent_edges)

    marriage_edges = [edge for edge in record.edges if edge.kind == "marriage"]
    assert len(marriage_edges) == 1
    marriage = marriage_edges[0]
    assert marriage.anchor == "Anna Mustermann"
    assert marriage.relative == "Karl Adler"
    assert marriage.event_date == "1910"
    assert marriage.anchor_birth_date == "12 Oct 1888"

    roles = {person.name: person.role for person in record.persons}
    assert roles == {
        "Anna Mustermann": "person",
        "Johann Mustermann": "parent",
        "Maria Weber": "parent",
        "Karl Adler": "spouse",
    }


def test_parse_single_parent_row_yields_one_edge_and_keeps_both_people() -> None:
    """``son of X`` states one parent edge; both people stay in the record."""
    records = parse_chronicle_records(CHRONICLE_GRAMMAR_TEXT)
    record = next(
        item for item in records if item.raw_line.startswith("Johann Adler")
    )
    assert record.kind == "parent-child"
    assert len(record.edges) == 1
    edge = record.edges[0]
    assert edge.kind == "parent-child"
    assert edge.anchor == "Georg Adler"
    assert edge.relative == "Johann Adler"
    assert edge.relative_sex == "M"
    assert {person.name for person in record.persons} == {
        "Johann Adler",
        "Georg Adler",
    }


def test_parse_marriage_year_may_be_absent() -> None:
    """``married Z`` with no ``in YYYY`` keeps the edge and ``event_date=None``."""
    records = parse_chronicle_records(CHRONICLE_GRAMMAR_TEXT)
    record = next(
        item for item in records if item.raw_line.startswith("Maria Weber")
    )
    marriage_edges = [edge for edge in record.edges if edge.kind == "marriage"]
    assert len(marriage_edges) == 1
    assert marriage_edges[0].relative == "Georg Kessler"
    assert marriage_edges[0].event_date is None


def test_parse_row_without_relations_is_a_birth_or_a_person() -> None:
    """A row stating a birth is ``birth``; a bare name is ``person``."""
    records = parse_chronicle_records(NO_RELATION_TEXT)
    assert len(records) == 3
    assert records[0].kind == "birth"
    assert records[0].edges == ()
    assert records[0].persons[0].birth_place == "Testdorf"
    assert records[1].kind == "birth"
    assert records[1].persons[0].birth_place is None
    assert records[2].kind == "person"
    assert records[2].persons[0].birth_date is None


def test_parse_refuses_non_chronicle_text_by_name() -> None:
    """A PROSE obituary is never re-bucketed: detection refuses first."""
    with pytest.raises(ChronicleRefusal) as caught:
        parse_chronicle_records(PROSE_OBITUARY_TEXT)
    assert caught.value.reason == REFUSAL_CHRONICLE_LAYOUT


# ---------------------------------------------------------------------------
# INV-02 / INV-03 / INV-05 guards (M082/S02/T03)
# ---------------------------------------------------------------------------

#: A row whose named parent is the anchor itself: the parent-child edge must
#: be rejected (one identity is not a relationship) while both people stay.
#: Three rows clear the detector's floor; synthetic names/places only (INV-05).
SELF_PARENT_TEXT = "\n".join(
    [
        "Testdorf village chronicle, 1880-1920",
        "",
        "Anna Mustermann, born 12 Oct 1888 in Testdorf, daughter of Anna "
        "Mustermann and Maria Weber",
        "Johann Adler, born 3 Mar 1890 in Alt Arcis, son of Georg Adler",
        "Maria Weber, born 7 Jul 1894 in Testdorf, daughter of Karl Weber",
    ]
)

#: A subject born 1900 who ``married ... in 1905`` is below
#: ``sanity.MIN_MARRIAGE_AGE_YEARS``: the marriage edge must be rejected while
#: every person stays (INV-03).
TOO_YOUNG_MARRIAGE_TEXT = "\n".join(
    [
        "Testdorf village chronicle, 1880-1920",
        "",
        "Anna Mustermann, born 1900 in Testdorf, daughter of Johann "
        "Mustermann, married Karl Adler in 1905",
        "Johann Adler, born 3 Mar 1890 in Alt Arcis, son of Georg Adler",
        "Maria Weber, born 7 Jul 1894 in Testdorf, daughter of Karl Weber",
    ]
)

#: One row naming two spellings of a surname: no edit distance may fuse them,
#: so both stay distinct people (INV-02).
TWO_SPELLINGS_TEXT = "\n".join(
    [
        "Testdorf village chronicle, 1880-1920",
        "",
        "Anna Mustermann, born 12 Oct 1888 in Testdorf, daughter of Anna "
        "Mustermann and Anna Musterman",
        "Johann Adler, born 3 Mar 1890 in Alt Arcis, son of Georg Adler",
        "Maria Weber, born 7 Jul 1894 in Testdorf, daughter of Karl Weber",
    ]
)


def test_inv03_rejected_parent_edge_keeps_the_person() -> None:
    """A self-identity parent drops the edge and codes a note; people stay."""
    records = parse_chronicle_records(SELF_PARENT_TEXT)
    record = next(
        item for item in records if item.raw_line.startswith("Anna Mustermann")
    )

    # The anchor person is still in the record despite the rejected edge.
    assert any(
        person.name == "Anna Mustermann" and person.role == "person"
        for person in record.persons
    )
    # The named second parent keeps its accepted edge.
    assert any(
        edge.kind == "parent-child" and edge.anchor == "Maria Weber"
        for edge in record.edges
    )
    # The self-edge is dropped, not the person...
    assert not any(
        edge.kind == "parent-child" and edge.anchor == "Anna Mustermann"
        for edge in record.edges
    )
    # ...and the rejection is recorded as the name-free INV-03 code.
    assert "chronicle-parent-child-endpoints-are-one-identity" in record.notes


def test_inv03_marriage_chronology_drops_edge_and_keeps_the_person() -> None:
    """A marriage before ``MIN_MARRIAGE_AGE_YEARS`` drops the edge, not the person."""
    from odessa_tool.sanity import MIN_MARRIAGE_AGE_YEARS

    records = parse_chronicle_records(TOO_YOUNG_MARRIAGE_TEXT)
    record = next(
        item for item in records if item.raw_line.startswith("Anna Mustermann")
    )

    # Both spouses still exist as people (INV-03: reject the edge, not the node).
    names = {person.name for person in record.persons}
    assert "Anna Mustermann" in names
    assert "Karl Adler" in names
    # The marriage edge is dropped and coded; the age gap is below the floor.
    assert not any(edge.kind == "marriage" for edge in record.edges)
    assert any(
        note.startswith("chronicle-marriage-chronology: ")
        for note in record.notes
    )
    assert "would have been 5 years old" in next(
        note for note in record.notes if note.startswith("chronicle-marriage")
    )
    assert 5 < MIN_MARRIAGE_AGE_YEARS


def test_inv02_distinct_spellings_never_fuse() -> None:
    """Identity comes only from ``person_identity_key``; no edit distance.

    A one-letter surname difference yields two distinct identity keys, and the
    parser keeps both spellings as two separate people rather than merging
    them -- the INV-02 rule that a duplicate is better than a false merge.
    """
    key_a = chronicle._identity_of("Anna Mustermann")
    key_b = chronicle._identity_of("Anna Musterman")
    assert key_a is not None
    assert key_b is not None
    assert key_a != key_b

    records = parse_chronicle_records(TWO_SPELLINGS_TEXT)
    record = next(
        item for item in records if item.raw_line.startswith("Anna Mustermann")
    )
    parent_names = {
        person.name for person in record.persons if person.role == "parent"
    }
    assert parent_names == {"Anna Musterman"}
    # The anchor spelling and the misspelled parent never collapse to one
    # person: both names are present in the record's person set.
    assert {"Anna Mustermann", "Anna Musterman"} <= {
        person.name for person in record.persons
    }


#: Every surname a fixture may use: the committed synthetic pool (INV-05).
_SYNTHETIC_SURNAMES = {
    "Mustermann",
    # Deliberate one-letter misspelling of the synthetic surname, used only to
    # prove INV-02 does not fuse two spellings by edit distance.
    "Musterman",
    "Mueller",
    "Weber",
    "Adler",
    "Kessler",
    "Vogt",
    "Rehberg",
}
#: Given names, places, month abbreviations and header words are not surnames;
#: they are the fixed vocabulary the synthetic fixtures are built from.
_NON_SURNAME_VOCABULARY = {
    # given names
    "Anna",
    "Johann",
    "Maria",
    "Georg",
    "Karl",
    "Friedrich",
    "Wilhelm",
    # invented places
    "Testdorf",
    "Alt",
    "Arcis",
    # month abbreviations used verbatim in the fixtures
    "Jan",
    "Mar",
    "Jul",
    "Oct",
    "Aug",
    # front matter / table header / title placeholder
    "T",
    "T.",
    "Example",
    "Notes",
    "Obituary",
    "Name",
    "Born",
    "Place",
    "Father",
}


def test_inv05_fixtures_use_only_the_synthetic_name_pool() -> None:
    """Every surname in every fixture belongs to the synthetic pool (INV-05).

    This is a structural guard rather than a string match: a fixture that
    reintroduces a real surname fails here even if the place is invented.
    """
    import re

    token_re = re.compile(r"[A-ZÀ-Ý][\wÀ-ÿ'’.\-]+")
    fixtures = {
        "CHRONICLE_TEXT": CHRONICLE_TEXT,
        "PROSE_OBITUARY_TEXT": PROSE_OBITUARY_TEXT,
        "TOO_FEW_ROWS_TEXT": TOO_FEW_ROWS_TEXT,
        "MIXED_COMPILATION_TEXT": MIXED_COMPILATION_TEXT,
        "CHRONICLE_GRAMMAR_TEXT": CHRONICLE_GRAMMAR_TEXT,
        "NO_RELATION_TEXT": NO_RELATION_TEXT,
        "SELF_PARENT_TEXT": SELF_PARENT_TEXT,
        "TOO_YOUNG_MARRIAGE_TEXT": TOO_YOUNG_MARRIAGE_TEXT,
        "TWO_SPELLINGS_TEXT": TWO_SPELLINGS_TEXT,
    }
    allowed = _SYNTHETIC_SURNAMES | _NON_SURNAME_VOCABULARY
    for fixture_name, text in fixtures.items():
        unknown = set(token_re.findall(text)) - allowed
        assert not unknown, f"{fixture_name} uses non-synthetic tokens: {unknown}"


def test_parse_verifies_layout_before_reading_rows() -> None:
    """A PROSE ``Surname, Given`` document refuses by the layout name.

    Detection runs first, so the chronicle grammar can never re-bucket an
    obituary that happens to carry a ``born`` word (the S02->S03 boundary).
    """
    prose_text = "\n".join(
        [
            "Testdorf Obituary Notes, 1950-1960",
            "",
            "Mustermann, Karl - born 12 Aug 1888 - died 3 Mar 1956",
            "Weber, Johann - born 9 Aug 1831 - died 9 Aug 1931",
            "Adler, Maria - born 1897, died 1916",
        ]
    )
    with pytest.raises(ChronicleRefusal) as caught:
        parse_chronicle_records(prose_text)
    assert caught.value.reason == REFUSAL_CHRONICLE_LAYOUT
    assert caught.value.reason == "chronicle-layout-unreadable"


# ---------------------------------------------------------------------------
# The registry adapter (M082/S03/T01)
# ---------------------------------------------------------------------------


def test_document_adapter_is_importable_and_carries_provenance() -> None:
    """The wrapper returns a frozen document with the detector's provenance."""
    document = parse_chronicle_document(CHRONICLE_GRAMMAR_TEXT, "memory://c")
    assert isinstance(document, ChronicleDocument)
    assert document.refusal_reason is None
    assert document.document_url == "memory://c"
    assert document.parser_version == PARSER_VERSION == "1"
    assert document.header_line_index == 2
    assert document.records == parse_chronicle_records(CHRONICLE_GRAMMAR_TEXT)
    with pytest.raises(Exception):
        document.refusal_reason = "nope"  # type: ignore[misc]


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (None, "empty-document"),
        ("   \n\t\n", "empty-document"),
        (PROSE_OBITUARY_TEXT, REFUSAL_CHRONICLE_LAYOUT),
        (TOO_FEW_ROWS_TEXT, REFUSAL_CHRONICLE_LAYOUT),
        (MIXED_COMPILATION_TEXT, REFUSAL_CHRONICLE_AMBIGUOUS),
    ],
)
def test_document_adapter_carries_detection_refusals(
    text: str | None, reason: str
) -> None:
    """Every detection refusal becomes a named reason with no records."""
    document = parse_chronicle_document(text)
    assert document.refusal_reason == reason
    assert document.records == ()


def test_document_adapter_maps_a_row_refusal_and_emits_no_records() -> None:
    """A grammar refusal becomes its own reason; never a half-read document."""
    document = parse_chronicle_document(CHRONICLE_TEXT)

    # Force the grammar to refuse after detection trusted the layout.
    original = chronicle.parse_chronicle_records

    def refusing(_text: str | None):
        raise ChronicleRefusal(REFUSAL_CHRONICLE_ROW)

    chronicle.parse_chronicle_records = refusing  # type: ignore[assignment]
    try:
        refused = parse_chronicle_document(CHRONICLE_TEXT)
    finally:
        chronicle.parse_chronicle_records = original  # type: ignore[assignment]

    assert refused.refusal_reason == REFUSAL_CHRONICLE_ROW
    assert refused.records == ()
    assert document.refusal_reason is None


def test_document_adapter_maps_an_unexpected_exception_to_parser_error() -> None:
    """Anything that is not a named refusal fails closed as ``parser-error``."""
    original = chronicle.parse_chronicle_records

    def exploding(_text: str | None):
        raise RuntimeError("boom")

    chronicle.parse_chronicle_records = exploding  # type: ignore[assignment]
    try:
        document = parse_chronicle_document(CHRONICLE_TEXT)
    finally:
        chronicle.parse_chronicle_records = original  # type: ignore[assignment]

    assert document.refusal_reason == "parser-error"
    assert document.records == ()


def test_records_as_parsed_emits_one_anchor_row_per_record() -> None:
    """Each record's own birth/sex travels on exactly one anchor row."""
    document = parse_chronicle_document(CHRONICLE_GRAMMAR_TEXT)
    rows = records_as_parsed(document)

    anchors = [row for row in rows if row.role == "person"]
    assert len(anchors) == len(document.records) == 3

    anna = next(row for row in anchors if row.name == "Anna Mustermann")
    assert anna.kind == "birth"
    assert anna.sex == "F"
    assert anna.birth_date == "12 Oct 1888"
    assert anna.birth_place == "Testdorf"
    assert anna.row_index == 2
    assert anna.raw_line.startswith("Anna Mustermann")


def test_records_as_parsed_emits_a_parent_edge_row_per_kept_edge() -> None:
    """One ``parent-child`` row per surviving edge, with the child's birth."""
    document = parse_chronicle_document(CHRONICLE_GRAMMAR_TEXT)
    rows = records_as_parsed(document)

    parent_rows = [row for row in rows if row.kind == "parent-child"]
    # 2 parents in row 0 + 1 in row 1 + 2 in row 2.
    assert len(parent_rows) == 5
    assert all(row.role == "parent" for row in parent_rows)

    anna_parents = {
        row.name for row in parent_rows if row.child == "Anna Mustermann"
    }
    assert anna_parents == {"Johann Mustermann", "Maria Weber"}
    assert all(
        row.birth_date == "12 Oct 1888" and row.birth_place == "Testdorf"
        for row in parent_rows
        if row.child == "Anna Mustermann"
    )


def test_records_as_parsed_emits_one_marriage_row_per_kept_edge() -> None:
    """A surviving marriage row carries both endpoints and the stated year."""
    document = parse_chronicle_document(CHRONICLE_GRAMMAR_TEXT)
    rows = records_as_parsed(document)

    marriage_rows = [row for row in rows if row.kind == "marriage"]
    assert len(marriage_rows) == 2
    assert all(row.role == "spouse" for row in marriage_rows)

    anna_marriage = next(
        row for row in marriage_rows if row.name == "Anna Mustermann"
    )
    assert anna_marriage.spouse == "Karl Adler"
    assert anna_marriage.event_date == "1910"

    maria_marriage = next(
        row for row in marriage_rows if row.name == "Maria Weber"
    )
    assert maria_marriage.spouse == "Georg Kessler"
    assert maria_marriage.event_date is None


def test_records_as_parsed_keeps_one_row_per_claim_and_no_extras() -> None:
    """The flat shape is exactly anchors + kept parent edges + kept marriages."""
    document = parse_chronicle_document(CHRONICLE_GRAMMAR_TEXT)
    rows = records_as_parsed(document)
    assert len(rows) == 3 + 5 + 2
    # Every row keeps its record's provenance; no row is invented.
    for row in rows:
        assert row.row_index in {record.row_index for record in document.records}
        assert row.raw_line


def test_records_as_parsed_marks_a_bare_name_row_as_person() -> None:
    """A record that states no birth is ``kind="person"``, not ``birth``."""
    document = parse_chronicle_document(NO_RELATION_TEXT)
    rows = records_as_parsed(document)

    bare = next(row for row in rows if row.name == "Maria Weber")
    assert bare.kind == "person"
    assert bare.birth_date is None
    assert bare.birth_place is None
