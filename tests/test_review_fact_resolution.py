"""Stable-fact resolution order on the review explorer read path (M056/S03).

A re-crawl renumbers the in-run ``P<n>`` person handles, so every
``fact_id`` built from them recycles (D150).  The review index exports a
cross-crawl ``stable_fact_id`` beside each fact (D151) and the sidecar
persists it, but before S03 the explorer read path still keyed verdicts by
``fact_id``: a verdict recorded in crawl A silently stopped applying in
crawl B until an operator ran the re-anchor script.

This module pins the resolution order the read path now applies, strongest
identity first:

1. the stored ``stable_fact_id`` when it names exactly one current fact;
2. the record's own ``fact_id`` when it is drift-safe (the id exists and
   its content still matches the stored legacy key, or the record carries
   no key at all);
3. the stored legacy ``stable_key`` when it names exactly one current fact.

An identity that names more than one current fact is never used (INV-02:
picking between two real people is worse than leaving the label
unattached), and an identity naming none falls through to the next tier.
A record that resolves nowhere keeps the pre-S03 shape: a genuine gap (the
fact is gone) stays a stale, clearable row, while a recycled id carrying
different content is refused as drift (INV-03: the check rejects the
verdict, never the fact or the person).

Every fixture is synthetic (INV-05); every test is offline.
"""

from __future__ import annotations

import http.client
import json
import threading
import types
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from odessa_tool import review_verdicts
from odessa_tool.review_explorer import ReviewSession, build_server


# ---------------------------------------------------------------------------
# A synthetic export with four identity shapes.
# ---------------------------------------------------------------------------

ANN_BIRTH_YEAR_ID = "s_ann/birth_year"
ANN_BIRTH_PLACE_ID = "s_ann/birth_place"
CORA_BIRTH_YEAR_ID = "s_cora/birth_year"
DORA_BIRTH_YEAR_ID = "s_dora/birth_year"
REL_STABLE_ID = "rel/parent-child/s_jak/s_ann/abc123def456"
MARRIAGE_STABLE_ID = "marriage/s_ann/s_cora/marriage_year"


def _build_index() -> dict:
    """Four people:

    - P0 Jakob Eff, P1 Ann Bee, P2 Cora Dee -- distinct, each with facts
      carrying a unique cross-crawl ``stable_fact_id``;
    - P3 and P4 both "Dora Eee" with the same stated birth year and the
      same stamped ``stable_id`` -- the INV-02 residual duplicate, where
      both the ``stable_fact_id`` and the legacy ``stable_key`` name two
      current facts and therefore must never be auto-picked.

    Plus one parent-child relationship and one recorded marriage, so the
    Relationships tab's re-keyed view is covered too.
    """

    def person(person_id, given, surname, stable_id, facts):
        return {
            "id": person_id,
            "stable_id": stable_id,
            "primary_given": given,
            "primary_surname": surname,
            "given_names": [],
            "surnames": [],
            "facts": [
                {
                    "fact_id": f"{person_id}/{field}",
                    "stable_fact_id": f"{stable_id}/{field}",
                    "field": field,
                    "value": value,
                }
                for field, value in facts
            ],
            "warnings": [],
        }

    return {
        "schema_version": 1,
        "subject": {"given": "Ann", "surname": "Bee"},
        "documents_dir": "fact_resolution_documents",
        "people": [
            person("P0", "Jakob", "Eff", "s_jak", [("death_year", "1972")]),
            person(
                "P1", "Ann", "Bee", "s_ann",
                [("birth_year", "1900"), ("birth_place", "Sarata")],
            ),
            person("P2", "Cora", "Dee", "s_cora", [("birth_year", "1910")]),
            person("P3", "Dora", "Eee", "s_dora", [("birth_year", "1880")]),
            person("P4", "Dora", "Eee", "s_dora", [("birth_year", "1880")]),
        ],
        "relationships": [
            {
                "fact_id": "rel/parent-child/P0/P1/abc123def456",
                "stable_fact_id": REL_STABLE_ID,
                "type": "parent-child",
                "person_a": "P0",
                "person_a_name": "Jakob Eff",
                "person_b": "P1",
                "person_b_name": "Ann Bee",
                "confidence": 0.9,
                "evidence": {
                    "document_url": "https://example.invalid/docs/register.txt",
                    "evidence_text": "father: Jakob Eff",
                    "pattern_name": "father_row",
                },
            },
        ],
        "marriages": [
            {
                "person_a": "P1",
                "person_a_name": "Ann Bee",
                "person_b": "P2",
                "person_b_name": "Cora Dee",
                "facts": [
                    {
                        "fact_id": "marriage/P1/P2/marriage_year",
                        "stable_fact_id": MARRIAGE_STABLE_ID,
                        "field": "marriage_year",
                        "value": "1920",
                    },
                ],
            },
        ],
        "documents": [],
    }


def _make_session(tmp_path: Path) -> tuple[ReviewSession, Path]:
    index_path = tmp_path / "fact_resolution_review.json"
    index_path.write_text(json.dumps(_build_index()), encoding="utf-8")
    return ReviewSession.load(index_path), index_path


def _store(session: ReviewSession) -> review_verdicts.VerdictStore:
    return review_verdicts.VerdictStore.for_index(session.index_path)


def _row(rows: list[dict], fact_id: str) -> dict:
    for row in rows:
        if row.get("fact_id") == fact_id:
            return row
    raise AssertionError(f"no row for fact_id {fact_id!r}")


def _note_codes(payload: dict) -> list[str]:
    return [note["code"] for note in payload["notes"]]


# ---------------------------------------------------------------------------
# Tier 1: the stable_fact_id reattaches a renumbered verdict.
# ---------------------------------------------------------------------------


def test_stable_fact_id_reattaches_a_verdict_across_a_renumber(
    tmp_path: Path,
) -> None:
    """A verdict stored under a gone ``P<n>`` id reattaches by its stable id.

    This is the S03 demo's read-path half: no operator step, no re-anchor
    run -- the record's cross-crawl identity names exactly one current fact,
    so the explorer applies the judgment there and keys it by the current
    id in every payload.
    """
    session, _ = _make_session(tmp_path)
    store = _store(session)
    rec = store.record(
        fact_id="P9/birth_year",  # a prior crawl's handle: not in this export
        verdict="correct",
        comment="confirmed by reviewer",
        person_id="P9",
        fact_kind="person",
        stable_fact_id=ANN_BIRTH_YEAR_ID,
        stable_key=review_verdicts.stable_fact_key(
            "Ann Bee", "birth_year", "1900"
        ),
    )

    # The effective view is keyed by the CURRENT fact id, not the stored one.
    assert session.resolved_fact_verdicts() == {"P1/birth_year": rec}
    assert list(session.reattached_verdicts()) == ["P9/birth_year"]
    assert session.drifted_verdicts() == {}

    # It survives every payload that consumes the effective view.
    open_payload = session.open_facts_payload()
    row = _row(open_payload["rows"], "P1/birth_year")
    assert row["judged"] is True
    assert row["verdict"] == "correct"
    assert row["stale"] is False
    assert row["reviewed"] == {
        "verdict": "correct",
        "comment": "confirmed by reviewer",
        "recorded_at": rec["recorded_at"],
    }
    assert _note_codes(open_payload).count("reattached_verdict_records") == 1
    assert _note_codes(open_payload).count("drifted_verdict_records") == 0
    # The gone id is not a stale row: it reattached, so nothing is orphaned.
    assert not [r for r in open_payload["rows"] if r["fact_id"] == "P9/birth_year"]

    timeline = session.timeline_payload()
    ann = [p for p in timeline["people"] if p["name"] == "Ann Bee"][0]
    birth_year = [f for f in ann["facts"] if f["field"] == "birth_year"][0]
    assert birth_year["verdict"] == rec

    summary = session.verdict_summary_payload()
    assert summary["kinds"]["person"]["correct"] == 1
    judged_ids = [row["fact_id"] for row in summary["judged"]]
    assert judged_ids == ["P1/birth_year"]
    assert summary["judged"][0]["stale"] is False


# ---------------------------------------------------------------------------
# Tier 2: a drift-safe fact_id is kept (byte-identical to pre-S03).
# ---------------------------------------------------------------------------


def test_drift_safe_fact_id_is_kept(tmp_path: Path) -> None:
    """A keyless legacy record, or one whose key still agrees, keeps its id.

    Nothing changed for the drift-safe shapes already pinned by
    ``tests/test_review_cross_cycle.py``: the id exists, its content still
    matches the stored key (or no key was ever written), so the verdict is
    applied under that same id and reported as neither reattached nor
    drifted.
    """
    session, _ = _make_session(tmp_path)
    store = _store(session)
    keyed = store.record(
        fact_id="P1/birth_year",
        verdict="correct",
        comment="same content",
        person_id="P1",
        fact_kind="person",
        stable_key=review_verdicts.stable_fact_key(
            "Ann Bee", "birth_year", "1900"
        ),
    )
    keyless = store.record(
        fact_id="P1/birth_place",
        verdict="incorrect",
        comment="pre-M048 shape",
        person_id="P1",
        fact_kind="person",
    )

    assert session.resolved_fact_verdicts() == {
        "P1/birth_year": keyed,
        "P1/birth_place": keyless,
    }
    assert session.reattached_verdicts() == {}
    assert session.drifted_verdicts() == {}
    assert session.open_facts_payload()["notes"] == []


# ---------------------------------------------------------------------------
# Tier 3: an unambiguous legacy stable_key reattaches.
# ---------------------------------------------------------------------------


def test_unambiguous_stable_key_reattaches_a_recycled_id(tmp_path: Path) -> None:
    """The legacy key still binds when the id was recycled for other content.

    The record is stored under ``P1/birth_year`` (now Ann's birth year) but
    its key names Cora's birth year.  Tier 2 refuses the id (the content
    disagrees), tier 3 finds exactly one current fact, so the label lands on
    ``P2/birth_year`` and the recycled id stays unjudged.
    """
    session, _ = _make_session(tmp_path)
    store = _store(session)
    rec = store.record(
        fact_id="P1/birth_year",
        verdict="incorrect",
        comment="Cora's year is wrong",
        person_id="P1",
        fact_kind="person",
        stable_key=review_verdicts.stable_fact_key(
            "  CORA   DEE ", "Birth_Year", "1910"
        ),
    )

    assert session.resolved_fact_verdicts() == {"P2/birth_year": rec}
    assert list(session.reattached_verdicts()) == ["P1/birth_year"]
    assert session.drifted_verdicts() == {}

    open_payload = session.open_facts_payload()
    recycled = _row(open_payload["rows"], "P1/birth_year")
    target = _row(open_payload["rows"], "P2/birth_year")
    assert recycled["judged"] is False
    assert recycled["verdict"] is None
    assert target["judged"] is True
    assert target["verdict"] == "incorrect"
    assert _note_codes(open_payload).count("reattached_verdict_records") == 1


# ---------------------------------------------------------------------------
# Ambiguity is never auto-picked (INV-02).
# ---------------------------------------------------------------------------


def test_ambiguous_stable_key_never_attaches_a_label(tmp_path: Path) -> None:
    """Two current facts share the identity: the label attaches to neither.

    P3 and P4 are the same-named residual duplicate with identical stated
    data, so the legacy key names two people.  Picking one would apply a
    judgment to the wrong person, so the record resolves nowhere and stays
    clearable.
    """
    session, _ = _make_session(tmp_path)
    store = _store(session)
    rec = store.record(
        fact_id="prior/dora/birth_year",  # gone id: nothing was recycled into it
        verdict="correct",
        comment="which Dora?",
        person_id="P3",
        fact_kind="person",
        stable_key=review_verdicts.stable_fact_key(
            "Dora Eee", "birth_year", "1880"
        ),
    )

    # The record is not applied to either Dora; it stays a ledger entry under
    # its own gone id (the stale-row shape), never attached to a guess.
    assert session.resolved_fact_verdicts() == {"prior/dora/birth_year": rec}
    assert session.reattached_verdicts() == {}
    assert session.drifted_verdicts() == {}

    open_payload = session.open_facts_payload()
    for fact_id in ("P3/birth_year", "P4/birth_year"):
        row = _row(open_payload["rows"], fact_id)
        assert row["judged"] is False
        assert row["verdict"] is None
        assert row["reviewed"] is None
    # The unresolved record is honest work, not a lost label: still a stale
    # row (the fact is gone) and still clearable through the store.
    stale = _row(open_payload["rows"], "prior/dora/birth_year")
    assert stale["stale"] is True
    assert session.verdict_source_records("prior/dora/birth_year")


def test_ambiguous_stable_fact_id_never_attaches_a_label(tmp_path: Path) -> None:
    """The stronger identity is ambiguous too: still no auto-pick."""
    session, _ = _make_session(tmp_path)
    store = _store(session)
    store.record(
        fact_id="prior/dora/birth_year",
        verdict="correct",
        comment="which Dora?",
        person_id="P3",
        fact_kind="person",
        stable_fact_id=DORA_BIRTH_YEAR_ID,  # names P3 and P4
    )

    # Neither Dora current fact is adjudicated: the ambiguous identity is
    # never picked, so the record stays unattached under its gone id.
    assert list(session.resolved_fact_verdicts()) == ["prior/dora/birth_year"]
    open_payload = session.open_facts_payload()
    for fact_id in ("P3/birth_year", "P4/birth_year"):
        row = _row(open_payload["rows"], fact_id)
        assert row["judged"] is False
        assert row["reviewed"] is None


def test_ambiguous_identity_is_never_used_for_a_reviewed_marker(
    tmp_path: Path,
) -> None:
    """The "reviewed" badge uses the same order and the same refusal."""
    session, _ = _make_session(tmp_path)
    store = _store(session)
    store.record(
        fact_id="prior/dora/birth_year",
        verdict="correct",
        comment="unattachable",
        person_id="P3",
        fact_kind="person",
        stable_fact_id=DORA_BIRTH_YEAR_ID,
        stable_key=review_verdicts.stable_fact_key(
            "Dora Eee", "birth_year", "1880"
        ),
    )
    open_payload = session.open_facts_payload()
    for fact_id in ("P3/birth_year", "P4/birth_year"):
        assert _row(open_payload["rows"], fact_id)["reviewed"] is None


# ---------------------------------------------------------------------------
# The order matters: strongest identity first.
# ---------------------------------------------------------------------------


def test_stable_fact_id_outranks_a_drift_safe_fact_id(tmp_path: Path) -> None:
    """Tier 1 wins over tier 2 even when the stored id is drift-safe.

    The record carries no legacy key, so its stored ``P1/birth_year`` would
    be kept by tier 2; its stable id names Cora's fact, and the strongest
    identity decides.
    """
    session, _ = _make_session(tmp_path)
    store = _store(session)
    store.record(
        fact_id="P1/birth_year",
        verdict="incorrect",
        comment="named by the stable id",
        person_id="P1",
        fact_kind="person",
        stable_fact_id=CORA_BIRTH_YEAR_ID,
    )
    assert list(session.resolved_fact_verdicts()) == ["P2/birth_year"]
    open_payload = session.open_facts_payload()
    assert _row(open_payload["rows"], "P1/birth_year")["judged"] is False
    assert _row(open_payload["rows"], "P2/birth_year")["judged"] is True


def test_newest_record_wins_when_two_records_name_the_same_fact(
    tmp_path: Path,
) -> None:
    """Two stored records resolving to one current fact: newest recorded_at.

    Ties break by stored ``fact_id`` ascending -- the same rule the
    reviewed-marker map and ``_pick_newest_recall`` use, so the payloads
    never disagree about which judgment is live.
    """
    session, _ = _make_session(tmp_path)
    store_path = review_verdicts.store_path_for_index(session.index_path)

    def record(fact_id: str, recorded_at: str, comment: str) -> str:
        return json.dumps({
            "schema_version": review_verdicts.VERDICT_SCHEMA_VERSION,
            "fact_id": fact_id,
            "verdict": "correct",
            "comment": comment,
            "person_id": "P1",
            "fact_kind": "person",
            "stable_fact_id": ANN_BIRTH_YEAR_ID,
            "recorded_at": recorded_at,
        })

    store_path.write_text(
        "\n".join([
            record("a/old", "2026-01-01T00:00:00+00:00", "older"),
            record("b/new", "2026-02-01T00:00:00+00:00", "newer"),
        ]) + "\n",
        encoding="utf-8",
    )
    resolved = session.resolved_fact_verdicts()
    assert list(resolved) == ["P1/birth_year"]
    assert resolved["P1/birth_year"]["comment"] == "newer"

    # Same instant: the smaller stored fact_id wins (deterministic tie).
    store_path.write_text(
        "\n".join([
            record("b/tie", "2026-03-01T00:00:00+00:00", "from b"),
            record("a/tie", "2026-03-01T00:00:00+00:00", "from a"),
        ]) + "\n",
        encoding="utf-8",
    )
    assert session.resolved_fact_verdicts()["P1/birth_year"]["comment"] == "from a"


# ---------------------------------------------------------------------------
# Reviewed marker: stable_fact_id first, then the legacy key.
# ---------------------------------------------------------------------------


def test_reviewed_marker_uses_the_stable_fact_id(tmp_path: Path) -> None:
    """A record that carries only the stable id still marks the fact.

    Pre-S03 the badge was drawn from the legacy key alone, so a record with
    no key showed nothing even though its cross-crawl identity named the
    fact exactly.
    """
    session, _ = _make_session(tmp_path)
    store = _store(session)
    rec = store.record(
        fact_id="prior/ann/birth_place",
        verdict="correct",
        comment="place confirmed",
        person_id="P1",
        fact_kind="person",
        stable_fact_id=ANN_BIRTH_PLACE_ID,
    )
    open_payload = session.open_facts_payload()
    assert _row(open_payload["rows"], "P1/birth_place")["reviewed"] == {
        "verdict": "correct",
        "comment": "place confirmed",
        "recorded_at": rec["recorded_at"],
    }


def test_relationships_payload_consumes_the_rekeyed_view(tmp_path: Path) -> None:
    """The relationship and marriage rows reattach by the same order."""
    session, _ = _make_session(tmp_path)
    store = _store(session)
    rel_rec = store.record(
        fact_id="rel/parent-child/P7/P8/abc123def456",  # a prior crawl's id
        verdict="correct",
        comment="father link confirmed",
        person_id="P0",
        fact_kind="relationship",
        stable_fact_id=REL_STABLE_ID,
    )
    marriage_rec = store.record(
        fact_id="marriage/P2/P1/marriage_year",  # prior crawl's endpoint order
        verdict="incorrect",
        comment="year wrong",
        person_id="P2",
        fact_kind="marriage",
        stable_fact_id=MARRIAGE_STABLE_ID,
    )

    rows = session.relationships_payload()
    parent_child = [r for r in rows if r["kind"] == "parent-child"]
    assert len(parent_child) == 1
    assert parent_child[0]["verdict"] == rel_rec
    marriage = [r for r in rows if r["kind"] == "marriage"]
    assert len(marriage) == 1
    year_field = [f for f in marriage[0]["fields"] if f["field"] == "marriage_year"]
    assert year_field[0]["verdict"] == marriage_rec
    assert len(session.reattached_verdicts()) == 2


# ---------------------------------------------------------------------------
# Genuinely gone facts stay stale, clearable, and counted.
# ---------------------------------------------------------------------------


def test_gone_fact_keeps_a_stale_row_and_the_ledger_count(tmp_path: Path) -> None:
    """No fact carries the id: nothing was recycled, so the record is kept.

    The stale row is the honest report and the summary still counts the
    ledger entry (``stale: true``), exactly as before S03.
    """
    session, _ = _make_session(tmp_path)
    store = _store(session)
    rec = store.record(
        fact_id="P9/birth_year",
        verdict="correct",
        comment="fact now gone",
        person_id="P9",
        fact_kind="person",
    )
    assert session.resolved_fact_verdicts() == {"P9/birth_year": rec}
    assert session.drifted_verdicts() == {}

    open_payload = session.open_facts_payload()
    stale = _row(open_payload["rows"], "P9/birth_year")
    assert stale["stale"] is True
    assert stale["verdict"] == "correct"

    summary = session.verdict_summary_payload()
    assert summary["kinds"]["person"]["correct"] == 1
    assert [row["fact_id"] for row in summary["judged"]] == ["P9/birth_year"]
    assert summary["judged"][0]["stale"] is True


# ---------------------------------------------------------------------------
# Clearing a reattached verdict clears the stored (source) record.
# ---------------------------------------------------------------------------


@contextmanager
def _serve(index_path: Path):
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(
        target=httpd.serve_forever, name="fact-resolution-explorer", daemon=True
    )
    worker.start()
    try:
        yield types.SimpleNamespace(base=f"http://127.0.0.1:{port}", port=port)
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


def _delete(port: int, path: str) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("DELETE", path, headers={"Host": f"127.0.0.1:{port}"})
        response = conn.getresponse()
        return response.status, json.loads(response.read().decode("utf-8"))
    finally:
        conn.close()


def test_delete_on_a_reattached_fact_clears_the_stale_source_record(
    tmp_path: Path,
) -> None:
    """The reviewer's clear must win over the stale stored id.

    The live record sits under a prior crawl's id; a tombstone on the
    current id alone would leave the reattached label in force, so the
    route clears every stored record that applies to the fact.
    """
    session, index_path = _make_session(tmp_path)
    store = _store(session)
    store.record(
        fact_id="P9/birth_year",
        verdict="correct",
        comment="reattached",
        person_id="P9",
        fact_kind="person",
        stable_fact_id=ANN_BIRTH_YEAR_ID,
    )
    assert "P1/birth_year" in session.resolved_fact_verdicts()

    with _serve(index_path) as served:
        encoded = urllib.parse.quote("P1/birth_year", safe="")
        status, body = _delete(served.port, f"/api/verdicts/{encoded}")
    assert status == 200
    assert body == {"fact_id": "P1/birth_year", "verdict": None}

    refreshed = ReviewSession.load(index_path)
    assert refreshed.resolved_fact_verdicts() == {}
    row = _row(refreshed.open_facts_payload()["rows"], "P1/birth_year")
    assert row["judged"] is False
    assert row["verdict"] is None


def test_malformed_identity_fields_degrade_instead_of_crashing(
    tmp_path: Path,
) -> None:
    """A hand-edited sidecar line with a non-string identity is survivable.

    ``load()`` only validates ``fact_id``, so a non-string identity can
    reach the read path.  It must degrade to "no identity" for that tier
    (the record still resolves by its drift-safe id here) instead of
    raising out of every payload render.  A junk legacy ``stable_key``
    stays fail-closed: it is not comparable evidence, so the record is
    refused as drift rather than applied on a fabricated match.
    """
    session, _ = _make_session(tmp_path)
    store_path = review_verdicts.store_path_for_index(session.index_path)
    base = {
        "schema_version": review_verdicts.VERDICT_SCHEMA_VERSION,
        "fact_id": "P1/birth_year",
        "verdict": "correct",
        "comment": "hand edited",
        "person_id": "P1",
        "fact_kind": "person",
        "recorded_at": "2026-01-01T00:00:00+00:00",
    }
    store_path.write_text(
        json.dumps({**base, "stable_fact_id": {"not": "a string"}}) + "\n",
        encoding="utf-8",
    )
    assert list(session.resolved_fact_verdicts()) == ["P1/birth_year"]
    assert session.open_facts_payload()["rows"]
    assert session.timeline_payload()["people"]
    assert session.relationships_payload()
    assert session.verdict_summary_payload()["kinds"]["person"]["correct"] == 1

    # A junk stable_key is not usable evidence: the record is refused and
    # reported as drift, never applied on a fabricated match.
    store_path.write_text(
        json.dumps({**base, "stable_key": 7}) + "\n", encoding="utf-8"
    )
    assert session.resolved_fact_verdicts() == {}
    assert list(session.drifted_verdicts()) == ["P1/birth_year"]
    assert session.open_facts_payload()["rows"]


def test_delete_of_an_unknown_id_still_answers_400(tmp_path: Path) -> None:
    """The widened clear path never accepts an id that names nothing."""
    session, index_path = _make_session(tmp_path)
    assert session.verdicts is not None
    with _serve(index_path) as served:
        encoded = urllib.parse.quote("P99/unknown", safe="")
        status, body = _delete(served.port, f"/api/verdicts/{encoded}")
    assert status == 400
    assert "unknown fact_id" in body["error"]


def test_get_api_verdicts_serves_the_rekeyed_view(tmp_path: Path) -> None:
    """``GET /api/verdicts`` answers the same current-id-keyed map."""
    session, index_path = _make_session(tmp_path)
    store = _store(session)
    rec = store.record(
        fact_id="P9/birth_year",
        verdict="correct",
        comment="reattached over HTTP",
        person_id="P9",
        fact_kind="person",
        stable_fact_id=ANN_BIRTH_YEAR_ID,
    )
    with _serve(index_path) as served:
        with urllib.request.urlopen(
            served.base + "/api/verdicts", timeout=10
        ) as response:
            served_view = json.loads(response.read().decode("utf-8"))
    assert list(served_view) == ["P1/birth_year"]
    assert served_view["P1/birth_year"]["comment"] == rec["comment"]
    # The record body is passed through verbatim: its own stored id remains
    # the provenance of where the judgment was written.
    assert served_view["P1/birth_year"]["fact_id"] == "P9/birth_year"
