"""Tests for the Sterbhagen village-family-list parser (M055/S03/T01).

``docs/vital_record_formats.md`` section 1 measures the family as "village
family list (``oo`` sigil), 6 docs, 20,249 rows, one couple per row".  The
real documents are the Sterbhagen Compilations under the ``Village Compilations``
category, and they are **block-structured**, not a table::

    -AHLWoltdamm-                     <- surname section marker

    Anna Ahlberg                  <- subject, column 0, "Given Surname"
    1880                          <- the subject's own stated year (optional)
            oo                    <- the couple sigil, indented (``-1-oo`` /
                                     ``-2-oo`` for a second/third marriage)
                    Johann Brenner    <- spouse, indented further
                    1878              <- the spouse's stated year (optional)
    . . . . . . . . . . . . . . . . . . . . . . . . .   <- block rule

A document whose couple rows are written inline (``Mustermann, Anna oo
Mueller, Johann``) is the same statement on one line and is read as the same
record -- the registry's own detection fixture is that shape.

This file pins the parser's half of the S03 contract:

* content-sniffed detection of both shapes (a standalone ``oo`` marker or the
  inline comma row), and URL independence;
* one record per couple, carrying both names verbatim, ``kind="marriage"``,
  a direction-free ``role="spouse"``, the zero-based couple index and the
  verbatim block as evidence;
* the marriage data the document actually states -- a year/place after the
  sigil -- while the per-person year lines are deliberately **unread**: the
  compilation never says which event the year belongs to (one couple's stated
  years 1922 and 1879 cannot both be marriage years), so reading it as a birth
  year would be a guess and it stays in the evidence;
* the all-or-nothing refusal contract EWZ/GEDLIST/CEM/SPOUSE use: a marker
  with no subject line, a marker with no spouse line, a non-name line and a
  document below the couple-row minimum each refuse by a named,
  document-deterministic, cacheable code and emit no records.

The fixture is synthetic per INV-05: every surname and given name is in the
committed pool (``scripts/scan_personal_data.py``) and every place is the
invented ``Testdorf`` used throughout the suite.  The block shape, the
``-1-oo`` ordinal, the section marker and the ascii rule mirror the published
compilations; no real family row is copied.

T01 deliberately does **not** register the parser.  A Sterbhagen record carries a
``spouse`` cell, and the generic projection would turn that into a
``MarriageFact`` -- a relationship edge taken before review.  The format gate
and the candidate projection are T02's work; until they exist the parser is a
unit under test only, which is why the last section pins that the production
registry still has no Sterbhagen entry.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import non_bessarabian as nb
from odessa_tool.candidate_facts import CandidateStore, candidate_stable_id
from odessa_tool.extraction import extract_relatives
from odessa_tool.non_bessarabian import (
    DocumentFormat,
    ParsedRecord,
    REFUSAL_Sterbhagen_LAYOUT,
    REFUSAL_Sterbhagen_TOO_FEW_ROWS,
)

#: The crawled document's URL is provenance only; it never selects the
#: format.  A ``villages`` URL is used because that is where these live.
Sterbhagen_URL = "https://example.invalid/villages/link/renz1.txt"

# ---------------------------------------------------------------------------
# The synthetic fixture, typeset to the real compilation's block shape
# ---------------------------------------------------------------------------

#: The block rule between families, exactly as the compilation draws it.
Sterbhagen_RULE = ". . . . . . . . . . . . . . . . . . . . . . . . ."


def _Sterbhagen_block(subject, subject_year, marker, spouse, spouse_year):
    """One family block, indented exactly like the published files."""
    lines = [subject]
    if subject_year:
        lines.append(subject_year)
    lines.append("        " + marker)
    lines.append("                " + spouse)
    if spouse_year:
        lines.append("                " + spouse_year)
    return lines


#: Six couples covering the shapes the parser has to survive: a subject with
#: and without its stated year, a spouse with and without its year, the
#: ``-1-oo`` / ``-2-oo`` ordinal for a twice-married person, and a couple whose
#: sigil line states the marriage year and place.  Every name is in the
#: synthetic pool; the only place is the invented Testdorf.
Sterbhagen_BLOCKS = [
    _Sterbhagen_block("Anna Ahlberg", "1880", "oo", "Johann Brenner", "1878"),
    _Sterbhagen_block("Christina Ahlberg", "", "oo", "Karl Dornfeld", "1875"),
    _Sterbhagen_block("Sterbweiderich Ahlberg", "1872", "-1-oo", "Maria Ehrenhold", "1874"),
    _Sterbhagen_block("", "", "-2-oo", "Ida Falk", "1880"),
    _Sterbhagen_block("Jakob Ahlberg", "1870", "oo 1873 Testdorf", "Elisabetha Vogt", "1869"),
    _Sterbhagen_block("Wilhelm Ahlberg", "1855", "oo", "Magdalena Kessler", ""),
]

Sterbhagen_BODY: list[str] = []
for index, block in enumerate(Sterbhagen_BLOCKS):
    if index:
        Sterbhagen_BODY.append(Sterbhagen_RULE)
        Sterbhagen_BODY.append("")
    Sterbhagen_BODY.extend(block)

Sterbhagen_TEXT = "\n".join(
    [
        "Testdorf Village Families",
        "",
        "         Published by the Odessa Digital Library - 20 Dec 1998",
        "",
        "NOTE: Capitalized given names are the names by which these individuals",
        "      were known.",
        "",
        "-AHLWoltdamm-",
        "",
        *Sterbhagen_BODY,
        "",
        Sterbhagen_RULE,
        "",
    ]
) + "\n"

#: The registry's own detection fixture shape, one couple per line.  The
#: comma spelling is the survey's sniffing rule, so it must still parse as the
#: same kind of record.
Sterbhagen_INLINE_TEXT = "\n".join(
    [
        "Testdorf Village Families",
        "",
        "Mustermann, Anna oo Mueller, Johann",
        "Weber, Maria oo Adler, Karl",
        "Kessler, Magdalena oo Vogt, Christian",
        "Adler, Karl oo Weber, Maria",
        "",
    ]
)

#: The name shapes the published files actually contain beyond plain
#: ``Given Surname``: a parenthesised known-as given name, an unknown given
#: name marked ``?``, a middle initial, a bracketed alternative spelling and a
#: given-name-only entry.  A validator tightened back to "two plain words"
#: would refuse a whole real document over one of these, so they are pinned.
Sterbhagen_NAME_SHAPE_TEXT = "\n".join(
    [
        "Testdorf Village Families",
        "",
        "-AHLWoltdamm-",
        "Anna (Christiana) Ahlberg",
        "        oo",
        "                ? Brenner",
        Sterbhagen_RULE,
        "Karl J. Dornfeld",
        "        oo",
        "                Maria [Magdalena] Kessler",
        Sterbhagen_RULE,
        "Elisabetha",
        "        oo",
        "                Johann Vogt",
        "",
    ]
) + "\n"

#: A two-couple document: below ``_Sterbhagen_MIN_ROWS``, so detection does not
#: call it Sterbhagen at all -- the parser's own floor is the second guard.
Sterbhagen_TWO_COUPLES_TEXT = "\n".join(
    [
        "Testdorf Village Families",
        "",
        "-AHLWoltdamm-",
        "Anna Ahlberg",
        "        oo",
        "                Johann Brenner",
        Sterbhagen_RULE,
        "Christina Ahlberg",
        "        oo",
        "                Karl Dornfeld",
        "",
    ]
) + "\n"

#: Three markers, no subject line: a new surname section opens straight onto a
#: couple sigil.  Detection still calls the document Sterbhagen (the markers are
#: there); the parser must refuse rather than attribute the couples to the
#: document's title line.
Sterbhagen_NO_SUBJECT_TEXT = "\n".join(
    [
        "Testdorf Village Families",
        "",
        "-AHLWoltdamm-",
        "        oo",
        "                Johann Brenner",
        Sterbhagen_RULE,
        "        oo",
        "                Karl Dornfeld",
        Sterbhagen_RULE,
        "        oo",
        "                Maria Ehrenhold",
        "",
    ]
) + "\n"

#: Three markers, every one with no indented spouse line after it: the couple
#: statement is half-read, so no row of the document is trusted.
Sterbhagen_NO_SPOUSE_TEXT = "\n".join(
    [
        "Testdorf Village Families",
        "",
        "-AHLWoltdamm-",
        "",
        "Anna Ahlberg",
        "        oo",
        "",
        "Christina Ahlberg",
        "        oo",
        "",
        "Sterbweiderich Ahlberg",
        "        oo",
        "",
        "Wilhelm Ahlberg",
        "",
    ]
) + "\n"


@pytest.fixture
def Sterbhagen_parser(monkeypatch):
    """Pin the parser under test explicitly.

    T02 registered Sterbhagen in the production registry, so this fixture is a
    dependency pin rather than a switch: it names the parser each parse-level
    test is exercising instead of relying on import-time state.
    """
    monkeypatch.setitem(nb._PARSERS, DocumentFormat.Sterbhagen, nb._parse_Sterbhagen_records)
    return nb._parse_Sterbhagen_records


# ---------------------------------------------------------------------------
# The fixture really is the compilation's block shape (non-vacuity guard)
# ---------------------------------------------------------------------------


def test_fixture_is_a_block_list_with_six_couple_markers():
    """Assert the fixture's own shape before asserting behaviour on it.

    A fixture that silently drifted into an inline table (or lost its
    section marker) would still parse and could pass the tests below while no
    longer exercising the real layout -- the M044/MEM582 non-vacuity trap.
    """
    lines = Sterbhagen_TEXT.splitlines()
    marker_indexes = [
        i for i, line in enumerate(lines) if nb._Sterbhagen_MARKER_RE.match(line)
    ]
    assert len(marker_indexes) == 6
    assert lines.count(Sterbhagen_RULE) == 6
    assert lines[7] == "-AHLWoltdamm-"
    assert any(line.strip() == "-1-oo" for line in lines)
    assert any(line.strip() == "-2-oo" for line in lines)
    # Exactly one block states marriage data after the sigil.
    assert any(line.strip() == "oo 1873 Testdorf" for line in lines)


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def test_the_block_shape_is_detected_from_content_alone():
    detection = nb.detect_document_format_details(Sterbhagen_TEXT)
    assert detection.format is DocumentFormat.Sterbhagen
    assert detection.reason is None
    # The marker line of the first couple block is the section's anchor.
    assert Sterbhagen_TEXT.splitlines()[detection.header_line_index] == "        oo"
    assert nb.detect_document_format(Sterbhagen_TEXT) is DocumentFormat.Sterbhagen


def test_the_inline_shape_is_still_detected():
    """The survey's own ``Surname, Given oo Surname, Given`` rule keeps
    working: both shapes are the same family."""
    assert nb.detect_document_format(Sterbhagen_INLINE_TEXT) is DocumentFormat.Sterbhagen


def test_the_url_never_selects_the_format(Sterbhagen_parser):
    under_villages = nb.parse_document(Sterbhagen_TEXT, Sterbhagen_URL)
    under_war = nb.parse_document(
        Sterbhagen_TEXT, "https://example.invalid/war/ewz/link/other.txt"
    )
    assert under_villages.format is under_war.format is DocumentFormat.Sterbhagen
    assert under_villages.records == under_war.records


def test_a_document_below_the_couple_minimum_is_not_Sterbhagen():
    """Detection's floor is part of the contract: fewer than three couple
    rows is not a village family list, so no parser is dispatched at all.
    (The parser keeps its own floor too -- see the refusal battery.)"""
    assert nb.detect_document_format(Sterbhagen_TWO_COUPLES_TEXT) is DocumentFormat.PROSE


# ---------------------------------------------------------------------------
# Parsing: one record per couple, both names, provenance, no guessed data
# ---------------------------------------------------------------------------


def test_one_record_per_couple_with_both_names(Sterbhagen_parser):
    parsed = nb.parse_document(Sterbhagen_TEXT, Sterbhagen_URL)

    assert parsed.format is DocumentFormat.Sterbhagen
    assert parsed.refusal_reason is None
    assert len(parsed.records) == 6
    assert [(record.name, record.spouse) for record in parsed.records] == [
        ("Anna Ahlberg", "Johann Brenner"),
        ("Christina Ahlberg", "Karl Dornfeld"),
        ("Sterbweiderich Ahlberg", "Maria Ehrenhold"),
        ("Sterbweiderich Ahlberg", "Ida Falk"),
        ("Jakob Ahlberg", "Elisabetha Vogt"),
        ("Wilhelm Ahlberg", "Magdalena Kessler"),
    ]
    assert all(record.kind == "marriage" for record in parsed.records)
    # A Sterbhagen couple has no groom/bride side: the role is direction-free, which
    # is what lets one couple yield one candidate id regardless of row order.
    assert all(record.role == "spouse" for record in parsed.records)


def test_every_record_keeps_its_couple_index_and_verbatim_block(Sterbhagen_parser):
    parsed = nb.parse_document(Sterbhagen_TEXT, Sterbhagen_URL)
    assert [record.row_index for record in parsed.records] == list(range(6))

    for record in parsed.records:
        assert record.spouse in record.raw_line
        assert record.raw_line in Sterbhagen_TEXT
        assert "\n" not in record.raw_line.split("\n")[-1]

    # The first marriage of a person carries that person's own name line; a
    # ``-2-oo`` block starts at its own sigil (the name is in ``record.name``).
    assert parsed.records[0].name in parsed.records[0].raw_line
    assert all(
        record.name in record.raw_line
        for index, record in enumerate(parsed.records)
        if index != 3
    )

    assert parsed.records[0].raw_line.splitlines() == [
        "Anna Ahlberg",
        "1880",
        "        oo",
        "                Johann Brenner",
        "                1878",
    ]


def test_a_second_marriage_is_its_own_record_with_its_own_evidence(Sterbhagen_parser):
    """``-2-oo`` states a second, separate couple for the same person.  The
    two records must not be merged (they name different spouses) and the
    second block's evidence starts at its own sigil, not at the first."""
    records = nb.parse_document(Sterbhagen_TEXT, Sterbhagen_URL).records
    Sterbweiderich = [record for record in records if record.name == "Sterbweiderich Ahlberg"]
    assert [record.spouse for record in Sterbweiderich] == [
        "Maria Ehrenhold",
        "Ida Falk",
    ]
    assert Sterbweiderich[1].raw_line.splitlines()[0] == "        -2-oo"
    assert "Maria Ehrenhold" not in Sterbweiderich[1].raw_line


def test_the_stated_marriage_data_is_read(Sterbhagen_parser):
    """A year and place stated after the couple sigil are marriage data -- the
    only position the compilation puts them in."""
    records = {
        record.name: record for record in nb.parse_document(Sterbhagen_TEXT, Sterbhagen_URL).records
    }
    jakob = records["Jakob Ahlberg"]
    assert (jakob.event_date, jakob.event_place) == ("1873", "Testdorf")

    anna = records["Anna Ahlberg"]
    assert (anna.event_date, anna.event_place) == (None, None)


def test_the_per_person_year_lines_are_deliberately_unread(Sterbhagen_parser):
    """The compilation states a year beside each person but never says which
    event it belongs to, so it is not read as a birth (or marriage) date --
    it stays in the verbatim evidence where the reviewer can weigh it."""
    for record in nb.parse_document(Sterbhagen_TEXT, Sterbhagen_URL).records:
        assert record.birth_date is None
        assert record.birth_place is None
        assert record.death_date is None
        assert record.death_place is None
    # The evidence still carries those years verbatim.
    assert "1880" in nb.parse_document(Sterbhagen_TEXT, Sterbhagen_URL).records[0].raw_line


def test_Sterbhagen_records_never_state_a_parent_or_a_child(Sterbhagen_parser):
    """A village family list states couples, not parent-child links; the
    parser sets no family cell, so no parent-child edge can be derived."""
    for record in nb.parse_document(Sterbhagen_TEXT, Sterbhagen_URL).records:
        assert record.father is None
        assert record.mother is None
        assert record.child is None
        assert record.sex is None


def test_the_name_shapes_the_published_files_carry_are_accepted(Sterbhagen_parser):
    """Parenthesised known-as names, ``?`` unknown given names, middle
    initials, bracketed alternatives and given-name-only entries all occur in
    the real compilations.  They are kept verbatim -- no repair, no invented
    surname -- because refusing the document over one odd name would discard
    every other couple in it."""
    parsed = nb.parse_document(Sterbhagen_NAME_SHAPE_TEXT, Sterbhagen_URL)
    assert parsed.refusal_reason is None
    assert [(record.name, record.spouse) for record in parsed.records] == [
        ("Anna (Christiana) Ahlberg", "? Brenner"),
        ("Karl J. Dornfeld", "Maria [Magdalena] Kessler"),
        ("Elisabetha", "Johann Vogt"),
    ]


def test_an_inline_couple_row_parses_into_the_same_record(Sterbhagen_parser):
    parsed = nb.parse_document(Sterbhagen_INLINE_TEXT, Sterbhagen_URL)
    assert parsed.refusal_reason is None
    assert [(record.name, record.spouse) for record in parsed.records] == [
        ("Mustermann, Anna", "Mueller, Johann"),
        ("Weber, Maria", "Adler, Karl"),
        ("Kessler, Magdalena", "Vogt, Christian"),
        ("Adler, Karl", "Weber, Maria"),
    ]
    assert all(record.kind == "marriage" for record in parsed.records)
    assert parsed.records[0].raw_line == "Mustermann, Anna oo Mueller, Johann"


def test_a_variant_spelling_stays_a_distinct_person(Sterbhagen_parser):
    """INV-02: no fuzzy repair, ever.  Two blocks that differ by one letter
    are two people for a human to merge, not one auto-merged couple."""
    text = "\n".join(
        [
            "Testdorf Village Families",
            "",
            "-AHLWoltdamm-",
            "Anna Ahlberg",
            "        oo",
            "                Johann Brenner",
            Sterbhagen_RULE,
            "Anna Ahlberg",
            "        oo",
            "                Johann Brennar",
            Sterbhagen_RULE,
            "Christina Ahlberg",
            "        oo",
            "                Karl Dornfeld",
            "",
        ]
    ) + "\n"
    records = nb.parse_document(text, Sterbhagen_URL).records
    assert [record.spouse for record in records] == [
        "Johann Brenner",
        "Johann Brennar",
        "Karl Dornfeld",
    ]


# ---------------------------------------------------------------------------
# Fail-closed refusals: named, document-deterministic, cacheable
# ---------------------------------------------------------------------------


def test_a_marker_with_no_subject_line_refuses(Sterbhagen_parser):
    """The section marker resets the subject; a sigil that follows it with no
    name line has nobody to attribute the couple to."""
    parsed = nb.parse_document(Sterbhagen_NO_SUBJECT_TEXT, Sterbhagen_URL)
    assert parsed.format is DocumentFormat.Sterbhagen
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_Sterbhagen_LAYOUT


def test_a_marker_with_no_spouse_line_refuses(Sterbhagen_parser):
    parsed = nb.parse_document(Sterbhagen_NO_SPOUSE_TEXT, Sterbhagen_URL)
    assert parsed.format is DocumentFormat.Sterbhagen
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_Sterbhagen_LAYOUT


def test_a_document_below_the_parser_minimum_refuses(Sterbhagen_parser, monkeypatch):
    """Detection's floor and the parser's floor are separate guards: a
    two-couple document is not Sterbhagen today, but if a future detection change
    ever admitted one, the parser must refuse by name rather than emit a
    partial list."""
    monkeypatch.setattr(
        nb,
        "detect_document_format_details",
        lambda text: nb.FormatDetection(DocumentFormat.Sterbhagen, 0),
    )
    parsed = nb.parse_document(Sterbhagen_TWO_COUPLES_TEXT, Sterbhagen_URL)
    assert parsed.format is DocumentFormat.Sterbhagen
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_Sterbhagen_TOO_FEW_ROWS


def test_the_refusals_are_document_deterministic_and_cacheable(Sterbhagen_parser):
    assert REFUSAL_Sterbhagen_LAYOUT not in nb._UNCACHEABLE_REFUSALS
    assert REFUSAL_Sterbhagen_TOO_FEW_ROWS not in nb._UNCACHEABLE_REFUSALS


def test_the_parser_never_re_dispatches_on_its_own():
    """A parser is dispatched *after* detection; handed a document that is not
    Sterbhagen it refuses by name rather than parsing it as one."""
    with pytest.raises(nb.ParsingRefusal) as excinfo:
        tuple(nb._parse_Sterbhagen_records("A prose history with no couples.\n"))
    assert excinfo.value.reason == REFUSAL_Sterbhagen_LAYOUT


# ---------------------------------------------------------------------------
# Parsed-document cache: the new record shape round-trips
# ---------------------------------------------------------------------------


def test_Sterbhagen_records_round_trip_through_the_parsed_cache(Sterbhagen_parser, tmp_path):
    first, first_hit = nb.parse_document_cached(Sterbhagen_TEXT, Sterbhagen_URL, cache_dir=tmp_path)
    assert first_hit is False
    assert first.format is DocumentFormat.Sterbhagen
    assert len(first.records) == 6

    second, second_hit = nb.parse_document_cached(Sterbhagen_TEXT, Sterbhagen_URL, cache_dir=tmp_path)
    assert second_hit is True
    assert second.format is first.format
    assert second.records == first.records
    assert all(isinstance(record, ParsedRecord) for record in second.records)
    # The stated marriage data survives the round trip.
    assert second.records[4].event_date == "1873"
    assert second.records[4].event_place == "Testdorf"


# ---------------------------------------------------------------------------
# Observability: the seam's per-document line names the refusal, never a name
# ---------------------------------------------------------------------------


def test_the_seam_logs_format_rows_and_the_named_refusal(Sterbhagen_parser, caplog):
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        nb.non_bessarabian_candidates(
            Sterbhagen_NO_SPOUSE_TEXT, "Anna", "Ahlberg", Sterbhagen_URL
        )
    text = caplog.text
    assert "format=Sterbhagen" in text
    assert "rows=0" in text
    assert "candidates=0" in text
    assert f"refusal={REFUSAL_Sterbhagen_LAYOUT}" in text
    assert "Ahlberg" not in text
    assert "Anna" not in text


# ---------------------------------------------------------------------------
# T02: production registration, couple candidates through the review gate
# ---------------------------------------------------------------------------


def test_the_parser_is_registered_in_the_production_registry():
    """T02's dispatch-table entry: no in-test monkeypatch is needed any more."""
    assert DocumentFormat.Sterbhagen in nb.registered_formats()

    parsed = nb.parse_document(Sterbhagen_TEXT, Sterbhagen_URL)
    assert parsed.format is DocumentFormat.Sterbhagen
    assert parsed.refusal_reason is None
    assert len(parsed.records) == 6


def test_the_seam_emits_one_marriage_candidate_per_couple_naming_the_subject():
    """A couple block that names the subject becomes exactly one candidate:
    both names, the stated marriage data, the URL, the couple index and the
    verbatim block as evidence."""
    result = nb.non_bessarabian_candidates(Sterbhagen_TEXT, "Anna", "Ahlberg", Sterbhagen_URL)

    assert result.format is DocumentFormat.Sterbhagen
    assert result.refusal_reason is None
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert (candidate.format, candidate.kind, candidate.role) == (
        "Sterbhagen",
        "marriage",
        "spouse",
    )
    assert candidate.subject_name == "Anna Ahlberg"
    assert candidate.relative_name == "Johann Brenner"
    assert candidate.document_url == Sterbhagen_URL
    assert candidate.row_index == 0
    assert candidate.evidence_snippet.splitlines() == [
        "Anna Ahlberg",
        "1880",
        "        oo",
        "                Johann Brenner",
        "                1878",
    ]
    # The compilation states no marriage event for this couple, and the
    # per-person year lines are deliberately unread.
    assert candidate.marriage_year is None
    assert candidate.marriage_place is None
    assert candidate.subject_birth_year is None
    assert candidate.relative_birth_year is None


def test_the_stated_marriage_data_reaches_the_candidate():
    """A year/place stated after the couple sigil is the one position the
    document puts marriage data in, so it is read into ``marriage_*``."""
    candidate = nb.non_bessarabian_candidates(
        Sterbhagen_TEXT, "Jakob", "Ahlberg", Sterbhagen_URL
    ).candidates[0]

    assert (candidate.marriage_year, candidate.marriage_place) == (1873, "Testdorf")
    # The two names are stored sorted, so the filed subject is not always
    # ``subject_name`` -- the couple is symmetric and the role is direction-free.
    assert (candidate.subject_name, candidate.relative_name) == (
        "Elisabetha Vogt",
        "Jakob Ahlberg",
    )


def test_either_spouse_yields_the_same_candidate_id():
    """A village family list states a couple, not a subject-relative row: the
    person filed second is attributed too, and both projections of one couple
    produce one id (D201)."""
    anna = nb.non_bessarabian_candidates(Sterbhagen_TEXT, "Anna", "Ahlberg", Sterbhagen_URL)
    johann = nb.non_bessarabian_candidates(Sterbhagen_TEXT, "Johann", "Brenner", Sterbhagen_URL)

    assert len(anna.candidates) == len(johann.candidates) == 1
    assert candidate_stable_id(anna.candidates[0]) == candidate_stable_id(
        johann.candidates[0]
    )


def test_one_couple_read_in_both_row_orders_yields_one_candidate():
    """The document's inline shape can state the same couple twice, reversed.
    Sorting the two endpoint names (and the direction-free role) makes the
    stored candidate identical, and the stable id collapses the pair to one
    claim a reviewer decides once."""
    text = "\n".join(
        [
            "Testdorf Village Families",
            "",
            "Mustermann, Anna oo Mueller, Johann",
            "Mueller, Johann oo Mustermann, Anna",
            "Weber, Maria oo Adler, Karl",
            "",
        ]
    ) + "\n"

    result = nb.non_bessarabian_candidates(text, "Anna", "Mustermann", Sterbhagen_URL)
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert sorted((candidate.subject_name, candidate.relative_name)) == [
        "Mueller, Johann",
        "Mustermann, Anna",
    ]


def test_the_candidate_stable_id_survives_a_row_renumber():
    """Provenance is not identity (D201): a re-crawl that re-reads the same
    couple at a different index rebuilds the identical candidate id."""
    from dataclasses import replace

    first = nb.non_bessarabian_candidates(
        Sterbhagen_TEXT, "Anna", "Ahlberg", Sterbhagen_URL
    ).candidates[0]
    rebuilt = replace(first, row_index=99, evidence_snippet="a re-read block")
    assert candidate_stable_id(rebuilt) == candidate_stable_id(first)


def test_a_stranger_is_never_attributed_a_couple():
    """INV-01: only a couple that names the subject emits.  A person who
    appears nowhere in the document gets no candidate, and neither does a
    same-surname person the blocks never name."""
    assert nb.non_bessarabian_candidates(
        Sterbhagen_TEXT, "Georg", "Ehrenhold", Sterbhagen_URL
    ).candidates == []
    assert nb.non_bessarabian_candidates(
        Sterbhagen_TEXT, "Anna", "Brenner", Sterbhagen_URL
    ).candidates == []


def test_candidates_round_trip_through_the_candidate_store(tmp_path):
    """The S01 store contract: one pending candidate, the same id on a re-read,
    and a reviewer's decision carried forward rather than reset."""
    store = CandidateStore(tmp_path / "candidates.jsonl")

    nb.non_bessarabian_candidates(
        Sterbhagen_TEXT, "Anna", "Ahlberg", Sterbhagen_URL, candidate_store=store
    )
    rows = store.projection()
    assert len(rows) == 1
    record = rows[0]
    assert record["format"] == "Sterbhagen"
    assert record["kind"] == "marriage"
    assert record["role"] == "spouse"
    assert record["subject_name"] == "Anna Ahlberg"
    assert record["relative_name"] == "Johann Brenner"
    assert record["document_url"] == Sterbhagen_URL
    assert record["row_index"] == 0
    assert record["marriage_year"] is None
    assert record["marriage_place"] is None
    assert record["status"] == "pending"

    candidate_id = record["candidate_id"]
    store.set_status(candidate_id, "accepted")

    nb.non_bessarabian_candidates(
        Sterbhagen_TEXT, "Anna", "Ahlberg", Sterbhagen_URL, candidate_store=store
    )
    assert store.status_of(candidate_id) == "accepted"
    assert len(store.projection()) == 1


def test_no_store_means_no_write(tmp_path):
    """The default seam call is read-only: with no store configured only the
    parsed-document cache it was explicitly given may appear."""
    url = Sterbhagen_URL + "/no-store"
    nb.non_bessarabian_candidates(
        Sterbhagen_TEXT, "Anna", "Ahlberg", url, cache_dir=tmp_path
    )
    created = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert created, "the parsed-document cache should have written its entry"
    assert all(nb.PARSED_CACHE_DIRNAME in path.parts for path in created), created
    assert not any(path.suffix == ".jsonl" for path in created)


def test_the_extraction_seam_adds_no_marriage_fact_for_a_Sterbhagen_document():
    """The load-bearing gate at the caller's own level: the three fact lists
    the crawl folds stay empty, so registering Sterbhagen changes no graph state."""
    result = extract_relatives(Sterbhagen_TEXT, "Anna", "Ahlberg", Sterbhagen_URL)

    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.marriages == []
    assert result.relatives == []
    assert result.sibling_facts == []


def test_the_engine_creates_no_edge_from_a_Sterbhagen_document():
    """End to end through ``crawl.process_search_hit``: the subject is the only
    node and no relationship is recorded -- a Sterbhagen couple is a review
    candidate, never a pre-review marriage edge."""
    from odessa_tool import crawl
    from odessa_tool.graph import PersonGraph
    from odessa_tool.normalization import load_variant_table

    logger = logging.getLogger("test_non_bessarabian_Sterbhagen")
    logger.addHandler(logging.NullHandler())
    table = load_variant_table()

    graph = PersonGraph()
    person = graph.get_or_create_person("Anna", "Ahlberg", table, 0)
    crawl.process_search_hit(
        graph,
        person,
        "Anna",
        "Ahlberg",
        Sterbhagen_TEXT,
        Sterbhagen_URL,
        0,
        None,
        table,
        logger,
        queue=None,
        visited_identities=None,
    )

    assert len(list(graph.people())) == 1
    assert list(graph.relationships()) == []


def test_the_seam_logs_the_candidate_count(Sterbhagen_parser, caplog):
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        nb.non_bessarabian_candidates(Sterbhagen_TEXT, "Anna", "Ahlberg", Sterbhagen_URL)
    assert "format=Sterbhagen" in caplog.text
    assert "rows=6" in caplog.text
    assert "candidates=1" in caplog.text

    with caplog.at_level(logging.DEBUG, logger="odessa"):
        nb.non_bessarabian_candidates(Sterbhagen_TEXT, "Georg", "Ehrenhold", Sterbhagen_URL)
    assert "candidates=0" in caplog.text
