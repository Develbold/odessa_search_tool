"""Coverage for the name-free anomaly scan (M094/S04, sections A..G).

The scan reconstructs the pre-milestone operator report's classification
from a GEDCOM alone, so these tests pin each section's rule on a synthetic
export (INV-05: names come from the committed synthetic pool) and pin the
calibration rules that make the reconstruction reproduce the operator
report -- the year-granularity of the marriage/death comparisons, the
birth-place requirement in D2, and the father-only family shape in E.

The diff tests pin the attribution buckets (shared / dropped / gone /
new_instance / new) and the SC5 intended-delta checks anchored on dates.
"""

from __future__ import annotations

import json

import pytest

from scripts import s04_anomaly_scan as scan


def _indi(
    xref: str,
    *,
    given: str = "Peter",
    surname: str = "Kienholz",
    birth: str | None = None,
    place: str | None = "Neu Arcis",
    death: str | None = None,
    stid: str | None = None,
    famc: tuple[str, ...] = (),
    fams: tuple[str, ...] = (),
    note_blocks: int = 0,
    deat_sources: int = 1,
) -> str:
    lines = [f"0 {xref} INDI", f"1 NAME {given} /{surname}/"]
    if stid:
        lines.append(f"1 _STID {stid}")
    if birth:
        lines.append("1 BIRT")
        lines.append(f"2 DATE {birth}")
        if place:
            lines.append(f"2 PLAC {place}")
    if death:
        lines.append("1 DEAT")
        lines.append(f"2 DATE {death}")
        if place:
            lines.append(f"2 PLAC {place}")
        for index in range(deat_sources):
            lines.append(f"2 SOUR @S{index + 1}@")
            lines.append(f"3 PAGE http://example.invalid/register{index + 1}")
    for family in famc:
        lines.append(f"1 FAMC {family}")
    for family in fams:
        lines.append(f"1 FAMS {family}")
    for index in range(note_blocks):
        lines.append(f"1 NOTE note block {index}" if index == 0
                     else f"2 CONT note block {index}")
    return "\n".join(lines) + "\n"


def _fam(xref: str, *, husband: str | None = None, wife: str | None = None,
         children: tuple[str, ...] = (),
         marriage: str | None = None,
         ) -> str:
    lines = [f"0 {xref} FAM"]
    if husband:
        lines.append(f"1 HUSB {husband}")
    if wife:
        lines.append(f"1 WIFE {wife}")
    if marriage:
        lines.append("1 MARR")
        lines.append(f"2 DATE {marriage}")
    for child in children:
        lines.append(f"1 CHIL {child}")
    return "\n".join(lines) + "\n"


def _export(*blocks: str) -> str:
    return "0 HEAD\n1 CHAR UTF-8\n" + "".join(blocks) + "0 TRLR\n"


def _write(tmp_path, text: str, name: str = "Kienholz_Peter_blood_relatives.ged"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


# --- section rules -------------------------------------------------------


def test_section_a_lists_each_death_with_its_source_row_count():
    text = _export(
        _indi("@I1@", birth="1 JAN 1800", death="2 FEB 1850", deat_sources=2),
        _indi("@I2@", birth="1 JAN 1830"),
        _indi("@I3@", death="3 MAR 1851", deat_sources=1),
    )
    result = scan.scan_text(text)
    members = result.members("A")
    assert result.count("A") == 2
    assert members[0].line == "- @I1@ b.['1 JAN 1800'] DEAT=['2 FEB 1850'] rows=2"
    # A b-less death-only identity is a legitimate shape and is listed.
    assert members[1].line == "- @I3@ b.[''] DEAT=['3 MAR 1851'] rows=1"


def test_section_b_uses_birth_year_before_marriage_year_only():
    """The operator report excludes a child born earlier in the *same*
    calendar year as the marriage (calibration: the F13 pair is absent)."""
    text = _export(
        _indi("@I1@", birth="1 JAN 1820"),
        _indi("@I2@", given="Anna", birth="16 MAR 1850"),
        _indi("@I3@", given="Frieda", birth="1 JAN 1849"),
        _fam(
            "@F1@", husband="@I1@", wife="@I2@",
            children=("@I3@",), marriage="29 MAY 1950",
        ),
        _fam(
            "@F2@", husband="@I1@", wife="@I2@",
            children=("@I3@",), marriage="29 MAY 1950",
        ),
    )
    # Same marriage year 1950 with a 1949 child is one B member per family.
    result = scan.scan_text(text)
    assert result.count("B") == 2
    assert all("b.1849" in member.line for member in result.members("B"))

    # A same-year, earlier-month birth is NOT a member (year granularity).
    text = _export(
        _indi("@I1@", birth="1 JAN 1820"),
        _indi("@I2@", given="Anna", birth="16 MAR 1939"),
        _fam(
            "@F1@", husband="@I1@", wife="@I2@",
            children=("@I2@",), marriage="29 MAY 1939",
        ),
    )
    assert scan.scan_text(text).count("B") == 0


def test_section_c_uses_birth_year_after_parent_death_year_only():
    text = _export(
        _indi("@I1@", birth="1809", death="28 DEC 1864"),
        _indi("@I2@", given="Anna", birth="1865"),
        _indi("@I3@", given="Frieda", birth="1864"),
        _fam("@F1@", husband="@I1@", children=("@I2@", "@I3@")),
    )
    result = scan.scan_text(text)
    assert result.count("C") == 1
    assert "b.1865 > HUSB @I1@ d.1864" in result.members("C")[0].line


def test_section_d_lists_one_stid_held_by_two_records():
    text = _export(
        _indi("@I1@", birth="1 JAN 1900", stid="dupstid"),
        _indi("@I2@", birth="1 JAN 1900", stid="dupstid", fams=("@F1@",)),
        _indi("@I3@", birth="1 JAN 1901", stid="other"),
    )
    result = scan.scan_text(text)
    assert result.count("D") == 1
    assert result.members("D")[0].line == "- @I1@,@I2@ STID=dupstid"


def test_section_d2_requires_the_same_birth_place():
    same_place = _export(
        _indi("@I1@", birth="6 NOV 1930", place="Neu Arcis", stid="a"),
        _indi("@I2@", birth="6 NOV 1930", place="Neu Arcis", stid="b"),
    )
    assert scan.scan_text(same_place).count("D2") == 1

    other_place = _export(
        _indi("@I1@", birth="6 NOV 1930", place="Neu Arcis", stid="a"),
        _indi("@I2@", birth="6 NOV 1930", place="Leipzig", stid="b"),
    )
    assert scan.scan_text(other_place).count("D2") == 0


def test_section_e_requires_a_husband_children_and_no_wife():
    text = _export(
        _indi("@I1@", birth="1 JAN 1844"),
        _indi("@I2@", given="Anna", birth="1 JAN 1870"),
        _indi("@I3@", given="Frieda", birth="1 JAN 1871"),
        _indi("@I4@", given="Klara", birth="1 JAN 1872"),
        _fam("@F1@", husband="@I1@", children=("@I2@", "@I3@")),
        _fam("@F2@", husband="@I1@", wife="@I4@", children=("@I2@",)),
        _indi("@I5@", birth="1 JAN 1855"),
        _fam("@F3@", husband="@I5@"),
    )
    result = scan.scan_text(text)
    assert result.count("E") == 1
    assert result.members("E")[0].line == "- @F1@ HUSB=@I1@ nchil=2"


def test_section_f_is_the_family_view_of_section_b():
    text = _export(
        _indi("@I1@", birth="1 JAN 1820"),
        _indi("@I2@", given="Anna", birth="1 JAN 1821"),
        _indi("@I3@", given="Frieda", birth="1 JAN 1849"),
        _indi("@I4@", given="Klara", birth="1 JAN 1848"),
        _fam(
            "@F1@", husband="@I1@", wife="@I2@",
            children=("@I3@", "@I4@"), marriage="1 JAN 1950",
        ),
    )
    result = scan.scan_text(text)
    assert result.count("F") == result.count("B")
    assert "2 pairs in 1 family" in scan.render_report(result)
    assert len({member.line.split()[1] for member in result.members("F")}) == 1


def test_section_g_requires_both_family_links_to_be_absent():
    text = _export(
        _indi("@I1@", birth="1 JAN 1900", famc=("@F1@",)),
        _indi("@I2@", birth="1 JAN 1901", fams=("@F1@",)),
        _indi("@I3@", birth="1 JAN 1902", famc=("@F1@",), fams=("@F2@",)),
        _indi("@I4@", birth="1 JAN 1903"),
        _fam("@F1@", husband="@I4@"),
    )
    result = scan.scan_text(text)
    assert result.count("G") == 1
    assert "@I4@" in result.members("G")[0].line


def test_sections_are_sorted_by_xref_not_file_order():
    text = _export(
        _indi("@I9@", birth="1 JAN 1850", death="2 FEB 1851"),
        _indi("@I3@", birth="1 JAN 1840", death="2 FEB 1841"),
    )
    assert [member.line.split()[1] for member in scan.scan_text(text).members("A")] == [
        "@I3@", "@I9@",
    ]


# --- name-free rendering -------------------------------------------------


def test_render_report_prints_no_name_or_place():
    text = _export(
        _indi("@I1@", given="Karl", surname="Kienholz",
              birth="1 JAN 1800", place="Neu Arcis", death="2 FEB 1850"),
        _indi("@I2@", given="Anna", surname="Rau",
              birth="6 NOV 1930", place="Leipzig"),
        _indi("@I3@", given="Anna", surname="Rau",
              birth="6 NOV 1930", place="Leipzig"),
    )
    rendered = scan.render_report(scan.scan_text(text))
    for personal in ("Karl", "Kienholz", "Anna", "Rau", "Neu Arcis", "Leipzig"):
        assert personal not in rendered
    assert "@I1@" in rendered
    assert "2 FEB 1850" in rendered
    assert "INDI=3 FAM=0" in rendered


# --- calibration / CLI ---------------------------------------------------


def test_expect_passes_when_counts_match(tmp_path, capsys):
    path = _write(tmp_path, _export(_indi("@I1@", birth="1 JAN 1800", death="2 FEB 1850")))
    assert scan.main([str(path), "--expect", "A=1,B=0,C=0,D=0,D2=0,E=0,F=0,G=1"]) == 0
    assert "(count: 1)" in capsys.readouterr().out


def test_expect_fails_with_a_measured_mismatch(tmp_path, capsys):
    path = _write(tmp_path, _export(_indi("@I1@", birth="1 JAN 1800", death="2 FEB 1850")))
    assert scan.main([str(path), "--expect", "A=2"]) == 1
    assert "expected 2 got 1" in capsys.readouterr().err


def test_expect_rejects_a_unknown_letter(tmp_path):
    path = _write(tmp_path, _export(_indi("@I1@")))
    with pytest.raises(SystemExit):
        scan.main([str(path), "--expect", "H=1"])


def test_json_output_carries_counts_and_no_names(tmp_path, capsys):
    path = _write(tmp_path, _export(_indi("@I1@", given="Karl", birth="1 JAN 1800",
                                          death="2 FEB 1850")))
    assert scan.main([str(path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"]["A"] == 1
    assert payload["individuals"] == 1
    assert "Karl" not in json.dumps(payload)


def test_missing_export_and_non_gedcom_input_are_refused(tmp_path, capsys):
    with pytest.raises(SystemExit):
        scan.main([str(tmp_path / "absent.ged")])
    bad = tmp_path / "notes.txt"
    bad.write_text("this is not a gedcom file at all\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        scan.main([str(bad)])


def test_export_without_indi_records_is_refused(tmp_path):
    """An empty scan is not evidence: a header-only export fails closed."""
    empty = _write(tmp_path, "0 HEAD\n1 CHAR UTF-8\n0 TRLR\n", "empty.ged")
    with pytest.raises(SystemExit):
        scan.main([str(empty)])


# --- diff attribution ----------------------------------------------------


def _before_after_pair() -> tuple[str, str]:
    before = _export(
        _indi("@I1@", birth="15 MAY 1844", death="28 DEC 1864", stid="younger-old"),
        _indi("@I2@", given="Christina", birth="31 AUG 1866", stid="infant-birth"),
        _indi("@I3@", given="Christina", death="20 OCT 1867", stid="infant-death"),
        _fam("@F1@", husband="@I1@", children=("@I2@", "@I3@")),
    )
    after = _export(
        _indi("@I1@", birth="15 MAY 1844", stid="younger-new"),
        _indi("@I2@", given="Christina", birth="31 AUG 1866",
              death="20 OCT 1867", stid="infant-birth"),
        _indi("@I3@", birth="1809", place="Poland", death="28 DEC 1864", stid="elder"),
        _indi("@I4@", given="Anna", birth="1 JAN 1850", stid="wife"),
        _fam("@F1@", husband="@I1@", wife="@I4@", children=("@I2@",)),
    )
    return before, after


def test_diff_attributes_the_intended_deltas(tmp_path):
    before_text, after_text = _before_after_pair()
    before = scan.scan_gedcom(_write(tmp_path, before_text, "before.ged"))
    after = scan.scan_gedcom(_write(tmp_path, after_text, "after.ged"))
    diffs = {diff.letter: diff for diff in scan.diff_scans(before, after)}

    # A: the younger identity's death is gone (dropped, identity survives).
    assert diffs["A"].dropped == 1
    # E: the father-only family is dropped (its b-less child identity is gone).
    assert diffs["E"].gone == 1
    # C: the impossible child row is gone (the death no longer exists).
    assert diffs["C"].base == 1
    assert diffs["C"].after == 0
    assert diffs["C"].dropped == 1


def test_diff_new_instance_is_the_only_bucket_an_unchanged_class_may_not_grow(tmp_path):
    before_text = _export(
        _indi("@I1@", birth="1 JAN 1820"),
        _indi("@I2@", given="Anna", birth="1 JAN 1849"),
        _indi("@I3@", given="Frieda", birth="1 JAN 1848"),
        _fam("@F1@", husband="@I1@", children=("@I2@",), marriage="1 JAN 1950"),
    )
    after_text = _export(
        _indi("@I1@", birth="1 JAN 1820"),
        _indi("@I2@", given="Anna", birth="1 JAN 1849"),
        _indi("@I3@", given="Frieda", birth="1 JAN 1848", stid="new"),
        _fam("@F1@", husband="@I1@",
             children=("@I2@", "@I3@"), marriage="1 JAN 1950"),
    )
    before = scan.scan_gedcom(_write(tmp_path, before_text, "before.ged"))
    after = scan.scan_gedcom(_write(tmp_path, after_text, "after.ged"))
    diff = {entry.letter: entry for entry in scan.diff_scans(before, after)}["B"]
    # The new pre-marital child who already existed as a person is a new
    # INSTANCE of the class -- not a population effect.
    assert diff.new_instance == 1
    assert diff.shared == 1
    assert diff.new == 0


def test_diff_counts_a_participant_new_to_the_export_as_population(tmp_path):
    before_text = _export(
        _indi("@I1@", birth="1 JAN 1820"),
        _fam("@F1@", husband="@I1@", marriage="1 JAN 1950"),
    )
    after_text = _export(
        _indi("@I1@", birth="1 JAN 1820"),
        _indi("@I2@", given="Anna", birth="1 JAN 1849", stid="new"),
        _fam("@F1@", husband="@I1@", children=("@I2@",), marriage="1 JAN 1950"),
    )
    before = scan.scan_gedcom(_write(tmp_path, before_text, "before.ged"))
    after = scan.scan_gedcom(_write(tmp_path, after_text, "after.ged"))
    diff = {entry.letter: entry for entry in scan.diff_scans(before, after)}["B"]
    assert diff.new == 1
    assert diff.new_instance == 0


def test_diff_dropped_versus_gone_separates_identity_loss(tmp_path):
    before_text = _export(
        _indi("@I1@", birth="1 JAN 1820"),
        _indi("@I2@", given="Anna", birth="1 JAN 1849", stid="kept"),
        _indi("@I3@", given="Frieda", birth="1 JAN 1848", stid="lost"),
        _fam("@F1@", husband="@I1@",
             children=("@I2@", "@I3@"), marriage="1 JAN 1950"),
    )
    after_text = _export(
        _indi("@I1@", birth="1 JAN 1820"),
        _indi("@I2@", given="Anna", birth="1 JAN 1849", stid="kept"),
        _fam("@F1@", husband="@I1@", children=("@I2@",), marriage="1 JAN 1950"),
    )
    before = scan.scan_gedcom(_write(tmp_path, before_text, "before.ged"))
    after = scan.scan_gedcom(_write(tmp_path, after_text, "after.ged"))
    diff = {entry.letter: entry for entry in scan.diff_scans(before, after)}["B"]
    assert diff.shared == 1
    assert diff.gone == 1
    assert diff.dropped == 0


# --- intended-delta checks ----------------------------------------------


def _intended_before() -> str:
    return _export(
        _indi("@I10@", birth="15 MAY 1844", death="28 DEC 1864", stid="younger-old"),
        _indi("@I11@", given="Christina", death="20 OCT 1867", stid="phantom-christina"),
        _indi("@I12@", given="Johann", death="28 JAN 1870", stid="phantom-johann"),
        _indi("@I13@", given="Katharine", birth="25 FEB 1871", stid="infant-katharine"),
        _indi("@I14@", given="Johann", birth="23 JAN 1870", stid="infant-johann"),
        _indi("@I15@", given="Christina", birth="31 AUG 1866", stid="infant-christina"),
        _indi("@I16@", given="Johann", birth="22 JAN 1874", stid="infant-johann-2"),
        _indi("@I17@", given="Anna", birth="1 JAN 1850", stid="mother"),
        _indi("@I18@", given="Anna", birth="1 JAN 1865", stid="child-after-death"),
        _fam("@F10@", husband="@I10@", children=("@I11@", "@I12@")),
        _fam("@F11@", husband="@I10@", children=("@I18@",)),
    )


def _intended_after() -> str:
    return _export(
        _indi("@I10@", birth="15 MAY 1844", stid="younger-new"),
        _indi("@I11@", given="Christina", birth="31 AUG 1866",
              death="20 OCT 1867", stid="infant-christina"),
        _indi("@I12@", given="Johann", birth="23 JAN 1870",
              death="28 JAN 1870", stid="infant-johann"),
        _indi("@I13@", given="Katharine", birth="25 FEB 1871",
              death="27 FEB 1871", stid="infant-katharine"),
        _indi("@I14@", given="Johann", birth="22 JAN 1874",
              death="23 JAN 1874", stid="infant-johann-2"),
        _indi("@I15@", birth="1809", place="Poland", death="28 DEC 1864", stid="elder"),
        _indi("@I16@", given="Anna", birth="1 JAN 1850", stid="mother"),
        _indi("@I17@", given="Anna", birth="1 JAN 1865", stid="child-after-death"),
        _fam("@F10@", husband="@I10@", wife="@I16@",
             children=("@I11@", "@I12@", "@I13@", "@I14@", "@I17@")),
    )


def _checks(tmp_path):
    before = scan.scan_gedcom(_write(tmp_path, _intended_before(), "before.ged"))
    after = scan.scan_gedcom(_write(tmp_path, _intended_after(), "after.ged"))
    return {check.check_id: check for check in scan.intended_checks(before, after)}


def test_intended_checks_pass_on_the_corrected_shape(tmp_path):
    checks = _checks(tmp_path)
    assert set(checks) == {
        "A-younger-death-removed",
        "A-elder-death-added",
        "C-impossible-children-cleared",
        "E-phantom-father-only-family-gone",
        "A-infant-deaths-attached",
    }
    assert all(check.ok for check in checks.values()), {
        key: check.detail for key, check in checks.items() if not check.ok
    }


def test_younger_keeping_the_withheld_death_fails_the_intended_check(tmp_path):
    after_text = _intended_after().replace(
        _indi("@I10@", birth="15 MAY 1844", stid="younger-new"),
        _indi("@I10@", birth="15 MAY 1844", death="28 DEC 1864", stid="younger-new"),
    )
    before = scan.scan_gedcom(_write(tmp_path, _intended_before(), "before.ged"))
    after = scan.scan_gedcom(_write(tmp_path, after_text, "after.ged"))
    checks = {check.check_id: check for check in scan.intended_checks(before, after)}
    assert not checks["A-younger-death-removed"].ok


def test_missing_elder_death_fails_the_intended_check(tmp_path):
    after_text = _intended_after().replace(
        _indi("@I15@", birth="1809", place="Poland", death="28 DEC 1864", stid="elder"),
        _indi("@I15@", birth="1809", place="Poland", stid="elder"),
    )
    before = scan.scan_gedcom(_write(tmp_path, _intended_before(), "before.ged"))
    after = scan.scan_gedcom(_write(tmp_path, after_text, "after.ged"))
    checks = {check.check_id: check for check in scan.intended_checks(before, after)}
    assert not checks["A-elder-death-added"].ok


def test_unfolded_infants_fail_the_intended_check(tmp_path):
    before = scan.scan_gedcom(_write(tmp_path, _intended_before(), "before.ged"))
    # Drop the fold: the infant birth identities exist without their deaths.
    after = scan.scan_gedcom(_write(tmp_path, _intended_before(), "after.ged"))
    checks = {check.check_id: check for check in scan.intended_checks(before, after)}
    assert not checks["A-infant-deaths-attached"].ok


def test_surviving_two_child_phantom_family_fails_the_intended_check(tmp_path):
    after_text = _intended_after() + _fam(
        "@F12@", husband="@I10@", children=("@I17@", "@I16@"),
    )
    before = scan.scan_gedcom(_write(tmp_path, _intended_before(), "before.ged"))
    after = scan.scan_gedcom(_write(tmp_path, after_text, "after.ged"))
    checks = {check.check_id: check for check in scan.intended_checks(before, after)}
    assert not checks["E-phantom-father-only-family-gone"].ok


# --- diff CLI -----------------------------------------------------------


def test_diff_cli_exits_zero_when_intended_deltas_hold(tmp_path, capsys):
    before = _write(tmp_path, _intended_before(), "before.ged")
    after = _write(tmp_path, _intended_after(), "after.ged")
    assert scan.main(["--diff", str(before), str(after), "--assert-intended"]) == 0
    out = capsys.readouterr().out
    assert "verdict=pass" in out
    assert "section  base  after" in out


def test_diff_cli_exits_one_when_a_delta_is_missing(tmp_path, capsys):
    before = _write(tmp_path, _intended_before(), "before.ged")
    after = _write(tmp_path, _intended_before(), "after.ged")
    assert scan.main(["--diff", str(before), str(after), "--assert-intended"]) == 1
    assert "verdict=fail" in capsys.readouterr().out


def test_require_unchanged_flags_a_new_instance(tmp_path, capsys):
    before_text = _export(
        _indi("@I1@", birth="1 JAN 1820"),
        _indi("@I2@", given="Anna", birth="1 JAN 1849", stid="kept"),
        _fam("@F1@", husband="@I1@", children=(), marriage="1 JAN 1950"),
    )
    after_text = _export(
        _indi("@I1@", birth="1 JAN 1820"),
        _indi("@I2@", given="Anna", birth="1 JAN 1849", stid="kept"),
        _fam("@F1@", husband="@I1@", children=("@I2@",), marriage="1 JAN 1950"),
    )
    before = _write(tmp_path, before_text, "before.ged")
    after = _write(tmp_path, after_text, "after.ged")
    assert scan.main(["--diff", str(before), str(after), "--require-unchanged", "B"]) == 1
    assert "[FLAG] B: new_instance=1" in capsys.readouterr().out


def test_diff_json_is_name_free_and_carries_the_attribution(tmp_path, capsys):
    before = _write(tmp_path, _intended_before(), "before.ged")
    after = _write(tmp_path, _intended_after(), "after.ged")
    assert scan.main(["--diff", str(before), str(after), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    letters = [entry["letter"] for entry in payload["sections"]]
    assert letters == list(scan.SECTION_ORDER)
    assert payload["before"]["individuals"] == 9
    assert payload["after"]["individuals"] == 8
    assert "Kienholz" not in json.dumps(payload)


def test_diff_requires_two_paths(tmp_path):
    with pytest.raises(SystemExit):
        scan.main(["--diff", str(tmp_path / "one.ged")])
