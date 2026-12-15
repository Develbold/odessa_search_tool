"""Tests for the M064/S04 cache-only replay census
(``scripts/m064_replay_census.py``).

The driver is the milestone's closing instrument, so these tests pin the
reporting contract rather than a conclusion:

* the runner's own accounting lines become a verdict, and the three verdicts
  are mutually exclusive and honest -- a clean replay is ``CLEAN``, a replay
  that served a cache miss is ``DEGRADED`` and gates nothing, and an aborted
  replay, a live request, a live-request log line or missing provenance is
  ``FAILED`` (never a clean replay by omission);
* the before/after hollow-pair census is counter 16 read over two exports,
  and the only gated check is ``after_clean_zero`` -- the ambiguous and
  contaminated counters are reported with their deltas, not gated;
* the M064/S02 and M064/S03 ledger vocabulary and the two INV-03 guard notes
  are counted name-free;
* the report is deterministic, counts only (INV-05: no name, id, stable id,
  document url or input path), and both the run path and the
  analysis path produce it.

Fixtures are synthetic-pool names only (INV-05) and every export is written
to ``tmp_path``.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import re
import sys
import types
from pathlib import Path

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "m064_replay_census.py"
_GRAPH_PATH = Path(__file__).resolve().parent.parent / "odessa_tool" / "graph.py"

_PEOPLE_COLUMNS = [
    "id", "stable_id", "given_name", "surname", "other_given_names",
    "other_surnames", "father", "mother", "spouses", "sex", "birth_year",
    "birth_place", "death_year", "death_place", "depth_discovered", "notes",
    "sources",
]
_RELATIONSHIP_COLUMNS = [
    "person_a_id", "person_a_name", "relation_type", "person_b_id",
    "person_b_name", "confidence", "pattern", "document_url",
    "evidence_snippet", "candidate_birth_year", "candidate_birth_place",
]

# SYNTHETIC_POOL names (scripts/scan_personal_data.py).
_GIVEN = "Marta"
_SURNAME = "Kessler"

# A structurally valid GEDCOM for the export fixture: one INDI with its unique
# _SID, no FAM. The census reads the CSV pair; the validator reads this file,
# and the crawl always writes the pair ``<base>_people.csv`` / ``<base>.ged``.
_VALID_GEDCOM = """\
0 HEAD
1 SOUR odessa_tool
2 NAME odessa_tool
1 GEDC
2 VERS 5.5.1
2 FORM LINEAGE-LINKED
1 CHAR UTF-8
0 @I1@ INDI
1 NAME {given} /{surname}/
1 _STID stable-fixture
1 _SID SID-1
1 SEX F
""".format(given=_GIVEN, surname=_SURNAME)


def _load_script():
    """Import the driver by path and register it before execution.

    The module declares a dataclass, so it must be in ``sys.modules`` while
    it executes (dataclasses resolves annotations through
    ``sys.modules[cls.__module__]``)."""
    spec = importlib.util.spec_from_file_location("m064_replay_census", _SCRIPT_PATH)
    assert spec is not None, "m064_replay_census.py must stay importable"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Synthetic exports
# ---------------------------------------------------------------------------


def _person(person_id, given=_GIVEN, surname=_SURNAME, birth_year="", **extra):
    row = {
        "id": person_id,
        "stable_id": f"stable-{person_id}",
        "given_name": given,
        "surname": surname,
        "birth_year": birth_year,
    }
    row.update(extra)
    return row


def _edge(person_a, relation_type, person_b):
    return {
        "person_a_id": person_a,
        "person_a_name": "",
        "relation_type": relation_type,
        "person_b_id": person_b,
        "person_b_name": "",
        "confidence": "0.85",
        "pattern": "synthetic",
        "document_url": "https://example.invalid/synthetic.txt",
        "evidence_snippet": "synthetic row",
    }


def _write_export(
    directory: Path,
    people,
    relationships,
    log_text=None,
    gedcom_text: str | None = _VALID_GEDCOM,
) -> Path:
    """One synthetic export directory.

    ``gedcom_text`` defaults to the valid fixture and is written as
    ``Base.ged`` beside ``Base_people.csv`` -- the name the crawl pairs with
    the export, so GEDCOM discovery is exercised rather than assumed. Pass
    ``gedcom_text=None`` to model an export whose validator claim cannot be
    measured.
    """
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "Base_people.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=_PEOPLE_COLUMNS)
        writer.writeheader()
        for row in people:
            writer.writerow({column: row.get(column, "") for column in _PEOPLE_COLUMNS})
    with (directory / "Base_relationships.csv").open(
        "w", newline="", encoding="utf-8"
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=_RELATIONSHIP_COLUMNS)
        writer.writeheader()
        for row in relationships:
            writer.writerow(
                {column: row.get(column, "") for column in _RELATIONSHIP_COLUMNS}
            )
    if gedcom_text is not None:
        (directory / "Base.ged").write_text(gedcom_text, encoding="utf-8")
    if log_text is not None:
        (directory / "search_log_20260101_000000.txt").write_text(
            log_text, encoding="utf-8"
        )
    return directory


def _keeper():
    """The sourced node of a hollow pair (SYNTHETIC_POOL only)."""
    return _person("P1", birth_year="1884", sources="doc-a")


def _hollow_twin(**extra):
    return _person("P2", birth_year="1884", sources="", **extra)


def _replay_log(
    *,
    exit_code=0,
    hits=10,
    misses=0,
    live=0,
    log_lines=0,
    log_name="search_log_20260101_000000.txt",
    aborted=False,
    include_exit=True,
    include_counts=True,
    include_log=True,
) -> str:
    lines = []
    if aborted:
        lines.append(
            "reexport_cache_only: ABORTED on cache miss: cache miss on GET "
            "https://example.invalid/search.html -- the warm cache does not "
            "cover this replay; no live request was issued"
        )
    if include_exit:
        lines.append(f"reexport_cache_only: exit={exit_code}")
    if include_counts:
        lines.append(
            f"reexport_cache_only: cache_hits={hits} cache_misses={misses} "
            f"live_requests={live} (sentinel session)"
        )
    for index in range(log_lines):
        lines.append(
            f"reexport_cache_only: LIVE LINE SAMPLE POST #{index} "
            "https://example.invalid/hsearch"
        )
    if include_log:
        lines.append(
            f"reexport_cache_only: search log {log_name} "
            f"live-request lines={log_lines}"
        )
    return "\n".join(lines) + "\n" if lines else ""


def _analysis_argv(after: Path, before: Path, replay_log: Path, *extra) -> list[str]:
    return [
        "--export-dir", str(after),
        "--baseline-export-dir", str(before),
        "--replay-log", str(replay_log),
        *extra,
    ]


# ---------------------------------------------------------------------------
# Verdicts
# ---------------------------------------------------------------------------


def test_clean_replay_collapses_the_hollow_pair(tmp_path, capsys):
    """The measured demo shape: a clean hollow pair before, one node after."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(tmp_path / "after", [_keeper()], [])
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 0
    output = capsys.readouterr().out
    assert "replay: verdict=CLEAN" in output
    assert "hollow before: clean=1 contaminated=0 ambiguous=0 refusals none" in output
    assert "hollow after: clean=0 contaminated=0 ambiguous=0 refusals none" in output
    assert "hollow delta: clean=-1 contaminated=0 ambiguous=0 pairs=-1" in output
    # The population each side was measured over is printed too, so a
    # truncated replay's delta cannot be misread as a collapse.
    assert "hollow populations: before_people_rows=2 after_people_rows=1" in output
    assert "checks: after_clean_zero=true" in output
    assert "checks_failed=none" in output
    assert "all_checks_true=true" in output


def test_surviving_clean_pair_fails_the_collapse_check(tmp_path, capsys):
    """A clean hollow pair that survives the replay is the slice's red: the
    counter still reports it and the driver exits 1."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(tmp_path / "after", [_keeper(), _hollow_twin()], [])
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 1
    output = capsys.readouterr().out
    assert "replay: verdict=CLEAN" in output
    assert "hollow after: clean=1 contaminated=0 ambiguous=0" in output
    assert "checks: after_clean_zero=false" in output
    assert "checks_failed=after_clean_zero" in output


def test_ambiguous_count_is_reported_not_gated(tmp_path, capsys):
    """A both-sourced same-birth pair is the census's ``ambiguous`` bucket.
    Its collapse is legitimate (a family-structure asymmetry duplicates a
    person), so the driver reports the delta and never gates it."""
    mod = _load_script()
    before = _write_export(
        tmp_path / "before",
        [_keeper(), _person("P2", birth_year="1884", sources="doc-b")],
        [],
    )
    after = _write_export(tmp_path / "after", [_keeper()], [])
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 0
    output = capsys.readouterr().out
    assert "hollow before: clean=0 contaminated=0 ambiguous=1" in output
    assert "hollow after: clean=0 contaminated=0 ambiguous=0" in output
    assert "hollow delta: clean=0 contaminated=0 ambiguous=-1" in output
    # The only check is the clean-pair collapse; ambiguity never gates.
    assert "checks: after_clean_zero=true" in output
    assert "checks_failed=none" in output


def test_contaminated_pair_and_inv03_notes_are_counted(tmp_path, capsys):
    """A hollow twin carrying a borrowed death is contaminated. When the
    replay withholds it, both nodes carry the S02 note and the export-side
    counter shows it -- the demo's 'withheld with INV-03 notes' shape."""
    mod = _load_script()
    note = (
        "Identity kept distinct from another same-named person: their stated "
        "vital facts agree on every field both state, but one side also "
        "states something the other does not (death year) -- new information "
        "about a person, not a restatement of one -- verify against the "
        "source documents."
    )
    before = _write_export(
        tmp_path / "before",
        [_person("P1", birth_year="1879", sources="doc-a"),
         _person("P2", birth_year="1879", sources="", death_year="1901")],
        [],
    )
    after = _write_export(
        tmp_path / "after",
        [_person("P1", birth_year="1879", sources="doc-a", notes=note),
         _person("P2", birth_year="1879", sources="", death_year="1901",
                 notes=note)],
        [],
    )
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 0
    output = capsys.readouterr().out
    assert "hollow before: clean=0 contaminated=1 ambiguous=0" in output
    assert "hollow after: clean=0 contaminated=1 ambiguous=0" in output
    assert "hollow delta: clean=0 contaminated=0 ambiguous=0" in output
    assert "withheld_restatement_rows=2" in output
    assert "checks_failed=none" in output


def test_degraded_replay_reports_misses_and_gates_nothing(tmp_path, capsys):
    """A served cache miss makes the export DEGRADED: the counts are still
    printed, the checks are reported, the driver never calls it clean, and
    the exit code is the dedicated DEGRADED one (3), not a red or a green."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(tmp_path / "after", [_keeper()], [])
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(misses=2), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 3
    output = capsys.readouterr().out
    assert "replay: verdict=DEGRADED" in output
    assert "cache_misses=2" in output
    assert "replay degraded: 2 cache miss(es) served" in output
    assert "never presented as a clean replay" in output
    assert "checks: after_clean_zero=true" in output
    assert "checks_applied=false reason=replay-degraded" in output
    assert "all_checks_true" not in output


def test_aborted_replay_is_failed(tmp_path, capsys):
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(tmp_path / "after", [_keeper()], [])
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(
        _replay_log(exit_code=1, misses=1, aborted=True), encoding="utf-8"
    )

    assert mod.main(_analysis_argv(after, before, replay_log)) == 1
    output = capsys.readouterr().out
    assert "replay: verdict=FAILED" in output
    assert "replay failures: aborted,runner-exit-1" in output
    assert "checks_applied=false reason=replay-failed" in output


def test_live_request_log_lines_fail_the_verdict(tmp_path, capsys):
    """The runner's sentinel makes a live request structurally impossible,
    but the search log scan is the independent check: a live-request line
    means the replay is not a cache replay."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(tmp_path / "after", [_keeper()], [])
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(log_lines=1), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 1
    output = capsys.readouterr().out
    assert "replay: verdict=FAILED" in output
    assert "replay failures: live-request-lines" in output


def test_live_request_count_fails_the_verdict(tmp_path, capsys):
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(tmp_path / "after", [_keeper()], [])
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(live=3), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 1
    output = capsys.readouterr().out
    assert "replay: verdict=FAILED" in output
    assert "replay failures: live-requests" in output


def test_unreadable_provenance_is_never_clean(tmp_path, capsys):
    """An empty/garbled captured log carries no provenance; the driver must
    not read that absence as a clean replay."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(tmp_path / "after", [_keeper()], [])
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text("some unrelated text\n", encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 1
    output = capsys.readouterr().out
    assert "replay: verdict=FAILED" in output
    assert "provenance-incomplete" in output
    assert "checks_applied=false reason=replay-failed" in output


def test_replay_json_is_parsed_and_reported_as_its_source(tmp_path, capsys):
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(tmp_path / "after", [_keeper()], [])
    report = tmp_path / "replay.json"
    report.write_text(json.dumps({
        "exit": 0, "cache_hits": 42, "cache_misses": 0, "live_requests": 0,
        "search_log_live_request_lines": 0,
        "search_log": "search_log_20260101_000000.txt",
        "missed_samples": 0, "on_miss": "empty404", "aborted": False,
    }), encoding="utf-8")

    assert mod.main([
        "--export-dir", str(after),
        "--baseline-export-dir", str(before),
        "--replay-json", str(report),
    ]) == 0
    output = capsys.readouterr().out
    assert "replay: verdict=CLEAN cache_hits=42" in output
    assert "source=report-json" in output


# ---------------------------------------------------------------------------
# The replayed export's GEDCOM gate (M052/S03 validator, M060/S06 child sets)
# ---------------------------------------------------------------------------

_GEDCOM_HEADER = """\
0 HEAD
1 SOUR odessa_tool
2 NAME odessa_tool
1 GEDC
2 VERS 5.5.1
2 FORM LINEAGE-LINKED
1 CHAR UTF-8
"""


def _gedcom(body: str) -> str:
    return _GEDCOM_HEADER + body


_DUPLICATE_SID_GEDCOM = _gedcom("""\
0 @I1@ INDI
1 NAME Marta /Kessler/
1 _STID stable-one
1 _SID SID-1
0 @I2@ INDI
1 NAME Marta /Kessler/
1 _STID stable-two
1 _SID SID-1
""")

_DANGLING_GEDCOM = _gedcom("""\
0 @I1@ INDI
1 NAME Marta /Kessler/
1 _STID stable-one
1 _SID SID-1
1 FAMS @F9@
""")

# Two FAM records with the same child set -- the "duplicate child families"
# claim, which the validator's error list does not cover by itself: every
# reference resolves, so ``ok`` is true and only the child-set counter bites.
_DUPLICATE_CHILD_FAMILIES_GEDCOM = _gedcom("""\
0 @I1@ INDI
1 NAME Marta /Kessler/
1 _STID stable-one
1 _SID SID-1
0 @I2@ INDI
1 NAME Marta /Kessler/
1 _STID stable-two
1 _SID SID-2
0 @F1@ FAM
1 HUSB @I1@
1 CHIL @I2@
0 @F2@ FAM
1 HUSB @I1@
1 CHIL @I2@
""")


def test_valid_replay_gedcom_is_reported_and_gated(tmp_path, capsys):
    """The M064 success criterion measured on the replay: the export's GEDCOM
    validates, and ``after_gedcom_clean`` joins the gated checks."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(tmp_path / "after", [_keeper()], [])
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 0
    output = capsys.readouterr().out
    assert (
        "gedcom after: ok=true indi=1 fam=0 unique_sid=1 errors=0 "
        "duplicate_sid=0 dangling=0 duplicate_child_families=0"
    ) in output
    assert "error_kinds=none" in output
    assert "checks: after_clean_zero=true after_gedcom_clean=true" in output
    assert "checks_failed=none" in output
    assert "all_checks_true=true" in output


def test_gedcom_discovery_prefers_the_canonical_export(tmp_path):
    """``<base>.ged`` beside ``<base>_people.csv`` is the full export; a
    larger scoped sibling (``<base>_linked.ged``) is not the artifact the
    milestone claim is about."""
    mod = _load_script()
    export = _write_export(tmp_path / "export", [_keeper()], [])
    # Larger than Base.ged and structurally broken: picking it would fail the
    # gate, so a passing run proves the canonical name won.
    (export / "Base_linked.ged").write_text(
        _DANGLING_GEDCOM + "0 @I3@ INDI\n1 _SID SID-3\n" * 20,
        encoding="utf-8",
    )

    assert mod.discover_gedcom(export) == export / "Base.ged"
    # A directory holding only GEDCOMs falls back to the largest one.
    only_geds = tmp_path / "only"
    only_geds.mkdir()
    (only_geds / "small.ged").write_text(_VALID_GEDCOM, encoding="utf-8")
    (only_geds / "large.ged").write_text(_DANGLING_GEDCOM, encoding="utf-8")
    assert mod.discover_gedcom(only_geds) == only_geds / "large.ged"
    assert mod.discover_gedcom(tmp_path / "nothing") is None


def test_duplicate_sid_gedcom_fails_the_validator_gate(tmp_path, capsys):
    """A replayed GEDCOM with a repeated ``_SID`` is a measured red (exit 1),
    and the report carries the error code and count -- never the message, an
    xref or a filename."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(
        tmp_path / "after", [_keeper()], [], gedcom_text=_DUPLICATE_SID_GEDCOM
    )
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 1
    output = capsys.readouterr().out
    assert "duplicate_sid=1" in output
    assert "error_kinds=duplicate_sid" in output
    assert "checks: after_clean_zero=true after_gedcom_clean=false" in output
    assert "checks_failed=after_gedcom_clean" in output
    assert "@I" not in output, "the report leaked a GEDCOM xref"
    assert "Base.ged" not in output, "the report leaked the GEDCOM filename"


def test_dangling_reference_gedcom_fails_the_validator_gate(tmp_path, capsys):
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(
        tmp_path / "after", [_keeper()], [], gedcom_text=_DANGLING_GEDCOM
    )
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 1
    output = capsys.readouterr().out
    assert "dangling=1" in output
    assert "error_kinds=dangling_fam" in output
    assert "checks_failed=after_gedcom_clean" in output


def test_duplicate_child_family_gedcom_fails_the_validator_gate(tmp_path, capsys):
    """The child-family claim is measured on the GEDCOM text, not the error
    list: two FAM records sharing one child set leave ``ok`` true and still
    fail the gate."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(
        tmp_path / "after",
        [_keeper()],
        [],
        gedcom_text=_DUPLICATE_CHILD_FAMILIES_GEDCOM,
    )
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 1
    output = capsys.readouterr().out
    assert "gedcom after: ok=true" in output
    assert "errors=0" in output
    assert "duplicate_child_families=1" in output
    assert "checks_failed=after_gedcom_clean" in output


def test_missing_gedcom_is_could_not_measure(tmp_path, capsys):
    """No GEDCOM in the replayed export means the validator claim cannot be
    measured: exit 2, no gated check, and the report says so instead of
    letting the absent artifact read as clean."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(tmp_path / "after", [_keeper()], [], gedcom_text=None)
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 2
    output = capsys.readouterr().out
    assert "gedcom after: unavailable" in output
    assert "the validator-clean claim cannot be measured" in output
    assert "checks: after_clean_zero=true" in output
    assert "after_gedcom_clean" not in output
    assert "checks_applied=false reason=gedcom-unavailable" in output
    assert "all_checks_true" not in output


def test_unreadable_gedcom_is_could_not_measure(tmp_path, capsys):
    """A GEDCOM path that exists but cannot be read is the caller's error,
    not a finding about the file: could-not-measure (2), never a red."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(tmp_path / "after", [_keeper()], [], gedcom_text=None)
    # A directory named like the export's GEDCOM: discovery finds it, the
    # validator's read_text cannot open it.
    (after / "Base.ged").mkdir()
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 2
    captured = capsys.readouterr()
    assert "COULD NOT MEASURE" in captured.err
    assert "IsADirectoryError" in captured.err or "GEDCOM gate" in captured.err
    assert "m064 replay census" not in captured.out


def test_degraded_replay_reports_a_dirty_gedcom_but_does_not_gate_it(tmp_path, capsys):
    """A DEGRADED replay's export is not this run's evidence: the validator
    finding is reported (never hidden) and the checks stay unapplied."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(
        tmp_path / "after", [_keeper()], [], gedcom_text=_DUPLICATE_SID_GEDCOM
    )
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(misses=2), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 3
    output = capsys.readouterr().out
    assert "replay: verdict=DEGRADED" in output
    assert "duplicate_sid=1" in output
    assert "checks_failed=after_gedcom_clean" in output
    assert "checks_applied=false reason=replay-degraded" in output


def test_failed_replay_stays_failed_with_a_dirty_gedcom(tmp_path, capsys):
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(
        tmp_path / "after", [_keeper()], [], gedcom_text=_DUPLICATE_SID_GEDCOM
    )
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(
        _replay_log(exit_code=1, misses=1, aborted=True), encoding="utf-8"
    )

    assert mod.main(_analysis_argv(after, before, replay_log)) == 1
    output = capsys.readouterr().out
    assert "replay: verdict=FAILED" in output
    assert "checks_applied=false reason=replay-failed" in output
    # The GEDCOM report is still printed: a failed replay is not a reason to
    # hide what the export holds.
    assert "gedcom after: ok=false" in output


# ---------------------------------------------------------------------------
# The ledger
# ---------------------------------------------------------------------------


def test_ledger_counts_the_m064_vocabulary_and_ignores_other_lines(tmp_path, capsys):
    """The S02 merge/withhold actions and the S03 mint-guard routes are
    counted by family/action/reason; ids, years and unrelated lines are
    ignored (the report stays name-free)."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(
        tmp_path / "after",
        [_keeper()],
        [],
        log_text=(
            "[family-consistency] action=merge-identity reason=duplicate-identity "
            "person=P1 related=P2 birth=1884 death=-\n"
            "[family-consistency] action=merge-identity reason=duplicate-identity "
            "person=P3 related=P4 birth=1884 death=-\n"
            "[family-consistency] action=withhold-merge reason=duplicate-vital-datum "
            "person=P5 related=P6 birth=1879 death=1901\n"
            "[identity-mint-guard] action=route reason=source-less-mint "
            "person=P7 related=- birth=1884 death=-\n"
            "[identity-mint-guard] action=route reason=ambiguous-birth-agreement "
            "person=P8 related=P9 birth=1882 death=-\n"
            "[family-consistency] action=move-death reason=borrowed person=P10 "
            "related=- birth=- death=-\n"
            "20:00:00  INFO      Searching for someone (tier: self)\n"
        ),
    )

    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")
    assert mod.main(_analysis_argv(after, before, replay_log)) == 0
    output = capsys.readouterr().out
    assert (
        "ledger: family-consistency/merge-identity/duplicate-identity=2 "
        "family-consistency/move-death/borrowed=1 "
        "family-consistency/withhold-merge/duplicate-vital-datum=1 "
        "identity-mint-guard/route/ambiguous-birth-agreement=1 "
        "identity-mint-guard/route/source-less-mint=1"
    ) in output
    for leaked in ("P1", "P2", "P5", "P6", "1884", "1901", "P9"):
        assert leaked not in output


def test_ledger_is_reported_unavailable_without_a_search_log(tmp_path, capsys):
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    after = _write_export(tmp_path / "after", [_keeper()], [])
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 0
    assert "ledger: unavailable" in capsys.readouterr().out


def test_note_markers_match_the_graph_guard_notes():
    """The export-side note counters key on the guards' note openings. A
    guard reworded without updating this instrument would silently zero the
    count, so the markers are pinned against the graph source."""
    mod = _load_script()
    graph_source = _GRAPH_PATH.read_text(encoding="utf-8")
    assert mod.NOTE_MARKERS  # the instrument has not lost its markers
    for label, marker in mod.NOTE_MARKERS:
        assert marker in graph_source, (
            f"the {label!r} marker no longer matches odessa_tool/graph.py"
        )


# ---------------------------------------------------------------------------
# Run mode
# ---------------------------------------------------------------------------


def _fake_runner_factory(people, captured: dict):
    """A runner stand-in: writes the export + the provenance JSON, prints
    the runner's own lines, and records its argv."""

    def fake_runner(argv):
        captured["argv"] = list(argv)
        output_dir = Path(argv[argv.index("--output-dir") + 1])
        _write_export(output_dir, people, [])
        report_path = Path(argv[argv.index("--report-json") + 1])
        report_path.write_text(json.dumps({
            "exit": 0, "cache_hits": 7, "cache_misses": 0, "live_requests": 0,
            "search_log_live_request_lines": 0,
            "search_log": "search_log_20260101_000000.txt",
            "missed_samples": 0, "on_miss": "empty404", "aborted": False,
        }), encoding="utf-8")
        print("reexport_cache_only: exit=0")
        print("reexport_cache_only: cache_hits=7 cache_misses=0 live_requests=0 "
              "(sentinel session)")
        return 0

    return fake_runner


def test_run_mode_drives_the_runner_and_forwards_the_switches(tmp_path, capsys):
    """Run mode is a real replay: the measurement switches the driver accepts
    must reach the runner (a silently dropped switch turns an A/B replay's
    two halves into one run)."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    captured: dict = {}
    fake = _fake_runner_factory([_keeper()], captured)

    rc = mod.main([
        "--given", _GIVEN, "--surname", _SURNAME,
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path / "replay"),
        "--cache-dir", str(tmp_path / "cache"),
        "--baseline-export-dir", str(before),
        "--on-miss", "empty404",
        "--search-subject", "Anna Kessler",
        "--no-source-less-mint-guard",
        "--no-cross-document-row-merge",
        "--no-concurrent-union-father-split",
    ], runner_main=fake)

    output = capsys.readouterr().out
    assert rc == 0
    argv = captured["argv"]
    assert "--search-subject" in argv and "Anna Kessler" in argv
    assert "--no-source-less-mint-guard" in argv
    assert "--no-cross-document-row-merge" in argv
    assert "--no-concurrent-union-father-split" in argv
    assert argv[argv.index("--on-miss") + 1] == "empty404"
    assert argv[argv.index("--report-json") + 1].endswith(
        mod.PROVENANCE_JSON_NAME
    )
    # The runner's own lines are echoed, then the deterministic report.
    assert "reexport_cache_only: cache_hits=7" in output
    assert "replay: verdict=CLEAN cache_hits=7" in output
    assert "source=report-json" in output
    assert "hollow delta: clean=-1" in output


def test_run_mode_falls_back_to_stdout_when_no_report_json(tmp_path, capsys):
    """A runner that does not write the JSON (an older runner, or a run that
    died early) must still yield a verdict from its printed lines."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])

    def fake_runner(argv):
        output_dir = Path(argv[argv.index("--output-dir") + 1])
        _write_export(output_dir, [_keeper()], [],
                      log_text=""
                      )
        print("reexport_cache_only: exit=0")
        print("reexport_cache_only: cache_hits=5 cache_misses=0 live_requests=0 "
              "(sentinel session)")
        print("reexport_cache_only: search log search_log_20260101_000000.txt "
              "live-request lines=0")
        return 0

    rc = mod.main([
        "--given", _GIVEN, "--surname", _SURNAME,
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path / "replay"),
        "--cache-dir", str(tmp_path / "cache"),
        "--baseline-export-dir", str(before),
    ], runner_main=fake_runner)
    output = capsys.readouterr().out
    assert rc == 0
    assert "replay: verdict=CLEAN cache_hits=5" in output
    assert "source=stdout" in output


def test_run_mode_removes_a_stale_provenance_report(tmp_path, capsys):
    """A report left by an earlier run must not be read as this run's
    provenance: the driver removes it before the replay starts."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    out = tmp_path / "replay"
    out.mkdir()
    stale = out / mod.PROVENANCE_JSON_NAME
    stale.write_text(json.dumps({
        "exit": 0, "cache_hits": 999, "cache_misses": 0, "live_requests": 0,
        "search_log_live_request_lines": 0, "search_log": None,
        "missed_samples": 0, "on_miss": "empty404", "aborted": False,
    }), encoding="utf-8")

    def fake_runner(argv):
        assert not Path(argv[argv.index("--report-json") + 1]).exists()
        _write_export(out, [_keeper()], [])
        print("reexport_cache_only: exit=1")
        print("reexport_cache_only: cache_hits=0 cache_misses=1 live_requests=0 "
              "(sentinel session)")
        print("reexport_cache_only: ABORTED on cache miss: synthetic")
        print("reexport_cache_only: search log search_log_20260101_000000.txt "
              "live-request lines=0")
        return 1

    rc = mod.main([
        "--given", _GIVEN, "--surname", _SURNAME,
        "--contact", "test@example.invalid",
        "--output-dir", str(out),
        "--cache-dir", str(tmp_path / "cache"),
        "--baseline-export-dir", str(before),
    ], runner_main=fake_runner)
    output = capsys.readouterr().out
    assert rc == 1
    assert "replay: verdict=FAILED" in output
    # The stale 999-hit report is gone: this run's real counts are reported.
    assert "cache_hits=0" in output
    assert "999" not in output


def test_run_mode_rejects_a_captured_report(tmp_path):
    mod = _load_script()
    log = tmp_path / "replay.txt"
    log.write_text(_replay_log(), encoding="utf-8")
    with pytest.raises(SystemExit) as excinfo:
        mod.main([
            "--given", _GIVEN, "--surname", _SURNAME,
            "--contact", "test@example.invalid",
            "--baseline-export-dir", str(tmp_path),
            "--replay-log", str(log),
        ])
    assert excinfo.value.code == 2


def test_run_mode_json_keeps_stdout_machine_readable(tmp_path, capsys):
    """With --json, stdout is the JSON result alone: the runner's echoed
    provenance goes to stderr so a consumer can parse stdout."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])
    captured: dict = {}
    fake = _fake_runner_factory([_keeper()], captured)

    rc = mod.main([
        "--given", _GIVEN, "--surname", _SURNAME,
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path / "replay"),
        "--cache-dir", str(tmp_path / "cache"),
        "--baseline-export-dir", str(before),
        "--json",
    ], runner_main=fake)
    streams = capsys.readouterr()
    payload = json.loads(streams.out)
    assert rc == 0
    assert payload["replay"]["verdict"] == "CLEAN"
    assert "reexport_cache_only: cache_hits=7" in streams.err
    assert "reexport_cache_only" not in streams.out


def test_unexpected_runner_exception_is_could_not_measure(tmp_path, capsys):
    """The M040/S02 convention: an internal crash is exit 2 (could not
    measure), never a measured red (1)."""
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper(), _hollow_twin()], [])

    def exploding_runner(argv):
        raise RuntimeError("synthetic crash")

    assert mod.main([
        "--given", _GIVEN, "--surname", _SURNAME,
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path / "replay"),
        "--cache-dir", str(tmp_path / "cache"),
        "--baseline-export-dir", str(before),
    ], runner_main=exploding_runner) == 2
    captured = capsys.readouterr()
    assert "COULD NOT MEASURE" in captured.err
    assert "RuntimeError" in captured.err


# ---------------------------------------------------------------------------
# Usage errors
# ---------------------------------------------------------------------------


def test_run_mode_requires_the_subject_flags(tmp_path):
    mod = _load_script()
    with pytest.raises(SystemExit) as excinfo:
        mod.main(["--baseline-export-dir", str(tmp_path)])
    assert excinfo.value.code == 2


def test_analysis_mode_requires_exactly_one_captured_report(tmp_path):
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper()], [])
    after = _write_export(tmp_path / "after", [_keeper()], [])
    with pytest.raises(SystemExit) as excinfo:
        mod.main(["--export-dir", str(after), "--baseline-export-dir", str(before)])
    assert excinfo.value.code == 2


def test_analysis_mode_rejects_run_mode_subject_flags(tmp_path):
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper()], [])
    after = _write_export(tmp_path / "after", [_keeper()], [])
    log = tmp_path / "replay.txt"
    log.write_text(_replay_log(), encoding="utf-8")
    with pytest.raises(SystemExit) as excinfo:
        mod.main([
            "--export-dir", str(after),
            "--baseline-export-dir", str(before),
            "--replay-log", str(log),
            "--given", _GIVEN,
        ])
    assert excinfo.value.code == 2


def test_baseline_must_differ_from_the_replayed_export(tmp_path):
    mod = _load_script()
    same = _write_export(tmp_path / "export", [_keeper()], [])
    log = tmp_path / "replay.txt"
    log.write_text(_replay_log(), encoding="utf-8")
    with pytest.raises(SystemExit) as excinfo:
        mod.main(["--export-dir", str(same), "--baseline-export-dir", str(same),
                  "--replay-log", str(log)])
    assert excinfo.value.code == 2


def test_missing_captured_report_is_bad_input(tmp_path):
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper()], [])
    after = _write_export(tmp_path / "after", [_keeper()], [])
    with pytest.raises(SystemExit) as excinfo:
        mod.main([
            "--export-dir", str(after),
            "--baseline-export-dir", str(before),
            "--replay-log", str(tmp_path / "missing.txt"),
        ])
    assert excinfo.value.code == 2


def test_missing_export_pair_is_a_usage_error(tmp_path):
    mod = _load_script()
    before = _write_export(tmp_path / "before", [_keeper()], [])
    empty = tmp_path / "empty"
    empty.mkdir()
    log = tmp_path / "replay.txt"
    log.write_text(_replay_log(), encoding="utf-8")
    with pytest.raises(SystemExit) as excinfo:
        mod.main(["--export-dir", str(empty), "--baseline-export-dir", str(before),
                  "--replay-log", str(log)])
    assert excinfo.value.code == 2


# ---------------------------------------------------------------------------
# Determinism and INV-05
# ---------------------------------------------------------------------------


def _inv05_fixture(tmp_path):
    note = (
        "A source-less birth datapoint (no citing document) conflicted with "
        "this identity; the competing same-name split it would have minted "
        "was withheld and the fact kept here -- verify against the source "
        "documents."
    )
    before = _write_export(
        tmp_path / "before",
        [_keeper(), _hollow_twin(), _person("P3", birth_year="1884", sources="doc-b")],
        [],
    )
    after = _write_export(
        tmp_path / "after",
        [_person("P1", birth_year="1884", sources="doc-a", notes=note)],
        [],
        log_text=(
            "[family-consistency] action=merge-identity reason=duplicate-identity "
            "person=P1 related=P2 birth=1884 death=-\n"
            "[identity-mint-guard] action=route reason=source-less-mint "
            "person=P1 related=- birth=1884 death=-\n"
        ),
    )
    return before, after


def test_report_is_byte_identical_across_two_runs(tmp_path, capsys):
    mod = _load_script()
    before, after = _inv05_fixture(tmp_path)
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")
    argv = _analysis_argv(after, before, replay_log)

    assert mod.main(argv) == 0
    first = capsys.readouterr().out
    assert mod.main(argv) == 0
    second = capsys.readouterr().out
    assert first == second, "the replay census report is not deterministic"
    assert first.startswith("m064 replay census -- counts only (INV-05)\n")


def test_report_and_json_are_name_free(tmp_path, capsys):
    """INV-05: no name, id, stable id, document url or input path may reach
    stdout or the JSON result."""
    mod = _load_script()
    before, after = _inv05_fixture(tmp_path)
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")

    assert mod.main(_analysis_argv(after, before, replay_log)) == 0
    text = capsys.readouterr().out
    assert mod.main(_analysis_argv(after, before, replay_log, "--json")) == 0
    js = capsys.readouterr().out

    leaked = [
        _GIVEN, _SURNAME, "doc-a", "doc-b", "stable-", str(tmp_path),
        "example.invalid",
    ]
    for token in leaked:
        assert token not in text, f"INV-05: the report leaked {token!r}"
        assert token not in js, f"INV-05: the JSON result leaked {token!r}"
    payload = json.loads(js)
    for token in leaked:
        assert token not in json.dumps(payload)
    # The id tokens of the fixture must not appear either.
    for token in ("P1", "P2", "P3"):
        assert not re.search(rf"\b{token}\b", text), f"the report leaked {token!r}"
    assert payload["replay"]["verdict"] == "CLEAN"
    assert payload["after"]["clean"] == 0


def test_write_json_writes_the_same_result(tmp_path, capsys):
    mod = _load_script()
    before, after = _inv05_fixture(tmp_path)
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")
    target = tmp_path / "result.json"

    assert mod.main(_analysis_argv(after, before, replay_log,
                                   "--write-json", str(target))) == 0
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["replay"]["verdict"] == "CLEAN"
    assert payload["checks"] == {
        "after_clean_zero": True,
        "after_gedcom_clean": True,
    }
    assert payload["checks_applied"] is True
    assert payload["ledger"]["available"] is True
    assert payload["ledger"]["counts"] == {
        "family-consistency/merge-identity/duplicate-identity": 1,
        "identity-mint-guard/route/source-less-mint": 1,
    }


# ---------------------------------------------------------------------------
# The runner extension this driver depends on
# ---------------------------------------------------------------------------


def test_runner_writes_its_provenance_json_on_an_aborted_run(tmp_path, capsys):
    """`--report-json` is written on an aborted run too, so a consumer never
    has to scrape stdout for the failure. No live request is issued: the
    empty cache aborts on the first request."""
    mod = _load_script()
    runner = mod._reexport_module()
    out = tmp_path / "out"
    cache = tmp_path / "cache"
    cache.mkdir()
    report = out / "provenance.json"

    rc = runner.main([
        "--given", _GIVEN, "--surname", _SURNAME,
        "--contact", "test@example.invalid",
        "--max-requests", "2",
        "--output-dir", str(out), "--cache-dir", str(cache),
        "--on-miss", "abort", "--report-json", str(report),
    ])
    assert rc == 1
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["exit"] == 1
    assert payload["aborted"] is True
    assert payload["cache_misses"] == 1
    assert payload["live_requests"] == 0
    assert payload["search_log_live_request_lines"] == 0
    # Name-free: counts, the log filename, a miss sample count and the
    # M093/S03 traversal posture/ring counts only.  M062/S04 adds the
    # producer's own ``misses_served`` and ``degraded`` fields (the emigration
    # census refuses a report whose flag contradicts its counts); they are
    # still counts/booleans, never a name or a URL.
    assert set(payload) == {
        "exit", "cache_hits", "cache_misses", "misses_recorded", "live_requests",
        "search_log_live_request_lines", "search_log", "missed_samples",
        "on_miss", "aborted", "misses_served", "degraded",
        "gate_scope", "scope_blood", "scope_affinal",
        "scope_in_law_parents", "scope_total",
    }
    # An aborted replay never wrote its own scope artefact: counts are None
    # (not 0) and the posture falls back to the flag (no rollback here).
    assert payload["gate_scope"] == "gated"
    assert payload["scope_total"] is None
    # An aborted replay stopped before answering any miss.
    assert payload["misses_served"] == 0
    assert payload["degraded"] is False
    assert payload["search_log"].startswith("search_log_")


def test_runner_forwards_the_m064_mint_guard_rollback():
    """The S03 rollback is the 'before' half of an A/B replay; the runner must
    pass it through to odessa_tool.cli."""
    mod = _load_script()
    runner = mod._reexport_module()
    args = types.SimpleNamespace(
        given="Marta", surname="Kessler", contact="test@example.invalid",
        max_tree_search_depth=2, max_generations=5, max_requests=10,
        max_docs_per_person=10, output_dir="out", cache_dir="cache",
        no_concurrent_union_father_split=False, search_subject=[],
        no_cross_document_row_merge=False, no_source_less_mint_guard=True,
        no_alternate_surname_search=False,
        no_derive_child_search_subjects=False,
        no_blood_eligibility_gate=False,
        allow_out_of_scope_subject=False,
        ambiguity_fallback_max_requests=None,
        gedcom_export_all=False,
    )
    argv = runner._build_cli_argv(args)
    assert "--no-source-less-mint-guard" in argv
    args.no_source_less_mint_guard = False
    assert "--no-source-less-mint-guard" not in runner._build_cli_argv(args)


def test_driver_forwards_the_mint_guard_rollback_to_the_runner(tmp_path):
    mod = _load_script()
    args = mod.build_parser().parse_args([
        "--given", _GIVEN, "--surname", _SURNAME,
        "--contact", "test@example.invalid",
        "--baseline-export-dir", str(tmp_path),
        "--no-source-less-mint-guard",
    ])
    argv = mod._runner_argv(args, tmp_path / "prov.json")
    assert "--no-source-less-mint-guard" in argv


# ---------------------------------------------------------------------------
# The recorded closeout: docs/open_tasks.md section 66 (M064/S04/T02)
# ---------------------------------------------------------------------------

_DOCS_PATH = Path(__file__).resolve().parent.parent / "docs" / "open_tasks.md"
_SCANNER_PATH = (
    Path(__file__).resolve().parent.parent / "scripts" / "scan_personal_data.py"
)
_CLOSEOUT_HEADING = "## 66. M064/S04 cache-only replay proof and closeout"


def _open_tasks_section(heading: str) -> str:
    """Slice one ``## N.`` record out of docs/open_tasks.md by heading level.

    Slicing by level (rather than "everything after the heading") keeps a
    later section from masking a truncated record; raising here is the
    intended failure when the record is renamed or deleted."""
    lines = _DOCS_PATH.read_text(encoding="utf-8").splitlines()
    start = next(
        (i for i, line in enumerate(lines) if line.startswith(heading)), None
    )
    assert start is not None, f"docs/open_tasks.md has no {heading!r} record"
    level = len(lines[start]) - len(lines[start].lstrip("#"))
    end = len(lines)
    for i in range(start + 1, len(lines)):
        match = re.match(r"^(#{1,6})\s", lines[i])
        if match and len(match.group(1)) <= level:
            end = i
            break
    section = "\n".join(lines[start:end]).strip()
    assert len(section.splitlines()) > 20, "the closeout record was truncated"
    return section


def test_open_tasks_records_the_closeout_and_the_owed_run():
    """The milestone's numbers and the honest status live somewhere durable:
    the before-counts, the three shapes, the replay commands and the explicit
    DEGRADED/owed statement must all survive edits."""
    section = _open_tasks_section(_CLOSEOUT_HEADING)
    assert re.search(
        r"\d+ clean, \d+ contaminated, \d+ ambiguous", section
    ), "the record dropped the S01 before-count split"
    assert "both_source_less=" in section and "stable_id_equal=" in section
    lowered = section.lower()
    for shape in ("clean", "contaminated", "ambiguous"):
        assert re.search(rf"\*\*{shape}\*\*", section, re.IGNORECASE), (
            f"the record dropped the {shape} shape"
        )
    assert "after_clean_zero" in section and "after_gedcom_clean" in section
    assert "scripts/m064_replay_census.py" in section
    assert "--replay-json" in section, "the analysis-mode command must stay"
    assert "owed operator step" in lowered
    assert "no after-counts are claimed" in lowered
    assert "degraded" in lowered, "the DEGRADED statement must stay explicit"
    assert re.search(r"\*\*\d+ passed, \d+ skipped", section), (
        "the repo-wide suite result must stay recorded"
    )
    assert "0 failed" in section, (
        "the record must state that no red was left to classify by identity"
    )


def test_open_tasks_closeout_record_is_structurally_name_free():
    """INV-05: counts, commands and fixed-sorted reasons only -- no person
    name, id, export filename, url or absolute path."""
    section = _open_tasks_section(_CLOSEOUT_HEADING)
    for marker in ("http://", "https://", "www.", "@", "/home/", "document_text"):
        assert marker not in section, (
            f"the closeout record must not carry {marker!r} (INV-05)"
        )
    assert not re.search(r"\bP\d{2,}\b", section), (
        "the closeout record must not render a person id"
    )
    spec = importlib.util.spec_from_file_location(
        "_m064_closeout_scan_personal_data", _SCANNER_PATH
    )
    assert spec is not None and spec.loader is not None
    scanner = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = scanner
    spec.loader.exec_module(scanner)
    row_names = scanner.extract_row_names(section)
    assert row_names == [], (
        "the closeout record contains a name-shaped row; keep only counts and "
        f"reason strings. Found: {[str(o) for o in row_names]}"
    )
    watchlist = scanner.load_watchlist()
    if watchlist is None or watchlist.is_empty:
        pytest.skip("no operator INV-05 watchlist present; structural half only")
    hits = scanner.scan_text(
        section, watchlist, source="docs/open_tasks.md"
    )
    assert hits == [], (
        f"the closeout record hits the INV-05 watchlist ({len(hits)} hit(s))"
    )


def test_unwritable_write_json_is_could_not_measure(tmp_path, capsys):
    """An I/O failure writing the JSON result must not exit 1 -- that code
    means 'a check failed', and no check did."""
    mod = _load_script()
    before, after = _inv05_fixture(tmp_path)
    replay_log = tmp_path / "replay.txt"
    replay_log.write_text(_replay_log(), encoding="utf-8")
    # A directory where the JSON file should be: write_text cannot open it.
    blocked = tmp_path / "blocked.json"
    blocked.mkdir()

    assert mod.main(_analysis_argv(after, before, replay_log,
                                   "--write-json", str(blocked))) == 2
    captured = capsys.readouterr()
    assert "COULD NOT MEASURE" in captured.err
    assert "--write-json" in captured.err
    assert "m064 replay census" not in captured.out
