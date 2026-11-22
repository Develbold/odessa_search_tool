"""Tests for the open-facts payload builder and route (M013 S01 T01+T02).

Every test is offline and uses synthetic exports built by the real exporter,
with verdict/recall sidecars seeded either through ``VerdictStore`` methods
or by writing direct JSONL lines in a temporary path.  Direct assertions call
``ReviewSession.open_facts_payload()``; route-level assertions drive the real
server over loopback HTTP.
"""

from __future__ import annotations

import http.client
import json
import re
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from odessa_tool import review_verdicts
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_explorer import ReviewSession, _SHELL_HTML, build_server
from odessa_tool.review_export import export_review

VARIANTS = load_variant_table()

URL_FAMILY = "https://example.invalid/docs/family-sheet.txt"
URL_REGISTER = "https://example.invalid/docs/register.txt"

FAMILY_TEXT = (
    "family sheet: Wilhelm Gruneberg b. 1891 Sarata, wife Anna Gruneberg\n"
    "child row: Jakob Brauer\n"
    "married 1920 at Sarata\n"
)
REGISTER_TEXT = "register rows: GRUNEBERG, Wilhelm -- father: JAKOB BRAUER\n"


def _build_graph() -> PersonGraph:
    """Small synthetic graph covering vital facts, a relationship, a marriage,
    and one INV-03 warning note."""
    g = PersonGraph()
    wilhelm = g.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    anna = g.get_or_create_person("Anna", "Gruneberg", VARIANTS, 0)
    jakob = g.get_or_create_person("Jakob", "Brauer", VARIANTS, 1)

    g.merge_person_attrs(
        wilhelm.id,
        birth_year="1891",
        birth_place="Sarata",
        fact_sources={
            "birth_year": FactSource(URL_FAMILY, "b. 1891"),
            "birth_place": FactSource(URL_FAMILY, "b. 1891 Sarata"),
        },
    )
    g.merge_person_attrs(
        anna.id,
        sex="F",
        fact_sources={"sex": FactSource(URL_FAMILY, "wife: Anna Gruneberg")},
    )
    g.merge_person_attrs(
        jakob.id,
        death_year="1972",
        notes=["Same-named person whose document never linked back to the subject -- verify separately."],
    )

    g.add_relationship(
        Relationship(
            type="parent-child",
            person_a=wilhelm.id,
            person_b=jakob.id,
            confidence=0.9,
            evidence=Evidence(
                document_url=URL_REGISTER,
                search_name="Wilhelm Gruneberg",
                category="Family Histories",
                snippet_text="father: Jakob Brauer",
                pattern_name="father_row",
            ),
        )
    )
    g.add_relationship(
        Relationship(
            type="spouse",
            person_a=wilhelm.id,
            person_b=anna.id,
            confidence=0.8,
            evidence=Evidence(
                document_url=URL_FAMILY,
                search_name="Wilhelm Gruneberg",
                category="",
                snippet_text="",
                pattern_name="spouse_row",
            ),
        )
    )

    g.record_marriage(
        wilhelm.id,
        anna.id,
        "1920",
        "Sarata",
        fact_sources={
            "marriage_year": FactSource(URL_FAMILY, "married 1920"),
            "marriage_place": FactSource(URL_FAMILY, "at Sarata"),
        },
    )

    g.set_generation_root(wilhelm.id)
    return g


def _make_session(tmp_path: Path) -> ReviewSession:
    """Build and load a review session with an empty sidecar."""
    root = tmp_path / "export"
    root.mkdir()
    index_path = root / "gruneWoltdamm_review.json"
    documents_dir = root / "gruneWoltdamm_review_documents"
    export_review(
        _build_graph(),
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {},
        index_path,
        documents_dir,
        subject_given="Wilhelm",
        subject_surname="Gruneberg",
        review_graphs_dir=None,
        linked_ids=None,
    )
    return ReviewSession.load(index_path)


def _store_for(session: ReviewSession) -> review_verdicts.VerdictStore:
    """The sidecar store for a loaded session."""
    return review_verdicts.VerdictStore.for_index(session.index_path)


def _row_by_fact_id(rows: list[dict], fact_id: str) -> dict | None:
    for row in rows:
        if row.get("fact_id") == fact_id:
            return row
    return None


def _rows_by_export_fact_id(rows: list[dict], export_fact_id: str) -> list[dict]:
    return [r for r in rows if r.get("export_fact_id") == export_fact_id]


# ---------------------------------------------------------------------------
# Basic open-verdict rows
# ---------------------------------------------------------------------------


def test_unadjudicated_fact_is_open_row(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    payload = session.open_facts_payload()
    assert payload["notes"] == []
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")
    assert row is not None
    assert row["kind"] == "person"
    assert row["store"] == "verdict"
    assert row["export_fact_id"] == "P1/birth_year"
    assert row["recall_id"] is None
    assert row["person_id"] == "P1"
    assert row["person_name"] == "Wilhelm Gruneberg"
    assert row["field"] == "birth_year"
    assert row["value"] == "1891"
    assert row["stale"] is False
    assert row["counted"] is True
    assert row["judged"] is False
    assert row["verdict"] is None
    assert row["recorded_at"] is None
    assert row["comment"] is None


def test_labelled_facts_are_selectable_by_their_own_label(tmp_path: Path) -> None:
    """The capability the facts tab needs: every adjudicated fact stays in
    the payload carrying exactly one of the two labels, so the client's
    correct/incorrect chips (and the Verdict summary's deep links) select
    the facts the reviewer labelled -- with no row duplicated across the
    two labels and none dropped from the payload."""
    session = _make_session(tmp_path)
    store = _store_for(session)
    for fact_id, verdict in (
        ("P1/birth_year", "correct"),
        ("P1/birth_place", "incorrect"),
    ):
        store.record(
            fact_id=fact_id,
            verdict=verdict,
            comment="",
            person_id="P1",
            fact_kind="person",
        )

    payload = session.open_facts_payload()
    rows = payload["rows"]
    labelled = [r for r in rows if r.get("verdict") in ("correct", "incorrect")]
    assert {r["fact_id"] for r in labelled} == {"P1/birth_year", "P1/birth_place"}
    correct = [r for r in rows if _row_state(r) == "correct"]
    incorrect = [r for r in rows if _row_state(r) == "incorrect"]
    assert [r["fact_id"] for r in correct] == ["P1/birth_year"]
    assert [r["fact_id"] for r in incorrect] == ["P1/birth_place"]
    # every labelled row is excluded from the open-work count and from the
    # open/cleared states, so the two selections are disjoint and complete
    for row in labelled:
        assert row["counted"] is False
        assert _row_state(row) in ("correct", "incorrect")
    assert not any(_row_state(r) == "open" for r in labelled)


def test_relabelling_moves_a_fact_between_the_two_selections(tmp_path: Path) -> None:
    """Label changes are live: the payload re-read after a new verdict lands
    the same fact under the other label, never under both."""
    session = _make_session(tmp_path)
    store = _store_for(session)
    store.record(
        fact_id="P1/birth_year",
        verdict="correct",
        comment="",
        person_id="P1",
        fact_kind="person",
    )
    assert _row_state(_row_by_fact_id(session.open_facts_payload()["rows"],
                                     "P1/birth_year")) == "correct"
    store.record(
        fact_id="P1/birth_year",
        verdict="incorrect",
        comment="second look",
        person_id="P1",
        fact_kind="person",
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")
    assert _row_state(row) == "incorrect"
    assert row["comment"] == "second look"
    assert [r["fact_id"] for r in payload["rows"] if _row_state(r) == "correct"] == []


def test_correct_keeps_a_labelled_row(tmp_path: Path) -> None:
    """A correct verdict does not erase the fact from the payload: it
    becomes a selectable row carrying its own label (verdict="correct"),
    flagged judged for the badge, and -- because it is no longer open work
    -- counted=false so the tab's header count stays the count of open
    facts."""
    session = _make_session(tmp_path)
    store = _store_for(session)
    record = store.record(
        fact_id="P1/birth_year",
        verdict="correct",
        comment="confirmed",
        person_id="P1",
        fact_kind="person",
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")
    assert row is not None
    assert row["verdict"] == "correct"
    assert row["judged"] is True
    assert row["counted"] is False
    assert row["recorded_at"] == record["recorded_at"]
    assert row["comment"] == "confirmed"
    assert row["store"] == "verdict"
    assert row["export_fact_id"] == "P1/birth_year"
    # the open-fact header count is not inflated by the labelled row
    assert not any(
        r["fact_id"] == "P1/birth_year" and r["counted"]
        for r in payload["rows"]
    )


def test_incorrect_keeps_a_labelled_row(tmp_path: Path) -> None:
    """The incorrect label is selectable the same way as correct."""
    session = _make_session(tmp_path)
    store = _store_for(session)
    store.record(
        fact_id="P1/birth_year",
        verdict="incorrect",
        comment="wrong",
        person_id="P1",
        fact_kind="person",
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")
    assert row is not None
    assert row["verdict"] == "incorrect"
    assert row["judged"] is True
    assert row["counted"] is False


def test_correct_then_cleared_returns_open_row(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    store.record(
        fact_id="P1/birth_year",
        verdict="correct",
        comment="confirmed",
        person_id="P1",
        fact_kind="person",
    )
    cleared = store.clear(
        fact_id="P1/birth_year",
        person_id="P1",
        fact_kind="person",
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")
    assert row is not None
    assert row["kind"] == "person"
    assert row["judged"] is False
    assert row["counted"] is True
    assert row["recorded_at"] == cleared["recorded_at"]
    assert row["comment"] == ""


# ---------------------------------------------------------------------------
# Fold rule: fact-kind recalls
# ---------------------------------------------------------------------------


def test_fact_recall_folds_onto_export_fact_value_agnostic(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    recall = store.record_recall_fact(
        person_id="P1", field="birth_year", value="1892",
        comment="register says 1892",
    )
    payload = session.open_facts_payload()
    assert _row_by_fact_id(payload["rows"], "P1/birth_year") is None
    folded = _rows_by_export_fact_id(payload["rows"], "P1/birth_year")
    assert len(folded) == 1
    row = folded[0]
    assert row["kind"] == "recall_fact"
    assert row["store"] == "recall"
    assert row["fact_id"] == recall["fact_id"]
    assert row["export_fact_id"] == "P1/birth_year"
    assert row["recall_id"] == recall["fact_id"]
    assert row["person_id"] == "P1"
    assert row["person_name"] == "Wilhelm Gruneberg"
    assert row["field"] == "birth_year"
    # value-agnostic: the recall's claimed value rides the row
    assert row["value"] == "1892"
    assert row["comment"] == "register says 1892"
    assert row["stale"] is False
    assert row["counted"] is True
    assert row["judged"] is False


def test_folded_row_is_judged_for_correct(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    store.record(
        fact_id="P1/birth_year",
        verdict="correct",
        comment="confirmed",
        person_id="P1",
        fact_kind="person",
    )
    store.record_recall_fact(
        person_id="P1", field="birth_year", value="1892", comment="still checking"
    )
    payload = session.open_facts_payload()
    row = _rows_by_export_fact_id(payload["rows"], "P1/birth_year")[0]
    assert row["judged"] is True
    assert row["counted"] is True


def test_folded_row_is_judged_for_incorrect(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    store.record(
        fact_id="P1/birth_year",
        verdict="incorrect",
        comment="register mismatch",
        person_id="P1",
        fact_kind="person",
    )
    store.record_recall_fact(
        person_id="P1", field="birth_year", value="1892", comment="still checking"
    )
    payload = session.open_facts_payload()
    row = _rows_by_export_fact_id(payload["rows"], "P1/birth_year")[0]
    assert row["judged"] is True
    assert row["counted"] is True


def test_delete_recall_returns_unadjudicated_fact_to_open_row(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    recall = store.record_recall_fact(
        person_id="P1", field="birth_year", value="1892", comment="check"
    )
    store.clear(
        fact_id=recall["fact_id"],
        person_id=recall["person_id"],
        fact_kind=recall["fact_kind"],
    )
    payload = session.open_facts_payload()
    # no folded recall row remains
    assert not any(
        r["kind"] == "recall_fact" and r["export_fact_id"] == "P1/birth_year"
        for r in payload["rows"]
    )
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")
    assert row is not None
    assert row["kind"] == "person"
    assert row["judged"] is False
    assert row["counted"] is True
    assert row["value"] == "1891"


def test_adjudicated_fact_does_not_resurrect_after_recall_delete(tmp_path: Path) -> None:
    """Clearing the folded recall must not bring back an *open* row for a
    fact the reviewer already labelled: the fact keeps exactly one row,
    the labelled one (verdict="correct", not counted)."""
    session = _make_session(tmp_path)
    store = _store_for(session)
    store.record(
        fact_id="P1/birth_year",
        verdict="correct",
        comment="confirmed",
        person_id="P1",
        fact_kind="person",
    )
    recall = store.record_recall_fact(
        person_id="P1", field="birth_year", value="1892", comment="check"
    )
    store.clear(
        fact_id=recall["fact_id"],
        person_id=recall["person_id"],
        fact_kind=recall["fact_kind"],
    )
    payload = session.open_facts_payload()
    rows = _rows_by_export_fact_id(payload["rows"], "P1/birth_year")
    assert len(rows) == 1
    assert rows[0]["verdict"] == "correct"
    assert rows[0]["counted"] is False
    assert rows[0]["recall_id"] is None


def test_two_recalls_on_same_fact_one_folded_row_newest_wins(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    # first recall, older
    old = store.record_recall_fact(
        person_id="P1", field="birth_year", value="1890", comment="old tip"
    )
    # second recall, newer
    new = store.record_recall_fact(
        person_id="P1", field="birth_year", value="1892", comment="new tip"
    )
    payload = session.open_facts_payload()
    rows = _rows_by_export_fact_id(payload["rows"], "P1/birth_year")
    assert len(rows) == 1
    assert rows[0]["fact_id"] == new["fact_id"]
    assert rows[0]["value"] == "1892"
    # the losing report stays in the store but is not represented
    assert old["fact_id"] in store.recalls()


def test_recall_tie_breaks_by_fact_id_ascending(tmp_path: Path) -> None:
    """When two live recalls share the same recorded_at, the fact_id
    ascending tie-breaker is deterministic."""
    session = _make_session(tmp_path)
    store_path = review_verdicts.store_path_for_index(session.index_path)
    base = {
        "schema_version": review_verdicts.VERDICT_SCHEMA_VERSION,
        "verdict": review_verdicts.VERDICT_MISSING,
        "recall_kind": "fact",
        "person_id": "P1",
        "field": "birth_year",
        "comment": "",
        "fact_kind": "recall_fact",
        "recorded_at": "2026-01-01T00:00:00+00:00",
    }
    a = {**base, "fact_id": "missing/aaaaaaaaaaaa", "value": "1890"}
    b = {**base, "fact_id": "missing/bbbbbbbbbbbb", "value": "1892"}
    store_path.write_text(
        json.dumps(a, ensure_ascii=False) + "\n" +
        json.dumps(b, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    payload = session.open_facts_payload()
    rows = _rows_by_export_fact_id(payload["rows"], "P1/birth_year")
    assert len(rows) == 1
    assert rows[0]["fact_id"] == "missing/aaaaaaaaaaaa"


# ---------------------------------------------------------------------------
# Standalone recall rows
# ---------------------------------------------------------------------------


def test_standalone_anchored_person_kind_recall(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    recall = store.record_recall_person(
        given="Heinrich", surname="Gruneberg",
        relation="sibling", anchor_person_id="P1",
        comment="brother in 1898 sheet",
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], recall["fact_id"])
    assert row is not None
    assert row["kind"] == "recall_person"
    assert row["store"] == "recall"
    assert row["export_fact_id"] is None
    assert row["recall_id"] == recall["fact_id"]
    assert row["person_id"] == "P1"
    assert row["person_name"] == "Wilhelm Gruneberg"
    assert row["given"] == "Heinrich"
    assert row["surname"] == "Gruneberg"
    assert row["relation"] == "sibling"
    assert row["anchor_person_id"] == "P1"
    assert row["stale"] is False
    assert row["counted"] is True
    assert row["judged"] is False


def test_unanchored_person_kind_recall_is_never_stale(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    recall = store.record_recall_person(
        given="Heinrich", surname="Gruneberg", comment="surname-only lead"
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], recall["fact_id"])
    assert row["person_id"] == ""
    assert row["person_name"] is None
    assert row["stale"] is False
    assert row["counted"] is True


def test_fact_kind_recall_for_missing_person_is_stale(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    recall = store.record_recall_fact(
        person_id="P99", field="birth_year", value="1900",
        comment="someone not in this export",
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], recall["fact_id"])
    assert row["person_id"] == "P99"
    assert row["person_name"] is None
    assert row["stale"] is True
    assert row["counted"] is True
    assert row["judged"] is False


def test_anchor_dropped_person_kind_recall_is_stale(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    recall = store.record_recall_person(
        given="Heinrich", surname="Gruneberg",
        relation="sibling", anchor_person_id="P99",
        comment="anchor no longer in export",
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], recall["fact_id"])
    assert row["person_id"] == "P99"
    assert row["stale"] is True
    assert row["counted"] is True


# ---------------------------------------------------------------------------
# Stale verdict rows
# ---------------------------------------------------------------------------


def test_resolved_record_on_dropped_fact_is_stale_row(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    store.record(
        fact_id="P99/birth_year",
        verdict="incorrect",
        comment="old export had this wrong",
        person_id="P99",
        fact_kind="person",
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], "P99/birth_year")
    assert row is not None
    assert row["kind"] == "person"
    assert row["store"] == "verdict"
    assert row["export_fact_id"] is None
    assert row["recall_id"] is None
    assert row["person_id"] == "P99"
    assert row["person_name"] is None
    assert row["stale"] is True
    assert row["counted"] is False
    assert row["judged"] is False


def test_cleared_latest_on_dropped_fact_emits_nothing(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    store.record(
        fact_id="P99/birth_year",
        verdict="incorrect",
        comment="old export had this wrong",
        person_id="P99",
        fact_kind="person",
    )
    store.clear(
        fact_id="P99/birth_year",
        person_id="P99",
        fact_kind="person",
    )
    payload = session.open_facts_payload()
    assert _row_by_fact_id(payload["rows"], "P99/birth_year") is None


# ---------------------------------------------------------------------------
# Counted flags and kind labels
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("verdict", ["correct", "incorrect"])
def test_verdict_rows_from_export_are_never_stale(verdict: str, tmp_path: Path) -> None:
    """An adjudicated export fact keeps a row, and that row is never stale
    (the export still carries the fact) and carries the verdict label."""
    session = _make_session(tmp_path)
    store = _store_for(session)
    store.record(
        fact_id="P1/birth_year",
        verdict=verdict,
        comment="",
        person_id="P1",
        fact_kind="person",
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")
    assert row is not None
    assert row["stale"] is False
    assert row["verdict"] == verdict


def test_counted_flags(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    # open verdict row
    store.record(
        fact_id="P1/birth_place",
        verdict="cleared",
        comment="",
        person_id="P1",
        fact_kind="person",
    )
    # live recall (folded)
    store.record_recall_fact(
        person_id="P1", field="birth_year", value="1892", comment="check"
    )
    # standalone recall
    store.record_recall_person(
        given="Heinrich", surname="Gruneberg", comment="lead"
    )
    # stale verdict row
    store.record(
        fact_id="P99/birth_year",
        verdict="incorrect",
        comment="",
        person_id="P99",
        fact_kind="person",
    )
    payload = session.open_facts_payload()
    for row in payload["rows"]:
        if row["kind"] in ("recall_person", "recall_fact"):
            assert row["counted"] is True
        elif row["stale"] is True:
            assert row["counted"] is False
        elif row.get("judged") is True:
            # an adjudicated fact stays selectable by its label, but it is
            # not open work, so the header count never includes it
            assert row["counted"] is False
        else:
            assert row["counted"] is True


def test_kind_labels_are_store_vocabulary_only(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    # mix of origins and recall kinds
    store.record_recall_fact(
        person_id="P1", field="birth_year", value="1892", comment="folded"
    )
    store.record_recall_person(
        given="Heinrich", surname="Gruneberg", comment="standalone"
    )
    store.record(
        fact_id="P99/birth_year",
        verdict="incorrect",
        comment="",
        person_id="P99",
        fact_kind="person",
    )
    payload = session.open_facts_payload()
    allowed = {"person", "warning", "relationship", "marriage", "recall_person", "recall_fact"}
    for row in payload["rows"]:
        assert row["kind"] in allowed, f"unexpected kind {row['kind']!r}"


# ---------------------------------------------------------------------------
# Relationship and marriage facts surface as open rows
# ---------------------------------------------------------------------------


def test_relationship_fact_is_open_row(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    payload = session.open_facts_payload()
    rel_ids = [rel["fact_id"] for rel in session.relationships]
    for fid in rel_ids:
        row = _row_by_fact_id(payload["rows"], fid)
        assert row is not None
        assert row["kind"] == "relationship"
        assert row["store"] == "verdict"
        assert row["counted"] is True


def test_marriage_fact_is_open_row(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    payload = session.open_facts_payload()
    marriage_fact_ids = [
        fact["fact_id"]
        for marriage in session.marriages
        for fact in marriage["facts"]
    ]
    for fid in marriage_fact_ids:
        row = _row_by_fact_id(payload["rows"], fid)
        assert row is not None
        assert row["kind"] == "marriage"
        assert row["store"] == "verdict"
        assert row["counted"] is True


# ---------------------------------------------------------------------------
# Degrade: malformed sidecar
# ---------------------------------------------------------------------------


def test_malformed_sidecar_line_adds_note_and_valid_rows_unaffected(tmp_path: Path, capsys) -> None:
    session = _make_session(tmp_path)
    store_path = review_verdicts.store_path_for_index(session.index_path)
    valid_recall = {
        "schema_version": review_verdicts.VERDICT_SCHEMA_VERSION,
        "fact_id": "missing/aaaaaaaaaaaa",
        "verdict": review_verdicts.VERDICT_MISSING,
        "recall_kind": "fact",
        "person_id": "P1",
        "field": "birth_year",
        "value": "1892",
        "comment": "valid line",
        "fact_kind": "recall_fact",
        "recorded_at": "2026-01-01T00:00:00+00:00",
    }
    store_path.write_text(
        "NOT VALID JSON\n" + json.dumps(valid_recall, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    payload = session.open_facts_payload()
    assert any(
        note["code"] == "malformed_sidecar_lines" for note in payload["notes"]
    )
    # valid recall still folds and is represented
    assert _rows_by_export_fact_id(payload["rows"], "P1/birth_year")
    # load() still warns (re-pinning existing behavior)
    captured = capsys.readouterr()
    assert "malformed" in captured.err.lower() or "skipping" in captured.err.lower()


def test_missing_sidecar_produces_no_note(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    # sidecar path derived by the store does not exist
    store_path = review_verdicts.store_path_for_index(session.index_path)
    assert not store_path.exists()
    payload = session.open_facts_payload()
    assert payload["notes"] == []


# ---------------------------------------------------------------------------
# VerdictStore.malformed_lines()
# ---------------------------------------------------------------------------


def test_malformed_lines_counts_silently(tmp_path: Path, capsys) -> None:
    store_path = tmp_path / "v.jsonl"
    good = json.dumps({
        "schema_version": review_verdicts.VERDICT_SCHEMA_VERSION,
        "fact_id": "fact-001",
        "verdict": "correct",
        "comment": "valid",
        "person_id": "P1",
        "fact_kind": "person",
        "recorded_at": "2026-01-01T00:00:00+00:00",
    })
    store_path.write_text(
        "BAD LINE\n" + good + "\nNOT JSON EITHER\n", encoding="utf-8"
    )
    store = review_verdicts.VerdictStore(store_path)
    assert store.malformed_lines() == 2
    captured = capsys.readouterr()
    assert captured.err == ""


def test_malformed_lines_missing_file_is_zero(tmp_path: Path, capsys) -> None:
    store = review_verdicts.VerdictStore(tmp_path / "missing.jsonl")
    assert store.malformed_lines() == 0
    assert capsys.readouterr().err == ""


def test_load_still_warns_and_malformed_lines_agrees(tmp_path: Path, capsys) -> None:
    store_path = tmp_path / "v.jsonl"
    good = json.dumps({
        "schema_version": review_verdicts.VERDICT_SCHEMA_VERSION,
        "fact_id": "fact-001",
        "verdict": "correct",
        "comment": "valid",
        "person_id": "P1",
        "fact_kind": "person",
        "recorded_at": "2026-01-01T00:00:00+00:00",
    })
    # one malformed JSON + one record without fact_id
    store_path.write_text(
        good + "\n" + "BAD LINE\n" + '{"verdict": "correct"}\n', encoding="utf-8"
    )
    store = review_verdicts.VerdictStore(store_path)
    assert store.malformed_lines() == 2
    loaded = store.load()
    captured = capsys.readouterr()
    assert loaded == {"fact-001": json.loads(good)}
    assert "skipping malformed line" in captured.err
    assert "skipping record without fact_id" in captured.err


# ---------------------------------------------------------------------------
# Route-level surface (M013 S01 T02)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def open_facts_export(tmp_path_factory) -> tuple[Path, Path]:
    """A real export for route-level tests, separate from the payload tests."""
    root = tmp_path_factory.mktemp("open_facts_export")
    index_path = root / "gruneWoltdamm_review.json"
    documents_dir = root / "gruneWoltdamm_review_documents"
    export_review(
        _build_graph(),
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {},
        index_path,
        documents_dir,
        subject_given="Wilhelm",
        subject_surname="Gruneberg",
        review_graphs_dir=None,
        linked_ids=None,
    )
    return index_path, documents_dir


@pytest.fixture(scope="module")
def open_facts_server(open_facts_export):
    """The explorer serving the open-facts export over loopback HTTP."""
    index_path, _ = open_facts_export
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(target=httpd.serve_forever, name="open-facts-explorer", daemon=True)
    worker.start()
    try:
        yield types.SimpleNamespace(
            base=f"http://127.0.0.1:{port}",
            port=port,
            index_path=index_path,
            export_root=index_path.parent,
            httpd=httpd,
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


def _route_get(url: str) -> tuple[int, dict, bytes]:
    """urllib.request stand-in; error statuses still return their body."""
    request = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers.items()), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()), exc.read()


def _route_json(url: str) -> tuple[int, dict, object]:
    status, headers, body = _route_get(url)
    return status, headers, json.loads(body.decode("utf-8"))


def _route_raw(port: int, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
    """Raw request with an arbitrary verb and optional body."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        h = {"Host": f"127.0.0.1:{port}"}
        if body is not None:
            h["Content-Type"] = "application/json"
            h["Content-Length"] = str(len(body))
        if headers:
            h.update(headers)
        connection.request(method, path, body=body, headers=h)
        response = connection.getresponse()
        body_resp = response.read()
        try:
            payload = json.loads(body_resp.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            payload = body_resp
        return response.status, dict(response.getheaders()), payload
    finally:
        connection.close()


def _snapshot(root: Path) -> list[tuple[str, int, int]]:
    """(relative name, size, mtime_ns) of every file under the export root."""
    return sorted(
        (str(path.relative_to(root)), path.stat().st_size, path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file()
    )


def test_get_api_open_returns_payload(open_facts_server):
    """GET /api/open answers 200 JSON and matches the session method."""
    status, headers, payload = _route_json(open_facts_server.base + "/api/open")
    expected = open_facts_server.httpd.session.open_facts_payload()
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert payload == expected


@pytest.mark.parametrize("method", ["POST", "DELETE", "PUT", "PATCH", "OPTIONS", "HEAD", "BREW"])
def test_api_open_method_not_allowed(method: str, open_facts_server):
    """Every non-GET verb on /api/open answers 405 with the honest JSON body."""
    body = b'{}' if method in ("POST", "DELETE", "PUT", "PATCH", "BREW") else None
    status, headers, payload = _route_raw(open_facts_server.port, method, "/api/open", body=body)
    assert status == 405
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    if method == "HEAD":
        # HEAD responses carry no response body by protocol design; status and
        # the matching Content-Type are what the route guarantees.
        assert payload == b""
    else:
        assert payload["status"] == 405
        assert "not allowed" in payload["error"]


def test_api_open_host_guard(open_facts_server):
    """GET /api/open with a non-loopback Host header answers 403."""
    status, _headers, payload = _route_raw(
        open_facts_server.port, "GET", "/api/open", headers={"Host": "evil.example"}
    )
    assert status == 403
    assert payload["status"] == 403
    assert "127.0.0.1" in payload["error"]


def test_api_open_404_lists_route(open_facts_server):
    """The 404 fallthrough message honestly lists /api/open."""
    status, _headers, payload = _route_json(open_facts_server.base + "/api/no-such-route")
    assert status == 404
    assert "/api/open" in payload["error"]


def test_api_open_no_write_byte_identity(open_facts_server):
    """A full read pass over every route leaves the export dir byte-identical."""
    srv = open_facts_server
    before = _snapshot(srv.export_root)
    sidecar = review_verdicts.store_path_for_index(srv.index_path)
    sidecar_before = sidecar.read_bytes() if sidecar.exists() else b""

    paths = ["/", "/api/session", "/api/people", "/api/people/P1", "/api/verdicts",
             "/api/recalls", "/api/open", "/api/no-such-route"]
    for path in paths:
        _route_get(srv.base + path)
    # one 405 via the exotic verb path
    _route_raw(srv.port, "BREW", "/api/open")

    after = _snapshot(srv.export_root)
    sidecar_after = sidecar.read_bytes() if sidecar.exists() else b""
    assert after == before
    assert sidecar_after == sidecar_before


def test_api_open_reflects_post_writes_live(open_facts_server):
    """Seeding a recall and a verdict through existing POST routes changes
    /api/open on the next read, proving the payload is computed live from the
    sidecar with no caching layer."""
    srv = open_facts_server
    session = srv.httpd.session

    # initial state: P1/birth_year is an open verdict row
    _, _, before = _route_json(srv.base + "/api/open")
    assert _row_by_fact_id(before["rows"], "P1/birth_year") is not None

    # seed a fact-kind recall that folds onto P1/birth_year
    recall_body = json.dumps({
        "recall_kind": "fact",
        "person_id": "P1",
        "field": "birth_year",
        "value": "1892",
        "comment": "register variant",
    }).encode("utf-8")
    status, _headers, recall_record = _route_raw(
        srv.port, "POST", "/api/recalls", body=recall_body
    )
    assert status == 200
    recall_id = recall_record["fact_id"]

    # now the fact row is replaced by the folded recall row
    _, _, after_recall = _route_json(srv.base + "/api/open")
    assert _row_by_fact_id(after_recall["rows"], "P1/birth_year") is None
    folded = _rows_by_export_fact_id(after_recall["rows"], "P1/birth_year")
    assert len(folded) == 1
    assert folded[0]["recall_id"] == recall_id

    # adjudicate the underlying fact as correct
    verdict_body = json.dumps({
        "fact_id": "P1/birth_year",
        "verdict": "correct",
        "comment": "confirmed",
        "person_id": "P1",
        "fact_kind": "person",
    }).encode("utf-8")
    status, _headers, _verdict_record = _route_raw(
        srv.port, "POST", "/api/verdicts", body=verdict_body
    )
    assert status == 200

    # folded row now carries judged=true and the fact's own label, so the
    # reviewer can select it as "correct"
    _, _, after_verdict = _route_json(srv.base + "/api/open")
    folded = _rows_by_export_fact_id(after_verdict["rows"], "P1/birth_year")
    assert len(folded) == 1
    assert folded[0]["judged"] is True
    assert folded[0]["verdict"] == "correct"

    # clear the recall via the existing DELETE route
    encoded_id = recall_id.replace("/", "%2F")
    status, _headers, _ = _route_raw(srv.port, "DELETE", f"/api/recalls/{encoded_id}")
    assert status == 200

    # with the recall tombstoned and the fact labelled correct, the fact
    # keeps exactly one row -- the labelled one, not an open row
    _, _, after_delete = _route_json(srv.base + "/api/open")
    rows_after = _rows_by_export_fact_id(after_delete["rows"], "P1/birth_year")
    assert len(rows_after) == 1
    assert rows_after[0]["verdict"] == "correct"
    assert rows_after[0]["judged"] is True
    assert rows_after[0]["counted"] is False
    assert rows_after[0]["recall_id"] is None


# ---------------------------------------------------------------------------
# M016 S01 T01: the seven-state row partition (open / recall / correct /
# incorrect / unsure / stale / cleared) over /api/open rows, and its pins
# (``unsure`` joined in M066/S01, D204)
# ---------------------------------------------------------------------------

# The partition's seven states in chip order; openRowState(row) in the
# embedded shell mirrors this list exactly (cross-pinned by
# test_open_row_states_cross_pin_the_shell_chip_list).
OPEN_ROW_STATES = [
    "open", "recall", "correct", "incorrect", "unsure", "stale", "cleared",
]


def _row_state(row: dict) -> str:
    """The Python mirror of ``openRowState(row)`` in the embedded shell:
    the seven-state MECE partition over an /api/open row, keyed only on
    fields the Open facts tab already renders (store, stale, judged,
    verdict, recorded_at).

    The elif order IS the partition's MECE guarantee: ``stale`` wins over
    everything (a stale verdict row carries store "verdict", a non-null
    recorded_at and a verdict label yet is not "cleared"; a stale recall
    row carries store "recall" yet is not "recall"), and a row's own live
    label (``verdict``) splits the facts into the four selectable states
    the Verdict summary deep-links to -- the two polarities plus
    ``unsure`` (a fact the reviewer saw but could not decide).
    ``cleared`` is only ever a store "verdict" row whose latest record is
    a tombstone.  The final fallback is unreachable for real payloads
    (every row's store is "verdict" or "recall"; the MECE battery in
    test_open_row_states_partition_the_payload pins that no row ever
    falls through) -- an unknown-shaped row classifies "open" and can
    never vanish from the list.
    """
    if row.get("stale"):
        return "stale"
    if row.get("verdict") == "correct":
        return "correct"
    if row.get("verdict") == "incorrect":
        return "incorrect"
    if row.get("verdict") == "unsure":
        return "unsure"
    if row.get("store") == "recall":
        return "recall"
    if row.get("store") == "verdict":
        return "cleared" if row.get("recorded_at") else "open"
    # Unreachable for real payloads; mirrors the shell's own fallback.
    return "open"


# The seven partition predicates, each written as the JS elif chain reads
# it: a state's predicate is "no earlier state's predicate AND this
# state's raw condition".  Re-asserted independently over real payload
# rows in test_open_row_states_partition_the_payload so the partition's
# MECE property is checked, not just trusted from the mirror's control
# flow.
def _state_stale(row: dict) -> bool:
    return bool(row.get("stale"))


def _state_correct(row: dict) -> bool:
    return not _state_stale(row) and row.get("verdict") == "correct"


def _state_incorrect(row: dict) -> bool:
    return not _state_stale(row) and row.get("verdict") == "incorrect"


def _state_unsure(row: dict) -> bool:
    return (
        not _state_stale(row)
        and not _state_correct(row)
        and not _state_incorrect(row)
        and row.get("verdict") == "unsure"
    )


def _state_recall(row: dict) -> bool:
    return (
        not _state_stale(row)
        and not _state_correct(row)
        and not _state_incorrect(row)
        and not _state_unsure(row)
        and row.get("store") == "recall"
    )


def _state_cleared(row: dict) -> bool:
    return (
        not _state_stale(row)
        and not _state_correct(row)
        and not _state_incorrect(row)
        and not _state_unsure(row)
        and not _state_recall(row)
        and row.get("store") == "verdict"
        and bool(row.get("recorded_at"))
    )


def _state_open(row: dict) -> bool:
    return (
        not _state_stale(row)
        and not _state_correct(row)
        and not _state_incorrect(row)
        and not _state_unsure(row)
        and not _state_recall(row)
        and not _state_cleared(row)
        and row.get("store") == "verdict"
        and not row.get("recorded_at")
    )


_ROW_STATE_PREDICATES = {
    "stale": _state_stale,
    "correct": _state_correct,
    "incorrect": _state_incorrect,
    "unsure": _state_unsure,
    "recall": _state_recall,
    "cleared": _state_cleared,
    "open": _state_open,
}


def test_open_row_states_partition_the_payload(tmp_path: Path) -> None:
    """The six-state partition classifies every /api/open row exactly
    once, and one seeded session covers every row class of the payload:
    plain open rows, a cleared tombstone row, a plainly adjudicated fact
    (labelled correct), folded judged recalls (correct and incorrect --
    now told apart by their own verdict label), a folded unjudged recall,
    a standalone unanchored person-kind recall, a stale recall row and a
    stale verdict row."""
    session = _make_session(tmp_path)
    store = _store_for(session)

    # (b) cleared-latest tombstone row: record correct, then clear()
    store.record(
        fact_id="P2/sex",
        verdict="correct",
        comment="confirmed",
        person_id="P2",
        fact_kind="person",
    )
    store.clear(fact_id="P2/sex", person_id="P2", fact_kind="person")

    # (b2) plainly adjudicated fact: no recall, so only the labelled row
    # represents it -- the state the summary's "correct" number selects.
    # A warning fact is used because every person vital in this fixture is
    # already represented by a folded recall row (the fold rule keeps one
    # row per export fact).
    warning_fact_id = session.people[2]["warnings"][0]["fact_id"]
    store.record(
        fact_id=warning_fact_id,
        verdict="correct",
        comment="confirmed",
        person_id="P3",
        fact_kind="warning",
    )

    # (c) folded judged-correct: a correct verdict on the export vital,
    # then a live fact-kind recall folding onto it
    store.record(
        fact_id="P1/birth_year",
        verdict="correct",
        comment="confirmed",
        person_id="P1",
        fact_kind="person",
    )
    recall_correct = store.record_recall_fact(
        person_id="P1", field="birth_year", value="1892",
        comment="register variant",
    )

    # (d) folded judged-incorrect: the same shape over another vital
    store.record(
        fact_id="P1/birth_place",
        verdict="incorrect",
        comment="wrong place",
        person_id="P1",
        fact_kind="person",
    )
    recall_incorrect = store.record_recall_fact(
        person_id="P1", field="birth_place", value="Sarata",
        comment="place variant",
    )

    # (e) folded unjudged recall: the export vital carries no verdict
    recall_unjudged = store.record_recall_fact(
        person_id="P3", field="death_year", value="1973",
        comment="register says 1973",
    )

    # (f) standalone person-kind recall, unanchored
    person_recall = store.record_recall_person(
        given="Heinrich", surname="Gruneberg", comment="surname-only lead"
    )

    # (g) fact-kind recall whose person id the export dropped
    recall_missing = store.record_recall_fact(
        person_id="P99", field="birth_year", value="1900",
        comment="person not in this export",
    )

    # (h) stale verdict row: a verdict on a fact id the export dropped
    store.record(
        fact_id="P99/birth_year",
        verdict="incorrect",
        comment="old export had this wrong",
        person_id="P99",
        fact_kind="person",
    )

    # (i) live unsure fact: the reviewer saw the spouse edge but could not
    # decide it.  M066/S01 gives it its own state (never open, never
    # cleared even though the record carries a recorded_at).
    unsure_fact_id = session.relationships[1]["fact_id"]
    store.record(
        fact_id=unsure_fact_id,
        verdict="unsure",
        comment="needs the second marriage record",
        person_id=session.relationships[1]["person_a"],
        fact_kind="relationship",
    )

    payload = session.open_facts_payload()
    rows = payload["rows"]

    # Partition total: every payload row classifies into the seven states.
    for row in rows:
        assert _row_state(row) in OPEN_ROW_STATES, row["fact_id"]

    # MECE: the seven predicates, written independently from the JS
    # partition's elif chain, are mutually exclusive and jointly cover
    # every row -- no row satisfies two, and no row falls through to the
    # unreachable fallback (a row satisfying none of the seven).
    for row in rows:
        hits = [
            state for state, predicate in _ROW_STATE_PREDICATES.items()
            if predicate(row)
        ]
        assert len(hits) == 1, (row["fact_id"], hits)
        assert hits[0] == _row_state(row), row["fact_id"]

    # Each seeded row class lands in its expected state by fact_id; (a)
    # the plain open rows are the export's untouched facts (the
    # relationship and marriage rows asserted here; the warning row
    # among them).
    relationship_fact_id = session.relationships[0]["fact_id"]
    marriage_fact_id = session.marriages[0]["facts"][0]["fact_id"]
    expected_states = {
        recall_correct["fact_id"]: "correct",
        recall_incorrect["fact_id"]: "incorrect",
        warning_fact_id: "correct",
        recall_unjudged["fact_id"]: "recall",
        person_recall["fact_id"]: "recall",
        recall_missing["fact_id"]: "stale",
        "P99/birth_year": "stale",
        "P2/sex": "cleared",
        relationship_fact_id: "open",
        marriage_fact_id: "open",
        unsure_fact_id: "unsure",
    }
    state_by_fact_id = {row["fact_id"]: _row_state(row) for row in rows}
    for fact_id, expected in expected_states.items():
        assert fact_id in state_by_fact_id, fact_id
        assert state_by_fact_id[fact_id] == expected, (fact_id, expected)

    # Folded judged rows now carry the export fact's own polarity label,
    # so the tab can select correct and incorrect facts separately (the
    # capability the Verdict summary's deep links rely on).  The plainly
    # adjudicated row is selectable the same way and is not open work.
    folded_correct = _row_by_fact_id(rows, recall_correct["fact_id"])
    folded_incorrect = _row_by_fact_id(rows, recall_incorrect["fact_id"])
    assert folded_correct["judged"] is True
    assert folded_correct["verdict"] == "correct"
    assert folded_incorrect["judged"] is True
    assert folded_incorrect["verdict"] == "incorrect"
    plain_labelled = _row_by_fact_id(rows, warning_fact_id)
    assert plain_labelled["verdict"] == "correct"
    assert plain_labelled["judged"] is True
    assert plain_labelled["counted"] is False
    assert plain_labelled["kind"] == "warning"

    # The stale rows pin the partition's ordering: the stale verdict row
    # carries store "verdict", a non-null recorded_at and its own verdict
    # label yet classifies "stale" (never "cleared", never "incorrect");
    # the stale recall row carries store "recall" yet classifies "stale"
    # (never "recall").
    stale_verdict = _row_by_fact_id(rows, "P99/birth_year")
    assert stale_verdict["store"] == "verdict"
    assert stale_verdict["recorded_at"] is not None
    assert stale_verdict["verdict"] == "incorrect"
    assert stale_verdict["counted"] is False
    stale_recall = _row_by_fact_id(rows, recall_missing["fact_id"])
    assert stale_recall["store"] == "recall"
    assert stale_recall["counted"] is True

    # The unsure row (M066/S01) is neither open work nor a judgment: it
    # carries its own label, is not counted and is never a polarity.
    unsure_row = _row_by_fact_id(rows, unsure_fact_id)
    assert unsure_row["verdict"] == "unsure"
    assert unsure_row["judged"] is False
    assert unsure_row["counted"] is False
    assert unsure_row["recorded_at"] is not None

    # The seeded session covers every state of the partition.
    assert {_row_state(row) for row in rows} == set(OPEN_ROW_STATES)


def test_only_cleared_rows_carry_restated_recorded_at(tmp_path: Path) -> None:
    """The tombstone invariant, in both directions: among *open-work*
    export-fact rows (store "verdict", counted) a non-null recorded_at
    means the fact's latest record is a cleared tombstone and the row
    restates that tombstone's recorded_at/comment; untouched facts carry
    recorded_at null.  An adjudicated (labelled, not counted) export row
    is the third case: it carries its live verdict's own
    recorded_at/comment and is never reported as a tombstone.  Tombstoning
    a folded recall removes its row entirely -- recalls() drops cleared."""
    session = _make_session(tmp_path)
    store = _store_for(session)

    # plain untouched facts carry recorded_at null (and comment null)
    payload = session.open_facts_payload()
    plain = _row_by_fact_id(payload["rows"], "P1/birth_year")
    assert plain is not None
    assert plain["recorded_at"] is None
    assert plain["comment"] is None

    # record correct then clear: the tombstone is the fact's latest record
    store.record(
        fact_id="P1/birth_year",
        verdict="correct",
        comment="confirmed",
        person_id="P1",
        fact_kind="person",
    )
    cleared = store.clear(
        fact_id="P1/birth_year",
        person_id="P1",
        fact_kind="person",
    )
    latest = store.load()["P1/birth_year"]
    assert latest["verdict"] == "cleared"
    assert latest["recorded_at"] == cleared["recorded_at"]
    assert latest["comment"] == ""

    # the returned open row restates the tombstone's recorded_at/comment
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")
    assert row is not None
    assert row["judged"] is False
    assert row["recorded_at"] is not None
    assert row["recorded_at"] == cleared["recorded_at"]
    assert row["comment"] == ""
    assert _row_state(row) == "cleared"

    # both directions over the whole payload: a counted export-fact row
    # with a non-null recorded_at implies its latest record is the cleared
    # tombstone (and the row restates it); a null recorded_at implies the
    # fact has no record at all; a judged export-fact row restates its live
    # verdict record and is not counted.
    latest_all = store.load()
    export_rows = [
        r for r in payload["rows"]
        if r["store"] == "verdict" and r.get("export_fact_id") is not None
    ]
    assert export_rows
    for r in export_rows:
        rec = latest_all.get(r["fact_id"])
        if r["counted"] is False and r.get("judged") is True:
            assert rec is not None and rec["verdict"] in ("correct", "incorrect")
            assert r["verdict"] == rec["verdict"]
            assert r["recorded_at"] == rec["recorded_at"]
            assert r["comment"] == rec["comment"]
            continue
        if r["recorded_at"] is None:
            assert rec is None, r["fact_id"]
        else:
            assert rec is not None and rec["verdict"] == "cleared", r["fact_id"]
            assert r["recorded_at"] == rec["recorded_at"]
            assert r["comment"] == rec["comment"]

    # a folded recall, then tombstoning the recall: recalls() drops the
    # cleared report and its row vanishes from the payload entirely
    recall = store.record_recall_fact(
        person_id="P1", field="birth_place", value="elsewhere", comment="check"
    )
    payload = session.open_facts_payload()
    assert _row_by_fact_id(payload["rows"], recall["fact_id"]) is not None
    store.clear(
        fact_id=recall["fact_id"],
        person_id=recall["person_id"],
        fact_kind=recall["fact_kind"],
    )
    assert recall["fact_id"] not in store.recalls()
    payload = session.open_facts_payload()
    assert _row_by_fact_id(payload["rows"], recall["fact_id"]) is None
    assert not any(r.get("recall_id") == recall["fact_id"] for r in payload["rows"])
    # the unadjudicated export fact returns to the open set, null dated
    back = _row_by_fact_id(payload["rows"], "P1/birth_place")
    assert back is not None
    assert back["recorded_at"] is None
    assert back["judged"] is False


def test_open_row_states_cross_pin_the_shell_chip_list() -> None:
    """The embedded shell's openRowState() must return exactly the six
    state literals of the Python partition -- the cross-file drift pin
    so the JS partition and the payload mirror move together."""
    start = _SHELL_HTML.index("function openRowState(row)")
    zone = _SHELL_HTML[start : start + _SHELL_HTML[start:].index("\nfunction ")]

    # the quoted state-name literals returned/assigned in the zone
    states = set()
    for statement in zone.split(";"):
        if "return" not in statement:
            continue
        tail = statement[statement.rfind("return"):]
        states.update(re.findall(r'"([a-z-]+)"', tail))
    assert states == set(OPEN_ROW_STATES), (
        "the shell's openRowState() and the Python _row_state() partition "
        "have drifted apart"
    )


def test_api_open_answers_byte_identically_with_a_query_string(open_facts_server):
    """GET /api/open?anything=1 answers byte-identically to the plain
    GET: the route gains no query API -- the M016 chips filter
    client-side, so a query-suffixed unparameterized read must stay
    exactly M013's bytes."""
    srv = open_facts_server
    status_plain, headers_plain, body_plain = _route_get(srv.base + "/api/open")
    status_query, headers_query, body_query = _route_get(
        srv.base + "/api/open?anything=1"
    )
    assert status_plain == status_query == 200
    assert body_query == body_plain
    assert headers_query["Content-Type"] == headers_plain["Content-Type"]



# ---------------------------------------------------------------------------
# Cross-cycle "reviewed" marker (M022 S04 T02): the read path matches each
# current fact's stable key against prior-cycle sidecar records and exposes
# a `reviewed` field {verdict, comment, recorded_at} (or None) on the open,
# relationships and timeline payloads.
# ---------------------------------------------------------------------------


def _seed_reviewed(
    store: review_verdicts.VerdictStore,
    fact_id: str,
    stable_key: str,
    verdict: str = "correct",
    comment: str = "confirmed",
    fact_kind: str = "person",
) -> dict:
    """Seed a sidecar record under a shifted (non-current) fact_id carrying
    an explicit stable key -- the prior-cycle shape: the fact_id is not in
    the current export, but the stable key should match a current fact."""
    return store.record(
        fact_id=fact_id,
        verdict=verdict,
        comment=comment,
        person_id="P1",
        fact_kind=fact_kind,
        stable_key=stable_key,
    )


def test_reviewed_marker_on_open_person_fact(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    rec = _seed_reviewed(
        store,
        "prior/P1/birth_year",
        review_verdicts.stable_fact_key("Wilhelm Gruneberg", "birth_year", "1891"),
        verdict="correct",
        comment="confirmed by reviewer",
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")
    assert row is not None
    assert row["reviewed"] == {
        "verdict": "correct",
        "comment": "confirmed by reviewer",
        "recorded_at": rec["recorded_at"],
    }


def test_reviewed_marker_absent_when_value_changed(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    _seed_reviewed(
        store,
        "prior/P1/birth_year",
        review_verdicts.stable_fact_key("Wilhelm Gruneberg", "birth_year", "1899"),
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")
    assert row is not None
    assert row["reviewed"] is None


def test_reviewed_marker_case_and_whitespace_insensitive(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    rec = _seed_reviewed(
        store,
        "prior/P1/birth_year",
        review_verdicts.stable_fact_key("  WILHELM   GRUNEBERG ", "Birth_Year", "1891"),
        verdict="incorrect",
        comment="wrong value",
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")
    assert row["reviewed"] == {
        "verdict": "incorrect",
        "comment": "wrong value",
        "recorded_at": rec["recorded_at"],
    }


def test_recycled_id_identity_reattaches_the_label_to_its_real_fact(
    tmp_path: Path,
) -> None:
    """M056/S03: an unambiguous cross-cycle identity reattaches the verdict.

    The record is stored under ``P1/birth_year`` but its legacy
    ``stable_key`` names Wilhelm's birth place.  The stored id now holds
    different content, so the pre-S03 read path refused the verdict and
    only flagged the matched fact as ``drifted``.  The S03 resolution
    order resolves the record by that key instead: the label lands on
    ``P1/birth_place`` (judged, not drifted), the recycled id keeps no
    judgment, and the reattachment is reported as its own note so the
    stale sidecar id is never silent.
    """
    session = _make_session(tmp_path)
    store = _store_for(session)
    store.record(
        fact_id="P1/birth_year",
        verdict="correct",
        comment="actually about the place",
        person_id="P1",
        fact_kind="person",
        stable_key=review_verdicts.stable_fact_key(
            "Wilhelm Gruneberg", "birth_place", "Sarata"
        ),
    )
    payload = session.open_facts_payload()
    recycled = _row_by_fact_id(payload["rows"], "P1/birth_year")
    target = _row_by_fact_id(payload["rows"], "P1/birth_place")
    assert recycled is not None
    assert target is not None
    assert recycled["drifted"] is False
    assert recycled["judged"] is False
    assert recycled["verdict"] is None
    # The reattached label is applied to the fact its identity names.
    assert target["drifted"] is False
    assert target["judged"] is True
    assert target["verdict"] == "correct"
    assert target["reviewed"]["verdict"] == "correct"
    codes = [n["code"] for n in payload["notes"]]
    assert codes.count("drifted_verdict_records") == 0
    assert codes.count("reattached_verdict_records") == 1
    assert session.drifted_verdicts() == {}
    assert list(session.reattached_verdicts()) == ["P1/birth_year"]
    assert list(session.resolved_fact_verdicts()) == ["P1/birth_place"]


def test_recycled_id_with_no_resolving_identity_stays_drifted(
    tmp_path: Path,
) -> None:
    """A recycled id whose record carries no usable identity stays refused.

    The stored ``stable_key`` names content the export does not carry, so
    the record resolves nowhere while its id is occupied by different
    content -- the drift note and chip are the only honest report.
    """
    session = _make_session(tmp_path)
    store = _store_for(session)
    store.record(
        fact_id="P1/birth_year",
        verdict="correct",
        comment="some other family's fact",
        person_id="P1",
        fact_kind="person",
        stable_key=review_verdicts.stable_fact_key(
            "Someone Else", "birth_year", "1700"
        ),
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")
    assert row is not None
    assert row["judged"] is False
    assert row["verdict"] is None
    assert list(session.drifted_verdicts()) == ["P1/birth_year"]
    assert list(session.resolved_fact_verdicts()) == []
    codes = [n["code"] for n in payload["notes"]]
    assert codes.count("drifted_verdict_records") == 1
    assert codes.count("reattached_verdict_records") == 0
    assert [n["code"] for n in payload["notes"]].count(
        "drifted_verdict_records"
    ) == 1


def test_drifted_flag_is_false_without_a_drifted_record(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    payload = session.open_facts_payload()
    assert payload["rows"]
    assert all(row["drifted"] is False for row in payload["rows"])


def test_record_without_stable_key_never_matches(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    # A prior-cycle record with no stable_key (pre-change shape) can never
    # match, even though its verdict/comment are present on the stale row.
    store.record(
        fact_id="prior/P1/birth_year",
        verdict="correct",
        comment="no key",
        person_id="P1",
        fact_kind="person",
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")
    assert row is not None
    assert row["reviewed"] is None


def test_missing_sidecar_reviewed_none_everywhere(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    payload = session.open_facts_payload()
    assert payload["rows"], "fixture must produce open rows"
    for row in payload["rows"]:
        assert row["reviewed"] is None
    for row in session.relationships_payload():
        if row["kind"] == "marriage":
            for field in row["fields"]:
                assert field["reviewed"] is None
        else:
            assert row["reviewed"] is None
    timeline = session.timeline_payload()
    for person in timeline["people"]:
        for fact in person["facts"]:
            assert fact["reviewed"] is None
    for rel in timeline["relationships"]:
        assert rel["reviewed"] is None


def test_reviewed_marker_on_relationship_and_marriage(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    rel_rec = _seed_reviewed(
        store,
        "prior/rel/parent-child",
        "jakob brauer / wilhelm gruneberg|parent-child|",
        verdict="correct",
        comment="father link confirmed",
        fact_kind="relationship",
    )
    mar_rec = _seed_reviewed(
        store,
        "prior/marriage/year",
        "anna gruneberg / wilhelm gruneberg|marriage_year|1920",
        verdict="incorrect",
        comment="year wrong",
        fact_kind="marriage",
    )
    rows = session.relationships_payload()
    parent_child = [r for r in rows if r["kind"] == "parent-child"]
    assert parent_child, "fixture must carry a parent-child relationship"
    assert parent_child[0]["reviewed"] == {
        "verdict": "correct",
        "comment": "father link confirmed",
        "recorded_at": rel_rec["recorded_at"],
    }
    marriage = [r for r in rows if r["kind"] == "marriage"]
    assert marriage, "fixture must carry a marriage"
    year_field = [f for f in marriage[0]["fields"] if f["field"] == "marriage_year"]
    assert year_field, "fixture must carry marriage_year"
    assert year_field[0]["reviewed"] == {
        "verdict": "incorrect",
        "comment": "year wrong",
        "recorded_at": mar_rec["recorded_at"],
    }


def test_reviewed_marker_on_timeline(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    rec = _seed_reviewed(
        store,
        "prior/P1/birth_year",
        "wilhelm gruneberg|birth_year|1891",
        verdict="correct",
        comment="confirmed",
    )
    rel_rec = _seed_reviewed(
        store,
        "prior/rel/parent-child",
        "jakob brauer / wilhelm gruneberg|parent-child|",
        verdict="correct",
        comment="father link",
        fact_kind="relationship",
    )
    timeline = session.timeline_payload()
    wilhelm = [p for p in timeline["people"] if p["name"] == "Wilhelm Gruneberg"]
    assert wilhelm, "fixture must carry Wilhelm"
    birth_year = [f for f in wilhelm[0]["facts"] if f["field"] == "birth_year"]
    assert birth_year, "fixture must carry Wilhelm's birth_year"
    assert birth_year[0]["reviewed"] == {
        "verdict": "correct",
        "comment": "confirmed",
        "recorded_at": rec["recorded_at"],
    }
    parent_child = [r for r in timeline["relationships"] if r["type"] == "parent-child"]
    assert parent_child, "fixture must carry a parent-child relationship"
    assert parent_child[0]["reviewed"] == {
        "verdict": "correct",
        "comment": "father link",
        "recorded_at": rel_rec["recorded_at"],
    }
