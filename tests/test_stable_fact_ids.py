"""Pin the stable fact-id contract of the review index (M048/S04, D151).

``fact_id`` embeds the in-run ``P<n>`` handle and therefore recycles when a
re-crawl renumbers people (D150).  The index now also exports an additive
``stable_fact_id`` per reviewable fact, built from the path-independent
person stable ids, so a consumer can name a fact across crawls without
changing the existing in-run fact ids.

The promises pinned here:

(a) every person entry carries ``stable_id`` == ``PersonGraph.person_stable_id``;
(b) every person/relationship/marriage/warning fact carries a
    ``stable_fact_id`` in the documented shape;
(c) two graphs that meet the same people in opposite creation orders emit
    identical ``stable_fact_id`` sets while ``P<n>`` (and therefore
    ``fact_id``) may differ;
(d) ``review_verdicts.stable_fact_id_for_fact`` reads an exported
    ``stable_fact_id`` from either a dict or a ``FactEntry``-shaped object,
    re-derives person/warning ids from an owner ``stable_id`` when the
    explicit field is absent, and answers "" (never a match) for a legacy
    entry that carries neither;
(e) every pre-existing fact id stays unchanged (the index schema is 2
    since M065/S02, D193 -- an additive per-person ``statements`` list;
    the fact ids this file pins are unaffected).

Synthetic names and invented dates only (INV-05); every name is drawn from
``scripts/scan_personal_data.py``'s committed synthetic pool.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import export_review
from odessa_tool.review_verdicts import stable_fact_id_for_fact

URL_FAMILY = "https://example.invalid/docs/stable-family.txt"
SUBJECT = {"subject_given": "Wilhelm", "subject_surname": "Gruneberg"}

VARIANTS = load_variant_table()


@dataclass
class _FactEntry:
    """The duck-typed shape review_harness.FactEntry exposes."""

    fact_id: str
    kind: str
    entry: dict
    owner: dict


def _build_graph(reverse: bool = False) -> PersonGraph:
    """The same people/facts, created in either order.

    Reversing creation order renumbers every ``P<n>`` while leaving the
    content (and therefore every stable id) untouched.
    """
    g = PersonGraph()
    if reverse:
        elisabeth = g.get_or_create_person("Elisabeth", "Brauer", VARIANTS, 3)
        jakob = g.get_or_create_person("Jakob", "Brauer", VARIANTS, 1)
        anna = g.get_or_create_person("Anna", "Gruneberg", VARIANTS, 0)
        wilhelm = g.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    else:
        wilhelm = g.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
        anna = g.get_or_create_person("Anna", "Gruneberg", VARIANTS, 0)
        jakob = g.get_or_create_person("Jakob", "Brauer", VARIANTS, 1)
        elisabeth = g.get_or_create_person("Elisabeth", "Brauer", VARIANTS, 3)

    g.merge_person_attrs(
        wilhelm.id,
        birth_year="1891",
        birth_place="Sarata",
        death_year="1958",
        fact_sources={
            "birth_year": FactSource(URL_FAMILY, "b. 1891"),
            "birth_place": FactSource(URL_FAMILY, "b. 1891 Sarata"),
        },
    )
    g.merge_person_attrs(
        anna.id,
        birth_year="1868",
        birth_place="Sarata",
        sex="F",
        fact_sources={"sex": FactSource(URL_FAMILY, "wife: Anna Gruneberg")},
    )
    g.merge_person_attrs(jakob.id, birth_year="1890", birth_place="Sarata")
    g.merge_person_attrs(
        elisabeth.id,
        notes=["Same-named person never linked back to the subject -- verify separately."],
    )

    g.add_relationship(
        Relationship(
            type="parent-child",
            person_a=wilhelm.id,
            person_b=jakob.id,
            confidence=0.9,
            evidence=Evidence(
                document_url=URL_FAMILY,
                search_name="Wilhelm Gruneberg",
                category="Family Histories",
                snippet_text="child row: Jakob Brauer",
                pattern_name="child_row",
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
        "1890",
        "Sarata",
        fact_sources={
            "marriage_year": FactSource(URL_FAMILY, "married 1890"),
            "marriage_place": FactSource(URL_FAMILY, "at Sarata"),
        },
    )
    g.set_generation_root(wilhelm.id)
    return g


def _export(graph: PersonGraph, root: Path) -> dict:
    root.mkdir()
    index_path = root / "subject_review.json"
    export_review(
        graph, {URL_FAMILY: "family sheet text\n"}, {},
        index_path, root / "subject_review_documents",
        **SUBJECT,
        review_graphs_dir=None,
        linked_ids=None,
    )
    return json.loads(index_path.read_text(encoding="utf-8"))


def _person(index: dict, stable_id: str) -> dict:
    return next(p for p in index["people"] if p["stable_id"] == stable_id)


def _stable_fact_ids(index: dict) -> set[str]:
    ids: set[str] = set()
    for person in index["people"]:
        ids.update(f["stable_fact_id"] for f in person["facts"])
        ids.update(w["stable_fact_id"] for w in person["warnings"])
    ids.update(rel["stable_fact_id"] for rel in index["relationships"])
    for marriage in index["marriages"]:
        ids.update(f["stable_fact_id"] for f in marriage["facts"])
    return ids


def test_person_entry_carries_the_graph_stable_id(tmp_path: Path):
    graph = _build_graph()
    index = _export(graph, tmp_path / "run")
    assert index["schema_version"] == 2  # M065/S02 (D193): additive statements
    for person in graph.people():
        entry = _person(index, graph.person_stable_id(person))
        assert entry["id"] == person.id
        assert entry["stable_id"] == graph.person_stable_id(person)
        assert len(entry["stable_id"]) == 40


def test_person_fact_stable_fact_id_uses_the_stable_person_id(tmp_path: Path):
    graph = _build_graph()
    index = _export(graph, tmp_path / "run")
    wilhelm = graph.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    stable_id = graph.person_stable_id(wilhelm)
    person = _person(index, stable_id)
    by_field = {f["field"]: f for f in person["facts"]}
    for field, fact in by_field.items():
        assert fact["fact_id"] == f"{wilhelm.id}/{field}"  # in-run handle unchanged
        assert fact["stable_fact_id"] == f"{stable_id}/{field}"
        assert fact["stable_fact_id"] != fact["fact_id"]
        assert fact["stable_fact_id"].endswith(f"/{field}")


def test_relationship_stable_fact_id_uses_both_stable_ids(tmp_path: Path):
    graph = _build_graph()
    index = _export(graph, tmp_path / "run")
    wilhelm = graph.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    jakob = graph.get_or_create_person("Jakob", "Brauer", VARIANTS, 1)
    rel = next(r for r in index["relationships"] if r["type"] == "parent-child")
    digest = hashlib.sha1(f"{URL_FAMILY}|child_row".encode()).hexdigest()[:12]
    assert rel["fact_id"] == f"rel/parent-child/{wilhelm.id}/{jakob.id}/{digest}"
    assert rel["stable_fact_id"] == (
        f"rel/parent-child/{graph.person_stable_id(wilhelm)}/"
        f"{graph.person_stable_id(jakob)}/{digest}"
    )
    # The endpoint-independent evidence digest is the same in both ids.
    assert rel["stable_fact_id"].endswith(digest)
    assert rel["stable_fact_id"] != rel["fact_id"]


def test_marriage_stable_fact_id_uses_both_stable_ids(tmp_path: Path):
    graph = _build_graph()
    index = _export(graph, tmp_path / "run")
    wilhelm = graph.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    anna = graph.get_or_create_person("Anna", "Gruneberg", VARIANTS, 0)
    marriage = index["marriages"][0]
    stable_by_pid = {
        wilhelm.id: graph.person_stable_id(wilhelm),
        anna.id: graph.person_stable_id(anna),
    }
    # recorded_marriages sorts the P<n> pair for the in-run fact id; the
    # stable facts use the independently sorted stable pair so a re-crawl
    # that renumbers the endpoints cannot flip the cross-crawl id.
    assert [marriage["person_a"], marriage["person_b"]] == sorted(
        [wilhelm.id, anna.id]
    )
    stable_a, stable_b = sorted(stable_by_pid.values())
    for fact in marriage["facts"]:
        assert fact["stable_fact_id"] == (
            f"marriage/{stable_a}/{stable_b}/{fact['field']}"
        )
        assert fact["stable_fact_id"] != fact["fact_id"]


def test_warning_stable_fact_id_is_rekeyed_on_the_stable_id(tmp_path: Path):
    graph = _build_graph()
    index = _export(graph, tmp_path / "run")
    elisabeth = graph.get_or_create_person("Elisabeth", "Brauer", VARIANTS, 3)
    stable_id = graph.person_stable_id(elisabeth)
    person = _person(index, stable_id)
    warning = person["warnings"][0]
    note = warning["text"]
    legacy_digest = hashlib.sha1(
        f"{elisabeth.id}\x00{note}".encode("utf-8")
    ).hexdigest()[:12]
    stable_digest = hashlib.sha1(
        f"{stable_id}\x00{note}".encode("utf-8")
    ).hexdigest()[:12]
    assert warning["fact_id"] == f"warn/{elisabeth.id}/{legacy_digest}"
    assert warning["stable_fact_id"] == f"warn/{stable_id}/{stable_digest}"
    assert warning["stable_fact_id"] != warning["fact_id"]


def test_two_creation_orders_emit_identical_stable_fact_ids(tmp_path: Path):
    forward = _build_graph(reverse=False)
    reverse = _build_graph(reverse=True)
    forward_index = _export(forward, tmp_path / "forward")
    reverse_index = _export(reverse, tmp_path / "reverse")

    forward_wilhelm = _person(
        forward_index, forward.person_stable_id(forward.get_or_create_person(
            "Wilhelm", "Gruneberg", VARIANTS, 0
        ))
    )
    reverse_wilhelm = _person(
        reverse_index, reverse.person_stable_id(reverse.get_or_create_person(
            "Wilhelm", "Gruneberg", VARIANTS, 0
        ))
    )
    # P<n> differs under the two orders -- that is the reason for the stable id.
    assert forward_wilhelm["id"] != reverse_wilhelm["id"]
    assert forward_wilhelm["stable_id"] == reverse_wilhelm["stable_id"]

    # Every fact's stable id is identical regardless of creation order.
    assert _stable_fact_ids(forward_index) == _stable_fact_ids(reverse_index)


def test_stable_fact_id_for_fact_reads_dict_and_factentry_shapes(tmp_path: Path):
    graph = _build_graph()
    index = _export(graph, tmp_path / "run")
    wilhelm = graph.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    person = _person(index, graph.person_stable_id(wilhelm))
    fact = next(f for f in person["facts"] if f["field"] == "birth_year")

    assert stable_fact_id_for_fact({"kind": "person", "entry": fact}) == fact["stable_fact_id"]
    entry = _FactEntry(fact_id=fact["fact_id"], kind="person", entry=fact, owner=person)
    assert stable_fact_id_for_fact(entry) == fact["stable_fact_id"]

    rel = index["relationships"][0]
    assert (
        stable_fact_id_for_fact({"kind": "relationship", "entry": rel})
        == rel["stable_fact_id"]
    )


def test_stable_fact_id_for_fact_derives_only_from_an_owner_stable_id():
    # A legacy person fact entry predates the explicit field: the owner's
    # stable_id is enough to rebuild the documented shape.
    owner = {"id": "P1", "stable_id": "a" * 40}
    entry = {"field": "birth_year", "fact_id": "P1/birth_year"}
    assert stable_fact_id_for_fact(
        {"kind": "person", "entry": entry, "owner": owner}
    ) == f"{'a' * 40}/birth_year"

    # A legacy warning entry, likewise.
    text = "withheld edge"
    digest = hashlib.sha1(f"{'a' * 40}\x00{text}".encode("utf-8")).hexdigest()[:12]
    assert stable_fact_id_for_fact({
        "kind": "warning",
        "entry": {"fact_id": "warn/P1/x", "text": text},
        "owner": owner,
    }) == f"warn/{'a' * 40}/{digest}"


def test_stable_fact_id_for_fact_refuses_entries_that_lack_it():
    # Legacy relationship/marriage/person entries with neither field answer
    # "" -- a value no stored record can match, never a fabricated binding.
    assert stable_fact_id_for_fact({
        "kind": "relationship",
        "entry": {"fact_id": "rel/parent-child/P1/P2/deadbeef"},
    }) == ""
    assert stable_fact_id_for_fact({
        "kind": "marriage",
        "entry": {"fact_id": "marriage/P1/P2/marriage_year", "field": "marriage_year"},
    }) == ""
    assert stable_fact_id_for_fact({
        "kind": "person",
        "entry": {"fact_id": "P1/birth_year", "field": "birth_year"},
    }) == ""
    assert stable_fact_id_for_fact({"kind": "unknown", "entry": {}}) == ""
    assert stable_fact_id_for_fact(None) == ""
