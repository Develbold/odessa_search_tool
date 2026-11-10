"""Tests for scripts/migrate_verdicts_carry_forward.py (planner half).

All names are synthetic (INV-05): the Gruneberg/Brauer pool from the
existing migration tests is reused; no real surnames are introduced.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from odessa_tool.review_harness import load_review_export
from odessa_tool.review_verdicts import VerdictStore, stable_key_for_fact
from scripts import migrate_verdicts_carry_forward as migration
from scripts.migrate_verdicts_carry_forward import (
    EXIT_INPUT_ERROR,
    EXIT_OK,
    EXIT_STALE_SIDECAR,
    EXIT_VERIFICATION_FAILED,
    StaleSidecarError,
    apply_carry_forward,
    build_key_to_ids,
    main,
    plan_carry_forward,
    scan_sidecar,
    sidecar_fingerprint,
    write_fact_ids_file,
)


# ---------------------------------------------------------------------------
# Synthetic review index (schema_version 1): two people, one warning, one
# relationship and one marriage fact plus duplicate-content toggle.
# ---------------------------------------------------------------------------


def _build_index(*, duplicate_wilhelm_fact: bool = False) -> dict:
    p1, p2 = "p1", "p2"
    people = [
        {
            "id": p1,
            "primary_given": "Wilhelm",
            "primary_surname": "Gruneberg",
            "facts": [
                {"fact_id": f"{p1}/birth_year", "field": "birth_year", "value": "1895"},
            ],
            "warnings": [
                {"fact_id": f"warn/{p1}/abc", "text": "withheld edge: no source"},
            ],
        },
        {
            "id": p2,
            "primary_given": "Anna",
            "primary_surname": "Brauer",
            "facts": [
                {"fact_id": f"{p2}/birth_year", "field": "birth_year", "value": "1901"},
            ],
            "warnings": [],
        },
    ]
    if duplicate_wilhelm_fact:
        # Same display name and same fact content -> the stable key names
        # two current facts, which the planner must refuse to guess between.
        people.append(
            {
                "id": "p3",
                "primary_given": "Wilhelm",
                "primary_surname": "Gruneberg",
                "facts": [
                    {"fact_id": "p3/birth_year", "field": "birth_year", "value": "1895"},
                ],
                "warnings": [],
            }
        )
    return {
        "schema_version": 1,
        "documents_dir": "documents",
        "subject": {"primary_given": "Wilhelm", "primary_surname": "Gruneberg"},
        "people": people,
        "relationships": [
            {
                "fact_id": f"rel/{p1}/{p2}/spouse",
                "type": "spouse",
                "person_a": p1,
                "person_a_name": "Wilhelm Gruneberg",
                "person_b": p2,
                "person_b_name": "Anna Brauer",
            },
        ],
        "marriages": [
            {
                "person_a": p1,
                "person_a_name": "Wilhelm Gruneberg",
                "person_b": p2,
                "person_b_name": "Anna Brauer",
                "facts": [
                    {
                        "fact_id": f"marriage/{p1}/{p2}/marriage_year",
                        "field": "marriage_year",
                        "value": "1920",
                    },
                ],
            },
        ],
        "documents": [],
    }


def _write_index(tmp_path: Path, index: dict, name: str = "i_review.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(index), encoding="utf-8")
    return path


def _record(
    fact_id: str,
    *,
    verdict: str = "correct",
    comment: str = "",
    recorded_at: str = "2026-01-01T00:00:00+00:00",
    stable_key: str | None = None,
    person_id: str = "p1",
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
    return rec


def _write_sidecar(tmp_path: Path, records: list[dict], name: str | None = None) -> Path:
    path = tmp_path / (name or "GruneWoltdamm_Wilhelm_review_verdicts.jsonl")
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
        encoding="utf-8",
    )
    return path


def _facts(tmp_path: Path, index: dict) -> dict:
    index_path = _write_index(tmp_path, index)
    return load_review_export(index_path).facts_by_id


def _key(facts_by_id: dict, fact_id: str) -> str:
    return stable_key_for_fact(facts_by_id[fact_id])


# ---------------------------------------------------------------------------
# build_key_to_ids / scan_sidecar unit behaviour
# ---------------------------------------------------------------------------


def test_build_key_to_ids_groups_only_non_empty_keys(tmp_path: Path) -> None:
    facts = _facts(tmp_path, _build_index())
    key_to_ids = build_key_to_ids(facts)

    assert key_to_ids["wilhelm gruneberg|birth_year|1895"] == ["p1/birth_year"]
    assert key_to_ids["anna brauer|birth_year|1901"] == ["p2/birth_year"]
    assert "" not in key_to_ids


def test_scan_sidecar_last_line_wins(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("p1/birth_year", verdict="incorrect", recorded_at="2025-01-01T00:00:00+00:00"),
            _record("p1/birth_year", verdict="correct", recorded_at="2026-01-01T00:00:00+00:00"),
        ],
    )
    scan = scan_sidecar(sidecar)

    assert list(scan.records) == ["p1/birth_year"]
    assert scan.records["p1/birth_year"]["verdict"] == "correct"


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def test_unique_carry_rebinds_stranded_id(tmp_path: Path) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "priorcycle/p1/birth_year",
                comment="looks right",
                recorded_at="2025-05-05T10:00:00+00:00",
                stable_key=key,
            ),
        ],
    )

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["carried"] == 1
    assert plan.counts["gone"] == 0
    assert len(plan.entries) == 1
    entry = plan.entries[0]
    assert entry == {
        "source_fact_id": "priorcycle/p1/birth_year",
        "target_fact_id": "p1/birth_year",
        "verdict": "correct",
        "comment": "looks right",
        "recorded_at": "2025-05-05T10:00:00+00:00",
        "person_id": "p1",
        "fact_kind": "person",
        "stable_key": key,
    }


def test_already_bound_record_is_not_carried(tmp_path: Path) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(tmp_path, [_record("p1/birth_year", stable_key=key)])

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["already_bound"] == 1
    assert plan.counts["carried"] == 0
    assert plan.entries == []


def test_gone_key_is_not_carried(tmp_path: Path) -> None:
    _facts(tmp_path, _build_index())
    sidecar = _write_sidecar(
        tmp_path,
        [_record("priorcycle/p9/birth_year", stable_key="ghost person|birth_year|1900")],
    )

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["gone"] == 1
    assert plan.counts["carried"] == 0


def test_ambiguous_key_is_refused(tmp_path: Path) -> None:
    facts = _facts(tmp_path, _build_index(duplicate_wilhelm_fact=True))
    key = _key(facts, "p1/birth_year")
    assert len(build_key_to_ids(facts)[key]) == 2
    sidecar = _write_sidecar(
        tmp_path, [_record("priorcycle/p1/birth_year", stable_key=key)]
    )

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["ambiguous"] == 1
    assert plan.counts["carried"] == 0
    assert plan.entries == []


def test_cleared_and_recall_records_are_skipped(tmp_path: Path) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    cleared = _record("p1/birth_year", verdict="cleared", stable_key=key)
    recall = _record("missing/0123456789ab", verdict="missing", fact_kind="recall_fact")
    sidecar = _write_sidecar(tmp_path, [cleared, recall])

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["cleared"] == 1
    assert plan.counts["recalls"] == 1
    assert plan.counts["carried"] == 0
    assert plan.entries == []


def test_unverifiable_record_without_key_is_reported_not_carried(tmp_path: Path) -> None:
    _facts(tmp_path, _build_index())
    sidecar = _write_sidecar(
        tmp_path,
        [_record("priorcycle/p1/birth_year", stable_key=None)],
    )

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["unverifiable"] == 1
    assert plan.counts["carried"] == 0
    assert plan.entries == []


def test_recycled_id_is_carried_to_the_keyed_fact_not_the_id(tmp_path: Path) -> None:
    """p2/birth_year now names Anna's fact, but the stored key names
    Wilhelm's.  The key wins; the id is only reported as drifted."""
    facts = _facts(tmp_path, _build_index())
    wilhelm_key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(
        tmp_path, [_record("p2/birth_year", stable_key=wilhelm_key)]
    )

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["drifted"] == 1
    assert plan.counts["carried"] == 1
    entry = plan.entries[0]
    assert entry["source_fact_id"] == "p2/birth_year"
    assert entry["target_fact_id"] == "p1/birth_year"
    assert entry["person_id"] == "p1"


def test_multikind_carry_uses_target_owner_and_kind(tmp_path: Path) -> None:
    facts = _facts(tmp_path, _build_index())
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("old/warn", stable_key=_key(facts, "warn/p1/abc")),
            _record("old/rel", stable_key=_key(facts, "rel/p1/p2/spouse")),
            _record(
                "old/marriage",
                stable_key=_key(facts, "marriage/p1/p2/marriage_year"),
            ),
        ],
    )

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["carried"] == 3
    by_target = {e["target_fact_id"]: e for e in plan.entries}
    assert by_target["warn/p1/abc"]["fact_kind"] == "warning"
    assert by_target["warn/p1/abc"]["person_id"] == "p1"
    assert by_target["rel/p1/p2/spouse"]["fact_kind"] == "relationship"
    assert by_target["rel/p1/p2/spouse"]["person_id"] == "p1"
    assert by_target["marriage/p1/p2/marriage_year"]["fact_kind"] == "marriage"
    assert by_target["marriage/p1/p2/marriage_year"]["person_id"] == "p1"


def test_duplicate_carries_newest_recorded_at_wins(tmp_path: Path) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("old/older", stable_key=key, recorded_at="2025-01-01T00:00:00+00:00"),
            _record("old/newest", stable_key=key, comment="newest", recorded_at="2026-06-01T00:00:00+00:00"),
        ],
    )

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["carried"] == 1
    assert plan.counts["superseded"] == 1
    assert plan.entries[0]["source_fact_id"] == "old/newest"
    assert plan.entries[0]["comment"] == "newest"


def test_duplicate_carries_recorded_at_tie_breaks_by_fact_id_ascending(
    tmp_path: Path,
) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    same = "2026-01-01T00:00:00+00:00"
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("old/b", stable_key=key, recorded_at=same),
            _record("old/a", stable_key=key, recorded_at=same),
            _record("old/c", stable_key=key, recorded_at=same),
        ],
    )

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["carried"] == 1
    assert plan.counts["superseded"] == 2
    assert plan.entries[0]["source_fact_id"] == "old/a"


def test_last_line_wins_before_classification(tmp_path: Path) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("old/x", verdict="incorrect", recorded_at="2025-01-01T00:00:00+00:00"),
            _record("old/x", verdict="correct", stable_key=key, recorded_at="2026-01-01T00:00:00+00:00"),
        ],
    )

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["kept_records"] == 1
    assert plan.counts["carried"] == 1
    assert plan.entries[0]["verdict"] == "correct"


# ---------------------------------------------------------------------------
# Report and CLI
# ---------------------------------------------------------------------------


def test_report_is_name_free_and_hides_comments_and_keys(tmp_path: Path) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(
        tmp_path,
        [_record("old/p1", stable_key=key, comment="Wilhelm Gruneberg is right")],
    )

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")
    rendered = plan.summary_line() + "\n" + json.dumps(plan.report())

    for forbidden in ("Wilhelm", "Gruneberg", "Anna", "Brauer", "is right", key):
        assert forbidden not in rendered
    assert "p1/birth_year" in rendered  # ids are allowed
    assert plan.report()["counts"]["carried"] == 1
    # The one-line operator summary exposes every classification bucket.
    summary = plan.summary_line()
    for counter in (
        "carried=",
        "ambiguous=",
        "gone=",
        "drifted=",
        "already_bound=",
        "superseded=",
    ):
        assert counter in summary


def test_fact_ids_file_writes_source_target_pairs(tmp_path: Path) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(tmp_path, [_record("old/p1", stable_key=key)])
    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    ids_path = tmp_path / "pairs.jsonl"
    write_fact_ids_file(ids_path, plan)

    pairs = [json.loads(line) for line in ids_path.read_text(encoding="utf-8").splitlines()]
    assert pairs == [
        {
            "source_fact_id": "old/p1",
            "target_fact_id": "p1/birth_year",
            "verdict": "correct",
            "fact_kind": "person",
            "recorded_at": "2026-01-01T00:00:00+00:00",
        }
    ]
    assert "stable_key" not in pairs[0]


def test_malformed_and_fact_id_less_lines_counted_never_echoed(
    tmp_path: Path, capsys
) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(tmp_path, [_record("old/p1", stable_key=key)])
    raw = sidecar.read_text(encoding="utf-8")
    sidecar.write_text(
        "NOT VALID JSON\n" + json.dumps({"verdict": "correct"}) + "\n" + raw,
        encoding="utf-8",
    )

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["malformed"] == 1
    assert plan.counts["missing_fact_id"] == 1
    assert plan.counts["carried"] == 1
    captured = capsys.readouterr()
    assert "malformed line 1" in captured.err
    assert "without fact_id at line 2" in captured.err
    assert "NOT VALID JSON" not in captured.err
    assert "correct" not in captured.err


def test_missing_sidecar_is_an_empty_plan(tmp_path: Path) -> None:
    _facts(tmp_path, _build_index())
    plan = plan_carry_forward(tmp_path / "absent_verdicts.jsonl", tmp_path / "i_review.json")

    assert plan.counts["kept_records"] == 0
    assert plan.counts["carried"] == 0
    assert plan.entries == []


def test_cli_dry_run_is_default_and_writes_nothing(tmp_path: Path, capsys) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(tmp_path, [_record("old/p1", stable_key=key)])
    before = sidecar.read_bytes()

    code = main(["--sidecar", str(sidecar), "--index", str(tmp_path / "i_review.json")])
    captured = capsys.readouterr()

    assert code == 0
    assert "carried=1" in captured.out
    assert '"carries"' in captured.out
    assert sidecar.read_bytes() == before


def test_cli_fact_ids_file(tmp_path: Path) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(tmp_path, [_record("old/p1", stable_key=key)])
    ids_path = tmp_path / "ids.jsonl"

    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(tmp_path / "i_review.json"),
            "--fact-ids-file", str(ids_path),
        ]
    )

    assert code == 0
    assert ids_path.exists()
    assert json.loads(ids_path.read_text(encoding="utf-8").splitlines()[0])[
        "target_fact_id"
    ] == "p1/birth_year"


def test_cli_invalid_index_returns_2(tmp_path: Path, capsys) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("old/p1")])
    bad_index = tmp_path / "bad_review.json"
    bad_index.write_text("not json", encoding="utf-8")

    code = main(["--sidecar", str(sidecar), "--index", str(bad_index)])

    assert code == 2
    assert "error:" in capsys.readouterr().err


def test_cli_missing_index_returns_2(tmp_path: Path, capsys) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("old/p1")])

    code = main(["--sidecar", str(sidecar), "--index", str(tmp_path / "absent_review.json")])

    assert code == 2
    assert "error:" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Apply path: backup, append-only carry, provenance, idempotency
# ---------------------------------------------------------------------------


def _backups(tmp_path: Path) -> list[Path]:
    return sorted(tmp_path.glob("*_review_verdicts.jsonl.pre-carry-forward-*"))


def test_apply_writes_backup_and_appends_planned_line(tmp_path: Path) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "priorcycle/p1/birth_year",
                comment="carried comment",
                recorded_at="2025-05-05T10:00:00+00:00",
                stable_key=key,
            )
        ],
    )
    original_bytes = sidecar.read_bytes()
    original_lines = sidecar.read_text(encoding="utf-8").splitlines()

    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(tmp_path / "i_review.json"),
            "--apply",
        ]
    )

    assert code == EXIT_OK
    # Exactly one backup, byte-for-byte the pre-apply file.
    backups = _backups(tmp_path)
    assert len(backups) == 1
    assert backups[0].read_bytes() == original_bytes

    lines = sidecar.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert lines[0] == original_lines[0]  # existing line untouched
    appended = json.loads(lines[1])
    assert appended == {
        "schema_version": 2,
        "fact_id": "p1/birth_year",
        "verdict": "correct",
        "comment": "carried comment",
        "person_id": "p1",
        "fact_kind": "person",
        "recorded_at": "2025-05-05T10:00:00+00:00",  # ORIGINAL provenance
        "stable_key": key,
    }
    live = VerdictStore(sidecar).load()
    assert live["p1/birth_year"]["recorded_at"] == "2025-05-05T10:00:00+00:00"


def test_apply_is_name_free_on_stdout(tmp_path: Path, capsys) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(
        tmp_path,
        [_record("old/p1", stable_key=key, comment="Wilhelm Gruneberg is right")],
    )

    code = main(
        ["--sidecar", str(sidecar), "--index", str(tmp_path / "i_review.json"), "--apply"]
    )
    captured = capsys.readouterr()

    assert code == EXIT_OK
    assert "appended=1" in captured.out
    for forbidden in ("Wilhelm", "Gruneberg", "is right", key):
        assert forbidden not in captured.out + captured.err


def test_second_apply_appends_nothing(tmp_path: Path) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(tmp_path, [_record("old/p1", stable_key=key)])
    argv = ["--sidecar", str(sidecar), "--index", str(tmp_path / "i_review.json"), "--apply"]

    assert main(argv) == EXIT_OK
    after_first = sidecar.read_bytes()
    backups_after_first = _backups(tmp_path)

    assert main(argv) == EXIT_OK

    assert sidecar.read_bytes() == after_first
    assert _backups(tmp_path) == backups_after_first
    # The stranded source line still plans a carry, but the target already
    # carries the same content, so it is classified already_bound instead.
    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")
    assert plan.counts["carried"] == 0
    assert plan.entries == []


def test_apply_with_nothing_to_carry_writes_no_backup(tmp_path: Path, capsys) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(tmp_path, [_record("p1/birth_year", stable_key=key)])
    before = sidecar.read_bytes()

    code = main(
        ["--sidecar", str(sidecar), "--index", str(tmp_path / "i_review.json"), "--apply"]
    )

    assert code == EXIT_OK
    assert sidecar.read_bytes() == before
    assert _backups(tmp_path) == []
    assert "appended=0" in capsys.readouterr().out


def test_apply_refuses_stale_sidecar_without_writing(tmp_path: Path, capsys) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(tmp_path, [_record("old/p1", stable_key=key)])
    before = sidecar.read_bytes()

    real_plan = migration.plan_carry_forward
    calls = {"n": 0}

    def plan_then_concurrent_append(sidecar_path, index_path):
        plan = real_plan(sidecar_path, index_path)
        calls["n"] += 1
        if calls["n"] == 1:
            # Simulate another writer touching the sidecar after planning.
            with open(sidecar_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(_record("p2/birth_year")) + "\n")
        return plan

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(migration, "plan_carry_forward", plan_then_concurrent_append)
        code = main(
            ["--sidecar", str(sidecar), "--index", str(tmp_path / "i_review.json"), "--apply"]
        )

    assert code == EXIT_STALE_SIDECAR
    assert sidecar.read_bytes() != before  # the simulated concurrent write
    assert _backups(tmp_path) == []
    assert "error:" in capsys.readouterr().err


def test_apply_carry_forward_raises_on_stale_fingerprint(tmp_path: Path) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(tmp_path, [_record("old/p1", stable_key=key)])
    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")
    fingerprint = sidecar_fingerprint(sidecar)

    with open(sidecar, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(_record("p2/birth_year")) + "\n")

    with pytest.raises(StaleSidecarError):
        apply_carry_forward(
            sidecar,
            tmp_path / "i_review.json",
            plan=plan,
            expected_fingerprint=fingerprint,
        )


def test_apply_and_dry_run_are_mutually_exclusive(tmp_path: Path, capsys) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(tmp_path, [_record("old/p1", stable_key=key)])
    before = sidecar.read_bytes()

    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(tmp_path / "i_review.json"),
            "--apply",
            "--dry-run",
        ]
    )

    assert code == EXIT_INPUT_ERROR
    assert sidecar.read_bytes() == before
    assert _backups(tmp_path) == []
    assert "mutually exclusive" in capsys.readouterr().err


def test_apply_verification_failure_exits_4_and_keeps_backup(
    tmp_path: Path, capsys
) -> None:
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(tmp_path, [_record("old/p1", stable_key=key)])

    with pytest.MonkeyPatch.context() as mp:
        # Every reload answers empty: the guard appends, then the post-apply
        # assertion must fail loudly instead of reporting success.
        mp.setattr(migration.VerdictStore, "load", lambda self: {})
        code = main(
            ["--sidecar", str(sidecar), "--index", str(tmp_path / "i_review.json"), "--apply"]
        )

    assert code == EXIT_VERIFICATION_FAILED
    assert len(_backups(tmp_path)) == 1
    assert "backup remains" in capsys.readouterr().err


def test_apply_multiple_carries_appends_in_target_order_and_repeat_is_noop(
    tmp_path: Path,
) -> None:
    """Two carries, appended target-id sorted; the second --apply is a no-op."""
    facts = _facts(tmp_path, _build_index())
    p1_key = _key(facts, "p1/birth_year")
    p2_key = _key(facts, "p2/birth_year")
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "old/anna",
                stable_key=p2_key,
                person_id="p2",
                comment="anna comment",
                recorded_at="2025-02-02T00:00:00+00:00",
            ),
            _record(
                "old/wilhelm",
                stable_key=p1_key,
                person_id="p1",
                comment="wilhelm comment",
                recorded_at="2025-01-01T00:00:00+00:00",
            ),
        ],
    )
    before = sidecar.read_bytes()
    argv = [
        "--sidecar", str(sidecar),
        "--index", str(tmp_path / "i_review.json"),
        "--apply",
    ]

    assert main(argv) == EXIT_OK

    lines = sidecar.read_text(encoding="utf-8").splitlines()
    appended = [json.loads(line) for line in lines[2:]]
    # Plan entries are target-id sorted, independent of sidecar file order.
    assert [rec["fact_id"] for rec in appended] == [
        "p1/birth_year",
        "p2/birth_year",
    ]
    assert [rec["comment"] for rec in appended] == [
        "wilhelm comment",
        "anna comment",
    ]
    assert [rec["recorded_at"] for rec in appended] == [
        "2025-01-01T00:00:00+00:00",
        "2025-02-02T00:00:00+00:00",
    ]
    backups = _backups(tmp_path)
    assert len(backups) == 1
    assert backups[0].read_bytes() == before

    after_first = sidecar.read_bytes()
    assert main(argv) == EXIT_OK
    assert sidecar.read_bytes() == after_first
    assert _backups(tmp_path) == backups  # no second backup on a no-op run


def test_apply_recycled_id_binds_keyed_target_and_keeps_source_line(
    tmp_path: Path,
) -> None:
    """The stored key names Wilhelm's fact while the id now names Anna's."""
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "p2/birth_year",
                stable_key=key,
                person_id="p2",
                comment="judged in the older export",
                recorded_at="2025-03-03T00:00:00+00:00",
            )
        ],
    )
    original_line = sidecar.read_text(encoding="utf-8").splitlines()[0]

    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(tmp_path / "i_review.json"),
            "--apply",
        ]
    )

    assert code == EXIT_OK
    lines = sidecar.read_text(encoding="utf-8").splitlines()
    assert lines[0] == original_line  # the recycled-id line is never rewritten
    carried = json.loads(lines[1])
    assert carried["fact_id"] == "p1/birth_year"  # the key, not the id, wins
    assert carried["person_id"] == "p1"
    assert carried["recorded_at"] == "2025-03-03T00:00:00+00:00"
    live = VerdictStore(sidecar).load()
    assert live["p1/birth_year"]["recorded_at"] == "2025-03-03T00:00:00+00:00"
    # The original record still lives under its old (now recycled) id.
    assert live["p2/birth_year"]["comment"] == "judged in the older export"


def test_apply_backup_failure_aborts_before_append(tmp_path: Path, capsys) -> None:
    """Ordering guarantee: a failed backup write leaves the sidecar untouched."""
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(tmp_path, [_record("old/p1", stable_key=key)])
    before = sidecar.read_bytes()
    unwritable_backup = tmp_path / "no_such_dir" / "backup.jsonl"

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(migration, "_backup_path_for", lambda _path: unwritable_backup)
        code = main(
            [
                "--sidecar", str(sidecar),
                "--index", str(tmp_path / "i_review.json"),
                "--apply",
            ]
        )

    assert code == EXIT_INPUT_ERROR
    assert sidecar.read_bytes() == before
    assert not unwritable_backup.exists()
    assert "error:" in capsys.readouterr().err


def test_apply_corrupt_index_exits_2_without_writing(tmp_path: Path, capsys) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("old/p1")])
    before = sidecar.read_bytes()
    bad_index = tmp_path / "bad_review.json"
    bad_index.write_text("not json", encoding="utf-8")

    code = main(
        ["--sidecar", str(sidecar), "--index", str(bad_index), "--apply"]
    )

    assert code == EXIT_INPUT_ERROR
    assert sidecar.read_bytes() == before
    assert _backups(tmp_path) == []
    assert "error:" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Re-run convergence: a superseded duplicate must never be re-carried
# ---------------------------------------------------------------------------


def _duplicate_source_sidecar(tmp_path: Path) -> tuple[Path, str]:
    """One target with a superseded (older) and a newest source record."""
    facts = _facts(tmp_path, _build_index())
    key = _key(facts, "p1/birth_year")
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "old/superseded",
                comment="older judgment",
                recorded_at="2025-01-01T00:00:00+00:00",
                stable_key=key,
            ),
            _record(
                "old/newest",
                comment="newest judgment",
                recorded_at="2026-06-01T00:00:00+00:00",
                stable_key=key,
            ),
        ],
    )
    return sidecar, key


def test_duplicate_source_apply_converges_over_repeated_runs(
    tmp_path: Path, capsys
) -> None:
    """First apply appends only the newest; applies 2 and 3 append nothing."""
    sidecar, _key_value = _duplicate_source_sidecar(tmp_path)
    index = tmp_path / "i_review.json"
    argv = ["--sidecar", str(sidecar), "--index", str(index)]
    apply_argv = argv + ["--apply"]

    # Dry run first: one carry, one superseded loser.
    assert main(argv) == EXIT_OK
    dry_out = capsys.readouterr().out
    assert "carried=1" in dry_out
    assert "superseded=1" in dry_out

    assert main(apply_argv) == EXIT_OK
    first_out = capsys.readouterr().out
    assert "appended=1" in first_out
    lines = sidecar.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    appended = json.loads(lines[-1])
    assert appended["fact_id"] == "p1/birth_year"
    assert appended["comment"] == "newest judgment"
    assert appended["recorded_at"] == "2026-06-01T00:00:00+00:00"
    backups_after_first = _backups(tmp_path)
    assert len(backups_after_first) == 1
    after_first = sidecar.read_bytes()

    # Second and third applies: exit 0, appended=0, no new backup, no
    # rewrite.  The superseded duplicate must not resurrect as a new line.
    for _ in range(2):
        assert main(apply_argv) == EXIT_OK
        out = capsys.readouterr().out
        assert "appended=0" in out
        assert "backup=not-needed" in out
        assert sidecar.read_bytes() == after_first
        assert _backups(tmp_path) == backups_after_first

    live = VerdictStore(sidecar).load()
    assert live["p1/birth_year"]["comment"] == "newest judgment"
    assert live["p1/birth_year"]["recorded_at"] == "2026-06-01T00:00:00+00:00"


def test_duplicate_source_plan_after_apply_is_already_bound(
    tmp_path: Path,
) -> None:
    """After the first apply both sources classify already_bound, nothing
    superseded, and the live record keeps the newest content."""
    sidecar, _key_value = _duplicate_source_sidecar(tmp_path)
    index = tmp_path / "i_review.json"
    argv = ["--sidecar", str(sidecar), "--index", str(index), "--apply"]

    assert main(argv) == EXIT_OK

    plan = plan_carry_forward(sidecar, index)
    assert plan.counts["carried"] == 0
    assert plan.counts["superseded"] == 0
    assert plan.counts["already_bound"] >= 2
    assert plan.entries == []
    assert VerdictStore(sidecar).load()["p1/birth_year"]["comment"] == (
        "newest judgment"
    )

    # A third run must not flip the live content back to the older one.
    assert main(argv) == EXIT_OK
    live = VerdictStore(sidecar).load()["p1/birth_year"]
    assert live["comment"] == "newest judgment"
    assert live["recorded_at"] == "2026-06-01T00:00:00+00:00"


def test_live_record_equal_timestamp_different_content_blocks_carry(
    tmp_path: Path,
) -> None:
    """An equal-timestamp content tie keeps the live record."""
    sidecar, key = _duplicate_source_sidecar(tmp_path)
    # Replace the fixture with: a live target record and one stranded source
    # sharing the same recorded_at but carrying different content.
    same = "2026-01-01T00:00:00+00:00"
    sidecar.write_text(
        "".join(
            json.dumps(rec, ensure_ascii=False) + "\n"
            for rec in [
                _record(
                    "p1/birth_year",
                    comment="live judgment",
                    recorded_at=same,
                    stable_key=key,
                ),
                _record(
                    "old/p1",
                    comment="carried judgment",
                    recorded_at=same,
                    stable_key=key,
                ),
            ]
        ),
        encoding="utf-8",
    )

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["carried"] == 0
    assert plan.entries == []
    assert plan.counts["already_bound"] >= 2


def test_live_record_strictly_newer_blocks_carry(tmp_path: Path) -> None:
    sidecar, key = _duplicate_source_sidecar(tmp_path)
    sidecar.write_text(
        "".join(
            json.dumps(rec, ensure_ascii=False) + "\n"
            for rec in [
                _record(
                    "p1/birth_year",
                    comment="operator re-review",
                    recorded_at="2026-09-09T00:00:00+00:00",
                    stable_key=key,
                ),
                _record(
                    "old/p1",
                    comment="carried judgment",
                    recorded_at="2026-01-01T00:00:00+00:00",
                    stable_key=key,
                ),
            ]
        ),
        encoding="utf-8",
    )

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["carried"] == 0
    assert plan.entries == []
    assert plan.counts["already_bound"] >= 2


def test_live_record_strictly_older_still_carries(tmp_path: Path) -> None:
    """First-run behaviour is preserved: an older live record is overridden."""
    sidecar, key = _duplicate_source_sidecar(tmp_path)
    sidecar.write_text(
        "".join(
            json.dumps(rec, ensure_ascii=False) + "\n"
            for rec in [
                _record(
                    "p1/birth_year",
                    comment="stale live judgment",
                    recorded_at="2025-01-01T00:00:00+00:00",
                    stable_key=key,
                ),
                _record(
                    "old/p1",
                    comment="fresh carried judgment",
                    recorded_at="2026-06-01T00:00:00+00:00",
                    stable_key=key,
                ),
            ]
        ),
        encoding="utf-8",
    )

    plan = plan_carry_forward(sidecar, tmp_path / "i_review.json")

    assert plan.counts["carried"] == 1
    assert len(plan.entries) == 1
    entry = plan.entries[0]
    assert entry["source_fact_id"] == "old/p1"
    assert entry["target_fact_id"] == "p1/birth_year"
    assert entry["comment"] == "fresh carried judgment"
    assert entry["recorded_at"] == "2026-06-01T00:00:00+00:00"




# ---------------------------------------------------------------------------
# T05 operational smoke: one synthetic corpus exercising every classification
# ---------------------------------------------------------------------------


def _operational_corpus(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    """Two people plus a superseded duplicate and every skip category.

    Returns ``(sidecar, index_path, keys)``; the keys let the assertions
    check name-freedom without ever printing a name.
    """
    index_path = _write_index(tmp_path, _build_index())
    facts = load_review_export(index_path).facts_by_id
    p1_key = stable_key_for_fact(facts["p1/birth_year"])
    p2_key = stable_key_for_fact(facts["p2/birth_year"])
    sidecar = _write_sidecar(
        tmp_path,
        [
            # p1: a superseded duplicate (older) plus the newest judgment.
            _record(
                "old/p1-superseded",
                comment="older judgment",
                recorded_at="2025-01-01T00:00:00+00:00",
                stable_key=p1_key,
            ),
            _record(
                "old/p1-newest",
                comment="newest judgment",
                recorded_at="2026-06-01T00:00:00+00:00",
                stable_key=p1_key,
            ),
            # p2: a unique stranded carry.
            _record(
                "prior/p2-birth",
                person_id="p2",
                comment="anna judgment",
                recorded_at="2025-02-02T00:00:00+00:00",
                stable_key=p2_key,
            ),
            # A key that names nothing in the current export.
            _record(
                "old/gone",
                comment="gone judgment",
                recorded_at="2025-03-03T00:00:00+00:00",
                stable_key="nobody absent|birth_year|1800",
            ),
            # A cleared tombstone and a recall report: both skipped.
            _record("old/cleared", verdict="cleared", stable_key=p1_key),
            _record("recall/abc", verdict="missing"),
            # A participating record with no stored key: never back-filled.
            _record("old/unverifiable", comment="unverifiable judgment"),
        ],
    )
    return sidecar, index_path, {"p1": p1_key, "p2": p2_key}


def test_operational_smoke_end_to_end(tmp_path: Path, capsys) -> None:
    """Dry run, first apply, two no-op applies, conflict refusal -- one corpus."""
    sidecar, index_path, keys = _operational_corpus(tmp_path)
    argv = ["--sidecar", str(sidecar), "--index", str(index_path)]
    apply_argv = argv + ["--apply"]
    original_bytes = sidecar.read_bytes()
    original_lines = sidecar.read_text(encoding="utf-8").splitlines()

    # 1. Dry run: name-free counts for every classification, nothing written.
    assert main(argv) == EXIT_OK
    dry = capsys.readouterr()
    assert "carried=2" in dry.out
    assert "superseded=1" in dry.out
    assert "gone=1" in dry.out
    assert "ambiguous=0" in dry.out
    assert "drifted=0" in dry.out
    assert "already_bound=0" in dry.out
    assert "cleared=1" in dry.out
    assert "recalls=1" in dry.out
    assert "unverifiable=1" in dry.out
    assert sidecar.read_bytes() == original_bytes
    assert _backups(tmp_path) == []
    for forbidden in ("Wilhelm", "Gruneberg", "Anna", "Brauer", "judgment"):
        assert forbidden not in dry.out + dry.err

    # 2. First apply appends exactly the two planned carries in target order,
    #    newest source wins, original recorded_at preserved, stdout name-free.
    assert main(apply_argv) == EXIT_OK
    applied = capsys.readouterr()
    assert "appended=2" in applied.out
    lines = sidecar.read_text(encoding="utf-8").splitlines()
    assert lines[: len(original_lines)] == original_lines
    appended = [json.loads(line) for line in lines[len(original_lines):]]
    assert [rec["fact_id"] for rec in appended] == [
        "p1/birth_year",
        "p2/birth_year",
    ]
    assert [rec["comment"] for rec in appended] == [
        "newest judgment",
        "anna judgment",
    ]
    assert [rec["recorded_at"] for rec in appended] == [
        "2026-06-01T00:00:00+00:00",
        "2025-02-02T00:00:00+00:00",
    ]
    assert [rec["person_id"] for rec in appended] == ["p1", "p2"]
    backups = _backups(tmp_path)
    assert len(backups) == 1
    assert backups[0].read_bytes() == original_bytes
    for forbidden in (
        "Wilhelm", "Gruneberg", "Anna", "Brauer", "judgment",
        keys["p1"], keys["p2"],
    ):
        assert forbidden not in applied.out + applied.err

    after_first = sidecar.read_bytes()
    live = VerdictStore(sidecar).load()
    assert live["p1/birth_year"]["comment"] == "newest judgment"
    assert live["p2/birth_year"]["comment"] == "anna judgment"

    # 3. Second and third applies: exit 0, appended=0, no new backup, and the
    #    live content never changes after the first apply.
    for _ in range(2):
        assert main(apply_argv) == EXIT_OK
        repeat = capsys.readouterr()
        assert "appended=0" in repeat.out
        assert "backup=not-needed" in repeat.out
        assert sidecar.read_bytes() == after_first
        assert _backups(tmp_path) == backups
        live = VerdictStore(sidecar).load()
        assert live["p1/birth_year"]["comment"] == "newest judgment"
        assert live["p1/birth_year"]["recorded_at"] == (
            "2026-06-01T00:00:00+00:00"
        )
        assert live["p2/birth_year"]["comment"] == "anna judgment"
        assert live["p2/birth_year"]["recorded_at"] == (
            "2025-02-02T00:00:00+00:00"
        )

    # 4. --apply with --dry-run is refused before any write.
    before_conflict = sidecar.read_bytes()
    assert main(apply_argv + ["--dry-run"]) == EXIT_INPUT_ERROR
    assert sidecar.read_bytes() == before_conflict
    assert _backups(tmp_path) == backups
    assert "mutually exclusive" in capsys.readouterr().err


def test_operational_smoke_stale_sidecar_exits_3_without_writing(
    tmp_path: Path, capsys
) -> None:
    """A sidecar mutated between plan and write aborts with exit 3, no backup."""
    sidecar, index_path, _keys = _operational_corpus(tmp_path)
    before = sidecar.read_bytes()
    real_plan = migration.plan_carry_forward
    calls = {"n": 0}

    def plan_then_concurrent_append(sidecar_path, index_path_arg):
        plan = real_plan(sidecar_path, index_path_arg)
        calls["n"] += 1
        if calls["n"] == 1:
            # Simulate another writer touching the sidecar after planning.
            with open(sidecar_path, "a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(_record("p2/birth_year", verdict="cleared"))
                    + "\n"
                )
        return plan

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(migration, "plan_carry_forward", plan_then_concurrent_append)
        code = main(
            ["--sidecar", str(sidecar), "--index", str(index_path), "--apply"]
        )

    assert code == EXIT_STALE_SIDECAR
    assert sidecar.read_bytes() != before  # only the simulated concurrent write
    assert len(sidecar.read_text(encoding="utf-8").splitlines()) == 8
    assert _backups(tmp_path) == []
    assert "error:" in capsys.readouterr().err
