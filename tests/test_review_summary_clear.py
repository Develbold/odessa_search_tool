"""Quick task 16: clear a judged fact from the Verdict summary drill-down.

The summary's correct/incorrect counts list the judged facts behind them,
but until now that list was read-only -- clearing an incorrect fact meant
navigating to the Facts tab.  This adds a per-row `clear` in the
drill-down, reusing DELETE /api/verdicts/<fact_id> (the same tombstone
write path the Facts tab uses).

Two constraints are pinned here:

- A stale judged record (its ``fact_id`` is no longer a fact of the
  session) is rendered read-only with a ``stale`` badge: DELETE would
  answer 400, so no button may claim otherwise.  The payload therefore
  carries ``stale`` explicitly.
- After a successful clear the summary is re-fetched and the same
  ``(kind, verdict)`` drill-down is reopened, so the count and the rows
  move together; the local verdict cache and Discovery aggregates are
  refreshed too.

Every fixture is synthetic (INV-05); every test is offline.
"""

from __future__ import annotations

import http.client
import json
from contextlib import contextmanager
import threading
import types
import urllib.parse
import urllib.request
from pathlib import Path

from odessa_tool import review_explorer, review_verdicts
from odessa_tool.review_explorer import ReviewSession, build_server


def _build_index() -> dict:
    return {
        "schema_version": 1,
        "subject": {"given": "Ann", "surname": "Bee"},
        "documents_dir": "summary_clear_documents",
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
    index_path = tmp_path / "summary_clear_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    session = ReviewSession(index, index_path, tmp_path)
    session.verdicts = review_verdicts.VerdictStore.for_index(index_path)
    return session


# ---------------------------------------------------------------------------
# Payload: a stale record is marked, a current one is not
# ---------------------------------------------------------------------------

def test_current_judged_fact_is_not_stale(tmp_path):
    session = _session(tmp_path)
    session.verdicts.record(
        fact_id="P1/birth_year", verdict="incorrect", comment="",
        person_id="P1", fact_kind="person",
    )

    judged = session.verdict_summary_payload()["judged"]

    assert len(judged) == 1
    assert judged[0]["fact_id"] == "P1/birth_year"
    assert judged[0]["stale"] is False


def test_stale_judged_record_is_marked_stale(tmp_path):
    """A resolved record on a fact the export no longer carries still counts
    in the ledger but is not clearable through DELETE: the payload says so."""
    session = _session(tmp_path)
    session.verdicts.record(
        fact_id="P9/gone", verdict="incorrect", comment="",
        person_id="P1", fact_kind="person",
    )

    payload = session.verdict_summary_payload()
    judged = payload["judged"]

    assert payload["kinds"]["person"]["incorrect"] == 1
    assert len(judged) == 1
    assert judged[0]["fact_id"] == "P9/gone"
    assert judged[0]["stale"] is True


# ---------------------------------------------------------------------------
# Live route: clear an incorrect fact and watch the rollup move
# ---------------------------------------------------------------------------

@contextmanager
def _serve(index_path: Path):
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(
        target=httpd.serve_forever, name="review-explorer-q16", daemon=True
    )
    worker.start()
    try:
        yield types.SimpleNamespace(port=port, base=f"http://127.0.0.1:{port}")
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


def _json(url: str):
    with urllib.request.urlopen(urllib.request.Request(url), timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _post(port: int, path: str, payload: dict):
    body = json.dumps(payload).encode("utf-8")
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(
            "POST", path, body=body,
            headers={
                "Host": f"127.0.0.1:{port}",
                "Content-Type": "application/json",
                "Content-Length": str(len(body)),
            },
        )
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


def _delete(port: int, path: str):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("DELETE", path, headers={"Host": f"127.0.0.1:{port}"})
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


def test_clear_route_moves_incorrect_back_to_still_open(tmp_path):
    session = _session(tmp_path)
    with _serve(session.index_path) as server:
        status, _ = _post(server.port, "/api/verdicts", {
            "fact_id": "P1/birth_year",
            "verdict": "incorrect",
            "comment": "",
            "person_id": "P1",
            "fact_kind": "person",
        })
        assert status == 200

        # M066/S04: the served summary defaults to the closure scope; this
        # clear-loop pin counts the unscoped view explicitly.
        status, payload = _json(
            server.base + "/api/verdict-summary?export_type=all-facts"
        )
        assert status == 200
        assert payload["kinds"]["person"]["incorrect"] == 1
        assert payload["kinds"]["person"]["still_open"] == 0
        assert [e["fact_id"] for e in payload["judged"]] == ["P1/birth_year"]
        assert payload["judged"][0]["stale"] is False

        encoded = urllib.parse.quote("P1/birth_year", safe="")
        status, body = _delete(server.port, f"/api/verdicts/{encoded}")
        assert status == 200
        assert body["verdict"] is None

        status, payload = _json(
            server.base + "/api/verdict-summary?export_type=all-facts"
        )
        assert status == 200
        assert payload["kinds"]["person"]["incorrect"] == 0
        assert payload["kinds"]["person"]["still_open"] == 1
        assert payload["judged"] == []


def test_stale_fact_id_cannot_be_cleared_by_the_route(tmp_path):
    """Why the drill-down must not offer clear on stale rows: the route
    rejects an id that is not a fact of this session."""
    session = _session(tmp_path)
    with _serve(session.index_path) as server:
        status, _ = _post(server.port, "/api/verdicts", {
            "fact_id": "P1/birth_year",
            "verdict": "incorrect",
            "comment": "",
            "person_id": "P1",
            "fact_kind": "person",
        })
        assert status == 200
        # A record can name a dropped id; the route still refuses to clear it.
        encoded = urllib.parse.quote("P9/gone", safe="")
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
        try:
            conn.request("DELETE", f"/api/verdicts/{encoded}",
                         headers={"Host": f"127.0.0.1:{server.port}"})
            resp = conn.getresponse()
            status = resp.status
        finally:
            conn.close()
        assert status == 400


# ---------------------------------------------------------------------------
# Shell source pins
# ---------------------------------------------------------------------------

def test_drilldown_offers_clear_on_live_and_stale_rows():
    """Q17: every row with a fact_id is clearable; a stale row says
    "clear stale" so the ledger retirement is explicit."""
    shell = review_explorer._SHELL_HTML
    zone = shell[shell.index("function renderSummaryDrilldown(kind, verdict)"):]
    zone = zone[:zone.index("function clearSummaryVerdict(fact, errSpan)")]
    assert 'el("span", "badge badge-stale", "stale")' in zone
    assert "if (fact.fact_id)" in zone
    assert 'fact.stale ? "clear stale" : "clear"' in zone
    assert "summaryClearButton(" in zone
    assert 'actionButton("clear"' not in zone, (
        "an inline clear closure would capture the loop's last fact"
    )
    helper = shell[shell.index("function summaryClearButton(fact, errSpan, label)"):]
    helper = helper[:helper.index("/* Discovery timeline graph")]
    assert 'actionButton(label || "clear"' in helper
    assert "clearSummaryVerdict(fact, errSpan);" in helper


def test_clear_reuses_the_verdict_delete_route_and_refreshes():
    shell = review_explorer._SHELL_HTML
    assert "function clearSummaryVerdict(fact, errSpan)" in shell
    zone = shell[shell.index("function clearSummaryVerdict(fact, errSpan)"):]
    zone = zone[:zone.index("/* Discovery timeline graph")]
    assert 'deleteJSON("/api/verdicts/" + encodeURIComponent(fact.fact_id)' in zone
    assert "delete verdicts[fact.fact_id];" in zone
    assert "if (onVerdictChange) { onVerdictChange(); }" in zone
    assert "renderVerdictSummary(lastSummaryDrilldown);" in zone


def test_summary_reopens_the_same_drilldown_after_the_clear():
    shell = review_explorer._SHELL_HTML
    assert "var lastSummaryDrilldown = null;" in shell
    assert "lastSummaryDrilldown = {kind: kind, verdict: verdict};" in shell
    assert "function renderVerdictSummary(reopenDrilldown)" in shell
    assert "renderSummaryDrilldown(reopenDrilldown.kind, reopenDrilldown.verdict);" in shell
