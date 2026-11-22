"""Tests for the review explorer (S02 T01+T02): the ReviewSession loader,
the loopback GET-only JSON API it serves over an export built by the real
exporter, and the embedded single-file HTML shell served at the root
route.

Every test is offline. The server under test is the real one: a review
export is produced by export_review over a synthetic PersonGraph (the S01
closeout-probe pattern -- merge_person_attrs with FactSource provenance,
add_relationship, record_marriage; synthetic-pool names only, INV-05),
then build_server binds ("127.0.0.1", 0) in a daemon thread and
urllib.request.urlopen plays the browser (a raw http.client connection
where the Host header or a raw path must be controlled exactly).

The read-only contract is pinned the honest way: a name/size/mtime_ns
snapshot of the whole export directory must be identical before and after
a full pass over every endpoint, including the error paths.
"""

from __future__ import annotations

import hashlib
import http.client
import inspect
import json
import re
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from odessa_tool import review_explorer, review_verdicts
from odessa_tool.graph import PersonGraph
from odessa_tool.models import DeathContext, Evidence, FactSource, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_explorer import ReviewSession, build_server
from odessa_tool.review_export import export_review

VARIANTS = load_variant_table()

# The same synthetic document set the export tests use (synthetic-pool
# names only, INV-05): one fetched family sheet, one fetched register,
# one snippet-only hit, one cited-but-textless URL.
URL_FAMILY = "https://example.invalid/docs/family-sheet.txt"
URL_REGISTER = "https://example.invalid/docs/register.txt"
URL_UNFETCHED = "https://example.invalid/docs/search-snippet-only.txt"
URL_ABSENT = "https://example.invalid/docs/cited-never-seen.txt"

FAMILY_TEXT = "family sheet: Wilhelm Gruneberg b. 1891 Sarata, wife Anna Gruneberg\nchild row: Jakob Brauer\nmarried 1920 at Sarata\n"
REGISTER_TEXT = "register rows: GRUNEBERG, Wilhelm -- father: JAKOB BRAUER\n"
SNIPPET_TEXT = "engine-processed snippet: Wilhelm Gruneberg married 1920 at Sarata"


def _build_graph() -> PersonGraph:
    """One parent-child edge (P1 -> P3), one spouse edge (P1 - P2), two
    marriages, four people covering every provenance shape the export
    can hold."""
    g = PersonGraph()
    wilhelm = g.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    anna = g.get_or_create_person("Anna", "Gruneberg", VARIANTS, 0)
    jakob = g.get_or_create_person("Jakob", "Brauer", VARIANTS, 1)

    g.merge_person_attrs(
        wilhelm.id,
        birth_year="1891",
        birth_place="Sarata",
        fact_sources={
            "birth_year": FactSource(URL_FAMILY, "b. 1891"),
            "birth_place": FactSource(URL_FAMILY, "b. 1891 Sarata"),
        },
    )
    g.merge_person_attrs(jakob.id, death_year="1972")  # no provenance: honest absence
    g.merge_person_attrs(
        anna.id, sex="F", fact_sources={"sex": FactSource(URL_ABSENT, "wife: Anna Gruneberg")}
    )

    g.add_relationship(
        Relationship(
            type="parent-child",
            person_a=wilhelm.id,
            person_b=jakob.id,
            confidence=0.9,
            evidence=Evidence(
                document_url=URL_REGISTER,
                search_name="Wilhelm Gruneberg",
                category="Family Histories",
                snippet_text="father: Jakob Brauer",
                pattern_name="father_row",
            ),
        )
    )
    g.add_relationship(
        Relationship(
            type="spouse",
            person_a=wilhelm.id,
            person_b=anna.id,
            confidence=0.8,
            evidence=Evidence(
                document_url=URL_FAMILY,
                search_name="Wilhelm Gruneberg",
                category="",
                snippet_text="",
                pattern_name="spouse_row",
            ),
        )
    )

    g.record_marriage(
        wilhelm.id,
        anna.id,
        "1920",
        "Sarata",
        fact_sources={
            "marriage_year": FactSource(URL_FAMILY, "married 1920"),
            "marriage_place": FactSource(URL_UNFETCHED, "at Sarata"),
        },
    )
    g.record_marriage(jakob.id, anna.id, None, "Farnwald")  # no provenance at all

    # A rejected same-named person: gets a node, never an edge (INV-03).
    elisabeth = g.get_or_create_person("Elisabeth", "Brauer", VARIANTS, 3)
    g.merge_person_attrs(
        elisabeth.id,
        notes=["Same-named person whose document never linked back to the subject -- verify separately."],
    )

    g.set_generation_root(wilhelm.id)
    return g


@pytest.fixture(scope="module")
def export(tmp_path_factory) -> tuple[Path, Path]:
    """A real export written by the real exporter, in a temp dir."""
    root = tmp_path_factory.mktemp("review_export")
    index_path = root / "gruneWoltdamm_review.json"
    documents_dir = root / "gruneWoltdamm_review_documents"
    export_review(
        _build_graph(),
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {URL_UNFETCHED: SNIPPET_TEXT},
        index_path,
        documents_dir,
        subject_given="Wilhelm",
        subject_surname="Gruneberg",
        review_graphs_dir=None,
        linked_ids=None,
    )
    return index_path, documents_dir


@pytest.fixture(scope="module")
def server(export):
    """The real explorer serving the real export over loopback HTTP, in a
    thread, on an ephemeral port -- the in-process demo rig."""
    index_path, documents_dir = export
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(target=httpd.serve_forever, name="review-explorer", daemon=True)
    worker.start()
    try:
        yield types.SimpleNamespace(
            base=f"http://127.0.0.1:{port}",
            port=port,
            index_path=index_path,
            documents_dir=documents_dir,
            export_root=index_path.parent,
            httpd=httpd,
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


def _get(url: str) -> tuple[int, dict, bytes]:
    """urlopen as the browser stand-in; error statuses return their body."""
    request = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers.items()), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()), exc.read()


def _json(url: str) -> tuple[int, dict, object]:
    status, headers, body = _get(url)
    return status, headers, json.loads(body.decode("utf-8"))


def _raw_get(port: int, path: str, headers: dict | None = None):
    """A raw stdlib connection for cases where the Host header or the
    exact request path must be controlled byte-for-byte. The body is
    parsed as JSON when it is one."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("GET", path, headers=headers or {})
        response = connection.getresponse()
        body = response.read()
        try:
            payload = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            payload = body
        return response.status, dict(response.getheaders()), payload
    finally:
        connection.close()


def _sha1_name(url: str) -> str:
    return f"{hashlib.sha1(url.encode('utf-8')).hexdigest()}.json"


def _raw_post(
    port: int, path: str, body: bytes, headers: dict | None = None
) -> tuple[int, dict, object]:
    """Raw POST with default loopback Host and application/json Content-Type."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        h = {
            "Host": f"127.0.0.1:{port}",
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
        }
        if headers:
            h.update(headers)
        connection.request("POST", path, body=body, headers=h)
        response = connection.getresponse()
        body_resp = response.read()
        try:
            payload = json.loads(body_resp.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            payload = body_resp
        return response.status, dict(response.getheaders()), payload
    finally:
        connection.close()


def _raw_delete(
    port: int, path: str, headers: dict | None = None
) -> tuple[int, dict, object]:
    """Raw DELETE with default loopback Host."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        h = {"Host": f"127.0.0.1:{port}"}
        if headers:
            h.update(headers)
        connection.request("DELETE", path, headers=h)
        response = connection.getresponse()
        body_resp = response.read()
        try:
            payload = json.loads(body_resp.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            payload = body_resp
        return response.status, dict(response.getheaders()), payload
    finally:
        connection.close()


def _raw_request(
    port: int, method: str, path: str, body: bytes | None = None,
    headers: dict | None = None,
) -> tuple[int, dict, object]:
    """Raw request with an arbitrary verb (the verb-discipline battery):
    default loopback Host, and application/json + Content-Length when a
    body is given. Explicit Content-Length overrides pass through
    untouched (http.client only auto-fills it when the header is absent)."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        h = {"Host": f"127.0.0.1:{port}"}
        if body is not None:
            h["Content-Type"] = "application/json"
            h["Content-Length"] = str(len(body))
        if headers:
            h.update(headers)
        connection.request(method, path, body=body, headers=h)
        response = connection.getresponse()
        body_resp = response.read()
        try:
            payload = json.loads(body_resp.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            payload = body_resp
        return response.status, dict(response.getheaders()), payload
    finally:
        connection.close()


@pytest.fixture(scope="module")
def verdict_export(tmp_path_factory) -> tuple[Path, Path]:
    """A second, separate export used by all verdict write-path tests."""
    root = tmp_path_factory.mktemp("verdict_export")
    index_path = root / "gruneWoltdamm_review.json"
    documents_dir = root / "gruneWoltdamm_review_documents"
    export_review(
        _build_graph(),
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {URL_UNFETCHED: SNIPPET_TEXT},
        index_path,
        documents_dir,
        subject_given="Wilhelm",
        subject_surname="Gruneberg",
        review_graphs_dir=None,
        linked_ids=None,
    )
    return index_path, documents_dir


@pytest.fixture(scope="module")
def verdict_server(verdict_export):
    """Explorer with verdict support for write-path tests."""
    index_path, _ = verdict_export
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(target=httpd.serve_forever, name="verdict-explorer", daemon=True)
    worker.start()
    try:
        yield types.SimpleNamespace(
            base=f"http://127.0.0.1:{port}",
            port=port,
            index_path=index_path,
            export_root=index_path.parent,
            httpd=httpd,
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


def _snapshot(root: Path) -> list[tuple[str, int, int]]:
    """(relative name, size, mtime_ns) of every file under the export
    root -- the read-only proof."""
    return sorted(
        (str(path.relative_to(root)), path.stat().st_size, path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file()
    )


# -- happy paths -------------------------------------------------------


def test_session_payload_counts_and_headers(server):
    status, headers, payload = _json(server.base + "/api/session")
    assert status == 200
    assert payload["schema_version"] == 2  # export_review writes schema 2 (D193)
    assert payload["subject"] == {"given": "Wilhelm", "surname": "Gruneberg"}
    assert payload["counts"] == {
        "people": 4,
        "relationships": 2,
        "marriages": 2,
        "documents": {"document": 2, "snippet": 1, "absent": 1, "truncated": 0},
    }
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Cache-Control"] == "no-store"
    assert headers["Content-Length"] == str(len(json.dumps(payload, ensure_ascii=False).encode("utf-8")))


def test_people_list_shape_and_sort_order(server):
    status, _, payload = _json(server.base + "/api/people")
    assert status == 200
    assert payload["scope"] == "all-facts"
    assert payload["sort"] == "id"
    people = payload["people"]
    assert [p["id"] for p in people] == ["P1", "P2", "P3", "P4"]
    p1 = people[0]
    # linked_gedcom rides in the compact list too (S03): read straight off
    # the index entry, which this fixture's review-only export never
    # stamped -- every value reads None, the honest unmarked list.  M066/S02
    # adds the person's rollup (reviewed/total/done plus open/unsure and the
    # scope those numbers were counted in).
    assert set(p1) == {"id", "name", "generation", "depth_discovered", "fact_count",
                       "note_count", "linked_gedcom", "export_types",
                       "reviewed", "total", "done", "open", "unsure",
                       "progress_scope"}
    assert all(p["linked_gedcom"] is None for p in people)
    # A review-only export (no export_type_ids) stamps no export_types in
    # the index, so the compact list serves None -- the shell treats it as
    # "no types" (S06).
    assert all(p["export_types"] is None for p in people)
    assert p1["name"] == "Wilhelm Gruneberg"
    assert p1["generation"] == 0 and p1["depth_discovered"] == 0
    assert p1["fact_count"] == 2 and p1["note_count"] == 0
    # The unscoped rollup: nothing judged yet, so P1's touching facts are
    # all open and P1 is not done (the total counts person facts plus the
    # relationship edges and marriage facts that touch P1, so it is at
    # least the two person facts).  P4 has no facts and is done vacuously.
    assert p1["reviewed"] == 0 and p1["total"] >= p1["fact_count"]
    assert p1["open"] == p1["total"] and p1["done"] is False
    assert p1["progress_scope"] == "all-facts"
    p4 = people[3]
    assert p4["name"] == "Elisabeth Brauer"
    assert p4["generation"] is None  # created but never linked
    assert p4["fact_count"] == 0 and p4["note_count"] == 1
    assert p4["total"] == 0 and p4["done"] is True
    # The payload's totals carry the scope's people-done count.
    assert payload["totals"]["people_total"] == 4
    assert payload["totals"]["people_done"] == 1


def test_people_list_sorted_by_numeric_person_id(tmp_path):
    """The People tab sorts by numeric person id, not lexical: a person
    list whose index order has P10 before P2 comes out P1, P2, ... P10
    (not P1, P10, P2).  Person ids are always ``P<integer>``
    (graph._new_id), so the numeric key strips the 'P' and compares
    integers -- P10 sorts after P2, P100 after P10."""
    def person(pid):
        return {
            "id": pid, "primary_given": pid, "primary_surname": "Surname",
            "given_names": [], "surnames": [], "facts": [], "notes": [],
        }
    index = {
        "schema_version": 1,
        "subject": {"given": "A", "surname": "Surname"},
        # Deliberately out of numeric order, with P10 and P100 both
        # preceding P2 so a lexical sort (P1, P10, P100, P2) would be
        # visibly wrong.
        "people": [person("P2"), person("P10"), person("P1"), person("P100")],
        "relationships": [],
        "marriages": [],
        "documents": [],
    }
    session = ReviewSession(index, tmp_path / "i.json", tmp_path)
    payload = session.people_payload(None)
    assert [p["id"] for p in payload["people"]] == ["P1", "P2", "P10", "P100"]


def test_people_query_filter_both_name_orders(server):
    _, _, given_first = _json(server.base + "/api/people?q=Wilhelm%20Gruneberg")
    _, _, surname_first = _json(server.base + "/api/people?q=Gruneberg%20Wilhelm")
    assert [p["id"] for p in given_first["people"]] == ["P1"]
    assert [p["id"] for p in surname_first["people"]] == ["P1"]

    _, _, anna = _json(server.base + "/api/people?q=anna%20gruneberg")
    assert [p["id"] for p in anna["people"]] == ["P2"]
    # casefolded single token hits every Gruneberg
    _, _, folded = _json(server.base + "/api/people?q=gruneberg")
    assert [p["id"] for p in folded["people"]] == ["P1", "P2"]
    # The name filter narrows the list, never the scope's progress totals.
    assert folded["totals"]["people_total"] == 4
    # no match answers an honest empty list
    _, _, none = _json(server.base + "/api/people?q=zzznomatch")
    assert none["people"] == []


def test_person_detail_payload_shape(server):
    status, headers, p1 = _json(server.base + "/api/people/P1")
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    # The person entry as the index holds it...
    assert p1["primary_given"] == "Wilhelm" and p1["primary_surname"] == "Gruneberg"
    assert p1["generation"] == 0 and p1["depth_discovered"] == 0
    assert p1["notes"] == [] and p1["sources"] == []
    birth = next(f for f in p1["facts"] if f["field"] == "birth_year")
    assert birth["fact_id"] == "P1/birth_year"
    assert birth["value"] == "1891"
    assert birth["document_url"] == URL_FAMILY
    assert birth["evidence_text"] == "b. 1891"
    assert birth["document"] == _sha1_name(URL_FAMILY)
    # ... plus family and marriages keys.
    assert set(p1["family"]) == {"parents", "children", "spouses", "siblings"}
    assert len(p1["marriages"]) == 1


def test_family_direction_parent_child_and_symmetry(server):
    """The direction rule: the parent-child edge (P1 parent, P3 child)
    lands in P3's parents and P1's children -- never the wrong way round
    -- and spouse edges are symmetric."""
    _, _, p1 = _json(server.base + "/api/people/P1")
    _, _, p3 = _json(server.base + "/api/people/P3")

    child_edge = p1["family"]["children"]
    assert child_edge and all(e["type"] == "parent-child" for e in child_edge)
    assert [e["id"] for e in child_edge] == ["P3"]
    assert p1["family"]["parents"] == []

    parent_edge = p3["family"]["parents"]
    assert [e["id"] for e in parent_edge] == ["P1"]
    assert p3["family"]["children"] == []

    # Every family edge carries its stable fact_id, confidence and provenance.
    edge = parent_edge[0]
    digest = hashlib.sha1(f"{URL_REGISTER}|father_row".encode()).hexdigest()[:12]
    assert edge["fact_id"] == f"rel/parent-child/P1/P3/{digest}"
    assert edge["name"] == "Wilhelm Gruneberg"
    assert edge["confidence"] == 0.9
    assert edge["evidence"] == {
        "document_url": URL_REGISTER,
        "evidence_text": "father: Jakob Brauer",
        "pattern_name": "father_row",
        "document": _sha1_name(URL_REGISTER),
    }

    # Spouse edges are symmetric and carry the empty evidence_text as "".
    assert [e["id"] for e in p1["family"]["spouses"]] == ["P2"]
    assert [e["id"] for e in p3["family"]["spouses"]] == []
    _, _, p2 = _json(server.base + "/api/people/P2")
    assert [e["id"] for e in p2["family"]["spouses"]] == ["P1"]
    spouse_edge = p2["family"]["spouses"][0]
    assert spouse_edge["evidence"]["evidence_text"] == ""
    assert spouse_edge["evidence"]["document"] == _sha1_name(URL_FAMILY)
    assert p1["family"]["siblings"] == [] and p3["family"]["siblings"] == []


def test_person_marriages_carry_provenance_and_other_spouse(server):
    _, _, p1 = _json(server.base + "/api/people/P1")
    assert len(p1["marriages"]) == 1
    marriage = p1["marriages"][0]
    assert marriage["other_spouse"] == {"id": "P2", "name": "Anna Gruneberg"}
    year = next(f for f in marriage["facts"] if f["field"] == "marriage_year")
    assert year["fact_id"] == "marriage/P1/P2/marriage_year"
    assert year["value"] == "1920"
    assert year["document_url"] == URL_FAMILY
    assert year["evidence_text"] == "married 1920"
    assert year["document"] == _sha1_name(URL_FAMILY)
    place = next(f for f in marriage["facts"] if f["field"] == "marriage_place")
    assert place["document_url"] == URL_UNFETCHED  # kind=snippet document
    assert place["document"] == _sha1_name(URL_UNFETCHED)

    # The other side sees the same marriage mirrored, and the
    # provenance-less marriage stays honest (nulls, not guesses).
    _, _, p2 = _json(server.base + "/api/people/P2")
    others = sorted(m["other_spouse"]["id"] for m in p2["marriages"])
    assert others == ["P1", "P3"]
    jakob_marriage = next(m for m in p2["marriages"] if m["other_spouse"]["id"] == "P3")
    assert [f["field"] for f in jakob_marriage["facts"]] == ["marriage_place"]
    assert jakob_marriage["facts"][0]["value"] == "Farnwald"
    assert jakob_marriage["facts"][0]["document_url"] is None
    assert jakob_marriage["facts"][0]["document"] is None
    _, _, p3 = _json(server.base + "/api/people/P3")
    assert p3["marriages"][0]["other_spouse"] == {"id": "P2", "name": "Anna Gruneberg"}


def test_fact_document_round_trip_via_api(server):
    """The API-level demo property: a fact's document reference resolves
    over HTTP to the stored response text that contains the exact
    evidence the fact was derived from."""
    _, _, p1 = _json(server.base + "/api/people/P1")
    birth = next(f for f in p1["facts"] if f["field"] == "birth_year")
    status, headers, payload = _json(server.base + f"/api/documents/{birth['document']}")
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert birth["evidence_text"] in payload["text"]  # fact next to its response text
    assert payload["kind"] == "document"
    assert payload["truncated"] is False
    assert payload["stored_chars"] == len(FAMILY_TEXT)
    assert payload["full_chars"] == len(FAMILY_TEXT)
    assert payload["url"] == URL_FAMILY


def test_every_cited_document_serves_text_containing_its_evidence(server):
    """Walk the whole session over the API: every fact, family edge and
    marriage fact that cites a document must resolve, and its non-empty
    evidence_text must be a plain substring of the stored text."""
    checked = fetched = 0
    _, _, people_payload = _json(server.base + "/api/people")
    for stub in people_payload["people"]:
        _, _, person = _json(server.base + f"/api/people/{stub['id']}")
        cites = [fact for fact in person["facts"]]
        cites += [edge for bucket in person["family"].values() for edge in bucket]
        cites += [fact for marriage in person["marriages"] for fact in marriage["facts"]]
        for cite in cites:
            document = cite["document"] if "document" in cite and "field" in cite else None
            if document is None and "evidence" in cite:
                document = cite["evidence"]["document"]
            if document is None:
                continue
            status, _, payload = _json(server.base + f"/api/documents/{document}")
            assert status == 200, f"{document} did not resolve"
            fetched += 1
            assert {"url", "kind", "text", "truncated", "stored_chars", "full_chars"} <= set(payload)
            evidence_text = cite.get("evidence_text") if "evidence_text" in cite else None
            if evidence_text:
                assert evidence_text in payload["text"]
                checked += 1
    assert fetched >= 6 and checked >= 6, "the fixture must exercise the demo property"


def test_documents_payload_corpus_counts_and_cited_by(server):
    """GET /api/documents returns one URL-alphabetical row per stored
    document (kind 'document' only -- the snippet and absent entries hold
    no stored text and are not browsable), with stored/full char counts,
    the distinct-person and total-citing-item counts, and the reverse
    cited-by list whose entries each carry a clickable person id."""
    status, headers, rows = _json(server.base + "/api/documents")
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    # kind='document' only; URL-alphabetical (family-sheet < register).
    assert [r["url"] for r in rows] == [URL_FAMILY, URL_REGISTER]

    family, register = rows
    assert family["document"] == _sha1_name(URL_FAMILY)
    assert family["stored_chars"] == len(FAMILY_TEXT)
    assert family["full_chars"] == len(FAMILY_TEXT)
    # Citing items: P1 birth_year + birth_place, the P1-P2 spouse edge,
    # and the P1-P2 marriage_year fact = 4 items across persons {P1, P2}.
    assert family["distinct_persons"] == 2
    assert family["citing_facts"] == 4
    assert [c["kind"] for c in family["cited_by"]] == [
        "person", "person", "relationship", "marriage"
    ]
    # Distinct persons include BOTH endpoints of the spouse edge and the
    # marriage -- the reverse index walks every person a cite reaches.
    involved = {c["person_id"] for c in family["cited_by"]}
    involved |= {c["person_b_id"] for c in family["cited_by"] if c.get("person_b_id")}
    assert involved == {"P1", "P2"}

    birth = family["cited_by"][0]
    assert birth["person_id"] == "P1" and birth["field"] == "birth_year"
    assert birth["value"] == "1891" and birth["fact_id"] == "P1/birth_year"
    spouse = family["cited_by"][2]
    assert spouse["kind"] == "relationship" and spouse["type"] == "spouse"
    assert spouse["person_id"] == "P1" and spouse["person_b_id"] == "P2"
    marriage = family["cited_by"][3]
    assert marriage["kind"] == "marriage" and marriage["field"] == "marriage_year"
    assert marriage["person_id"] == "P1" and marriage["person_b_id"] == "P2"
    assert marriage["value"] == "1920"

    assert register["document"] == _sha1_name(URL_REGISTER)
    assert register["stored_chars"] == len(REGISTER_TEXT)
    # One citing item: the P1-P3 parent-child edge, reaching both people.
    assert register["distinct_persons"] == 2
    assert register["citing_facts"] == 1
    rel = register["cited_by"][0]
    assert rel["kind"] == "relationship" and rel["type"] == "parent-child"
    assert rel["person_id"] == "P1" and rel["person_b_id"] == "P3"


def test_documents_payload_zero_citation_and_url_order(tmp_path):
    """A stored document nothing cites appears honestly at 0/0 with an
    empty cited_by -- never dropped, never guessed -- and rows are
    URL-alphabetical whatever the index's own order is."""
    index = {
        "schema_version": 1,
        "subject": {"given": "A", "surname": "B"},
        "people": [
            {"id": "P1", "primary_given": "Ann", "primary_surname": "Bee",
             "given_names": [], "surnames": [],
             "facts": [{"field": "birth_year", "fact_id": "P1/birth_year",
                        "value": "1900", "document_url": "https://a.example/cited",
                        "document": "a.json"}]},
            {"id": "P2", "primary_given": "Bob", "primary_surname": "Cee",
             "given_names": [], "surnames": [], "facts": []},
        ],
        "relationships": [],
        "marriages": [],
        # Deliberately out of URL order: zero first in the index.
        "documents": [
            {"url": "https://z.example/zero", "kind": "document",
             "document": "z.json", "stored_chars": 10, "full_chars": 10},
            {"url": "https://a.example/cited", "kind": "document",
             "document": "a.json", "stored_chars": 5, "full_chars": 5},
        ],
    }
    session = ReviewSession(index, tmp_path / "i.json", tmp_path)
    rows = session.documents_payload()
    assert [r["url"] for r in rows] == [
        "https://a.example/cited", "https://z.example/zero"
    ]
    cited, zero = rows
    assert cited["distinct_persons"] == 1 and cited["citing_facts"] == 1
    assert cited["cited_by"][0]["person_id"] == "P1"
    # The zero-citation document is honest at 0/0 with an empty list.
    assert zero["distinct_persons"] == 0
    assert zero["citing_facts"] == 0
    assert zero["cited_by"] == []


# -- Documents tab UI (M017 S01 T02) -----------------------------------


def test_shell_has_documents_tab_and_pane():
    """The Documents tab is a third top-level tab: a tab-bar button, a
    dedicated pane, and a switchTab dispatch on the "documents" name, the
    same shape as People and Open facts."""
    shell = review_explorer._SHELL_HTML
    assert 'id="tab-documents"' in shell
    assert 'id="documents-pane"' in shell
    assert 'href="?tab=documents"' in shell
    assert 'navigateTab("documents", "push")' in shell
    # The pane is toggled with the same .active convention as open facts.
    assert '#documents-pane.active' in shell


def test_shell_documents_renders_url_alphabetical():
    """The Documents tab fetches the /api/documents corpus and re-sorts it
    URL-alphabetically on the client, so the order never depends on the
    transport (the task's "sort" contract is pinned in the shell)."""
    shell = review_explorer._SHELL_HTML
    assert 'getJSON("/api/documents")' in shell
    assert "a.url < b.url" in shell


def test_shell_documents_row_opens_raw_text_and_cited_by():
    """Each document row expands in place to the reverse cited-by list
    plus the raw stored text fetched from /api/documents/<name>."""
    shell = review_explorer._SHELL_HTML
    assert 'getJSON("/api/documents/" + encodeURIComponent(row.document))' in shell
    assert "renderCitedBy" in shell
    assert "cited_by" in shell


def test_shell_documents_cited_by_jumps_to_person():
    """Every cited-by entry's people are person-links that jump back to the
    person -- anchors openable in a new tab via personLink, which switches to
    the People tab and opens the person through openPerson -- the primary
    endpoint and, for relationships/marriages, the secondary endpoint too."""
    shell = review_explorer._SHELL_HTML
    assert '"?tab=people&person="' in shell
    assert "personLink(item.person_id" in shell
    assert "personLink(item.person_b_id" in shell
    assert 'item.person_b_name || item.person_b_id' in shell


# -- Documents offline battery + shell smoke (M017 S01 T03) --------------


def test_documents_offline_battery_no_drift_and_attribution(tmp_path):
    """The offline battery: a hand-built index spreading all three citation
    shapes (person facts, relationships, marriages) across three stored
    documents plus a zero-citation doc, deliberately out of URL order in
    the index.  Exactly one row per kind='document' entry (the snippet is
    excluded), counts match the fixture's attribution, and -- the core
    invariant -- the cited_by list can never drift from the counts it
    feeds: its length equals citing_facts and the distinct primary +
    secondary persons equal distinct_persons for every row."""
    index = {
        "schema_version": 1,
        "subject": {"given": "A", "surname": "B"},
        "people": [
            {"id": "P1", "primary_given": "Ann", "primary_surname": "Bee",
             "given_names": [], "surnames": [],
             "facts": [
                 {"field": "birth_year", "fact_id": "P1/birth_year",
                  "value": "1900", "document_url": "https://m.example/doc-m",
                  "document": "m.json"},
                 {"field": "birth_place", "fact_id": "P1/birth_place",
                  "value": "Xtown", "document_url": "https://m.example/doc-m",
                  "document": "m.json"},
             ]},
            {"id": "P2", "primary_given": "Bob", "primary_surname": "Cee",
             "given_names": [], "surnames": [], "facts": []},
            {"id": "P3", "primary_given": "Cam", "primary_surname": "Dee",
             "given_names": [], "surnames": [], "facts": []},
        ],
        "relationships": [
            {"type": "spouse", "person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P2", "person_b_name": "Bob Cee",
             "fact_id": "rel/spouse/P1/P2/1",
             "evidence": {"document": "m.json",
                          "document_url": "https://m.example/doc-m"}},
            {"type": "parent-child", "person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P3", "person_b_name": "Cam Dee",
             "fact_id": "rel/parent-child/P1/P3/2",
             "evidence": {"document": "n.json",
                          "document_url": "https://n.example/doc-n"}},
        ],
        "marriages": [
            {"person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P2", "person_b_name": "Bob Cee",
             "facts": [
                 {"field": "marriage_year", "fact_id": "marriage/P1/P2/marriage_year",
                  "value": "1920", "document_url": "https://m.example/doc-m",
                  "document": "m.json"},
                 {"field": "marriage_place", "fact_id": "marriage/P1/P2/marriage_place",
                  "value": "Yville", "document_url": "https://o.example/doc-o",
                  "document": "o.json"},
             ]},
        ],
        # Deliberately out of URL order, with the zero-citation doc first.
        "documents": [
            {"url": "https://z.example/zero", "kind": "document",
             "document": "z.json", "stored_chars": 10, "full_chars": 10},
            {"url": "https://m.example/doc-m", "kind": "document",
             "document": "m.json", "stored_chars": 5, "full_chars": 20},
            {"url": "https://n.example/doc-n", "kind": "document",
             "document": "n.json", "stored_chars": 7, "full_chars": 7},
            {"url": "https://o.example/doc-o", "kind": "document",
             "document": "o.json", "stored_chars": 9, "full_chars": 30},
            {"url": "https://snippet.example/s", "kind": "snippet",
             "document": "s.json", "stored_chars": 1, "full_chars": 1},
        ],
    }
    session = ReviewSession(index, tmp_path / "i.json", tmp_path)
    rows = session.documents_payload()

    # One row per stored (kind='document') doc only; the snippet entry is
    # excluded; URL-alphabetical whatever the index's own order is.
    assert [r["url"] for r in rows] == [
        "https://m.example/doc-m", "https://n.example/doc-n",
        "https://o.example/doc-o", "https://z.example/zero",
    ]

    by_url = {r["url"]: r for r in rows}
    # doc-m: 2 person facts + 1 spouse rel + 1 marriage_year = 4 items
    # reaching {P1, P2}.
    m = by_url["https://m.example/doc-m"]
    assert m["citing_facts"] == 4 and m["distinct_persons"] == 2
    assert [c["kind"] for c in m["cited_by"]] == [
        "person", "person", "relationship", "marriage"]
    # doc-n: 1 parent-child rel reaching {P1, P3}.
    n = by_url["https://n.example/doc-n"]
    assert n["citing_facts"] == 1 and n["distinct_persons"] == 2
    # doc-o: 1 marriage_place reaching {P1, P2}.
    o = by_url["https://o.example/doc-o"]
    assert o["citing_facts"] == 1 and o["distinct_persons"] == 2
    assert o["cited_by"][0]["kind"] == "marriage"
    # zero-citation doc is honest at 0/0.
    z = by_url["https://z.example/zero"]
    assert z["citing_facts"] == 0 and z["distinct_persons"] == 0
    assert z["cited_by"] == []

    # No-drift invariant across every row: the reverse index that builds
    # cited_by is the same one that produces the two counts, so the length
    # and the distinct-person set can never disagree with them.
    for row in rows:
        persons = {c["person_id"] for c in row["cited_by"]}
        persons |= {c["person_b_id"] for c in row["cited_by"] if c.get("person_b_id")}
        assert len(row["cited_by"]) == row["citing_facts"], row["url"]
        assert len(persons) == row["distinct_persons"], row["url"]


def test_documents_tab_reachable_over_live_server(server):
    """Source-pinned shell smoke: GET / serves the embedded shell whose
    Documents tab (button + pane + switchTab dispatch) is wired, and the
    live corpus route the tab fetches answers 200 JSON -- the tab is
    reachable end-to-end."""
    status, headers, body = _get(server.base + "/")
    assert status == 200
    html = body.decode("utf-8")
    assert 'id="tab-documents"' in html
    assert 'id="documents-pane"' in html
    assert 'navigateTab("documents", "push")' in html
    assert 'getJSON("/api/documents")' in html

    status, headers, rows = _json(server.base + "/api/documents")
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert isinstance(rows, list) and rows


def test_documents_route_read_only_no_write_verbs(server):
    """The Documents routes are GET-only: every write verb (POST, PUT,
    PATCH, DELETE) on the corpus and the raw-text name route answers 405
    with the honest JSON body -- a documents request can never write."""
    port = server.port
    for path in ("/api/documents", f"/api/documents/{_sha1_name(URL_FAMILY)}"):
        for verb, body in (("POST", b"{}"), ("PUT", b""), ("PATCH", b"")):
            status, _, payload = _raw_request(port, verb, path, body=body)
            assert status == 405, f"{verb} {path}"
            assert "not allowed" in payload["error"]
        status, _, payload = _raw_delete(port, path)
        assert status == 405 and "not allowed" in payload["error"]
        # An exotic verb falls into the same honest 405 path.
        status, _, payload = _raw_request(port, "BREW", path)
        assert status == 405 and "not allowed" in payload["error"]


def test_export_dir_untouched_by_documents_requests(server):
    """The M008 graph-request precedent applied to the documents routes:
    a corpus read, every name-route read and the traversal attempts leave
    the export directory byte-unchanged (name/size/mtime_ns snapshot
    identical before and after)."""
    srv = server
    before = _snapshot(srv.export_root)
    assert before, "the export must hold files to protect"

    _json(srv.base + "/api/documents")                      # the corpus
    _json(srv.base + f"/api/documents/{_sha1_name(URL_FAMILY)}")
    _json(srv.base + f"/api/documents/{_sha1_name(URL_REGISTER)}")
    _raw_get(srv.port, "/api/documents/..%2F..%2Findex.json")   # traversal
    _raw_get(srv.port, "/api/documents/../../gruneWoltdamm_review.json")
    _json(srv.base + "/api/documents/" + "0" * 40 + ".json")   # unknown name

    after = _snapshot(srv.export_root)
    assert before == after, "documents requests must not touch any export file"


# -- Relationships payload (M018 S01 T01) -------------------------------


@pytest.fixture()
def relationships_verdict_server(tmp_path):
    """A fresh, per-test export + server so the Relationships verdict-state
    tests never pollute the shared ``verdict_server`` fixture (whose sidecar
    ``test_export_dir_untouched_by_requests`` snapshots at its start)."""
    root = tmp_path / "relationships_verdict_export"
    root.mkdir()
    index_path = root / "gruneWoltdamm_review.json"
    documents_dir = root / "gruneWoltdamm_review_documents"
    export_review(
        _build_graph(),
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {URL_UNFETCHED: SNIPPET_TEXT},
        index_path,
        documents_dir,
        subject_given="Wilhelm",
        subject_surname="Gruneberg",
        review_graphs_dir=None,
        linked_ids=None,
    )
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(
        target=httpd.serve_forever, name="relationships-verdict-explorer", daemon=True
    )
    worker.start()
    try:
        yield types.SimpleNamespace(
            base=f"http://127.0.0.1:{port}",
            port=port,
            index_path=index_path,
            export_root=root,
            httpd=httpd,
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


def test_relationships_payload_lists_edges_and_marriages(server):
    """GET /api/relationships returns one row per relationship edge
    (parent-child, spouse) and one per recorded marriage couple, each
    with its kind, pair endpoints, evidence snippet, fact_id(s) and a
    null verdict when nothing is adjudicated."""
    status, headers, rows = _json(server.base + "/api/relationships")
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"

    # Two edges + two marriage couples.
    assert [r["kind"] for r in rows] == [
        "parent-child", "spouse", "marriage", "marriage"
    ]

    parent_child = rows[0]
    assert parent_child["person_a"] == "P1"
    assert parent_child["person_a_name"] == "Wilhelm Gruneberg"
    assert parent_child["person_b"] == "P3"
    assert parent_child["person_b_name"] == "Jakob Brauer"
    digest = hashlib.sha1(f"{URL_REGISTER}|father_row".encode()).hexdigest()[:12]
    assert parent_child["fact_id"] == f"rel/parent-child/P1/P3/{digest}"
    assert parent_child["evidence"] == "father: Jakob Brauer"
    assert parent_child["document"] == _sha1_name(URL_REGISTER)
    assert parent_child["confidence"] == 0.9
    assert parent_child["verdict"] is None

    spouse = rows[1]
    assert spouse["person_a"] == "P1" and spouse["person_b"] == "P2"
    assert spouse["evidence"] == ""  # the empty evidence_text stays a visible gap
    assert spouse["document"] == _sha1_name(URL_FAMILY)
    assert spouse["verdict"] is None

    # Both marriage couples: every fact carries its own fact_id/value/
    # evidence and a null verdict; the provenance-less marriage stays
    # honest (null document/evidence, not guesses).
    by_pair = {r["pair_name"]: r for r in rows if r["kind"] == "marriage"}
    assert set(by_pair) == {
        "anna gruneberg / wilhelm gruneberg",
        "anna gruneberg / jakob brauer",
    }

    p1p2 = by_pair["anna gruneberg / wilhelm gruneberg"]
    assert p1p2["person_a"] == "P1" and p1p2["person_b"] == "P2"
    year, place = p1p2["fields"]
    assert year["field"] == "marriage_year"
    assert year["fact_id"] == "marriage/P1/P2/marriage_year"
    assert year["value"] == "1920"
    assert year["evidence"] == "married 1920"
    assert year["document"] == _sha1_name(URL_FAMILY)
    assert year["verdict"] is None
    assert place["field"] == "marriage_place"
    assert place["fact_id"] == "marriage/P1/P2/marriage_place"
    assert place["value"] == "Sarata"
    assert place["verdict"] is None

    p2p3 = by_pair["anna gruneberg / jakob brauer"]
    assert p2p3["person_a"] == "P2" and p2p3["person_b"] == "P3"
    assert [f["field"] for f in p2p3["fields"]] == ["marriage_place"]
    only = p2p3["fields"][0]
    assert only["fact_id"] == "marriage/P2/P3/marriage_place"
    assert only["value"] == "Farnwald"
    assert only["document"] is None
    assert only["document_url"] is None
    assert only["verdict"] is None


def test_relationships_payload_grouping_is_kind_then_pair_name(server):
    """The payload is grouped kind-then-pair-name: parent-child before
    spouse before marriage, and within a kind the canonical pair label
    (casefolded, alphabetized) sorts rows."""
    _, _, rows = _json(server.base + "/api/relationships")
    keys = [(r["kind"], r["pair_name"]) for r in rows]
    assert keys == sorted(
        keys,
        key=lambda kv: (["parent-child", "spouse", "sibling", "marriage"].index(kv[0]), kv[1]),
    )
    # Explicitly: the marriage couples sort by their pair label.
    marriage_pairs = [r["pair_name"] for r in rows if r["kind"] == "marriage"]
    assert marriage_pairs == sorted(marriage_pairs)


def test_relationships_payload_reads_verdict_state(relationships_verdict_server):
    """The current verdict state is read from the sidecar: a written
    correct verdict appears on the matching edge row while the sibling
    edge stays unadjudicated (null)."""
    srv = relationships_verdict_server
    digest = hashlib.sha1(f"{URL_REGISTER}|father_row".encode()).hexdigest()[:12]
    fact_id = f"rel/parent-child/P1/P3/{digest}"
    body = json.dumps({
        "fact_id": fact_id, "verdict": "correct", "comment": "",
        "person_id": "P1", "fact_kind": "relationship",
    }).encode("utf-8")
    status, _, _ = _raw_post(srv.port, "/api/verdicts", body)
    assert status == 200

    _, _, rows = _json(srv.base + "/api/relationships")
    rel_row = next(r for r in rows if r["kind"] == "parent-child")
    assert rel_row["verdict"] is not None
    assert rel_row["verdict"]["verdict"] == "correct"
    spouse_row = next(r for r in rows if r["kind"] == "spouse")
    assert spouse_row["verdict"] is None


def test_relationships_payload_marriage_per_field_verdicts(relationships_verdict_server):
    """A marriage row carries per-field verdicts: a verdict on the year
    appears on the marriage_year field only, leaving the place field
    (and the other marriage couple) unadjudicated."""
    srv = relationships_verdict_server
    body = json.dumps({
        "fact_id": "marriage/P1/P2/marriage_year", "verdict": "incorrect",
        "comment": "wrong year", "person_id": "P1", "fact_kind": "marriage",
    }).encode("utf-8")
    assert _raw_post(srv.port, "/api/verdicts", body)[0] == 200

    _, _, rows = _json(srv.base + "/api/relationships")
    p1p2 = next(
        r for r in rows
        if r["kind"] == "marriage" and r["pair_name"] == "anna gruneberg / wilhelm gruneberg"
    )
    year = next(f for f in p1p2["fields"] if f["field"] == "marriage_year")
    place = next(f for f in p1p2["fields"] if f["field"] == "marriage_place")
    assert year["verdict"] is not None and year["verdict"]["verdict"] == "incorrect"
    assert year["verdict"]["comment"] == "wrong year"
    assert place["verdict"] is None


def test_relationships_route_read_only_no_write_verbs(server):
    """GET /api/relationships is GET-only: every write verb answers 405
    with the honest JSON body."""
    port = server.port
    for verb, body in (("POST", b"{}"), ("PUT", b""), ("PATCH", b"")):
        status, _, payload = _raw_request(port, verb, "/api/relationships", body=body)
        assert status == 405, f"{verb} /api/relationships"
        assert "not allowed" in payload["error"]
    status, _, payload = _raw_delete(port, "/api/relationships")
    assert status == 405 and "not allowed" in payload["error"]


def test_export_dir_untouched_by_relationships_requests(server):
    """A relationships-list request changes no byte on disk: the export
    directory snapshot is identical before and after."""
    srv = server
    before = _snapshot(srv.export_root)
    assert before, "the export must hold files to protect"
    _json(srv.base + "/api/relationships")
    after = _snapshot(srv.export_root)
    assert before == after, "relationships requests must not touch any export file"


# -- Relationships tab UI (M018 S01 T02) ---------------------------------


def test_shell_has_relationships_tab_and_pane():
    """The Relationships tab is a fourth top-level tab: a tab-bar button,
    a dedicated pane, and a switchTab dispatch on the "relationships" name,
    the same shape as People, Open facts and Documents."""
    shell = review_explorer._SHELL_HTML
    assert 'id="tab-relationships"' in shell
    assert 'id="relationships-pane"' in shell
    assert 'href="?tab=relationships"' in shell
    assert 'navigateTab("relationships", "push")' in shell
    # The pane is toggled with the same .active convention as the others.
    assert '#relationships-pane.active' in shell


def test_shell_relationships_kind_selector_all_four_on_by_default():
    """The kind selector exposes the four kinds and turns them all on by
    default, filtering the cached payload client-side (no re-fetch)."""
    shell = review_explorer._SHELL_HTML
    for kind in ("parent-child", "spouse", "sibling", "marriage"):
        assert kind in shell, f"kind {kind!r} must be in the shell"
    # All four on by default: the selection object is initialized true.
    assert re.search(r"relationshipKindSelection\[kind\]\s*=\s*true", shell)
    # The list fetches once; the filter re-renders from the cache only.
    assert 'getJSON("/api/relationships")' in shell
    assert "relationshipsCache" in shell
    assert "toggleRelationshipKind" in shell


def test_shell_relationships_rows_grouped_kind_then_pair_name():
    """Rows are grouped kind-then-pair-name: a heading per kind and the
    canonical pair label rendered per row."""
    shell = review_explorer._SHELL_HTML
    assert 'getJSON("/api/relationships")' in shell
    assert "relationship-group" in shell
    assert "pair_name" in shell
    assert "buildRelationshipRow" in shell


def test_shell_relationships_inline_verdict_controls():
    """Each row carries inline correct/incorrect/clear controls wired to the
    existing /api/verdicts route via the shared verdict machinery: edge rows
    with fact_kind relationship, marriage fields with fact_kind marriage."""
    shell = review_explorer._SHELL_HTML
    assert "relationshipVerdictControl" in shell
    assert "fillVerdictCell" in shell  # shared verdict controls (correct/incorrect/clear)
    assert re.search(
        r'relationshipVerdictControl\(row\.fact_id, row\.person_a, "relationship"\)',
        shell,
    )
    assert re.search(
        r'relationshipVerdictControl\(field\.fact_id, row\.person_a, "marriage"\)',
        shell,
    )


def test_shell_relationships_marriage_per_field_verdicts():
    """Marriage rows render per-field (year + place) verdicts: each field
    carries its own fact_id, value, evidence and an inline verdict."""
    shell = review_explorer._SHELL_HTML
    assert "buildRelationshipField" in shell
    assert "field.field" in shell
    assert "field.value" in shell
    assert "field.fact_id" in shell


# -- Relationships offline battery + shell smoke (M018 S01 T03) ---------


def test_relationships_offline_battery_all_four_kinds_and_verdict_state(tmp_path):
    """The offline battery: a hand-built index spreading all four kinds
    (parent-child, spouse, sibling, marriage) plus two marriage couples,
    with verdicts written to a real sidecar, exercising
    ReviewSession.relationships_payload() directly -- no export, no server.

    Verifies the payload returns every relationship edge and marriage
    couple with its correct fact_id(s) and resolved verdict state, that
    grouping is kind-then-pair-name (sibling sits between spouse and
    marriage), and that marriage rows carry per-field (year + place)
    verdicts."""
    index = {
        "schema_version": 1,
        "subject": {"given": "Ann", "surname": "Bee"},
        "people": [
            {"id": "P1", "primary_given": "Ann", "primary_surname": "Bee",
             "given_names": [], "surnames": [], "facts": []},
            {"id": "P2", "primary_given": "Bob", "primary_surname": "Cee",
             "given_names": [], "surnames": [], "facts": []},
            {"id": "P3", "primary_given": "Cam", "primary_surname": "Dee",
             "given_names": [], "surnames": [], "facts": []},
            {"id": "P4", "primary_given": "Dan", "primary_surname": "Eee",
             "given_names": [], "surnames": [], "facts": []},
        ],
        "relationships": [
            {"type": "parent-child", "person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P3", "person_b_name": "Cam Dee",
             "fact_id": "rel/parent-child/P1/P3/1", "confidence": 0.9,
             "evidence": {"evidence_text": "father: Cam Dee",
                          "document": "n.json",
                          "document_url": "https://n.example/doc-n"}},
            {"type": "spouse", "person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P2", "person_b_name": "Bob Cee",
             "fact_id": "rel/spouse/P1/P2/2", "confidence": 0.8,
             "evidence": {"evidence_text": "", "document": "m.json",
                          "document_url": "https://m.example/doc-m"}},
            {"type": "sibling", "person_a": "P3", "person_a_name": "Cam Dee",
             "person_b": "P4", "person_b_name": "Dan Eee",
             "fact_id": "rel/sibling/P3/P4/3", "confidence": 0.7,
             "evidence": {"evidence_text": "brother: Dan Eee",
                          "document": "s.json",
                          "document_url": "https://s.example/doc-s"}},
        ],
        "marriages": [
            {"person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P2", "person_b_name": "Bob Cee",
             "facts": [
                 {"field": "marriage_year",
                  "fact_id": "marriage/P1/P2/marriage_year",
                  "value": "1920", "evidence_text": "married 1920",
                  "document": "m.json",
                  "document_url": "https://m.example/doc-m"},
                 {"field": "marriage_place",
                  "fact_id": "marriage/P1/P2/marriage_place",
                  "value": "Yville", "evidence_text": "at Yville",
                  "document": "o.json",
                  "document_url": "https://o.example/doc-o"},
             ]},
            {"person_a": "P2", "person_a_name": "Bob Cee",
             "person_b": "P3", "person_b_name": "Cam Dee",
             "facts": [
                 {"field": "marriage_place",
                  "fact_id": "marriage/P2/P3/marriage_place",
                  "value": "Zburg", "evidence_text": None,
                  "document": None, "document_url": None},
             ]},
        ],
        "documents": [],
    }
    index_path = tmp_path / "gruneWoltdamm_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    session = ReviewSession(index, index_path, tmp_path)

    # Attach a real sidecar and adjudicate three facts: the sibling edge
    # (correct), the P1-P2 marriage_year (incorrect), and a cleared record
    # that must resolve to null (a tombstone is not a live verdict).
    session.verdicts = review_verdicts.VerdictStore.for_index(index_path)
    session.verdicts.record(
        fact_id="rel/sibling/P3/P4/3", verdict="correct", comment="",
        person_id="P3", fact_kind="relationship",
    )
    session.verdicts.record(
        fact_id="marriage/P1/P2/marriage_year", verdict="incorrect",
        comment="wrong year", person_id="P1", fact_kind="marriage",
    )
    session.verdicts.record(
        fact_id="rel/parent-child/P1/P3/1", verdict="incorrect",
        comment="later cleared", person_id="P1", fact_kind="relationship",
    )
    session.verdicts.clear(
        fact_id="rel/parent-child/P1/P3/1", person_id="P1",
        fact_kind="relationship",
    )

    rows = session.relationships_payload()

    # Every edge + every couple, grouped kind-then-pair-name: sibling sits
    # between spouse and marriage; the two couples sort by pair label.
    assert [r["kind"] for r in rows] == [
        "parent-child", "spouse", "sibling", "marriage", "marriage"
    ]
    assert [r["pair_name"] for r in rows] == [
        "ann bee / cam dee",   # parent-child
        "ann bee / bob cee",   # spouse
        "cam dee / dan eee",   # sibling
        "ann bee / bob cee",   # marriage (couple sort by pair label)
        "bob cee / cam dee",
    ]

    parent_child, spouse, sibling, p1p2, p2p3 = rows

    # Correct fact_id(s) and evidence per row.
    assert parent_child["fact_id"] == "rel/parent-child/P1/P3/1"
    assert parent_child["evidence"] == "father: Cam Dee"
    assert parent_child["confidence"] == 0.9
    assert spouse["fact_id"] == "rel/spouse/P1/P2/2"
    assert spouse["evidence"] == ""
    assert sibling["fact_id"] == "rel/sibling/P3/P4/3"
    assert sibling["person_a"] == "P3" and sibling["person_b"] == "P4"

    # Verdict state resolves through the sidecar: the sibling edge is
    # correct, the cleared parent-child tombstone resolves to null.
    assert sibling["verdict"] is not None
    assert sibling["verdict"]["verdict"] == "correct"
    assert parent_child["verdict"] is None  # cleared -> not a live verdict
    assert spouse["verdict"] is None

    # Marriage rows carry per-field (year + place) verdicts: the year is
    # incorrect, the place (and the other couple) stay unadjudicated.
    assert [f["field"] for f in p1p2["fields"]] == [
        "marriage_year", "marriage_place"
    ]
    year = next(f for f in p1p2["fields"] if f["field"] == "marriage_year")
    place = next(f for f in p1p2["fields"] if f["field"] == "marriage_place")
    assert year["fact_id"] == "marriage/P1/P2/marriage_year"
    assert year["value"] == "1920"
    assert year["verdict"] is not None and year["verdict"]["verdict"] == "incorrect"
    assert year["verdict"]["comment"] == "wrong year"
    assert place["verdict"] is None
    # The provenance-less second couple stays honest: one field, null doc.
    assert [f["field"] for f in p2p3["fields"]] == ["marriage_place"]
    assert p2p3["fields"][0]["document"] is None
    assert p2p3["fields"][0]["verdict"] is None


def test_shell_relationships_kind_selector_filters_without_refetch():
    """The kind selector filters the cached /api/relationships payload
    client-side: toggling a kind re-renders from the in-memory cache only
    (a single fetch of /api/relationships exists in the whole shell), and
    the shown list is the cached rows filtered by the selection -- the
    payload bytes never change, only what the client shows."""
    shell = review_explorer._SHELL_HTML
    # Exactly one fetch of the relationships payload: filtering never
    # re-fetches (there is no second getJSON call to the relationships route).
    assert shell.count('getJSON("/api/relationships")') == 1
    # The shown list is the cached rows filtered by the selection.
    assert "rows.filter(function (r) { return relationshipKindSelection[r.kind]; })" in shell
    assert "relationshipsCache" in shell
    # Toggling a kind flips the selection and re-renders the cached list.
    assert "relationshipKindSelection[kind] = !relationshipKindSelection[kind]" in shell
    assert "renderRelationshipsList()" in shell
    # The selection starts with all four kinds on (the default contract).
    assert re.search(r"relationshipKindSelection\[kind\]\s*=\s*true", shell)


def test_relationships_tab_reachable_over_live_server(server):
    """Source-pinned shell smoke: GET / serves the embedded shell whose
    Relationships tab (button + pane + switchTab dispatch) is wired, and
    the live corpus route the tab fetches answers 200 JSON -- the tab is
    reachable end-to-end."""
    status, _, body = _get(server.base + "/")
    assert status == 200
    html = body.decode("utf-8")
    assert 'id="tab-relationships"' in html
    assert 'id="relationships-pane"' in html
    assert 'navigateTab("relationships", "push")' in html
    assert 'getJSON("/api/relationships")' in html

    status, headers, rows = _json(server.base + "/api/relationships")
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert isinstance(rows, list) and rows


# -- negative paths (Q5/Q7) --------------------------------------------

def test_unknown_person_404(server):
    status, headers, payload = _json(server.base + "/api/people/P999")
    assert status == 404
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert payload["status"] == 404 and "P999" in payload["error"]
    # And a traversal-shaped person id is just an unknown id: dict lookup,
    # never a path.
    status, _, payload = _json(server.base + "/api/people/..%2Findex.json")
    assert status == 404 and payload["status"] == 404


def test_document_route_traversal_guard(server):
    port, base = server.port, server.base
    # Encoded traversal never reaches the filesystem: the name fails the
    # store-filename pattern and 404s honestly.
    status, _, payload = _raw_get(port, "/api/documents/..%2F..%2Findex.json")
    assert status == 404 and "documents-store" in payload["error"]
    # A literal ../ path is not even a document route (generic 404).
    status, _, payload = _raw_get(port, "/api/documents/../../gruneWoltdamm_review.json")
    assert status == 404
    # Uppercase hex is not a store filename.
    status, _, payload = _json(base + f"/api/documents/{_sha1_name(URL_FAMILY).upper()}")
    assert status == 404
    # A well-formed name that exists neither in the index nor on disk.
    status, _, payload = _json(base + "/api/documents/" + "0" * 40 + ".json")
    assert status == 404 and "no documents-store file" in payload["error"]
    # kind=absent: cited by the index, no file by design, honest 404.
    status, _, payload = _json(base + f"/api/documents/{_sha1_name(URL_ABSENT)}")
    assert status == 404 and "kind=absent" in payload["error"]
    # A real stored document still resolves.
    status, _, payload = _json(base + f"/api/documents/{_sha1_name(URL_FAMILY)}")
    assert status == 200 and payload["text"] == FAMILY_TEXT


def test_non_get_methods_answer_405(server):
    """POST and DELETE on a non-verdict path (/api/session) must still answer
    405 -- the breach is narrowly scoped to /api/verdicts only."""
    base = server.base
    for method, data in (("POST", b"{}"), ("DELETE", None), ("PUT", b""), ("PATCH", b""), ("HEAD", None)):
        request = urllib.request.Request(base + "/api/session", data=data, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                status, body = response.status, response.read()
        except urllib.error.HTTPError as exc:
            status, body = exc.code, exc.read()
        assert status == 405, f"{method} on /api/session did not answer 405"
        if method != "HEAD":
            payload = json.loads(body.decode("utf-8"))
            assert payload["status"] == 405
        else:
            assert body == b""
    # An exotic verb falls into the same honest 405 path.
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
    try:
        connection.request("BREW", "/api/session")
        response = connection.getresponse()
        status, payload = response.status, json.loads(response.read().decode("utf-8"))
    finally:
        connection.close()
    assert status == 405 and payload["status"] == 405


def test_host_guard_403(server):
    # A non-loopback Host is the DNS-rebinding shape: refused before any
    # route runs, with an honest JSON body.
    status, _, payload = _raw_get(
        server.port, "/api/session", headers={"Host": "evil.example.com"}
    )
    assert status == 403 and payload["status"] == 403 and "loopback" in payload["error"]
    # A suffix lookalike is refused too.
    status, _, _ = _raw_get(
        server.port, "/api/session", headers={"Host": "127.0.0.1.evil.com"}
    )
    assert status == 403
    # localhost[:port] is accepted like 127.0.0.1[:port].
    status, _, _ = _raw_get(server.port, "/api/session", headers={"Host": f"localhost:{server.port}"})
    assert status == 200
    # The shell route sits behind the same guard: a foreign Host never
    # reaches GET / either.
    status, _, payload = _raw_get(server.port, "/", headers={"Host": "evil.example.com"})
    assert status == 403 and payload["status"] == 403


# -- loader and server construction ------------------------------------

def test_load_errors_before_any_bind(server, tmp_path: Path):
    """Missing index file, corrupt JSON, and a future schema_version all
    fail loudly -- naming the file -- before any bind happens."""
    with pytest.raises(OSError, match="missing_review.json"):
        build_server(tmp_path / "missing_review.json", 0)

    corrupt = tmp_path / "corrupt_review.json"
    corrupt.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="corrupt_review.json"):
        ReviewSession.load(corrupt)
    with pytest.raises(ValueError, match="corrupt_review.json"):
        build_server(corrupt, 0)

    index = json.loads(server.index_path.read_text(encoding="utf-8"))
    index["schema_version"] = 3
    future = tmp_path / "future_review.json"
    future.write_text(json.dumps(index), encoding="utf-8")
    with pytest.raises(ValueError, match="schema_version"):
        ReviewSession.load(future)
    with pytest.raises(ValueError, match="future_review.json"):
        build_server(future, 0)


def test_schema_version_2_loads(server, tmp_path: Path):
    """D193: the explorer also serves the additive-statements schema 2;
    the ``statements`` key is additive and the session exposes it in the
    raw index unchanged."""
    index = json.loads(server.index_path.read_text(encoding="utf-8"))
    index["schema_version"] = 2
    for person in index["people"]:
        person["statements"] = [
            {"field": "birth_year", "value": "1895", "document_url": None,
             "document": None, "statement_id": "S1", "stable_id": "abc123",
             "winner": True, "evidence": []},
        ]
    v2 = tmp_path / "v2_review.json"
    v2.write_text(json.dumps(index), encoding="utf-8")

    session = ReviewSession.load(v2)
    assert session.schema_version == 2
    assert session.index["people"][0]["statements"][0]["winner"] is True
    first_id = session.people[0]["id"]
    assert session.people_by_id[first_id]["statements"][0]["statement_id"] == "S1"


def test_taken_port_raises_oserror_naming_the_port(server):
    with pytest.raises(OSError, match=str(server.port)):
        build_server(server.index_path, server.port)


def test_build_server_signature_has_no_host_parameter():
    parameters = inspect.signature(review_explorer.build_server).parameters
    assert set(parameters) == {"index_path", "port"}, (
        "localhost-only is structural: no host parameter may exist"
    )


def test_server_binds_loopback_only(server):
    assert server.httpd.server_address == ("127.0.0.1", server.port)


def test_module_source_has_no_client_network_imports():
    """The explorer never issues a request of its own: its source holds
    no client-network import and no outbound-connection call.  The only
    project import is review_verdicts (the verdict sidecar), which is an
    intentional, non-network dependency added in S03 T02."""
    source = Path(review_explorer.__file__).read_text(encoding="utf-8")
    for needle in (
        "import requests", "from requests", "urllib.request", "urllib3",
        "http.client", "import socket", "socket.create_connection",
        "import odessa_tool", "from odessa_tool",
    ):
        assert needle not in source, f"forbidden client-network import marker: {needle!r}"
    # The one allowed project import must be present.
    assert "from . import review_verdicts" in source


def test_export_dir_untouched_by_requests(verdict_server):
    """D037 narrowed contract: the index and documents store are byte-identical
    after a full session including verdict writes; the ONLY path that changes
    is the verdict sidecar (a gitignored sibling of the index)."""
    from urllib.parse import quote as urlquote
    srv = verdict_server
    before = _snapshot(srv.export_root)
    assert before, "the export must hold files to protect"
    index_rel = str(srv.index_path.relative_to(srv.export_root))
    docs_rel = str(srv.index_path.parent.relative_to(srv.export_root))

    _get(srv.base + "/")
    _json(srv.base + "/api/session")
    _json(srv.base + "/api/people?q=gruneberg")
    _json(srv.base + "/api/people/P3")
    _json(srv.base + f"/api/documents/{_sha1_name(URL_REGISTER)}")
    _json(srv.base + "/api/people/P999")
    _json(srv.base + "/api/recalls")
    _raw_get(srv.port, "/api/documents/..%2Fx.json")
    _raw_get(srv.port, "/api/session", headers={"Host": "evil.example.com"})
    _json(srv.base + "/api/graphs/P1.png")    # no-graphs-store 404 (verdict_export has no graphs)
    _raw_get(srv.port, "/api/graphs/..%2F..%2Fsecret.png")  # traversal attempt

    # Verdict write (the one path that IS allowed to produce a new file).
    body = json.dumps({
        "fact_id": "P1/birth_year", "verdict": "correct",
        "comment": "", "person_id": "P1", "fact_kind": "vital",
    }).encode("utf-8")
    _raw_post(srv.port, "/api/verdicts", body)

    after = _snapshot(srv.export_root)

    # Index file and every file under the documents dir are unchanged.
    before_by_name = {name: (size, mtime) for name, size, mtime in before}
    after_by_name = {name: (size, mtime) for name, size, mtime in after}
    for name, vals in before_by_name.items():
        assert name in after_by_name, f"file disappeared: {name}"
        assert after_by_name[name] == vals, f"file changed: {name}"

    # The only new path is the verdict sidecar.
    new_paths = set(after_by_name) - set(before_by_name)
    verdict_rel = str(
        review_verdicts.store_path_for_index(srv.index_path).relative_to(srv.export_root)
    )
    assert new_paths == {verdict_rel}, (
        f"unexpected new paths after verdict write: {new_paths - {verdict_rel}}"
    )


def test_stderr_access_log_is_metadata_only(server, capsys):
    """The per-request stderr access log stays method, path, status --
    and never carries a name or document text (INV-05)."""
    _get(server.base + "/api/session")
    captured = capsys.readouterr()
    assert '"GET /api/session HTTP/1.1" 200' in captured.err
    assert "Wilhelm" not in captured.err and "Gruneberg" not in captured.err
    assert "1891" not in captured.err


# -- the embedded shell (T02) -------------------------------------------


def test_root_serves_shell_html(server):
    """GET / serves the embedded shell as the only static route: 200,
    text/html, the stable title marker, and byte-for-byte the module
    constant (the served page IS the embedded file)."""
    status, headers, body = _get(server.base + "/")
    assert status == 200
    assert headers["Content-Type"] == "text/html; charset=utf-8"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Cache-Control"] == "no-store"
    html = body.decode("utf-8")
    assert html.startswith("<!DOCTYPE html>")
    marker = re.search(r"<title>(.*?)</title>", html, re.DOTALL)
    assert marker is not None, "the shell must carry a stable title marker"
    assert marker.group(1).strip() == "Odessa review explorer"
    assert body == review_explorer._SHELL_HTML.encode("utf-8")


def test_shell_references_only_implemented_api_routes():
    """Every /api/ literal the shell's JS references must be one of the
    implemented route prefixes -- the page can only ever talk to routes
    that exist."""
    literals = re.findall(r"/api/[A-Za-z0-9_/.\-]*", review_explorer._SHELL_HTML)
    assert literals, "the shell must drive the explorer through the JSON API"
    for literal in literals:
        assert literal.startswith(
            ("/api/session", "/api/people", "/api/documents", "/api/verdicts", "/api/recalls",
             "/api/graphs/", "/api/open", "/api/relationships", "/api/candidates",
             "/api/verdict-summary", "/api/timeline")
        ), f"shell references an unimplemented API route: {literal}"
    # The shell must actively reference all three verdict routes and all
    # three recall routes (S04: POST, DELETE and the boot GET).
    for route in ("/api/verdicts", "/api/recalls"):
        assert any(lit.startswith(route) for lit in literals), (
            f"the shell must reference {route}"
        )


def test_shell_verdict_post_sends_json_content_type():
    """The shell's verdict POST declares Content-Type: application/json so
    the server's Content-Type guard accepts it."""
    shell = review_explorer._SHELL_HTML
    # Both key and value must appear together near the fetch POST call.
    ct_idx = shell.find('"Content-Type"')
    assert ct_idx != -1, "the shell must set Content-Type on the verdict POST"
    aj_idx = shell.find('"application/json"', ct_idx)
    assert aj_idx != -1 and aj_idx - ct_idx < 300, (
        "Content-Type: application/json must appear in the verdict POST fetch call"
    )


def test_shell_has_no_external_references():
    """The shell renders with the network cable unplugged: no external
    URL literal, no CDN/font/image script or stylesheet reference, no CSS
    import of any kind."""
    shell = review_explorer._SHELL_HTML
    for needle in ("http://", "https://", "<script src", "<link ", "@import", "srcset"):
        assert needle not in shell, f"external-reference marker in shell: {needle!r}"


def test_shell_never_builds_html_from_data():
    """The escaping rule, greppable: dynamic text goes through
    textContent/createElement only -- no innerHTML anywhere (the stored
    document text is real site data, not trusted markup)."""
    shell = review_explorer._SHELL_HTML
    for needle in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert needle not in shell, f"markup-building marker in shell: {needle!r}"
    assert "textContent" in shell and "createElement" in shell


# -- linked-GEDCOM membership badge (S03 T03) ---------------------------


@pytest.fixture(scope="module")
def linked_server(tmp_path_factory) -> types.SimpleNamespace:
    """The badge's source, produced the way cli.py produces it: a review
    index built by the real exporter with ``linked_ids`` set to the
    subject's connected component -- exactly the frozenset cli.py hands
    write_gedcom as only_person_ids ('gedcom' among the formats) -- then
    loaded into the real ReviewSession.  The unit cases below read
    people_payload / person_payload off it directly."""
    root = tmp_path_factory.mktemp("review_export_linked")
    graph = _build_graph()
    # The CLI's idempotent subject lookup (same given/surname/variant
    # table resolves back to the exact Person the crawl created).
    root_id = graph.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0).id
    linked_ids = frozenset(graph.connected_people(root_id))
    index_path = root / "gruneWoltdamm_review.json"
    documents_dir = root / "gruneWoltdamm_review_documents"
    export_review(
        graph,
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {URL_UNFETCHED: SNIPPET_TEXT},
        index_path,
        documents_dir,
        subject_given="Wilhelm",
        subject_surname="Gruneberg",
        review_graphs_dir=None,
        linked_ids=linked_ids,
    )
    return types.SimpleNamespace(
        session=ReviewSession.load(index_path),
        linked_ids=linked_ids,
        index_path=index_path,
    )


def test_people_payload_stamps_linked_gedcom_true_and_false(linked_server):
    """A people_payload unit case carrying the field from an index built
    via the real exporter: True for every person in the subject's
    connected component (the root, spouse and child), False for the
    same-named person whose document never linked back (INV-03) -- the
    reviewer sees who the linked GEDCOM drops, never silence."""
    payload = linked_server.session.people_payload(None)
    marked = {p["id"]: p["linked_gedcom"] for p in payload["people"]}
    assert {pid for pid, value in marked.items() if value} == set(linked_server.linked_ids)
    # Every value is a real bool -- True and False alike, not only True.
    assert all(isinstance(value, bool) for value in marked.values())
    assert any(value for value in marked.values()) and any(
        value is False for value in marked.values()
    )
    assert marked["P4"] is False  # Elisabeth Brauer, the unlinked node


def test_people_payload_with_q_filter_keeps_linked_gedcom(linked_server):
    """The name filter must not drop or blank the badge field: a filtered
    list still carries every matched person's linked_gedcom."""
    payload = linked_server.session.people_payload("Gruneberg")
    assert payload["people"]
    assert all(p["linked_gedcom"] is True for p in payload["people"])


def test_person_payload_passes_linked_gedcom_through(linked_server):
    """The detail payload passes the field through verbatim: it equals the
    index entry's own value for the same person -- no recomputation."""
    for person in linked_server.session.people:
        detail = linked_server.session.person_payload(person["id"])
        assert detail["linked_gedcom"] == person["linked_gedcom"]
        assert isinstance(detail["linked_gedcom"], bool)


def test_person_payload_pre_s03_index_carries_no_linked_gedcom(server):
    """Honest absence on the detail route: a review-only (pre-S03) index
    entry names no linked GEDCOM, so the served person payload carries
    the field nowhere -- pass-through, not fabricated False."""
    session = ReviewSession.load(server.index_path)
    detail = session.person_payload("P1")
    assert "linked_gedcom" not in detail


def test_shell_badges_linked_gedcom_strictly_on_true():
    """The people-selection bar badges every person whose entry marks
    them in the linked GEDCOM: a span.badge-linked with the short honest
    'ged' text, the title/aria label, appended before the person's name
    text -- and the check is strictly true, so a pre-S03 export (field
    null or absent) and a stamped-out person (False) render no badge at
    all (the whole feature is the strictly-true check)."""
    shell = review_explorer._SHELL_HTML
    strictly = re.search(r"p\.linked_gedcom\s*===\s*true", shell)
    assert strictly, "the shell must badge strictly on p.linked_gedcom === true"
    zone = shell[strictly.start(): strictly.start() + 700]
    assert "badge-linked" in zone, "the badge span must be inside the true branch"
    assert '"ged"' in zone, "the badge carries the short honest 'ged' text"
    assert "in linked GEDCOM export" in zone, "the badge carries its title/aria label"
    # Badge before the name text: the renderPeople body (up to the next
    # named function declaration) must build the button's badge branch
    # before appending the name text node.
    render_start = shell.index("function renderPeople() {")
    body = shell[render_start:shell.index("function showPerson(id) {")]
    assert "badge-linked" in body, "renderPeople must render the badge"
    assert body.index("badge-linked") < body.index("createTextNode"), (
        "the badge element must be added before the name text"
    )
    assert re.search(r"if \(p\.linked_gedcom === true\)", body), (
        "the badge itself must sit inside the strictly-true branch"
    )


def test_shell_badge_css_legible_on_both_backgrounds():
    """The badge style lives in the shell's style block: one rule for the
    normal surface and one for the selected button's dark background, so
    the marker never vanishes from either state."""
    shell = review_explorer._SHELL_HTML
    style_start = shell.index("<style>")
    style_end = shell.index("</style>")
    style = shell[style_start:style_end]
    assert "badge-linked" not in shell[:style_start], "badge styles belong in the style block"
    assert re.search(r"\.badge-linked\s*\{[^}]*background[^}]*\}", style), (
        "the normal-surface badge rule must be in the style block"
    )
    assert re.search(r"#people-list li\.selected a \.badge-linked\s*\{", style), (
        "the selected dark-background badge rule must be in the style block"
    )


# -- verdict API (S03 T02) -----------------------------------------------


def test_verdict_round_trip_post_then_get(verdict_server):
    """POST a verdict then GET /api/verdicts -- the verdict appears keyed
    by fact_id with the stored fields intact."""
    srv = verdict_server
    body = json.dumps({
        "fact_id": "P2/sex", "verdict": "correct",
        "comment": "confirmed in register", "person_id": "P2", "fact_kind": "vital",
    }).encode("utf-8")
    post_status, _, post_payload = _raw_post(srv.port, "/api/verdicts", body)
    assert post_status == 200
    assert post_payload["fact_id"] == "P2/sex"
    assert post_payload["verdict"] == "correct"
    assert post_payload["comment"] == "confirmed in register"

    get_status, _, verdicts = _json(srv.base + "/api/verdicts")
    assert get_status == 200
    assert "P2/sex" in verdicts
    assert verdicts["P2/sex"]["verdict"] == "correct"


def test_verdict_restart_persistence(tmp_path):
    """Verdicts survive an explorer restart: build a server, write a
    verdict, shut down, build a second server on the same index -- the
    verdict is present in the second server's GET /api/verdicts."""
    index_path = tmp_path / "gruneWoltdamm_review.json"
    docs_dir = tmp_path / "gruneWoltdamm_review_documents"
    export_review(
        _build_graph(),
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {URL_UNFETCHED: SNIPPET_TEXT},
        index_path, docs_dir,
        subject_given="Wilhelm", subject_surname="Gruneberg",
        review_graphs_dir=None,
        linked_ids=None,
    )

    # First server: write a verdict then shut down.
    httpd1 = build_server(index_path, 0)
    port1 = httpd1.server_address[1]
    t1 = threading.Thread(target=httpd1.serve_forever, daemon=True)
    t1.start()
    body = json.dumps({
        "fact_id": "P3/death_year", "verdict": "incorrect",
        "comment": "birth, not death", "person_id": "P3", "fact_kind": "vital",
    }).encode("utf-8")
    status, _, _ = _raw_post(port1, "/api/verdicts", body)
    assert status == 200
    httpd1.shutdown()
    httpd1.server_close()
    t1.join(timeout=5)

    # Second server on the same index: verdict must survive restart.
    httpd2 = build_server(index_path, 0)
    port2 = httpd2.server_address[1]
    t2 = threading.Thread(target=httpd2.serve_forever, daemon=True)
    t2.start()
    try:
        get_status, _, verdicts = _json(f"http://127.0.0.1:{port2}/api/verdicts")
        assert get_status == 200
        assert "P3/death_year" in verdicts
        assert verdicts["P3/death_year"]["verdict"] == "incorrect"
    finally:
        httpd2.shutdown()
        httpd2.server_close()
        t2.join(timeout=5)


def test_verdict_delete_clears(verdict_server):
    """DELETE /api/verdicts/<fact_id> appends a tombstone; GET no longer
    includes the fact_id in resolved verdicts."""
    from urllib.parse import quote as urlquote
    srv = verdict_server
    # Write a verdict first.
    body = json.dumps({
        "fact_id": "P1/birth_place", "verdict": "correct",
        "comment": "", "person_id": "P1", "fact_kind": "vital",
    }).encode("utf-8")
    _raw_post(srv.port, "/api/verdicts", body)

    # Delete it.
    fact_id_encoded = urlquote("P1/birth_place", safe="")
    del_status, _, del_payload = _raw_delete(srv.port, f"/api/verdicts/{fact_id_encoded}")
    assert del_status == 200
    assert del_payload["fact_id"] == "P1/birth_place"
    assert del_payload["verdict"] is None

    # GET /api/verdicts must not include it any more.
    _, _, verdicts = _json(srv.base + "/api/verdicts")
    assert "P1/birth_place" not in verdicts


def test_verdict_unknown_fact_id_400(verdict_server):
    """POST with a fact_id that is not in the session answers 400."""
    body = json.dumps({
        "fact_id": "P99/nonexistent", "verdict": "correct",
        "comment": "", "person_id": "", "fact_kind": "",
    }).encode("utf-8")
    status, _, payload = _raw_post(verdict_server.port, "/api/verdicts", body)
    assert status == 400
    assert "P99/nonexistent" in payload["error"]


def test_verdict_non_json_content_type_415(verdict_server):
    """POST with Content-Type text/plain answers 415."""
    body = b'{"fact_id": "P1/birth_year", "verdict": "correct", "comment": "", "person_id": "", "fact_kind": ""}'
    status, _, payload = _raw_post(
        verdict_server.port, "/api/verdicts", body,
        headers={"Content-Type": "text/plain"},
    )
    assert status == 415
    assert "application/json" in payload["error"]


def test_verdict_cross_origin_403(verdict_server):
    """POST with a cross-origin Origin header answers 403."""
    body = json.dumps({
        "fact_id": "P1/birth_year", "verdict": "correct",
        "comment": "", "person_id": "", "fact_kind": "",
    }).encode("utf-8")
    status, _, payload = _raw_post(
        verdict_server.port, "/api/verdicts", body,
        headers={"Origin": "http://evil.example.com"},
    )
    assert status == 403
    assert "same-origin" in payload["error"].lower() or "origin" in payload["error"].lower()


def test_verdict_foreign_host_post_403(verdict_server):
    """POST with a non-loopback Host answers 403 (DNS-rebinding guard)."""
    body = json.dumps({
        "fact_id": "P1/birth_year", "verdict": "correct",
        "comment": "", "person_id": "", "fact_kind": "",
    }).encode("utf-8")
    status, _, payload = _raw_post(
        verdict_server.port, "/api/verdicts", body,
        headers={"Host": "evil.example.com"},
    )
    assert status == 403
    assert "loopback" in payload["error"]


def test_verdict_malformed_json_400(verdict_server):
    """POST with a malformed JSON body answers 400."""
    status, _, payload = _raw_post(verdict_server.port, "/api/verdicts", b"{not valid json")
    assert status == 400
    assert "JSON" in payload["error"]


def test_verdict_oversized_body_rejected(verdict_server):
    """POST with a Content-Length above the 64 KiB cap answers 413."""
    oversized = b"x" * (65536 + 1)
    status, _, payload = _raw_post(verdict_server.port, "/api/verdicts", oversized)
    assert status == 413


def test_verdict_post_to_api_session_still_405(verdict_server):
    """POST to /api/session (non-verdict path) must still answer 405."""
    body = json.dumps({"fact_id": "P1/birth_year"}).encode("utf-8")
    status, _, payload = _raw_post(verdict_server.port, "/api/session", body)
    assert status == 405
    assert payload["status"] == 405

# ----------------------------------------------------------------------
# R-snip + app-frame shell contract: the snippet-vs-store matcher, the
# display-only evidence note, and the viewport-filling layout.
# ----------------------------------------------------------------------


def test_shell_renders_the_evidence_note_as_display_only_context():
    """The parser-added inference marker reaches the page through the
    note field, next to the evidence -- never inside the matched
    snippet."""
    shell = review_explorer._SHELL_HTML
    assert 'fact.evidence_note' in shell
    assert 'evidence.evidence_note' in shell
    assert 'display-only' in shell


def test_shell_marks_verbatim_first_then_normalized_fallback():
    """Matching is exact-substring first (the export contract), with a
    whitespace-normalized fallback that maps the hit back into the raw
    text -- never a guessed position."""
    shell = review_explorer._SHELL_HTML
    assert "text.indexOf(needle)" in shell
    assert "function normalizedFind(" in shell
    assert "map[at]" in shell


def test_shell_says_why_a_truncated_store_cannot_mark():
    """A truncated store keeps only a prefix: the note names the real
    gap (stored vs full chars) instead of a bare not-found line."""
    shell = review_explorer._SHELL_HTML
    assert "lies beyond the stored text" in shell
    assert "doc.stored_chars" in shell
    assert "doc.full_chars" in shell


def test_shell_layout_fills_the_viewport_and_opens_text_beside_facts():
    """App-frame layout: the workbench fills the window (header + flex
    row under it), each pane scrolls independently, and the stored-text
    view is a side column, not a section appended below the facts."""
    shell = review_explorer._SHELL_HTML
    assert "html { height: 100%; }" in shell
    assert "flex-direction: column; overflow: hidden;" in shell
    assert "#document-view[hidden] { display: none; }" in shell
    assert "flex: 0 0 clamp(320px, 38vw, 720px);" in shell
    assert "flex-wrap: wrap" not in shell.split("<style>")[1].split("</style>")[0]
    # the old fixed-fraction scroll caps are gone: the panes scroll
    assert "max-height: 72vh" not in shell
    assert "max-height: 60vh" not in shell


# -- warnings as verdict targets (INV-03 notes, reviewer-labelable) ------


def test_warning_items_export_and_validate_as_verdict_targets(verdict_server):
    """Every INV-03 note exports as a stable `warn/...` item with its
    source citation; the session accepts the warning fact id on the
    verdict write path and the person payload carries the warnings."""
    srv = verdict_server
    index = json.loads(srv.index_path.read_text(encoding="utf-8"))
    warned = next(p for p in index["people"] if p.get("warnings"))
    warning = warned["warnings"][0]
    assert warning["text"] == (
        "Same-named person whose document never linked back to the subject "
        "-- verify separately."
    )
    assert warning["document_url"] is None and warning["document"] is None

    status, _, person = _json(srv.base + "/api/people/" + warned["id"])
    assert status == 200
    assert person["warnings"] == warned["warnings"]

    body = json.dumps({
        "fact_id": warning["fact_id"], "verdict": "incorrect",
        "comment": "false-positive rejection", "person_id": warned["id"],
        "fact_kind": "warning",
    }).encode("utf-8")
    post_status, _, post_payload = _raw_post(srv.port, "/api/verdicts", body)
    assert post_status == 200
    assert post_payload["fact_id"] == warning["fact_id"]

    get_status, _, verdicts = _json(srv.base + "/api/verdicts")
    assert get_status == 200
    assert verdicts[warning["fact_id"]]["verdict"] == "incorrect"


def test_shell_renders_the_warnings_section_with_verdict_controls():
    """The INV-03 warnings section: every crawler-withheld judgment shows
    with its stable fact id, provenance, and the same verdict controls a
    derived fact gets."""
    shell = review_explorer._SHELL_HTML
    assert "function warningsSection(" in shell
    assert "warnings -- judgments the crawler withheld or flagged" in shell
    assert 'verdictCell(warning.fact_id || null, personId || "", "warning")' in shell
    assert 'warningsSection(person.warnings, person.id)' in shell


# -- recall routes (S04 T03): POST/GET/DELETE /api/recalls -----------------
#
# The recall route trio mirrors the verdict routes' guards-first battery
# (MEM113): host -> same-origin -> content-type -> body cap -> JSON shape
# -> per-guard schema validation, each guard answering its own honest
# error status before any state is touched, then the append through the
# store's record_recall_* methods (the sole write path; this module never
# opens the store itself).  Recall ids carry a slash ("missing/<hex>"), so
# every DELETE path carries the id percent-encoded exactly like the
# DELETE /api/verdicts/<fact_id> precedent.


_RECALL_PERSON_BODY = {
    "recall_kind": "person", "given": "Sterbweiderich", "surname": "Steinmark",
    "relation": "sibling", "anchor_person_id": "P1",
    "comment": "the brother the family sheet never mentions",
}


def test_recall_post_person_anchored_round_trip(verdict_server):
    """POST a person-kind recall anchored to P1: 200 with the stored
    record (digest id, verdict "missing", the uniform person_id = anchor),
    and GET /api/recalls lists it.  Re-filing with a new comment lands on
    the same id (comment excluded from the digest) with the new comment
    live (last-line-wins)."""
    srv = verdict_server
    status, _, record = _raw_post(srv.port, "/api/recalls", json.dumps(_RECALL_PERSON_BODY).encode("utf-8"))
    assert status == 200
    assert record["fact_id"].startswith("missing/")
    assert record["verdict"] == "missing"
    assert record["recall_kind"] == "person"
    assert record["given"] == "Sterbweiderich" and record["surname"] == "Steinmark"
    assert record["relation"] == "sibling"
    assert record["anchor_person_id"] == "P1"
    assert record["person_id"] == "P1"  # uniform person key: the anchor
    assert record["fact_kind"] == "recall_person"
    assert record["schema_version"] == review_verdicts.VERDICT_SCHEMA_VERSION
    assert record["recorded_at"]

    refile = dict(_RECALL_PERSON_BODY, comment="corrected comment, same gap")
    status, _, record2 = _raw_post(srv.port, "/api/recalls", json.dumps(refile).encode("utf-8"))
    assert status == 200 and record2["fact_id"] == record["fact_id"]

    get_status, _, recalls = _json(srv.base + "/api/recalls")
    assert get_status == 200
    assert recalls[record["fact_id"]]["comment"] == "corrected comment, same gap"


def test_recall_post_person_unanchored_round_trip(verdict_server):
    """POST a person-kind recall with no relation and no anchor: 200, the
    record carries relation/anchor_person_id None and person_id ""."""
    srv = verdict_server
    body = json.dumps({
        "recall_kind": "person", "given": "Konrad", "surname": "Vogt",
        "comment": "seen in a register row, never linked to the subject",
    }).encode("utf-8")
    status, _, record = _raw_post(srv.port, "/api/recalls", body)
    assert status == 200
    assert record["recall_kind"] == "person"
    assert record["relation"] is None and record["anchor_person_id"] is None
    assert record["person_id"] == ""  # unanchored: no person page owns it
    assert record["fact_kind"] == "recall_person"

    _, _, recalls = _json(srv.base + "/api/recalls")
    assert record["fact_id"] in recalls


def test_recall_post_fact_round_trip(verdict_server):
    """POST a fact-kind recall for P3 (whose export entry has no birth
    place): 200 with the stored record; GET /api/recalls lists it."""
    srv = verdict_server
    body = json.dumps({
        "recall_kind": "fact", "person_id": "P3", "field": "birth_place",
        "value": "Farnwald", "comment": "named in the family sheet header",
    }).encode("utf-8")
    status, _, record = _raw_post(srv.port, "/api/recalls", body)
    assert status == 200
    assert record["fact_id"].startswith("missing/")
    assert record["verdict"] == "missing"
    assert record["recall_kind"] == "fact"
    assert record["person_id"] == "P3"
    assert record["field"] == "birth_place" and record["value"] == "Farnwald"
    assert record["fact_kind"] == "recall_fact"
    assert record["schema_version"] == review_verdicts.VERDICT_SCHEMA_VERSION

    _, _, recalls = _json(srv.base + "/api/recalls")
    assert record["fact_id"] in recalls


def test_recall_post_guard_battery(verdict_server):
    """The guards-first battery on POST /api/recalls, mirroring the
    verdict POST battery: each guard answers its own honest error status
    before any state is touched."""
    srv = verdict_server
    body = json.dumps({
        "recall_kind": "fact", "person_id": "P3", "field": "birth_year", "value": "1888",
    }).encode("utf-8")
    # foreign Host (DNS-rebinding guard)
    status, _, err = _raw_post(srv.port, "/api/recalls", body, headers={"Host": "evil.example.com"})
    assert status == 403 and "loopback" in err["error"]
    # cross-origin Origin
    status, _, err = _raw_post(srv.port, "/api/recalls", body, headers={"Origin": "http://evil.example.com"})
    assert status == 403 and "same-origin" in err["error"].lower()
    # cross-origin Referer
    status, _, err = _raw_post(srv.port, "/api/recalls", body, headers={"Referer": "http://evil.example.com/page"})
    assert status == 403 and "same-origin" in err["error"].lower()
    # wrong Content-Type
    status, _, err = _raw_post(srv.port, "/api/recalls", body, headers={"Content-Type": "text/plain"})
    assert status == 415 and "application/json" in err["error"]
    # missing Content-Length (explicit empty header, the same server branch)
    status, _, err = _raw_post(srv.port, "/api/recalls", body, headers={"Content-Length": ""})
    assert status == 400 and "Content-Length is required" in err["error"]
    # invalid Content-Length
    status, _, err = _raw_post(srv.port, "/api/recalls", body, headers={"Content-Length": "abc"})
    assert status == 400 and "not a valid integer" in err["error"]
    # over-cap body
    status, _, err = _raw_post(srv.port, "/api/recalls", b"x" * (65536 + 1))
    assert status == 413
    # malformed JSON
    status, _, err = _raw_post(srv.port, "/api/recalls", b"{not json")
    assert status == 400 and "JSON" in err["error"]
    # JSON but not an object
    status, _, err = _raw_post(srv.port, "/api/recalls", b"[1, 2]")
    assert status == 400 and "JSON object" in err["error"]


@pytest.mark.parametrize("payload,needle", [
    ({"recall_kind": "missing"}, "recall_kind must be one of"),
    ({"recall_kind": "person", "given": "", "surname": ""}, "at least one non-empty name part"),
    ({"recall_kind": "person", "given": "Konrad", "surname": "Vogt", "relation": "parent"},
     "both-or-neither"),
    ({"recall_kind": "person", "given": "Konrad", "surname": "Vogt", "anchor_person_id": "P1"},
     "both-or-neither"),
    ({"recall_kind": "person", "given": "Konrad", "surname": "Vogt", "relation": "cousin",
      "anchor_person_id": "P1"}, "Invalid relation"),
    ({"recall_kind": "person", "given": "Konrad", "surname": "Vogt", "relation": "parent",
      "anchor_person_id": "P999"}, "unknown anchor_person_id"),
    ({"recall_kind": "fact", "person_id": "P999", "field": "birth_year", "value": "1888"},
     "unknown person_id"),
    ({"recall_kind": "fact", "person_id": "P3", "field": "occupation", "value": "farmer"},
     "Invalid recall field"),
    ({"recall_kind": "fact", "person_id": "P3", "field": "birth_year", "value": ""},
     "value must be a non-empty string"),
    ({"recall_kind": "fact", "person_id": "", "field": "birth_year", "value": "1888"},
     "person_id is required"),
])
def test_recall_post_schema_violations_answer_400(verdict_server, payload, needle):
    """Every per-guard schema violation answers 400 with an honest message
    naming its own guard."""
    status, _, err = _raw_post(verdict_server.port, "/api/recalls", json.dumps(payload).encode("utf-8"))
    assert status == 400, f"{payload!r} did not answer 400"
    assert needle in err["error"], f"guard message lacks {needle!r}: {err['error']}"


def test_recall_post_rejection_appends_nothing(verdict_server):
    """A rejected recall POST leaves the sidecar byte-identical: the
    guards answer before any state is touched."""
    srv = verdict_server
    store_path = review_verdicts.store_path_for_index(srv.index_path)
    before = store_path.read_bytes() if store_path.exists() else b""
    bad = json.dumps({
        "recall_kind": "person", "given": "", "surname": "",
        "relation": "parent", "anchor_person_id": "P1",
    }).encode("utf-8")
    status, _, err = _raw_post(srv.port, "/api/recalls", bad)
    assert status == 400
    after = store_path.read_bytes() if store_path.exists() else b""
    assert after == before, "a rejected recall POST must not touch the sidecar"


def test_recall_delete_clears_unknown_id_400(verdict_server):
    """DELETE /api/recalls/<encoded id> tombstones via the store's clear
    path (person_id/fact_kind from the existing record, the
    _handle_delete_verdict pattern); the raw lines stay on disk
    (append-only); unknown and already-cleared ids answer 400; a foreign
    Host answers 403 before the id check."""
    from urllib.parse import quote as urlquote
    srv = verdict_server
    body = json.dumps({
        "recall_kind": "person", "given": "Amalie", "surname": "Kessler",
        "relation": "spouse", "anchor_person_id": "P2", "comment": "",
    }).encode("utf-8")
    status, _, record = _raw_post(srv.port, "/api/recalls", body)
    assert status == 200
    recall_id = record["fact_id"]

    # A foreign Host is refused before the id is even looked at.
    status, _, err = _raw_delete(srv.port, "/api/recalls/" + urlquote(recall_id, safe=""),
                                 headers={"Host": "evil.example.com"})
    assert status == 403 and "loopback" in err["error"]

    status, _, payload = _raw_delete(srv.port, "/api/recalls/" + urlquote(recall_id, safe=""))
    assert status == 200
    assert payload == {"fact_id": recall_id, "verdict": None}

    _, _, recalls = _json(srv.base + "/api/recalls")
    assert recall_id not in recalls

    # Unknown id -> 400; already-cleared id -> 400 (no longer live).
    status, _, err = _raw_delete(srv.port, "/api/recalls/" + urlquote("missing/deadbeef1234", safe=""))
    assert status == 400 and "unknown recall id" in err["error"]
    status, _, err = _raw_delete(srv.port, "/api/recalls/" + urlquote(recall_id, safe=""))
    assert status == 400

    # Append-only: both the recall line and the tombstone stay on disk,
    # and the tombstone carries the existing record's person_id/fact_kind.
    store_path = review_verdicts.store_path_for_index(srv.index_path)
    lines = [json.loads(line) for line in store_path.read_text(encoding="utf-8").splitlines()]
    mine = [line for line in lines if line["fact_id"] == recall_id]
    assert [line["verdict"] for line in mine] == ["missing", "cleared"]
    assert mine[1]["person_id"] == "P2" and mine[1]["fact_kind"] == "recall_person"


def test_recall_delete_with_unencoded_slash_id_is_405(verdict_server):
    """Recall ids carry a slash, so the request path must carry the id
    percent-encoded (the handler splits path segments before unquoting).
    The unencoded shape is five path segments, not a served route: 405,
    never a write and never a guessed id."""
    status, _, payload = _raw_delete(
        verdict_server.port, "/api/recalls/missing/abcdef123456"
    )
    assert status == 405 and payload["status"] == 405


def test_recall_records_do_not_leak_into_get_verdicts(verdict_server):
    """The resolved() exclusion, pinned at route level: a filed recall is
    live in GET /api/recalls and absent from GET /api/verdicts."""
    srv = verdict_server
    body = json.dumps({
        "recall_kind": "fact", "person_id": "P2", "field": "birth_year",
        "value": "1903", "comment": "",
    }).encode("utf-8")
    status, _, record = _raw_post(srv.port, "/api/recalls", body)
    assert status == 200
    _, _, verdicts = _json(srv.base + "/api/verdicts")
    assert record["fact_id"] not in verdicts
    _, _, recalls = _json(srv.base + "/api/recalls")
    assert record["fact_id"] in recalls


def test_verdict_post_still_refuses_missing_verdict(verdict_server):
    """ALLOWED_VERDICTS is unchanged: the generic verdict POST route can
    never fabricate a recall record -- verdict="missing" answers 400."""
    body = json.dumps({
        "fact_id": "P1/birth_year", "verdict": "missing",
        "comment": "", "person_id": "P1", "fact_kind": "vital",
    }).encode("utf-8")
    status, _, err = _raw_post(verdict_server.port, "/api/verdicts", body)
    assert status == 400 and "Invalid verdict" in err["error"]


def test_recall_routes_verb_discipline(verdict_server):
    """PUT/PATCH/OPTIONS/HEAD on the recall routes answer 405 with the
    honest JSON body (the do_* alias pattern); HEAD answers 405 with an
    empty body like every other route."""
    srv = verdict_server
    for method in ("PUT", "PATCH", "OPTIONS", "HEAD"):
        body = b"{}" if method in ("PUT", "PATCH") else None
        status, _, payload = _raw_request(srv.port, method, "/api/recalls", body=body)
        assert status == 405, f"{method} on /api/recalls did not answer 405"
        if method == "HEAD":
            assert payload == b""
        else:
            assert payload["status"] == 405 and "not allowed" in payload["error"]
    # The id route, too.
    status, _, payload = _raw_request(
        srv.port, "PUT", "/api/recalls/missing%2Fabcdef123456", body=b"{}"
    )
    assert status == 405 and payload["status"] == 405


def test_recall_vocabulary_mirrors_the_store():
    """The explorer restates the store's recall vocabularies for its route
    guards (the store restates review_export._VITAL_FIELDS the same way);
    this pin keeps the chain from drifting."""
    assert review_explorer._RECALL_KINDS == frozenset({"person", "fact"})
    assert review_explorer._RECALL_RELATIONS == review_verdicts.RECALL_RELATIONS
    assert list(review_explorer._RECALL_FACT_FIELDS) == list(review_verdicts.RECALL_FACT_FIELDS)


# -- the shell's recall section --------------------------------------------


def test_shell_renders_the_recall_section():
    """The person page gains the recall section: a report-a-missing-person
    form (given, surname, relation select with the unanchored option,
    comment), a report-a-missing-fact form (field select, value, comment),
    and the filed-reports list -- appended in renderPerson."""
    shell = review_explorer._SHELL_HTML
    assert "report a missing person" in shell
    assert "report a missing fact" in shell
    assert "not related to this person" in shell  # the unanchored option
    assert '["sibling", "spouse", "parent", "child"]' in shell
    assert "function recallSection(" in shell
    assert "view.appendChild(recallSection(person.id));" in shell
    assert "no recall reports for this person" in shell


def test_shell_recall_forms_target_the_recall_routes():
    """The recall forms POST /api/recalls with a JSON content type, the
    clear buttons DELETE the percent-encoded id, and the boot block loads
    the recall map beside /api/verdicts."""
    shell = review_explorer._SHELL_HTML
    assert 'fetch("/api/recalls", {' in shell
    assert '"/api/recalls/" + encodeURIComponent(' in shell
    assert 'getJSON("/api/recalls")' in shell


def test_shell_recall_fact_fields_mirror_the_store():
    """The shell's fact-kind field select is built from a literal
    RECALL_FIELDS array that must equal the store's vital vocabulary."""
    shell = review_explorer._SHELL_HTML
    match = re.search(r"var RECALL_FIELDS = \[(.*?)\];", shell, re.DOTALL)
    assert match, "the shell must build the field select from a literal RECALL_FIELDS"
    fields = [item.strip().strip('"') for item in match.group(1).split(",")]
    assert fields == list(review_verdicts.RECALL_FACT_FIELDS)


# -- per-person graphs (S02 T01) -------------------------------------------


def test_graphs_dir_absent_names_dynamic_svgs_for_family_people(tmp_path):
    """An export with no graphs_dir key (the default now) still produces a
    graph payload for every person: family-edged people name the on-demand
    ``P<n>.svg``, everyone else honestly reports no-family-edges."""
    index_path = tmp_path / "gruneWoltdamm_review.json"
    docs_dir = tmp_path / "gruneWoltdamm_review_documents"
    export_review(
        _build_graph(),
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {URL_UNFETCHED: SNIPPET_TEXT},
        index_path, docs_dir,
        subject_given="Wilhelm", subject_surname="Gruneberg",
        review_graphs_dir=None,
        linked_ids=None,
    )
    # Confirm the index has no graphs_dir key (no export-time store).
    index = json.loads(index_path.read_text(encoding="utf-8"))
    assert "graphs_dir" not in index

    session = ReviewSession.load(index_path)
    assert session.graphs_dir is None
    endpoint_ids = {
        endpoint
        for rel in index["relationships"]
        for endpoint in (rel["person_a"], rel["person_b"])
    }
    assert endpoint_ids, "fixture must contain family edges"

    for person in session.people:
        payload = session.person_payload(person["id"])
        if person["id"] in endpoint_ids:
            assert payload["graph"] == {
                "file": f"{person['id']}.svg",
                "reason": None,
            }, f"person {person['id']} should name its on-demand SVG"
        else:
            assert payload["graph"] == {
                "file": None,
                "reason": "no-family-edges",
            }, f"person {person['id']} has no family edges"


def test_graphs_dir_present_resolves_to_sibling_and_entries_pass_through(tmp_path):
    """Export with review_graphs_dir: graphs_dir resolves to the index's sibling,
    and S01 graph entries (file/reason) pass through unchanged."""
    from odessa_tool.review_export import export_review as _export_review
    index_path = tmp_path / "gruneWoltdamm_review.json"
    docs_dir = tmp_path / "gruneWoltdamm_review_documents"
    graphs_dir = tmp_path / "gruneWoltdamm_review_graphs"
    _export_review(
        _build_graph(),
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {URL_UNFETCHED: SNIPPET_TEXT},
        index_path, docs_dir,
        subject_given="Wilhelm", subject_surname="Gruneberg",
        review_graphs_dir=graphs_dir,
        linked_ids=None,
    )
    # Confirm the index has graphs_dir.
    index = json.loads(index_path.read_text(encoding="utf-8"))
    assert "graphs_dir" in index

    session = ReviewSession.load(index_path)
    assert session.graphs_dir == graphs_dir

    # Every person gets a graph entry; S01 entries (with file or reason) pass through.
    for person_entry in index["people"]:
        pid = person_entry["id"]
        payload = session.person_payload(pid)
        g = payload["graph"]
        assert isinstance(g, dict) and "file" in g and "reason" in g, (
            f"person {pid} graph must be a dict with file/reason"
        )
        # If S01 wrote a static file entry, the payload matches it exactly.
        if isinstance(person_entry.get("graph"), dict):
            assert g["file"] == person_entry["graph"]["file"]
            assert g["reason"] == person_entry["graph"]["reason"]


def test_person_entry_without_graph_key_falls_back_to_dynamic(tmp_path):
    """A person entry with no graph key under a graphs-bearing index still
    gets an on-demand SVG when the person has family edges; the static
    store simply has nothing to pass through for them."""
    index_path = tmp_path / "gruneWoltdamm_review.json"
    docs_dir = tmp_path / "gruneWoltdamm_review_documents"
    graphs_dir = tmp_path / "gruneWoltdamm_review_graphs"
    export_review(
        _build_graph(),
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {URL_UNFETCHED: SNIPPET_TEXT},
        index_path, docs_dir,
        subject_given="Wilhelm", subject_surname="Gruneberg",
        review_graphs_dir=graphs_dir,
        linked_ids=None,
    )
    # Strip the graph key from P1 in the index to simulate a missing entry.
    index = json.loads(index_path.read_text(encoding="utf-8"))
    for pe in index["people"]:
        if pe["id"] == "P1":
            pe.pop("graph", None)
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")

    session = ReviewSession.load(index_path)
    payload = session.person_payload("P1")
    assert payload["graph"] == {"file": "P1.svg", "reason": None}


@pytest.mark.parametrize("bad_name", ["", ".", "..", "a/b", "/abs", 123])
def test_malformed_graphs_dir_raises_valueerror_naming_index(tmp_path, bad_name):
    """A malformed graphs_dir value in the index raises ValueError naming the
    index path."""
    index_path = tmp_path / "gruneWoltdamm_review.json"
    docs_dir = tmp_path / "gruneWoltdamm_review_documents"
    export_review(
        _build_graph(),
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {URL_UNFETCHED: SNIPPET_TEXT},
        index_path, docs_dir,
        subject_given="Wilhelm", subject_surname="Gruneberg",
        review_graphs_dir=None,
        linked_ids=None,
    )
    index = json.loads(index_path.read_text(encoding="utf-8"))
    index["graphs_dir"] = bad_name
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(ValueError, match=str(index_path.name)):
        ReviewSession.load(index_path)


def test_graph_name_re_pattern_matches_review_export_constant():
    """Drift pin (dual-extension, M008 T04): the explorer's serve-side
    _GRAPH_NAME_RE must accept every filename the exporter writes
    (review_export.PERSON_GRAPH_FILENAME_RE, pinned to its exact pattern --
    the pre-M008-era equality pin) plus the pre-M008 P<n>.png stores the
    same route keeps serving, and nothing beyond the two shapes."""
    from odessa_tool.review_export import PERSON_GRAPH_FILENAME_RE
    explorer_re = review_explorer._GRAPH_NAME_RE
    # The write side is pinned to its current exact shape: any change there
    # must fail this pin and force the serve side to follow.
    assert PERSON_GRAPH_FILENAME_RE.pattern == r"^P\d+\.svg$"
    # Every name the exporter can write stays servable...
    for name in ("P1.svg", "P42.svg", "P999999.svg"):
        assert PERSON_GRAPH_FILENAME_RE.fullmatch(name), name
        assert explorer_re.fullmatch(name), (
            f"the explorer's serve-side regex ({explorer_re.pattern}) rejects {name}, "
            "which review_export.PERSON_GRAPH_FILENAME_RE accepts -- the two "
            "patterns have drifted"
        )
    # ...the pre-M008 PNG stores keep serving...
    for name in ("P1.png", "P42.png"):
        assert explorer_re.fullmatch(name), (
            f"the explorer's serve-side regex ({explorer_re.pattern}) rejects {name} "
            "-- pre-M008 P<n>.png stores must keep serving through the same route"
        )
    # ...and nothing beyond the two shapes gets through.
    for junk in (
        "P1.PNG", "P1.SVG", "P1.svgx", "P1.gif", "P1", "P1.svg.png",
        "P1.png.svg", "p1.svg", "Q1.svg", "P.svg", "P1..svg", "P1.png\n",
    ):
        assert not explorer_re.fullmatch(junk), f"{junk!r} must not be servable"


# -- graph route (S02 T02): GET /api/graphs/<name> -------------------------


@pytest.fixture(scope="module")
def graphs_export(tmp_path_factory) -> tuple[Path, Path, Path]:
    """A real export with a graphs store, built by the real exporter."""
    from odessa_tool.review_export import export_review as _export_review
    root = tmp_path_factory.mktemp("graphs_export")
    index_path = root / "gruneWoltdamm_review.json"
    docs_dir = root / "gruneWoltdamm_review_documents"
    graphs_dir = root / "gruneWoltdamm_review_graphs"
    _export_review(
        _build_graph(),
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {URL_UNFETCHED: SNIPPET_TEXT},
        index_path, docs_dir,
        subject_given="Wilhelm", subject_surname="Gruneberg",
        review_graphs_dir=graphs_dir,
        linked_ids=None,
    )
    return index_path, docs_dir, graphs_dir


@pytest.fixture(scope="module")
def graphs_server(graphs_export):
    """Explorer serving a graphs-bearing export, module-scoped."""
    index_path, _, graphs_dir = graphs_export
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(target=httpd.serve_forever, name="graphs-explorer", daemon=True)
    worker.start()
    try:
        yield types.SimpleNamespace(
            base=f"http://127.0.0.1:{port}",
            port=port,
            index_path=index_path,
            graphs_dir=graphs_dir,
            export_root=index_path.parent,
            httpd=httpd,
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_SVG_PROLOG = b"<?xml"


def test_graph_route_200_bytes_and_content_type(graphs_server):
    """GET /api/graphs/P1.svg: 200, image/svg+xml, a real SVG document,
    byte-identical to the file on disk and across requests (the M008
    clickable-SVG store the exporter now writes)."""
    srv = graphs_server
    # P1 (Wilhelm) has family edges so its SVG was rendered.
    svg_path = srv.graphs_dir / "P1.svg"
    expected = svg_path.read_bytes()
    assert expected.startswith(_SVG_PROLOG) and b"<svg" in expected, (
        "fixture graph must be a real SVG document"
    )

    status, headers, body = _get(srv.base + "/api/graphs/P1.svg")
    assert status == 200
    assert headers["Content-Type"] == "image/svg+xml"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Cache-Control"] == "no-store"
    assert body == expected
    # A second GET serves the very same bytes (no re-render, no drift).
    _, _, again = _get(srv.base + "/api/graphs/P1.svg")
    assert again == expected


@pytest.mark.parametrize(
    "bad_name",
    ["x.png", "x.svg", "P1.PNG", "P1.SVG", "P1.png.json", "P1.svg.json",
     "P1.txt", "P1.svgx", ""],
)
def test_graph_route_404_bad_name(graphs_server, bad_name):
    """Names failing the regex answer 404 with an honest error body
    naming both extensions."""
    srv = graphs_server
    path = f"/api/graphs/{bad_name}" if bad_name else "/api/graphs/"
    status, _, payload = _json(srv.base + path)
    assert status == 404
    if bad_name:
        assert "graph filenames" in payload["error"] or "no such route" in payload["error"]


def test_graph_route_404_bad_name_message_names_both_extensions(graphs_server):
    """The honest shape message names both extensions (T04's contract)."""
    srv = graphs_server
    status, _, payload = _json(srv.base + "/api/graphs/P1.gif")
    assert status == 404
    assert "graph filenames are 'P' plus the person number plus '.svg' or '.png'" in (
        payload["error"]
    )


def test_graph_route_404_traversal_encoded(graphs_server):
    """Percent-encoded traversal via a raw connection 404s with the
    honest shape message (MEM146: http.server splits before unquoting)."""
    srv = graphs_server
    for path in ("/api/graphs/..%2F..%2Fsecret.png", "/api/graphs/..%2F..%2Fsecret.svg"):
        status, _, payload = _raw_get(srv.port, path)
        assert status == 404
        assert "graph filenames" in payload["error"]


def test_graph_route_404_traversal_nested(graphs_server):
    """A nested/absolute graph name that passes the regex but resolves
    outside the store 404s with the traversal message."""
    # Craft a name that matches the regex but escapes the dir on a system
    # with a lenient path join -- the traversal guard catches it at the
    # resolve() check.  We use a literal slash in the HTTP path so the
    # server sees the raw segments before unquote.
    srv = graphs_server
    status, _, payload = _raw_get(srv.port, "/api/graphs/../../gruneWoltdamm_review.json")
    # Either caught by the regex (bad name) or the traversal guard.
    assert status == 404


def test_graph_route_404_no_family_edges_reason(graphs_server):
    """A person with no-family-edges yields an honest 404 naming the
    reason -- for BOTH extensions: the person-id suffix parse strips the
    same four characters either way, so the index reason is found for a
    .png request against the .svg store and vice versa."""
    # P4 (Elisabeth Brauer) has no relationships in _build_graph() so the
    # exporter wrote {"file": null, "reason": "no-family-edges"} for her.
    srv = graphs_server
    for name in ("P4.png", "P4.svg"):
        status, _, payload = _json(srv.base + f"/api/graphs/{name}")
        assert status == 404, name
        assert payload["error"] == "no-family-edges", name


def test_graph_route_404_unknown_name_no_reason(graphs_server):
    """A well-formed name for an unknown person yields a generic 404,
    either extension."""
    srv = graphs_server
    for name in ("P999.png", "P999.svg"):
        status, _, payload = _json(srv.base + f"/api/graphs/{name}")
        assert status == 404
        assert f"no graph file named {name}" in payload["error"]


def test_graph_route_dynamic_svg_without_graphs_store(server):
    """GET /api/graphs/P1.svg on an export without graphs_dir renders the
    family on demand; the legacy .png name has no static file and 404s with
    the honest generic message."""
    status, headers, body = _get(server.base + "/api/graphs/P1.svg")
    assert status == 200
    assert headers["Content-Type"] == "image/svg+xml"
    assert body.startswith(b"<?xml") and b"<svg" in body

    status, _, payload = _json(server.base + "/api/graphs/P1.png")
    assert status == 404
    assert "no graph file named P1.png" in payload["error"]


def test_graph_route_render_failure_is_an_honest_500(server, monkeypatch):
    """A renderer that raises yields an honest 500 naming the person and
    the cause -- never a traceback, never a stale or partial body -- and a
    later request retries instead of caching the failure."""
    import odessa_tool.review_graph_render as render_module

    calls: list[str] = []

    def boom(index, person_id):
        calls.append(person_id)
        raise RuntimeError("matplotlib exploded")

    monkeypatch.setattr(render_module, "render_person_svg_bytes", boom)
    # The module-scoped fixture may already have cached P1 from an earlier
    # test; a cache hit would bypass the failing renderer entirely.
    server.httpd.session._graph_bytes_cache.clear()

    status, headers, payload = _json(server.base + "/api/graphs/P1.svg")
    assert status == 500
    assert "cannot render the graph for P1" in payload["error"]
    assert "matplotlib exploded" in payload["error"]
    assert "Traceback" not in payload["error"]

    # The failure is not cached: the next request renders again (and the
    # same honest 500 comes back while the renderer is still broken).
    status, _, payload = _json(server.base + "/api/graphs/P1.svg")
    assert status == 500
    assert calls == ["P1", "P1"]


def test_dynamic_graph_cache_is_bounded_and_reused(export, monkeypatch):
    """The in-memory SVG cache is bounded (LRU-evicting past 128 entries)
    and a cached sheet is served without re-rendering -- the protection
    that keeps a long review session's memory and render cost bounded."""
    import odessa_tool.review_graph_render as render_module

    calls: list[str] = []

    def fake_render(index, person_id):
        calls.append(person_id)
        return b"<svg>" + person_id.encode("utf-8")

    monkeypatch.setattr(render_module, "render_person_svg_bytes", fake_render)
    session = ReviewSession.load(export[0])

    for i in range(130):
        session._dynamic_graph_bytes(f"X{i}")

    assert len(session._graph_bytes_cache) == 128
    assert "X0" not in session._graph_bytes_cache
    assert "X1" not in session._graph_bytes_cache
    assert "X129" in session._graph_bytes_cache

    rendered = len(calls)
    assert session._dynamic_graph_bytes("X129") == b"<svg>X129"
    assert len(calls) == rendered, "a cached sheet must not render again"


def test_graph_route_403_foreign_host(graphs_server):
    """A foreign Host header is refused before the graphs route runs (403),
    either extension."""
    srv = graphs_server
    for name in ("P1.png", "P1.svg"):
        status, _, payload = _raw_get(
            srv.port, f"/api/graphs/{name}", headers={"Host": "evil.example.com"}
        )
        assert status == 403 and "loopback" in payload["error"]


def test_graph_route_405_post_and_delete(graphs_server):
    """POST and DELETE on the graphs route fall through to the existing
    405 machinery unchanged (the graphs route is GET-only), either
    extension."""
    srv = graphs_server
    for name in ("P1.png", "P1.svg"):
        status, _, payload = _raw_request(srv.port, "POST", f"/api/graphs/{name}", body=b"{}")
        assert status == 405 and "not allowed" in payload["error"]
        status, _, payload = _raw_delete(srv.port, f"/api/graphs/{name}")
        assert status == 405 and "not allowed" in payload["error"]


def test_route_list_404_mentions_api_graphs(server):
    """The trailing 404 route-list message mentions /api/graphs/."""
    status, _, payload = _json(server.base + "/api/nonexistent-route-xyz")
    assert status == 404
    assert "/api/graphs/<name>" in payload["error"]


def test_export_dir_untouched_by_graph_requests(graphs_server):
    """Graph GET and traversal attempt leave the export directory unchanged
    (extends the read-only proof to the new graph route)."""
    srv = graphs_server
    before = _snapshot(srv.export_root)
    assert before, "the export must hold files to protect"

    _get(srv.base + "/api/graphs/P1.svg")   # 200: the store's own file
    _get(srv.base + "/api/graphs/P1.png")   # 404: extension the store never wrote
    _raw_get(srv.port, "/api/graphs/..%2F..%2Fsecret.png")
    _raw_get(srv.port, "/api/graphs/..%2F..%2Fsecret.svg")
    _json(srv.base + "/api/graphs/P4.png")   # no-family-edges 404
    _json(srv.base + "/api/graphs/P4.svg")   # no-family-edges 404
    _json(srv.base + "/api/graphs/P999.png")  # unknown 404
    _json(srv.base + "/api/graphs/P999.svg")  # unknown 404

    after = _snapshot(srv.export_root)
    assert before == after, "graph requests must not touch any export file"


# -- pre-M008 PNG stores (M008 T04): same route, old store ---------------


@pytest.fixture(scope="module")
def pre_m008_png_export(tmp_path_factory) -> tuple[Path, Path]:
    """A pre-M008 store shape: the real exporter's export with its graphs
    store rebuilt the way M007 wrote it -- P<n>.png files holding PNG
    bytes and index entries naming them.  The PNG bytes are synthetic
    (magic + payload, INV-05: no real render, no real data); the route
    serves bytes, and byte-identity is what must be proven."""
    root = tmp_path_factory.mktemp("pre_m008_png_export")
    index_path = root / "gruneWoltdamm_review.json"
    docs_dir = root / "gruneWoltdamm_review_documents"
    graphs_dir = root / "gruneWoltdamm_review_graphs"
    export_review(
        _build_graph(),
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {URL_UNFETCHED: SNIPPET_TEXT},
        index_path, docs_dir,
        subject_given="Wilhelm", subject_surname="Gruneberg",
        review_graphs_dir=graphs_dir,
        linked_ids=None,
    )
    # Rebuild the store in the pre-M008 shape: swap every rendered .svg for
    # a synthetic .png and re-point the index entries at it.
    index = json.loads(index_path.read_text(encoding="utf-8"))
    for entry in index["people"]:
        g = entry.get("graph")
        if (
            isinstance(g, dict)
            and isinstance(g.get("file"), str)
            and g["file"].endswith(".svg")
        ):
            svg_name = g["file"]
            png_name = svg_name[: -len(".svg")] + ".png"
            synthetic = _PNG_MAGIC + (
                f"synthetic pre-M008 PNG store bytes for {png_name}"
            ).encode("ascii")
            (graphs_dir / png_name).write_bytes(synthetic)
            (graphs_dir / svg_name).unlink()
            g["file"] = png_name
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    return index_path, graphs_dir


@pytest.fixture(scope="module")
def pre_m008_png_server(pre_m008_png_export):
    """Explorer serving the pre-M008 PNG-store export, module-scoped."""
    index_path, graphs_dir = pre_m008_png_export
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(
        target=httpd.serve_forever, name="pre-m008-png-explorer", daemon=True
    )
    worker.start()
    try:
        yield types.SimpleNamespace(
            base=f"http://127.0.0.1:{port}",
            port=port,
            index_path=index_path,
            graphs_dir=graphs_dir,
            export_root=index_path.parent,
            httpd=httpd,
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


def test_graph_route_serves_pre_m008_png_store(pre_m008_png_server):
    """A pre-M008 PNG store keeps serving byte-identically through the
    same route: 200, image/png, PNG magic, bytes identical to the file on
    disk and across two requests -- the store's age changes nothing."""
    srv = pre_m008_png_server
    expected = (srv.graphs_dir / "P1.png").read_bytes()
    assert expected.startswith(_PNG_MAGIC), "fixture store must hold PNG bytes"

    status, headers, body = _get(srv.base + "/api/graphs/P1.png")
    assert status == 200
    assert headers["Content-Type"] == "image/png"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Cache-Control"] == "no-store"
    assert body == expected
    _, _, again = _get(srv.base + "/api/graphs/P1.png")
    assert again == expected


def test_graph_route_pre_m008_png_store_and_dynamic_svg_fallback(pre_m008_png_server):
    """A pre-M008 PNG store keeps serving its PNG files byte-identically;
    an .svg request the old store never wrote falls back to the on-demand
    renderer (the person has family edges) rather than inventing a PNG."""
    srv = pre_m008_png_server
    status, _, payload = _json(srv.base + "/api/graphs/P4.png")
    assert status == 404
    assert payload["error"] == "no-family-edges"
    status, headers, body = _get(srv.base + "/api/graphs/P1.svg")
    assert status == 200
    assert headers["Content-Type"] == "image/svg+xml"
    assert body.startswith(b"<?xml") and b"<svg" in body


def test_graph_route_pre_m008_png_store_untouched(pre_m008_png_server):
    """Serving the old store leaves every export file byte-identical (the
    read-only proof extended to the pre-M008 store shape)."""
    srv = pre_m008_png_server
    before = _snapshot(srv.export_root)
    _get(srv.base + "/api/graphs/P1.png")
    _json(srv.base + "/api/graphs/P4.png")
    _get(srv.base + "/api/graphs/P1.svg")
    assert _snapshot(srv.export_root) == before


# -- renderPerson() graph section (S02 T03) ---------------------------------


def test_shell_contains_graph_api_path():
    """The shell references /api/graphs/ to build the img src."""
    assert '"/api/graphs/"' in review_explorer._SHELL_HTML


def test_shell_creates_img_element():
    """The shell uses createElement("img") to build the graph image."""
    assert 'createElement("img")' in review_explorer._SHELL_HTML


def test_shell_has_onerror_handler():
    """The shell's img tag carries an onerror fallback handler."""
    assert "img.onerror" in review_explorer._SHELL_HTML


def test_shell_has_family_graph_class_on_img():
    """The img element gets className = "family-graph"."""
    assert '"family-graph"' in review_explorer._SHELL_HTML


def test_shell_has_family_graph_css():
    """The CSS block styles .family-graph."""
    assert ".family-graph" in review_explorer._SHELL_HTML


def test_shell_has_reason_strings():
    """All four canonical reason strings appear in the shell."""
    shell = review_explorer._SHELL_HTML
    for reason in ("no-family-edges", "render-failed", "no-graphs-store", "not-in-index"):
        assert reason in shell, f"reason string missing from shell: {reason!r}"


def test_shell_graphsection_called_before_familysection_in_renderperson():
    """graphSection(person) is called before the first familySection call
    inside renderPerson, so the PNG appears above the family tables."""
    shell = review_explorer._SHELL_HTML
    graph_idx = shell.find("graphSection(person)")
    family_idx = shell.find("familySection(")
    assert graph_idx != -1, "graphSection(person) not found in shell"
    assert family_idx != -1, "familySection( not found in shell"
    assert graph_idx < family_idx, (
        "graphSection(person) must appear before the first familySection call "
        f"(graphSection at {graph_idx}, familySection at {family_idx})"
    )


def test_shell_has_no_external_references_after_t03():
    """T03 changes must not introduce external URL literals."""
    shell = review_explorer._SHELL_HTML
    for needle in ("http://", "https://", "<script src", "<link ", "@import", "srcset"):
        assert needle not in shell, f"external-reference marker in shell: {needle!r}"


def test_shell_never_builds_html_from_data_after_t03():
    """T03 changes must not introduce innerHTML/outerHTML."""
    shell = review_explorer._SHELL_HTML
    for needle in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert needle not in shell, f"markup-building marker in shell: {needle!r}"


# -- M008 T05: SVG inline, hover scope, person link target -----------------


def test_shell_svg_entries_inline_through_domparser():
    """M008 T05: a .svg graph entry is fetched as text through the served
    graphs route and INLINED via DOMParser -- an SVG referenced via <img>
    is a non-interactive image context, so the baked per-node <a> anchors
    are live only inside the page's own DOM."""
    shell = review_explorer._SHELL_HTML
    assert "function inlineFamilySvg" in shell
    inline_start = shell.index("function inlineFamilySvg")
    inline_end = shell.index("function graphSection")
    inline_fn = shell[inline_start:inline_end]
    assert '"/api/graphs/"' in inline_fn, "the inline path must fetch via the graphs route"
    assert "fetch(" in inline_fn
    assert "resp.text()" in inline_fn
    assert "new DOMParser()" in inline_fn
    assert 'parseFromString(svgText, "image/svg+xml")' in inline_fn
    assert 'querySelector("svg")' in inline_fn
    assert "box.appendChild(svg)" in inline_fn


def test_shell_png_entries_keep_the_img_path():
    """The branch: .svg entries inline; every other entry (the pre-M008
    P<n>.png stores -- and anything else the index could ever name) keeps
    the unchanged <img class="family-graph"> image path."""
    shell = review_explorer._SHELL_HTML
    gs = shell[shell.index("function graphSection"):shell.index("function familySection")]
    assert 'String(g.file).slice(-4) === ".svg"' in gs
    assert "inlineFamilySvg(box, g.file)" in gs
    assert 'createElement("img")' in gs
    assert "img.className = \"family-graph\"" in gs
    assert "img.onerror" in gs


def test_shell_both_graph_shapes_degrade_to_the_same_note():
    """A fetch/parse failure on the inline path degrades to the same honest
    did-not-load note the <img> onerror path shows -- one shared
    graphFailedNote, and a section already torn down by navigating to
    another person paints nothing (the in-flight fetch must not resurrect
    a detached box)."""
    shell = review_explorer._SHELL_HTML
    assert "function graphFailedNote" in shell
    assert "did not load" in shell
    inline_fn = shell[
        shell.index("function inlineFamilySvg"):shell.index("function graphSection")
    ]
    # the inline catch degrades through the shared note ...
    assert "graphFailedNote(fileName)" in inline_fn
    # ... and only when the box is still the mounted one
    assert "box.isConnected" in inline_fn
    gs = shell[shell.index("function graphSection"):shell.index("function familySection")]
    # ... and the img onerror path uses the same note
    assert "graphFailedNote(g.file)" in gs


def test_served_svg_hover_selectors_are_scoped_to_the_svg_root_class(graphs_server):
    """Hover scope (M008 T05), pinned over the real served bytes: once the
    shell inlines the SVG, its internal <style> becomes document-global
    CSS -- every hover rule the served document carries must be scoped
    under the SVG's own root class, so nothing else on the page can light
    up.  The shell's inline path keeps that class (it only appends the
    sizing class), which is what makes the scoping survive inlining."""
    from odessa_tool.graph_export import _PERSON_SVG_ROOT_CLASS
    srv = graphs_server
    status, _, body = _get(srv.base + "/api/graphs/P1.svg")
    assert status == 200
    text = body.decode("utf-8")
    # the root svg carries the hover-scoping class ...
    assert re.search(rf'<svg [^>]*class="{_PERSON_SVG_ROOT_CLASS}"', text)
    # ... our hover style is the root element's first child ...
    root_end = text.index(">", text.index("<svg "))
    style_open = text.index("<style", root_end)
    style = text[style_open : text.index("</style>", style_open)]
    rules = [
        line.strip()
        for line in style.splitlines()
        if line.strip() and not line.strip().startswith("<")
    ]
    assert rules, "the served SVG must carry hover rules"
    for rule in rules:
        assert rule.startswith(f".{_PERSON_SVG_ROOT_CLASS} "), (
            f"a hover rule is not scoped under .{_PERSON_SVG_ROOT_CLASS}: {rule!r}"
        )
    # ... and the shell keeps the root's own class intact when inlining.
    shell = review_explorer._SHELL_HTML
    inline_fn = shell[
        shell.index("function inlineFamilySvg"):shell.index("function graphSection")
    ]
    assert 'svg.getAttribute("class")' in inline_fn
    assert '" family-graph"' in inline_fn
    assert f'"{_PERSON_SVG_ROOT_CLASS}"' not in inline_fn, (
        "the shell must not restate or overwrite the SVG's own root class"
    )


def test_shell_person_url_param_matches_graph_export_template():
    """Drift pin (M008 T05, the _GRAPH_NAME_RE precedent): the shell boot
    must read the exact person query param graph_export bakes into every
    SVG node href.  The explorer source pin forbids importing graph_export
    in the explorer module, so the shell restates the param name and this
    pin holds the restatement to the exporter's PERSON_PAGE_URL_TEMPLATE
    -- a change on either side fails here and forces a sync."""
    from odessa_tool.graph_export import PERSON_PAGE_URL_TEMPLATE
    # The exporter's template is pinned to its exact shape first: any
    # change there must fail this pin and force the shell to follow.
    assert PERSON_PAGE_URL_TEMPLATE == "/?person={person_id}"
    param = PERSON_PAGE_URL_TEMPLATE.split("?", 1)[1].split("=", 1)[0]
    shell = review_explorer._SHELL_HTML
    assert f'var PERSON_URL_PARAM = "{param}"' in shell
    assert "new URLSearchParams(window.location.search)" in shell
    assert ".get(PERSON_URL_PARAM)" in shell
    # The boot stashes the parsed snapshot and applies it once the people
    # list resolves, so a routed person opens through the same showPerson
    # path as back/forward navigation.
    boot = shell.index("(function bootTabRoute()")
    boot_zone = shell[boot:boot + 900]
    assert "parseState()" in boot_zone
    assert "bootState = state" in boot_zone
    assert "applyState(bootState)" in shell
    assert "if (state.person) { showPerson(state.person); }" in shell


def test_root_route_serves_the_shell_for_the_person_link_target(server):
    """GET /?person=P1 -- the href every SVG node carries -- serves the
    same shell bytes as GET /: the link target is a native page load of
    the shell itself, so the boot's applyState opens the person once the
    people list resolves (and the anchor works in a new tab for the same
    reason -- no JS runs before the page loads)."""
    status, headers, body = _get(server.base + "/?person=P1")
    assert status == 200
    assert headers["Content-Type"] == "text/html; charset=utf-8"
    _, _, plain = _get(server.base + "/")
    assert body == plain == review_explorer._SHELL_HTML.encode("utf-8")


# ----------------------------------------------------------------------
# Verdict summary payload (M019 S01)
# ----------------------------------------------------------------------

def _build_summary_index() -> dict:
    """A hand-built index whose fact_map spreads the three reviewable
    kinds plus one warning item: two person facts, one relationship edge,
    one marriage fact, and one INV-03 warning (synthetic names only)."""
    return {
        "schema_version": 1,
        "subject": {"given": "Ann", "surname": "Bee"},
        "people": [
            {"id": "P1", "primary_given": "Ann", "primary_surname": "Bee",
             "given_names": [], "surnames": [],
             "facts": [{"fact_id": "P1/birth_year", "field": "birth_year"}],
             "warnings": [{"fact_id": "P1/warn1", "message": "odd gap"}]},
            {"id": "P2", "primary_given": "Bob", "primary_surname": "Cee",
             "given_names": [], "surnames": [],
             "facts": [{"fact_id": "P2/birth_year", "field": "birth_year"}]},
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


def _summary_session(tmp_path, index=None):
    index = index if index is not None else _build_summary_index()
    index_path = tmp_path / "summary_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    session = ReviewSession(index, index_path, tmp_path)
    session.verdicts = review_verdicts.VerdictStore.for_index(index_path)
    return session


def test_verdict_summary_counts_match_sidecar_exactly(tmp_path):
    """The payload rollup: per-kind correct/incorrect/recall/still-open/
    cleared totals equal a hand-built sidecar exactly, warning verdicts
    land in their own bucket, and recalls (open + cleared) split under
    person."""
    session = _summary_session(tmp_path)
    store = session.verdicts

    # Polarity verdicts across all three kinds + one warning.
    store.record(fact_id="P1/birth_year", verdict="correct", comment="",
                 person_id="P1", fact_kind="person")
    store.record(fact_id="P2/birth_year", verdict="incorrect", comment="",
                 person_id="P2", fact_kind="person")
    store.record(fact_id="P1/warn1", verdict="correct", comment="",
                 person_id="P1", fact_kind="warning")
    store.record(fact_id="rel/P1-P2", verdict="correct", comment="",
                 person_id="P1", fact_kind="relationship")
    store.record(fact_id="mar/P1-P2/year", verdict="incorrect", comment="",
                 person_id="P1", fact_kind="marriage")

    # Two open recalls (person + fact) and one cleared recall.
    store.record_recall_person(given="eva", surname="")
    store.record_recall_fact(person_id="P1", field="death_year", value="1950")
    cleared_rec = store.record_recall_person(given="anna", surname="")
    store.clear(fact_id=cleared_rec["fact_id"],
                person_id=cleared_rec["person_id"],
                fact_kind=cleared_rec["fact_kind"])

    payload = session.verdict_summary_payload()

    assert payload["kinds"]["person"] == {
        "correct": 1, "incorrect": 1, "unsure": 0, "recall": 2, "still_open": 0, "cleared": 1,
    }
    assert payload["kinds"]["relationship"] == {
        "correct": 1, "incorrect": 0, "unsure": 0, "recall": 0, "still_open": 0, "cleared": 0,
    }
    assert payload["kinds"]["marriage"] == {
        "correct": 0, "incorrect": 1, "unsure": 0, "recall": 0, "still_open": 0, "cleared": 0,
    }
    assert payload["warning"] == {"correct": 1, "incorrect": 0, "still_open": 0}


def test_verdict_summary_judged_list_has_polarity_and_person_links(tmp_path):
    """The payload's ``judged`` list is the read-only record behind the
    correct/incorrect counts: one entry per live polarity verdict across
    the three kinds and the warning bucket, each carrying its polarity and
    person identity (plus the second person for relationship/marriage
    facts), so the summary can list the actual adjudicated facts instead
    of deep-linking into the Facts tab's recall-only ``judged`` state."""
    session = _summary_session(tmp_path)
    store = session.verdicts

    store.record(fact_id="P1/birth_year", verdict="correct", comment="",
                 person_id="P1", fact_kind="person")
    store.record(fact_id="P2/birth_year", verdict="incorrect", comment="",
                 person_id="P2", fact_kind="person")
    store.record(fact_id="P1/warn1", verdict="correct", comment="",
                 person_id="P1", fact_kind="warning")
    store.record(fact_id="rel/P1-P2", verdict="correct", comment="",
                 person_id="P1", fact_kind="relationship")
    store.record(fact_id="mar/P1-P2/year", verdict="incorrect", comment="",
                 person_id="P1", fact_kind="marriage")
    # A live recall is not a polarity verdict and must not appear.
    recall = store.record_recall_person(given="eva", surname="")

    payload = session.verdict_summary_payload()
    judged = payload["judged"]

    assert len(judged) == 5
    expected_total = (
        sum(row["correct"] + row["incorrect"] for row in payload["kinds"].values())
        + payload["warning"]["correct"]
        + payload["warning"]["incorrect"]
    )
    assert len(judged) == expected_total == 5

    by_fact = {row["fact_id"]: row for row in judged}
    assert set(by_fact) == {
        "P1/birth_year", "P2/birth_year", "P1/warn1",
        "rel/P1-P2", "mar/P1-P2/year",
    }
    assert recall["fact_id"] not in by_fact
    for row in judged:
        assert {
            "kind", "verdict", "fact_id", "person_id", "person_name",
            "field", "value",
        } <= set(row)
        assert row["verdict"] in ("correct", "incorrect")
        assert row["person_name"], row

    person_correct = by_fact["P1/birth_year"]
    assert person_correct["kind"] == "person"
    assert person_correct["verdict"] == "correct"
    assert person_correct["person_id"] == "P1"
    assert person_correct["person_name"] == "Ann Bee"
    assert person_correct["field"] == "birth_year"
    assert by_fact["P2/birth_year"]["verdict"] == "incorrect"
    assert by_fact["P1/warn1"]["kind"] == "warning"

    rel = by_fact["rel/P1-P2"]
    assert rel["kind"] == "relationship"
    assert rel["person_id"] == "P1"
    assert rel["person_name"] == "Ann Bee"
    assert rel["person_b_id"] == "P2"
    assert rel["person_b_name"] == "Bob Cee"
    assert rel["field"] is None and rel["value"] is None

    marriage = by_fact["mar/P1-P2/year"]
    assert marriage["kind"] == "marriage"
    assert marriage["verdict"] == "incorrect"
    assert marriage["person_b_id"] == "P2"
    assert marriage["person_b_name"] == "Bob Cee"
    assert marriage["field"] == "marriage_year"
    assert marriage["value"] == "1920"

    # A retracted (cleared) verdict drops out of the judged list: only
    # live polarity verdicts are listed, never a tombstone.
    store.clear(fact_id="P1/warn1", person_id="P1", fact_kind="warning")
    after_clear = session.verdict_summary_payload()["judged"]
    assert "P1/warn1" not in {row["fact_id"] for row in after_clear}
    assert len(after_clear) == 4


def test_verdict_summary_warning_bucket_never_folds_into_incorrect(tmp_path):
    """A warning-kind fact adjudicated incorrect lands in the warning
    bucket only -- it is never folded into any kind's incorrect total
    (MEM126)."""
    session = _summary_session(tmp_path)
    store = session.verdicts

    store.record(fact_id="P1/warn1", verdict="incorrect", comment="",
                 person_id="P1", fact_kind="warning")
    # A real person-fact incorrect too, so we can prove the buckets stay
    # separate rather than both being zero.
    store.record(fact_id="P2/birth_year", verdict="incorrect", comment="",
                 person_id="P2", fact_kind="person")

    payload = session.verdict_summary_payload()

    assert payload["warning"] == {"correct": 0, "incorrect": 1, "still_open": 0}
    assert payload["kinds"]["person"]["incorrect"] == 1
    assert payload["kinds"]["relationship"]["incorrect"] == 0
    assert payload["kinds"]["marriage"]["incorrect"] == 0


def test_verdict_summary_cleared_recall_open_vs_cleared_split(tmp_path):
    """A cleared recall counts under cleared and is excluded from open;
    a cleared verdict returns its fact to still-open (un-adjudicated)."""
    session = _summary_session(tmp_path)
    store = session.verdicts

    # Adjudicate then retract P1/birth_year: it returns to still-open.
    store.record(fact_id="P1/birth_year", verdict="correct", comment="",
                 person_id="P1", fact_kind="person")
    store.clear(fact_id="P1/birth_year", person_id="P1", fact_kind="person")

    # One cleared recall: not open, counted under cleared.
    rec = store.record_recall_fact(person_id="P2", field="sex", value="M")
    store.clear(fact_id=rec["fact_id"], person_id=rec["person_id"],
                fact_kind=rec["fact_kind"])

    payload = session.verdict_summary_payload()

    assert payload["kinds"]["person"]["correct"] == 0
    assert payload["kinds"]["person"]["incorrect"] == 0
    assert payload["kinds"]["person"]["recall"] == 0
    assert payload["kinds"]["person"]["cleared"] == 1
    # P1/birth_year (cleared verdict) plus P2/birth_year (never judged)
    # are both un-adjudicated; the warning is un-adjudicated too.
    assert payload["kinds"]["person"]["still_open"] == 2
    assert payload["warning"]["still_open"] == 1


def test_verdict_summary_route_read_only_and_sidecar_unchanged(server, tmp_path):
    """GET /api/verdict-summary serves the rollup and is read-only: a
    POST/DELETE to the same path is not a write route, and the sidecar
    and export dir are byte-unchanged by summary requests."""
    status, _, payload = _json(server.base + "/api/verdict-summary")
    assert status == 200
    assert set(payload) == {"scope", "kinds", "warning", "judged", "totals"}
    assert set(payload["kinds"]) == {"person", "relationship", "marriage"}

    # Read-only: no write verb is served on this path (the explorer has no
    # POST/DELETE handler for it, so they answer 404/405, never a write).
    sidecar_path = review_verdicts.store_path_for_index(server.index_path)
    before = sidecar_path.read_bytes() if sidecar_path.exists() else b""
    for method, body in (("POST", b"{}"), ("DELETE", b"")):
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
        try:
            conn.request(method, "/api/verdict-summary", body=body)
            resp = conn.getresponse()
            resp.read()
            assert resp.status in (404, 405, 501), (
                f"{method} /api/verdict-summary answered {resp.status}, "
                "not a read-only 404/405"
            )
        finally:
            conn.close()
    after = sidecar_path.read_bytes() if sidecar_path.exists() else b""
    assert before == after, "a summary request must not change the sidecar"


def test_verdict_summary_empty_sidecar_answers_zeros(tmp_path):
    """A fresh export with no verdict sidecar answers all-zero totals and
    counts every index fact still-open (un-adjudicated); no error."""
    index = _build_summary_index()
    index_path = tmp_path / "fresh_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    session = ReviewSession(index, index_path, tmp_path)
    assert session.verdicts is None

    payload = session.verdict_summary_payload()

    assert payload["kinds"]["person"] == {
        "correct": 0, "incorrect": 0, "unsure": 0, "recall": 0, "still_open": 2, "cleared": 0,
    }
    assert payload["kinds"]["relationship"] == {
        "correct": 0, "incorrect": 0, "unsure": 0, "recall": 0, "still_open": 1, "cleared": 0,
    }
    assert payload["kinds"]["marriage"] == {
        "correct": 0, "incorrect": 0, "unsure": 0, "recall": 0, "still_open": 1, "cleared": 0,
    }
    assert payload["warning"] == {"correct": 0, "incorrect": 0, "still_open": 1}


def test_verdict_summary_unknown_fact_kind_never_misattributed(tmp_path):
    """A resolved verdict whose fact_id the current export no longer lists
    (a stale verdict) and whose fact_kind is unknown is never miscounted
    into any of the three kinds."""
    session = _summary_session(tmp_path)
    store = session.verdicts
    # A verdict on a fact_id absent from the index, with a junk fact_kind.
    store.record(fact_id="gone/xyz", verdict="incorrect", comment="",
                 person_id="P1", fact_kind="junk-kind")

    payload = session.verdict_summary_payload()

    assert payload["kinds"]["person"]["incorrect"] == 0
    assert payload["kinds"]["relationship"]["incorrect"] == 0
    assert payload["kinds"]["marriage"]["incorrect"] == 0
    assert payload["warning"]["incorrect"] == 0
    # The junk-kind verdict is also dropped from the judged list (it is
    # not a person/relationship/marriage/warning fact).
    assert payload["judged"] == []


def test_verdict_summary_folded_recall_not_double_counted_as_still_open(tmp_path):
    """A fact-kind recall that folds onto a present export fact counts as
    a recall, not as still-open (one fact, one row -- the same fold rule
    the Open facts tab applies)."""
    session = _summary_session(tmp_path)
    store = session.verdicts

    # P2/birth_year is un-adjudicated; report it missing via a fact-kind
    # recall that folds onto it (person_id + field match the export fact).
    store.record_recall_fact(person_id="P2", field="birth_year", value="1891")

    payload = session.verdict_summary_payload()

    assert payload["kinds"]["person"]["recall"] == 1
    # P2/birth_year is the recall, not still-open; P1/birth_year remains
    # the only un-adjudicated person fact.
    assert payload["kinds"]["person"]["still_open"] == 1
    assert payload["kinds"]["person"]["cleared"] == 0


# -- Person progress rollup over the shared fixture (M066/S02) --------


def test_person_progress_rollup_agrees_with_the_summary_on_the_shared_fixture(
    tmp_path,
):
    """The person rollup (M066/S02) reads the same ``fact_map`` and the
    same bucket helper as the kind summary, so their fact totals are one
    number for the same scope -- the integration closure of the person
    view and the kind view.  A shared relationship edge counts once for
    each endpoint, which is why the person totals do not sum to the fact
    total."""
    session = _summary_session(tmp_path)
    store = session.verdicts
    store.record(fact_id="P1/birth_year", verdict="correct", comment="",
                 person_id="P1", fact_kind="person")
    store.record(fact_id="rel/P1-P2", verdict="incorrect", comment="",
                 person_id="P1", fact_kind="relationship")
    store.record(fact_id="mar/P1-P2/year", verdict="unsure", comment="",
                 person_id="P1", fact_kind="marriage")

    rollup = session.person_progress_payload()
    summary = session.verdict_summary_payload()

    assert rollup["totals"]["judged"] == (
        summary["totals"]["correct"] + summary["totals"]["incorrect"]
    ) == 2
    assert rollup["totals"]["unsure"] == summary["totals"]["unsure"] == 1
    assert rollup["totals"]["open"] == summary["totals"]["still_open"] == 1
    assert rollup["totals"]["total"] == 4
    assert rollup["totals"]["people_total"] == 2
    assert rollup["totals"]["people_done"] == 0
    # Both people sit on the relationship edge and the marriage fact.
    assert rollup["people"]["P1"]["total"] == 3
    assert rollup["people"]["P1"]["judged"] == 2
    assert rollup["people"]["P1"]["unsure"] == 1
    assert rollup["people"]["P1"]["open"] == 0
    assert rollup["people"]["P2"]["total"] == 3
    assert rollup["people"]["P2"]["judged"] == 1
    assert rollup["people"]["P2"]["unsure"] == 1
    assert rollup["people"]["P2"]["open"] == 1
    assert rollup["people"]["P2"]["done"] is False
    # The warning is a debug metric: it is classified for the summary's
    # separate warning bucket but never in a person's denominator.
    assert rollup["totals"]["total"] == 4


def test_both_progress_payloads_classify_through_the_one_bucket_helper(
    tmp_path, monkeypatch
):
    """MEM1098/D204: the kind view and the person view call the one shared
    classifier, never a parallel classification of their own.  Both
    payloads classify every fact through ``_effective_verdict_state``."""
    session = _summary_session(tmp_path)
    seen: list[str] = []
    original = review_explorer._effective_verdict_state

    def spy(fact_id, resolved, latest, info):
        seen.append(fact_id)
        return original(fact_id, resolved, latest, info)

    monkeypatch.setattr(review_explorer, "_effective_verdict_state", spy)

    # The rollup first: the summary payload reads the same rollup for its
    # people-done pair, so a fresh rollup pass here is the one that
    # classifies every non-warning fact.
    session.person_progress_payload()
    rollup_calls = set(seen)
    assert rollup_calls == {
        "P1/birth_year", "P2/birth_year", "rel/P1-P2", "mar/P1-P2/year",
    }

    seen.clear()
    session.verdict_summary_payload()
    # Same classifier, plus the warning fact the kind view buckets
    # separately (the rollup skips it before classifying, D203: never in a
    # denominator), and the rollup is already cached so it adds no pass.
    assert set(seen) == rollup_calls | {"P1/warn1"}


# -- Verdict summary tab render pins (M019 S01 T02) --------------------


def test_verdict_summary_shell_has_tab_and_pane():
    """The Verdict summary tab is a fifth top-level tab whose pane mirrors
    the documents/relationships pane shape and whose switchTab branch is
    wired to the summary renderer."""
    shell = review_explorer._SHELL_HTML
    assert 'id="tab-summary"' in shell
    assert 'id="summary-pane"' in shell
    assert 'href="?tab=summary"' in shell
    assert 'navigateTab("summary", "push")' in shell
    assert '#summary-pane.active' in shell
    assert 'id="tab-summary"' in shell  # the tab link exists


def test_verdict_summary_shell_fetches_and_renders_kind_rows():
    """The pane reads /api/verdict-summary and renders three kind rows plus
    the warning bucket, each column a deep-linkable number."""
    shell = review_explorer._SHELL_HTML
    assert 'var url = "/api/verdict-summary";' in shell
    assert 'url += "?export_type=" + encodeURIComponent(openExportType);' in shell
    assert "getJSON(url)" in shell
    assert "SUMMARY_KINDS" in shell
    assert "buildSummaryTable" in shell
    assert "summaryCell" in shell
    # The three fact kinds and the warning bucket are rendered.
    for kind in ("person", "relationship", "marriage", "warning"):
        assert kind in shell, f"the summary must render the {kind} bucket"
    # The six number columns (correct/incorrect/unsure/recall/still open/
    # cleared).
    for label in ("correct", "incorrect", "unsure", "recall", "still open", "cleared"):
        assert label in shell, f"the summary must render the {label} column"


def test_verdict_summary_shell_deep_link_prefilters_kind_and_state():
    """Each number deep-links via openFactKindState, which switches to the
    Open facts tab and sets exactly one kind + one state, reusing M016's
    filter state plus the new kind selection."""
    shell = review_explorer._SHELL_HTML
    assert "openFactKindState" in shell
    # M022 S03 (R079): the deep link is routed (navigateTab wraps
    # switchTab + pushState) rather than a bare switchTab.
    assert 'navigateTab("open", "push")' in shell
    assert 'switchTab(name)' in shell
    # The deep link sets the kind and state selections.
    assert "openKindSelection" in shell
    assert "openStateSelection" in shell
    assert "openNameQuery" in shell
    # The state vocabulary maps onto the Open facts tab's partition.
    assert "SUMMARY_STATE_MAP" in shell
    for state in ("correct", "incorrect", "recall", "open", "cleared"):
        assert f'"{state}"' in shell, f"SUMMARY_STATE_MAP must target the {state} state"


def test_verdict_summary_shell_kind_filter_is_client_side():
    """The open-facts pane gains a kind filter (single-select radio) that,
    like M016's state chips, renders from the cached /api/open payload
    without a second fetch; the summary's deep link drives it."""
    shell = review_explorer._SHELL_HTML
    assert 'id="open-kind-chips"' in shell
    assert "OPEN_KIND_FILTERS" in shell
    assert "openRowSummaryKind" in shell
    assert "toggleOpenKind" in shell
    # Recall reports are person-domain: openRowSummaryKind folds recall
    # kinds under "person".
    assert 'recall_fact' in shell
    assert 'recall_person' in shell


def test_verdict_summary_shell_deep_link_clears_name_and_single_selects():
    """openFactKindState clears the name box and any prior kind/state
    selection, then selects exactly the target kind + state, so the
    drill-down is deterministic rather than additive."""
    shell = review_explorer._SHELL_HTML
    start = shell.index("function openFactKindState")
    end = shell.index("/* Boot:", start)
    zone = shell[start:end]
    assert 'openNameQuery = ""' in zone
    assert 'openKindSelection = {}' in zone
    assert 'openStateSelection = {}' in zone
    assert "openKindSelection[kind] = true" in zone
    assert "openStateSelection[state] = true" in zone
    # M022 S03 (R079): the deep link navigates through the router so its
    # snapshot (tab + kind + state) lands in the history entry.
    assert 'navigateTab("open", "push")' in zone


# -- Verdict summary offline battery + shell smoke (M019 S01 T03) --------


def test_verdict_summary_deep_link_resolves_to_matching_kind_and_state():
    """Offline battery (deep-link resolution): the summary splits its
    click targets -- correct/incorrect counts render their judged facts in
    place below the table, while recall/still_open/cleared pass the
    *mapped* state (not the raw column name) to openFactKindState, so each
    number resolves to the matching rows, never a dead or off-vocabulary
    filter target."""
    shell = review_explorer._SHELL_HTML

    # summaryCell branches: correct/incorrect render the judged drill-down
    # inline; every other state still deep-links into the Open facts tab.
    cell_start = shell.index("function summaryCell")
    cell_end = shell.index("function openFactKindState", cell_start)
    cell_zone = shell[cell_start:cell_end]
    assert 'state === "correct" || state === "incorrect"' in cell_zone
    assert "renderSummaryDrilldown(kind, state)" in cell_zone
    assert "openFactKindState(kind, SUMMARY_STATE_MAP[state])" in cell_zone
    assert cell_zone.count("openFactKindState(") == 1
    # The drill-down call is guarded to the two polarity columns, so only
    # recall/still_open/cleared reach the Facts-tab deep link.
    branch = cell_zone.index("renderSummaryDrilldown(kind, state)")
    guard = cell_zone.index('state === "correct" || state === "incorrect"')
    assert guard < branch < cell_zone.index("openFactKindState(kind")

    # The state map: correct/incorrect keep their own polarity (the facts
    # tab selects adjudicated facts by label), unsure keeps its own state
    # (M066/S01), recall -> recall, still_open -> open, cleared -> cleared.
    summary_states = {
        "correct": "correct",
        "incorrect": "incorrect",
        "unsure": "unsure",
        "recall": "recall",
        "still_open": "open",
        "cleared": "cleared",
    }
    for key, value in summary_states.items():
        assert re.search(rf"{key}:\s*\"{value}\"", shell), key

    # Every mapped state must be a state the open-facts filter partitions
    # over (OPEN_ROW_STATES) -- the deep link never targets a dead state.
    open_states = set(re.findall(
        r'"([^"]+)"', re.search(r"OPEN_ROW_STATES\s*=\s*\[([^\]]+)\]", shell).group(1)
    ))
    assert open_states == {
        "open", "recall", "correct", "incorrect", "unsure", "stale", "cleared"
    }
    for value in summary_states.values():
        assert value in open_states, f"{value} must be a filterable open-facts state"

    # Every summary kind (the three + warning) must be a kind the open
    # facts kind filter selects, so a deep link always lands on a real kind.
    open_kinds = set(re.findall(
        r'"([^"]+)"', re.search(r"OPEN_KIND_FILTERS\s*=\s*\[([^\]]+)\]", shell).group(1)
    ))
    assert open_kinds == {"person", "relationship", "marriage", "warning"}
    summary_kinds = set(re.findall(
        r'"([^"]+)"', re.search(r"SUMMARY_KINDS\s*=\s*\[([^\]]+)\]", shell).group(1)
    ))
    assert summary_kinds == {"person", "relationship", "marriage"}
    assert summary_kinds | {"warning"} == open_kinds

    # buildSummaryTable renders every numeric column through summaryCell
    # (so each number is a deep link) -- the six columns per kind and the
    # three numeric columns of the warning bucket (unsure/recall/cleared
    # are deliberately absent there and rendered as an inert "\u2014").
    for state in ("correct", "incorrect", "unsure", "recall", "still_open", "cleared"):
        assert f'summaryCell(kind, "{state}", row.{state})' in shell, state
    assert 'summaryCell("warning", "correct", warning.correct)' in shell
    assert 'summaryCell("warning", "incorrect", warning.incorrect)' in shell
    assert 'summaryCell("warning", "still_open", warning.still_open)' in shell


def test_verdict_summary_shell_drilldown_zone_and_render():
    """The correct/incorrect counts list the judged facts they count in a
    display-only zone below the summary table: a #summary-drilldown div, a
    summaryJudgedFacts cache populated from the payload's additive judged
    list, and a renderer that builds each row through el()/textContent with
    a person link and a verdict badge (no new logs, routes or state)."""
    shell = review_explorer._SHELL_HTML
    assert 'id="summary-drilldown"' in shell
    # The zone sits inside the summary pane, after the table container.
    pane_start = shell.index('<div id="summary-pane">')
    pane_end = shell.index('<div id="discovery-pane">', pane_start)
    pane = shell[pane_start:pane_end]
    assert pane.index('id="summary-list"') < pane.index('id="summary-drilldown"')
    # The cache is module state, populated by every payload render.
    assert "var summaryJudgedFacts = [];" in shell
    assert "summaryJudgedFacts = payload.judged || [];" in shell
    table_start = shell.index("function buildSummaryTable")
    table_end = shell.index("function summaryCell", table_start)
    assert "summaryJudgedFacts = payload.judged || [];" in shell[table_start:table_end]
    # The renderer exists, is called from summaryCell, and builds rows with
    # a person link + verdict badge from data via textContent only.
    render_start = shell.index("function renderSummaryDrilldown")
    # Slice to the clear helper so the display-only renderer is pinned
    # alone; the clear action (quick task 16) has its own battery.
    render_end = shell.index("function clearSummaryVerdict", render_start)
    render_zone = shell[render_start:render_end]
    assert 'getElementById("summary-drilldown")' in render_zone
    assert "candidate.kind === kind && candidate.verdict === verdict" in render_zone
    assert "personLink(fact.person_id" in render_zone
    assert 'el("span", "badge badge-" + fact.verdict, fact.verdict)' in render_zone
    # Relationship/marriage rows also link the second person, and a
    # field-bearing fact renders "field = value" through textContent.
    assert "fact.person_b_id" in render_zone
    assert "personLink(fact.person_b_id" in render_zone
    assert "document.createTextNode(String(fact.value))" in render_zone
    assert "el(\"p\", \"missing\"" in render_zone
    # MEM338: no embedded function declaration inside the renderer body.
    assert "\nfunction " not in render_zone[1:]


def test_verdict_summary_tab_reachable_over_live_server(server):
    """Source-pinned shell smoke: GET / serves the embedded shell whose
    Verdict summary tab (button + pane + switchTab dispatch) is wired, and
    the live rollup route the tab fetches answers 200 JSON -- the tab is
    reachable end-to-end."""
    status, headers, body = _get(server.base + "/")
    assert status == 200
    html = body.decode("utf-8")
    assert 'id="tab-summary"' in html
    assert 'id="summary-pane"' in html
    assert 'navigateTab("summary", "push")' in html
    assert 'var url = "/api/verdict-summary";' in html
    assert "getJSON(url)" in html

    status, headers, payload = _json(server.base + "/api/verdict-summary")
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert set(payload) == {"scope", "kinds", "warning", "judged", "totals"}
    assert set(payload["kinds"]) == {"person", "relationship", "marriage"}


def test_export_dir_untouched_by_verdict_summary_requests(server):
    """The M008 graph-request precedent applied to the verdict-summary
    route: a rollup read leaves the export directory byte-unchanged
    (name/size/mtime_ns snapshot identical before and after) -- the
    summary is computed read-only, never writing the sidecar or any
    export file."""
    srv = server
    before = _snapshot(srv.export_root)
    assert before, "the export must hold files to protect"

    _json(srv.base + "/api/verdict-summary")
    _json(srv.base + "/api/verdict-summary")  # repeated reads

    after = _snapshot(srv.export_root)
    assert before == after, "summary requests must not touch any export file"


# -- Discovery timeline payload (M020 S01 T01) ---------------------------

def test_timeline_route_serves_people_id_order_depth_and_facts(server):
    """GET /api/timeline returns every person in the index's own id order
    (P1..P4, the search's discovery order) with depth_discovered and
    per-fact verdict state, plus the relationship edges the graph draws.
    With nothing adjudicated every verdict is null."""
    status, headers, payload = _json(server.base + "/api/timeline")
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert set(payload) == {"people", "relationships"}

    people = payload["people"]
    assert [p["id"] for p in people] == ["P1", "P2", "P3", "P4"]

    p1 = people[0]
    assert p1["name"] == "Wilhelm Gruneberg"
    assert p1["depth_discovered"] == 0
    assert p1["generation"] == 0
    # Per-fact verdict state: every person fact carries its fact_id,
    # field, value and a null verdict before adjudication.
    fields = [f["field"] for f in p1["facts"]]
    assert fields == ["birth_year", "birth_place"]
    birth = next(f for f in p1["facts"] if f["field"] == "birth_year")
    assert birth["fact_id"] == "P1/birth_year"
    assert birth["value"] == "1891"
    assert birth["verdict"] is None

    # The unlinked person (P4) is honest: depth/generation absent, no facts.
    p4 = people[3]
    assert p4["id"] == "P4" and p4["name"] == "Elisabeth Brauer"
    assert p4["facts"] == []

    # Relationship edges carry type + both endpoints + the stable fact_id.
    rel_types = sorted(r["type"] for r in payload["relationships"])
    assert rel_types == ["parent-child", "spouse"]
    parent_child = next(
        r for r in payload["relationships"] if r["type"] == "parent-child"
    )
    assert parent_child["person_a"] == "P1" and parent_child["person_b"] == "P3"
    assert parent_child["fact_id"] is not None


def test_timeline_payload_preserves_index_order_exactly(tmp_path):
    """The person order is the index's list order *exactly* -- never
    re-sorted -- so a deliberately out-of-lexical-order index (P2 before
    P1) is preserved, and a real sidecar verdict appears on its fact."""
    index = {
        "schema_version": 1,
        "subject": {"given": "A", "surname": "B"},
        # Deliberately not lexically sorted: P2 precedes P1.  The timeline
        # must echo this exact order (a lexical sort would emit P1 first).
        "people": [
            {"id": "P2", "primary_given": "Bob", "primary_surname": "Cee",
             "given_names": [], "surnames": [], "depth_discovered": 1,
             "facts": [{"field": "birth_year", "fact_id": "P2/birth_year",
                        "value": "1901"}]},
            {"id": "P1", "primary_given": "Ann", "primary_surname": "Bee",
             "given_names": [], "surnames": [], "depth_discovered": 0,
             "facts": [{"field": "birth_year", "fact_id": "P1/birth_year",
                        "value": "1900"}]},
        ],
        "relationships": [
            {"type": "parent-child", "person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P2", "person_b_name": "Bob Cee",
             "fact_id": "rel/parent-child/P1/P2/1",
             "evidence": {}},
        ],
        "marriages": [],
        "documents": [],
        "documents_dir": "docs",
    }
    index_path = tmp_path / "timeline_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    (tmp_path / "docs").mkdir()

    # A real sidecar verdict on P1's birth_year.
    store = review_verdicts.VerdictStore.for_index(index_path)
    store.record(fact_id="P1/birth_year", verdict="correct", comment="",
                 person_id="P1", fact_kind="person")

    session = ReviewSession.load(index_path)
    payload = session.timeline_payload()

    assert [p["id"] for p in payload["people"]] == ["P2", "P1"]
    assert [p["depth_discovered"] for p in payload["people"]] == [1, 0]

    p1 = next(p for p in payload["people"] if p["id"] == "P1")
    assert p1["facts"][0]["verdict"] is not None
    assert p1["facts"][0]["verdict"]["verdict"] == "correct"
    # The unadjudicated sibling fact stays null.
    p2 = next(p for p in payload["people"] if p["id"] == "P2")
    assert p2["facts"][0]["verdict"] is None

    assert [r["type"] for r in payload["relationships"]] == ["parent-child"]


def test_timeline_payload_carries_family_buckets_and_spouse_marriage_facts(server):
    """Each person's timeline entry carries a ``family`` object with all
    four buckets; parent-child is directional (P1 is Jakob's parent, so P1
    lists P3 as a child and P3 lists P1 as a parent) while spouse is
    symmetric; spouse edges carry the recorded marriage facts (per-field
    fact_id/value/evidence_text) mirrored on both ends."""
    status, _, payload = _json(server.base + "/api/timeline")
    assert status == 200
    people = {p["id"]: p for p in payload["people"]}

    p1 = people["P1"]
    assert set(p1["family"]) == {"parents", "children", "spouses", "siblings"}
    # Direction: Wilhelm (P1) is Jakob's (P3) parent.
    assert [e["id"] for e in p1["family"]["children"]] == ["P3"]
    assert p1["family"]["parents"] == []
    child_edge = p1["family"]["children"][0]
    assert child_edge["type"] == "parent-child"
    digest = hashlib.sha1(f"{URL_REGISTER}|father_row".encode()).hexdigest()[:12]
    assert child_edge["fact_id"] == f"rel/parent-child/P1/P3/{digest}"
    assert child_edge["name"] == "Jakob Brauer"
    assert child_edge["confidence"] == 0.9

    p3 = people["P3"]
    assert [e["id"] for e in p3["family"]["parents"]] == ["P1"]
    assert p3["family"]["children"] == []

    # Symmetry: the spouse edge appears on both ends.
    assert [e["id"] for e in p1["family"]["spouses"]] == ["P2"]
    assert [e["id"] for e in people["P2"]["family"]["spouses"]] == ["P1"]

    # Spouse edges carry the recorded marriage facts (year + place) with
    # the per-field shape the Relationships tab already exposes.
    spouse_edge = p1["family"]["spouses"][0]
    assert spouse_edge["type"] == "spouse"
    spouse_digest = hashlib.sha1(f"{URL_FAMILY}|spouse_row".encode()).hexdigest()[:12]
    assert spouse_edge["fact_id"] == f"rel/spouse/P1/P2/{spouse_digest}"
    marriage_facts = spouse_edge["marriage_facts"]
    assert [f["field"] for f in marriage_facts] == ["marriage_year", "marriage_place"]
    year = next(f for f in marriage_facts if f["field"] == "marriage_year")
    assert year["fact_id"] == "marriage/P1/P2/marriage_year"
    assert year["value"] == "1920"
    assert year["evidence_text"] == "married 1920"
    place = next(f for f in marriage_facts if f["field"] == "marriage_place")
    assert place["fact_id"] == "marriage/P1/P2/marriage_place"
    assert place["value"] == "Sarata"

    # The other spouse sees the same marriage facts mirrored.
    p2_spouse = people["P2"]["family"]["spouses"][0]
    assert [f["field"] for f in p2_spouse["marriage_facts"]] == [
        "marriage_year", "marriage_place"
    ]

    # The unlinked person (P4) has all four buckets, each empty (honest).
    p4 = people["P4"]
    assert p4["family"] == {"parents": [], "children": [], "spouses": [], "siblings": []}


def test_timeline_family_spouse_edge_without_marriage_is_honest_gap(tmp_path):
    """A spouse edge with no recorded marriage carries an empty
    ``marriage_facts`` list -- the honest gap, never a fabricated row and
    never a missing key (INV-03 shape: visible, not silent)."""
    index = {
        "schema_version": 1,
        "subject": {"given": "A", "surname": "B"},
        "people": [
            {"id": "P1", "primary_given": "Ann", "primary_surname": "Bee",
             "given_names": [], "surnames": [], "facts": []},
            {"id": "P2", "primary_given": "Bob", "primary_surname": "Cee",
             "given_names": [], "surnames": [], "facts": []},
        ],
        "relationships": [
            {"type": "spouse", "person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P2", "person_b_name": "Bob Cee",
             "fact_id": "rel/spouse/P1/P2/1", "confidence": 0.5, "evidence": {}},
        ],
        # No marriage entry at all: the spouse edge exists, the marriage
        # does not -- exactly the gap this test pins.
        "marriages": [],
        "documents": [],
        "documents_dir": "docs",
    }
    index_path = tmp_path / "timeline_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    (tmp_path / "docs").mkdir()

    session = ReviewSession.load(index_path)
    payload = session.timeline_payload()
    p1 = next(p for p in payload["people"] if p["id"] == "P1")
    spouse_edge = p1["family"]["spouses"][0]
    assert spouse_edge["marriage_facts"] == []


def test_timeline_family_payload_is_a_copy_not_shared_adjacency(tmp_path):
    """The timeline's family payload is a fresh copy of the session's
    shared ``_adjacency``: mutating a returned edge must not mutate the
    adjacency the other payloads (person detail, relationships) read."""
    index = {
        "schema_version": 1,
        "subject": {"given": "A", "surname": "B"},
        "people": [
            {"id": "P1", "primary_given": "Ann", "primary_surname": "Bee",
             "given_names": [], "surnames": [], "facts": []},
            {"id": "P2", "primary_given": "Bob", "primary_surname": "Cee",
             "given_names": [], "surnames": [], "facts": []},
        ],
        "relationships": [
            {"type": "spouse", "person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P2", "person_b_name": "Bob Cee",
             "fact_id": "rel/spouse/P1/P2/1", "confidence": 0.5,
             "evidence": {"evidence_text": "spouse row"}},
        ],
        "marriages": [],
        "documents": [],
        "documents_dir": "docs",
    }
    index_path = tmp_path / "timeline_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    (tmp_path / "docs").mkdir()

    session = ReviewSession.load(index_path)
    payload = session.timeline_payload()
    p1 = next(p for p in payload["people"] if p["id"] == "P1")

    # Mutate the returned edge: the shared adjacency must be unaffected.
    p1["family"]["spouses"][0]["name"] = "CORRUPTED"
    p1["family"]["spouses"][0]["evidence"]["evidence_text"] = "CORRUPTED"
    adjacency_edge = session._adjacency["P1"]["spouses"][0]
    assert adjacency_edge["name"] == "Bob Cee"
    assert adjacency_edge["evidence"]["evidence_text"] == "spouse row"


def test_timeline_route_read_only_no_write_verbs(server):
    """GET /api/timeline is read-only: every write verb answers 405 with
    the honest JSON body -- a timeline request can never write."""
    port = server.port
    for verb, body in (("POST", b"{}"), ("PUT", b""), ("PATCH", b"")):
        status, _, payload = _raw_request(port, verb, "/api/timeline", body=body)
        assert status == 405, f"{verb} /api/timeline"
        assert "not allowed" in payload["error"]
    status, _, payload = _raw_delete(port, "/api/timeline")
    assert status == 405 and "not allowed" in payload["error"]


def test_timeline_route_404_mentions_api_timeline(server):
    """The trailing 404 route-list message mentions /api/timeline."""
    status, _, payload = _json(server.base + "/api/nonexistent-route-timeline-xyz")
    assert status == 404
    assert "/api/timeline" in payload["error"]


def test_export_dir_untouched_by_timeline_requests(server):
    """A timeline read leaves the export directory byte-unchanged: the
    payload is computed read-only from the index plus the sidecar, never
    writing any export file."""
    srv = server
    before = _snapshot(srv.export_root)
    assert before, "the export must hold files to protect"
    _json(srv.base + "/api/timeline")
    after = _snapshot(srv.export_root)
    assert before == after, "timeline requests must not touch any export file"


# -- Discovery timeline graph render pins (M020 S01 T02) -----------------


def test_discovery_shell_has_tab_and_pane():
    """The Discovery tab is a sixth top-level tab: a tab-bar button, a
    dedicated pane, and a switchTab dispatch on the "discovery" name, the
    same shape as the other five tabs."""
    shell = review_explorer._SHELL_HTML
    assert 'id="tab-discovery"' in shell
    assert 'id="discovery-pane"' in shell
    assert 'href="?tab=discovery"' in shell
    assert 'navigateTab("discovery", "push")' in shell
    assert '#discovery-pane.active' in shell


def test_discovery_shell_fetches_timeline_and_renders_nodes():
    """The pane reads /api/timeline and renders every person as a node in
    discovery order via the node builder; the payload is cached once."""
    shell = review_explorer._SHELL_HTML
    assert 'getJSON("/api/timeline")' in shell
    assert "timelineCache" in shell
    assert "renderDiscovery" in shell
    assert "renderTimelineGraph" in shell
    assert "buildTimelineNode" in shell


def test_discovery_shell_depth_badge_per_node():
    """Each node carries a depth_discovered badge rendered straight off the
    person's depth_discovered field, with a dash fallback when absent."""
    shell = review_explorer._SHELL_HTML
    assert "timeline-depth" in shell
    assert "person.depth_discovered" in shell
    assert '"depth "' in shell


def test_discovery_shell_edges_drawn_between_nodes():
    """Relationship edges are drawn on a canvas behind the nodes: the edge
    layer uses a 2d context and line segments joining each related pair's
    two endpoints (routed by relationship type)."""
    shell = review_explorer._SHELL_HTML
    assert "discovery-edges" in shell
    assert 'getContext("2d")' in shell
    assert "ctx.moveTo(xa, ya)" in shell
    assert "rel.person_a" in shell
    assert "rel.person_b" in shell


def test_discovery_shell_inline_fact_expansion_and_verdicts():
    """Each node expands inline to its facts; each fact carries its
    correct/incorrect control wired to the existing /api/verdicts route via
    the shared verdict machinery (fact kind "person")."""
    shell = review_explorer._SHELL_HTML
    assert "buildTimelineFact" in shell
    assert "timelineFactVerdictControl" in shell
    assert "fillVerdictCell" in shell  # shared correct/incorrect/clear controls
    assert "fact.fact_id" in shell
    assert 'fillVerdictCell(cell, fact.fact_id, person.id, "person")' in shell
    # Clicking the node body (chip) toggles the facts box in place (no
    # re-fetch); the name is a separate link target, not the toggle.
    assert "factsBox.style.display" in shell


def test_discovery_shell_node_name_is_link_that_navigates_to_person():
    """The node's name is a distinct link target: clicking it switches to the
    People tab and opens the person via openPerson, and stopPropagation keeps
    it from also toggling the chip's inline expansion.  The name is a real
    <a href="?tab=people&person=..."> openable in a new tab."""
    shell = review_explorer._SHELL_HTML
    assert 'el("a", "timeline-node-name"' in shell
    assert 'name.setAttribute("href", "?tab=people&person="' in shell
    assert "openPerson(person.id)" in shell
    assert "ev.stopPropagation()" in shell


def test_discovery_shell_node_chip_toggles_expansion_with_chevron():
    """The node body (chip) toggles inline expansion via a click handler, and
    a chevron affordance in the header reflects open/closed state."""
    shell = review_explorer._SHELL_HTML
    assert "timeline-chevron" in shell
    assert "chevron.textContent" in shell
    assert "node.addEventListener(\"click\"" in shell
    assert "timelineExpanded[person.id] = !timelineExpanded[person.id]" in shell


def test_discovery_shell_expansion_is_sticky_across_rerenders():
    """Expansion is sticky per person id: a timelineExpanded map is read on
    rebuild to restore open/closed state, so expansion survives the
    renderTimelineGraph re-render on tab switch and navigation away/back."""
    shell = review_explorer._SHELL_HTML
    assert "var timelineExpanded = {};" in shell
    assert "var expanded = !!timelineExpanded[person.id]" in shell
    assert "factsBox.style.display = expanded ? \"block\" : \"none\"" in shell


def test_discovery_routing_writes_and_restores_url_state():
    """T04 (R079): the Discovery view's zoom/scroll/expanded nodes are routed
    state.  Each mutation (wheel/button zoom, drag-pan, node expand/collapse)
    writes the URL in place via replaceState through a routeDiscovery helper,
    and applyState restores the orientation/expansion from z/sx/sy/ex with the
    zoom clamped into the bounds and non-finite values rejected (a malformed
    ?z= cannot poison the view)."""
    shell = review_explorer._SHELL_HTML
    # A dedicated replaceState helper for the Discovery view.
    assert "function routeDiscovery()" in shell
    assert 'history.replaceState(null, "", serializeState())' in shell
    # Each mutation calls it (in-place, no back-stack spam).
    assert "routeDiscovery();" in shell
    # applyState restores the orientation, clamped + finite-guarded.
    assert "isFinite(state.zoom)" in shell
    assert "discoveryView.zoom = Math.max(" in shell
    assert "Math.min(DISCOVERY_MAX_ZOOM, state.zoom)" in shell
    assert "timelineExpanded = {};" in shell
    # Floats round to 2 decimals so URLs stay tidy.
    assert "toFixed(2)" in shell


def test_discovery_shell_renders_four_family_buckets():
    """The expanded node's family section renders the four buckets (parents,
    children, spouses, siblings) from the person's family payload, wired
    into buildTimelineNode right after the person's own facts."""
    shell = review_explorer._SHELL_HTML
    assert "buildTimelineFamily" in shell
    assert "factsBox.appendChild(buildTimelineFamily(person))" in shell
    for bucket in ("parents", "children", "spouses", "siblings"):
        assert ('"' + bucket + '"') in shell
    assert "timeline-family-bucket" in shell
    assert "person.family" in shell


def test_discovery_shell_family_members_are_links_with_relationship_verdicts():
    """Each family member renders as a clickable person-link that jumps to
    the person, plus a relationship verdict control wired to the edge's
    fact_id (kind "relationship"), reusing the shared verdict machinery."""
    shell = review_explorer._SHELL_HTML
    assert "buildTimelineFamilyRow" in shell
    assert "personLink(edge.id" in shell
    assert 'relationshipVerdictControl(edge.fact_id, person.id, "relationship")' in shell
    assert "fillVerdictCell" in shell


def test_discovery_shell_spouse_rows_show_marriage_facts_or_honest_gap():
    """Spouse rows additionally render the edge's marriage_facts list with
    per-field marriage verdict controls (kind "marriage"); an empty list
    shows the explicit 'no recorded marriage facts' hint."""
    shell = review_explorer._SHELL_HTML
    assert "edge.marriage_facts" in shell
    assert "buildTimelineMarriageFact" in shell
    assert 'relationshipVerdictControl(mf.fact_id, person.id, "marriage")' in shell
    assert "no recorded marriage facts" in shell


def test_discovery_shell_unnamed_members_render_pid_fallback():
    """A family member with no recorded name renders the honest
    '(unnamed) P<id>' fallback and stays clickable (the name is the button
    label, not a silent gap)."""
    shell = review_explorer._SHELL_HTML
    assert "timelineFamilyDisplayName" in shell
    assert '"(unnamed) " + edge.id' in shell
    assert "edge.name" in shell


def test_discovery_shell_no_family_discovered_empty_state():
    """A person with no family edges across all four buckets shows an
    explicit 'no family discovered' note (INV-03 shape: the gap is visible,
    never silent) instead of four empty buckets."""
    shell = review_explorer._SHELL_HTML
    assert "no family discovered" in shell
    assert "timeline-family-empty" in shell


def test_discovery_shell_person_node_aggregate_derived():
    """The person-node aggregate is derived live from the single verdicts
    map (never stored, never baked into the payload): correct/incorrect/open
    counts over each fact's current verdict."""
    shell = review_explorer._SHELL_HTML
    assert "timelineAggregateFor" in shell
    assert "timeline-aggregate" in shell
    assert "verdicts[factId]" in shell
    assert '=== "correct"' in shell
    assert '=== "incorrect"' in shell
    assert "open" in shell
    assert "renderTimelineAggregates" in shell


def test_discovery_shell_aggregate_refreshes_after_verdict_write():
    """A successful verdict write or clear re-derives the node aggregates
    in place via the shared onVerdictChange hook, so a node's
    correct/incorrect/open counts can never drift from its facts' verdicts."""
    shell = review_explorer._SHELL_HTML
    assert "onVerdictChange" in shell
    assert "onVerdictChange = renderTimelineAggregates" in shell
    # Both write paths (submitVerdict and clearVerdictAction) fire the hook.
    assert "if (onVerdictChange) { onVerdictChange(); }" in shell
    assert "renderTimelineAggregates" in shell


def test_discovery_shell_degrades_honestly_on_missing_inputs():
    """The negative surface degrades honestly rather than crashing: a
    failed/non-200 fetch renders an error paragraph, a relationship naming
    an unknown person is skipped, a fact without a fact_id renders a note,
    and an absent depth_discovered renders a dash."""
    shell = review_explorer._SHELL_HTML
    assert "could not load the discovery timeline" in shell
    assert "if (ia === undefined || ib === undefined) { return; }" in shell
    assert '"no fact_id"' in shell
    assert 'person.depth_discovered' in shell


def test_discovery_shell_zoomable_canvas():
    """The whole-corpus graph is a scrollable/zoomable canvas: a scrollable
    container, an absolutely-positioned stage, and zoom controls that scale
    the stage (nodes and edges together) via a CSS transform."""
    shell = review_explorer._SHELL_HTML
    assert 'id="discovery-canvas"' in shell
    assert 'id="discovery-stage"' in shell
    assert "discoveryZoom" in shell
    assert 'scale("' in shell or "scale(" in shell
    assert 'id="discovery-zoom-in"' in shell
    assert 'id="discovery-zoom-out"' in shell


# -- Discovery timeline generation-tiered layout (M022 S02 T01) -----------


def test_discovery_shell_has_generation_helpers():
    """The served shell defines the generation-tiered layout helpers:
    timelineGenerationY (maps a signed generation to a y), timelineStageHeight
    (computes the total stage height from the people's generations), and the
    TIMELINE_TIER_GAP / TIMELINE_UNPLACED_GAP spacing constants."""
    shell = review_explorer._SHELL_HTML
    assert "function timelineGenerationY(generation)" in shell
    assert "function timelineStageHeight(people)" in shell
    assert "TIMELINE_TIER_GAP" in shell
    assert "TIMELINE_UNPLACED_GAP" in shell


def test_discovery_shell_node_top_derived_from_generation():
    """Node vertical placement is derived from each person's generation
    (not a single fixed row), so ancestors, the subject, and descendants
    land on different tiers."""
    shell = review_explorer._SHELL_HTML
    assert "node.style.top = timelineGenerationY(person.generation) + \"px\"" in shell
    assert "TIMELINE_ROW_Y" not in shell


def test_discovery_shell_stage_height_computed_not_fixed():
    """The stage and its edge canvas are sized from timelineStageHeight,
    so a taller generation span yields a taller (vertically scrollable)
    stage instead of a constant 720px box."""
    shell = review_explorer._SHELL_HTML
    assert "var stageHeight = timelineStageHeight(people);" in shell
    assert 'stageEl.style.height = stageHeight + "px"' in shell
    assert "canvas.height = stageHeight" in shell
    assert "TIMELINE_STAGE_HEIGHT" not in shell


def test_discovery_shell_unplaced_tier_handles_missing_generation():
    """A person whose generation is null/undefined (no relationship path
    back to the subject) is routed to a separated bottom tier rather than
    crashing or colliding with a numbered tier."""
    shell = review_explorer._SHELL_HTML
    assert "generation === null || generation === undefined" in shell
    assert "TIMELINE_UNPLACED_GAP" in shell


def test_discovery_shell_edges_route_by_relationship_type():
    """Edges branch on the relationship type: parent-child edges route
    vertically between generations while spouse/sibling edges join
    horizontally within a single tier."""
    shell = review_explorer._SHELL_HTML
    assert 'if (rel.type === "parent-child")' in shell
    assert "timelineGenerationY(people[ia].generation)" in shell
    assert "timelineGenerationY(people[ib].generation)" in shell


# -- Discovery timeline drag-pan, wheel-zoom, fit-width, sticky view ------
# (M022 S02 T02)


def test_discovery_shell_drag_pan_with_movement_threshold():
    """The graph pans by mouse drag past a movement threshold: a mousedown
    records the start, a mousemove beyond DISCOVERY_DRAG_THRESHOLD shifts the
    canvas scroll, and the drag ends on mouseup/mouseleave."""
    shell = review_explorer._SHELL_HTML
    assert "DISCOVERY_DRAG_THRESHOLD" in shell
    assert 'addEventListener("mousedown"' in shell
    assert 'addEventListener("mousemove"' in shell
    assert 'addEventListener("mouseup"' in shell
    assert 'addEventListener("mouseleave"' in shell
    assert "canvas.scrollLeft = discoveryDrag.startScrollLeft - dx" in shell
    assert "canvas.scrollTop = discoveryDrag.startScrollTop - dy" in shell


def test_discovery_shell_drag_suppresses_synthesized_click():
    """A threshold-crossing drag-pan consumes the click the browser
    synthesizes on mouseup, so a pan never fires a node name/chip click;
    an ordinary sub-threshold mousedown re-arms the normal click path."""
    shell = review_explorer._SHELL_HTML
    assert "suppressDiscoveryClick" in shell
    # Armed only after a panning drag ends (the pan threshold was crossed).
    assert "if (discoveryDrag && discoveryDrag.panning) {" in shell
    assert "suppressDiscoveryClick = true;" in shell
    # The capture-phase click handler consumes exactly that synthesized click.
    assert "if (!suppressDiscoveryClick) { return; }" in shell
    assert "ev.stopPropagation();" in shell
    # Re-armed on every mousedown so sub-threshold name/chip clicks stay live.
    assert "suppressDiscoveryClick = false;" in shell


def test_discovery_shell_pointer_anchored_wheel_zoom():
    """The wheel zooms with the point under the cursor held fixed: a wheel
    handler registered with passive:false calls preventDefault() and routes
    through applyDiscoveryZoom with the cursor as the anchor."""
    shell = review_explorer._SHELL_HTML
    assert "function applyDiscoveryZoom(factor, anchorX, anchorY)" in shell
    assert 'addEventListener("wheel"' in shell
    assert "ev.preventDefault();" in shell
    assert "passive: false" in shell
    assert "applyDiscoveryZoom(factor, anchorX, anchorY)" in shell


def test_discovery_shell_fit_width_on_first_render():
    """fitDiscoveryWidth sets the zoom so the stage's full horizontal extent
    fits the canvas viewport width, and is applied on the first render (when
    the persisted view has never been fitted)."""
    shell = review_explorer._SHELL_HTML
    assert "function fitDiscoveryWidth()" in shell
    assert "canvas.clientWidth / stageWidth" in shell
    assert "discoveryView.zoom === null" in shell
    assert "fitDiscoveryWidth();" in shell


def test_discovery_shell_sticky_view_restored_on_rerender():
    """The pan/zoom survives a tab switch: the view (zoom + scroll) is
    persisted in discoveryView and re-applied by restoreDiscoveryView after a
    re-render instead of snapping back to a fresh fit."""
    shell = review_explorer._SHELL_HTML
    assert "var discoveryView = { zoom: null, scrollLeft: 0, scrollTop: 0 }" in shell
    assert "function restoreDiscoveryView()" in shell
    assert "restoreDiscoveryView();" in shell


def test_discovery_shell_zoom_label_reflects_all_zoom_paths():
    """The zoom label reflects the current zoom for every path — buttons,
    wheel, and fit-width — because all three route through setDiscoveryZoom,
    which writes the label."""
    shell = review_explorer._SHELL_HTML
    assert "function setDiscoveryZoom(newZoom)" in shell
    assert 'getElementById("discovery-zoom-label").textContent' in shell
    assert 'id="discovery-zoom-label"' in shell
    assert 'id="discovery-zoom-in"' in shell
    assert 'id="discovery-zoom-out"' in shell


def test_discovery_shell_zoom_is_clamped_and_fit_width_guards_zero():
    """Boundary handling: the zoom is clamped to 0.25x-3x in setDiscoveryZoom
    (so wheel/buttons cannot over- or under-zoom), and fitDiscoveryWidth
    guards against a zero-width (not-yet-laid-out) stage with `|| 1`."""
    shell = review_explorer._SHELL_HTML
    assert "DISCOVERY_MIN_ZOOM" in shell
    assert "DISCOVERY_MAX_ZOOM" in shell
    assert "Math.max(DISCOVERY_MIN_ZOOM, Math.min(DISCOVERY_MAX_ZOOM, newZoom))" in shell
    assert "stage.offsetWidth || 1" in shell


# -- Discovery timeline offline battery + shell smoke (M020 S01 T03) -----


def test_discovery_offline_battery_order_depth_verdict_state_no_stored_aggregate(tmp_path):
    """The offline battery: a hand-built index whose people are deliberately
    out of lexical order (P2 before P1) is echoed in exact index order; each
    person carries its own depth_discovered and per-fact verdict state read
    from the sidecar (correct/incorrect/null), and -- the core invariant --
    no aggregate/count is baked into the payload: correct/incorrect/open are
    derived client-side, never stored."""
    index = {
        "schema_version": 1,
        "subject": {"given": "A", "surname": "B"},
        "people": [
            {"id": "P2", "primary_given": "Bob", "primary_surname": "Cee",
             "given_names": [], "surnames": [], "depth_discovered": 1,
             "facts": [
                 {"field": "birth_year", "fact_id": "P2/birth_year",
                  "value": "1901"},
                 {"field": "birth_place", "fact_id": "P2/birth_place",
                  "value": "Xtown"},
             ]},
            {"id": "P1", "primary_given": "Ann", "primary_surname": "Bee",
             "given_names": [], "surnames": [], "depth_discovered": 0,
             "facts": [
                 {"field": "birth_year", "fact_id": "P1/birth_year",
                  "value": "1900"},
             ]},
        ],
        "relationships": [
            {"type": "parent-child", "person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P2", "person_b_name": "Bob Cee",
             "fact_id": "rel/parent-child/P1/P2/1", "evidence": {}},
        ],
        "marriages": [],
        "documents": [],
        "documents_dir": "docs",
    }
    index_path = tmp_path / "timeline_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    (tmp_path / "docs").mkdir()

    store = review_verdicts.VerdictStore.for_index(index_path)
    store.record(fact_id="P1/birth_year", verdict="correct", comment="",
                 person_id="P1", fact_kind="person")
    store.record(fact_id="P2/birth_year", verdict="incorrect", comment="",
                 person_id="P2", fact_kind="person")
    # P2/birth_place is left un-adjudicated: stays open (null).

    session = ReviewSession.load(index_path)
    payload = session.timeline_payload()

    # Discovery order (index id order) preserved exactly, with depth.
    assert [p["id"] for p in payload["people"]] == ["P2", "P1"]
    assert [p["depth_discovered"] for p in payload["people"]] == [1, 0]

    # Per-fact verdict state matches the sidecar exactly.
    by_id = {p["id"]: p for p in payload["people"]}
    p1 = by_id["P1"]
    p1_birth = next(f for f in p1["facts"] if f["field"] == "birth_year")
    assert p1_birth["verdict"]["verdict"] == "correct"
    p2 = by_id["P2"]
    verdicts_by_field = {f["field"]: f["verdict"] for f in p2["facts"]}
    assert verdicts_by_field["birth_year"]["verdict"] == "incorrect"
    assert verdicts_by_field["birth_place"] is None

    # The aggregate is derived, never stored: no person carries a
    # correct/incorrect/open/aggregate key in the payload -- the aggregate
    # exists only as a client-side reduction over the verdicts map.  The
    # ``family`` key is legitimate adjacency (parents/children/spouses/
    # siblings), not a stored aggregate.
    for p in payload["people"]:
        assert set(p) == {
            "id", "name", "generation", "depth_discovered", "facts", "family"
        }, p
        assert "aggregate" not in p


def test_discovery_offline_battery_aggregate_derived_from_verdicts_not_stored():
    """The person-node aggregate is derived, never stored: timelineAggregateFor
    counts correct/incorrect/open over the single shared verdicts map
    (verdicts[factId]) for each of the person's facts AND every family-edge
    and marriage-fact fact_id across the node's four family buckets, and never
    reads a stored aggregate field on the person nor a verdict baked into the
    payload -- so it can never drift from its facts' verdicts."""
    shell = review_explorer._SHELL_HTML
    start = shell.index("function timelineAggregateFor")
    end = shell.index("function renderTimelineAggregates", start)
    zone = shell[start:end]

    # Derived from the shared verdicts map keyed by fact_id.
    assert "verdicts[factId]" in zone
    assert "(person.facts || [])" in zone
    # Family edges and marriage facts are tallied too (not just person.facts).
    assert "person.family" in zone
    assert "marriage_facts" in zone
    assert "parents" in zone and "children" in zone
    assert "spouses" in zone and "siblings" in zone
    # A missing/absent fact_id is skipped, never counted.
    assert "if (!factId) { return; }" in zone
    assert '=== "correct"' in zone and "correct += 1" in zone
    assert '=== "incorrect"' in zone and "incorrect += 1" in zone
    assert "open += 1" in zone
    # Never reads a stored aggregate or a payload-baked per-fact verdict.
    assert "person.aggregate" not in zone
    assert "person.correct" not in zone
    assert "person.incorrect" not in zone
    assert "fact.verdict" not in zone
    assert "fact.aggregate" not in zone

    # renderTimelineAggregates writes the derived counts into each node's
    # aggregate badge (textContent), never storing them anywhere.
    assert "function renderTimelineAggregates" in shell
    assert "timeline-aggregate" in shell
    assert "timelineAggregateFor(person)" in shell


def test_discovery_offline_battery_marks_through_existing_route_and_refreshes_aggregate():
    """Inline fact expansion marks facts correct/incorrect through the
    *existing* /api/verdicts route (no new timeline-write endpoint), and
    every successful write or clear re-derives the node aggregate in place
    via the onVerdictChange hook -- a write updates the aggregate, never a
    re-fetch of the timeline payload."""
    shell = review_explorer._SHELL_HTML

    # The timeline fact control is the shared verdict cell, kind "person".
    assert 'fillVerdictCell(cell, fact.fact_id, person.id, "person")' in shell

    # The write path is the existing verdict route: POST /api/verdicts and
    # DELETE /api/verdicts/<id>.  No timeline-specific write route exists
    # (the timeline is reached read-only via getJSON, never a write fetch).
    assert 'fetch("/api/verdicts"' in shell
    assert 'fetch("/api/verdicts/" + encodeURIComponent(factId), { method: "DELETE" })' in shell
    assert 'fetch("/api/timeline"' not in shell

    # Both write/clear paths fire the hook, which re-derives aggregates.
    assert "if (onVerdictChange) { onVerdictChange(); }" in shell
    assert "onVerdictChange = renderTimelineAggregates" in shell
    assert "function renderTimelineAggregates" in shell


def test_discovery_tab_reachable_over_live_server(server):
    """Source-pinned shell smoke: GET / serves the embedded shell whose
    Discovery tab (button + pane + switchTab dispatch) is wired, and the
    live /api/timeline route the tab fetches answers 200 JSON -- the tab is
    reachable end-to-end."""
    status, headers, body = _get(server.base + "/")
    assert status == 200
    html = body.decode("utf-8")
    assert 'id="tab-discovery"' in html
    assert 'id="discovery-pane"' in html
    assert 'navigateTab("discovery", "push")' in html
    assert 'getJSON("/api/timeline")' in html

    status, headers, payload = _json(server.base + "/api/timeline")
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert set(payload) == {"people", "relationships"}
    assert payload["people"]


# -- Shell URL routing (M022 S03 T05): source-pin + launch smoke ---------


def _tab_bar_zone() -> str:
    """Isolate the #tab-bar region (its anchors and nothing else) so the
    tabs-as-links assertion never trips over buttons elsewhere in the shell."""
    shell = review_explorer._SHELL_HTML
    start = shell.index('id="tab-bar"')
    end = shell.index('id="layout"', start)
    return shell[start:end]


def test_shell_tab_bar_is_seven_anchor_links_not_buttons():
    """The seven top-level tabs are real <a href="?tab=..."> anchors (openable
    in a new tab), never <button> elements: the tab bar region holds exactly
    the seven tab links and no button.  The M055 Candidates tab is the
    seventh; the six M049 tabs are unchanged."""
    bar = _tab_bar_zone()
    for name in (
        "people", "open", "documents", "relationships", "candidates",
        "summary", "discovery",
    ):
        assert f'href="?tab={name}"' in bar, f"?tab={name} anchor missing"
        assert f'id="tab-{name}"' in bar
    # Each is an anchor carrying the tab-btn class (the active class toggling
    # in switchTab still reads getElementById("tab-people") etc.).
    assert bar.count("<a href=") == 7
    assert "<button" not in bar
    assert 'class="tab-btn' in bar


def test_shell_history_and_back_forward_wiring():
    """The URL routing is wired to the browser history: pushState for tab and
    person selection, replaceState for the in-place sub-state (filters and
    discovery orientation), and a popstate listener restores the prior state
    on back/forward."""
    shell = review_explorer._SHELL_HTML
    assert "history.pushState" in shell
    assert "history.replaceState" in shell
    assert 'window.addEventListener("popstate"' in shell
    assert "applyState(parseState())" in shell
    # navigateTab writes the full snapshot; openPerson pushes a person step.
    assert "function navigateTab(name, mode)" in shell
    assert "history.pushState(null, \"\", serializeState())" in shell


def test_shell_routing_param_constants_are_pinned():
    """Every routed param name is a named constant, so the source-pin tests
    hold them against drift, and the existing PERSON_URL_PARAM is preserved."""
    shell = review_explorer._SHELL_HTML
    assert 'var PERSON_URL_PARAM = "person"' in shell
    assert 'var TAB_URL_PARAM = "tab"' in shell
    assert 'var OF_QUERY_PARAM = "ofq"' in shell
    assert 'var OF_STATE_PARAM = "ofs"' in shell
    assert 'var OF_KIND_PARAM = "ofk"' in shell
    assert 'var OF_DRIFTED_PARAM = "ofd"' in shell
    assert 'var DISCOVERY_ZOOM_PARAM = "z"' in shell
    assert 'var DISCOVERY_SCROLL_X_PARAM = "sx"' in shell
    assert 'var DISCOVERY_SCROLL_Y_PARAM = "sy"' in shell
    assert 'var EXPANDED_PARAM = "ex"' in shell
    # The known-tab set is the single source of truth the validation reads.
    assert 'var KNOWN_TABS = ["people", "open", "documents", "relationships", ' \
        '"candidates", "summary", "discovery"]' in shell


def test_shell_drifted_filter_chip_is_wired():
    """The Open-facts tab gains a boolean drifted chip next to the five
    MECE state chips; it filters on the payload's per-row ``drifted`` flag,
    is routed as ?ofd=1, and resets when the param is absent."""
    shell = review_explorer._SHELL_HTML
    assert "var openDriftedOnly = false;" in shell
    assert "function toggleOpenDrifted()" in shell
    assert '"drifted (" + driftedCount + ")"' in shell
    assert "row.drifted === true" in shell
    assert 'params.set(OF_DRIFTED_PARAM, "1")' in shell
    assert "openDriftedOnly = state.drifted === true;" in shell
    assert "var OF_DRIFTED_PARAM = \"ofd\";" in shell


def test_shell_bad_tab_route_falls_back_to_people_with_note():
    """An unknown ?tab= surfaces a visible #route-note instead of a blank or
    error screen: the boot validates the tab against KNOWN_TABS, falls back to
    People, and calls showRouteNote -- no thrown error, no silent blank."""
    shell = review_explorer._SHELL_HTML
    assert 'id="route-note"' in shell
    assert "function showRouteNote(message)" in shell
    assert "unknown tab" in shell
    assert "showing People instead" in shell
    # The boot fallback: unknown tab -> People, with the visible note.
    assert "KNOWN_TABS.indexOf(tab) === -1" in shell
    assert 'tab = "people"' in shell
    assert "switchTab(tab)" in shell


def test_shell_apply_state_resets_absent_params_to_defaults():
    """Back/forward to a URL without a param resets that field to its
    default instead of retaining the page just left: an absent person
    clears the selection, an absent z/ex resets Discovery orientation and
    expansion, and absent filters reset the Open-facts selections."""
    shell = review_explorer._SHELL_HTML
    # Absent person -> clearPerson (no stale selected row).
    assert "else { clearPerson(); }" in shell
    # Absent z -> default never-fitted Discovery view, not the prior zoom.
    assert "discoveryView = { zoom: null, scrollLeft: 0, scrollTop: 0 };" in shell
    assert "discoveryZoom = 1;" in shell
    # Absent ex -> empty expanded-node set.
    assert "timelineExpanded = {};" in shell
    # Absent filters -> empty selections and an empty name query.
    assert "openStateSelection = {};" in shell
    assert "openKindSelection = {};" in shell
    assert "openDriftedOnly = state.drifted === true;" in shell
    assert "openNameQuery = (state.ofq || \"\").toLowerCase();" in shell


def test_shell_boot_defers_state_application_until_people_list_resolves():
    """The boot parses and validates the URL up front but defers applyState
    to the /api/people callback, so a routed person's selected-row highlight
    renders against the real list on the first paint (no empty-list flash)."""
    shell = review_explorer._SHELL_HTML
    # The boot stashes the snapshot; the people callback applies it.
    assert "bootState = state" in shell
    people_zone = shell[shell.index("loadPeople(function"):shell.index('getJSON("/api/verdicts")')]
    assert "applyState(bootState)" in people_zone
    # The boot IIFE itself no longer applies state synchronously.
    boot = shell.index("(function bootTabRoute()")
    people_start = shell.index("loadPeople(function")
    assert "applyState(" not in shell[boot:people_start]


def test_shell_person_links_are_openable_anchors():
    """Person entry points are <a href="?tab=people&person=<id>"> anchors built
    by personLink -- openable in a new tab -- and route through openPerson
    (switch to People + showPerson + pushState) on a left-click."""
    shell = review_explorer._SHELL_HTML
    assert 'function personLink(id, label, cls)' in shell
    assert '"?tab=people&person=" + encodeURIComponent(id)' in shell
    assert "ev.preventDefault()" in shell
    assert "openPerson(id)" in shell
    assert "function openPerson(id)" in shell
    assert 'switchTab("people");' in shell
    assert "showPerson(id);" in shell


def test_shell_discovery_serialization_rounds_floats_to_two_decimals():
    """The Discovery orientation (z/sx/sy) serializes with two-decimal rounding
    so URLs stay tidy; the rounding lives in the serializeState helper."""
    shell = review_explorer._SHELL_HTML
    assert "toFixed(2)" in shell
    assert "Number(discoveryView.zoom.toFixed(2))" in shell
    assert "Number(discoveryView.scrollLeft.toFixed(2))" in shell
    assert "Number(discoveryView.scrollTop.toFixed(2))" in shell


def test_shell_static_anchor_hrefs_are_minimal_full_state_is_serialized():
    """New-tab minimalism: the static anchor hrefs carry only the minimal
    ?tab= / ?tab=people&person= URL (no ofq/z/ex), while the full-state
    snapshot is what serializeState writes through pushState/replaceState."""
    shell = review_explorer._SHELL_HTML
    bar = _tab_bar_zone()
    # The tab links carry only ?tab=<name> -- no sub-state params leak in.
    for param in ("ofq=", "ofs=", "ofk=", "ofd=", "z=", "sx=", "sy=", "ex="):
        assert param not in bar, f"tab-bar href must not carry {param}"
    # The person link carries only ?tab=people&person= (the id is the suffix).
    person_zone = shell[shell.index("function personLink"):shell.index("function evidenceCell")]
    assert 'setAttribute("href", "?tab=people&person="' in person_zone
    # The full snapshot is what the router writes, not the anchor href.
    assert "params.set(TAB_URL_PARAM, currentTabName)" in shell
    assert "params.set(PERSON_URL_PARAM, selectedId)" in shell
    assert "params.set(OF_QUERY_PARAM, openNameQuery)" in shell
    assert "params.set(DISCOVERY_ZOOM_PARAM" in shell
    assert "params.set(EXPANDED_PARAM, expanded.join(\",\"))" in shell


def test_shell_url_routing_reachable_over_live_server(server):
    """Launch smoke: GET / serves the routed shell (the seven tab anchors and
    the routing params are present in the served bytes), and the root route
    stays read-only -- every write verb answers 405, so navigation never
    writes."""
    status, headers, body = _get(server.base + "/")
    assert status == 200
    html = body.decode("utf-8")
    for name in (
        "people", "open", "documents", "relationships", "candidates",
        "summary", "discovery",
    ):
        assert f'href="?tab={name}"' in html
    assert 'id="route-note"' in html
    assert "history.pushState" in html
    assert "history.replaceState" in html
    assert 'window.addEventListener("popstate"' in html

    port = server.port
    for verb, body_ in (("POST", b"{}"), ("PUT", b""), ("PATCH", b"")):
        status, _, payload = _raw_request(port, verb, "/", body=body_)
        assert status == 405, f"{verb} /"
        assert "not allowed" in payload["error"]
    status, _, payload = _raw_delete(port, "/")
    assert status == 405 and "not allowed" in payload["error"]


def _fresh_server(tmp_path: Path) -> types.SimpleNamespace:
    """A throwaway explorer over a fresh export, so a write-path test never
    pollutes the shared module-scoped fixtures."""
    index_path = tmp_path / "gruneWoltdamm_review.json"
    docs_dir = tmp_path / "gruneWoltdamm_review_documents"
    export_review(
        _build_graph(),
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {URL_UNFETCHED: SNIPPET_TEXT},
        index_path,
        docs_dir,
        subject_given="Wilhelm",
        subject_surname="Gruneberg",
        review_graphs_dir=None,
        linked_ids=None,
    )
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(target=httpd.serve_forever, name="review-explorer", daemon=True)
    worker.start()
    return types.SimpleNamespace(
        port=port, index_path=index_path, httpd=httpd, worker=worker,
    )


def test_verdict_post_computes_cross_cycle_stable_key(tmp_path: Path) -> None:
    """POST /api/verdicts persists the fact's cross-cycle stable key
    computed from the index entry, so a later cycle can match it back."""
    srv = _fresh_server(tmp_path)
    try:
        body = json.dumps({
            "fact_id": "P1/birth_year", "verdict": "correct",
            "comment": "confirmed", "person_id": "P1", "fact_kind": "person",
        }).encode("utf-8")
        status, _, payload = _raw_post(srv.port, "/api/verdicts", body)
        assert status == 200
        assert payload["stable_key"] == "wilhelm gruneberg|birth_year|1891"
        # The store persists the same key on disk.
        store = review_verdicts.VerdictStore.for_index(srv.index_path)
        assert store.load()["P1/birth_year"]["stable_key"] == "wilhelm gruneberg|birth_year|1891"
    finally:
        srv.httpd.shutdown()
        srv.httpd.server_close()
        srv.worker.join(timeout=5)


def test_recall_fact_post_computes_cross_cycle_stable_key(tmp_path: Path) -> None:
    """POST /api/recalls (fact kind) persists the cross-cycle stable key
    from the person's display name + field + value."""
    srv = _fresh_server(tmp_path)
    try:
        body = json.dumps({
            "recall_kind": "fact", "person_id": "P3", "field": "birth_place",
            "value": "Farnwald", "comment": "named in the family sheet header",
        }).encode("utf-8")
        status, _, payload = _raw_post(srv.port, "/api/recalls", body)
        assert status == 200
        assert payload["stable_key"] == "jakob brauer|birth_place|farnwald"
    finally:
        srv.httpd.shutdown()
        srv.httpd.server_close()
        srv.worker.join(timeout=5)


# -- Cross-cycle "reviewed" badge shell (M022 S04 T03) --------------------


def test_shell_reviewed_badge_css_and_helper():
    """The reviewed badge has a dedicated CSS class (muted, distinct from
    the stale/judged badges) and a shared reviewedBadge helper that builds
    it from the prior verdict via el()/createTextNode only."""
    shell = review_explorer._SHELL_HTML
    assert ".badge-reviewed" in shell
    assert "function reviewedBadge(reviewed)" in shell
    assert 'el("span", "badge badge-reviewed"' in shell


def test_shell_reviewed_badge_never_builds_markup_from_data():
    """The reviewed badge renders the prior verdict/comment/recorded_at
    through el()/textContent/createTextNode -- never innerHTML from data,
    the one injection surface the page has (XSS/INV-05)."""
    shell = review_explorer._SHELL_HTML
    start = shell.index("function reviewedBadge(reviewed)")
    end = shell.index("\n}\n", start)
    body = shell[start:end]
    assert "reviewed.verdict" in body
    assert "reviewed.comment" in body
    assert "reviewed.recorded_at" in body
    assert "createTextNode" in body
    assert "innerHTML" not in body


def _shell_function_body(shell: str, name: str) -> str:
    """Extract one top-level ``function name(...) { ... }`` body from the
    embedded shell, so a renderer's field access is pinned to the right
    function rather than a loose substring anywhere in the file."""
    start = shell.index(f"function {name}(")
    end = shell.index("\n}\n", start)
    return shell[start:end]


def test_shell_open_facts_reads_reviewed_field():
    """buildOpenRow renders the reviewed badge straight off the payload's
    row.reviewed field (no client-side key computation)."""
    body = _shell_function_body(review_explorer._SHELL_HTML, "buildOpenRow")
    assert "row.reviewed" in body
    assert "reviewedBadge(row.reviewed)" in body


def test_shell_relationships_reads_reviewed_field():
    """Relationship edge rows read row.reviewed (buildRelationshipRow) and
    marriage fields read field.reviewed (buildRelationshipField), both
    rendering the badge off the payload only."""
    shell = review_explorer._SHELL_HTML
    row_body = _shell_function_body(shell, "buildRelationshipRow")
    assert "row.reviewed" in row_body
    assert "reviewedBadge(row.reviewed)" in row_body
    field_body = _shell_function_body(shell, "buildRelationshipField")
    assert "field.reviewed" in field_body
    assert "reviewedBadge(field.reviewed)" in field_body


def test_shell_discovery_reads_reviewed_field():
    """buildTimelineFact renders the reviewed badge on each node's fact via
    fact.reviewed, read straight off the timeline payload."""
    body = _shell_function_body(review_explorer._SHELL_HTML, "buildTimelineFact")
    assert "fact.reviewed" in body
    assert "reviewedBadge(fact.reviewed)" in body


# ---------------------------------------------------------------------------
# M045/S03: the war-death fact reaches the person payload unchanged
# ---------------------------------------------------------------------------


def test_person_payload_surfaces_the_death_context_fact(tmp_path: Path):
    """A war-dead person's ``death_context`` fact rides the index's own
    person entry through ``person_payload`` -- the explorer needs no
    shell change to show or verdict it (``fact.field``/``fact.value`` are
    rendered generically)."""
    context = DeathContext("World War I", "killed", "1918")
    graph = PersonGraph()
    soldier = graph.get_or_create_person("Sterbweiderich", "Keller", VARIANTS, 0)
    graph.merge_person_attrs(
        soldier.id,
        death_context=context,
        fact_sources={
            "death_context": FactSource(URL_REGISTER, "gefallen im 1. Weltkrieg")
        },
    )
    graph.set_generation_root(soldier.id)

    index_path = tmp_path / "keller_review.json"
    documents_dir = tmp_path / "keller_review_documents"
    export_review(
        graph,
        {URL_REGISTER: REGISTER_TEXT},
        {},
        index_path,
        documents_dir,
        subject_given="Sterbweiderich",
        subject_surname="Keller",
        review_graphs_dir=None,
        linked_ids=None,
    )

    session = ReviewSession(
        json.loads(index_path.read_text(encoding="utf-8")), index_path, documents_dir
    )
    payload = session.person_payload(soldier.id)

    fact = next(f for f in payload["facts"] if f["field"] == "death_context")
    assert fact["fact_id"] == f"{soldier.id}/death_context"
    assert fact["value"] == context.display_value() == "World War I|killed|1918"
    assert fact["document_url"] == URL_REGISTER
    assert fact["evidence_text"] == "gefallen im 1. Weltkrieg"
    assert "Sterbweiderich" not in json.dumps(fact) and "Keller" not in json.dumps(fact)
    # The payload is the index entry deep-copied: the same fact object
    # shape the API serves, no explorer-side projection that could drop it.
    assert payload["facts"] == session.people_by_id[soldier.id]["facts"]
