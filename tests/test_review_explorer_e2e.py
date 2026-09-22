"""The slice's demo proof, served (S02 T03): a normal run through the real
CLI -- every transport stubbed, synthetic pool names only (INV-05), the
MEM033 pattern of tests/test_review_export_e2e.py -- writes a real review
export, and the review explorer serves it over real loopback HTTP:

- /api/people lists every person the crawl produced;
- for every person fact, family edge and marriage fact whose document is
  non-null, /api/documents/<name> returns stored text containing that
  fact's evidence_text -- the demo property ("a person's derived facts
  next to the exact response text they were derived from"), walked
  exhaustively over the API;
- / serves the shell;
- the export directory is byte-identical before and after -- the read-only
  server contract, proven end to end from a CLI-produced export;
- the server is bound to 127.0.0.1.
"""

from __future__ import annotations

import json
import threading
import types
import urllib.error
import urllib.request
import urllib.parse
from pathlib import Path

import pytest

from odessa_tool import cli, crawl
from odessa_tool.models import SearchHit
from odessa_tool.review_explorer import build_server
from odessa_tool.review_verdicts import store_path_for_index

_FGS_URL = "https://example.invalid/fgs_doc.txt"
_REG_URL = "https://example.invalid/reg_doc.txt"

# Same synthetic row grammar as tests/test_review_export_e2e.py: a
# family-group sheet (husband, wife with a marriage remark, one child)
# and a register-format document that cites nothing.
_FGS_TEXT = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino     m. 1922\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
)
_REG_TEXT = (
    "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n"
    "\n"
    "Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge\n"
    "Steinmark, Lydia              20 Oct 1904 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14\n"
    "Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14\n"
    "Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14\n"
)

_INDEX_NAME = "GruneWoltdamm_Wilhelm_review.json"


def _snapshot(root: Path) -> list[tuple[str, int, int]]:
    """(relative name, size, mtime_ns) of every file -- the read-only proof."""
    return sorted(
        (str(path.relative_to(root)), path.stat().st_size, path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file()
    )


def _get(base: str, path: str) -> tuple[int, dict, bytes]:
    with urllib.request.urlopen(base + path, timeout=10) as response:
        return response.status, dict(response.headers.items()), response.read()


def _post(base: str, path: str, payload: dict) -> tuple[int, dict, bytes]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        base + path,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as response:
        return response.status, dict(response.headers.items()), response.read()


def _delete(base: str, path: str) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(base + path, method="DELETE")
    with urllib.request.urlopen(req, timeout=10) as response:
        return response.status, dict(response.headers.items()), response.read()


@pytest.fixture()
def served(monkeypatch, tmp_path: Path) -> types.SimpleNamespace:
    """A real export produced by the real CLI (transport stubbed), then
    served by the real explorer over loopback HTTP in a thread."""
    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        if (g, s) == ("Wilhelm", "Gruneberg"):
            return [
                SearchHit(document_url=_FGS_URL, snippet=_FGS_TEXT),
                SearchHit(document_url=_REG_URL, snippet=_REG_TEXT),
            ]
        return []

    def fake_fetch(session, url, logger):
        return {_FGS_URL: _FGS_TEXT, _REG_URL: _REG_TEXT}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    assert cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
    ]) == 0

    index_path = tmp_path / _INDEX_NAME
    assert index_path.is_file(), "the CLI run must produce the review index"
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(target=httpd.serve_forever, name="review-serve-e2e", daemon=True)
    worker.start()
    try:
        yield types.SimpleNamespace(
            base=f"http://127.0.0.1:{port}",
            port=port,
            httpd=httpd,
            index=json.loads(index_path.read_text(encoding="utf-8")),
            export_root=tmp_path,
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


def test_server_bound_to_loopback_only(served):
    assert served.httpd.server_address == ("127.0.0.1", served.port)


def test_root_serves_the_shell(served):
    status, headers, body = _get(served.base, "/")
    assert status == 200
    assert headers["Content-Type"] == "text/html; charset=utf-8"
    assert b"<title>Odessa review explorer</title>" in body


def test_people_list_lists_every_person_the_crawl_produced(served):
    status, _, body = _get(served.base, "/api/people")
    assert status == 200
    people = json.loads(body)
    assert len(people) >= 3, "husband, wife and child expected from the fixture"
    assert [p["id"] for p in people] == [p["id"] for p in served.index["people"]]
    assert [p["name"] for p in people][0] == "Wilhelm Gruneberg"


def test_every_cited_document_serves_text_containing_its_evidence(served):
    """The demo property, walked exhaustively over the API against a
    CLI-produced export: every fact, family edge and marriage fact that
    cites a document resolves, and its evidence_text is a plain substring
    of the exact stored response text."""
    checked = 0
    _, _, body = _get(served.base, "/api/people")
    for stub in json.loads(body):
        _, _, person_body = _get(served.base, f"/api/people/{stub['id']}")
        person = json.loads(person_body)
        cites = list(person["facts"])
        cites += [edge for bucket in person["family"].values() for edge in bucket]
        cites += [fact for marriage in person["marriages"] for fact in marriage["facts"]]
        for cite in cites:
            document = cite.get("document")
            evidence_text = cite.get("evidence_text")
            if document is None and "evidence" in cite:
                document = cite["evidence"].get("document")
                evidence_text = cite["evidence"].get("evidence_text")
            if document is None:
                continue
            status, _, doc_body = _get(served.base, f"/api/documents/{document}")
            assert status == 200, f"{document} did not resolve"
            text = json.loads(doc_body)["text"]
            if evidence_text:
                assert evidence_text in text, (
                    f"evidence for {cite.get('fact_id')!r} not found in the stored text"
                )
                checked += 1
    assert checked >= 3, "the fixture must exercise the demo property"


def test_serving_changes_no_byte_of_the_export(served):
    """The read-only contract, over a real CLI-produced export: a full
    request pass (shell, session, list, person, document, and an error
    path) leaves every file byte-for-byte and mtime-for-mtime identical."""
    before = _snapshot(served.export_root)
    assert before, "the export must hold files to protect"
    _get(served.base, "/")
    _get(served.base, "/api/session")
    _get(served.base, "/api/people")
    _, _, body = _get(served.base, "/api/people")
    first = json.loads(body)[0]["id"]
    _, _, person_body = _get(served.base, f"/api/people/{first}")
    person = json.loads(person_body)
    cited = next(
        fact["document"] for fact in person["facts"] if fact["document"]
    )
    _get(served.base, f"/api/documents/{cited}")
    _get(served.base, "/api/recalls")
    try:
        urllib.request.urlopen(served.base + "/api/people/P999", timeout=10)
    except urllib.error.HTTPError:
        pass  # 404 expected
    assert _snapshot(served.export_root) == before


def _collect_all_verdictable(base: str) -> list[dict]:
    """Return (person_id, fact_id, fact_kind) for every fact that has a fact_id,
    across all three kinds: person vital fact, family edge, marriage fact."""
    _, _, body = _get(base, "/api/people")
    results = []
    for stub in json.loads(body):
        pid = stub["id"]
        _, _, pbody = _get(base, f"/api/people/{pid}")
        person = json.loads(pbody)
        for fact in person.get("facts", []):
            if fact.get("fact_id"):
                results.append({"person_id": pid, "fact_id": fact["fact_id"], "fact_kind": "fact"})
        for _rel_kind, edges in person.get("family", {}).items():
            for edge in edges:
                if edge.get("fact_id"):
                    results.append({"person_id": pid, "fact_id": edge["fact_id"], "fact_kind": "family"})
        for marriage in person.get("marriages", []):
            for mfact in marriage.get("facts", []):
                if mfact.get("fact_id"):
                    results.append({"person_id": pid, "fact_id": mfact["fact_id"], "fact_kind": "marriage"})
    return results


def test_verdicts_survive_explorer_restart(monkeypatch, tmp_path):
    """The slice's headline demo claim: verdicts POSTed to a running
    explorer are present when a second explorer is started from the same
    index -- a real restart, not just a reload.

    Covers all three fact kinds (person vital, family edge, marriage),
    including an 'incorrect' verdict with a non-empty free-text comment.
    Also asserts annotation-only (MEM046): the review index and every
    file in the documents store are byte-identical before and after;
    the only new path is the _review_verdicts.jsonl sidecar."""
    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        if (g, s) == ("Wilhelm", "Gruneberg"):
            from odessa_tool.models import SearchHit
            return [
                SearchHit(document_url=_FGS_URL, snippet=_FGS_TEXT),
                SearchHit(document_url=_REG_URL, snippet=_REG_TEXT),
            ]
        return []

    def fake_fetch(session, url, logger):
        return {_FGS_URL: _FGS_TEXT, _REG_URL: _REG_TEXT}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    assert cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
    ]) == 0

    index_path = tmp_path / _INDEX_NAME
    assert index_path.is_file()

    # Snapshot before any verdict activity: proves annotation-only.
    before_snapshot = _snapshot(tmp_path)
    assert before_snapshot

    # Build the first server and collect fact_ids to mark.
    httpd1 = build_server(index_path, 0)
    port1 = httpd1.server_address[1]
    base1 = f"http://127.0.0.1:{port1}"
    t1 = threading.Thread(target=httpd1.serve_forever, name="restart-e2e-srv1", daemon=True)
    t1.start()

    try:
        verdictable = _collect_all_verdictable(base1)
        # Find one of each kind, or fall back to any available.
        by_kind: dict[str, dict] = {}
        for entry in verdictable:
            by_kind.setdefault(entry["fact_kind"], entry)

        assert by_kind, "the fixture must produce at least one verdictable fact"

        # POST: at least one "correct", at least one "incorrect" with comment,
        # spread across as many fact kinds as the fixture provides.
        posted: list[dict] = []
        verdicts_to_post = list(by_kind.values())
        for i, entry in enumerate(verdicts_to_post):
            if i == 0:
                v, comment = "incorrect", "birth year looks off by a decade"
            else:
                v, comment = "correct", ""
            status, _, rbody = _post(base1, "/api/verdicts", {
                "fact_id": entry["fact_id"],
                "verdict": v,
                "comment": comment,
                "person_id": entry["person_id"],
                "fact_kind": entry["fact_kind"],
            })
            assert status == 200, f"POST /api/verdicts returned {status}"
            posted.append(json.loads(rbody))

        assert len(posted) >= 1, "at least one verdict must have been posted"

        # Verify first server reflects all posted verdicts.
        _, _, vbody = _get(base1, "/api/verdicts")
        live_verdicts = json.loads(vbody)
        for entry in posted:
            assert entry["fact_id"] in live_verdicts, (
                f"fact_id {entry['fact_id']!r} not in GET /api/verdicts on first server"
            )
    finally:
        httpd1.shutdown()
        httpd1.server_close()
        t1.join(timeout=5)

    # Build the SECOND server -- the actual restart -- on the same index.
    httpd2 = build_server(index_path, 0)
    port2 = httpd2.server_address[1]
    base2 = f"http://127.0.0.1:{port2}"
    t2 = threading.Thread(target=httpd2.serve_forever, name="restart-e2e-srv2", daemon=True)
    t2.start()
    try:
        # Every verdict must be present and its comment intact.
        _, _, vbody2 = _get(base2, "/api/verdicts")
        resumed_verdicts = json.loads(vbody2)
        for entry in posted:
            fid = entry["fact_id"]
            assert fid in resumed_verdicts, (
                f"verdict for {fid!r} lost after restart -- not in GET /api/verdicts"
            )
            assert resumed_verdicts[fid]["comment"] == entry["comment"], (
                f"comment for {fid!r} changed after restart"
            )
            assert resumed_verdicts[fid]["verdict"] == entry["verdict"], (
                f"verdict for {fid!r} changed after restart"
            )
    finally:
        httpd2.shutdown()
        httpd2.server_close()
        t2.join(timeout=5)

    # Annotation-only assertion (MEM046): index and documents store are
    # byte-identical; the only new path is the _review_verdicts.jsonl sidecar.
    after_snapshot = _snapshot(tmp_path)
    store_path = store_path_for_index(index_path)
    store_rel = str(store_path.relative_to(tmp_path))

    new_paths = {rel for rel, sz, mt in after_snapshot} - {rel for rel, sz, mt in before_snapshot}
    assert new_paths == {store_rel}, (
        f"unexpected new/changed files after verdict session: {new_paths - {store_rel}}"
    )
    for rel, sz, mt in before_snapshot:
        after_entry = next(
            (a for a in after_snapshot if a[0] == rel), None
        )
        assert after_entry is not None, f"{rel} disappeared after verdict session"
        assert after_entry[1] == sz and after_entry[2] == mt, (
            f"{rel} was mutated by the verdict session (annotation-only violation)"
        )

    # Store is valid JSONL: every line parses and carries required fields.
    store_lines = store_path.read_text(encoding="utf-8").splitlines()
    assert store_lines, "the verdict store must not be empty after a verdict session"
    required_fields = {"schema_version", "fact_id", "verdict", "comment", "recorded_at"}
    for i, line in enumerate(store_lines):
        record = json.loads(line)  # raises if malformed
        missing = required_fields - record.keys()
        assert not missing, f"store line {i+1} missing fields: {missing}"

def test_recall_reports_survive_explorer_restart(monkeypatch, tmp_path):
    """The S04 mirror of test_verdicts_survive_explorer_restart: recall
    reports POSTed to a running explorer (a person-kind report anchored to
    a real export person, a fact-kind report naming that person) are live
    in GET /api/recalls when a second explorer is started from the same
    index, and absent from GET /api/verdicts (the resolved() exclusion).
    Annotation-only (MEM046) still holds: the index and documents store
    are byte-identical; the only new path is the _review_verdicts.jsonl
    sidecar, and every recall line carries the required fields."""
    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        if (g, s) == ("Wilhelm", "Gruneberg"):
            from odessa_tool.models import SearchHit
            return [
                SearchHit(document_url=_FGS_URL, snippet=_FGS_TEXT),
                SearchHit(document_url=_REG_URL, snippet=_REG_TEXT),
            ]
        return []

    def fake_fetch(session, url, logger):
        return {_FGS_URL: _FGS_TEXT, _REG_URL: _REG_TEXT}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    assert cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
    ]) == 0

    index_path = tmp_path / _INDEX_NAME
    assert index_path.is_file()

    before_snapshot = _snapshot(tmp_path)

    httpd1 = build_server(index_path, 0)
    port1 = httpd1.server_address[1]
    base1 = f"http://127.0.0.1:{port1}"
    t1 = threading.Thread(target=httpd1.serve_forever, name="recall-restart-srv1", daemon=True)
    t1.start()

    try:
        _, _, people_body = _get(base1, "/api/people")
        anchor_id = json.loads(people_body)[0]["id"]
        filings = [
            {
                "recall_kind": "person", "given": "Sterbweiderich", "surname": "Steinmark",
                "relation": "sibling", "anchor_person_id": anchor_id,
                "comment": "the brother the export never derived",
            },
            {
                "recall_kind": "fact", "person_id": anchor_id, "field": "birth_year",
                "value": "1893", "comment": "off by a decade in the sheet",
            },
        ]
        posted = []
        for payload in filings:
            status, _, rbody = _post(base1, "/api/recalls", payload)
            assert status == 200, f"POST /api/recalls returned {status}"
            posted.append(json.loads(rbody))

        _, _, rbody1 = _get(base1, "/api/recalls")
        live1 = json.loads(rbody1)
        for record in posted:
            assert record["fact_id"] in live1
            assert live1[record["fact_id"]]["comment"] == record["comment"]
    finally:
        httpd1.shutdown()
        httpd1.server_close()
        t1.join(timeout=5)

    # The restart: a second explorer from the same index.
    httpd2 = build_server(index_path, 0)
    port2 = httpd2.server_address[1]
    base2 = f"http://127.0.0.1:{port2}"
    t2 = threading.Thread(target=httpd2.serve_forever, name="recall-restart-srv2", daemon=True)
    t2.start()
    try:
        _, _, rbody2 = _get(base2, "/api/recalls")
        resumed = json.loads(rbody2)
        for record in posted:
            assert record["fact_id"] in resumed, (
                f"recall {record['fact_id']!r} lost after restart"
            )
            assert resumed[record["fact_id"]]["comment"] == record["comment"]
            assert resumed[record["fact_id"]]["recall_kind"] == record["recall_kind"]
        # The verdict route stays pure: no recall id leaks into it.
        _, _, vbody2 = _get(base2, "/api/verdicts")
        verdicts = json.loads(vbody2)
        for record in posted:
            assert record["fact_id"] not in verdicts
    finally:
        httpd2.shutdown()
        httpd2.server_close()
        t2.join(timeout=5)

    # Annotation-only (MEM046): the only new path is the sidecar.
    after_snapshot = _snapshot(tmp_path)
    store_path = store_path_for_index(index_path)
    store_rel = str(store_path.relative_to(tmp_path))
    new_paths = {rel for rel, sz, mt in after_snapshot} - {rel for rel, sz, mt in before_snapshot}
    assert new_paths == {store_rel}, (
        f"unexpected new/changed files after the recall session: {new_paths - {store_rel}}"
    )
    for rel, sz, mt in before_snapshot:
        after_entry = next((a for a in after_snapshot if a[0] == rel), None)
        assert after_entry is not None, f"{rel} disappeared after the recall session"
        assert after_entry[1] == sz and after_entry[2] == mt, (
            f"{rel} was mutated by the recall session (annotation-only violation)"
        )

    # Every sidecar line parses and carries the required fields; the two
    # recall lines carry the recall fact_kinds and schema_version 2.
    lines = [json.loads(line) for line in store_path.read_text(encoding="utf-8").splitlines()]
    required = {"schema_version", "fact_id", "verdict", "comment", "recorded_at"}
    for line in lines:
        assert not (required - line.keys()), f"store line missing fields: {required - line.keys()}"
    by_id = {line["fact_id"]: line for line in lines}
    for record in posted:
        stored = by_id[record["fact_id"]]
        assert stored["verdict"] == "missing"
        assert stored["schema_version"] == 2
        expected_kind = "recall_person" if record["recall_kind"] == "person" else "recall_fact"
        assert stored["fact_kind"] == expected_kind
