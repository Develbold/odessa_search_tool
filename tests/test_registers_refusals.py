"""Tests for register refusal classes (originally T03 xfails, updated in T04).

Handling per class:
  STRADDLES_DOC          -- label-straddles-cut: still refused (columns cannot
                            be established reliably when a verbose label like
                            "Father Given" displaces the next token past the data
                            boundary). Refusal is now logged at DEBUG.
  ROLES_INCOMPLETE_DOC   -- roles-incomplete: now parsed via column-0 fallback
                            when the name-column label is not "last"/"name".
  NON_NAME_FATHER_YEAR_DOC   -- non-name father cell: 4-digit year; father_name()
                            returns None, no fabricated parent is emitted.
  NON_NAME_FATHER_ABBREV_DOC -- non-name father cell: dotted abbreviation; same.

Plus the refusal-vocabulary tests: the reason codes emitted by the runtime
must be the same strings the survey script prints, the finer codes are
emitted for the right documents, and the INFO non-name log counts only
name-shape refusals -- not the deliberate two-word surname-rule withholding.
"""

from __future__ import annotations

import importlib.util
import logging
import re
from pathlib import Path

import pytest

from odessa_tool.registers import (
    REFUSAL_COMBINED_FATHER_MOTHER,
    REFUSAL_NO_HEADER,
    REFUSAL_NON_NAME_FATHER,
    REFUSAL_STRADDLES_CUT,
    REFUSAL_TOO_FEW_DATA_ROWS,
    REFUSAL_TOO_FEW_HEADER_TOKENS,
    _find_header,
    _is_section_boundary,
    _merge_header_lines,
    _parse_rows,
    _refusal_reason,
    _role_label,
    _roles,
    register_candidates,
)
from tests.fixtures.register_refusal_classes import (
    AMBIGUOUS_TWO_WORD_FATHER_DOC,
    COMBINED_FATHER_MOTHER_DOC,
    NON_NAME_FATHER_ABBREV_DOC,
    NON_NAME_FATHER_YEAR_DOC,
    ROLES_INCOMPLETE_DOC,
    STRADDLES_DOC,
    TOO_FEW_DATA_ROWS_DOC,
    TOO_FEW_HEADER_TOKENS_DOC,
)

_URL = "https://example.invalid/synthetic-refusal.txt"


def _load_survey_module():
    """Load scripts/survey_register_refusals.py from its repo path -- scripts/
    is not an importable package, same pattern test_invariants.py uses for
    the INV-05 scanner."""
    path = Path(__file__).parent.parent / "scripts" / "survey_register_refusals.py"
    spec = importlib.util.spec_from_file_location("survey_register_refusals", path)
    assert spec is not None and spec.loader is not None, (
        "the refusal survey must stay importable from scripts/ -- the sync "
        "test below compares its reason-code vocabulary against registers.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Refusal vocabulary: the runtime codes must be the survey's codes
# ---------------------------------------------------------------------------

def test_refusal_reason_codes_match_the_survey_vocabulary():
    """Every reason code the survey prints has a registers.py constant of the
    same value, so a DEBUG crawl log and a survey histogram name the same
    class (plan step 1: constants matching the codes T03's survey uses).
    """
    survey = _load_survey_module()
    import odessa_tool.registers as registers

    for survey_name, registers_name in (
        ("NO_HEADER", "REFUSAL_NO_HEADER"),
        ("TOO_FEW_HEADER_TOKENS", "REFUSAL_TOO_FEW_HEADER_TOKENS"),
        ("TOO_FEW_DATA_ROWS", "REFUSAL_TOO_FEW_DATA_ROWS"),
        ("LABEL_STRADDLES_CUT", "REFUSAL_STRADDLES_CUT"),
        ("COMBINED_FATHER_MOTHER", "REFUSAL_COMBINED_FATHER_MOTHER"),
        ("ROLES_INCOMPLETE", "REFUSAL_ROLES_INCOMPLETE"),
        ("NON_NAME_FATHER_CELL", "REFUSAL_NON_NAME_FATHER"),
        ("KIND_UNDECIDABLE", "REFUSAL_KIND_UNDECIDABLE"),
        ("KIND_DISAGREES", "REFUSAL_KIND_DISAGREES"),
        ("MULTI_SECTION", "REFUSAL_MULTI_SECTION"),
    ):
        assert getattr(registers, registers_name) == getattr(survey, survey_name), (
            f"registers.{registers_name} drifted from survey.{survey_name} -- "
            "the crawl log and the survey histogram would classify the same "
            "document under different names"
        )


def test_refusal_reason_for_each_finer_code():
    """The finer codes the survey distinguishes are emitted for the right
    documents, and _parse_rows refuses all of them to [] either way."""
    assert _parse_rows(TOO_FEW_HEADER_TOKENS_DOC) == []
    assert _refusal_reason(TOO_FEW_HEADER_TOKENS_DOC) == REFUSAL_TOO_FEW_HEADER_TOKENS

    assert _parse_rows(TOO_FEW_DATA_ROWS_DOC) == []
    assert _refusal_reason(TOO_FEW_DATA_ROWS_DOC) == REFUSAL_TOO_FEW_DATA_ROWS

    assert _parse_rows(COMBINED_FATHER_MOTHER_DOC) == []
    assert _refusal_reason(COMBINED_FATHER_MOTHER_DOC) == REFUSAL_COMBINED_FATHER_MOTHER


def test_no_header_document_reports_no_header():
    """A document without any Father/Mother header reports no-header, both as
    a parse refusal and as the reason code."""
    text = "Search results page (synthetic)\n\nnothing to see here\n"
    assert _parse_rows(text) == []
    assert _refusal_reason(text) == REFUSAL_NO_HEADER


def test_every_debug_refusal_log_carries_the_document_url(caplog):
    """Plan step 1: the refusal log carries the reason AND the document URL,
    so a researcher can trace a refusal back to its document."""
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        register_candidates(TOO_FEW_DATA_ROWS_DOC, "Georg", "Quellenfeld", _URL)
    assert any(
        REFUSAL_TOO_FEW_DATA_ROWS in m and _URL in m for m in caplog.messages
    ), f"Expected a DEBUG log with reason and URL, got: {caplog.messages}"


# ---------------------------------------------------------------------------
# label-straddles-cut (remains refused; refusal is now logged at DEBUG)
#
# The "Mother" label in STRADDLES_DOC sits at col 54, but the nearest safe
# data boundary is col 59 (distance 5) -- farther than col 48 (distance 6),
# the actual data start. The snap picks 59, and "Mother" (6 chars) at 54
# overflows 54+6=60 > 59, triggering the straddle guard. Columns cannot be
# established reliably, so the document is correctly refused.
# ---------------------------------------------------------------------------

def test_straddles_cut_returns_empty_rows():
    """_parse_rows returns [] for a document with a genuine label straddle --
    the columns cannot be established reliably."""
    rows = _parse_rows(STRADDLES_DOC)
    assert rows == [], "Expected empty rows for straddle-labelled document"


def test_straddles_cut_logs_refusal(caplog):
    """register_candidates logs the label-straddles-cut reason at DEBUG."""
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        register_candidates(STRADDLES_DOC, "Georg", "Quellenfeld", _URL)
    assert any(REFUSAL_STRADDLES_CUT in m for m in caplog.messages), (
        f"Expected a DEBUG log containing '{REFUSAL_STRADDLES_CUT}'"
    )
    assert any(_URL in m for m in caplog.messages), (
        "the refusal log must carry the document URL"
    )


def test_straddles_cut_emits_no_facts():
    """register_candidates emits no facts for a straddle-refused document."""
    result = register_candidates(STRADDLES_DOC, "Georg", "Quellenfeld", _URL)
    assert not result.person_facts and not result.parent_child_facts


# ---------------------------------------------------------------------------
# roles-incomplete (fixed: column-0 fallback in _roles)
# ---------------------------------------------------------------------------

def test_roles_incomplete_parses_rows():
    """_parse_rows returns rows when the name column label ('Entry') contains
    neither 'last' nor 'name' -- the column-0 fallback handles it."""
    rows = _parse_rows(ROLES_INCOMPLETE_DOC)
    assert rows, "Expected non-empty rows -- roles-incomplete fix should parse this"


def test_roles_incomplete_emits_parent_facts():
    """register_candidates emits parent_child_facts for roles-incomplete documents."""
    result = register_candidates(ROLES_INCOMPLETE_DOC, "Georg", "Quellenfeld", _URL)
    assert result.parent_child_facts, "Expected parent_child_facts from roles-incomplete document"


def test_roles_incomplete_emits_person_fact():
    """INV-03: subject PersonFact is emitted for roles-incomplete document."""
    result = register_candidates(ROLES_INCOMPLETE_DOC, "Georg", "Quellenfeld", _URL)
    assert any(pf.raw_name == "Georg Quellenfeld" for pf in result.person_facts)


# ---------------------------------------------------------------------------
# non-name-father-cell (year) — fixed: father_name() returns None for digit cells
# ---------------------------------------------------------------------------

def test_non_name_father_year_rows_are_parsed():
    """_parse_rows returns rows for a year-in-father-column document."""
    rows = _parse_rows(NON_NAME_FATHER_YEAR_DOC)
    assert rows, "Fixture must parse to rows"


def test_non_name_father_year_emits_no_digit_parent():
    """No ParentChildFact parent_name contains a digit when the father column
    holds a birth year -- father_name() returns None for digit-containing cells."""
    result = register_candidates(NON_NAME_FATHER_YEAR_DOC, "Georg", "Quellenfeld", _URL)
    fabricated = [
        pcf.parent_name for pcf in result.parent_child_facts
        if re.search(r"\d", pcf.parent_name)
    ]
    assert not fabricated, f"Fabricated parent names with digits: {fabricated}"


def test_non_name_father_year_child_person_fact_still_emitted():
    """INV-03: the child's PersonFact is emitted even when the parent edge is withheld."""
    result = register_candidates(NON_NAME_FATHER_YEAR_DOC, "Georg", "Quellenfeld", _URL)
    assert any(pf.raw_name == "Georg Quellenfeld" for pf in result.person_facts), (
        "Child PersonFact must always be emitted regardless of parent-cell content"
    )


def test_non_name_father_year_mother_edge_still_emitted():
    """Mother edges are still emitted when the father cell is non-name."""
    result = register_candidates(NON_NAME_FATHER_YEAR_DOC, "Georg", "Quellenfeld", _URL)
    assert any(
        pcf.parent_name == "Maria Dornbrunn" for pcf in result.parent_child_facts
    ), "Mother edge should be emitted even when father edge is withheld"


def test_non_name_father_year_logs_info_decision_once(caplog):
    """Plan step 3: the non-name decision is logged once per document at INFO
    with the reason code, the document URL and the affected row count."""
    with caplog.at_level(logging.INFO, logger="odessa"):
        register_candidates(NON_NAME_FATHER_YEAR_DOC, "Georg", "Quellenfeld", _URL)
    decisions = [
        r for r in caplog.records
        if r.levelno == logging.INFO and REFUSAL_NON_NAME_FATHER in r.getMessage()
    ]
    assert len(decisions) == 1, f"Expected exactly one INFO decision, got {len(decisions)}"
    message = decisions[0].getMessage()
    assert _URL in message, "the INFO decision must carry the document URL"
    # Only the subject's own row matches (Georg); the count in the message
    # reflects the affected rows for this reading.
    assert "1" in message, f"expected the affected-row count in: {message}"


def test_two_word_ambiguous_father_is_not_logged_as_non_name(caplog):
    """A two-word father cell withheld by the surname rule is name-shaped but
    ambiguous -- the INFO non-name log must NOT fire for it, so a researcher
    reading the log can tell non-name content from deliberate ambiguity."""
    with caplog.at_level(logging.INFO, logger="odessa"):
        result = register_candidates(
            AMBIGUOUS_TWO_WORD_FATHER_DOC, "Georg", "Quellenfeld", _URL
        )
    assert not any(
        REFUSAL_NON_NAME_FATHER in r.getMessage() for r in caplog.records
    ), "two-word ambiguity must not be reported as a non-name cell"
    # The father edge is still withheld (the pre-existing two-word rule):
    # none of the sheet's two-word father names may appear as a parent.
    withheld_fathers = {"Johann Georg", "Jakob Adam", "Georg Karl", "Paul Andreas"}
    assert not (
        withheld_fathers & {pcf.parent_name for pcf in result.parent_child_facts}
    ), "no father edge may be emitted for ambiguous two-word cells"


# ---------------------------------------------------------------------------
# non-name-father-cell (place abbreviation) — fixed: father_name() returns None
# ---------------------------------------------------------------------------

def test_non_name_father_abbrev_rows_are_parsed():
    """_parse_rows returns rows for an abbreviation-in-father-column document."""
    rows = _parse_rows(NON_NAME_FATHER_ABBREV_DOC)
    assert rows, "Fixture must parse to rows"


def test_non_name_father_abbrev_emits_no_abbreviation_parent():
    """No ParentChildFact parent_name is emitted for a dotted-abbreviation father cell."""
    result = register_candidates(NON_NAME_FATHER_ABBREV_DOC, "Georg", "Quellenfeld", _URL)
    fabricated = [
        pcf.parent_name for pcf in result.parent_child_facts
        if re.search(r"\.", pcf.parent_name.split()[0])
    ]
    assert not fabricated, f"Fabricated parent names with abbreviation: {fabricated}"


def test_non_name_father_abbrev_child_person_fact_still_emitted():
    """INV-03: child PersonFact must be emitted even for abbreviation-father rows."""
    result = register_candidates(NON_NAME_FATHER_ABBREV_DOC, "Georg", "Quellenfeld", _URL)
    assert any(pf.raw_name == "Georg Quellenfeld" for pf in result.person_facts), (
        "Child PersonFact must always be emitted regardless of parent-cell content"
    )


def test_non_name_father_abbrev_logs_info_decision(caplog):
    """The dotted-abbreviation class logs the same INFO decision."""
    with caplog.at_level(logging.INFO, logger="odessa"):
        register_candidates(NON_NAME_FATHER_ABBREV_DOC, "Georg", "Quellenfeld", _URL)
    assert any(
        r.levelno == logging.INFO and REFUSAL_NON_NAME_FATHER in r.getMessage()
        for r in caplog.records
    )


# ---------------------------------------------------------------------------
# Q7 — Negative test: no emitted parent name may contain a digit (any fixture)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Dual-format cache reading (T05: survey survives migration)
# ---------------------------------------------------------------------------

def test_survey_reads_both_plain_and_compressed_entries(tmp_path, capsys):
    """survey() processes entries in both plain and compressed formats --
    each entry's own reason code and URL reach the output, proving both
    formats were read -- and skips the corrupt file without raising."""
    import json
    from odessa_tool.cache_store import write_entry

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()

    plain_entry = {"status_code": 200, "url": "https://example.invalid/plain.txt",
                   "text": STRADDLES_DOC, "headers": {}}
    (cache_dir / "plain.json").write_text(json.dumps(plain_entry), encoding="utf-8")

    write_entry(cache_dir, "compressed", {
        "status_code": 200, "url": "https://example.invalid/gz.txt",
        "text": NON_NAME_FATHER_YEAR_DOC, "headers": {},
    })

    (cache_dir / "corrupt.json").write_text("{broken", encoding="utf-8")

    survey = _load_survey_module()
    survey.survey(cache_dir)

    out = capsys.readouterr().out
    # Both reason codes and both entry URLs must appear: the plain entry
    # classifies as label-straddles-cut, the compressed one as
    # non-name-father-cell. A run that read only one format would be
    # missing one code and one URL.
    assert "label-straddles-cut" in out
    assert "non-name-father-cell" in out
    assert "https://example.invalid/plain.txt" in out
    assert "https://example.invalid/gz.txt" in out
    assert "Total documents with father/mother header token: 2" in out


def test_no_parent_name_contains_digit():
    """Across all refusal-class fixtures, no emitted parent_child_fact.parent_name
    contains a digit. This is the global guard against fabricated 'year Surname' parents."""
    all_docs = [
        (STRADDLES_DOC, "Georg", "Quellenfeld"),
        (ROLES_INCOMPLETE_DOC, "Georg", "Quellenfeld"),
        (NON_NAME_FATHER_YEAR_DOC, "Georg", "Quellenfeld"),
        (NON_NAME_FATHER_ABBREV_DOC, "Georg", "Quellenfeld"),
        (AMBIGUOUS_TWO_WORD_FATHER_DOC, "Georg", "Quellenfeld"),
        (COMBINED_FATHER_MOTHER_DOC, "Georg", "Quellenfeld"),
        (TOO_FEW_DATA_ROWS_DOC, "Georg", "Quellenfeld"),
        (TOO_FEW_HEADER_TOKENS_DOC, "Georg", "Quellenfeld"),
    ]
    bad = []
    for doc, given, surname in all_docs:
        result = register_candidates(doc, given, surname, _URL)
        bad.extend(
            pcf.parent_name
            for pcf in result.parent_child_facts
            if re.search(r"\d", pcf.parent_name)
        )
    assert not bad, f"Parent names containing digits: {bad}"


# ===========================================================================
# M053/S03 T01: the measured REG-FM refusal causes and their fixes
#
# The four layouts below reproduce, with synthetic names, the header shapes
# docs/vital_record_formats.md documents in the real corpus. Before the fixes
# every one of them refused (three as roles-incomplete, one as no-header) and
# their rows produced nothing at all.
#
#   A. FATHER (GROOM) / MOTHER (BRIDE) / CHILD (MARRIAGE) index -- the
#      survey's "single richest unparsed document" (21,062 rows; 18,025 rows
#      naming a father, a mother and their child).  Refused roles-incomplete
#      because the subject column is labelled "Child", a word the role
#      matcher did not know, and the parent labels carry event qualifiers.
#   B. "Father's Name" / "Mother's Maiden Name" -- both parent labels contain
#      the word "name", which the generic name branch claimed first, so no
#      parent role was ever mapped.  Refused roles-incomplete.
#   C. Two mother columns ("Maiden Name of Mother", "First Name Mother") --
#      the same name-word capture.  Refused roles-incomplete.
#   D. A header wrapped over two adjacent lines (Father column on line one,
#      Mother column on the next) -- no single line names both roles, so
#      _find_header refused the document as no-header.
#
# Every fixture is fixed-width and names only SYNTHETIC_POOL tokens.
# ===========================================================================

_STD_NAME_W = 22
_STD_YEAR_W = 6
_STD_PLACE_W = 12


def _fixture_line(columns):
    """One fixed-width line from (text, width) column pairs."""
    return "".join(text.ljust(width) for text, width in columns).rstrip()


# -- A. FATHER / MOTHER / CHILD index --------------------------------------

_CHILD_INDEX_HEADER = _fixture_line([
    ("FATHER (GROOM)", 22), ("MOTHER (BRIDE)", 22), ("CHILD (MARRIAGE)", 24),
    ("DATE", 12), ("PLACE", 14), ("SOURCE", 8),
])


def _child_index_row(father, mother, child, date, place, source):
    return _fixture_line([
        (father, 22), (mother, 22), (child, 24), (date, 12), (place, 14), (source, 8),
    ])


_CHILD_INDEX_ROWS = [
    _child_index_row("Quellenfeld, Peter", "Dornbrunn, Maria", "Quellenfeld, Georg",
                     "20 Oct 1875", "Sterbweideenstal", "Film 1"),
    _child_index_row("Quellenfeld, Peter", "Dornbrunn, Maria", "Quellenfeld, Wilhelm",
                     "7 Mar 1877", "Sterbweideenstal", "Film 1"),
    _child_index_row("Dornfeld, Adam", "Quellmoor, Eva", "Dornfeld, Jakob",
                     "28 Dec 1880", "Arzis", "Film 1"),
    _child_index_row("Ahornbeck, Georg", "Silberaue, Katharina", "Ahornbeck, Karl",
                     "3 Jun 1882", "Sterbweideenstal", "Film 2"),
    _child_index_row("Winteraue, Paul", "Ehrenfels, Justine", "Winteraue, Maria",
                     "15 Oct 1885", "Arzis", "Film 2"),
]

CHILD_INDEX_DOC = "\n".join([
    "Glueckstal Birth and Marriage Index (synthetic)",
    "",
    _CHILD_INDEX_HEADER,
    *_CHILD_INDEX_ROWS,
]) + "\n"

# The same table with its own section rule: the leading section is the birth
# list, the marriage list follows under the same column geometry.  A parser
# that ignores the rule would stamp the marriage dates onto birth rows.
CHILD_INDEX_SECTIONED_DOC = "\n".join([
    "Glueckstal Birth and Marriage Index (synthetic)",
    "",
    _CHILD_INDEX_HEADER,
    *_CHILD_INDEX_ROWS,
    "--- marriage ---",
    _child_index_row("Quellenfeld, Georg", "Dornbrunn, Maria", "Winteraue, Maria",
                     "4 May 1905", "Sterbweideenstal", "Film 2"),
    _child_index_row("Dornfeld, Jakob", "Quellmoor, Eva", "Ahornbeck, Ida",
                     "9 Sep 1907", "Arzis", "Film 2"),
]) + "\n"

# The same rule naming the SAME event class does not end the section: a
# continued birth list is still the birth list.
CHILD_INDEX_CONTINUED_DOC = "\n".join([
    "Glueckstal Birth Index (synthetic)",
    "",
    _CHILD_INDEX_HEADER,
    *_CHILD_INDEX_ROWS[:2],
    "--- births (continued) ---",
    *_CHILD_INDEX_ROWS[2:],
]) + "\n"

# The same rule naming the OTHER event class ends the leading section too.
BIRTH_THEN_DEATH_SECTION_DOC = "\n".join([
    "Arzis Birth Records (synthetic)",
    "",
    _fixture_line([("Last, First", _STD_NAME_W), ("Year", _STD_YEAR_W),
                   ("Place", _STD_PLACE_W), ("Father", 16), ("Mother", 16)]),
    _fixture_line([("Quellenfeld, Georg", _STD_NAME_W), ("1875", _STD_YEAR_W),
                   ("Sterbweideenstal", _STD_PLACE_W), ("Peter", 16), ("Dornbrunn, Maria", 16)]),
    _fixture_line([("Quellenfeld, Wilhelm", _STD_NAME_W), ("1877", _STD_YEAR_W),
                   ("Sterbweideenstal", _STD_PLACE_W), ("Peter", 16), ("Dornbrunn, Maria", 16)]),
    _fixture_line([("Dornfeld, Jakob", _STD_NAME_W), ("1880", _STD_YEAR_W),
                   ("Arzis", _STD_PLACE_W), ("Adam", 16), ("Quellmoor, Eva", 16)]),
    _fixture_line([("Ahornbeck, Karl", _STD_NAME_W), ("1882", _STD_YEAR_W),
                   ("Sterbweideenstal", _STD_PLACE_W), ("Georg", 16), ("Silberaue, Katharina", 16)]),
    _fixture_line([("Winteraue, Maria", _STD_NAME_W), ("1885", _STD_YEAR_W),
                   ("Arzis", _STD_PLACE_W), ("Paul", 16), ("Ehrenfels, Justine", 16)]),
    "--- deaths ---",
    _fixture_line([("Dornfeld, Eva", _STD_NAME_W), ("1890", _STD_YEAR_W),
                   ("Arzis", _STD_PLACE_W), ("Adam", 16), ("Quellmoor, Eva", 16)]),
    _fixture_line([("Ahornbeck, Otto", _STD_NAME_W), ("1891", _STD_YEAR_W),
                   ("Arzis", _STD_PLACE_W), ("Georg", 16), ("Silberaue, Katharina", 16)]),
    _fixture_line([("Winteraue, Paul", _STD_NAME_W), ("1892", _STD_YEAR_W),
                   ("Arzis", _STD_PLACE_W), ("Paul", 16), ("Ehrenfels, Justine", 16)]),
    _fixture_line([("Quellenfeld, Ida", _STD_NAME_W), ("1893", _STD_YEAR_W),
                   ("Arzis", _STD_PLACE_W), ("Peter", 16), ("Dornbrunn, Maria", 16)]),
    _fixture_line([("Dornfeld, Karl", _STD_NAME_W), ("1894", _STD_YEAR_W),
                   ("Arzis", _STD_PLACE_W), ("Adam", 16), ("Quellmoor, Eva", 16)]),
]) + "\n"


# -- B/C. parent labels that contain the word "name" ----------------------

_PARENT_LABEL_ROWS = [
    # (subject, year, place, father, mother surname, mother given)
    ("Quellenfeld, Georg", "1875", "Sterbweideenstal", "Sterbweiderich", "Dornbrunn", "Maria"),
    ("Quellenfeld, Wilhelm", "1877", "Sterbweideenstal", "Sterbweiderich", "Dornbrunn", "Maria"),
    ("Dornfeld, Jakob", "1880", "Arzis", "Adam", "Quellmoor", "Eva"),
    ("Ahornbeck, Karl", "1882", "Sterbweideenstal", "Georg", "Silberaue", "Katharina"),
    ("Winteraue, Maria", "1885", "Arzis", "Paul", "Ehrenfels", "Justine"),
]

POSSESSIVE_PARENT_LABELS_DOC = "\n".join([
    "Arzis Birth Register (synthetic)",
    "",
    _fixture_line([("Last, First", _STD_NAME_W), ("Year", _STD_YEAR_W),
                   ("Place", _STD_PLACE_W), ("Father's Name", 16),
                   ("Mother's Maiden Name", 20)]),
    *[
        _fixture_line([(subject, _STD_NAME_W), (year, _STD_YEAR_W),
                       (place, _STD_PLACE_W), (father, 16),
                       (f"{mother_surname}, {mother_given}", 20)])
        for subject, year, place, father, mother_surname, mother_given
        in _PARENT_LABEL_ROWS
    ],
]) + "\n"

TWO_MOTHER_LABELS_DOC = "\n".join([
    "Arzis Birth Register (synthetic)",
    "",
    _fixture_line([("Last, First", _STD_NAME_W), ("Year", _STD_YEAR_W),
                   ("Place", _STD_PLACE_W), ("Father", 16),
                   ("Maiden Name of Mother", 24), ("First Name Mother", 18)]),
    *[
        _fixture_line([(subject, _STD_NAME_W), (year, _STD_YEAR_W),
                       (place, _STD_PLACE_W), (father, 16),
                       (mother_surname, 24), (mother_given, 18)])
        for subject, year, place, father, mother_surname, mother_given
        in _PARENT_LABEL_ROWS
    ],
]) + "\n"


# -- D. a header wrapped over two adjacent lines ---------------------------

TWO_LINE_HEADER_DOC = "\n".join([
    "Arzis Birth Register (synthetic)",
    "",
    "Last, First           Year  Place       Father",
    " " * 48 + "Mother",
    _fixture_line([("Quellenfeld, Georg", _STD_NAME_W), ("1875", _STD_YEAR_W),
                   ("Sterbweideenstal", _STD_PLACE_W), ("Peter", 8), ("Dornbrunn, Maria", 20)]),
    _fixture_line([("Quellenfeld, Wilhelm", _STD_NAME_W), ("1877", _STD_YEAR_W),
                   ("Sterbweideenstal", _STD_PLACE_W), ("Peter", 8), ("Dornbrunn, Maria", 20)]),
    _fixture_line([("Dornfeld, Jakob", _STD_NAME_W), ("1880", _STD_YEAR_W),
                   ("Arzis", _STD_PLACE_W), ("Adam", 8), ("Quellmoor, Eva", 20)]),
    _fixture_line([("Ahornbeck, Karl", _STD_NAME_W), ("1882", _STD_YEAR_W),
                   ("Sterbweideenstal", _STD_PLACE_W), ("Georg", 8), ("Silberaue, Katharina", 20)]),
    _fixture_line([("Winteraue, Maria", _STD_NAME_W), ("1885", _STD_YEAR_W),
                   ("Arzis", _STD_PLACE_W), ("Paul", 8), ("Ehrenfels, Justine", 20)]),
]) + "\n"


# ---------------------------------------------------------------------------
# A. the FATHER/MOTHER/CHILD index (the highest-volume documented refusal)
# ---------------------------------------------------------------------------

def test_child_index_header_parses_instead_of_refusing():
    """The FATHER/MOTHER/CHILD index refused as roles-incomplete because the
    subject column is labelled "Child". Its rows now parse, with the child
    cell as the subject and the two parent columns as the parents."""
    assert _refusal_reason(CHILD_INDEX_DOC) is None
    rows = _parse_rows(CHILD_INDEX_DOC)
    assert len(rows) == len(_CHILD_INDEX_ROWS)
    first = rows[0]
    assert (first.surname, first.given) == ("Quellenfeld", "Georg")
    assert first.father == "Quellenfeld, Peter"
    assert first.mother == "Dornbrunn, Maria"
    assert (first.birth_year, first.birth_place) == ("20 Oct 1875", "Sterbweideenstal")


def test_child_index_label_qualifiers_do_not_name_a_role():
    """The event qualifiers ("(GROOM)", "(BRIDE)", "(MARRIAGE)") are stripped
    for role matching only: the labels stay intact for every signature."""
    assert _role_label("FATHER (GROOM)").lower() == "father"
    assert _role_label("CHILD (MARRIAGE)").lower() == "child"
    # A column that merely mentions a child inside a when label stays a when
    # column: the when check runs before the subject-label check, so
    # "Child Birth Place" is never read as the row's person.
    roles = _roles(["Last, First", "Child Birth Place", "Father", "Mother"], "birth")
    assert roles is not None
    assert roles["name"] == 0
    assert roles["when"] == [1]


def test_child_index_subject_emits_both_stated_parent_edges():
    """INV-01: only the visiting subject's own row emits. The child's
    PersonFact carries the register's own birth date/place, and both parent
    columns state a full SURNAME, Given name -- the mother's outright, and
    the father's in the same comma form the FATHER/MOTHER/CHILD index uses.
    Both edges are therefore READ, never inferred; the father edge carries no
    inference marker because his surname is written in his own cell."""
    result = register_candidates(CHILD_INDEX_DOC, "Georg", "Quellenfeld", _URL)
    # The subject's own fact, plus each parent's own named fact (R004: a
    # register parent becomes an individual so the family's HUSB/WIFE slots
    # can be filled from the column that stated the sex).
    assert result.person_facts[0].raw_name == "Georg Quellenfeld"
    assert {pf.raw_name for pf in result.person_facts} == {
        "Georg Quellenfeld", "Peter Quellenfeld", "Maria Dornbrunn",
    }
    parent_names = {pcf.parent_name for pcf in result.parent_child_facts}
    assert parent_names == {"Peter Quellenfeld", "Maria Dornbrunn"}, parent_names
    assert {pcf.parent_sex for pcf in result.parent_child_facts} == {"M", "F"}
    assert all(
        not pcf.evidence_note for pcf in result.parent_child_facts
    ), "a surname stated in the cell must not be marked as inferred"


def test_child_index_father_surname_must_agree_with_the_family():
    """The comma-form Father cell is accepted only when the surname it
    states is the family surname -- the same patrilineal gate the two-word
    rule applies. A stated surname that disagrees is the remarriage /
    illegitimacy shape: withheld, never guessed (INV-02), while the child's
    own fact and the mother's stated edge still emit (INV-03)."""
    doc = "\n".join([
        "Glueckstal Birth Index (synthetic)",
        "",
        _CHILD_INDEX_HEADER,
        _child_index_row("Sennholt, Peter", "Dornbrunn, Maria", "Quellenfeld, Georg",
                         "20 Oct 1875", "Sterbweideenstal", "Film 1"),
        _child_index_row("Sennholt, Peter", "Dornbrunn, Maria", "Quellenfeld, Wilhelm",
                         "7 Mar 1877", "Sterbweideenstal", "Film 1"),
        _child_index_row("Sennholt, Peter", "Dornbrunn, Maria", "Quellenfeld, Ida",
                         "3 Jun 1882", "Sterbweideenstal", "Film 1"),
        _child_index_row("Quellenfeld, Adam", "Quellmoor, Eva", "Dornfeld, Jakob",
                         "28 Dec 1880", "Arzis", "Film 2"),
        _child_index_row("Ahornbeck, Georg", "Silberaue, Katharina", "Ahornbeck, Karl",
                         "15 Oct 1885", "Arzis", "Film 2"),
    ]) + "\n"
    rows = _parse_rows(doc)
    assert rows[0].father == "Sennholt, Peter"
    assert rows[0].father_name() is None
    result = register_candidates(doc, "Georg", "Quellenfeld", _URL)
    assert {pcf.parent_name for pcf in result.parent_child_facts} == {"Maria Dornbrunn"}


# ---------------------------------------------------------------------------
# B. parent labels containing the word "name"
# ---------------------------------------------------------------------------

def test_possessive_parent_labels_parse_instead_of_refusing():
    """"Father's Name" and "Mother's Maiden Name" both contain "name"; the
    generic name branch used to claim them, leaving both parent roles
    unmapped. The parent role word is matched first now."""
    assert _refusal_reason(POSSESSIVE_PARENT_LABELS_DOC) is None
    rows = _parse_rows(POSSESSIVE_PARENT_LABELS_DOC)
    assert len(rows) == 5
    assert rows[0].father == "Sterbweiderich"
    assert rows[0].mother == "Dornbrunn, Maria"
    assert rows[0].father_name() == "Sterbweiderich Quellenfeld"
    assert rows[0].mother_name() == "Maria Dornbrunn"


def test_possessive_parent_labels_emit_both_parent_edges():
    result = register_candidates(
        POSSESSIVE_PARENT_LABELS_DOC, "Georg", "Quellenfeld", _URL
    )
    assert {pcf.parent_name for pcf in result.parent_child_facts} == {
        "Sterbweiderich Quellenfeld", "Maria Dornbrunn",
    }


# ---------------------------------------------------------------------------
# C. two mother columns stated in one header
# ---------------------------------------------------------------------------

def test_two_mother_columns_are_composed_into_one_stated_mother():
    """A header with a maiden-name column and a separate given-name column
    parses (instead of refusing roles-incomplete), and the two cells are
    joined into the canonical SURNAME, Given mother cell. Both halves and
    both roles are stated by the header, so the mother edge is propagation,
    not invention."""
    assert _refusal_reason(TWO_MOTHER_LABELS_DOC) is None
    rows = _parse_rows(TWO_MOTHER_LABELS_DOC)
    assert len(rows) == 5
    assert rows[0].mother == "Dornbrunn, Maria"
    assert rows[0].mother_name() == "Maria Dornbrunn"
    # INV-03: the subject's own PersonFact is still emitted.
    result = register_candidates(TWO_MOTHER_LABELS_DOC, "Georg", "Quellenfeld", _URL)
    assert {pf.raw_name for pf in result.person_facts} == {
        "Georg Quellenfeld", "Sterbweiderich Quellenfeld", "Maria Dornbrunn",
    }
    assert {pcf.parent_name for pcf in result.parent_child_facts} == {
        "Sterbweiderich Quellenfeld", "Maria Dornbrunn",
    }


def test_two_mother_columns_compose_when_written_given_first():
    """The labels, not the column order, orient the two mother halves: a
    header writing the given-name column first still composes SURNAME, Given.
    """
    doc = "\n".join([
        "Arzis Birth Register (synthetic)",
        "",
        _fixture_line([("Last, First", _STD_NAME_W), ("Year", _STD_YEAR_W),
                       ("Place", _STD_PLACE_W), ("Father", 16),
                       ("First Name Mother", 24), ("Maiden Name of Mother", 24)]),
        *[
            _fixture_line([(subject, _STD_NAME_W), (year, _STD_YEAR_W),
                           (place, _STD_PLACE_W), (father, 16),
                           (mother_given, 24), (mother_surname, 24)])
            for subject, year, place, father, mother_surname, mother_given
            in _PARENT_LABEL_ROWS
        ],
    ]) + "\n"
    rows = _parse_rows(doc)
    assert rows[0].mother == "Dornbrunn, Maria"
    assert rows[0].mother_name() == "Maria Dornbrunn"


def test_two_mother_columns_with_an_unorientable_label_keep_the_first_cell():
    """A second mother column whose label states neither a maiden nor a given
    half cannot be joined without guessing which half it is; the row keeps
    the first column's bare cell, so no mother edge is invented (INV-02)."""
    doc = "\n".join([
        "Arzis Birth Register (synthetic)",
        "",
        _fixture_line([("Last, First", _STD_NAME_W), ("Year", _STD_YEAR_W),
                       ("Place", _STD_PLACE_W), ("Father", 16),
                       ("Maiden Name of Mother", 24), ("Mother Extra", 18)]),
        *[
            _fixture_line([(subject, _STD_NAME_W), (year, _STD_YEAR_W),
                           (place, _STD_PLACE_W), (father, 16),
                           (mother_surname, 24), (mother_given, 18)])
            for subject, year, place, father, mother_surname, mother_given
            in _PARENT_LABEL_ROWS
        ],
    ]) + "\n"
    rows = _parse_rows(doc)
    assert rows[0].mother == "Dornbrunn"
    assert rows[0].mother_name() is None


# ---------------------------------------------------------------------------
# D. a header wrapped over two adjacent lines
# ---------------------------------------------------------------------------

def test_two_line_header_is_merged_and_parsed():
    """A header split over two lines used to refuse as no-header. The pair is
    one table's header, so the labels are merged at their own columns."""
    index, header = _find_header(TWO_LINE_HEADER_DOC)
    assert index == 2
    assert header is not None and "Father" in header and "Mother" in header
    assert _refusal_reason(TWO_LINE_HEADER_DOC) is None
    rows = _parse_rows(TWO_LINE_HEADER_DOC)
    assert len(rows) == 5
    assert (rows[0].given, rows[0].birth_year, rows[0].birth_place) == (
        "Georg", "1875", "Sterbweideenstal",
    )
    assert (rows[0].father, rows[0].mother) == ("Peter", "Dornbrunn, Maria")
    assert rows[0].father_name() == "Peter Quellenfeld"
    assert rows[0].mother_name() == "Maria Dornbrunn"


def test_two_line_header_merge_rejects_a_data_row_in_the_pair():
    """The remarks of a real row can mention a parent ("No father -
    Illegitimate"). A data row is never merged into a header: the document
    keeps its no-header refusal."""
    doc = "\n".join([
        "Arzis Birth Register (synthetic)",
        "",
        "Last, First                   Year  Place       Father",
        "Quellenfeld, Georg            1875  Sterbweideenstal Peter           No mother stated",
        "Quellenfeld, Wilhelm          1877  Sterbweideenstal Peter           Dornbrunn, Maria",
        "Dornfeld, Jakob               1880  Arzis       Adam            Quellmoor, Eva",
        "Ahornbeck, Karl               1882  Sterbweideenstal Georg           Silberaue, Katharina",
        "Winteraue, Maria              1885  Arzis       Paul            Ehrenfels, Justine",
    ]) + "\n"
    assert _find_header(doc) == (None, None)
    assert _refusal_reason(doc) == REFUSAL_NO_HEADER


def test_two_line_header_merge_rejects_overlapping_labels():
    """Two labels writing across the same columns are not one table's header;
    the merge returns None rather than inventing a geometry."""
    first = "Last, First    Year  Place   Father"
    second = " " * 30 + "Mother"
    # "Father" at 31 and "Mother" written under it -- overlapping spans.
    assert _merge_header_lines(first, second) is None


def test_two_line_header_merge_rejects_a_thin_pair():
    """A pair adding up to fewer than the header minimum is not accepted; the
    document keeps its no-header refusal instead of moving the refusal code."""
    assert _merge_header_lines("Father", "        Mother") is None


# ---------------------------------------------------------------------------
# Section rules inside one table (the kind-honesty guard the fixes need)
# ---------------------------------------------------------------------------

def test_section_rule_ends_the_leading_section():
    """The document's own "--- marriage ---" rule starts a different record
    family. Only the leading birth section's rows are read; a marriage row's
    date is never stamped onto a birth row."""
    rows = _parse_rows(CHILD_INDEX_SECTIONED_DOC)
    assert len(rows) == len(_CHILD_INDEX_ROWS)
    dates = {row.birth_year for row in rows}
    assert "4 May 1905" not in dates and "9 Sep 1907" not in dates
    assert _refusal_reason(CHILD_INDEX_SECTIONED_DOC) is None


def test_section_rule_naming_the_same_class_does_not_split():
    """A continued same-class list ("--- births (continued) ---") is still the
    leading section: every row is read."""
    assert len(_parse_rows(CHILD_INDEX_CONTINUED_DOC)) == len(_CHILD_INDEX_ROWS)


def test_section_rule_naming_another_event_class_ends_the_section():
    """A "--- deaths ---" rule inside a birth register begins a section whose
    rows are death records; they are not read as births."""
    rows = _parse_rows(BIRTH_THEN_DEATH_SECTION_DOC)
    assert len(rows) == 5
    assert {row.birth_year for row in rows} == {"1875", "1877", "1880", "1882", "1885"}


def test_section_rule_must_carry_a_name_to_be_a_boundary():
    """Bare rules and prose mentioning a rule are not section markers."""
    assert not _is_section_boundary("----------", "birth")
    assert not _is_section_boundary("- - -", "birth")
    assert not _is_section_boundary("Remarks: --- marriage ---", "birth")


# ---------------------------------------------------------------------------
# The survey must report what the runtime decides (no second implementation)
# ---------------------------------------------------------------------------

def test_survey_reports_the_runtime_verdict_for_every_refusal_fixture():
    """The survey's reason code for a fixture is exactly the runtime's: a
    duplicated role/straddle copy in the script drifted from the parser once
    (it kept reporting roles-incomplete for documents the column-0 fallback
    had made parse), and a drifted histogram names the wrong next fix."""
    survey = _load_survey_module()
    for doc in (
        STRADDLES_DOC, ROLES_INCOMPLETE_DOC, NON_NAME_FATHER_YEAR_DOC,
        NON_NAME_FATHER_ABBREV_DOC, AMBIGUOUS_TWO_WORD_FATHER_DOC,
        COMBINED_FATHER_MOTHER_DOC, TOO_FEW_DATA_ROWS_DOC,
        TOO_FEW_HEADER_TOKENS_DOC,
    ):
        expected = "non-name-father-cell" if _parse_rows(doc) and _refusal_reason(doc) is None \
            and doc in (NON_NAME_FATHER_YEAR_DOC, NON_NAME_FATHER_ABBREV_DOC) else (
                _refusal_reason(doc) or "parsed-ok"
            )
        assert survey._classify(doc)[0] == expected


def test_survey_reports_the_fixed_classes_as_parsed_ok():
    """The three fixed column/header classes are no longer in the refusal
    histogram at all -- the before/after count delta the task records."""
    survey = _load_survey_module()
    for doc in (
        CHILD_INDEX_DOC, POSSESSIVE_PARENT_LABELS_DOC,
        TWO_MOTHER_LABELS_DOC, TWO_LINE_HEADER_DOC,
    ):
        assert survey._classify(doc)[0] == survey.PARSED_OK


# ---------------------------------------------------------------------------
# Observability: the two structural decisions log once per document
# ---------------------------------------------------------------------------

def test_two_line_header_merge_is_logged_once_per_document(caplog):
    """A merged header is recorded at DEBUG (title line and label count only,
    never the header text), so a crawl log explains why a document parsed."""
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        register_candidates(TWO_LINE_HEADER_DOC, "Georg", "Quellenfeld", _URL)
    merged = [m for m in caplog.messages if "header merged from two lines" in m]
    assert len(merged) == 1, caplog.messages
    assert "5 labels" in merged[0]


def test_section_boundary_is_logged_once_per_document(caplog):
    """The leading-section decision is recorded at DEBUG with the kind and
    the line counts, so a truncated table is visible in the crawl log."""
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        register_candidates(CHILD_INDEX_SECTIONED_DOC, "Georg", "Quellenfeld", _URL)
    boundaries = [m for m in caplog.messages if "register section boundary" in m]
    assert len(boundaries) == 1, caplog.messages
    assert "birth" in boundaries[0]
    assert "5 of 8 lines" in boundaries[0]


def test_no_merge_or_boundary_log_for_an_ordinary_register(caplog):
    """An ordinary single-line, single-section register logs neither line:
    the decisions are reported only when they were taken."""
    from tests.fixtures.register_refusal_classes import ROLES_INCOMPLETE_DOC as doc
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        register_candidates(doc, "Georg", "Quellenfeld", _URL)
    assert not any("header merged" in m for m in caplog.messages)
    assert not any("section boundary" in m for m in caplog.messages)
