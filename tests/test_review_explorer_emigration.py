"""M062/S02: emigration remarks are reviewable rows in the explorer.

S01 made a children-row remark shaped ``to <Destination>`` / ``nach
<Destination>`` a statement-backed ``emigration_destination`` field on the
Person; this slice proves the review surface renders it instead of hiding
it inside the birth fields.  Two halves, both offline:

1. **The data path.**  A subject whose two documents disagree about the
   destination (``Canada`` from document A wins on arrival, ``Caucasus``
   from document B loses) is built through the real ``PersonGraph`` API
   against synthetic pool names and ``example.invalid`` URLs only
   (INV-05), exported through the real ``export_review``, and served by
   the real ``build_server`` on an ephemeral loopback port.  The index
   must carry an ``emigration_destination`` fact with a ``fact_id`` (the
   verdict key), the winning destination, the verbatim row as evidence and
   the citing document; the ``statements`` list must carry BOTH claims
   with exactly one winner.  The loser's document enters the documents
   store even though only the winner's citation reaches
   ``fact_provenance`` -- the statement's own URL is cited.  ``POST
   /api/verdicts`` on the emigration ``fact_id`` then adjudicates it
   exactly like a vital fact (``/api/open`` reports it judged).

2. **The render.**  Source-pinned assertions over the embedded
   ``_SHELL_HTML`` (the established explorer pattern): a dedicated
   emigration section/table renders one row per statement with
   destination, verbatim evidence, the shared clickable document cell and
   the winner badge; the person-level disagreement flag is derived only
   from the served statement values; ``renderPerson`` places the section
   beside the derived facts and the generic statement list keeps its
   place and shape.
"""

from __future__ import annotations

import hashlib
import json
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from odessa_tool import review_explorer
from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_explorer import build_server
from odessa_tool.review_export import export_review

VARIANTS = load_variant_table()

SUBJECT = {"subject_given": "Wilhelm", "subject_surname": "Gruneberg"}

URL_A = "https://example.invalid/docs/children-a.txt"
URL_B = "https://example.invalid/docs/children-b.txt"
TEXT_A = "family sheet A: child Wilhelm Gruneberg   to Canada\n"
TEXT_B = "family sheet B: child Wilhelm Gruneberg   nach Caucasus\n"

# The destination text exactly as each document wrote it -- S01 keeps the
# remark verbatim, never normalized ("Kaukasus"/"Caucasus" stay distinct).
DEST_A = "Canada"
DEST_B = "Caucasus"

# The verbatim children-row line each document's claim cites.
EVIDENCE_A = "child Wilhelm Gruneberg   to Canada"
EVIDENCE_B = "child Wilhelm Gruneberg   nach Caucasus"


# ----------------------------------------------------------------------
# fixture rig: real graph -> real export -> real loopback server
# ----------------------------------------------------------------------


def _build_graph() -> PersonGraph:
    """One subject whose two documents state DIFFERENT destinations (A
    wins on arrival), plus a bystander carrying no statement at all."""
    g = PersonGraph()
    wilhelm = g.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    jakob = g.get_or_create_person("Jakob", "Brauer", VARIANTS, 1)

    g.merge_person_attrs(
        wilhelm.id,
        emigration_destination=DEST_A,
        fact_sources={
            "emigration_destination": FactSource(URL_A, EVIDENCE_A)
        },
    )
    g.merge_person_attrs(
        wilhelm.id,
        emigration_destination=DEST_B,
        fact_sources={
            "emigration_destination": FactSource(URL_B, EVIDENCE_B)
        },
    )
    g.merge_person_attrs(
        jakob.id, notes=["Unlinked same-name candidate -- verify separately."]
    )

    g.set_generation_root(wilhelm.id)
    return g


def _export(
    graph: PersonGraph, root: Path, document_texts: dict[str, str]
) -> tuple[Path, Path]:
    index_path = root / "subject_review.json"
    documents_dir = root / "subject_review_documents"
    export_review(
        graph,
        document_texts,
        {},
        index_path,
        documents_dir,
        **SUBJECT,
        linked_ids=None,
        review_graphs_dir=None,
    )
    return index_path, documents_dir


def _serve(index_path: Path) -> tuple[types.SimpleNamespace, threading.Thread, object]:
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(
        target=httpd.serve_forever, name="emigration-explorer", daemon=True
    )
    worker.start()
    return types.SimpleNamespace(base=f"http://127.0.0.1:{port}", port=port), worker, httpd


def _stop(httpd, worker) -> None:
    httpd.shutdown()
    httpd.server_close()
    worker.join(timeout=5)


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    root = tmp_path_factory.mktemp("emigration_export")
    index_path, documents_dir = _export(
        _build_graph(), root, {URL_A: TEXT_A, URL_B: TEXT_B}
    )
    srv, worker, httpd = _serve(index_path)
    try:
        yield types.SimpleNamespace(
            base=srv.base,
            port=srv.port,
            index_path=index_path,
            documents_dir=documents_dir,
        )
    finally:
        _stop(httpd, worker)


def _json(url: str) -> tuple[int, object]:
    request = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post(url: str, payload: dict) -> tuple[int, object]:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _person_payload(srv, person_id: str) -> dict:
    status, payload = _json(f"{srv.base}/api/people/{person_id}")
    assert status == 200, payload
    assert isinstance(payload, dict), payload
    return payload


def _store_filename(url: str) -> str:
    return f"{hashlib.sha1(url.encode('utf-8')).hexdigest()}.json"


def _fact(person: dict, field: str) -> dict:
    return next(f for f in person["facts"] if f["field"] == field)


def _statements(person: dict, field: str) -> list[dict]:
    return [s for s in person["statements"] if s["field"] == field]


def _index(served) -> dict:
    return json.loads(served.index_path.read_text(encoding="utf-8"))


# ----------------------------------------------------------------------
# 1. the export carries the emigration fact with verdict identity
# ----------------------------------------------------------------------


def test_export_emits_the_emigration_fact_with_a_verdict_key(served):
    index = _index(served)
    entry = next(p for p in index["people"] if p["id"] == "P1")
    fact = _fact(entry, "emigration_destination")

    assert fact["value"] == DEST_A, "the derived fact keeps the winning destination"
    assert fact["fact_id"] == "P1/emigration_destination"
    assert fact["stable_fact_id"] == f"{entry['stable_id']}/emigration_destination", (
        "the cross-crawl identity follows the same shape as every fact"
    )


def test_emigration_fact_cites_the_verbatim_row_and_document(served):
    entry = next(p for p in _index(served)["people"] if p["id"] == "P1")
    fact = _fact(entry, "emigration_destination")

    assert fact["document_url"] == URL_A
    assert fact["document"] == _store_filename(URL_A)
    assert fact["evidence_text"] == EVIDENCE_A, (
        "the citation is the children-row line verbatim, not a normalized value"
    )


def test_conflicting_destinations_keep_both_statements_with_one_winner(served):
    entry = next(p for p in _index(served)["people"] if p["id"] == "P1")
    emigrations = _statements(entry, "emigration_destination")

    assert [s["value"] for s in emigrations] == [DEST_A, DEST_B], (
        "a two-document disagreement must serve BOTH destinations"
    )
    winners = [s for s in emigrations if s["winner"]]
    assert len(winners) == 1
    assert winners[0]["value"] == _fact(entry, "emigration_destination")["value"] == DEST_A
    assert winners[0]["document_url"] == URL_A
    assert winners[0]["evidence"] == [{"evidence_text": EVIDENCE_A, "note": ""}]

    loser = next(s for s in emigrations if not s["winner"])
    assert loser["value"] == DEST_B
    assert loser["document_url"] == URL_B
    assert loser["evidence"] == [{"evidence_text": EVIDENCE_B, "note": ""}]


def test_a_statement_only_document_still_enters_the_documents_store(tmp_path):
    """Only the winner's citation reaches ``fact_provenance``; the losing
    claim names its document through ``statements`` alone.  That URL must
    still be cited, so a replay without the document text records an
    honest kind=absent entry rather than silently dropping the link."""
    root = tmp_path / "statement_only"
    index_path, _ = _export(_build_graph(), root, {URL_A: TEXT_A})
    index = json.loads(index_path.read_text(encoding="utf-8"))

    by_url = {doc["url"]: doc for doc in index["documents"]}
    assert URL_B in by_url, (
        "the loser's document is cited by its statement and must be listed"
    )
    assert by_url[URL_B]["kind"] == "absent"
    assert by_url[URL_A]["kind"] == "document"

    entry = next(p for p in index["people"] if p["id"] == "P1")
    loser = next(
        s for s in _statements(entry, "emigration_destination") if not s["winner"]
    )
    assert loser["document"] is None, "no held text means no stored document file"


# ----------------------------------------------------------------------
# 2. the served explorer payload and the correction path
# ----------------------------------------------------------------------


def test_served_person_carries_the_emigration_fact_and_both_statements(served):
    wilhelm = _person_payload(served, "P1")

    fact = _fact(wilhelm, "emigration_destination")
    assert fact["value"] == DEST_A
    assert fact["document_url"] == URL_A

    emigrations = _statements(wilhelm, "emigration_destination")
    assert [s["value"] for s in emigrations] == [DEST_A, DEST_B]
    assert sum(1 for s in emigrations if s["winner"]) == 1


def test_person_without_emigration_keeps_the_shapes(served):
    jakob = _person_payload(served, "P2")
    assert jakob["facts"] == []
    assert _statements(jakob, "emigration_destination") == []


def test_the_emigration_fact_is_a_reviewable_open_fact(served):
    status, payload = _json(f"{served.base}/api/open")
    assert status == 200, payload

    row = next(
        r for r in payload["rows"]
        if r.get("fact_id") == "P1/emigration_destination"
    )
    assert row["kind"] == "person"
    assert row["field"] == "emigration_destination"
    assert row["value"] == DEST_A
    assert row["counted"] is True and row["judged"] is False


def test_the_emigration_fact_can_be_corrected_through_the_verdict_route(tmp_path):
    """The same POST the vital facts use adjudicates the emigration fact:
    no separate correction path, no fact-kind special case."""
    root = tmp_path / "correction"
    index_path, _ = _export(_build_graph(), root, {URL_A: TEXT_A, URL_B: TEXT_B})
    srv, worker, httpd = _serve(index_path)
    try:
        status, payload = _post(
            f"{srv.base}/api/verdicts",
            {
                "fact_id": "P1/emigration_destination",
                "verdict": "correct",
                "comment": "",
                "person_id": "P1",
                "fact_kind": "person",
            },
        )
        assert status == 200, payload

        status, open_payload = _json(f"{srv.base}/api/open")
        assert status == 200, open_payload
        row = next(
            r for r in open_payload["rows"]
            if r.get("fact_id") == "P1/emigration_destination"
        )
        assert row["judged"] is True
        assert row["verdict"] == "correct"
        assert row["counted"] is False
    finally:
        _stop(httpd, worker)


# ----------------------------------------------------------------------
# 3. the shell renders it (source-pinned, the explorer's own pattern)
# ----------------------------------------------------------------------


def _shell_slice(start_marker: str, end_marker: str) -> str:
    shell = review_explorer._SHELL_HTML
    start = shell.index(start_marker)
    return shell[start:shell.index(end_marker, start)]


def test_shell_has_the_emigration_helpers_and_disagree_css():
    shell = review_explorer._SHELL_HTML
    for marker in ("function emigrationStatements", "function emigrationSection"):
        assert marker in shell, f"missing shell helper: {marker!r}"
    assert ".disagree-badge" in shell
    css = _shell_slice(".disagree-badge {", "}")
    assert "background" in css and "color" in css


def test_emigration_rows_filter_on_the_emigration_field():
    helper = _shell_slice("function emigrationStatements(", "function emigrationSection(")
    assert 'stmt.field === "emigration_destination"' in helper
    # A payload without the additive key degrades to the empty list.
    assert "(person.statements || [])" in helper


def test_render_person_renders_emigration_beside_the_facts_table():
    render_person = _shell_slice("function renderPerson(", "function closeDocumentView(")
    facts_table = render_person.index("factsTable(person.facts")
    emigration_call = render_person.index("emigrationSection(person)")
    statement_call = render_person.index("statementSection(person.statements || [])")
    graph = render_person.index("graphSection(person)")

    assert facts_table < emigration_call < statement_call < graph, (
        "emigration rows sit after the derived facts and before the generic "
        "statement list, which keeps its place"
    )


def test_emigration_table_columns_and_shared_cells():
    section = _shell_slice("function emigrationSection(", "function graphSection")
    assert '["destination", "evidence text", "document", "winner"]' in section, (
        "emigration columns drifted from destination/evidence/document/winner"
    )
    assert "provenanceCell(stmt.document, stmt.document_url" in section, (
        "the document cell must reuse the shared clickable provenance renderer"
    )
    assert "statementEvidence(evidenceList)" in section
    assert "if (stmt.winner) {" in section
    assert section.count("winner-badge") == 1, (
        "the badge is built exactly once, inside the guarded branch"
    )


def test_disagree_flag_is_derived_only_from_statement_values():
    section = _shell_slice("function emigrationSection(", "function graphSection")

    assert "destinations.indexOf(value) === -1" in section
    assert "destinations.length > 1" in section
    assert '"disagree-badge"' in section
    assert '"conflicting destinations"' in section
    # The flag never re-derives the winner from the derived fact rows.
    assert "person.facts" not in section


def test_emigration_section_is_silent_without_emigration_statements():
    section = _shell_slice("function emigrationSection(", "function graphSection")
    assert "if (!statements.length) { return box; }" in section, (
        "a person with no emigration statement renders nothing extra"
    )
    assert section.index("!statements.length") < section.index('el("h3"')


def test_emigration_section_never_builds_markup_from_data():
    section = _shell_slice("function emigrationSection(", "function graphSection")
    for marker in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert marker not in section, (
            f"markup-building marker in the emigration view: {marker!r}"
        )
