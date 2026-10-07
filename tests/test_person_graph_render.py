"""Tests for the per-person immediate-family subgraph and PNG renderer
(M007 T01): exact one-hop selection, the full edge set among the
selected nodes, parent-child direction preserved into the subgraph,
node attrs mirroring _flatten_graph, the small-graph renderer's
best-effort never-raise contract, and the subject-only shape that
T02's review export records as an honest absent entry.

The renderer contract added by M007 T01 is also pinned here: one
canonical edge-label string shared by both renderers, aggregated per
unordered pair in the matplotlib fallback, a guarded dot header on the
per-person sheet only, and a zero-overlap layout measured on the real
painted geometry of every fixture family.

Graphs are hand-built through the real PersonGraph API
(get_or_create_person + add_relationship) against the committed
synthetic pool only -- the always-on fixture-shape audit enforces it."""

from __future__ import annotations

import itertools
import logging
import math
import re
import shutil
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import networkx as nx
import pytest

from odessa_tool.graph import PersonGraph
from odessa_tool.graph_export import (
    _aggregated_edge_labels,
    _edge_label,
    _person_family_figure,
    _person_graph_positions,
    _PERSON_NODE_SIZE,
    _set_dot_edge_labels,
    _set_dot_layout_guards,
    _small_png_figsize,
    _write_dot_manual,
    export_dot,
    immediate_family,
    render_person_png,
)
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


# ------------------------------------------------------------- edge labels


def test_edge_label_is_the_canonical_string_the_dot_path_writes(tmp_path: Path):
    """The extracted _edge_label and the DOT writer label identically:
    for every edge of a real fixture subgraph, the dot line
    _write_dot_manual emits carries exactly the _edge_label string
    (up to DOT quote-escaping)."""
    g, ids = _family_graph()
    sub = immediate_family(g, ids["Konrad"])
    dot_path = tmp_path / "family.dot"
    _write_dot_manual(sub, dot_path)
    dot_lines = set(dot_path.read_text(encoding="utf-8").splitlines())
    for u, v, _key, data in sub.edges(data=True, keys=True):
        escaped = _edge_label(data).replace('"', '\\"')
        assert f'  "{u}" -> "{v}" [label="{escaped}"];' in dot_lines
    # and the canonical shape itself
    assert _edge_label({"type": "spouse", "confidence": 0.9}) == "spouse (0.90)"
    assert _edge_label({}) == " (0.00)"  # a bare edge still renders an honest label


def test_aggregated_edge_labels_key_per_unordered_pair():
    """A MultiDiGraph can carry both directions between the same two
    people: the matplotlib fallback labels each unordered pair once,
    joining the per-edge labels with ' / ' instead of stacking them."""
    g = nx.MultiDiGraph()
    g.add_edge("B", "A", type="spouse", confidence=0.9)
    g.add_edge("A", "B", type="spouse", confidence=0.95)
    g.add_edge("A", "C", type="parent-child", confidence=0.8)
    assert _aggregated_edge_labels(g) == {
        ("A", "B"): "spouse (0.90) / spouse (0.95)",
        ("A", "C"): "parent-child (0.80)",
    }


def _edge_label_text_items(figure) -> list[str]:
    """The drawn texts that are edge labels: draw_networkx_edge_labels
    paints every label inside a bbox patch, node labels have none."""
    renderer = figure.canvas.get_renderer()
    texts = []
    for text in figure.axes[0].texts:
        if text.get_bbox_patch() is not None:
            text.get_window_extent(renderer)  # forces layout: the text is really painted
            texts.append(text.get_text())
    return texts


def test_matplotlib_fallback_labels_every_pair_like_the_dot_path():
    """On this machine there is no dot binary: the per-person sheet is
    produced by the matplotlib fallback, so the fixture family's edges
    must be labeled there with exactly the DOT path's strings."""
    g, ids = _family_graph()
    sub = immediate_family(g, ids["Konrad"])
    figure = _person_family_figure(sub)
    try:
        figure.canvas.draw()
        texts = _edge_label_text_items(figure)
        # each unordered pair labeled once, with the aggregated DOT strings
        assert set(texts) == set(_aggregated_edge_labels(sub).values())
        assert len(texts) == sub.number_of_edges()  # fixture: no parallel pairs
        assert "spouse (0.90)" in texts
        assert "sibling (0.90)" in texts
        assert texts.count("parent-child (0.90)") == 6
    finally:
        plt.close(figure)


# ------------------------------------------------------------------ layout


def _fixture_families() -> list[tuple[str, nx.MultiDiGraph]]:
    """Every synthetic fixture family in this test module: each
    subject's one-hop subgraph of the three-generation family plus the
    degenerate graphs (a lone subject, a bare-node relative)."""
    g, _ids = _family_graph()
    families = [
        (f"steins/{person.display_name()}", immediate_family(g, person.id))
        for person in sorted(g.people(), key=lambda p: p.id)
    ]
    lone = PersonGraph()
    subject = lone.get_or_create_person("Bernhard", "Klein", VARIANTS, 0)
    families.append(("klein/loner", immediate_family(lone, subject.id)))
    odd = PersonGraph()
    konrad = odd.get_or_create_person("Konrad", "Steinmark", VARIANTS, 0)
    odd.add_relationship(Relationship(
        "parent-child", "PX", konrad.id, 0.9,
        Evidence(document_url=URL, search_name="", category="", snippet_text="s", pattern_name="p")))
    families.append(("steinmark/bare-node-relative", immediate_family(odd, konrad.id)))
    return families


def _person_graph_positions_of(figure, sub: nx.MultiDiGraph) -> list[tuple[float, float]]:
    """The painted node centers in display pixels: same seeded layout
    the real draw path used, transformed through the same figure's
    axes (its real autoscaled limits), not a re-simulation of one."""
    figure.canvas.draw()  # final autoscale pass fills in the real limits
    ax = figure.axes[0]
    return [
        tuple(ax.transData.transform(tuple(xy)))
        for xy in _person_graph_positions(sub).values()
    ]


def test_every_fixture_family_keeps_edge_labels_clear_of_the_nodes():
    """The same real geometry, label side: every painted relationship
    label must stay fully clear of the nodes it does not describe --
    never over a node's readable name (the measured placement pass keeps
    every fixture at 0.0px overlap) and outside the drawn node circle
    (the measured gap never dips below the radius itself, 27.1px at the
    canvas dpi)."""
    radius_px = math.sqrt(_PERSON_NODE_SIZE / math.pi) * 100 / 72.0  # canvas dpi
    for name, sub in _fixture_families():
        if sub.number_of_edges() == 0:
            continue
        figure = _person_family_figure(sub)
        try:
            figure.canvas.draw()
            ax = figure.axes[0]
            renderer = figure.canvas.get_renderer()
            centers = [tuple(ax.transData.transform(tuple(xy))) for xy in _person_graph_positions(sub).values()]
            label_boxes = [t.get_window_extent(renderer) for t in ax.texts if t.get_bbox_patch() is not None]
            name_boxes = [t.get_window_extent(renderer) for t in ax.texts if t.get_bbox_patch() is None]
            for box in label_boxes:
                for cx, cy in centers:
                    dx = max(box.x0 - cx, 0.0, cx - box.x1)
                    dy = max(box.y0 - cy, 0.0, cy - box.y1)
                    distance = math.hypot(dx, dy)
                    assert distance > radius_px, (
                        f"{name}: label box {box} within {distance:.1f}px of node center {int(cx)},{int(cy)} "
                        f"(radius {radius_px:.1f}px)")
                for name_box in name_boxes:
                    overlap_x = min(box.x1, name_box.x1) - max(box.x0, name_box.x0)
                    overlap_y = min(box.y1, name_box.y1) - max(box.y0, name_box.y0)
                    assert overlap_x <= 0.0 or overlap_y <= 0.0, (
                        f"{name}: edge label {box} overlaps a node's name {name_box}")
        finally:
            plt.close(figure)


def test_every_fixture_family_renders_with_labeled_text_inside_the_figure():
    """Every edge label the fallback paints must stay inside the small
    sheet's canvas: bbox_inches='tight' grows the saved PNG for anything
    outside, so a label beyond the figure bbox would silently break the
    documented figure-size contract."""
    for name, sub in _fixture_families():
        figure = _person_family_figure(sub)
        try:
            figure.canvas.draw()
            renderer = figure.canvas.get_renderer()
            fig_box = figure.bbox
            for text in figure.axes[0].texts:
                if text.get_bbox_patch() is None:
                    continue  # node labels are drawn by nx.draw, pre-existing
                extent = text.get_window_extent(renderer)
                assert (
                    fig_box.x0 <= extent.x0 and extent.x1 <= fig_box.x1
                    and fig_box.y0 <= extent.y0 and extent.y1 <= fig_box.y1
                ), f"{name}: edge label {text.get_text()!r} leaves the figure"
        finally:
            plt.close(figure)


def test_every_fixture_family_renders_without_node_overlap():
    """The zero-overlap contract measured on the real painted geometry
    (M007 T01): for every fixture family, the minimum distance between
    node centers must exceed the node radius _PERSON_NODE_SIZE implies
    -- two circles overlap when their centers are closer than one
    diameter apart -- plus a small breathing margin."""
    diameter = 2.0 * math.sqrt(_PERSON_NODE_SIZE / math.pi) * 100 / 72.0
    for name, sub in _fixture_families():
        if sub.number_of_nodes() < 2:
            continue
        figure = _person_family_figure(sub)
        try:
            centers = _person_graph_positions_of(figure, sub)
        finally:
            plt.close(figure)
        closest = min(
            math.hypot(a[0] - b[0], a[1] - b[1])
            for (a, b) in itertools.combinations(centers, 2)
        )
        assert closest > 1.15 * diameter, (
            f"{name}: {sub.number_of_nodes()}-node family overlaps "
            f"({closest:.1f}px < {1.15 * diameter:.1f}px)"
        )


# ---------------------------------------------------- dot layout attributes


def test_manual_dot_writer_emits_the_layout_guards_in_its_header(tmp_path: Path):
    """When pydot is absent the manual writer still carries the guards
    render_person_png set, in the digraph header -- with the Graphviz
    semantics that forbid overlap (overlap=false) and keep the edges
    straight (splines=false)."""
    g, ids = _family_graph()
    sub = immediate_family(g, ids["Konrad"])
    _set_dot_layout_guards(sub)
    out = tmp_path / "family.dot"
    _write_dot_manual(sub, out)
    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "digraph odessa_graph {"
    assert lines[1] == "  graph [overlap=false, splines=false];"


def test_manual_dot_writer_stays_whole_tree_identical_without_guards(tmp_path: Path):
    """The whole-tree export sets no graph attributes: the manual writer
    must not grow a graph-attribute line (golden shape pinned)."""
    fresh = nx.MultiDiGraph()
    fresh.add_node("A", label="Alpha")
    fresh.add_edge("A", "B", type="parent-child", confidence=0.5)
    out = tmp_path / "tree.dot"
    _write_dot_manual(fresh, out)
    assert out.read_text(encoding="utf-8").splitlines() == [
        "digraph odessa_graph {",
        '  "A" [label="Alpha"];',
        '  "B" [label="B"];',
        '  "A" -> "B" [label="parent-child (0.50)"];',
        "}",
    ]


def test_export_dot_carries_the_guards_only_when_they_were_set(tmp_path: Path):
    """Through the real export_dot (pydot is installed in the venv, but
    both writers route through the same flat dict): the per-person sheet
    with guards writes overlap/splines dot attrs -- the false values in
    the Graphviz semantics (overlap=false forbids what true permits);
    the whole-tree export without them writes neither."""
    g, ids = _family_graph()
    per_person = immediate_family(g, ids["Konrad"])
    _set_dot_layout_guards(per_person)
    marked = tmp_path / "family.dot"
    export_dot(per_person, marked)
    text = marked.read_text(encoding="utf-8")
    assert re.search(r"overlap\s*=\s*false", text), text[:400]
    assert re.search(r"splines\s*=\s*false", text), text[:400]

    whole_tree = tmp_path / "tree.dot"
    export_dot(g, whole_tree)
    tree_text = whole_tree.read_text(encoding="utf-8")
    assert "overlap" not in tree_text and "splines" not in tree_text


def test_export_dot_carries_edge_labels_per_person_only(tmp_path: Path):
    """Defect B pinned through the real export_dot (pydot is installed in
    the venv): networkx's to_pydot copies edge attributes verbatim and
    synthesizes no label, so the per-person sheet renders labeled edges
    only because render_person_png stamps _set_dot_edge_labels first --
    mirroring the Graphviz branch exactly. The whole-tree export never
    runs the stamping: no whole-tree edge line carries a label
    attribute (byte-identical to the pre-M007 shape). On a pydot-less
    interpreter export_dot degrades to _write_dot_manual, which labels
    every edge itself -- the per-person stamp assertion holds for both
    writers, the whole-tree absence is the pydot path's pin."""
    try:
        import pydot  # noqa: F401
        pydot_present = True
    except ImportError:
        pydot_present = False

    g, ids = _family_graph()
    per_person = immediate_family(g, ids["Konrad"])
    _set_dot_layout_guards(per_person)
    _set_dot_edge_labels(per_person)
    marked = tmp_path / "family.dot"
    export_dot(per_person, marked)
    text = marked.read_text(encoding="utf-8")
    # The writers disagree only on node-id quoting -- pydot writes bare ids,
    # the manual writer quotes them -- so the id part tolerates both rather
    # than silently pinning only the writer the running interpreter happens
    # to have; the label value itself is quoted in both shapes and stays a
    # hard pin.
    for u, v, _key, data in per_person.edges(data=True, keys=True):
        expected = _edge_label(data)
        id_part = rf'"?{re.escape(u)}"?\s*->\s*"?{re.escape(v)}"?'
        assert re.search(
            rf"{id_part}[^\n]*label\s*=\s*\"{re.escape(expected)}\"",
            text,
        ), (u, v, expected)
    if pydot_present:
        whole_tree = tmp_path / "tree.dot"
        export_dot(g, whole_tree)
        tree_text = whole_tree.read_text(encoding="utf-8")
        # node names are labeled (they always were); edge lines are not
        edge_lines = [line for line in tree_text.splitlines() if "->" in line]
        assert edge_lines
        assert not any("label=" in line for line in edge_lines), edge_lines[:3]


def test_render_person_png_sets_guards_and_edge_labels_before_the_dot_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """Even with dot absent (faked here: this machine has no dot), the
    Graphviz branch sets the layout guards AND stamps the
    relationship-type edge labels on its flat subgraph before rendering,
    then degrades through the existing warning channel to the
    matplotlib fallback -- the stamps are no exception to best-effort."""
    import odessa_tool.graph_export as gx

    captured: dict = {}

    def spy(flat, path):
        captured["flat"] = flat
        raise RuntimeError("no real dot on this machine")

    monkeypatch.setattr(shutil, "which", lambda name: "dot")  # force the Graphviz branch
    monkeypatch.setattr(gx, "export_dot", spy)
    g, ids = _family_graph()
    out = tmp_path / "P3.png"
    with caplog.at_level(logging.WARNING, logger="test"):
        result = render_person_png(g, ids["Konrad"], out, LOGGER)
    assert result is True  # matplotlib fallback still produced the sheet
    assert out.read_bytes().startswith(b"\x89PNG")
    flat = captured["flat"]
    assert flat.graph.get("graph") == {"overlap": "false", "splines": "false"}
    # defect B, per-person Graphviz path: every captured edge was stamped
    # with _edge_label before the dot render was attempted
    for u, v, _key, data in flat.edges(data=True, keys=True):
        assert data["label"] == _edge_label(data), (u, v, data["label"])
    assert "Graphviz rendering failed" in caplog.text  # the honest warning fired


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