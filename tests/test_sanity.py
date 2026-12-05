from odessa_tool.models import Person
from odessa_tool.sanity import (
    MARRIAGE_AFTER_DEATH,
    MARRIAGE_TOO_YOUNG,
    MAX_FATHER_CHILD_GAP_YEARS,
    MAX_MOTHER_CHILD_GAP_YEARS,
    check_lifespan,
    check_marriage,
    check_parent_child,
    check_parent_child_birth_data,
    check_siblings,
    check_spouse_sex,
    parse_date,
)


def _person(given="Given", surname="Surname", **kwargs) -> Person:
    return Person(id="P1", primary_given=given, primary_surname=surname, **kwargs)


def test_check_parent_child_birth_data_shares_the_same_gap_rule():
    # The register parent-couple guard (M046) checks a child that has only
    # a row's birth year, not a minted Person; it must use exactly the same
    # 12-year minimum as the ordinary edge check.
    parent = _person(birth_year="1878")
    assert check_parent_child_birth_data(parent, "1884") is not None
    assert check_parent_child_birth_data(parent, "1900") is None
    assert check_parent_child_birth_data(parent, None) is None


def test_check_parent_child_birth_data_skips_unparseable_dates():
    # A date the parser cannot read is absence of evidence, not positive
    # contradiction, so the register parent-couple guard must stay silent
    # rather than invent a refusal from a malformed cell (M046/S01).
    parent = _person(birth_year="1878")
    assert check_parent_child_birth_data(parent, "about 1884") is None
    assert check_parent_child_birth_data(_person(birth_year="?"), "1884") is None


def test_check_parent_child_flags_too_small_a_gap():
    parent = _person(birth_year="1851")
    child = _person(birth_year="1861")  # 10y gap, below the 12y minimum
    violation = check_parent_child(parent, child)
    assert violation is not None
    assert "10" in violation.reason


def test_check_parent_child_accepts_plausible_gap():
    parent = _person(birth_year="1851")
    child = _person(birth_year="1885")
    assert check_parent_child(parent, child) is None


def test_check_parent_child_flags_a_gap_no_mother_could_have():
    mother = _person(sex="F", birth_year="1800")
    child = _person(birth_year="1853")  # 53y gap, past the maternal bound
    violation = check_parent_child(mother, child)
    assert violation is not None
    assert "53" in violation.reason
    assert str(MAX_MOTHER_CHILD_GAP_YEARS) in violation.reason


def test_check_parent_child_accepts_a_mother_gap_exactly_at_the_bound():
    mother = _person(sex="F", birth_year="1800")
    child = _person(birth_year="1852")  # exactly at the bound -- still plausible
    assert check_parent_child(mother, child) is None


def test_check_parent_child_accepts_a_father_gap_that_would_fail_for_a_mother():
    father = _person(sex="M", birth_year="1800")
    child = _person(birth_year="1853")
    assert check_parent_child(father, child) is None


def test_check_parent_child_flags_a_gap_past_the_paternal_bound():
    father = _person(sex="M", birth_year="1800")
    child = _person(birth_year="1876")  # 76y gap
    violation = check_parent_child(father, child)
    assert violation is not None
    assert "76" in violation.reason
    assert str(MAX_FATHER_CHILD_GAP_YEARS) in violation.reason


def test_check_parent_child_accepts_a_father_gap_exactly_at_the_bound():
    father = _person(sex="M", birth_year="1800")
    child = _person(birth_year="1875")  # exactly at the bound
    assert check_parent_child(father, child) is None


def test_check_parent_child_uses_the_looser_bound_when_parent_sex_is_unknown():
    parent = _person(birth_year="1800")  # no husband:/wife: row label, so no sex
    child = _person(birth_year="1860")  # impossible for a mother, possible for a father
    assert check_parent_child(parent, child) is None


def test_check_parent_child_flags_an_unknown_sex_parent_past_the_looser_bound():
    parent = _person(birth_year="1800")
    child = _person(birth_year="1876")  # beyond what either sex could manage
    violation = check_parent_child(parent, child)
    assert violation is not None
    assert str(MAX_FATHER_CHILD_GAP_YEARS) in violation.reason


def test_check_parent_child_skips_max_gap_when_a_birth_year_is_missing():
    assert check_parent_child(_person(sex="F", birth_year="1800"), _person()) is None
    assert check_parent_child(_person(sex="F"), _person(birth_year="1900")) is None


def test_check_parent_child_flags_posthumous_birth_too_late():
    parent = _person(birth_year="1820", death_year="1850")
    child = _person(birth_year="1855")  # born 5y after parent died
    violation = check_parent_child(parent, child)
    assert violation is not None
    assert "died" in violation.reason


def test_check_parent_child_allows_birth_within_a_year_of_death():
    parent = _person(birth_year="1820", death_year="1850")
    child = _person(birth_year="1850")
    assert check_parent_child(parent, child) is None


def test_check_parent_child_skips_when_dates_unknown():
    assert check_parent_child(_person(), _person()) is None


def test_check_lifespan_flags_death_before_birth():
    person = _person(birth_year="1900", death_year="1890")
    violation = check_lifespan(person)
    assert violation is not None
    assert "precedes" in violation.reason


def test_check_lifespan_flags_implausibly_long_life():
    person = _person(birth_year="1800", death_year="1950")
    violation = check_lifespan(person)
    assert violation is not None
    assert "exceeds" in violation.reason


def test_check_lifespan_accepts_plausible_span():
    person = _person(birth_year="1850", death_year="1920")
    assert check_lifespan(person) is None


def test_check_lifespan_skips_when_one_date_missing():
    assert check_lifespan(_person(birth_year="1850")) is None


def test_check_siblings_flags_close_full_dates():
    a = _person(birth_year="1 Jan 1900")
    b = _person(birth_year="15 Jan 1900")  # 14 days apart, not twins
    violation = check_siblings(a, b)
    assert violation is not None


def test_check_siblings_allows_same_day_as_twins():
    a = _person(birth_year="1 Jan 1900")
    b = _person(birth_year="1 Jan 1900")
    assert check_siblings(a, b) is None


def test_check_siblings_skips_when_only_year_known():
    a = _person(birth_year="1900")
    b = _person(birth_year="1900")
    assert check_siblings(a, b) is None


def test_check_marriage_flags_too_young():
    spouse_a = _person(birth_year="1900")
    spouse_b = _person(birth_year="1880")
    violation = check_marriage(spouse_a, spouse_b, "1905")  # spouse_a would be 5
    assert violation is not None
    assert "5" in violation.reason
    assert violation.kind == MARRIAGE_TOO_YOUNG


def test_check_marriage_flags_after_death():
    spouse_a = _person(birth_year="1880", death_year="1900")
    spouse_b = _person(birth_year="1880")
    violation = check_marriage(spouse_a, spouse_b, "1910")
    assert violation is not None
    assert "death" in violation.reason
    assert violation.kind == MARRIAGE_AFTER_DEATH


def test_check_marriage_kinds_are_distinct():
    # The provenance-aware keep (M047/S01) keys on the after-death kind
    # alone: a too-young rejection must never be mistaken for it.
    too_young = check_marriage(_person(birth_year="1900"), _person(birth_year="1880"), "1905")
    after_death = check_marriage(
        _person(birth_year="1880", death_year="1900"), _person(birth_year="1880"), "1910",
    )
    assert too_young is not None and after_death is not None
    assert too_young.kind != after_death.kind


def test_check_marriage_accepts_plausible_marriage():
    spouse_a = _person(birth_year="1880")
    spouse_b = _person(birth_year="1882")
    assert check_marriage(spouse_a, spouse_b, "1905") is None


def test_check_marriage_skips_when_year_unparseable():
    spouse_a = _person(birth_year="1900")
    spouse_b = _person(birth_year="1880")
    assert check_marriage(spouse_a, spouse_b, None) is None


def test_untagged_checks_leave_kind_none():
    # Only check_marriage tags its returns; every other check stays
    # kind=None so existing callers and note text are unchanged.
    assert check_lifespan(_person(birth_year="1900", death_year="1890")).kind is None
    assert check_parent_child(
        _person(birth_year="1900"), _person(birth_year="1905"),
    ).kind is None
    assert check_spouse_sex(_person(sex="M"), _person(sex="M")).kind is None


# ----------------------------------------------------------------------
# D050c: the same-sex spouse-edge guard (finding 21 Class 1c)
# ----------------------------------------------------------------------


def test_check_spouse_sex_flags_two_recorded_male_spouses():
    violation = check_spouse_sex(
        _person(given="Otto", surname="Weber", sex="M", birth_year="1890"),
        _person(given="Jakob", surname="Woltdamm", sex="M", birth_year="1892"),
    )
    assert violation is not None
    assert "same recorded sex" in violation.reason
    assert "(M)" in violation.reason


def test_check_spouse_sex_flags_two_recorded_female_spouses():
    violation = check_spouse_sex(
        _person(sex="F"), _person(sex="F"),
    )
    assert violation is not None
    assert "(F)" in violation.reason


def test_check_spouse_sex_keeps_an_unrecorded_sex_the_ordinary_missing_data_case():
    """An unrecorded sex on either side is no evidence of anything: no
    guard, no note (pinned per the task plan)."""
    assert check_spouse_sex(_person(sex="M"), _person()) is None
    assert check_spouse_sex(_person(), _person(sex="F")) is None
    assert check_spouse_sex(_person(), _person()) is None


def test_check_spouse_sex_keeps_two_differently_recorded_sexes():
    assert check_spouse_sex(_person(sex="M"), _person(sex="F")) is None


def test_parse_date_recognizes_german_month_names():
    """German month spellings that don't share an English 3-letter prefix
    (Mai, März/Maerz, Okt, Dez) must resolve to the right month+day."""
    for raw, expected in {
        "5 Mai 1901": (1901, 5, 5),
        "18 März 1830": (1830, 3, 18),
        "18 Maerz 1830": (1830, 3, 18),
        "18 Mär 1830": (1830, 3, 18),
        "18 Okt 1830": (1830, 10, 18),
        "18 Oktober 1830": (1830, 10, 18),
        "18 Dez 1830": (1830, 12, 18),
        "18 Dezember 1830": (1830, 12, 18),
        # English + shared-prefix German still resolve
        "18 Jan 1830": (1830, 1, 18),
        "18 Januar 1830": (1830, 1, 18),
        "Nov 1883": (1883, 11, None),
    }.items():
        d = parse_date(raw)
        assert d is not None, raw
        assert (d.year, d.month, d.day) == expected, raw
