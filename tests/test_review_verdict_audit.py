"""Offline battery for ``scripts/audit_review_verdicts.py`` (M050/S01/T01).

The audit is a read-only classifier for a review export plus its verdict
sidecar.  These tests build a minimal synthetic ``schema_version 1`` index
and sidecar in a tmp dir and pin the resolution order and classification
contract:

- ``stable_fact_id`` wins over a stale/recycled ``fact_id``;
- the legacy ``stable_key`` is the fallback when no stable id is stored;
- an ambiguous stable identity is reported and never guessed;
- a record that matches nothing is ``unmatched_old_fact``;
- a warning-kind label maps to ``warning``;
- current person/relationship/marriage labels map to their kind;
- last-line-wins is the store's rule;
- neither input is ever written;
- the default report is name-free (INV-05).

Every name is from the committed synthetic pool (Gruneberg/Brauer/
Wilhelm/Anna/Heinrich), never a real row (INV-05).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scripts import audit_review_verdicts as audit


# ---------------------------------------------------------------------------
# Synthetic index (schema_version 1, D151 stable ids)
# ---------------------------------------------------------------------------

_BASE_INDEX_NAME = "GruneWoltdamm_Wilhelm_review.json"


def _person(pid: str, given: str, surname: str, facts: list[dict], warnings=None) -> dict:
    return {
        "id": pid,
        "stable_id": f"stable-{pid}",
        "primary_given": given,
        "primary_surname": surname,
        "given_names": [given],
        "surnames": [surname],
        "notes": [],
        "warnings": warnings or [],
        "sources": [],
        "facts": facts,
    }


def _fact(pid: str, field: str, value: str, *, stable: bool = True) -> dict:
    entry = {"fact_id": f"{pid}/{field}", "field": field, "value": value}
    if stable:
        entry["stable_fact_id"] = f"stable-{pid}/{field}"
    return entry


def _warning(pid: str, digest: str, text: str, *, stable: bool = True) -> dict:
    entry = {"fact_id": f"warn/{pid}/{digest}", "text": text}
    if stable:
        entry["stable_fact_id"] = f"warn/stable-{pid}/{digest}"
    return entry


def build_index(*, stable: bool = True, duplicate_wilhelm: bool = False) -> dict:
    """Minimal accepted index: two people, one child, one parent edge, one
    marriage, one warning.  ``stable=False`` writes a legacy index with no
    ``stable_fact_id`` at all; ``duplicate_wilhelm=True`` adds a second
    person with the identical name+birth fact so a stable key is ambiguous.
    """
    people = [
        _person(
            "p1",
            "Wilhelm",
            "Gruneberg",
            [
                _fact("p1", "birth_year", "1895", stable=stable),
                _fact("p1", "birth_place", "Waldheim", stable=stable),
            ],
            warnings=[
                _warning("p1", "aaa111", "withheld edge: no source", stable=stable)
            ],
        ),
        _person(
            "p2",
            "Anna",
            "Brauer",
            [_fact("p2", "birth_year", "1901", stable=stable)],
        ),
        _person(
            "p3",
            "Heinrich",
            "Gruneberg",
            [_fact("p3", "birth_year", "1923", stable=stable)],
        ),
    ]
    if duplicate_wilhelm:
        people.append(
            _person(
                "p4",
                "Wilhelm",
                "Gruneberg",
                [_fact("p4", "birth_year", "1895", stable=stable)],
            )
        )
    relationship = {
        "fact_id": "rel/parent-child/p1/p3/abc123abc123",
        "type": "parent-child",
        "person_a": "p1",
        "person_a_name": "Wilhelm Gruneberg",
        "person_b": "p3",
        "person_b_name": "Heinrich Gruneberg",
        "confidence": "high",
        "evidence": {},
    }
    if stable:
        relationship["stable_fact_id"] = (
            "rel/parent-child/stable-p1/stable-p3/abc123abc123"
        )
    marriage_fact = {
        "fact_id": "marriage/p1/p2/marriage_year",
        "field": "marriage_year",
        "value": "1922",
    }
    if stable:
        marriage_fact["stable_fact_id"] = "marriage/stable-p1/stable-p2/marriage_year"
    return {
        "schema_version": 1,
        "documents_dir": "documents",
        "subject": {"primary_given": "Wilhelm", "primary_surname": "Gruneberg"},
        "people": people,
        "relationships": [relationship],
        "marriages": [
            {
                "person_a": "p1",
                "person_a_name": "Wilhelm Gruneberg",
                "person_b": "p2",
                "person_b_name": "Anna Brauer",
                "facts": [marriage_fact],
            }
        ],
        "documents": [],
    }


def _write_index(
    tmp_path: Path, index: dict, index_name: str = _BASE_INDEX_NAME
) -> Path:
    path = tmp_path / index_name
    path.write_text(json.dumps(index), encoding="utf-8")
    return path


def _sidecar_name(review_name: str = _BASE_INDEX_NAME) -> str:
    return review_name[: -len("_review.json")] + "_review_verdicts.jsonl"


def _write_sidecar(
    tmp_path: Path, records: list[dict], sidecar_name: str | None = None
) -> Path:
    path = tmp_path / (sidecar_name or _sidecar_name())
    path.write_text(
        "".join(json.dumps(record) + "\n" for record in records), encoding="utf-8"
    )
    return path


def _record(fact_id: str, **extra) -> dict:
    record = {
        "schema_version": 2,
        "fact_id": fact_id,
        "verdict": "incorrect",
        "comment": "",
        "person_id": "p1",
        "fact_kind": "person",
        "recorded_at": "2026-01-01T00:00:00+00:00",
    }
    record.update(extra)
    return record


def _audit(
    tmp_path: Path,
    records: list[dict],
    *,
    index: dict | None = None,
    index_name: str = _BASE_INDEX_NAME,
) -> dict:
    review = _write_index(tmp_path, index or build_index(), index_name)
    sidecar = _write_sidecar(tmp_path, records, _sidecar_name(index_name))
    return audit.build_report(review, sidecar)


def _row(report: dict, old_fact_id: str) -> dict:
    matches = [row for row in report["records"] if row["old_fact_id"] == old_fact_id]
    assert len(matches) == 1, f"expected one row for {old_fact_id}, got {len(matches)}"
    return matches[0]


# ---------------------------------------------------------------------------
# Resolution order
# ---------------------------------------------------------------------------


def test_stable_fact_id_wins_over_a_still_current_fact_id(tmp_path: Path) -> None:
    """The identity decides the fact, not the recyclable id: a current
    ``fact_id`` whose stored stable id names a different current fact is
    re-anchored, never judged against the id's new content."""
    report = _audit(
        tmp_path,
        [
            _record(
                "p1/birth_year",  # still current, but not the labelled content
                stable_fact_id="stable-p2/birth_year",
            )
        ],
    )
    row = _row(report, "p1/birth_year")
    assert row["matched_by"] == "stable_fact_id"
    assert row["current_fact_id"] == "p2/birth_year"
    assert row["current_fact_kind"] == "person"
    assert row["anchor"] == "reanchored_fact"
    assert row["class"] == "reanchored_fact"


def test_stable_fact_id_reanchors_a_gone_fact_id(tmp_path: Path) -> None:
    report = _audit(
        tmp_path,
        [_record("p9/birth_year", stable_fact_id="stable-p2/birth_year")],
    )
    row = _row(report, "p9/birth_year")
    assert row["matched_by"] == "stable_fact_id"
    assert row["current_fact_id"] == "p2/birth_year"
    assert row["anchor"] == "reanchored_fact"


def test_stable_key_is_the_fallback_for_a_legacy_record(tmp_path: Path) -> None:
    """A pre-D151 record carries only ``stable_key``; it still re-anchors."""
    report = _audit(
        tmp_path,
        [
            _record(
                "p9/birth_year",
                stable_key="anna brauer|birth_year|1901",
            )
        ],
        index=build_index(stable=False),
    )
    row = _row(report, "p9/birth_year")
    assert row["matched_by"] == "stable_key"
    assert row["current_fact_id"] == "p2/birth_year"
    assert row["anchor"] == "reanchored_fact"
    assert row["stable_key_present"] is True


def test_unknown_stable_fact_id_falls_through_to_stable_key(tmp_path: Path) -> None:
    """A stored id that names nothing current is not fatal: the legacy key
    still resolves the record."""
    report = _audit(
        tmp_path,
        [
            _record(
                "p9/birth_year",
                stable_fact_id="stable-gone/birth_year",
                stable_key="anna brauer|birth_year|1901",
            )
        ],
    )
    row = _row(report, "p9/birth_year")
    assert row["matched_by"] == "stable_key"
    assert row["current_fact_id"] == "p2/birth_year"
    assert row["ambiguous"] == []


def test_ambiguous_stable_key_is_reported_and_not_guessed(tmp_path: Path) -> None:
    """A key shared by two current facts never picks one; the still-current
    ``fact_id`` resolves it and the ambiguity is visible on the row."""
    report = _audit(
        tmp_path,
        [
            _record(
                "p1/birth_year",
                stable_key="wilhelm gruneberg|birth_year|1895",
            )
        ],
        index=build_index(duplicate_wilhelm=True),
    )
    row = _row(report, "p1/birth_year")
    assert row["matched_by"] == "fact_id"
    assert row["current_fact_id"] == "p1/birth_year"
    assert row["anchor"] == "current_fact"
    assert row["ambiguous"] == ["stable_key"]


def test_unmatched_record_is_unmatched_old_fact(tmp_path: Path) -> None:
    report = _audit(tmp_path, [_record("p9/birth_year")])
    row = _row(report, "p9/birth_year")
    assert row["class"] == "unmatched_old_fact"
    assert row["anchor"] == "unmatched_old_fact"
    assert row["matched_by"] is None
    assert row["current_fact_id"] is None
    assert row["current_fact_kind"] is None
    assert row["fact_summary"] == "-"


# ---------------------------------------------------------------------------
# Kind classification
# ---------------------------------------------------------------------------


def test_warning_label_maps_to_warning(tmp_path: Path) -> None:
    report = _audit(tmp_path, [_record("warn/p1/aaa111")])
    row = _row(report, "warn/p1/aaa111")
    assert row["fact_kind"] == "warning"
    assert row["class"] == "warning"
    assert row["anchor"] == "current_fact"
    assert row["fact_summary"] == "warning"


@pytest.mark.parametrize(
    ("fact_id", "kind", "summary"),
    [
        ("p1/birth_year", "person", "person:birth_year"),
        ("rel/parent-child/p1/p3/abc123abc123", "relationship", "relationship:parent-child"),
        ("marriage/p1/p2/marriage_year", "marriage", "marriage:marriage_year"),
    ],
)
def test_current_actionable_fact_maps_to_its_kind(
    tmp_path: Path, fact_id: str, kind: str, summary: str
) -> None:
    report = _audit(tmp_path, [_record(fact_id)])
    row = _row(report, fact_id)
    assert row["anchor"] == "current_fact"
    assert row["fact_kind"] == kind
    assert row["class"] == kind
    assert row["fact_summary"] == summary


def test_reanchored_actionable_fact_is_counted_actionable_by_kind(
    tmp_path: Path,
) -> None:
    """The class label says ``reanchored_fact`` but the kind cross-tab keeps
    the actionable remainder visible for the closeout report."""
    report = _audit(
        tmp_path,
        [_record("p9/birth_year", stable_fact_id="stable-p2/birth_year")],
    )
    assert report["classes"]["reanchored_fact"] == 1
    assert report["fact_kind"]["person"] == 1
    assert report["actionable_by_kind"]["person"] == 1
    assert report["actionable_total"] == 1


# ---------------------------------------------------------------------------
# Store semantics and report shape
# ---------------------------------------------------------------------------


def test_last_line_wins_per_fact_id(tmp_path: Path) -> None:
    """An earlier ``incorrect`` superseded by ``correct`` is not audited, and
    an earlier ``correct`` superseded by ``incorrect`` is."""
    report = _audit(
        tmp_path,
        [
            _record("p1/birth_year", comment="first"),
            _record("p1/birth_year", verdict="correct", comment="second"),
            _record("p2/birth_year", verdict="correct", comment="first"),
            _record("p2/birth_year", comment="second"),
        ],
    )
    assert report["total_incorrect"] == 1
    assert _row(report, "p2/birth_year")["current_fact_id"] == "p2/birth_year"


def test_non_incorrect_verdicts_are_ignored(tmp_path: Path) -> None:
    report = _audit(
        tmp_path,
        [
            _record("p1/birth_year", verdict="correct"),
            _record("p2/birth_year", verdict="cleared"),
            _record("missing/abcdef123456", verdict="missing"),
        ],
    )
    assert report["total_incorrect"] == 0
    assert report["records"] == []
    assert report["input_stats"]["live_records"] == 3


def test_missing_sidecar_is_an_empty_audit(tmp_path: Path) -> None:
    review = _write_index(tmp_path, build_index())
    missing = tmp_path / "absent_review_verdicts.jsonl"
    report = audit.build_report(review, missing)
    assert report["total_incorrect"] == 0
    assert report["records"] == []
    assert all(value == 0 for value in report["classes"].values())


def test_malformed_and_fact_id_less_lines_are_counted_not_echoed(
    tmp_path: Path, capsys
) -> None:
    """A malformed line and a fact_id-less record are skipped and counted;
    their content never reaches stdout (a comment may carry a real name)."""
    review = _write_index(tmp_path, build_index())
    sidecar = tmp_path / _sidecar_name()
    sidecar.write_text(
        "{not json SENTINEL_MALFORMED_CANARY\n"
        + json.dumps(
            {"verdict": "incorrect", "comment": "SENTINEL_COMMENT_CANARY"}
        )
        + "\n"
        + json.dumps(_record("p1/birth_year"))
        + "\n",
        encoding="utf-8",
    )
    report = audit.build_report(review, sidecar)
    assert report["total_incorrect"] == 1
    assert report["input_stats"]["malformed_sidecar_lines"] == 2
    captured = capsys.readouterr()
    assert "SENTINEL_MALFORMED_CANARY" not in captured.out + captured.err
    assert "SENTINEL_COMMENT_CANARY" not in captured.out + captured.err


def test_default_sidecar_is_the_review_sibling(tmp_path: Path) -> None:
    review = _write_index(tmp_path, build_index())
    _write_sidecar(tmp_path, [_record("p1/birth_year")])
    report = audit.build_report(review)  # no explicit --verdicts
    assert report["total_incorrect"] == 1


def test_json_report_classes_sum_to_the_total(tmp_path: Path) -> None:
    report = _audit(
        tmp_path,
        [
            _record("p1/birth_year"),
            _record("p9/birth_year"),
            _record("warn/p1/aaa111"),
            _record("p8/birth_year", stable_fact_id="stable-p2/birth_year"),
        ],
    )
    assert sum(report["classes"].values()) == report["total_incorrect"] == 4
    assert sum(report["anchor"].values()) == report["total_incorrect"]
    assert sum(report["fact_kind"].values()) == report["total_incorrect"]
    assert report["name_free"] is True


# ---------------------------------------------------------------------------
# Read-only guarantee
# ---------------------------------------------------------------------------


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_audit_never_writes_to_either_input(tmp_path: Path, capsys) -> None:
    review = _write_index(tmp_path, build_index())
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record("p1/birth_year", comment="Wilhelm Gruneberg family note"),
            _record("p9/birth_year"),
            _record("warn/p1/aaa111"),
        ],
    )
    before = (_digest(review), _digest(sidecar))
    before_stat = (review.stat().st_size, sidecar.stat().st_size)
    before_mtime = (review.stat().st_mtime_ns, sidecar.stat().st_mtime_ns)

    report = audit.build_report(review, sidecar)
    assert report["total_incorrect"] == 3
    assert audit.main(
        ["--review", str(review), "--verdicts", str(sidecar), "--json"]
    ) == 0
    capsys.readouterr()

    assert (_digest(review), _digest(sidecar)) == before
    assert (review.stat().st_size, sidecar.stat().st_size) == before_stat
    assert (review.stat().st_mtime_ns, sidecar.stat().st_mtime_ns) == before_mtime


def test_missing_review_exits_input_error(tmp_path: Path, capsys) -> None:
    code = audit.main(["--review", str(tmp_path / "nope_review.json")])
    assert code == audit.EXIT_INPUT_ERROR
    assert "cannot read review inputs" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# INV-05: name-free by default, comments opt-in
# ---------------------------------------------------------------------------


def test_default_report_is_name_free_and_comments_are_opt_in(
    tmp_path: Path, capsys
) -> None:
    review = _write_index(tmp_path, build_index())
    sidecar = _write_sidecar(
        tmp_path,
        [
            _record(
                "p1/birth_year",
                comment="Wilhelm Gruneberg should be Heinrich Brauer",
            )
        ],
    )

    assert audit.main(["--review", str(review), "--verdicts", str(sidecar)]) == 0
    text = capsys.readouterr().out
    assert "Wilhelm" not in text
    assert "Gruneberg" not in text
    assert "Heinrich" not in text
    assert "Brauer" not in text
    assert "yes(" in text  # comment presence, not content

    assert audit.main(
        ["--review", str(review), "--verdicts", str(sidecar), "--json"]
    ) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["name_free"] is True
    assert "comment" not in payload["records"][0]
    assert "Wilhelm" not in json.dumps(payload)

    assert audit.main(
        [
            "--review",
            str(review),
            "--verdicts",
            str(sidecar),
            "--include-comments",
        ]
    ) == 0
    raw = capsys.readouterr().out
    assert "Wilhelm Gruneberg should be Heinrich Brauer" in raw
    assert "not name-free" in raw


def test_json_row_keys_are_stable(tmp_path: Path, capsys) -> None:
    review = _write_index(tmp_path, build_index())
    sidecar = _write_sidecar(tmp_path, [_record("p9/birth_year")])
    assert audit.main(
        ["--review", str(review), "--verdicts", str(sidecar), "--json"]
    ) == 0
    row = json.loads(capsys.readouterr().out)["records"][0]
    assert set(row) == {
        "old_fact_id",
        "class",
        "anchor",
        "fact_kind",
        "stable_fact_id_present",
        "stable_key_present",
        "matched_by",
        "ambiguous",
        "current_fact_id",
        "current_fact_kind",
        "fact_summary",
        "comment_present",
        "comment_length",
    }
