"""M066/S04 T01: the scope name and the finish signal in progress payloads.

Every progress payload names the scope it counted and exposes D203's finish
line (``open + unsure``) plus the scope's people-done pair, so a closeout
prints one scope's numbers without a second interpretation:

- the unscoped view is named ``all-facts`` -- a payload never answers
  ``scope: null``, so a number cannot be read without its population;
- an unnamed progress scope resolves to the default
  ``blood-spouse-parents-closure`` (:meth:`ReviewSession.progress_payload`
  and the served ``/api/progress`` and ``/api/verdict-summary`` routes),
  not to the whole-export corpus, which D203 calls un-finishable;
- ``totals.finish_signal`` equals the summed buckets
  (``open + unsure``) for that same scope, and ``finished`` is its zero
  test;
- the summary tab renders the signal and the scope label.

All fixtures are synthetic (INV-05).
"""

from __future__ import annotations

import json
from pathlib import Path
import threading
import urllib.error
import urllib.request
import types

import pytest

from odessa_tool import review_explorer, review_verdicts
from odessa_tool.review_explorer import (
    ALL_FACTS_SCOPE,
    DEFAULT_PROGRESS_SCOPE,
    PROGRESS_SCOPE_NAMES,
    ReviewSession,
    build_server,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _build_index() -> dict:
    """Three people, one closure pair, one out-of-scope witness.

    P1 and P2 are stamped ``blood-spouse-parents-closure``; P3 is stamped
    only ``full``.  One warning rides P1 and must never enter a
    denominator.  Synthetic names only (INV-05).
    """

    def person(person_id, given, surname, facts, warnings=None, export_types=None):
        return {
            "id": person_id,
            "primary_given": given,
            "primary_surname": surname,
            "given_names": [],
            "surnames": [],
            "facts": [{"fact_id": fid, "field": field} for fid, field in facts],
            "warnings": [
                {"fact_id": fid, "message": text} for fid, text in (warnings or [])
            ],
            **({"export_types": export_types} if export_types is not None else {}),
        }

    return {
        "schema_version": 1,
        "subject": {"given": "Ann", "surname": "Bee"},
        "documents_dir": "finish_review_documents",
        "people": [
            person(
                "P1", "Ann", "Bee",
                [("P1/birth_year", "birth_year"), ("P1/death_year", "death_year")],
                warnings=[("P1/warn1", "odd gap")],
                export_types=["full", "blood-spouse-parents-closure"],
            ),
            person(
                "P2", "Bob", "Cee",
                [("P2/birth_year", "birth_year")],
                export_types=["full", "blood-spouse-parents-closure"],
            ),
            person(
                "P3", "Cid", "Dee",
                [("P3/birth_year", "birth_year")],
                export_types=["full"],
            ),
        ],
        "relationships": [
            {"type": "parent-child", "person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P2", "person_b_name": "Bob Cee",
             "fact_id": "rel/P1-P2", "confidence": 0.9,
             "evidence": {"evidence_text": "father: Bob Cee",
                          "document": None, "document_url": None}},
        ],
        "marriages": [
            {"person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P2", "person_b_name": "Bob Cee",
             "facts": [{"field": "marriage_year",
                        "fact_id": "mar/P1-P2/year", "value": "1920"}]},
        ],
        "documents": [],
    }


def _session(tmp_path, index=None) -> ReviewSession:
    index = index if index is not None else _build_index()
    index_path = tmp_path / "finish_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    session = ReviewSession(index, index_path, tmp_path)
    session.verdicts = review_verdicts.VerdictStore.for_index(index_path)
    return session


def _judge(session, fact_id, verdict="correct", person_id="P1", fact_kind="person"):
    session.verdicts.record(
        fact_id=fact_id,
        verdict=verdict,
        comment="",
        person_id=person_id,
        fact_kind=fact_kind,
    )


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    """The real server over the real export-loading path (no stubs)."""
    root = tmp_path_factory.mktemp("finish_signal")
    index_path = root / "finish_review.json"
    (root / "finish_review_documents").mkdir()
    index_path.write_text(json.dumps(_build_index()), encoding="utf-8")
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(target=httpd.serve_forever, name="finish-signal", daemon=True)
    worker.start()
    try:
        yield types.SimpleNamespace(
            base=f"http://127.0.0.1:{port}",
            port=port,
            index_path=index_path,
            httpd=httpd,
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


def _get_json(base: str, path: str):
    with urllib.request.urlopen(base + path, timeout=10) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


# ---------------------------------------------------------------------------
# The default scope
# ---------------------------------------------------------------------------


def test_the_default_progress_scope_is_the_measured_closure_scope():
    """D203/R113: progress is counted in blood-spouse-parents-closure by
    default, and the unscoped view has a name of its own, so no payload
    ever answers a null scope."""
    assert DEFAULT_PROGRESS_SCOPE == "blood-spouse-parents-closure"
    assert ALL_FACTS_SCOPE == "all-facts"
    assert PROGRESS_SCOPE_NAMES[0] == ALL_FACTS_SCOPE
    assert set(PROGRESS_SCOPE_NAMES) == {ALL_FACTS_SCOPE, *review_explorer._EXPORT_TYPE_ORDER}


def test_progress_payload_defaults_to_the_closure_scope(tmp_path):
    """An unnamed call counts the default closure scope -- not the
    whole-export corpus -- and names it, alongside the constant it
    resolved to."""
    session = _session(tmp_path)

    payload = session.progress_payload()

    assert payload["scope"] == DEFAULT_PROGRESS_SCOPE
    assert payload["default_scope"] == DEFAULT_PROGRESS_SCOPE
    # The closure population is P1 and P2 (P3 is stamped full only).
    assert payload["totals"]["people_total"] == 2
    # 3 in-scope person facts + the P1-P2 edge + the P1-P2 marriage fact.
    assert payload["totals"]["total"] == 5


def test_progress_payload_named_scopes_are_counted_and_labelled(tmp_path):
    """A named scope counts itself; the explicit all-facts value is the
    unscoped view.  Both are named in the payload."""
    session = _session(tmp_path)

    unscoped = session.progress_payload(ALL_FACTS_SCOPE)
    assert unscoped["scope"] == ALL_FACTS_SCOPE
    assert unscoped["totals"]["people_total"] == 3
    assert unscoped["totals"]["total"] == 6  # P1 2 + P2 1 + P3 1 + edge + marriage

    kinship = session.progress_payload("kinship")
    assert kinship["scope"] == "kinship"
    assert kinship["totals"]["people_total"] == 0
    assert kinship["totals"]["total"] == 0
    # An empty scope is finished vacuously: no fact is owed.
    assert kinship["totals"]["finish_signal"] == 0
    assert kinship["totals"]["finished"] is True


def test_progress_payload_rejects_an_unknown_scope(tmp_path):
    """An unknown scope is a loud ValueError, never a silently empty
    payload."""
    session = _session(tmp_path)
    with pytest.raises(ValueError, match="unknown export type"):
        session.progress_payload("no-such-scope")


# ---------------------------------------------------------------------------
# The finish signal
# ---------------------------------------------------------------------------


def test_the_finish_signal_is_open_plus_unsure_for_the_same_scope(tmp_path):
    """D203's finish line is ``open + unsure = 0``.  One judged fact, one
    unsure fact and the rest open: the signal equals the summed buckets for
    that same scope, and ``finished`` is its zero test."""
    session = _session(tmp_path)
    _judge(session, "P1/birth_year", verdict="correct", person_id="P1")
    _judge(session, "P1/death_year", verdict="unsure", person_id="P1")

    payload = session.progress_payload()
    totals = payload["totals"]

    assert totals["judged"] == 1
    assert totals["unsure"] == 1
    # The edge and the marriage fact touch P2 as well, so P2 is not done.
    assert totals["open"] == 3  # rel/P1-P2 + mar/P1-P2/year + P2/birth_year
    assert totals["finish_signal"] == totals["open"] + totals["unsure"] == 4
    assert totals["finished"] is False
    assert totals["people_done"] == 0
    assert totals["people_total"] == 2


def test_a_finished_scope_reports_a_zero_signal(tmp_path):
    """Every fact touching the closure population judged: the signal is 0
    and both people are done."""
    session = _session(tmp_path)
    for fact_id, kind in (
        ("P1/birth_year", "person"),
        ("P1/death_year", "person"),
        ("P2/birth_year", "person"),
        ("rel/P1-P2", "relationship"),
        ("mar/P1-P2/year", "marriage"),
    ):
        _judge(session, fact_id, verdict="correct", person_id="P1", fact_kind=kind)

    payload = session.progress_payload()

    assert payload["totals"]["open"] == 0
    assert payload["totals"]["unsure"] == 0
    assert payload["totals"]["finish_signal"] == 0
    assert payload["totals"]["finished"] is True
    assert payload["totals"]["people_done"] == 2
    assert payload["totals"]["people_total"] == 2


def test_summary_and_people_payloads_carry_the_same_signal(tmp_path):
    """The summary and people payloads carry the scope they count and the
    same finish signal; the person rollup and the kind view cannot
    disagree about open or unsure for one scope."""
    session = _session(tmp_path)
    _judge(session, "P2/birth_year", verdict="incorrect", person_id="P2")
    _judge(session, "rel/P1-P2", verdict="unsure", person_id="P1",
           fact_kind="relationship")

    for scope in (None, ALL_FACTS_SCOPE, DEFAULT_PROGRESS_SCOPE):
        summary = session.verdict_summary_payload(scope)
        people = session.people_payload(None, scope, None)
        rollup = session.person_progress_payload(scope)

        expected_name = ALL_FACTS_SCOPE if scope is None else scope
        assert summary["scope"] == expected_name
        assert people["scope"] == expected_name
        assert rollup["scope"] == expected_name

        assert summary["totals"]["open"] == summary["totals"]["still_open"]
        assert summary["totals"]["open"] == rollup["totals"]["open"]
        assert summary["totals"]["unsure"] == rollup["totals"]["unsure"]
        assert summary["totals"]["finish_signal"] == (
            summary["totals"]["open"] + summary["totals"]["unsure"]
        )
        assert summary["totals"]["finish_signal"] == rollup["totals"]["finish_signal"]
        assert people["totals"]["finish_signal"] == rollup["totals"]["finish_signal"]
        assert summary["totals"]["people_done"] == rollup["totals"]["people_done"]
        assert people["totals"]["people_done"] == rollup["totals"]["people_done"]


def test_no_payload_can_report_an_unnamed_scope(tmp_path):
    """Every progress payload always names its scope with one of the
    canonical names -- there is no ``None``/empty scope to read a number
    against."""
    session = _session(tmp_path)

    payloads = [
        session.progress_payload(),
        session.progress_payload(ALL_FACTS_SCOPE),
        session.progress_payload("kinship"),
        session.person_progress_payload(None),
        session.person_progress_payload("kinship"),
        session.people_payload(None, None, None),
        session.people_payload(None, "kinship", None),
        session.verdict_summary_payload(None),
        session.verdict_summary_payload("kinship"),
    ]

    for payload in payloads:
        assert isinstance(payload["scope"], str) and payload["scope"]
        assert payload["scope"] in PROGRESS_SCOPE_NAMES


def test_warnings_never_enter_the_finish_signal(tmp_path):
    """D203: warnings are a debug metric.  The warning fact rides P1, but
    it never enters the signal, the total, or the denominator."""
    session = _session(tmp_path)

    payload = session.progress_payload(ALL_FACTS_SCOPE)

    assert payload["summary"]["warning"]["still_open"] == 1
    assert payload["totals"]["total"] == 6  # the five reviewable facts + edge
    # No warning fact is in open/unsure, so judging only reviewable facts
    # can still reach zero.
    assert payload["totals"]["open"] == 6


# ---------------------------------------------------------------------------
# The served surface
# ---------------------------------------------------------------------------


def test_progress_route_defaults_to_the_closure_scope(served):
    """GET /api/progress with no query names counts and names the default
    closure scope; an explicit scope counts itself."""
    status, payload = _get_json(served.base, "/api/progress")
    assert status == 200
    assert payload["scope"] == DEFAULT_PROGRESS_SCOPE
    assert payload["default_scope"] == DEFAULT_PROGRESS_SCOPE
    assert payload["totals"]["people_total"] == 2
    assert payload["totals"]["finish_signal"] == (
        payload["totals"]["open"] + payload["totals"]["unsure"]
    )

    status, everything = _get_json(served.base, "/api/progress?export_type=all-facts")
    assert status == 200
    assert everything["scope"] == ALL_FACTS_SCOPE
    assert everything["totals"]["people_total"] == 3


def test_summary_route_defaults_to_the_closure_scope(served):
    """The served summary names the default scope when none is asked for,
    and the explicit all-facts value keeps the unscoped view reachable."""
    status, defaulted = _get_json(served.base, "/api/verdict-summary")
    assert status == 200
    assert defaulted["scope"] == DEFAULT_PROGRESS_SCOPE

    status, everything = _get_json(
        served.base, "/api/verdict-summary?export_type=all-facts"
    )
    assert status == 200
    assert everything["scope"] == ALL_FACTS_SCOPE
    assert everything["totals"]["open"] == 6  # every reviewable fact, all open


def test_progress_route_rejects_an_unknown_scope(served):
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        _get_json(served.base, "/api/progress?export_type=bogus")
    assert excinfo.value.code == 400
    body = json.loads(excinfo.value.read().decode("utf-8"))
    assert "unknown export type" in body["error"]
    assert ALL_FACTS_SCOPE in body["error"]


# ---------------------------------------------------------------------------
# The summary tab renders the signal and the scope label
# ---------------------------------------------------------------------------


def test_summary_shell_renders_the_finish_signal_and_scope_label():
    """The Verdict summary pane carries a signal line and renders the
    payload's finish line with the exact scope it counted (M066/S04)."""
    shell = review_explorer._SHELL_HTML
    assert '<p id="summary-signal" class="hint"></p>' in shell

    zone = shell[shell.index("function renderSummarySignal(payload)"):]
    zone = zone[:zone.index("function renderVerdictSummary")]
    assert "finish line: open " in zone
    assert " + unsure " in zone
    assert "people done" in zone
    assert "payload.scope" in zone
    # The label names the scope; the unscoped view reads as plain English.
    assert "scope: " in zone
    assert "scope === ALL_FACTS_SCOPE ? \"all facts\" : scope" in zone
    # Both numbers come from the payload's totals, never recomputed here.
    assert "totals.finish_signal" in zone
    assert "totals.people_done" in zone


def test_summary_shell_requests_the_default_scope_and_adopts_it():
    """An unset shared filter asks for the default closure scope on first
    load; after the reviewer picks a scope, "All" means all facts.  The
    counted scope is adopted into the shared filter so a drill-down opens
    exactly the rows behind the number."""
    shell = review_explorer._SHELL_HTML
    assert 'var SUMMARY_DEFAULT_SCOPE = "blood-spouse-parents-closure";' in shell
    assert 'var ALL_FACTS_SCOPE = "all-facts";' in shell
    assert "var summaryScopeChosen = false;" in shell

    zone = shell[shell.index("function renderVerdictSummary(reopenDrilldown)"):]
    zone = zone[:zone.index("function buildSummaryTable")]
    assert 'url += "?export_type=" + encodeURIComponent(summaryRequestScope());' in zone
    assert "renderSummarySignal(payload);" in zone
    assert "adoptSummaryScope(payload.scope);" in zone

    listener = shell[shell.index('summaryExportTypeSelect.addEventListener("change"'):]
    listener = listener[:listener.index("});") + 3]
    assert "summaryScopeChosen = true;" in listener


def test_progress_vocabulary_is_pinned_in_the_payload_docstrings():
    """The prose beside the code pins the same vocabulary the payload
    emits, so the ledger/README wording added in T02 cannot drift from it."""
    source = Path(review_explorer.__file__).read_text(encoding="utf-8")
    assert 'DEFAULT_PROGRESS_SCOPE = "blood-spouse-parents-closure"' in source
    assert 'ALL_FACTS_SCOPE = "all-facts"' in source

    progress_doc = ReviewSession.progress_payload.__doc__ or ""
    assert "finish_signal = open + unsure" in progress_doc
    assert "DEFAULT_PROGRESS_SCOPE" in progress_doc

    summary_doc = ReviewSession.verdict_summary_payload.__doc__ or ""
    assert "finish_signal" in summary_doc
    assert "people_done" in summary_doc
