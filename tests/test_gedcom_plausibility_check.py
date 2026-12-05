"""The plausibility checker reads a GEDCOM and reports the four acceptance
targets. These tests feed it a synthetic GEDCOM (pooled names only, INV-05)
so every measured class is pinned on a small, constructed file."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from gedcom_plausibility import analyze  # noqa: E402


def _write(tmp_path, text):
    path = tmp_path / "synthetic.ged"
    path.write_text(text, encoding="utf-8")
    return str(path)


def _analyze(tmp_path, text):
    return analyze(_write(tmp_path, text))


def test_clean_file_reports_zero_everywhere(tmp_path):
    result = _analyze(tmp_path, """0 HEAD
1 SOUR odessa_tool
0 @I1@ INDI
1 NAME Gottlieb /Quellmoor/
1 _STID aaaa
1 SEX M
1 BIRT
2 DATE 1877
2 SOUR @S1@
3 PAGE https://example.invalid/a.txt
1 DEAT
2 DATE 1945
2 SOUR @S1@
3 PAGE https://example.invalid/a.txt
0 @I2@ INDI
1 NAME Emma /Quellmoor/
1 _STID bbbb
1 SEX F
1 BIRT
2 DATE 1904
2 SOUR @S1@
3 PAGE https://example.invalid/a.txt
0 @I3@ INDI
1 NAME Otto /Quellmoor/
1 _STID cccc
1 SEX M
1 BIRT
2 DATE 1924
2 SOUR @S1@
3 PAGE https://example.invalid/a.txt
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
1 CHIL @I3@
1 MARR
2 DATE 1923
2 SOUR @S1@
3 PAGE https://example.invalid/a.txt
0 @S1@ SOUR
1 TITL synthetic
0 TRLR
""")
    assert result["same_sex_families"] == []
    assert result["death_before_birth"] == []
    assert result["self_as_parent"] == []
    assert result["duplicate_marriage_pairs"] == {}
    assert result["multi_marr_families"] == []
    assert result["unsourced_facts"] == {}
    assert result["gap_non_positive"] == []


def test_same_sex_family_is_reported(tmp_path):
    result = _analyze(tmp_path, """0 HEAD
1 SOUR odessa_tool
0 @I1@ INDI
1 NAME Gottlieb /Quellmoor/
1 SEX M
0 @I2@ INDI
1 NAME Peter /Quellmoor/
1 SEX M
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
0 TRLR
""")
    assert result["same_sex_families"] == ["@F1@"]


def test_death_before_birth_is_reported(tmp_path):
    result = _analyze(tmp_path, """0 HEAD
1 SOUR odessa_tool
0 @I1@ INDI
1 NAME Gottlieb /Quellmoor/
1 BIRT
2 DATE 1877
1 DEAT
2 DATE 1867
0 TRLR
""")
    assert result["death_before_birth"] == [("@I1@", 1877, 1867)]


def test_self_as_parent_fam_is_reported(tmp_path):
    result = _analyze(tmp_path, """0 HEAD
1 SOUR odessa_tool
0 @I1@ INDI
1 NAME Gottlieb /Quellmoor/
1 _STID aaaa
0 @I2@ INDI
1 NAME Gottlieb /Quellmoor/
1 _STID aaaa
0 @F1@ FAM
1 HUSB @I1@
1 CHIL @I2@
0 TRLR
""")
    assert result["self_as_parent"] == [("@F1@", "@I1@", "@I2@")]


def test_gap_non_positive_is_reported(tmp_path):
    result = _analyze(tmp_path, """0 HEAD
1 SOUR odessa_tool
0 @I1@ INDI
1 NAME Gottlieb /Quellmoor/
1 BIRT
2 DATE 1906
0 @I2@ INDI
1 NAME Emma /Quellmoor/
1 BIRT
2 DATE 1896
0 @F1@ FAM
1 HUSB @I1@
1 CHIL @I2@
0 TRLR
""")
    assert result["gap_non_positive"] == [("@F1@", "@I1@", "@I2@", -10)]


def test_duplicate_marriage_pair_and_multi_marr_are_reported(tmp_path):
    result = _analyze(tmp_path, """0 HEAD
1 SOUR odessa_tool
0 @I1@ INDI
1 NAME Gottlieb /Quellmoor/
0 @I2@ INDI
1 NAME Emma /Quellmoor/
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
1 MARR
2 DATE 1923
1 MARR
2 DATE 1924
0 @F2@ FAM
1 HUSB @I1@
1 WIFE @I2@
0 TRLR
""")
    assert result["multi_marr_families"] == ["@F1@"]
    assert result["duplicate_marriage_pairs"] == {("@I1@", "@I2@"): 2}


def test_unsourced_fact_is_reported(tmp_path):
    result = _analyze(tmp_path, """0 HEAD
1 SOUR odessa_tool
0 @I1@ INDI
1 NAME Gottlieb /Quellmoor/
1 BIRT
2 DATE 1858
1 DEAT
2 DATE 1921
2 SOUR @S1@
3 PAGE https://example.invalid/a.txt
0 @S1@ SOUR
1 TITL synthetic
0 TRLR
""")
    assert result["unsourced_facts"] == {("BIRT", "@I1@"): 1}
