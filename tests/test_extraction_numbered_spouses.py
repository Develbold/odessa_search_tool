"""Tests for numbered-spouse label parsing in family group sheets.

All names are drawn from SYNTHETIC_POOL (scripts/scan_personal_data.py).
Fixture style follows tests/test_extraction_family_sheet_emission.py.

Covers:
  (a) husband:/wife 1:/wife 2:/children: sheet — children block survives
      segmentation with husband and both wives present.
  (b) Both wives emitted as named PersonFacts.
  (c) Two MarriageFacts, each carrying the marriage year from its own
      wife row's remark.
  (d) husband 1:/husband 2: sheet parsed whole.
  (e) mother 2: row named as a person while husband_father/husband_mother/
      wife_father/wife_mother keep their correct assignment.
  (f) Unnumbered single-spouse sheet produces byte-identical results to
      today (regression guard on the property shim).
"""

import pytest

from odessa_tool.extraction import (
    MarriageFact,
    PersonFact,
    _parse_family_group_sheet_block,
    _segment_family_group_sheets,
    extract_relatives,
)

# ---------------------------------------------------------------------------
# Synthetic fixtures
#
# All surnames and given names are in SYNTHETIC_POOL.
# ---------------------------------------------------------------------------

# (a)/(b)/(c): husband + two wives + children
# Each wife row carries its own "m. YYYY" remark so we get two distinct
# MarriageFacts.
MULTI_WIFE_SHEET = (
    "husband:  Quellenfeld      Georg             1848 Sterbweideenstal  d. 1921\n"
    "wife 1:   Dornbrunn        Maria             1850 Arzis        m. 1872\n"
    "wife 2:   Woltdammholz         Anna              1855 Tarutino     m. 1880\n"
    "children: Karl                               1873 Sterbweideenstal\n"
    "          Wilhelm                            1876 Sterbweideenstal\n"
)

# (d): two husbands + one wife
MULTI_HUSBAND_SHEET = (
    "husband 1:  Quellenfeld    Georg             1848 Sterbweideenstal  m. 1870\n"
    "husband 2:  Sommerweide    Sterbweiderich         1852 Tarutino     m. 1885\n"
    "wife:       Dornbrunn      Maria             1855 Arzis\n"
)

# (e): mother 2: row — ordinal >1, so named as person but NOT assigned to
#      either parent_pair, and husband_father/husband_mother/wife_father/
#      wife_mother keep their standard positional assignment.
MOTHER2_SHEET = (
    "husband:  Quellenfeld      Georg             1848 Sterbweideenstal\n"
    "wife:     Dornbrunn        Maria             1850 Arzis\n"
    "father:   Ahornbeck        Adam              1820 Sterbweideenstal\n"
    "mother:   Winteraue        Elisabeth         1823 Arzis\n"
    "mother 2: Silberaue        Katharina         1826 Leipzig\n"
)

# (f): plain unnumbered single-spouse sheet (regression baseline)
PLAIN_SHEET = (
    "husband:  Quellenfeld      Georg             1848 Sterbweideenstal\n"
    "wife:     Dornbrunn        Maria             1850 Arzis        m. 1872\n"
    "children: Karl                               1873 Sterbweideenstal\n"
)

# T02 fixtures: parent-child attribution under ambiguous spouse lists.
# Two husbands + one wife + children -- child edges must go to the wife only.
MULTI_HUSBAND_WITH_CHILDREN_SHEET = (
    "husband 1:  Quellenfeld    Georg             1848 Sterbweideenstal  m. 1870\n"
    "husband 2:  Sommerweide    Sterbweiderich         1852 Tarutino     m. 1885\n"
    "wife:       Dornbrunn      Maria             1855 Arzis\n"
    "children:   Karl                             1871 Sterbweideenstal\n"
    "            Wilhelm                          1874 Sterbweideenstal\n"
)

# Both sides numbered -- no parent edges at all, but children still emitted.
BOTH_NUMBERED_WITH_CHILDREN_SHEET = (
    "husband 1:  Quellenfeld    Georg             1848 Sterbweideenstal\n"
    "husband 2:  Sommerweide    Sterbweiderich         1852 Tarutino\n"
    "wife 1:     Dornbrunn      Maria             1850 Arzis\n"
    "wife 2:     Woltdammholz       Anna              1855 Tarutino\n"
    "children:   Karl                             1873 Sterbweideenstal\n"
    "            Wilhelm                          1876 Sterbweideenstal\n"
)

# Plain single-spouse sheet with two children -- baseline for INV-03 count comparison.
PLAIN_WITH_TWO_CHILDREN_SHEET = (
    "husband:  Quellenfeld      Georg             1848 Sterbweideenstal\n"
    "wife:     Dornbrunn        Maria             1850 Arzis        m. 1872\n"
    "children: Karl                               1873 Sterbweideenstal\n"
    "          Wilhelm                            1876 Sterbweideenstal\n"
)


# ---------------------------------------------------------------------------
# (a) Children block survives segmentation; husband and both wives present
# ---------------------------------------------------------------------------

def test_multi_wife_sheet_segments_as_one_block():
    """A husband:/wife 1:/wife 2:/children: sheet must produce exactly one
    block (not be split at the 'wife 2:' line)."""
    blocks = _segment_family_group_sheets(MULTI_WIFE_SHEET)
    assert len(blocks) == 1, (
        f"Expected 1 block, got {len(blocks)}: {blocks}"
    )
    lines = blocks[0]
    labels = [line.strip().split(":")[0].lower().strip() for line in lines if ":" in line]
    assert "wife 1" in " ".join(labels) or any("wife" in l for l in labels)


def test_multi_wife_sheet_children_present():
    """Children rows must survive into the parsed sheet when wife 2: is present."""
    blocks = _segment_family_group_sheets(MULTI_WIFE_SHEET)
    sheet = _parse_family_group_sheet_block(blocks[0])
    assert sheet is not None
    assert len(sheet.children) == 2, f"Expected 2 children, got {sheet.children}"


def test_multi_wife_sheet_both_wives_in_list():
    """Both wives must appear in sheet.wives after parsing."""
    blocks = _segment_family_group_sheets(MULTI_WIFE_SHEET)
    sheet = _parse_family_group_sheet_block(blocks[0])
    assert sheet is not None
    assert len(sheet.wives) == 2, f"Expected 2 wives, got {sheet.wives}"
    wife_given = {w.given for w in sheet.wives}
    assert "Maria" in wife_given
    assert "Anna" in wife_given


def test_multi_wife_sheet_husband_present():
    """The husband must still be accessible via the .husband property shim."""
    blocks = _segment_family_group_sheets(MULTI_WIFE_SHEET)
    sheet = _parse_family_group_sheet_block(blocks[0])
    assert sheet is not None
    assert sheet.husband.given == "Georg"


# ---------------------------------------------------------------------------
# (b) Both wives emitted as named PersonFacts
# ---------------------------------------------------------------------------

def test_multi_wife_both_wives_as_person_facts_when_subject_is_husband():
    """When the crawl subject is the husband, both wife rows must appear
    in result.person_facts."""
    result = extract_relatives(
        MULTI_WIFE_SHEET, "Georg", "Quellenfeld", "https://example.invalid/doc.txt"
    )
    pf_names = [pf.raw_name for pf in result.person_facts]
    assert any("Maria" in n for n in pf_names), f"wife 1 missing from {pf_names}"
    assert any("Anna" in n for n in pf_names), f"wife 2 missing from {pf_names}"


def test_multi_wife_wife2_is_person_fact_when_subject_is_wife2():
    """When the crawl subject is wife 2, she must appear as is_subject=True."""
    result = extract_relatives(
        MULTI_WIFE_SHEET, "Anna", "Woltdammholz", "https://example.invalid/doc.txt"
    )
    subject_facts = [pf for pf in result.person_facts if pf.is_subject]
    assert subject_facts, "No is_subject PersonFact emitted for wife 2"
    assert any("Anna" in pf.raw_name for pf in subject_facts)


# ---------------------------------------------------------------------------
# (c) Two MarriageFacts, each with its own marriage year
# ---------------------------------------------------------------------------

def test_multi_wife_two_marriage_facts():
    """A husband+two-wives sheet must produce two MarriageFacts."""
    result = extract_relatives(
        MULTI_WIFE_SHEET, "Georg", "Quellenfeld", "https://example.invalid/doc.txt"
    )
    assert len(result.marriages) == 2, (
        f"Expected 2 MarriageFacts, got {len(result.marriages)}: {result.marriages}"
    )


def test_multi_wife_marriage_years_distinct():
    """The two MarriageFacts must carry the marriage year from each wife's
    own remark (1872 and 1880), not the same year repeated."""
    result = extract_relatives(
        MULTI_WIFE_SHEET, "Georg", "Quellenfeld", "https://example.invalid/doc.txt"
    )
    years = {m.marriage_year for m in result.marriages}
    assert "1872" in years, f"wife 1 marriage year missing from {years}"
    assert "1880" in years, f"wife 2 marriage year missing from {years}"


def test_marriage_facts_carry_document_url_and_block_snippet():
    """Every MarriageFact carries its document_url plus the block snippet
    the marriage rows were parsed from (R031: the review index must be
    able to show which response a marriage date came from; D030: a
    marriage is a pair of rows, so the block is the honest granularity
    -- no single row states the pair)."""
    url = "https://example.invalid/doc.txt"
    result = extract_relatives(MULTI_WIFE_SHEET, "Georg", "Quellenfeld", url)
    blocks = _segment_family_group_sheets(MULTI_WIFE_SHEET)
    expected_snippet = "\n".join(blocks[0])[:400]
    assert len(result.marriages) == 2, (
        f"Expected 2 MarriageFacts, got {len(result.marriages)}: {result.marriages}"
    )
    for m in result.marriages:
        assert m.document_url == url
        assert m.evidence_snippet == expected_snippet, (
            f"evidence_snippet mismatch for {m.spouse_a} x {m.spouse_b}: "
            f"{m.evidence_snippet!r} != {expected_snippet!r}"
        )


def test_multi_husband_marriage_facts_carry_the_block_snippet():
    """Same block-snippet provenance for a two-husbands sheet: each
    MarriageFact cites the one block its pair of rows was parsed from."""
    url = "https://example.invalid/doc.txt"
    result = extract_relatives(MULTI_HUSBAND_SHEET, "Maria", "Dornbrunn", url)
    blocks = _segment_family_group_sheets(MULTI_HUSBAND_SHEET)
    expected_snippet = "\n".join(blocks[0])[:400]
    assert len(result.marriages) == 2
    for m in result.marriages:
        assert m.document_url == url
        assert m.evidence_snippet == expected_snippet


def test_marriage_fact_without_snippet_defaults_to_empty_honest_gap():
    """A MarriageFact built with no snippet carries '' -- absence is
    honest, never a guessed row (the same rule as person facts)."""
    m = MarriageFact("Quellenfeld", "Dornbrunn", "1872", None, "https://example.invalid/doc.txt")
    assert m.evidence_snippet == ""


# ---------------------------------------------------------------------------
# (d) husband 1:/husband 2: sheet parsed whole
# ---------------------------------------------------------------------------

def test_multi_husband_sheet_segments_as_one_block():
    """husband 1:/husband 2:/wife: must produce exactly one block."""
    blocks = _segment_family_group_sheets(MULTI_HUSBAND_SHEET)
    assert len(blocks) == 1, f"Expected 1 block, got {len(blocks)}"


def test_multi_husband_sheet_both_husbands_in_list():
    """Both husband rows must appear in sheet.husbands."""
    blocks = _segment_family_group_sheets(MULTI_HUSBAND_SHEET)
    sheet = _parse_family_group_sheet_block(blocks[0])
    assert sheet is not None
    assert len(sheet.husbands) == 2, f"Expected 2 husbands, got {sheet.husbands}"
    given = {h.given for h in sheet.husbands}
    assert "Georg" in given
    assert "Sterbweiderich" in given


def test_multi_husband_sheet_wife_present():
    """The wife must still be accessible via the .wife property shim."""
    blocks = _segment_family_group_sheets(MULTI_HUSBAND_SHEET)
    sheet = _parse_family_group_sheet_block(blocks[0])
    assert sheet is not None
    assert sheet.wife.given == "Maria"


def test_multi_husband_two_marriage_facts():
    """A two-husbands+one-wife sheet emits two MarriageFacts (one per husband)."""
    result = extract_relatives(
        MULTI_HUSBAND_SHEET, "Maria", "Dornbrunn", "https://example.invalid/doc.txt"
    )
    assert len(result.marriages) == 2, (
        f"Expected 2 MarriageFacts, got {len(result.marriages)}: {result.marriages}"
    )


def test_multi_husband_marriage_years_distinct():
    """Each MarriageFact carries the year from the husband's own remark."""
    result = extract_relatives(
        MULTI_HUSBAND_SHEET, "Maria", "Dornbrunn", "https://example.invalid/doc.txt"
    )
    years = {m.marriage_year for m in result.marriages}
    assert "1870" in years, f"husband 1 marriage year missing from {years}"
    assert "1885" in years, f"husband 2 marriage year missing from {years}"


# ---------------------------------------------------------------------------
# (e) mother 2: named as person; parent_pairs unaffected
# ---------------------------------------------------------------------------

def test_mother2_sheet_segments_as_one_block():
    """A sheet with mother 2: must produce one block, not be split."""
    blocks = _segment_family_group_sheets(MOTHER2_SHEET)
    assert len(blocks) == 1, f"Expected 1 block, got {len(blocks)}"


def test_mother2_emitted_as_person_fact():
    """The mother 2: row must appear as a named PersonFact."""
    result = extract_relatives(
        MOTHER2_SHEET, "Georg", "Quellenfeld", "https://example.invalid/doc.txt"
    )
    pf_names = [pf.raw_name for pf in result.person_facts]
    assert any("Katharina" in n for n in pf_names), (
        f"mother 2 (Katharina Silberaue) missing from person_facts: {pf_names}"
    )


def test_mother2_no_parent_child_edge():
    """The mother 2: row must NOT produce a parent_child_fact (ambiguous side)."""
    result = extract_relatives(
        MOTHER2_SHEET, "Georg", "Quellenfeld", "https://example.invalid/doc.txt"
    )
    pcf_names = [pcf.parent_name for pcf in result.parent_child_facts]
    assert not any("Katharina" in n for n in pcf_names), (
        f"mother 2 (Katharina) must not appear as parent in parent_child_facts: {pcf_names}"
    )


def test_mother2_husband_mother_assignment_unchanged():
    """husband_mother must still be Elisabeth (mother 1:), not Katharina."""
    blocks = _segment_family_group_sheets(MOTHER2_SHEET)
    sheet = _parse_family_group_sheet_block(blocks[0])
    assert sheet is not None
    assert sheet.husband_father is not None and sheet.husband_father.given == "Adam"
    assert sheet.husband_mother is not None and sheet.husband_mother.given == "Elisabeth"
    # wife_father/wife_mother must be None (no second father/mother pair)
    assert sheet.wife_father is None
    assert sheet.wife_mother is None


# ---------------------------------------------------------------------------
# (f) Regression: unnumbered single-spouse sheet unchanged
# ---------------------------------------------------------------------------

def test_plain_sheet_one_husband_in_list():
    """An unnumbered husband: row must produce exactly one entry in sheet.husbands."""
    blocks = _segment_family_group_sheets(PLAIN_SHEET)
    sheet = _parse_family_group_sheet_block(blocks[0])
    assert sheet is not None
    assert len(sheet.husbands) == 1
    assert sheet.husband.given == "Georg"


def test_plain_sheet_one_wife_in_list():
    """An unnumbered wife: row must produce exactly one entry in sheet.wives."""
    blocks = _segment_family_group_sheets(PLAIN_SHEET)
    sheet = _parse_family_group_sheet_block(blocks[0])
    assert sheet is not None
    assert len(sheet.wives) == 1
    assert sheet.wife.given == "Maria"


def test_plain_sheet_one_marriage_fact():
    """A plain single-spouse sheet must still produce exactly one MarriageFact."""
    result = extract_relatives(
        PLAIN_SHEET, "Georg", "Quellenfeld", "https://example.invalid/doc.txt"
    )
    assert len(result.marriages) == 1, (
        f"Expected 1 MarriageFact, got {len(result.marriages)}"
    )
    assert result.marriages[0].marriage_year == "1872"


def test_plain_sheet_one_child():
    """Children must still be extracted correctly on a plain sheet."""
    result = extract_relatives(
        PLAIN_SHEET, "Georg", "Quellenfeld", "https://example.invalid/doc.txt"
    )
    child_facts = [
        pf for pf in result.person_facts
        if pf.raw_name and "Karl" in pf.raw_name
    ]
    assert child_facts, "Child Karl not found in person_facts"


# ---------------------------------------------------------------------------
# T02 — Children attach to the unambiguous spouse only, never to a guessed mother
# ---------------------------------------------------------------------------

# (a) Two wives → children have a parent-child fact to the husband, none to either wife

def test_multi_wife_children_attach_to_husband_only():
    """On a two-wife sheet, every child must have a ParentChildFact naming
    the husband and no ParentChildFact naming either wife."""
    result = extract_relatives(
        MULTI_WIFE_SHEET, "Georg", "Quellenfeld", "https://example.invalid/doc.txt"
    )
    child_pcf = [
        pcf for pcf in result.parent_child_facts
        if any(n in (pcf.child_name or "") for n in ("Karl", "Wilhelm"))
    ]
    assert child_pcf, "No ParentChildFacts found for children on multi-wife sheet"
    parent_names = {pcf.parent_name for pcf in child_pcf}
    assert any("Quellenfeld" in n for n in parent_names), (
        f"Husband (Quellenfeld) missing from child parent edges: {parent_names}"
    )
    assert not any("Dornbrunn" in n for n in parent_names), (
        f"Wife 1 (Dornbrunn) must not appear as parent: {parent_names}"
    )
    assert not any("Woltdammholz" in n for n in parent_names), (
        f"Wife 2 (Woltdammholz) must not appear as parent: {parent_names}"
    )


# (b) Two husbands → children attach to the wife only

def test_multi_husband_children_attach_to_wife_only():
    """On a two-husband sheet, every child must have a ParentChildFact naming
    the wife and no ParentChildFact naming either husband."""
    result = extract_relatives(
        MULTI_HUSBAND_WITH_CHILDREN_SHEET, "Maria", "Dornbrunn",
        "https://example.invalid/doc.txt"
    )
    child_pcf = [
        pcf for pcf in result.parent_child_facts
        if any(n in (pcf.child_name or "") for n in ("Karl", "Wilhelm"))
    ]
    assert child_pcf, "No ParentChildFacts found for children on multi-husband sheet"
    parent_names = {pcf.parent_name for pcf in child_pcf}
    assert any("Dornbrunn" in n for n in parent_names), (
        f"Wife (Dornbrunn) missing from child parent edges: {parent_names}"
    )
    assert not any("Quellenfeld" in n for n in parent_names), (
        f"Husband 1 (Quellenfeld) must not appear as parent: {parent_names}"
    )
    assert not any("Sommerweide" in n for n in parent_names), (
        f"Husband 2 (Sommerweide) must not appear as parent: {parent_names}"
    )


# (c) One husband + one wife → both edges, proving the single-spouse path is untouched

def test_plain_sheet_children_attach_to_both_parents():
    """On a single-spouse sheet, children must have a ParentChildFact to
    both the husband and the wife."""
    result = extract_relatives(
        PLAIN_WITH_TWO_CHILDREN_SHEET, "Georg", "Quellenfeld",
        "https://example.invalid/doc.txt"
    )
    child_pcf = [
        pcf for pcf in result.parent_child_facts
        if any(n in (pcf.child_name or "") for n in ("Karl", "Wilhelm"))
    ]
    parent_names = {pcf.parent_name for pcf in child_pcf}
    assert any("Quellenfeld" in n for n in parent_names), (
        f"Husband (Quellenfeld) missing from single-spouse parent edges: {parent_names}"
    )
    assert any("Dornbrunn" in n for n in parent_names), (
        f"Wife (Dornbrunn) missing from single-spouse parent edges: {parent_names}"
    )


# (d) Both sides numbered → no child parent edges, but every child still a PersonFact

def test_both_numbered_no_child_parent_edges():
    """When both husbands and wives are numbered, no ParentChildFact must
    name any child from the children block."""
    result = extract_relatives(
        BOTH_NUMBERED_WITH_CHILDREN_SHEET, "Georg", "Quellenfeld",
        "https://example.invalid/doc.txt"
    )
    child_pcf = [
        pcf for pcf in result.parent_child_facts
        if any(n in (pcf.child_name or "") for n in ("Karl", "Wilhelm"))
    ]
    assert not child_pcf, (
        f"No child parent edges expected when both sides numbered, got: {child_pcf}"
    )


def test_both_numbered_children_still_in_person_facts():
    """Even when both sides are numbered, every child must still appear as
    a PersonFact (INV-03: withholding an edge must never withhold the person)."""
    result = extract_relatives(
        BOTH_NUMBERED_WITH_CHILDREN_SHEET, "Georg", "Quellenfeld",
        "https://example.invalid/doc.txt"
    )
    pf_names = [pf.raw_name for pf in result.person_facts]
    assert any("Karl" in n for n in pf_names), (
        f"Child Karl missing from person_facts on both-numbered sheet: {pf_names}"
    )
    assert any("Wilhelm" in n for n in pf_names), (
        f"Child Wilhelm missing from person_facts on both-numbered sheet: {pf_names}"
    )


# (e) INV-03: child PersonFact count is identical between ambiguous and
#     unambiguous variants of the same sheet -- only the edge was dropped.

def test_child_person_fact_count_equal_ambiguous_vs_unambiguous():
    """The count of child PersonFacts must be the same on a multi-wife sheet
    (MULTI_WIFE_SHEET, 2 children) and a plain sheet with the same children
    (PLAIN_WITH_TWO_CHILDREN_SHEET). Only the parent edges differ."""
    child_names = ("Karl", "Wilhelm")
    multi_wife_result = extract_relatives(
        MULTI_WIFE_SHEET, "Georg", "Quellenfeld", "https://example.invalid/doc.txt"
    )
    plain_result = extract_relatives(
        PLAIN_WITH_TWO_CHILDREN_SHEET, "Georg", "Quellenfeld",
        "https://example.invalid/doc.txt"
    )
    multi_child_facts = [
        pf for pf in multi_wife_result.person_facts
        if any(n in (pf.raw_name or "") for n in child_names)
    ]
    plain_child_facts = [
        pf for pf in plain_result.person_facts
        if any(n in (pf.raw_name or "") for n in child_names)
    ]
    assert len(multi_child_facts) == len(plain_child_facts), (
        f"Child PersonFact count differs: multi-wife={len(multi_child_facts)}, "
        f"plain={len(plain_child_facts)}. Dropping the edge must not drop the person."
    )
