"""Positive subject matching for register sibling sources (M050/S03 T02).

The sibling derivation does not attach a register row to the subject; it
attaches the subject to the row's WHOLE Father/Mother pair, so every
co-child of that pair becomes a sibling. ``_consistent_with_subject_birth``
(reused by the subject's own facts and by the spouse ambiguity guard) only
asks "does this row contradict the subject?", and a date-less birth-kind row
that repeats the subject's birth place passes that test while belonging to a
different family -- the cross-family sibling edge this task closes.

``_positive_sibling_subject_match`` asks the stronger question for sibling
SOURCE selection: a row must positively agree with the subject's dated birth
data, so a place alone is no longer enough. A row stating no birth data at
all (every death-kind row, by design) and a subject stating none keep the
old absence-of-contradiction answer, so death registers still derive their
siblings.

All names come from SYNTHETIC_POOL (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool.registers import (
    REFUSAL_NO_SIBLING_SOURCE,
    _parent_pair_suffix,
    _parse_rows,
    register_candidates,
)

_URL = "https://example.invalid/sibling-subject-match.txt"

_HEADER = (
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge"
)

# A birth-kind register where the subject Magdalene Steinmark has a dated row
# in family 1 (Sterbweiderich + Christiana Quellenfeld) and a SECOND Magdalene row
# in family 2 (Wilhelm + Justine Dornfeld) that states a birth place but no
# birth year. Family 1's co-child is Lydia, family 2's is Gottlieb.
_DATE_LESS_DIFFERENT_FAMILY_DOC = "\n".join([
    "Neu Arcis Birth Records, 1900-1920 (synthetic)",
    "",
    _HEADER,
    "Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14",
    "Steinmark, Magdalene                          Neu Arcis     Wilhelm         Dornfeld, Justine        2766533/1 15",
    "Steinmark, Lydia              20 Oct 1904 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 16",
    "Steinmark, Gottlieb                           Neu Arcis     Wilhelm         Dornfeld, Justine        2766533/1 17",
    "Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8",
    "Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109",
]) + "\n"

# The same two-family shape, but the date-less family-2 row states a birth
# place that positively disagrees with the subject's.
_DATE_LESS_DIFFERENT_PLACE_DOC = "\n".join([
    "Neu Arcis Birth Records, 1900-1920 (synthetic)",
    "",
    _HEADER,
    "Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14",
    "Steinmark, Magdalene                          Alt Arcis     Wilhelm         Dornfeld, Justine        2766533/1 15",
    "Steinmark, Lydia              20 Oct 1904 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 16",
    "Steinmark, Gottlieb                           Alt Arcis     Wilhelm         Dornfeld, Justine        2766533/1 17",
    "Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8",
    "Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109",
]) + "\n"

# A death-kind register: every row's when-blob is death data, so no row states
# any birth data at all -- the shape that must keep deriving siblings.
_DEATH_DOC = "\n".join([
    "Neu Arcis Death Records, 1850-1860 (synthetic)",
    "",
    _HEADER,
    "Steinmark, Magdalene          29 Sep 1853 Arzis         Sterbweiderich       Quellenfeld, Christiana  1766533/1 14",
    "Steinmark, Lydia               2 Mar 1854 Arzis         Sterbweiderich       Quellenfeld, Christiana  1766533/1 15",
    "Steinmark, Gottlieb           14 Nov 1855 Arzis         Wilhelm         Dornfeld, Justine        1766533/1 16",
    "Dornbrunn, Jakob              28 Dec 1856 Arzis         Adam            Quellmoor, Eva           1766532/1 109",
    "Weber, Sterbweiderich              18 Jan 1858 Arzis         Sterbweiderich       Mueller, Christina       2766533/1 14",
    "Quellenfeld, Christiana       23 Jun 1858 Arzis         Peter                                    2766533/1 14",
]) + "\n"

# The only same-named row is date-less and states a birth place, so a dated
# subject matches nothing: the derivation must be withheld and logged.
_NO_POSITIVE_SOURCE_DOC = "\n".join([
    "Neu Arcis Birth Records, 1900-1920 (synthetic)",
    "",
    _HEADER,
    "Steinmark, Magdalene                          Neu Arcis     Wilhelm         Dornfeld, Justine        2766533/1 15",
    "Steinmark, Gottlieb                           Neu Arcis     Wilhelm         Dornfeld, Justine        2766533/1 17",
    "Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8",
    "Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109",
    "Weber, Sterbweiderich              18 Jan 1858 Arzis         Sterbweiderich       Mueller, Christina       2766533/1 14",
]) + "\n"

# All rows are dated and state no birth place -- the boundary for a
# place-only subject, whose only positive signal is place.
_DATED_NO_PLACE_DOC = "\n".join([
    "Neu Arcis Birth Records, 1900-1920 (synthetic)",
    "",
    _HEADER,
    "Steinmark, Magdalene          18 Jan 1908               Sterbweiderich       Quellenfeld, Christiana  2766533/1 14",
    "Steinmark, Lydia              20 Oct 1904               Sterbweiderich       Quellenfeld, Christiana  2766533/1 16",
    "Steinmark, Gottlieb           14 Nov 1905               Sterbweiderich       Quellenfeld, Christiana  2766533/1 17",
    "Achterberg, Jakob              7 May 1835               Jakob           Ehrenfels, Justine       2766532/1 8",
    "Dornfeld, Jakob               28 Dec 1861               Johann Georg    Quellmoor, Eva           2766532/1 109",
]) + "\n"


def _siblings(doc: str, given: str, surname: str, **subject_birth):
    result = register_candidates(doc, given, surname, _URL, **subject_birth)
    return [c for c in result.candidates if c.pattern_name == "register_sibling"]


def _row(doc: str, given: str, surname: str, birth_year=None):
    return next(
        r for r in _parse_rows(doc)
        if r.given == given and r.surname == surname and r.birth_year == birth_year
    )


def test_a_date_less_row_with_a_stated_place_is_not_a_sibling_source():
    # Pre-fix, ``_consistent_with_subject_birth`` accepted the date-less
    # family-2 row on its matching birth place alone, so the name covered TWO
    # parent pairs and the M042/S03 ambiguity guard withheld everything. With
    # the positive match the date-less row is not the subject's own row, one
    # pair remains, and the subject's real sibling survives.
    siblings = _siblings(
        _DATE_LESS_DIFFERENT_FAMILY_DOC, "Magdalene", "Steinmark",
        subject_birth_year="18 Jan 1908", subject_birth_place="Neu Arcis",
    )
    assert [c.raw_name for c in siblings] == ["Lydia Steinmark"]
    # The other family's co-child is never reached: the date-less row did not
    # hand over its parent pair.
    assert "Gottlieb Steinmark" not in {c.raw_name for c in siblings}
    # A dated sibling row carries its own birth data and leaves the explicit
    # endpoint identity to the birth-data path.
    assert siblings[0].birth_year == "20 Oct 1904"
    assert siblings[0].identity_suffix is None
    assert siblings[0].identity_source is None


def test_a_date_less_row_whose_place_disagrees_is_not_a_sibling_source():
    siblings = _siblings(
        _DATE_LESS_DIFFERENT_PLACE_DOC, "Magdalene", "Steinmark",
        subject_birth_year="18 Jan 1908", subject_birth_place="Neu Arcis",
    )
    assert [c.raw_name for c in siblings] == ["Lydia Steinmark"]
    assert "Gottlieb Steinmark" not in {c.raw_name for c in siblings}
    assert siblings[0].identity_suffix is None


def test_a_death_kind_row_with_no_birth_data_is_still_a_sibling_source():
    # Absence of birth data is not a contradiction: every death-kind row is
    # this shape by design, and excluding them would delete the sibling
    # derivation for every death register.
    siblings = _siblings(
        _DEATH_DOC, "Magdalene", "Steinmark",
        subject_birth_year="1853", subject_birth_place="Arzis",
    )
    assert [c.raw_name for c in siblings] == ["Lydia Steinmark"]
    # A death-kind sibling row states no birth year, so it carries the T01
    # parent-pair endpoint identity instead of the birth-data path.
    expected = _parent_pair_suffix(
        _row(_DEATH_DOC, "Lydia", "Steinmark", birth_year=None)
    )
    assert expected is not None
    assert siblings[0].birth_year is None
    assert siblings[0].identity_suffix == expected
    assert siblings[0].identity_source == "parent-pair"


def test_a_dated_matching_row_is_still_a_sibling_source():
    # Date-less family-2 row excluded, dated family-1 rows untouched: the
    # dated subject row (the source) and the dated sibling both survive.
    siblings = _siblings(
        _DATE_LESS_DIFFERENT_FAMILY_DOC, "Magdalene", "Steinmark",
        subject_birth_year="1908",
    )
    assert [c.raw_name for c in siblings] == ["Lydia Steinmark"]
    assert siblings[0].birth_year is not None
    assert siblings[0].identity_suffix is None


def test_no_positive_source_row_withholds_the_derivation_and_logs_the_reason(caplog):
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        siblings = _siblings(
            _NO_POSITIVE_SOURCE_DOC, "Magdalene", "Steinmark",
            subject_birth_year="18 Jan 1908", subject_birth_place="Neu Arcis",
        )
    assert siblings == [], "no parent pair can be attributed to the subject"
    withheld = [
        rec for rec in caplog.records
        if REFUSAL_NO_SIBLING_SOURCE in rec.getMessage()
    ]
    assert withheld, "the withheld sibling derivation must be logged"
    assert _URL in withheld[0].getMessage()
    assert withheld[0].levelno == logging.DEBUG


def test_a_place_only_subject_requires_an_equal_place():
    # A matching place is a positive match, so the dated source row's family
    # still derives its sibling.
    siblings = _siblings(
        _DATE_LESS_DIFFERENT_PLACE_DOC, "Magdalene", "Steinmark",
        subject_birth_place="Neu Arcis",
    )
    assert [c.raw_name for c in siblings] == ["Lydia Steinmark"]

    # A contradicting place matches nothing (the pre-T02 shape already).
    assert _siblings(
        _DATE_LESS_DIFFERENT_PLACE_DOC, "Magdalene", "Steinmark",
        subject_birth_place="Quellenfeld",
    ) == []

    # The stricter half of the place-only rule: a row that states no place at
    # all offers no positive place agreement, so it is not a source.
    assert _siblings(
        _DATED_NO_PLACE_DOC, "Magdalene", "Steinmark",
        subject_birth_place="Neu Arcis",
    ) == []


def test_a_subject_with_no_birth_data_keeps_todays_derivation():
    # Every direct call site (and the parent-cell-only subject) threads no
    # birth data; nothing can be matched positively, so the all-matching
    # derivation holds. The exact document that withholds for a dated
    # subject still derives family 2's co-child here.
    siblings = _siblings(_NO_POSITIVE_SOURCE_DOC, "Magdalene", "Steinmark")
    assert [c.raw_name for c in siblings] == ["Gottlieb Steinmark"]
    assert siblings[0].identity_suffix == _parent_pair_suffix(
        _row(_NO_POSITIVE_SOURCE_DOC, "Gottlieb", "Steinmark", birth_year=None)
    )
    assert siblings[0].identity_source == "parent-pair"
