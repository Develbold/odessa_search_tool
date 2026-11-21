"""Tests for the SPOUSE household-index parser (M055/S02/T01).

``docs/vital_record_formats.md`` section 1 measures the family as "one person
+ one named spouse" (9 docs, 76,257 rows).  This file pins the parser's half
of that contract:

* content-sniffed detection (a table whose header names a spouse column and a
  name column) -- and the fail-closed refusal when the name column is absent;
* fixed-width parsing through the survey's hybrid splitter, yielding one
  record per data row carrying **both endpoint names**, the subject's role
  label, the row index and the verbatim row;
* the same all-or-nothing refusal contract EWZ, GEDLIST and CEM use: a
  document whose columns cannot be established refuses by a named,
  document-deterministic reason (``spouse-columns-unreliable``) and emits no
  records.

The fixture is typeset to the geometry the registry's detection fixture
already uses -- a wide ``Last, First`` band, a ``Birth Year`` band, a
``Spouse`` band and a ``Marriage Year`` band with runs of 2+ spaces between
them -- widened to fixed-width bands so the data-derived gutters are real.
The hybrid splitter needs at least five data rows, so the fixture carries
six.  Names come from the committed synthetic pool and every place is the
invented ``Testdorf`` / ``Alt Arcis`` / ``Neu Arcis``; INV-05 applies to the
fixture exactly as it does to every other battery here.

The marriage year column is deliberately present but unread: a row states a
spouse relationship, not a marriage event, so ``kind`` is ``"spouse"`` and
``event_date``/``event_place`` stay ``None``.  ``raw_line`` keeps the whole
source row as evidence.

T01 added the parser; T02 registers it in the production registry and
projects its records into review-gate candidates (M055/S01's
``CandidateFact`` / ``CandidateStore``).  The candidate half of this file
pins the load-bearing guarantee: a SPOUSE document yields candidates and
**no** person fact, marriage fact, relationship edge or graph node beyond the
subject -- registering the parser cannot bypass the review gate.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import non_bessarabian as nb
from odessa_tool import registers
from odessa_tool.candidate_facts import CandidateStore, candidate_stable_id
from odessa_tool.extraction import extract_relatives
from odessa_tool.non_bessarabian import (
    DocumentFormat,
    ParsedRecord,
    REFUSAL_MISSING_ROLES,
    REFUSAL_SPOUSE_COLUMNS,
)

#: The crawled document's URL is provenance only; it never selects the
#: format.  A ``ships`` URL is used because that is where these files live.
SPOUSE_URL = "https://example.invalid/ships/link/spouse1.txt"

# ---------------------------------------------------------------------------
# The synthetic fixture, typeset to fixed-width SPOUSE geometry
# ---------------------------------------------------------------------------

SPOUSE_HEADER = (
    "Last, First".ljust(24)
    + "Birth Year".ljust(14)
    + "Birth Place".ljust(16)
    + "Spouse".ljust(24)
    + "Marriage Year"
)


def _spouse_row(name, birth_year, birth_place, spouse, marriage_year):
    """One data row: fixed-width bands with 2+ space gutters throughout."""
    return (
        name.ljust(24)
        + birth_year.ljust(14)
        + birth_place.ljust(16)
        + spouse.ljust(24)
        + marriage_year
    )


#: Seven rows: a full year+place birth, a second of the same couple (the two
#: rows must stay two records), a year-only birth with no place, a blank
#: birth place, a blank spouse cell (a person with no spouse stated -- absence
#: is honest) and two spellings of one given name (no ellipsis, no repair --
#: INV-02 makes them two distinct people).  Every surname and given name is in
#: the synthetic pool, every place is invented, and no row states a parent or
#: a child.
SPOUSE_ROWS = [
    ("Mustermann, Anna", "1905", "Testdorf", "Mueller, Johann", "1930"),
    ("Mueller, Johann", "1906", "Testdorf", "Mustermann, Anna", "1930"),
    ("Weber, Maria", "1907", "", "Adler, Karl", "1932"),
    ("Adler, Karl", "1880", "Alt Arcis", "Vogt, Christiana", ""),
    ("Vogt, Christian", "1881", "Neu Arcis", "", "1920"),
    ("Kessler, Elisabetha", "1882", "Testdorf", "Kessler, Magdalena", "1901"),
    ("Kessler, Elisabeth", "1883", "Testdorf", "Kessler, Christian", "1902"),
]

SPOUSE_BODY = [_spouse_row(*row) for row in SPOUSE_ROWS]

SPOUSE_TEXT = "\n".join(
    ["Testdorf Household Index", "", SPOUSE_HEADER, "", *SPOUSE_BODY]
) + "\n"

#: Four data rows are too few for the hybrid splitter to establish gutters
#: (``registers._MIN_DATA_ROWS``), so the document must refuse rather than
#: guess -- the M044/MEM582 non-vacuity failure mode guarded at its source.
SPOUSE_TOO_SHORT_TEXT = "\n".join(
    ["Testdorf Household Index", "", SPOUSE_HEADER, "", *SPOUSE_BODY[:4]]
) + "\n"

#: Two name bands (``Last, First`` and ``Name``) make which endpoint is the
#: row's person ambiguous.  Detection still calls the table SPOUSE (it names a
#: spouse column and a name column); the parser must refuse instead of
#: picking one.
SPOUSE_TWO_NAME_HEADER = (
    "Last, First".ljust(24)
    + "Name".ljust(14)
    + "Spouse".ljust(24)
    + "Marriage Year"
)
SPOUSE_TWO_NAME_BODY = [
    name.ljust(24) + name.ljust(14) + spouse.ljust(24) + marriage_year
    for name, spouse, marriage_year in (
        ("Mustermann, Anna", "Mueller, Johann", "1930"),
        ("Mueller, Johann", "Mustermann, Anna", "1930"),
        ("Weber, Maria", "Adler, Karl", "1932"),
        ("Adler, Karl", "Weber, Maria", "1932"),
        ("Vogt, Christiana", "Kessler, Christian", "1901"),
    )
]
SPOUSE_TWO_NAME_TEXT = "\n".join(
    ["Testdorf Household Index", "", SPOUSE_TWO_NAME_HEADER, "", *SPOUSE_TWO_NAME_BODY]
) + "\n"

#: The same table with every spouse cell blank.  A person column establishes
#: nothing about spouses: the parser must refuse rather than emit six rows
#: with no relationship in them.
SPOUSE_NO_SPOUSE_BODY = [
    _spouse_row(name, birth_year, birth_place, "", marriage_year)
    for name, birth_year, birth_place, marriage_year in (
        ("Mustermann, Anna", "1905", "Testdorf", "1930"),
        ("Mueller, Johann", "1906", "Testdorf", "1930"),
        ("Weber, Maria", "1907", "", "1932"),
        ("Adler, Karl", "1880", "Alt Arcis", ""),
        ("Vogt, Christiana", "1881", "Neu Arcis", "1920"),
    )
]
SPOUSE_NO_SPOUSE_TEXT = "\n".join(
    ["Testdorf Household Index", "", SPOUSE_HEADER, "", *SPOUSE_NO_SPOUSE_BODY]
) + "\n"

#: A spouse column with no name column has no person to attribute.  The
#: header stays columnar (three gaps) and detection must refuse it as
#: ``missing-roles`` before any parser runs -- the sibling of the CEM
#: no-name fixture.
SPOUSE_NO_NAME_HEADER = (
    "Spouse".ljust(24)
    + "Marriage Year".ljust(16)
    + "Film".ljust(12)
    + "Frame"
)
SPOUSE_NO_NAME_TEXT = "\n".join(
    [
        "Testdorf Household Index",
        "",
        SPOUSE_NO_NAME_HEADER,
        "",
        "Mueller, Johann".ljust(24) + "1930".ljust(16) + "A1".ljust(12) + "2",
        "Weber, Maria".ljust(24) + "1931".ljust(16) + "A2".ljust(12) + "3",
        "Vogt, Christiana".ljust(24) + "1932".ljust(16) + "A3".ljust(12) + "4",
    ]
) + "\n"

#: An explicit per-row ``Relation`` column.  The blank cell falls back to the
#: header-derived label (``person``) rather than inventing a relation.
SPOUSE_ROLE_HEADER = (
    "Last, First".ljust(24)
    + "Relation".ljust(12)
    + "Spouse".ljust(24)
    + "Marriage Year"
)


def _role_row(name, relation, spouse, marriage_year):
    return (
        name.ljust(24)
        + relation.ljust(12)
        + spouse.ljust(24)
        + marriage_year
    )


SPOUSE_ROLE_BODY = [
    _role_row("Mustermann, Anna", "Head", "Mueller, Johann", "1930"),
    _role_row("Weber, Maria", "Wife", "Adler, Karl", "1932"),
    _role_row("Vogt, Christiana", "", "Kessler, Christian", "1901"),
    _role_row("Adler, Karl", "Husband", "Weber, Maria", "1932"),
    _role_row("Kessler, Magdalena", "Widow", "Kessler, Christian", "1901"),
]
SPOUSE_ROLE_TEXT = "\n".join(
    ["Testdorf Household Index", "", SPOUSE_ROLE_HEADER, "", *SPOUSE_ROLE_BODY]
) + "\n"

#: A person band that states the role in its own label (``Husband Last,
#: First``).  The header still names a name column and a spouse column, so it
#: is SPOUSE -- and every row's role is the band's own word.
SPOUSE_ROLE_WORD_HEADER = (
    "Husband Last, First".ljust(28)
    + "Birth Year".ljust(14)
    + "Spouse".ljust(24)
    + "Marriage Year"
)
SPOUSE_ROLE_WORD_BODY = [
    name.ljust(28) + birth_year.ljust(14) + spouse.ljust(24) + marriage_year
    for name, birth_year, spouse, marriage_year in (
        ("Mustermann, Anna", "1905", "Mueller, Johann", "1930"),
        ("Mueller, Johann", "1906", "Mustermann, Anna", "1930"),
        ("Weber, Maria", "1907", "Adler, Karl", "1932"),
        ("Adler, Karl", "1880", "Weber, Maria", "1932"),
        ("Vogt, Christiana", "1881", "Kessler, Christian", "1901"),
    )
]
SPOUSE_ROLE_WORD_TEXT = "\n".join(
    ["Testdorf Household Index", "", SPOUSE_ROLE_WORD_HEADER, "", *SPOUSE_ROLE_WORD_BODY]
) + "\n"


@pytest.fixture
def spouse_parser(monkeypatch):
    """Name the parser under test explicitly.

    The production registry already registers it (T02), so this is a no-op in
    behaviour; keeping it makes each parser-level test state its dependency
    instead of relying on import-time state, and the separate registration
    test pins that the import-time entry really exists.
    """
    monkeypatch.setitem(nb._PARSERS, DocumentFormat.SPOUSE, nb._parse_spouse_records)
    return nb._parse_spouse_records


# ---------------------------------------------------------------------------
# Geometry: the fixture really is five fixed-width bands (non-vacuity guard)
# ---------------------------------------------------------------------------


def test_fixture_recovers_the_five_real_bands():
    """The fixture's own geometry is asserted, not assumed.

    If the fixture drifts (a wider surname, a missing gutter), ``_column_cuts``
    would still return *something* and the parse tests below could pass while
    reading misaligned cells -- the M044/MEM582 failure mode.  Pinning the
    recovered labels proves the name, birth and spouse bands stayed whole and
    that no row's fields fused.
    """
    cuts, labels = registers._column_cuts(SPOUSE_HEADER, SPOUSE_BODY)
    assert labels == [
        "Last, First",
        "Birth Year",
        "Birth Place",
        "Spouse",
        "Marriage Year",
    ]
    assert cuts[0] == 0
    for raw, row in zip(SPOUSE_BODY, SPOUSE_ROWS):
        fields = registers._cut(raw, cuts)
        assert len(fields) == 5
        assert fields[0] == row[0]
        assert fields[1] == row[1]
        assert fields[2] == row[2]
        assert fields[3] == row[3]
        assert fields[4] == row[4]


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def test_spouse_table_is_detected_from_content_alone():
    detection = nb.detect_document_format_details(SPOUSE_TEXT)
    assert detection.format is DocumentFormat.SPOUSE
    assert detection.reason is None
    assert detection.header_line_index == 2
    assert nb.detect_document_format(SPOUSE_TEXT) is DocumentFormat.SPOUSE


def test_the_url_never_selects_the_format(spouse_parser):
    """The same bytes classify and parse the same under an unrelated URL."""
    under_ships = nb.parse_document(SPOUSE_TEXT, SPOUSE_URL)
    under_war = nb.parse_document(
        SPOUSE_TEXT, "https://example.invalid/war/dai/link/other.txt"
    )
    assert under_ships.format is under_war.format is DocumentFormat.SPOUSE
    assert under_ships.records == under_war.records


def test_a_spouse_header_without_a_name_column_is_missing_roles():
    detection = nb.detect_document_format_details(SPOUSE_NO_NAME_TEXT)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_MISSING_ROLES


# ---------------------------------------------------------------------------
# Parsing: one spouse record per row, both names, role, row index, raw line
# ---------------------------------------------------------------------------


def test_spouse_document_parses_into_one_record_per_row(spouse_parser):
    parsed = nb.parse_document(SPOUSE_TEXT, SPOUSE_URL)

    assert parsed.format is DocumentFormat.SPOUSE
    assert parsed.refusal_reason is None
    assert [record.name for record in parsed.records] == [
        row[0] for row in SPOUSE_ROWS
    ]
    assert [record.spouse for record in parsed.records] == [
        (row[3] or None) for row in SPOUSE_ROWS
    ]
    assert [record.row_index for record in parsed.records] == list(
        range(len(SPOUSE_ROWS))
    )
    assert all(record.kind == "spouse" for record in parsed.records)


def test_the_subject_role_label_is_the_documents_own(spouse_parser):
    """The fixture's person band is a plain ``Last, First`` name, so the
    document states no role and the honest label is ``person`` -- never a
    guessed husband/wife."""
    records = nb.parse_document(SPOUSE_TEXT, SPOUSE_URL).records
    assert all(record.role == "person" for record in records)


def test_the_birth_data_is_read_verbatim(spouse_parser):
    records = {
        record.name: record
        for record in nb.parse_document(SPOUSE_TEXT, SPOUSE_URL).records
    }
    anna = records["Mustermann, Anna"]
    assert (anna.birth_date, anna.birth_place) == ("1905", "Testdorf")

    maria = records["Weber, Maria"]
    assert (maria.birth_date, maria.birth_place) == ("1907", None)

    karl = records["Adler, Karl"]
    assert (karl.birth_date, karl.birth_place) == ("1880", "Alt Arcis")


def test_an_empty_spouse_cell_is_an_honest_absence(spouse_parser):
    """A blank spouse cell states no spouse for that person; the person is
    still a record, and no neighbour's spouse is borrowed."""
    records = {
        record.name: record
        for record in nb.parse_document(SPOUSE_TEXT, SPOUSE_URL).records
    }
    vogt = records["Vogt, Christian"]
    assert vogt.spouse is None
    assert vogt.name == "Vogt, Christian"


def test_a_shorter_name_spelling_is_kept_distinct(spouse_parser):
    """INV-02: a column-edge truncation is a distinct person for a human to
    merge, never a fuzzy match -- so both spellings stay their own record."""
    names = [record.name for record in nb.parse_document(SPOUSE_TEXT, SPOUSE_URL).records]
    assert "Kessler, Elisabetha" in names
    assert "Kessler, Elisabeth" in names
    assert names.count("Kessler, Elisabetha") == 1
    assert names.count("Kessler, Elisabeth") == 1


def test_every_record_keeps_its_verbatim_row_as_evidence(spouse_parser):
    for raw, record in zip(
        SPOUSE_BODY, nb.parse_document(SPOUSE_TEXT, SPOUSE_URL).records
    ):
        assert record.raw_line == raw.rstrip()


def test_spouse_records_never_state_an_event_or_family_field(spouse_parser):
    """The table carries a marriage year, but a row states a spouse
    relationship, not a marriage event.  It also states no parents, child or
    death, so no parent-child, death or marriage claim can be derived from
    these records -- the parser's own no-guessing contract."""
    for record in nb.parse_document(SPOUSE_TEXT, SPOUSE_URL).records:
        assert record.event_date is None
        assert record.event_place is None
        assert record.death_date is None
        assert record.death_place is None
        assert record.father is None
        assert record.mother is None
        assert record.child is None
        assert record.sex is None


def test_an_explicit_relation_column_supplies_the_role(spouse_parser):
    records = nb.parse_document(SPOUSE_ROLE_TEXT, SPOUSE_URL).records
    assert [record.role for record in records] == [
        "head",
        "wife",
        "person",
        "husband",
        "widow",
    ]


def test_a_person_band_role_word_supplies_the_role(spouse_parser):
    records = nb.parse_document(SPOUSE_ROLE_WORD_TEXT, SPOUSE_URL).records
    assert records
    assert all(record.role == "husband" for record in records)


# ---------------------------------------------------------------------------
# Fail-closed refusals: named, document-deterministic, cacheable
# ---------------------------------------------------------------------------


def test_rows_that_cannot_establish_columns_refuse_by_name(spouse_parser):
    parsed = nb.parse_document(SPOUSE_TOO_SHORT_TEXT, SPOUSE_URL)
    assert parsed.format is DocumentFormat.SPOUSE
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_SPOUSE_COLUMNS
    assert parsed.refusal_reason not in nb._UNCACHEABLE_REFUSALS


def test_two_name_bands_refuse_instead_of_picking_one(spouse_parser):
    parsed = nb.parse_document(SPOUSE_TWO_NAME_TEXT, SPOUSE_URL)
    assert parsed.format is DocumentFormat.SPOUSE
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_SPOUSE_COLUMNS


def test_a_document_with_no_spouse_cell_refuses(spouse_parser):
    parsed = nb.parse_document(SPOUSE_NO_SPOUSE_TEXT, SPOUSE_URL)
    assert parsed.format is DocumentFormat.SPOUSE
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_SPOUSE_COLUMNS


def test_the_parser_never_re_dispatches_on_its_own():
    """A parser is dispatched *after* detection; handed a document that is not
    SPOUSE it refuses by name rather than parsing it as one."""
    with pytest.raises(nb.ParsingRefusal) as excinfo:
        tuple(nb._parse_spouse_records("A prose history with no table.\n"))
    assert excinfo.value.reason == REFUSAL_SPOUSE_COLUMNS


# ---------------------------------------------------------------------------
# Parsed-document cache: the new record shape round-trips
# ---------------------------------------------------------------------------


def test_spouse_records_round_trip_through_the_parsed_cache(spouse_parser, tmp_path):
    first, first_hit = nb.parse_document_cached(
        SPOUSE_TEXT, SPOUSE_URL, cache_dir=tmp_path
    )
    assert first_hit is False
    assert first.format is DocumentFormat.SPOUSE
    assert len(first.records) == len(SPOUSE_ROWS)

    second, second_hit = nb.parse_document_cached(
        SPOUSE_TEXT, SPOUSE_URL, cache_dir=tmp_path
    )
    assert second_hit is True
    assert second.format is first.format
    assert second.records == first.records
    assert all(isinstance(record, ParsedRecord) for record in second.records)


# ---------------------------------------------------------------------------
# The seam's per-document line (observability)
# ---------------------------------------------------------------------------


def test_the_seam_logs_format_rows_and_refusal_without_names(spouse_parser, caplog):
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        nb.non_bessarabian_candidates(
            SPOUSE_TEXT, "Anna", "Mustermann", SPOUSE_URL
        )
    text = caplog.text
    assert "format=SPOUSE" in text
    assert f"rows={len(SPOUSE_ROWS)}" in text
    assert "refusal=none" in text
    assert "Mustermann" not in text
    assert "Anna" not in text


def test_the_seam_logs_the_named_refusal(spouse_parser, caplog):
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        nb.non_bessarabian_candidates(
            SPOUSE_TOO_SHORT_TEXT, "Anna", "Mustermann", SPOUSE_URL
        )
    text = caplog.text
    assert "format=SPOUSE" in text
    assert "rows=0" in text
    assert f"refusal={REFUSAL_SPOUSE_COLUMNS}" in text


# ---------------------------------------------------------------------------
# T02: production registration, candidates through the review gate
# ---------------------------------------------------------------------------


def test_the_parser_is_registered_in_the_production_registry():
    """T02's dispatch-table entry: no in-test monkeypatch is needed any more."""
    assert DocumentFormat.SPOUSE in nb.registered_formats()
    parsed = nb.parse_document(SPOUSE_TEXT, SPOUSE_URL)
    assert parsed.refusal_reason is None
    assert len(parsed.records) == len(SPOUSE_ROWS)


def test_the_seam_emits_one_candidate_per_subject_row_with_provenance():
    """A row that names the subject becomes exactly one candidate carrying the
    document's own role label, both endpoints, the subject's stated birth data,
    the URL, the row index and the verbatim line."""
    result = nb.non_bessarabian_candidates(
        SPOUSE_TEXT, "Anna", "Mustermann", SPOUSE_URL
    )

    assert result.format is DocumentFormat.SPOUSE
    assert result.refusal_reason is None
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert (candidate.format, candidate.kind, candidate.role) == (
        "SPOUSE",
        "spouse",
        "person",
    )
    assert candidate.subject_name == "Mustermann, Anna"
    assert candidate.relative_name == "Mueller, Johann"
    assert candidate.document_url == SPOUSE_URL
    assert candidate.row_index == 0
    assert candidate.evidence_snippet == SPOUSE_BODY[0].rstrip()
    assert (candidate.subject_birth_year, candidate.subject_birth_place) == (
        1905,
        "Testdorf",
    )
    # The format states nothing about the relative's birth or a marriage event.
    assert candidate.relative_birth_year is None
    assert candidate.relative_birth_place is None
    assert candidate.marriage_year is None
    assert candidate.marriage_place is None


def test_the_candidate_ids_stable_id_survives_a_row_renumber():
    """Provenance is not identity (D201): a re-crawl that re-reads the same row
    at a different index rebuilds the identical candidate id."""
    from dataclasses import replace

    first = nb.non_bessarabian_candidates(
        SPOUSE_TEXT, "Anna", "Mustermann", SPOUSE_URL
    ).candidates[0]
    rebuilt = replace(
        first,
        row_index=99,
        evidence_snippet="a re-read snippet with different spacing",
    )
    assert candidate_stable_id(rebuilt) == candidate_stable_id(first)


def test_the_documents_role_label_flows_into_the_candidate():
    """An explicit relation column is the subject's own label; the fallback is
    the person-band word, never a guessed husband/wife."""
    wife = nb.non_bessarabian_candidates(
        SPOUSE_ROLE_TEXT, "Maria", "Weber", SPOUSE_URL
    ).candidates[0]
    assert wife.role == "wife"

    person = nb.non_bessarabian_candidates(
        SPOUSE_TEXT, "Anna", "Mustermann", SPOUSE_URL
    ).candidates[0]
    assert person.role == "person"


def test_a_blank_spouse_cell_and_a_stranger_row_emit_no_candidate():
    """A blank spouse cell states no relationship; a row naming somebody else
    is that person's statement, not the subject's (INV-01)."""
    vogt = nb.non_bessarabian_candidates(
        SPOUSE_TEXT, "Christian", "Vogt", SPOUSE_URL
    )
    assert vogt.candidates == []

    # Magdalena appears only in somebody else's spouse cell, never as a row.
    stranger = nb.non_bessarabian_candidates(
        SPOUSE_TEXT, "Magdalena", "Kessler", SPOUSE_URL
    )
    assert stranger.candidates == []


def test_duplicate_rows_collapse_to_one_candidate():
    """Two rows with identical content are one claim: the content-derived id
    is the same, so a reviewer decides it once."""
    header = (
        "Last, First".ljust(24)
        + "Birth Year".ljust(14)
        + "Spouse".ljust(24)
        + "Marriage Year"
    )
    row = (
        "Mustermann, Anna".ljust(24)
        + "1905".ljust(14)
        + "Mueller, Johann".ljust(24)
        + "1930"
    )
    text = "\n".join(["Testdorf Household Index", "", header, "", *([row] * 5)]) + "\n"

    result = nb.non_bessarabian_candidates(
        text, "Anna", "Mustermann", SPOUSE_URL
    )
    assert len(result.candidates) == 1


def test_candidates_round_trip_through_the_candidate_store(tmp_path):
    """The S01 store contract: one pending candidate per row, the same id on a
    re-crawl, and a reviewer's decision carried forward rather than reset."""
    store = CandidateStore(tmp_path / "candidates.jsonl")

    nb.non_bessarabian_candidates(
        SPOUSE_TEXT, "Anna", "Mustermann", SPOUSE_URL, candidate_store=store
    )
    rows = store.projection()
    assert len(rows) == 1
    record = rows[0]
    assert record["format"] == "SPOUSE"
    assert record["kind"] == "spouse"
    assert record["role"] == "person"
    assert record["subject_name"] == "Mustermann, Anna"
    assert record["relative_name"] == "Mueller, Johann"
    assert record["document_url"] == SPOUSE_URL
    assert record["row_index"] == 0
    assert record["evidence_snippet"] == SPOUSE_BODY[0].rstrip()
    assert record["subject_birth_year"] == 1905
    assert record["status"] == "pending"

    candidate_id = record["candidate_id"]
    store.set_status(candidate_id, "accepted")

    # A second pass over the same document re-derives the identical candidate.
    nb.non_bessarabian_candidates(
        SPOUSE_TEXT, "Anna", "Mustermann", SPOUSE_URL, candidate_store=store
    )
    assert store.status_of(candidate_id) == "accepted"
    assert len(store.projection()) == 1


def test_no_store_means_no_write(tmp_path):
    """The default seam call is read-only: with no store configured it writes
    no candidate file at all (the pre-review-gate state).  Only the
    parsed-document cache it was explicitly given may appear."""
    url = SPOUSE_URL + "/no-store"
    nb.non_bessarabian_candidates(
        SPOUSE_TEXT, "Anna", "Mustermann", url, cache_dir=tmp_path
    )
    created = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert created, "the parsed-document cache should have written its entry"
    assert all(
        nb.PARSED_CACHE_DIRNAME in path.parts for path in created
    ), created
    assert not any(path.suffix == ".jsonl" for path in created)


def test_the_extraction_seam_adds_no_fact_for_a_spouse_document():
    """M055/S02's gate at the caller's own level: the three fact lists the
    crawl folds stay empty, so registering the parser changes no graph state."""
    result = extract_relatives(SPOUSE_TEXT, "Anna", "Mustermann", SPOUSE_URL)

    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.marriages == []
    assert result.relatives == []
    assert result.sibling_facts == []


def test_the_engine_creates_no_edge_and_no_person_fact_from_a_spouse_document():
    """End to end through ``crawl.process_search_hit``: the subject is the only
    node, no relationship is recorded, and the document's stated birth data is
    not folded onto the subject (it is a review candidate, not a fact)."""
    from odessa_tool import crawl
    from odessa_tool.graph import PersonGraph
    from odessa_tool.normalization import load_variant_table

    logger = logging.getLogger("test_non_bessarabian_spouse")
    logger.addHandler(logging.NullHandler())
    table = load_variant_table()

    graph = PersonGraph()
    person = graph.get_or_create_person("Anna", "Mustermann", table, 0)
    crawl.process_search_hit(
        graph,
        person,
        "Anna",
        "Mustermann",
        SPOUSE_TEXT,
        SPOUSE_URL,
        0,
        None,
        table,
        logger,
        queue=None,
        visited_identities=None,
    )

    assert len(list(graph.people())) == 1
    assert list(graph.relationships()) == []
    subject = graph.get_person("P1")
    assert subject.birth_year is None
    assert subject.birth_place is None


def test_the_seam_logs_the_candidate_count(spouse_parser, caplog):
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        nb.non_bessarabian_candidates(
            SPOUSE_TEXT, "Anna", "Mustermann", SPOUSE_URL
        )
    assert "candidates=1" in caplog.text

    with caplog.at_level(logging.DEBUG, logger="odessa"):
        nb.non_bessarabian_candidates(
            SPOUSE_TOO_SHORT_TEXT, "Anna", "Mustermann", SPOUSE_URL
        )
    assert "candidates=0" in caplog.text


def test_a_store_write_failure_propagates_and_the_log_line_still_ran(
    tmp_path, caplog
):
    """Q5: the candidate store is a filesystem dependency.  A missing parent
    directory aborts the write rather than dropping the candidates silently,
    and the per-document line (which precedes the write) already reported what
    the document yielded."""
    store = CandidateStore(tmp_path / "missing-directory" / "candidates.jsonl")

    with caplog.at_level(logging.DEBUG, logger="odessa"):
        with pytest.raises(FileNotFoundError):
            nb.non_bessarabian_candidates(
                SPOUSE_TEXT,
                "Anna",
                "Mustermann",
                SPOUSE_URL,
                candidate_store=store,
            )

    assert "candidates=1" in caplog.text
    assert not store.path.exists()
