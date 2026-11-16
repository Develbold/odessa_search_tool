"""Tests for scripts/backfill_verdicts_from_snapshot.py (M056/S03).

A legacy label can be unresolvable from the current review index alone: it
was written before ``stable_fact_id``/``stable_key`` existed (or its key is
ambiguous) and the fact it names was renamed by a later crawl.  The old
``fact_id`` -- and the identity it carried -- survives only in a backup
export snapshot.  The backfill rebuilds the missing identity from that
snapshot and reattaches the label with the M056/S01 two-line contract: a
``cleared`` tombstone on the SOURCE fact id plus a live record on the TARGET
fact id carrying the TARGET's identity.

These tests pin: the snapshot reattach, the never-guess rule for an
ambiguous snapshot identity, an unrecoverable record staying reported and
clearable, the dry-run/apply idempotency, the two-line tombstone+live
contract, the name-free report and the 0/2/3/4 exit codes.

All names are synthetic (INV-05): the Gruneberg/Brauer pool from the
existing migration tests is reused; no real surnames or dates are
introduced.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from odessa_tool.review_harness import load_review_export
from odessa_tool.review_verdicts import VerdictStore, stable_key_for_fact
from scripts import backfill_verdicts_from_snapshot as migration
from scripts.backfill_verdicts_from_snapshot import (
    EXIT_INPUT_ERROR,
    EXIT_OK,
    EXIT_STALE_SIDECAR,
    EXIT_VERIFICATION_FAILED,
    StaleSidecarError,
    apply_backfill,
    build_key_to_ids,
    build_stable_id_to_ids,
    main,
    plan_backfill,
    scan_sidecar,
    sidecar_fingerprint,
    write_fact_ids_file,
)

STABLE_WILHELM = "a" * 40
STABLE_ANNA = "b" * 40


# ---------------------------------------------------------------------------
# Synthetic exports: crawl A (the snapshot) and crawl B (the current index).
# The ``P<n>`` handles differ, so the same content lives under different
# fact ids -- exactly the renumber the migration exists for.
# ---------------------------------------------------------------------------


def _index(
    *,
    wilhelm_id: str,
    anna_id: str,
    explicit_stable_fact_ids: bool = True,
    wilhelm_stable_id: str | None = STABLE_WILHELM,
    anna_stable_id: str | None = STABLE_ANNA,
    duplicate_wilhelm: bool = False,
    wilhelm_value: str = "1895",
    anna_value: str = "1901",
) -> dict:
    """A schema_version 1 review export for one crawl.

    With ``explicit_stable_fact_ids=False`` the export predates D151 and its
    facts carry no ``stable_fact_id`` -- the identity is derivable from the
    person's ``stable_id`` only (and not at all when that is absent too).
    """
    wilhelm_fact = {
        "fact_id": f"{wilhelm_id}/birth_year",
        "field": "birth_year",
        "value": wilhelm_value,
    }
    anna_fact = {
        "fact_id": f"{anna_id}/birth_year",
        "field": "birth_year",
        "value": anna_value,
    }
    if explicit_stable_fact_ids:
        wilhelm_fact["stable_fact_id"] = f"{STABLE_WILHELM}/birth_year"
        anna_fact["stable_fact_id"] = f"{STABLE_ANNA}/birth_year"

    wilhelm = {
        "id": wilhelm_id,
        "primary_given": "Wilhelm",
        "primary_surname": "Gruneberg",
        "facts": [wilhelm_fact],
        "warnings": [],
    }
    if wilhelm_stable_id:
        wilhelm["stable_id"] = wilhelm_stable_id
    anna = {
        "id": anna_id,
        "primary_given": "Anna",
        "primary_surname": "Brauer",
        "facts": [anna_fact],
        "warnings": [],
    }
    if anna_stable_id:
        anna["stable_id"] = anna_stable_id
    people = [wilhelm, anna]
    if duplicate_wilhelm:
        # A second person with identical content shares the path-independent
        # stable fact id, so the snapshot identity names more than one
        # current fact and must never be guessed (INV-02).
        duplicate = {
            "id": "dup1",
            "primary_given": "Wilhelm",
            "primary_surname": "Gruneberg",
            "stable_id": STABLE_WILHELM,
            "facts": [
                {
                    "fact_id": "dup1/birth_year",
                    "field": "birth_year",
                    "value": wilhelm_value,
                    "stable_fact_id": f"{STABLE_WILHELM}/birth_year",
                }
            ],
            "warnings": [],
        }
        people.append(duplicate)
    return {
        "schema_version": 1,
        "documents_dir": "documents",
        "subject": {"primary_given": "Wilhelm", "primary_surname": "Gruneberg"},
        "people": people,
        "relationships": [],
        "marriages": [],
        "documents": [],
    }


def _write_index(tmp_path: Path, index: dict, name: str) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(index), encoding="utf-8")
    return path


def _current(tmp_path: Path, **kwargs) -> Path:
    """The current crawl B export: ``b1``/``b2`` ids."""
    kwargs.setdefault("wilhelm_id", "b1")
    kwargs.setdefault("anna_id", "b2")
    return _write_index(tmp_path, _index(**kwargs), "b_review.json")


def _snapshot(tmp_path: Path, **kwargs) -> Path:
    """A backup crawl A export: ``a1``/``a2`` ids."""
    kwargs.setdefault("wilhelm_id", "a1")
    kwargs.setdefault("anna_id", "a2")
    return _write_index(tmp_path, _index(**kwargs), "a_review.json")


def _record(
    fact_id: str,
    *,
    verdict: str = "correct",
    comment: str = "",
    recorded_at: str = "2026-01-01T00:00:00+00:00",
    stable_key: str | None = None,
    stable_fact_id: str | None = None,
    person_id: str = "a1",
    fact_kind: str = "person",
) -> dict:
    rec = {
        "schema_version": 2,
        "fact_id": fact_id,
        "verdict": verdict,
        "comment": comment,
        "person_id": person_id,
        "fact_kind": fact_kind,
        "recorded_at": recorded_at,
    }
    if stable_key is not None:
        rec["stable_key"] = stable_key
    if stable_fact_id is not None:
        rec["stable_fact_id"] = stable_fact_id
    return rec


def _write_sidecar(
    tmp_path: Path, records: list[dict], name: str | None = None
) -> Path:
    path = tmp_path / (name or "GruneWoltdamm_Wilhelm_review_verdicts.jsonl")
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
        encoding="utf-8",
    )
    return path


def _backups(tmp_path: Path) -> list[Path]:
    return sorted(tmp_path.glob("*_review_verdicts.jsonl.pre-backfill-*"))


# ---------------------------------------------------------------------------
# Identity maps / scan / resolution
# ---------------------------------------------------------------------------


def test_build_stable_id_to_ids_groups_only_non_empty_ids(tmp_path: Path) -> None:
    facts = load_review_export(_current(tmp_path)).facts_by_id
    mapping = build_stable_id_to_ids(facts)
    assert mapping[f"{STABLE_WILHELM}/birth_year"] == ["b1/birth_year"]
    assert mapping[f"{STABLE_ANNA}/birth_year"] == ["b2/birth_year"]
    assert all(key for key in mapping)


def test_build_key_to_ids_groups_only_non_empty_keys(tmp_path: Path) -> None:
    facts = load_review_export(_current(tmp_path)).facts_by_id
    mapping = build_key_to_ids(facts)
    assert mapping["wilhelm gruneberg|birth_year|1895"] == ["b1/birth_year"]


def test_scan_sidecar_last_line_wins(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("a1/birth_year", verdict="correct"),
            _record("a1/birth_year", verdict="incorrect"),
        ],
    )
    scan = scan_sidecar(sidecar)
    assert scan.records["a1/birth_year"]["verdict"] == "incorrect"


def test_resolution_order_keeps_drift_safe_and_reattached_records(
    tmp_path: Path,
) -> None:
    """The current index already resolves these; no snapshot is consulted."""
    sidecar = _write_sidecar(
        tmp_path,
        [
            # tier 1: the stored stable fact id names a current fact.
            _record(
                "gone1/birth_year",
                stable_fact_id=f"{STABLE_WILHELM}/birth_year",
            ),
            # tier 2: a keyless legacy record whose fact id still exists.
            _record("b2/birth_year"),
            # tier 3: a pre-D151 record whose fact id shifted but whose key
            # is unambiguous.
            _record(
                "gone3/birth_year",
                stable_key="wilhelm gruneberg|birth_year|1895",
            ),
        ],
    )
    plan = plan_backfill(sidecar, _current(tmp_path), [_snapshot(tmp_path)])
    assert plan.counts["already_bound"] == 3
    assert plan.counts["backfilled"] == 0
    assert plan.entries == []


# ---------------------------------------------------------------------------
# Snapshot backfill
# ---------------------------------------------------------------------------


def test_snapshot_backfill_reattaches_a_gone_legacy_label(tmp_path: Path) -> None:
    """A key-less label whose old id only exists in the snapshot reattaches.

    The snapshot predates D151 (no explicit ``stable_fact_id``), so the
    identity is re-derived from the person's ``stable_id`` -- the whole point
    of rebuilding from a backup.
    """
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])

    plan = plan_backfill(
        sidecar,
        _current(tmp_path),
        [_snapshot(tmp_path, explicit_stable_fact_ids=False)],
    )

    assert plan.counts["backfilled"] == 1
    assert plan.counts["tombstoned"] == 1
    assert plan.counts["gone"] == 0
    assert plan.counts["unverifiable"] == 0
    assert [(e["source_fact_id"], e["target_fact_id"]) for e in plan.entries] == [
        ("a1/birth_year", "b1/birth_year")
    ]
    assert plan.entries[0]["stable_fact_id"] == f"{STABLE_WILHELM}/birth_year"
    assert plan.entries[0]["matched_by"] == "snapshot_stable_fact_id"


def test_ambiguous_snapshot_identity_is_never_guessed(tmp_path: Path) -> None:
    """Two current facts share the re-derived identity, so nothing is written."""
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])
    before = sidecar.read_bytes()

    plan = plan_backfill(
        sidecar, _current(tmp_path, duplicate_wilhelm=True), [_snapshot(tmp_path)]
    )

    assert plan.counts["ambiguous"] == 1
    assert plan.counts["backfilled"] == 0
    assert plan.entries == []

    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(_current(tmp_path, duplicate_wilhelm=True)),
            "--snapshot", str(_snapshot(tmp_path)),
            "--apply",
        ]
    )
    assert code == EXIT_OK
    assert sidecar.read_bytes() == before
    assert _backups(tmp_path) == []


def test_conflicting_snapshot_identities_are_ambiguous(tmp_path: Path) -> None:
    """Two snapshots naming different current facts for one old id never
    auto-pick a winner."""
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])
    first = _snapshot(tmp_path)
    # A second snapshot that re-used the same old id for Anna's fact.
    second = _write_index(
        tmp_path,
        _index(wilhelm_id="a1", anna_id="a2", wilhelm_value="1901"),
        "c_review.json",
    )
    # Make the second export's ``a1/birth_year`` carry Anna's identity.
    raw = json.loads(second.read_text(encoding="utf-8"))
    raw["people"][0]["stable_id"] = STABLE_ANNA
    raw["people"][0]["facts"][0]["stable_fact_id"] = f"{STABLE_ANNA}/birth_year"
    second.write_text(json.dumps(raw), encoding="utf-8")

    plan = plan_backfill(sidecar, _current(tmp_path), [first, second])

    assert plan.counts["ambiguous"] == 1
    assert plan.counts["backfilled"] == 0
    assert plan.entries == []


def test_unverifiable_when_the_snapshot_predates_stable_identities(
    tmp_path: Path,
) -> None:
    """A snapshot fact with no derivable identity is reported, not guessed."""
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])

    plan = plan_backfill(
        sidecar,
        _current(tmp_path),
        [
            _snapshot(
                tmp_path,
                explicit_stable_fact_ids=False,
                wilhelm_stable_id=None,
                anna_stable_id=None,
            )
        ],
    )

    assert plan.counts["unverifiable"] == 1
    assert plan.counts["backfilled"] == 0
    assert plan.entries == []


def test_unmatched_record_stays_reported_and_clearable(tmp_path: Path) -> None:
    """A genuinely gone fact stays reported, untouched, and clearable."""
    sidecar = _write_sidecar(
        tmp_path, [_record("ghost/birth_year", person_id="ghost")]
    )

    plan = plan_backfill(sidecar, _current(tmp_path), [_snapshot(tmp_path)])
    assert plan.counts["gone"] == 1
    assert plan.entries == []

    before = sidecar.read_bytes()
    assert (
        main(
            [
                "--sidecar", str(sidecar),
                "--index", str(_current(tmp_path)),
                "--snapshot", str(_snapshot(tmp_path)),
                "--apply",
            ]
        )
        == EXIT_OK
    )
    assert sidecar.read_bytes() == before
    assert _backups(tmp_path) == []

    # Still a live stale record: the operator can clear it.
    assert set(VerdictStore(sidecar).resolved()) == {"ghost/birth_year"}
    VerdictStore(sidecar).clear(
        fact_id="ghost/birth_year", person_id="ghost", fact_kind="person"
    )
    assert VerdictStore(sidecar).resolved() == {}

    # And a cleared tombstone is skipped by the next plan.
    replanned = plan_backfill(sidecar, _current(tmp_path), [_snapshot(tmp_path)])
    assert replanned.counts["cleared"] == 1
    assert replanned.counts["gone"] == 0


def test_gone_when_snapshot_names_an_identity_the_index_lost(
    tmp_path: Path,
) -> None:
    """A snapshot identity that names no current fact is genuinely gone."""
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])
    # Current index drops Anna, so Anna's snapshot fact has nowhere to land.
    current = _write_index(
        tmp_path,
        {
            "schema_version": 1,
            "documents_dir": "documents",
            "subject": {"primary_given": "Wilhelm", "primary_surname": "Gruneberg"},
            "people": [
                {
                    "id": "b1",
                    "primary_given": "Wilhelm",
                    "primary_surname": "Gruneberg",
                    "stable_id": STABLE_WILHELM,
                    "facts": [
                        {
                            "fact_id": "b1/birth_year",
                            "field": "birth_year",
                            "value": "1895",
                            "stable_fact_id": f"{STABLE_WILHELM}/birth_year",
                        }
                    ],
                    "warnings": [],
                }
            ],
            "relationships": [],
            "marriages": [],
            "documents": [],
        },
        "d_review.json",
    )
    anna_snapshot = _write_index(
        tmp_path, _index(wilhelm_id="a1", anna_id="a2"), "e_review.json"
    )
    # Point the sidecar at Anna's snapshot-only fact id.
    anna_snapshot_record = _record("a2/birth_year", person_id="a2")
    sidecar = _write_sidecar(tmp_path, [anna_snapshot_record], name="anna_side.jsonl")

    plan = plan_backfill(sidecar, current, [anna_snapshot])
    assert plan.counts["gone"] == 1
    assert plan.entries == []


# ---------------------------------------------------------------------------
# Apply: two-line contract, backup, idempotency
# ---------------------------------------------------------------------------


def test_dry_run_is_default_and_writes_nothing(tmp_path: Path, capsys) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])
    before = sidecar.read_bytes()

    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(_current(tmp_path)),
            "--snapshot", str(_snapshot(tmp_path)),
        ]
    )
    captured = capsys.readouterr()

    assert code == EXIT_OK
    assert sidecar.read_bytes() == before
    assert _backups(tmp_path) == []
    assert "backfill_verdicts_from_snapshot: backfilled=1 " in captured.out
    assert "already_bound=0" in captured.out
    assert "tombstoned=1" in captured.out


def test_apply_writes_backup_and_the_two_line_contract(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "a1/birth_year",
                comment="carried comment",
                recorded_at="2025-05-05T10:00:00+00:00",
                stable_key="old|crawl|stale",
            )
        ],
    )
    original_bytes = sidecar.read_bytes()
    original_lines = sidecar.read_text(encoding="utf-8").splitlines()
    current = _current(tmp_path)
    target_fact = load_review_export(current).facts_by_id["b1/birth_year"]
    target_key = stable_key_for_fact(target_fact)

    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(current),
            "--snapshot", str(_snapshot(tmp_path)),
            "--apply",
        ]
    )

    assert code == EXIT_OK
    backups = _backups(tmp_path)
    assert len(backups) == 1
    assert backups[0].read_bytes() == original_bytes

    lines = sidecar.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3  # original + source tombstone + live target
    assert lines[0] == original_lines[0]  # append-only: original untouched

    tombstone = json.loads(lines[1])
    tombstone_stamp = tombstone.pop("recorded_at")
    assert tombstone == {
        "schema_version": 2,
        "fact_id": "a1/birth_year",
        "verdict": "cleared",
        "comment": "",
        "person_id": "a1",
        "fact_kind": "person",
        "stable_key": "old|crawl|stale",  # inherited from the source record
    }
    assert tombstone_stamp != "2025-05-05T10:00:00+00:00"

    assert json.loads(lines[2]) == {
        "schema_version": 2,
        "fact_id": "b1/birth_year",
        "verdict": "correct",
        "comment": "carried comment",
        "person_id": "b1",
        "fact_kind": "person",
        "recorded_at": "2025-05-05T10:00:00+00:00",  # ORIGINAL provenance
        "stable_key": target_key,  # the TARGET's identity
        "stable_fact_id": f"{STABLE_WILHELM}/birth_year",
    }

    live = VerdictStore(sidecar).load()
    assert live["a1/birth_year"]["verdict"] == "cleared"
    assert live["b1/birth_year"]["recorded_at"] == "2025-05-05T10:00:00+00:00"
    # One judgment: the source is cleared, the target is live.
    assert set(VerdictStore(sidecar).resolved()) == {"b1/birth_year"}


def test_second_apply_appends_nothing(tmp_path: Path) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])
    argv = [
        "--sidecar", str(sidecar),
        "--index", str(_current(tmp_path)),
        "--snapshot", str(_snapshot(tmp_path)),
        "--apply",
    ]

    assert main(argv) == EXIT_OK
    after_first = sidecar.read_bytes()
    backups_after_first = _backups(tmp_path)

    assert main(argv) == EXIT_OK

    assert sidecar.read_bytes() == after_first
    assert _backups(tmp_path) == backups_after_first
    plan = plan_backfill(sidecar, _current(tmp_path), [_snapshot(tmp_path)])
    assert plan.counts["backfilled"] == 0
    assert plan.counts["already_bound"] == 1
    assert plan.entries == []


def test_apply_is_name_free_on_stdout(tmp_path: Path, capsys) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("a1/birth_year", comment="Wilhelm Gruneberg is right")],
    )
    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(_current(tmp_path)),
            "--snapshot", str(_snapshot(tmp_path)),
            "--apply",
        ]
    )
    captured = capsys.readouterr()

    assert code == EXIT_OK
    assert "appended=1" in captured.out
    assert "tombstoned=1" in captured.out
    for forbidden in ("Wilhelm", "Gruneberg", "is right", STABLE_WILHELM):
        assert forbidden not in captured.out + captured.err


def test_report_is_name_free_and_hides_comments(tmp_path: Path, capsys) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("a1/birth_year", comment="Wilhelm Gruneberg is right")],
    )
    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(_current(tmp_path)),
            "--snapshot", str(_snapshot(tmp_path)),
        ]
    )
    captured = capsys.readouterr()
    report = json.loads(captured.out.split("\n", 1)[1])

    assert code == EXIT_OK
    assert report["counts"]["backfilled"] == 1
    assert report["backfills"][0]["source_fact_id"] == "a1/birth_year"
    assert report["backfills"][0]["target_fact_id"] == "b1/birth_year"
    for forbidden in ("Wilhelm", "Gruneberg", "is right", STABLE_WILHELM):
        assert forbidden not in captured.out


def test_apply_with_nothing_to_backfill_writes_no_backup(
    tmp_path: Path, capsys
) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("b1/birth_year")])
    before = sidecar.read_bytes()

    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(_current(tmp_path)),
            "--snapshot", str(_snapshot(tmp_path)),
            "--apply",
        ]
    )

    assert code == EXIT_OK
    assert sidecar.read_bytes() == before
    assert _backups(tmp_path) == []
    assert "backup=not-needed" in capsys.readouterr().out


def test_apply_multiple_backfills_append_in_target_order(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("a1/birth_year", verdict="correct"),
            _record("a2/birth_year", verdict="incorrect", person_id="a2"),
        ],
    )
    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(_current(tmp_path)),
            "--snapshot", str(_snapshot(tmp_path)),
            "--apply",
        ]
    )
    assert code == EXIT_OK

    lines = [json.loads(line) for line in sidecar.read_text(encoding="utf-8").splitlines()]
    # original(2) + per target (tombstone, live) in target-id order.
    assert [(r["fact_id"], r["verdict"]) for r in lines[2:]] == [
        ("a1/birth_year", "cleared"),
        ("b1/birth_year", "correct"),
        ("a2/birth_year", "cleared"),
        ("b2/birth_year", "incorrect"),
    ]
    assert set(VerdictStore(sidecar).resolved()) == {
        "b1/birth_year",
        "b2/birth_year",
    }


def test_duplicate_sources_for_one_target_keep_the_newest(tmp_path: Path) -> None:
    """Two stored ids naming the same current fact: newest recorded_at wins."""
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("a1/birth_year", recorded_at="2025-01-01T00:00:00+00:00"),
            _record("old2/birth_year", recorded_at="2025-06-01T00:00:00+00:00"),
        ],
    )
    # Both old ids must exist in the snapshot to resolve.
    snapshot = _snapshot(tmp_path)
    raw = json.loads(snapshot.read_text(encoding="utf-8"))
    raw["people"][0]["facts"].append(
        {
            "fact_id": "old2/birth_year",
            "field": "birth_year",
            "value": "1895",
            "stable_fact_id": f"{STABLE_WILHELM}/birth_year",
        }
    )
    snapshot.write_text(json.dumps(raw), encoding="utf-8")

    plan = plan_backfill(sidecar, _current(tmp_path), [snapshot])

    assert plan.counts["backfilled"] == 1
    assert plan.counts["superseded"] == 1
    assert plan.entries[0]["source_fact_id"] == "old2/birth_year"
    assert plan.entries[0]["recorded_at"] == "2025-06-01T00:00:00+00:00"


def test_fresh_target_record_is_not_overwritten(tmp_path: Path) -> None:
    """An operator's newer manual review on the target survives the backfill."""
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("a1/birth_year", recorded_at="2025-01-01T00:00:00+00:00"),
            _record(
                "b1/birth_year",
                verdict="incorrect",
                recorded_at="2025-09-01T00:00:00+00:00",
            ),
        ],
    )
    plan = plan_backfill(sidecar, _current(tmp_path), [_snapshot(tmp_path)])

    assert plan.counts["already_bound"] == 2
    assert plan.entries == []


def test_fact_ids_file_writes_source_target_pairs(tmp_path: Path) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])
    plan = plan_backfill(sidecar, _current(tmp_path), [_snapshot(tmp_path)])
    out = tmp_path / "ids.jsonl"

    write_fact_ids_file(out, plan)

    pair = json.loads(out.read_text(encoding="utf-8").splitlines()[0])
    assert pair["source_fact_id"] == "a1/birth_year"
    assert pair["target_fact_id"] == "b1/birth_year"
    assert pair["fact_kind"] == "person"


def test_cli_fact_ids_file(tmp_path: Path) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])
    out = tmp_path / "ids.jsonl"
    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(_current(tmp_path)),
            "--snapshot", str(_snapshot(tmp_path)),
            "--fact-ids-file", str(out),
        ]
    )
    assert code == EXIT_OK
    assert out.exists()


# ---------------------------------------------------------------------------
# Skip counts / error paths
# ---------------------------------------------------------------------------


def test_cleared_and_recall_records_are_skipped(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("a1/birth_year", verdict="cleared"),
            _record("recall/abc", verdict="missing"),
            _record("a2/birth_year", verdict="maybe", person_id="a2"),
        ],
    )
    plan = plan_backfill(sidecar, _current(tmp_path), [_snapshot(tmp_path)])
    assert plan.counts["cleared"] == 1
    assert plan.counts["recalls"] == 1
    assert plan.counts["other_verdicts"] == 1
    assert plan.counts["backfilled"] == 0


def test_malformed_and_fact_id_less_lines_counted_never_echoed(
    tmp_path: Path, capsys
) -> None:
    sidecar = tmp_path / "synthetic_review_verdicts.jsonl"
    sidecar.write_text(
        "{not json Wilhelm Gruneberg}\n"
        + json.dumps({"verdict": "correct", "comment": "Wilhelm Gruneberg"})
        + "\n"
        + json.dumps(_record("a1/birth_year"))
        + "\n",
        encoding="utf-8",
    )
    scan = scan_sidecar(sidecar)
    captured = capsys.readouterr()

    assert scan.malformed == 1
    assert scan.missing_fact_id == 1
    assert list(scan.records) == ["a1/birth_year"]
    for forbidden in ("Wilhelm", "Gruneberg", "not json"):
        assert forbidden not in captured.out + captured.err


def test_missing_sidecar_is_an_empty_plan(tmp_path: Path) -> None:
    plan = plan_backfill(
        tmp_path / "absent.jsonl", _current(tmp_path), [_snapshot(tmp_path)]
    )
    assert plan.entries == []
    assert plan.counts["kept_records"] == 0


def test_apply_and_dry_run_are_mutually_exclusive(tmp_path: Path, capsys) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])
    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(_current(tmp_path)),
            "--snapshot", str(_snapshot(tmp_path)),
            "--apply",
            "--dry-run",
        ]
    )
    assert code == EXIT_INPUT_ERROR
    assert "mutually exclusive" in capsys.readouterr().err


def test_cli_corrupt_index_exits_2_without_writing(
    tmp_path: Path, capsys
) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])
    before = sidecar.read_bytes()
    corrupt = tmp_path / "corrupt_review.json"
    corrupt.write_text("{ not a review index", encoding="utf-8")

    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(corrupt),
            "--snapshot", str(_snapshot(tmp_path)),
            "--apply",
        ]
    )

    assert code == EXIT_INPUT_ERROR
    assert sidecar.read_bytes() == before
    assert _backups(tmp_path) == []
    assert "error:" in capsys.readouterr().err


def test_cli_missing_snapshot_exits_2(tmp_path: Path, capsys) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])
    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(_current(tmp_path)),
            "--snapshot", str(tmp_path / "absent_review.json"),
        ]
    )
    assert code == EXIT_INPUT_ERROR
    assert "error:" in capsys.readouterr().err


def test_apply_refuses_stale_sidecar_without_writing(
    tmp_path: Path, capsys
) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])
    before = sidecar.read_bytes()

    real_plan = migration.plan_backfill
    calls = {"n": 0}

    def plan_then_concurrent_append(sidecar_path, index_path, snapshot_paths):
        plan = real_plan(sidecar_path, index_path, snapshot_paths)
        calls["n"] += 1
        if calls["n"] == 1:
            # Simulate another writer touching the sidecar after planning.
            with open(sidecar_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(_record("b2/birth_year")) + "\n")
        return plan

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(migration, "plan_backfill", plan_then_concurrent_append)
        code = main(
            [
                "--sidecar", str(sidecar),
                "--index", str(_current(tmp_path)),
                "--snapshot", str(_snapshot(tmp_path)),
                "--apply",
            ]
        )

    assert code == EXIT_STALE_SIDECAR
    assert sidecar.read_bytes() != before  # the simulated concurrent write
    assert _backups(tmp_path) == []
    assert "error:" in capsys.readouterr().err


def test_apply_backfill_raises_on_stale_fingerprint(tmp_path: Path) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])
    current = _current(tmp_path)
    snapshots = [_snapshot(tmp_path)]
    plan = plan_backfill(sidecar, current, snapshots)
    fingerprint = sidecar_fingerprint(sidecar)

    with open(sidecar, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(_record("b2/birth_year")) + "\n")

    with pytest.raises(StaleSidecarError):
        apply_backfill(
            sidecar,
            current,
            snapshots,
            plan=plan,
            expected_fingerprint=fingerprint,
        )


def test_apply_backup_failure_aborts_before_append(
    tmp_path: Path, capsys
) -> None:
    """Ordering guarantee: a failed backup write leaves the sidecar untouched."""
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])
    before = sidecar.read_bytes()
    unwritable_backup = tmp_path / "no_such_dir" / "backup.jsonl"

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(migration, "_backup_path_for", lambda _path: unwritable_backup)
        code = main(
            [
                "--sidecar", str(sidecar),
                "--index", str(_current(tmp_path)),
                "--snapshot", str(_snapshot(tmp_path)),
                "--apply",
            ]
        )

    assert code == EXIT_INPUT_ERROR
    assert sidecar.read_bytes() == before
    assert not unwritable_backup.exists()
    assert "error:" in capsys.readouterr().err


def test_apply_verification_failure_exits_4_and_keeps_backup(
    tmp_path: Path, capsys
) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])

    with pytest.MonkeyPatch.context() as mp:
        # Every reload answers empty: the guard appends, then the post-apply
        # assertion must fail loudly instead of reporting success.
        mp.setattr(migration.VerdictStore, "load", lambda self: {})
        code = main(
            [
                "--sidecar", str(sidecar),
                "--index", str(_current(tmp_path)),
                "--snapshot", str(_snapshot(tmp_path)),
                "--apply",
            ]
        )

    assert code == EXIT_VERIFICATION_FAILED
    assert len(_backups(tmp_path)) == 1
    assert "backup remains" in capsys.readouterr().err


def test_summary_line_names_the_required_counts(tmp_path: Path) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("a1/birth_year")])
    plan = plan_backfill(sidecar, _current(tmp_path), [_snapshot(tmp_path)])
    line = plan.summary_line()

    assert line.startswith("backfill_verdicts_from_snapshot: ")
    for part in (
        "backfilled=1",
        "already_bound=0",
        "gone=0",
        "ambiguous=0",
        "unverifiable=0",
        "tombstoned=1",
    ):
        assert part in line
