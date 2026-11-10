"""Tests for scripts/reanchor_verdicts_by_stable_id.py (M048/S04, D151).

The re-anchoring migration binds live ``correct``/``incorrect`` records to
the current export's fact ids by the index's cross-crawl ``stable_fact_id``,
falling back to the legacy ``stable_key`` only for records written before
the field existed.  These tests pin the documented behaviour: a name-free
dry run, an append-only apply with a byte-for-byte backup, idempotence, the
stable-id match, the legacy fallback (and its refusal to back-fill), the
gone/ambiguous/unverifiable classifications, and the stale-sidecar exit.

All names are synthetic (INV-05): the Gruneberg/Brauer pool from the
existing migration tests is reused; no real surnames or dates are
introduced.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from odessa_tool.review_verdicts import VerdictStore
from scripts import reanchor_verdicts_by_stable_id as migration
from scripts.reanchor_verdicts_by_stable_id import (
    EXIT_INPUT_ERROR,
    EXIT_OK,
    EXIT_STALE_SIDECAR,
    EXIT_VERIFICATION_FAILED,
    StaleSidecarError,
    apply_reanchor,
    build_key_to_ids,
    build_stable_id_to_ids,
    main,
    plan_reanchor,
    scan_sidecar,
    sidecar_fingerprint,
    write_fact_ids_file,
)

STABLE_WILHELM = "a" * 40
STABLE_ANNA = "b" * 40


def _warn_stable_id(stable_id: str, text: str) -> str:
    digest = hashlib.sha1(f"{stable_id}\x00{text}".encode("utf-8")).hexdigest()[:12]
    return f"warn/{stable_id}/{digest}"


# ---------------------------------------------------------------------------
# Synthetic review index (schema_version 1) with the additive stable ids the
# real export writes: two people, one warning, one relationship and one
# marriage fact, plus an optional duplicate-content third person.
# ---------------------------------------------------------------------------


def _build_index(*, duplicate_wilhelm_fact: bool = False) -> dict:
    p1, p2 = "p1", "p2"
    warning_text = "withheld edge: no source"
    people = [
        {
            "id": p1,
            "primary_given": "Wilhelm",
            "primary_surname": "Gruneberg",
            "stable_id": STABLE_WILHELM,
            "facts": [
                {
                    "fact_id": f"{p1}/birth_year",
                    "field": "birth_year",
                    "value": "1895",
                    "stable_fact_id": f"{STABLE_WILHELM}/birth_year",
                },
            ],
            "warnings": [
                {
                    "fact_id": f"warn/{p1}/abc",
                    "text": warning_text,
                    "stable_fact_id": _warn_stable_id(STABLE_WILHELM, warning_text),
                },
            ],
        },
        {
            "id": p2,
            "primary_given": "Anna",
            "primary_surname": "Brauer",
            "stable_id": STABLE_ANNA,
            "facts": [
                {
                    "fact_id": f"{p2}/birth_year",
                    "field": "birth_year",
                    "value": "1901",
                    "stable_fact_id": f"{STABLE_ANNA}/birth_year",
                },
            ],
            "warnings": [],
        },
    ]
    if duplicate_wilhelm_fact:
        # A second person with identical content shares the path-independent
        # stable id, so the stable fact id names more than one current fact.
        people.append(
            {
                "id": "p3",
                "primary_given": "Wilhelm",
                "primary_surname": "Gruneberg",
                "stable_id": STABLE_WILHELM,
                "facts": [
                    {
                        "fact_id": "p3/birth_year",
                        "field": "birth_year",
                        "value": "1895",
                        "stable_fact_id": f"{STABLE_WILHELM}/birth_year",
                    },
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
                "stable_fact_id": (
                    f"rel/spouse/{STABLE_WILHELM}/{STABLE_ANNA}/abc123abc123"
                ),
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
                        "stable_fact_id": (
                            f"marriage/{STABLE_WILHELM}/{STABLE_ANNA}/marriage_year"
                        ),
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
    stable_fact_id: str | None = None,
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
    return sorted(tmp_path.glob("*_review_verdicts.jsonl.pre-reanchor-*"))


def _index(tmp_path: Path, **kwargs) -> Path:
    return _write_index(tmp_path, _build_index(**kwargs))


# ---------------------------------------------------------------------------
# Identity maps / scan
# ---------------------------------------------------------------------------


def test_build_stable_id_to_ids_groups_only_non_empty_ids(tmp_path: Path) -> None:
    from odessa_tool.review_harness import load_review_export

    facts = load_review_export(_index(tmp_path)).facts_by_id
    mapping = build_stable_id_to_ids(facts)
    assert mapping[f"{STABLE_WILHELM}/birth_year"] == ["p1/birth_year"]
    assert mapping[f"{STABLE_ANNA}/birth_year"] == ["p2/birth_year"]
    # Every key is a non-empty string; an index entry without one is omitted.
    assert all(key for key in mapping)


def test_build_key_to_ids_groups_only_non_empty_keys(tmp_path: Path) -> None:
    from odessa_tool.review_harness import load_review_export

    facts = load_review_export(_index(tmp_path)).facts_by_id
    mapping = build_key_to_ids(facts)
    assert mapping["wilhelm gruneberg|birth_year|1895"] == ["p1/birth_year"]


def test_scan_sidecar_last_line_wins(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("p1/birth_year", verdict="correct"),
            _record("p1/birth_year", verdict="incorrect"),
        ],
    )
    scan = scan_sidecar(sidecar)
    assert scan.records["p1/birth_year"]["verdict"] == "incorrect"


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def test_plan_reanchors_by_stable_fact_id(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "priorcycle/p1/birth_year",
                stable_fact_id=f"{STABLE_WILHELM}/birth_year",
            )
        ],
    )
    plan = plan_reanchor(sidecar, _index(tmp_path))
    assert plan.counts["reanchored"] == 1
    assert plan.entries == [
        {
            "source_fact_id": "priorcycle/p1/birth_year",
            "target_fact_id": "p1/birth_year",
            "verdict": "correct",
            "comment": "",
            "recorded_at": "2026-01-01T00:00:00+00:00",
            "person_id": "p1",
            "fact_kind": "person",
            "stable_key": "",
            "stable_fact_id": f"{STABLE_WILHELM}/birth_year",
            "matched_by": "stable_fact_id",
        }
    ]


def test_stable_fact_id_match_beats_a_conflicting_legacy_key(tmp_path: Path) -> None:
    """The stable id is the authoritative identity when both are present."""
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "old/p1",
                stable_key="anna brauer|birth_year|1901",  # Anna's content
                stable_fact_id=f"{STABLE_WILHELM}/birth_year",
            )
        ],
    )
    plan = plan_reanchor(sidecar, _index(tmp_path))
    assert plan.entries[0]["target_fact_id"] == "p1/birth_year"
    assert plan.entries[0]["matched_by"] == "stable_fact_id"


def test_legacy_record_falls_back_to_stable_key(tmp_path: Path) -> None:
    """A record written before D151 carries only ``stable_key``.

    It is still re-anchored by the legacy path, and the appended record must
    NOT be back-filled with a stable_fact_id from the current index (the
    same refusal the carry-forward migration makes for ``stable_key``).
    """
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "priorcycle/p1/birth_year",
                stable_key="wilhelm gruneberg|birth_year|1895",
            )
        ],
    )
    plan = plan_reanchor(sidecar, _index(tmp_path))
    assert plan.counts["reanchored"] == 1
    assert plan.entries[0]["matched_by"] == "stable_key"
    assert plan.entries[0]["stable_fact_id"] == ""

    assert main(
        ["--sidecar", str(sidecar), "--index", str(_index(tmp_path)), "--apply"]
    ) == EXIT_OK
    appended = json.loads(sidecar.read_text(encoding="utf-8").splitlines()[1])
    assert appended["stable_key"] == "wilhelm gruneberg|birth_year|1895"
    assert "stable_fact_id" not in appended


def test_already_bound_when_id_and_identity_agree(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("p1/birth_year", stable_fact_id=f"{STABLE_WILHELM}/birth_year")],
    )
    plan = plan_reanchor(sidecar, _index(tmp_path))
    assert plan.entries == []
    assert plan.counts["already_bound"] == 1


def test_drifted_id_is_reported_but_the_stable_id_picks_the_target(
    tmp_path: Path,
) -> None:
    """The id exists but now names different content: the stored id wins."""
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "p1/birth_year",  # exists, but now Wilhelm's fact
                stable_fact_id=f"{STABLE_ANNA}/birth_year",
                person_id="p2",
            )
        ],
    )
    plan = plan_reanchor(sidecar, _index(tmp_path))
    assert plan.counts["drifted"] == 1
    assert plan.entries[0]["target_fact_id"] == "p2/birth_year"


def test_gone_when_no_fact_carries_the_stable_id(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("old/p1", stable_fact_id=f"{'c' * 40}/birth_year")],
    )
    plan = plan_reanchor(sidecar, _index(tmp_path))
    assert plan.entries == []
    assert plan.counts["gone"] == 1


def test_ambiguous_when_two_facts_share_the_stable_id(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("old/p1", stable_fact_id=f"{STABLE_WILHELM}/birth_year")],
    )
    plan = plan_reanchor(sidecar, _index(tmp_path, duplicate_wilhelm_fact=True))
    assert plan.entries == []
    assert plan.counts["ambiguous"] == 1


def test_unverifiable_record_without_any_identity(tmp_path: Path) -> None:
    sidecar = _write_sidecar(tmp_path, [_record("old/p1")])
    plan = plan_reanchor(sidecar, _index(tmp_path))
    assert plan.entries == []
    assert plan.counts["unverifiable"] == 1


def test_cleared_and_recall_records_are_skipped(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("p1/birth_year", verdict="cleared"),
            _record("missing/abc", verdict="missing", fact_kind="recall_fact"),
        ],
    )
    plan = plan_reanchor(sidecar, _index(tmp_path))
    assert plan.entries == []
    assert plan.counts["cleared"] == 1
    assert plan.counts["recalls"] == 1


def test_stable_id_match_reaches_relationship_and_marriage_facts(
    tmp_path: Path,
) -> None:
    rel_id = f"rel/spouse/{STABLE_WILHELM}/{STABLE_ANNA}/abc123abc123"
    marriage_id = f"marriage/{STABLE_WILHELM}/{STABLE_ANNA}/marriage_year"
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("old/rel", stable_fact_id=rel_id, fact_kind="relationship"),
            _record("old/marriage", stable_fact_id=marriage_id, fact_kind="marriage"),
        ],
    )
    plan = plan_reanchor(sidecar, _index(tmp_path))
    targets = {entry["target_fact_id"] for entry in plan.entries}
    assert targets == {
        "rel/p1/p2/spouse",
        "marriage/p1/p2/marriage_year",
    }
    by_target = {entry["target_fact_id"]: entry for entry in plan.entries}
    assert by_target["rel/p1/p2/spouse"]["person_id"] == "p1"
    assert by_target["rel/p1/p2/spouse"]["fact_kind"] == "relationship"
    assert by_target["marriage/p1/p2/marriage_year"]["person_id"] == "p1"
    assert by_target["marriage/p1/p2/marriage_year"]["fact_kind"] == "marriage"


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def test_report_is_name_free_and_hides_comments(tmp_path: Path, capsys) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "old/p1",
                comment="Wilhelm Gruneberg 1895 is right",
                stable_key="wilhelm gruneberg|birth_year|1895",
                stable_fact_id=f"{STABLE_WILHELM}/birth_year",
            )
        ],
    )
    code = main(["--sidecar", str(sidecar), "--index", str(_index(tmp_path))])
    out = capsys.readouterr().out

    assert code == EXIT_OK
    assert "reanchored=1" in out
    for forbidden in (
        "Wilhelm",
        "Gruneberg",
        "1895",
        "is right",
        STABLE_WILHELM,
        "wilhelm gruneberg|birth_year|1895",
    ):
        assert forbidden not in out


def test_summary_line_names_the_required_counts(tmp_path: Path) -> None:
    sidecar = _write_sidecar(tmp_path, [])
    plan = plan_reanchor(sidecar, _index(tmp_path))
    line = plan.summary_line()
    for name in (
        "reanchored=",
        "already_bound=",
        "ambiguous=",
        "gone=",
        "unverifiable=",
        "drifted=",
        "recalls=",
    ):
        assert name in line


def test_fact_ids_file_writes_source_target_pairs(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("old/p1", stable_fact_id=f"{STABLE_WILHELM}/birth_year")],
    )
    plan = plan_reanchor(sidecar, _index(tmp_path))
    out = tmp_path / "pairs.jsonl"
    write_fact_ids_file(out, plan)
    pair = json.loads(out.read_text(encoding="utf-8").splitlines()[0])
    assert pair["source_fact_id"] == "old/p1"
    assert pair["target_fact_id"] == "p1/birth_year"
    assert pair["matched_by"] == "stable_fact_id"
    assert pair["recorded_at"] == "2026-01-01T00:00:00+00:00"


def test_cli_fact_ids_file(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("old/p1", stable_fact_id=f"{STABLE_WILHELM}/birth_year")],
    )
    out = tmp_path / "pairs.jsonl"
    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(_index(tmp_path)),
            "--fact-ids-file", str(out),
        ]
    )
    assert code == EXIT_OK
    assert json.loads(out.read_text(encoding="utf-8").splitlines()[0])[
        "target_fact_id"
    ] == "p1/birth_year"


def test_malformed_and_fact_id_less_lines_counted_never_echoed(
    tmp_path: Path, capsys
) -> None:
    sidecar = tmp_path / "synthetic_review_verdicts.jsonl"
    secret = "Wilhelm Gruneberg 1895"
    sidecar.write_text(
        "not json " + secret + "\n"
        + json.dumps({"verdict": "correct", "comment": secret}) + "\n"
        + json.dumps(
            _record("old/p1", stable_fact_id=f"{STABLE_WILHELM}/birth_year")
        )
        + "\n",
        encoding="utf-8",
    )
    plan = plan_reanchor(sidecar, _index(tmp_path))
    err = capsys.readouterr().err
    assert plan.counts["malformed"] == 1
    assert plan.counts["missing_fact_id"] == 1
    assert plan.counts["reanchored"] == 1
    assert secret not in err
    assert "Wilhelm" not in err


def test_missing_sidecar_is_an_empty_plan(tmp_path: Path) -> None:
    plan = plan_reanchor(
        tmp_path / "GruneWoltdamm_Wilhelm_review_verdicts.jsonl", _index(tmp_path)
    )
    assert plan.entries == []
    assert plan.counts["reanchored"] == 0


# ---------------------------------------------------------------------------
# CLI / apply
# ---------------------------------------------------------------------------


def test_cli_dry_run_is_default_and_writes_nothing(tmp_path: Path, capsys) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("old/p1", stable_fact_id=f"{STABLE_WILHELM}/birth_year")],
    )
    before = sidecar.read_bytes()

    code = main(["--sidecar", str(sidecar), "--index", str(_index(tmp_path))])

    assert code == EXIT_OK
    assert sidecar.read_bytes() == before
    assert _backups(tmp_path) == []
    assert "reanchored=1" in capsys.readouterr().out


def test_apply_writes_backup_and_appends_the_planned_line(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "priorcycle/p1/birth_year",
                comment="carried comment",
                recorded_at="2025-05-05T10:00:00+00:00",
                stable_fact_id=f"{STABLE_WILHELM}/birth_year",
            )
        ],
    )
    original_bytes = sidecar.read_bytes()
    original_lines = sidecar.read_text(encoding="utf-8").splitlines()

    code = main(
        ["--sidecar", str(sidecar), "--index", str(_index(tmp_path)), "--apply"]
    )

    assert code == EXIT_OK
    backups = _backups(tmp_path)
    assert len(backups) == 1
    assert backups[0].read_bytes() == original_bytes

    lines = sidecar.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert lines[0] == original_lines[0]  # append-only: original untouched
    assert json.loads(lines[1]) == {
        "schema_version": 2,
        "fact_id": "p1/birth_year",
        "verdict": "correct",
        "comment": "carried comment",
        "person_id": "p1",
        "fact_kind": "person",
        "recorded_at": "2025-05-05T10:00:00+00:00",  # ORIGINAL provenance
        "stable_fact_id": f"{STABLE_WILHELM}/birth_year",
    }
    live = VerdictStore(sidecar).load()
    assert live["p1/birth_year"]["recorded_at"] == "2025-05-05T10:00:00+00:00"


def test_apply_is_name_free_on_stdout(tmp_path: Path, capsys) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "old/p1",
                comment="Wilhelm Gruneberg is right",
                stable_fact_id=f"{STABLE_WILHELM}/birth_year",
            )
        ],
    )
    code = main(
        ["--sidecar", str(sidecar), "--index", str(_index(tmp_path)), "--apply"]
    )
    captured = capsys.readouterr()

    assert code == EXIT_OK
    assert "appended=1" in captured.out
    for forbidden in ("Wilhelm", "Gruneberg", "is right", STABLE_WILHELM):
        assert forbidden not in captured.out + captured.err


def test_second_apply_appends_nothing(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("old/p1", stable_fact_id=f"{STABLE_WILHELM}/birth_year")],
    )
    argv = ["--sidecar", str(sidecar), "--index", str(_index(tmp_path)), "--apply"]

    assert main(argv) == EXIT_OK
    after_first = sidecar.read_bytes()
    backups_after_first = _backups(tmp_path)

    assert main(argv) == EXIT_OK

    assert sidecar.read_bytes() == after_first
    assert _backups(tmp_path) == backups_after_first
    plan = plan_reanchor(sidecar, _index(tmp_path))
    assert plan.counts["reanchored"] == 0
    assert plan.entries == []


def test_apply_with_nothing_to_reanchor_writes_no_backup(
    tmp_path: Path, capsys
) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("p1/birth_year", stable_fact_id=f"{STABLE_WILHELM}/birth_year")],
    )
    before = sidecar.read_bytes()

    code = main(
        ["--sidecar", str(sidecar), "--index", str(_index(tmp_path)), "--apply"]
    )

    assert code == EXIT_OK
    assert sidecar.read_bytes() == before
    assert _backups(tmp_path) == []
    assert "appended=0" in capsys.readouterr().out


def test_apply_and_dry_run_are_mutually_exclusive(tmp_path: Path, capsys) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("old/p1", stable_fact_id=f"{STABLE_WILHELM}/birth_year")],
    )
    before = sidecar.read_bytes()

    code = main(
        [
            "--sidecar", str(sidecar),
            "--index", str(_index(tmp_path)),
            "--apply",
            "--dry-run",
        ]
    )

    assert code == EXIT_INPUT_ERROR
    assert sidecar.read_bytes() == before
    assert _backups(tmp_path) == []
    assert "mutually exclusive" in capsys.readouterr().err


def test_apply_refuses_stale_sidecar_without_writing(
    tmp_path: Path, capsys
) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("old/p1", stable_fact_id=f"{STABLE_WILHELM}/birth_year")],
    )
    before = sidecar.read_bytes()

    real_plan = migration.plan_reanchor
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
        mp.setattr(migration, "plan_reanchor", plan_then_concurrent_append)
        code = main(
            ["--sidecar", str(sidecar), "--index", str(_index(tmp_path)), "--apply"]
        )

    assert code == EXIT_STALE_SIDECAR
    assert sidecar.read_bytes() != before  # the simulated concurrent write
    assert _backups(tmp_path) == []
    assert "error:" in capsys.readouterr().err


def test_apply_reanchor_raises_on_stale_fingerprint(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("old/p1", stable_fact_id=f"{STABLE_WILHELM}/birth_year")],
    )
    plan = plan_reanchor(sidecar, _index(tmp_path))
    fingerprint = sidecar_fingerprint(sidecar)

    with open(sidecar, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(_record("p2/birth_year")) + "\n")

    with pytest.raises(StaleSidecarError):
        apply_reanchor(
            sidecar,
            _index(tmp_path),
            plan=plan,
            expected_fingerprint=fingerprint,
        )


def test_apply_verification_failure_exits_4_and_keeps_backup(
    tmp_path: Path, capsys
) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("old/p1", stable_fact_id=f"{STABLE_WILHELM}/birth_year")],
    )

    with pytest.MonkeyPatch.context() as mp:
        # Every reload answers empty: the guard appends, then the post-apply
        # assertion must fail loudly instead of reporting success.
        mp.setattr(migration.VerdictStore, "load", lambda self: {})
        code = main(
            ["--sidecar", str(sidecar), "--index", str(_index(tmp_path)), "--apply"]
        )

    assert code == EXIT_VERIFICATION_FAILED
    assert len(_backups(tmp_path)) == 1
    assert "backup remains" in capsys.readouterr().err


def test_apply_multiple_reanchors_append_in_target_order(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("old/wilhelm", stable_fact_id=f"{STABLE_WILHELM}/birth_year"),
            _record(
                "old/anna",
                stable_fact_id=f"{STABLE_ANNA}/birth_year",
                person_id="p2",
            ),
        ],
    )
    code = main(
        ["--sidecar", str(sidecar), "--index", str(_index(tmp_path)), "--apply"]
    )
    assert code == EXIT_OK
    appended = [
        json.loads(line)["fact_id"]
        for line in sidecar.read_text(encoding="utf-8").splitlines()[2:]
    ]
    assert appended == ["p1/birth_year", "p2/birth_year"]


def test_duplicate_sources_for_one_target_keep_the_newest(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "old/a",
                recorded_at="2026-01-01T00:00:00+00:00",
                stable_fact_id=f"{STABLE_WILHELM}/birth_year",
            ),
            _record(
                "old/b",
                verdict="incorrect",
                recorded_at="2026-06-01T00:00:00+00:00",
                stable_fact_id=f"{STABLE_WILHELM}/birth_year",
            ),
        ],
    )
    plan = plan_reanchor(sidecar, _index(tmp_path))
    assert plan.counts["reanchored"] == 1
    assert plan.counts["superseded"] == 1
    assert plan.entries[0]["source_fact_id"] == "old/b"
    assert plan.entries[0]["verdict"] == "incorrect"


def test_apply_backup_failure_aborts_before_append(
    tmp_path: Path, capsys
) -> None:
    """Ordering guarantee: a failed backup write leaves the sidecar untouched."""
    sidecar = _write_sidecar(
        tmp_path,
        [_record("old/p1", stable_fact_id=f"{STABLE_WILHELM}/birth_year")],
    )
    before = sidecar.read_bytes()
    unwritable_backup = tmp_path / "no_such_dir" / "backup.jsonl"

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(migration, "_backup_path_for", lambda _path: unwritable_backup)
        code = main(
            ["--sidecar", str(sidecar), "--index", str(_index(tmp_path)), "--apply"]
        )

    assert code == EXIT_INPUT_ERROR
    assert sidecar.read_bytes() == before
    assert not unwritable_backup.exists()
    assert "error:" in capsys.readouterr().err


def test_cli_corrupt_index_exits_2_without_writing(
    tmp_path: Path, capsys
) -> None:
    sidecar = _write_sidecar(
        tmp_path,
        [_record("old/p1", stable_fact_id=f"{STABLE_WILHELM}/birth_year")],
    )
    bad_index = tmp_path / "bad_review.json"
    bad_index.write_text("{not json", encoding="utf-8")
    before = sidecar.read_bytes()

    code = main(["--sidecar", str(sidecar), "--index", str(bad_index), "--apply"])

    assert code == EXIT_INPUT_ERROR
    assert sidecar.read_bytes() == before
    assert _backups(tmp_path) == []
    assert "error:" in capsys.readouterr().err
