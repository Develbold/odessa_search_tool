"""Quick task 17: clear a stale (orphaned) verdict from the review explorer.

A re-crawl can drop or rename a fact while the verdict sidecar keeps the
label.  Q16 rendered those stale entries read-only because
``DELETE /api/verdicts/<fact_id>`` rejected any id outside the current
export.  This task makes a stale record clearable: the id must be either a
current fact or a live stored record, so an orphaned label can be retired
from the ledger while a truly unknown id still gets an honest 400.

The summary drill-down now offers ``clear stale`` on stale rows (instead of
no action), and the Facts tab does the same for stale verdict rows.  Stale
recall rows still use the separate recall route and keep their existing
read-only shape here.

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

from odessa_tool import review_explorer, review_verdicts
from odessa_tool.review_explorer import ReviewSession, build_server


def _build_index() -> dict:
    return {
        "schema_version": 1,
        "subject": {"given": "Ann", "surname": "Bee"},
        "documents_dir": "stale_clear_documents",
        "people": [
            {
                "id": "P1",
                "primary_given": "Ann",
                "primary_surname": "Bee",
                "given_names": [],
                "surnames": [],
                "facts": [
                    {"fact_id": "P1/birth_year", "field": "birth_year",
                     "value": "1900"},
                ],
                "warnings": [],
            },
        ],
        "relationships": [],
        "marriages": [],
        "documents": [],
    }


def _session(tmp_path: Path) -> ReviewSession:
    index = _build_index()
    index_path = tmp_path / "stale_clear_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    session = ReviewSession(index, index_path, tmp_path)
    session.verdicts = review_verdicts.VerdictStore.for_index(index_path)
    return session


def _record_stale(session: ReviewSession) -> dict:
    """A label on an id the export no longer carries."""
    record = session.verdicts.record(
        fact_id="rel/spouse/P1/P99/gone", verdict="incorrect", comment="",
        person_id="P1", fact_kind="relationship",
    )
    return record


def test_stale_record_is_resolved_and_counted(tmp_path):
    session = _session(tmp_path)
    _record_stale(session)

    payload = session.verdict_summary_payload()
    judged = payload["judged"]

    assert judged[0]["fact_id"] == "rel/spouse/P1/P99/gone"
    assert judged[0]["stale"] is True
    assert payload["kinds"]["relationship"]["incorrect"] == 1


# ---------------------------------------------------------------------------
# Route: a stale record is clearable; a truly unknown id is not
# ---------------------------------------------------------------------------

@contextmanager
def _serve(index_path: Path):
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(
        target=httpd.serve_forever, name="review-explorer-q17", daemon=True
    )
    worker.start()
    try:
        yield types.SimpleNamespace(port=port, base=f"http://127.0.0.1:{port}")
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


def _delete(port: int, path: str):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("DELETE", path, headers={"Host": f"127.0.0.1:{port}"})
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


def _json(url: str):
    with urllib.request.urlopen(urllib.request.Request(url), timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_stale_verdict_can_be_cleared_over_the_route(tmp_path):
    session = _session(tmp_path)
    stale = _record_stale(session)

    with _serve(session.index_path) as server:
        encoded = urllib.parse.quote(stale["fact_id"], safe="")
        status, body = _delete(server.port, f"/api/verdicts/{encoded}")
        assert status == 200
        assert body == {"fact_id": stale["fact_id"], "verdict": None}

        status, payload = _json(server.base + "/api/verdict-summary")
        assert status == 200
        assert payload["kinds"]["relationship"]["incorrect"] == 0
        assert payload["judged"] == []

        status, resolved = _json(server.base + "/api/verdicts")
        assert status == 200
        assert stale["fact_id"] not in resolved


def test_unknown_id_with_no_record_still_gets_400(tmp_path):
    session = _session(tmp_path)
    with _serve(session.index_path) as server:
        encoded = urllib.parse.quote("no/such/fact", safe="")
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
        try:
            conn.request("DELETE", f"/api/verdicts/{encoded}",
                         headers={"Host": f"127.0.0.1:{server.port}"})
            resp = conn.getresponse()
            status = resp.status
            body = json.loads(resp.read().decode("utf-8"))
        finally:
            conn.close()
        assert status == 400
        assert "not a fact in this review session" in body["error"]


# ---------------------------------------------------------------------------
# Shell source pins
# ---------------------------------------------------------------------------

def test_summary_offers_clear_stale_on_stale_rows():
    shell = review_explorer._SHELL_HTML
    zone = shell[shell.index("function renderSummaryDrilldown(kind, verdict)"):]
    zone = zone[:zone.index("function clearSummaryVerdict(fact, errSpan)")]
    assert "if (fact.fact_id)" in zone
    assert '"clear stale" : "clear"' in zone
    helper = shell[shell.index("function summaryClearButton(fact, errSpan, label)"):]
    helper = helper[:helper.index("/* Discovery timeline graph")]
    assert 'actionButton(label || "clear"' in helper
    assert "clearSummaryVerdict(fact, errSpan);" in helper


def test_facts_tab_offers_clear_stale_only_for_verdict_rows():
    shell = review_explorer._SHELL_HTML
    zone = shell[shell.index("function renderOpenActions(row, errSpan)"):]
    zone = zone[:zone.index("function openVerdictFactKind(row)")]
    assert 'if (row.store === "verdict" && row.fact_id)' in zone
    assert 'actionButton("clear stale"' in zone
    assert "clearOpenVerdict(row, errSpan);" in zone
