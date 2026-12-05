"""Columnar vital-register extraction (REG-FM: separate Father and
Mother columns).

These are fixed-width tables, not the Koblenz family sheets, and they are
the format behind ~78% of the documents the crawl fetches and discards.
"""

from __future__ import annotations

import dataclasses
import logging

import pytest

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import FactSource, SearchHit
from odessa_tool.normalization import load_variant_table, normalize_name
from odessa_tool.registers import _Row, _parent_pair_key, _parent_pair_suffix, register_candidates

from .conftest import load_fixture

_URL = "https://example.invalid/arc190ba.txt"

# Real layout, from bess/arcis/link/arc190ba.txt. Column positions matter:
# "Neu Arcis" fills its column, so Place and Father are separated by a
# single space and splitting on runs of 2+ spaces merges them.
_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia              20 Oct 1904 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Pauline            25 Oct 1909 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109
Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8
Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14
"""


def _facts(doc, given, surname, url=_URL):
    return register_candidates(doc, given, surname, url)


def test_columns_survive_a_place_that_fills_its_column():
    # The bug this format defeats: "Neu Arcis" abutting "Friedrich" must
    # not become a person called "Neu Arcis Friedrich".
    r = _facts(_DOC, "Magdalene", "Steinmark")
    magdalene = next(f for f in r.person_facts if f.raw_name == "Magdalene Steinmark")
    assert magdalene.birth_year == "18 Jan 1908"
    assert magdalene.birth_place == "Neu Arcis"


def test_register_date_parses_a_german_month():
    # German month spellings that don't share an English prefix (Mai, März,
    # Okt, Dez) must still yield a full month+day birth date and a clean place.
    from odessa_tool.registers import _date_and_place
    assert _date_and_place("5 Mai 1901 Neu Arcis") == ("5 Mai 1901", "Neu Arcis")
    assert _date_and_place("18 März 1830 Neu Arcis") == ("18 März 1830", "Neu Arcis")
    assert _date_and_place("Okt 1883 Neu Arcis") == ("Okt 1883", "Neu Arcis")


def test_father_surname_is_inferred_from_the_family_surname():
    r = _facts(_DOC, "Magdalene", "Steinmark")
    pcfs = [p for p in r.parent_child_facts if p.child_name == "Magdalene Steinmark"]
    parents = {p.parent_name for p in pcfs}
    assert "Friedrich Steinmark" in parents
    # R-snip: the inferred father's edge records the bare row as the
    # snippet (a plain substring of the document text) and the inference
    # marker separately, display-only.
    father_edge = next(p for p in pcfs if p.parent_name == "Friedrich Steinmark")
    assert "\n" not in father_edge.evidence_snippet
    assert "(father's surname inferred" not in father_edge.evidence_snippet
    assert father_edge.evidence_note == "(father's surname inferred from the family surname)"


def test_mother_keeps_her_own_maiden_surname():
    r = _facts(_DOC, "Magdalene", "Steinmark")
    parents = {p.parent_name for p in r.parent_child_facts if p.child_name == "Magdalene Steinmark"}
    assert "Christiana Quellenfeld" in parents


def test_a_two_word_father_of_two_given_names_is_refused():
    # "Johann Georg" is two given names, not Given + Surname. Which it is
    # cannot be decided from the row, so no father fact is emitted.
    r = _facts(_DOC, "Jakob", "Dornfeld")
    assert any(f.raw_name == "Jakob Dornfeld" for f in r.person_facts)
    fathers = {p.parent_name for p in r.parent_child_facts if p.child_name == "Jakob Dornfeld"}
    assert not any(n.startswith("Johann") for n in fathers)
    assert "Eva Quellmoor" in fathers  # the mother is unambiguous and still emitted


def test_only_rows_matching_the_subject_are_emitted():
    r = _facts(_DOC, "Magdalene", "Steinmark")
    assert not any(f.raw_name.startswith("Pauline") for f in r.person_facts)


def test_a_blank_father_column_emits_no_father():
    r = _facts(_DOC, "Christiana", "Quellenfeld")
    fathers = {p.parent_name for p in r.parent_child_facts if p.child_name == "Christiana Quellenfeld"}
    assert fathers == {"Peter Quellenfeld"}


# Two different girls, same name, same year, same village, different
# parents -- the collision the existing guards cannot separate.
_COLLIDING = """Paris Birth Records

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Lichtenfeld, Lydia            3 Feb  1880 Paris         Johann          Dornaue, Euphrosina      2884125/2 171
Lichtenfeld, Lydia           14 Sep  1880 Paris         Wilhelm         Heidebrunn, Karolina     2884125/2 172
Lichtenfeld, August           2 Mar  1878 Paris         Johann          Dornaue, Euphrosina      2884125/2 173
Heidegrund, Friedrich        11 Jun  1878 Arzis         Martin          Sonnenberg, Wilhelmine   2884125/2 174
Achternkamp, Daniel           9 Dec  1880 Kloestitz     Friedrich       Quendelbach, Elisabetha  2884125/2 175
Kienweide, Catharina         17 Apr  1872 Teplitz       Georg           Dornweide, Dorothea      2884125/2 176
"""


def test_a_parent_pair_collision_splits_and_emits_links():
    # Two same-named girls with different parents but the same birth year
    # and place: the birth-year/place guards can't separate them, so S02
    # splits them by the register's Father/Mother columns and routes each
    # girl's parentage to her own identity instead of withholding it.
    r = _facts(_COLLIDING, "Lydia", "Lichtenfeld")
    subjects = [f for f in r.person_facts if f.raw_name == "Lydia Lichtenfeld"]
    assert subjects, "the person is still recorded"
    # Each girl carries a distinct parent-pair identity suffix, keyed on
    # normalized resolved names (never a raw cell, never a real name).
    assert {f.identity_suffix for f in subjects} == {
        "register-parents johann lichtenfeld euphrosina dornaue",
        "register-parents wilhelm lichtenfeld karolina heidebrunn",
    }
    assert r.parent_child_facts, "each girl's parentage is emitted, not withheld"
    assert {p.child_identity_suffix for p in r.parent_child_facts} == {
        "register-parents johann lichtenfeld euphrosina dornaue",
        "register-parents wilhelm lichtenfeld karolina heidebrunn",
    }


def test_a_separable_same_name_collision_still_emits_links():
    doc = _COLLIDING.replace("14 Sep  1880 Paris", "14 Sep  1880 Arzis ")
    r = _facts(doc, "Lydia", "Lichtenfeld")
    assert r.parent_child_facts, "different birth places are separable, so links are safe"


def test_a_document_whose_columns_cannot_be_trusted_is_refused():
    broken = "Last, First Date Year Father Mother\nBader, Lydia 1878 Johann Dornaue, E\n"
    r = _facts(broken, "Lydia", "Lichtenfeld")
    assert not r.person_facts and not r.parent_child_facts


def test_subject_matching_goes_through_the_variant_table():
    # A register spells her "Magdalene" while the family sheets that
    # named her as the crawl subject spell her "Magdalena". Matching on
    # the raw spelling would leave the register unable to say anything
    # about the person it is actually about.
    r = _facts(_DOC, "Magdalena", "Steinmark")
    assert any(f.raw_name == "Magdalene Steinmark" for f in r.person_facts)


def test_a_register_row_cannot_be_mutated():
    # D-08: a memoized _parse_rows (task 2) hands the exact same _Row
    # objects to every subject who reads the document -- not a copy per
    # caller -- so a future edit that writes a field on a shared row
    # (Phase 3's register-column sex work is exactly that shape of edit)
    # must fail loudly at the write instead of leaking one subject's
    # reading into another's.
    row = _Row(
        surname="Steinmark", given="Lydia", birth_year="20 Oct 1904",
        birth_place="Neu Arcis", father="Friedrich", mother="Quellenfeld, Christiana",
        raw="x",
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        row.surname = "Someone Else"


# ---------------------------------------------------------------------------
# R004 (D-14/D-16): the Father/Mother columns carry their stated sex
# ---------------------------------------------------------------------------


def test_a_register_father_column_exports_sex_M_and_the_mother_column_sex_F():
    r = _facts(_DOC, "Magdalene", "Steinmark")
    father = next(f for f in r.person_facts if f.raw_name == "Friedrich Steinmark")
    mother = next(f for f in r.person_facts if f.raw_name == "Christiana Quellenfeld")
    assert father.sex == "M"
    assert mother.sex == "F"


def test_a_conventionally_female_name_in_the_father_column_still_exports_sex_M_sex_is_never_inferred_from_a_name():
    # D-16: sex comes from the labelled column, never from the name text.
    # "Katharina" in the Father column still names a father; the mother
    # column's "Christiana" still names a mother. If the two columns ever
    # disagree about two conventionally female names, this test says which
    # one is wrong.
    doc = _DOC.replace("Friedrich ", "Katharina ")
    r = _facts(doc, "Magdalene", "Steinmark")
    father = next(f for f in r.person_facts if f.raw_name == "Katharina Steinmark")
    mother = next(f for f in r.person_facts if f.raw_name == "Christiana Quellenfeld")
    assert father.sex == "M"
    assert mother.sex == "F"


def test_no_sex_can_be_written_onto_a_shared_row_the_frozen_row_guard():
    # D-14: sex is attached where the PersonFact is built. A _Row is
    # memoized and shared across every subject who reads the document, so
    # a sex attribute writable on it would leak one subject's reading into
    # another's -- and if a `sex` field were ever added to _Row, this
    # write would silently succeed and the test would fail.
    row = _Row(
        surname="Steinmark", given="Lydia", birth_year="20 Oct 1904",
        birth_place="Neu Arcis", father="Friedrich", mother="Quellenfeld, Christiana",
        raw="x",
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        row.sex = "F"


def test_parent_person_facts_are_never_marked_as_the_crawl_subject():
    # crawl.py's subject-birth-data reconciliation looks up the one fact
    # with is_subject=True; a parent fact marked as the subject would
    # feed the child's event date into that check.
    r = _facts(_DOC, "Magdalene", "Steinmark")
    father = next(f for f in r.person_facts if f.raw_name == "Friedrich Steinmark")
    mother = next(f for f in r.person_facts if f.raw_name == "Christiana Quellenfeld")
    assert not father.is_subject and not mother.is_subject
    subject_facts = [f for f in r.person_facts if f.is_subject]
    assert [f.raw_name for f in subject_facts] == ["Magdalene Steinmark"]
    assert all(f.sex is None for f in subject_facts)


def test_a_parent_pair_collision_emits_parent_person_facts():
    # The split emits parentage, so the sex-bearing parent facts are now
    # emitted alongside the subject facts -- each parent routed to its
    # own pair, with sex still coming from the labelled column (D-14).
    r = _facts(_COLLIDING, "Lydia", "Lichtenfeld")
    parents = [f for f in r.person_facts if not f.is_subject]
    assert {(f.raw_name, f.sex) for f in parents} == {
        ("Johann Lichtenfeld", "M"),
        ("Euphrosina Dornaue", "F"),
        ("Wilhelm Lichtenfeld", "M"),
        ("Karolina Heidebrunn", "F"),
    }
    assert r.parent_child_facts


def test_parent_pair_suffix_is_stable_and_distinct():
    # S02's suffix is keyed on the resolved (normalized) parent names, so it
    # is deterministic per parent pair and distinct across different pairs --
    # the signal that keeps same-named rows with different parents apart.
    johann = _Row(
        surname="Lichtenfeld", given="Lydia", birth_year="3 Feb 1880",
        birth_place="Paris", father="Johann", mother="Dornaue, Euphrosina", raw="x",
    )
    wilhelm = _Row(
        surname="Lichtenfeld", given="Lydia", birth_year="14 Sep 1880",
        birth_place="Paris", father="Wilhelm", mother="Heidebrunn, Karolina", raw="x",
    )
    johann_suffix = _parent_pair_suffix(johann)
    wilhelm_suffix = _parent_pair_suffix(wilhelm)
    assert johann_suffix == "register-parents johann lichtenfeld euphrosina dornaue"
    assert wilhelm_suffix == "register-parents wilhelm lichtenfeld karolina heidebrunn"
    assert johann_suffix != wilhelm_suffix, "different parent pairs split apart"
    # Repeat calls are byte-stable: the key is normalized, never a live cell.
    assert _parent_pair_suffix(johann) == johann_suffix
    assert _parent_pair_suffix(wilhelm) == wilhelm_suffix


def test_parent_pair_suffix_is_none_for_unresolvable_parents():
    # A row that cannot resolve its parent pair must not split by it (INV-03):
    # a two-word father cell withheld by the surname rule, or a mother cell
    # without the required surname-comma-given shape, both yield None.
    ambiguous_father = _Row(
        surname="Dornfeld", given="Jakob", birth_year="28 Dec 1861",
        birth_place="Neu Arcis", father="Johann Georg", mother="Quellmoor, Eva", raw="x",
    )
    assert _parent_pair_suffix(ambiguous_father) is None
    shapeless_mother = _Row(
        surname="Lichtenfeld", given="Lydia", birth_year="3 Feb 1880",
        birth_place="Paris", father="Johann", mother="Dornaue Euphrosina", raw="x",
    )
    assert _parent_pair_suffix(shapeless_mother) is None


def test_same_parent_pair_is_not_split():
    # Two same-named rows sharing ONE parent pair are not provably different
    # and carry only a single distinct resolved parent pair, so S02 must not
    # mint a split suffix: the pre-S02 emission -- one identity, parentage
    # emitted -- survives (guard against over-splitting).
    doc = _COLLIDING.replace(
        "Lichtenfeld, Lydia           14 Sep  1880 Paris         Wilhelm         Heidebrunn, Karolina     2884125/2 172",
        "Lichtenfeld, Lydia            3 Feb  1880 Paris         Johann          Dornaue, Euphrosina      2884125/2 172",
    )
    r = _facts(doc, "Lydia", "Lichtenfeld")
    subjects = [f for f in r.person_facts if f.raw_name == "Lydia Lichtenfeld"]
    assert subjects, "the person is still recorded"
    assert all(f.identity_suffix is None for f in subjects), (
        "one parent pair is no split signal"
    )
    pcfs = [p for p in r.parent_child_facts if p.child_name == "Lydia Lichtenfeld"]
    assert len(pcfs) == 4, "each row's father and mother are both emitted"


def test_parentchildfact_still_carries_no_sex():
    # R004 wires sex through PersonFact only; ParentChildFact must not
    # gain a sex field of its own (one sex-bearing wire, not two).
    from odessa_tool.extraction import ParentChildFact

    assert "sex" not in {f.name for f in dataclasses.fields(ParentChildFact)}


# The same document twice, with the Father and Mother cells shouted or
# dotted: whatever the cell text does, the column decides the sex.
_LOUD_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia              20 Oct 1904 Neu Arcis     FRIEDRICH       Quellenfeld, CHRISTIANA  2766533/1 14
Steinmark, Magdalene          18 Jan 1908 Neu Arcis     FRIEDRICH       Quellenfeld, CHRISTIANA  2766533/1 14
Steinmark, Pauline            25 Oct 1909 Neu Arcis     FRIEDRICH       Quellenfeld, CHRISTIANA  2766533/1 14
Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109
Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8
Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14
"""

_DOTTED_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia              20 Oct 1904 Neu Arcis     Frïedrich       Quellenfeld, Christiána  2766533/1 14
Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Frïedrich       Quellenfeld, Christiána  2766533/1 14
Steinmark, Pauline            25 Oct 1909 Neu Arcis     Frïedrich       Quellenfeld, Christiána  2766533/1 14
Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109
Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8
Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14
"""


def test_a_parent_cell_with_diacritics_or_unusual_casing_yields_the_same_sex_as_its_plain_ascii_equivalent():
    plain_sexes = {
        (f.raw_name.split()[-1], f.sex)
        for f in _facts(_DOC, "Magdalene", "Steinmark").person_facts if not f.is_subject
    }
    assert plain_sexes == {("Steinmark", "M"), ("Quellenfeld", "F")}
    for doc in (_LOUD_DOC, _DOTTED_DOC):
        r = _facts(doc, "Magdalene", "Steinmark")
        parents = [f for f in r.person_facts if not f.is_subject]
        assert {(f.raw_name.split()[-1], f.sex) for f in parents} == plain_sexes, \
            "the sex depends on the column, not the text"


def test_register_candidates_called_twice_returns_equal_person_facts_including_sex():
    # Idempotent over the memoized row parse: the second call re-derives
    # the facts from the same memoized _Row objects and must get the same
    # sex-bearing facts, not rows mutated by the first call.
    first = _facts(_DOC, "Magdalene", "Steinmark")
    second = _facts(_DOC, "Magdalene", "Steinmark")
    assert first.person_facts == second.person_facts
    assert first.parent_child_facts == second.parent_child_facts


def test_two_subjects_sharing_a_memoized_document_each_receive_their_own_facts_with_no_row_mutated_between_them():
    first = _facts(_DOC, "Magdalene", "Steinmark")
    snapshot = [dataclasses.replace(f) for f in first.person_facts]
    second = _facts(_DOC, "Pauline", "Steinmark")
    assert {f.raw_name for f in second.person_facts} == {
        "Pauline Steinmark", "Friedrich Steinmark", "Christiana Quellenfeld",
    }
    assert {f.raw_name for f in second.person_facts if f.is_subject} == {"Pauline Steinmark"}
    assert {f.sex for f in second.person_facts if not f.is_subject} == {"M", "F"}
    # The first subject's facts are exactly what they were, and a third
    # reading of the same memoized document reproduces them exactly.
    assert first.person_facts == snapshot
    assert _facts(_DOC, "Magdalene", "Steinmark").person_facts == first.person_facts


def test_register_candidates_over_empty_document_text_returns_an_empty_result_and_raises_nothing():
    r = register_candidates("", "Lydia", "Steinmark", _URL)
    assert not r.person_facts
    assert not r.parent_child_facts
    assert not r.candidates
    assert not r.marriages


# ---------------------------------------------------------------------------
# S01 T02: register_sibling candidates carry the sibling row's OWN birth
# data, and two same-named siblings with distinct birth years are both
# emitted (the widened seen_siblings dedup key must not collapse them).
# ---------------------------------------------------------------------------


def _sibling_candidates(r):
    return [c for c in r.candidates if c.pattern_name == "register_sibling"]


def test_register_sibling_candidate_carries_the_siblings_own_birth_data():
    # The subject Magdalene Steinmark has two full siblings in _DOC -- Lydia
    # and Pauline, all sharing the Friedrich / Christiana Quellenfeld parent
    # pair. Each register_sibling candidate must carry the sibling row's OWN
    # birth data (read from that row, not the subject's), so identity
    # resolution can split a same-named sibling onto a distinct Person.
    r = _facts(_DOC, "Magdalene", "Steinmark")
    sibs = {c.raw_name: c for c in _sibling_candidates(r)}
    assert "Lydia Steinmark" in sibs
    assert "Pauline Steinmark" in sibs
    assert sibs["Lydia Steinmark"].birth_year == "20 Oct 1904"
    assert sibs["Lydia Steinmark"].birth_place == "Neu Arcis"
    assert sibs["Pauline Steinmark"].birth_year == "25 Oct 1909"
    assert sibs["Pauline Steinmark"].birth_place == "Neu Arcis"


# Two same-named full siblings, same parent pair, distinct birth years: the
# widened seen_siblings dedup key carries each row's birth data, so both
# must survive as distinct candidates instead of collapsing onto one.
_TWIN_NAME_DOC = """Neu Arcis Birth Records, 1900-1920

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Anna               20 Oct 1904 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Anna               18 Jan 1908 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 15
Steinmark, Magdalene          25 Oct 1909 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 16
Steinmark, Pauline             8 May 1910 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 17
Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8
"""


def test_two_same_named_siblings_with_distinct_birth_years_are_both_emitted():
    # Two "Anna Steinmark" rows share one parent pair but carry distinct
    # birth years. The widened seen_siblings dedup key must NOT collapse
    # them before identity resolution can split them by birth data: both
    # are emitted as distinct candidates, each with its own birth data.
    r = _facts(_TWIN_NAME_DOC, "Magdalene", "Steinmark")
    annas = [c for c in _sibling_candidates(r) if c.raw_name == "Anna Steinmark"]
    assert len(annas) == 2, "both same-named siblings survive the dedup key"
    got = {(c.birth_year, c.birth_place) for c in annas}
    assert got == {("20 Oct 1904", "Neu Arcis"), ("18 Jan 1908", "Neu Arcis")}


# M037/S01: two same-named people in one given-name variant group, each with
# its OWN Father/Mother couple. Without the threaded subject birth data both
# rows land in ``matching`` and the subject is linked to the OTHER person's
# siblings; with it, the sibling derivation is scoped to the subject's own
# parent pair. All names are from SYNTHETIC_POOL (INV-05).
_TWO_SAME_NAMED_ANNAS_DOC = """Neu Arcis Birth Records, 1900-1920

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Weber, Anna                   20 Oct 1892 Neu Arcis     Johann          Mueller, Maria           2766533/1 14
Weber, Anna                   18 Jan 1906 Neu Arcis     Peter           Kessler, Eva             2766533/1 15
Weber, Pauline                 5 Apr 1895 Neu Arcis     Johann          Mueller, Maria           2766533/1 16
Weber, Emma                    9 Sep 1909 Neu Arcis     Peter           Kessler, Eva             2766533/1 17
Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8
"""


def test_sibling_derivation_is_scoped_to_the_subjects_own_parent_pair(caplog):
    # The 1892 Anna's own row names Johann + Mueller, Maria, so her only
    # full sibling here is the 1895 co-child Pauline -- never Emma, the
    # co-child of the 1906 Anna's different couple (the cross-family link
    # this slice removes).
    r = register_candidates(
        _TWO_SAME_NAMED_ANNAS_DOC, "Anna", "Weber", _URL,
        subject_birth_year="1892",
    )
    assert sorted(c.raw_name for c in _sibling_candidates(r)) == ["Pauline Weber"]

    # The symmetric case: the 1906 Anna derives only her own co-child.
    r_1906 = register_candidates(
        _TWO_SAME_NAMED_ANNAS_DOC, "Anna", "Weber", _URL,
        subject_birth_year="1906",
    )
    assert sorted(c.raw_name for c in _sibling_candidates(r_1906)) == ["Emma Weber"]

    # No threaded birth data (the None default every direct call site uses):
    # the matches still cover TWO parent pairs, so neither can be attributed
    # to the subject. M042/S03 (A1) withholds the derivation instead of
    # unioning the pairs (the pre-S03 cross-family shape) and logs the
    # refusal at DEBUG, following the M037 spouse precedent.
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        r_none = _facts(_TWO_SAME_NAMED_ANNAS_DOC, "Anna", "Weber")
    assert _sibling_candidates(r_none) == []
    assert any(
        "ambiguous-same-name-sibling" in rec.getMessage() for rec in caplog.records
    ), "the withheld sibling derivation must be logged"

    # Boundary: a place-only subject that positively disagrees with every
    # row's stated place excludes them all -- withhold, never guess.
    r_place = register_candidates(
        _TWO_SAME_NAMED_ANNAS_DOC, "Anna", "Weber", _URL,
        subject_birth_place="Alt Arcis",
    )
    assert _sibling_candidates(r_place) == []

    # Boundary: unusable subject data (no 4-digit year, blank place) has
    # nothing to compare against, so BOTH parent pairs remain -- withhold the
    # ambiguous pairs rather than unioning them (M042/S03, A1).
    r_malformed = register_candidates(
        _TWO_SAME_NAMED_ANNAS_DOC, "Anna", "Weber", _URL,
        subject_birth_year="unknown", subject_birth_place="",
    )
    assert _sibling_candidates(r_malformed) == []


# M037/S01 (T02): two same-named people, each appearing BOTH as its own name
# row and as a Mother cell in a different child row. A Father/Mother cell
# states no birth data, so neither couple can be attributed to the 1892 or the
# 1906 Anna; the spouse derivation must withhold rather than link the subject
# to the other person's husband. All names are from SYNTHETIC_POOL (INV-05).
_TWO_SAME_NAMED_PARENT_ANNAS_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Weber, Anna                   20 Oct 1892 Neu Arcis     Johann          Mueller, Maria           2766533/1 14
Weber, Anna                   18 Jan 1906 Neu Arcis     Peter           Kessler, Eva             2766533/1 15
Weber, Pauline                 5 Apr 1895 Neu Arcis     Johann          Mueller, Maria           2766533/1 16
Weber, Emma                    9 Sep 1909 Neu Arcis     Peter           Kessler, Eva             2766533/1 17
Weber, Otto                   12 Mar 1920 Neu Arcis     Georg           Weber, Anna              2766533/2 20
Weber, Ida                     3 Jun 1922 Neu Arcis     Wilhelm         Weber, Anna              2766533/2 21
"""


def test_register_spouse_candidate_carries_the_childs_birth_year():
    """The parent-couple spouse candidate keeps the row's child birth data,
    so crawl.py can apply the same parent-vs-child gap check that the
    register_child edge already gets (M046/S01)."""
    r = _facts(_DOC, "Friedrich", "Steinmark")
    spouses = [c for c in r.candidates if c.pattern_name == "register_spouse"]
    assert len(spouses) == 1, "one parent-couple candidate for this mother"
    assert spouses[0].register_child_birth_year in {
        "20 Oct 1904", "18 Jan 1908", "25 Oct 1909",
    }


def test_spouse_derivation_is_withheld_for_two_distinct_same_named_identities(caplog):
    # Each Anna is a Mother cell in one child row, so ``spouses`` holds two
    # couples for the one variant-conflated name -- pre-fix both husbands were
    # emitted. With two DISTINCT same-named identities in the register, a
    # parent cell cannot be attributed to either one, so the derivation is
    # withheld (INV-02: never guess). The guard does not depend on the
    # threaded birth data: narrowing the NAME rows to the 1892 Anna leaves
    # the parent cells (which state no birth data) just as ambiguous.
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        r_scoped = register_candidates(
            _TWO_SAME_NAMED_PARENT_ANNAS_DOC, "Anna", "Weber", _URL,
            subject_birth_year="1892",
        )
        r_default = _facts(_TWO_SAME_NAMED_PARENT_ANNAS_DOC, "Anna", "Weber")
    for result in (r_scoped, r_default):
        assert [
            c for c in result.candidates if c.pattern_name == "register_spouse"
        ] == [], "no cross-family spouse candidate may be emitted"

    # Non-vacuity: BOTH couples really are in this document -- the unscoped
    # child derivation (out of T02's scope) still reads them from the same
    # ``spouses`` map, so only the spouse derivation was withheld.
    assert {
        c.raw_name for c in r_default.candidates
        if c.pattern_name == "register_child"
    } == {"Otto Weber", "Ida Weber"}

    # The withheld case is logged at DEBUG with the document URL, matching the
    # existing refusal-logging convention (`register refused (...): <url>`).
    withheld = [
        rec for rec in caplog.records
        if "ambiguous-same-name-spouse" in rec.getMessage()
    ]
    assert withheld, "the withheld spouse derivation must be logged"
    assert _URL in withheld[0].getMessage()
    assert withheld[0].levelno == logging.DEBUG


# The same shape, but the two Anna rows are NOT ``_provably_different``: the
# 1906 row states no mother cell, so the parent-pair partition collapses both
# rows into one identity. The threaded subject birth data does separate them
# (1892 vs 1906), so "positively disagrees with all but one" still withholds
# the spouse derivation. All names are from SYNTHETIC_POOL (INV-05).
_TWO_ANNAS_BIRTH_DATA_ONLY_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Weber, Anna                   20 Oct 1892 Neu Arcis     Johann          Mueller, Maria           2766533/1 14
Weber, Anna                   18 Jan 1906 Neu Arcis     Peter                                    2766533/1 15
Weber, Pauline                 5 Apr 1895 Neu Arcis     Johann          Mueller, Maria           2766533/1 16
Weber, Otto                   12 Mar 1920 Neu Arcis     Georg           Weber, Anna              2766533/2 20
Weber, Ida                     3 Jun 1922 Neu Arcis     Wilhelm         Weber, Anna              2766533/2 21
"""


def test_birth_data_separation_also_withholds_the_spouse_derivation():
    # Without birth data the register does not itself separate the two Annas
    # (one row states no mother), so the legacy derivation emits both couples
    # -- the pre-fix cross-family shape.
    r_legacy = _facts(_TWO_ANNAS_BIRTH_DATA_ONLY_DOC, "Anna", "Weber")
    assert sorted(
        c.raw_name for c in r_legacy.candidates
        if c.pattern_name == "register_spouse"
    ) == ["Georg Weber", "Wilhelm Weber"]

    # With the subject's resolved birth year threaded in, the data positively
    # disagrees with all but one of the matching rows: still two candidate
    # identities for the same parent-cell name, so the spouse derivation is
    # withheld rather than guessed.
    r_scoped = register_candidates(
        _TWO_ANNAS_BIRTH_DATA_ONLY_DOC, "Anna", "Weber", _URL,
        subject_birth_year="1892",
    )
    assert [
        c for c in r_scoped.candidates if c.pattern_name == "register_spouse"
    ] == []
    # The person's own facts and siblings are untouched by the spouse
    # withholding (INV-03 keeps the person).
    assert [
        c.raw_name for c in _sibling_candidates(r_scoped)
    ] == ["Pauline Weber"]


def test_single_same_named_identity_keeps_its_spouse_derivation():
    # Christiana Quellenfeld has exactly one name row in _DOC and also appears
    # as the Mother cell of the Steinmark rows. A single same-named identity is
    # unambiguous, so the T02 guard must not over-withhold: today's spouse
    # derivation is unchanged.
    r = _facts(_DOC, "Christiana", "Quellenfeld")
    assert [
        (c.raw_name, c.pattern_name) for c in r.candidates
        if c.relation_type == "spouse"
    ] == [("Friedrich Steinmark", "register_spouse")]


# ---------------------------------------------------------------------------
# M036: register_child, the parent->child direction. The negative guard the
# new emission introduces: a "junior" named for the subject, whose row also
# names the subject as a parent, must not derive a self-parent-child edge.
# ---------------------------------------------------------------------------

# A register where the subject (Friedrich Steinmark) is a father cell in every
# row, including one row whose NAME cell is also "Steinmark, Friedrich" -- a
# son named for his father. Row order is scrambled on purpose: the emission
# must still be byte-deterministic (sorted by child name then row text).
_JUNIOR_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia              20 Oct 1904 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Friedrich          18 Jan 1908 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 15
Steinmark, Magdalene          25 Oct 1909 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 16
Steinmark, Pauline             8 May 1910 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 17
Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8
"""


def _child_candidates(r):
    return [c for c in r.candidates if c.pattern_name == "register_child"]


def test_a_junior_named_for_the_subject_is_not_emitted_as_its_own_child():
    # The junior's row names Friedrich as father, so the spouse map pairs him
    # with the subject -- but the child's identity resolves to the subject's
    # own key, so no self-parent-child edge may be derived. Mirrors the
    # sibling loop's ``key == want`` skip.
    r = _facts(_JUNIOR_DOC, "Friedrich", "Steinmark")
    children = {c.raw_name for c in _child_candidates(r)}
    assert "Friedrich Steinmark" not in children
    assert children == {"Lydia Steinmark", "Magdalene Steinmark", "Pauline Steinmark"}


def test_register_child_candidates_are_byte_deterministic():
    # The source is a set of (other_parent, child_row) tuples -- hash-randomized
    # iteration order across processes unless sorted. Both calls in one process
    # must agree, and the order must follow (normalized child name, row text).
    first = [c.raw_name for c in _child_candidates(_facts(_JUNIOR_DOC, "Friedrich", "Steinmark"))]
    second = [c.raw_name for c in _child_candidates(_facts(_JUNIOR_DOC, "Friedrich", "Steinmark"))]
    assert first == second == ["Lydia Steinmark", "Magdalene Steinmark", "Pauline Steinmark"]


# -- M036/S01/T02: the parent->child derivation in the tracked _DOC fixture --


def test_a_parent_cell_subject_emits_all_three_children_as_register_child():
    # Friedrich Steinmark appears ONLY as a Father cell in _DOC -- he has no
    # name row of his own. Every row naming him as father is his child, so the
    # register must emit all three children as parent-child candidates, with
    # the role/relation the graph maps to subject=parent / relative=child.
    r = _facts(_DOC, "Friedrich", "Steinmark")
    children = {c.raw_name: c for c in _child_candidates(r)}
    assert set(children) == {"Lydia Steinmark", "Magdalene Steinmark", "Pauline Steinmark"}
    for name, c in children.items():
        assert c.relation_type == "parent-child", name
        assert c.role == "subject-is-parent-list", name
        assert c.pattern_name == "register_child", name
        # No parent-context birth data: the row's OWN birth data is the
        # child's (the register_sibling precedent).
        assert c.context_birth_year is None, name
        assert c.context_birth_place is None, name


def test_a_mother_cell_subject_also_emits_the_three_children():
    # Symmetric case: Christiana Quellenfeld is the Mother cell on the same
    # three rows, so the derivation must fire from the mother column too.
    r = _facts(_DOC, "Christiana", "Quellenfeld")
    children = {c.raw_name: c for c in _child_candidates(r)}
    assert set(children) == {"Lydia Steinmark", "Magdalene Steinmark", "Pauline Steinmark"}
    for name, c in children.items():
        assert c.relation_type == "parent-child", name
        assert c.role == "subject-is-parent-list", name
        assert c.pattern_name == "register_child", name


def test_a_child_subject_emits_no_register_child_candidate():
    # INV-01: a child is not a parent cell in its own row (nor in any sibling
    # row), so reading the document as Magdalene Steinmark must derive no
    # parent->child candidate for her.
    r = _facts(_DOC, "Magdalene", "Steinmark")
    assert _child_candidates(r) == []


def test_register_child_carries_the_childs_own_birth_data_not_the_subjects():
    # Birth-data propagation: identity resolution splits same-named children
    # by their own row's birth data, so each register_child candidate must
    # carry the child row's birth_year/birth_place -- not the subject's.
    r = _facts(_DOC, "Friedrich", "Steinmark")
    got = {
        c.raw_name: (c.birth_year, c.birth_place)
        for c in _child_candidates(r)
    }
    assert got == {
        "Lydia Steinmark": ("20 Oct 1904", "Neu Arcis"),
        "Magdalene Steinmark": ("18 Jan 1908", "Neu Arcis"),
        "Pauline Steinmark": ("25 Oct 1909", "Neu Arcis"),
    }


def test_register_child_evidence_is_the_child_row_and_the_document_url():
    # Provenance: the candidate's evidence snippet is the child row's own text
    # (so the review explorer/GEDCOM provenance label the derivation source)
    # and the document URL is carried through unchanged.
    r = _facts(_DOC, "Friedrich", "Steinmark")
    lydia = next(c for c in _child_candidates(r) if c.raw_name == "Lydia Steinmark")
    assert lydia.document_url == _URL
    assert "Steinmark, Lydia" in lydia.evidence_snippet
    assert lydia.evidence_snippet in _DOC


# ----------------------------------------------------------------------
# D053: the columnar-register document-shape classifier
# ----------------------------------------------------------------------


def test_a_parsed_register_document_classifies_as_columnar():
    from odessa_tool.registers import is_columnar_register

    assert is_columnar_register(_DOC) is True


def _ewz_doc() -> str:
    """An EWZ-shaped header (no Father/Mother columns): the classifier must
    catch it even though the parser refuses it."""
    return "\n".join([
        "Resettlement Film Index",
        "",
        "Last, First                    D/M   Year Birth Place                Film            Frame Remarks",
        "Weber, Barbara                 15 Aug 1871 Josefstal, Geb. Odessa   A3342EWZ50-E061 1698  geb. Schmidtheisler",
        "Rehberg, Amalie                      1884 Karlsruhe                  A3342EWZ50-E062 1228",
        "Dornfeld, Jakob                 7 May 1833  Neu Arcis               A3342EWZ50-E062 1230",
        "Quellenfeld, August            23 Jun 1881 Neu Arcis               A3342EWZ50-E061 1700",
        "Steinmark, Lydia               20 Oct 1904 Neu Arcis               A3342EWZ50-E061 1701",
    ])


def test_a_refused_columnar_document_still_classifies():
    """The class question and the parse question are independent: an EWZ
    document has no Father+Mother columns, so _refusal_reason refuses it,
    but it is still a columnar register class (D053's own wording)."""
    from odessa_tool import registers

    doc = _ewz_doc()
    assert registers.is_columnar_register(doc) is True
    assert registers._refusal_reason(doc) is not None


def test_a_marriage_register_header_classifies():
    from odessa_tool.registers import is_columnar_register

    doc = "\n".join([
        "Alt Arcis Marriage Records",
        "",
        "Groom Last, First     Date   Year Place     Bride Last, First Film/It Pg Reg",
        "Rehberg, Konrad       31 May 1940 Alt Arcis Quellenfeld, Maria  1198694 74 18",
        "Dornfeld, Friedrich   7 Oct 1937 Alt Arcis Bergmann, Emma      1198694 17 60",
        "Ehrenfels, Jakob      9 Sep 1937 Alt Arcis Dornbrunn, Ida      1198694 14 49",
    ])
    assert is_columnar_register(doc) is True


def test_a_koblenz_family_sheet_does_not_classify_as_columnar():
    """The Koblenz family-sheet rows start with husband:/wife:/children:
    labels -- the sniffer must never read a sheet row as a column header
    (the family-sheet path is not part of the D053 class)."""
    from odessa_tool.registers import is_columnar_register

    sheet = "\n".join([
        "husband:   Weber           Otto             1 Jan 1900 Arzis",
        "wife:      Mueller         Anna             1 Jan 1902 Arzis",
        "children:                  Karl             1 Jan 1925 Arzis",
        "father:    Weber           Gustav           1 Jan 1875 Friedenstal",
        "mother:    Dornbrunn       Emma             1 Jan 1880 Tarutino",
    ])
    assert is_columnar_register(sheet) is False


def test_prose_does_not_classify_as_columnar():
    from odessa_tool.registers import is_columnar_register

    prose = "\n".join([
        "Otto Weber was born 1 Jan 1900 in Arzis.",
        "He married Anna Mueller in 1922.",
        "Anna was the wife of Otto Weber and the daughter of Gustav Dornbrunn.",
        "The family lived in Arzis until 1940.",
    ])
    assert is_columnar_register(prose) is False


def test_a_header_without_a_survey_keyword_does_not_classify():
    """Precision over recall: a column-0 line with enough column gaps but
    none of the survey's keywords is not evidence of a vital-register
    table -- a false positive would withhold genuine prose candidates."""
    from odessa_tool.registers import is_columnar_register

    doc = "\n".join([
        "Surname     Given Name     Village     Household     Notes",
        "Weber       Otto           Arzis       14            something",
        "Woltdamm        Jakob          Tarutino    2             something",
    ])
    assert is_columnar_register(doc) is False


# ----------------------------------------------------------------------
# MARR: the marriage register (T01 -- detection and row parsing)
# ----------------------------------------------------------------------

# Synthetic fixture, same shape as bess/arcis/link/arc193ma.txt: one
# marriage per row -- groom, bride, date, place -- with both name columns
# stating each spouse's full name. No real personal data.
_MARR_DOC = """Alt Arcis Marriage Records, 1930-1942

Groom Last, First     Date   Year Place     Bride Last, First Film/It Pg Reg Remakrs

Weber, Otto           31 May 1940 Alt Arcis  Mueller, Anna   1198694 74 18  Anna from Sarata
Kessler, Friedrich    7 Oct  1937 Alt Arcis  Braun, Emma     1198694 17 60  Emma from Friedenstal
Schmidt, Jakob        9 Sep  1937 Alt Arcis  Vogt, Ida       1198694 14 49  widow of someone
Dornfeld, Konrad      15 Jun 1938 Neu Arcis  Weber, Lydia    1198694 20 55
Fischer, Georg        21 Apr 1941 Alt Arcis  Klein, Anna     1198694 33 70
"""


def _marr_rows(doc):
    from odessa_tool.registers import _parse_marr_rows

    return _parse_marr_rows(doc)


def test_marr_rows_parse_groom_bride_date_and_place():
    rows = _marr_rows(_MARR_DOC)
    assert len(rows) == 5
    by_groom = {r.groom: r for r in rows}
    row = by_groom["Otto Weber"]
    assert row.bride == "Anna Mueller"
    assert row.marriage_year == "31 May 1940"
    assert row.marriage_place == "Alt Arcis"


def test_marr_every_row_states_both_spouses_and_a_date():
    rows = _marr_rows(_MARR_DOC)
    assert all(r.groom and r.bride for r in rows)
    # A marriage register states no birth data and no parents, so the only
    # recoverable facts are the two spouses and the marriage date/place.
    assert all(r.marriage_year for r in rows)
    assert all(r.marriage_place for r in rows)


def test_marr_place_that_abuts_the_bride_column_is_not_merged_into_the_name():
    # The fixed-width trap MARR shares with REG-FM: a place that fills its
    # column abuts the bride column with a single space, so a naive 2+-space
    # split would glue "Alt Arcis" onto the bride's name. The hybrid column
    # cut must keep them apart.
    rows = _marr_rows(_MARR_DOC)
    brides = {r.bride for r in rows}
    assert "Anna Mueller" in brides
    assert not any("Alt Arcis" in b for b in brides)


FUSED_MARR_BLOCK_DOC = """Alt Arcis Marriage Records (synthetic)

Groom Last, First     Date   Year Place     Bride Last, First Film/It Pg Reg Remakrs

Weber, Wilhelm        1 Mar  1850 Alt Arcis  Klein, Anna       1198694 71 18
Weber, Wilehelm      16 Aug 1875 Alt Arcis  Klein, Anna       1198694 71 22
Weber, Jakob          7 Oct  1937 Alt Arcis  Klein, Rosine     1198694 17 60
Weber, Georg         21 Apr 1941 Neu Arcis  Braun, Emma       1198694 33 70
Kessler, Friedrich    9 Sep  1937 Alt Arcis  Vogt, Ida         1198694 14 49
"""


def test_a_marriage_block_stating_one_groom_with_name_drift_resolves_to_one_identity():
    """Quick task 18, the extraction-path half of the collapse proof: the real
    register block states the same couple three times with one-letter
    groom-name drift and contradictory dates. Both subject-matching rows are
    emitted as MarriageFacts (INV-01: one per stated record), but after the
    curated given-name group both grooms resolve to ONE identity key -- so
    the graph can never receive the drifted row as a second person."""
    from odessa_tool.extraction import split_full_name
    from odessa_tool.normalization import person_identity_key

    result = _facts(FUSED_MARR_BLOCK_DOC, "Anna", "Klein")
    assert len(result.marriages) == 2
    keys = []
    for fact in result.marriages:
        given, surname = split_full_name(fact.spouse_a)
        keys.append(person_identity_key(given, surname, load_variant_table()))
    assert keys[0] == keys[1]
    assert keys[0].given == normalize_name("Wilhelm")
    # and the drifted and canonical spellings each keep their own provenance
    assert {f.spouse_a for f in result.marriages} == {"Wilhelm Weber", "Wilehelm Weber"}
    assert {f.marriage_year for f in result.marriages} == {"1 Mar 1850", "16 Aug 1875"}


def test_a_reg_fm_register_does_not_parse_as_marr():
    # A Father+Mother header names no Groom/Bride columns, so the MARR
    # parser returns nothing for it -- the two families never overlap.
    assert _marr_rows(_DOC) == []


def test_prose_does_not_parse_as_marr():
    assert _marr_rows("Otto Weber married Anna Mueller in 1922.") == []


def test_a_marr_row_cannot_be_mutated():
    # D-08: the memoized _parse_marr_rows hands the same _MarriageRow to
    # every subject who reads the document, so a future write must fail
    # loudly rather than leak one subject's reading into another's.
    from odessa_tool.registers import _MarriageRow

    row = _MarriageRow(
        groom="Otto Weber", bride="Anna Mueller",
        marriage_year="31 May 1940", marriage_place="Alt Arcis", raw="x",
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        row.bride = "Someone Else"


# ---------------------------------------------------------------------------
# MARR MarriageFact emission (T02 -- through the register_facts seam)
# ---------------------------------------------------------------------------


def test_marr_emits_a_marriage_fact_when_the_subject_is_the_groom():
    r = _facts(_MARR_DOC, "Otto", "Weber")
    assert len(r.marriages) == 1
    mf = r.marriages[0]
    assert mf.spouse_a == "Otto Weber"
    assert mf.spouse_b == "Anna Mueller"
    assert mf.marriage_year == "31 May 1940"
    assert mf.marriage_place == "Alt Arcis"


def test_marr_emits_a_marriage_fact_when_the_subject_is_the_bride():
    r = _facts(_MARR_DOC, "Anna", "Mueller")
    assert len(r.marriages) == 1
    mf = r.marriages[0]
    assert {mf.spouse_a, mf.spouse_b} == {"Otto Weber", "Anna Mueller"}
    assert mf.marriage_year == "31 May 1940"
    assert mf.marriage_place == "Alt Arcis"


def test_marr_emits_no_marriage_for_a_subject_who_is_neither_spouse():
    # INV-01: only rows whose groom or bride is the subject are emitted -- a
    # subject who appears in neither spouse column gets no marriage, so the
    # whole register is not replayed as one marriage per visiting subject.
    r = _facts(_MARR_DOC, "Konrad", "Kessler")
    assert r.marriages == []


def test_marr_marriage_fact_carries_the_matched_row_as_evidence():
    # R036: the MarriageFact cites the matched row's own line, so the
    # exported marriage provenance resolves to the row verbatim.
    r = _facts(_MARR_DOC, "Otto", "Weber")
    mf = r.marriages[0]
    assert "Weber, Otto" in mf.evidence_snippet
    assert "Mueller, Anna" in mf.evidence_snippet
    # The snippet is a verbatim substring of the document text.
    assert mf.evidence_snippet.strip() in _MARR_DOC


def test_marr_subject_matching_goes_through_the_variant_table():
    # A marriage register spells the bride "Magdalene" while the family
    # sheets that named her as the crawl subject spell her "Magdalena".
    # Matching must go through the variant table, exactly as the REG-FM
    # subject match does.
    doc = "\n".join([
        "Alt Arcis Marriage Records",
        "",
        "Groom Last, First     Date   Year Place     Bride Last, First Film/It Pg Reg",
        "Weber, Otto           31 May 1940 Alt Arcis  Steinmark, Magdalene 1198694 74 18",
        "Kessler, Friedrich    7 Oct  1937 Alt Arcis  Braun, Emma         1198694 17 60",
        "Schmidt, Jakob        9 Sep  1937 Alt Arcis  Vogt, Ida           1198694 14 49",
        "Dornfeld, Konrad      15 Jun 1938 Neu Arcis  Weber, Lydia        1198694 20 55",
        "Fischer, Georg        21 Apr 1941 Alt Arcis  Klein, Anna         1198694 33 70",
    ])
    r = _facts(doc, "Magdalena", "Steinmark")
    assert len(r.marriages) == 1
    assert r.marriages[0].spouse_b == "Magdalene Steinmark"


# ---------------------------------------------------------------------------
# REG-P: the register with a single "Parents" column (T01 -- detection and
# Parents-cell parsing)
# ---------------------------------------------------------------------------

# Synthetic fixture, same shape as stpete/gluc/link/gluc188b.txt: one row
# per person -- name, date, place, and a single free-text "Parents" cell.
# The parents cells below exercise the encodings the survey documents
# (docs/vital_record_formats.md section 2, REG-P). No real personal data.
_REG_P_DOC = """Neudorf Birth Records, 1880-1890

Last, First                   Date   Year Place         Parents                   Film/It   Pge
Weber, Christina              18 Oct 1883 Neudorf       Johann Georg              2766533/1 14
Kessler, Karolina             30 Nov 1881 Neudorf       Friedrich/Karolina Klein  2766533/1 14
Fischer, Johann               16 Apr 1885 Klein Neudorf Otto/Eva Sauer            2766533/1 14
Dornfeld, Heinrich            8 May  1878 Bergdorf      Friedrich A./Rosina Sauer 2766533/1 14
Braun, Lydia                  20 Oct 1883 Neudorf       Klein, Otto, Sauer, Anna  2766533/1 14
Vogt, Georg                   15 Jun 1881 Neudorf                                 2766533/1 14
"""


def _reg_p_rows(doc):
    from odessa_tool.registers import _parse_reg_p_rows

    return _parse_reg_p_rows(doc)


def test_reg_p_header_is_detected_as_the_single_parents_column():
    rows = _reg_p_rows(_REG_P_DOC)
    assert len(rows) == 6


def test_reg_p_name_date_and_place_parse():
    rows = _reg_p_rows(_REG_P_DOC)
    by_surname = {r.surname: r for r in rows}
    row = by_surname["Fischer"]
    assert row.given == "Johann"
    assert row.birth_year == "16 Apr 1885"
    assert row.birth_place == "Klein Neudorf"


def test_reg_p_slash_form_splits_father_from_mother():
    rows = _reg_p_rows(_REG_P_DOC)
    row = {r.surname: r for r in rows}["Fischer"]
    # "Otto/Eva Sauer": father is a given name (surname implied), mother
    # states her given name and maiden surname.
    assert row.father == "Otto"
    assert row.mother == "Eva Sauer"


def test_reg_p_slash_form_mother_keeps_given_surname_order():
    rows = _reg_p_rows(_REG_P_DOC)
    row = {r.surname: r for r in rows}["Kessler"]
    # "Friedrich/Karolina Klein": the mother side is given/surname order.
    assert row.father == "Friedrich"
    assert row.mother == "Karolina Klein"


def test_reg_p_two_bare_words_are_ambiguous_and_yield_no_parents():
    rows = _reg_p_rows(_REG_P_DOC)
    row = {r.surname: r for r in rows}["Weber"]
    # "Johann Georg" could be father given+surname or father+mother; without
    # a separator it cannot be split honestly, so no parents are recovered.
    assert row.father == ""
    assert row.mother == ""


def test_reg_p_comma_form_recovers_mother_and_withholds_father():
    rows = _reg_p_rows(_REG_P_DOC)
    row = {r.surname: r for r in rows}["Braun"]
    # "Klein, Otto, Sauer, Anna": the mother's maiden surname is stated
    # outright (recovered as "Anna Sauer"); the father's stated surname may
    # differ from the child's, so it is withheld rather than guessed at.
    assert row.father == ""
    assert row.mother == "Anna Sauer"


def test_reg_p_blank_parents_cell_yields_no_parents():
    rows = _reg_p_rows(_REG_P_DOC)
    row = {r.surname: r for r in rows}["Vogt"]
    assert row.father == ""
    assert row.mother == ""


def test_reg_p_parents_cell_negative_shapes_yield_nothing():
    # Multi-slash, empty sides, a wrong comma arity, and the h:/w: spouse
    # prefix are ambiguous or name a spouse rather than a parent, and must
    # yield no parents (failing closed).
    from odessa_tool.registers import _parse_reg_p_parents

    for cell in (
        "Friedrich/Georg/Eva",  # multi-slash
        "/Eva Sauer",            # empty father side
        "Friedrich/",            # empty mother side
        "h: Georg",              # spouse prefix, not a parent
        "Klein, Otto, Sauer",     # three comma fields, not four
        "Klein, Otto, Sauer, Anna, more",  # five comma fields
    ):
        assert _parse_reg_p_parents(cell) == ("", ""), cell


def test_a_reg_fm_register_does_not_parse_as_reg_p():
    # A Father+Mother header names no single Parents column, so the REG-P
    # parser returns nothing for it -- the two families never overlap.
    assert _reg_p_rows(_DOC) == []


def test_prose_does_not_parse_as_reg_p():
    assert _reg_p_rows("Otto Weber was born in 1900.") == []


def test_a_reg_p_row_cannot_be_mutated():
    # D-08: the memoized _parse_reg_p_rows hands the same _RegPRow to every
    # subject who reads the document, so a future write must fail loudly
    # rather than leak one subject's reading into another's.
    from odessa_tool.registers import _RegPRow

    row = _RegPRow(
        surname="Fischer", given="Johann", birth_year="16 Apr 1885",
        birth_place="Klein Neudorf", father="Friedrich", mother="Eva Sauer",
        raw="x",
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        row.father = "Someone Else"


# REG-P emission (T02): parent-child facts with the implied-surname rule
# ---------------------------------------------------------------------------


def _reg_p_facts(given, surname):
    return register_candidates(_REG_P_DOC, given, surname, _URL)


def test_reg_p_single_word_father_emits_an_implied_surname_edge():
    # "Otto/Eva Sauer": the father is a single given name, so his surname
    # is implied by the family and the edge carries a distinguishing note.
    r = _reg_p_facts("Johann", "Fischer")
    pcfs = [p for p in r.parent_child_facts if p.child_name == "Johann Fischer"]
    fathers = [p for p in pcfs if p.parent_name == "Otto Fischer"]
    assert fathers, "a single-word father emits an edge with the child's surname"
    edge = fathers[0]
    assert "\n" not in edge.evidence_snippet
    assert "(father's surname inferred" not in edge.evidence_snippet
    assert edge.evidence_note == "(father's surname inferred from the family surname)"


def test_reg_p_two_word_father_emits_nothing():
    # "Friedrich A./Rosina Sauer": the father cell is two words (a given
    # name plus an initial) -- ambiguous, so no father edge (INV-02); the
    # mother is still emitted.
    r = _reg_p_facts("Heinrich", "Dornfeld")
    fathers = [p.parent_name for p in r.parent_child_facts if p.child_name == "Heinrich Dornfeld"]
    assert not any(n.startswith("Friedrich") for n in fathers)
    assert "Rosina Sauer" in fathers


def test_reg_p_mother_uses_stated_maiden_surname_without_inference():
    # The mother states her maiden surname outright, so nothing is inferred
    # and no inference note rides the edge.
    r = _reg_p_facts("Johann", "Fischer")
    mothers = [
        p for p in r.parent_child_facts
        if p.child_name == "Johann Fischer" and p.parent_name == "Eva Sauer"
    ]
    assert mothers
    assert mothers[0].evidence_note == ""


def test_reg_p_comma_form_emits_the_mother_only():
    # "Klein, Otto, Sauer, Anna": the comma form states the father's
    # surname (which may differ from the child's), so he is withheld and
    # only the mother's stated maiden surname is emitted.
    r = _reg_p_facts("Lydia", "Braun")
    parents = {p.parent_name for p in r.parent_child_facts if p.child_name == "Lydia Braun"}
    assert parents == {"Anna Sauer"}


def test_reg_p_only_the_subject_row_emits_facts():
    # INV-01: a whole register is not replayed as facts per visiting
    # subject -- only the subject's own row emits parent-child facts.
    r = _reg_p_facts("Johann", "Fischer")
    child_names = {p.child_name for p in r.parent_child_facts}
    assert child_names == {"Johann Fischer"}


def test_reg_p_emits_the_child_person_fact_with_birth_data():
    r = _reg_p_facts("Johann", "Fischer")
    child = next(f for f in r.person_facts if f.raw_name == "Johann Fischer")
    assert child.birth_year == "16 Apr 1885"
    assert child.birth_place == "Klein Neudorf"


def test_reg_p_two_bare_words_yield_no_parent_edges():
    # "Johann Georg" cannot be split honestly, so the child is still
    # recorded (INV-03) but no parent edge is fabricated.
    r = _reg_p_facts("Christina", "Weber")
    assert any(f.raw_name == "Christina Weber" for f in r.person_facts)
    assert not any(p.child_name == "Christina Weber" for p in r.parent_child_facts)


# ---------------------------------------------------------------------------
# S03 T01: offline re-export proof -- MARR and REG-P facts emit through the
# real crawl/orchestrator with per-fact provenance (document URL + matched
# row). The transport is stubbed (offline, structurally no live request),
# matching the cache-only re-export's zero-live-request guarantee, and the
# fixtures are the same invented names the seam-level tests above use
# (INV-05: no real personal data).
# ---------------------------------------------------------------------------

_MARR_URL = "https://example.invalid/marr_register.txt"
_REG_P_URL = "https://example.invalid/reg_p_register.txt"


def _run_crawl(monkeypatch, given, surname, documents):
    """Drive the real orchestrator over stubbed transport (offline)."""
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None
    ):
        if (g, s) == (given, surname):
            return [SearchHit(document_url=url, snippet=text) for url, text in documents.items()]
        return []

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=given,
        surname=surname,
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, logging.getLogger("test_registers_offline"))


def test_marr_marriage_emits_with_row_provenance_through_the_orchestrator(monkeypatch):
    doc = load_fixture("document_marr_register.txt")
    graph = _run_crawl(monkeypatch, "Otto", "Weber", {_MARR_URL: doc})

    recorded = graph.recorded_marriages()
    assert len(recorded) == 1
    a_id, b_id, year, place, prov = recorded[0]
    assert (year, place) == ("31 May 1940", "Alt Arcis")
    names = {graph.get_person(pid).display_name() for pid in (a_id, b_id)}
    assert names == {"Otto Weber", "Anna Mueller"}
    # R036/R031: both marriage fields cite the MARR document and the matched
    # register row verbatim -- the same row that states the event.
    row = next(l for l in doc.splitlines() if l.startswith("Weber, Otto"))
    assert prov["marriage_year"] == FactSource(_MARR_URL, row.rstrip())
    assert prov["marriage_place"] == FactSource(_MARR_URL, row.rstrip())


def test_reg_p_parent_facts_emit_with_row_provenance_through_the_orchestrator(monkeypatch):
    doc = load_fixture("document_reg_p_register.txt")
    graph = _run_crawl(monkeypatch, "Johann", "Fischer", {_REG_P_URL: doc})

    johann = next(p for p in graph.people() if p.display_name() == "Johann Fischer")
    # The register row states his birth data; the winning facts cite the row.
    assert johann.birth_year == "16 Apr 1885"
    assert johann.birth_place == "Klein Neudorf"
    row = next(l for l in doc.splitlines() if l.startswith("Fischer, Johann"))
    assert johann.fact_provenance["birth_year"] == FactSource(_REG_P_URL, row.rstrip())
    assert johann.fact_provenance["birth_place"] == FactSource(_REG_P_URL, row.rstrip())

    # Both parents become people: the father's surname is implied by the
    # family, the mother's maiden surname is stated outright.
    names = {p.display_name() for p in graph.people()}
    assert "Otto Fischer" in names
    assert "Eva Sauer" in names

    parents_of_johann = {
        graph.get_person(rel.person_a).display_name()
        for rel in graph.relationships()
        if rel.type == "parent-child"
        and graph.get_person(rel.person_b).display_name() == "Johann Fischer"
    }
    assert parents_of_johann == {"Otto Fischer", "Eva Sauer"}


# ---------------------------------------------------------------------------
# S02: month-only date tokens ("Nov 1883 Sarata") must not leak into place
# ---------------------------------------------------------------------------
#
# All three register families (REG-FM, MARR, REG-P) join their Date/Year/
# Place columns into one when-blob and then split date from place. A blob
# with a month and a year but no day used to leave the month in the place
# ("Nov Sarata"); the date kept only the year. The split is now shared by
# ``_date_and_place`` and strips a month-only token from the place while
# keeping it in the date.

_MARR_MONTH_ONLY_DOC = """Alt Arcis Marriage Records, 1930-1942

Groom Last, First     Date   Year Place     Bride Last, First Film/It Pg Reg Remakrs

Weber, Otto           Nov    1940 Alt Arcis  Mueller, Anna   1198694 74 18  Anna from Sarata
Kessler, Friedrich    7 Oct  1937 Alt Arcis  Braun, Emma     1198694 17 60  Emma from Friedenstal
Schmidt, Jakob        9 Sep  1937 Alt Arcis  Vogt, Ida       1198694 14 49  widow of someone
Dornfeld, Konrad      15 Jun 1938 Neu Arcis  Weber, Lydia    1198694 20 55
Fischer, Georg        21 Apr 1941 Alt Arcis  Klein, Anna     1198694 33 70
"""

_REG_P_MONTH_ONLY_DOC = """Neudorf Birth Records, 1880-1890

Last, First                   Date   Year Place         Parents                   Film/It   Pge
Weber, Christina              Nov    1883 Sarata        Johann Georg              2766533/1 14
Kessler, Karolina             30 Nov 1881 Neudorf       Friedrich/Karolina Klein  2766533/1 14
Fischer, Johann               16 Apr 1885 Klein Neudorf Otto/Eva Sauer            2766533/1 14
Dornfeld, Heinrich            8 May  1878 Bergdorf      Friedrich A./Rosina Sauer 2766533/1 14
Braun, Lydia                  20 Oct 1883 Neudorf       Klein, Otto, Sauer, Anna  2766533/1 14
Vogt, Georg                   15 Jun 1881 Neudorf                                 2766533/1 14
"""


def test_reg_fm_month_only_date_keeps_the_month_in_the_date_not_the_place():
    # The committed synthetic corpus fixture: "Tannberg, Alexander Nov 1883
    # Sarata". The month belongs to the date; the place is the village.
    doc = load_fixture("relationship_identity/month_only_date_register.txt")
    from odessa_tool.registers import _parse_rows

    alexander = next(r for r in _parse_rows(doc) if r.given == "Alexander")
    assert alexander.birth_year == "Nov 1883"
    assert alexander.birth_place == "Sarata"

    # A day+month row in the same document keeps its byte-identical shape.
    lydia = next(r for r in _parse_rows(doc) if r.given == "Lydia")
    assert lydia.birth_year == "18 Oct 1883"
    assert lydia.birth_place == "Neu Arcis"


def test_marr_month_only_date_keeps_the_month_in_the_date_not_the_place():
    rows = _marr_rows(_MARR_MONTH_ONLY_DOC)
    otto = next(r for r in rows if r.groom == "Otto Weber")
    assert otto.marriage_year == "Nov 1940"
    assert otto.marriage_place == "Alt Arcis"


def test_reg_p_month_only_date_keeps_the_month_in_the_date_not_the_place():
    rows = _reg_p_rows(_REG_P_MONTH_ONLY_DOC)
    christina = next(r for r in rows if r.given == "Christina")
    assert christina.birth_year == "Nov 1883"
    assert christina.birth_place == "Sarata"


def test_month_only_date_without_a_place_leaves_the_place_unaffected():
    from odessa_tool.registers import _date_and_place

    # No place token at all: the date gains the month, the place stays None.
    assert _date_and_place("Sep 1881") == ("Sep 1881", None)


def test_a_normal_day_month_year_place_row_keeps_its_current_result():
    from odessa_tool.registers import _date_and_place

    # Day+month+year behavior is unchanged by the month-only strip.
    assert _date_and_place("23 Jun 1926 Olonesti") == ("23 Jun 1926", "Olonesti")


def test_a_place_beginning_with_a_month_word_is_not_stripped():
    from odessa_tool.registers import _date_and_place

    # "Marchfeld" starts with the month word "March" but is one word, so
    # the month token (which requires a word boundary after it) must not
    # consume it. Same for the "Marburg"/"Janow" shape.
    assert _date_and_place("Sep 1881 Marchfeld") == ("Sep 1881", "Marchfeld")
    assert _date_and_place("1883 Marburg") == ("1883", "Marburg")


def test_a_when_blob_without_a_year_still_yields_no_date():
    from odessa_tool.registers import _date_and_place

    # Degenerate when-blobs fail closed: no date is fabricated, and a
    # place-only or empty blob never raises. The place is whatever non-date
    # text remains.
    assert _date_and_place("") == (None, None)
    assert _date_and_place("Sarata") == (None, "Sarata")
    assert _date_and_place("Nov Sarata") == (None, "Sarata")
    assert _date_and_place("1883") == ("1883", None)


# ----------------------------------------------------------------------
# MARR fused when-columns (single-space header labels)
# ----------------------------------------------------------------------
#
# Regression battery for the register family whose headers write adjacent
# labels with a single space ("Date   Year Bride Last, First"): the merged
# label put the year inside the spouse cell, which fused it into the exported
# name ("Given 1875"), and the merged "Pge Place" label read the register
# page as the marriage place. Synthetic fixtures mirror the three observed
# header shapes; surnames are the fixture lexicon, never real families.


FUSED_YEAR_BRIDE_DOC = (
    "Neu Arcis Marriage Records, 1835-1880 (synthetic)\n"
    "\n"
    "Groom Last, First        Date   Year Bride Last, First             Film/It   Pge Place     Remarks\n"
    "\n"
    "Weber, Otto              1 Mar  1850 Braun, Emma                   1198694   71            1st Wife\n"
    "Weber, Otto              16 Aug 1875 Mueller, Anna                 1198694   71            2nd Wife\n"
    "Kessler, Konrad          21 Nov 1891 Vogt, Ida                     1198695   188 Alt Arcis\n"
    "Kessler, Jakob           9 Sep  1937 Braun, Emma                   1198695   44            widow\n"
    "Schmidt, Georg           21 Apr 1941 Klein, Anna                   1198695   70"
)

FUSED_YEAR_PLACE_BRIDE_DOC = (
    'Alt Arcis Marriage Records, 1835-1861 (synthetic)\n'
    '\n'
    'Groom Last, First      Date   Year Marr Place Bride Last, First               Film/It   Pg  Reg Remarks\n'
    '\n'
    'Weber, Friedrich       4 May  1840 Alt Arcis  Vogt, Christine                 1198694/1 54  4\n'
    'Weber, Friedrich       19 Oct 1850 Vogt, Henrietta                            1198694/1 40  55\n'
    'Kessler, Jakob         7 Oct  1937 Neu Arcis  Mueller, Christiana             1198695/2 17  60\n'
    'Kessler, Jakob         9 Sep  1937 Alt Arcis  Braun, Emma                     1198695/2 14  49\n'
    'Schmidt, Konrad        15 Jun 1938 Neu Arcis  Weber, Lydia                    1198695/2 20  55'
)
FUSED_YEAR_BRIDE_NO_PLACE_DOC = (
    "Neu Sarata Marriage Records (synthetic)\n"
    "\n"
    "Groom                          Date   Year Bride                           Film_It   Page Reg Remarks\n"
    "\n"
    "Dornfeld, Christian            29 Jan 1920 Vogt, Ida                       1198618/6 33   11\n"
    "Dornfeld, Christian            18 Mar 1921 Klein, Elisabeth                1198618/6 37   28\n"
    "Fischer, Heinrich              18 Mar 1921 Vogt, Johanna                   1198618/7 29   14\n"
    "Fischer, Heinrich              30 May 1922 Vogt, Ida                       1198618/7 40   19\n"
    "Fischer, Wilhelm               30 May 1922 Klein, Rosina                   1198618/7 41   21"
)


def test_a_fused_year_bride_header_keeps_the_year_out_of_the_spouse_names():
    """arc186mb shape: "Year Bride Last, First" is ONE header token (the
    single-space adjacency), so the spouse cut starts at the year and the
    data rows glue year-to-surname ("... 1 Mar 1850 Braun, Emma ..."). The
    fused year peels off the spouse cell into the marriage date instead of
    the exported name, and the provenance-fused "Pge Place" label reads the
    register page as provenance (page dropped, never a place)."""
    from odessa_tool.registers import _parse_marr_rows

    rows = _parse_marr_rows(FUSED_YEAR_BRIDE_DOC)
    assert len(rows) == 5
    for r in rows:
        assert not any(c.isdigit() for c in r.groom + r.bride)
    assert {(r.groom, r.bride) for r in rows} == {
        ("Otto Weber", "Emma Braun"),
        ("Otto Weber", "Anna Mueller"),
        ("Konrad Kessler", "Ida Vogt"),
        ("Jakob Kessler", "Emma Braun"),
        ("Georg Schmidt", "Anna Klein"),
    }
    assert {(r.groom, r.bride): r.marriage_year for r in rows}[("Otto Weber", "Anna Mueller")] == "16 Aug 1875"
    assert {(r.groom, r.bride): r.marriage_year for r in rows}[("Otto Weber", "Emma Braun")] == "1 Mar 1850"
    assert {(r.groom, r.bride): r.marriage_year for r in rows}[("Konrad Kessler", "Ida Vogt")] == "21 Nov 1891"
    # the "Pge Place" band: page-only bands leave no place, a page+place
    # band keeps the place
    assert {(r.groom, r.bride): r.marriage_place for r in rows}[("Otto Weber", "Emma Braun")] is None
    assert {(r.groom, r.bride): r.marriage_place for r in rows}[("Konrad Kessler", "Ida Vogt")] == "Alt Arcis"


def test_a_fused_year_place_bride_header_peels_year_and_place():
    """arc183mb shape: "Year Marr Place Bride Last, First" is one label, so
    the spouse cell carries "<year> <place>  <Surname, Given>" and the
    un-fixed reading fused both into the name ("Christine 1840 Alt Arcis").
    The year peels into the date, the place peels off before the surname's
    comma token, and a row whose place column is empty peels nothing."""
    from odessa_tool.registers import _parse_marr_rows

    rows = _parse_marr_rows(FUSED_YEAR_PLACE_BRIDE_DOC)
    assert len(rows) == 5
    assert rows[0].bride == "Christine Vogt"
    assert rows[0].marriage_year == "4 May 1840"
    assert rows[0].marriage_place == "Alt Arcis"
    assert rows[1].bride == "Henrietta Vogt"
    assert rows[1].marriage_year == "19 Oct 1850"
    assert rows[1].marriage_place is None
    for r in rows:
        assert not any(c.isdigit() for c in r.groom + r.bride)


def test_a_fused_year_bride_header_with_no_place_column_fabricates_nothing():
    """neu-sarm shape: "Year Bride" is one label and no Place column exists;
    the year peels into the date and the place stays None (never guessed)."""
    from odessa_tool.registers import _parse_marr_rows

    rows = _parse_marr_rows(FUSED_YEAR_BRIDE_NO_PLACE_DOC)
    assert len(rows) == 5
    assert rows[0].bride == "Ida Vogt"
    assert rows[0].marriage_year == "29 Jan 1920"
    assert rows[0].marriage_place is None
    assert rows[1].bride == "Elisabeth Klein"
    assert rows[1].marriage_year == "18 Mar 1921"


def test_a_clean_spouse_label_peels_nothing():
    """The existing clean MARR shape ("...    Bride Last, First ...") shares
    no fused label: its spouse cells must read exactly as before, so the
    peel marker (a when word inside the spouse label) cannot over-trigger."""
    from odessa_tool.registers import _parse_marr_rows

    rows = _marr_rows(_MARR_DOC)
    by_groom = {r.groom: r for r in rows}
    row = by_groom["Otto Weber"]
    assert row.bride == "Anna Mueller"
    assert row.marriage_year == "31 May 1940"
    assert row.marriage_place == "Alt Arcis"

