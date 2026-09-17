"""Tests for EXTR-01: husband/wife PersonFacts missing from family-sheet extraction.

Root cause (extraction.py:569): ``fact()`` gates on both ``row.full_name()``
being non-None *and* ``_looks_like_name(name)`` returning True.  When a
``husband:`` or ``wife:`` row in the Koblenz fixed-width table uses only a
single space between the surname and given-name columns (instead of the 2+
spaces the format requires), ``_split_fields`` merges the two name tokens into
a single field.  ``_row_from_fields`` then assigns that merged string as
``row.surname`` and the birth-year field as ``row.given``.  ``full_name()``
concatenates them as ``"<birth-year> <Surname Given>"``, a string that starts
with a digit; ``_looks_like_name`` rejects it at the ``re.search(r"\\d", raw)``
check (extraction.py:807), silently dropping the husband/wife PersonFact while
the grandparent (``father:``/``mother:``) rows -- which are properly
double-space-separated -- are emitted correctly.

The sheet used here is entirely synthetic: all names are drawn from
``SYNTHETIC_POOL`` (scripts/scan_personal_data.py) and carry no real personal
data.
"""

import pytest

from odessa_tool.extraction import ExtractionResult, extract_relatives


# ---------------------------------------------------------------------------
# Synthetic fixture
#
# EXTR01_SHEET: a Koblenz family-group-sheet block where the crawl subject
# (Georg Quellenfeld) appears only as a ``father:`` (grandparent) row.
# The ``husband:`` row intentionally uses only a *single* space between the
# surname and given-name columns, reproducing the EXTR-01 failure mode.
# All other rows use the required 2+-space column separation.
# ---------------------------------------------------------------------------

EXTR01_SHEET = (
    # husband row: single-space between surname and given-name column
    # _split_fields sees ["Quellenfeld Jakob", "1870 Sterbweideenstal"]
    # -> surname="Quellenfeld Jakob", given="1870 Sterbweideenstal"
    # -> full_name()="1870 Sterbweideenstal Quellenfeld Jakob" -> rejected by _looks_like_name
    "husband: Quellenfeld Jakob  1870 Sterbweideenstal\n"
    # wife row: proper double-space separation -> parsed correctly
    "wife:      Dornbrunn        Maria             1872 Arzis\n"
    # grandparent rows (subject is here, properly separated)
    "father:    Quellenfeld      Georg             1845 Sterbweideenstal\n"
    "mother:    Woltdammholz         Anna              1848 Arzis\n"
)


# ---------------------------------------------------------------------------
# Reproduction test (EXTR-01)
# ---------------------------------------------------------------------------

@pytest.mark.xfail(
    strict=True,
    reason="EXTR-01: husband PersonFact silently dropped when husband: row has "
    "single-space column separation; _looks_like_name rejects the digit-prefixed "
    "full_name() at extraction.py:807",
)
def test_extr01_husband_fact_present_when_subject_is_grandparent():
    """Husband PersonFact must be emitted even when the crawl subject is a
    grandparent and the husband row uses single-space column separation."""
    result = extract_relatives(
        EXTR01_SHEET, "Georg", "Quellenfeld", "https://example.invalid/doc.txt"
    )
    husband_names = [pf.raw_name for pf in result.person_facts if "Jakob" in pf.raw_name]
    assert husband_names, (
        "Expected at least one PersonFact containing 'Jakob' (the husband) "
        "but none was emitted.  All person_facts: "
        + repr([pf.raw_name for pf in result.person_facts])
    )


# ---------------------------------------------------------------------------
# Edge-case tests (must pass without xfail)
# ---------------------------------------------------------------------------

def test_extract_relatives_empty_document_returns_empty_result():
    """extract_relatives on empty text returns an ExtractionResult with all
    collections empty and raises no exception."""
    result = extract_relatives("", "Georg", "Quellenfeld", "https://example.invalid/doc.txt")
    assert isinstance(result, ExtractionResult)
    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.relatives == []
    assert result.marriages == []


def test_extract_relatives_whitespace_only_document_returns_empty_result():
    """extract_relatives on whitespace-only text returns an empty ExtractionResult."""
    result = extract_relatives("   \n\n\t\n  ", "Georg", "Quellenfeld", "https://example.invalid/doc.txt")
    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.relatives == []
    assert result.marriages == []
