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
