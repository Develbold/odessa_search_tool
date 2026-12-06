"""The semantic GEDCOM diff (``odessa_tool.gedcom_diff``).

These tests pin the behaviours that make a semantic diff worth having over a
plain text diff: renumbering of the file-internal ``_SID``/``P<n>`` handles is
ignored, event tags are compared as flags, families are anchored by parent
pair (so "a child was added" is one change, not a vanish+appear), and FAM
members are reported by name rather than raw xref. Identity resolution is
per file: a handle renumbered between two exports must never resolve through
the *other* export's identity map. Malformed input raises
:class:`~odessa_tool.gedcom_diff.GedcomParseError` instead of a traceback.

All names are synthetic (INV-05).
"""

from __future__ import annotations

import pytest

from odessa_tool.gedcom_diff import (
    GedcomParseError,
    diff_gedcom,
    parse_gedcom,
)

_BEFORE = """\
0 HEAD
1 SOUR odessa_tool
2 _TOOL_SHA aaaa
1 GEDC
2 VERS 5.5.1
1 CHAR UTF-8
0 @I1@ INDI
1 NAME Karl /Stumpp/
1 _STID stumpp_karl
1 _SID P1
1 SEX M
1 BIRT
2 DATE 1896
0 @I2@ INDI
1 NAME Maria /Stumpp/
1 _STID stumpp_maria
1 _SID P2
1 SEX F
1 BIRT
2 DATE 1900
0 @I3@ INDI
1 NAME Anna /Stumpp/
1 _STID stumpp_anna
1 _SID P3
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
1 CHIL @I3@
0 TRLR
"""

_AFTER = """\
0 HEAD
1 SOUR odessa_tool
2 _TOOL_SHA bbbb
1 GEDC
2 VERS 5.5.1
1 CHAR UTF-8
0 @I1@ INDI
1 NAME Karl /Stumpp/
1 _STID stumpp_karl
1 _SID P1
1 SEX M
1 BIRT
2 DATE 1896
0 @I3@ INDI
1 NAME Anna /Stumpp/
1 _STID stumpp_anna
1 _SID P2
1 DEAT
2 DATE 1950
0 @I2@ INDI
1 NAME Maria /Stumpp/
1 _STID stumpp_maria
1 _SID P3
1 SEX F
1 BIRT
2 DATE 1901
0 @I4@ INDI
1 NAME Johann /Stumpp/
1 _STID stumpp_johann
1 _SID P4
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
1 CHIL @I3@
1 CHIL @I4@
0 TRLR
"""


def test_parse_gedcom_splits_level0_records() -> None:
    records = parse_gedcom(_BEFORE)
    indis = [r for r in records if r.tag == "INDI"]
    fams = [r for r in records if r.tag == "FAM"]
    assert len(indis) == 3
    assert len(fams) == 1
    assert indis[0].fields["_STID"] == ["stumpp_karl"]
    assert indis[0].fields["DATE"] == ["1896"]


def test_renumbering_is_ignored() -> None:
    """Anna moves P3->P2 and Maria P2->P3; neither shows as added/removed."""
    result = diff_gedcom(_BEFORE, _AFTER)

    added = {c.key for c in result.indis if c.kind == "added"}
    removed = {c.key for c in result.indis if c.kind == "removed"}
    assert added == {"stumpp_johann"}
    assert removed == set()


def test_field_changes_are_reported() -> None:
    result = diff_gedcom(_BEFORE, _AFTER)
    changed = {c.key: c for c in result.indis if c.kind == "changed"}

    # Maria's birth year moved 1900 -> 1901.
    maria = changed["stumpp_maria"]
    assert any(f.tag == "DATE" and f.before == ["1900"] and f.after == ["1901"]
               for f in maria.fields)

    # Anna gained a death event (flag, not an empty-string text change).
    anna = changed["stumpp_anna"]
    assert any(f.tag == "DEAT" and f.before is None and f.after == ["present"]
               for f in anna.fields)


def test_sid_and_tool_sha_are_not_reported_as_changes() -> None:
    result = diff_gedcom(_BEFORE, _AFTER)
    for change in result.indis:
        assert all(f.tag not in ("_SID", "_TOOL_SHA") for f in change.fields)


def test_family_is_anchored_by_parent_pair() -> None:
    """Adding Johann reads as one CHIL change, not a removed+added family."""
    result = diff_gedcom(_BEFORE, _AFTER)
    assert not [c for c in result.fams if c.kind == "added"]
    assert not [c for c in result.fams if c.kind == "removed"]

    changed = [c for c in result.fams if c.kind == "changed"]
    assert len(changed) == 1
    # The family is labelled by its parents' names (FAM has no NAME of its own).
    assert changed[0].label == "Karl Stumpp & Maria Stumpp"
    # The child change is reported by name, not raw @I..@ xref.
    child_change = next(f for f in changed[0].fields if f.tag == "CHIL")
    assert child_change.before == ["Anna Stumpp"]
    assert child_change.after == ["Anna Stumpp", "Johann Stumpp"]


def test_no_changes_is_empty() -> None:
    result = diff_gedcom(_BEFORE, _BEFORE)
    assert result.indis == []
    assert result.fams == []


def test_xref_slot_renumbering_is_not_reported_as_change() -> None:
    """Same husband, wife, family and roles; only the ``@I..@`` handles
    differ between the files. A merged xref map resolved the before side
    through the after file's identities and read this as a HUSB/WIFE swap."""
    before = """\
0 HEAD
1 SOUR odessa_tool
1 GEDC
2 VERS 5.5.1
0 @I1@ INDI
1 NAME Karl /Stumpp/
1 _STID karl
0 @I2@ INDI
1 NAME Anna /Weber/
1 _STID anna
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
0 TRLR
"""
    after = """\
0 HEAD
1 SOUR odessa_tool
1 GEDC
2 VERS 5.5.1
0 @I1@ INDI
1 NAME Anna /Weber/
1 _STID anna
0 @I2@ INDI
1 NAME Karl /Stumpp/
1 _STID karl
0 @F1@ FAM
1 HUSB @I2@
1 WIFE @I1@
0 TRLR
"""
    result = diff_gedcom(before, after)
    assert result.indis == []
    assert result.fams == []


def test_family_member_names_resolve_through_the_own_file() -> None:
    """Johann takes over Anna's old ``@I3@`` handle in the later file. The
    before side must still resolve ``@I3@`` through its own map (Anna), and
    ``HUSB``/``WIFE`` handle noise must never appear as a field delta."""
    before = _BEFORE
    after = """\
0 HEAD
1 SOUR odessa_tool
1 GEDC
2 VERS 5.5.1
1 CHAR UTF-8
0 @I1@ INDI
1 NAME Karl /Stumpp/
1 _STID stumpp_karl
1 _SID P1
0 @I2@ INDI
1 NAME Maria /Stumpp/
1 _STID stumpp_maria
1 _SID P3
0 @I3@ INDI
1 NAME Johann /Stumpp/
1 _STID stumpp_johann
1 _SID P4
0 @I4@ INDI
1 NAME Anna /Stumpp/
1 _STID stumpp_anna
1 _SID P2
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
1 CHIL @I4@
1 CHIL @I3@
0 TRLR
"""
    result = diff_gedcom(before, after)

    child_change = next(
        f for c in result.fams for f in c.fields if f.tag == "CHIL"
    )
    # Resolved per file: before's @I3@ is Anna (not Johann).
    assert child_change.before == ["Anna Stumpp"]
    assert set(child_change.after) == {"Anna Stumpp", "Johann Stumpp"}
    for change in result.fams:
        assert all(f.tag not in ("HUSB", "WIFE") for f in change.fields), (
            "HUSB/WIFE deltas on a shared parent-pair key are handle noise"
        )


def test_line_before_any_record_is_reported_as_malformed() -> None:
    """A sub-line with no record behind it must raise, never crash."""
    with pytest.raises(GedcomParseError):
        parse_gedcom("1 NAME Karl /Stumpp/\n")


def test_bare_level_token_is_reported_as_malformed() -> None:
    with pytest.raises(GedcomParseError):
        parse_gedcom("0\n")
    with pytest.raises(GedcomParseError):
        parse_gedcom("1\n")


def test_non_integer_level_is_reported_as_malformed() -> None:
    with pytest.raises(GedcomParseError):
        parse_gedcom("X NAME Karl /Stumpp/\n")


def test_duplicate_stid_is_disambiguated_by_sid() -> None:
    """Two same-named people with no birth/death data share a _STID; they are
    keyed by _SID so they are not silently collapsed."""
    before = """\
0 HEAD
1 SOUR odessa_tool
1 GEDC
2 VERS 5.5.1
1 CHAR UTF-8
0 @I1@ INDI
1 NAME Johann /Weber/
1 _STID weber_johann
1 _SID P1
0 @I2@ INDI
1 NAME Johann /Weber/
1 _STID weber_johann
1 _SID P2
0 TRLR
"""
    result = diff_gedcom(before, before)
    # Keyed separately (weber_johann@P1 / weber_johann@P2), each matches its
    # twin, so an identical file diffs clean.
    assert result.indis == []
