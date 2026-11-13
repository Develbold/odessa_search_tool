"""M052/S06 T01: the review index's additive per-person ``export_types``.

The export step stamps, for every person, the canonical-order list of the
six GEDCOM scopes whose resolver set contains that person.  The field is
strictly opt-in: ``export_type_ids=None`` writes it nowhere, so a
review-only consumer or a pre-S06 index reader sees the old shape
unchanged.  Membership itself is resolved by the CLI (and pinned by the
GEDCOM scope tests); these tests pin only the index stamping contract --
canonical order, every-member lists, disconnected people, and honest
absence.

Graphs are hand-built through the real PersonGraph API against synthetic
pool names only (the always-on fixture-shape audit enforces this).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from odessa_tool import cli
from odessa_tool.cli import _review_export_type_ids
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import EXPORT_TYPE_ORDER, export_review

VARIANTS = load_variant_table()

SUBJECT = {"subject_given": "Wilhelm", "subject_surname": "Gruneberg"}


def _build_graph() -> PersonGraph:
    """Subject + spouse + child (linked), plus a disconnected same-named
    person whose document never linked back (the INV-03 shape)."""
    graph = PersonGraph()
    wilhelm = graph.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    anna = graph.get_or_create_person("Anna", "Gruneberg", VARIANTS, 0)
    jakob = graph.get_or_create_person("Jakob", "Brauer", VARIANTS, 1)
    elisabeth = graph.get_or_create_person("Elisabeth", "Brauer", VARIANTS, 3)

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
    """Explicit scope sets, ordered as the CLI emits them, chosen so every
    interesting membership shape appears: a person in all six, a person in
    a non-contiguous subset (blood-relatives + kinship, not all), and a
    disconnected person in only ``full``."""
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


def _export(graph: PersonGraph, root: Path, **kwargs):
    index_path = root / "subject_review.json"
    export_review(
        graph, {}, {},
        index_path,
        root / "subject_review_documents",
        **SUBJECT,
        review_graphs_dir=None,
        linked_ids=kwargs.pop("linked_ids", None),
        **kwargs,
    )
    return json.loads(index_path.read_text(encoding="utf-8"))


def _person(index: dict, person_id: str) -> dict:
    return next(p for p in index["people"] if p["id"] == person_id)


def test_every_person_carries_its_canonical_membership_list(tmp_path: Path):
    graph = _build_graph()
    index = _export(graph, tmp_path, export_type_ids=_scopes(graph))

    # P1 is in every scope: the full canonical order, not alphabetical.
    assert _person(index, "P1")["export_types"] == list(EXPORT_TYPE_ORDER)
    assert EXPORT_TYPE_ORDER == (
        "full",
        "linked",
        "blood-relatives",
        "blood-spouse-parents",
        "blood-spouse-parents-closure",
        "kinship",
    )

    # P3 is in blood-relatives AND kinship (plus linked and the closure
    # scopes) but not blood-spouse-parents: both requested memberships
    # appear, still in canonical order.
    assert _person(index, "P3")["export_types"] == [
        "full",
        "linked",
        "blood-relatives",
        "blood-spouse-parents-closure",
        "kinship",
    ]


def test_disconnected_person_has_only_full(tmp_path: Path):
    graph = _build_graph()
    index = _export(graph, tmp_path, export_type_ids=_scopes(graph))

    assert _person(index, "P4")["export_types"] == ["full"]


def test_none_writes_no_field_at_all(tmp_path: Path):
    graph = _build_graph()
    index = _export(graph, tmp_path)

    assert index["people"], "fixture must produce people"
    for person in index["people"]:
        assert "export_types" not in person


def test_old_index_without_the_field_remains_valid(tmp_path: Path):
    """An index written by a pre-S06 exporter (no export_types key) still
    loads and reads: the field is additive, never required."""
    graph = _build_graph()
    index = _export(graph, tmp_path)
    for person in index["people"]:
        assert person.get("export_types") is None

    index_path = tmp_path / "subject_review.json"
    reloaded = json.loads(index_path.read_text(encoding="utf-8"))
    assert [p["id"] for p in reloaded["people"]] == ["P1", "P2", "P3", "P4"]
    # A consumer that mirrors the explorer's predicate sees an empty list.
    assert [
        p["id"] for p in reloaded["people"]
        if "blood-relatives" in (p.get("export_types") or [])
    ] == []


def test_cli_resolves_all_six_scopes_without_minting_people():
    """The CLI computes the six sets for every review export (not only
    when a GEDCOM file is written), keyed in canonical order, and the
    read-only resolvers add nobody to the graph."""
    graph = _build_graph()
    before = {p.id for p in graph.people()}
    config = CrawlConfig(given_name="Wilhelm", surname="Gruneberg")

    ids = _review_export_type_ids(graph, "P1", config)

    assert list(ids) == list(EXPORT_TYPE_ORDER)
    assert ids["full"] == frozenset(before)
    assert ids["linked"] == frozenset({"P1", "P2", "P3"})
    for name, members in ids.items():
        assert members <= ids["full"], name
    assert {p.id for p in graph.people()} == before


def test_cli_main_stamps_export_types_on_a_review_only_run(tmp_path: Path, monkeypatch):
    """The real CLI export leg (crawl stubbed) stamps the field on a
    ``--formats review`` run, where no GEDCOM file is written at all."""
    graph = _build_graph()
    monkeypatch.setattr(cli, "run_crawl", lambda *args, **kwargs: graph)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)
    monkeypatch.setattr(cli, "setup_logging", lambda *a, **k: logging.getLogger("odessa.test"))

    exit_code = cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--formats", "review", "--yes",
    ])
    assert exit_code == 0

    index = json.loads(
        (tmp_path / "GruneWoltdamm_Wilhelm_review.json").read_text(encoding="utf-8")
    )
    people = {p["id"]: p for p in index["people"]}
    assert people["P1"]["export_types"] == list(EXPORT_TYPE_ORDER)
    assert people["P4"]["export_types"] == ["full"]
    for person in index["people"]:
        assert "full" in person["export_types"]


def test_membership_is_not_fabricated_from_other_fields(tmp_path: Path):
    """``linked_gedcom`` (S03) and ``export_types`` are independent: a
    linked person with no matching type in the provided mapping carries no
    invented ``linked`` entry, and unknown type names never serialize."""
    graph = _build_graph()
    index = _export(
        graph,
        tmp_path,
        linked_ids=frozenset({"P1", "P2", "P3"}),
        export_type_ids={
            "full": frozenset({"P1", "P2", "P3", "P4"}),
            "not-a-real-export-type": frozenset({"P1", "P2"}),
        },
    )

    assert _person(index, "P1")["export_types"] == ["full"]
    assert _person(index, "P1")["linked_gedcom"] is True
    assert _person(index, "P4")["export_types"] == ["full"]
    assert _person(index, "P4")["linked_gedcom"] is False
