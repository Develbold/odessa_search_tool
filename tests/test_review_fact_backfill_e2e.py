"""The M056/S03 demo, end to end over synthetic exports.

Three claims, exercised through the real surfaces (the explorer read path,
the offline backfill script and the HTTP write route -- never mocks):

(a) a label recorded in crawl A **reattaches** to the same fact in crawl B
    after the ``P<n>`` handles were renumbered, because the record's
    ``stable_fact_id`` names exactly one current fact;
(b) a **legacy** label that carries no cross-crawl identity at all is
    unresolvable from the current index, but a backup export snapshot of
    crawl A still holds its old ``fact_id`` with the identity that fact
    carried -- the backfill rebuilds it and reattaches the label via the
    S01 two-line contract (source tombstone + live target record), and the
    reattached label then survives a *third* crawl automatically;
(c) a **genuinely gone** fact stays a ``stale`` row in
    ``open_facts_payload()``, is not resurrected by the snapshot (its
    identity names no current fact), and stays clearable through
    ``DELETE /api/verdicts/<id>``.

Every export is synthetic (INV-05: the Gruneberg/Brauer pool already used
by the migration tests, no real family data); every test is offline.
"""

from __future__ import annotations

import http.client
import json
import threading
import types
import urllib.parse
from contextlib import contextmanager
from pathlib import Path

from odessa_tool import review_verdicts
from odessa_tool.review_explorer import ReviewSession, build_server
from scripts import backfill_verdicts_from_snapshot as backfill
from scripts.backfill_verdicts_from_snapshot import EXIT_OK, main

STABLE_WILHELM = "a" * 40
STABLE_ANNA = "b" * 40

#: The review index keeps its filename across a re-crawl, which is exactly
#: why the verdict sidecar beside it outlives the ``P<n>`` handles inside it.
BASE = "GruneWoltdamm_Wilhelm_review.json"


# ---------------------------------------------------------------------------
# One synthetic review export, parameterised by the crawl's P<n> handles.
# ---------------------------------------------------------------------------


def _index(
    *,
    wilhelm_id: str,
    anna_id: str,
    wilhelm_value: str = "1895",
    anna_value: str = "1901",
    wilhelm_death_year: str | None = None,
    explicit_stable_fact_ids: bool = True,
) -> dict:
    """One crawl's schema_version 1 review export.

    Wilhelm and Anna keep the same name and stated birth data across the
    crawls -- so the path-independent ``stable_id`` (and each fact's
    ``stable_fact_id``) is identical -- while the ``fact_id`` prefixes
    change with the renumbered handles.  ``wilhelm_death_year`` lets crawl
    A carry a fact that crawl B drops (the genuinely-gone case).
    """

    def fact(person_id: str, stable_id: str, field: str, value: str) -> dict:
        entry = {
            "fact_id": f"{person_id}/{field}",
            "field": field,
            "value": value,
        }
        if explicit_stable_fact_ids:
            entry["stable_fact_id"] = f"{stable_id}/{field}"
        return entry

    wilhelm_facts = [
        fact(wilhelm_id, STABLE_WILHELM, "birth_year", wilhelm_value)
    ]
    if wilhelm_death_year is not None:
        wilhelm_facts.append(
            fact(wilhelm_id, STABLE_WILHELM, "death_year", wilhelm_death_year)
        )
    return {
        "schema_version": 1,
        "documents_dir": "documents",
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "people": [
            {
                "id": wilhelm_id,
                "stable_id": STABLE_WILHELM,
                "primary_given": "Wilhelm",
                "primary_surname": "Gruneberg",
                "given_names": [],
                "surnames": [],
                "facts": wilhelm_facts,
                "warnings": [],
            },
            {
                "id": anna_id,
                "stable_id": STABLE_ANNA,
                "primary_given": "Anna",
                "primary_surname": "Brauer",
                "given_names": [],
                "surnames": [],
                "facts": [fact(anna_id, STABLE_ANNA, "birth_year", anna_value)],
                "warnings": [],
            },
        ],
        "relationships": [],
        "marriages": [],
        "documents": [],
    }


def _crawl_a(**kwargs) -> dict:
    return _index(wilhelm_id="P1", anna_id="P2", **kwargs)


def _crawl_b(**kwargs) -> dict:
    """The re-crawl: same people and content, new in-run handles."""
    return _index(wilhelm_id="P7", anna_id="P8", **kwargs)


def _live_export_path(tmp_path: Path) -> Path:
    return tmp_path / "odessa_results" / BASE


def _write_live_export(tmp_path: Path, index: dict) -> Path:
    path = _live_export_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(index), encoding="utf-8")
    return path


def _write_snapshot(tmp_path: Path, index: dict) -> Path:
    path = tmp_path / "backups" / BASE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(index), encoding="utf-8")
    return path


def _start_crawl(tmp_path: Path, index: dict) -> tuple[Path, review_verdicts.VerdictStore]:
    """Write crawl A's export and open the sidecar a reviewer would write."""
    live = _write_live_export(tmp_path, index)
    return live, review_verdicts.VerdictStore.for_index(live)


def _row(rows: list[dict], fact_id: str) -> dict:
    for row in rows:
        if row.get("fact_id") == fact_id:
            return row
    raise AssertionError(f"no row for fact_id {fact_id!r}")


def _rows_for(rows: list[dict], fact_id: str) -> list[dict]:
    return [row for row in rows if row.get("fact_id") == fact_id]


def _note_codes(payload: dict) -> list[str]:
    return [note["code"] for note in payload["notes"]]


# ---------------------------------------------------------------------------
# (a) A label reattaches after a renumber -- no operator step.
# ---------------------------------------------------------------------------


def test_label_recorded_in_crawl_a_reattaches_in_crawl_b(tmp_path: Path) -> None:
    """The S03 demo's read-path half over two synthetic exports."""
    live, store = _start_crawl(tmp_path, _crawl_a())
    rec = store.record(
        fact_id="P1/birth_year",
        verdict="correct",
        comment="year confirmed against the register",
        person_id="P1",
        fact_kind="person",
        stable_fact_id=f"{STABLE_WILHELM}/birth_year",
        stable_key=review_verdicts.stable_fact_key(
            "Wilhelm Gruneberg", "birth_year", "1895"
        ),
    )

    # The re-crawl overwrites the same index filename; the sidecar stays.
    _write_live_export(tmp_path, _crawl_b())
    session = ReviewSession.load(live)

    # Keyed by the CURRENT fact id, and reported as reattached (the
    # sidecar's own id is stale but the review is not lost).
    assert session.resolved_fact_verdicts() == {"P7/birth_year": rec}
    assert list(session.reattached_verdicts()) == ["P1/birth_year"]
    assert session.drifted_verdicts() == {}

    payload = session.open_facts_payload()
    row = _row(payload["rows"], "P7/birth_year")
    assert row["judged"] is True
    assert row["verdict"] == "correct"
    assert row["stale"] is False
    # Nothing is left orphaned under the old handle.
    assert _rows_for(payload["rows"], "P1/birth_year") == []
    assert _note_codes(payload).count("reattached_verdict_records") == 1
    assert _note_codes(payload).count("drifted_verdict_records") == 0

    timeline = session.timeline_payload()
    wilhelm = [p for p in timeline["people"] if p["name"] == "Wilhelm Gruneberg"][0]
    birth_year = [f for f in wilhelm["facts"] if f["field"] == "birth_year"][0]
    assert birth_year["verdict"] == rec

    summary = session.verdict_summary_payload()
    assert [entry["fact_id"] for entry in summary["judged"]] == ["P7/birth_year"]
    assert summary["judged"][0]["stale"] is False


# ---------------------------------------------------------------------------
# (b) A legacy label is backfilled from a snapshot, then reattaches.
# ---------------------------------------------------------------------------


def test_legacy_label_backfilled_from_snapshot_reattaches(
    tmp_path: Path, capsys
) -> None:
    """No identity at all in the sidecar; the snapshot supplies the missing
    link, the two-line contract reattaches it, and a third crawl keeps it."""
    crawl_a = _crawl_a()
    live, store = _start_crawl(tmp_path, crawl_a)
    # The backup export an operator would have kept from crawl A.
    snapshot = _write_snapshot(tmp_path, crawl_a)

    # The pre-D151 shape: only a fact_id and the reviewer's content.  No
    # stable_key (pre-M022/S08) and no stable_fact_id (pre-M048).
    legacy = store.record(
        fact_id="P1/birth_year",
        verdict="incorrect",
        comment="year looks wrong",
        person_id="P1",
        fact_kind="person",
    )
    assert "stable_key" not in legacy
    assert "stable_fact_id" not in legacy

    _write_live_export(tmp_path, _crawl_b())

    # The read path alone cannot resolve it: the old id is gone and the
    # record carries no identity, so it stays a stale, clearable row.
    before = ReviewSession.load(live)
    assert before.resolved_fact_verdicts() == {"P1/birth_year": legacy}
    assert _row(before.open_facts_payload()["rows"], "P1/birth_year")["stale"] is True

    sidecar = review_verdicts.store_path_for_index(live)
    argv = [
        "--sidecar", str(sidecar),
        "--index", str(live),
        "--snapshot", str(snapshot),
        "--apply",
    ]
    assert main(argv) == EXIT_OK
    out = capsys.readouterr().out
    # The slice's name-free census line: the six counts in one line.
    assert (
        "backfill_verdicts_from_snapshot: backfilled=1 already_bound=0 "
        "gone=0 ambiguous=0 unverifiable=0 tombstoned=1"
    ) in out
    # The operator-facing report is name-free (INV-05).
    for name in ("Wilhelm", "Gruneberg", "Anna", "Brauer", "1895"):
        assert name not in out

    after = ReviewSession.load(live)
    resolved = after.resolved_fact_verdicts()
    assert list(resolved) == ["P7/birth_year"]
    live_rec = resolved["P7/birth_year"]
    assert live_rec["verdict"] == "incorrect"
    assert live_rec["comment"] == "year looks wrong"
    # Provenance survives the migration: the original timestamp, not "now".
    assert live_rec["recorded_at"] == legacy["recorded_at"]
    # The live record carries the TARGET's identity, so the next re-crawl
    # binds by it instead of the stale source id.
    assert live_rec["stable_fact_id"] == f"{STABLE_WILHELM}/birth_year"

    payload = after.open_facts_payload()
    row = _row(payload["rows"], "P7/birth_year")
    assert row["judged"] is True
    assert row["verdict"] == "incorrect"
    # The source id is tombstoned, so nothing stale is left behind.
    assert _rows_for(payload["rows"], "P1/birth_year") == []
    assert after.drifted_verdicts() == {}

    # A third crawl renumbers again: the backfilled label reattaches with no
    # further migration, because it now carries the target's identity.
    _write_live_export(tmp_path, _index(wilhelm_id="P11", anna_id="P12"))
    third = ReviewSession.load(live)
    assert list(third.resolved_fact_verdicts()) == ["P11/birth_year"]
    assert third.resolved_fact_verdicts()["P11/birth_year"]["comment"] == "year looks wrong"

    # The apply is idempotent: a second run appends nothing and writes no
    # backup, because the target now already holds a record at least as new.
    bytes_after_first = _live_export_bytes(sidecar)
    assert main(argv) == EXIT_OK
    assert _live_export_bytes(sidecar) == bytes_after_first


def _live_export_bytes(sidecar: Path) -> bytes:
    return sidecar.read_bytes()


# ---------------------------------------------------------------------------
# (c) A genuinely gone fact stays stale, is not resurrected, and is clearable.
# ---------------------------------------------------------------------------


def test_gone_fact_stays_stale_and_is_clearable(tmp_path: Path, capsys) -> None:
    """The fact is in crawl A, dropped by crawl B, and no snapshot revives it."""
    crawl_a = _crawl_a(wilhelm_death_year="1970")
    live, store = _start_crawl(tmp_path, crawl_a)
    snapshot = _write_snapshot(tmp_path, crawl_a)
    gone = store.record(
        fact_id="P1/death_year",
        verdict="correct",
        comment="death year read off the family sheet",
        person_id="P1",
        fact_kind="person",
        stable_fact_id=f"{STABLE_WILHELM}/death_year",
        stable_key=review_verdicts.stable_fact_key(
            "Wilhelm Gruneberg", "death_year", "1970"
        ),
    )
    sidecar = review_verdicts.store_path_for_index(live)
    assert sidecar.exists()

    # Crawl B dropped Wilhelm's death_year fact entirely.
    _write_live_export(tmp_path, _crawl_b())
    session = ReviewSession.load(live)

    # Neither identity tier can match: the fact is genuinely gone, so the
    # record keeps the pre-S03 stale shape instead of being discarded.
    assert session.resolved_fact_verdicts() == {"P1/death_year": gone}
    assert session.reattached_verdicts() == {}
    assert session.drifted_verdicts() == {}

    payload = session.open_facts_payload()
    stale = _row(payload["rows"], "P1/death_year")
    assert stale["stale"] is True
    assert stale["verdict"] == "correct"
    assert stale["counted"] is False
    summary = session.verdict_summary_payload()
    assert [entry["fact_id"] for entry in summary["judged"]] == ["P1/death_year"]
    assert summary["judged"][0]["stale"] is True

    # The backup snapshot cannot resurrect it either: the identity its old
    # fact carried names no current fact, so the backfill reports it gone
    # and writes nothing (never guessed, INV-02/INV-03).
    before = sidecar.read_bytes()
    plan = backfill.plan_backfill(sidecar, live, [snapshot])
    assert plan.counts["gone"] == 1
    assert plan.counts["backfilled"] == 0
    assert plan.entries == []
    assert main([
        "--sidecar", str(sidecar),
        "--index", str(live),
        "--snapshot", str(snapshot),
        "--apply",
    ]) == EXIT_OK
    assert sidecar.read_bytes() == before
    gone_out = capsys.readouterr().out
    assert (
        "backfill_verdicts_from_snapshot: backfilled=0 already_bound=0 "
        "gone=1 ambiguous=0 unverifiable=0 tombstoned=0"
    ) in gone_out

    # The explorer's clear route retires the orphaned label: the id names a
    # live stored record, so it answers 200 and tombstones it.
    with _serve(live) as served:
        encoded = urllib.parse.quote("P1/death_year", safe="")
        status, body = _delete(served.port, f"/api/verdicts/{encoded}")
    assert status == 200
    assert body == {"fact_id": "P1/death_year", "verdict": None}

    refreshed = ReviewSession.load(live)
    assert refreshed.resolved_fact_verdicts() == {}
    assert _rows_for(refreshed.open_facts_payload()["rows"], "P1/death_year") == []
    assert refreshed.verdict_summary_payload()["judged"] == []


# ---------------------------------------------------------------------------
# A loopback explorer over the same export (the real write route).
# ---------------------------------------------------------------------------


@contextmanager
def _serve(index_path: Path):
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(
        target=httpd.serve_forever, name="fact-backfill-e2e", daemon=True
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
