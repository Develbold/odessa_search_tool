"""Grandparent-couple MarriageFact emission (M091).

A Koblenz family-group-sheet grandparent row states its own marriage remark
("father: <Surname> <Given> ... m. 7 Jan 1910 in Kloestitz"), which is the
grandparent couple's marriage date. Pre-M091 that remark was parsed onto the
row but never surfaced as a MarriageFact, so the marriage year was lost and a
death-before-marriage could not be checked. Emission now mirrors the
husband/wife rows: a ``father:``/``mother:`` pair with a marriage year/place
on either side emits one MarriageFact for the couple.

All names are synthetic (INV-05), drawn from the committed synthetic pool.
"""

from odessa_tool.extraction import extract_relatives

_URL = "https://example.invalid/grandparent-marriage.txt"


def _marriages(document: str, subject_given: str, subject_surname: str):
    return extract_relatives(
        document, subject_given, subject_surname, _URL,
    ).marriages


SHEET = (
    "husband:   Quellenfeld      Jakob             1870 Friedenstal\n"
    "wife:      Dornbrunn        Maria             1872 Arzis\n"
    "children:                  Hans              1895 Arzis\n"
    "father:    Quellenfeld      Georg             1845 Friedenstal          m. 7 Jan 1866 in Friedenstal\n"
    "mother:    Bergholz         Anna              1848 Arzis\n"
)


def test_grandparent_couple_emits_a_marriage_fact():
    marriages = _marriages(SHEET, "Georg", "Quellenfeld")

    assert len(marriages) == 1
    mf = marriages[0]
    assert {mf.spouse_a, mf.spouse_b} == {"Georg Quellenfeld", "Anna Bergholz"}
    assert mf.marriage_year == "7 Jan 1866"
    assert mf.marriage_place == "Friedenstal"
    # Each spouse's own birth data rides along so the crawl can resolve the
    # correct same-named identity (the same reason the husband/wife fact does).
    assert mf.spouse_a_birth_year == "1845"
    assert mf.spouse_b_birth_year == "1848"


def test_grandparent_couple_with_no_marriage_remark_emits_nothing():
    sheet_no_marriage = SHEET.replace(
        "m. 7 Jan 1866 in Friedenstal", "",
    )
    assert _marriages(sheet_no_marriage, "Georg", "Quellenfeld") == []


def test_mother_side_subject_emits_the_same_marriage_fact():
    # Subject is the grandparent mother this time; the same couple fact must
    # still be emitted (the pair is the same either way).
    marriages = _marriages(SHEET, "Anna", "Bergholz")
    assert len(marriages) == 1
    mf = marriages[0]
    assert {mf.spouse_a, mf.spouse_b} == {"Georg Quellenfeld", "Anna Bergholz"}
    assert mf.marriage_year == "7 Jan 1866"
