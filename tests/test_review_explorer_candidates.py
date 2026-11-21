"""The M055/S05 candidate queue in the review explorer.

Two layers are pinned here, both offline:

1. **The read model.** ``ReviewSession.candidates_payload`` serves S01's
   ``CandidateStore.projection()`` grouped format-then-kind, with verbatim
   rows (every stored field, the status and recorded_at), per-group status
   counts and a document-URL -> stored-filename map the panel links with.
   The synthetic candidates below are written by the real
   ``candidate_facts.CandidateStore`` into the real derived sidecar, so the
   explorer's own restated reader is exercised against the writer whose
   contract it mirrors.
2. **The one write path.** ``POST /api/candidates/<id>`` appends exactly one
   decision line, validates status and candidate id before any write, never
   touches the index or documents store, and answers honest 4xx/500 bodies.

The server under test is the real one (``build_server`` on 127.0.0.1:0 in a
daemon thread), over a review export written by the real exporter.  Every
name is from the synthetic pool the rest of the explorer suite uses (INV-05);
no live request is made anywhere.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from odessa_tool import candidate_facts, review_explorer
from odessa_tool.candidate_facts import CandidateFact, CandidateStore, candidate_stable_id
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_explorer import ReviewSession, build_server
from odessa_tool.review_export import export_review

VARIANTS = load_variant_table()

URL_FAMILY = "https://example.invalid/docs/family-sheet.txt"
URL_REGISTER = "https://example.invalid/docs/register.txt"
FAMILY_TEXT = "family sheet: Wilhelm Gruneberg b. 1891 Sarata, wife Anna Gruneberg\n"
REGISTER_TEXT = "register rows: GRUNEBERG, Wilhelm -- father: JAKOB BRAUER\n"

#: One synthetic snippet per candidate.  They are deliberately distinctive
#: so the INV-05 test can prove a malformed-line warning never echoes one.
SNIPPETS = {
    "father": "row 3: FATHER BRAUER, Jakob | CHILD GRUNEBERG, Wilhelm",
    "marriage-otherh": "row 7: GROOM GRUNEBERG, Wilhelm | BRIDE STEINMARK, Anna",
    "spouse": "row 1: GRUNEBERG, Wilhelm | wife STEINMARK, Anna",
    "Sterbhagen": "row 2: BRAUER, Jakob oo BRAUER, Marta 1911",
    "spouse-reverse": "row 4: STEINMARK, Anna | husband GRUNEBERG, Wilhelm",
}


def _build_graph() -> PersonGraph:
    """A minimal graph so the exporter writes a real schema-2 export with
    two stored documents the candidates can link to."""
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
    g.merge_person_attrs(jakob.id, death_year="1972")
    g.merge_person_attrs(
        anna.id, sex="F",
        fact_sources={"sex": FactSource(URL_REGISTER, "wife: Anna Gruneberg")},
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
    return g


def _export(tmp_path: Path) -> Path:
    index_path = tmp_path / "gruneWoltdamm_review.json"
    export_review(
        _build_graph(),
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {},
        index_path,
        tmp_path / "gruneWoltdamm_review_documents",
        subject_given="Wilhelm",
        subject_surname="Gruneberg",
        review_graphs_dir=None,
        linked_ids=None,
    )
    return index_path


def _candidates() -> list[CandidateFact]:
    """Five synthetic candidates across three formats and all three kinds."""
    return [
        CandidateFact(
            format="OTHERH",
            kind="parent-child",
            role="father",
            subject_name="Jakob Brauer",
            relative_name="Wilhelm Gruneberg",
            document_url=URL_REGISTER,
            row_index=3,
            evidence_snippet=SNIPPETS["father"],
            relative_birth_year=1891,
            relative_birth_place="Sarata",
        ),
        CandidateFact(
            format="OTHERH",
            kind="marriage",
            role="spouse",
            subject_name="Wilhelm Gruneberg",
            relative_name="Anna Steinmark",
            document_url=URL_FAMILY,
            row_index=7,
            evidence_snippet=SNIPPETS["marriage-otherh"],
            marriage_year=1920,
            marriage_place="Sarata",
        ),
        CandidateFact(
            format="SPOUSE",
            kind="spouse",
            role="husband",
            subject_name="Wilhelm Gruneberg",
            relative_name="Anna Steinmark",
            document_url=URL_FAMILY,
            row_index=1,
            evidence_snippet=SNIPPETS["spouse"],
        ),
        CandidateFact(
            format="Sterbhagen",
            kind="marriage",
            role="spouse",
            subject_name="Jakob Brauer",
            relative_name="Marta Brauer",
            document_url=URL_REGISTER,
            row_index=2,
            evidence_snippet=SNIPPETS["Sterbhagen"],
            marriage_year=1911,
        ),
        CandidateFact(
            format="SPOUSE",
            kind="spouse",
            role="wife",
            subject_name="Anna Steinmark",
            relative_name="Wilhelm Gruneberg",
            document_url=URL_FAMILY,
            row_index=4,
            evidence_snippet=SNIPPETS["spouse-reverse"],
        ),
    ]


def _seed_store(index_path: Path) -> CandidateStore:
    store = CandidateStore.for_index(index_path)
    for candidate in _candidates():
        store.record_candidate(candidate)
    return store


def _serve(index_path: Path) -> types.SimpleNamespace:
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(
        target=httpd.serve_forever, name="candidates-explorer", daemon=True
    )
    worker.start()
    return types.SimpleNamespace(
        base=f"http://127.0.0.1:{port}",
        port=port,
        index_path=index_path,
        export_root=index_path.parent,
        httpd=httpd,
        worker=worker,
    )


@pytest.fixture()
def rig(tmp_path):
    """A seeded export plus a running explorer; torn down per test."""
    index_path = _export(tmp_path)
    store = _seed_store(index_path)
    server = _serve(index_path)
    try:
        yield types.SimpleNamespace(**vars(server), store=store)
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        server.worker.join(timeout=5)


@pytest.fixture()
def empty_rig(tmp_path):
    """An export with no candidate sidecar at all."""
    index_path = _export(tmp_path)
    server = _serve(index_path)
    try:
        yield types.SimpleNamespace(**vars(server))
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        server.worker.join(timeout=5)


# -- HTTP helpers (the suite's urlopen-as-browser pattern) ---------------


def _get(url: str) -> tuple[int, dict, bytes]:
    request = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers.items()), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()), exc.read()


def _json(url: str) -> tuple[int, dict, object]:
    status, headers, body = _get(url)
    return status, headers, json.loads(body.decode("utf-8"))


def _raw_request(
    port: int, method: str, path: str, body: bytes | None = None,
    headers: dict | None = None,
) -> tuple[int, dict, object]:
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
        raw = response.read()
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            payload = raw
        return response.status, dict(response.getheaders()), payload
    finally:
        connection.close()


def _post_status(port: int, candidate_id: str, status: str, **kwargs):
    body = json.dumps({"status": status}).encode("utf-8")
    return _raw_request(
        port, "POST", f"/api/candidates/{candidate_id}", body=body, **kwargs
    )


def _store_path(index_path: Path) -> Path:
    return candidate_facts.candidate_store_path_for_index(index_path)


def _store_bytes(index_path: Path) -> bytes:
    return _store_path(index_path).read_bytes()


def _rows(payload: dict) -> list[dict]:
    return [
        row
        for group in payload["groups"]
        for kind_group in group["kinds"]
        for row in kind_group["candidates"]
    ]


# -- the restated contract pins -----------------------------------------


def test_store_path_derivation_matches_the_candidate_module():
    """The explorer restates the sidecar derivation (it may not import the
    candidate module); the two must name the same file for both the
    ``_review.json`` shape and the fallback shape."""
    for name in (
        "GruneWoltdamm_Wilhelm_review.json",
        "some_export.json",
    ):
        index_path = Path("/tmp/results") / name
        assert review_explorer._candidate_store_path_for_index(index_path) == (
            candidate_facts.candidate_store_path_for_index(index_path)
        )
    assert _store_path(Path("x/GruneWoltdamm_review.json")).name == (
        "GruneWoltdamm_review_candidates.jsonl"
    )
    # The sidecar always stays beside the index, never above it.
    derived = _store_path(Path("x/GruneWoltdamm_review.json"))
    assert derived.parent == Path("x")


def test_vocabularies_and_field_order_are_pinned_to_the_store_module():
    """Kind vocabulary, status vocabulary and projection field order are
    restatements of ``candidate_facts``; a drift fails here rather than
    silently serving a row shape the store does not write."""
    assert tuple(review_explorer._CANDIDATE_FIELD_NAMES) == tuple(
        candidate_facts._CANDIDATE_FIELD_NAMES
    )
    assert set(review_explorer._CANDIDATE_KINDS) == set(
        candidate_facts.CANDIDATE_KINDS
    )
    assert review_explorer._CANDIDATE_STATUSES == set(
        candidate_facts.CANDIDATE_STATUSES
    )


def test_explorer_still_imports_no_second_project_module():
    """The source pin that kept the explorer stdlib-only stands: the only
    project import remains the verdict sidecar -- the candidate queue reads
    the JSONL itself instead of importing ``candidate_facts``."""
    source = Path(review_explorer.__file__).read_text(encoding="utf-8")
    assert "from . import candidate_facts" not in source
    assert "from .candidate_facts" not in source
    assert "from . import review_verdicts" in source


# -- GET /api/candidates ------------------------------------------------


def test_api_candidates_headers_and_schema(rig):
    status, headers, payload = _json(rig.base + "/api/candidates")
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Cache-Control"] == "no-store"
    assert payload["schema_version"] == 1
    assert set(payload) == {"schema_version", "counts", "groups", "documents"}


def test_api_candidates_counts_every_status(rig):
    _json(rig.base + "/api/candidates")  # no-op warm read, proves idempotence
    payload = _json(rig.base + "/api/candidates")[2]
    assert payload["counts"] == {
        "total": 5,
        "pending": 5,
        "accepted": 0,
        "rejected": 0,
        "formats": 3,
        "kinds": 3,
    }


def test_api_candidates_groups_by_format_then_kind(rig):
    payload = _json(rig.base + "/api/candidates")[2]
    # Formats alphabetical; kinds in the store's vocabulary order
    # (spouse -> parent-child -> marriage), empty kinds omitted.
    assert [group["format"] for group in payload["groups"]] == [
        "OTHERH", "Sterbhagen", "SPOUSE",
    ]
    assert [
        [kind_group["kind"] for kind_group in group["kinds"]]
        for group in payload["groups"]
    ] == [
        ["parent-child", "marriage"],
        ["marriage"],
        ["spouse"],
    ]
    otherh = payload["groups"][0]
    assert otherh["counts"] == {
        "total": 2, "pending": 2, "accepted": 0, "rejected": 0,
    }
    assert [kg["counts"]["total"] for kg in otherh["kinds"]] == [1, 1]


def test_api_candidates_rows_are_the_store_projection_verbatim(rig):
    """Every served row is S01's projection, byte-for-byte: same ids, same
    field values, same per-kind sort -- the explorer adds no field and
    rewrites none."""
    payload = _json(rig.base + "/api/candidates")[2]
    rows = _rows(payload)
    assert sorted(rows, key=lambda row: row["candidate_id"]) == rig.store.projection()
    for group in payload["groups"]:
        for kind_group in group["kinds"]:
            ids = [row["candidate_id"] for row in kind_group["candidates"]]
            assert ids == sorted(ids)
    # The projection shape is candidate_id + 14 candidate fields + status
    # + recorded_at, exactly.
    assert set(rows[0]) == {
        "candidate_id",
        *review_explorer._CANDIDATE_FIELD_NAMES,
        "status",
        "recorded_at",
    }


def test_api_candidates_rows_carry_role_endpoints_evidence_and_document(rig):
    payload = _json(rig.base + "/api/candidates")[2]
    by_id = {row["candidate_id"]: row for row in _rows(payload)}
    father = by_id[candidate_stable_id(_candidates()[0])]
    assert father["format"] == "OTHERH"
    assert father["kind"] == "parent-child"
    assert father["role"] == "father"
    assert father["subject_name"] == "Jakob Brauer"
    assert father["relative_name"] == "Wilhelm Gruneberg"
    assert father["evidence_snippet"] == SNIPPETS["father"]
    assert father["document_url"] == URL_REGISTER
    assert father["status"] == "pending"
    assert father["recorded_at"]

    # Every distinct document URL maps to the served documents-store name.
    assert payload["documents"] == {
        URL_FAMILY: f"{hashlib.sha1(URL_FAMILY.encode('utf-8')).hexdigest()}.json",
        URL_REGISTER: f"{hashlib.sha1(URL_REGISTER.encode('utf-8')).hexdigest()}.json",
    }
    # The mapped name really serves the stored document text.
    status, _, body = _json(
        rig.base + "/api/documents/" + payload["documents"][URL_REGISTER]
    )
    assert status == 200
    assert REGISTER_TEXT in body["text"]


def test_api_candidates_is_deterministic_across_reads(rig):
    first = _get(rig.base + "/api/candidates")
    second = _get(rig.base + "/api/candidates")
    assert first[0] == 200 and second[0] == 200
    assert first[2] == second[2]


def test_api_candidates_empty_store_is_an_honest_empty_queue(empty_rig):
    status, _, payload = _json(empty_rig.base + "/api/candidates")
    assert status == 200
    assert payload == {
        "schema_version": 1,
        "counts": {
            "total": 0, "pending": 0, "accepted": 0, "rejected": 0,
            "formats": 0, "kinds": 0,
        },
        "groups": [],
        "documents": {},
    }
    # Reading the queue never creates the sidecar.
    assert not _store_path(empty_rig.index_path).exists()


def test_get_candidate_route_is_read_only(rig):
    """Two GETs (the shell and the queue) change no byte of the store."""
    before = _store_path(rig.index_path).stat()
    _get(rig.base + "/")
    _json(rig.base + "/api/candidates")
    after = _store_path(rig.index_path).stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)


# -- POST /api/candidates/<id> ------------------------------------------


def test_post_accept_appends_exactly_one_status_line(rig):
    candidate_id = candidate_stable_id(_candidates()[2])
    before = _store_bytes(rig.index_path)
    status, _, record = _post_status(rig.port, candidate_id, "accepted")
    assert status == 200
    assert record["candidate_id"] == candidate_id
    assert record["status"] == "accepted"
    # Append-only: the old bytes are untouched, one line was added.
    after = _store_bytes(rig.index_path)
    assert after.startswith(before)
    assert after.count(b"\n") == before.count(b"\n") + 1
    # Last line wins on the read side, and the counts move with it.
    payload = _json(rig.base + "/api/candidates")[2]
    by_id = {row["candidate_id"]: row for row in _rows(payload)}
    assert by_id[candidate_id]["status"] == "accepted"
    assert payload["counts"]["accepted"] == 1
    assert payload["counts"]["pending"] == 4
    # The whole candidate record is rewritten, not just ids and status.
    last = json.loads(after.decode("utf-8").strip().split("\n")[-1])
    for field_name in review_explorer._CANDIDATE_FIELD_NAMES:
        assert field_name in last


def test_post_reject_after_accept_is_last_line_wins_and_idempotent_state(rig):
    candidate_id = candidate_stable_id(_candidates()[3])
    assert _post_status(rig.port, candidate_id, "accepted")[0] == 200
    assert _post_status(rig.port, candidate_id, "rejected")[0] == 200
    status, _, record = _post_status(rig.port, candidate_id, "rejected")
    assert status == 200 and record["status"] == "rejected"
    payload = _json(rig.base + "/api/candidates")[2]
    by_id = {row["candidate_id"]: row for row in _rows(payload)}
    assert by_id[candidate_id]["status"] == "rejected"
    assert payload["counts"]["rejected"] == 1
    assert payload["counts"]["accepted"] == 0


def test_post_reset_to_pending_matches_the_store_vocabulary(rig):
    """``pending`` is a legal decision (undo), the same vocabulary the
    store validates -- the explorer adds no second rule."""
    candidate_id = candidate_stable_id(_candidates()[0])
    assert _post_status(rig.port, candidate_id, "accepted")[0] == 200
    status, _, record = _post_status(rig.port, candidate_id, "pending")
    assert status == 200 and record["status"] == "pending"


def test_post_unknown_candidate_is_400_and_writes_nothing(rig):
    before = _store_bytes(rig.index_path)
    status, _, payload = _post_status(rig.port, "0" * 40, "accepted")
    assert status == 400
    assert "Unknown candidate_id" in payload["error"]
    assert _store_bytes(rig.index_path) == before


def test_post_invalid_status_is_400_and_writes_nothing(rig):
    candidate_id = candidate_stable_id(_candidates()[0])
    before = _store_bytes(rig.index_path)
    for bad in ("approve", "", "ACCEPTED"):
        status, _, payload = _post_status(rig.port, candidate_id, bad)
        assert status == 400, bad
        assert "status is required" in payload["error"]
    # A non-string status is refused the same way, before any write.
    body = json.dumps({"status": 1}).encode("utf-8")
    status, _, payload = _raw_request(
        rig.port, "POST", f"/api/candidates/{candidate_id}", body=body
    )
    assert status == 400
    assert _store_bytes(rig.index_path) == before


def test_post_requires_an_application_json_body(rig):
    candidate_id = candidate_stable_id(_candidates()[0])
    before = _store_bytes(rig.index_path)
    status, _, payload = _raw_request(
        rig.port,
        "POST",
        f"/api/candidates/{candidate_id}",
        body=b"status=accepted",
        headers={"Content-Type": "text/plain"},
    )
    assert status == 415
    status, _, payload = _raw_request(
        rig.port, "POST", f"/api/candidates/{candidate_id}", body=b"not json"
    )
    assert status == 400
    assert _store_bytes(rig.index_path) == before


def test_post_from_a_foreign_origin_is_403_and_writes_nothing(rig):
    candidate_id = candidate_stable_id(_candidates()[0])
    before = _store_bytes(rig.index_path)
    status, _, payload = _post_status(
        rig.port, candidate_id, "accepted",
        headers={"Origin": "http://evil.example.com"},
    )
    assert status == 403
    assert "same-origin" in payload["error"]
    assert _store_bytes(rig.index_path) == before


def test_post_with_a_foreign_host_is_403(rig):
    candidate_id = candidate_stable_id(_candidates()[0])
    status, _, payload = _post_status(
        rig.port, candidate_id, "accepted", headers={"Host": "evil.example.com"}
    )
    assert status == 403
    assert "loopback" in payload["error"]


def test_candidate_routes_reject_the_wrong_verbs(rig):
    """A decision is POST-only; the queue is GET-only.  Every other verb is
    the honest 405, and GET on a single candidate is an honest 404 (no such
    route, not an implicit decision surface)."""
    candidate_id = candidate_stable_id(_candidates()[0])
    for verb in ("PUT", "PATCH", "DELETE"):
        status, _, payload = _raw_request(
            rig.port, verb, f"/api/candidates/{candidate_id}", body=b"{}"
        )
        assert status == 405, verb
        assert "not allowed" in payload["error"]
    status, _, payload = _raw_request(rig.port, "POST", "/api/candidates", body=b"{}")
    assert status == 405
    status, _, payload = _json(rig.base + f"/api/candidates/{candidate_id}")
    assert status == 404
    assert "/api/candidates" in payload["error"]


# -- failure modes ------------------------------------------------------


def test_malformed_store_lines_are_skipped_loudly_without_echoing_content(
    tmp_path, capsys
):
    """A corrupt line never breaks the queue and never echoes its text: the
    warning carries the line number and store path only (INV-05 -- a snippet
    is real family data)."""
    index_path = _export(tmp_path)
    store = _seed_store(index_path)
    good = [row["candidate_id"] for row in store.projection()]
    leaked = "LEAK-MARKER 1891 Sarata"
    with open(_store_path(index_path), "a", encoding="utf-8") as fh:
        fh.write("{not json " + leaked + "\n")
        fh.write(json.dumps({"status": "pending"}) + "\n")
        fh.write(
            json.dumps(
                {"candidate_id": "f" * 40, "status": "approved", "format": leaked}
            )
            + "\n"
        )

    server = _serve(index_path)
    try:
        status, _, payload = _json(server.base + "/api/candidates")
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        server.worker.join(timeout=5)

    assert status == 200
    ids = [row["candidate_id"] for row in _rows(payload)]
    assert sorted(ids) == sorted(good)  # good records survive, bad drop
    err = capsys.readouterr().err
    assert f"in {_store_path(index_path)}" in err
    assert leaked not in err
    assert "malformed candidate line 6" in err
    assert "without candidate_id at 7" in err
    assert "unknown status at 8" in err


def test_unreadable_store_path_answers_an_honest_500(tmp_path):
    """If the sidecar path is not a readable file, the queue answers a JSON
    500 instead of a blank connection or a traceback."""
    index_path = _export(tmp_path)
    _store_path(index_path).mkdir()  # a directory where the store should be
    server = _serve(index_path)
    try:
        status, _, payload = _json(server.base + "/api/candidates")
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        server.worker.join(timeout=5)
    assert status == 500
    assert payload["status"] == 500


def test_write_failure_answers_500_naming_no_content(tmp_path):
    """A decision on an unwritable store is a 500 whose body names neither
    the candidate nor the evidence -- the reviewer sees an honest failure."""
    index_path = _export(tmp_path)
    _store_path(index_path).mkdir()
    server = _serve(index_path)
    try:
        status, _, payload = _post_status(
            server.port, candidate_stable_id(_candidates()[0]), "accepted"
        )
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        server.worker.join(timeout=5)
    assert status == 500
    assert "could not be written" in payload["error"]
    assert SNIPPETS["father"] not in payload["error"]


def test_unknown_kind_is_listed_after_the_known_kinds(tmp_path):
    """A store holding a kind outside the vocabulary is not silently
    dropped from the queue: known kinds come first, then the rest."""
    index_path = _export(tmp_path)
    store = _seed_store(index_path)
    entry = dict(store.projection()[0])
    entry["candidate_id"] = "a" * 40
    entry["kind"] = "cousin"
    with open(_store_path(index_path), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    server = _serve(index_path)
    try:
        payload = _json(server.base + "/api/candidates")[2]
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        server.worker.join(timeout=5)
    format_group = next(
        group for group in payload["groups"] if group["format"] == entry["format"]
    )
    kinds = [kind_group["kind"] for kind_group in format_group["kinds"]]
    assert kinds[-1] == "cousin"
    assert set(kinds[:-1]) <= set(review_explorer._CANDIDATE_KINDS)


def test_concurrent_decisions_append_one_well_formed_line_each(rig):
    """Five simultaneous decisions (the ThreadingHTTPServer case) append
    exactly five well-formed lines: the session's write lock serializes the
    read-then-append, so no reader ever has to skip a torn line."""
    from concurrent.futures import ThreadPoolExecutor

    ids = [candidate_stable_id(candidate) for candidate in _candidates()]
    before = _store_bytes(rig.index_path)
    with ThreadPoolExecutor(max_workers=len(ids)) as pool:
        results = list(
            pool.map(
                lambda cid: _post_status(rig.port, cid, "accepted"), ids
            )
        )
    assert [status for status, _, _ in results] == [200] * len(ids)
    after = _store_bytes(rig.index_path)
    assert after.startswith(before)
    assert after.count(b"\n") == before.count(b"\n") + len(ids)
    new_lines = after[len(before):].decode("utf-8").splitlines()
    assert len(new_lines) == len(ids)
    for line in new_lines:
        record = json.loads(line)
        assert record["status"] == "accepted"
        assert record["candidate_id"] in ids
    payload = _json(rig.base + "/api/candidates")[2]
    assert payload["counts"]["accepted"] == len(ids)
    assert payload["counts"]["pending"] == 0


# -- the shell panel ----------------------------------------------------


def _candidate_shell_zone() -> str:
    """The shell bytes holding the candidate panel's JS (from its cache
    variable to the Verdict summary block) -- no innerHTML may appear there."""
    shell = review_explorer._SHELL_HTML
    start = shell.index("var candidatesPayload = null;")
    end = shell.index("/* Verdict summary tab", start)
    return shell[start:end]


def test_shell_has_a_candidates_tab_and_pane_without_touching_the_others():
    shell = review_explorer._SHELL_HTML
    assert 'href="?tab=candidates"' in shell
    assert 'id="tab-candidates"' in shell
    assert 'id="candidates-pane"' in shell
    assert "#candidates-pane.active" in shell
    # The six pre-existing tabs are unchanged and still routed.
    for name in ("people", "open", "documents", "relationships", "summary", "discovery"):
        assert f'href="?tab={name}"' in shell
    assert 'navigateTab("documents", "push")' in shell


def test_shell_candidate_panel_renders_the_row_contract():
    zone = _candidate_shell_zone()
    shell = review_explorer._SHELL_HTML
    # The panel fetches the queue and the document route, and dispatches from
    # switchTab exactly like every other pane.
    assert 'getJSON("/api/candidates")' in zone
    assert 'getJSON("/api/candidates")' in shell
    assert '"/api/documents/" + encodeURIComponent(name)' in zone
    assert '"/api/candidates/" + encodeURIComponent(row.candidate_id)' in zone
    assert 'method: "POST"' in zone
    # Role, both endpoints, verbatim evidence, document, status and both
    # decisions are rendered from the row.
    for marker in (
        '"candidate-role"',
        "row.role",
        "candidateEndpointText(row)",
        "candidateRelativeText(row)",
        '"candidate-evidence", row.evidence_snippet',
        "candidateDocumentCell(row)",
        "candidateStatusClass(row.status)",
        "row.status",
        "[\"accepted\", \"rejected\"]",
        "row.marriage_year",
        "row.marriage_place",
    ):
        assert marker in zone, marker
    # Values reach the DOM through el()/textContent only.
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in zone


def test_shell_switch_tab_dispatches_candidates():
    shell = review_explorer._SHELL_HTML
    assert '} else if (name === "candidates") {' in shell
    assert "renderCandidates();" in shell
    assert 'candidatesBtn.classList.add("active");' in shell
    assert 'var candidatesBtn = document.getElementById("tab-candidates");' in shell


def test_served_shell_carries_the_candidates_tab(rig):
    status, _, body = _get(rig.base + "/")
    assert status == 200
    html = body.decode("utf-8")
    assert 'id="tab-candidates"' in html
    assert 'id="candidates-pane"' in html
    assert "renderCandidates" in html


def test_readme_documents_the_candidates_tab_and_its_sidecar():
    """The user manual names the new tab, its route and the sidecar the
    decision lands in -- the same docs-vs-code discipline the other tabs
    carry (tests/test_docs_review_explorer.py)."""
    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(
        encoding="utf-8"
    )
    assert "**Candidates** tab" in readme
    assert "?tab=candidates" in readme
    assert "_review_candidates.jsonl" in readme
