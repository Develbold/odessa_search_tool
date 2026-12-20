"""Unit tests for the couple-summary death remark (M047/S02, T01).

A family-group-sheet child row like::

    children:   Rosine   1 Apr 1886 Wittenberg   m. Johann Morgenbach, d. Dec 1929

states the CHILD's marriage and the *spouse's* death: Rosine married
Johann Morgenbach, and Johann Morgenbach died in Dec 1929. Pre-M047/S02
``_parse_remarks`` read the trailing ``d.`` clause as the child's own
death and ``_row_from_fields`` landed it on the child's row -- the wrong
person (the S02 root cause).

T01 detects that shape and stops the death from landing on the child:
``_row_from_fields`` leaves the child's ``death_year``/``death_place``
empty and carries the couple-summary death on the frozen row instead
(``spouse_remark_name``/``spouse_death_year``/``spouse_death_place``) for
the emission step to attribute (T02).

All names and places here are synthetic (INV-05).
"""

from odessa_tool.extraction import (
    _parse_family_group_sheet_block,
    _row_from_fields,
    _split_couple_summary_death,
    _split_fields,
    extract_relatives,
)
from odessa_tool.models import DeathContext

_COUPLE_REMARK = "m. Johann Morgenbach, d. Dec 1929"
_SHEET_URL = "https://example.invalid/tannenfeld_sheet.txt"


def _child_row(remarks_and_fields: str):
    """Parse a children-list row: given name, birth cell, remarks cell."""
    return _row_from_fields(
        _split_fields(remarks_and_fields),
        has_surname_column=False,
        raw=f"children:   {remarks_and_fields}",
    )


def _labelled_row(fields: str, sex: str):
    return _row_from_fields(
        _split_fields(fields),
        has_surname_column=True,
        raw=fields,
        sex=sex,
    )


# ---------------------------------------------------------------------------
# The helper itself
# ---------------------------------------------------------------------------


def test_split_couple_summary_death_returns_spouse_and_death():
    assert _split_couple_summary_death(_COUPLE_REMARK) == (
        "Johann Morgenbach", "Dec 1929", None, None,
    )


def test_split_couple_summary_death_carries_place():
    assert _split_couple_summary_death("m. Johann Morgenbach, d. Dec 1929 in Wittenberg") == (
        "Johann Morgenbach", "Dec 1929", "Wittenberg", None,
    )


def test_split_couple_summary_death_reads_war_as_context():
    """A war tail ("d. 1917 in WWI") is a context, never a fabricated place."""
    assert _split_couple_summary_death("m. Johann Morgenbach, d. 1917 in WWI") == (
        "Johann Morgenbach",
        "1917",
        None,
        DeathContext(war="World War I", kind="died", year="1917"),
    )


def test_split_couple_summary_death_ignores_marriage_date():
    """A dated ``m.`` clause is a marriage date, never a spouse name."""
    assert _split_couple_summary_death("m. 1 May 1925") is None
    assert _split_couple_summary_death("m. 1 May 1925, d. Dec 1929") is None


def test_split_couple_summary_death_ignores_bare_death():
    """A ``d.`` clause with no preceding ``m. <name>`` is the person's own."""
    assert _split_couple_summary_death("d. 1929") is None
    assert _split_couple_summary_death("m. Johann Morgenbach") is None


def test_split_couple_summary_death_requires_adjacent_death_clause():
    """The death must immediately follow the spouse-name clause."""
    assert _split_couple_summary_death("m. Johann Morgenbach, b. 1900, d. Dec 1929") is None


# ---------------------------------------------------------------------------
# _row_from_fields: the child row
# ---------------------------------------------------------------------------


def test_couple_summary_death_is_moved_off_the_child():
    row = _child_row(f"Rosine   1 Apr 1886 Wittenberg   {_COUPLE_REMARK}")
    assert row is not None
    assert row.death_year is None
    assert row.death_place is None
    assert row.spouse_remark_name == "Johann Morgenbach"
    assert row.spouse_death_year == "Dec 1929"
    assert row.spouse_death_place is None


def test_couple_summary_death_place_is_carried_not_landed_on_child():
    row = _child_row(
        "Rosine   1 Apr 1886 Wittenberg   m. Johann Morgenbach, d. Dec 1929 in Wittenberg"
    )
    assert row is not None
    assert row.death_year is None
    assert row.death_place is None
    assert row.spouse_death_year == "Dec 1929"
    assert row.spouse_death_place == "Wittenberg"


def test_bare_child_death_is_unchanged():
    row = _child_row("Rosine   1 Apr 1886 Wittenberg   d. 1929")
    assert row is not None
    assert row.death_year == "1929"
    assert row.spouse_remark_name is None
    assert row.spouse_death_year is None


def test_marriage_date_child_death_is_not_suppressed():
    """``m. <date>`` is a marriage, so a following ``d. <date>`` stays the
    child's own death -- exactly today's parsing."""
    row = _child_row("Rosine   1 Apr 1886 Wittenberg   m. 1 May 1925, d. Dec 1929")
    assert row is not None
    assert row.marriage_year == "1 May 1925"
    assert row.death_year == "Dec 1929"
    assert row.spouse_remark_name is None


# ---------------------------------------------------------------------------
# _row_from_fields: husband/wife rows keep today's behaviour
# ---------------------------------------------------------------------------


def test_husband_row_parsing_is_unchanged():
    row = _labelled_row(
        "Tannenfeld   Gottlieb   2 Feb 1862 Wittenberg   m. 1 May 1925, d. Dec 1929",
        sex="M",
    )
    assert row is not None
    assert row.marriage_year == "1 May 1925"
    assert row.death_year == "Dec 1929"
    assert row.spouse_remark_name is None
    assert row.spouse_death_year is None


def test_wife_row_parsing_is_unchanged():
    row = _labelled_row(
        "Dornbrunn   Anna Maria   5 Apr 1870 Wittenberg   m. Johann Morgenbach, d. Dec 1929",
        sex="F",
    )
    assert row is not None
    # A labelled row's remarks are still parsed exactly as before, even
    # when a child row would have been treated as a couple summary.
    assert row.death_year == "Dec 1929"
    assert row.spouse_remark_name is None


# ---------------------------------------------------------------------------
# The real sheet parse carries the fields T02 consumes
# ---------------------------------------------------------------------------


def test_family_sheet_block_carries_spouse_death_on_the_child_row():
    sheet = _parse_family_group_sheet_block([
        "husband:   Tannenfeld      Gottlieb          2 Feb 1862 Wittenberg",
        "wife:      Dornbrunn       Anna Maria        5 Apr 1870 Wittenberg",
        f"children:                  Rosine            1 Apr 1886 Wittenberg   {_COUPLE_REMARK}",
    ])
    assert sheet is not None
    assert len(sheet.children) == 1
    child = sheet.children[0]
    assert child.given == "Rosine"
    assert child.death_year is None
    assert child.spouse_remark_name == "Johann Morgenbach"
    assert child.spouse_death_year == "Dec 1929"
    # The husband/wife rows on the same sheet are untouched.
    assert sheet.husbands[0].death_year is None
    assert sheet.husbands[0].spouse_remark_name is None
    assert sheet.wives[0].spouse_remark_name is None


# ---------------------------------------------------------------------------
# T02: resolve the named spouse and attribute the death to that person
# ---------------------------------------------------------------------------

# A compiled multi-couple sheet (INV-05 synthetic names): the first couple's
# child Rosine carries the couple-summary remark; the second couple is that
# same daughter's own marriage, with her husband Johann Morgenbach as a
# husband row -- the one person the remark names.
_MULTI_COUPLE_SHEET = (
    "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
    "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
    "children:                 Rosine       1 Apr 1886 Wittenberg   m. Johann Morgenbach, d. Dec 1929\n"
    "husband:   Morgenbach     Johann       10 Jan 1884 Wittenberg\n"
    "wife:      Tannenfeld     Rosine       1 Apr 1886 Wittenberg\n"
)


def _facts(text: str, given: str = "Gottlieb", surname: str = "Tannenfeld"):
    return extract_relatives(text, given, surname, _SHEET_URL).person_facts


def _named(facts, name: str):
    return [pf for pf in facts if pf.raw_name == name]


def test_unambiguous_spouse_remark_attributes_the_death_to_the_spouse():
    facts = _facts(_MULTI_COUPLE_SHEET)

    spouses = _named(facts, "Johann Morgenbach")
    assert len(spouses) == 1
    assert spouses[0].death_year == "Dec 1929"
    assert spouses[0].death_place is None

    # Both Rosine facts (the couple-summary child row and her own wife row)
    # stay death-free: the remark never lands on the child.
    children = _named(facts, "Rosine Tannenfeld")
    assert children
    assert all(pf.death_year is None and pf.death_place is None for pf in children)


def test_spouse_death_place_is_attributed_with_the_year():
    text = _MULTI_COUPLE_SHEET.replace(
        "m. Johann Morgenbach, d. Dec 1929",
        "m. Johann Morgenbach, d. Dec 1929 in Wittenberg",
    )
    spouses = _named(_facts(text), "Johann Morgenbach")
    assert spouses and spouses[0].death_year == "Dec 1929"
    assert spouses[0].death_place == "Wittenberg"


def test_spouse_war_death_is_attributed_as_context_not_place():
    """A couple-summary war death lands on the spouse as DATE + context,
    never as a fabricated ``2 PLAC WWI``, and never on the child."""
    text = _MULTI_COUPLE_SHEET.replace(
        "m. Johann Morgenbach, d. Dec 1929",
        "m. Johann Morgenbach, d. 1917 in WWI",
    )
    spouses = _named(_facts(text), "Johann Morgenbach")
    assert spouses and spouses[0].death_year == "1917"
    assert spouses[0].death_place is None
    assert spouses[0].death_context is not None
    assert spouses[0].death_context.war == "World War I"
    assert spouses[0].death_context.kind == "died"
    assert spouses[0].death_context.year == "1917"

    # The child stays death-free: no dated death, no war context.
    children = _named(_facts(text), "Rosine Tannenfeld")
    assert children
    assert all(
        pf.death_year is None and pf.death_place is None and pf.death_context is None
        for pf in children
    )


def test_spouse_row_that_states_its_own_death_keeps_it():
    text = _MULTI_COUPLE_SHEET.replace(
        "Morgenbach     Johann       10 Jan 1884 Wittenberg\n",
        "Morgenbach     Johann       10 Jan 1884 Wittenberg   d. 1960\n",
    )
    spouses = _named(_facts(text), "Johann Morgenbach")
    assert spouses and spouses[0].death_year == "1960"


def test_ambiguous_zero_match_withholds_the_death():
    """The remark names someone this sheet never lists as a spouse: no
    target, so the death is withheld from everyone (INV-03)."""
    text = (
        "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
        "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
        "children:                 Rosine       1 Apr 1886 Wittenberg   m. Johann Morgenbach, d. Dec 1929\n"
    )
    facts = _facts(text)
    assert all(pf.death_year != "Dec 1929" for pf in facts)
    assert all(pf.death_year is None for pf in _named(facts, "Rosine Tannenfeld"))


def test_ambiguous_two_plus_matches_withhold_the_death():
    """Two husband rows share the remark's name: no deterministic target,
    so nobody gets the death (INV-03)."""
    text = (
        "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
        "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
        "children:                 Rosine       1 Apr 1886 Wittenberg   m. Johann Morgenbach, d. Dec 1929\n"
        "husband:   Morgenbach     Johann       10 Jan 1884 Wittenberg\n"
        "wife:      Tannenfeld     Rosine       1 Apr 1886 Wittenberg\n"
        "husband:   Morgenbach     Johann       3 Mar 1888 Wittenberg\n"
        "wife:      Dornbrunn      Katharina    7 Jul 1890 Wittenberg\n"
    )
    facts = _facts(text)
    assert all(pf.death_year != "Dec 1929" for pf in facts)
    assert all(
        pf.death_year is None for pf in _named(facts, "Johann Morgenbach")
    ), _named(facts, "Johann Morgenbach")


def test_two_child_rows_with_conflicting_deaths_withhold_it():
    """Both children name the same spouse but state different deaths: no
    deterministic winner, so the death is withheld (INV-03)."""
    text = (
        "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
        "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
        "children:                 Rosine       1 Apr 1886 Wittenberg   m. Johann Morgenbach, d. Dec 1929\n"
        "children:                 Emil         2 May 1888 Wittenberg   m. Johann Morgenbach, d. Mar 1931\n"
        "husband:   Morgenbach     Johann       10 Jan 1884 Wittenberg\n"
        "wife:      Tannenfeld     Rosine       1 Apr 1886 Wittenberg\n"
    )
    facts = _facts(text)
    assert all(pf.death_year not in ("Dec 1929", "Mar 1931") for pf in facts)
    assert all(pf.death_year is None for pf in _named(facts, "Johann Morgenbach"))


def test_single_word_spouse_name_is_withheld():
    """A remark name with no surname cannot be identity-matched against a
    full spouse row -- the death is withheld, never guessed."""
    text = (
        "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
        "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
        "children:                 Rosine       1 Apr 1886 Wittenberg   m. Johann, d. Dec 1929\n"
        "husband:   Morgenbach     Johann       10 Jan 1884 Wittenberg\n"
    )
    assert all(pf.death_year != "Dec 1929" for pf in _facts(text))


def test_placeholder_spouse_row_is_not_a_match_target():
    """A spouse row with a placeholder name cell names no identity, so it
    cannot receive the remark's death even when the remark repeats the
    placeholder-shaped name (INV-03: withhold, never guess)."""
    text = (
        "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
        "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
        "children:                 Rosine       1 Apr 1886 Wittenberg   m. ? Tannenfeld, d. Dec 1929\n"
        "husband:   Tannenfeld     ?            1884 Wittenberg\n"
    )
    facts = _facts(text)
    assert all(pf.death_year != "Dec 1929" for pf in facts)


def test_variant_spelling_resolves_to_the_one_spouse_row():
    """INV-02: the curated variant table links the remark's spelling to the
    spouse row's -- no edit distance involved (Tannberg/Tannenberg,
    Johannes/Johann are both listed groups)."""
    text = _MULTI_COUPLE_SHEET.replace(
        "m. Johann Morgenbach, d. Dec 1929",
        "m. Johannes Tannberg, d. Dec 1929",
    ).replace(
        "Morgenbach     Johann       10 Jan 1884 Wittenberg\n",
        "Tannenberg     Johann       10 Jan 1884 Wittenberg\n",
    )
    spouses = _named(_facts(text), "Johann Tannenberg")
    assert spouses and spouses[0].death_year == "Dec 1929"
    assert all(pf.death_year is None for pf in _named(_facts(text), "Rosine Tannenfeld"))


def test_is_wife_branch_attributes_the_remark_death_to_her_husband():
    """Attribution lives at the single fact() emission point, so the same
    override applies when the subject is the wife of the couple the remark
    names (is_wife branch emits her husband as a spouse candidate)."""
    result = extract_relatives(_MULTI_COUPLE_SHEET, "Rosine", "Tannenfeld", _SHEET_URL)
    subject = [pf for pf in result.person_facts if pf.is_subject]
    assert len(subject) == 1 and subject[0].raw_name == "Rosine Tannenfeld"
    assert subject[0].death_year is None

    spouses = _named(result.person_facts, "Johann Morgenbach")
    assert spouses and spouses[0].death_year == "Dec 1929"
    assert [c.raw_name for c in result.relatives if c.role == "subject-is-spouse"] == [
        "Johann Morgenbach"
    ]


def test_couple_summary_adds_no_spouse_relation_for_the_child():
    """The remark attributes a death; it must not mint a spouse edge from
    the child (the child's spouse row is in another couple of the sheet)."""
    result = extract_relatives(_MULTI_COUPLE_SHEET, "Gottlieb", "Tannenfeld", _SHEET_URL)
    subject_spouses = [c.raw_name for c in result.relatives if c.role == "subject-is-spouse"]
    assert subject_spouses == ["Anna Maria Dornbrunn"]
    assert "Johann Morgenbach" not in subject_spouses
    assert "Rosine Tannenfeld" not in subject_spouses


def test_death_evidence_cites_the_child_row_that_states_it():
    """R015: the attributed death cites the row that STATES it -- the child's
    couple-summary remark -- not the spouse row that merely receives it."""
    spouses = _named(_facts(_MULTI_COUPLE_SHEET), "Johann Morgenbach")
    assert spouses
    evidence = spouses[0].evidence.get("death_year", "")
    assert "m. Johann Morgenbach, d. Dec 1929" in evidence
    # The spouse row itself states no death, so no place evidence either.
    assert "death_place" not in spouses[0].evidence


def test_bare_child_death_is_unchanged_at_extraction_level():
    text = (
        "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
        "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
        "children:                 Rosine       1 Apr 1886 Wittenberg   d. 1929\n"
    )
    children = _named(_facts(text), "Rosine Tannenfeld")
    assert len(children) == 1
    assert children[0].death_year == "1929"
    assert children[0].evidence.get("death_year", "").startswith("children:")


def test_husband_and_wife_rows_are_unchanged_at_extraction_level():
    text = (
        "husband:   Morgenbach     Johann       10 Jan 1884 Wittenberg   m. 1 May 1925, d. 1960 in Berlin\n"
        "wife:      Tannenfeld     Rosine       1 Apr 1886 Wittenberg   d. 1975 in Berlin\n"
    )
    facts = _named(_facts(text, "Rosine", "Tannenfeld"), "Johann Morgenbach")
    assert facts and facts[0].death_year == "1960"
    assert facts[0].death_place == "Berlin"
    wife = [pf for pf in _facts(text, "Rosine", "Tannenfeld") if pf.is_subject]
    assert wife and wife[0].death_year == "1975"
    # The couple's own marriage remark is untouched (a MarriageFact, not a
    # PersonFact field).
    result = extract_relatives(text, "Rosine", "Tannenfeld", _SHEET_URL)
    assert [m.marriage_year for m in result.marriages] == ["1 May 1925"]
