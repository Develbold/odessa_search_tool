"""Tests for scripts/migrate_verdicts_stable_key.py.

All names are synthetic (INV-05): the Gruneberg/Brauer pool from
tests/test_review_explorer_e2e.py is reused; no real surnames are
introduced.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from odessa_tool.review_harness import load_review_export
from scripts.migrate_verdicts_stable_key import backfill_record, migrate_sidecar


# ---------------------------------------------------------------------------
# Synthetic review index (schema_version 1) with two people, one warning,
# one relationship and one marriage fact -- the minimal shape
# load_review_export accepts.
# ---------------------------------------------------------------------------


def _pid(shift: int, n: int) -> str:
    """Person id; shift=0 is the canonical id, non-zero a visibly shifted id."""
    return f"p{n}" if shift == 0 else f"p{n}_{shift}"


def _fact_id(shift: int, n: int, field: str = "birth_year") -> str:
    return f"{_pid(shift, n)}/{field}"


def _build_index(*, shift: int = 0) -> dict:
    """One synthetic index.  A non-zero *shift* re-keys every person and
    fact id so a shifted cycle's index still describes the same facts (the
    id change must not change the derived stable_key)."""
    p1, p2 = _pid(shift, 1), _pid(shift, 2)
    return {
        "schema_version": 1,
        "documents_dir": "documents",
        "subject": {"primary_given": "Wilhelm", "primary_surname": "Gruneberg"},
        "people": [
            {
                "id": p1,
                "primary_given": "Wilhelm",
                "primary_surname": "Gruneberg",
                "facts": [
                    {"fact_id": _fact_id(shift, 1), "field": "birth_year", "value": "1895"},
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
                    {"fact_id": _fact_id(shift, 2), "field": "birth_year", "value": "1901"},
                ],
                "warnings": [],
            },
        ],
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


def _write_index(tmp_path: Path, index: dict, name: str) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(index), encoding="utf-8")
    return path


def _sidecar_record(fact_id: str, verdict: str = "correct", **extra) -> dict:
    return {
        "schema_version": 2,
        "fact_id": fact_id,
        "verdict": verdict,
        "comment": "",
        "person_id": "p1",
        "fact_kind": "person",
        "recorded_at": "2026-01-01T00:00:00+00:00",
        **extra,
    }


def _write_sidecar(tmp_path: Path, records: list[dict], name: str | None = None) -> Path:
    path = tmp_path / (name or "GruneWoltdamm_Wilhelm_review_verdicts.jsonl")
    path.write_text(
        "".join(json.dumps(r) + "\n" for r in records), encoding="utf-8"
    )
    return path


def _load_records(path: Path) -> dict[str, dict]:
    return {
        json.loads(line)["fact_id"]: json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line
    }


# ---------------------------------------------------------------------------
# backfill_record unit behaviour
# ---------------------------------------------------------------------------


def test_backfill_record_person_fact(tmp_path: Path) -> None:
    index_path = _write_index(tmp_path, _build_index(), "i_review.json")
    facts_by_id = load_review_export(index_path).facts_by_id
    rec = _sidecar_record(_fact_id(0, 1))
    key = backfill_record(rec, facts_by_id)
    assert key == "wilhelm gruneberg|birth_year|1895"
    assert rec["stable_key"] == key


def test_backfill_record_unknown_fact_id_returns_empty(tmp_path: Path) -> None:
    index_path = _write_index(tmp_path, _build_index(), "i_review.json")
    facts_by_id = load_review_export(index_path).facts_by_id
    rec = _sidecar_record("missing/000000000000")
    assert backfill_record(rec, facts_by_id) == ""
    assert "stable_key" not in rec


# ---------------------------------------------------------------------------
# Full migration
# ---------------------------------------------------------------------------


def test_migrate_sidecar_backfills_every_kind(tmp_path: Path) -> None:
    index_path = _write_index(tmp_path, _build_index(), "i_review.json")
    sidecar = _write_sidecar(tmp_path, [
        _sidecar_record(_fact_id(0, 1)),
        _sidecar_record(_fact_id(0, 2)),
        _sidecar_record("warn/p1/abc"),
        _sidecar_record("rel/p1/p2/spouse"),
        _sidecar_record("marriage/p1/p2/marriage_year"),
    ])

    backfilled, missing = migrate_sidecar(sidecar, index_path)

    assert backfilled == 5
    assert missing == 0
    records = _load_records(sidecar)
    assert records[_fact_id(0, 1)]["stable_key"] == "wilhelm gruneberg|birth_year|1895"
    assert records[_fact_id(0, 2)]["stable_key"] == "anna brauer|birth_year|1901"
    assert records["warn/p1/abc"]["stable_key"] == "wilhelm gruneberg|warning|withheld edge: no source"
    assert records["rel/p1/p2/spouse"]["stable_key"] == "anna brauer / wilhelm gruneberg|spouse|"
    assert records["marriage/p1/p2/marriage_year"]["stable_key"] == (
        "anna brauer / wilhelm gruneberg|marriage_year|1920"
    )


def test_migrate_sidecar_writes_pre_migration_backup(tmp_path: Path) -> None:
    index_path = _write_index(tmp_path, _build_index(), "i_review.json")
    sidecar = _write_sidecar(tmp_path, [_sidecar_record(_fact_id(0, 1))])
    original_bytes = sidecar.read_bytes()

    migrate_sidecar(sidecar, index_path)

    backup = Path(str(sidecar) + ".pre-migration")
    assert backup.exists()
    assert backup.read_bytes() == original_bytes
    # The original was rewritten (now carries the key)
    assert b"stable_key" in sidecar.read_bytes()


def test_migrate_sidecar_preserves_unrelated_fields(tmp_path: Path) -> None:
    index_path = _write_index(tmp_path, _build_index(), "i_review.json")
    rec = _sidecar_record(_fact_id(0, 1), comment="looks right", person_id="p1")
    sidecar = _write_sidecar(tmp_path, [rec])

    migrate_sidecar(sidecar, index_path)

    loaded = _load_records(sidecar)[_fact_id(0, 1)]
    assert loaded["comment"] == "looks right"
    assert loaded["person_id"] == "p1"
    assert loaded["verdict"] == "correct"


def test_migrate_sidecar_recall_and_drift_counted_missing(tmp_path: Path) -> None:
    index_path = _write_index(tmp_path, _build_index(), "i_review.json")
    recall = {
        "schema_version": 2,
        "fact_id": "missing/0123456789ab",
        "verdict": "missing",
        "recall_kind": "fact",
        "person_id": "p1",
        "field": "death_year",
        "value": "1960",
        "comment": "",
    }
    drift = _sidecar_record("p99/birth_year")  # a fact the index no longer lists
    sidecar = _write_sidecar(tmp_path, [_sidecar_record(_fact_id(0, 1)), recall, drift])

    backfilled, missing = migrate_sidecar(sidecar, index_path)

    assert backfilled == 1
    assert missing == 2
    records = _load_records(sidecar)
    assert "stable_key" in records[_fact_id(0, 1)]
    assert "stable_key" not in records["missing/0123456789ab"]
    assert "stable_key" not in records["p99/birth_year"]


def test_migrate_sidecar_is_idempotent(tmp_path: Path) -> None:
    index_path = _write_index(tmp_path, _build_index(), "i_review.json")
    sidecar = _write_sidecar(tmp_path, [_sidecar_record(_fact_id(0, 1))])

    first = migrate_sidecar(sidecar, index_path)
    after_first = sidecar.read_bytes()
    second = migrate_sidecar(sidecar, index_path)
    after_second = sidecar.read_bytes()

    assert first == (1, 0)
    assert second == (1, 0)
    assert after_first == after_second


def test_fact_id_shifted_index_backfills_same_stable_key(tmp_path: Path) -> None:
    """The same fact content under shifted fact ids still derives the same
    cross-cycle stable_key (the id is never part of the key)."""
    original_index = _write_index(tmp_path, _build_index(shift=0), "orig_review.json")
    shifted_index = _write_index(tmp_path, _build_index(shift=100), "shift_review.json")

    orig_sidecar = _write_sidecar(tmp_path, [_sidecar_record(_fact_id(0, 1))])
    shift_sidecar = _write_sidecar(
        tmp_path, [_sidecar_record(_fact_id(100, 1))], name="shift_verdicts.jsonl"
    )

    migrate_sidecar(orig_sidecar, original_index)
    migrate_sidecar(shift_sidecar, shifted_index)

    orig_key = _load_records(orig_sidecar)[_fact_id(0, 1)]["stable_key"]
    shift_key = _load_records(shift_sidecar)[_fact_id(100, 1)]["stable_key"]
    assert orig_key == shift_key == "wilhelm gruneberg|birth_year|1895"


def test_migrate_sidecar_preserves_malformed_line(tmp_path: Path, capsys) -> None:
    index_path = _write_index(tmp_path, _build_index(), "i_review.json")
    sidecar = _write_sidecar(tmp_path, [_sidecar_record(_fact_id(0, 1))])
    raw = sidecar.read_text(encoding="utf-8")
    sidecar.write_text("NOT VALID JSON\n" + raw, encoding="utf-8")

    migrate_sidecar(sidecar, index_path)

    lines = sidecar.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "NOT VALID JSON"  # preserved verbatim
    assert json.loads(lines[1])["fact_id"] == _fact_id(0, 1)
    assert json.loads(lines[1])["stable_key"] == "wilhelm gruneberg|birth_year|1895"
    captured = capsys.readouterr()
    assert "malformed line 1" in captured.err


def test_migrate_sidecar_missing_sidecar_is_noop(tmp_path: Path) -> None:
    index_path = _write_index(tmp_path, _build_index(), "i_review.json")
    sidecar = tmp_path / "absent_verdicts.jsonl"
    assert migrate_sidecar(sidecar, index_path) == (0, 0)
    assert not sidecar.exists()


def test_migrate_sidecar_invalid_index_raises(tmp_path: Path) -> None:
    sidecar = _write_sidecar(tmp_path, [_sidecar_record(_fact_id(0, 1))])
    bad_index = tmp_path / "bad_review.json"
    bad_index.write_text("not json", encoding="utf-8")
    with pytest.raises(ValueError):
        migrate_sidecar(sidecar, bad_index)
