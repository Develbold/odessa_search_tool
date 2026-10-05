"""Tests for the per-person immediate-family subgraph and PNG renderer
(M007 T01): exact one-hop selection, the full edge set among the
selected nodes, parent-child direction preserved into the subgraph,
node attrs mirroring _flatten_graph, the small-graph renderer's
best-effort never-raise contract, and the subject-only shape that
T02's review export records as an honest absent entry.

Graphs are hand-built through the real PersonGraph API
(get_or_create_person + add_relationship) against the committed
synthetic pool only -- the always-on fixture-shape audit enforces it."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

import pytest

from odessa_tool.graph import PersonGraph
from odessa_tool.graph_export import _small_png_figsize, immediate_family, render_person_png
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()
LOGGER = logging.getLogger("test")

URL = "https://example.invalid/docs/family-sheet.txt"


def _edge(graph: PersonGraph, rel_type: str, person_a: str, person_b: str) -> None:
    ev = Evidence(document_url=URL, search_name="", category="", snippet_text="s", pattern_name="p")
    graph.add_relationship(Relationship(rel_type, person_a, person_b, 0.9, ev))


def _family_graph() -> tuple[PersonGraph, dict[str, str]]:
    """Three generations around subject Konrad Steinmark, seeded with
    one relative at every distance the exact one-hop rule must exclude:
    grandparents, an uncle, a niece, the spouse's parents, a
    grandchild."""
    g = PersonGraph()
    ids = {}
    for given, surname in (
        ("Otto", "Steinmark"), ("Rosine", "Steinmark"),  # subject's grandparents
        ("Adam", "Steinmark"), ("Berta", "Steinmark"),  # subject's parents
        ("Daniel", "Steinmark"),  # subject's uncle (Adam's sibling)
        ("Konrad", "Steinmark"), ("Lina", "Steinmark"),  # subject + sister
        ("Emma", "Falk"),  # subject's spouse
        ("Georg", "Falk"), ("Sophie", "Falk"),  # spouse's parents
        ("Paul", "Steinmark"),  # subject's child
        ("Eva", "Steinmark"),  # subject's grandchild (Paul's daughter)
        ("Ida", "Steinmark"),  # subject's niece (Daniel's daughter)
    ):
        ids[given] = g.get_or_create_person(given, surname, VARIANTS, 1).id

    _edge(g, "parent-child", ids["Otto"], ids["Adam"])
    _edge(g, "parent-child", ids["Rosine"], ids["Adam"])
    _edge(g, "parent-child", ids["Otto"], ids["Daniel"])
    _edge(g, "parent-child", ids["Rosine"], ids["Daniel"])
    _edge(g, "sibling", ids["Adam"], ids["Daniel"])
    _edge(g, "parent-child", ids["Daniel"], ids["Ida"])
    _edge(g, "spouse", ids["Adam"], ids["Berta"])
    _edge(g, "parent-child", ids["Adam"], ids["Konrad"])
    _edge(g, "parent-child", ids["Berta"], ids["Konrad"])
    _edge(g, "parent-child", ids["Adam"], ids["Lina"])
    _edge(g, "parent-child", ids["Berta"], ids["Lina"])
    _edge(g, "sibling", ids["Konrad"], ids["Lina"])
    _edge(g, "parent-child", ids["Georg"], ids["Emma"])
    _edge(g, "parent-child", ids["Sophie"], ids["Emma"])
    _edge(g, "spouse", ids["Georg"], ids["Sophie"])
    _edge(g, "spouse", ids["Konrad"], ids["Emma"])
    _edge(g, "parent-child", ids["Konrad"], ids["Paul"])
    _edge(g, "parent-child", ids["Emma"], ids["Paul"])
    _edge(g, "parent-child", ids["Paul"], ids["Eva"])
    return g, ids


# ---------------------------------------------------------------- selection


def test_immediate_family_selects_the_exact_one_hop():
    g, ids = _family_graph()
    sub = immediate_family(g, ids["Konrad"])
    assert set(sub.nodes) == {ids[n] for n in ("Konrad", "Adam", "Berta", "Lina", "Emma", "Paul")}
    # Two hops up (grandparents), a lateral beyond the sibling tier
    # (uncle), a lateral's child (niece), two hops down (grandchild),
    # and the spouse's parents are all excluded.
    for excluded in ("Otto", "Rosine", "Daniel", "Ida", "Eva", "Georg", "Sophie"):
        assert ids[excluded] not in sub.nodes


def test_immediate_family_includes_every_edge_between_selected_nodes():
    g, ids = _family_graph()
    sub = immediate_family(g, ids["Konrad"])
    # spouse: parents' marriage + subject's own marriage
    assert sub.has_edge(ids["Adam"], ids["Berta"])
    assert sub.has_edge(ids["Konrad"], ids["Emma"])
    # sibling among selected nodes
    assert sub.has_edge(ids["Konrad"], ids["Lina"])
    # parent-child: both parents of subject, sister, and child
    for a, b in (("Adam", "Konrad"), ("Berta", "Konrad"), ("Adam", "Lina"),
                 ("Berta", "Lina"), ("Konrad", "Paul"), ("Emma", "Paul")):
        assert sub.has_edge(ids[a], ids[b])
    assert sub.number_of_edges() == 9
    # edge attrs carry the flattened primitive shape, so the renderers
    # can label them without touching dataclasses
    data = sub.get_edge_data(ids["Adam"], ids["Konrad"])[0]
    assert data["type"] == "parent-child"
    assert data["confidence"] == 0.9


def test_immediate_family_preserves_parent_child_direction():
    g, ids = _family_graph()
    sub = immediate_family(g, ids["Konrad"])
    # parents point into the subject; children point away from them
    assert sub.has_edge(ids["Adam"], ids["Konrad"])
    assert not sub.has_edge(ids["Konrad"], ids["Adam"])
    assert sub.has_edge(ids["Konrad"], ids["Paul"])
    assert not sub.has_edge(ids["Paul"], ids["Konrad"])


def test_immediate_family_mirrors_flatten_graph_node_attrs():
    g, ids = _family_graph()
    konrad = g.get_person(ids["Konrad"])
    g.merge_person_attrs(konrad.id, sex="M", birth_year="1905", birth_place="Sarata")
    sub = immediate_family(g, ids["Konrad"])
    data = sub.nodes[ids["Konrad"]]
    assert data["label"] == "Konrad Steinmark"
    assert data["given_names"] == "Konrad"
    assert data["surnames"] == "Steinmark"
    assert data["sex"] == "M"
    assert data["birth_year"] == "1905"
    assert data["birth_place"] == "Sarata"
    assert data["death_year"] == ""
    assert data["depth_discovered"] == konrad.depth_discovered


def test_immediate_family_of_subject_without_family_is_subject_only():
    g = PersonGraph()
    loner = g.get_or_create_person("Bernhard", "Klein", VARIANTS, 0)
    sub = immediate_family(g, loner.id)
    assert set(sub.nodes) == {loner.id}
    assert sub.number_of_edges() == 0
    assert sub.nodes[loner.id]["label"] == "Bernhard Klein"


def test_relationship_to_person_without_a_record_is_a_bare_node():
    # _flatten_graph tolerates a relationship edge referencing a person id
    # that was never created as a Person (add_edge auto-creates a bare
    # node); immediate_family mirrors that so one bad edge cannot keep a
    # family's PNG from rendering.
    g = PersonGraph()
    konrad = g.get_or_create_person("Konrad", "Steinmark", VARIANTS, 0)
    g.add_relationship(Relationship("parent-child", "PX", konrad.id, 0.9, Evidence(
        document_url=URL, search_name="", category="", snippet_text="s", pattern_name="p")))
    sub = immediate_family(g, konrad.id)
    assert set(sub.nodes) == {konrad.id, "PX"}
    assert sub.nodes["PX"].get("label") is None  # bare node, no attrs to mirror


# ---------------------------------------------------------------- rendering


def _raise_forced(*args, **kwargs):
    raise RuntimeError("forced renderer failure")


def test_render_person_png_writes_png_bytes(tmp_path: Path):
    g, ids = _family_graph()
    out = tmp_path / "P3.png"
    result = render_person_png(g, ids["Konrad"], out, LOGGER)
    assert result is True
    assert out.read_bytes().startswith(b"\x89PNG")


def test_render_person_png_returns_false_and_writes_nothing_when_forced_to_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    g, ids = _family_graph()
    out = tmp_path / "P3.png"
    monkeypatch.setattr(shutil, "which", lambda name: None)  # force the matplotlib fallback path
    monkeypatch.setattr("matplotlib.pyplot.savefig", _raise_forced)
    with caplog.at_level(logging.WARNING, logger="test"):
        result = render_person_png(g, ids["Konrad"], out, LOGGER)
    assert result is False
    assert not out.exists()
    assert "PNG rendering unavailable" in caplog.text


@pytest.mark.skipif(shutil.which("dot") is None, reason="dot binary not installed")
def test_render_person_png_prefers_graphviz_when_dot_exists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    g, ids = _family_graph()
    out = tmp_path / "P3.png"
    # Even a broken matplotlib must not matter on the Graphviz-first
    # path: with dot present, the small subgraph renders without the
    # matplotlib fallback ever being reached.
    monkeypatch.setattr("matplotlib.pyplot.savefig", _raise_forced)
    result = render_person_png(g, ids["Konrad"], out, LOGGER)
    assert result is True
    assert out.read_bytes().startswith(b"\x89PNG")


def test_small_png_figsize_scales_with_node_count():
    widths = []
    heights = []
    for n in range(1, 16):
        width, height = _small_png_figsize(n)
        widths.append(width)
        heights.append(height)
    assert widths == sorted(widths)  # grows with the node count, never shrinks
    assert heights == sorted(heights)
    assert all(2 <= w <= 8 and 2 <= h <= 6 for w, h in zip(widths, heights))
    # clamped to the cap beyond the tuned 1-15 range: an unexpectedly
    # large subgraph renders compressed, never unbounded
    assert _small_png_figsize(30) == _small_png_figsize(100) == (8.0, 6.0)