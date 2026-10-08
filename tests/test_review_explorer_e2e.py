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
import re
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
    request pass (shell, session, list, person, document, graph, and an
    error path) leaves every file byte-for-byte and mtime-for-mtime
    identical."""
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
    # Graph GETs: one for the first person (present or absent), plus a
    # traversal attempt -- both must leave the export untouched.
    graph_file = person.get("graph", {}).get("file")
    if graph_file:
        _get(served.base, f"/api/graphs/{graph_file}")
    try:
        urllib.request.urlopen(
            served.base + "/api/graphs/..%2F..%2Fsecret.txt", timeout=10
        )
    except urllib.error.HTTPError:
        pass  # 404 expected
    try:
        urllib.request.urlopen(served.base + "/api/people/P999", timeout=10)
    except urllib.error.HTTPError:
        pass  # 404 expected
    assert _snapshot(served.export_root) == before


# -- linked-GEDCOM membership badge (S03 T03) ---------------------------


def _indi_names(ged_path: Path) -> set[str]:
    """The INDI NAME strings ("Given /Surname/") of one GEDCOM file --
    same extraction as tests/test_review_export_e2e.py's helper: NAME
    lines are tracked per record, so the SUBM record's NAME never
    pollutes the set."""
    names = []
    in_indi = False
    for line in ged_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("0 "):
            in_indi = line.endswith(" INDI")
        elif in_indi and line.startswith("1 NAME "):
            names.append(line[len("1 NAME "):])
    return set(names)


def test_api_people_exposes_linked_gedcom_agreeing_with_the_exported_ged(served):
    """S03 T03: a gedcom+review run (the CLI defaults) serves every
    /api/people entry with the linked_gedcom field, and the True set
    agrees with the people the exported linked GEDCOM actually contains
    -- the badge's source is the real membership.  Entry sets are
    compared by exported NAME strings, because the GEDCOM remaps person
    ids to @Ix@ xrefs."""
    status, _, body = _get(served.base, "/api/people")
    assert status == 200
    people = json.loads(body)
    assert people, "fixture must produce at least one person"
    assert all("linked_gedcom" in person for person in people), (
        "/api/people entries must expose the linked_gedcom field"
    )
    assert all(isinstance(person["linked_gedcom"], bool) for person in people)

    # The badge's true set names exactly the linked GEDCOM's INDI contents.
    index_by_id = {person["id"]: person for person in served.index["people"]}
    true_names = {
        f"{index_by_id[p['id']]['primary_given']} /{index_by_id[p['id']]['primary_surname']}/"
        for p in people if p["linked_gedcom"]
    }
    assert true_names, "the subject at least is always linked"
    exported = _indi_names(served.export_root / "GruneWoltdamm_Wilhelm_linked.ged")
    assert exported == true_names, (
        "the linked_gedcom-true /api/people entries must agree with the people "
        "written into the exported linked GEDCOM"
    )

    # The detail payload passes the same bool through verbatim.
    for stub in people:
        _, _, person_body = _get(served.base, f"/api/people/{stub['id']}")
        detail = json.loads(person_body)
        assert detail["linked_gedcom"] == stub["linked_gedcom"], (
            f"person {stub['id']} detail must pass linked_gedcom through unaltered"
        )


def test_s02_era_index_serves_the_list_unmarked_without_errors(monkeypatch, tmp_path):
    """S03 T03: an S02-era index (stripped of the linked_gedcom stamps,
    mimicking an export written before the feature) still serves: the
    people list answers 200 with every entry unmarked (linked_gedcom
    null -- never a guessed False), the person details answer 200 with
    the field carried nowhere, and the shell still serves.  No silent
    feature loss, no silent staleness, no errors."""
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

    # Degenerate the produced index to its S02-era shape: every person
    # entry loses the linked_gedcom stamp.  (Same strip-test pattern as
    # test_pre_m007_export_serves_no_graphs_store.)
    index_path = tmp_path / _INDEX_NAME
    index = json.loads(index_path.read_text(encoding="utf-8"))
    for person in index.get("people", []):
        person.pop("linked_gedcom", None)
    index_path.write_text(json.dumps(index), encoding="utf-8")

    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    worker = threading.Thread(target=httpd.serve_forever, name="s02-era-badge-e2e", daemon=True)
    worker.start()
    try:
        assert _get(base, "/")[0] == 200, "the shell still serves"
        status, _, people_body = _get(base, "/api/people")
        assert status == 200
        people = json.loads(people_body)
        assert people, "fixture must produce at least one person"
        assert all(person["linked_gedcom"] is None for person in people), (
            "an S02-era index serves the list unmarked: null, never a guessed False"
        )
        assert not any(person["linked_gedcom"] for person in people), (
            "no entry names a linked GEDCOM, so no badge can ever render"
        )
        for stub in people:
            status, _, person_body = _get(base, f"/api/people/{stub['id']}")
            assert status == 200, f"person {stub['id']} must serve without errors"
            detail = json.loads(person_body)
            assert "linked_gedcom" not in detail, (
                "the detail payload passes the index entry through: an S02-era "
                "entry carries the field nowhere"
            )
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


# -- per-person graphs (S02 T04) ------------------------------------------------


def test_export_contains_graphs_dir_and_index_summary(served):
    """The CLI-produced export has a graphs directory and the index records
    graphs_dir; the number of SVG files in the directory plus the count of
    persons whose index graph.file is null equals the person count."""
    index = served.index
    assert "graphs_dir" in index, "index must carry a graphs_dir key"
    graphs_dir = served.export_root / index["graphs_dir"]
    assert graphs_dir.is_dir(), f"graphs dir {graphs_dir} must exist on disk"

    person_count = len(index["people"])
    svg_count = sum(1 for f in graphs_dir.iterdir() if f.suffix == ".svg")
    # Persons with a null graph.file (no-family-edges or render-failed) have
    # no SVG; persons with a file do.  present + absent == person_count.
    absent_count = sum(
        1 for p in index["people"]
        if not (isinstance(p.get("graph"), dict) and p["graph"].get("file"))
    )
    assert svg_count + absent_count == person_count, (
        f"svg files ({svg_count}) + absent ({absent_count}) "
        f"must equal person count ({person_count})"
    )


def test_every_person_payload_has_graph_entry(served):
    """For every person in /api/people:
    - GET /api/people/<id> carries a 'graph' dict with 'file' and 'reason'.
    - When graph.file is set, GET /api/graphs/<file> returns 200 with the
      Content-Type picked by extension (image/svg+xml for the M008 .svg
      store, image/png for pre-M008 .png stores), bytes byte-identical to
      the file on disk, starting with the document's magic (SVG prolog /
      PNG magic by extension).
    - When graph.file is null, the reason is one of the honest vocabulary
      values and GET /api/graphs/<id>.svg and .png both 404 with a message.
    """
    _PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
    _SVG_PROLOG = b"<?xml"
    _HONEST_REASONS = {"no-family-edges", "render-failed", "no-graphs-store", "not-in-index"}

    def _expected_content_type(filename: str) -> str:
        return "image/svg+xml" if filename.endswith(".svg") else "image/png"

    def _asserts_document_shape(filename: str, body: bytes) -> None:
        if filename.endswith(".svg"):
            assert body.startswith(_SVG_PROLOG) and b"<svg" in body, (
                f"graph bytes for {filename} are not an SVG document"
            )
        else:
            assert body.startswith(_PNG_MAGIC), (
                f"graph bytes for {filename} do not start with PNG magic"
            )

    _, _, body = _get(served.base, "/api/people")
    people = json.loads(body)
    assert people, "fixture must produce at least one person"

    graphs_dir = (
        served.export_root / served.index["graphs_dir"]
        if "graphs_dir" in served.index
        else None
    )

    for stub in people:
        pid = stub["id"]
        status, _, person_body = _get(served.base, f"/api/people/{pid}")
        assert status == 200
        person = json.loads(person_body)

        assert "graph" in person, f"person {pid} payload must carry a graph key"
        g = person["graph"]
        assert isinstance(g, dict), f"person {pid} graph must be a dict"
        assert "file" in g and "reason" in g, f"person {pid} graph must have file and reason"

        if g["file"] is not None:
            graph_file = g["file"]
            gstatus, gheaders, gbody = _get(served.base, f"/api/graphs/{graph_file}")
            assert gstatus == 200, (
                f"GET /api/graphs/{graph_file} for {pid} returned {gstatus}"
            )
            assert gheaders.get("Content-Type") == _expected_content_type(graph_file), (
                f"Content-Type for {graph_file} must be "
                f"{_expected_content_type(graph_file)}"
            )
            _asserts_document_shape(graph_file, gbody)
            if graphs_dir:
                on_disk = (graphs_dir / graph_file).read_bytes()
                assert gbody == on_disk, (
                    f"served bytes for {graph_file} differ from on-disk file"
                )
        else:
            assert g["reason"] in _HONEST_REASONS, (
                f"person {pid} has graph.file=null but reason {g['reason']!r} "
                f"is not in the honest vocabulary"
            )
            person_num = pid  # e.g. "P1" -> try both extensions
            for ext in (".svg", ".png"):
                name = f"{person_num}{ext}"
                try:
                    urllib.request.urlopen(
                        served.base + f"/api/graphs/{name}", timeout=10
                    )
                    assert False, f"GET /api/graphs/{name} should have 404'd"
                except urllib.error.HTTPError as exc:
                    assert exc.code == 404, (
                        f"GET /api/graphs/{name} must 404, got {exc.code}"
                    )
                    err = json.loads(exc.read())
                    assert "error" in err, "404 response must carry an error key"


def test_pre_m007_export_serves_no_graphs_store(monkeypatch, tmp_path):
    """Pre-M007 compatibility: an export without a graphs_dir key and without
    the graphs directory still loads, every person payload reads
    no-graphs-store, and /api/graphs/P1.png 404s honestly."""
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

    # Simulate a pre-M007 export: strip graphs_dir from the index and
    # delete the graphs directory.
    index = json.loads(index_path.read_text(encoding="utf-8"))
    index.pop("graphs_dir", None)
    for person in index.get("people", []):
        person.pop("graph", None)
    index_path.write_text(json.dumps(index), encoding="utf-8")

    graphs_dir_name = f"GruneWoltdamm_Wilhelm_review_graphs"
    graphs_dir = tmp_path / graphs_dir_name
    if graphs_dir.exists():
        import shutil
        shutil.rmtree(graphs_dir)

    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    worker = threading.Thread(target=httpd.serve_forever, name="pre-m007-compat-e2e", daemon=True)
    worker.start()
    try:
        # Every person payload must carry no-graphs-store.
        _, _, body = _get(base, "/api/people")
        people = json.loads(body)
        assert people, "fixture must produce at least one person"
        for stub in people:
            _, _, pbody = _get(base, f"/api/people/{stub['id']}")
            person = json.loads(pbody)
            assert person["graph"] == {"file": None, "reason": "no-graphs-store"}, (
                f"person {stub['id']} must have no-graphs-store in pre-M007 export"
            )

        # /api/graphs/P1.png must 404 with an honest message.
        try:
            urllib.request.urlopen(base + "/api/graphs/P1.png", timeout=10)
            assert False, "GET /api/graphs/P1.png should 404 for pre-M007 export"
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
            err = json.loads(exc.read())
            assert "no per-person graphs store" in err["error"]
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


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


# -- M008 T05: the clickable inline graph, served end to end ----------------


def test_served_svg_anchors_are_the_family_person_urls(served):
    """M008 T05 e2e, the served-artifact half: over the real CLI-produced
    export, every family-edged person's served SVG -- the document the
    shell's graphSection fetches and inlines into the person page --
    carries one <a> per family node (the marker and the name: two
    anchors per node), every href exactly the shell person URL
    /?person=<id>, and the anchor set is precisely the person plus their
    family buckets.  The inline machinery itself is the shell's (pinned
    in tests/test_review_explorer.py, and the served page below carries
    it); the T06 browser UAT clicks it live."""
    # The served page carries the inline path (DOMParser + fetch through
    # the graphs route) -- the browser gets the clickable shell.
    _, _, shell_body = _get(served.base, "/")
    shell = shell_body.decode("utf-8")
    assert "new DOMParser()" in shell
    assert 'parseFromString(svgText, "image/svg+xml")' in shell

    _, _, body = _get(served.base, "/api/people")
    people = json.loads(body)
    assert people, "fixture must produce at least one person"

    anchored = 0
    for stub in people:
        pid = stub["id"]
        status, _, person_body = _get(served.base, f"/api/people/{pid}")
        assert status == 200
        person = json.loads(person_body)

        g = person["graph"]
        assert isinstance(g, dict) and "file" in g and "reason" in g
        if g["file"] is None:
            # The 5-value absence vocabulary (D066) stays intact on the
            # new store: absent graphs carry an honest reason.
            assert g["reason"] in {
                "no-family-edges", "render-failed", "no-graphs-store", "not-in-index"
            }
            continue
        assert g["file"].endswith(".svg"), (
            f"the M008 store names .svg files, got {g['file']!r}"
        )
        anchored += 1

        # The family node set from the person payload: the subject plus
        # every id their family buckets name.
        family = person["family"] or {}
        node_ids = {pid}
        for bucket in ("parents", "spouses", "children", "siblings"):
            for edge in family.get(bucket) or []:
                node_ids.add(edge["id"])

        # The served SVG's anchors: one per family node (marker + name),
        # every href the shell person URL of exactly that node.
        status, _, svg_body = _get(served.base, f"/api/graphs/{g['file']}")
        assert status == 200
        anchors = re.findall(rb'<a xlink:href="([^"]+)"', svg_body)
        hrefs = {a.decode("utf-8") for a in anchors}
        assert hrefs == {f"/?person={nid}" for nid in node_ids}, (
            f"person {pid}: anchor hrefs {sorted(hrefs)} do not match the "
            f"family node urls {sorted('/?person=' + n for n in node_ids)}"
        )
        assert len(anchors) >= len(node_ids), (
            f"person {pid}: {len(anchors)} anchors for {len(node_ids)} family nodes"
        )

        # The href the exporter bakes lands on the shell itself: the
        # link target is a native page load of the page that re-opens
        # the person (works in a new tab for the same reason).
        rstatus, _, target_body = _get(served.base, f"/?person={pid}")
        assert rstatus == 200
        assert target_body == shell_body

    assert anchored > 0, "the fixture must produce at least one family-edged person"


def test_pre_m008_png_export_serves_the_img_form(monkeypatch, tmp_path):
    """M008 T05 e2e: a pre-M008 store (P<n>.png files, index entries
    naming them) serves through the same routes, and the shell keeps the
    <img class="family-graph"> image form for it -- the old exports render
    their graphs as images, and the inline machinery never fires for a
    non-.svg entry (the extension branch is pinned in
    tests/test_review_explorer.py; this proves the served artifacts that
    drive it, plus the read-only contract over the old store)."""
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

    # Rebuild the store in the pre-M008 shape: swap every rendered .svg
    # for a synthetic .png and re-point the index entries at it (the
    # same rebuild tests/test_review_explorer.py uses; the PNG bytes are
    # synthetic -- magic + payload, INV-05: no real render, no real data).
    index = json.loads(index_path.read_text(encoding="utf-8"))
    graphs_dir = tmp_path / index["graphs_dir"]
    png_named = []
    for entry in index["people"]:
        g = entry.get("graph")
        if (
            isinstance(g, dict)
            and isinstance(g.get("file"), str)
            and g["file"].endswith(".svg")
        ):
            svg_name = g["file"]
            png_name = svg_name[: -len(".svg")] + ".png"
            synthetic = b"\x89PNG\r\n\x1a\n" + (
                f"synthetic pre-M008 PNG store bytes for {png_name}"
            ).encode("ascii")
            (graphs_dir / png_name).write_bytes(synthetic)
            (graphs_dir / svg_name).unlink()
            g["file"] = png_name
            png_named.append(png_name)
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    assert png_named, "the fixture must produce at least one family-edged person"

    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    worker = threading.Thread(
        target=httpd.serve_forever, name="pre-m008-img-form-e2e", daemon=True
    )
    worker.start()
    try:
        before = _snapshot(tmp_path)

        # The person payloads name the .png files (the data that steers
        # graphSection into the <img> branch).
        _, _, body = _get(base, "/api/people")
        people = json.loads(body)
        served_png = set()
        for stub in people:
            _, _, pbody = _get(base, f"/api/people/{stub['id']}")
            person = json.loads(pbody)
            if person["graph"]["file"] is not None:
                assert person["graph"]["file"].endswith(".png")
                served_png.add(person["graph"]["file"])

        # The old store serves byte-identically as image/png ...
        for png_name in served_png:
            status, headers, gbody = _get(base, f"/api/graphs/{png_name}")
            assert status == 200
            assert headers["Content-Type"] == "image/png"
            assert gbody.startswith(b"\x89PNG\r\n\x1a\n")
            assert gbody == (graphs_dir / png_name).read_bytes()

        # ... and the served shell still carries the <img> path (and the
        # extension branch that keeps a .png entry on it).
        _, _, shell_body = _get(base, "/")
        shell = shell_body.decode("utf-8")
        assert 'createElement("img")' in shell
        assert "img.onerror" in shell
        assert 'String(g.file).slice(-4) === ".svg"' in shell

        # Serving the old store changes no byte of the export.
        assert _snapshot(tmp_path) == before
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)
