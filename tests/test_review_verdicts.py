"""Tests for odessa_tool/review_verdicts.py.

All names are synthetic (INV-05): the Gruneberg/Brauer/Steinmark pool from
tests/test_review_explorer_e2e.py is reused; no real surnames are introduced.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from odessa_tool.review_verdicts import (
    ALLOWED_VERDICTS,
    JUDGED_VERDICTS,
    RECALL_FACT_FIELDS,
    RECALL_RELATIONS,
    VERDICT_MISSING,
    VERDICT_SCHEMA_VERSION,
    VerdictStore,
    pair_display_name,
    person_display_name,
    stable_fact_key,
    stable_key_for_fact,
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
    assert "unsure" in ALLOWED_VERDICTS


def test_allowed_verdicts_is_exactly_the_four_states() -> None:
    """M066/D204: corrected, incorrect, unsure and the cleared tombstone --
    nothing else may be written through the generic record() path."""
    assert ALLOWED_VERDICTS == frozenset(
        {"correct", "incorrect", "unsure", "cleared"}
    )


# ---------------------------------------------------------------------------
# "unsure" -- a live record that is not a polarity verdict (M066/S01)
# ---------------------------------------------------------------------------


def test_judged_verdicts_are_only_the_polarities() -> None:
    assert JUDGED_VERDICTS == frozenset({"correct", "incorrect"})
    assert "unsure" not in JUDGED_VERDICTS
    assert "cleared" not in JUDGED_VERDICTS


def test_unsure_roundtrips_through_record_and_load(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record(
        fact_id=_FACT_ID,
        verdict="unsure",
        comment="needs the 1902 sheet",
        person_id=_PERSON_ID,
        fact_kind=_FACT_KIND,
    )
    assert entry["verdict"] == "unsure"
    loaded = store.load()
    assert loaded[_FACT_ID] == entry
    assert loaded[_FACT_ID]["verdict"] == "unsure"
    assert loaded[_FACT_ID]["comment"] == "needs the 1902 sheet"


def test_unsure_is_excluded_from_resolved(tmp_path: Path) -> None:
    """resolved() is the judged set: an unsure verdict is live but never
    correct/incorrect, so it must not appear there (and cannot move any
    existing judged count)."""
    store = VerdictStore(tmp_path / "v.jsonl")
    store.record(
        fact_id=_FACT_ID, verdict="unsure", comment="blocked on a second source",
        person_id=_PERSON_ID, fact_kind=_FACT_KIND,
    )
    assert _FACT_ID not in store.resolved()
    assert store.resolved() == {}
    # ... but the live record is not lost: load() answers it.
    assert store.load()[_FACT_ID]["verdict"] == "unsure"


def test_unsure_leaves_a_judged_count_unchanged(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    store.record(
        fact_id="fact-judged", verdict="correct", comment="",
        person_id=_PERSON_ID, fact_kind=_FACT_KIND,
    )
    before = set(store.resolved())
    store.record(
        fact_id="fact-unsure", verdict="unsure", comment="",
        person_id=_PERSON_ID, fact_kind=_FACT_KIND,
    )
    assert set(store.resolved()) == before
    assert set(store.load()) == {"fact-judged", "fact-unsure"}


def test_last_line_wins_across_all_four_values(tmp_path: Path) -> None:
    """load() keeps last-line-wins over correct, unsure, incorrect and
    cleared; only the judged values reach resolved().  Every raw line
    stays on disk (append-only)."""
    store = VerdictStore(tmp_path / "v.jsonl")
    sequence = ["correct", "unsure", "incorrect", "cleared"]
    for verdict in sequence:
        if verdict == "cleared":
            store.clear(
                fact_id=_FACT_ID, person_id=_PERSON_ID, fact_kind=_FACT_KIND
            )
        else:
            store.record(
                fact_id=_FACT_ID, verdict=verdict, comment=verdict,
                person_id=_PERSON_ID, fact_kind=_FACT_KIND,
            )
        assert store.load()[_FACT_ID]["verdict"] == verdict
        if verdict in JUDGED_VERDICTS:
            assert store.resolved()[_FACT_ID]["verdict"] == verdict
        else:
            assert _FACT_ID not in store.resolved()

    lines = (tmp_path / "v.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(sequence)
    assert [json.loads(line)["verdict"] for line in lines] == sequence


def test_clear_undoes_an_unsure_verdict(tmp_path: Path) -> None:
    """cleared keeps its tombstone meaning for unsure too: the fact leaves
    every live view and returns to open, with the tombstone on disk."""
    store = VerdictStore(tmp_path / "v.jsonl")
    store.record(
        fact_id=_FACT_ID, verdict="unsure", comment="second source needed",
        person_id=_PERSON_ID, fact_kind=_FACT_KIND,
    )
    tombstone = store.clear(
        fact_id=_FACT_ID, person_id=_PERSON_ID, fact_kind=_FACT_KIND
    )
    assert tombstone["verdict"] == "cleared"
    assert store.resolved() == {}
    assert store.load()[_FACT_ID]["verdict"] == "cleared"
    lines = (tmp_path / "v.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[-1])["verdict"] == "cleared"


def test_unsure_still_carries_cross_cycle_identity(tmp_path: Path) -> None:
    """The additive identity fields work for unsure exactly as for a
    polarity verdict, so a later cycle can re-match it."""
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record(
        fact_id=_FACT_ID,
        verdict="unsure",
        comment="",
        person_id=_PERSON_ID,
        fact_kind=_FACT_KIND,
        stable_key="wilhelm gruneberg|birth_year|1895",
        stable_fact_id="b" * 40 + "/birth_year",
    )
    assert entry["stable_key"] == "wilhelm gruneberg|birth_year|1895"
    assert entry["stable_fact_id"] == "b" * 40 + "/birth_year"
    tombstone = store.clear(
        fact_id=_FACT_ID, person_id=_PERSON_ID, fact_kind=_FACT_KIND
    )
    assert tombstone["stable_fact_id"] == "b" * 40 + "/birth_year"


def test_unsure_lookalike_values_are_refused(tmp_path: Path) -> None:
    """Only the exact vocabulary is accepted: a near-miss never silently
    becomes unsure, and a refused record appends nothing."""
    store = VerdictStore(tmp_path / "v.jsonl")
    for bad in ("UnSure", "unsure ", "maybe", "open", "missing"):
        with pytest.raises(ValueError, match="Invalid verdict"):
            store.record(
                fact_id=_FACT_ID, verdict=bad, comment="",
                person_id=_PERSON_ID, fact_kind=_FACT_KIND,
            )
    assert store.load() == {}
    assert not (tmp_path / "v.jsonl").exists()


def test_unsure_is_silent_but_hand_edited_drift_is_loud(
    tmp_path: Path, capsys
) -> None:
    """An unsure record drops out of the judged view silently (that is the
    documented state); a value outside the vocabulary can only be store
    drift, so resolved() still reports it on stderr instead of swallowing
    it -- naming the fact id, never the comment (INV-05)."""
    store = VerdictStore(tmp_path / "v.jsonl")
    store.record(
        fact_id="fact-unsure", verdict="unsure", comment="needs a second source",
        person_id=_PERSON_ID, fact_kind=_FACT_KIND,
    )
    assert store.resolved() == {}
    assert capsys.readouterr().err == ""

    with open(store.path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "schema_version": 2, "fact_id": "fact-drift", "verdict": "maybe",
            "comment": "SECRET_DRIFT_COMMENT", "person_id": _PERSON_ID,
            "fact_kind": _FACT_KIND, "recorded_at": "2026-01-01T00:00:00+00:00",
        }) + "\n")

    assert store.resolved() == {}
    err = capsys.readouterr().err
    assert "unsupported verdict value" in err
    assert "fact-drift" in err
    assert "SECRET_DRIFT_COMMENT" not in err


# ---------------------------------------------------------------------------
# Recall reports — module constants
# ---------------------------------------------------------------------------


def test_recall_relations_vocabulary() -> None:
    assert RECALL_RELATIONS == frozenset({"parent", "child", "sibling", "spouse"})


def test_recall_fact_fields_mirror_review_export_vital_fields() -> None:
    """The store restates review_export._VITAL_FIELDS (the store module
    stays stdlib-only and imports no odessa_tool module); a pin here
    keeps the two from drifting apart."""
    from odessa_tool import review_export

    assert RECALL_FACT_FIELDS == review_export._VITAL_FIELDS


def test_missing_verdict_is_not_a_polarity_verdict(tmp_path: Path) -> None:
    """``"missing"`` is written only by the record_recall_* methods: the
    generic record() path — and therefore the explorer's POST
    /api/verdicts route, which passes the body's verdict straight
    through — can never fabricate a recall record."""
    assert VERDICT_MISSING not in ALLOWED_VERDICTS
    store = VerdictStore(tmp_path / "v.jsonl")
    with pytest.raises(ValueError, match="Invalid verdict"):
        store.record(
            fact_id=_FACT_ID, verdict=VERDICT_MISSING,
            comment="", person_id=_PERSON_ID, fact_kind=_FACT_KIND,
        )
    assert store.load() == {}  # nothing was appended


def test_schema_version_bumped_for_the_record_kind() -> None:
    assert VERDICT_SCHEMA_VERSION == 2


# ---------------------------------------------------------------------------
# Recall reports — person kind
# ---------------------------------------------------------------------------


def test_recall_person_record_shape_with_anchor(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record_recall_person(
        given="Heinrich", surname="Gruneberg",
        relation="sibling", anchor_person_id=_PERSON_ID,
        comment="the 1898 sheet names an unnamed brother",
    )
    assert entry["schema_version"] == 2
    assert entry["verdict"] == "missing"
    assert entry["recall_kind"] == "person"
    assert entry["given"] == "Heinrich"
    assert entry["surname"] == "Gruneberg"
    assert entry["relation"] == "sibling"
    assert entry["anchor_person_id"] == _PERSON_ID
    assert entry["person_id"] == _PERSON_ID  # anchored recalls carry the anchor id
    assert entry["fact_kind"] == "recall_person"
    assert entry["comment"] == "the 1898 sheet names an unnamed brother"
    assert "recorded_at" in entry
    assert set(store.load()) == {entry["fact_id"]}
    assert entry["fact_id"].startswith("missing/")


def test_recall_person_record_shape_without_anchor(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record_recall_person(
        given="Heinrich", surname="Gruneberg", comment="surname-only lead"
    )
    assert entry["relation"] is None
    assert entry["anchor_person_id"] is None
    assert entry["person_id"] == ""  # no anchor: the common person_id is empty
    assert entry["fact_kind"] == "recall_person"


def test_recall_person_id_matches_the_literal_digest(tmp_path: Path) -> None:
    """Pin the digest contract independently of the store: sha1 over the
    kind-tagged NUL-joined payload, first 12 hex chars, comment excluded."""
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record_recall_person(
        given="Heinrich", surname="Gruneberg",
        relation="sibling", anchor_person_id=_PERSON_ID,
        comment="comment must not matter for the id",
    )
    payload = "person\x00Heinrich\x00Gruneberg\x00sibling\x00" + _PERSON_ID
    expected = "missing/" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]
    assert entry["fact_id"] == expected


def test_recall_person_id_deterministic_across_stores(tmp_path: Path) -> None:
    a = VerdictStore(tmp_path / "a.jsonl").record_recall_person(
        given="Heinrich", surname="Gruneberg", comment="one"
    )
    b = VerdictStore(tmp_path / "b.jsonl").record_recall_person(
        given="Heinrich", surname="Gruneberg", comment="two"
    )
    assert a["fact_id"] == b["fact_id"]


def test_recall_person_refile_with_new_comment_updates_same_id(tmp_path: Path) -> None:
    """The comment is excluded from the digest: re-filing the same gap
    with a new comment lands on the same id and last-line-wins, while
    both physical lines stay on disk (append-only)."""
    store = VerdictStore(tmp_path / "v.jsonl")
    first = store.record_recall_person(
        given="Heinrich", surname="Gruneberg",
        relation="sibling", anchor_person_id=_PERSON_ID, comment="first filing",
    )
    second = store.record_recall_person(
        given="Heinrich", surname="Gruneberg",
        relation="sibling", anchor_person_id=_PERSON_ID,
        comment="second filing with more detail",
    )
    assert first["fact_id"] == second["fact_id"]
    loaded = store.load()
    assert len(loaded) == 1
    assert loaded[first["fact_id"]]["comment"] == "second filing with more detail"
    lines = (tmp_path / "v.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2


def test_recall_person_distinct_gaps_get_distinct_ids(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    a = store.record_recall_person(given="Heinrich", surname="Gruneberg")
    b = store.record_recall_person(given="Anna", surname="Brauer")
    c = store.record_recall_person(
        given="Heinrich", surname="Gruneberg",
        relation="parent", anchor_person_id=_PERSON_ID,
    )
    assert a["fact_id"] != b["fact_id"]
    assert a["fact_id"] != c["fact_id"]  # relation + anchor join the digest


def test_recall_person_comment_with_newline_is_one_line(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    comment = "see the 1902 family sheet\nsecond line\nthird line"
    store.record_recall_person(given="Heinrich", surname="Gruneberg", comment=comment)
    raw = (tmp_path / "v.jsonl").read_text(encoding="utf-8")
    lines = raw.splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["comment"] == comment


# ---------------------------------------------------------------------------
# Recall reports — fact kind
# ---------------------------------------------------------------------------


def test_recall_fact_record_shape(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record_recall_fact(
        person_id=_PERSON_ID, field="birth_place",
        value="Steinmark", comment="the 1895 register page states the birthplace",
    )
    assert entry["schema_version"] == 2
    assert entry["verdict"] == "missing"
    assert entry["recall_kind"] == "fact"
    assert entry["person_id"] == _PERSON_ID
    assert entry["field"] == "birth_place"
    assert entry["value"] == "Steinmark"
    assert entry["fact_kind"] == "recall_fact"
    assert entry["comment"] == "the 1895 register page states the birthplace"
    assert "recorded_at" in entry
    assert set(store.load()) == {entry["fact_id"]}
    assert entry["fact_id"].startswith("missing/")


def test_recall_fact_id_matches_the_literal_digest(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record_recall_fact(
        person_id=_PERSON_ID, field="birth_year", value="1895",
        comment="comment must not matter for the id",
    )
    payload = "fact\x00" + _PERSON_ID + "\x00birth_year\x001895"
    expected = "missing/" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]
    assert entry["fact_id"] == expected


def test_recall_fact_refile_with_new_comment_updates_same_id(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    first = store.record_recall_fact(
        person_id=_PERSON_ID, field="birth_year", value="1895", comment="first"
    )
    second = store.record_recall_fact(
        person_id=_PERSON_ID, field="birth_year", value="1895",
        comment="second, corrected wording",
    )
    assert first["fact_id"] == second["fact_id"]
    loaded = store.load()
    assert len(loaded) == 1
    assert loaded[first["fact_id"]]["comment"] == "second, corrected wording"
    lines = (tmp_path / "v.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2


def test_recall_fact_different_values_get_different_ids(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    a = store.record_recall_fact(person_id=_PERSON_ID, field="birth_place", value="Steinmark")
    b = store.record_recall_fact(person_id=_PERSON_ID, field="birth_place", value="Brauerdorf")
    assert a["fact_id"] != b["fact_id"]


# ---------------------------------------------------------------------------
# Recall reports — validation (every ValueError branch, before any append)
# ---------------------------------------------------------------------------


def test_recall_person_both_name_parts_empty_raises(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    with pytest.raises(ValueError, match="name part"):
        store.record_recall_person(given="", surname="", comment="nothing to match")
    assert store.load() == {}  # rejected before any append


def test_recall_person_one_name_part_alone_is_allowed(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record_recall_person(given="", surname="Gruneberg")
    assert entry["given"] == ""
    assert entry["surname"] == "Gruneberg"


def test_recall_person_relation_without_anchor_raises(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    with pytest.raises(ValueError, match="both-or-neither"):
        store.record_recall_person(given="Heinrich", surname="Gruneberg", relation="parent")
    assert store.load() == {}


def test_recall_person_anchor_without_relation_raises(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    with pytest.raises(ValueError, match="both-or-neither"):
        store.record_recall_person(
            given="Heinrich", surname="Gruneberg", anchor_person_id=_PERSON_ID
        )
    assert store.load() == {}


def test_recall_person_relation_outside_vocabulary_raises(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    with pytest.raises(ValueError, match="Invalid relation"):
        store.record_recall_person(
            given="Heinrich", surname="Gruneberg",
            relation="cousin", anchor_person_id=_PERSON_ID,
        )
    assert store.load() == {}


def test_recall_fact_empty_person_id_raises(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    with pytest.raises(ValueError, match="person_id"):
        store.record_recall_fact(person_id="", field="birth_year", value="1895")
    assert store.load() == {}


def test_recall_fact_field_outside_vocabulary_raises(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    with pytest.raises(ValueError, match="Invalid recall field"):
        store.record_recall_fact(person_id=_PERSON_ID, field="occupation", value="farmer")
    assert store.load() == {}


def test_recall_fact_empty_value_raises(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    with pytest.raises(ValueError, match="value"):
        store.record_recall_fact(person_id=_PERSON_ID, field="birth_year", value="")
    assert store.load() == {}


# ---------------------------------------------------------------------------
# Recall reports — reading side: resolved() / recalls() / load() partition
# ---------------------------------------------------------------------------


def test_resolved_and_recalls_partition_the_store(tmp_path: Path) -> None:
    """One verdict + one live recall + one cleared recall: resolved()
    answers the verdict only, recalls() the live recall only, and
    load() answers all three ids."""
    store = VerdictStore(tmp_path / "v.jsonl")
    store.record(
        fact_id=_FACT_ID, verdict="correct", comment="",
        person_id=_PERSON_ID, fact_kind=_FACT_KIND,
    )
    live = store.record_recall_fact(
        person_id=_PERSON_ID, field="birth_year", value="1895", comment=""
    )
    cleared = store.record_recall_fact(
        person_id=_PERSON_ID, field="death_year", value="1960", comment=""
    )
    store.clear(
        fact_id=cleared["fact_id"],
        person_id=cleared["person_id"],
        fact_kind=cleared["fact_kind"],
    )

    assert set(store.resolved()) == {_FACT_ID}
    assert set(store.recalls()) == {live["fact_id"]}
    assert set(store.load()) == {_FACT_ID, live["fact_id"], cleared["fact_id"]}
    # The live recall keeps its shape on the recall side
    assert store.recalls()[live["fact_id"]]["recall_kind"] == "fact"
    assert store.recalls()[live["fact_id"]]["value"] == "1895"


def test_recall_tombstone_via_clear(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    recall = store.record_recall_person(
        given="Heinrich", surname="Gruneberg", comment=""
    )
    store.clear(
        fact_id=recall["fact_id"],
        person_id=recall["person_id"],
        fact_kind=recall["fact_kind"],
    )
    assert recall["fact_id"] not in store.recalls()
    assert recall["fact_id"] not in store.resolved()
    lines = (tmp_path / "v.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2  # the raw lines stay on disk
    assert json.loads(lines[-1])["verdict"] == "cleared"


def test_resolved_excludes_recall_records_even_without_tombstone(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    store.record_recall_person(given="Anna", surname="Brauer")
    store.record(
        fact_id=_FACT_ID, verdict="incorrect", comment="",
        person_id=_PERSON_ID, fact_kind=_FACT_KIND,
    )
    resolved = store.resolved()
    assert set(resolved) == {_FACT_ID}
    assert all(rec["verdict"] != VERDICT_MISSING for rec in resolved.values())


def test_malformed_line_skipped_on_the_recall_side(tmp_path: Path, capsys) -> None:
    """Malformed-line skip behavior is unchanged for the recall readers:
    the warning names the line, never the content (INV-05)."""
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record_recall_fact(
        person_id=_PERSON_ID, field="death_place", value="Brauerdorf",
        comment="SECRET_RECALL_COMMENT",
    )
    path = tmp_path / "v.jsonl"
    path.write_text("NOT VALID JSON\n" + path.read_text(encoding="utf-8"), encoding="utf-8")

    assert set(store.recalls()) == {entry["fact_id"]}
    assert set(store.resolved()) == set()
    captured = capsys.readouterr()
    assert "skipping malformed line" in captured.err
    assert "SECRET_RECALL_COMMENT" not in captured.err


def test_old_schema_version_lines_still_load(tmp_path: Path) -> None:
    """A schema_version-1 verdict line written before the record kind
    existed loads unchanged; load() only requires a fact_id."""
    store_path = tmp_path / "v.jsonl"
    old_line = json.dumps({
        "schema_version": 1, "fact_id": "fact-002", "verdict": "correct",
        "comment": "pre-recall verdict", "person_id": _PERSON_ID,
        "fact_kind": _FACT_KIND, "recorded_at": "2026-01-01T00:00:00+00:00",
    })
    store_path.write_text(old_line + "\n", encoding="utf-8")

    store = VerdictStore(store_path)
    assert set(store.resolved()) == {"fact-002"}
    assert store.recalls() == {}
    assert store.load()["fact-002"]["schema_version"] == 1


# ---------------------------------------------------------------------------
# Cross-cycle stable fact key (S04) — helper + record/clear wiring
# ---------------------------------------------------------------------------


def test_stable_fact_key_normalizes_case_and_whitespace() -> None:
    assert stable_fact_key("Wilhelm", "birth_year", "1895") == "wilhelm|birth_year|1895"
    assert (
        stable_fact_key("  Wilhelm \t GRUNEBERG ", "BIRTH_YEAR", " 1895 ")
        == "wilhelm gruneberg|birth_year|1895"
    )
    # Case + internal whitespace collapse are both normalized
    assert (
        stable_fact_key("wilhelm gruneberg", "birth_year", "1895")
        == stable_fact_key("WILHELM   GRUNEBERG", "BIRTH_YEAR", "1895")
    )


def test_stable_fact_key_joins_with_pipe() -> None:
    key = stable_fact_key("Anna Brauer", "death_place", "Brauerdorf")
    assert key.count("|") == 2
    assert key == "anna brauer|death_place|brauerdorf"


def test_stable_fact_key_empty_value_normalizes_to_empty() -> None:
    # A relationship/marriage key can carry value="" (T02); normalization
    # must not turn that into a stray space.
    assert stable_fact_key("a", "b", "") == "a|b|"


def test_record_stores_stable_key_when_provided(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record(
        fact_id=_FACT_ID,
        verdict="correct",
        comment="",
        person_id=_PERSON_ID,
        fact_kind=_FACT_KIND,
        stable_key="wilhelm|birth_year|1895",
    )
    assert entry["stable_key"] == "wilhelm|birth_year|1895"
    assert store.load()[_FACT_ID]["stable_key"] == "wilhelm|birth_year|1895"


def test_record_omits_stable_key_when_absent(tmp_path: Path) -> None:
    """A pre-change record carries no key: the field is omitted entirely,
    so the on-disk shape is byte-identical to pre-change records."""
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record(
        fact_id=_FACT_ID,
        verdict="correct",
        comment="",
        person_id=_PERSON_ID,
        fact_kind=_FACT_KIND,
    )
    assert "stable_key" not in entry
    assert "stable_key" not in store.load()[_FACT_ID]


def test_record_omits_stable_key_when_empty_string(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record(
        fact_id=_FACT_ID,
        verdict="correct",
        comment="",
        person_id=_PERSON_ID,
        fact_kind=_FACT_KIND,
        stable_key="",
    )
    assert "stable_key" not in entry


def test_record_recall_fact_stores_stable_key(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record_recall_fact(
        person_id=_PERSON_ID,
        field="birth_year",
        value="1895",
        stable_key="wilhelm|birth_year|1895",
    )
    assert entry["stable_key"] == "wilhelm|birth_year|1895"
    assert store.load()[entry["fact_id"]]["stable_key"] == "wilhelm|birth_year|1895"


def test_record_recall_fact_omits_stable_key_when_absent(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record_recall_fact(
        person_id=_PERSON_ID, field="birth_year", value="1895"
    )
    assert "stable_key" not in entry


def test_record_stores_stable_fact_id_when_provided(tmp_path: Path) -> None:
    """M048/S04 D151: the cross-crawl content id is additive."""
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record(
        fact_id=_FACT_ID,
        verdict="correct",
        comment="",
        person_id=_PERSON_ID,
        fact_kind=_FACT_KIND,
        stable_fact_id="a" * 40 + "/birth_year",
    )
    assert entry["stable_fact_id"] == "a" * 40 + "/birth_year"
    assert store.load()[_FACT_ID]["stable_fact_id"] == "a" * 40 + "/birth_year"


def test_record_omits_stable_fact_id_when_absent(tmp_path: Path) -> None:
    """A pre-change record stays byte-identical: the field is omitted."""
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record(
        fact_id=_FACT_ID,
        verdict="correct",
        comment="",
        person_id=_PERSON_ID,
        fact_kind=_FACT_KIND,
    )
    assert "stable_fact_id" not in entry
    assert "stable_fact_id" not in store.load()[_FACT_ID]


def test_record_omits_stable_fact_id_when_empty_string(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record(
        fact_id=_FACT_ID,
        verdict="correct",
        comment="",
        person_id=_PERSON_ID,
        fact_kind=_FACT_KIND,
        stable_fact_id="",
    )
    assert "stable_fact_id" not in entry


def test_record_recall_fact_stores_stable_fact_id(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record_recall_fact(
        person_id=_PERSON_ID,
        field="birth_year",
        value="1895",
        stable_fact_id="a" * 40 + "/birth_year",
    )
    assert entry["stable_fact_id"] == "a" * 40 + "/birth_year"
    assert store.load()[entry["fact_id"]]["stable_fact_id"] == "a" * 40 + "/birth_year"


def test_record_recall_fact_omits_stable_fact_id_when_absent(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    entry = store.record_recall_fact(
        person_id=_PERSON_ID, field="birth_year", value="1895"
    )
    assert "stable_fact_id" not in entry


def test_clear_carries_stable_fact_id_from_prior_record(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    store.record(
        fact_id=_FACT_ID,
        verdict="correct",
        comment="",
        person_id=_PERSON_ID,
        fact_kind=_FACT_KIND,
        stable_fact_id="a" * 40 + "/birth_year",
    )
    tombstone = store.clear(
        fact_id=_FACT_ID, person_id=_PERSON_ID, fact_kind=_FACT_KIND
    )
    assert tombstone["verdict"] == "cleared"
    assert tombstone["stable_fact_id"] == "a" * 40 + "/birth_year"
    assert store.load()[_FACT_ID]["stable_fact_id"] == "a" * 40 + "/birth_year"


def test_clear_without_prior_stable_fact_id_omits_it(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    store.record(
        fact_id=_FACT_ID,
        verdict="correct",
        comment="",
        person_id=_PERSON_ID,
        fact_kind=_FACT_KIND,
    )
    tombstone = store.clear(
        fact_id=_FACT_ID, person_id=_PERSON_ID, fact_kind=_FACT_KIND
    )
    assert "stable_fact_id" not in tombstone


def test_clear_carries_stable_key_from_prior_record(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    store.record(
        fact_id=_FACT_ID,
        verdict="correct",
        comment="",
        person_id=_PERSON_ID,
        fact_kind=_FACT_KIND,
        stable_key="wilhelm|birth_year|1895",
    )
    tombstone = store.clear(
        fact_id=_FACT_ID, person_id=_PERSON_ID, fact_kind=_FACT_KIND
    )
    assert tombstone["verdict"] == "cleared"
    assert tombstone["stable_key"] == "wilhelm|birth_year|1895"
    # load() still sees the last line (the tombstone) carrying the key
    assert store.load()[_FACT_ID]["stable_key"] == "wilhelm|birth_year|1895"


def test_clear_without_prior_stable_key_omits_it(tmp_path: Path) -> None:
    store = VerdictStore(tmp_path / "v.jsonl")
    store.record(
        fact_id=_FACT_ID,
        verdict="correct",
        comment="",
        person_id=_PERSON_ID,
        fact_kind=_FACT_KIND,
    )
    tombstone = store.clear(
        fact_id=_FACT_ID, person_id=_PERSON_ID, fact_kind=_FACT_KIND
    )
    assert "stable_key" not in tombstone


def test_load_reads_old_records_without_stable_key(tmp_path: Path) -> None:
    """Old records that carry no stable_key still load unchanged; load()
    only requires a fact_id, and the absent key reads as no key."""
    store_path = tmp_path / "v.jsonl"
    old_line = json.dumps({
        "schema_version": 2, "fact_id": "fact-002", "verdict": "correct",
        "comment": "pre-key verdict", "person_id": _PERSON_ID,
        "fact_kind": _FACT_KIND, "recorded_at": "2026-01-01T00:00:00+00:00",
    })
    store_path.write_text(old_line + "\n", encoding="utf-8")

    store = VerdictStore(store_path)
    loaded = store.load()
    assert loaded["fact-002"]["verdict"] == "correct"
    assert "stable_key" not in loaded["fact-002"]


# ---------------------------------------------------------------------------
# person_display_name / pair_display_name / stable_key_for_fact (T01)
# ---------------------------------------------------------------------------


def _fact_entry(kind, entry, owner):
    """A duck-typed FactEntry stand-in with attribute access (mirrors
    review_harness.FactEntry's kind/entry/owner fields)."""
    return type("FactEntry", (), {"kind": kind, "entry": entry, "owner": owner})()


def test_person_display_name_joins_given_and_surname() -> None:
    assert (
        person_display_name({"primary_given": "Wilhelm", "primary_surname": "Gruneberg"})
        == "Wilhelm Gruneberg"
    )


def test_person_display_name_missing_part_is_stripped() -> None:
    # A person with no given name (or no surname) still yields a clean name.
    assert person_display_name({"primary_given": "", "primary_surname": "Brauer"}) == "Brauer"
    assert person_display_name({"primary_given": "Anna", "primary_surname": ""}) == "Anna"
    assert person_display_name({"primary_given": "", "primary_surname": ""}) == ""


def test_pair_display_name_sorts_and_casefolds() -> None:
    assert pair_display_name("Wilhelm Gruneberg", "Anna Brauer") == "anna brauer / wilhelm gruneberg"
    # Direction is irrelevant to the key.
    assert pair_display_name("Anna Brauer", "Wilhelm Gruneberg") == "anna brauer / wilhelm gruneberg"


def test_pair_display_name_missing_name_contributes_nothing() -> None:
    assert pair_display_name("Wilhelm Gruneberg", None) == "wilhelm gruneberg"
    assert pair_display_name(None, None) == ""


def test_stable_key_for_fact_person_kind() -> None:
    info = _fact_entry(
        "person",
        {"field": "birth_year", "value": "1895"},
        {"primary_given": "Wilhelm", "primary_surname": "Gruneberg"},
    )
    assert stable_key_for_fact(info) == "wilhelm gruneberg|birth_year|1895"


def test_stable_key_for_fact_warning_kind() -> None:
    info = _fact_entry(
        "warning",
        {"text": "withheld edge: no source"},
        {"primary_given": "Wilhelm", "primary_surname": "Gruneberg"},
    )
    assert stable_key_for_fact(info) == "wilhelm gruneberg|warning|withheld edge: no source"


def test_stable_key_for_fact_relationship_kind() -> None:
    info = _fact_entry(
        "relationship",
        {"type": "parent-child"},
        {"person_a_name": "Wilhelm Gruneberg", "person_b_name": "Anna Brauer"},
    )
    assert stable_key_for_fact(info) == "anna brauer / wilhelm gruneberg|parent-child|"


def test_stable_key_for_fact_marriage_kind() -> None:
    info = _fact_entry(
        "marriage",
        {"field": "marriage_year", "value": "1920"},
        {"person_a_name": "Wilhelm Gruneberg", "person_b_name": "Anna Brauer"},
    )
    assert stable_key_for_fact(info) == "anna brauer / wilhelm gruneberg|marriage_year|1920"


def test_stable_key_for_fact_unknown_kind_is_empty() -> None:
    info = _fact_entry(
        "unexpected-kind",
        {"field": "birth_year", "value": "1895"},
        {"primary_given": "Wilhelm", "primary_surname": "Gruneberg"},
    )
    assert stable_key_for_fact(info) == ""


def test_stable_key_for_fact_accepts_dict_shape() -> None:
    # The same function reads the equivalent _index_fact_map-style dict,
    # so the write and read paths cannot drift apart.
    info = {
        "kind": "person",
        "entry": {"field": "birth_year", "value": "1895"},
        "owner": {"primary_given": "Wilhelm", "primary_surname": "Gruneberg"},
    }
    assert stable_key_for_fact(info) == "wilhelm gruneberg|birth_year|1895"


def test_stable_key_for_fact_relationship_value_is_empty() -> None:
    # A relationship key carries value="" (T02) -- normalization must not
    # turn that into a stray space.
    info = _fact_entry(
        "relationship",
        {"type": "spouse"},
        {"person_a_name": "Wilhelm Gruneberg", "person_b_name": "Anna Brauer"},
    )
    key = stable_key_for_fact(info)
    assert key.endswith("|")
    assert key == "anna brauer / wilhelm gruneberg|spouse|"
