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
_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Farndkuhle)

Last, First                   Date   Year Place         Father          Mother               Film/It   Pge
Kessler, Lydia               20 Oct 1902 Neu Arcis     Sterbweiderich       Mueller, Christiana     1766533/1 14
Kessler, Magdalene           18 Jan 1906 Neu Arcis     Sterbweiderich       Mueller, Christiana     1766533/1 14
Kessler, Pauline             25 Oct 1907 Neu Arcis     Sterbweiderich       Mueller, Christiana     1766533/1 14
Hirsch, Jakob                 28 Dec 1859 Neu Arcis     Johann Georg    Brenner, Eva         1766532/1 109
Abermann, Jakob                7 May 1833 Neu Arcis     Jakob           Ahlgrund, Justine        1766532/1 8
Mueller, Christiana              23 Jun 1879 Neu Arcis     Peter                                1766533/1 14
"""


def _facts(doc, given, surname, url=_URL):
    return register_candidates(doc, given, surname, url)


def test_columns_survive_a_place_that_fills_its_column():
    # The bug this format defeats: "Neu Arcis" abutting "Sterbweiderich" must
    # not become a person called "Neu Arcis Sterbweiderich".
    r = _facts(_DOC, "Magdalene", "Kessler")
    magdalene = next(f for f in r.person_facts if f.raw_name == "Magdalene Kessler")
    assert magdalene.birth_year == "18 Jan 1906"
    assert magdalene.birth_place == "Neu Arcis"


def test_father_surname_is_inferred_from_the_family_surname():
    r = _facts(_DOC, "Magdalene", "Kessler")
    parents = {p.parent_name for p in r.parent_child_facts if p.child_name == "Magdalene Kessler"}
    assert "Sterbweiderich Kessler" in parents


def test_mother_keeps_her_own_maiden_surname():
    r = _facts(_DOC, "Magdalene", "Kessler")
    parents = {p.parent_name for p in r.parent_child_facts if p.child_name == "Magdalene Kessler"}
    assert "Christiana Mueller" in parents


def test_a_two_word_father_of_two_given_names_is_refused():
    # "Johann Georg" is two given names, not Given + Surname. Which it is
    # cannot be decided from the row, so no father fact is emitted.
    r = _facts(_DOC, "Jakob", "Hirsch")
    assert any(f.raw_name == "Jakob Hirsch" for f in r.person_facts)
    fathers = {p.parent_name for p in r.parent_child_facts if p.child_name == "Jakob Hirsch"}
    assert not any(n.startswith("Johann") for n in fathers)
    assert "Eva Brenner" in fathers  # the mother is unambiguous and still emitted


def test_only_rows_matching_the_subject_are_emitted():
    r = _facts(_DOC, "Magdalene", "Kessler")
    assert not any(f.raw_name.startswith("Pauline") for f in r.person_facts)


def test_a_blank_father_column_emits_no_father():
    r = _facts(_DOC, "Christiana", "Mueller")
    fathers = {p.parent_name for p in r.parent_child_facts if p.child_name == "Christiana Mueller"}
    assert fathers == {"Peter Mueller"}


# Two different girls, same name, same year, same village, different
# parents -- the collision the existing guards cannot separate.
_COLLIDING = """Paris Birth Records

Last, First                   Date   Year Place         Father          Mother               Film/It   Pge
Vennmuhle, Lydia                  3 Feb  1878 Paris         Johann          Stoik, Euphrosina    1884125/2 171
Vennmuhle, Lydia                 14 Sep  1878 Paris         Wilhelm         Vennlohe, Karolina     1884125/2 172
Vennmuhle, August                 2 Mar  1876 Paris         Johann          Stoik, Euphrosina    1884125/2 173
Farndmuhle, Sterbweiderich             11 Jun  1876 Arzis         Martin          Farndkamp, Wilhelmine  1884125/2 174
Farndhagen, Daniel                9 Dec  1878 Kloestitz     Sterbweiderich       Farndgrund, Elisabetha   1884125/2 175
Farndbruch, Catharina            17 Apr  1870 Teplitz       Georg           Wuzke, Dorothea      1884125/2 176
"""


def test_an_unseparable_same_name_collision_emits_no_parent_links():
    # Both rows match the subject and the existing guards (birth year,
    # birth place) cannot tell them apart, so linking either parent pair
    # would assert a parentage decided by document order.
    r = _facts(_COLLIDING, "Lydia", "Vennmuhle")
    assert any(f.raw_name == "Lydia Vennmuhle" for f in r.person_facts), "the person is still recorded"
    assert not r.parent_child_facts, "but no parentage is asserted"


def test_a_separable_same_name_collision_still_emits_links():
    doc = _COLLIDING.replace("14 Sep  1878 Paris", "14 Sep  1878 Arzis ")
    r = _facts(doc, "Lydia", "Vennmuhle")
    assert r.parent_child_facts, "different birth places are separable, so links are safe"


def test_a_document_whose_columns_cannot_be_trusted_is_refused():
    broken = "Last, First Date Year Father Mother\nBader, Lydia 1878 Johann Stoik, E\n"
    r = _facts(broken, "Lydia", "Vennmuhle")
    assert not r.person_facts and not r.parent_child_facts


def test_subject_matching_goes_through_the_variant_table():
    # A register spells her "Magdalene" while the family sheets that
    # named her as the crawl subject spell her "Magdalena". Matching on
    # the raw spelling would leave the register unable to say anything
    # about the person it is actually about.
    r = _facts(_DOC, "Magdalena", "Kessler")
    assert any(f.raw_name == "Magdalene Kessler" for f in r.person_facts)


def test_a_register_row_cannot_be_mutated():
    # D-08: a memoized _parse_rows (task 2) hands the exact same _Row
    # objects to every subject who reads the document -- not a copy per
    # caller -- so a future edit that writes a field on a shared row
    # (Phase 3's register-column sex work is exactly that shape of edit)
    # must fail loudly at the write instead of leaking one subject's
    # reading into another's.
    row = _Row(
        surname="Kessler", given="Lydia", birth_year="20 Oct 1902",
        birth_place="Neu Arcis", father="Sterbweiderich", mother="Mueller, Christiana",
        raw="x",
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        row.surname = "Someone Else"
