"""On-demand review-family rendering: index parity and output shape.

The review explorer no longer reads an export-time SVG store. It rebuilds
the one-hop family from the review index and renders it with the same
matplotlib body. These tests pin the two things that could drift silently:
the index-side family must match ``graph_export.immediate_family`` for the
same graph, and the rendered bytes must be a real clickable SVG.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from odessa_tool.graph import PersonGraph
from odessa_tool.graph_export import immediate_family
from odessa_tool.models import Evidence, FactSource, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import export_review
from odessa_tool.review_graph_render import (
    NoFamilyEdges,
    has_family_edges,
    immediate_family_from_index,
    render_person_svg_bytes,
)

URL = "https://example.invalid/docs/family-sheet.txt"
TEXT = "husband: Gruneberg Wilhelm; wife: Gruneberg Anna; child: Gruneberg Heinrich\n"
VARIANTS = load_variant_table()


def _build_graph() -> PersonGraph:
    graph = PersonGraph()
    wilhelm = graph.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    anna = graph.get_or_create_person("Anna", "Gruneberg", VARIANTS, 0)
    heinrich = graph.get_or_create_person("Heinrich", "Gruneberg", VARIANTS, 1)
    lonely = graph.get_or_create_person("Elisabeth", "Brauer", VARIANTS, 2)
    graph.merge_person_attrs(
        wilhelm.id,
        birth_year="1895",
        birth_place="Waldheim",
        sex="M",
        sources=["family sheet"],
        fact_sources={"birth_year": FactSource(URL, "15 Dec 1895")},
    )
    graph.merge_person_attrs(
        anna.id,
        birth_year="1897",
        death_year="1942",
        sex="F",
    )
    for rel in (
        Relationship(
            type="spouse", person_a=wilhelm.id, person_b=anna.id,
            confidence=0.9,
            evidence=Evidence(
                document_url=URL, search_name="Wilhelm Gruneberg",
                category="", snippet_text="wife: Anna", pattern_name="spouse_row",
            ),
        ),
        Relationship(
            type="parent-child", person_a=wilhelm.id, person_b=heinrich.id,
            confidence=0.8,
            evidence=Evidence(
                document_url=URL, search_name="Wilhelm Gruneberg",
                category="", snippet_text="child: Heinrich",
                pattern_name="child_row",
            ),
        ),
        Relationship(
            type="parent-child", person_a=anna.id, person_b=heinrich.id,
            confidence=0.8,
            evidence=Evidence(
                document_url=URL, search_name="Anna Gruneberg",
                category="", snippet_text="child: Heinrich",
                pattern_name="child_row",
            ),
        ),
    ):
        graph.add_relationship(rel)
    graph.set_generation_root(wilhelm.id)
    return graph


def _edge_set(flat) -> set:
    """Edges as (u, v, sorted-attrs), ignoring the MultiDiGraph parallel-edge
    key (index relationship order is sorted; the exporter's is graph order)."""
    return {
        (u, v, tuple(sorted(data.items())))
        for u, v, _key, data in flat.edges(keys=True, data=True)
    }


def test_index_family_matches_exporter_family(tmp_path: Path):
    graph = _build_graph()
    index_path = tmp_path / "review.json"
    export_review(
        graph, {URL: TEXT}, {}, index_path, tmp_path / "docs",
        subject_given="Wilhelm", subject_surname="Gruneberg",
        review_graphs_dir=None, linked_ids=None,
    )
    index = json.loads(index_path.read_text(encoding="utf-8"))
    assert "graphs_dir" not in index

    wilhelm_id = next(p for p in graph.people() if p.primary_given == "Wilhelm").id
    anna_id = next(p for p in graph.people() if p.primary_given == "Anna").id
    endpoint_ids = {
        endpoint
        for rel in index["relationships"]
        for endpoint in (rel["person_a"], rel["person_b"])
    }
    assert endpoint_ids, "fixture must contain family edges"

    # Parity holds for EVERY family-edged person, not just the subject:
    # the child sheet is the one that exercises the parents' spouse edge
    # (both endpoints inside the child's one-hop family).
    for person_id in sorted(endpoint_ids):
        expected = immediate_family(graph, person_id)
        actual = immediate_family_from_index(index, person_id)

        assert set(actual.nodes) == set(expected.nodes), person_id
        for node in expected.nodes:
            assert dict(actual.nodes[node]) == dict(expected.nodes[node]), (
                person_id, node,
            )
        assert _edge_set(actual) == _edge_set(expected), person_id
        assert actual.number_of_edges() == expected.number_of_edges(), person_id

    # The child's one-hop family is both parents plus the child, and keeps
    # the parents' own spouse edge -- the rule a subject-only check never
    # reaches.
    heinrich = next(p for p in graph.people() if p.primary_given == "Heinrich").id
    child_family = immediate_family_from_index(index, heinrich)
    assert set(child_family.nodes) == {wilhelm_id, anna_id, heinrich}
    assert {(u, v) for u, v, *_ in child_family.edges(keys=True, data=True)} == {
        (wilhelm_id, anna_id),
        (wilhelm_id, heinrich),
        (anna_id, heinrich),
    }


def test_no_family_edges_is_an_honest_absence(tmp_path: Path):
    graph = _build_graph()
    index_path = tmp_path / "review.json"
    export_review(
        graph, {URL: TEXT}, {}, index_path, tmp_path / "docs",
        subject_given="Wilhelm", subject_surname="Gruneberg",
        review_graphs_dir=None, linked_ids=None,
    )
    index = json.loads(index_path.read_text(encoding="utf-8"))
    lonely = next(p for p in graph.people() if p.primary_given == "Elisabeth").id

    assert not has_family_edges(index, lonely)
    with pytest.raises(NoFamilyEdges):
        immediate_family_from_index(index, lonely)
    with pytest.raises(NoFamilyEdges):
        render_person_svg_bytes(index, lonely)


def test_rendered_bytes_are_a_clickable_svg(tmp_path: Path):
    graph = _build_graph()
    index_path = tmp_path / "review.json"
    export_review(
        graph, {URL: TEXT}, {}, index_path, tmp_path / "docs",
        subject_given="Wilhelm", subject_surname="Gruneberg",
        review_graphs_dir=None, linked_ids=None,
    )
    index = json.loads(index_path.read_text(encoding="utf-8"))
    subject = next(p for p in graph.people() if p.primary_given == "Wilhelm").id

    body = render_person_svg_bytes(index, subject)
    assert body.startswith(b"<?xml")
    assert b"<svg" in body
    assert f'xlink:href="/?person={subject}"'.encode() in body
    # Hover CSS is stamped by the shared render body.
    assert b"family-graph" in body
