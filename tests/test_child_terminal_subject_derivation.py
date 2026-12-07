"""M085/S01 T01: derive surname-less family-sheet children as terminal
(given, derived-surname) search-subject pairs.

A children row in the Koblenz family-group-sheet format carries no surname
column of its own -- the surname is inherited from the family -- so its own
searchable name is ``(child given, family surname)``. ``extraction`` now
records that pair in ``FamilySheetResult.child_terminal_subjects`` and folds
it onto ``ExtractionResult.child_terminal_subjects`` so the crawl can enqueue
the child as its own terminal search subject.

The derivation is subject-relative (INV-01): only the couple the current
subject belongs to contributes. Usable pairs are withheld when either part
is missing/placeholder (D-14, INV-03: never guess a name), and a
name-mentions-only snippet cannot reliably derive a surname, so the guard
clears the collection.

INV-05: every name and place below is synthetic pool vocabulary
(Weber/Mueller/Brenner/Fischer, Otto/Anna/Karl/Gustav/Emil/Berta, Arzis).
"""

from __future__ import annotations

from odessa_tool.extraction import (
    ExtractionResult,
    FamilySheetResult,
    _family_sheet_candidates,
    extract_relatives,
)

_URL = "https://example.invalid/terminal_subject_sheet.txt"

# Two children with no surname column of their own: both inherit Weber.
SINGLE_FAMILY = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
    "                          Gustav           5 Jun 1927 Arzis\n"
)

# Two couples in one block. Each subject must derive only their own
# couple's children (INV-01, subject-relative selection).
MULTI_COUPLE = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
    "husband:   Brenner         Emil             3 Mar 1898 Arzis\n"
    "wife:      Fischer         Berta            4 Apr 1900 Arzis\n"
    "children:                  Otto             2 Feb 1926 Arzis\n"
)


def test_single_family_sheet_derives_each_childs_family_surname():
    """Every surname-less child of the subject's couple gets the family
    surname, in row order."""
    result = extract_relatives(SINGLE_FAMILY, "Otto", "Weber", _URL)
    assert result.child_terminal_subjects == [
        ("Karl", "Weber"),
        ("Gustav", "Weber"),
    ]


def test_family_sheet_result_carries_the_pairs_directly():
    """The seam that owns the couple-scoped children emits the pairs; the
    aggregate result is a fold, not a re-derivation."""
    sheet = _family_sheet_candidates(SINGLE_FAMILY, "Anna", "Mueller", _URL)
    assert isinstance(sheet, FamilySheetResult)
    assert sheet.child_terminal_subjects == [
        ("Karl", "Weber"),
        ("Gustav", "Weber"),
    ]
    result = extract_relatives(SINGLE_FAMILY, "Anna", "Mueller", _URL)
    assert isinstance(result, ExtractionResult)
    assert result.child_terminal_subjects == sheet.child_terminal_subjects


def test_child_subject_derives_its_own_siblings_with_family_surname():
    """A surname-less child searched as a subject still sees the family's
    other children (the sheet is about them too)."""
    result = extract_relatives(SINGLE_FAMILY, "Karl", "Weber", _URL)
    assert result.child_terminal_subjects == [
        ("Karl", "Weber"),
        ("Gustav", "Weber"),
    ]


def test_multi_couple_sheet_derives_only_the_subject_couple_children():
    """INV-01: the first couple's subject never derives the second couple's
    children, and vice versa."""
    first = extract_relatives(MULTI_COUPLE, "Otto", "Weber", _URL)
    assert first.child_terminal_subjects == [("Karl", "Weber")]

    second = extract_relatives(MULTI_COUPLE, "Emil", "Brenner", _URL)
    assert second.child_terminal_subjects == [("Otto", "Brenner")]


def test_placeholder_child_name_is_withheld():
    """A placeholder given name states no person (D-14): the pair is
    withheld rather than guessed; the real sibling still derives."""
    document = (
        "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
        "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
        "children:                  Unknown          1 Jan 1925 Arzis\n"
        "                          Karl             1 Jan 1927 Arzis\n"
    )
    result = extract_relatives(document, "Otto", "Weber", _URL)
    assert result.child_terminal_subjects == [("Karl", "Weber")]


def test_widow_sheet_derives_children_from_the_wifes_surname():
    """A wife-only sheet (no husband row at all) has no husband surname to
    fall back to, so each surname-less child inherits the wife's surname --
    the widow/single-mother case the recovery rule exists for."""
    document = (
        "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
        "children:                  Karl             1 Jan 1925 Arzis\n"
        "                          Gustav           5 Jun 1927 Arzis\n"
    )
    result = extract_relatives(document, "Anna", "Mueller", _URL)
    assert result.child_terminal_subjects == [
        ("Karl", "Mueller"),
        ("Gustav", "Mueller"),
    ]


def test_missing_husband_placeholder_does_not_shadow_the_wifes_surname():
    """A husband row present with a placeholder surname states no family
    name; it must not shadow the real surname the wife's row states, or the
    children would be withheld (the missing-husband case)."""
    document = (
        "husband:   ___             Otto             1900 Arzis\n"
        "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
        "children:                  Karl             1 Jan 1925 Arzis\n"
        "                          Gustav           5 Jun 1927 Arzis\n"
    )
    # Search the wife so the sheet is subject-relative; the husband's
    # placeholder surname is what the old bare ``or`` would have inherited.
    result = extract_relatives(document, "Anna", "Mueller", _URL)
    assert result.child_terminal_subjects == [
        ("Karl", "Mueller"),
        ("Gustav", "Mueller"),
    ]


def test_missing_family_surname_is_withheld():
    """When neither spouse states a surname, no derived pair can be built
    (the guard never fabricates one)."""
    document = (
        "husband:   ___             Otto             1900 Arzis\n"
        "wife:      ___             Anna             1902 Arzis\n"
        "children:                  Karl             1925 Arzis\n"
    )
    result = extract_relatives(document, "Otto", "Otto", _URL)
    assert result.child_terminal_subjects == []


def test_name_mentions_only_snippet_clears_derived_subjects():
    """A search snippet cannot reliably derive a surname, so the
    name-mentions-only guard clears the collection with the other
    relationship collections."""
    snippet = SINGLE_FAMILY + "\nKarl Weber was born in Arzis.\n"
    result = extract_relatives(
        snippet, "Otto", "Weber", _URL, name_mentions_only=True,
    )
    assert result.child_terminal_subjects == []
    # The same document without the guard does derive the pairs -- the
    # assertion above is the guard's effect, not an empty fixture.
    assert extract_relatives(
        snippet, "Otto", "Weber", _URL,
    ).child_terminal_subjects == [("Karl", "Weber"), ("Gustav", "Weber")]


def test_document_without_family_sheet_children_derives_no_subjects():
    """A document with no family-sheet children rows (here prose) makes the
    derivation emit nothing -- the collection exists only at the sheet
    seam."""
    prose = "Otto Weber married Anna Mueller in Arzis, and their family lived there.\n"
    result = extract_relatives(prose, "Otto", "Weber", _URL)
    assert result.child_terminal_subjects == []


def test_snapshot_omits_derived_subject_routing_metadata():
    """The derived pairs are crawl routing metadata, never an exported
    extraction fact, so the byte-stable snapshot contract must not carry
    them -- otherwise every pre-M085 golden entry would churn for a field
    no export can observe."""
    import json

    from scripts.extraction_snapshot import snapshot_extraction

    payload = json.loads(snapshot_extraction(SINGLE_FAMILY, "Otto", "Weber", _URL))
    assert "child_terminal_subjects" not in payload
    # The sheet itself does derive the pairs; the snapshot just omits them.
    assert extract_relatives(
        SINGLE_FAMILY, "Otto", "Weber", _URL,
    ).child_terminal_subjects == [("Karl", "Weber"), ("Gustav", "Weber")]
