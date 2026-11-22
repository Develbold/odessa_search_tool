"""Tests for ``scripts/m062_emigration_census.py`` (M062/S04 T01).

The census is the milestone's measurement instrument, so these tests pin the
reporting contract rather than a conclusion:

* emigration statements are counted by the documented destination class, with
  distinct person and document counts, and an unknown wording lands in
  ``unmapped`` (never a guessed class);
* the "zero ``to <Destination>`` birth place" check reads every surface the
  export offers (review statements, derived facts, the people CSV and GEDCOM
  ``2 PLAC``) and an absent surface is reported unmeasured, never clean;
* the replay verdict is the reused M064 provenance reading: CLEAN, DEGRADED
  (a served cache miss) or FAILED (abort/live request/missing provenance), and
  a DEGRADED or FAILED run prints its miss count while suppressing every
  measurement -- the slice contract says a degraded replay must never print a
  plausible corpus number;
* the printed report and the JSON report are deterministic, counts only and
  name-free (INV-05): no person name, document URL or unmapped raw wording.

Every fixture is built inline with SYNTHETIC_POOL names
(``scripts/scan_personal_data.py``) and ``example.invalid`` URLs.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path

import pytest

_SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent / "scripts" / "m062_emigration_census.py"
)

# SYNTHETIC_POOL vocabulary (INV-05).
_GIVEN = "ElSterbweidee"
_SURNAME = "Tannenfeld"
_GIVEN_2 = "Wilhelm"
_SURNAME_2 = "Gruneberg"

_URL_A = "https://example.invalid/doc-a.txt"
_URL_B = "https://example.invalid/doc-b.txt"


def _load_script():
    """Import the census by path without adding ``scripts/`` to sys.path."""
    spec = importlib.util.spec_from_file_location("m062_emigration_census", _SCRIPT_PATH)
    assert spec is not None, "m062_emigration_census.py must stay importable"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


census_script = _load_script()


# ---------------------------------------------------------------------------
# Synthetic review exports
# ---------------------------------------------------------------------------


def _statement(field, value, *, document_url=_URL_A, document="doc-a.txt",
               winner=True, statement_id="stmt-1"):
    return {
        "field": field,
        "value": value,
        "document_url": document_url,
        "document": document,
        "statement_id": statement_id,
        "stable_id": f"stable-{statement_id}",
        "winner": winner,
        "evidence": [{"evidence_text": "synthetic row", "note": None}],
    }


def _fact(field, value, *, document_url=_URL_A):
    return {
        "field": field,
        "value": value,
        "fact_id": f"P1/{field}",
        "stable_fact_id": f"stable-1/{field}",
        "document_url": document_url,
        "document": "doc-a.txt",
        "evidence_text": "synthetic row",
    }


def _person(person_id, *, statements=(), facts=(), given=_GIVEN, surname=_SURNAME):
    return {
        "id": person_id,
        "stable_id": f"stable-{person_id}",
        "primary_given": given,
        "primary_surname": surname,
        "given_names": [given],
        "surnames": [surname],
        "notes": [],
        "warnings": [],
        "sources": [],
        "facts": list(facts),
        "statements": list(statements),
    }


def _index(people, *, schema_version=2):
    return {
        "schema_version": schema_version,
        "subject": {"given": _GIVEN, "surname": _SURNAME},
        "documents_dir": "Synthetic_review_documents",
        "people": list(people),
        "relationships": [],
        "marriages": [],
        "documents": [
            {"url": _URL_A, "file": "doc-a.txt"},
            {"url": _URL_B, "file": "doc-b.txt"},
        ],
    }


def _write_index(directory: Path, index: dict, name: str = "Synthetic_review.json") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    return path


def _report(**overrides):
    """A runner ``--report-json`` payload; a clean replay unless overridden."""
    payload = {
        "exit": 0,
        "cache_hits": 120,
        "cache_misses": 0,
        "live_requests": 0,
        "search_log_live_request_lines": 0,
        "search_log": "search_log_20260101_000000.txt",
        "missed_samples": 0,
        "on_miss": "abort",
        "aborted": False,
        "misses_served": 0,
        "degraded": False,
    }
    payload.update(overrides)
    return payload


def _write_report(directory: Path, payload: dict, name: str = "m062_replay_provenance.json") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _write_people_csv(directory: Path, rows: list[dict], name: str) -> Path:
    path = directory / name
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["id", "birth_place"])
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def _write_gedcom(directory: Path, lines: list[str], name: str) -> Path:
    path = directory / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Destination classification
# ---------------------------------------------------------------------------


def test_classify_destination_maps_the_measured_classes():
    assert census_script.classify_destination("Canada") == "Canada"
    assert census_script.classify_destination("Kanada") == "Canada"
    assert census_script.classify_destination("Kaukasus") == "Caucasus"
    assert census_script.classify_destination("Caucasus") == "Caucasus"
    assert census_script.classify_destination("Amerika") == "America"
    assert census_script.classify_destination("South America") == "America"
    assert census_script.classify_destination("USA") == "USA"
    assert census_script.classify_destination("Vereinigte Staaten") == "USA"
    assert census_script.classify_destination("Sibirien") == "Siberia"
    assert census_script.classify_destination("Brasilien") == "Brazil"


def test_classify_destination_normalizes_case_space_and_trailing_period():
    assert census_script.classify_destination("  amERIka.  ") == "America"
    assert census_script.classify_destination("u.s.a.") == "USA"
    assert census_script.classify_destination("") == census_script.UNMAPPED_CLASS
    assert census_script.classify_destination("Argentinien") == census_script.UNMAPPED_CLASS


def test_class_map_only_names_measured_classes_and_unmapped_is_last():
    measured = set(census_script.MEASURED_CLASS_ORDER)
    assert measured == {
        "America", "Caucasus", "Canada", "USA", "Siberia", "Brazil",
    }
    assert census_script.CLASS_ORDER[-1] == census_script.UNMAPPED_CLASS
    assert census_script.CLASS_ORDER[:-1] == census_script.MEASURED_CLASS_ORDER
    assert set(census_script.DESTINATION_CLASS_MAP.values()) <= measured


def test_measured_class_distribution_pins_the_roadmap_reference():
    # The reference is the M062 roadmap's recorded corpus measurement; the
    # census prints it beside the replay's counts and never gates on it.
    assert census_script.MEASURED_CLASS_DISTRIBUTION == {
        "America": 97,
        "Caucasus": 14,
        "Canada": 12,
        "USA": 11,
        "Siberia": 6,
        "Brazil": 5,
    }
    assert census_script.MEASURED_CLASS_DISTRIBUTION_TOTAL == 145
    assert set(census_script.MEASURED_CLASS_DISTRIBUTION) == set(
        census_script.MEASURED_CLASS_ORDER
    )
    # The six named classes cannot exhaust the ~159 shaped-row total: the
    # residual is exactly what the unmapped bucket is for.
    assert (
        census_script.MEASURED_CLASS_DISTRIBUTION_TOTAL
        < census_script._DEFAULT_EXPECTED_TOTAL
    )


# ---------------------------------------------------------------------------
# The emigration census
# ---------------------------------------------------------------------------


def test_census_counts_statements_persons_and_documents_by_class():
    index = _index([
        _person("P1", statements=[
            _statement("emigration_destination", "Canada", winner=True,
                       statement_id="s1"),
        ], facts=[_fact("emigration_destination", "Canada")]),
        _person("P2", statements=[
            _statement("emigration_destination", "Canada", document_url=_URL_B,
                       document="doc-b.txt", winner=True, statement_id="s2"),
        ], facts=[_fact("emigration_destination", "Canada", document_url=_URL_B)],
            given=_GIVEN_2, surname=_SURNAME_2),
        _person("P3", statements=[
            _statement("emigration_destination", "Kaukasus", winner=True,
                       statement_id="s3"),
            _statement("emigration_destination", "Argentinien", document_url=_URL_B,
                       document="doc-b.txt", winner=False, statement_id="s4"),
        ]),
    ])
    result = census_script.emigration_census(index)

    assert result["statements"] == 4
    assert result["persons"] == 3
    assert result["documents"] == 2
    assert result["derived_facts"] == 2
    assert result["winner_statements"] == 3
    assert result["undocumented_statements"] == 0
    assert result["distinct_destinations"] == 3
    assert result["classes"]["Canada"] == {
        "statements": 2, "persons": 2, "documents": 2,
    }
    assert result["classes"]["Caucasus"] == {
        "statements": 1, "persons": 1, "documents": 1,
    }
    assert result["classes"][census_script.UNMAPPED_CLASS] == {
        "statements": 1, "persons": 1, "documents": 1,
    }
    assert result["unmapped_statements"] == 1
    assert result["classes"][census_script.UNMAPPED_CLASS]["statements"] == (
        result["unmapped_statements"]
    )


def test_census_deduplicates_one_person_and_counts_each_document():
    index = _index([
        _person("P1", statements=[
            _statement("emigration_destination", "Canada", document_url=_URL_A,
                       document="doc-a.txt", winner=True, statement_id="s1"),
            _statement("emigration_destination", "Kanada", document_url=_URL_B,
                       document="doc-b.txt", winner=False, statement_id="s2"),
        ]),
    ])
    result = census_script.emigration_census(index)
    assert result["statements"] == 2
    assert result["persons"] == 1
    assert result["documents"] == 2
    assert result["classes"]["Canada"] == {
        "statements": 2, "persons": 1, "documents": 2,
    }
    # Both spellings are distinct stated wordings (Canada/Kanada) even
    # though they classify to one class: distinct counts wordings, classes
    # count the reviewed mapping.
    assert result["distinct_destinations"] == 2


def test_census_ignores_every_other_statement_field():
    index = _index([
        _person("P1", statements=[
            _statement("birth_place", "Wittenberg"),
            _statement("death_place", "Siberia"),
            _statement("emigration_destination", "Siberia"),
        ]),
    ])
    result = census_script.emigration_census(index)
    assert result["statements"] == 1
    assert result["classes"]["Siberia"]["statements"] == 1


def test_census_reports_undocumented_statements():
    index = _index([
        _person("P1", statements=[
            _statement("emigration_destination", "Canada", document_url=None,
                       document=None),
        ]),
    ])
    result = census_script.emigration_census(index)
    assert result["statements"] == 1
    assert result["documents"] == 0
    assert result["undocumented_statements"] == 1
    assert result["classes"]["Canada"]["documents"] == 0


def test_census_zero_shape_has_every_class_present_with_zero():
    result = census_script.emigration_census(_index([_person("P1")]))
    assert result["statements"] == 0
    assert result["persons"] == 0
    assert result["documents"] == 0
    assert result["derived_facts"] == 0
    assert set(result["classes"]) == set(census_script.CLASS_ORDER)
    assert all(block["statements"] == 0 for block in result["classes"].values())


def test_census_tolerates_malformed_person_and_statement_entries():
    index = {
        "people": [
            "not-a-person",
            {"id": "P1", "statements": ["not-a-statement"], "facts": ["nope"]},
            {"id": "P2", "statements": [
                {"field": "emigration_destination", "value": None},
            ]},
        ],
    }
    result = census_script.emigration_census(index)
    assert result["statements"] == 1
    assert result["classes"][census_script.UNMAPPED_CLASS]["statements"] == 1


# ---------------------------------------------------------------------------
# The zero-birth-place check
# ---------------------------------------------------------------------------


def test_birth_place_leaks_clean_index_measures_the_review_surface_only():
    index = _index([
        _person("P1", statements=[_statement("birth_place", "Wittenberg")],
                facts=[_fact("birth_place", "Wittenberg")]),
    ])
    leaks = census_script.birth_place_leaks(index)
    assert leaks["surfaces"] == {
        "review_statements": 0, "review_facts": 0,
        "people_csv": 0, "gedcom_plac": 0,
    }
    assert leaks["total"] == 0
    assert leaks["surfaces_measured"] == ["review"]
    assert leaks["people_csv"]["measured"] is False
    assert leaks["gedcom_plac"]["measured"] is False


def test_birth_place_leaks_finds_statement_and_derived_fact():
    index = _index([
        _person("P1", statements=[
            _statement("birth_place", "to Canada"),
            _statement("emigration_destination", "Canada"),
        ], facts=[_fact("birth_place", "to Canada")]),
    ])
    leaks = census_script.birth_place_leaks(index)
    assert leaks["surfaces"]["review_statements"] == 1
    assert leaks["surfaces"]["review_facts"] == 1
    assert leaks["total"] == 2


def test_birth_place_leak_marker_is_word_bounded():
    """A place word containing 'to'/'nach' is not a migration remark."""
    index = _index([
        _person("P1", statements=[
            _statement("birth_place", "Toronto"),
            _statement("birth_place", "Nachod"),
        ]),
    ])
    leaks = census_script.birth_place_leaks(index)
    assert leaks["total"] == 0


def test_birth_place_leak_with_date_prefix_is_found():
    index = _index([
        _person("P1", statements=[_statement("birth_place", "1855 to Canada")]),
    ])
    assert census_script.birth_place_leaks(index)["total"] == 1


def test_birth_place_leaks_scans_the_people_csv(tmp_path):
    index_path = _write_index(tmp_path, _index([_person("P1")]))
    csv_path = _write_people_csv(
        tmp_path,
        [
            {"id": "P1", "birth_place": "Wittenberg"},
            {"id": "P2", "birth_place": "to Canada"},
        ],
        "Synthetic_people.csv",
    )
    index = census_script.load_review_index(index_path)
    leaks = census_script.birth_place_leaks(index, people_csv=csv_path)
    assert leaks["people_csv"]["measured"] is True
    assert leaks["people_csv"]["rows"] == 2
    assert leaks["surfaces"]["people_csv"] == 1
    assert leaks["total"] == 1
    assert "people_csv" in leaks["surfaces_measured"]


def test_birth_place_leaks_scans_only_gedcom_plac_values(tmp_path):
    gedcom_path = _write_gedcom(
        tmp_path,
        [
            "0 @I1@ INDI",
            "1 NAME {given} /{surname}/".format(given=_GIVEN, surname=_SURNAME),
            "1 BIRT",
            "2 PLAC Wittenberg",
            "1 EMIG",
            "2 TYPE Emigration to Canada",
            "2 PLAC to Canada",
            "2 NOTE children: {given} {surname} to Canada".format(
                given=_GIVEN, surname=_SURNAME),
            "0 @I2@ INDI",
            "1 BIRT",
            "2 PLAC Toronto",
        ],
        "Synthetic.ged",
    )
    index = _index([_person("P1")])
    leaks = census_script.birth_place_leaks(index, gedcom=gedcom_path)
    assert leaks["gedcom_plac"]["measured"] is True
    # Four PLAC values; only the leaked one counts. The EMIG TYPE and NOTE
    # legitimately carry the wording and are not PLAC.
    assert leaks["gedcom_plac"]["plac_values"] == 3
    assert leaks["surfaces"]["gedcom_plac"] == 1
    assert leaks["total"] == 1


def test_people_csv_without_birth_place_column_is_not_measured(tmp_path):
    path = tmp_path / "Synthetic_people.csv"
    path.write_text("id,notes\nP1,hello\n", encoding="utf-8")
    block = census_script._csv_birth_place_count(path)
    assert block["available"] is True
    assert block["measured"] is False
    assert block["leaks"] == 0


# ---------------------------------------------------------------------------
# Replay provenance
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload, expected",
    [
        (_report(), census_script.CLEAN),
        (_report(cache_misses=0, misses_served=0, degraded=False), census_script.CLEAN),
        (_report(cache_misses=4, misses_served=4, degraded=True,
                 on_miss="empty404"), census_script.DEGRADED),
        (_report(live_requests=1), census_script.FAILED),
        (_report(search_log_live_request_lines=1), census_script.FAILED),
        (_report(aborted=True, exit=1), census_script.FAILED),
        (_report(exit=1), census_script.FAILED),
    ],
)
def test_provenance_verdicts(payload, expected):
    provenance = census_script.provenance_from_report(payload)
    assert provenance.inconsistencies == ()
    assert provenance.verdict()[0] == expected


def test_missing_provenance_is_failed_not_a_census():
    provenance = census_script.load_provenance(report_json=None, report_log=None)
    verdict, failures = provenance.verdict()
    assert verdict == census_script.FAILED
    assert "provenance-incomplete" in failures


def test_degraded_flag_mismatch_is_refused():
    """The producer's own degraded flag contradicting its counts is not
    evidence in either direction."""
    provenance = census_script.provenance_from_report(
        _report(cache_misses=0, degraded=True)
    )
    assert provenance.inconsistencies == ("degraded-flag-mismatch",)
    assert provenance.verdict()[0] == census_script.FAILED
    assert "degraded-flag-mismatch" in provenance.verdict()[1]


def test_degraded_flag_absent_is_read_from_the_counts():
    payload = _report(cache_misses=2, misses_served=2)
    payload.pop("degraded")
    payload.pop("misses_served")
    provenance = census_script.provenance_from_report(payload)
    assert provenance.inconsistencies == ()
    assert provenance.verdict()[0] == census_script.DEGRADED


def test_provenance_from_stdout_reads_the_runner_lines():
    text = (
        "reexport_cache_only: exit=0\n"
        "reexport_cache_only: cache_hits=10 cache_misses=3 live_requests=0 "
        "(sentinel session)\n"
        "reexport_cache_only: search log search_log_20260101_000000.txt "
        "live-request lines=0\n"
    )
    provenance = census_script.provenance_from_stdout(text)
    assert provenance.inconsistencies == ()
    assert provenance.verdict()[0] == census_script.DEGRADED
    assert provenance.as_dict()["cache_misses"] == 3


# ---------------------------------------------------------------------------
# CLI end-to-end
# ---------------------------------------------------------------------------


def _clean_export(tmp_path: Path) -> Path:
    index = _index([
        _person("P1", statements=[
            _statement("emigration_destination", "Canada"),
            _statement("birth_place", "Wittenberg", statement_id="s2"),
        ], facts=[_fact("emigration_destination", "Canada")]),
    ])
    _write_index(tmp_path, index)
    _write_report(tmp_path, _report())
    return tmp_path


def test_main_clean_replay_prints_the_distribution_and_passes(tmp_path, capsys):
    export = _clean_export(tmp_path)
    rc = census_script.main(["--export-dir", str(export)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "m062 emigration census -- counts only (INV-05)" in out
    assert "replay: verdict=CLEAN" in out
    assert "emigration: statements=1 persons=1 documents=1 derived_facts=1" in out
    assert "emigration class Canada: statements=1 persons=1 documents=1" in out
    assert "emigration class unmapped: statements=0" in out
    assert "birth_place_leaks: review_statements=0 review_facts=0" in out
    assert "total=0" in out
    assert "checks: birth_place_leaks_zero=true" in out
    assert "all_checks_true=true" in out
    # Name-free: the synthetic person, the URL and the raw index filename
    # never appear in the report.
    assert _GIVEN not in out and _SURNAME not in out
    assert "example.invalid" not in out
    assert "Synthetic_review.json" not in out


def test_main_degraded_replay_prints_miss_count_and_suppresses_measurements(
    tmp_path, capsys
):
    index = _index([
        _person("P1", statements=[_statement("emigration_destination", "Canada")]),
    ])
    _write_index(tmp_path, index)
    _write_report(tmp_path, _report(
        cache_misses=7, misses_served=7, degraded=True, on_miss="empty404"))
    rc = census_script.main(["--export-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == census_script.EXIT_DEGRADED
    assert "replay: verdict=DEGRADED" in out
    assert "cache_misses=7" in out
    assert "replay degraded: 7 cache miss(es) served" in out
    assert "emigration: suppressed (reason=replay-degraded)" in out
    assert "birth_place_leaks: suppressed" in out
    # No distribution that could read as a corpus figure.
    assert "emigration class" not in out
    assert "expected_class_reference" not in out
    assert "class_delta_vs_reference" not in out
    assert "America" not in out and "Canada" not in out


def test_main_failed_replay_suppresses_measurements(tmp_path, capsys):
    _write_index(tmp_path, _index([
        _person("P1", statements=[_statement("emigration_destination", "Canada")]),
    ]))
    _write_report(tmp_path, _report(live_requests=1))
    rc = census_script.main(["--export-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == census_script.EXIT_CHECK_FAILED
    assert "replay: verdict=FAILED" in out
    assert "live-requests" in out
    assert "emigration: suppressed (reason=replay-failed)" in out
    assert "emigration class" not in out


def test_main_birth_place_leak_fails_the_check(tmp_path, capsys):
    _write_index(tmp_path, _index([
        _person("P1", statements=[_statement("birth_place", "to Canada")]),
    ]))
    _write_report(tmp_path, _report())
    rc = census_script.main(["--export-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == census_script.EXIT_CHECK_FAILED
    assert "checks_failed=birth_place_leaks_zero" in out
    assert "all_checks_true=false" in out


def test_main_expected_total_is_reported_not_gated(tmp_path, capsys):
    index = _index([
        _person("P1", statements=[
            _statement("emigration_destination", "Canada", statement_id="s1"),
            _statement("emigration_destination", "Kaukasus", statement_id="s2"),
            _statement("emigration_destination", "USA", statement_id="s3"),
        ]),
    ])
    _write_index(tmp_path, index)
    _write_report(tmp_path, _report())
    rc = census_script.main([
        "--export-dir", str(tmp_path), "--expected-total", "2",
    ])
    out = capsys.readouterr().out
    assert rc == 0
    assert "expected=2 measured=3 delta=+1" in out
    assert "all_checks_true=true" in out


def test_main_discovers_the_people_csv_and_gedcom_beside_the_index(tmp_path, capsys):
    index = _index([_person("P1")])
    _write_index(tmp_path, index, name="Synthetic_review.json")
    _write_report(tmp_path, _report())
    _write_people_csv(tmp_path, [{"id": "P1", "birth_place": "Toronto"}],
                      "Synthetic_people.csv")
    _write_gedcom(tmp_path, ["1 BIRT", "2 PLAC Wittenberg"], "Synthetic.ged")
    rc = census_script.main(["--export-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "birth_place_leaks surfaces: review,people_csv,gedcom_plac" in out
    assert "people_csv=0 gedcom_plac=0" in out


def test_main_defaults_to_the_documented_provenance_filename(tmp_path, capsys):
    _write_index(tmp_path, _index([_person("P1")]))
    _write_report(tmp_path, _report(), name="m062_replay_provenance.json")
    rc = census_script.main(["--export-dir", str(tmp_path)])
    assert rc == 0
    assert "replay: verdict=CLEAN" in capsys.readouterr().out


def test_main_without_provenance_is_failed_and_suppressed(tmp_path, capsys):
    _write_index(tmp_path, _index([_person("P1")]))
    rc = census_script.main(["--export-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == census_script.EXIT_CHECK_FAILED
    assert "replay: verdict=FAILED" in out
    assert "provenance-incomplete" in out
    assert "emigration: suppressed (reason=replay-failed)" in out


def test_main_missing_review_index_is_bad_input(tmp_path, capsys):
    _write_report(tmp_path, _report())
    rc = census_script.main(["--export-dir", str(tmp_path)])
    captured = capsys.readouterr()
    assert rc == census_script.EXIT_BAD_INPUT
    assert "BAD INPUT" in captured.err
    assert "no *_review.json" in captured.err


def test_main_multiple_review_indexes_is_bad_input(tmp_path, capsys):
    _write_index(tmp_path, _index([_person("P1")]), name="Synthetic_review.json")
    _write_index(tmp_path, _index([_person("P1")]), name="Other_review.json")
    rc = census_script.main(["--export-dir", str(tmp_path)])
    assert rc == census_script.EXIT_BAD_INPUT
    assert "found 2" in capsys.readouterr().err


def test_main_replay_json_and_log_are_alternatives(tmp_path):
    _write_index(tmp_path, _index([_person("P1")]))
    with pytest.raises(SystemExit) as excinfo:
        census_script.main([
            "--export-dir", str(tmp_path),
            "--replay-json", str(tmp_path / "r.json"),
            "--replay-log", str(tmp_path / "r.log"),
        ])
    assert excinfo.value.code == 2


def test_main_reports_the_class_reference_and_delta_but_never_gates(tmp_path, capsys):
    index = _index([
        _person("P1", statements=[
            _statement("emigration_destination", "Canada", statement_id="s1"),
            _statement("emigration_destination", "Kanada", statement_id="s2"),
        ]),
    ])
    _write_index(tmp_path, index)
    _write_report(tmp_path, _report())
    rc = census_script.main(["--export-dir", str(tmp_path)])
    out = capsys.readouterr().out
    # Canada and Kanada are two wordings of one class: 2 statements there.
    assert rc == 0
    assert (
        "expected_class_reference: America=97 Caucasus=14 Canada=12 USA=11 "
        "Siberia=6 Brazil=5 named_total=145" in out
    )
    assert (
        "class_delta_vs_reference: America=-97 Caucasus=-14 Canada=-10 "
        "USA=-11 Siberia=-6 Brazil=-5 unmapped=0 (informational)" in out
    )
    # The delta is information: the check and exit stay green.
    assert "all_checks_true=true" in out


def test_main_json_clean_carries_the_class_reference(tmp_path, capsys):
    _clean_export(tmp_path)
    rc = census_script.main(["--export-dir", str(tmp_path), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["expected"]["class_reference"] == {
        "America": 97,
        "Caucasus": 14,
        "Canada": 12,
        "USA": 11,
        "Siberia": 6,
        "Brazil": 5,
    }
    assert payload["expected"]["class_reference_total"] == 145


def test_main_json_mode_suppresses_measurements_on_degraded(tmp_path, capsys):
    _write_index(tmp_path, _index([
        _person("P1", statements=[_statement("emigration_destination", "Canada")]),
    ]))
    _write_report(tmp_path, _report(
        cache_misses=2, misses_served=2, degraded=True, on_miss="empty404"))
    rc = census_script.main(["--export-dir", str(tmp_path), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == census_script.EXIT_DEGRADED
    assert payload["replay"]["verdict"] == "DEGRADED"
    assert payload["replay"]["cache_misses"] == 2
    assert payload["emigration"] is None
    assert payload["birth_place_leaks"] is None
    assert payload["checks"] == {}
    assert payload["checks_applied"] is False
    assert payload["checks_not_applied_reason"] == "replay-degraded"


def test_main_json_clean_carries_the_distribution(tmp_path, capsys):
    _clean_export(tmp_path)
    rc = census_script.main(["--export-dir", str(tmp_path), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["checks_applied"] is True
    assert payload["checks"] == {"birth_place_leaks_zero": True}
    assert payload["emigration"]["classes"]["Canada"]["statements"] == 1
    assert payload["birth_place_leaks"]["total"] == 0
    assert payload["expected"]["measured_total"] == 1


def test_main_write_json_round_trips_and_stays_name_free(tmp_path, capsys):
    _clean_export(tmp_path)
    target = tmp_path / "census.json"
    rc = census_script.main([
        "--export-dir", str(tmp_path), "--write-json", str(target),
    ])
    assert rc == 0
    capsys.readouterr()
    text = target.read_text(encoding="utf-8")
    payload = json.loads(text)
    assert payload["replay"]["verdict"] == "CLEAN"
    assert _GIVEN not in text and _SURNAME not in text
    assert "example.invalid" not in text


def test_main_unreadable_provenance_json_is_bad_input(tmp_path, capsys):
    _write_index(tmp_path, _index([_person("P1")]))
    bad = tmp_path / "bad.json"
    bad.write_text("not json", encoding="utf-8")
    rc = census_script.main([
        "--export-dir", str(tmp_path), "--replay-json", str(bad),
    ])
    assert rc == census_script.EXIT_BAD_INPUT
    assert "BAD INPUT" in capsys.readouterr().err


def test_main_index_without_people_list_is_bad_input(tmp_path, capsys):
    path = tmp_path / "Synthetic_review.json"
    path.write_text(json.dumps({"schema_version": 2}), encoding="utf-8")
    _write_report(tmp_path, _report())
    rc = census_script.main(["--export-dir", str(tmp_path)])
    assert rc == census_script.EXIT_BAD_INPUT
    assert "no people list" in capsys.readouterr().err


def test_main_missing_export_dir_is_bad_input(tmp_path, capsys):
    with pytest.raises(SystemExit) as excinfo:
        census_script.main(["--export-dir", str(tmp_path / "absent")])
    assert excinfo.value.code == 2
    assert "export directory not found" in capsys.readouterr().err


def test_main_review_index_override_selects_among_several(tmp_path, capsys):
    """Two exports in one directory: the refusal is bypassed by naming one."""
    _write_index(tmp_path, _index([_person("P1")]), name="Synthetic_review.json")
    _write_index(tmp_path, _index([]), name="Other_review.json")
    _write_report(tmp_path, _report())
    rc = census_script.main([
        "--export-dir", str(tmp_path),
        "--review-index", str(tmp_path / "Synthetic_review.json"),
    ])
    out = capsys.readouterr().out
    assert rc == 0
    assert "index: schema=2 people=1" in out


def test_main_unreadable_people_csv_is_bad_input(tmp_path, capsys):
    _write_index(tmp_path, _index([_person("P1")]))
    _write_report(tmp_path, _report())
    rc = census_script.main([
        "--export-dir", str(tmp_path),
        "--people-csv", str(tmp_path / "absent.csv"),
    ])
    assert rc == census_script.EXIT_BAD_INPUT
    assert "cannot read the people CSV" in capsys.readouterr().err


def test_main_unreadable_gedcom_is_bad_input(tmp_path, capsys):
    _write_index(tmp_path, _index([_person("P1")]))
    _write_report(tmp_path, _report())
    rc = census_script.main([
        "--export-dir", str(tmp_path),
        "--gedcom", str(tmp_path / "absent.ged"),
    ])
    assert rc == census_script.EXIT_BAD_INPUT
    assert "cannot read the GEDCOM" in capsys.readouterr().err


def test_main_unwritable_write_json_is_bad_input(tmp_path, capsys):
    _clean_export(tmp_path)
    target = tmp_path / "a-directory"
    target.mkdir()
    rc = census_script.main([
        "--export-dir", str(tmp_path), "--write-json", str(target),
    ])
    assert rc == census_script.EXIT_BAD_INPUT
    assert "cannot write --write-json" in capsys.readouterr().err


def test_main_sibling_instrument_import_failure_is_bad_input(
    tmp_path, capsys, monkeypatch
):
    """A checkout that cannot load the reused provenance instrument is bad
    input, never a measured red (the M064 could-not-measure convention)."""
    _write_index(tmp_path, _index([_person("P1")]))
    _write_report(tmp_path, _report())

    def _boom():
        raise ImportError("provenance instrument unavailable")

    monkeypatch.setattr(census_script, "_provenance_module", _boom)
    rc = census_script.main(["--export-dir", str(tmp_path)])
    assert rc == census_script.EXIT_BAD_INPUT
    assert "BAD INPUT" in capsys.readouterr().err
