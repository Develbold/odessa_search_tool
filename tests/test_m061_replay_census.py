"""Tests for the M061/S05 two-Karl replay census (``scripts/m061_replay_census.py``).

The census is the measurement instrument for the S05 replay: it resolves the
split father's identities by name, requires their spouse sets to be disjoint,
requires each named child to sit under one father identity plus that father's
one recorded spouse, and counts the export-wide duplicate-child-set shape the
M060 census also gates.

These tests pin the instrument, not the milestone's conclusion: a wrong
reading here would misreport the replay evidence in either direction. Every
fixture is built inline with synthetic-pool names (INV-05) -- no register
row shape, no real personal data.
"""

from __future__ import annotations

import csv
import importlib.util
import sys
from pathlib import Path

_SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent / "scripts" / "m061_replay_census.py"
)

_PEOPLE_COLUMNS = [
    "id", "stable_id", "given_name", "surname", "other_given_names",
    "other_surnames", "father", "mother", "spouses", "sex", "birth_year",
    "birth_place", "death_year", "death_place", "depth_discovered", "notes",
    "sources",
]
_RELATIONSHIP_COLUMNS = [
    "person_a_id", "person_a_name", "relation_type", "person_b_id",
    "person_b_name", "confidence", "pattern", "document_url",
    "evidence_snippet",
]


def _load_script():
    """Import the script by path without adding ``scripts/`` to sys.path."""
    spec = importlib.util.spec_from_file_location("m061_replay_census", _SCRIPT_PATH)
    assert spec is not None, "m061_replay_census.py must stay importable"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _person(person_id, given, surname, birth_year=""):
    return {
        "id": person_id,
        "stable_id": f"stable-{person_id}",
        "given_name": given,
        "surname": surname,
        "birth_year": birth_year,
    }


def _edge(person_a, rel_type, person_b, pattern="synthetic"):
    return {
        "person_a_id": person_a,
        "person_a_name": "",
        "relation_type": rel_type,
        "person_b_id": person_b,
        "person_b_name": "",
        "confidence": "0.85",
        "pattern": pattern,
        "document_url": "https://example.invalid/synthetic.txt",
        "evidence_snippet": "synthetic row",
    }


def _write_export(directory: Path, people, relationships) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    people_path = directory / "Synthetic_people.csv"
    relationships_path = directory / "Synthetic_relationships.csv"
    with people_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=_PEOPLE_COLUMNS)
        writer.writeheader()
        for row in people:
            writer.writerow({column: row.get(column, "") for column in _PEOPLE_COLUMNS})
    with relationships_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=_RELATIONSHIP_COLUMNS)
        writer.writeheader()
        for row in relationships:
            writer.writerow({
                column: row.get(column, "") for column in _RELATIONSHIP_COLUMNS
            })
    return directory


def _split_export(directory: Path) -> Path:
    """The post-split shape: two same-named fathers, one wife each, and one
    child under the second father (the 1884-shaped child of the milestone)."""
    people = [
        _person("P1", "Ludwig", "Kienholz", "6 Jul 1856"),
        _person("P2", "Anna", "Quellmoor", "9 Apr 1855"),
        _person("P3", "Christine", "Gottlieb"),
        _person("P4", "Emil", "Kienholz", "1877"),
        _person("P5", "Gustav", "Kienholz", "1881"),
        _person("P6", "Euphrosina", "Kienholz", "1884"),
        _person("P7", "Ludwig", "Kienholz"),
    ]
    relationships = [
        _edge("P1", "spouse", "P2"),
        _edge("P7", "spouse", "P3"),
        _edge("P1", "parent-child", "P4"),
        _edge("P2", "parent-child", "P4"),
        _edge("P1", "parent-child", "P5"),
        _edge("P2", "parent-child", "P5"),
        _edge("P7", "parent-child", "P6"),
        _edge("P3", "parent-child", "P6"),
    ]
    return _write_export(directory, people, relationships)


# ---------------------------------------------------------------------------
# The split shape
# ---------------------------------------------------------------------------


def test_split_father_reports_two_identities_with_disjoint_wives(tmp_path):
    mod = _load_script()
    export = mod.Export(_split_export(tmp_path / "export"))
    block = mod.father_block(export, "Ludwig|Kienholz")

    assert block["identity_count"] == 2
    assert block["spouse_sets_disjoint"] is True
    assert block["max_spouses_on_one_identity"] == 1
    assert block["same_year_duplicate_groups"] == {}
    assert all(block["checks"].values()), block["checks"]


def test_child_under_the_second_father_holds_that_father_and_his_wife(tmp_path):
    mod = _load_script()
    export = mod.Export(_split_export(tmp_path / "export"))
    father_ids = [entry["id"] for entry in
                  mod.father_block(export, "Ludwig|Kienholz")["identities"]]

    block = mod.child_block(export, "later", "Euphrosina|Kienholz|1884", father_ids)

    assert block["found"] is True
    assert block["father_id"] == "P7"
    assert block["mother_id"] == "P3"
    assert block["passed"] is True
    assert all(block["checks"].values()), block["checks"]


def test_child_under_the_wrong_mother_fails_the_spouse_check(tmp_path):
    """A child whose second parent is not the father's recorded spouse is not
    the split's answer, even when the ids resolve."""
    mod = _load_script()
    directory = _split_export(tmp_path / "export")
    relationships = list(csv.DictReader(
        (directory / "Synthetic_relationships.csv").open(encoding="utf-8")))
    # Re-point the 1884 child's mother onto the FIRST father's wife.
    for row in relationships:
        if row["person_b_id"] == "P6" and row["person_a_id"] == "P3":
            row["person_a_id"] = "P2"
    _write_export(directory, list(csv.DictReader(
        (directory / "Synthetic_people.csv").open(encoding="utf-8"))), relationships)

    export = mod.Export(directory)
    father_ids = [entry["id"] for entry in
                  mod.father_block(export, "Ludwig|Kienholz")["identities"]]
    block = mod.child_block(export, "later", "Euphrosina|Kienholz|1884", father_ids)

    assert block["father_id"] == "P7"
    assert block["checks"]["mother_is_the_fathers_recorded_spouse"] is False
    assert block["passed"] is False


def test_a_missing_probe_child_is_reported_without_gating(tmp_path):
    """A probe role that is absent from the export must be reported, and must
    not flip ``all_checks_true`` -- absence is evidence, not a silent pass."""
    mod = _load_script()
    export = mod.Export(_split_export(tmp_path / "export"))
    result = mod.census(
        export, "Ludwig|Kienholz",
        children={"later": "Euphrosina|Kienholz|1884"},
        probes={"earlier": "Johann|Kienholz|1881"},
        baseline=None,
    )

    assert result["probe_children"]["earlier"]["found"] is False
    assert result["probe_children"]["earlier"]["ids"] == []
    assert result["all_checks_true"] is True


# ---------------------------------------------------------------------------
# Duplicate child sets and baseline comparison
# ---------------------------------------------------------------------------


def test_shared_child_sets_are_counted_by_identity(tmp_path):
    """Two families holding the same children is the duplicate family shape.

    Ids are re-assigned per export, so the counter compares child IDENTITIES
    (name + stated year): the second family's child is a duplicate identity of
    the first's, which is exactly the corpus shape the counter exists for."""
    mod = _load_script()
    people = [
        _person("P1", "Ludwig", "Kienholz", "1850"),
        _person("P2", "Anna", "Quellmoor"),
        _person("P10", "Ludwig", "Kienholz"),
        _person("P11", "Anna", "Quellmoor"),
        _person("P4", "Emil", "Kienholz", "1877"),
        _person("P12", "Emil", "Kienholz", "1877"),
    ]
    relationships = [
        _edge("P1", "parent-child", "P4"),
        _edge("P2", "parent-child", "P4"),
        _edge("P10", "parent-child", "P12"),
        _edge("P11", "parent-child", "P12"),
    ]
    directory = _write_export(tmp_path / "export", people, relationships)

    counts = mod.Export(directory).duplicated_child_sets()

    assert counts["families"] == 2
    assert counts["shared_child_sets"] == 1
    # Two documents stating each edge is a row repeat, not a shared set.
    assert counts["duplicate_parent_child_rows"] == 0


def test_baseline_comparison_reports_before_and_after(tmp_path):
    """The before/after block is read from the baseline export: one father
    holding two wives before, two fathers with one wife each after."""
    mod = _load_script()
    after = _split_export(tmp_path / "after")
    people = [
        _person("P1", "Ludwig", "Kienholz", "6 Jul 1856"),
        _person("P2", "Anna", "Quellmoor", "9 Apr 1855"),
        _person("P3", "Christine", "Gottlieb"),
        _person("P6", "Euphrosina", "Kienholz", "1884"),
    ]
    relationships = [
        _edge("P1", "spouse", "P2"),
        _edge("P1", "spouse", "P3"),
        _edge("P1", "parent-child", "P6"),
        _edge("P3", "parent-child", "P6"),
    ]
    before = _write_export(tmp_path / "before", people, relationships)

    result = mod.census(
        mod.Export(Path(after)), "Ludwig|Kienholz",
        children={"later": "Euphrosina|Kienholz|1884"}, probes={},
        baseline=mod.Export(Path(before)),
    )

    assert result["father"]["identity_count"] == 2
    assert result["baseline_family"]["father"]["identity_count"] == 1
    assert result["baseline_family"]["father"]["max_spouses_on_one_identity"] == 2
    assert result["baseline_family"]["children"]["later"]["father_id"] == "P1"


# ---------------------------------------------------------------------------
# The fused shape: the split correctly refuses a union without a second date
# ---------------------------------------------------------------------------


def test_fused_mode_asserts_one_identity_holding_both_wives(tmp_path):
    """``--expect-fused`` reports the refusal shape as the expected result.

    The measured corpus shape (M061/S05): the father's second union holds ONE
    dated child, so the documented gate
    (``MIN_DATED_CHILDREN_PER_CONCURRENT_UNION``) refuses the split and the
    identity keeps both recorded wives. Without this mode the census would
    demand two identities and report the corpus finding as a failure; the mode
    is what lets the replay evidence record the refusal as the measured
    answer.
    """
    mod = _load_script()
    directory = _split_export(tmp_path / "fused")
    # Fuse the pair back: one father, both wives, one dated child each side.
    people = [
        _person("P1", "Ludwig", "Kienholz", "6 Jul 1856"),
        _person("P2", "Anna", "Quellmoor", "9 Apr 1855"),
        _person("P3", "Christine", "Gottlieb"),
        _person("P5", "Johann", "Kienholz", "1881"),
        _person("P6", "Euphrosina", "Kienholz", "1884"),
    ]
    relationships = [
        _edge("P1", "spouse", "P2"),
        _edge("P1", "spouse", "P3"),
        _edge("P1", "parent-child", "P5"),
        _edge("P2", "parent-child", "P5"),
        _edge("P1", "parent-child", "P6"),
        _edge("P3", "parent-child", "P6"),
    ]
    fused = _write_export(directory, people, relationships)

    block = mod.father_block(mod.Export(fused), "Ludwig|Kienholz",
                             expect_identities=1)
    assert block["identity_count"] == 1
    assert block["max_spouses_on_one_identity"] == 2
    assert block["checks"]["one_identity"] is True
    assert block["checks"]["identity_holds_two_spouses"] is True
    assert all(block["checks"].values()), block["checks"]

    # The same export read in the two-identity mode must NOT pass: the mode is
    # an assertion about the expected shape, never a way to make a split pass.
    split_mode = mod.father_block(mod.Export(fused), "Ludwig|Kienholz")
    assert split_mode["checks"]["two_identities"] is False
    assert split_mode["identity_count"] == 1

    # A child gated in fused mode is still required to sit under the one
    # identity plus that identity's recorded spouse -- no single-spouse gate.
    result = mod.census(
        mod.Export(fused), "Ludwig|Kienholz",
        children={"later": "Euphrosina|Kienholz|1884"},
        probes={"earlier": "Johann|Kienholz|1881"}, baseline=None,
        expect_identities=1,
    )
    assert result["all_checks_true"] is True, result["checks"]
    assert result["children"]["later"]["father_id"] == "P1"
    assert result["children"]["later"]["mother_id"] == "P3"
    assert result["children"]["later"]["checks"].get(
        "father_has_exactly_one_spouse") is None
