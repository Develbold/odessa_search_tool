"""Register candidate endpoint identity (M050/S03 T01).

A date-less register row's place alone is not a positive identity: the
stable signal is the row's resolved Father/Mother pair. T01 carries that
pair on the emitted ``RelationCandidate`` as an explicit
``identity_suffix`` (plus ``identity_source`` provenance), so the crawl
can fold it into ``get_or_create_person`` exactly like
``PersonFact.identity_suffix`` and never display it. Dated rows keep
their existing birth-data resolution (both fields None here).

All names are from SYNTHETIC_POOL (INV-05).
"""

from __future__ import annotations

from odessa_tool.graph import _canonical_identity_suffix
from odessa_tool.models import RelationCandidate
from odessa_tool.registers import (
    _parent_pair_suffix,
    _parse_rows,
    register_candidates,
)

_URL = "https://example.invalid/identity-candidates.txt"

_HEADER = (
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge"
)

# A birth-kind register with one undated Steinmark row ("Ludwig") sharing
# the subject's parent pair, plus the subject Magdalene and two dated
# siblings. Column geometry is the reviewed REG-FM layout: "Quellenfeld,
# Christiana" needs two spaces before the film column.
_BIRTH_DOC = "\n".join([
    "Neu Arcis Birth Records, 1900-1920 (synthetic)",
    "",
    _HEADER,
    "Steinmark, Lydia              20 Oct 1904 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14",
    "Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14",
    "Steinmark, Pauline            25 Oct 1909 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14",
    "Steinmark, Ludwig                                      Sterbweiderich       Quellenfeld, Christiana  2766533/1 14",
    "Steinmark, Gottlieb                       Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14",
    "Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109",
    "Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8",
    "Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14",
]) + "\n"

# The subject Sterbweiderich Weber appears as the Father cell, so the rows name
# his children. Otto and Amalie are dated; Wilhelm's row states no birth
# data at all and must carry the parent-pair identity.
_CHILD_DOC = "\n".join([
    "Neu Arcis Birth Records, 1900-1920 (synthetic)",
    "",
    _HEADER,
    "Weber, Sterbweiderich             18 Jan 1858 Arzis         Sterbweiderich       Mueller, Christina       2766533/1 14",
    "Weber, Otto                   2 Mar 1854 Arzis         Sterbweiderich       Mueller, Christina       2766533/1 14",
    "Weber, Wilhelm                                         Sterbweiderich       Mueller, Christina       2766533/1 14",
    "Weber, Amalie                14 Nov 1855 Arzis         Sterbweiderich       Mueller, Christina       2766533/1 14",
    "Dornfeld, Jakob              28 Dec 1861 Arzis         Johann Georg    Quellmoor, Eva           2766532/1 109",
    "Achterberg, Jakob             7 May 1835 Arzis         Jakob           Ehrenfels, Justine       2766532/1 8",
]) + "\n"

# A death-kind register: every row's when-blob is death data, so birth_year
# is None by design -- the date-less shape the parent-pair identity serves.
_DEATH_DOC = "\n".join([
    "Neu Arcis Death Records, 1850-1860 (synthetic)",
    "",
    _HEADER,
    "Weber, Sterbweiderich             29 Sep 1853 Arzis         Sterbweiderich       Mueller, Christina      1766533/1 14",
    "Weber, Otto                   2 Mar 1854 Arzis         Sterbweiderich       Mueller, Christina      1766533/1 14",
    "Weber, Amalie                14 Nov 1855 Arzis         Sterbweiderich       Mueller, Christina      1766533/1 14",
    "Dornbrunn, Jakob             28 Dec 1856 Arzis         Adam            Quellmoor, Eva          1766532/1 109",
    "Steinmark, Magdalene         18 Jan 1858 Arzis         Sterbweiderich       Quellenfeld, Christiana 2766533/1 14",
    "Quellenfeld, Christiana      23 Jun 1858 Arzis         Peter                                   2766533/1 14",
]) + "\n"


def _row(doc: str, given: str, surname: str):
    return next(
        r for r in _parse_rows(doc)
        if r.given == given and r.surname == surname
    )


def _candidates(doc: str, given: str, surname: str, pattern: str):
    result = register_candidates(doc, given, surname, _URL)
    return [c for c in result.candidates if c.pattern_name == pattern]


def test_date_less_sibling_identity_is_the_row_parent_pair():
    rows = _candidates(_BIRTH_DOC, "Magdalene", "Steinmark", "register_sibling")
    ludwig = next(c for c in rows if c.raw_name == "Ludwig Steinmark")

    expected = _parent_pair_suffix(_row(_BIRTH_DOC, "Ludwig", "Steinmark"))
    assert expected is not None
    assert ludwig.birth_year is None
    assert ludwig.identity_suffix == expected
    assert ludwig.identity_source == "parent-pair"
    # The suffix is identity machinery, never display: it must not leak
    # into the name any exporter would render.
    assert "register-parents" not in ludwig.raw_name


def test_a_birth_place_without_a_birth_year_still_uses_the_parent_pair():
    # A place alone is not a positive identity even when the row states it:
    # two same-named people can share a birth place, so the date-less row
    # keeps the parent-pair suffix rather than falling back to the place.
    rows = _candidates(_BIRTH_DOC, "Magdalene", "Steinmark", "register_sibling")
    gottlieb = next(c for c in rows if c.raw_name == "Gottlieb Steinmark")
    assert gottlieb.birth_year is None
    assert gottlieb.birth_place == "Neu Arcis"
    assert gottlieb.identity_suffix == _parent_pair_suffix(
        _row(_BIRTH_DOC, "Gottlieb", "Steinmark")
    )
    assert gottlieb.identity_suffix is not None
    assert gottlieb.identity_source == "parent-pair"


def test_dated_sibling_leaves_the_identity_fields_unset():
    rows = _candidates(_BIRTH_DOC, "Magdalene", "Steinmark", "register_sibling")
    dated = {c.raw_name: c for c in rows if c.birth_year is not None}
    assert set(dated) == {"Lydia Steinmark", "Pauline Steinmark"}
    for candidate in dated.values():
        assert candidate.identity_suffix is None
        assert candidate.identity_source is None


def test_date_less_child_identity_is_the_child_rows_parent_pair():
    children = _candidates(_CHILD_DOC, "Sterbweiderich", "Weber", "register_child")
    wilhelm = next(c for c in children if c.raw_name == "Wilhelm Weber")

    expected = _parent_pair_suffix(_row(_CHILD_DOC, "Wilhelm", "Weber"))
    assert expected is not None
    assert wilhelm.birth_year is None
    assert wilhelm.identity_suffix == expected
    assert wilhelm.identity_source == "parent-pair"


def test_dated_child_leaves_the_identity_fields_unset():
    children = _candidates(_CHILD_DOC, "Sterbweiderich", "Weber", "register_child")
    dated = {c.raw_name: c for c in children if c.birth_year is not None}
    assert set(dated) == {"Otto Weber", "Amalie Weber"}
    for candidate in dated.values():
        assert candidate.identity_suffix is None
        assert candidate.identity_source is None


def test_death_kind_sibling_rows_carry_the_parent_pair_identity():
    # A death-kind row never states a birth year, so the parent pair is the
    # only stable endpoint signal it has.
    rows = _candidates(_DEATH_DOC, "Sterbweiderich", "Weber", "register_sibling")
    assert {c.raw_name for c in rows} == {"Otto Weber", "Amalie Weber"}
    for candidate in rows:
        row = _row(_DEATH_DOC, *candidate.raw_name.split(" ", 1))
        assert candidate.birth_year is None
        assert candidate.identity_suffix == _parent_pair_suffix(row)
        assert candidate.identity_source == "parent-pair"


def test_spouse_candidates_leave_the_identity_fields_unset():
    # M046/S01 guard and the S04 spouse endpoint work own the spouse path.
    spouses = _candidates(_CHILD_DOC, "Sterbweiderich", "Weber", "register_spouse")
    assert spouses, "the fixture must still emit a spouse candidate"
    for candidate in spouses:
        assert candidate.identity_suffix is None
        assert candidate.identity_source is None


def test_the_parent_pair_suffix_is_canonical_and_stable():
    candidate = next(
        c for c in _candidates(_BIRTH_DOC, "Magdalene", "Steinmark", "register_sibling")
        if c.raw_name == "Ludwig Steinmark"
    )
    suffix = candidate.identity_suffix
    assert suffix is not None

    canonical = _canonical_identity_suffix(suffix)
    assert canonical == _canonical_identity_suffix(
        _parent_pair_suffix(_row(_BIRTH_DOC, "Ludwig", "Steinmark"))
    )
    # Idempotent: the identity index must key one real person on one form
    # no matter how many times the suffix passes through canonicalization.
    assert _canonical_identity_suffix(canonical) == canonical


def test_identity_source_is_always_a_known_provenance_token():
    all_candidates = [
        *_candidates(_BIRTH_DOC, "Magdalene", "Steinmark", "register_sibling"),
        *_candidates(_CHILD_DOC, "Sterbweiderich", "Weber", "register_child"),
        *_candidates(_DEATH_DOC, "Sterbweiderich", "Weber", "register_child"),
    ]
    assert all(isinstance(c, RelationCandidate) for c in all_candidates)
    allowed = {"birth-data", "parent-pair", "birth-data-conflict"}
    for candidate in all_candidates:
        assert candidate.identity_source in allowed | {None}
        # Provenance only ever accompanies an explicit suffix.
        if candidate.identity_source is not None:
            assert candidate.identity_suffix is not None
