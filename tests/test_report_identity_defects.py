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
    "id", "stable_id", "given_name", "surname", "other_given_names", "other_surnames",
    "father", "mother", "spouses", "sex", "birth_year", "birth_place",
    "death_year", "death_place", "depth_discovered", "notes", "sources",
]
_RELATIONSHIP_COLUMNS = [
    "person_a_id", "person_a_name", "relation_type", "person_b_id",
    "person_b_name", "confidence", "pattern", "document_url", "evidence_snippet",
    # M060/S03 adds the candidate's stated birth data to the edge; an export
    # written before it simply leaves both cells blank (``no_candidate_data``).
    "candidate_birth_year", "candidate_birth_place",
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


def _person(person_id, given, surname, birth_year="", **extra):
    return {
        "id": person_id,
        "stable_id": f"stable-{person_id}",
        "given_name": given,
        "surname": surname,
        "birth_year": birth_year,
        **extra,
    }


def _edge(person_a, rel_type, person_b, **extra):
    return {
        "person_a_id": person_a,
        "person_a_name": "",
        "relation_type": rel_type,
        "person_b_id": person_b,
        "person_b_name": "",
        **extra,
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


def test_directory_is_an_accepted_alias_for_export_dir(tmp_path, capsys):
    """The slice plan's verify spells the export flag `--directory`."""
    mod = _load_script()
    _standard_export(tmp_path / "export")
    assert mod.main(["--directory", str(tmp_path / "export")]) == 0
    output = capsys.readouterr().out
    assert _counter(output, "people_rows") == "3"


def test_export_dir_without_csvs_is_a_usage_error(tmp_path):
    mod = _load_script()
    (tmp_path / "empty").mkdir()
    with pytest.raises(SystemExit) as excinfo:
        mod.main(["--export-dir", str(tmp_path / "empty")])
    assert excinfo.value.code == 2


# ---------------------------------------------------------------------------
# Worktree export discovery: a checkout's odessa_results/ may hold only the
# side files the tooling wrote, so `--export-dir odessa_results` must resolve
# the real export instead of exiting 2 -- while an ambiguous or side-file-only
# layout stays a loud error rather than a silent empty ("clean") census.
# ---------------------------------------------------------------------------


def _worktree_layout(tmp_path: Path) -> tuple[Path, Path]:
    """A synthetic `<repo>/.gsd-worktrees/<MID>/` layout plus a repo root."""
    repo = tmp_path / "checkout"
    worktree = repo / ".gsd-worktrees" / "M999"
    export_dir = worktree / "odessa_results"
    export_dir.mkdir(parents=True)
    (export_dir / "Mustermann_Karl_kinship.csv").write_text(
        "id,given,surname,degree,kinship_type\nP1,Karl,Mustermann,0,self\n",
        encoding="utf-8",
    )
    return repo, export_dir


def test_export_dir_side_files_only_resolves_the_sibling_checkout_export(
    tmp_path, capsys, monkeypatch
):
    mod = _load_script()
    repo, export_dir = _worktree_layout(tmp_path)
    _write_export(repo / "odessa_results", [_person("P1", "Otto", "Brenner", "1890")], [])
    monkeypatch.setenv("ODESSA_CENSUS_EXPORT_NOTE", "suppress")

    assert mod.main(["--export-dir", str(export_dir)]) == 0
    captured = capsys.readouterr()
    # The census ran over the resolved export, not over the side files.
    assert _counter(captured.out, "people_rows") == "1"
    # The note is stderr-only and silenced by the env var: stdout, the
    # name-free surface, never carries a path.
    assert captured.err == ""
    assert str(export_dir) not in captured.out
    assert "odessa_results" not in captured.out


def test_side_file_only_export_dir_without_a_sibling_export_is_a_loud_error(
    tmp_path, capsys
):
    mod = _load_script()
    _, export_dir = _worktree_layout(tmp_path)
    with pytest.raises(SystemExit) as excinfo:
        mod.main(["--export-dir", str(export_dir)])
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "side file(s)" in err, err
    assert "_people.csv" in err, err


def test_ambiguous_sibling_exports_are_refused_not_guessed(tmp_path, capsys):
    mod = _load_script()
    repo, export_dir = _worktree_layout(tmp_path)
    # Two candidate exports, each a *valid* corpus with a different row count:
    # a guess would print one of them, so the refusal is what the assertion
    # pins (an empty candidate would make "picked the first" indistinguishable
    # from "refused").
    for name, extra in (("first", 1), ("second", 2)):
        other = repo / ".gsd-worktrees" / name / "odessa_results"
        _write_export(
            other,
            [_person(f"P{index}", "Otto", "Brenner", "1890") for index in range(extra)],
            [],
        )
    with pytest.raises(SystemExit) as excinfo:
        mod.main(["--export-dir", str(export_dir)])
    assert excinfo.value.code == 2
    assert capsys.readouterr().out == "", "an ambiguous layout must print no census"


def test_sibling_fallback_prints_one_note_on_stderr_stdout_unchanged(
    tmp_path, capsys
):
    mod = _load_script()
    repo, export_dir = _worktree_layout(tmp_path)
    _write_export(
        repo / "odessa_results",
        [_person("P1", "Otto", "Brenner", "1890"), _person("P2", "Otto", "Brenner", "1890")],
        [],
    )
    assert mod.main(["--export-dir", str(export_dir)]) == 0
    captured = capsys.readouterr()
    assert captured.err.count("resolved it from the sibling checkout") == 1
    assert "resolved it from the sibling checkout" not in captured.out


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


# ---------------------------------------------------------------------------
# Contamination counters (M060/S01): one positive and one refusal fixture per
# shape, ids-only listing, and the name-freedom/determinism pins that hold
# over the new code path.
# ---------------------------------------------------------------------------


def test_same_name_split_fragments_counts_a_data_backed_duplicate():
    mod = _load_script()
    people = [
        _person("P1", "Otto", "Brenner", "1882"),
        _person("P2", "Otto", "Brenner", "1882"),
        _person("P3", "Sterbweiderich", "Brenner"),
        _person("P4", "Marta", "Brenner"),
    ]
    relationships = [
        _edge("P3", "parent-child", "P1"),
        _edge("P4", "parent-child", "P1"),
        _edge("P3", "parent-child", "P2"),
        _edge("P4", "parent-child", "P2"),
    ]
    result = mod.census(people, relationships)
    assert result.same_name_split_fragments == 1
    assert result.split_fragment_pairs == (("P1", "P2"),)


def test_same_name_split_fragment_refusals_isolate_each_failing_condition():
    mod = _load_script()

    # missing_birth: neither side states a birth datum, so nothing agrees.
    result = mod.census(
        [_person("P1", "Otto", "Brenner"), _person("P2", "Otto", "Brenner")], []
    )
    assert result.same_name_split_fragments == 0
    assert result.same_name_split_refusals == {mod.REFUSE_MISSING_BIRTH: 1}

    # parent_mismatch: same name and birth, different recorded parents.
    people = [
        _person("P1", "Otto", "Brenner", "1882"),
        _person("P2", "Otto", "Brenner", "1882"),
        _person("P3", "Sterbweiderich", "Brenner"),
        _person("P4", "Marta", "Keller"),
    ]
    relationships = [
        _edge("P3", "parent-child", "P1"),
        _edge("P4", "parent-child", "P2"),
    ]
    result = mod.census(people, relationships)
    assert result.same_name_split_fragments == 0
    assert result.same_name_split_refusals == {mod.REFUSE_PARENT_MISMATCH: 1}

    # direct_edge: the two ids are already joined, so they are not a split.
    result = mod.census(
        [_person("P1", "Otto", "Brenner", "1882"), _person("P2", "Otto", "Brenner", "1882")],
        [_edge("P1", "sibling", "P2")],
    )
    assert result.same_name_split_fragments == 0
    assert result.same_name_split_refusals == {mod.REFUSE_DIRECT_EDGE: 1}

    # stable_id_equal: both rows carry ONE stable id -- one node, not two.
    shared = [
        _person("P1", "Otto", "Brenner", "1882", stable_id="same-stable"),
        _person("P2", "Otto", "Brenner", "1882", stable_id="same-stable"),
    ]
    result = mod.census(shared, [])
    assert result.same_name_split_fragments == 0
    assert result.same_name_split_refusals == {mod.REFUSE_STABLE_ID_EQUAL: 1}


def test_borrowed_facts_reads_the_review_index_name_cell():
    mod = _load_script()
    people = [_person("P1", "Otto", "Brenner", "1882")]
    fact_evidence = {
        # The row names somebody else: the fact is borrowed.
        ("P1", "death_year"): "Mueller, Christiana   18 Jan 1906 Neu Arcis",
        # The row names this person: not borrowed.
        ("P1", "birth_year"): "Brenner, Otto   1882 Sterbweideenstal",
    }
    result = mod.census(people, [], fact_evidence=fact_evidence)
    assert result.borrowed_facts == 1
    assert result.borrowed_facts_by_field == {"death_year": 1}
    assert result.borrowed_facts_refusals == {mod.REFUSE_NAME_AGREES: 1}
    assert result.borrowed_fact_entries == (("P1", "death_year"),)


def test_borrowed_facts_refuses_an_unparseable_name_cell():
    mod = _load_script()
    people = [_person("P1", "Otto", "Brenner", "1882")]
    # A block snippet (no leading ``Surname, Given`` cell) and an honest gap
    # (empty evidence) both refuse; neither is evidence of a borrow.
    result = mod.census(
        people,
        [],
        fact_evidence={
            ("P1", "death_year"): "the family sheet lists three children and no death",
            ("P1", "death_place"): "",
        },
    )
    assert result.borrowed_facts == 0
    assert result.borrowed_facts_refusals == {
        mod.REFUSE_UNPARSEABLE_NAME_CELL: 1,
        mod.REFUSE_NO_EVIDENCE: 1,
    }


def test_borrowed_facts_falls_back_to_relationship_snippets_without_an_index():
    mod = _load_script()
    people = [
        _person("P1", "Otto", "Brenner", "1882"),
        _person("P2", "Emma", "Brenner", "1890"),
    ]
    relationships = [
        # The snippet names P1, so the fact it backs belongs to P1; P2 is
        # the borrowed side of the same row.
        _edge("P1", "sibling", "P2", evidence_snippet="Brenner, Otto   b. 1882"),
        _edge("P2", "spouse", "P1", evidence_snippet=""),
    ]
    result = mod.census(people, relationships)
    assert result.borrowed_facts == 1
    assert result.borrowed_facts_refusals == {
        mod.REFUSE_NAME_AGREES: 1,
        mod.REFUSE_NO_EVIDENCE: 1,
    }


def test_spouse_endpoint_conflict_moves_only_when_one_identity_agrees():
    mod = _load_script()
    people = [
        _person("P1", "Otto", "Brenner", "1882"),
        _person("P2", "Otto", "Brenner", "1888"),
        _person("P3", "Emma", "Keller", "1890"),
    ]
    relationships = [
        _edge("P1", "spouse", "P3", candidate_birth_year="1888"),
    ]
    result = mod.census(people, relationships)
    assert result.spouse_endpoint_conflict == 1
    assert result.spouse_conflict_pairs == (("P1", "P2"),)
    # The relative (P3) also states a year the candidate contradicts, but it
    # has no same-named identity to move to: that side is refused, never
    # guessed, and only the edge's own party becomes a would-move.
    assert result.spouse_endpoint_refusals == {mod.REFUSE_ZERO_AGREEING: 1}


def test_spouse_endpoint_conflict_refusals_cover_every_unknown_case():
    mod = _load_script()
    people = [
        _person("P1", "Otto", "Brenner", "1882"),
        _person("P3", "Emma", "Keller", "1890"),
    ]

    def _placed():
        # A place-stated pair: the census only contradicts what two sides
        # both state (absence of evidence is never a conflict).
        return [
            _person("P1", "Otto", "Brenner", "1882", birth_place="Sterbweideenstal"),
            _person("P3", "Emma", "Keller", "1890"),
        ]
    # no_candidate_data: an export written before S03 carried the data.
    result = mod.census(people, [_edge("P1", "spouse", "P3")])
    assert result.spouse_endpoint_conflict == 0
    assert result.spouse_endpoint_refusals == {mod.REFUSE_NO_CANDIDATE_DATA: 1}

    # zero_agreeing_alternatives: the candidate states a place that
    # contradicts the edge's own party's recorded place, and no same-named
    # identity agrees.
    result = mod.census(
        _placed(), [_edge("P1", "spouse", "P3", candidate_birth_place="Neu Arcis")]
    )
    assert result.spouse_endpoint_conflict == 0
    assert result.spouse_endpoint_refusals == {mod.REFUSE_ZERO_AGREEING: 1}

    # ambiguous_alternatives: two same-named identities both agree.
    ambiguous = [
        _person("P1", "Otto", "Brenner", "1882"),
        _person("P2", "Otto", "Brenner", "1888"),
        _person("P4", "Otto", "Brenner", "1888"),
        _person("P3", "Emma", "Keller", "1890"),
    ]
    result = mod.census(
        ambiguous, [_edge("P1", "spouse", "P3", candidate_birth_year="1888")]
    )
    assert result.spouse_endpoint_conflict == 0
    assert result.spouse_endpoint_refusals[mod.REFUSE_AMBIGUOUS] == 1
    assert result.spouse_conflict_pairs == ()


def test_isolated_parent_cell_children_counts_a_withheld_parent_edge():
    mod = _load_script()
    people = [
        _person(
            "P1", "Otto", "Brenner", "1882",
            notes=(
                "Not linked as parent-child to Otto Brenner: the mother cell "
                "names a different wife (pattern family_sheet_parent_child_fact, "
                "source http://example.invalid/x)"
            ),
        ),
        _person("P2", "Sterbweiderich", "Brenner"),
        _person("P3", "Emma", "Brenner", "1890"),
    ]
    relationships = [_edge("P2", "parent-child", "P3")]
    result = mod.census(people, relationships)
    assert result.isolated_parent_cell_children == 1
    assert result.isolated_parent_cell_refusals == {
        mod.REFUSE_WITHHELD_BY_GUARD: 1,
        mod.REFUSE_MOTHER_CONFLICT: 1,
    }
    assert result.isolated_parent_cells == ("P1",)


def test_isolated_parent_cell_refuses_a_cell_with_no_identity_to_hold_it():
    mod = _load_script()
    index_warnings = {"P9": ["Not linked as parent-child to Karl Keller: no such person"]}
    result = mod.census(
        [_person("P9", "Karl", "Keller", "1900")],
        [],
        review_warnings=index_warnings,
    )
    assert result.isolated_parent_cell_children == 1
    assert result.isolated_parent_cell_refusals == {mod.REFUSE_MISSING_PARENT_IDENTITY: 1}


def test_isolated_parent_cell_ignores_people_with_a_recorded_parent():
    mod = _load_script()
    people = [_person("P1", "Otto", "Brenner", "1882"), _person("P2", "Sterbweiderich", "Brenner")]
    result = mod.census(people, [_edge("P2", "parent-child", "P1")])
    assert result.isolated_parent_cell_children == 0
    assert result.isolated_parent_cell_refusals == {}


# The M060/S04 second-family note, verbatim from what crawl.py writes.
_SECOND_FAMILY_NOTE = (
    "Not linked as parent-child to Johann Brenner: the source names a distinct "
    "Karl Brenner + Dorothea Brenner family; the father fusion is unresolved -- "
    "verify against the source documents (pattern family_sheet_parent_child_fact, "
    "source http://example.invalid/reg)"
)


def _second_family_export():
    """The measured P4880 shape: an isolated child whose note names a distinct
    family, the same-named father row, and the father's recorded wife under a
    DIFFERENT surname."""
    people = [
        _person("P1", "Karl", "Brenner", "1856"),
        _person("P2", "Rosina", "Vogt", "1860"),
        _person("P3", "Johann", "Brenner", "1881", notes=_SECOND_FAMILY_NOTE),
        _person("P4", "Dorothea", "Brenner"),
    ]
    return people, [_edge("P1", "spouse", "P2")]


def test_isolated_parent_cell_counts_the_second_family_shape_separately():
    """The M060/S04 shape is its own refusal class, not a plain
    ``mother_conflict``: the note, the same-named father row and the wife's
    different surname are all present, so the export corroborates it."""
    mod = _load_script()
    people, relationships = _second_family_export()
    result = mod.census(people, relationships)
    assert result.isolated_parent_cell_children == 1
    assert result.isolated_parent_cell_refusals == {
        mod.REFUSE_WITHHELD_BY_GUARD: 1,
        mod.REFUSE_MOTHER_CONFLICT_SECOND_FAMILY: 1,
    }
    assert result.isolated_parent_cells == ("P3",)


def test_isolated_parent_cell_second_family_fails_closed_without_a_recorded_wife():
    """No recorded wife means there is no conflict to corroborate: the note is
    counted under the general withheld guard rather than the specific class."""
    mod = _load_script()
    people, _ = _second_family_export()
    result = mod.census(people, [])
    assert result.isolated_parent_cell_children == 1
    assert result.isolated_parent_cell_refusals == {mod.REFUSE_WITHHELD_BY_GUARD: 1}


def test_isolated_parent_cell_second_family_fails_closed_when_the_wife_shares_the_surname():
    """A mother cell under a surname the recorded wife already carries is not
    a distinct family, so the corroboration refuses the specific class."""
    mod = _load_script()
    people, relationships = _second_family_export()
    people[2] = _person(
        "P3", "Johann", "Brenner", "1881",
        notes=_SECOND_FAMILY_NOTE.replace("Dorothea Brenner", "Dorothea Vogt"),
    )
    result = mod.census(people, relationships)
    assert result.isolated_parent_cell_children == 1
    assert mod.REFUSE_MOTHER_CONFLICT_SECOND_FAMILY not in result.isolated_parent_cell_refusals


def test_isolated_parent_cell_second_family_ignores_the_parents_copy_of_the_note():
    """The note sits on both endpoints; only the child's copy states a parent
    cell about that person, so only it may be classified as the shape."""
    mod = _load_script()
    people, relationships = _second_family_export()
    people[0] = _person("P1", "Karl", "Brenner", "1856", notes=_SECOND_FAMILY_NOTE)
    result = mod.census(people, relationships)
    assert result.isolated_parent_cell_children == 2
    assert result.isolated_parent_cell_refusals == {
        mod.REFUSE_WITHHELD_BY_GUARD: 2,
        mod.REFUSE_MOTHER_CONFLICT_SECOND_FAMILY: 1,
    }


def test_contamination_counters_are_byte_identical_across_two_runs(tmp_path, capsys):
    mod = _load_script()
    people = [
        _person("P1", "Otto", "Brenner", "1882"),
        _person("P2", "Otto", "Brenner", "1882"),
        _person("P3", "Sterbweiderich", "Brenner"),
        _person("P4", "Marta", "Brenner"),
    ]
    relationships = [
        _edge("P3", "parent-child", "P1"),
        _edge("P4", "parent-child", "P1"),
        _edge("P3", "parent-child", "P2"),
        _edge("P4", "parent-child", "P2"),
        _edge("P1", "spouse", "P4", candidate_birth_year="1888"),
    ]
    people_path, relationships_path, _ = _write_export(tmp_path, people, relationships)
    argv = [
        "--people", str(people_path),
        "--relationships", str(relationships_path),
        "--list-contamination-candidates",
    ]
    assert mod.main(argv) == 0
    first = capsys.readouterr().out
    assert mod.main(argv) == 0
    second = capsys.readouterr().out
    assert first == second, "the contamination census is not deterministic"
    assert "same_name_split_fragments: 1" in first


def test_default_report_stays_name_free_while_the_listing_shows_ids_only(tmp_path, capsys):
    mod = _load_script()
    people = [
        _person("P1", "Otto", "Brenner", "1882"),
        _person("P2", "Otto", "Brenner", "1882"),
    ]
    people_path, relationships_path, _ = _write_export(tmp_path, people, [])
    assert mod.main(["--people", str(people_path), "--relationships", str(relationships_path)]) == 0
    default_output = capsys.readouterr().out
    for leaked in ("Otto", "Brenner", "P1", "P2", "stable-P1"):
        assert leaked not in default_output, f"INV-05: default report leaked {leaked!r}"

    assert mod.main([
        "--people", str(people_path),
        "--relationships", str(relationships_path),
        "--list-contamination-candidates",
    ]) == 0
    listing = capsys.readouterr().out.split("contamination candidates", 1)[1]
    assert "P1" in listing and "P2" in listing
    assert "stable-P" in listing, "the listing must carry a stable-id prefix per id"
    for leaked in ("Otto", "Brenner", "Sterbweideenstal"):
        assert leaked not in listing, f"INV-05: the listing leaked document text {leaked!r}"


def test_borrowed_facts_read_the_review_index_beside_the_export(tmp_path, capsys):
    import json

    mod = _load_script()
    people = [_person("P1", "Otto", "Brenner", "1882")]
    people_path, relationships_path_file, _ = _write_export(tmp_path, people, [])
    index = {
        "people": [
            {
                "id": "P1",
                "facts": [
                    {
                        "field": "death_year",
                        "evidence_text": "Mueller, Christiana   18 Jan 1906",
                    }
                ],
                "warnings": [],
            }
        ]
    }
    (tmp_path / "fixture_review.json").write_text(json.dumps(index), encoding="utf-8")
    before = sorted(path.name for path in tmp_path.iterdir())
    assert mod.main(["--people", str(people_path), "--relationships", str(relationships_path_file)]) == 0
    output = capsys.readouterr().out
    assert _counter(output, "borrowed_facts") == "1"
    assert _counter(output, "borrowed_facts_by_field") == "death_year=1"
    after = sorted(path.name for path in tmp_path.iterdir())
    assert before == after, "the census must write nothing to disk"


def test_missing_review_index_is_a_usage_error(tmp_path):
    mod = _load_script()
    people_path, relationships_path, _ = _standard_export(tmp_path)
    with pytest.raises(SystemExit) as excinfo:
        mod.main([
            "--people", str(people_path),
            "--relationships", str(relationships_path),
            "--review-index", str(tmp_path / "absent_review.json"),
        ])
    assert excinfo.value.code == 2


# ---------------------------------------------------------------------------
# Contamination arithmetic (M060/S01/T02). The would-count alone can hide a
# compensating pair of bugs: a counter that over-counts and a refusal that
# swallows the extra both print the same number. These fixtures therefore pin
# the *exact* candidate population (pair / row / id tuple) beside the count.
# ---------------------------------------------------------------------------


def _contaminated_export(directory: Path) -> Path:
    """One export carrying every contamination shape at once.

    Two split fragments of one data-backed duplicate, one borrowed fact backed
    by a review index, one spouse edge whose stated candidate contradicts the
    identity it resolved onto while exactly one same-named identity agrees,
    and one child holding a stated parent cell with no parent-child edge.
    """
    people = [
        _person("P1", "Otto", "Brenner", "1882"),
        _person("P2", "Otto", "Brenner", "1882"),
        _person("P3", "Sterbweiderich", "Brenner"),
        _person("P4", "Marta", "Brenner"),
        _person("P5", "Otto", "Brenner", "1888"),
        _person(
            "P6", "Karl", "Keller", "1900",
            notes=(
                "Not linked as parent-child to Karl Keller: the mother cell "
                "names a different wife (pattern family_sheet_parent_child_fact)"
            ),
        ),
    ]
    relationships = [
        _edge("P3", "parent-child", "P1"),
        _edge("P4", "parent-child", "P1"),
        _edge("P3", "parent-child", "P2"),
        _edge("P4", "parent-child", "P2"),
        _edge("P1", "spouse", "P4", candidate_birth_year="1888"),
    ]
    people_path, _, _ = _write_export(directory, people, relationships, base="fixture")
    index = {
        "people": [
            {
                "id": "P1",
                "facts": [
                    {
                        "field": "death_year",
                        "evidence_text": "Mueller, Christiana   18 Jan 1906 Neu Arcis",
                    },
                    {
                        "field": "birth_year",
                        "evidence_text": "Brenner, Otto   1882 Sterbweideenstal",
                    },
                ],
                "warnings": [],
            }
        ]
    }
    import json

    (directory / "fixture_review.json").write_text(json.dumps(index), encoding="utf-8")
    return people_path


def test_contamination_counters_pin_the_exact_candidate_population(tmp_path, capsys):
    """Every counter's would-count AND the exact population it was counted
    over, over one export that carries all four shapes at once."""
    mod = _load_script()
    people_path = _contaminated_export(tmp_path)
    assert mod.main([
        "--people", str(people_path),
        "--relationships", str(tmp_path / "fixture_relationships.csv"),
    ]) == 0
    output = capsys.readouterr().out

    # One split pair, and exactly the (P1, P2) ids -- P5 shares the name but
    # states a different birth year, so it is a third identity, not a fragment.
    assert _counter(output, "same_name_split_fragments") == "1"
    # One borrowed fact, one row: the death_year row names a stranger while the
    # birth_year row names the person himself.
    assert _counter(output, "borrowed_facts") == "1"
    assert _counter(output, "borrowed_facts_by_field") == "death_year=1"
    # One spouse edge, one would-move pair.
    assert _counter(output, "spouse_endpoint_conflict") == "1"
    # One child, one stated cell, and the mother cell is a sub-count of the
    # withheld guard rather than a second child.
    assert _counter(output, "isolated_parent_cell_children") == "1"

    result = mod.census(
        mod.read_people(people_path)[0],
        mod.read_relationships(tmp_path / "fixture_relationships.csv")[0],
        fact_evidence={
            ("P1", "death_year"): "Mueller, Christiana   18 Jan 1906 Neu Arcis",
            ("P1", "birth_year"): "Brenner, Otto   1882 Sterbweideenstal",
        },
        review_warnings={},
    )
    assert result.split_fragment_pairs == (("P1", "P2"),)
    assert result.borrowed_fact_entries == (("P1", "death_year"),)
    assert result.spouse_conflict_pairs == (("P1", "P5"),)
    assert result.isolated_parent_cells == ("P6",)
    # Row accounting: exactly one refusal class per non-candidate row, never a
    # silent drop. birth_year's row agrees with its own person's name.
    assert result.borrowed_facts_refusals == {mod.REFUSE_NAME_AGREES: 1}
    assert result.isolated_parent_cell_refusals == {
        mod.REFUSE_WITHHELD_BY_GUARD: 1,
        mod.REFUSE_MOTHER_CONFLICT: 1,
    }


def test_spouse_endpoint_conflict_refuses_a_matching_candidate_as_no_conflict():
    """no_conflict isolates the one condition that makes a spouse edge
    innocent: the stated candidate data agrees with the identity it landed
    on, so no same-named alternative is needed."""
    mod = _load_script()
    people = [
        _person("P1", "Otto", "Brenner", "1888"),
        _person("P2", "Otto", "Brenner", "1882"),
        # The relative states no birth data at all: absence of evidence is
        # never a conflict, so this side cannot contribute a reason and the
        # edge's single stated reading is judged against P1 alone.
        _person("P3", "Emma", "Keller"),
    ]
    result = mod.census(
        people, [_edge("P1", "spouse", "P3", candidate_birth_year="1888")]
    )
    assert result.spouse_endpoint_conflict == 0
    assert result.spouse_endpoint_refusals == {mod.REFUSE_NO_CONFLICT: 1}
    assert result.spouse_conflict_pairs == ()


def test_same_name_split_missing_birth_names_the_reason_not_the_catch_all():
    """A barren side is ``missing_birth`` even when the other side states a
    date. The would-count is zero either way, so only the reason distinguishes
    a working census from one that quietly routes every barren row into the
    ``parent_mismatch`` catch-all -- which would make the two refusals
    indistinguishable on the real corpus.

    Pinned on the one-sided case on purpose: with two barren rows every branch
    after the first would also refuse, so that fixture cannot tell the two
    reasons apart."""
    mod = _load_script()

    # The left side is barren, the right side states a birth year.
    result = mod.census(
        [_person("P1", "Otto", "Brenner"), _person("P2", "Otto", "Brenner", "1882")], []
    )
    assert result.same_name_split_fragments == 0
    assert result.same_name_split_refusals == {mod.REFUSE_MISSING_BIRTH: 1}

    # And the mirror image: the right side barren, the left dated.
    result = mod.census(
        [_person("P1", "Otto", "Brenner", "1882"), _person("P2", "Otto", "Brenner")], []
    )
    assert result.same_name_split_fragments == 0
    assert result.same_name_split_refusals == {mod.REFUSE_MISSING_BIRTH: 1}

    # A birth PLACE alone counts as stated data: the pair is then judged on
    # agreement, not refused as missing. Two different places is a real
    # contradiction and must land in parent_mismatch, proving the two
    # reasons are not fused.
    result = mod.census(
        [
            _person("P1", "Otto", "Brenner", birth_place="Sterbweideenstal"),
            _person("P2", "Otto", "Brenner", birth_place="Neu Arcis"),
        ],
        [],
    )
    assert result.same_name_split_fragments == 0
    assert result.same_name_split_refusals == {mod.REFUSE_PARENT_MISMATCH: 1}


def test_same_name_split_pins_one_pair_per_two_ids_not_one_per_run():
    """Three fragments of one duplicate are three pairs, not one group: the
    counter counts pairs so the real-corpus number stays comparable to the
    duplicate-pair arithmetic the other counters report."""
    mod = _load_script()
    people = [
        _person("P1", "Otto", "Brenner", "1882"),
        _person("P2", "Otto", "Brenner", "1882"),
        _person("P3", "Otto", "Brenner", "1882"),
        _person("P4", "Sterbweiderich", "Brenner"),
    ]
    parents = [_edge("P4", "parent-child", person_id) for person_id in ("P1", "P2", "P3")]
    result = mod.census(people, parents)
    assert result.same_name_split_fragments == 3
    assert result.split_fragment_pairs == (("P1", "P2"), ("P1", "P3"), ("P2", "P3"))


def test_borrowed_facts_ignore_fields_outside_the_contamination_vocabulary():
    """A fact field the counter does not measure (``sex``, ``name``) is never
    a borrowed fact: the register parent-cell row is a by-design borrow whose
    name cell belongs to the CHILD, so counting it would inflate the number."""
    mod = _load_script()
    people = [_person("P1", "Otto", "Brenner", "1882")]
    result = mod.census(
        people,
        [],
        fact_evidence={
            ("P1", "sex"): "Mueller, Christiana   18 Jan 1906",
            ("P1", "name"): "Mueller, Christiana   18 Jan 1906",
        },
    )
    assert result.borrowed_facts == 0
    assert result.borrowed_facts_by_field == {}
    assert result.borrowed_facts_refusals == {}


# ---------------------------------------------------------------------------
# Contamination name-freedom and offline contract (M060/S01/T02). The pre-M060
# pins run the plain report; these run the NEW code path -- review index read,
# per-field evidence, ids-only listing -- and hold the same two contracts.
# ---------------------------------------------------------------------------


def test_contamination_path_never_opens_a_socket_and_writes_nothing(tmp_path, monkeypatch, capsys):
    """Socket-poisoned run over the review-index + listing path.

    The index read is the only new I/O in the contamination path (JSON via the
    standard library, beside the export). With both socket constructors and
    ``socket.socketpair`` poisoned it still completes, and it still writes no
    file: the census is read-only over its inputs."""
    def _poison(*_args, **_kwargs):
        raise AssertionError("the contamination census must never open a socket")

    for name in ("socket", "create_connection", "socketpair", "create_server"):
        monkeypatch.setattr(socket, name, _poison)

    mod = _load_script()
    people_path = _contaminated_export(tmp_path)
    argv = [
        "--people", str(people_path),
        "--relationships", str(tmp_path / "fixture_relationships.csv"),
        "--review-index", str(tmp_path / "fixture_review.json"),
        "--list-contamination-candidates",
    ]
    before = sorted(path.name for path in tmp_path.iterdir())
    assert mod.main(argv) == 0
    output = capsys.readouterr().out
    after = sorted(path.name for path in tmp_path.iterdir())
    assert before == after, "the listed census must write nothing to disk"
    assert _counter(output, "borrowed_facts") == "1"
    assert "contamination candidates -- ids only" in output


def test_contamination_source_imports_only_the_json_stdlib_reader():
    """The review-index read added ``json``; it must be the stdlib reader and
    nothing that can reach the network."""
    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert re.search(r"^[ \t]*import json\b", source, re.MULTILINE), (
        "the review index is read with the standard library json module"
    )
    for banned in ("socket", "urllib", "requests", "aiohttp", "httpx", "http_client"):
        pattern = re.compile(
            rf"^[ \t]*(?:import|from)\s+(?:[a-z_]+\.)?{banned}\b", re.MULTILINE
        )
        assert not pattern.search(source), f"the census must not import {banned!r}"


def test_contamination_listing_is_ids_only_and_never_prints_document_text(tmp_path, capsys):
    """Name-freedom over every new surface: no fixture given name, surname or
    evidence fragment may appear -- not in the default report, not in the
    listing -- while the listing still carries the ids and field names an
    operator needs to find the rows."""
    mod = _load_script()
    people_path = _contaminated_export(tmp_path)
    argv = [
        "--people", str(people_path),
        "--relationships", str(tmp_path / "fixture_relationships.csv"),
        "--review-index", str(tmp_path / "fixture_review.json"),
        "--list-contamination-candidates",
    ]
    assert mod.main(argv) == 0
    output = capsys.readouterr().out
    for leaked in (
        "Otto", "Brenner", "Karl", "Keller", "Sterbweiderich", "Marta",
        "Mueller", "Christiana", "Sterbweideenstal", "Neu Arcis",
        str(tmp_path),
    ):
        assert leaked not in output, f"INV-05: the census leaked {leaked!r}"

    listing = output.split("contamination candidates -- ids only", 1)[1]
    assert "pair P1~stable-P1" in listing
    assert "fact P1~stable-P1 field=death_year" in listing
    assert "move P1~stable-P1 P5~stable-P5" in listing
    assert "isolated P6~stable-P6" in listing


def test_contamination_listing_is_byte_identical_across_two_runs_with_the_index(tmp_path, capsys):
    """Determinism over the full new path: the review index is read twice and
    the refusal maps are dicts, so insertion order could leak the file's row
    order into the output. It must not."""
    mod = _load_script()
    people_path = _contaminated_export(tmp_path)
    argv = [
        "--people", str(people_path),
        "--relationships", str(tmp_path / "fixture_relationships.csv"),
        "--review-index", str(tmp_path / "fixture_review.json"),
        "--list-contamination-candidates",
    ]
    assert mod.main(argv) == 0
    first = capsys.readouterr().out
    assert mod.main(argv) == 0
    second = capsys.readouterr().out
    assert first == second, "the indexed contamination census is not deterministic"
    assert "borrowed_facts_by_field: death_year=1" in first
