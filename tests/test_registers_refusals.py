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
    _parse_rows,
    _refusal_reason,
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
                   "text": ROLES_INCOMPLETE_DOC, "headers": {}}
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
    # classifies as roles-incomplete, the compressed one as
    # non-name-father-cell. A run that read only one format would be
    # missing one code and one URL.
    assert "roles-incomplete" in out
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
