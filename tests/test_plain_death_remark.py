"""A bare death remark is a death context, never a birth place.

The measured defect: a family-sheet child row whose birth date/place cells
are blank and whose remarks column says only ``died`` slides into the birth
slot (``_split_fields`` collapses the blank column), so the row was exported
as ``birth_place = "died"``.  The same shape exists in columnar registers,
where the when-blob's leftover text became the place.

The parser keeps the verb out of both birth and death *places* and carries it
as a ``DeathContext`` with the honest ``unstated`` war sentinel (the record
names no war).  A dated tail (``died 1890``) stays a dated death; a real place
whose spelling starts with the verb (``Diedenhofen``) stays a place.

INV-05: every name and place below is from ``scripts/scan_personal_data.py``'s
synthetic pool; no real personal data is carried.
"""

from __future__ import annotations

from odessa_tool.extraction import extract_relatives
from odessa_tool.registers import _parse_rows, register_candidates
from odessa_tool.war_death import UNSTATED_WAR

_URL = "https://example.invalid/plain_death_remark.txt"

_FAMILY_SHEET = "\n".join(
    [
        "husband:   Steinmark     Sterbweiderich         1 Jan 1856 Arzis",
        "wife:      Quellenfeld   Christiana        1 Jan 1858 Arzis",
        "children:                 Otto              2 Mar 1880 Neu Arcis",
        "                          Sabine                                  died",
        "",
    ]
)

_REGISTER = "\n".join(
    [
        "Neu Arcis Birth Records, 1900-1920",
        "",
        "Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge",
        "Steinmark, Sabine                             died          Sterbweiderich       Quellenfeld, Christiana 2766533/1 14",
        "Steinmark, Otto              2 Mar  1880 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana 2766533/1 15",
        "Steinmark, Pauline           25 Oct 1909 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana 2766533/1 17",
        "Dornfeld, Jakob              28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109",
        "Kessler, Magdalene           15 Jul 1860 Arzis         Sterbweiderich       Weber, Christina         2766533/1 18",
        "",
    ]
)


def _fact(result, name):
    return next(pf for pf in result.person_facts if pf.raw_name == name)


def test_family_sheet_bare_died_is_a_death_context_not_a_birth_place():
    result = extract_relatives(_FAMILY_SHEET, "Sterbweiderich", "Steinmark", _URL)
    sabine = _fact(result, "Sabine Steinmark")
    assert sabine.birth_place is None
    assert sabine.birth_year is None
    assert sabine.death_context is not None
    assert sabine.death_context.war == UNSTATED_WAR
    assert sabine.death_context.kind == "died"
    assert sabine.death_context.year is None
    assert sabine.evidence["death_context"] == "died"


def test_family_sheet_died_as_child_is_a_death_context():
    doc = _FAMILY_SHEET.replace("died", "died as child")
    result = extract_relatives(doc, "Sterbweiderich", "Steinmark", _URL)
    sabine = _fact(result, "Sabine Steinmark")
    assert sabine.birth_place is None
    assert sabine.death_context is not None
    assert sabine.death_context.kind == "died"


def test_family_sheet_dated_died_tail_is_a_dated_death():
    doc = _FAMILY_SHEET.replace("died", "died 1890")
    result = extract_relatives(doc, "Sterbweiderich", "Steinmark", _URL)
    sabine = _fact(result, "Sabine Steinmark")
    assert sabine.birth_place is None
    assert sabine.death_year == "1890"
    assert sabine.death_context is None


def test_a_real_place_beginning_with_the_verb_is_still_a_place():
    doc = _FAMILY_SHEET.replace("died", "Diedenhofen")
    result = extract_relatives(doc, "Sterbweiderich", "Steinmark", _URL)
    sabine = _fact(result, "Sabine Steinmark")
    assert sabine.birth_place == "Diedenhofen"
    assert sabine.death_context is None


def test_register_when_blob_died_is_a_death_context():
    rows = _parse_rows(_REGISTER)
    sabine = next(row for row in rows if row.given == "Sabine")
    assert sabine.birth_place is None
    assert sabine.death_place is None
    assert sabine.death_context is not None
    assert sabine.death_context.war == UNSTATED_WAR
    assert sabine.death_context.kind == "died"
    assert sabine.death_context_remark == "died"


def test_register_person_fact_carries_the_death_context():
    result = register_candidates(_REGISTER, "Sabine", "Steinmark", _URL)
    sabine = _fact(result, "Sabine Steinmark")
    assert sabine.birth_place is None
    assert sabine.death_context is not None
    assert sabine.death_context.war == UNSTATED_WAR
    assert sabine.evidence["death_context"]


def test_a_spouse_summary_died_is_not_the_childs_death_context():
    doc = "\n".join(
        [
            "husband:   Steinmark     Sterbweiderich         1 Jan 1856 Arzis",
            "wife:      Quellenfeld   Christiana        1 Jan 1858 Arzis",
            "children:                 Otto              2 Mar 1880 Neu Arcis   m. Marta Rehberg, died",
            "",
        ]
    )
    result = extract_relatives(doc, "Sterbweiderich", "Steinmark", _URL)
    otto = _fact(result, "Otto Steinmark")
    assert otto.birth_place == "Neu Arcis"
    assert otto.death_context is None
