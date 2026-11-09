"""Tests for scripts/report_identity_defects.py (M042/S02/T01).

The census is the before/after measuring instrument for the whole milestone,
so the tests pin its arithmetic fixture by fixture (one positive and one
negative shape per counter), its determinism (two runs byte-identical), its
name-free output (INV-05: no fixture name and no input path may appear), and
its offline contract (every socket constructor poisoned, plus a static
no-network-import pin).

Fixtures are synthetic-pool names only (INV-05); the real-export check is
skip-guarded because ``odessa_results/`` is gitignored operator state and
must never be a test dependency.
"""

from __future__ import annotations

import csv
import importlib.util
import re
import socket
import sys
from pathlib import Path

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "report_identity_defects.py"
# The real export directory is gitignored operator state; the census test
# against it skips loudly when it is absent (a fresh worktree has none).
_REAL_EXPORT_DIR = Path(__file__).resolve().parent.parent / "odessa_results"

_PEOPLE_COLUMNS = [
    "id", "given_name", "surname", "other_given_names", "other_surnames",
    "father", "mother", "spouses", "sex", "birth_year", "birth_place",
    "death_year", "death_place", "depth_discovered", "notes", "sources",
]
_RELATIONSHIP_COLUMNS = [
    "person_a_id", "person_a_name", "relation_type", "person_b_id",
    "person_b_name", "confidence", "pattern", "document_url", "evidence_snippet",
]


def _load_script():
    """Import the script by path without adding scripts/ to sys.path.

    The module is registered in ``sys.modules`` before execution because the
    script declares a module-level dataclass (dataclasses resolves its
    annotations through ``sys.modules[cls.__module__]``).
    """
    spec = importlib.util.spec_from_file_location("report_identity_defects", _SCRIPT_PATH)
    assert spec is not None, (
        "report_identity_defects.py must stay importable from scripts/ "
        "-- the sync with tests/test_report_identity_defects.py broke"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _person(person_id, given, surname, birth_year=""):
    return {
        "id": person_id,
        "given_name": given,
        "surname": surname,
        "birth_year": birth_year,
    }


def _edge(person_a, rel_type, person_b):
    return {
        "person_a_id": person_a,
        "person_a_name": "",
        "relation_type": rel_type,
        "person_b_id": person_b,
        "person_b_name": "",
    }


def _write_csv(path: Path, columns: list[str], rows: list[dict[str, str]]) -> Path:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row.get(column, "") for column in columns})
    return path


def _write_export(
    directory: Path,
    people: list[dict[str, str]],
    relationships: list[dict[str, str]],
    log_text: str | None = None,
    base: str = "fixture",
) -> tuple[Path, Path, Path | None]:
    directory.mkdir(parents=True, exist_ok=True)
    people_path = _write_csv(directory / f"{base}_people.csv", _PEOPLE_COLUMNS, people)
    relationships_path = _write_csv(
        directory / f"{base}_relationships.csv", _RELATIONSHIP_COLUMNS, relationships
    )
    log_path = None
    if log_text is not None:
        log_path = directory / "search_log_20261101_120000.txt"
        log_path.write_text(log_text, encoding="utf-8")
    return people_path, relationships_path, log_path


def _counter(output: str, key: str) -> str:
    match = re.search(rf"^{re.escape(key)}: (.*)$", output, re.MULTILINE)
    assert match is not None, f"report has no {key!r} line; output was:\n{output}"
    return match.group(1)


# ---------------------------------------------------------------------------
# Importability and the recorded baseline
# ---------------------------------------------------------------------------


def test_script_is_importable_and_exposes_the_census_api():
    mod = _load_script()
    result = mod.census([], [])
    assert result.people_rows == 0
    assert result.relationship_rows == 0
    assert "identity defect census" in mod.format_report(result)


def test_docstring_carries_the_dated_name_free_baseline():
    """The baseline block is the milestone's reference measurement; the
    docstring is where the plan stores it, and it must stay dated and
    name-free (corpus described, never a person listed)."""
    docstring = _load_script().__doc__ or ""
    assert "2026-11" in docstring
    assert "Nov 2026" in docstring
    for measured in (
        "167 of 3,992",
        "91 collisions",
        "192 nodes",
        "662",
        "893 extra over 702 pairs",
    ):
        assert measured in docstring, f"baseline value {measured!r} missing from docstring"
    assert "INV-05" in docstring


# ---------------------------------------------------------------------------
# Counter 1: sibling pairs without a shared parent
# ---------------------------------------------------------------------------


def test_sibling_pairs_without_shared_parent_counts_only_disjoint_parented_pairs():
    mod = _load_script()
    people = [
        _person("c1", "Otto", "Brenner"),
        _person("c2", "Emma", "Brenner"),
        _person("c3", "Karl", "Keller"),
        _person("c4", "Marta", "Vogt"),
        _person("p1", "Sterbweiderich", "Brenner"),
        _person("p2", "Wilhelm", "Keller"),
    ]
    relationships = [
        _edge("p1", "parent-child", "c1"),
        _edge("p1", "parent-child", "c2"),
        _edge("p2", "parent-child", "c3"),
        # c1/c2 are co-children of p1: a legitimate sibling edge.
        _edge("c1", "sibling", "c2"),
        # c1/c3 have recorded but disjoint parents: the defect shape.
        _edge("c3", "sibling", "c1"),
        # c4 has no recorded parent, so it is not in the measured band.
        _edge("c4", "sibling", "c3"),
    ]
    result = mod.census(people, relationships)
    assert result.sibling_pairs_total == 3
    assert result.sibling_pairs_without_shared_parent == 1


def test_sibling_pairs_are_deduplicated_and_ignore_unparented_pairs():
    mod = _load_script()
    people = [_person("a", "Otto", "Brenner"), _person("b", "Emma", "Brenner")]
    # The same undirected pair recorded three times, neither endpoint with a
    # parent: no measured band, and one pair -- not three.
    relationships = [
        _edge("a", "sibling", "b"),
        _edge("b", "sibling", "a"),
        _edge("a", "sibling", "b"),
    ]
    result = mod.census(people, relationships)
    assert result.sibling_pairs_total == 1
    assert result.sibling_pairs_without_shared_parent == 0


# ---------------------------------------------------------------------------
# Counter 2: name + birth collisions
# ---------------------------------------------------------------------------


def test_name_birth_collisions_counts_groups_and_identical_parent_sets():
    mod = _load_script()
    people = [
        _person("d1", "Otto", "Brenner", "1890"),
        _person("d2", "Otto", "Brenner", "1890"),
        _person("p1", "Sterbweiderich", "Brenner"),
        _person("p2", "Marta", "Keller"),
    ]
    relationships = [
        _edge("p1", "parent-child", "d1"),
        _edge("p2", "parent-child", "d1"),
        _edge("p1", "parent-child", "d2"),
        _edge("p2", "parent-child", "d2"),
    ]
    result = mod.census(people, relationships)
    assert result.name_birth_collisions == 1
    assert result.name_birth_collision_nodes == 2
    assert result.identical_parent_set == 1


def test_name_birth_collisions_ignore_different_years_missing_years_and_unique_rows():
    mod = _load_script()
    people = [
        # Same name, different stated birth year: two people, not a collision.
        _person("u1", "Otto", "Brenner", "1890"),
        _person("u2", "Otto", "Brenner", "1891"),
        # Same name, no birth date at all: no shared date, no collision.
        _person("u3", "Karl", "Keller"),
        _person("u4", "Karl", "Keller"),
        # A unique name+birth pair.
        _person("u5", "Emma", "Vogt", "1895"),
    ]
    result = mod.census(people, [])
    assert result.name_birth_collisions == 0
    assert result.name_birth_collision_nodes == 0
    assert result.identical_parent_set == 0


def test_name_birth_collisions_without_shared_parents_is_not_a_pure_duplicate():
    mod = _load_script()
    people = [
        _person("s1", "Otto", "Brenner", "1890"),
        _person("s2", "Otto", "Brenner", "1890"),
        _person("p1", "Sterbweiderich", "Brenner"),
        _person("p2", "Marta", "Keller"),
        _person("p3", "Wilhelm", "Adler"),
    ]
    relationships = [
        _edge("p1", "parent-child", "s1"),
        _edge("p2", "parent-child", "s1"),
        _edge("p1", "parent-child", "s2"),
        _edge("p3", "parent-child", "s2"),
    ]
    result = mod.census(people, relationships)
    assert result.name_birth_collisions == 1
    assert result.identical_parent_set == 0, (
        "different recorded parent sets must not be counted as unambiguous duplicates"
    )


# ---------------------------------------------------------------------------
# Counter 3: third-parent rejections from the run log
# ---------------------------------------------------------------------------


def test_third_parent_rejections_counts_warning_lines_only():
    mod = _load_script()
    log_text = (
        "12:00:01  WARNING   Not linking A as parent of B: child already has 2 recorded parents -- a 3rd distinct parent\n"
        "12:00:02  WARNING   Not linking C as parent of D: child already has 2 recorded parents -- a 3rd distinct parent\n"
        "12:00:03  INFO      Not linking E as parent of F: child already has 2 recorded parents -- a 3rd distinct parent\n"
        "12:00:04  WARNING   Request budget reached (20); ending crawl with partial results.\n"
    )
    result = mod.census([], [], log_text=log_text)
    assert result.third_parent_rejections == 2


def test_third_parent_rejections_is_unavailable_without_a_log():
    mod = _load_script()
    result = mod.census([], [])
    assert result.third_parent_rejections is None
    output = mod.format_report(result)
    assert _counter(output, "third_parent_rejections") == "n/a (no --log given)"


def test_third_parent_rejections_empty_log_is_zero_not_unavailable():
    mod = _load_script()
    result = mod.census([], [], log_text="")
    assert result.third_parent_rejections == 0


# ---------------------------------------------------------------------------
# Counter 4: duplicate relationship rows
# ---------------------------------------------------------------------------


def test_duplicate_relationship_rows_counts_extra_rows_over_canonical_pairs():
    mod = _load_script()
    relationships = [
        _edge("a", "parent-child", "b"),
        _edge("a", "parent-child", "b"),
        _edge("a", "parent-child", "b"),
        # Symmetric type: the flipped direction is the same key.
        _edge("a", "spouse", "c"),
        _edge("c", "spouse", "a"),
        _edge("b", "sibling", "d"),
    ]
    result = mod.census([], relationships)
    # parent-child a->b: 2 extra; spouse a<->c: 1 extra.
    assert result.duplicate_relationship_extra_rows == 3
    assert result.duplicate_relationship_pairs == 2


def test_duplicate_relationship_rows_zero_when_every_key_is_unique():
    mod = _load_script()
    relationships = [
        _edge("a", "parent-child", "b"),
        _edge("b", "parent-child", "a"),
        _edge("a", "spouse", "b"),
        _edge("b", "sibling", "c"),
    ]
    result = mod.census([], relationships)
    assert result.duplicate_relationship_extra_rows == 0
    assert result.duplicate_relationship_pairs == 0


def test_duplicate_relationship_rows_skips_rows_missing_ids_or_type():
    mod = _load_script()
    relationships = [
        _edge("a", "parent-child", "b"),
        {"person_a_id": "a", "relation_type": "", "person_b_id": "b"},
        {"person_a_id": "", "relation_type": "spouse", "person_b_id": "b"},
    ]
    result = mod.census([], relationships)
    assert result.duplicate_relationship_extra_rows == 0
    assert result.relationship_rows == 1, (
        "rows without both ids and a relation type are not countable edges"
    )


# ---------------------------------------------------------------------------
# Counter 5: structural residue counters
# ---------------------------------------------------------------------------


def test_people_with_more_than_two_parents_counts_only_three_plus():
    mod = _load_script()
    relationships = [
        _edge("p1", "parent-child", "c1"),
        _edge("p2", "parent-child", "c1"),
        _edge("p3", "parent-child", "c1"),
        _edge("p1", "parent-child", "c2"),
        _edge("p2", "parent-child", "c2"),
        # The same parent recorded twice is not a third parent.
        _edge("p2", "parent-child", "c1"),
    ]
    result = mod.census([], relationships)
    assert result.people_with_more_than_two_parents == 1


def test_placeholder_and_digit_name_counters():
    mod = _load_script()
    people = [
        _person("a", "Otto", "Brenner"),
        _person("b", "Emma", "no entry"),
        _person("c", "Karl", "Unknown"),
        _person("d", "Marta", ""),
        _person("e", "Otto2", "Keller"),
        _person("f", "1890", "Vogt"),
    ]
    result = mod.census(people, [])
    assert result.placeholder_surnames == 3
    assert result.given_names_with_digits == 2


# ---------------------------------------------------------------------------
# INV-05: the report is name-free and path-free
# ---------------------------------------------------------------------------


def test_report_prints_counts_without_names_paths_or_evidence():
    mod = _load_script()
    people = [
        _person("d1", "Otto", "Brenner", "1890"),
        _person("d2", "Otto", "Brenner", "1890"),
    ]
    relationships = [_edge("d1", "spouse", "d2")]
    result = mod.census(people, relationships)
    output = mod.format_report(result)
    for name in ("Otto", "Brenner", "d1", "d2"):
        assert name not in output, f"INV-05: report leaked {name!r}"
    assert "_people.csv" not in output
    assert str(_SCRIPT_PATH.parent) not in output


def test_with_baseline_prints_the_dated_reference_numbers():
    mod = _load_script()
    output = mod.format_report(mod.census([], []), with_baseline=True)
    assert "2026-11 full operator export" in output
    assert "167 of 3992" in output
    assert "893 extra over 702 pairs" in output


# ---------------------------------------------------------------------------
# Determinism, offline contract, CLI surface
# ---------------------------------------------------------------------------


def _standard_export(tmp_path: Path) -> tuple[Path, Path, Path]:
    people = [
        _person("d1", "Otto", "Brenner", "1890"),
        _person("d2", "Otto", "Brenner", "1890"),
        _person("p1", "Sterbweiderich", "Brenner"),
    ]
    relationships = [
        _edge("p1", "parent-child", "d1"),
        _edge("p1", "parent-child", "d2"),
        _edge("d1", "sibling", "d2"),
        _edge("d1", "spouse", "d2"),
    ]
    log = "12:00:01  WARNING   child already has 2 recorded parents -- a 3rd distinct parent\n"
    return _write_export(tmp_path, people, relationships, log_text=log)


def test_two_runs_print_byte_identical_text(tmp_path, capsys):
    mod = _load_script()
    people_path, relationships_path, log_path = _standard_export(tmp_path)
    argv = [
        "--people", str(people_path),
        "--relationships", str(relationships_path),
        "--log", str(log_path),
    ]
    assert mod.main(argv) == 0
    first = capsys.readouterr().out
    assert mod.main(argv) == 0
    second = capsys.readouterr().out
    assert first == second, "the census output is not deterministic"
    assert "sibling_pairs_without_shared_parent: 0 of 1" in first


def test_script_never_opens_a_socket(monkeypatch, capsys, tmp_path):
    """Behavioural pin: with every socket constructor poisoned the census
    still runs -- no network path exists in it."""
    def _poison(*_args, **_kwargs):
        raise AssertionError("report_identity_defects must never open a socket")

    monkeypatch.setattr(socket, "socket", _poison)
    monkeypatch.setattr(socket, "create_connection", _poison)

    mod = _load_script()
    people_path, relationships_path, _ = _standard_export(tmp_path)
    assert mod.main([
        "--people", str(people_path),
        "--relationships", str(relationships_path),
    ]) == 0
    capsys.readouterr()


def test_source_imports_no_network_stack():
    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    for banned in ("socket", "urllib", "requests", "aiohttp", "httpx", "http_client"):
        pattern = re.compile(
            rf"^[ \t]*(?:import|from)\s+(?:[a-z_]+\.)?{banned}\b", re.MULTILINE
        )
        assert not pattern.search(source), (
            f"report_identity_defects must not import {banned!r}"
        )


def test_export_dir_discovery_finds_the_export_and_newest_log(tmp_path, capsys):
    mod = _load_script()
    people_path, relationships_path, log_path = _standard_export(tmp_path / "export")
    assert log_path is not None
    assert mod.main(["--export-dir", str(tmp_path / "export")]) == 0
    output = capsys.readouterr().out
    assert _counter(output, "people_rows") == "3"
    assert _counter(output, "third_parent_rejections") == "1"


def test_export_dir_without_csvs_is_a_usage_error(tmp_path):
    mod = _load_script()
    (tmp_path / "empty").mkdir()
    with pytest.raises(SystemExit) as excinfo:
        mod.main(["--export-dir", str(tmp_path / "empty")])
    assert excinfo.value.code == 2


def test_missing_or_incomplete_input_is_a_usage_error(tmp_path):
    mod = _load_script()
    with pytest.raises(SystemExit) as excinfo:
        mod.main([])
    assert excinfo.value.code == 2
    with pytest.raises(SystemExit) as excinfo:
        mod.main(["--people", str(tmp_path / "absent.csv"), "--relationships", str(tmp_path / "absent.csv")])
    assert excinfo.value.code == 2


def test_malformed_rows_are_counted_and_skipped():
    mod = _load_script()
    people = [_person("a", "Otto", "Brenner", "1890"), {"id": "", "given_name": "", "surname": "", "birth_year": ""}]
    relationships = [_edge("a", "sibling", "b"), {"person_a_id": "a", "relation_type": "", "person_b_id": "b"}]
    result = mod.census(
        people,
        relationships,
        malformed_people_rows=1,
        malformed_relationship_rows=1,
    )
    assert result.people_rows == 1
    assert result.relationship_rows == 1
    assert result.malformed_people_rows == 1
    assert result.malformed_relationship_rows == 1
    output = mod.format_report(result)
    assert _counter(output, "malformed_people_rows") == "1"
    assert _counter(output, "malformed_relationship_rows") == "1"


# ---------------------------------------------------------------------------
# The operator's real export (skip-guarded: gitignored state, never a
# test dependency, and never asserted on names)
# ---------------------------------------------------------------------------


def test_real_export_census_is_non_negative_and_reports_the_measured_bands(capsys):
    mod = _load_script()
    if not _REAL_EXPORT_DIR.is_dir():
        pytest.skip("odessa_results/ is absent (gitignored operator state)")
    people_files = sorted(_REAL_EXPORT_DIR.glob("*_people.csv"))
    relationships_files = sorted(_REAL_EXPORT_DIR.glob("*_relationships.csv"))
    if len(people_files) != 1 or len(relationships_files) != 1:
        pytest.skip("odessa_results/ does not hold exactly one export")

    logs = sorted(_REAL_EXPORT_DIR.glob("search_log_*.txt"))
    argv = [
        "--people", str(people_files[0]),
        "--relationships", str(relationships_files[0]),
    ]
    if logs:
        argv += ["--log", str(logs[-1])]
    assert mod.main(argv) == 0
    output = capsys.readouterr().out

    people_rows = int(_counter(output, "people_rows"))
    assert people_rows > 0, "the real export must contain people"

    sibling_band = _counter(output, "sibling_pairs_without_shared_parent")
    match = re.fullmatch(r"(\d+) of (\d+)", sibling_band)
    assert match is not None, f"unexpected sibling band: {sibling_band!r}"
    bad, total = int(match.group(1)), int(match.group(2))
    assert 0 <= bad <= total

    collisions = _counter(output, "name_birth_collisions")
    collision_match = re.fullmatch(r"(\d+) \(nodes: (\d+), identical_parent_set: (\d+)\)", collisions)
    assert collision_match is not None, f"unexpected collision band: {collisions!r}"
    assert all(int(value) >= 0 for value in collision_match.groups())

    third_parent = _counter(output, "third_parent_rejections")
    if logs:
        assert third_parent.isdigit(), "third-parent rejections must be numeric when a log is given"
        assert int(third_parent) >= 0

    duplicate_band = _counter(output, "duplicate_relationship_rows")
    duplicate_match = re.fullmatch(r"(\d+) extra over (\d+) pairs", duplicate_band)
    assert duplicate_match is not None, f"unexpected duplicate band: {duplicate_band!r}"
    assert all(int(value) >= 0 for value in duplicate_match.groups())

    for key in (
        "people_with_more_than_two_parents",
        "placeholder_surnames",
        "given_names_with_digits",
    ):
        assert int(_counter(output, key)) >= 0


def test_unreadable_or_undecodable_input_is_a_usage_error(tmp_path):
    mod = _load_script()
    people_path = tmp_path / "broken_people.csv"
    people_path.write_bytes(b"\xff\xfe\x00bad")
    relationships_path = _write_csv(
        tmp_path / "fixture_relationships.csv", _RELATIONSHIP_COLUMNS, []
    )
    with pytest.raises(SystemExit) as excinfo:
        mod.main(["--people", str(people_path), "--relationships", str(relationships_path)])
    assert excinfo.value.code == 2


def test_missing_log_file_is_a_usage_error(tmp_path):
    mod = _load_script()
    people_path, relationships_path, _ = _standard_export(tmp_path)
    with pytest.raises(SystemExit) as excinfo:
        mod.main([
            "--people", str(people_path),
            "--relationships", str(relationships_path),
            "--log", str(tmp_path / "absent.txt"),
        ])
    assert excinfo.value.code == 2
