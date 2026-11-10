import logging
from pathlib import Path

import networkx as nx

from odessa_tool.graph import PersonGraph
from odessa_tool.graph_export import export_dot, export_graphml, render_png
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()
LOGGER = logging.getLogger("test")


def _sample_graph() -> PersonGraph:
    g = PersonGraph()
    a = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 1)
    ev = Evidence(document_url="u1", search_name="", category="", snippet_text="s", pattern_name="p")
    g.add_relationship(Relationship("parent-child", b.id, a.id, 0.9, ev))
    return g


def test_export_graphml_includes_all_people_and_relationships(tmp_path: Path):
    graph = _sample_graph()
    out_path = tmp_path / "graph.graphml"
    export_graphml(graph, out_path)

    loaded = nx.read_graphml(out_path)
    assert loaded.number_of_nodes() == 2
    assert loaded.number_of_edges() == 1
    labels = {data["label"] for _, data in loaded.nodes(data=True)}
    assert labels == {"Karl Stumpp", "Sterbweiderich Stumpp"}


def test_export_graphml_carries_the_stable_id_additively(tmp_path: Path):
    """D150: every node carries the path-independent content id beside
    its in-run P<n> node id, without changing the existing label/vital
    attributes."""
    graph = _sample_graph()
    out_path = tmp_path / "graph.graphml"
    export_graphml(graph, out_path)

    loaded = nx.read_graphml(out_path)
    for person in graph.people():
        data = loaded.nodes[person.id]
        assert data["stable_id"] == graph.person_stable_id(person)
        assert len(data["stable_id"]) == 40
        assert data["label"] == person.display_name()

    # The stable id is content-derived, not the P<n> handle: the two
    # same-surname people have distinct ids here, and neither equals its
    # node id.
    ids = {loaded.nodes[p.id]["stable_id"] for p in graph.people()}
    assert len(ids) == 2
    assert ids.isdisjoint({p.id for p in graph.people()})


def test_export_dot_writes_a_file(tmp_path: Path):
    graph = _sample_graph()
    out_path = tmp_path / "graph.dot"
    export_dot(graph, out_path)
    content = out_path.read_text(encoding="utf-8")
    assert "digraph" in content
    assert "Karl Stumpp" in content or "P1" in content  # pydot vs manual writer label format


def test_render_png_never_raises_and_returns_bool(tmp_path: Path):
    graph = _sample_graph()
    out_path = tmp_path / "graph.png"
    result = render_png(graph, out_path, LOGGER)
    assert isinstance(result, bool)
    if result:
        assert out_path.exists()


def test_export_graphml_tolerates_a_relationship_to_an_unknown_person(tmp_path: Path):
    """Negative path: a relationship naming a person id with no Person
    record still exports (a bare node, honest absence of attributes) --
    the stable-id lookup must not turn that tolerated shape into a
    crash."""
    graph = PersonGraph()
    a = graph.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    ev = Evidence(document_url="u1", search_name="", category="", snippet_text="s", pattern_name="p")
    graph.add_relationship(Relationship("parent-child", "PX", a.id, 0.9, ev))

    out_path = tmp_path / "dangling.graphml"
    export_graphml(graph, out_path)

    loaded = nx.read_graphml(out_path)
    assert loaded.nodes[a.id]["stable_id"] == graph.person_stable_id(a)
    assert "stable_id" not in loaded.nodes["PX"]
