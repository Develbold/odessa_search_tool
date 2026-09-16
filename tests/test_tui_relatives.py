"""The status block reports relatives, not connected-component size.

``connected_people`` answers "is there any chain of any length back to
the subject", which after a deep crawl is most of the corpus (89% of a
real 47,979-person run). The count shown is bounded by the same
``--max-generations`` the crawl itself is bounded by.
"""

from __future__ import annotations

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.tui import CrawlState, render


def _rel(rel_type: str, person_a: str, person_b: str) -> Relationship:
    return Relationship(
        type=rel_type,
        person_a=person_a,
        person_b=person_b,
        confidence=0.9,
        evidence=Evidence(
            document_url="https://example.invalid/sheet.txt",
            search_name="test",
            category="",
            snippet_text="",
            pattern_name="test",
        ),
    )


def _state_with_a_small_family() -> CrawlState:
    graph = PersonGraph()
    table = load_variant_table()
    root = graph.get_or_create_person("Lydia", "Steinmark", table, 0)
    graph.set_generation_root(root.id)
    husband = graph.get_or_create_person("Gottlieb", "Tannberg", table, 1)
    father = graph.get_or_create_person("Jakob", "Steinmark", table, 1)
    graph.add_relationship(_rel("spouse", root.id, husband.id))
    graph.add_relationship(_rel("parent-child", father.id, root.id))
    graph.get_or_create_person("Daniel", "Ahrensfeld", table, 1)  # same-named stranger

    return CrawlState(
        root_name=root.display_name(),
        root_id=root.id,
        graph=graph,
        variant_table=table,
        max_tree_search_depth=10,
        max_generations=5,
    )


def test_counts_returns_people_found_and_relatives():
    state = _state_with_a_small_family()
    assert state.counts() == (4, 3), "the unlinked stranger is not a relative"


def test_counts_respects_the_generation_cap():
    state = _state_with_a_small_family()
    state.max_generations = 0
    assert state.counts() == (4, 2), "the father is one generation past a cap of 0"


def test_render_labels_the_count_as_relatives():
    line = render(_state_with_a_small_family(), width=100)
    assert "3 relatives of Lydia Steinmark" in line
    assert "linked to" not in line, "the old connected-component wording is gone"


def test_render_shows_the_tree_search_depth_denominator():
    state = _state_with_a_small_family()
    state.current = ("Jakob", "Steinmark", 1)
    assert "depth 1 / 10" in render(state, width=100)
