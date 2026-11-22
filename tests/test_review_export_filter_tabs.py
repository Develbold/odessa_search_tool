"""Quick task 15: the export-type filter on the Facts and Verdict summary tabs.

The People tab's per-person ``export_types`` membership (M052/S06) now also
narrows the review explorer's Facts tab (client-side over the cached
``/api/open`` payload) and Verdict summary tab (server-side via
``?export_type=<scope>``).  Both tabs share one value, and a fact qualifies
when any person it names belongs to the scope -- one endpoint of a
relationship or marriage is enough.  An index written without
``export_types`` (review-only, pre-S06) matches no specific scope, never a
fabricated one.

Two layers are pinned here:

- the payload/route semantics, over a real ``ReviewSession`` and a real
  loopback server (counts, judged list, recalls, honest 400 for an unknown
  scope); and
- the shell source, because the UI is one embedded HTML string: the two
  labelled selects, the shared predicate, the summary's query param, and
  the routed ``ofe`` round-trip.

Every fixture is synthetic (INV-05); every test is offline.
"""

from __future__ import annotations

import json
import re
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from odessa_tool import review_explorer, review_verdicts
from odessa_tool.review_explorer import ReviewSession, build_server
from odessa_tool.review_export import EXPORT_TYPE_ORDER


# ---------------------------------------------------------------------------
# Shared fixture: four people spanning the scopes
# ---------------------------------------------------------------------------

#: P1 is in every broad scope; P2 is in the linked/kinship scopes but not
#: blood-relatives; P3 is in full only; P4 carries no stamp at all (the
#: pre-S06 shape).
_EXPORT_TYPES = {
    "P1": ["full", "linked", "blood-relatives", "kinship"],
    "P2": ["full", "linked", "blood-spouse-parents", "kinship"],
    "P3": ["full"],
    # P4: no export_types key at all.
}


def _build_index() -> dict:
    """Two person facts, one warning, two relationships (one spanning into
    an out-of-scope person), one marriage fact, and one P4 fact that no
    specific scope may match."""
    people = []
    for pid, given, surname in (
        ("P1", "Ann", "Bee"),
        ("P2", "Bob", "Cee"),
        ("P3", "Cam", "Dee"),
        ("P4", "Dot", "Eee"),
    ):
        entry = {
            "id": pid,
            "primary_given": given,
            "primary_surname": surname,
            "given_names": [],
            "surnames": [],
            "facts": [
                {"fact_id": f"{pid}/birth_year", "field": "birth_year",
                 "value": "1900"}
            ],
            "warnings": [],
        }
        if pid in _EXPORT_TYPES:
            entry["export_types"] = list(_EXPORT_TYPES[pid])
        if pid == "P1":
            entry["warnings"].append(
                {"fact_id": "P1/warn1", "message": "odd gap"}
            )
        people.append(entry)
    return {
        "schema_version": 1,
        "subject": {"given": "Ann", "surname": "Bee"},
        "documents_dir": "export_filter_review_documents",
        "people": people,
        "relationships": [
            {"type": "parent-child", "person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P2", "person_b_name": "Bob Cee",
             "fact_id": "rel/P1-P2", "confidence": 0.9,
             "evidence": {"evidence_text": "father: Bob Cee",
                          "document": None, "document_url": None}},
            # P3 is full-only: this edge is reachable through P1 only.
            {"type": "parent-child", "person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P3", "person_b_name": "Cam Dee",
             "fact_id": "rel/P1-P3", "confidence": 0.9,
             "evidence": {"evidence_text": "child: Cam Dee",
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


def _session(tmp_path: Path, index: dict | None = None) -> ReviewSession:
    index = index if index is not None else _build_index()
    index_path = tmp_path / "export_filter_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    session = ReviewSession(index, index_path, tmp_path)
    session.verdicts = review_verdicts.VerdictStore.for_index(index_path)
    return session


def _record_fixture_verdicts(store) -> None:
    """One polarity verdict per interesting in-scope/out-of-scope fact, plus
    an anchored, an unanchored, and a cleared recall."""
    store.record(fact_id="P1/birth_year", verdict="correct", comment="",
                 person_id="P1", fact_kind="person")
    store.record(fact_id="P3/birth_year", verdict="correct", comment="",
                 person_id="P3", fact_kind="person")
    store.record(fact_id="P1/warn1", verdict="correct", comment="",
                 person_id="P1", fact_kind="warning")
    store.record(fact_id="rel/P1-P3", verdict="correct", comment="",
                 person_id="P1", fact_kind="relationship")
    store.record(fact_id="mar/P1-P2/year", verdict="incorrect", comment="",
                 person_id="P1", fact_kind="marriage")
    store.record_recall_person(
        given="eva", surname="", relation="sibling", anchor_person_id="P1",
    )
    store.record_recall_person(given="fay", surname="")  # unanchored
    cleared = store.record_recall_person(
        given="gus", surname="", relation="child", anchor_person_id="P2",
    )
    store.clear(fact_id=cleared["fact_id"], person_id=cleared["person_id"],
                fact_kind=cleared["fact_kind"])


# ---------------------------------------------------------------------------
# Payload semantics
# ---------------------------------------------------------------------------

def test_unfiltered_rollup_is_unchanged_by_the_new_argument(tmp_path):
    """``export_type=None`` (the default) is byte-for-byte the pre-task
    rollup: every fact and recall counts, including the pre-S06 P4 fact."""
    session = _session(tmp_path)
    _record_fixture_verdicts(session.verdicts)

    payload = session.verdict_summary_payload()

    assert payload["kinds"]["person"] == {
        "correct": 2,          # P1 + P3
        "incorrect": 0,
        "unsure": 0,
        "recall": 2,           # anchored P1 + unanchored
        "still_open": 2,       # P2 + P4
        "cleared": 1,          # anchored P2
    }
    assert payload["kinds"]["relationship"] == {
        "correct": 1, "incorrect": 0, "unsure": 0, "recall": 0, "still_open": 1, "cleared": 0,
    }
    assert payload["kinds"]["marriage"] == {
        "correct": 0, "incorrect": 1, "unsure": 0, "recall": 0, "still_open": 0, "cleared": 0,
    }
    assert payload["warning"] == {"correct": 1, "incorrect": 0, "still_open": 0}


def test_kinship_scope_narrows_every_count_and_the_judged_list(tmp_path):
    """A filtered rollup keeps only facts whose person is in the scope.

    P1, P2 and the warning belong to kinship; P3 (full only) and P4 (no
    stamp) drop out.  ``rel/P1-P3`` stays because one endpoint (P1) is in
    scope -- the documented any-endpoint rule.  The unanchored recall names
    no person and drops; the cleared recall anchored to P2 stays.
    """
    session = _session(tmp_path)
    _record_fixture_verdicts(session.verdicts)

    payload = session.verdict_summary_payload("kinship")

    assert payload["kinds"]["person"] == {
        "correct": 1,          # P1; P3 dropped
        "incorrect": 0,
        "unsure": 0,
        "recall": 1,           # anchored P1 only; unanchored dropped
        "still_open": 1,       # P2; P4 dropped
        "cleared": 1,          # anchored P2
    }
    assert payload["kinds"]["relationship"] == {
        # rel/P1-P3 counts via P1; rel/P1-P2 is still open (both in scope).
        "correct": 1, "incorrect": 0, "unsure": 0, "recall": 0, "still_open": 1, "cleared": 0,
    }
    assert payload["kinds"]["marriage"] == {
        "correct": 0, "incorrect": 1, "unsure": 0, "recall": 0, "still_open": 0, "cleared": 0,
    }
    assert payload["warning"] == {"correct": 1, "incorrect": 0, "still_open": 0}

    judged_ids = {entry["fact_id"] for entry in payload["judged"]}
    assert judged_ids == {
        "P1/birth_year", "P1/warn1", "rel/P1-P3", "mar/P1-P2/year",
    }


def test_blood_relatives_scope_matches_only_its_members(tmp_path):
    """A narrower scope exercises the same rule: only P1 is a blood
    relative, so P2's facts drop while the P1-P2 facts stay via P1."""
    session = _session(tmp_path)
    _record_fixture_verdicts(session.verdicts)

    payload = session.verdict_summary_payload("blood-relatives")

    assert payload["kinds"]["person"] == {
        "correct": 1, "incorrect": 0, "unsure": 0, "recall": 1,
        "still_open": 0, "cleared": 0,
    }
    assert payload["kinds"]["marriage"]["incorrect"] == 1
    assert payload["kinds"]["relationship"]["still_open"] == 1
    assert [e["fact_id"] for e in payload["judged"]] == [
        "P1/birth_year", "P1/warn1", "rel/P1-P3", "mar/P1-P2/year",
    ]


def test_index_without_export_types_matches_no_specific_scope(tmp_path):
    """Honest absence: a review-only/pre-S06 index stamps no memberships,
    so any specific scope returns zero counts -- never a fabricated full
    match.  The unfiltered rollup still serves every fact."""
    index = _build_index()
    for person in index["people"]:
        person.pop("export_types", None)
    session = _session(tmp_path, index)
    _record_fixture_verdicts(session.verdicts)

    filtered = session.verdict_summary_payload("kinship")
    assert filtered["kinds"]["person"] == {
        "correct": 0, "incorrect": 0, "unsure": 0, "recall": 0,
        "still_open": 0, "cleared": 0,
    }
    assert filtered["warning"] == {
        "correct": 0, "incorrect": 0, "still_open": 0,
    }
    assert filtered["judged"] == []
    assert session.verdict_summary_payload()["kinds"]["person"]["correct"] == 2


def test_unknown_scope_is_a_honest_value_error(tmp_path):
    session = _session(tmp_path)
    with pytest.raises(ValueError, match="unknown export type"):
        session.verdict_summary_payload("not-a-scope")


def test_explorer_export_type_order_matches_the_exporter():
    """The explorer restates the canonical scope tuple because it stays
    stdlib-only at import time; the restatement must never drift."""
    assert tuple(review_explorer._EXPORT_TYPE_ORDER) == tuple(EXPORT_TYPE_ORDER)


# ---------------------------------------------------------------------------
# Route semantics (real loopback server)
# ---------------------------------------------------------------------------

def _serve(index_path: Path):
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(
        target=httpd.serve_forever, name="review-explorer-q15", daemon=True
    )
    worker.start()
    try:
        yield types.SimpleNamespace(base=f"http://127.0.0.1:{port}")
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


@pytest.fixture()
def server(tmp_path):
    session = _session(tmp_path)
    _record_fixture_verdicts(session.verdicts)
    yield from _serve(session.index_path)


def _get_json(url: str):
    with urllib.request.urlopen(urllib.request.Request(url), timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_route_accepts_export_type_and_narrows_counts(server):
    status, payload = _get_json(server.base + "/api/verdict-summary?export_type=kinship")
    assert status == 200
    assert payload["kinds"]["person"]["correct"] == 1
    assert payload["kinds"]["person"]["still_open"] == 1

    # An unnamed scope is the default closure scope (M066/S04); the
    # explicit all-facts value is the unscoped view this pin compares.
    status, unfiltered = _get_json(
        server.base + "/api/verdict-summary?export_type=all-facts"
    )
    assert status == 200
    assert unfiltered["kinds"]["person"]["correct"] == 2


def test_route_rejects_an_unknown_export_type_with_400(server):
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        _get_json(server.base + "/api/verdict-summary?export_type=bogus")
    assert excinfo.value.code == 400
    body = json.loads(excinfo.value.read().decode("utf-8"))
    assert "unknown export type" in body["error"]
    assert "kinship" in body["error"]  # the honest list of known scopes


# ---------------------------------------------------------------------------
# Shell source pins
# ---------------------------------------------------------------------------

def _select_options(shell: str, element_id: str) -> tuple[list[str], list[str]]:
    match = re.search(
        rf'<select id="{re.escape(element_id)}">(.*?)</select>', shell, re.DOTALL
    )
    assert match is not None, f"missing <select id={element_id!r}>"
    body = match.group(1)
    labels = re.findall(r"<option[^>]*>([^<]*)</option>", body)
    values = re.findall(r'<option value="([^"]*)"', body)
    return values, labels


def test_facts_and_summary_panes_carry_the_labelled_export_select():
    shell = review_explorer._SHELL_HTML
    assert '<label for="open-export-type-filter">filter by export type</label>' in shell
    assert '<label for="summary-export-type-filter">filter by export type</label>' in shell
    for element_id in ("open-export-type-filter", "summary-export-type-filter"):
        values, labels = _select_options(shell, element_id)
        assert values == ["", *EXPORT_TYPE_ORDER]
        assert labels == ["All", *EXPORT_TYPE_ORDER]


def test_js_scope_list_matches_the_canonical_order():
    shell = review_explorer._SHELL_HTML
    match = re.search(r"var _EXPORT_TYPE_ORDER = \[(.*?)\];", shell, re.DOTALL)
    assert match is not None
    values = re.findall(r'"([^"]+)"', match.group(1))
    assert values == list(EXPORT_TYPE_ORDER)


def test_facts_filter_is_any_endpoint_over_export_types():
    """The client predicate mirrors the server: any named person in scope
    qualifies, and a person without export_types belongs to no scope."""
    shell = review_explorer._SHELL_HTML
    assert "function personInExportScope(personId, exportType)" in shell
    assert "(person.export_types || []).indexOf(exportType) !== -1" in shell
    assert "function rowMatchesExportType(row)" in shell
    assert "[row.person_id, row.person_a, row.person_b]" in shell
    zone = shell[shell.index("function renderOpenFactsList()"):]
    assert "var exportMatches = nameMatches.filter(rowMatchesExportType);" in zone
    assert "exportMatches.filter(function (row)" in zone, (
        "kind-chip counts must use the export-filtered rows"
    )
    assert 'openExportType !== ""' in zone, (
        "the showing-N-of-M hint must count the export filter as active"
    )


def test_summary_fetch_sends_the_scope_query_param():
    shell = review_explorer._SHELL_HTML
    zone = shell[shell.index("function renderVerdictSummary(reopenDrilldown)"):]
    zone = zone[:zone.index("function buildSummaryTable")]
    assert '"?export_type=" + encodeURIComponent(openExportType)' in zone


def test_one_shared_value_drives_both_selects():
    shell = review_explorer._SHELL_HTML
    assert "function applyExportTypeFilter(value, route)" in shell
    assert "openExportType = value || \"\";" in shell
    assert "[openExportTypeSelect, summaryExportTypeSelect].forEach" in shell
    assert (
        "openExportTypeSelect.addEventListener(\"change\"" in shell
        and "summaryExportTypeSelect.addEventListener(\"change\"" in shell
    )


def test_export_filter_is_routed_state_with_validation():
    """``ofe`` round-trips like the other Facts filters: serialized when
    set, parsed back, applied to both selects, and an unknown value is
    ignored rather than trusted."""
    shell = review_explorer._SHELL_HTML
    assert 'var OF_EXPORT_TYPE_PARAM = "ofe";' in shell
    assert "if (openExportType) { params.set(OF_EXPORT_TYPE_PARAM, openExportType); }" in shell
    assert "var ofe = q.get(OF_EXPORT_TYPE_PARAM);" in shell
    assert "state.ofe = ofe;" in shell
    assert '_EXPORT_TYPE_ORDER.indexOf(state.ofe) !== -1 ? state.ofe : ""' in shell
    assert "select.value = openExportType;" in shell


def test_summary_deep_link_keeps_the_shared_scope():
    """A drill-down into the Facts tab reuses the shared value, so a
    filtered count opens exactly the rows it counted."""
    shell = review_explorer._SHELL_HTML
    zone = shell[shell.index("function openFactKindState(kind, state)"):]
    zone = zone[:zone.index("function renderSummaryDrilldown")]
    assert "openExportType" not in zone, (
        "the deep link must not reset the shared export filter"
    )
    assert "navigateTab(\"open\", \"push\")" in zone
    assert "params.set(OF_EXPORT_TYPE_PARAM, openExportType)" in shell


def test_people_tab_filter_is_untouched():
    shell = review_explorer._SHELL_HTML
    assert '<select id="export-type-filter">' in shell
    zone = shell[shell.index("function renderPeople() {"):shell.index("function clearPerson() {")]
    assert "(p.export_types || []).indexOf(wantedType) !== -1" in zone
