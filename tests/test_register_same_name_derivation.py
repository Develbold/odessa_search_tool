"""M037/S01's layer-local regression battery: the register sibling and
spouse derivations are scoped to the subject's own identity.

The fix under test lives at the ``registers.register_candidates`` boundary.
Two same-named people in one given-name variant group both land in the
``matching`` list, so the pre-fix derivations carried BOTH parent pairs into
the sibling derivation and both couples into the spouse derivation, linking
the subject to the other person's siblings and spouse (the cross-family
link). The scoping uses the subject's already-resolved birth data (threaded
by crawl -> extraction -> registers) and, for a Father/Mother cell that
states no birth data, withholds the spouse edge rather than guessing
(INV-02: a withheld edge, never a wrong one; INV-03 keeps the person).

The crawl-level end-to-end cross-link regression is S02's scope; this file is
the extraction-layer proof, so it calls ``register_candidates`` directly.

Fixtures reuse the exact fixed-width column geometry of
``tests/test_registers.py``'s ``_DOC`` (same header literal, same cell start
columns) and carry only SYNTHETIC_POOL names (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool.registers import register_candidates

_URL = "https://example.invalid/reg-same-name-derivation.txt"

# Verbatim from tests/test_registers.py::_DOC. Column starts, in order:
# 0 (Last, First), 30 (Date), 37 (Year), 42 (Place), 56 (Father),
# 72 (Mother), 97 (Film/It + Pge). The fixed-width parser's whole point is
# that these positions matter, so the rows below are formatted to them.
_HEADER = (
    "Last, First                   Date   Year Place         "
    "Father          Mother                   Film/It   Pge"
)
_COLUMNS = ((0, 30), (30, 7), (37, 5), (42, 14), (56, 16), (72, 25), (97, 12))


def _row(name, day_month, year, place, father, mother, film_page="2766533/1 14"):
    """One REG-FM data row, left-aligned to the header's own column starts."""
    cells = (name, day_month, year, place, father, mother, film_page)
    out = ""
    for (start, width), cell in zip(_COLUMNS, cells):
        assert len(out) == start, (out, start)
        out += cell.ljust(width)
    return out.rstrip()


def _doc(*rows):
    """A parseable REG-FM birth register over the given data rows."""
    return (
        "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n\n"
        + _HEADER + "\n" + "\n".join(rows) + "\n"
    )


def _sibling_candidates(result):
    return [c for c in result.candidates if c.pattern_name == "register_sibling"]


def _spouse_candidates(result):
    return [c for c in result.candidates if c.pattern_name == "register_spouse"]


def _child_candidates(result):
    return [c for c in result.candidates if c.pattern_name == "register_child"]


_FILLER = _row(
    "Achterberg, Jakob", "7 May", "1835", "Neu Arcis",
    "Jakob", "Ehrenfels, Justine", "2766532/1 8",
)

# Two "Anna Weber" rows -- one given-name variant group, two different
# Father/Mother couples -- plus each couple's co-child and a non-Weber filler
# row (the five-data-row minimum is met by the first five rows).
_TWO_PEOPLE_ROWS = (
    _row("Weber, Anna", "20 Oct", "1892", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 14"),
    _row("Weber, Anna", "18 Jan", "1906", "Neu Arcis", "Peter", "Kessler, Eva", "2766533/1 15"),
    _row("Weber, Pauline", "5 Apr", "1895", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 16"),
    _row("Weber, Emma", "9 Sep", "1909", "Neu Arcis", "Peter", "Kessler, Eva", "2766533/1 17"),
    _FILLER,
)
_TWO_PEOPLE_DOC = _doc(*_TWO_PEOPLE_ROWS)

# The same two people, each ALSO appearing as a Mother cell in a different
# child row, so the spouse map holds one couple per same-named identity.
_TWO_PEOPLE_PARENT_ROWS = (
    _TWO_PEOPLE_ROWS[0],
    _TWO_PEOPLE_ROWS[1],
    _TWO_PEOPLE_ROWS[2],
    _TWO_PEOPLE_ROWS[3],
    _row("Weber, Otto", "12 Mar", "1920", "Neu Arcis", "Georg", "Weber, Anna", "2766533/2 20"),
    _row("Weber, Ida", "3 Jun", "1922", "Neu Arcis", "Wilhelm", "Weber, Anna", "2766533/2 21"),
    _FILLER,
)
_TWO_PEOPLE_PARENT_DOC = _doc(*_TWO_PEOPLE_PARENT_ROWS)


def test_sibling_derivation_is_scoped_to_the_subjects_own_parent_pair():
    # The 1892 Anna's row names Johann + Mueller, Maria, so her only full
    # sibling is the 1895 co-child Pauline -- never Emma, the co-child of the
    # 1906 Anna's different couple (the cross-family link this slice removes).
    r_1892 = register_candidates(
        _TWO_PEOPLE_DOC, "Anna", "Weber", _URL, subject_birth_year="1892",
    )
    assert sorted(c.raw_name for c in _sibling_candidates(r_1892)) == ["Pauline Weber"]

    # The symmetric direction: the 1906 Anna derives only her own co-child.
    r_1906 = register_candidates(
        _TWO_PEOPLE_DOC, "Anna", "Weber", _URL, subject_birth_year="1906",
    )
    assert sorted(c.raw_name for c in _sibling_candidates(r_1906)) == ["Emma Weber"]

    # Negative boundary: a subject birth place that positively contradicts
    # every row's stated place excludes them all -- withhold, never guess.
    r_place = register_candidates(
        _TWO_PEOPLE_DOC, "Anna", "Weber", _URL, subject_birth_place="Alt Arcis",
    )
    assert _sibling_candidates(r_place) == []


def test_spouse_derivation_is_withheld_for_two_distinct_same_named_identities(caplog):
    # Each Anna is a Mother cell in one child row, so the spouse map holds two
    # couples under the one variant-conflated name. A Father/Mother cell states
    # no birth data, so neither couple can be attributed to the 1892 or the
    # 1906 Anna: the derivation is withheld rather than linking the subject to
    # the other person's husband (INV-02).
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        r = register_candidates(
            _TWO_PEOPLE_PARENT_DOC, "Anna", "Weber", _URL,
            subject_birth_year="1892",
        )

    assert _spouse_candidates(r) == [], "no cross-family spouse candidate may be emitted"

    # Non-vacuity: BOTH couples really are in this document -- the child
    # derivation (out of the spouse guard's scope) still reads them from the
    # same spouse map, so only the spouse derivation was withheld.
    assert {c.raw_name for c in _child_candidates(r)} == {"Otto Weber", "Ida Weber"}

    # The withheld case is logged at DEBUG with the document URL, matching the
    # existing refusal-logging convention (`register refused (...): <url>`).
    withheld = [
        record for record in caplog.records
        if "ambiguous-same-name-spouse" in record.getMessage()
    ]
    assert withheld, "the withheld spouse derivation must be logged"
    assert _URL in withheld[0].getMessage()
    assert withheld[0].levelno == logging.DEBUG


def test_unambiguous_single_person_register_still_derives_sibling_and_spouse():
    # One Anna row only: her identity is unambiguous, so the guard must not
    # over-withhold. Her own row shares the Johann + Mueller pair with Pauline
    # (a sibling), and she appears as the Mother cell of two rows whose father
    # cell is the same Georg Weber (one deduped spouse).
    single_doc = _doc(
        _row("Weber, Anna", "20 Oct", "1892", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 14"),
        _row("Weber, Pauline", "5 Apr", "1895", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 16"),
        _row("Weber, Otto", "12 Mar", "1920", "Neu Arcis", "Georg", "Weber, Anna", "2766533/2 20"),
        _row("Weber, Ida", "3 Jun", "1922", "Neu Arcis", "Georg", "Weber, Anna", "2766533/2 21"),
        _FILLER,
    )

    r_scoped = register_candidates(
        single_doc, "Anna", "Weber", _URL, subject_birth_year="1892",
    )
    assert sorted(c.raw_name for c in _sibling_candidates(r_scoped)) == ["Pauline Weber"]
    assert sorted(c.raw_name for c in _spouse_candidates(r_scoped)) == ["Georg Weber"]

    # The None default (every direct call site, and the single-person case)
    # derives exactly the same edges: the scoping only ever narrows an
    # ambiguous result, it never invents or removes an unambiguous one.
    r_default = register_candidates(single_doc, "Anna", "Weber", _URL)
    assert sorted(c.raw_name for c in _sibling_candidates(r_default)) == ["Pauline Weber"]
    assert sorted(c.raw_name for c in _spouse_candidates(r_default)) == ["Georg Weber"]


def test_parent_cell_only_subject_keeps_the_spouse_derivation():
    # The M022/S06 shape (MEM418): the subject has no register NAME row at
    # all -- Christiana Quellenfeld appears only as the Mother cell of five
    # rows. With no same-named row there is no competing identity, so the
    # spouse derivation is kept even though the crawl threads her resolved
    # birth data in. This pins that the ambiguity guard does not over-withhold
    # the parent-cell-only path.
    parent_only_doc = _doc(
        _row("Weber, Lydia", "20 Oct", "1904", "Neu Arcis", "Friedrich", "Quellenfeld, Christiana", "2766533/1 14"),
        _row("Weber, Magdalene", "18 Jan", "1908", "Neu Arcis", "Friedrich", "Quellenfeld, Christiana", "2766533/1 15"),
        _row("Weber, Pauline", "25 Oct", "1909", "Neu Arcis", "Friedrich", "Quellenfeld, Christiana", "2766533/1 16"),
        _row("Weber, Emma", "9 Sep", "1911", "Neu Arcis", "Friedrich", "Quellenfeld, Christiana", "2766533/1 17"),
        _row("Weber, Otto", "12 Mar", "1913", "Neu Arcis", "Friedrich", "Quellenfeld, Christiana", "2766533/1 18"),
    )

    r = register_candidates(
        parent_only_doc, "Christiana", "Quellenfeld", _URL,
        subject_birth_year="1881",
    )
    assert [c.raw_name for c in _spouse_candidates(r)] == ["Friedrich Weber"]
    # No name row means no parent pair, so no sibling is derived either.
    assert _sibling_candidates(r) == []
    # INV-03: the couple's five children are still derived -- withholding one
    # edge class never drops the people.
    assert {c.raw_name for c in _child_candidates(r)} == {
        "Lydia Weber", "Magdalene Weber", "Pauline Weber", "Emma Weber", "Otto Weber",
    }


def test_no_birth_data_withholds_the_ambiguous_sibling_pairs(caplog):
    # M042/S03 (A1): with no threaded subject birth data the matches still
    # cover TWO distinct parent pairs, so neither pair can be attributed to
    # the subject. The pre-S03 derivation unioned them (both couples'
    # co-children); the fix withholds the pairs instead of guessing (INV-02),
    # following the M037 spouse precedent, and logs the refusal at DEBUG.
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        r_default = register_candidates(_TWO_PEOPLE_PARENT_DOC, "Anna", "Weber", _URL)
    assert _sibling_candidates(r_default) == []

    withheld = [
        record for record in caplog.records
        if "ambiguous-same-name-sibling" in record.getMessage()
    ]
    assert withheld, "the withheld sibling derivation must be logged"
    assert _URL in withheld[0].getMessage()
    assert withheld[0].levelno == logging.DEBUG

    # Non-vacuity: BOTH co-children really are derivable from this one
    # document once the subject's own birth data names its parent pair --
    # the withholding is a refusal over a two-family fixture, not an empty
    # one.
    r_1892 = register_candidates(
        _TWO_PEOPLE_DOC, "Anna", "Weber", _URL, subject_birth_year="1892",
    )
    r_1906 = register_candidates(
        _TWO_PEOPLE_DOC, "Anna", "Weber", _URL, subject_birth_year="1906",
    )
    assert sorted(c.raw_name for c in _sibling_candidates(r_1892)) == ["Pauline Weber"]
    assert sorted(c.raw_name for c in _sibling_candidates(r_1906)) == ["Emma Weber"]


def test_no_birth_data_keeps_the_legacy_spouse_shape_for_non_provable_rows():
    # A document in which one Anna row states no mother cell: the rows are
    # not ``_provably_different``, so the T02 identity guard cannot fire
    # without birth data and the legacy spouse derivation emits BOTH couples
    # -- the pre-fix cross-family shape the birth-data scoping corrects.
    indistinct_doc = _doc(
        _row("Weber, Anna", "20 Oct", "1892", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 14"),
        _row("Weber, Anna", "18 Jan", "1906", "Neu Arcis", "Peter", "", "2766533/1 15"),
        _row("Weber, Pauline", "5 Apr", "1895", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 16"),
        _row("Weber, Otto", "12 Mar", "1920", "Neu Arcis", "Georg", "Weber, Anna", "2766533/2 20"),
        _row("Weber, Ida", "3 Jun", "1922", "Neu Arcis", "Wilhelm", "Weber, Anna", "2766533/2 21"),
    )
    r_legacy = register_candidates(indistinct_doc, "Anna", "Weber", _URL)
    assert sorted(c.raw_name for c in _spouse_candidates(r_legacy)) == [
        "Georg Weber", "Wilhelm Weber",
    ]

    # Threading the subject's resolved birth year in separates the two rows
    # positively, so the same document now withholds the ambiguous couples --
    # the scoped shape, and proof the default above was the pre-fix one.
    r_scoped = register_candidates(
        indistinct_doc, "Anna", "Weber", _URL, subject_birth_year="1892",
    )
    assert _spouse_candidates(r_scoped) == []
    assert [c.raw_name for c in _sibling_candidates(r_scoped)] == ["Pauline Weber"]


def test_identical_birth_data_keeps_the_sibling_cross_link_as_a_bound(caplog):
    """M070/S03: the deliberate INV-02 boundary, pinned rather than relaxed.

    Two same-named rows stating IDENTICAL birth data (same year AND same
    normalized place) cannot be split by any birth signal. Rather than
    unioning both couples' co-children (the old cross-link) the M042/S03
    multi-pair withhold declines to attribute either pair: the data keeps
    both identities together, so no sibling edge is guessed. The spouse
    derivation's own withhold is driven by the parent-cell partition, so it
    still fires for the same shape. Pinned so a future comparison change
    must move this boundary deliberately, not silently.
    """
    identical_birth_doc = _doc(
        _row("Weber, Anna", "20 Oct", "1892", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 14"),
        _row("Weber, Anna", "20 Oct", "1892", "Neu Arcis", "Peter", "Kessler, Eva", "2766533/1 15"),
        _row("Weber, Pauline", "5 Apr", "1895", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 16"),
        _row("Weber, Emma", "9 Sep", "1909", "Neu Arcis", "Peter", "Kessler, Eva", "2766533/1 17"),
        _row("Weber, Otto", "12 Mar", "1920", "Neu Arcis", "Georg", "Weber, Anna", "2766533/2 20"),
        _row("Weber, Ida", "3 Jun", "1922", "Neu Arcis", "Wilhelm", "Weber, Anna", "2766533/2 21"),
        _FILLER,
    )

    with caplog.at_level(logging.DEBUG, logger="odessa"):
        result = register_candidates(
            identical_birth_doc, "Anna", "Weber", _URL,
            subject_birth_year="1892", subject_birth_place="Neu Arcis",
        )

    # The boundary: identical birth data leaves both parent pairs in play;
    # neither is attributed, so no cross-family sibling edge is emitted.
    assert _sibling_candidates(result) == []
    sibling_withheld = [
        record for record in caplog.records
        if "ambiguous-same-name-sibling" in record.getMessage()
    ]
    assert sibling_withheld, "the identical-birth sibling ambiguity must be logged"

    # The spouse withhold is unaffected: two distinct same-named parent-cell
    # couples still make the mother cell ambiguous.
    assert _spouse_candidates(result) == []
    spouse_withheld = [
        record for record in caplog.records
        if "ambiguous-same-name-spouse" in record.getMessage()
    ]
    assert spouse_withheld, "the spouse withhold must still fire on the identical-birth shape"

    # Non-vacuity: give the subject a birth year that positively contradicts
    # one row and the derivation works for the remaining pair -- the
    # withhold is about identical data, not an empty document.
    r_1892_only = register_candidates(
        _TWO_PEOPLE_DOC, "Anna", "Weber", _URL,
        subject_birth_year="1892", subject_birth_place="Neu Arcis",
    )
    assert sorted(c.raw_name for c in _sibling_candidates(r_1892_only)) == ["Pauline Weber"]
