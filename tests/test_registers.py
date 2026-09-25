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
    pcfs = [p for p in r.parent_child_facts if p.child_name == "Magdalene Steinmark"]
    parents = {p.parent_name for p in pcfs}
    assert "Sterbweiderich Steinmark" in parents
    # R-snip: the inferred father's edge records the bare row as the
    # snippet (a plain substring of the document text) and the inference
    # marker separately, display-only.
    father_edge = next(p for p in pcfs if p.parent_name == "Sterbweiderich Steinmark")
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


# ---------------------------------------------------------------------------
# R004 (D-14/D-16): the Father/Mother columns carry their stated sex
# ---------------------------------------------------------------------------


def test_a_register_father_column_exports_sex_M_and_the_mother_column_sex_F():
    r = _facts(_DOC, "Magdalene", "Steinmark")
    father = next(f for f in r.person_facts if f.raw_name == "Sterbweiderich Steinmark")
    mother = next(f for f in r.person_facts if f.raw_name == "Christiana Quellenfeld")
    assert father.sex == "M"
    assert mother.sex == "F"


def test_a_conventionally_female_name_in_the_father_column_still_exports_sex_M_sex_is_never_inferred_from_a_name():
    # D-16: sex comes from the labelled column, never from the name text.
    # "Katharina" in the Father column still names a father; the mother
    # column's "Christiana" still names a mother. If the two columns ever
    # disagree about two conventionally female names, this test says which
    # one is wrong.
    doc = _DOC.replace("Sterbweiderich ", "Katharina ")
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
        birth_place="Neu Arcis", father="Sterbweiderich", mother="Quellenfeld, Christiana",
        raw="x",
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        row.sex = "F"


def test_parent_person_facts_are_never_marked_as_the_crawl_subject():
    # crawl.py's subject-birth-data reconciliation looks up the one fact
    # with is_subject=True; a parent fact marked as the subject would
    # feed the child's event date into that check.
    r = _facts(_DOC, "Magdalene", "Steinmark")
    father = next(f for f in r.person_facts if f.raw_name == "Sterbweiderich Steinmark")
    mother = next(f for f in r.person_facts if f.raw_name == "Christiana Quellenfeld")
    assert not father.is_subject and not mother.is_subject
    subject_facts = [f for f in r.person_facts if f.is_subject]
    assert [f.raw_name for f in subject_facts] == ["Magdalene Steinmark"]
    assert all(f.sex is None for f in subject_facts)


def test_an_unseparable_collision_withholds_the_parent_person_facts_too():
    # The withholding withholds: no parentage is asserted, so no sex-
    # bearing parent fact may be emitted either -- a parent PersonFact
    # for a document-order-decided parent would be asserting the same
    # thing the withheld ParentChildFact would have.
    r = _facts(_COLLIDING, "Lydia", "Lichtenfeld")
    assert {f.raw_name for f in r.person_facts} == {"Lydia Lichtenfeld"}
    assert not any(f.sex for f in r.person_facts)
    assert not r.parent_child_facts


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
        "Pauline Steinmark", "Sterbweiderich Steinmark", "Christiana Quellenfeld",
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
        "Dornfeld, Sterbweiderich   7 Oct 1937 Alt Arcis Woltdammmann, Emma      1198694 17 60",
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
        "father:    Weber           Gustav           1 Jan 1875 Sterbweideenstal",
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
