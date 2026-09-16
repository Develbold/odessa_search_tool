"""Columnar vital-register extraction (REG-FM: separate Father and
Mother columns).

These are fixed-width tables, not the Koblenz family sheets, and they are
the format behind ~78% of the documents the crawl fetches and discards.
"""

from __future__ import annotations

import dataclasses

import pytest

from odessa_tool.registers import _Row, register_candidates

_URL = "https://example.invalid/arc190ba.txt"

# Real layout, from bess/arcis/link/arc190ba.txt. Column positions matter:
# "Neu Arcis" fills its column, so Place and Father are separated by a
# single space and splitting on runs of 2+ spaces merges them.
_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia              20 Oct 1904 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Pauline            25 Oct 1909 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109
Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8
Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14
"""


def _facts(doc, given, surname, url=_URL):
    return register_candidates(doc, given, surname, url)


def test_columns_survive_a_place_that_fills_its_column():
    # The bug this format defeats: "Neu Arcis" abutting "Sterbweiderich" must
    # not become a person called "Neu Arcis Sterbweiderich".
    r = _facts(_DOC, "Magdalene", "Steinmark")
    magdalene = next(f for f in r.person_facts if f.raw_name == "Magdalene Steinmark")
    assert magdalene.birth_year == "18 Jan 1908"
    assert magdalene.birth_place == "Neu Arcis"


def test_father_surname_is_inferred_from_the_family_surname():
    r = _facts(_DOC, "Magdalene", "Steinmark")
    parents = {p.parent_name for p in r.parent_child_facts if p.child_name == "Magdalene Steinmark"}
    assert "Sterbweiderich Steinmark" in parents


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
Heidegrund, Sterbweiderich        11 Jun  1878 Arzis         Martin          Sonnenberg, Wilhelmine   2884125/2 174
Achternkamp, Daniel           9 Dec  1880 Kloestitz     Sterbweiderich       Quendelbach, Elisabetha  2884125/2 175
Kienweide, Catharina         17 Apr  1872 Teplitz       Georg           Dornweide, Dorothea      2884125/2 176
"""


def test_an_unseparable_same_name_collision_emits_no_parent_links():
    # Both rows match the subject and the existing guards (birth year,
    # birth place) cannot tell them apart, so linking either parent pair
    # would assert a parentage decided by document order.
    r = _facts(_COLLIDING, "Lydia", "Lichtenfeld")
    assert any(f.raw_name == "Lydia Lichtenfeld" for f in r.person_facts), "the person is still recorded"
    assert not r.parent_child_facts, "but no parentage is asserted"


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
        birth_place="Neu Arcis", father="Sterbweiderich", mother="Quellenfeld, Christiana",
        raw="x",
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        row.surname = "Someone Else"
