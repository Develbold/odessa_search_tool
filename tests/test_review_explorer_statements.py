"""M065/S04 T02: the durable proof that the explorer surfaces the additive
per-person ``statements`` list beside the derived ``facts`` (R112).

S02 proved the review index carries every document's own claim (D193);
S04 proves the explorer a reviewer actually opens shows them.  Two halves,
both offline:

1. **The data path.**  A subject whose two documents disagree on the birth
   year (``15 Dec 1891`` from document A wins on arrival, ``1895`` from
   document B) is built through the real ``PersonGraph`` API against
   synthetic pool names and ``example.invalid`` URLs only (INV-05),
   exported through the real ``export_review``, and served by the real
   ``build_server`` on an ephemeral loopback port.  ``GET /api/people/P1``
   must carry both birth-year statements -- both raw values, both
   documents, exactly one winner -- and the winner must be the same value
   and document the derived ``facts`` row keeps.  A person with no claims
   keeps the always-present empty list; a pre-S02 (schema 1) index served
   by the same explorer carries no ``statements`` key at all.

2. **The render.**  Source-pinned assertions over the embedded
   ``_SHELL_HTML`` (the established explorer pattern, mirroring
   ``tests/test_review_explorer.py``): the statement section/table
   helpers exist, ``renderPerson`` calls the section beside the facts
   table, the document cell reuses the shared ``provenanceCell`` (so both
   saying documents are clickable/openable), the empty payload degrades to
   the honest "no statements recorded" note, and the winner badge is
   emitted strictly on ``stmt.winner`` truthiness -- never re-derived from
   ``person.facts`` on the client.
"""

from __future__ import annotations

import hashlib
import json
import shutil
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

URL_A = "https://example.invalid/docs/family-a.txt"
URL_B = "https://example.invalid/docs/family-b.txt"
TEXT_A = "family sheet A: Wilhelm Gruneberg b. 15 Dec 1891 Waldheim\n"
TEXT_B = "family sheet B: Wilhelm Gruneberg b. 1895 Waldheim\n"

# The raw stated text each document wrote -- never a normalized year
# (MEM990).  A is merged first, so the derived fact keeps A.
STATED_A = "15 Dec 1891"
STATED_B = "1895"

EVIDENCE_A = "b. 15 Dec 1891 Waldheim"
EVIDENCE_B = "b. 1895 Waldheim"


# ----------------------------------------------------------------------
# fixture rig: real graph -> real export -> real loopback server
# ----------------------------------------------------------------------


def _build_graph() -> PersonGraph:
    """One subject whose two documents disagree on the birth year, plus a
    bystander carrying no vital at all (the always-present empty list)."""
    g = PersonGraph()
    wilhelm = g.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    jakob = g.get_or_create_person("Jakob", "Brauer", VARIANTS, 1)

    g.merge_person_attrs(
        wilhelm.id,
        birth_year=STATED_A,
        fact_sources={"birth_year": FactSource(URL_A, EVIDENCE_A)},
    )
    g.merge_person_attrs(
        wilhelm.id,
        birth_year=STATED_B,
        fact_sources={"birth_year": FactSource(URL_B, EVIDENCE_B)},
    )
    # Jakob has no statements: his entry still carries `statements: []`.
    g.merge_person_attrs(
        jakob.id, notes=["Unlinked same-name candidate -- verify separately."]
    )

    g.set_generation_root(wilhelm.id)
    return g


def _export(graph: PersonGraph, root: Path) -> tuple[Path, Path]:
    index_path = root / "subject_review.json"
    documents_dir = root / "subject_review_documents"
    export_review(
        graph,
        {URL_A: TEXT_A, URL_B: TEXT_B},
        {},
        index_path,
        documents_dir,
        **SUBJECT,
        linked_ids=None,
        review_graphs_dir=None,
    )
    return index_path, documents_dir


def _serve(index_path: Path) -> tuple[types.SimpleNamespace, threading.Thread, object]:
    """Bind the real explorer on ("127.0.0.1", 0) in a daemon thread --
    the in-process demo rig tests/test_review_explorer.py uses."""
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(target=httpd.serve_forever, name="statement-explorer", daemon=True)
    worker.start()
    return types.SimpleNamespace(base=f"http://127.0.0.1:{port}", port=port), worker, httpd


def _stop(httpd, worker) -> None:
    httpd.shutdown()
    httpd.server_close()
    worker.join(timeout=5)


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    root = tmp_path_factory.mktemp("statement_export")
    index_path, documents_dir = _export(_build_graph(), root)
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
    """urlopen as the browser stand-in; error statuses return their body."""
    request = urllib.request.Request(url)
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


def _statements(person: dict, field: str) -> list[dict]:
    return [s for s in person["statements"] if s["field"] == field]


def _fact(person: dict, field: str) -> dict:
    return next(f for f in person["facts"] if f["field"] == field)


# ----------------------------------------------------------------------
# 1. the served payload carries both statements and exactly one winner
# ----------------------------------------------------------------------


def test_served_person_carries_both_disagreeing_statements(served):
    wilhelm = _person_payload(served, "P1")

    birth = _statements(wilhelm, "birth_year")
    assert len(birth) == 2, (
        "a two-document disagreement must serve BOTH claims; got "
        f"{[s['value'] for s in birth]}"
    )
    # Arrival order, and the raw stated text -- not a normalized year.
    assert [s["value"] for s in birth] == [STATED_A, STATED_B]


def test_served_statements_name_both_documents(served):
    wilhelm = _person_payload(served, "P1")
    by_value = {s["value"]: s for s in _statements(wilhelm, "birth_year")}
    first, second = by_value[STATED_A], by_value[STATED_B]

    assert first["document_url"] == URL_A
    assert first["document"] == _store_filename(URL_A)
    assert second["document_url"] == URL_B
    assert second["document"] == _store_filename(URL_B)

    # Each claim keeps its own matched evidence row, so the reviewer sees
    # the snippet the value was read from.
    assert first["evidence"] == [{"evidence_text": EVIDENCE_A, "note": ""}]
    assert second["evidence"] == [{"evidence_text": EVIDENCE_B, "note": ""}]
    # Separate in-run handles, so the two rows are distinguishable.
    assert first["statement_id"] != second["statement_id"]


def test_exactly_one_winner_and_it_is_the_derived_fact(served):
    wilhelm = _person_payload(served, "P1")
    birth = _statements(wilhelm, "birth_year")
    fact = _fact(wilhelm, "birth_year")

    winners = [s for s in birth if s["winner"]]
    assert len(winners) == 1, "exactly one statement may be the winner"

    # The winner is the ONLY link between `statements` and `facts`, and
    # the two must agree on both the raw value and the citing document.
    assert winners[0]["value"] == fact["value"] == STATED_A
    assert winners[0]["document_url"] == fact["document_url"] == URL_A
    assert fact["document"] == _store_filename(URL_A)
    # And the loser is explicitly marked, not merely absent from the winners.
    losers = [s for s in birth if not s["winner"]]
    assert [s["value"] for s in losers] == [STATED_B]


def test_person_without_claims_keeps_the_empty_statements_list(served):
    jakob = _person_payload(served, "P2")
    assert jakob["statements"] == []
    # A pre-S02 payload has no key at all -- `person.statements || []` in
    # the shell is what keeps that from throwing (pinned below).
    assert jakob["facts"] == []
    assert "statements" in jakob, "the key is always present, empty like facts"


def test_the_index_and_the_served_payload_agree(served):
    """`person_payload` copies the index entry through verbatim -- the
    explorer invents nothing between export and browser."""
    index = json.loads(served.index_path.read_text(encoding="utf-8"))
    entry = next(p for p in index["people"] if p["id"] == "P1")
    assert _person_payload(served, "P1")["statements"] == entry["statements"]


# ----------------------------------------------------------------------
# 2. the shell renders it (source-pinned, the explorer's own pattern)
# ----------------------------------------------------------------------


def _shell_slice(start_marker: str, end_marker: str) -> str:
    shell = review_explorer._SHELL_HTML
    start = shell.index(start_marker)
    return shell[start:shell.index(end_marker, start)]


def test_shell_has_the_statement_helpers():
    shell = review_explorer._SHELL_HTML
    for marker in (
        "function statementSection",
        "function statementsTable",
        "function statementEvidence",
    ):
        assert marker in shell, f"missing shell helper: {marker!r}"


def test_shell_has_the_winner_badge_css():
    shell = review_explorer._SHELL_HTML
    assert ".winner-badge" in shell
    css = _shell_slice(".winner-badge {", "}")
    assert "background" in css and "color" in css


def test_render_person_calls_the_statement_section_beside_the_facts_table():
    render_person = _shell_slice("function renderPerson(", "function closeDocumentView(")
    facts_heading = render_person.index('el("h3", null, "derived vital facts")')
    facts_table = render_person.index("factsTable(person.facts")
    call = render_person.index("statementSection(person.statements")
    graph = render_person.index("graphSection(person)")

    assert facts_heading < facts_table < call < graph, (
        "the statement view must sit directly after the derived facts table "
        "and before the graph section"
    )
    # `|| []` is the degradation for a payload without the additive key.
    assert "statementSection(person.statements || [])" in render_person


def test_empty_statements_degrade_to_the_honest_note():
    section = _shell_slice("function statementSection(", "function graphFailedNote(")
    assert '"no statements recorded"' in section
    assert "!statements || !statements.length" in section, (
        "the empty/missing list must take the note branch, never the table"
    )
    assert "statementsTable(statements)" in section


def test_statement_table_columns_and_shared_cells():
    table = _shell_slice("function statementsTable(", "function statementSection(")

    # The five columns the slice names, in order.
    assert (
        '["field", "value", "evidence text", "document", "winner"]' in table
    ), "statement columns drifted from field/value/evidence/document/winner"
    # The document cell reuses the shared provenance renderer, so each
    # saying document is clickable/openable exactly like a fact's.
    assert "provenanceCell(stmt.document, stmt.document_url" in table
    # Evidence goes through the shared evidenceCell shape.
    assert "statementEvidence(" in table
    evidence_fn = _shell_slice("function statementEvidence(", "function statementsTable(")
    assert "evidenceCell(" in evidence_fn
    assert '"no evidence text"' in evidence_fn


def test_winner_badge_is_emitted_strictly_on_stmt_winner_truthiness():
    table = _shell_slice("function statementsTable(", "function statementSection(")

    guard = "if (stmt.winner) {"
    assert guard in table, "the winner cell must be guarded on stmt.winner"
    assert table.count("winner-badge") == 1, (
        "the badge is built exactly once, inside the guarded branch"
    )

    # Slice the guard's brace block and prove the badge lives inside it.
    open_at = table.index("{", table.index(guard))
    depth = 0
    close_at = open_at
    for offset, char in enumerate(table[open_at:], start=open_at):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                close_at = offset
                break
    block = table[open_at:close_at + 1]
    assert "winner-badge" in block
    assert "winner" in block

    # No inverted or equality-based re-derivation of the winner.
    for variant in ("!stmt.winner", "stmt.winner ==", "stmt.winner !="):
        assert variant not in table, f"client-side winner re-derivation: {variant!r}"
    # And it never consults the derived facts to decide -- the exporter's
    # merge decision is the single source of truth.
    assert "person.facts" not in table


def test_statement_view_never_builds_markup_from_data():
    start = review_explorer._SHELL_HTML.index("function statementEvidence(")
    end = review_explorer._SHELL_HTML.index("function graphSection")
    statement_code = review_explorer._SHELL_HTML[start:end]
    for marker in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert marker not in statement_code, (
            f"markup-building marker in the statement view: {marker!r}"
        )


# ----------------------------------------------------------------------
# 3. a pre-S02 (schema 1) index still serves -- display degradation only
# ----------------------------------------------------------------------


def _v1_index_root(index_path: Path, documents_dir: Path, root: Path) -> Path:
    """The same export expressed as a schema-1 index: only the schema
    number moves and the additive per-person ``statements`` key goes.  The
    documents store is copied so the index still loads."""
    root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(documents_dir, root / documents_dir.name)
    index = json.loads(index_path.read_text(encoding="utf-8"))
    index["schema_version"] = 1
    for person in index["people"]:
        person.pop("statements")
    v1_path = root / index_path.name
    v1_path.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    return v1_path


def test_schema_1_index_serves_without_the_statements_key(served, tmp_path):
    v1_path = _v1_index_root(served.index_path, served.documents_dir, tmp_path)
    srv, worker, httpd = _serve(v1_path)
    try:
        wilhelm = _person_payload(srv, "P1")
        # The explorer invents nothing: a pre-S02 export simply has no
        # statement data, and the shell's `|| []` fallback (pinned above)
        # turns that into the honest "no statements recorded" note.
        assert "statements" not in wilhelm
        assert _fact(wilhelm, "birth_year")["value"] == STATED_A
    finally:
        _stop(httpd, worker)
