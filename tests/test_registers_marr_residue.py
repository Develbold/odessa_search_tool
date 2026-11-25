"""MARR source-glued residue: a named, conservative policy per source shape.

``docs/open_tasks.md`` section 53 records seven rows that survived the
manufactured when-column fix because the offending content is written by the
register or its transcriber, not manufactured by the column geometry:

* a groom name cell that itself states a birth date (``<Surname>, <d/m/yy>``),
* a bride name cell carrying a transcriber's age note (``years, 60``),
* a when band whose year lost a digit (``183 <place>``), left as the place.

The policy is deliberately conservative and per shape: a cell that does not
state ``<surname>, <given>`` is withheld (INV-02: never a digit-tainted name),
and a label-declared Year band drops its own incomplete year instead of
leaving it in the place. The two same-family fused/wrapped shapes this slice
also surfaces are handled the same way: a fused ``Age Bride`` header peels
its labelled age out of the name cell, and the trailing film/register/page
runs a wrapped header left in the when band are provenance, never a place.

Every withheld cell or band is attributed to one of the named
``MARR_POLICY_*`` constants, and ``_parse_marr_rows`` logs the per-document
counts once at DEBUG. Fixtures below are synthetic (committed synthetic-name
pool only); the layouts mirror the observed header shapes, no real row text.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool.registers import (
    MARR_POLICY_FUSED_AGE_BAND,
    MARR_POLICY_NAME_CELL_AGE_NOTE,
    MARR_POLICY_NAME_CELL_BIRTH_DATE,
    MARR_POLICY_TRAILING_PAGE_BAND,
    MARR_POLICY_TRUNCATED_YEAR_BAND,
    _marr_band_states_page_provenance,
    _marr_band_states_truncated_year,
    _marr_fused_spouse_cell,
    _marr_name,
    _marr_name_cell_policy,
    _marr_when_field,
    _parse_marr_rows,
    register_candidates,
)

_URL = "https://example.invalid/marr-residue.txt"


def _row(groom: str, dm: str, year_place: str, bride: str, film: str, rest: str) -> str:
    """One fixed-width data row at the observed columns (0/34/41/62/99/110)."""
    return f"{groom:<34}{dm:<7}{year_place:<21}{bride:<37}{film:<11}{rest}"


def _header() -> str:
    return (
        f"{'Groom Last, First':<35}{'D/M':<6}{'Year Place':<21}"
        f"{'Bride':<38}{'Film/Item':<11}Pge Reg Remarks"
    )


# --- the Volhynia shape: a birth date inside the groom name cell -----------
#
# Five rows state the groom's birth date instead of a given name
# ("Kessler, 8/1/98"), and one row's Year band states a truncated year
# ("183 Alt Arcis"). Names/cells are synthetic; the layout is the observed
# one (docs section 53, the residue's first and third shapes).
VOLHYNIA_DOC = "\n".join([
    "Volhynia Marriage Records, 1860-1870 (synthetic)",
    "",
    _header(),
    "",
    _row("Weber, Otto", "7 May", "183 Alt Arcis", "Braun, Anna", "1884098/1", "25  9"),
    _row("Kessler, 8/1/98", "29 Jun", "1869 Neu Arcis", "Vogt, Ida", "1884109/4", "310 124"),
    _row("Fischer, 8/1/98", "30 May", "1866 Alt Arcis", "Klein, Emma", "1884089/1", "674  36"),
    _row("Braun, 8/1/98", "20 Mar", "1869 Neu Arcis", "Kessler, Lydia", "1884109/4", "310  87"),
    _row("Vogt, 8/1/98", "11 Feb", "1866 Alt Arcis", "Fischer, Rosina", "1884089/1", "674  34"),
    _row("Klein, 8/1/98", "2 Jun", "1868 Neu Arcis", "Weber, Ida", "1884089/2", "675  35"),
    _row("Mueller, Georg", "3 Jul", "1867 Alt Arcis", "Vogt, Emma", "1884090/1", "676  12"),
])

# --- the Rohrbach shape: a transcriber's age note in the bride cell --------
ROHRBACH_DOC = "\n".join([
    "Rohrbach Marriage Records, 1870-1880 (synthetic)",
    "",
    _header(),
    "",
    _row("Kessler, Konrad", "16 Jan", "1879 Worms", "years, 60", "1895629/1", "798  4"),
    _row("Weber, Otto", "2 Feb", "1878 Alt Arcis", "Braun, Emma", "1895629/1", "799  5"),
    _row("Kessler, Jakob", "3 Mar", "1877 Alt Arcis", "Klein, Anna", "1895629/1", "800  6"),
    _row("Fischer, Georg", "4 Apr", "1876 Neu Arcis", "Weber, Ida", "1895629/1", "801  7"),
    _row("Braun, Heinrich", "5 May", "1875 Alt Arcis", "Fischer, Emma", "1895629/1", "802  8"),
])

# --- the fused "Age Bride" shape plus the wrapped trailing page band -------
#
# The header fuses the groom's Age column into the bride label and wraps its
# second label line (Marriage / Reg / Pag), so each bride cell arrives as
# "<age> <Surname>, <Given>" and each when band keeps "... <reg> <page>".
EUREKA_DOC = "\n".join([
    "Eureka Marriage Index (synthetic)",
    "",
    "Groom                  Age Bride                          Age  Date of",
    "   Last Name, First           Last Name, First                  Marriage     Reg  Pag",
    "---------------------- --- ----------------------------- ---- ------------   ---  ---",
    "",
    f"{'Weber, Otto':<23}{'25 Klein, Anna':<35}{'23':<5}4 Nov 1919   379  290",
    f"{'Kessler, Jakob':<23}{'22 Braun, Emma':<35}{'20':<5}12 Jan 1909   235  326",
    f"{'Fischer, Georg':<23}{'21 Vogt, Ida':<35}{'20':<5}7 Mar 1909   237  326",
    f"{'Braun, Heinrich':<23}{'24 Klein, Lydia':<35}{'19':<5}6 Jun 1911   210  101",
    f"{'Vogt, Konrad':<23}{'26 Fischer, Rosina':<35}{'22':<5}1 Apr 1913   211  102",
])

# A clean MARR register (no residue shape) for the no-overtrigger pin.
CLEAN_DOC = "\n".join([
    "Alt Arcis Marriage Records, 1930-1942 (synthetic)",
    "",
    _header(),
    "",
    _row("Weber, Otto", "31 May", "1940 Alt Arcis", "Mueller, Anna", "1198694", "74  18"),
    _row("Kessler, Sterbweiderich", "7 Oct", "1937 Alt Arcis", "Braun, Emma", "1198694", "17  60"),
    _row("Schmidt, Jakob", "9 Sep", "1937 Alt Arcis", "Vogt, Ida", "1198694", "14  49"),
    _row("Dornfeld, Konrad", "15 Jun", "1938 Neu Arcis", "Weber, Lydia", "1198694", "20  55"),
    _row("Fischer, Georg", "21 Apr", "1941 Alt Arcis", "Klein, Anna", "1198694", "33  70"),
])


def _has_digit_name(row) -> bool:
    return any(ch.isdigit() for ch in row.groom + row.bride)


# ---------------------------------------------------------------------------
# Shape 1: a birth date written in the groom name cell
# ---------------------------------------------------------------------------


def test_a_birth_date_in_a_name_cell_is_attributed_to_the_birth_date_policy():
    assert _marr_name_cell_policy("Kessler, 8/1/98") == MARR_POLICY_NAME_CELL_BIRTH_DATE
    # A bare birth year is not a given name either.
    assert _marr_name_cell_policy("Kessler, 1898") == MARR_POLICY_NAME_CELL_BIRTH_DATE
    # ... and neither is a dotted/slashed date.
    assert _marr_name_cell_policy("Kessler, 8.1.1898") == MARR_POLICY_NAME_CELL_BIRTH_DATE


def test_a_birth_date_name_cell_yields_no_name_rather_than_a_digit_tainted_one():
    assert _marr_name("Kessler, 8/1/98") is None


def test_the_five_birth_date_rows_are_withheld_and_no_row_carries_a_digit_name():
    rows = _parse_marr_rows(VOLHYNIA_DOC)
    # The five date-in-name rows are withheld rather than exported with a
    # date as the given name; the truncated-year row and the clean control
    # row in the same register still parse.
    assert len(rows) == 2
    assert not any(_has_digit_name(r) for r in rows)
    assert {(r.groom, r.bride) for r in rows} == {
        ("Otto Weber", "Anna Braun"),
        ("Georg Mueller", "Emma Vogt"),
    }


# ---------------------------------------------------------------------------
# Shape 2: a transcriber's age note in the bride cell
# ---------------------------------------------------------------------------


def test_an_age_note_in_a_name_cell_is_attributed_to_the_age_note_policy():
    assert _marr_name_cell_policy("years, 60") == MARR_POLICY_NAME_CELL_AGE_NOTE
    # The documented variant writes the note ahead of the name.
    assert _marr_name_cell_policy("60 years, Weber, Anna") == MARR_POLICY_NAME_CELL_AGE_NOTE
    # An age in the given-name slot of an otherwise ordinary surname.
    assert _marr_name_cell_policy("Weber, 60") == MARR_POLICY_NAME_CELL_AGE_NOTE


def test_an_age_note_name_cell_yields_no_name():
    assert _marr_name("years, 60") is None


def test_the_age_note_row_is_withheld_and_clean_rows_still_parse():
    rows = _parse_marr_rows(ROHRBACH_DOC)
    assert len(rows) == 4
    assert not any(_has_digit_name(r) for r in rows)
    assert {r.bride for r in rows} == {"Emma Braun", "Anna Klein", "Ida Weber", "Emma Fischer"}


# ---------------------------------------------------------------------------
# Shape 3: a truncated year left in the when band
# ---------------------------------------------------------------------------


def test_a_truncated_year_in_a_year_band_is_attributed_and_dropped():
    assert _marr_band_states_truncated_year("183 Alt Arcis", "Year Place") is True
    # The label is the evidence: a band not labelled as a year keeps today's
    # reading, so the policy cannot over-trigger on unlabelled content.
    assert _marr_band_states_truncated_year("183 Alt Arcis", "Remarks") is False
    assert _marr_when_field("183 Alt Arcis", "Year Place") == "Alt Arcis"
    # A four-digit year is the date the row states; it is never dropped.
    assert _marr_when_field("1840 Alt Arcis", "Year Place") == "1840 Alt Arcis"


def test_a_truncated_year_is_not_exported_as_the_marriage_place():
    rows = _parse_marr_rows(VOLHYNIA_DOC)
    row = rows[0]
    assert row.marriage_year is None
    assert row.marriage_place == "Alt Arcis"
    assert not any(ch.isdigit() for ch in row.marriage_place)


# ---------------------------------------------------------------------------
# Same family: a fused Age column and a wrapped trailing page band
# ---------------------------------------------------------------------------


def test_a_fused_age_bride_header_keeps_the_age_out_of_the_names():
    rows = _parse_marr_rows(EUREKA_DOC)
    assert len(rows) == 5
    assert not any(_has_digit_name(r) for r in rows)
    assert [(r.groom, r.bride) for r in rows] == [
        ("Otto Weber", "Anna Klein"),
        ("Jakob Kessler", "Emma Braun"),
        ("Georg Fischer", "Ida Vogt"),
        ("Heinrich Braun", "Lydia Klein"),
        ("Konrad Vogt", "Rosina Fischer"),
    ]
    assert rows[0].marriage_year == "4 Nov 1919"


def test_a_fused_age_peel_is_attributed_to_the_fused_age_band_policy():
    cell, year, place, policy = _marr_fused_spouse_cell("25 Klein, Anna", "Age Bride")
    assert (cell, year, place, policy) == (
        "Klein, Anna", None, None, MARR_POLICY_FUSED_AGE_BAND,
    )


def test_a_clean_spouse_label_peels_no_age_even_when_the_cell_starts_with_digits():
    # The label is the evidence: without an Age column named in it, a digit
    # run is content and is not touched.
    cell, year, place, policy = _marr_fused_spouse_cell("25 Klein, Anna", "Bride Last, First")
    assert (cell, year, place, policy) == ("25 Klein, Anna", None, None, None)


def test_a_wrapped_trailing_page_band_is_not_the_marriage_place():
    for r in _parse_marr_rows(EUREKA_DOC):
        assert r.marriage_place is None
    assert _marr_band_states_page_provenance("4 Nov 1919   379  290") is True
    assert _marr_band_states_page_provenance("1879 Worms") is False
    # A bare four-digit year is the row's date, never page provenance.
    assert _marr_band_states_page_provenance("1883") is False


def test_a_page_only_band_states_no_place():
    assert _marr_band_states_page_provenance("5  305") is True
    assert _marr_when_field("5  305", "Date of") == ""


# ---------------------------------------------------------------------------
# Named-policy attribution and the no-overtrigger pin
# ---------------------------------------------------------------------------


def test_the_withheld_residue_is_attributed_to_named_policies_in_one_debug_line(caplog):
    _parse_marr_rows.cache_clear()
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        _parse_marr_rows(VOLHYNIA_DOC)
    message = "\n".join(record.getMessage() for record in caplog.records)
    assert "marr residue withheld" in message
    assert f"{MARR_POLICY_NAME_CELL_BIRTH_DATE}=5" in message
    assert f"{MARR_POLICY_TRUNCATED_YEAR_BAND}=1" in message

    _parse_marr_rows.cache_clear()
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        _parse_marr_rows(EUREKA_DOC)
    message = "\n".join(record.getMessage() for record in caplog.records)
    assert f"{MARR_POLICY_FUSED_AGE_BAND}=5" in message
    assert f"{MARR_POLICY_TRAILING_PAGE_BAND}=5" in message


def test_a_clean_register_parses_unchanged_and_triggers_no_policy(caplog):
    _parse_marr_rows.cache_clear()
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        rows = _parse_marr_rows(CLEAN_DOC)
    assert len(rows) == 5
    assert all(not _has_digit_name(r) for r in rows)
    assert rows[0].marriage_year == "1940"
    assert rows[0].marriage_place == "Alt Arcis"
    assert not any("marr residue withheld" in r.getMessage() for r in caplog.records)
    assert _marr_name_cell_policy("Weber, Otto") is None
    # Trailing provenance digits in a name cell are still not part of the
    # given name (the existing non-greedy name read), and are not a residue
    # shape -- the given slot holds a real given name.
    assert _marr_name_cell_policy("Weber, Otto 1198694 71 18") is None
    assert _marr_name("Weber, Otto 1198694 71 18") == "Otto Weber"


def test_a_multi_word_given_name_still_reads_as_the_one_supported_shape():
    # The pre-existing conservative reading is unchanged: only the single
    # given token after the surname's comma is the name.
    assert _marr_name("Weber, Anna Maria") == "Anna Weber"


# ---------------------------------------------------------------------------
# The exported facts: no digit-tainted name, no polluted place
# ---------------------------------------------------------------------------


def test_a_withheld_residue_row_exports_no_marriage_for_its_subject():
    result = register_candidates(ROHRBACH_DOC, "Konrad", "Kessler", _URL)
    assert result.marriages == []


def test_a_clean_row_next_to_the_residue_still_exports_its_marriage():
    result = register_candidates(ROHRBACH_DOC, "Otto", "Weber", _URL)
    assert len(result.marriages) == 1
    fact = result.marriages[0]
    assert fact.spouse_a == "Otto Weber"
    assert fact.spouse_b == "Emma Braun"
    assert fact.marriage_place == "Alt Arcis"


@pytest.mark.parametrize(
    ("doc", "given", "surname"),
    [
        (VOLHYNIA_DOC, "Otto", "Weber"),
        (ROHRBACH_DOC, "Otto", "Weber"),
        (EUREKA_DOC, "Otto", "Weber"),
    ],
)
def test_no_exported_marriage_carries_a_digit_name_or_place(doc, given, surname):
    result = register_candidates(doc, given, surname, _URL)
    assert result.marriages, "the clean control row must still export"
    for fact in result.marriages:
        assert not any(
            ch.isdigit() for ch in fact.spouse_a + fact.spouse_b
        ), fact
        place = fact.marriage_place
        if place:
            assert not place.replace(" ", "").isdigit(), fact
