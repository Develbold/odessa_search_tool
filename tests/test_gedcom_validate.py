"""Structural validation of written GEDCOM (M052/S03 T02).

``odessa_tool.gedcom_validate`` is the read-back check for the hand-rolled
writer: it parses the file into level-0 records, resolves every
cross-reference and reports what it finds. These tests pin its two
classes of finding -- structural breakage (an error) versus a legitimately
repeated content binding (a warning) -- against a small hand-built file,
so a failure names the rule the validator got wrong rather than depending
on the writer's output. One test does validate real ``write_gedcom``
output, because the module exists to check that output and an acceptance
check that only its own fixtures satisfy is worthless.

All names come from the synthetic pool (INV-05); no network or cache is
involved.
"""

from __future__ import annotations

import pytest

from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.gedcom_validate import validate_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

# Three people, one marriage, one child, one sibling-ish same-name pair and
# one cited source. Deliberately hand-written (not writer output) so the
# counts are independent of the exporter: 3 INDI, 1 FAM, 1 SOUR.
_VALID = """\
0 HEAD
1 SOUR odessa_tool
2 NAME odessa_tool
1 GEDC
2 VERS 5.5.1
2 FORM LINEAGE-LINKED
1 CHAR UTF-8
0 @I1@ INDI
1 NAME Sterbweiderich /Mustermann/
1 _STID stid-father
1 _SID P1
1 SEX M
1 FAMS @F1@
0 @I2@ INDI
1 NAME Christine /Mueller/
1 _STID stid-mother
1 _SID P2
1 SEX F
1 FAMS @F1@
0 @I3@ INDI
1 NAME Karl /Mustermann/
1 _STID stid-child
1 _SID P3
1 SEX M
1 FAMC @F1@
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
1 CHIL @I3@
1 MARR
2 DATE 1 JAN 1900
2 SOUR @S1@
0 @S1@ SOUR
1 TITL https://example.invalid/sheet.txt
0 TRLR
"""


def _write(tmp_path, text: str):
    path = tmp_path / "tree.ged"
    path.write_text(text, encoding="utf-8")
    return path


def _codes(report: dict, kind: str = "errors") -> set[str]:
    return {issue["code"] for issue in report[kind]}


# ---------------------------------------------------------------------------
# The happy path and the counts
# ---------------------------------------------------------------------------

def test_valid_synthetic_gedcom_is_ok(tmp_path):
    report = validate_gedcom(_write(tmp_path, _VALID))

    assert report["ok"] is True
    assert report["errors"] == []
    assert report["warnings"] == []


def test_counts_match_the_hand_built_file(tmp_path):
    report = validate_gedcom(_write(tmp_path, _VALID))

    assert report["counts"] == {
        "indi": 3,
        "fam": 1,
        "sour": 1,
        "unique_sid": 3,
        "duplicate_stid_groups": 0,
    }


def test_report_names_the_validated_path(tmp_path):
    path = _write(tmp_path, _VALID)

    report = validate_gedcom(path)

    assert report["path"] == str(path)


def test_validator_does_not_mutate_the_file(tmp_path):
    path = _write(tmp_path, _VALID)
    before = path.read_bytes()

    validate_gedcom(path)

    assert path.read_bytes() == before


def test_writer_output_validates_clean(tmp_path):
    """The real exporter's output must satisfy its own validator."""
    graph = PersonGraph()
    father = graph.get_or_create_person("Sterbweiderich", "Mustermann", VARIANTS, 0)
    mother = graph.get_or_create_person("Christine", "Mueller", VARIANTS, 0)
    child = graph.get_or_create_person("Karl", "Mustermann", VARIANTS, 1)

    def rel(kind, a, b, confidence=0.9):
        return Relationship(
            type=kind, person_a=a.id, person_b=b.id, confidence=confidence,
            evidence=Evidence(
                document_url="https://example.invalid/sheet.txt",
                search_name="test", category="",
                snippet_text="synthetic fixture edge", pattern_name="test",
            ),
        )

    graph.add_relationship(rel("spouse", father, mother))
    graph.add_relationship(rel("parent-child", father, child))
    graph.add_relationship(rel("parent-child", mother, child))

    path = tmp_path / "written.ged"
    write_gedcom(graph, path, 0.5, root_id=child.id)

    report = validate_gedcom(path)

    assert report["ok"] is True, report["errors"]
    assert report["counts"]["indi"] == 3
    assert report["counts"]["fam"] == 1
    assert report["counts"]["unique_sid"] == 3


# ---------------------------------------------------------------------------
# Duplicate identity
# ---------------------------------------------------------------------------

def test_duplicate_sid_is_an_error(tmp_path):
    text = _VALID.replace("1 _SID P3", "1 _SID P1")

    report = validate_gedcom(_write(tmp_path, text))

    assert report["ok"] is False
    assert "duplicate_sid" in _codes(report)
    assert report["counts"]["unique_sid"] == 2
    message = next(
        issue["message"] for issue in report["errors"]
        if issue["code"] == "duplicate_sid"
    )
    assert "P1" in message and "@I1@" in message and "@I3@" in message


def test_duplicate_sid_within_one_record_is_an_error(tmp_path):
    text = _VALID.replace("1 _SID P3", "1 _SID P1\n1 _SID P1")

    report = validate_gedcom(_write(tmp_path, text))

    assert "duplicate_sid" in _codes(report)


def test_two_distinct_sids_on_one_record_is_an_error(tmp_path):
    text = _VALID.replace("1 _SID P3", "1 _SID P3\n1 _SID P4")

    report = validate_gedcom(_write(tmp_path, text))

    assert report["ok"] is False
    assert "multiple_sid" in _codes(report)
    assert report["counts"]["unique_sid"] == 4  # the ambiguity is visible


def test_missing_sid_is_an_error(tmp_path):
    text = _VALID.replace("1 _SID P2\n", "")

    report = validate_gedcom(_write(tmp_path, text))

    assert report["ok"] is False
    assert "missing_sid" in _codes(report)
    assert report["counts"]["unique_sid"] == 2


def test_duplicate_stid_is_only_a_warning(tmp_path):
    text = _VALID.replace("1 _STID stid-child", "1 _STID stid-father")

    report = validate_gedcom(_write(tmp_path, text))

    assert report["ok"] is True
    assert report["errors"] == []
    assert "duplicate_stid" in _codes(report, "warnings")
    assert report["counts"]["duplicate_stid_groups"] == 1
    message = report["warnings"][0]["message"]
    assert "stid-father" in message and "@I1@" in message and "@I3@" in message


# ---------------------------------------------------------------------------
# Dangling references
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tag", ["FAMC", "FAMS"])
def test_dangling_family_link_is_an_error(tmp_path, tag):
    text = _VALID.replace(f"1 {tag} @F1@", f"1 {tag} @F9@")

    report = validate_gedcom(_write(tmp_path, text))

    assert report["ok"] is False
    assert "dangling_fam" in _codes(report)
    message = next(
        issue["message"] for issue in report["errors"]
        if issue["code"] == "dangling_fam"
    )
    assert tag in message and "@F9@" in message
    broken_line = next(
        number for number, line in enumerate(text.splitlines(), start=1)
        if f"1 {tag} @F9@" in line
    )
    assert f"line {broken_line}" in message


@pytest.mark.parametrize("tag,current", [("HUSB", "@I1@"), ("WIFE", "@I2@"), ("CHIL", "@I3@")])
def test_dangling_family_member_is_an_error(tmp_path, tag, current):
    text = _VALID.replace(f"1 {tag} {current}", f"1 {tag} @I9@")
    assert f"1 {tag} @I9@" in text, "fixture edit did not apply"

    report = validate_gedcom(_write(tmp_path, text))

    assert report["ok"] is False
    assert "dangling_indi" in _codes(report)
    message = next(
        issue["message"] for issue in report["errors"]
        if issue["code"] == "dangling_indi"
    )
    assert tag in message and "@I9@" in message


def test_dangling_source_citation_is_an_error(tmp_path):
    text = _VALID.replace("2 SOUR @S1@", "2 SOUR @S9@")

    report = validate_gedcom(_write(tmp_path, text))

    assert report["ok"] is False
    assert "dangling_sour" in _codes(report)
    message = report["errors"][0]["message"]
    assert "@S9@" in message


def test_citation_on_an_indi_is_checked_too(tmp_path):
    text = _VALID.replace("1 SEX M\n1 FAMC", "1 SEX M\n2 SOUR @S9@\n1 FAMC")

    report = validate_gedcom(_write(tmp_path, text))

    assert "dangling_sour" in _codes(report)


def test_bare_source_name_in_head_is_not_a_reference(tmp_path):
    """``1 SOUR odessa_tool`` is a name, not an xref pointer."""
    report = validate_gedcom(_write(tmp_path, _VALID))

    assert report["ok"] is True


def test_family_without_members_is_an_error(tmp_path):
    text = _VALID.replace(
        "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n1 CHIL @I3@\n",
        "0 @F1@ FAM\n",
    )
    # Keep the FAM record present but empty; drop the now-dangling links.
    text = text.replace("1 FAMS @F1@\n", "").replace("1 FAMC @F1@\n", "")
    assert "0 @F1@ FAM\n1 MARR" in text, "fixture edit did not apply"

    report = validate_gedcom(_write(tmp_path, text))

    assert report["ok"] is False
    assert "empty_fam" in _codes(report)


def test_malformed_reference_value_is_reported(tmp_path):
    text = _VALID.replace("1 FAMC @F1@", "1 FAMC F1")

    report = validate_gedcom(_write(tmp_path, text))

    assert "dangling_fam" in _codes(report)
    message = next(
        issue["message"] for issue in report["errors"]
        if issue["code"] == "dangling_fam"
    )
    assert "malformed" in message and "'F1'" in message


# ---------------------------------------------------------------------------
# Scope, malformed input and file errors
# ---------------------------------------------------------------------------

def test_scope_check_accepts_the_stated_person_set(tmp_path):
    path = _write(tmp_path, _VALID)

    report = validate_gedcom(path, only_person_ids={"P1", "P2", "P3"})

    assert report["ok"] is True


def test_scope_check_rejects_an_extra_person(tmp_path):
    path = _write(tmp_path, _VALID)

    report = validate_gedcom(path, only_person_ids={"P1", "P2"})

    assert report["ok"] is False
    assert "out_of_scope_indi" in _codes(report)
    assert report["errors"][0]["record"] == "@I3@"


def test_malformed_line_is_an_error_but_the_rest_is_still_read(tmp_path):
    text = _VALID.replace("1 SEX M", "not a gedcom line")

    report = validate_gedcom(_write(tmp_path, text))

    assert report["ok"] is False
    assert "malformed_line" in _codes(report)
    # The rest of the file was still parsed and counted.
    assert report["counts"]["indi"] == 3


def test_orphan_subordinate_line_is_an_error(tmp_path):
    text = "1 SOUR odessa_tool\n" + _VALID

    report = validate_gedcom(_write(tmp_path, text))

    assert report["ok"] is False
    assert "orphan_line" in _codes(report)


def test_duplicate_xref_is_an_error(tmp_path):
    text = _VALID.replace("0 TRLR", "0 @I1@ INDI\n1 _SID P4\n0 TRLR")

    report = validate_gedcom(_write(tmp_path, text))

    assert report["ok"] is False
    assert "duplicate_xref" in _codes(report)
    # The first definition wins, so the shadowed record is not counted twice.
    assert report["counts"]["indi"] == 3


def test_undecodable_bytes_do_not_crash_the_report(tmp_path):
    """The file is a diagnostic input, not an encoding assertion: bad bytes
    are replaced and the structure is still reported."""
    path = tmp_path / "bad-bytes.ged"
    path.write_bytes(_VALID.encode("utf-8").replace(b"Mustermann", b"Musterm\xffnn"))

    report = validate_gedcom(path)

    assert report["ok"] is True
    assert report["counts"]["indi"] == 3


def test_blank_and_crlf_lines_are_tolerated(tmp_path):
    text = "\ufeff" + _VALID.replace("\n", "\r\n") + "\r\n"

    report = validate_gedcom(_write(tmp_path, text))

    assert report["ok"] is True, report["errors"]


def test_missing_file_raises_rather_than_reporting(tmp_path):
    """An unreadable path is the caller's error, not a finding about a file."""
    with pytest.raises(FileNotFoundError):
        validate_gedcom(tmp_path / "does-not-exist.ged")
