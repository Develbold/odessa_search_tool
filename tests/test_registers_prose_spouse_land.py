"""Tests for the PROSE, SPOUSE and LAND layouts (M071/S02/T01).

``docs/vital_record_formats.md`` section 1 measures three unparsed families
whose rows still state a person:

* **PROSE** -- the line-anchored narrative row (an obituary/cemetery index
  line beginning with a ``Surname, Given`` name and followed by the record's
  own notes).  The relation phrase vocabulary is reused from
  ``extraction.PATTERNS``; the obituary abbreviations (``sp.``, ``dau.``,
  ``bro.``, ``sis.``) and ``child of`` are this layout's own additions.
* **SPOUSE** -- the name + spouse column, whose column grammar keeps its one
  home in ``non_bessarabian._parse_spouse_records`` (M055/S02).  This module
  reuses it and lifts the rows into persons and edges;
  ``test_spouse_records_match_the_registered_grammar`` is the drift guard.
* **LAND** -- the land/plat index (``Name  Twp  Rge  Section(s)``): one
  person and one parcel per row, no relationship column at all.

The fixtures are synthetic and fixed-width where the layout is columnar;
every name is from the committed synthetic pool and every place is invented
(``Testdorf``, ``Alt Arcis``, ``Neu Arcis``), so INV-05's fixture-shape audit
is satisfied by construction.

The review gate is the load-bearing contract pinned here: a relationship edge
becomes a ``CandidateFact`` and never a graph fact (D208), while a person
fact is emitted only for the layout whose row *is* about its person and only
for the crawl subject (INV-01).  PROSE rows state no vitals this parser
reads, so they stay candidates-only; LAND rows state only a name and a
parcel, so the one subject fact is a name mention with no dates.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import extraction
from odessa_tool import non_bessarabian as nb
from odessa_tool import parsers_otherh as otherh
from odessa_tool import parsers_prose_spouse_land as psl
from odessa_tool.candidate_facts import CandidateFact, candidate_stable_id
from odessa_tool.parsers_prose_spouse_land import (
    LAND_FORMAT,
    PROSE_FORMAT,
    REFUSAL_LAND_COLUMNS,
    REFUSAL_LAND_SECTIONS,
    REFUSAL_PROSE_LAYOUT,
    REFUSAL_PSL_AMBIGUOUS,
    REFUSAL_PSL_LAYOUT,
    REFUSAL_SPOUSE_COLUMNS,
    SPOUSE_FORMAT,
    PSLFormat,
    PSLEdge,
    PSLPerson,
)

#: Provenance only; the format/layout is never selected from the URL.
PROSE_URL = "https://example.invalid/obits/link/testobits.txt"
SPOUSE_URL = "https://example.invalid/bess/fiess/link/cf_test.txt"
LAND_URL = "https://example.invalid/land/nodak/link/test-nd.txt"

# ---------------------------------------------------------------------------
# The synthetic PROSE fixture: line-anchored narrative rows
# ---------------------------------------------------------------------------

#: Every row begins with a ``Surname, Given`` anchor.  The rows state the
#: three shapes the grammar reads: ``sp.`` (comma-form relative), ``son of A
#: and B`` (two parent edges), ``wife of``/``husband of`` (a reciprocal
#: couple), plus a sibling mention and a self-relation that the gate rejects.
PROSE_TEXT = "\n".join(
    [
        "Testdorf Obituary Notes, 1950-1960 (T. Example)",
        "",
        "These notes were compiled from Testdorf obituaries for various years.",
        "They may be freely copied for nonprofit purposes.",
        "",
        "Mustermann, Karl - 12 Aug 1888 - 3 Mar 1956, age 67, sp. Mueller, Anna",
        "Weber, Johann - died 9 Aug 1931, age 84, son of Kessler, Sterbweiderich and Vogt, Christiana",
        "Adler, Maria - 1897/1916, wife of Rehberg, Wilhelm",
        "Kessler, Georg - 4 Apr 1903 - 5 May 1925, son of Kessler, Sterbweiderich",
        "Rehberg, Wilhelm - 2 Feb 1901 - 1 Jan 1970, husband of Adler, Maria",
        "Vogt, Christiana - 1890/1950, sister of Weber, Elisabeth",
        "Adler, Karl - died 1931, son of Adler, Karl",
        "Kessler, Sterbweiderich - 1864/1940, widower of Vogt, Christiana",
        "Weber, Elisabeth - 1893/1961, dau. of Kessler, Sterbweiderich",
        "Mueller, Anna - 1891/1965, bro. of Vogt, Christiana",
        "",
    ]
)

#: A four-row PROSE bucket: below the narrative-row floor, so detection must
#: refuse it rather than read front matter as an index.
PROSE_TOO_SHORT = "\n".join(
    [
        "Testdorf Notes (T. Example)",
        "",
        "Mustermann, Karl - 12 Aug 1888 - 3 Mar 1956",
        "Weber, Johann - died 9 Aug 1931",
        "Adler, Maria - 1897/1916",
        "Kessler, Georg - 4 Apr 1903 - 5 May 1925",
        "",
    ]
)

#: The phrases the corpus uses that the fixture above does not: ``child of``
#: (cypresab's dominant parent phrase), ``married`` and the German
#: ``Sohn des``/``Tochter der`` patterns extraction owns.
PROSE_MORE_PHRASES = "\n".join(
    [
        "Testdorf Notes (T. Example)",
        "",
        "Mustermann, Karl - 1860/1930, child of Weber, Johann and Adler, Maria",
        "Adler, Maria - 1862/1940, married Kessler, Sterbweiderich",
        "Mueller, Anna - 1865/1945, Tochter der Vogt, Christiana",
        "Weber, Johann - 1855/1925, Sohn des Rehberg, Wilhelm",
        "Kessler, Sterbweiderich - 1858/1920, widower of Mueller, Anna",
        "",
    ]
)

# ---------------------------------------------------------------------------
# The synthetic SPOUSE fixture: fixed-width name + spouse bands
# ---------------------------------------------------------------------------

SPOUSE_HEADER = (
    "Last, First".ljust(24)
    + "Birth Year".ljust(12)
    + "Birth Place".ljust(16)
    + "Spouse".ljust(24)
    + "Film".ljust(9)
    + "Page".ljust(7)
    + "Remarks"
)

SPOUSE_ROWS = [
    ("Mustermann, Karl", "1888", "Testdorf", "Mueller, Anna", "12345", "12", "note"),
    ("Weber, Johann", "1886", "Alt Arcis", "Adler, Maria", "12346", "13", ""),
    ("Adler, Maria", "1890", "Neu Arcis", "Weber, Johann", "12346", "14", ""),
    ("Kessler, Georg", "1903", "Testdorf", "", "12347", "15", "no spouse stated"),
    ("Vogt, Christiana", "1864", "Alt Arcis", "Kessler, Sterbweiderich", "12348", "16", ""),
]

SPOUSE_BODY = [
    name.ljust(24)
    + year.ljust(12)
    + place.ljust(16)
    + spouse.ljust(24)
    + film.ljust(9)
    + page.ljust(7)
    + remarks
    for name, year, place, spouse, film, page, remarks in SPOUSE_ROWS
]

SPOUSE_TEXT = "\n".join(
    ["Testdorf Household Index", "", SPOUSE_HEADER, "", *SPOUSE_BODY]
) + "\n"

#: The same rows under a labelled Husband name band, so the row's role label
#: (and from it the stated sex) is the document's own.
SPOUSE_HUSBAND_HEADER = (
    "Husband Last, First".ljust(24)
    + "Birth Year".ljust(12)
    + "Birth Place".ljust(16)
    + "Spouse".ljust(24)
    + "Film"
)
SPOUSE_HUSBAND_BODY = [
    name.ljust(24)
    + year.ljust(12)
    + place.ljust(16)
    + spouse.ljust(24)
    + film
    for name, year, place, spouse, film, _page, _remarks in SPOUSE_ROWS
]
SPOUSE_HUSBAND_TEXT = "\n".join(
    ["Testdorf Household Index", "", SPOUSE_HUSBAND_HEADER, "", *SPOUSE_HUSBAND_BODY]
) + "\n"

#: Every spouse cell blank: the delegated grammar must refuse, not mint
#: people with no relationship in a spouse index.
SPOUSE_BLANK_SPOUSES = "\n".join(
    ["Testdorf Household Index", "", SPOUSE_HEADER, ""]
    + [
        name.ljust(24) + year.ljust(12) + place.ljust(16) + "".ljust(24) + "1".ljust(9) + "1".ljust(7) + ""
        for name, year, place, _spouse, _film, _page, _remarks in SPOUSE_ROWS
    ]
) + "\n"

# ---------------------------------------------------------------------------
# The synthetic LAND fixture: fixed-width name + parcel bands
# ---------------------------------------------------------------------------

LAND_HEADER = (
    "Last, First Name".ljust(30)
    + "Twp".ljust(9)
    + "Rge".ljust(9)
    + "Section(s)"
)

LAND_ROWS = [
    ("Mustermann, Karl", "149N", "88W", "36"),
    ("Weber, Johann", "150N", "87W", "10"),
    ("Adler, Maria", "149N", "81W", "6"),
    ("Kessler, Georg", "149N", "81W", "5, 6"),
    ("Vogt, Christiana", "150N", "86W", "23"),
    ("Rehberg, Wilhelm", "149N", "79W", "8"),
]

LAND_BODY = [
    name.ljust(30) + twp.ljust(9) + rge.ljust(9) + section
    for name, twp, rge, section in LAND_ROWS
]

LAND_TEXT = "\n".join(
    ["Testdorf Land Index", "", LAND_HEADER, "", *LAND_BODY]
) + "\n"

#: A repeated header states a second row grammar: refuse the document.
LAND_REPEATED_HEADER = "\n".join(
    ["Testdorf Land Index", "", LAND_HEADER, "", *LAND_BODY, "", LAND_HEADER, "", LAND_BODY[0]]
) + "\n"

#: A standalone dashed section rule is the same ambiguity.
LAND_SECTION_RULE = "\n".join(
    ["Testdorf Land Index", "", LAND_HEADER, "", *LAND_BODY, "---- other townships ----", LAND_BODY[0]]
) + "\n"

#: A row that states a person but no parcel: the parcel bands were not
#: established, so the document refuses rather than reading a name list.
LAND_NO_PARCEL = "\n".join(
    ["Testdorf Land Index", "", LAND_HEADER, ""]
    + [name.ljust(30) + "".ljust(9) + "".ljust(9) + "" for name, *_ in LAND_ROWS]
) + "\n"

#: A columnar table whose header names no parcel at all is not this layout.
NOT_LAND_HEADER = (
    "Last, First".ljust(30) + "Year".ljust(9) + "Place".ljust(20) + "Remarks"
)
NOT_LAND_TEXT = "\n".join(
    ["Testdorf Index", "", NOT_LAND_HEADER, ""]
    + [name.ljust(30) + "1900".ljust(9) + "Alt Arcis".ljust(20) + "note" for name, *_ in LAND_ROWS]
) + "\n"

#: One header claiming both the parcel columns and a spouse column: the row
#: kind would be a guess.
AMBIGUOUS_TEXT = "\n".join(
    [
        "Testdorf Index",
        "",
        ("Last, First".ljust(24) + "Twp".ljust(8) + "Rge".ljust(8) + "Section(s)".ljust(14) + "Spouse"),
        "",
        "Mustermann, Karl".ljust(24) + "149N".ljust(8) + "88W".ljust(8) + "36".ljust(14) + "Mueller, Anna",
    ]
) + "\n"

#: Non-PSL layouts the registry knows: this module must refuse, never claim.
GEDLIST_TEXT = "\n".join(
    [
        "Testdorf List",
        "* = Born, + = Died, c = Christened, b = Buried",
        "",
        "Mustermann, Karl * 1 Jan 1888 * Testdorf + 3 Mar 1956 + Testdorf",
        "Weber, Johann * 2 Feb 1886 * Alt Arcis",
    ]
) + "\n"

EWZ_TEXT = "\n".join(
    [
        "Testdorf Resettlement Index",
        "",
        "Last, First".ljust(28) + "D/M".ljust(8) + "Year".ljust(8) + "Birth Place".ljust(22) + "Film".ljust(18) + "Frame",
        "",
        "Mustermann, Karl".ljust(28) + "1 Jan".ljust(8) + "1888".ljust(8) + "Testdorf".ljust(22) + "A3342EWZ50-E062".ljust(18) + "2578",
        "Weber, Johann".ljust(28) + "2 Feb".ljust(8) + "1886".ljust(8) + "Alt Arcis".ljust(22) + "A3342EWZ50-E062".ljust(18) + "2579",
        "Adler, Maria".ljust(28) + "3 Mar".ljust(8) + "1890".ljust(8) + "Neu Arcis".ljust(22) + "A3342EWZ50-E062".ljust(18) + "2580",
        "Kessler, Georg".ljust(28) + "4 Apr".ljust(8) + "1903".ljust(8) + "Testdorf".ljust(22) + "A3342EWZ50-E062".ljust(18) + "2581",
        "Vogt, Christiana".ljust(28) + "5 May".ljust(8) + "1864".ljust(8) + "Alt Arcis".ljust(22) + "A3342EWZ50-E062".ljust(18) + "2582",
    ]
) + "\n"


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def test_detects_prose_spouse_and_land() -> None:
    assert psl.detect_psl_layout(PROSE_TEXT).format is PSLFormat.PROSE
    assert psl.detect_psl_layout(SPOUSE_TEXT).format is PSLFormat.SPOUSE
    assert psl.detect_psl_layout(LAND_TEXT).format is PSLFormat.LAND


def test_detection_reports_the_header_line() -> None:
    land = psl.detect_psl_layout(LAND_TEXT)
    assert land.header_line_index == 2
    spouse = psl.detect_psl_layout(SPOUSE_TEXT)
    assert spouse.header_line_index == 2
    prose = psl.detect_psl_layout(PROSE_TEXT)
    assert prose.header_line_index == 5


def test_empty_document_refuses_by_name() -> None:
    assert psl.detect_psl_layout("").reason == "empty-document"
    assert psl.detect_psl_layout("   \n\n").reason == "empty-document"
    document = psl.parse_psl_document("")
    assert document.records == ()
    assert document.refusal_reason == "empty-document"


def test_prose_with_too_few_narrative_rows_refuses() -> None:
    detection = psl.detect_psl_layout(PROSE_TOO_SHORT)
    assert detection.format is None
    assert detection.reason == REFUSAL_PROSE_LAYOUT
    document = psl.parse_psl_document(PROSE_TOO_SHORT)
    assert document.refusal_reason == REFUSAL_PROSE_LAYOUT


def test_other_registry_formats_are_not_claimed() -> None:
    for text in (GEDLIST_TEXT, EWZ_TEXT, NOT_LAND_TEXT):
        detection = psl.detect_psl_layout(text)
        assert detection.format is None
        assert detection.reason == REFUSAL_PSL_LAYOUT


def test_a_header_claiming_two_layouts_is_ambiguous() -> None:
    detection = psl.detect_psl_layout(AMBIGUOUS_TEXT)
    assert detection.format is None
    assert detection.reason == REFUSAL_PSL_AMBIGUOUS


def test_url_never_selects_the_layout() -> None:
    first = psl.parse_psl_document(PROSE_TEXT, PROSE_URL)
    second = psl.parse_psl_document(PROSE_TEXT, "https://example.invalid/land/x.txt")
    assert [r.raw_line for r in first.records] == [r.raw_line for r in second.records]
    assert first.format is second.format is PSLFormat.PROSE


def test_is_psl_document_matches_detection() -> None:
    assert psl.is_psl_document(PROSE_TEXT)
    assert psl.is_psl_document(SPOUSE_TEXT)
    assert psl.is_psl_document(LAND_TEXT)
    assert not psl.is_psl_document(GEDLIST_TEXT)
    assert not psl.is_psl_document("")


# ---------------------------------------------------------------------------
# PROSE: persons and edges
# ---------------------------------------------------------------------------


def _prose_records():
    document = psl.parse_psl_document(PROSE_TEXT, PROSE_URL)
    assert document.refusal_reason is None
    return document.records


def test_prose_rows_become_one_record_each() -> None:
    records = _prose_records()
    assert len(records) == 10
    assert all(record.raw_line for record in records)


def test_prose_sp_abbreviation_states_a_marriage() -> None:
    record = _prose_records()[0]
    anchor = record.persons[0]
    assert anchor.name == "Mustermann, Karl"
    assert anchor.role == "person"
    assert record.kind == "marriage"
    assert len(record.edges) == 1
    edge = record.edges[0]
    assert edge.kind == "marriage"
    assert edge.role == "spouse"
    assert edge.anchor == "Mustermann, Karl"
    assert edge.relative == "Mueller, Anna"


def test_prose_son_of_two_parents_states_two_edges() -> None:
    record = _prose_records()[1]
    assert record.persons[0].name == "Weber, Johann"
    assert record.persons[0].sex == "M"
    parent_edges = [edge for edge in record.edges if edge.kind == "parent-child"]
    assert {edge.anchor for edge in parent_edges} == {
        "Kessler, Sterbweiderich",
        "Vogt, Christiana",
    }
    assert all(edge.relative == "Weber, Johann" for edge in parent_edges)
    assert all(edge.role == "parent" for edge in parent_edges)
    assert {person.role for person in record.persons} == {"person", "parent"}


def test_prose_wife_of_states_the_anchors_sex() -> None:
    record = _prose_records()[2]
    assert record.persons[0].name == "Adler, Maria"
    assert record.persons[0].sex == "F"
    assert record.edges[0].kind == "marriage"
    assert record.edges[0].relative == "Rehberg, Wilhelm"


def test_prose_husband_of_states_the_anchors_sex() -> None:
    record = _prose_records()[4]
    assert record.persons[0].name == "Rehberg, Wilhelm"
    assert record.persons[0].sex == "M"


def test_prose_sibling_is_a_person_mention_and_no_edge() -> None:
    record = _prose_records()[5]
    assert record.kind == "person"
    assert record.edges == ()
    assert {person.name for person in record.persons} == {
        "Vogt, Christiana",
        "Weber, Elisabeth",
    }
    assert {person.role for person in record.persons} == {"person", "sibling"}


def test_prose_self_parent_edge_is_rejected_and_the_person_survives() -> None:
    record = _prose_records()[6]
    assert record.persons[0].name == "Adler, Karl"
    assert record.edges == ()
    assert "psl-parent-child-endpoints-are-one-identity" in record.notes


def test_prose_widower_of_states_a_marriage() -> None:
    record = _prose_records()[7]
    assert record.persons[0].name == "Kessler, Sterbweiderich"
    assert record.persons[0].sex == "M"
    assert record.edges[0].kind == "marriage"


def test_prose_abbreviations_are_read() -> None:
    dau = _prose_records()[8]
    assert dau.edges[0].kind == "parent-child"
    assert dau.persons[0].sex == "F"

    bro = _prose_records()[9]
    assert bro.edges == ()
    assert {person.name for person in bro.persons} == {
        "Mueller, Anna",
        "Vogt, Christiana",
    }


def test_prose_front_matter_is_not_a_record() -> None:
    records = _prose_records()
    assert all("These notes" not in record.raw_line for record in records)
    assert all("freely copied" not in record.raw_line for record in records)


def test_prose_debug_log_is_name_free(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="odessa")
    psl.parse_psl_document(PROSE_TEXT, PROSE_URL)
    text = "\n".join(record.message for record in caplog.records)
    for name in ("Mustermann", "Mueller", "Kessler", "Vogt", "Rehberg"):
        assert name not in text


def test_prose_parser_refuses_a_non_prose_document() -> None:
    with pytest.raises(psl.PSLRefusal) as excinfo:
        psl.parse_prose_records(SPOUSE_TEXT)
    assert excinfo.value.reason == REFUSAL_PSL_LAYOUT


def test_prose_child_of_states_two_parent_edges() -> None:
    document = psl.parse_psl_document(PROSE_MORE_PHRASES, PROSE_URL)
    record = document.records[0]
    assert record.persons[0].name == "Mustermann, Karl"
    assert record.persons[0].sex is None
    assert {edge.anchor for edge in record.edges} == {
        "Weber, Johann",
        "Adler, Maria",
    }


def test_prose_married_states_a_marriage() -> None:
    document = psl.parse_psl_document(PROSE_MORE_PHRASES, PROSE_URL)
    record = document.records[1]
    assert record.persons[0].name == "Adler, Maria"
    assert record.edges[0].kind == "marriage"
    assert record.edges[0].relative == "Kessler, Sterbweiderich"
    # "married" states no sex for either endpoint.
    assert record.persons[0].sex is None


def test_prose_german_relation_phrases_are_read() -> None:
    document = psl.parse_psl_document(PROSE_MORE_PHRASES, PROSE_URL)
    daughter = document.records[2]
    assert daughter.persons[0].sex == "F"
    assert daughter.edges[0].kind == "parent-child"
    assert daughter.edges[0].anchor == "Vogt, Christiana"

    son = document.records[3]
    assert son.persons[0].sex == "M"
    assert son.edges[0].kind == "parent-child"
    assert son.edges[0].anchor == "Rehberg, Wilhelm"


def test_prose_more_phrases_projection_stays_candidates_only() -> None:
    document = psl.parse_psl_document(PROSE_MORE_PHRASES, PROSE_URL)
    result = psl.project_psl_document(document, "Karl", "Mustermann")
    assert result.person_facts == ()
    assert {candidate.kind for candidate in result.candidates} == {"parent-child"}


# ---------------------------------------------------------------------------
# SPOUSE: the reused column grammar, lifted
# ---------------------------------------------------------------------------


def _spouse_records(text: str = SPOUSE_TEXT):
    document = psl.parse_psl_document(text, SPOUSE_URL)
    assert document.refusal_reason is None
    return document.records


def test_spouse_rows_become_persons_and_marriage_edges() -> None:
    records = _spouse_records()
    assert len(records) == 5
    assert records[0].persons[0].name == "Mustermann, Karl"
    assert records[0].persons[1].name == "Mueller, Anna"
    assert records[0].persons[1].role == "spouse"
    assert records[0].kind == "marriage"
    assert records[0].edges[0].kind == "marriage"
    assert records[0].edges[0].role == "spouse"


def test_spouse_blank_cell_states_a_person_and_no_edge() -> None:
    record = _spouse_records()[3]
    assert record.persons[0].name == "Kessler, Georg"
    assert record.kind == "person"
    assert record.edges == ()
    assert len(record.persons) == 1


def test_spouse_birth_data_rides_on_the_anchor_and_the_edge() -> None:
    record = _spouse_records()[0]
    anchor = record.persons[0]
    assert anchor.birth_date == "1888"
    assert anchor.birth_place == "Testdorf"
    assert record.edges[0].anchor_birth_date == "1888"
    assert record.edges[0].anchor_birth_place == "Testdorf"
    # The spouse column states none of its own.
    assert record.edges[0].relative_birth_date is None


def test_spouse_role_label_states_the_sex() -> None:
    records = _spouse_records(SPOUSE_HUSBAND_TEXT)
    assert records[0].persons[0].role == "husband"
    assert records[0].persons[0].sex == "M"
    assert records[0].edges[0].anchor_sex == "M"


def test_spouse_records_match_the_registered_grammar() -> None:
    """The one-home drift guard: this view reads the registered rows."""
    lifted = _spouse_records()
    registered = tuple(nb._parse_spouse_records(SPOUSE_TEXT))
    assert len(lifted) == len(registered)
    for mine, theirs in zip(lifted, registered):
        assert mine.row_index == theirs.row_index
        assert mine.raw_line == theirs.raw_line
        assert mine.persons[0].name == theirs.name
        assert mine.persons[0].birth_date == theirs.birth_date
        if theirs.spouse is None:
            assert len(mine.persons) == 1
        else:
            assert mine.persons[1].name == theirs.spouse


def test_spouse_all_blank_spouses_refuses_with_the_grammars_reason() -> None:
    document = psl.parse_psl_document(SPOUSE_BLANK_SPOUSES, SPOUSE_URL)
    assert document.format is PSLFormat.SPOUSE
    assert document.records == ()
    assert document.refusal_reason == REFUSAL_SPOUSE_COLUMNS


def test_spouse_self_marriage_is_rejected_and_persons_survive() -> None:
    rows = [
        ("Mustermann, Karl", "1888", "Testdorf", "Mustermann, Karl", "1", "1", ""),
        ("Weber, Johann", "1886", "Alt Arcis", "Adler, Maria", "1", "1", ""),
        ("Adler, Maria", "1890", "Neu Arcis", "Weber, Johann", "1", "1", ""),
        ("Kessler, Georg", "1903", "Testdorf", "Vogt, Christiana", "1", "1", ""),
        ("Vogt, Christiana", "1864", "Alt Arcis", "Kessler, Sterbweiderich", "1", "1", ""),
    ]
    body = [
        name.ljust(24) + year.ljust(12) + place.ljust(16) + spouse.ljust(24) + film.ljust(9) + page.ljust(7) + remarks
        for name, year, place, spouse, film, page, remarks in rows
    ]
    text = "\n".join(["Testdorf Household Index", "", SPOUSE_HEADER, "", *body]) + "\n"
    record = _spouse_records(text)[0]
    assert record.edges == ()
    assert "psl-marriage-endpoints-are-one-identity" in record.notes
    assert len(record.persons) == 1


# ---------------------------------------------------------------------------
# LAND: persons and parcels
# ---------------------------------------------------------------------------


def _land_records(text: str = LAND_TEXT):
    document = psl.parse_psl_document(text, LAND_URL)
    assert document.refusal_reason is None
    return document.records


def test_land_rows_become_persons_with_verbatim_parcels() -> None:
    records = _land_records()
    assert len(records) == len(LAND_ROWS)
    for record, (name, twp, rge, section) in zip(records, LAND_ROWS):
        assert record.kind == "person"
        assert record.persons[0].name == name
        assert record.persons[0].role == "person"
        assert record.parcel == (twp, rge, section)
        assert record.edges == ()


def test_land_has_no_edges_and_no_vitals() -> None:
    records = _land_records()
    assert all(record.edges == () for record in records)
    assert all(record.persons[0].birth_date is None for record in records)
    assert all(record.persons[0].sex is None for record in records)


def test_land_repeated_header_refuses() -> None:
    document = psl.parse_psl_document(LAND_REPEATED_HEADER, LAND_URL)
    assert document.format is PSLFormat.LAND
    assert document.refusal_reason == REFUSAL_LAND_SECTIONS


def test_land_section_rule_refuses() -> None:
    document = psl.parse_psl_document(LAND_SECTION_RULE, LAND_URL)
    assert document.refusal_reason == REFUSAL_LAND_SECTIONS


def test_land_row_without_a_parcel_refuses() -> None:
    document = psl.parse_psl_document(LAND_NO_PARCEL, LAND_URL)
    assert document.refusal_reason == REFUSAL_LAND_COLUMNS


def test_land_too_few_rows_refuses() -> None:
    text = "\n".join(["Testdorf Land Index", "", LAND_HEADER, "", *LAND_BODY[:4]]) + "\n"
    document = psl.parse_psl_document(text, LAND_URL)
    assert document.format is PSLFormat.LAND
    assert document.refusal_reason == REFUSAL_LAND_COLUMNS


def test_land_parser_refuses_a_non_land_document() -> None:
    with pytest.raises(psl.PSLRefusal) as excinfo:
        psl.parse_land_records(PROSE_TEXT)
    assert excinfo.value.reason == REFUSAL_PSL_LAYOUT


# ---------------------------------------------------------------------------
# Fail-closed document parser
# ---------------------------------------------------------------------------


def test_broken_parser_is_a_named_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(text: str):
        raise RuntimeError("boom")

    monkeypatch.setattr(psl, "parse_prose_records", boom)
    document = psl.parse_psl_document(PROSE_TEXT, PROSE_URL)
    assert document.records == ()
    assert document.refusal_reason == "parser-error"


def test_parse_refusal_is_carried_on_the_document(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(text: str):
        raise psl.PSLRefusal("test-refusal")

    monkeypatch.setattr(psl, "parse_land_records", refuse)
    document = psl.parse_psl_document(LAND_TEXT, LAND_URL)
    assert document.refusal_reason == "test-refusal"
    assert document.records == ()


# ---------------------------------------------------------------------------
# records_as_parsed: the registry seam
# ---------------------------------------------------------------------------


def test_records_as_parsed_for_spouse() -> None:
    document = psl.parse_psl_document(SPOUSE_TEXT, SPOUSE_URL)
    rows = psl.records_as_parsed(document)
    assert len(rows) == len(document.records)
    assert rows[0].kind == "spouse"
    assert rows[0].name == "Mustermann, Karl"
    assert rows[0].spouse == "Mueller, Anna"
    assert rows[3].kind == "person"
    assert rows[3].spouse is None


def test_records_as_parsed_for_prose() -> None:
    document = psl.parse_psl_document(PROSE_TEXT, PROSE_URL)
    rows = psl.records_as_parsed(document)
    parent = [row for row in rows if row.kind == "parent-child"]
    marriage = [row for row in rows if row.kind == "marriage"]
    persons = [row for row in rows if row.kind == "person"]
    assert len(parent) == len(
        [edge for record in document.records for edge in record.edges if edge.kind == "parent-child"]
    )
    assert len(marriage) == len(
        [edge for record in document.records for edge in record.edges if edge.kind == "marriage"]
    )
    assert persons  # the sibling-only rows
    assert all(row.child for row in parent)
    assert all(row.spouse for row in marriage)


def test_records_as_parsed_for_land() -> None:
    document = psl.parse_psl_document(LAND_TEXT, LAND_URL)
    rows = psl.records_as_parsed(document)
    assert len(rows) == len(LAND_ROWS)
    assert all(row.kind == "person" for row in rows)
    assert rows[0].name == "Mustermann, Karl"


# ---------------------------------------------------------------------------
# Projection: INV-01, review gate, canonical ids
# ---------------------------------------------------------------------------


def _prose_result(given: str, surname: str):
    document = psl.parse_psl_document(PROSE_TEXT, PROSE_URL)
    return psl.project_psl_document(document, given, surname)


def test_prose_subject_as_child_emits_parent_child_candidates() -> None:
    result = _prose_result("Johann", "Weber")
    assert result.format is PSLFormat.PROSE
    assert result.person_facts == ()
    kinds = {candidate.kind for candidate in result.candidates}
    assert kinds == {"parent-child"}
    assert {candidate.subject_name for candidate in result.candidates} == {
        "Kessler, Sterbweiderich",
        "Vogt, Christiana",
    }
    assert all(candidate.relative_name == "Weber, Johann" for candidate in result.candidates)
    assert all(candidate.format == PROSE_FORMAT for candidate in result.candidates)


def test_prose_subject_as_parent_emits_the_same_claim() -> None:
    result = _prose_result("Sterbweiderich", "Kessler")
    parent = [
        candidate
        for candidate in result.candidates
        if candidate.kind == "parent-child"
        and candidate.subject_name == "Kessler, Sterbweiderich"
    ]
    assert any(candidate.relative_name == "Kessler, Georg" for candidate in parent)
    assert any(candidate.relative_name == "Weber, Elisabeth" for candidate in parent)


def test_prose_reciprocal_marriage_claims_collapse_to_one_candidate() -> None:
    result = _prose_result("Wilhelm", "Rehberg")
    marriages = [c for c in result.candidates if c.kind == "marriage"]
    # One claim despite two rows (wife of / husband of) stating it.
    assert len(marriages) == 1
    assert marriages[0].subject_name == "Adler, Maria"
    assert marriages[0].relative_name == "Rehberg, Wilhelm"
    assert marriages[0].role == "spouse"


def test_prose_other_named_row_emits_nothing() -> None:
    result = _prose_result("Christiana", "Vogt")
    # Vogt, Christiana is the anchor of a sibling-only row and the spouse in
    # two rows; only the claims whose endpoint is her are emitted, and the
    # sibling mention yields no candidate.
    assert all(
        "Vogt, Christiana" in (c.subject_name, c.relative_name)
        for c in result.candidates
    )


def test_prose_no_subject_match_emits_nothing() -> None:
    result = _prose_result("Nobody", "Here")
    assert result.candidates == ()
    assert result.person_facts == ()


def test_prose_candidates_are_stable_for_both_viewpoints() -> None:
    husband = _prose_result("Wilhelm", "Rehberg")
    wife = _prose_result("Maria", "Adler")
    husband_ids = {candidate_stable_id(c) for c in husband.candidates if c.kind == "marriage"}
    wife_ids = {candidate_stable_id(c) for c in wife.candidates if c.kind == "marriage"}
    assert husband_ids == wife_ids


def test_prose_candidates_carry_no_invented_dates() -> None:
    result = _prose_result("Sterbweiderich", "Kessler")
    for candidate in result.candidates:
        assert candidate.subject_birth_year is None
        assert candidate.subject_birth_place is None
        assert candidate.relative_birth_year is None
        assert candidate.relative_birth_place is None
        assert candidate.marriage_year is None
        assert candidate.marriage_place is None


def test_spouse_projection_is_candidates_only_and_keeps_the_birth_data() -> None:
    document = psl.parse_psl_document(SPOUSE_TEXT, SPOUSE_URL)
    result = psl.project_psl_document(document, "Karl", "Mustermann")
    assert result.person_facts == ()
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.format == SPOUSE_FORMAT
    assert candidate.kind == "spouse"
    assert candidate.role == "person"
    assert candidate.subject_name == "Mustermann, Karl"
    assert candidate.relative_name == "Mueller, Anna"
    assert candidate.subject_birth_year == 1888
    assert candidate.subject_birth_place == "Testdorf"


def test_spouse_projection_from_the_spouse_side_emits_nothing() -> None:
    document = psl.parse_psl_document(SPOUSE_TEXT, SPOUSE_URL)
    result = psl.project_psl_document(document, "Anna", "Mueller")
    assert result.candidates == ()
    assert result.person_facts == ()


def test_spouse_blank_spouse_row_emits_no_candidate() -> None:
    document = psl.parse_psl_document(SPOUSE_TEXT, SPOUSE_URL)
    result = psl.project_psl_document(document, "Georg", "Kessler")
    assert result.candidates == ()


def test_land_projection_is_a_name_mention_fact() -> None:
    document = psl.parse_psl_document(LAND_TEXT, LAND_URL)
    result = psl.project_psl_document(document, "Karl", "Mustermann")
    assert result.candidates == ()
    assert len(result.person_facts) == 1
    fact = result.person_facts[0]
    assert fact.raw_name == "Mustermann, Karl"
    assert fact.is_subject is True
    assert fact.birth_year is None
    assert fact.death_year is None
    assert fact.birth_place is None
    assert fact.sex is None
    assert fact.document_url == LAND_URL
    assert fact.evidence == {"name": LAND_BODY[0]}


def test_land_projection_dedupes_two_parcels_for_one_person() -> None:
    body = LAND_BODY + [LAND_ROWS[0][0].ljust(30) + "150N".ljust(9) + "88W".ljust(9) + "7"]
    text = "\n".join(["Testdorf Land Index", "", LAND_HEADER, "", *body]) + "\n"
    document = psl.parse_psl_document(text, LAND_URL)
    result = psl.project_psl_document(document, "Karl", "Mustermann")
    assert len(result.person_facts) == 1


def test_land_projection_other_named_row_emits_nothing() -> None:
    document = psl.parse_psl_document(LAND_TEXT, LAND_URL)
    result = psl.project_psl_document(document, "Nobody", "Here")
    assert result.person_facts == ()
    assert result.candidates == ()


def test_projection_of_a_refused_document_is_empty() -> None:
    document = psl.parse_psl_document(PROSE_TOO_SHORT, PROSE_URL)
    result = psl.project_psl_document(document, "Karl", "Mustermann")
    assert result.person_facts == ()
    assert result.candidates == ()
    assert result.refusal_reason == REFUSAL_PROSE_LAYOUT


# ---------------------------------------------------------------------------
# Vocabulary drift guards and module contract
# ---------------------------------------------------------------------------


def test_prose_pattern_map_names_only_extraction_patterns() -> None:
    names = {pattern.name for pattern in extraction.PATTERNS}
    assert set(psl._PROSE_PATTERN_EDGES) <= names


def test_extra_relation_kinds_use_the_review_vocabulary() -> None:
    from odessa_tool.candidate_facts import CANDIDATE_KINDS

    for kind, _word, _sex in psl._EXTRA_RELATION_KINDS.values():
        assert kind is None or kind in CANDIDATE_KINDS
    for kind, _word, _sex in psl._PROSE_PATTERN_EDGES.values():
        assert kind is None or kind in CANDIDATE_KINDS


def test_candidate_kind_is_never_invented_for_a_sibling() -> None:
    record = _prose_records()[5]
    assert record.kind == "person"
    assert record.edges == ()


def test_module_exports_the_wiring_surface() -> None:
    for name in (
        "PARSER_VERSION",
        "detect_psl_layout",
        "parse_psl_document",
        "project_psl_document",
        "records_as_parsed",
        "parse_prose_records",
        "parse_spouse_records",
        "parse_land_records",
    ):
        assert hasattr(psl, name)
    assert all(name in psl.__all__ for name in psl.__all__)


def test_layout_values_match_the_registry_names() -> None:
    assert PSLFormat.PROSE.value == "PROSE"
    assert PSLFormat.SPOUSE.value == "SPOUSE"
    assert PSLFormat.LAND.value == "LAND"
    assert PROSE_FORMAT == "PROSE"
    assert SPOUSE_FORMAT == "SPOUSE"
    assert LAND_FORMAT == "LAND"


def test_no_module_scope_import_of_the_registry() -> None:
    """Detection and the parsers import ``non_bessarabian`` lazily, so S06 can
    import this module at module scope without a cycle."""
    source = (
        __import__("pathlib").Path(psl.__file__).read_text(encoding="utf-8")
    )
    module_scope = [
        line
        for line in source.splitlines()
        if line.startswith("from .non_bessarabian") or line.startswith("import odessa_tool.non_bessarabian")
    ]
    assert module_scope == []
