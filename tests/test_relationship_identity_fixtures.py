"""Synthetic regression corpus for the M050 relationship-identity classes.

S01's verdict audit (``scripts/audit_review_verdicts.py``) separates the
reviewed ``incorrect`` labels into stale/unmatched records, already-correct
current facts, warnings and actionable extraction errors.  This module pins
the *actionable* shapes as small, committed synthetic fixtures so later
slices (S02-S04) can reproduce the behaviour without any real personal data
(INV-05).

The fixtures are deliberately shaped, not copied from a live row -- every
name comes from ``scripts/scan_personal_data.py``'s synthetic pool, which the
last test here enforces.  Where the parser did not yet handle a shape (the
month-only date), the test pinned the *then-current* parsed shape; S02 now
owns that fix, so the assertion below pins the corrected shape instead.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from odessa_tool.extraction import extract_relatives
from odessa_tool.normalization import normalize_name
from odessa_tool.registers import _parse_rows, _refusal_reason

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "relationship_identity"

EXPECTED_FIXTURES = frozenset(
    {
        "date_less_register_sibling.txt",
        "same_name_birth_data_register.txt",
        "parent_cell_variant.txt",
        "same_name_spouse_birth_data.txt",
        "month_only_date_register.txt",
        # M050/S02: same-named children of ONE family sheet (family-sheet
        # shape, not a register row); pinned by
        # tests/test_extraction_family_sheet_emission.py and
        # tests/test_crawl_same_name_children.py.
        "same_name_children_sheet.txt",
    }
)


def _load(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def _rows(name: str):
    text = _load(name)
    assert _refusal_reason(text) is None, f"{name} must parse, not be refused"
    return _parse_rows(text)


def _load_personal_data_scanner():
    """Load the INV-05 scanner exactly as tests/test_invariants.py does.

    ``scripts/`` is deliberately not an importable package, so the fixture
    audit is exercised from its repo path rather than a copied rule set.
    """
    scanner_path = Path(__file__).parent.parent / "scripts" / "scan_personal_data.py"
    spec = importlib.util.spec_from_file_location("scan_personal_data", scanner_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Python 3.12 dataclasses resolve cls.__module__ through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_fixture_corpus_is_complete() -> None:
    """Every named fixture exists, is non-empty, and is plain text."""
    found = {p.name for p in FIXTURES_DIR.glob("*.txt")}
    assert EXPECTED_FIXTURES <= found
    for name in sorted(EXPECTED_FIXTURES):
        text = _load(name)
        assert text.strip(), f"{name} must not be empty"
        assert "\x00" not in text, f"{name} must stay plain text"


def test_date_less_register_sibling_has_no_birth_data_and_a_different_parent_pair() -> None:
    """The actionable date-less sibling shape: two same-named children, one
    with no date at all, and each with its own Father+Mother pair."""
    rows = _rows("date_less_register_sibling.txt")
    lydias = [r for r in rows if r.given == "Lydia" and r.surname == "Steinmark"]
    assert len(lydias) == 2

    dated, dateless = sorted(lydias, key=lambda r: r.birth_year is None)
    assert dated.birth_year == "18 Oct 1883"
    assert (dated.father_name(), dated.mother_name()) == (
        "Sterbweiderich Steinmark",
        "Christiana Quellenfeld",
    )
    # The date-less sibling: no date, but its own parent pair -- exactly the
    # row that must not attach to the dated child's default identity.
    assert dateless.birth_year is None
    assert dateless.birth_place == "Neu Arcis"
    assert (dateless.father_name(), dateless.mother_name()) == (
        "Wilhelm Steinmark",
        "Justine Dornfeld",
    )


def test_same_name_birth_data_register_keeps_two_years_and_parent_pairs() -> None:
    """Two same-named register children separated only by birth data."""
    rows = _rows("same_name_birth_data_register.txt")
    lydias = [r for r in rows if r.given == "Lydia" and r.surname == "Steinmark"]
    assert {r.birth_year for r in lydias} == {"18 Oct 1883", "2 Mar 1909"}

    by_year = {r.birth_year: r for r in lydias}
    assert by_year["18 Oct 1883"].mother_name() == "Christiana Quellenfeld"
    assert by_year["2 Mar 1909"].mother_name() == "Justine Dornfeld"
    assert by_year["18 Oct 1883"].father_name() != by_year["2 Mar 1909"].father_name()


def test_parent_cell_variant_preserves_both_spellings() -> None:
    """A register mother cell may spell a given name as a variant.  The
    parser must keep the cell as written so S04 can decide, from exact
    normalized names first and corroboration second, which parent person it
    belongs to -- a silent rewrite to one spelling would erase that evidence.
    """
    rows = _rows("parent_cell_variant.txt")
    mothers = {r.mother_name() for r in rows}
    assert "Christine Dornfeld" in mothers
    assert "Christiana Dornfeld" in mothers
    # Exact normalized forms stay distinct; the variant relation between them
    # is a separate lookup, not a normalisation collapse.
    assert normalize_name("Christine") != normalize_name("Christiana")


def test_same_name_spouse_birth_data_parses_distinct_rows() -> None:
    """A family-sheet spouse row and a child row share a name but state
    different birth years.  Both survive extraction with their own data, so
    the edge-resolution seam (S04) has something to disambiguate on."""
    text = _load("same_name_spouse_birth_data.txt")
    result = extract_relatives(text, "Lydia", "Tannberg", "https://example.invalid/sheet.txt")

    andreas = [f for f in result.person_facts if f.raw_name == "Andreas Steinmark"]
    assert {f.birth_year for f in andreas} == {"5 May 1887", "2 Mar 1922"}
    # The spouse row (the husband of the sheet) and the child row are both
    # present; a name-only merge would collapse them into one fact.
    assert len(andreas) == 2


def test_month_only_date_register_keeps_the_month_out_of_the_place() -> None:
    """A month-only date such as 'Alexander Nov 1883 Sarata' has no day
    number.  The date keeps the month ("Nov 1883") and the place is the
    village only ("Sarata") -- S02's behaviour fix, replacing the earlier
    shape where the month leaked into ``birth_place``.
    """
    rows = _rows("month_only_date_register.txt")
    alexander = next(r for r in rows if r.given == "Alexander")
    assert alexander.birth_year == "Nov 1883"
    assert alexander.birth_place == "Sarata"


def test_fixture_names_come_from_the_committed_synthetic_pool() -> None:
    """INV-05: no row-shaped name in this corpus may sit outside the pool."""
    scanner = _load_personal_data_scanner()
    lexicon = (
        scanner.SYNTHETIC_POOL
        | scanner.SANCTIONED_ALLOWLIST
        | scanner.PLACE_TOKENS
        | scanner._NON_NAME_WORDS
    )
    findings = []
    for path in sorted(FIXTURES_DIR.glob("*.txt")):
        text = path.read_text(encoding="utf-8")
        for occurrence in scanner.extract_row_names(text, source=str(path)):
            if occurrence.name not in lexicon:
                findings.append(occurrence)
    assert not findings, (
        "relationship_identity fixtures contain name(s) outside the committed "
        f"synthetic pool: {findings}"
    )
