"""Tests for the M081/S03 acceptance census
(``scripts/m081_acceptance_census.py``).

The census is the milestone's closing instrument, so these tests pin its
*measurement contract*, not a conclusion:

* the replay provenance becomes a three-way verdict (CLEAN / DEGRADED /
  FAILED) and a degraded or failed replay never applies the gates;
* a synthetic Neu Arcis cluster that folds to one FAM with the children passes
  every cluster gate, while a split cluster (two mother nodes / two FAMs) and
  an inferred son-mother pair fail the specific gate that names them;
* each E1-E6 counter reports its zero case and its positive case;
* the non-regression baseline is selected name-free and an over-baseline
  counter fails the export gate;
* the report is deterministic and INV-05-safe -- no person name, place, URL or
  subject-bearing filename appears in it.

Fixtures are synthetic-pool names only (``scripts/scan_personal_data.py``'s
``SYNTHETIC_POOL``); the cluster is driven through the ``build_cluster_census``
parameters with a synthetic surname pair that the shipped variant table folds
together (``Steinmark``/``Steynmark``), so the sanctioned real constants are
never needed and no real name enters a fixture. Every export is written to
``tmp_path``.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

_SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent / "scripts" / "m081_acceptance_census.py"
)

# Synthetic-pool names (SYNTHETIC_POOL): every fixture uses these.
_FATHER_SURNAME = "Rehberg"
_GRANDMOTHER_SURNAME = "Quellenfeld"
_GRANDFATHER_GIVEN = "Gustav"
_FATHER_GIVEN = "Peter"
_MOTHER_GIVEN = "Rosina"
_MOTHER_SURNAME_B = "Steinmark"
_MOTHER_SURNAME_A = "Steynmark"
_CHILD_A_GIVEN = "Christiana"
_CHILD_B_GIVEN = "Gottlieb"
_PLACE_NEVER_PRINTED = "Musterstadt"

# Synthetic cluster specifiers (the two spellings fold in the shipped table).


def _patch_cluster(monkeypatch):
    """Drive ``main``'s default cluster specifiers onto the synthetic pair.

    ``main`` reads ``_SURNAME_A``/``_SURNAME_B`` at call time, so patching the
    module globals exercises the production wiring with a fixture that carries
    no real surname."""
    monkeypatch.setattr(MODULE, "_SURNAME_A", _MOTHER_SURNAME_A)
    monkeypatch.setattr(MODULE, "_SURNAME_B", _MOTHER_SURNAME_B)


def _load_script():
    """Import the driver by path and register it before execution.

    The module declares dataclasses, so it must be in ``sys.modules`` while it
    executes (dataclasses resolves annotations through
    ``sys.modules[cls.__module__]``)."""
    spec = importlib.util.spec_from_file_location(
        "m081_acceptance_census", _SCRIPT_PATH
    )
    assert spec is not None, "m081_acceptance_census.py must stay importable"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


MODULE = _load_script()


# ---------------------------------------------------------------------------
# GEDCOM fixture builders
# ---------------------------------------------------------------------------


def _indi(xref, name, sex="", birth=None, death=None, fams=(), famc=(), notes=()):
    lines = [f"0 {xref} INDI", f"1 NAME {name}"]
    if sex:
        lines.append(f"1 SEX {sex}")
    if birth is not None:
        lines += ["1 BIRT", f"2 DATE {birth}"]
    if death is not None:
        lines += ["1 DEAT", f"2 DATE {death}"]
    for fam in famc:
        lines.append(f"1 FAMC {fam}")
    for fam in fams:
        lines.append(f"1 FAMS {fam}")
    for note in notes:
        lines.append(f"1 NOTE {note}")
    return "\n".join(lines)


def _fam(xref, husb=None, wife=None, children=()):
    lines = [f"0 {xref} FAM"]
    if husb:
        lines.append(f"1 HUSB {husb}")
    if wife:
        lines.append(f"1 WIFE {wife}")
    for child in children:
        lines.append(f"1 CHIL {child}")
    return "\n".join(lines)


def _gedcom(*records: str) -> str:
    header = (
        "0 HEAD\n"
        "1 SOUR odessa_tool\n"
        "2 NAME odessa_tool\n"
        "1 GEDC\n"
        "2 VERS 5.5.1\n"
        "2 FORM LINEAGE-LINKED\n"
        "1 CHAR UTF-8"
    )
    return "\n".join([header, *records, "0 TRLR"]) + "\n"


def _cluster_gedcom(
    *, split=False, two_fams=False, inferred=False, residual=False,
) -> str:
    """A synthetic Neu Arcis cluster.

    ``split``     -- the mother is exported twice, once per surname spelling.
    ``two_fams``  -- one mother node but the couple's FAM and a mother-only FAM.
    ``inferred``  -- an extra FAM pairs the father with his own mother.
    ``residual``  -- the measured INV-02 residue: the mother is also the WIFE
                     on two more FAMs whose husbands carry no distinguishing
                     data, each with one child.
    """
    records = [
        _indi(
            "@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/", sex="M", birth=1844,
            fams=("@F1@",), famc=("@F9@",),
        ),
        _indi(
            "@I2@", f"{_MOTHER_GIVEN} /{_GRANDMOTHER_SURNAME}/", sex="F", birth=1810,
            fams=("@F9@",),
        ),
        _indi(
            "@I3@", f"{_GRANDFATHER_GIVEN} /{_FATHER_SURNAME}/", sex="M", birth=1810,
            fams=("@F9@",),
        ),
        _indi(
            "@I4@", f"{_MOTHER_GIVEN} /{_MOTHER_SURNAME_A}/", sex="F", birth=1845,
            fams=("@F1@",), notes=(
                f"Also seen as: {_MOTHER_GIVEN} {_MOTHER_SURNAME_B}, "
                f"{_MOTHER_GIVEN} {_MOTHER_SURNAME_A}",
            ),
        ),
        _indi(
            "@I5@", f"{_CHILD_A_GIVEN} /{_FATHER_SURNAME}/", birth=1872,
            famc=("@F1@",),
        ),
        _indi(
            "@I6@", f"{_CHILD_B_GIVEN} /{_FATHER_SURNAME}/", birth=1874,
            famc=("@F1@",),
        ),
        _fam("@F1@", husb="@I1@", wife="@I4@", children=("@I5@", "@I6@")),
        _fam("@F9@", husb="@I3@", wife="@I2@", children=("@I1@",)),
    ]
    if split:
        records[3] = _indi(
            "@I4@", f"{_MOTHER_GIVEN} /{_MOTHER_SURNAME_A}/", sex="F", birth=1845,
            fams=("@F1@",),
        )
        records.append(
            _indi(
                "@I7@", f"Rosine /{_MOTHER_SURNAME_B}/", sex="F", birth=1845,
                fams=("@F2@",),
            )
        )
        records.append(_fam("@F2@", wife="@I7@", children=("@I5@",)))
    if two_fams:
        records += [
            _indi(
                "@I12@", f"{_CHILD_B_GIVEN} /{_FATHER_SURNAME}/", birth=1878,
                famc=("@F3@",),
            ),
            _fam("@F3@", wife="@I4@", children=("@I12@",)),
        ]
    if inferred:
        records.append(_fam("@F4@", husb="@I1@", wife="@I2@"))
    if residual:
        records += [
            _indi("@I8@", f"Michael /{_FATHER_SURNAME}/", sex="M", fams=("@F5@",)),
            _indi("@I9@", f"Christoph /{_FATHER_SURNAME}/", sex="M", fams=("@F6@",)),
            _indi("@I10@", f"Wilhelm /{_FATHER_SURNAME}/", birth=1906, famc=("@F5@",)),
            _indi("@I11@", f"Juliana /{_FATHER_SURNAME}/", birth=1865, famc=("@F6@",)),
            _fam("@F5@", husb="@I8@", wife="@I4@", children=("@I10@",)),
            _fam("@F6@", husb="@I9@", wife="@I4@", children=("@I11@",)),
        ]
    return _gedcom(*records)


def _write_export(directory: Path, gedcom_text: str, report: dict | None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "Base_blood_spouse_parents_closure.ged").write_text(
        gedcom_text, encoding="utf-8"
    )
    if report is not None:
        (directory / "report_Base.json").write_text(
            json.dumps(report), encoding="utf-8"
        )
    return directory


# A synthetic pool subject (Rosina/Steynmark live in the fixtures above) whose
# digest is NOT one of the committed corpora: main-level tests patch the
# baseline tables onto this digest, so the auto-selection wiring runs without
# any real subject name in a tracked file.
_SYNTH_SUBJECT = (_MOTHER_GIVEN, _MOTHER_SURNAME_A)
_SYNTH_DIGEST = hashlib.sha1(
    f"{_MOTHER_GIVEN.casefold()}|{_MOTHER_SURNAME_A.casefold()}".encode()
).hexdigest()[:12]


def _with_review_index(directory: Path) -> Path:
    """Write the review index a real replay export carries, naming the
    synthetic subject."""
    (directory / "Base_review.json").write_text(
        json.dumps({
            "schema_version": 2,
            "subject": {"given": _SYNTH_SUBJECT[0], "surname": _SYNTH_SUBJECT[1]},
        }),
        encoding="utf-8",
    )
    return directory


def _patch_documented_digests(
    monkeypatch, baseline: dict | None = None, cluster: dict | None = None,
) -> None:
    """Point the module's committed tables at the synthetic subject digest,
    so an auto-selected main() run exercises real wiring name-free."""
    monkeypatch.setattr(MODULE, "BASELINE", {
        **MODULE.BASELINE, _SYNTH_DIGEST: baseline or {
            "e2": 0, "e3": 0, "e4": 0, "e5": 4,
            "e6_name_birth": 2, "e6_duplicate_stid": 0,
        },
    })
    monkeypatch.setattr(MODULE, "CLUSTER_BASELINE", {
        **MODULE.CLUSTER_BASELINE, _SYNTH_DIGEST: cluster or {
            "children_off_couple_allowed": 0,
        },
    })


_CLEAN_REPORT = {
    "exit": 0,
    "cache_hits": 100,
    "cache_misses": 0,
    "live_requests": 0,
    "search_log_live_request_lines": 0,
    "search_log": "search_log_20261206_000000.txt",
    "degraded": False,
}


def _cluster(directory: Path, **kwargs):
    export = MODULE.discover_export(directory)
    gad = MODULE.read_gedcom(export.gedcom)
    return MODULE.build_cluster_census(
        gad, _MOTHER_SURNAME_A, _MOTHER_SURNAME_B, **kwargs
    )


# ---------------------------------------------------------------------------
# Cluster gates
# ---------------------------------------------------------------------------


def test_folded_one_fam_cluster_passes_every_gate(tmp_path):
    directory = _write_export(tmp_path / "export", _cluster_gedcom(), _CLEAN_REPORT)
    cluster = _cluster(directory)

    assert cluster["mother_nodes"] == 1
    assert cluster["mother_given_in_variant"] is True
    assert cluster["mother_also_seen"] is True
    assert cluster["father_candidates"] == 1
    assert cluster["father_id"] == "@I1@"
    assert cluster["couple_fams"] == 1
    assert cluster["couple_fam_id"] == "@F1@"
    assert cluster["couple_fam_children"] == 2
    assert cluster["cluster_fams"] == 1
    assert cluster["children_total"] == 2
    assert cluster["children_on_couple_fam"] == 2
    assert cluster["inferred_spouse_pair_fams"] == 0
    assert cluster["duplicate_child_groups"] == 0
    assert all(MODULE.evaluate_cluster(cluster).values())


def test_split_mother_fails_single_node(tmp_path):
    directory = _write_export(
        tmp_path / "export", _cluster_gedcom(split=True), _CLEAN_REPORT
    )
    cluster = _cluster(directory)
    checks = MODULE.evaluate_cluster(cluster)

    assert cluster["mother_nodes"] == 2
    assert checks["mother_single_node"] is False
    # The one-FAM contract is about the {father, mother} pair, so the second
    # mother node does not manufacture a second couple FAM.
    assert cluster["father_candidates"] == 1
    assert cluster["couple_fams"] == 1
    assert checks["couple_fam_unique"] is True


def test_extra_mother_fam_leaves_a_child_off_the_couple_fam(tmp_path):
    directory = _write_export(
        tmp_path / "export", _cluster_gedcom(two_fams=True), _CLEAN_REPORT
    )
    cluster = _cluster(directory)
    checks = MODULE.evaluate_cluster(cluster)

    assert cluster["mother_nodes"] == 1
    assert cluster["father_candidates"] == 1
    assert cluster["couple_fams"] == 1
    assert cluster["cluster_fams"] == 2
    assert checks["couple_fam_unique"] is True
    assert cluster["children_off_couple_fam"] == 1
    assert checks["children_carried_by_couple_fam"] is False


def test_inferred_son_mother_fam_fails(tmp_path):
    directory = _write_export(
        tmp_path / "export", _cluster_gedcom(inferred=True), _CLEAN_REPORT
    )
    cluster = _cluster(directory)
    checks = MODULE.evaluate_cluster(cluster)

    assert cluster["inferred_spouse_pair_fams"] == 1
    assert checks["no_inferred_spouse_pair"] is False


def test_missing_also_seen_note_fails(tmp_path):
    # The mother folds to one node but carries no "Also seen as" note.
    text = _gedcom(
        _indi("@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/", sex="M", birth=1844,
              fams=("@F1@",)),
        _indi("@I2@", f"{_MOTHER_GIVEN} /{_MOTHER_SURNAME_A}/", sex="F", birth=1845,
              fams=("@F1@",)),
        _indi("@I3@", f"{_CHILD_A_GIVEN} /{_FATHER_SURNAME}/", birth=1872,
              famc=("@F1@",)),
        _fam("@F1@", husb="@I1@", wife="@I2@", children=("@I3@",)),
    )
    directory = _write_export(tmp_path / "export", text, _CLEAN_REPORT)
    cluster = _cluster(directory)
    checks = MODULE.evaluate_cluster(cluster)

    assert cluster["mother_nodes"] == 1
    assert cluster["mother_also_seen"] is False
    assert checks["mother_also_seen"] is False


def test_duplicate_named_variant_child_fails(tmp_path):
    # Two children with the Christiana/Christina variant and the same birth
    # year are one identity split across two nodes.
    text = _gedcom(
        _indi("@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/", sex="M", birth=1844,
              fams=("@F1@",)),
        _indi("@I2@", f"{_MOTHER_GIVEN} /{_MOTHER_SURNAME_A}/", sex="F", birth=1845,
              fams=("@F1@",)),
        _indi("@I3@", f"{_CHILD_A_GIVEN} /{_FATHER_SURNAME}/", birth=1872,
              famc=("@F1@",)),
        _indi("@I4@", "Christina /Rehberg/", birth=1872, famc=("@F1@",)),
        _fam("@F1@", husb="@I1@", wife="@I2@", children=("@I3@", "@I4@")),
    )
    directory = _write_export(tmp_path / "export", text, _CLEAN_REPORT)
    cluster = _cluster(directory)
    checks = MODULE.evaluate_cluster(cluster)

    assert cluster["duplicate_child_groups"] == 1
    assert cluster["duplicate_named_variant_groups"] == 1
    assert checks["no_duplicate_given_variant"] is False


# ---------------------------------------------------------------------------
# The measured residue: more than one couple FAM (M081/S03 remediation)
# ---------------------------------------------------------------------------


def test_children_on_couple_fam_counts_the_child_carrying_fam(tmp_path):
    """The father is the mother's ``Peter`` husband, so the residue does not
    turn into extra couple FAMs: exactly one FAM pairs Peter with the mother,
    and the two children of the mother's other marriages are the measured
    off-FAM residue."""
    directory = _write_export(
        tmp_path / "export", _cluster_gedcom(residual=True), _CLEAN_REPORT
    )
    cluster = _cluster(directory)

    assert cluster["mother_husbands"] == 3
    assert cluster["father_candidates"] == 1
    assert cluster["father_id"] == "@I1@"
    assert cluster["couple_fams"] == 1
    assert cluster["couple_fam_id"] == "@F1@"
    assert cluster["couple_fam_children"] == 2
    assert cluster["children_total"] == 4
    assert cluster["children_on_couple_fam"] == 2
    assert cluster["children_off_couple_fam"] == 2


def test_cluster_baseline_ceilings_gate_the_documented_residue(tmp_path):
    directory = _write_export(
        tmp_path / "export", _cluster_gedcom(residual=True), _CLEAN_REPORT
    )
    cluster = _cluster(directory)
    baseline = {"children_off_couple_allowed": 2}

    checks = MODULE.evaluate_cluster(cluster, baseline)
    assert all(checks.values()), checks
    # The structural gates stay absolute under a residue ceiling.
    for strict in ("father_unique", "couple_fam_unique"):
        assert checks[strict] is True

    worse = dict(cluster)
    worse["children_off_couple_fam"] = 3
    checks = MODULE.evaluate_cluster(worse, baseline)
    assert checks["children_carried_by_couple_fam"] is False
    assert checks["father_unique"] is True


def test_cluster_baseline_does_not_relax_the_absolute_structural_gates(tmp_path):
    """A ceiling never excuses a grandmother-as-mother FAM, two mother nodes,
    a duplicate child identity, or a couple FAM with no children."""
    directory = _write_export(
        tmp_path / "export",
        _cluster_gedcom(inferred=True, residual=True),
        _CLEAN_REPORT,
    )
    cluster = _cluster(directory)
    baseline = {"children_off_couple_allowed": 2}
    checks = MODULE.evaluate_cluster(cluster, baseline)
    assert checks["no_inferred_spouse_pair"] is False
    assert checks["mother_single_node"] is True


def test_cluster_baseline_ships_both_profiles_with_the_ceiling_keys():
    for digest in MODULE.CLUSTER_BASELINE:
        assert set(MODULE.CLUSTER_BASELINE[digest]) == {
            "children_off_couple_allowed",
        }
    # A 12-hex digest only -- a name-bearing key would carry personal data
    # (INV-05).
    assert re.fullmatch(r"[0-9a-f]{12}", next(iter(MODULE.CLUSTER_BASELINE)))


# ---------------------------------------------------------------------------
# E1-E6 counters: zero cases and positive cases
# ---------------------------------------------------------------------------


def _read(gadcom_text: str, tmp_path: Path):
    path = tmp_path / "fixture.ged"
    path.write_text(gadcom_text, encoding="utf-8")
    return MODULE.read_gedcom(path), path


def test_e1_remark_name_zero_and_positive(tmp_path):
    clean, _ = _read(
        _gedcom(_indi("@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/")), tmp_path
    )
    assert MODULE.e1_remark_names(clean)["count"] == 0

    flagged, _ = _read(
        _gedcom(_indi("@I1@", f"d. in Krasna /{_FATHER_SURNAME}/")), tmp_path
    )
    result = MODULE.e1_remark_names(flagged)
    assert result["count"] == 1
    assert result["ids"] == ["@I1@"]


def test_e2_death_before_birth_zero_and_positive(tmp_path):
    clean, _ = _read(
        _gedcom(_indi("@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/",
                      birth=1900, death=1950)),
        tmp_path,
    )
    assert MODULE.e2_death_before_birth(clean)["count"] == 0

    flagged, _ = _read(
        _gedcom(_indi("@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/",
                      birth=1900, death=1890)),
        tmp_path,
    )
    result = MODULE.e2_death_before_birth(flagged)
    assert result["count"] == 1
    assert result["cases"] == [("@I1@", 1900, 1890)]


def test_e3_sex_role_conflict_zero_and_positive(tmp_path):
    clean, _ = _read(
        _gedcom(
            _indi("@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/", sex="M"),
            _indi("@I2@", f"{_MOTHER_GIVEN} /{_MOTHER_SURNAME_A}/", sex="F"),
            _fam("@F1@", husb="@I1@", wife="@I2@"),
        ),
        tmp_path,
    )
    assert MODULE.e3_sex_role_conflicts(clean)["count"] == 0

    flagged, _ = _read(
        _gedcom(
            _indi("@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/", sex="M"),
            _indi("@I2@", f"{_MOTHER_GIVEN} /{_MOTHER_SURNAME_A}/", sex="M"),
            _fam("@F1@", husb="@I1@", wife="@I2@"),
        ),
        tmp_path,
    )
    result = MODULE.e3_sex_role_conflicts(flagged)
    assert result["count"] == 1
    assert result["cases"] == [("@F1@", "WIFE", "@I2@", "M")]


def test_e4_gap_le_zero_zero_and_positive(tmp_path):
    clean, _ = _read(
        _gedcom(
            _indi("@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/", birth=1850),
            _indi("@I2@", f"{_CHILD_A_GIVEN} /{_FATHER_SURNAME}/", birth=1880),
            _fam("@F1@", husb="@I1@", children=("@I2@",)),
        ),
        tmp_path,
    )
    assert MODULE.e4_gap_le_zero(clean)["count"] == 0

    flagged, _ = _read(
        _gedcom(
            _indi("@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/", birth=1880),
            _indi("@I2@", f"{_CHILD_A_GIVEN} /{_FATHER_SURNAME}/", birth=1880),
            _fam("@F1@", husb="@I1@", children=("@I2@",)),
        ),
        tmp_path,
    )
    result = MODULE.e4_gap_le_zero(flagged)
    assert result["count"] == 1
    assert result["cases"] == [("@F1@", "@I1@", "@I2@", 0)]


def test_e4_counts_self_parent_edge(tmp_path):
    flagged, _ = _read(
        _gedcom(
            _indi("@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/", birth=1880,
                  fams=("@F1@",)),
            _fam("@F1@", husb="@I1@", children=("@I1@",)),
        ),
        tmp_path,
    )
    result = MODULE.e4_gap_le_zero(flagged)
    assert result["count"] == 1
    assert result["cases"] == [("@F1@", "@I1@", "@I1@", 0)]


def test_e5_max_fams_zero_and_positive(tmp_path):
    clean, _ = _read(
        _gedcom(_indi("@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/",
                      fams=("@F1@",))),
        tmp_path,
    )
    assert MODULE.e5_max_fams(clean)["max"] == 1

    flagged, _ = _read(
        _gedcom(_indi("@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/",
                      fams=("@F1@", "@F2@", "@F3@"))),
        tmp_path,
    )
    result = MODULE.e5_max_fams(flagged)
    assert result["max"] == 3
    assert result["ids"] == ["@I1@"]


def test_e6_duplicate_name_birth_zero_and_positive(tmp_path):
    clean, _ = _read(
        _gedcom(
            _indi("@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/", birth=1880),
            _indi("@I2@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/", birth=1881),
        ),
        tmp_path,
    )
    assert MODULE.e6_duplicate_name_birth(clean)["count"] == 0

    flagged, _ = _read(
        _gedcom(
            _indi("@I1@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/", birth=1880),
            _indi("@I2@", f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/", birth=1880),
        ),
        tmp_path,
    )
    result = MODULE.e6_duplicate_name_birth(flagged)
    assert result["count"] == 1
    assert result["group_sizes"] == [2]


def test_e6_duplicate_stid_counts_shared_stid(tmp_path):
    text = _gedcom(
        "0 @I1@ INDI\n1 NAME "
        f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/\n1 _STID shared\n1 _SID SID-1",
        "0 @I2@ INDI\n1 NAME "
        f"{_FATHER_GIVEN} /{_FATHER_SURNAME}/\n1 _STID shared\n1 _SID SID-2",
    )
    path = tmp_path / "stid.ged"
    path.write_text(text, encoding="utf-8")
    assert MODULE.e6_duplicate_stid(path) == 1


# ---------------------------------------------------------------------------
# Replay provenance
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "report, expected",
    [
        (_CLEAN_REPORT, MODULE.CLEAN),
        ({**_CLEAN_REPORT, "cache_misses": 3, "degraded": True}, MODULE.DEGRADED),
        ({**_CLEAN_REPORT, "live_requests": 2}, MODULE.FAILED),
        ({**_CLEAN_REPORT, "search_log_live_request_lines": 1}, MODULE.FAILED),
        ({**_CLEAN_REPORT, "exit": 1}, MODULE.FAILED),
    ],
)
def test_replay_verdict(report, expected):
    replay = MODULE.replay_from_json(report)
    verdict, _ = replay.verdict()
    assert verdict == expected


def test_missing_report_is_failed_not_clean(tmp_path):
    replay = MODULE.read_replay(tmp_path / "absent.json")
    verdict, failures = replay.verdict()
    assert verdict == MODULE.FAILED
    assert "provenance-incomplete" in failures


# ---------------------------------------------------------------------------
# End-to-end main()
# ---------------------------------------------------------------------------


def test_main_clean_folded_cluster_exits_zero(tmp_path, capsys, monkeypatch):
    _patch_cluster(monkeypatch)
    directory = _write_export(tmp_path / "export", _cluster_gedcom(), _CLEAN_REPORT)
    rc = MODULE.main(
        ["--export-dir", str(directory), "--baseline-profile", MODULE.PROFILE_NONE]
    )
    out = capsys.readouterr().out
    assert rc == MODULE.EXIT_CLEAN
    assert "all_checks_true=true" in out
    assert "checks_failed=none" in out


def test_main_split_cluster_exits_gate_failed(tmp_path, capsys, monkeypatch):
    _patch_cluster(monkeypatch)
    directory = _write_export(
        tmp_path / "export", _cluster_gedcom(split=True), _CLEAN_REPORT
    )
    rc = MODULE.main(
        ["--export-dir", str(directory), "--baseline-profile", MODULE.PROFILE_NONE]
    )
    out = capsys.readouterr().out
    assert rc == MODULE.EXIT_GATE_FAILED
    assert "mother_single_node=false" in out
    assert "all_checks_true=false" in out


def test_main_degraded_replay_does_not_apply_gates(tmp_path, capsys, monkeypatch):
    _patch_cluster(monkeypatch)
    directory = _write_export(
        tmp_path / "export",
        _cluster_gedcom(),
        {**_CLEAN_REPORT, "cache_misses": 2, "degraded": True},
    )
    rc = MODULE.main(
        ["--export-dir", str(directory), "--baseline-profile", MODULE.PROFILE_NONE]
    )
    out = capsys.readouterr().out
    assert rc == MODULE.EXIT_DEGRADED
    assert "checks_applied=false reason=replay-degraded" in out


def test_main_live_request_fails(tmp_path, capsys, monkeypatch):
    _patch_cluster(monkeypatch)
    directory = _with_review_index(_write_export(
        tmp_path / "export",
        _cluster_gedcom(),
        {**_CLEAN_REPORT, "live_requests": 1},
    ))
    _patch_documented_digests(monkeypatch)
    rc = MODULE.main(["--export-dir", str(directory)])
    assert rc == MODULE.EXIT_GATE_FAILED


def test_main_missing_closure_is_bad_input(tmp_path):
    directory = tmp_path / "empty"
    directory.mkdir()
    rc = MODULE.main(["--export-dir", str(directory)])
    assert rc == MODULE.EXIT_BAD_INPUT


def test_main_unexpected_failure_is_could_not_measure(tmp_path, capsys, monkeypatch):
    """An instrument crash must not masquerade as a measured red."""
    directory = _write_export(tmp_path / "export", _cluster_gedcom(), _CLEAN_REPORT)

    def _boom(*_args, **_kwargs):
        raise RuntimeError("synthetic instrument bug")

    monkeypatch.setattr(MODULE, "build_cluster_census", _boom)
    rc = MODULE.main(
        ["--export-dir", str(directory), "--baseline-profile", MODULE.PROFILE_NONE]
    )
    captured = capsys.readouterr()
    assert rc == MODULE.EXIT_BAD_INPUT
    assert "could not measure" in captured.err
    assert "synthetic instrument bug" in captured.err


def test_main_reports_no_person_name(tmp_path, capsys, monkeypatch):
    _patch_cluster(monkeypatch)
    directory = _write_export(tmp_path / "export", _cluster_gedcom(), _CLEAN_REPORT)
    MODULE.main(["--export-dir", str(directory), "--baseline-profile",
                 MODULE.PROFILE_NONE])
    out = capsys.readouterr().out
    for token in (
        _FATHER_SURNAME, _GRANDMOTHER_SURNAME, _MOTHER_SURNAME_A,
        _MOTHER_SURNAME_B, _FATHER_GIVEN, _CHILD_A_GIVEN, _PLACE_NEVER_PRINTED,
    ):
        assert token not in out


def test_main_json_mode_is_machine_readable(tmp_path, capsys, monkeypatch):
    _patch_cluster(monkeypatch)
    directory = _write_export(tmp_path / "export", _cluster_gedcom(), _CLEAN_REPORT)
    rc = MODULE.main(
        ["--export-dir", str(directory), "--json",
         "--baseline-profile", MODULE.PROFILE_NONE]
    )
    payload = json.loads(capsys.readouterr().out)
    assert rc == MODULE.EXIT_CLEAN
    assert payload["replay"]["verdict"] == MODULE.CLEAN
    assert payload["cluster"]["mother_nodes"] == 1
    assert payload["cluster_checks"]["father_unique"] is True
    assert payload["cluster_checks"]["couple_fam_unique"] is True
    assert "_export_dir" not in json.dumps(payload)


# ---------------------------------------------------------------------------
# Baseline selection and non-regression gate
# ---------------------------------------------------------------------------


def test_baseline_auto_selects_by_subject_digest():
    baselines = {_SYNTH_DIGEST: {"e1": 0}}
    clusters = {_SYNTH_DIGEST: {"cluster_fams": 1}}

    digest, baseline, cluster = MODULE.select_baseline(
        None, MODULE.PROFILE_AUTO, baselines, clusters,
    )
    assert (digest, baseline, cluster) == (None, None, None)

    digest, baseline, cluster = MODULE.select_baseline(
        _SYNTH_SUBJECT, MODULE.PROFILE_AUTO, baselines, clusters,
    )
    assert digest == _SYNTH_DIGEST
    assert baseline == {"e1": 0}
    assert cluster == {"cluster_fams": 1}


def test_baseline_auto_is_none_for_an_undocumented_subject():
    assert MODULE.select_baseline(
        _SYNTH_SUBJECT, MODULE.PROFILE_AUTO, {}, {_SYNTH_DIGEST: {}},
    ) == (None, None, None)


def test_baseline_none_mode_disables_ceilings():
    assert MODULE.select_baseline(
        _SYNTH_SUBJECT, MODULE.PROFILE_NONE, {_SYNTH_DIGEST: {"e1": 0}}, {},
    ) == (None, None, None)


def test_e6_over_baseline_fails_export_gate():
    census = {
        "e1": {"count": 0},
        "e2": {"count": 0},
        "e3": {"count": 0},
        "e4": {"count": 0},
        "e5": {"max": 4},
        "e6_name_birth": {"count": 3},
        "e6_duplicate_stid": 0,
    }
    ceilings = {
        "e2": 0, "e3": 0, "e4": 0, "e5": 4,
        "e6_name_birth": 2, "e6_duplicate_stid": 0,
    }
    checks = MODULE.evaluate_export(census, ceilings)
    assert checks["e6_name_birth_within_baseline"] is False
    assert checks["e1_zero"] is True


def test_e3_and_e4_are_non_regression_ceilings_not_zero_gates():
    """The measured artifact carries E3/E4 cases; a profile's own ceilings
    tolerate exactly its own count and reject one more."""
    ceilings = {
        "e2": 5, "e3": 1, "e4": 4, "e5": 19,
        "e6_name_birth": 11, "e6_duplicate_stid": 4,
    }
    census = {
        "e1": {"count": 0},
        "e2": {"count": 5},
        "e3": {"count": 1},
        "e4": {"count": 4},
        "e5": {"max": 19},
        "e6_name_birth": {"count": 11},
        "e6_duplicate_stid": 4,
    }
    checks = MODULE.evaluate_export(census, ceilings)
    assert all(checks.values()), checks
    assert "e3_zero" not in checks and "e4_zero" not in checks

    census["e3"]["count"] = 2
    census["e4"]["count"] = 5
    checks = MODULE.evaluate_export(census, ceilings)
    assert checks["e3_within_baseline"] is False
    assert checks["e4_within_baseline"] is False


def test_documented_baselines_are_digest_keyed_pairs():
    """The committed table keys are name-free 12-hex digests, and every
    digest's E-gate ceilings have a matching cluster-ceiling entry -- an
    auto-selected corpus without cluster ceilings would silently drop the
    fragmentation gate."""
    assert MODULE.BASELINE and MODULE.CLUSTER_BASELINE
    assert set(MODULE.BASELINE) == set(MODULE.CLUSTER_BASELINE)
    for digest in MODULE.BASELINE:
        assert re.fullmatch(r"[0-9a-f]{12}", digest)


def test_baseline_none_skips_non_regression_gates():
    census = {
        "e1": {"count": 0},
        "e2": {"count": 99},
        "e3": {"count": 99},
        "e4": {"count": 99},
        "e5": {"max": 99},
        "e6_name_birth": {"count": 99},
        "e6_duplicate_stid": 99,
    }
    checks = MODULE.evaluate_export(census, None)
    assert set(checks) == {"e1_zero"}
    assert all(checks.values())
