"""Tests for odessa_tool/review_verdicts.py.

All names are synthetic (INV-05): the Gruneberg/Brauer/Steinmark pool from
tests/test_review_explorer_e2e.py is reused; no real surnames are introduced.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from odessa_tool.review_verdicts import (
    ALLOWED_VERDICTS,
    VERDICT_SCHEMA_VERSION,
    VerdictStore,
    store_path_for_index,
)

# ---------------------------------------------------------------------------
# Synthetic identifiers (INV-05)
# ---------------------------------------------------------------------------

_PERSON_ID = "p-gruneWoltdamm-wilhelm-1895"
_FACT_KIND = "birth_date"
_FACT_ID = "fact-001"


# ---------------------------------------------------------------------------
# store_path_for_index
# ---------------------------------------------------------------------------


def test_store_path_standard(tmp_path: Path) -> None:
    index = tmp_path / "GruneWoltdamm_Wilhelm_review.json"
    result = store_path_for_index(index)
    assert result == tmp_path / "GruneWoltdamm_Wilhelm_review_verdicts.jsonl"
    assert result.parent == index.parent


def test_store_path_fallback(tmp_path: Path) -> None:
    index = tmp_path / "brauer_anna_export.json"
    result = store_path_for_index(index)
    assert result == tmp_path / "brauer_anna_export_verdicts.jsonl"
    assert result.parent == index.parent


def test_store_path_stays_in_parent(tmp_path: Path) -> None:
    index = tmp_path / "Steinmark_review.json"
    result = store_path_for_index(index)
    assert result.parent == tmp_path


# ---------------------------------------------------------------------------
# VerdictStore.for_index constructor
# ---------------------------------------------------------------------------


def test_for_index_derives_path(tmp_path: Path) -> None:
    index = tmp_path / "GruneWoltdamm_Wilhelm_review.json"
    store = VerdictStore.for_index(index)
    assert store.path == tmp_path / "GruneWoltdamm_Wilhelm_review_verdicts.jsonl"


# ---------------------------------------------------------------------------
# load — missing file is empty store
# ---------------------------------------------------------------------------


def test_load_missing_file_is_empty(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "nonexistent_verdicts.jsonl")
    assert store.load() == {}


# ---------------------------------------------------------------------------
# record + load round trip
# ---------------------------------------------------------------------------


def test_record_and_load_roundtrip(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record(
        fact_id=_FACT_ID,
        verdict="correct",
        comment="looks right",
        person_id=_PERSON_ID,
        fact_kind=_FACT_KIND,
    )
    loaded = store.load()
    assert loaded[_FACT_ID] == entry
    assert entry["schema_version"] == VERDICT_SCHEMA_VERSION
    assert entry["verdict"] == "correct"
    assert entry["comment"] == "looks right"


def test_record_stores_all_fields(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record(
        fact_id="fact-brauer",
        verdict="incorrect",
        comment="wrong year",
        person_id="p-brauer-anna-1901",
        fact_kind="birth_year",
    )
    assert "recorded_at" in entry
    assert entry["person_id"] == "p-brauer-anna-1901"
    assert entry["fact_kind"] == "birth_year"


# ---------------------------------------------------------------------------
# last-line-wins on re-verdict of the same fact_id
# ---------------------------------------------------------------------------


def test_last_line_wins(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    store.record(
        fact_id=_FACT_ID, verdict="correct", comment="first",
        person_id=_PERSON_ID, fact_kind=_FACT_KIND,
    )
    store.record(
        fact_id=_FACT_ID, verdict="incorrect", comment="second",
        person_id=_PERSON_ID, fact_kind=_FACT_KIND,
    )
    loaded = store.load()
    assert loaded[_FACT_ID]["verdict"] == "incorrect"
    assert loaded[_FACT_ID]["comment"] == "second"
    # Both lines are still physically present
    lines = (tmp_path / "v.jsonl").read_text().splitlines()
    assert len(lines) == 2


# ---------------------------------------------------------------------------
# clear tombstone
# ---------------------------------------------------------------------------


def test_clear_tombstone_removed_from_resolved(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    store.record(
        fact_id=_FACT_ID, verdict="correct", comment="",
        person_id=_PERSON_ID, fact_kind=_FACT_KIND,
    )
    store.clear(fact_id=_FACT_ID, person_id=_PERSON_ID, fact_kind=_FACT_KIND)

    assert _FACT_ID not in store.resolved()


def test_clear_tombstone_line_stays_in_file(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    store.record(
        fact_id=_FACT_ID, verdict="correct", comment="",
        person_id=_PERSON_ID, fact_kind=_FACT_KIND,
    )
    store.clear(fact_id=_FACT_ID, person_id=_PERSON_ID, fact_kind=_FACT_KIND)

    lines = (tmp_path / "v.jsonl").read_text().splitlines()
    assert len(lines) == 2
    last = json.loads(lines[-1])
    assert last["verdict"] == "cleared"


# ---------------------------------------------------------------------------
# Malformed line skipped, good lines still load, warning does not contain comment
# ---------------------------------------------------------------------------


def test_malformed_line_skipped_with_warning(tmp_path: Path, capsys) -> None:
    store_path = tmp_path / "v.jsonl"
    good = json.dumps({
        "schema_version": 1, "fact_id": "fact-002", "verdict": "correct",
        "comment": "valid", "person_id": _PERSON_ID, "fact_kind": _FACT_KIND,
        "recorded_at": "2026-01-01T00:00:00+00:00",
    })
    store_path.write_text("NOT VALID JSON\n" + good + "\n", encoding="utf-8")

    store = VerdictStore(store_path)
    loaded = store.load()

    captured = capsys.readouterr()
    assert "malformed" in captured.err.lower() or "skipping" in captured.err.lower()
    assert "fact-002" in loaded
    assert loaded["fact-002"]["verdict"] == "correct"


def test_warning_does_not_echo_comment(tmp_path: Path, capsys) -> None:
    store_path = tmp_path / "v.jsonl"
    # Insert a malformed line; "SUPER_SECRET_COMMENT" must not appear in stderr
    store_path.write_text('{"bad": true, "comment": "SUPER_SECRET_COMMENT"}\n', encoding="utf-8")

    store = VerdictStore(store_path)
    store.load()

    captured = capsys.readouterr()
    assert "SUPER_SECRET_COMMENT" not in captured.err


# ---------------------------------------------------------------------------
# Invalid verdict raises ValueError
# ---------------------------------------------------------------------------


def test_invalid_verdict_raises(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    with pytest.raises(ValueError, match="Invalid verdict"):
        store.record(
            fact_id=_FACT_ID, verdict="maybe",
            comment="", person_id=_PERSON_ID, fact_kind=_FACT_KIND,
        )


def test_empty_fact_id_raises(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    with pytest.raises(ValueError, match="fact_id"):
        store.record(
            fact_id="", verdict="correct",
            comment="", person_id=_PERSON_ID, fact_kind=_FACT_KIND,
        )


# ---------------------------------------------------------------------------
# Newline in comment → exactly one physical line
# ---------------------------------------------------------------------------


def test_comment_with_newline_is_one_line(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    store.record(
        fact_id=_FACT_ID,
        verdict="incorrect",
        comment="line one\nline two",
        person_id=_PERSON_ID,
        fact_kind=_FACT_KIND,
    )
    raw = (tmp_path / "v.jsonl").read_text(encoding="utf-8")
    lines = raw.splitlines()
    assert len(lines) == 1
    # The comment survives round-trip
    obj = json.loads(lines[0])
    assert "line one\nline two" == obj["comment"]


# ---------------------------------------------------------------------------
# Unicode comments round-trip
# ---------------------------------------------------------------------------


def test_unicode_comment_roundtrip(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    comment = "Überprüft ✓ — Köln, 1923"
    store.record(
        fact_id=_FACT_ID, verdict="correct", comment=comment,
        person_id=_PERSON_ID, fact_kind=_FACT_KIND,
    )
    loaded = store.load()
    assert loaded[_FACT_ID]["comment"] == comment


# ---------------------------------------------------------------------------
# Allowed verdicts constant coverage
# ---------------------------------------------------------------------------


def test_allowed_verdicts_contains_required_values() -> None:
    assert "correct" in ALLOWED_VERDICTS
    assert "incorrect" in ALLOWED_VERDICTS
    assert "cleared" in ALLOWED_VERDICTS
