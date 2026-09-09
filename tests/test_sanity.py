from odessa_tool.models import Person
from odessa_tool.sanity import (
    check_lifespan,
    check_marriage,
    check_parent_child,
    check_siblings,
)


def _person(given="Given", surname="Surname", **kwargs) -> Person:
    return Person(id="P1", primary_given=given, primary_surname=surname, **kwargs)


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


def test_check_marriage_flags_after_death():
    spouse_a = _person(birth_year="1880", death_year="1900")
    spouse_b = _person(birth_year="1880")
    violation = check_marriage(spouse_a, spouse_b, "1910")
    assert violation is not None
    assert "death" in violation.reason


def test_check_marriage_accepts_plausible_marriage():
    spouse_a = _person(birth_year="1880")
    spouse_b = _person(birth_year="1882")
    assert check_marriage(spouse_a, spouse_b, "1905") is None


def test_check_marriage_skips_when_year_unparseable():
    spouse_a = _person(birth_year="1900")
    spouse_b = _person(birth_year="1880")
    assert check_marriage(spouse_a, spouse_b, None) is None
