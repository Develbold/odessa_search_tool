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
        _person("p1", "Friedrich", "Brenner"),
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
        _person("p1", "Friedrich", "Brenner"),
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
        _person("p1", "Friedrich", "Brenner"),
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
        _person("p1", "Friedrich", "Brenner"),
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


def test_byte_identical_sibling_exports_are_one_corpus_not_an_ambiguity(
    tmp_path, capsys, monkeypatch
):
    """A root export plus a worktree copy of it is one corpus.

    The operator's checkout and a repair milestone's worktree can hold
    byte-identical copies of the export. Treating that as ambiguous would
    make the slice-plan verify (``--directory odessa_results``) fail on a
    layout that has exactly one distinct corpus; the identical copy must
    collapse, while genuinely different exports stay refused (next test).
    """
    mod = _load_script()
    repo, export_dir = _worktree_layout(tmp_path)
    people = [_person("P1", "Otto", "Brenner", "1890")]
    _write_export(repo / "odessa_results", people, [])
    _write_export(repo / ".gsd-worktrees" / "copied" / "odessa_results", people, [])
    monkeypatch.setenv("ODESSA_CENSUS_EXPORT_NOTE", "suppress")

    assert mod.main(["--export-dir", str(export_dir)]) == 0
    assert _counter(capsys.readouterr().out, "people_rows") == "1"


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
        _person("P3", "Friedrich", "Brenner"),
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
        _person("P3", "Friedrich", "Brenner"),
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
        ("P1", "birth_year"): "Brenner, Otto   1882 Friedenstal",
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
            _person("P1", "Otto", "Brenner", "1882", birth_place="Friedenstal"),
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
        _person("P2", "Friedrich", "Brenner"),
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
    people = [_person("P1", "Otto", "Brenner", "1882"), _person("P2", "Friedrich", "Brenner")]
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
        _person("P3", "Friedrich", "Brenner"),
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
    for leaked in ("Otto", "Brenner", "Friedenstal"):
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
        _person("P3", "Friedrich", "Brenner"),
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
                        "evidence_text": "Brenner, Otto   1882 Friedenstal",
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
            ("P1", "birth_year"): "Brenner, Otto   1882 Friedenstal",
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
            _person("P1", "Otto", "Brenner", birth_place="Friedenstal"),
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
        _person("P4", "Friedrich", "Brenner"),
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
        "Otto", "Brenner", "Karl", "Keller", "Friedrich", "Marta",
        "Mueller", "Christiana", "Friedenstal", "Neu Arcis",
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


# ---------------------------------------------------------------------------
# Concurrent-union father counter (M061/S01). The counter measures the S02
# split predicate offline: fathers with two recorded unions whose stated
# childbearing windows overlap. One positive fixture exercises each clause of
# the documented predicate; one negative fixture exercises each refusal.
# ---------------------------------------------------------------------------


def _concurrent_union_export(
    union_a=("1877", "1880"),
    union_b=("1879", "1884"),
    *,
    mother_a=("M1", "Dorothea", "Vogt"),
    mother_b=("M2", "Rosina", "Keller"),
):
    """One father, two unions, four dated children -- the census's unit shape.

    Children C1/C2 belong to union A, C3/C4 to union B. Names are
    SYNTHETIC_POOL only (INV-05)."""
    people = [
        _person("F1", "Karl", "Brenner", "1856", sex="M"),
        _person(*mother_a, sex="F"),
        _person(*mother_b, sex="F"),
        _person("C1", "Otto", "Brenner", union_a[0]),
        _person("C2", "Emma", "Brenner", union_a[1]),
        _person("C3", "Marta", "Brenner", union_b[0]),
        _person("C4", "Wilhelm", "Brenner", union_b[1]),
    ]
    relationships = [
        _edge("F1", "parent-child", "C1"),
        _edge("M1", "parent-child", "C1"),
        _edge("F1", "parent-child", "C2"),
        _edge("M1", "parent-child", "C2"),
        _edge("F1", "parent-child", "C3"),
        _edge("M2", "parent-child", "C3"),
        _edge("F1", "parent-child", "C4"),
        _edge("M2", "parent-child", "C4"),
    ]
    return people, relationships


def test_concurrent_union_father_counts_interleaved_births():
    """A birth in one union strictly inside the other's window is the shape
    M061 reads as two same-named men: union A 1877-1880, union B 1879-1884."""
    mod = _load_script()
    people, relationships = _concurrent_union_export()
    result = mod.census(people, relationships)
    assert result.concurrent_union_father_candidates == 1
    assert result.concurrent_union_father_population == 1
    assert result.concurrent_union_father_refusals == {}
    assert result.concurrent_union_father_ids == ("F1",)


def test_concurrent_union_father_counts_more_than_one_shared_year_without_interleaving():
    """Identical windows share four calendar years and no birth falls strictly
    inside the other window, so only the second clause can count it."""
    mod = _load_script()
    people, relationships = _concurrent_union_export(
        union_a=("1877", "1880"), union_b=("1877", "1880")
    )
    result = mod.census(people, relationships)
    assert result.concurrent_union_father_candidates == 1
    assert result.concurrent_union_father_refusals == {}


def test_concurrent_union_father_population_excludes_single_union_fathers():
    """The denominator is fathers with two or more unions: a one-union father
    is not measured at all, and a mother is never a father."""
    mod = _load_script()
    people, relationships = _concurrent_union_export()
    # Drop union B's children: the father now has one union.
    single_people = [row for row in people if row["id"] not in ("C3", "C4")]
    single_relationships = [
        row for row in relationships
        if row["person_b_id"] not in ("C3", "C4")
    ]
    result = mod.census(single_people, single_relationships)
    assert result.concurrent_union_father_candidates == 0
    assert result.concurrent_union_father_population == 0
    assert result.concurrent_union_father_refusals == {}


def test_concurrent_union_father_refuses_incomplete_dates():
    """The data-completeness refusals, in their documented precedence."""
    mod = _load_script()

    # missing_dates: no union holds a dated child at all.
    people, relationships = _concurrent_union_export()
    undated = [dict(row) for row in people]
    for row in undated:
        if row["id"] in ("C1", "C2", "C3", "C4"):
            row["birth_year"] = ""
    result = mod.census(undated, relationships)
    assert result.concurrent_union_father_candidates == 0
    assert result.concurrent_union_father_refusals == {mod.REFUSE_CU_MISSING_DATES: 1}

    # one_dated_child: one union holds a single dated child, so its window is
    # a point rather than a childbearing window.
    people, relationships = _concurrent_union_export()
    one_dated = [dict(row) for row in people]
    for row in one_dated:
        if row["id"] == "C4":
            row["birth_year"] = ""
    result = mod.census(one_dated, relationships)
    assert result.concurrent_union_father_candidates == 0
    assert result.concurrent_union_father_refusals == {mod.REFUSE_CU_ONE_DATED_CHILD: 1}

    # unparseable_date: a stated birth cell carries no year.
    people, relationships = _concurrent_union_export()
    broken = [dict(row) for row in people]
    for row in broken:
        if row["id"] == "C1":
            row["birth_year"] = "date not stated"
    result = mod.census(broken, relationships)
    assert result.concurrent_union_father_candidates == 0
    assert result.concurrent_union_father_refusals == {
        mod.REFUSE_CU_UNPARSEABLE_DATE: 1
    }


def test_concurrent_union_father_refuses_structural_and_geometry_mismatches():
    """The structural and window refusals: one shared year, a serial
    remarriage, one woman recorded twice, and a recorded edge between the
    two mothers."""
    mod = _load_script()

    # adjacent_windows: the second union's first child arrives the year the
    # first union's last child was born -- the documented remarriage guard.
    people, relationships = _concurrent_union_export(
        union_a=("1870", "1875"), union_b=("1875", "1880")
    )
    result = mod.census(people, relationships)
    assert result.concurrent_union_father_candidates == 0
    assert result.concurrent_union_father_refusals == {
        mod.REFUSE_CU_ADJACENT_WINDOWS: 1
    }

    # adjacent_windows, one year apart rather than touching.
    people, relationships = _concurrent_union_export(
        union_a=("1870", "1872"), union_b=("1873", "1876")
    )
    result = mod.census(people, relationships)
    assert result.concurrent_union_father_refusals == {
        mod.REFUSE_CU_ADJACENT_WINDOWS: 1
    }

    # separated_windows: a serial remarriage with a gap wider than one year.
    people, relationships = _concurrent_union_export(
        union_a=("1870", "1872"), union_b=("1880", "1886")
    )
    result = mod.census(people, relationships)
    assert result.concurrent_union_father_candidates == 0
    assert result.concurrent_union_father_refusals == {
        mod.REFUSE_CU_SEPARATED_WINDOWS: 1
    }

    # same_mother: both unions' mothers carry one canonical name -- one woman
    # (or her same-named fragments) recorded twice, not two concurrent unions.
    people, relationships = _concurrent_union_export(
        mother_b=("M2", "Dorothea", "Vogt")
    )
    result = mod.census(people, relationships)
    assert result.concurrent_union_father_candidates == 0
    assert result.concurrent_union_father_refusals == {mod.REFUSE_CU_SAME_MOTHER: 1}

    # direct_edge: the two union mothers are already joined in the export, so
    # the census refuses to assert they are wives of two different men.
    people, relationships = _concurrent_union_export()
    relationships = relationships + [_edge("M1", "sibling", "M2")]
    result = mod.census(people, relationships)
    assert result.concurrent_union_father_candidates == 0
    assert result.concurrent_union_father_refusals == {mod.REFUSE_CU_DIRECT_EDGE: 1}


def test_concurrent_union_father_line_counts_reconcile():
    """would-split plus every refusal equals the measured population, so a
    zero is always explained rather than silent."""
    mod = _load_script()
    people, relationships = _concurrent_union_export()
    output = mod.format_report(mod.census(people, relationships))
    assert _counter(output, "concurrent_union_father_candidates") == "1 of 1 fathers"
    assert "concurrent_union_father_refusals:\n" in output, (
        "an empty refusal map still prints its label, so a zero stays explained"
    )

    separated, separated_relationships = _concurrent_union_export(
        union_a=("1870", "1872"), union_b=("1880", "1886")
    )
    output = mod.format_report(mod.census(separated, separated_relationships))
    assert _counter(output, "concurrent_union_father_candidates") == "0 of 1 fathers"
    assert _counter(output, "concurrent_union_father_refusals") == "separated_windows=1"


def test_concurrent_union_father_default_report_is_name_free_and_listing_ids_only(
    tmp_path, capsys
):
    mod = _load_script()
    people, relationships = _concurrent_union_export()
    people_path, relationships_path, _ = _write_export(tmp_path, people, relationships)
    argv = ["--people", str(people_path), "--relationships", str(relationships_path)]

    assert mod.main(argv) == 0
    default_output = capsys.readouterr().out
    for leaked in ("Karl", "Brenner", "Dorothea", "Vogt", "Otto", "F1", "C1", str(tmp_path)):
        assert leaked not in default_output, f"INV-05: report leaked {leaked!r}"

    assert mod.main(argv + ["--list-contamination-candidates"]) == 0
    listing = capsys.readouterr().out.split("contamination candidates -- ids only", 1)[1]
    assert "union-father F1~stable-F1" in listing
    for leaked in ("Karl", "Brenner", "Dorothea", "Vogt", "Otto"):
        assert leaked not in listing, f"INV-05: the listing leaked {leaked!r}"


def test_concurrent_union_father_listing_is_byte_identical_across_two_runs(
    tmp_path, capsys
):
    mod = _load_script()
    people, relationships = _concurrent_union_export()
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
    assert first == second, "the concurrent-union census is not deterministic"


def test_concurrent_union_father_refuses_a_duplicated_mother_beside_a_third_union():
    """One woman recorded twice refuses the father even when a third union is a
    different woman: the duplicate mother is one union's evidence, not two."""
    mod = _load_script()
    people, relationships = _concurrent_union_export()
    people = people + [
        _person("M3", "Barbara", "Adler", sex="F"),
        _person("C5", "Konrad", "Brenner", "1900"),
        _person("C6", "Ida", "Brenner", "1902"),
    ]
    relationships = relationships + [
        _edge("F1", "parent-child", "C5"),
        _edge("M3", "parent-child", "C5"),
        _edge("F1", "parent-child", "C6"),
        _edge("M3", "parent-child", "C6"),
    ]
    # M2 is recorded under M1's name: the same woman twice.
    people = [
        _person("M2", "Dorothea", "Vogt", sex="F") if row["id"] == "M2" else row
        for row in people
    ]
    result = mod.census(people, relationships)
    assert result.concurrent_union_father_population == 1
    assert result.concurrent_union_father_candidates == 0
    assert result.concurrent_union_father_refusals == {mod.REFUSE_CU_SAME_MOTHER: 1}


# ---------------------------------------------------------------------------
# Concurrent-union arithmetic and precedence (M061/S01/T02). T01's battery
# pins each shape on its own; these pin the arithmetic the S02 split pass is
# judged against: the exact candidate population over one export that carries
# every bucket at once (so a zero or a would-count is never silent), the
# precedence that keeps ``would_split + refusals == population`` true, the
# structural skips that keep the denominator honest, and the offline /
# name-free contract over the new listing path.
# ---------------------------------------------------------------------------


def _union_family_rows(
    father: tuple[str, str],
    mother_a: tuple[str, str, str],
    mother_b: tuple[str, str, str],
    children_a: tuple[tuple[str, str, str], ...],
    children_b: tuple[tuple[str, str, str], ...],
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """One father, two stated mothers, dated children per union.

    Names are SYNTHETIC_POOL only (INV-05). A blank birth year is the
    export's absence of evidence, never a guessed date."""
    people = [
        _person(father[0], father[1], "Brenner", "1850", sex="M"),
        _person(*mother_a, sex="F"),
        _person(*mother_b, sex="F"),
    ]
    relationships: list[dict[str, str]] = []
    for mother_id, children in ((mother_a[0], children_a), (mother_b[0], children_b)):
        for child_id, child_given, birth_year in children:
            people.append(_person(child_id, child_given, "Brenner", birth_year))
            relationships.append(_edge(father[0], "parent-child", child_id))
            relationships.append(_edge(mother_id, "parent-child", child_id))
    return people, relationships


def _concurrent_union_mixed_export() -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """One export carrying both would-split clauses, one father per refusal
    reason, and three structurally impossible families that must stay outside
    the measured population."""
    people: list[dict[str, str]] = []
    relationships: list[dict[str, str]] = []

    def add(rows: tuple[list[dict[str, str]], list[dict[str, str]]]) -> None:
        rows_people, rows_relationships = rows
        people.extend(rows_people)
        relationships.extend(rows_relationships)

    # Would-split by interleaved births: A 1877-1880, B 1879-1884.
    add(_union_family_rows(
        ("FA", "Karl"), ("MA1", "Dorothea", "Vogt"), ("MA2", "Rosina", "Keller"),
        (("A1", "Otto", "1877"), ("A2", "Emma", "1880")),
        (("A3", "Marta", "1879"), ("A4", "Wilhelm", "1884")),
    ))
    # Would-split by more than one shared year (identical windows, no
    # birth strictly inside the other window).
    add(_union_family_rows(
        ("FI", "Gustav"), ("MI1", "Sophie", "Keller"), ("MI2", "Lina", "Weber"),
        (("I1", "Otto", "1877"), ("I2", "Emma", "1880")),
        (("I3", "Marta", "1877"), ("I4", "Wilhelm", "1880")),
    ))
    # missing_dates: neither union holds a dated child.
    add(_union_family_rows(
        ("FB", "Friedrich"), ("MB1", "Barbara", "Adler"), ("MB2", "Sophie", "Vogt"),
        (("B1", "Ida", ""), ("B2", "Konrad", "")),
        (("B3", "Ludwig", ""), ("B4", "Gustav", "")),
    ))
    # one_dated_child: union B holds a single dated child, so its window is a
    # point rather than a childbearing window.
    add(_union_family_rows(
        ("FC", "Johann"), ("MC1", "Emma", "Fischer"), ("MC2", "Ida", "Braun"),
        (("C1", "Otto", "1880"), ("C2", "Marta", "1882")),
        (("C3", "Wilhelm", "1885"), ("C4", "Lina", "")),
    ))
    # adjacent_windows: the second union's first child arrives the year the
    # first union's last child was born -- the documented remarriage guard.
    add(_union_family_rows(
        ("FD", "Gerhard"), ("MD1", "Anna", "Keller"), ("MD2", "Berta", "Vogt"),
        (("D1", "Otto", "1870"), ("D2", "Emma", "1875")),
        (("D3", "Marta", "1875"), ("D4", "Wilhelm", "1880")),
    ))
    # same_mother: one canonical name on two ids -- one woman recorded twice,
    # even though the windows look concurrent.
    add(_union_family_rows(
        ("FE", "Heinrich"), ("ME1", "Dorothea", "Vogt"), ("ME2", "Dorothea", "Vogt"),
        (("E1", "Otto", "1877"), ("E2", "Emma", "1880")),
        (("E3", "Marta", "1879"), ("E4", "Wilhelm", "1884")),
    ))
    # direct_edge: the two mothers are already joined in the export, so
    # concurrent windows must not be read as two wives of two men.
    ff_people, ff_relationships = _union_family_rows(
        ("FF", "Michael"), ("MF1", "Rosina", "Keller"), ("MF2", "Barbara", "Adler"),
        (("F1", "Otto", "1877"), ("F2", "Emma", "1880")),
        (("F3", "Marta", "1879"), ("F4", "Wilhelm", "1884")),
    )
    people.extend(ff_people)
    relationships.extend(ff_relationships)
    relationships.append(_edge("MF1", "sibling", "MF2"))
    # separated_windows: a serial remarriage with a gap wider than one year.
    add(_union_family_rows(
        ("FG", "Peter"), ("MG1", "Anna", "Vogt"), ("MG2", "Berta", "Keller"),
        (("G1", "Otto", "1870"), ("G2", "Emma", "1872")),
        (("G3", "Marta", "1880"), ("G4", "Wilhelm", "1886")),
    ))
    # unparseable_date: a stated birth cell carries no year, so the father is
    # refused rather than the cell being guessed away.
    add(_union_family_rows(
        ("FH", "Ludwig"), ("MH1", "Emma", "Adler"), ("MH2", "Ida", "Fischer"),
        (("H1", "Otto", "date not stated"), ("H2", "Marta", "1880")),
        (("H3", "Wilhelm", "1879"), ("H4", "Lina", "1884")),
    ))

    # Outside the denominator: a single-union father.
    people.append(_person("FJ", "Arnold", "Brenner", "1850", sex="M"))
    people.append(_person("MJ1", "Anna", "Braun", "1855", sex="F"))
    for child_id, birth_year in (("J1", "1880"), ("J2", "1882")):
        people.append(_person(child_id, "Otto", "Brenner", birth_year))
        relationships.append(_edge("FJ", "parent-child", child_id))
        relationships.append(_edge("MJ1", "parent-child", child_id))

    # Skipped: a child with three recorded parents.
    people.append(_person("FK", "Erwin", "Brenner", "1850", sex="M"))
    people.append(_person("MK1", "Ida", "Adler", "1855", sex="F"))
    people.append(_person("MK2", "Emma", "Keller", "1856", sex="F"))
    for child_id, birth_year in (("K1", "1877"), ("K2", "1880")):
        people.append(_person(child_id, "Otto", "Brenner", birth_year))
        for parent_id in ("FK", "MK1", "MK2"):
            relationships.append(_edge(parent_id, "parent-child", child_id))

    # Skipped: two stated mothers and no father side.
    people.append(_person("ML1", "Dorothea", "Fischer", "1855", sex="F"))
    people.append(_person("ML2", "Rosina", "Weber", "1856", sex="F"))
    people.append(_person("L1", "Otto", "Brenner", "1880"))
    for parent_id in ("ML1", "ML2"):
        relationships.append(_edge(parent_id, "parent-child", "L1"))

    # Skipped: a stated mother is never a father, however many children.
    people.append(_person("FM", "Dorothea", "Keller", "1855", sex="F"))
    for child_id, birth_year in (("N1", "1877"), ("N2", "1880")):
        people.append(_person(child_id, "Otto", "Brenner", birth_year))
        relationships.append(_edge("FM", "parent-child", child_id))

    return people, relationships


def test_concurrent_union_population_pins_every_bucket_and_reconciles():
    """The exact population, not just the count: two candidates and exactly
    one father in each refusal bucket, with the arithmetic closing. A
    compensating pair of bugs (an over-count plus a swallowed refusal) prints
    the same total, so the ids and the per-reason map are pinned too."""
    mod = _load_script()
    people, relationships = _concurrent_union_mixed_export()
    result = mod.census(people, relationships)

    assert result.concurrent_union_father_candidates == 2
    assert result.concurrent_union_father_population == 9
    assert result.concurrent_union_father_ids == ("FA", "FI")
    assert result.concurrent_union_father_refusals == {
        mod.REFUSE_CU_UNPARSEABLE_DATE: 1,
        mod.REFUSE_CU_MISSING_DATES: 1,
        mod.REFUSE_CU_ONE_DATED_CHILD: 1,
        mod.REFUSE_CU_SAME_MOTHER: 1,
        mod.REFUSE_CU_DIRECT_EDGE: 1,
        mod.REFUSE_CU_ADJACENT_WINDOWS: 1,
        mod.REFUSE_CU_SEPARATED_WINDOWS: 1,
    }
    # One bucket per father: the counts reconcile, so a zero is explained.
    assert (
        result.concurrent_union_father_candidates
        + sum(result.concurrent_union_father_refusals.values())
        == result.concurrent_union_father_population
    )

    output = mod.format_report(result)
    assert _counter(output, "concurrent_union_father_candidates") == "2 of 9 fathers"
    assert _counter(output, "concurrent_union_father_refusals") == (
        "adjacent_windows=1 direct_edge=1 missing_dates=1 one_dated_child=1 "
        "same_mother=1 separated_windows=1 unparseable_date=1"
    )


def _single_union_pair(a_years, b_years, *, mother_b=("MB", "Rosina", "Keller"),
                       extra_relationships=()):
    """One father, two unions, four children -- the precedence unit shape.

    ``a_years``/``b_years`` are the two children's stated birth cells, so a
    fixture can blank a date or hand in an unparseable cell."""
    people, relationships = _union_family_rows(
        ("F1", "Karl"), ("MA", "Dorothea", "Vogt"), mother_b,
        (("C10", "Otto", a_years[0]), ("C11", "Emma", a_years[1])),
        (("C12", "Marta", b_years[0]), ("C13", "Wilhelm", b_years[1])),
    )
    return people, relationships + list(extra_relationships)


def test_concurrent_union_refusal_precedence_puts_each_father_in_one_bucket():
    """A father can qualify for several refusals at once; the documented
    precedence decides which one he is counted under. Without the order the
    reconciliation would double-count, and a real corpus would show two
    reasons for one father."""
    mod = _load_script()

    def only(a_years, b_years, expected_reason, **kwargs):
        people, relationships = _single_union_pair(a_years, b_years, **kwargs)
        result = mod.census(people, relationships)
        assert result.concurrent_union_father_population == 1
        assert result.concurrent_union_father_candidates == 0
        assert result.concurrent_union_father_refusals == {expected_reason: 1}

    # unparseable_date beats a union with no dated children at all.
    only(("date not stated", ""), ("", ""), mod.REFUSE_CU_UNPARSEABLE_DATE)
    # missing_dates beats same_mother: both unions barren AND one woman twice.
    only(
        ("", ""), ("", ""), mod.REFUSE_CU_MISSING_DATES,
        mother_b=("MB", "Dorothea", "Vogt"),
    )
    # one_dated_child beats missing_dates when ONE union is barren beside a
    # fully dated one (the barren window, not the whole father, is the gap).
    only(("", ""), ("1879", "1884"), mod.REFUSE_CU_ONE_DATED_CHILD)

    # same_mother beats direct_edge: the duplicate woman is the earlier fact.
    people, relationships = _single_union_pair(
        ("1877", "1880"), ("1879", "1884"),
        mother_b=("MB", "Dorothea", "Vogt"),
        extra_relationships=[_edge("MA", "sibling", "MB")],
    )
    result = mod.census(people, relationships)
    assert result.concurrent_union_father_candidates == 0
    assert result.concurrent_union_father_refusals == {mod.REFUSE_CU_SAME_MOTHER: 1}

    # direct_edge beats concurrent geometry: the export already joins the two
    # mothers, so the windows are not evidence of two men.
    people, relationships = _single_union_pair(
        ("1877", "1880"), ("1879", "1884"),
        extra_relationships=[_edge("MA", "sibling", "MB")],
    )
    result = mod.census(people, relationships)
    assert result.concurrent_union_father_candidates == 0
    assert result.concurrent_union_father_refusals == {mod.REFUSE_CU_DIRECT_EDGE: 1}


def test_concurrent_union_population_excludes_structurally_impossible_families():
    """Three-parent children, two-mother children and a stated mother are not
    two-union fathers: counting any of them would inflate the denominator and
    make the would-split share look smaller than it is."""
    mod = _load_script()
    people, relationships = _concurrent_union_mixed_export()
    # Keep only the first would-split father and the three skipped shapes.
    keep_children = {
        "A1", "A2", "A3", "A4",      # FA: a genuine two-union father
        "K1", "K2",                  # 3-parent children
        "L1",                        # two-mother child
        "N1", "N2",                  # stated mother's children
    }
    keep_people = {
        "FA", "MA1", "MA2",          # the father and his two wives
        "FK", "MK1", "MK2",          # 3-parent family
        "ML1", "ML2",                # two-mother family
        "FM",                        # stated mother
    } | keep_children
    people = [row for row in people if row["id"] in keep_people]
    relationships = [
        row for row in relationships
        if row["person_a_id"] in keep_people and row["person_b_id"] in keep_people
    ]

    result = mod.census(people, relationships)
    assert result.concurrent_union_father_population == 1
    assert result.concurrent_union_father_candidates == 1
    assert result.concurrent_union_father_ids == ("FA",)
    assert result.concurrent_union_father_refusals == {}


def test_concurrent_union_measurement_survives_unsexed_rows():
    """An export that never states sex still groups families (lowest id is the
    grouping label, documented as a label only). The measurement must not
    silently drop such families -- and must still refuse a serial remarriage
    recorded without sex cells."""
    mod = _load_script()
    people = [
        _person("A1", "Karl", "Brenner", "1850"),
        _person("B1", "Dorothea", "Vogt", "1855"),
        _person("B2", "Rosina", "Keller", "1856"),
    ]
    relationships = []
    for index, (co_parent, years) in enumerate(
        (("B1", ("1877", "1880")), ("B2", ("1879", "1884")))
    ):
        for offset, year in enumerate(years):
            child_id = f"C{index}{offset}"
            people.append(_person(child_id, "Otto" if offset == 0 else "Emma", "Brenner", year))
            relationships.append(_edge("A1", "parent-child", child_id))
            relationships.append(_edge(co_parent, "parent-child", child_id))

    result = mod.census(people, relationships)
    assert result.concurrent_union_father_candidates == 1
    assert result.concurrent_union_father_population == 1
    assert result.concurrent_union_father_ids == ("A1",)

    # The same unsexed, widowed pair with separate windows is a serial
    # marriage: the missing sex cells must not turn it into a would-split.
    separated = [dict(row) for row in people]
    for row in separated:
        if row["id"] in ("C10", "C11"):
            row["birth_year"] = "1870" if row["id"] == "C10" else "1872"
        if row["id"] in ("C12", "C13"):
            row["birth_year"] = "1880" if row["id"] == "C12" else "1886"
    result = mod.census(separated, relationships)
    assert result.concurrent_union_father_candidates == 0
    assert result.concurrent_union_father_refusals == {mod.REFUSE_CU_SEPARATED_WINDOWS: 1}


def test_concurrent_union_arithmetic_is_independent_of_row_order():
    """The CSV row order is export noise; the census must not let it leak into
    the ids, the refusal map or the rendered report."""
    mod = _load_script()
    people, relationships = _single_union_pair(("1877", "1880"), ("1879", "1884"))
    forward = mod.census(people, relationships)
    reversed_rows = mod.census(list(reversed(people)), list(reversed(relationships)))
    assert reversed_rows.concurrent_union_father_ids == forward.concurrent_union_father_ids
    assert reversed_rows.concurrent_union_father_refusals == forward.concurrent_union_father_refusals
    assert mod.format_report(reversed_rows) == mod.format_report(forward)


def test_concurrent_union_path_never_opens_a_socket_and_writes_nothing(
    tmp_path, monkeypatch, capsys
):
    """The new counter and its ids-only listing over the full offline
    contract: every socket constructor poisoned, and not one file written."""
    def _poison(*_args, **_kwargs):
        raise AssertionError("the concurrent-union census must never open a socket")

    for name in ("socket", "create_connection", "socketpair", "create_server"):
        monkeypatch.setattr(socket, name, _poison)

    mod = _load_script()
    people, relationships = _concurrent_union_mixed_export()
    people_path, relationships_path, _ = _write_export(tmp_path, people, relationships)
    argv = [
        "--people", str(people_path),
        "--relationships", str(relationships_path),
        "--list-contamination-candidates",
    ]
    before = sorted(path.name for path in tmp_path.iterdir())
    assert mod.main(argv) == 0
    output = capsys.readouterr().out
    after = sorted(path.name for path in tmp_path.iterdir())
    assert before == after, "the concurrent-union census must write nothing to disk"
    assert _counter(output, "concurrent_union_father_candidates") == "2 of 9 fathers"
    assert "union-father FA~stable-FA" in output


def test_concurrent_union_mixed_export_report_is_name_free_listing_ids_only(
    tmp_path, capsys
):
    """INV-05 over the mixed fixture: no given name, surname, id or path in
    the default report, and the listing carries the would-split fathers' ids
    only -- never a refused father's id and never a name."""
    mod = _load_script()
    people, relationships = _concurrent_union_mixed_export()
    people_path, relationships_path, _ = _write_export(tmp_path, people, relationships)
    argv = ["--people", str(people_path), "--relationships", str(relationships_path)]

    assert mod.main(argv) == 0
    default_output = capsys.readouterr().out
    for leaked in (
        "Karl", "Gustav", "Friedrich", "Johann", "Gerhard", "Heinrich",
        "Michael", "Peter", "Ludwig", "Arnold", "Erwin", "Otto", "Emma",
        "Marta", "Wilhelm", "Ida", "Konrad", "Sophie", "Barbara", "Dorothea",
        "Rosina", "Anna", "Berta", "Lina", "Brenner", "Vogt", "Keller",
        "Adler", "Weber", "Fischer", "Braun",
        "FA", "FI", "FB", "FH", str(tmp_path),
    ):
        assert leaked not in default_output, f"INV-05: report leaked {leaked!r}"

    assert mod.main(argv + ["--list-contamination-candidates"]) == 0
    listing = capsys.readouterr().out.split("contamination candidates -- ids only", 1)[1]
    union_rows = [
        line.strip() for line in listing.splitlines() if "union-father" in line
    ]
    assert union_rows == [
        "union-father FA~stable-FA",
        "union-father FI~stable-FI",
    ], "the listing must carry every would-split father, ids only, sorted"
    for refused in ("FB", "FC", "FD", "FE", "FF", "FG", "FH"):
        assert refused not in listing, f"a refused father leaked into the listing: {refused}"
    for leaked in ("Karl", "Gustav", "Brenner", "Dorothea", "Vogt"):
        assert leaked not in listing, f"INV-05: the listing leaked {leaked!r}"


# ---------------------------------------------------------------------------
# Cross-document family-row counter (M057/S01). The counter measures the merge
# predicate S02-S05 Siedkamp implement: two differently-named ids are one
# family-sheet row transcribed into two source documents when the surname,
# parents, full birth date and place agree, the two rows cite different
# documents, and the shared family carries co-children. One positive fixture
# exercises the whole predicate; one negative fixture isolates each refusal.
# ---------------------------------------------------------------------------


def _cross_document_export(
    *,
    left_birth="12 Nov 1883",
    right_birth="12 Nov 1883",
    left_place="",
    right_place="",
    left_doc="doc-a",
    right_doc="doc-b",
    co_children=3,
    extra_relationships=(),
):
    """One family-sheet row transcribed into two source documents.

    F1/M1 are the shared parents; C1 and C2 carry the same row under two
    different given names and two document urls; S1.. are the shared
    co-children (each in its own birth year so no extra pair forms). Names
    are SYNTHETIC_POOL only (INV-05)."""
    given_names = ("Emma", "Marta", "Ida")
    people = [
        _person("F1", "Karl", "Brenner", "1850", sex="M"),
        _person("M1", "Dorothea", "Vogt", "1855", sex="F"),
        _person("C1", "Otto", "Brenner", left_birth, birth_place=left_place),
        _person("C2", "Wilhelm", "Brenner", right_birth, birth_place=right_place),
    ]
    relationships = [
        _edge("F1", "parent-child", "C1", document_url=left_doc),
        _edge("M1", "parent-child", "C1", document_url=left_doc),
        _edge("F1", "parent-child", "C2", document_url=right_doc),
        _edge("M1", "parent-child", "C2", document_url=right_doc),
    ]
    for index in range(co_children):
        child_id = f"S{index + 1}"
        people.append(
            _person(child_id, given_names[index % len(given_names)], "Brenner", str(1876 + index * 2))
        )
        relationships.append(_edge("F1", "parent-child", child_id, document_url=left_doc))
        relationships.append(_edge("M1", "parent-child", child_id, document_url=left_doc))
    relationships.extend(extra_relationships)
    return people, relationships


def _cross_document_counts(output: str) -> tuple[int, int]:
    match = re.search(
        r"^cross_document_row_candidates (\d+) of (\d+) pairs$", output, re.MULTILINE
    )
    assert match is not None, f"report has no cross-document counter line; output:\n{output}"
    return int(match.group(1)), int(match.group(2))


def _refused_counts(output: str) -> dict[str, int]:
    match = re.search(r"^refused: (.+)$", output, re.MULTILINE)
    assert match is not None, f"report has no refused line; output:\n{output}"
    return dict(item.split("=") for item in match.group(1).split())


def test_cross_document_row_candidates_counts_one_row_transcribed_twice():
    """The positive shape: same surname, same parents, identical full birth
    date, different document urls, three shared co-children -> one candidate
    out of one measured pair."""
    mod = _load_script()
    people, relationships = _cross_document_export()
    result = mod.census(people, relationships)
    assert result.cross_document_row_candidates == 1
    assert result.cross_document_row_pairs == 1
    assert result.cross_document_row_refusals == {}
    assert [(pair.left_id, pair.right_id) for pair in result.cross_document_pairs] == [
        ("C1", "C2")
    ]
    detail = result.cross_document_pairs[0]
    assert detail.co_children == 3
    assert detail.verdict == mod.CROSS_DOCUMENT_VERDICT_MERGE


def test_cross_document_refuses_same_document_collisting():
    """Both parent-child row copies cite one document: the pair is one
    transcription (twins or a duplicate row), not a rename across sources."""
    mod = _load_script()
    people, relationships = _cross_document_export(left_doc="doc-a", right_doc="doc-a")
    result = mod.census(people, relationships)
    assert result.cross_document_row_candidates == 0
    assert result.cross_document_row_pairs == 1
    assert result.cross_document_row_refusals == {mod.REFUSE_CD_SAME_DOCUMENT: 1}


def test_cross_document_refuses_a_day_mismatch():
    """Same stated year, different calendar day: the grouping key puts them in
    one measured pair and the date check refuses it."""
    mod = _load_script()
    people, relationships = _cross_document_export(right_birth="14 Nov 1883")
    result = mod.census(people, relationships)
    assert result.cross_document_row_candidates == 0
    assert result.cross_document_row_pairs == 1
    assert result.cross_document_row_refusals == {mod.REFUSE_CD_DATE_MISMATCH: 1}


def test_cross_document_refuses_a_year_only_or_month_only_date():
    """A side without a full year+month+day cannot positively agree."""
    mod = _load_script()
    for partial in ("1883", "Nov 1883"):
        people, relationships = _cross_document_export(right_birth=partial)
        result = mod.census(people, relationships)
        assert result.cross_document_row_candidates == 0
        assert result.cross_document_row_pairs == 1
        assert result.cross_document_row_refusals == {mod.REFUSE_CD_YEAR_ONLY: 1}, partial


def test_cross_document_refuses_too_few_co_children():
    """A row transcribed twice carries the same siblings; one co-child is not
    that shape."""
    mod = _load_script()
    people, relationships = _cross_document_export(co_children=1)
    result = mod.census(people, relationships)
    assert result.cross_document_row_candidates == 0
    assert result.cross_document_row_pairs == 1
    assert result.cross_document_row_refusals == {mod.REFUSE_CD_CO_CHILDREN: 1}
    assert result.cross_document_pairs[0].co_children == 1


def test_cross_document_refuses_a_direct_edge_between_the_pair():
    """A sibling row already joins the two ids: nothing would move."""
    mod = _load_script()
    people, relationships = _cross_document_export(
        extra_relationships=[_edge("C1", "sibling", "C2")]
    )
    result = mod.census(people, relationships)
    assert result.cross_document_row_candidates == 0
    assert result.cross_document_row_pairs == 1
    assert result.cross_document_row_refusals == {mod.REFUSE_CD_DIRECT_EDGE: 1}


def test_cross_document_refuses_a_stated_place_mismatch():
    """Both sides state a birth place and the curated place groups keep them
    two villages."""
    mod = _load_script()
    people, relationships = _cross_document_export(
        left_place="Friedenstal", right_place="Alt Arcis"
    )
    result = mod.census(people, relationships)
    assert result.cross_document_row_candidates == 0
    assert result.cross_document_row_pairs == 1
    assert result.cross_document_row_refusals == {mod.REFUSE_CD_PLACE_MISMATCH: 1}

    # One stated place alone settles nothing: a missing datum is not evidence.
    agreeing, agreeing_relationships = _cross_document_export(left_place="Friedenstal")
    result = mod.census(agreeing, agreeing_relationships)
    assert result.cross_document_row_candidates == 1


def test_cross_document_parent_set_guard_is_defensive_only():
    """The grouping key holds the parent set, so unequal sets never reach the
    classifier through the census; the guard still refuses them when called
    directly with a malformed pair."""
    mod = _load_script()
    left = _person("A", "Otto", "Brenner", "12 Nov 1883")
    right = _person("B", "Wilhelm", "Brenner", "12 Nov 1883")
    verdict, co_children = mod._classify_cross_document_pair(
        left,
        right,
        {"A": {"F1"}, "B": {"F2"}},
        {},
        {},
        set(),
    )
    assert verdict == mod.REFUSE_CD_PARENT_SET
    assert co_children == 0


def test_cross_document_excludes_the_same_identity_key_from_the_denominator():
    """Two ids with one canonical name are counter 7's fragment shape, not a
    cross-document rename: they are not a measured pair at all."""
    mod = _load_script()
    people = [
        _person("F1", "Karl", "Brenner", "1850", sex="M"),
        _person("M1", "Dorothea", "Vogt", "1855", sex="F"),
        _person("C1", "Otto", "Brenner", "12 Nov 1883"),
        _person("C2", "Otto", "Brenner", "12 Nov 1883"),
    ]
    relationships = []
    for child_id in ("C1", "C2"):
        relationships.append(_edge("F1", "parent-child", child_id, document_url=child_id))
        relationships.append(_edge("M1", "parent-child", child_id, document_url=child_id))
    result = mod.census(people, relationships)
    assert result.cross_document_row_pairs == 0
    assert result.cross_document_row_candidates == 0
    assert result.cross_document_row_refusals == {}


def test_cross_document_report_prints_exactly_the_two_planned_lines():
    """The default report gains the plan's two verbatim lines, in the plan's
    order and position, with every reachable reason printed."""
    mod = _load_script()
    people, relationships = _cross_document_export()
    output = mod.format_report(mod.census(people, relationships))
    assert "cross_document_row_candidates 1 of 1 pairs" in output
    assert (
        "refused: same_document=0 year_only=0 date_mismatch=0 "
        "place_mismatch=0 co_children=0 direct_edge=0"
    ) in output
    assert output.index("concurrent_union_father_candidates") < output.index(
        "cross_document_row_candidates"
    ) < output.index("reference_baseline")

    refused = mod.format_report(
        mod.census(*_cross_document_export(right_birth="14 Nov 1883"))
    )
    assert "cross_document_row_candidates 0 of 1 pairs" in refused
    assert "refused: same_document=0 year_only=0 date_mismatch=1 " in refused


def test_cross_document_report_and_listing_are_byte_identical_across_two_runs(tmp_path, capsys):
    """Determinism over the whole new path: pair details are sorted, the
    refusal map is rendered in a fixed order, and the CSVs' row order must not
    leak into either surface."""
    mod = _load_script()
    people, relationships = _cross_document_export()
    people_path, relationships_path, _ = _write_export(tmp_path, people, relationships)
    argv = [
        "--people", str(people_path),
        "--relationships", str(relationships_path),
        "--list-cross-document-candidates",
    ]
    assert mod.main(argv) == 0
    first = capsys.readouterr().out
    assert mod.main(argv) == 0
    second = capsys.readouterr().out
    assert first == second, "the cross-document census is not deterministic"
    assert "cross_document_row_candidates 1 of 1 pairs" in first


def test_cross_document_default_report_is_name_free_and_the_listing_names_the_pairs(
    tmp_path, capsys
):
    """INV-05: the default report carries no name, id or input path; the
    opt-in listing is the only name-bearing surface and prints both given
    names, the surname and the stated data."""
    mod = _load_script()
    people, relationships = _cross_document_export()
    people_path, relationships_path, _ = _write_export(tmp_path, people, relationships)
    argv = ["--people", str(people_path), "--relationships", str(relationships_path)]

    assert mod.main(argv) == 0
    default_output = capsys.readouterr().out
    for leaked in (
        "Otto", "Wilhelm", "Brenner", "Karl", "Dorothea", "Vogt",
        "C1", "C2", "F1", str(tmp_path),
    ):
        assert leaked not in default_output, f"INV-05: the report leaked {leaked!r}"

    assert mod.main(argv + ["--list-cross-document-candidates"]) == 0
    listing = capsys.readouterr().out.split("cross-document row candidates", 1)[1]
    assert "pair C1 C2 given=Otto|Wilhelm surname=Brenner" in listing
    assert "birth=12 Nov 1883 co_children=3 verdict=would_merge" in listing


def test_cross_document_path_never_opens_a_socket_and_writes_nothing(
    tmp_path, monkeypatch, capsys
):
    """The new counter and its name-bearing listing stay read-only and
    offline: every socket constructor poisoned, and not one file written."""
    def _poison(*_args, **_kwargs):
        raise AssertionError("the cross-document census must never open a socket")

    for name in ("socket", "create_connection", "socketpair", "create_server"):
        monkeypatch.setattr(socket, name, _poison)

    mod = _load_script()
    people, relationships = _cross_document_export()
    people_path, relationships_path, _ = _write_export(tmp_path, people, relationships)
    before = sorted(path.name for path in tmp_path.iterdir())
    assert mod.main([
        "--people", str(people_path),
        "--relationships", str(relationships_path),
        "--list-cross-document-candidates",
    ]) == 0
    output = capsys.readouterr().out
    after = sorted(path.name for path in tmp_path.iterdir())
    assert before == after, "the cross-document census must write nothing to disk"
    assert "cross_document_row_candidates 1 of 1 pairs" in output


def test_cross_document_listing_shows_both_dates_when_they_disagree():
    """A refused pair's listing line carries both stated dates and its
    verdict, so an operator inspecting the corpus sees the disagreement
    rather than one side of it."""
    mod = _load_script()
    people, relationships = _cross_document_export(right_birth="14 Nov 1883")
    listing = mod.format_cross_document_candidates(mod.census(people, relationships))
    assert "birth=12 Nov 1883|14 Nov 1883" in listing
    assert "verdict=date_mismatch" in listing


# ---------------------------------------------------------------------------
# Cross-document arithmetic pins (M057/S01/T02). The counter is the slice's
# before/after instrument, so its arithmetic has to be pinned harder than one
# fixture per reason: every measured pair lands in exactly one bucket, the
# report line reconciles with the refusal map, the counts and the listing are
# independent of the CSVs' row order, and a blank document cell is never
# read as two rows sharing a document.
# ---------------------------------------------------------------------------


def _cross_document_family(
    prefix,
    surname,
    *,
    left_birth="12 Nov 1883",
    right_birth="12 Nov 1883",
    left_place="",
    right_place="",
    left_doc=None,
    right_doc=None,
    co_children=2,
    extra_relationships=(),
):
    """One independent family block: a parent pair and two differently-named
    children carrying the same family-sheet row in two documents.

    Surnames/given names are SYNTHETIC_POOL only (INV-05). The block gets a
    distinct id prefix so blocks can be concatenated without parent sets or
    ids colliding; co-children carry birth years that never equal the
    candidates' year, so they add no extra measured pair."""
    father = f"{prefix}-F"
    mother = f"{prefix}-M"
    left = f"{prefix}-C1"
    right = f"{prefix}-C2"
    left_doc = f"{prefix}-doc-a" if left_doc is None else left_doc
    right_doc = f"{prefix}-doc-b" if right_doc is None else right_doc
    people = [
        _person(father, "Karl", surname, "1850", sex="M"),
        _person(mother, "Dorothea", surname, "1855", sex="F"),
        _person(left, "Otto", surname, left_birth, birth_place=left_place),
        _person(right, "Wilhelm", surname, right_birth, birth_place=right_place),
    ]
    relationships = [
        _edge(father, "parent-child", left, document_url=left_doc),
        _edge(mother, "parent-child", left, document_url=left_doc),
        _edge(father, "parent-child", right, document_url=right_doc),
        _edge(mother, "parent-child", right, document_url=right_doc),
    ]
    for index in range(co_children):
        child = f"{prefix}-S{index + 1}"
        people.append(
            _person(child, ("Emma", "Marta")[index], surname, str(1870 + index * 2))
        )
        relationships.append(_edge(father, "parent-child", child, document_url=left_doc))
        relationships.append(_edge(mother, "parent-child", child, document_url=left_doc))
    relationships.extend(extra_relationships)
    return people, relationships


def _cross_document_mixed_export():
    """Seven independent family blocks: one would-merge pair plus exactly one
    pair refused for each reachable reason. Distinct surnames keep every pair
    inside its block, so the counts must reconcile by construction."""
    blocks = [
        _cross_document_family("W", "Brenner"),
        _cross_document_family("S", "Kessler", left_doc="S-doc", right_doc="S-doc"),
        _cross_document_family("D", "Rehberg", right_birth="14 Nov 1883"),
        _cross_document_family("Y", "Adler", right_birth="1883"),
        _cross_document_family("C", "Bergmann", co_children=1),
        _cross_document_family(
            "E", "Steinmark", extra_relationships=[_edge("E-C2", "sibling", "E-C1")]
        ),
        _cross_document_family(
            "P", "Ehrenhold",
            left_place="Friedenstal", right_place="Alt Arcis",
        ),
    ]
    people: list[dict[str, str]] = []
    relationships: list[dict[str, str]] = []
    for block_people, block_relationships in blocks:
        people.extend(block_people)
        relationships.extend(block_relationships)
    return people, relationships


def test_cross_document_counts_reconcile_with_every_refusal_in_one_corpus():
    """Every measured pair is in exactly one bucket: would-merge plus the six
    refusal reasons equals the denominator, and the printed line reports the
    same numbers the refusal map holds."""
    mod = _load_script()
    people, relationships = _cross_document_mixed_export()
    result = mod.census(people, relationships)

    assert result.cross_document_row_pairs == 7
    assert result.cross_document_row_candidates == 1
    assert result.cross_document_row_refusals == {
        mod.REFUSE_CD_SAME_DOCUMENT: 1,
        mod.REFUSE_CD_DATE_MISMATCH: 1,
        mod.REFUSE_CD_YEAR_ONLY: 1,
        mod.REFUSE_CD_CO_CHILDREN: 1,
        mod.REFUSE_CD_DIRECT_EDGE: 1,
        mod.REFUSE_CD_PLACE_MISMATCH: 1,
    }
    assert result.cross_document_row_candidates + sum(
        result.cross_document_row_refusals.values()
    ) == result.cross_document_row_pairs
    assert len(result.cross_document_pairs) == result.cross_document_row_pairs
    assert sorted(pair.verdict for pair in result.cross_document_pairs) == sorted(
        [mod.CROSS_DOCUMENT_VERDICT_MERGE, *result.cross_document_row_refusals]
    )

    output = mod.format_report(result)
    assert _cross_document_counts(output) == (1, 7)
    assert _refused_counts(output) == {
        mod.REFUSE_CD_SAME_DOCUMENT: "1",
        mod.REFUSE_CD_YEAR_ONLY: "1",
        mod.REFUSE_CD_DATE_MISMATCH: "1",
        mod.REFUSE_CD_PLACE_MISMATCH: "1",
        mod.REFUSE_CD_CO_CHILDREN: "1",
        mod.REFUSE_CD_DIRECT_EDGE: "1",
    }


def test_cross_document_counts_and_listing_ignore_csv_row_order():
    """Determinism means more than two identical runs over one file: reversing
    both CSVs must not move a pair between buckets or reorder the listing."""
    mod = _load_script()
    people, relationships = _cross_document_mixed_export()
    forward = mod.census(people, relationships)
    backward = mod.census(list(reversed(people)), list(reversed(relationships)))

    assert backward.cross_document_row_pairs == forward.cross_document_row_pairs == 7
    assert backward.cross_document_row_candidates == forward.cross_document_row_candidates == 1
    assert backward.cross_document_row_refusals == forward.cross_document_row_refusals
    assert backward.cross_document_pairs == forward.cross_document_pairs
    assert mod.format_report(backward) == mod.format_report(forward)
    assert mod.format_cross_document_candidates(
        backward
    ) == mod.format_cross_document_candidates(forward)


def test_cross_document_blank_document_urls_are_not_shared_evidence():
    """Two blank cells are not one shared document: the pair stays a
    would-merge candidate instead of being refused as co-listed."""
    mod = _load_script()
    people, relationships = _cross_document_export(left_doc="", right_doc="")
    result = mod.census(people, relationships)
    assert result.cross_document_row_pairs == 1
    assert result.cross_document_row_candidates == 1
    assert result.cross_document_row_refusals == {}


def test_cross_document_three_transcriptions_of_one_row_count_three_pairs():
    """A group of three differently-named ids is three unordered pairs, each
    classified once -- no per-run double count and no pair dropped."""
    mod = _load_script()
    people = [
        _person("F1", "Karl", "Brenner", "1850", sex="M"),
        _person("M1", "Dorothea", "Brenner", "1855", sex="F"),
        _person("C1", "Otto", "Brenner", "12 Nov 1883"),
        _person("C2", "Wilhelm", "Brenner", "12 Nov 1883"),
        _person("C3", "Emma", "Brenner", "12 Nov 1883"),
        _person("S1", "Marta", "Brenner", "1876"),
        _person("S2", "Ida", "Brenner", "1878"),
    ]
    relationships = []
    for child_id, document_url in (("C1", "doc-a"), ("C2", "doc-b"), ("C3", "doc-c")):
        relationships.append(
            _edge("F1", "parent-child", child_id, document_url=document_url)
        )
        relationships.append(
            _edge("M1", "parent-child", child_id, document_url=document_url)
        )
    for child_id in ("S1", "S2"):
        relationships.append(_edge("F1", "parent-child", child_id, document_url="doc-a"))
        relationships.append(_edge("M1", "parent-child", child_id, document_url="doc-a"))

    result = mod.census(people, relationships)
    assert result.cross_document_row_pairs == 3
    assert result.cross_document_row_candidates == 3
    assert result.cross_document_row_refusals == {}
    assert [(pair.left_id, pair.right_id) for pair in result.cross_document_pairs] == [
        ("C1", "C2"),
        ("C1", "C3"),
        ("C2", "C3"),
    ]
    assert [pair.co_children for pair in result.cross_document_pairs] == [3, 3, 3]


def test_cross_document_refuses_when_both_sides_state_only_a_year():
    """Partial on both sides is still partial: two stated years cannot
    positively agree on the calendar day."""
    mod = _load_script()
    for left, right in (("1883", "1883"), ("Nov 1883", "Nov 1883")):
        people, relationships = _cross_document_export(
            left_birth=left, right_birth=right
        )
        result = mod.census(people, relationships)
        assert result.cross_document_row_pairs == 1, (left, right)
        assert result.cross_document_row_candidates == 0, (left, right)
        assert result.cross_document_row_refusals == {mod.REFUSE_CD_YEAR_ONLY: 1}, (
            left, right,
        )


def test_cross_document_detects_a_direct_edge_in_either_direction():
    """Any relationship row joins the two ids: the refusal is undirected, so
    sibling or spouse in either orientation is the same refusal."""
    mod = _load_script()
    for edge in (
        _edge("C1", "sibling", "C2"),
        _edge("C2", "sibling", "C1"),
        _edge("C1", "spouse", "C2"),
        _edge("C2", "spouse", "C1"),
    ):
        people, relationships = _cross_document_export(extra_relationships=[edge])
        result = mod.census(people, relationships)
        assert result.cross_document_row_pairs == 1
        assert result.cross_document_row_candidates == 0
        assert result.cross_document_row_refusals == {mod.REFUSE_CD_DIRECT_EDGE: 1}


def test_cross_document_mixed_corpus_report_names_nothing_and_the_listing_names_the_pairs():
    """INV-05 over the reconciliation corpus: the default report never names a
    family, while the opt-in listing carries the pairs and their verdicts,
    refused ones included."""
    mod = _load_script()
    people, relationships = _cross_document_mixed_export()
    result = mod.census(people, relationships)

    output = mod.format_report(result)
    for leaked in (
        "Brenner", "Kessler", "Rehberg", "Adler", "Bergmann", "Steinmark",
        "Ehrenhold", "Otto", "Wilhelm", "Karl", "Dorothea", "Emma", "Marta",
        "C1", "C2", "S1",
    ):
        assert leaked not in output, f"INV-05: the report leaked {leaked!r}"

    listing = mod.format_cross_document_candidates(result)
    assert "Otto|Wilhelm" in listing
    assert "surname=Brenner" in listing
    assert "verdict=would_merge" in listing
    for reason in (
        mod.REFUSE_CD_SAME_DOCUMENT,
        mod.REFUSE_CD_DATE_MISMATCH,
        mod.REFUSE_CD_YEAR_ONLY,
        mod.REFUSE_CD_CO_CHILDREN,
        mod.REFUSE_CD_DIRECT_EDGE,
        mod.REFUSE_CD_PLACE_MISMATCH,
    ):
        assert f"verdict={reason}" in listing, reason


# ---------------------------------------------------------------------------
# Child-list row fact counter (M063/S01). A bare child-list row (empty surname
# cell, sibling context) fuses its birth fact onto a dataless spouse identity;
# the counter measures that shape so the extraction-time guard has a
# before/after number. Fixtures are SYNTHETIC_POOL names only (INV-05).
# ---------------------------------------------------------------------------


def _childlist_row_fixture(
    *,
    claimed_birth="1886",
    child_birth="1896",
    evidence_text=", Johann, Anna, Maria",
    spouse_edge=True,
    marriage_year=None,
    extra_fact_evidence=(),
):
    """A dataless wife-1 compilation node joined to a husband by one document's
    spouse row, carrying its only birth fact from a different family's bare
    child-list row, plus a dated child the compilation block states.

    ``claimed_birth`` is the fused fact value on the wife's people row;
    ``evidence_text`` is the review index's per-field evidence for it;
    ``child_birth`` is the dated child's stated birth year. ``spouse_edge``
    and ``marriage_year`` toggle the two dated-event sources independently.
    """
    people = [
        _person("H1", "Otto", "Brenner", "1860", sex="M"),
        _person("W1", "Marta", "Kessler", claimed_birth, sex="F"),
        _person("C1", "Anna", "Brenner", child_birth, sex="F"),
        _person("N1", "Johann", "Vogt", "1888", sex="M"),
        _person("N2", "Ida", "Rehberg", "1890", sex="F"),
    ]
    relationships = [
        _edge("H1", "parent-child", "C1"),
        _edge("W1", "parent-child", "C1"),
    ]
    if spouse_edge:
        relationships.append(_edge("H1", "spouse", "W1", document_url="doc-a"))
    marriages = []
    if marriage_year is not None:
        marriages.append(
            {"person_a": "H1", "person_b": "W1", "marriage_year": marriage_year}
        )
    fact_evidence = {("W1", "birth_year"): evidence_text}
    for person_id, field_name, text in extra_fact_evidence:
        fact_evidence[(person_id, field_name)] = text
    return people, relationships, marriages, fact_evidence


def _write_childlist_review_index(directory: Path, fact_evidence, marriages, person_ids):
    """Write the review index beside the export: the per-field evidence rows
    the counter reads plus the recorded marriages block."""
    import json

    people_entries = []
    for person_id in person_ids:
        facts = [
            {"field": field_name, "evidence_text": text}
            for (pid, field_name), text in sorted(fact_evidence.items())
            if pid == person_id
        ]
        people_entries.append({"id": person_id, "facts": facts, "warnings": []})
    payload = {
        "people": people_entries,
        "marriages": [
            {
                "person_a": marriage["person_a"],
                "person_b": marriage["person_b"],
                "facts": [
                    {
                        "field": "marriage_year",
                        "value": marriage["marriage_year"],
                    }
                ],
            }
            for marriage in marriages
        ],
    }
    (directory / "fixture_review.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )


def test_childlist_row_fact_on_spouse_identity_counts_a_bare_child_list_birth():
    """The positive shape: a dataless spouse node whose only birth fact cites
    another family's bare child-list row, contradicting a dated child."""
    mod = _load_script()
    people, relationships, marriages, evidence = _childlist_row_fixture()
    result = mod.census(
        people, relationships, fact_evidence=evidence, marriage_records=marriages,
    )
    assert result.childlist_row_fact_on_spouse_identity == 1
    assert result.childlist_row_fact_on_spouse_identity_entries == (
        ("W1", "birth_year"),
    )
    assert result.childlist_row_fact_on_spouse_identity_refusals == {}
    assert "childlist_row_fact_on_spouse_identity: 1" in mod.format_report(result)
    assert (
        "childlist_row_fact_on_spouse_identity_refusals:" in mod.format_report(result)
    )


def test_childlist_row_fact_on_spouse_identity_counts_the_marriage_arm():
    """A recorded marriage dated earlier than the row-claimed birth is a
    contradiction even when no child states a birth year."""
    mod = _load_script()
    people, relationships, marriages, evidence = _childlist_row_fixture(
        claimed_birth="1884", child_birth="", marriage_year="1880",
    )
    result = mod.census(
        people, relationships, fact_evidence=evidence, marriage_records=marriages,
    )
    assert result.childlist_row_fact_on_spouse_identity == 1
    assert result.childlist_row_fact_on_spouse_identity_entries == (
        ("W1", "birth_year"),
    )


def test_childlist_row_fact_on_spouse_identity_refuses_when_the_row_names_a_person():
    """A parseable non-empty ``Surname, Given`` cell names someone: the row is
    not a bare child list and belongs to the borrowed-facts counter."""
    mod = _load_script()
    people, relationships, marriages, evidence = _childlist_row_fixture(
        evidence_text="Kessler, Marta   1886    Friedenstal",
    )
    result = mod.census(
        people, relationships, fact_evidence=evidence, marriage_records=marriages,
    )
    assert result.childlist_row_fact_on_spouse_identity == 0
    assert result.childlist_row_fact_on_spouse_identity_refusals == {
        mod.REFUSE_CL_NAMES_A_PERSON: 1
    }


def test_childlist_row_fact_on_spouse_identity_refuses_a_single_name_or_block():
    """An empty surname cell alone is not a child list: one child (or a date
    fragment, or a block snippet) is refused as not_a_child_list."""
    mod = _load_script()
    for text in (
        ", Johann",
        ", 1886",
        "husband:   Brenner   Otto   1860   Friedenstal",
    ):
        people, relationships, marriages, evidence = _childlist_row_fixture(
            evidence_text=text,
        )
        result = mod.census(
            people, relationships, fact_evidence=evidence, marriage_records=marriages,
        )
        assert result.childlist_row_fact_on_spouse_identity == 0, text
        assert result.childlist_row_fact_on_spouse_identity_refusals == {
            mod.REFUSE_CL_NOT_A_CHILD_LIST: 1
        }, text


def test_childlist_row_fact_on_spouse_identity_refuses_without_a_spouse_edge():
    """A bare child-list row on a node holding no spouse edge lacks the
    spouse-identity half of the shape."""
    mod = _load_script()
    people, relationships, marriages, evidence = _childlist_row_fixture(
        spouse_edge=False, marriage_year="1880",
    )
    result = mod.census(
        people, relationships, fact_evidence=evidence, marriage_records=marriages,
    )
    assert result.childlist_row_fact_on_spouse_identity == 0
    assert result.childlist_row_fact_on_spouse_identity_refusals == {
        mod.REFUSE_CL_NO_SPOUSE_EDGE: 1
    }


def test_childlist_row_fact_on_spouse_identity_refuses_without_a_dated_event():
    """A spouse edge with no dated child and no dated marriage cannot
    contradict anything: the missing date is reported, not counted."""
    mod = _load_script()
    people, relationships, marriages, evidence = _childlist_row_fixture(
        child_birth="", marriage_year=None,
    )
    result = mod.census(
        people, relationships, fact_evidence=evidence, marriage_records=marriages,
    )
    assert result.childlist_row_fact_on_spouse_identity == 0
    assert result.childlist_row_fact_on_spouse_identity_refusals == {
        mod.REFUSE_CL_NO_DATED_EVENT: 1
    }


def test_childlist_row_fact_on_spouse_identity_refuses_a_birth_the_dates_allow():
    """A dated event exists but the row-claimed birth is compatible with it
    (a 36-year parent/child gap): nothing is contradicted."""
    mod = _load_script()
    people, relationships, marriages, evidence = _childlist_row_fixture(
        claimed_birth="1860", child_birth="1896",
    )
    result = mod.census(
        people, relationships, fact_evidence=evidence, marriage_records=marriages,
    )
    assert result.childlist_row_fact_on_spouse_identity == 0
    assert result.childlist_row_fact_on_spouse_identity_refusals == {
        mod.REFUSE_CL_DATE_AGREES: 1
    }


def test_childlist_row_fact_on_spouse_identity_detector_distinguishes_a_bare_row():
    """The detector must read the empty surname cell itself: the shared
    ``_evidence_name_cell`` answers None for BOTH an empty-surname row and a
    block snippet, so it cannot separate the two shapes."""
    mod = _load_script()
    assert mod._evidence_name_cell(", Johann, Anna, Maria") is None
    assert mod._evidence_name_cell("husband:   Brenner  Otto  1860") is None
    assert mod._is_bare_child_list_evidence(", Johann, Anna, Maria") is True
    assert mod._is_bare_child_list_evidence(", Johann 1886, Anna 1888") is True
    assert mod._is_bare_child_list_evidence(", Johann") is False
    assert mod._is_bare_child_list_evidence(", 1886") is False
    assert mod._is_bare_child_list_evidence("Brenner, Otto 1886") is False
    assert mod._is_bare_child_list_evidence("husband:   Brenner  Otto  1860") is False


def test_childlist_row_fact_on_spouse_identity_reports_zero_without_an_index():
    """The CSV export states the fact value but not the row that produced it,
    so without a review index the counter reports zero and no refusals."""
    mod = _load_script()
    people, relationships, marriages, evidence = _childlist_row_fixture()
    result = mod.census(people, relationships)
    assert result.childlist_row_fact_on_spouse_identity == 0
    assert result.childlist_row_fact_on_spouse_identity_refusals == {}
    assert result.childlist_row_fact_on_spouse_identity_entries == ()


def test_childlist_row_fact_on_spouse_identity_report_is_byte_identical_across_two_runs(
    tmp_path, capsys
):
    """Determinism over the new path: the refusal map renders sorted and the
    review index's fact order must not leak into stdout."""
    mod = _load_script()
    people, relationships, marriages, evidence = _childlist_row_fixture()
    people_path, relationships_path, _ = _write_export(tmp_path, people, relationships)
    _write_childlist_review_index(
        tmp_path, evidence, marriages, [row["id"] for row in people],
    )
    argv = ["--people", str(people_path), "--relationships", str(relationships_path)]
    assert mod.main(argv) == 0
    first = capsys.readouterr().out
    assert mod.main(argv) == 0
    second = capsys.readouterr().out
    assert first == second, "the child-list row fact census is not deterministic"
    assert _counter(first, "childlist_row_fact_on_spouse_identity") == "1"


def test_childlist_row_fact_on_spouse_identity_default_report_stays_name_free(
    tmp_path, capsys
):
    """INV-05: the new counters print counts only -- no fixture name, id,
    evidence text or input path."""
    mod = _load_script()
    people, relationships, marriages, evidence = _childlist_row_fixture(
        extra_fact_evidence=[
            ("H1", "birth_year", "Brenner, Otto   1860   Friedenstal"),
        ],
    )
    people_path, relationships_path, _ = _write_export(tmp_path, people, relationships)
    _write_childlist_review_index(
        tmp_path, evidence, marriages, [row["id"] for row in people],
    )
    assert mod.main(
        ["--people", str(people_path), "--relationships", str(relationships_path)]
    ) == 0
    output = capsys.readouterr().out
    for leaked in (
        "Marta", "Kessler", "Otto", "Brenner", "Anna", "Johann", "Vogt",
        "Ida", "Rehberg", "W1", "H1", str(tmp_path),
    ):
        assert leaked not in output, f"INV-05: the report leaked {leaked!r}"
    assert "childlist_row_fact_on_spouse_identity: 1" in output


def test_childlist_row_fact_on_spouse_identity_refusal_line_is_fixed_sorted():
    """Several observed reasons render in one fixed sorted line, so two runs
    and two machines print one text: names_a_person, no_spouse_edge,
    not_a_child_list -- alphabetically sorted, never insertion order."""
    mod = _load_script()
    people, relationships, marriages, evidence = _childlist_row_fixture(
        extra_fact_evidence=[
            ("H1", "birth_year", "Brenner, Otto   1860   Friedenstal"),
            ("N1", "birth_year", ", Johann 1888"),
            ("N2", "birth_year", ", Anna, Maria"),
        ],
    )
    result = mod.census(
        people, relationships, fact_evidence=evidence, marriage_records=marriages,
    )
    assert result.childlist_row_fact_on_spouse_identity == 1
    assert result.childlist_row_fact_on_spouse_identity_refusals == {
        mod.REFUSE_CL_NAMES_A_PERSON: 1,
        mod.REFUSE_CL_NOT_A_CHILD_LIST: 1,
        mod.REFUSE_CL_NO_SPOUSE_EDGE: 1,
    }
    output = mod.format_report(result)
    assert _counter(
        output, "childlist_row_fact_on_spouse_identity_refusals"
    ) == "names_a_person=1 no_spouse_edge=1 not_a_child_list=1"


# ---------------------------------------------------------------------------
# Surname-context harvest counter (M063/S01). The person ``surnames``
# accumulator takes family names from page neighbours; the counter measures
# the ones that are neither the own name cell nor a recorded spouse's
# surname. Fixtures are SYNTHETIC_POOL names only (INV-05).
# ---------------------------------------------------------------------------


def _surname_harvest_fixture(*, other_surnames="Vogt; Grunwald; Brenner", spouse_edge=True):
    """A subject whose ``other_surnames`` mixes three shapes: one surname
    harvested from a page neighbour (``Vogt``), one umlaut spelling variant of
    the subject's own name (``Grunwald`` folds from ``Gruenwald``), and one
    recorded spouse's surname (``Brenner``).

    ``other_surnames`` and ``spouse_edge`` let each refusal test isolate one
    bucket. The subject's primary surname stays ``Gruenwald`` throughout: the
    primary column is legitimate and never in the population.
    """
    people = [
        _person("S1", "Marta", "Gruenwald", "1880", other_surnames=other_surnames, sex="F"),
        _person("H1", "Otto", "Brenner", "1878", sex="M"),
        _person("N1", "Johann", "Vogt", "1850", sex="M"),
    ]
    relationships = [_edge("H1", "spouse", "S1")] if spouse_edge else []
    return people, relationships


def test_surname_context_harvest_counts_a_page_neighbour_surname():
    """The positive shape: a surname in ``other_surnames`` that is neither the
    subject's own name nor a recorded spouse's surname is a harvest."""
    mod = _load_script()
    people, relationships = _surname_harvest_fixture()
    result = mod.census(people, relationships)
    assert result.surname_context_harvest == 1
    assert result.surname_context_harvest_entries == (("S1", "Vogt"),)
    assert result.surname_context_harvest_refusals == {
        mod.REFUSE_SH_OWN_CELL: 1,
        mod.REFUSE_SH_SPOUSE_SURNAME: 1,
    }
    output = mod.format_report(result)
    assert "surname_context_harvest: 1" in output
    assert (
        "surname_context_harvest_refusals: own_cell=1 spouse_surname=1" in output
    )


def test_surname_context_harvest_refuses_the_own_cell_umlaut_variant():
    """``Grunwald`` is the umlaut-folded spelling of the subject's own
    ``Gruenwald``: a variant of the own name is not a harvest."""
    mod = _load_script()
    people, relationships = _surname_harvest_fixture(other_surnames="Grunwald")
    result = mod.census(people, relationships)
    assert result.surname_context_harvest == 0
    assert result.surname_context_harvest_entries == ()
    assert result.surname_context_harvest_refusals == {
        mod.REFUSE_SH_OWN_CELL: 1,
    }
    assert _counter(
        mod.format_report(result), "surname_context_harvest_refusals"
    ) == "own_cell=1"


def test_surname_context_harvest_refuses_a_recorded_spouse_surname():
    """A recorded marriage partner's surname is a legitimate source, so it is
    not counted as a harvest."""
    mod = _load_script()
    people, relationships = _surname_harvest_fixture(other_surnames="Brenner")
    result = mod.census(people, relationships)
    assert result.surname_context_harvest == 0
    assert result.surname_context_harvest_entries == ()
    assert result.surname_context_harvest_refusals == {
        mod.REFUSE_SH_SPOUSE_SURNAME: 1,
    }


def test_surname_context_harvest_spouse_without_a_recorded_edge_is_a_harvest():
    """Without a recorded spouse edge the same surname has no recorded source:
    the spouse bucket must depend on the edge, not on the name alone."""
    mod = _load_script()
    people, relationships = _surname_harvest_fixture(
        other_surnames="Brenner", spouse_edge=False,
    )
    result = mod.census(people, relationships)
    assert result.surname_context_harvest == 1
    assert result.surname_context_harvest_entries == (("S1", "Brenner"),)
    assert result.surname_context_harvest_refusals == {}


def test_surname_context_harvest_ignores_a_blank_cell_and_stray_separators():
    """Malformed input: an absent/blank ``other_surnames`` cell and stray
    separators contribute no population, so the counter reports zero with an
    empty refusal line rather than inventing an entry."""
    mod = _load_script()
    for other_surnames in ("", "  ", " ; ; ", "; "):
        people, relationships = _surname_harvest_fixture(other_surnames=other_surnames)
        result = mod.census(people, relationships)
        assert result.surname_context_harvest == 0, other_surnames
        assert result.surname_context_harvest_refusals == {}, other_surnames
        assert result.surname_context_harvest_entries == (), other_surnames
    output = mod.format_report(result)
    assert "surname_context_harvest: 0" in output
    assert "surname_context_harvest_refusals:\n" in output


def test_surname_context_harvest_report_is_byte_identical_across_two_runs(
    tmp_path, capsys
):
    """Determinism over the new path: the refusal map renders sorted and the
    ``other_surnames`` cell order must not leak into stdout."""
    mod = _load_script()
    people, relationships = _surname_harvest_fixture()
    people_path, relationships_path, _ = _write_export(tmp_path, people, relationships)
    argv = ["--people", str(people_path), "--relationships", str(relationships_path)]
    assert mod.main(argv) == 0
    first = capsys.readouterr().out
    assert mod.main(argv) == 0
    second = capsys.readouterr().out
    assert first == second, "the surname-context harvest census is not deterministic"
    assert _counter(first, "surname_context_harvest") == "1"


def test_surname_context_harvest_default_report_stays_name_free(tmp_path, capsys):
    """INV-05: the counter prints counts only -- no fixture surname, no id and
    no input path."""
    mod = _load_script()
    people, relationships = _surname_harvest_fixture()
    people_path, relationships_path, _ = _write_export(tmp_path, people, relationships)
    assert mod.main(
        ["--people", str(people_path), "--relationships", str(relationships_path)]
    ) == 0
    output = capsys.readouterr().out
    for leaked in (
        "Marta", "Gruenwald", "Grunwald", "Brenner", "Vogt", "Otto", "Johann",
        "S1", "H1", "N1", str(tmp_path),
    ):
        assert leaked not in output, f"INV-05: the report leaked {leaked!r}"
    assert "surname_context_harvest: 1" in output


# ---------------------------------------------------------------------------
# Hollow same-name duplicate counter (M064/S01). A hollow node is SOURCE-LESS:
# its ``sources`` cell is empty while it still states a birth year. The counter
# measures the same-named duplicate pairs with exactly one hollow side, split
# into clean / contaminated / ambiguous with a fixed refusal line. Fixtures are
# SYNTHETIC_POOL names only (INV-05).
# ---------------------------------------------------------------------------


def _hollow_pair_fixture(**overrides):
    """Two same-named people stating one exact birth year, one hollow.

    Every default makes the CLEAN shape: ``H1`` is sourced, ``H2`` is hollow
    (empty ``sources`` cell) and states nothing the keeper lacks. Each keyword
    override isolates one bucket or one refusal, so a test never has to reason
    about two shapes at once.
    """
    values = {
        "twin_id": "H2",
        "twin_birth": "1884",
        "twin_sources": "",
        "twin_stable_id": None,
        "twin_death_year": "",
        "twin_death_place": "",
        "twin_death_context": "",
        "keeper_id": "H1",
        "keeper_birth": "1884",
        "keeper_sources": "doc-a",
        "keeper_stable_id": None,
        "keeper_death_year": "",
        "keeper_death_place": "",
        "keeper_death_context": "",
        "twin_surname": "Kessler",
        "keeper_surname": "Kessler",
        "given": "Marta",
        "edge": None,
    }
    values.update(overrides)

    keeper = _person(
        values["keeper_id"],
        values["given"],
        values["keeper_surname"],
        values["keeper_birth"],
        sources=values["keeper_sources"],
        death_year=values["keeper_death_year"],
        death_place=values["keeper_death_place"],
        death_context=values["keeper_death_context"],
    )
    twin = _person(
        values["twin_id"],
        values["given"],
        values["twin_surname"],
        values["twin_birth"],
        sources=values["twin_sources"],
        death_year=values["twin_death_year"],
        death_place=values["twin_death_place"],
        death_context=values["twin_death_context"],
    )
    if values["keeper_stable_id"] is not None:
        keeper["stable_id"] = values["keeper_stable_id"]
    if values["twin_stable_id"] is not None:
        twin["stable_id"] = values["twin_stable_id"]
    relationships = []
    if values["edge"]:
        relationships.append(_edge(keeper["id"], values["edge"], twin["id"]))
    return [keeper, twin], relationships


def _hollow_multi_bucket_fixture():
    """Six two-person groups, one per counter-16 bucket, SYNTHETIC_POOL only.

    Six pairs in the population: one clean, one contaminated, one ambiguous,
    and one refusal each of both_source_less / stable_id_equal / direct_edge --
    so the three counts plus the refusal counts must equal six.
    """
    people = [
        # clean: a source-less twin restating a sourced node's birth year
        _person("C1", "Marta", "Kessler", "1884", sources="doc-a"),
        _person("C2", "Marta", "Kessler", "1884", sources=""),
        # contaminated: the hollow twin carries a borrowed death
        _person("D1", "Anna", "Kessler", "1879", sources="doc-a"),
        _person("D2", "Anna", "Kessler", "1879", sources="", death_year="1901"),
        # ambiguous: both sides sourced
        _person("A1", "Johann", "Kessler", "1860", sources="doc-a"),
        _person("A2", "Johann", "Kessler", "1860", sources="doc-b"),
        # both source-less: the zero-source-only cluster shape
        _person("B1", "Otto", "Kessler", "1855", sources=""),
        _person("B2", "Otto", "Kessler", "1855", sources=""),
        # one node exported twice
        _person("S1", "Ida", "Kessler", "1870", sources="doc-a"),
        _person("S2", "Ida", "Kessler", "1870", stable_id="stable-S1"),
        # already joined by an edge
        _person("E1", "Jakob", "Kessler", "1866", sources="doc-a"),
        _person("E2", "Jakob", "Kessler", "1866", sources=""),
    ]
    relationships = [_edge("E1", "spouse", "E2")]
    return people, relationships


def test_hollow_duplicate_pairs_counts_a_clean_source_less_twin():
    """The positive shape: a source-less twin stating only the keeper's own
    birth year is a rejoin candidate."""
    mod = _load_script()
    people, relationships = _hollow_pair_fixture()
    result = mod.census(people, relationships)
    assert result.hollow_duplicate_pairs_clean == 1
    assert result.hollow_duplicate_pairs_contaminated == 0
    assert result.hollow_duplicate_pairs_ambiguous == 0
    assert result.hollow_duplicate_pairs_refusals == {}
    assert result.hollow_duplicate_pairs_entries == (("H1", "H2"),)
    output = mod.format_report(result)
    assert "hollow_duplicate_pairs: 1 clean, 0 contaminated, 0 ambiguous" in output
    assert "hollow_duplicate_pairs_refusals:\n" in output


def test_hollow_duplicate_pairs_does_not_call_a_sourced_pair_clean():
    """Two sourced same-birth nodes are ambiguous, never a clean rejoin."""
    mod = _load_script()
    people, relationships = _hollow_pair_fixture(twin_sources="doc-b")
    result = mod.census(people, relationships)
    assert result.hollow_duplicate_pairs_clean == 0
    assert result.hollow_duplicate_pairs_ambiguous == 1
    assert result.hollow_duplicate_pairs_entries == ()


def test_hollow_duplicate_pairs_counts_a_borrowed_death_as_contaminated():
    """The hollow twin states a death its sourced keeper does not: a borrowed
    death, the shape that must never be moved onto the keeper."""
    mod = _load_script()
    people, relationships = _hollow_pair_fixture(twin_death_year="1901")
    result = mod.census(people, relationships)
    assert result.hollow_duplicate_pairs_contaminated == 1
    assert result.hollow_duplicate_pairs_clean == 0
    assert result.hollow_duplicate_pairs_entries == ()


def test_hollow_duplicate_pairs_counts_a_borrowed_death_place_and_context():
    """All three death datums are read, not only the year."""
    mod = _load_script()
    cases = [
        {"twin_death_place": "Neu Arcis", "keeper_death_place": "Alt Arcis"},
        {"twin_death_place": "Neu Arcis"},
        {"twin_death_context": "typhus"},
    ]
    for overrides in cases:
        people, relationships = _hollow_pair_fixture(**overrides)
        result = mod.census(people, relationships)
        assert result.hollow_duplicate_pairs_contaminated == 1, overrides
        assert result.hollow_duplicate_pairs_clean == 0, overrides


def test_hollow_duplicate_pairs_does_not_call_an_agreeing_death_contaminated():
    """A death the keeper states identically is the keeper's own fact restated:
    the twin stays clean."""
    mod = _load_script()
    people, relationships = _hollow_pair_fixture(
        twin_death_year="1901", keeper_death_year="1901",
        twin_death_place="Neu Arcis", keeper_death_place="Neu Arcis",
    )
    result = mod.census(people, relationships)
    assert result.hollow_duplicate_pairs_clean == 1
    assert result.hollow_duplicate_pairs_contaminated == 0


def test_hollow_duplicate_pairs_refuses_both_source_less():
    """Two hollow nodes are the zero-source-only cluster shape: measured and
    never merged, so the pair is refused rather than counted."""
    mod = _load_script()
    people, relationships = _hollow_pair_fixture(twin_sources="", keeper_sources="")
    result = mod.census(people, relationships)
    assert result.hollow_duplicate_pairs_clean == 0
    assert result.hollow_duplicate_pairs_refusals == {
        mod.REFUSE_HD_BOTH_SOURCE_LESS: 1,
    }


def test_hollow_duplicate_pairs_refuses_one_node_exported_twice():
    """A shared non-empty stable id means one node, not two."""
    mod = _load_script()
    people, relationships = _hollow_pair_fixture(twin_stable_id="stable-H1")
    result = mod.census(people, relationships)
    assert result.hollow_duplicate_pairs_clean == 0
    assert result.hollow_duplicate_pairs_refusals == {
        mod.REFUSE_STABLE_ID_EQUAL: 1,
    }


def test_hollow_duplicate_pairs_refuses_a_pair_already_joined_by_an_edge():
    """An edge already joins the pair, so nothing would move."""
    mod = _load_script()
    people, relationships = _hollow_pair_fixture(edge="spouse")
    result = mod.census(people, relationships)
    assert result.hollow_duplicate_pairs_clean == 0
    assert result.hollow_duplicate_pairs_refusals == {mod.REFUSE_DIRECT_EDGE: 1}


def test_hollow_duplicate_pairs_precedence_puts_identity_and_edges_first():
    """Same stable id + both hollow + an edge classifies as stable_id_equal;
    both hollow + an edge classifies as direct_edge -- never both_source_less."""
    mod = _load_script()
    people, relationships = _hollow_pair_fixture(
        twin_sources="", keeper_sources="", twin_stable_id="stable-H1", edge="spouse",
    )
    result = mod.census(people, relationships)
    assert result.hollow_duplicate_pairs_refusals == {
        mod.REFUSE_STABLE_ID_EQUAL: 1,
    }
    people, relationships = _hollow_pair_fixture(
        twin_sources="", keeper_sources="", edge="spouse",
    )
    result = mod.census(people, relationships)
    assert result.hollow_duplicate_pairs_refusals == {mod.REFUSE_DIRECT_EDGE: 1}


def test_hollow_duplicate_pairs_groups_on_an_exact_birth_year():
    """MEM831: the year comparison is exact. One year apart is not the shape,
    and an unparseable/absent year never enters the population."""
    mod = _load_script()
    for overrides in ({"twin_birth": "1885"}, {"twin_birth": ""}, {"keeper_birth": ""}):
        people, relationships = _hollow_pair_fixture(**overrides)
        result = mod.census(people, relationships)
        assert result.hollow_duplicate_pairs_clean == 0, overrides
        assert result.hollow_duplicate_pairs_contaminated == 0, overrides
        assert result.hollow_duplicate_pairs_ambiguous == 0, overrides
        assert result.hollow_duplicate_pairs_refusals == {}, overrides


def test_hollow_duplicate_pairs_reads_a_year_out_of_a_stated_date():
    """A stated date still yields its year through the shared ``_YEAR_RE``, so
    a full date on one side and a bare year on the other are one group."""
    mod = _load_script()
    people, relationships = _hollow_pair_fixture(twin_birth="1884-03-17")
    result = mod.census(people, relationships)
    assert result.hollow_duplicate_pairs_clean == 1


def test_hollow_duplicate_pairs_uses_the_documented_umlaut_fold():
    """The census widens the engine key by the ``ue`` -> ``u`` fold, so both
    spellings of one family are one group (the fold never decides a count)."""
    mod = _load_script()
    people, relationships = _hollow_pair_fixture(
        keeper_surname="Huegeldorf", twin_surname="Hugeldorf",
    )
    result = mod.census(people, relationships)
    assert result.hollow_duplicate_pairs_clean == 1


def test_hollow_duplicate_pairs_ignores_a_row_without_an_identity():
    """A blank or placeholder name is not an identity: the row never enters a
    group, so the counter reports zero with an empty refusal line."""
    mod = _load_script()
    for overrides in (
        {"given": ""},
        {"given": "?"},
        {"twin_surname": ""},
    ):
        people, relationships = _hollow_pair_fixture(**overrides)
        result = mod.census(people, relationships)
        assert result.hollow_duplicate_pairs_clean == 0, overrides
        assert result.hollow_duplicate_pairs_refusals == {}, overrides


def test_hollow_duplicate_pairs_partitions_the_population_and_prints_fixed_lines():
    """Every pair lands in exactly one bucket: the three counts plus the
    refusals equal the measured pairs, and the refusal line renders sorted."""
    mod = _load_script()
    people, relationships = _hollow_multi_bucket_fixture()
    result = mod.census(people, relationships)
    assert result.hollow_duplicate_pairs_clean == 1
    assert result.hollow_duplicate_pairs_contaminated == 1
    assert result.hollow_duplicate_pairs_ambiguous == 1
    assert result.hollow_duplicate_pairs_refusals == {
        mod.REFUSE_HD_BOTH_SOURCE_LESS: 1,
        mod.REFUSE_STABLE_ID_EQUAL: 1,
        mod.REFUSE_DIRECT_EDGE: 1,
    }
    measured = (
        result.hollow_duplicate_pairs_clean
        + result.hollow_duplicate_pairs_contaminated
        + result.hollow_duplicate_pairs_ambiguous
        + sum(result.hollow_duplicate_pairs_refusals.values())
    )
    assert measured == 6
    output = mod.format_report(result)
    assert _counter(output, "hollow_duplicate_pairs") == (
        "1 clean, 1 contaminated, 1 ambiguous"
    )
    assert _counter(output, "hollow_duplicate_pairs_refusals") == (
        "both_source_less=1 direct_edge=1 stable_id_equal=1"
    )


def test_hollow_duplicate_pairs_report_is_byte_identical_across_two_runs(
    tmp_path, capsys
):
    """Determinism over the new path: the group/refusal iteration order must
    not leak into stdout."""
    mod = _load_script()
    people, relationships = _hollow_multi_bucket_fixture()
    people_path, relationships_path, _ = _write_export(tmp_path, people, relationships)
    argv = ["--people", str(people_path), "--relationships", str(relationships_path)]
    assert mod.main(argv) == 0
    first = capsys.readouterr().out
    assert mod.main(argv) == 0
    second = capsys.readouterr().out
    assert first == second, "the hollow duplicate census is not deterministic"
    assert _counter(first, "hollow_duplicate_pairs") == (
        "1 clean, 1 contaminated, 1 ambiguous"
    )


def test_hollow_duplicate_pairs_default_report_stays_name_free(tmp_path, capsys):
    """INV-05: the counter prints counts only -- no fixture name, given name,
    id, stable id, source url or input path."""
    mod = _load_script()
    people, relationships = _hollow_multi_bucket_fixture()
    people_path, relationships_path, _ = _write_export(tmp_path, people, relationships)
    assert mod.main(
        ["--people", str(people_path), "--relationships", str(relationships_path)]
    ) == 0
    output = capsys.readouterr().out
    for leaked in (
        "Marta", "Anna", "Johann", "Otto", "Ida", "Jakob", "Kessler",
        "doc-a", "doc-b", "stable-",
        "C1", "C2", "D1", "D2", "A1", "A2", "B1", "B2",
        "S1", "S2", "E1", "E2", str(tmp_path),
    ):
        assert leaked not in output, f"INV-05: the report leaked {leaked!r}"
    assert "hollow_duplicate_pairs: 1 clean, 1 contaminated, 1 ambiguous" in output


# ---------------------------------------------------------------------------
# Father/son spouse collision counter (M069/S01). Two same-surname grooms who
# are ancestor and descendant, married within one year, are one marriage
# register event whose groom resolved to the wrong generation. Fixtures are
# SYNTHETIC_POOL names only (INV-05).
# ---------------------------------------------------------------------------


def _father_son_fixture(**overrides):
    """One twice-married subject and two grooms -- the collision's unit shape.

    The defaults make the WOULD-WITHHOLD shape: the subject's two grooms share
    a surname, the older one is the younger one's recorded father, and both
    marriages state the same year. Each keyword override isolates one refusal
    bucket, so a test never has to reason about two shapes at once.
    """
    values = {
        "subject_id": "B1",
        "subject_given": "Marta",
        "subject_surname": "Kessler",
        "subject_sex": "F",
        "father_id": "G1",
        "father_given": "Karl",
        "father_surname": "Brenner",
        "father_year": "1902",
        "son_id": "G2",
        "son_given": "Friedrich",
        "son_surname": "Brenner",
        "son_year": "1902",
        "related": True,
    }
    values.update(overrides)
    people = [
        _person(
            values["subject_id"], values["subject_given"],
            values["subject_surname"], "1879", sex=values["subject_sex"],
        ),
        _person(
            values["father_id"], values["father_given"],
            values["father_surname"], "1856",
        ),
        _person(
            values["son_id"], values["son_given"],
            values["son_surname"], "1878",
        ),
    ]
    relationships = []
    if values["related"]:
        # The older groom is the younger one's father: the two generations of
        # one family the collision needs.
        relationships.append(_edge(values["father_id"], "parent-child", values["son_id"]))
    marriages = [
        {
            "person_a": values["subject_id"],
            "person_b": values["father_id"],
            "marriage_year": values["father_year"],
        },
        {
            "person_a": values["subject_id"],
            "person_b": values["son_id"],
            "marriage_year": values["son_year"],
        },
    ]
    return people, relationships, marriages


def test_father_son_spouse_collision_pins_the_verdict_and_refusal_vocabulary():
    """The slice contract pins the vocabulary an operator and a later after-run
    read: one would-withhold verdict plus four refusals, printed in order."""
    mod = _load_script()
    assert mod.FATHER_SON_VERDICT_WITHHOLD == "would_withhold"
    assert mod._FATHER_SON_PRINTED_REFUSALS == (
        "missing_year",
        "serial_remarriage",
        "not_ancestor_related",
        "different_surname",
    )
    assert mod._MAX_FATHER_SON_YEAR_DELTA == 1


def test_father_son_spouse_collision_counts_one_event_across_two_generations():
    """The positive shape: one subject, two same-surname grooms three days
    apart in one month, the older groom the younger one's father."""
    mod = _load_script()
    people, relationships, marriages = _father_son_fixture()
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.father_son_spouse_collisions == 1
    assert result.father_son_spouse_population == 1
    assert result.father_son_spouse_refusals == {}
    assert result.father_son_spouse_subjects == ("B1",)


def test_father_son_spouse_collision_window_is_exactly_one_year():
    """``abs(year_G - year_G') <= 1`` is the documented window: one calendar
    year apart is still one event, two years apart is a serial remarriage."""
    mod = _load_script()
    people, relationships, marriages = _father_son_fixture(son_year="1903")
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.father_son_spouse_collisions == 1

    people, relationships, marriages = _father_son_fixture(son_year="1904")
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.father_son_spouse_collisions == 0
    assert result.father_son_spouse_population == 1
    assert result.father_son_spouse_refusals == {
        mod.REFUSE_FS_SERIAL_REMARRIAGE: 1,
    }
    assert result.father_son_spouse_subjects == ()


def test_father_son_spouse_collision_refuses_a_missing_marriage_year():
    """A recorded-but-undated marriage cannot positively agree, so the shape
    is there but the date that would decide it is not."""
    mod = _load_script()
    for overrides in ({"son_year": ""}, {"father_year": "not a year"}):
        people, relationships, marriages = _father_son_fixture(**overrides)
        result = mod.census(people, relationships, marriage_records=marriages)
        assert result.father_son_spouse_collisions == 0, overrides
        assert result.father_son_spouse_refusals == {
            mod.REFUSE_FS_MISSING_YEAR: 1,
        }, overrides


def test_father_son_spouse_collision_refuses_a_shared_surname_without_generations():
    """Same surname but no recorded ancestor/descendant relation: two
    brothers-in-law of one family are not a generation collision."""
    mod = _load_script()
    people, relationships, marriages = _father_son_fixture(related=False)
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.father_son_spouse_collisions == 0
    assert result.father_son_spouse_refusals == {
        mod.REFUSE_FS_NOT_ANCESTOR_RELATED: 1,
    }


def test_father_son_spouse_collision_refuses_two_different_family_names():
    """A differing surname rules the collision out whatever the dates say."""
    mod = _load_script()
    people, relationships, marriages = _father_son_fixture(son_surname="Vogt")
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.father_son_spouse_collisions == 0
    assert result.father_son_spouse_refusals == {
        mod.REFUSE_FS_DIFFERENT_SURNAME: 1,
    }


def test_father_son_spouse_collision_needs_the_review_index_marriages():
    """The CSV export carries no marriage columns: without the index's
    marriages block there is no population and no refusal to explain."""
    mod = _load_script()
    people, relationships, marriages = _father_son_fixture()
    result = mod.census(people, relationships)
    assert result.father_son_spouse_population == 0
    assert result.father_son_spouse_collisions == 0
    assert result.father_son_spouse_refusals == {}
    assert result.father_son_spouse_subjects == ()


def test_father_son_spouse_collision_survives_a_parent_child_cycle():
    """A malformed corpus can hold a two-way parent-child pair; the ancestor
    walk must terminate and still see each node as the other's ancestor."""
    mod = _load_script()
    people, relationships, marriages = _father_son_fixture()
    relationships.append(_edge("G2", "parent-child", "G1"))
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.father_son_spouse_collisions == 1
    assert result.father_son_spouse_population == 1


def test_father_son_spouse_collision_fold_only_widens_the_comparison():
    """The documented ``ue`` -> ``u`` fold lets both umlaut spellings name one
    family; the ancestor gate and the year window still decide the count."""
    mod = _load_script()
    people, relationships, marriages = _father_son_fixture(
        father_surname="Huegeldorf", son_surname="Hugeldorf",
    )
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.father_son_spouse_collisions == 1


def test_father_son_spouse_collision_partitions_the_population_and_reconciles():
    """Five twice-married subjects, one per bucket: would-withhold plus the
    four refusal counts equal the population, and the report prints the
    plan's count line plus one fixed refusal line."""
    mod = _load_script()
    people = [
        _person("B1", "Marta", "Kessler", "1879", sex="F"),
        _person("G1", "Karl", "Brenner", "1856"),
        _person("G2", "Friedrich", "Brenner", "1878"),
        _person("B2", "Anna", "Kessler", "1870", sex="F"),
        _person("H1", "Wilhelm", "Vogt", "1840"),
        _person("H2", "Otto", "Vogt", "1872"),
        _person("B3", "Ida", "Kessler", "1880", sex="F"),
        _person("I1", "Jakob", "Keller", "1850"),
        _person("I2", "Emil", "Keller", "1882"),
        _person("B4", "Emma", "Kessler", "1875", sex="F"),
        _person("J1", "August", "Keller", "1848"),
        _person("J2", "Farndbrook", "Keller", "1870"),
        _person("B5", "Klara", "Kessler", "1878", sex="F"),
        _person("K1", "Paul", "Sterbdamm", "1852"),
        _person("K2", "Rudolf", "Meyer", "1880"),
    ]
    relationships = [
        _edge("G1", "parent-child", "G2"),
        _edge("H1", "parent-child", "H2"),
        _edge("I1", "parent-child", "I2"),
        # No edge joins the J pair: same surname, no recorded generations.
    ]
    marriages = [
        # would_withhold: same surname, father/son, one event
        {"person_a": "B1", "person_b": "G1", "marriage_year": "1902"},
        {"person_a": "B1", "person_b": "G2", "marriage_year": "1902"},
        # serial_remarriage: same family, years apart
        {"person_a": "B2", "person_b": "H1", "marriage_year": "1880"},
        {"person_a": "B2", "person_b": "H2", "marriage_year": "1886"},
        # missing_year: the deciding date is absent
        {"person_a": "B3", "person_b": "I1", "marriage_year": "1888"},
        {"person_a": "B3", "person_b": "I2", "marriage_year": ""},
        # not_ancestor_related: same surname, no recorded generations
        {"person_a": "B4", "person_b": "J1", "marriage_year": "1900"},
        {"person_a": "B4", "person_b": "J2", "marriage_year": "1900"},
        # different_surname: nothing to compare
        {"person_a": "B5", "person_b": "K1", "marriage_year": "1900"},
        {"person_a": "B5", "person_b": "K2", "marriage_year": "1901"},
    ]
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.father_son_spouse_collisions == 1
    assert result.father_son_spouse_population == 5
    assert result.father_son_spouse_refusals == {
        mod.REFUSE_FS_MISSING_YEAR: 1,
        mod.REFUSE_FS_SERIAL_REMARRIAGE: 1,
        mod.REFUSE_FS_NOT_ANCESTOR_RELATED: 1,
        mod.REFUSE_FS_DIFFERENT_SURNAME: 1,
    }
    measured = result.father_son_spouse_collisions + sum(
        result.father_son_spouse_refusals.values()
    )
    assert measured == result.father_son_spouse_population
    output = mod.format_report(result)
    assert "father_son_spouse_collisions 1 of 5 brides" in output
    assert "father_son_spouse_refusals: missing_year=1 serial_remarriage=1 " \
        "not_ancestor_related=1 different_surname=1" in output


def test_father_son_spouse_collision_counts_each_subject_once():
    """One subject with three grooms is ONE twice-married person, not one
    count per pair; the population counts people, never pairs."""
    mod = _load_script()
    people, relationships, marriages = _father_son_fixture()
    people.append(_person("G3", "Ludwig", "Brenner", "1880"))
    marriages.append(
        {"person_a": "B1", "person_b": "G3", "marriage_year": "1902"}
    )
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.father_son_spouse_population == 1
    assert result.father_son_spouse_collisions == 1
    assert result.father_son_spouse_subjects == ("B1",)


def test_father_son_spouse_collision_report_is_name_free(tmp_path, capsys):
    """INV-05: the default report prints counts only -- no fixture name, id,
    stable id, marriage date text or input path -- and the CLI reads the
    review index beside the export without an explicit --review-index."""
    mod = _load_script()
    people, relationships, marriages = _father_son_fixture()
    people_path, relationships_path, _ = _write_export(tmp_path, people, relationships)
    _write_childlist_review_index(
        tmp_path, {}, marriages, [row["id"] for row in people]
    )
    assert mod.main(
        ["--people", str(people_path), "--relationships", str(relationships_path)]
    ) == 0
    output = capsys.readouterr().out
    for leaked in (
        "Marta", "Karl", "Friedrich", "Kessler", "Brenner", "stable-",
        "G1", "G2", "B1", "1902", str(tmp_path),
    ):
        assert leaked not in output, f"INV-05: the report leaked {leaked!r}"
    assert "father_son_spouse_collisions 1 of 1 brides" in output


def _father_son_bucket_export(directory: Path) -> Path:
    """One export carrying all five father/son buckets at once.

    Five twice-married subjects, one per bucket, written as real CSV rows plus
    the review index's ``marriages`` block -- the same shape the live census
    reads. Each subject's grooms differ only in the one signal that decides its
    bucket, so a mis-ordered precedence rule moves a subject between buckets
    instead of silently keeping the totals: the would-withhold plus the four
    refusals must still equal the population of five.
    """
    people = [
        # would_withhold: same-surname grooms, father and son, one event.
        _person("S1", "Marta", "Kessler", "1879", sex="F"),
        _person("F1", "Karl", "Brenner", "1856"),
        _person("F2", "Friedrich", "Brenner", "1878"),
        # serial_remarriage: same family, years apart.
        _person("S2", "Anna", "Kessler", "1870", sex="F"),
        _person("V1", "Wilhelm", "Vogt", "1840"),
        _person("V2", "Otto", "Vogt", "1872"),
        # missing_year: the shape is there, the deciding date is not.
        _person("S3", "Ida", "Kessler", "1880", sex="F"),
        _person("K1", "Jakob", "Keller", "1850"),
        _person("K2", "Emil", "Keller", "1882"),
        # not_ancestor_related: same surname, no recorded generations.
        _person("S4", "Emma", "Kessler", "1875", sex="F"),
        _person("L1", "August", "Keller", "1848"),
        _person("L2", "Farndbrook", "Keller", "1870"),
        # different_surname: nothing to compare at all.
        _person("S5", "Klara", "Kessler", "1878", sex="F"),
        _person("M1", "Paul", "Sterbdamm", "1852"),
        _person("M2", "Rudolf", "Meyer", "1880"),
    ]
    relationships = [
        _edge("F1", "parent-child", "F2"),
        _edge("V1", "parent-child", "V2"),
        _edge("K1", "parent-child", "K2"),
        # No edge joins the L pair: same surname, no recorded generations.
    ]
    marriages = [
        {"person_a": "S1", "person_b": "F1", "marriage_year": "1902"},
        {"person_a": "S1", "person_b": "F2", "marriage_year": "1902"},
        {"person_a": "S2", "person_b": "V1", "marriage_year": "1880"},
        {"person_a": "S2", "person_b": "V2", "marriage_year": "1886"},
        {"person_a": "S3", "person_b": "K1", "marriage_year": "1888"},
        {"person_a": "S3", "person_b": "K2", "marriage_year": ""},
        {"person_a": "S4", "person_b": "L1", "marriage_year": "1900"},
        {"person_a": "S4", "person_b": "L2", "marriage_year": "1900"},
        {"person_a": "S5", "person_b": "M1", "marriage_year": "1900"},
        {"person_a": "S5", "person_b": "M2", "marriage_year": "1901"},
    ]
    people_path, _, _ = _write_export(directory, people, relationships)
    _write_childlist_review_index(
        directory, {}, marriages, [row["id"] for row in people]
    )
    return people_path


def _father_son_band(output: str) -> tuple[int, int]:
    """(would-withhold, population) from the plan's colon-less count line."""
    match = re.search(
        r"^father_son_spouse_collisions (\d+) of (\d+) brides$",
        output,
        re.MULTILINE,
    )
    assert match is not None, (
        f"report has no father_son_spouse_collisions band; output was:\n{output}"
    )
    return int(match.group(1)), int(match.group(2))


def _father_son_refusals(output: str) -> dict[str, int]:
    """The printed refusal buckets, in printed order, as a mapping."""
    buckets = {}
    for token in _counter(output, "father_son_spouse_refusals").split():
        name, _, value = token.partition("=")
        buckets[name] = int(value)
    return buckets


def test_father_son_spouse_collision_export_fixture_classifies_every_bucket(
    tmp_path, capsys
):
    """The five shapes read from a real export (CSV rows + index marriages).

    T01 pinned the predicate in-process; this pins it on the surface an
    operator actually runs, so a wiring defect between the index read and the
    report line cannot pass as a working census."""
    mod = _load_script()
    people_path = _father_son_bucket_export(tmp_path)
    assert mod.main([
        "--people", str(people_path),
        "--relationships", str(tmp_path / "fixture_relationships.csv"),
    ]) == 0
    output = capsys.readouterr().out

    assert _father_son_band(output) == (1, 5)
    assert _father_son_refusals(output) == {
        "missing_year": 1,
        "serial_remarriage": 1,
        "not_ancestor_related": 1,
        "different_surname": 1,
    }, output
    assert "father_son_spouse_refusals: missing_year=1 serial_remarriage=1 " \
        "not_ancestor_related=1 different_surname=1" in output


def test_father_son_spouse_collision_export_fixture_reconciles(tmp_path, capsys):
    """would-withhold plus every printed refusal equals the printed population.

    Read back off the report text, not the dataclass: the reconcile an operator
    checks is the one the numbers on screen support. The second run must be
    byte-identical, so the memoised ancestor walk and the index read cannot
    leak iteration order into the counts."""
    mod = _load_script()
    people_path = _father_son_bucket_export(tmp_path)
    argv = [
        "--people", str(people_path),
        "--relationships", str(tmp_path / "fixture_relationships.csv"),
    ]
    assert mod.main(argv) == 0
    first = capsys.readouterr().out

    withheld, population = _father_son_band(first)
    refusals = _father_son_refusals(first)
    assert withheld + sum(refusals.values()) == population, first
    assert population == 5, first

    assert mod.main(argv) == 0
    assert capsys.readouterr().out == first, (
        "the father/son census is not deterministic across two runs"
    )


def test_father_son_spouse_collision_after_the_withheld_union_reports_zero(
    tmp_path, capsys
):
    """The post-guard export shape: zero, with the population moved by exactly
    the withheld subject.

    The S02 guard withholds the union whose two same-surname grooms are
    ancestor and descendant, so the bride keeps only the standing son's
    marriage. Reproduce that on the canonical five-bucket export by dropping
    the father/bride row from the review index: the would-withhold bucket
    empties, the other four refusals are untouched, and the twice-married
    population drops from 5 to 4 because the withheld subject now has one
    recorded partner. This is the fixture battery's after-count -- the
    corpus-bound after-number stays the operator's cache-only replay."""
    import json

    mod = _load_script()
    people_path = _father_son_bucket_export(tmp_path)
    index_path = tmp_path / "fixture_review.json"
    payload = json.loads(index_path.read_text(encoding="utf-8"))
    before = [
        marriage
        for marriage in payload["marriages"]
        if marriage["person_a"] == "S1" and marriage["person_b"] == "F1"
    ]
    assert len(before) == 1, "the fixture must start with the colliding union"
    payload["marriages"] = [
        marriage
        for marriage in payload["marriages"]
        if not (
            marriage["person_a"] == "S1" and marriage["person_b"] == "F1"
        )
    ]
    assert len(payload["marriages"]) == 9, (
        "exactly the one colliding union must be removed"
    )
    index_path.write_text(json.dumps(payload), encoding="utf-8")

    assert mod.main([
        "--people", str(people_path),
        "--relationships", str(tmp_path / "fixture_relationships.csv"),
    ]) == 0
    output = capsys.readouterr().out

    assert _father_son_band(output) == (0, 4), output
    assert _father_son_refusals(output) == {
        "missing_year": 1,
        "serial_remarriage": 1,
        "not_ancestor_related": 1,
        "different_surname": 1,
    }, output
    withheld, population = _father_son_band(output)
    assert withheld + sum(_father_son_refusals(output).values()) == population


# ---------------------------------------------------------------------------
# Death-fact attribution counter (M069/S01). A death fact whose own evidence
# row states a birth date contradicting the carrying node's birth is the
# P2277/P2332 shape: the death of one same-named person landed on another
# after a name-only split. Fixtures are SYNTHETIC_POOL names only (INV-05).
# ---------------------------------------------------------------------------

_DEATH_ROW_WITH_BIRTH = (
    "                           Eduard            21 Feb 1910 Paris"
    "                 d. 18 Oct 1918 in Paris"
)


def _death_fact_fixture(*, node_birth="1892", death_text=_DEATH_ROW_WITH_BIRTH):
    """One node whose two death facts cite a family-sheet row that states a
    birth year (1910) different from the node's own (1892)."""
    people = [
        _person(
            "D1", "Marta", "Kessler", node_birth,
            death_year="1918", death_place="Paris",
        ),
    ]
    fact_evidence = {
        ("D1", "death_year"): death_text,
        ("D1", "death_place"): death_text,
    }
    return people, fact_evidence


def test_evidence_birth_year_reads_the_birth_not_the_death_date():
    """The row's birth year is the first year not attached to a death marker,
    whether the death date comes after the birth (family-sheet order) or the
    row states the death first."""
    mod = _load_script()
    assert mod._evidence_birth_year(_DEATH_ROW_WITH_BIRTH) == 1910
    assert mod._evidence_birth_year("died 18 Oct 1918, born 21 Feb 1910") == 1910
    assert mod._evidence_birth_year("d. 18 Oct 1918 in Paris") is None
    assert mod._evidence_birth_year("") is None


def test_death_fact_birth_mismatch_counts_the_p2277_shape_once():
    """The positive shape: one contaminated evidence row feeds both
    ``death_year`` and ``death_place``, and the person counts once."""
    mod = _load_script()
    people, evidence = _death_fact_fixture()
    result = mod.census(people, [], fact_evidence=evidence)
    assert result.death_fact_birth_mismatch == 1
    assert result.death_fact_birth_mismatch_refusals == {}
    assert result.death_fact_birth_mismatch_entries == (
        ("D1", "death_place"),
        ("D1", "death_year"),
    )


def test_death_fact_birth_mismatch_refuses_an_agreeing_birth():
    """A row whose stated birth year equals the carrying node's is not a
    mismatch: the fact is properly attributed."""
    mod = _load_script()
    people, evidence = _death_fact_fixture(
        death_text="father:    Kessler        Marta             7 Jan 1892 Friedenstal",
    )
    result = mod.census(people, [], fact_evidence=evidence)
    assert result.death_fact_birth_mismatch == 0
    assert result.death_fact_birth_mismatch_refusals == {
        mod.REFUSE_DF_BIRTH_AGREES: 1,
    }
    assert result.death_fact_birth_mismatch_entries == ()


def test_death_fact_birth_mismatch_refuses_a_row_with_no_birth_date():
    """A death-only row states no birth date, so the death year must not be
    misread as one."""
    mod = _load_script()
    people, evidence = _death_fact_fixture(
        death_text="                           Eduard            d. 18 Oct 1918 in Paris",
    )
    result = mod.census(people, [], fact_evidence=evidence)
    assert result.death_fact_birth_mismatch == 0
    assert result.death_fact_birth_mismatch_refusals == {
        mod.REFUSE_DF_NO_BIRTH_DATE: 1,
    }


def test_death_fact_birth_mismatch_refuses_a_carrier_with_no_birth():
    """An evidence birth year cannot contradict a node that states none."""
    mod = _load_script()
    people, evidence = _death_fact_fixture(node_birth="")
    result = mod.census(people, [], fact_evidence=evidence)
    assert result.death_fact_birth_mismatch == 0
    assert result.death_fact_birth_mismatch_refusals == {
        mod.REFUSE_DF_NO_NODE_BIRTH: 1,
    }


def test_death_fact_birth_mismatch_refuses_an_empty_evidence_row():
    """A death fact citing nothing has no row to disagree with."""
    mod = _load_script()
    people, evidence = _death_fact_fixture(death_text="   ")
    result = mod.census(people, [], fact_evidence=evidence)
    assert result.death_fact_birth_mismatch == 0
    assert result.death_fact_birth_mismatch_refusals == {
        mod.REFUSE_DF_NO_EVIDENCE: 1,
    }


def test_death_fact_birth_mismatch_ignores_non_death_facts():
    """The population is death facts only: a conflicting birth_year row is
    the borrowed-facts counter's surface, not this one."""
    mod = _load_script()
    people, _ = _death_fact_fixture()
    result = mod.census(
        people, [], fact_evidence={("D1", "birth_year"): _DEATH_ROW_WITH_BIRTH},
    )
    assert result.death_fact_birth_mismatch == 0
    assert result.death_fact_birth_mismatch_refusals == {}
    assert result.death_fact_birth_mismatch_entries == ()


def test_death_fact_birth_mismatch_reports_zero_without_an_index():
    """The CSV export states the death value but not the row that produced
    it, so without a review index there is no population and no refusal."""
    mod = _load_script()
    people, _ = _death_fact_fixture()
    result = mod.census(people, [])
    assert result.death_fact_birth_mismatch == 0
    assert result.death_fact_birth_mismatch_refusals == {}
    assert result.death_fact_birth_mismatch_entries == ()


def test_death_fact_birth_mismatch_partitions_the_population_and_reconciles():
    """Five nodes, one per bucket: the mismatch count plus the four refusals
    equals the population, and the report prints a sorted refusal line."""
    mod = _load_script()
    people = [
        _person("D1", "Marta", "Kessler", "1892", death_year="1918"),
        _person("D2", "Anna", "Vogt", "1892", death_year="1918"),
        _person("D3", "Ida", "Keller", "", death_year="1918"),
        _person("D4", "Emma", "Sterbdamm", "1892", death_year="1918"),
        _person("D5", "Klara", "Meyer", "1892", death_year="1918"),
    ]
    evidence = {
        ("D1", "death_year"): _DEATH_ROW_WITH_BIRTH,
        ("D2", "death_year"): (
            "father:    Vogt        Anna             7 Jan 1892 Friedenstal"
        ),
        ("D3", "death_year"): _DEATH_ROW_WITH_BIRTH,
        ("D4", "death_year"): (
            "                           Anna            d. 18 Oct 1918 in Paris"
        ),
        ("D5", "death_year"): "",
    }
    result = mod.census(people, [], fact_evidence=evidence)
    assert result.death_fact_birth_mismatch == 1
    assert result.death_fact_birth_mismatch_refusals == {
        mod.REFUSE_DF_BIRTH_AGREES: 1,
        mod.REFUSE_DF_NO_NODE_BIRTH: 1,
        mod.REFUSE_DF_NO_BIRTH_DATE: 1,
        mod.REFUSE_DF_NO_EVIDENCE: 1,
    }
    measured = result.death_fact_birth_mismatch + sum(
        result.death_fact_birth_mismatch_refusals.values()
    )
    assert measured == 5
    output = mod.format_report(result)
    assert "death_fact_birth_mismatch: 1" in output
    assert _counter(output, "death_fact_birth_mismatch_refusals") == (
        "birth_agrees=1 missing_node_birth=1 no_birth_date=1 no_evidence=1"
    )


def test_death_fact_birth_mismatch_report_is_name_free(tmp_path, capsys):
    """INV-05: counts only -- no fixture name, id, evidence text or path."""
    mod = _load_script()
    people, evidence = _death_fact_fixture()
    people_path, relationships_path, _ = _write_export(tmp_path, people, [])
    _write_childlist_review_index(
        tmp_path, evidence, [], [row["id"] for row in people],
    )
    assert mod.main([
        "--people", str(people_path),
        "--relationships", str(relationships_path),
    ]) == 0
    output = capsys.readouterr().out
    for leaked in (
        "Marta", "Kessler", "Eduard", "Paris", "D1", "21 Feb 1910",
        "d. 18 Oct 1918", str(tmp_path),
    ):
        assert leaked not in output, f"INV-05: the report leaked {leaked!r}"
    assert "death_fact_birth_mismatch: 1" in output


def test_death_fact_birth_mismatch_cli_is_byte_identical_across_two_runs(
    tmp_path, capsys
):
    """Determinism over the new path: the evidence-row grouping and the
    refusal map must not leak iteration order into stdout."""
    mod = _load_script()
    people, evidence = _death_fact_fixture()
    people_path, relationships_path, _ = _write_export(tmp_path, people, [])
    _write_childlist_review_index(
        tmp_path, evidence, [], [row["id"] for row in people],
    )
    argv = [
        "--people", str(people_path),
        "--relationships", str(relationships_path),
    ]
    assert mod.main(argv) == 0
    first = capsys.readouterr().out
    assert mod.main(argv) == 0
    assert capsys.readouterr().out == first, (
        "the death-fact attribution census is not deterministic"
    )
    assert _counter(first, "death_fact_birth_mismatch") == "1"


# ---------------------------------------------------------------------------
# The recorded baseline in docs/open_tasks.md section 65 (M064/S01/T02)
# ---------------------------------------------------------------------------

_OPEN_TASKS_PATH = (
    Path(__file__).resolve().parent.parent / "docs" / "open_tasks.md"
)
_SCANNER_PATH = (
    Path(__file__).resolve().parent.parent / "scripts" / "scan_personal_data.py"
)
_HOLLOW_SECTION_HEADING = "## 65. M064/S01 hollow same-name duplicate census"


def _open_tasks_section(heading: str) -> str:
    """Slice one ``## N.`` record out of docs/open_tasks.md by heading level.

    Slicing by level (rather than "everything after the heading") keeps a
    later section from masking a truncated record; raising here is the
    intended failure when the record is renamed or deleted.
    """
    lines = _OPEN_TASKS_PATH.read_text(encoding="utf-8").splitlines()
    start = next(
        (i for i, line in enumerate(lines) if line.startswith(heading)),
        None,
    )
    assert start is not None, (
        f"docs/open_tasks.md no longer has a {heading!r} record"
    )
    level = len(lines[start]) - len(lines[start].lstrip("#"))
    end = len(lines)
    for i in range(start + 1, len(lines)):
        match = re.match(r"^(#{1,6})\s", lines[i])
        if match and len(match.group(1)) <= level:
            end = i
            break
    section = "\n".join(lines[start:end]).strip()
    assert len(section.splitlines()) > 20, (
        "the counter-16 baseline record was truncated"
    )
    return section


def _load_docs_scanner():
    """Load the INV-05 scanner exactly as tests/test_invariants.py does."""
    spec = importlib.util.spec_from_file_location(
        "_m064_docs_scan_personal_data", _SCANNER_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_open_tasks_records_the_counter_16_baseline_and_reproduction():
    """The before-counts live somewhere durable: the count line, the fixed
    refusal line and the reproduction command must all survive edits."""
    section = _open_tasks_section(_HOLLOW_SECTION_HEADING)
    assert re.search(
        r"`?hollow_duplicate_pairs`?\s*\|\s*`?\d+ clean, \d+ contaminated, "
        r"\d+ ambiguous",
        section,
    ), "the recorded baseline dropped the clean/contaminated/ambiguous split"
    assert re.search(r"`?both_source_less=\d+", section), (
        "the recorded refusals must keep the source-less twin bucket"
    )
    assert "python3 scripts/report_identity_defects.py --export-dir odessa_results" in section, (
        "the reproduction command must stay verbatim so the after-count runs it"
    )
    assert "ODESSA_CENSUS_EXPORT_NOTE=suppress" in section, (
        "the deterministic double-run recipe must stay recorded"
    )
    lowered = section.lower()
    for phrase in ("before-count", "after-count"):
        assert phrase in lowered, (
            f"the record must keep the {phrase} discipline explicit"
        )


def test_open_tasks_counter_16_record_is_structurally_name_free():
    """INV-05: counts, fixed-sorted reasons and a gitignored directory name
    only -- no person name, P-id, export filename, url or absolute path."""
    section = _open_tasks_section(_HOLLOW_SECTION_HEADING)
    for marker in ("http://", "https://", "www.", "@", "/home/", "document_text"):
        assert marker not in section, (
            f"the counter-16 record must not carry {marker!r} (INV-05)"
        )
    assert not re.search(r"\bP\d{2,}\b", section), (
        "the counter-16 record must not render a person id"
    )
    scanner = _load_docs_scanner()
    row_names = scanner.extract_row_names(section)
    assert row_names == [], (
        "the counter-16 record contains a name-shaped row; keep only counts "
        f"and refusal reasons. Found: {[str(o) for o in row_names]}"
    )


def test_open_tasks_counter_16_record_passes_the_operator_watchlist_when_present():
    """The operator machine holds the uncommitted INV-05 watchlist; a fresh
    clone does not, so the structural checks above are the always-on half."""
    scanner = _load_docs_scanner()
    watchlist = scanner.load_watchlist()
    if watchlist is None or watchlist.is_empty:
        pytest.skip("no operator INV-05 watchlist present; structural half only")
    hits = scanner.scan_text(
        _open_tasks_section(_HOLLOW_SECTION_HEADING),
        watchlist,
        source="docs/open_tasks.md",
    )
    assert hits == [], (
        "the counter-16 record hits the INV-05 watchlist "
        f"({len(hits)} hit(s)); keep it name-free"
    )


# ---------------------------------------------------------------------------
# Register parent-pair scatter counter (M091/S01). Two same-content-id child
# nodes where one carries only the register father edge and the other only the
# register mother edge, both edges from the same document: the record's couple
# distributed across two identities. Fixtures are SYNTHETIC_POOL names only
# (INV-05); urls are synthetic strings.
# ---------------------------------------------------------------------------

_SCATTER_FATHER_NAME = "Jakob Kessler"
_SCATTER_MOTHER_NAME = "Anna Vogt"


def _scatter_fixture(**overrides):
    """Two same-identity child nodes plus the register couple.

    Defaults make the COUNTED shape: child ``S1`` states only the father cell,
    child ``S2`` only the mother cell, both share one content stable id, and
    their parent-child edges carry one document url. Each keyword override
    isolates one refusal or one boundary.
    """
    values = {
        "stable_left": "stable-sid-1",
        "stable_right": "stable-sid-1",
        "left_father": _SCATTER_FATHER_NAME,
        "left_mother": "",
        "right_father": "",
        "right_mother": _SCATTER_MOTHER_NAME,
        "left_url": "https://example.test/register-1",
        "right_url": "https://example.test/register-1",
        "left_parent_edges": 1,
        "right_parent_edges": 1,
        "direct_edge": None,
    }
    values.update(overrides)
    left = _person("S1", "Marta", "Kessler", "1884")
    left.update(
        stable_id=values["stable_left"],
        father=values["left_father"],
        mother=values["left_mother"],
    )
    right = _person("S2", "Marta", "Kessler", "1884")
    right.update(
        stable_id=values["stable_right"],
        father=values["right_father"],
        mother=values["right_mother"],
    )
    people = [
        left,
        right,
        _person("F1", "Jakob", "Kessler", "1855", sex="M"),
        _person("M1", "Anna", "Vogt", "1858", sex="F"),
        # A second sheet-side father: the vision's mixed parent set, where the
        # father-side node can carry more than one edge from other documents.
        _person("F2", "Wilhelm", "Keller", "1852", sex="M"),
    ]
    relationships: list[dict[str, str]] = []
    for index in range(values["left_parent_edges"]):
        parent = "F1" if index == 0 else "F2"
        relationships.append(
            _edge(parent, "parent-child", "S1", document_url=values["left_url"])
        )
    for _index in range(values["right_parent_edges"]):
        relationships.append(
            _edge("M1", "parent-child", "S2", document_url=values["right_url"])
        )
    if values["direct_edge"]:
        relationships.append(_edge("S1", values["direct_edge"], "S2"))
    return people, relationships


def test_parent_pair_scatter_counts_a_split_register_couple():
    """The positive shape: complementary single-parent cells, no direct edge,
    one shared document url."""
    mod = _load_script()
    people, relationships = _scatter_fixture()
    result = mod.census(people, relationships)
    assert result.parent_pair_scatter_pairs == 1
    assert result.parent_pair_scatter_population == 1
    assert result.parent_pair_scatter_refusals == {}
    expected_digest = __import__("hashlib").sha1(
        b"stable-sid-1"
    ).hexdigest()[: mod._SCATTER_DIGEST_CHARS]
    assert result.parent_pair_scatter_digests == (expected_digest,)


def test_parent_pair_scatter_counts_a_father_side_with_two_edges():
    """A mixed parent set (register father plus sheet father) still counts when
    the mother-side edge comes from the same document as ONE father edge."""
    mod = _load_script()
    people, relationships = _scatter_fixture(left_parent_edges=2)
    result = mod.census(people, relationships)
    assert result.parent_pair_scatter_pairs == 1
    assert result.parent_pair_scatter_refusals == {}


def test_parent_pair_scatter_refuses_an_export_without_content_ids():
    """No stable_id column means the shared-identity population cannot be
    established; the pair is refused, not silently ignored."""
    mod = _load_script()
    people, relationships = _scatter_fixture(stable_left="", stable_right="")
    result = mod.census(people, relationships)
    assert result.parent_pair_scatter_pairs == 0
    assert result.parent_pair_scatter_population == 1
    assert result.parent_pair_scatter_refusals == {
        mod.REFUSE_PPS_STABLE_ID_EMPTY: 1,
    }


def test_parent_pair_scatter_refuses_an_already_joined_pair():
    """A direct edge between the two ids means the split is not an export
    shape this counter measures (the counter-7/16 refusal)."""
    mod = _load_script()
    people, relationships = _scatter_fixture(direct_edge="sibling")
    result = mod.census(people, relationships)
    assert result.parent_pair_scatter_pairs == 0
    assert result.parent_pair_scatter_refusals == {mod.REFUSE_DIRECT_EDGE: 1}


def test_parent_pair_scatter_refuses_edges_from_different_documents():
    """Complementary cells whose edges cite different records are not one
    register row's couple."""
    mod = _load_script()
    people, relationships = _scatter_fixture(
        left_url="https://example.test/register-1",
        right_url="https://example.test/register-2",
    )
    result = mod.census(people, relationships)
    assert result.parent_pair_scatter_pairs == 0
    assert result.parent_pair_scatter_refusals == {
        mod.REFUSE_PPS_DIFFERENT_DOCUMENT: 1,
    }


def test_parent_pair_scatter_refuses_blank_document_urls():
    """Two blank urls are not shared evidence: an unknown document cannot
    prove the pair is one record."""
    mod = _load_script()
    people, relationships = _scatter_fixture(left_url="", right_url="")
    result = mod.census(people, relationships)
    assert result.parent_pair_scatter_pairs == 0
    assert result.parent_pair_scatter_refusals == {
        mod.REFUSE_PPS_NON_COMPLEMENTARY: 1,
    }


def test_parent_pair_scatter_refuses_both_couples_on_each_node():
    """When each node states both parents, the couple is on the nodes rather
    than distributed across them."""
    mod = _load_script()
    people, relationships = _scatter_fixture(
        left_mother=_SCATTER_MOTHER_NAME,
        right_father=_SCATTER_FATHER_NAME,
    )
    result = mod.census(people, relationships)
    assert result.parent_pair_scatter_pairs == 0
    assert result.parent_pair_scatter_refusals == {
        mod.REFUSE_PPS_BOTH_PARENTS_ONE_NODE: 1,
    }


def test_parent_pair_scatter_refuses_non_complementary_cells():
    """Two father-only nodes (or two mother-only nodes) are not a split couple."""
    mod = _load_script()
    people, relationships = _scatter_fixture(right_mother="", right_father=_SCATTER_FATHER_NAME)
    result = mod.census(people, relationships)
    assert result.parent_pair_scatter_pairs == 0
    assert result.parent_pair_scatter_refusals == {
        mod.REFUSE_PPS_NON_COMPLEMENTARY: 1,
    }


def test_parent_pair_scatter_refuses_a_stated_cell_with_no_edge():
    """A stated parent cell with no parent-child edge is not the evidenced
    complementary shape, so it is non-complementary rather than a document
    mismatch."""
    mod = _load_script()
    people, relationships = _scatter_fixture(left_parent_edges=0)
    result = mod.census(people, relationships)
    assert result.parent_pair_scatter_pairs == 0
    assert result.parent_pair_scatter_refusals == {
        mod.REFUSE_PPS_NON_COMPLEMENTARY: 1,
    }


def test_parent_pair_scatter_population_requires_a_parent_cell():
    """A same-identity pair with no parent cells has no couple to distribute
    and is outside this counter's population."""
    mod = _load_script()
    people = [
        _person("N1", "Marta", "Kessler", "1884", stable_id="stable-n"),
        _person("N2", "Marta", "Kessler", "1884", stable_id="stable-n"),
    ]
    result = mod.census(people, [])
    assert result.parent_pair_scatter_pairs == 0
    assert result.parent_pair_scatter_population == 0
    assert result.parent_pair_scatter_refusals == {}


def test_parent_pair_scatter_buckets_partition_the_population_and_reconcile():
    """Six pairs, one per bucket: the counted pair plus the five refusals
    equals the printed population, and the report prints the fixed lines."""
    mod = _load_script()
    people: list[dict[str, str]] = []
    relationships: list[dict[str, str]] = []

    def add_pair(
        suffix, stable, left_cells, right_cells, left_url, right_url, direct=None
    ):
        left = _person(f"L{suffix}", "Marta", "Kessler", "1884")
        left.update(stable_id=stable, father=left_cells[0], mother=left_cells[1])
        right = _person(f"R{suffix}", "Marta", "Kessler", "1884")
        right.update(stable_id=stable, father=right_cells[0], mother=right_cells[1])
        people.extend([left, right])
        if left_url is not None:
            relationships.append(
                _edge(f"PF{suffix}", "parent-child", left["id"], document_url=left_url)
            )
            people.append(_person(f"PF{suffix}", "Jakob", "Kessler", "1855"))
        if right_url is not None:
            relationships.append(
                _edge(f"PM{suffix}", "parent-child", right["id"], document_url=right_url)
            )
            people.append(_person(f"PM{suffix}", "Anna", "Vogt", "1858"))
        if direct:
            relationships.append(_edge(left["id"], direct, right["id"]))

    # counted
    add_pair("C", "stable-c", (_SCATTER_FATHER_NAME, ""), ("", _SCATTER_MOTHER_NAME), "d1", "d1")
    # stable_id_empty
    add_pair("E", "", (_SCATTER_FATHER_NAME, ""), ("", _SCATTER_MOTHER_NAME), "d1", "d1")
    # direct_edge
    add_pair("D", "stable-d", (_SCATTER_FATHER_NAME, ""), ("", _SCATTER_MOTHER_NAME), "d1", "d1", "sibling")
    # both_parents_one_node
    add_pair(
        "B", "stable-b",
        (_SCATTER_FATHER_NAME, _SCATTER_MOTHER_NAME),
        (_SCATTER_FATHER_NAME, _SCATTER_MOTHER_NAME), "d1", "d1",
    )
    # different_document
    add_pair("X", "stable-x", (_SCATTER_FATHER_NAME, ""), ("", _SCATTER_MOTHER_NAME), "d1", "d2")
    # non_complementary
    add_pair("N", "stable-n", (_SCATTER_FATHER_NAME, ""), (_SCATTER_FATHER_NAME, ""), "d1", "d1")

    result = mod.census(people, relationships)
    assert result.parent_pair_scatter_pairs == 1
    refusals = result.parent_pair_scatter_refusals
    assert refusals == {
        mod.REFUSE_PPS_STABLE_ID_EMPTY: 1,
        mod.REFUSE_DIRECT_EDGE: 1,
        mod.REFUSE_PPS_BOTH_PARENTS_ONE_NODE: 1,
        mod.REFUSE_PPS_DIFFERENT_DOCUMENT: 1,
        mod.REFUSE_PPS_NON_COMPLEMENTARY: 1,
    }
    measured = result.parent_pair_scatter_pairs + sum(refusals.values())
    assert measured == result.parent_pair_scatter_population == 6

    output = mod.format_report(result)
    assert "parent_pair_scatter_pairs 1 of 6 pairs" in output
    assert _counter(output, "parent_pair_scatter_refusals") == (
        "stable_id_empty=1 direct_edge=1 both_parents_one_node=1 "
        "non_complementary=1 different_document=1"
    )
    digests = _counter(output, "parent_pair_scatter_digests")
    assert len(digests.split()) == 1


def test_parent_pair_scatter_report_is_name_free_and_carries_a_digest(
    tmp_path, capsys
):
    """INV-05: no name, id, url, document text or path is printed; the counted
    pair is reported as a stable-id digest only."""
    mod = _load_script()
    people, relationships = _scatter_fixture()
    people_path, relationships_path, _ = _write_export(
        tmp_path, people, relationships
    )
    assert mod.main([
        "--people", str(people_path),
        "--relationships", str(relationships_path),
    ]) == 0
    output = capsys.readouterr().out
    for leaked in (
        "Marta", "Kessler", "Vogt", "Jakob", "Anna", "Wilhelm", "Keller",
        "S1", "S2", "F1", "M1", "F2", "stable-sid-1",
        "example.test", "register-1", str(tmp_path),
    ):
        assert leaked not in output, f"INV-05: the report leaked {leaked!r}"
    assert "parent_pair_scatter_pairs 1 of 1 pairs" in output
    import hashlib

    digest = hashlib.sha1(b"stable-sid-1").hexdigest()[:12]
    assert _counter(output, "parent_pair_scatter_digests") == digest


def test_parent_pair_scatter_report_is_byte_identical_across_two_runs(
    tmp_path, capsys
):
    """Determinism: the group, member and digest iteration orders must not
    reach stdout."""
    mod = _load_script()
    people, relationships = _scatter_fixture()
    people_path, relationships_path, _ = _write_export(
        tmp_path, people, relationships
    )
    argv = [
        "--people", str(people_path),
        "--relationships", str(relationships_path),
    ]
    assert mod.main(argv) == 0
    first = capsys.readouterr().out
    assert mod.main(argv) == 0
    assert capsys.readouterr().out == first


def test_parent_pair_scatter_counts_are_independent_of_csv_row_order():
    """The counters must not depend on the order the export wrote its rows."""
    mod = _load_script()
    people, relationships = _scatter_fixture()
    forward = mod.census(people, relationships)
    backward = mod.census(list(reversed(people)), list(reversed(relationships)))
    assert forward.parent_pair_scatter_pairs == backward.parent_pair_scatter_pairs
    assert (
        forward.parent_pair_scatter_digests == backward.parent_pair_scatter_digests
    )
    assert (
        forward.parent_pair_scatter_refusals == backward.parent_pair_scatter_refusals
    )


def test_docstring_records_counter_19():
    """The counter belongs to the module's numbered census and the dated
    baseline table, following the counter-16 pattern."""
    docstring = _load_script().__doc__ or ""
    assert "19. ``parent_pair_scatter_pairs``" in docstring
    assert "| parent_pair_scatter_pairs" in docstring
    assert "M091/S01" in docstring
# --- appended tests -------------------------------------------------------
# Counter 20: the register-backed split of counter 19. Counter 19 reads the
# export CSV only, and every pcf edge -- register cell or family sheet --
# carries the same pattern label, so the split reads the pair's shared
# document out of the review documents store and asks the crawl's own
# columnar-register class detector (D053). Fixtures stay SYNTHETIC_POOL.

_REGISTER_TABLE_TEXT = (
    Path(__file__).parent / "fixtures" / "document_reg_p_register.txt"
).read_text(encoding="utf-8")
# Class detector yes, row parser no: a columnar header with no data row under
# it, so no register parent-cell fact can exist in the document.
_REGISTER_HEADER_ONLY_TEXT = (
    "Testcolumnar\n"
    "\n"
    "Last, First                   Date   Year Place         Parents                   Film/It   Pge\n"
)


def _store_reader(texts):
    """A document reader over an in-memory url -> text map (no filesystem)."""
    return lambda url: texts.get(url)


def test_parent_pair_scatter_splits_a_register_backed_pair():
    """A counted pair whose shared document the register class detector reads
    rows from is register-backed -- the only class S02's pair-atomic work can
    reach."""
    mod = _load_script()
    people, relationships = _scatter_fixture()
    reader = _store_reader({"https://example.test/register-1": _REGISTER_TABLE_TEXT})
    result = mod.census(people, relationships, document_text=reader)
    assert result.parent_pair_scatter_pairs == 1
    assert result.parent_pair_scatter_register_pairs == 1
    assert result.parent_pair_scatter_document_classes == {
        mod.DOCUMENT_CLASS_REGISTER_TABLE: 1,
    }


def test_parent_pair_scatter_does_not_call_a_sheet_a_register():
    """A family-sheet document is not register-backed even though its edges
    carry the same pcf pattern label counter 19 sees."""
    mod = _load_script()
    people, relationships = _scatter_fixture()
    reader = _store_reader({
        "https://example.test/register-1": "Family sheet\nMarta, daughter of Jakob Kessler\n",
    })
    result = mod.census(people, relationships, document_text=reader)
    assert result.parent_pair_scatter_pairs == 1
    assert result.parent_pair_scatter_register_pairs == 0
    assert result.parent_pair_scatter_document_classes == {
        mod.DOCUMENT_CLASS_NO_REGISTER_TABLE: 1,
    }


def test_parent_pair_scatter_reports_a_register_document_with_no_rows():
    """Class detector yes, parser no: the row parser refused the document, so
    no register parent-cell fact can exist and the pair is not register-backed
    -- but the class is reported separately so a zero is explained."""
    mod = _load_script()
    people, relationships = _scatter_fixture()
    reader = _store_reader({
        "https://example.test/register-1": _REGISTER_HEADER_ONLY_TEXT,
    })
    result = mod.census(people, relationships, document_text=reader)
    assert result.parent_pair_scatter_register_pairs == 0
    assert result.parent_pair_scatter_document_classes == {
        mod.DOCUMENT_CLASS_REGISTER_TABLE_NO_ROWS: 1,
    }


def test_parent_pair_scatter_reports_no_document_store():
    """Without a documents store nothing can be classified; the census says so
    instead of implying 'no register rows'."""
    mod = _load_script()
    people, relationships = _scatter_fixture()
    result = mod.census(people, relationships)
    assert result.parent_pair_scatter_register_pairs == 0
    assert result.parent_pair_scatter_document_classes == {
        mod.DOCUMENT_CLASS_NO_DOCUMENT_STORE: 1,
    }


def test_parent_pair_scatter_reports_a_document_store_miss():
    """A store that lacks the cited url degrades one pair's class, not the
    census."""
    mod = _load_script()
    people, relationships = _scatter_fixture()
    result = mod.census(people, relationships, document_text=_store_reader({}))
    assert result.parent_pair_scatter_register_pairs == 0
    assert result.parent_pair_scatter_document_classes == {
        mod.DOCUMENT_CLASS_DOCUMENT_ABSENT: 1,
    }


def test_parent_pair_scatter_split_prints_every_class():
    """The report always prints the register split and the full class
    histogram, so a zero register count is explained rather than asserted."""
    mod = _load_script()
    people, relationships = _scatter_fixture()
    reader = _store_reader({"https://example.test/register-1": _REGISTER_TABLE_TEXT})
    text = mod.format_report(
        mod.census(people, relationships, document_text=reader)
    )
    assert "parent_pair_scatter_register_pairs 1 of 1 counted pairs" in text
    for cls in mod.PARENT_PAIR_DOCUMENT_CLASSES:
        assert f"{cls}=" in text


def test_parent_pair_scatter_split_does_not_change_counter_19():
    """Counter 20 is a split, not a rescore: counter 19's count, refusals and
    digests are identical with and without a documents store."""
    mod = _load_script()
    people, relationships = _scatter_fixture()
    reader = _store_reader({"https://example.test/register-1": _REGISTER_TABLE_TEXT})
    without = mod.census(people, relationships)
    with_store = mod.census(people, relationships, document_text=reader)
    assert (
        without.parent_pair_scatter_pairs,
        without.parent_pair_scatter_population,
        without.parent_pair_scatter_refusals,
        without.parent_pair_scatter_digests,
    ) == (
        with_store.parent_pair_scatter_pairs,
        with_store.parent_pair_scatter_population,
        with_store.parent_pair_scatter_refusals,
        with_store.parent_pair_scatter_digests,
    )


def test_docstring_records_counter_20():
    """The split belongs to the module's numbered census, like counter 19."""
    docstring = _load_script().__doc__ or ""
    assert "20. ``parent_pair_scatter_register_pairs``" in docstring
    assert "is_columnar_register" in docstring
