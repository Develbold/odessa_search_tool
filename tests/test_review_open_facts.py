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
from odessa_tool.review_explorer import ReviewSession, build_server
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
    assert row["recorded_at"] is None
    assert row["comment"] is None


def test_correct_disposes_plain_row(tmp_path: Path) -> None:
    session = _make_session(tmp_path)
    store = _store_for(session)
    store.record(
        fact_id="P1/birth_year",
        verdict="correct",
        comment="confirmed",
        person_id="P1",
        fact_kind="person",
    )
    payload = session.open_facts_payload()
    assert _row_by_fact_id(payload["rows"], "P1/birth_year") is None


def test_incorrect_disposes_plain_row(tmp_path: Path) -> None:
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
    assert _row_by_fact_id(payload["rows"], "P1/birth_year") is None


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
    assert _rows_by_export_fact_id(payload["rows"], "P1/birth_year") == []
    assert _row_by_fact_id(payload["rows"], "P1/birth_year") is None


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
    assert _row_by_fact_id(payload["rows"], "P1/birth_year") is None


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

    # folded row now carries judged=true, but the report is still represented
    _, _, after_verdict = _route_json(srv.base + "/api/open")
    folded = _rows_by_export_fact_id(after_verdict["rows"], "P1/birth_year")
    assert len(folded) == 1
    assert folded[0]["judged"] is True

    # clear the recall via the existing DELETE route
    encoded_id = recall_id.replace("/", "%2F")
    status, _headers, _ = _route_raw(srv.port, "DELETE", f"/api/recalls/{encoded_id}")
    assert status == 200

    # with the recall tombstoned and the fact judged correct, the row is gone
    _, _, after_delete = _route_json(srv.base + "/api/open")
    assert _row_by_fact_id(after_delete["rows"], "P1/birth_year") is None
    assert _rows_by_export_fact_id(after_delete["rows"], "P1/birth_year") == []

