"""R015 at the extraction layer: every PersonFact a family sheet or a
register emits carries its document URL and the matched source row's own
text per supplied field, and the same-document ``facts_by_key`` merge
keeps per-field evidence first-wins -- a fact merged from two rows never
attributes one row's text to the other row's fields (never fabricated
attribution).

Every name and document below is synthetic (INV-05); the register
literal is the same reviewed synthetic shape tests/test_registers.py
commits for the REG-FM format.
"""

from odessa_tool.extraction import extract_relatives
from odessa_tool.registers import register_candidates

_URL = "https://example.invalid/fact_provenance_sheet.txt"

# One labeled row and one children-continuation row per person: each is
# that person's own source line in this format.
_HUSBAND_LINE = (
    "husband:   Brenner        Johann            5 Mar 1875 Sterbweideenstal            d. 1923 in Sterbweideenstal"
)
_WIFE_LINE = "wife:      Keller         Maria             1880 Neu Arzis"
_CHILD_LINE = "children:                 Otto              1902 Sterbweideenstal"

_SHEET = "\n".join([_HUSBAND_LINE, _WIFE_LINE, _CHILD_LINE])


def _facts(doc, given, surname, url=_URL):
    return extract_relatives(doc, given, surname, url)


def test_family_sheet_fact_carries_document_url_and_its_own_row_text():
    result = _facts(_SHEET, "Maria", "Keller")
    maria = next(f for f in result.person_facts if f.raw_name == "Maria Keller")
    assert maria.document_url == _URL
    # The wife row states birth place and (via the label) sex -- each
    # cites the wife's own line, not the husband's or the child's.
    assert maria.evidence["birth_year"] == _WIFE_LINE
    assert maria.evidence["birth_place"] == _WIFE_LINE
    assert maria.evidence["sex"] == _WIFE_LINE
    # The row states no death, so the fact cites nothing for it -- an
    # absent key, not an empty string.
    assert "death_year" not in maria.evidence


def test_each_field_cites_the_row_that_supplied_it():
    result = _facts(_SHEET, "Maria", "Keller")
    johann = next(f for f in result.person_facts if f.raw_name == "Johann Brenner")
    # The husband row supplies the birth AND the death remark, so both
    # cite the husband's own line.
    assert johann.evidence["birth_year"] == _HUSBAND_LINE
    assert johann.evidence["death_year"] == _HUSBAND_LINE
    assert johann.evidence["sex"] == _HUSBAND_LINE
    # ...and never the wife's line.
    assert all(text != _WIFE_LINE for text in johann.evidence.values())
    # A children-list row is its own source line, label included.
    otto = next(f for f in result.person_facts if f.raw_name == "Otto Brenner")
    assert otto.evidence["birth_year"] == _CHILD_LINE


# The same person named in two sheets of one document: once as a bare
# child in their parents' sheet (no sex on a children row) and again as
# "husband:" in their own marriage record (sex + death). The
# facts_by_key merge must keep each field's evidence first-wins -- the
# child row's birth text stays the child row's, the husband row's sex
# and death text stay the husband row's.
_TWO_BLOCK_DOC = "\n".join(
    [
        # The child row: supplies birth only.
        "husband:   Brenner        Sterbweiderich         1 Mar 1850 Sterbweideenstal            d. 1910 in Sterbweideenstal",
        "wife:      Keller         Katharina         22 Sep 1855 Neu Arzis",
        "children:                 Otto              1902 Sterbweideenstal",
        # Blank line separates the two sheets so _segment_family_group_sheets
        # parses them as distinct blocks and the facts_by_key merge can
        # consolidate Otto's two rows into one PersonFact.
        "",
        # The own-marriage sheet: supplies sex and death for the same person.
        "husband:   Brenner        Otto              1902 Sterbweideenstal            d. 1955",
        "wife:      Weber          Anna              1910 Neu Arzis",
    ]
)
_CHILD_ROW = _TWO_BLOCK_DOC.splitlines()[2]
_HUSBAND_ROW = _TWO_BLOCK_DOC.splitlines()[4]  # shifted by the blank line at index 3


def test_same_document_merge_keeps_per_field_evidence_first_wins():
    result = _facts(_TWO_BLOCK_DOC, "Otto", "Brenner")
    otto_facts = [f for f in result.person_facts if f.raw_name == "Otto Brenner"]
    assert len(otto_facts) == 1, "the two rows name the same person and merge into one fact"
    merged = otto_facts[0]
    assert merged.birth_year == "1902"
    assert merged.death_year == "1955"
    assert merged.sex == "M"
    # Birth cites the child row (first-seen); death and sex cite the
    # husband row -- the only row that supplied them.
    assert merged.evidence["birth_year"] == _CHILD_ROW
    assert merged.evidence["death_year"] == _HUSBAND_ROW
    assert merged.evidence["sex"] == _HUSBAND_ROW
    assert merged.document_url == _URL


_REG_URL = "https://example.invalid/fact_provenance_register.txt"

_REG_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia              20 Oct 1904 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Pauline            25 Oct 1909 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109
Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8
Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14
"""
_MAGDALENE_ROW = _REG_DOC.splitlines()[4]  # index 3 is the Lydia row; Magdalene is index 4


def _register_facts(given="Magdalene", surname="Steinmark", url=_REG_URL):
    return register_candidates(_REG_DOC, given, surname, url)


def test_register_subject_fact_cites_the_row_it_parsed():
    result = _register_facts()
    magdalene = next(f for f in result.person_facts if f.is_subject)
    assert magdalene.document_url == _REG_URL
    # The register states the subject's birth date and place -- both cite
    # the row's own raw line. It states no sex, so the fact cites none.
    assert magdalene.evidence == {"birth_year": _MAGDALENE_ROW, "birth_place": _MAGDALENE_ROW}
    assert magdalene.evidence_notes == {}


def test_register_parent_sex_fact_cites_the_row_with_the_inference_marker():
    result = _register_facts()
    father = next(f for f in result.person_facts if f.raw_name == "Sterbweiderich Steinmark" and f.sex == "M")
    assert father.document_url == _REG_URL
    # The row IS the evidence for the column-stated sex -- the bare row,
    # a plain substring of the stored text (R-snip). The inference marker
    # the ParentChildFact carries rides separately, display-only.
    assert father.evidence == {"sex": _MAGDALENE_ROW[:400]}
    assert father.evidence_notes == {
        "sex": "(father's surname inferred from the family surname)"
    }


def test_register_mother_sex_fact_cites_the_row_without_the_inference_marker():
    result = _register_facts()
    mother = next(f for f in result.person_facts if f.raw_name == "Christiana Quellenfeld" and f.sex == "F")
    assert mother.document_url == _REG_URL
    # The mother's surname is stated outright -- no inference, no marker.
    assert mother.evidence_notes == {}
    assert mother.evidence == {"sex": _MAGDALENE_ROW}