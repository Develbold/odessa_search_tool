"""M052/S06 T03: export_types through the people API and detail.

The review index's additive per-person ``export_types`` list (stamped by
S06 T01) must survive the explorer's two people routes unchanged:
``/api/people`` compact entries and ``/api/people/<id>`` detail both read
it straight from the index entry, never recomputing or fabricating a
list.  A pre-S06 index carries no field at all, so both routes serve it
absent (the shell's filter treats that as "no types").

Every test is offline: a real export is written by the real exporter over
a synthetic graph, and the real explorer serves it over loopback HTTP.
"""

from __future__ import annotations

import json
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_explorer import ReviewSession, build_server
from odessa_tool.review_export import EXPORT_TYPE_ORDER, export_review

VARIANTS = load_variant_table()

SUBJECT = {"subject_given": "Wilhelm", "subject_surname": "Gruneberg"}


def _build_graph() -> PersonGraph:
    """Subject + spouse + child, plus a disconnected same-named person."""
    graph = PersonGraph()
    wilhelm = graph.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    anna = graph.get_or_create_person("Anna", "Gruneberg", VARIANTS, 0)
    jakob = graph.get_or_create_person("Jakob", "Brauer", VARIANTS, 1)
    graph.get_or_create_person("Elisabeth", "Brauer", VARIANTS, 3)

    graph.add_relationship(
        Relationship(
            type="spouse",
            person_a=wilhelm.id,
            person_b=anna.id,
            confidence=0.9,
            evidence=Evidence(
                document_url="https://example.invalid/docs/family-sheet.txt",
                search_name="Wilhelm Gruneberg",
                category="family sheet",
                snippet_text="Wilhelm Gruneberg married Anna",
                pattern_name="spouse_row",
            ),
        )
    )
    graph.add_relationship(
        Relationship(
            type="parent-child",
            person_a=wilhelm.id,
            person_b=jakob.id,
            confidence=0.9,
            evidence=Evidence(
                document_url="https://example.invalid/docs/family-sheet.txt",
                search_name="Wilhelm Gruneberg",
                category="family sheet",
                snippet_text="child row: Jakob Brauer",
                pattern_name="child_row",
            ),
        )
    )
    graph.set_generation_root(wilhelm.id)
    return graph


def _scopes(graph: PersonGraph) -> dict[str, frozenset[str]]:
    p1, p2, p3, p4 = "P1", "P2", "P3", "P4"
    assert {p.id for p in graph.people()} == {p1, p2, p3, p4}
    return {
        "full": frozenset({p1, p2, p3, p4}),
        "linked": frozenset({p1, p2, p3}),
        "blood-relatives": frozenset({p1, p3}),
        "blood-spouse-parents": frozenset({p1, p2}),
        "blood-spouse-parents-closure": frozenset({p1, p2, p3}),
        "kinship": frozenset({p1, p2, p3}),
    }


def _export(root: Path, *, stamp: bool) -> Path:
    graph = _build_graph()
    index_path = root / "subject_review.json"
    export_review(
        graph,
        {},
        {},
        index_path,
        root / "subject_review_documents",
        review_graphs_dir=None,
        linked_ids=None,
        export_type_ids=_scopes(graph) if stamp else None,
        **SUBJECT,
    )
    return index_path


@pytest.fixture(scope="module")
def stamped_server(tmp_path_factory):
    """The real explorer serving an export whose index carries S06 types."""
    root = tmp_path_factory.mktemp("export_types_api")
    index_path = _export(root, stamp=True)
    yield from _serve(index_path)


@pytest.fixture(scope="module")
def stripped_server(tmp_path_factory):
    """The same explorer serving a pre-S06 index (no export_types key)."""
    root = tmp_path_factory.mktemp("export_types_api_stripped")
    index_path = _export(root, stamp=False)
    yield from _serve(index_path)


def _serve(index_path: Path):
    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(target=httpd.serve_forever, name="review-explorer", daemon=True)
    worker.start()
    try:
        yield types.SimpleNamespace(
            base=f"http://127.0.0.1:{port}",
            index_path=index_path,
            httpd=httpd,
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


def _json(url: str):
    with urllib.request.urlopen(urllib.request.Request(url), timeout=10) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def _index_people(index_path: Path) -> dict[str, dict]:
    index = json.loads(index_path.read_text(encoding="utf-8"))
    return {p["id"]: p for p in index["people"]}


def test_compact_people_payload_carries_export_types_unchanged(stamped_server):
    """Every compact entry's export_types equals the index entry's own list
    -- same order, same membership, no recomputation."""
    status, people_payload = _json(stamped_server.base + "/api/people")
    assert status == 200
    people = people_payload["people"]
    by_id = _index_people(stamped_server.index_path)
    assert [p["id"] for p in people] == ["P1", "P2", "P3", "P4"]
    for person in people:
        assert person["export_types"] == by_id[person["id"]]["export_types"]
    # P1 is in every scope; P4 (disconnected) only in full.
    assert next(p for p in people if p["id"] == "P1")["export_types"] == list(EXPORT_TYPE_ORDER)
    assert next(p for p in people if p["id"] == "P4")["export_types"] == ["full"]


def test_detail_payload_carries_export_types_unchanged(stamped_server):
    """The detail route passes the field through verbatim for every id."""
    by_id = _index_people(stamped_server.index_path)
    for person_id, entry in by_id.items():
        status, detail = _json(stamped_server.base + "/api/people/" + person_id)
        assert status == 200
        assert detail["export_types"] == entry["export_types"]
        # The existing linked_gedcom pass-through is untouched by S06.
        assert detail.get("linked_gedcom") == entry.get("linked_gedcom")


def test_pre_s06_index_serves_export_types_absent(stripped_server):
    """An old index has no field, so both routes serve it absent -- never
    a fabricated list.  A null/missing value reads as "no types"."""
    status, people_payload = _json(stripped_server.base + "/api/people")
    assert status == 200
    people = people_payload["people"]
    assert all(person.get("export_types") is None for person in people)

    status, detail = _json(stripped_server.base + "/api/people/P1")
    assert status == 200
    assert detail.get("export_types") is None

    # Mirror the shell's predicate over the served entries: an absent
    # value is an empty list, so a specific-type selection excludes the
    # person while "All" (no wanted type) keeps them.
    def matches(person: dict, wanted: str | None) -> bool:
        return wanted is None or wanted in (person.get("export_types") or [])

    assert all(matches(p, None) for p in people)
    assert not any(matches(p, "blood-relatives") for p in people)


def test_session_payloads_stamp_and_pass_through_without_recomputation(tmp_path):
    """Unit-level shape check on the session itself, independent of HTTP:
    the compact and detail payloads both copy the index list verbatim."""
    index_path = _export(tmp_path, stamp=True)
    session = ReviewSession.load(index_path)
    by_id = {p["id"]: p for p in session.people}
    for compact in session.people_payload(None)["people"]:
        assert compact["export_types"] == by_id[compact["id"]]["export_types"]
        assert session.person_payload(compact["id"])["export_types"] == compact["export_types"]
