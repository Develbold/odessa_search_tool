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

The deterministic generational slot layout (M008 T01, replacing the
seeded spring layout) is pinned here too: three rows (parents on top,
the subject alone centered with siblings flanking, the spouse(s)
heading the children's row), birth-year/person-id ordering with the
documented fallbacks, the conservative multi-spouse resolution, the
pinned degenerate shapes, and no-RNG determinism.

The clickable SVG renderer (M008 T02) is pinned here as well: the
link-target contract (person_page_href), one <a> anchor per node
marker and per node name over every fixture family (including the
lone subject, whose circle keeps its link through the duplicate-url
shape), real <text> labels (the measured svg.fonttype choice), the
scoped hover CSS, byte determinism (no date, no uuid salt, fixed
creator), matplotlib-only rendering (no Graphviz chain), and the
never-raise contract mirroring the PNG's.

The shared incident index (M011 T02) is pinned here on top: the
per-export _ImmediateFamilyIndex is byte-exactly equivalent to the
public immediate_family over every fixture graph (node and edge
sequences, parallel-edge keys, KeyError parity, endpoint-set
byproduct), renders byte-identically through the
_render_person_svg_from_flat seam, and the export's graphs step pays
a whole-graph relationships() walk count that stays CONSTANT as the
corpus grows (3 families vs 10 families; every render starts on the
index's already-paid walk budget).

The dense-row vertical fan-out (M039) is pinned here: families whose
same-generation rows need more than the _LABEL_SCALE_MAX horizontal
stretch -- 18 long-named siblings, 20 long-named children -- paint every
name box disjointly across multiple vertically-staggered sub-rows (never
past the width cap) and stay byte-deterministic, while a small
long-named family keeps one painted row per generation (no spurious
stagger). The fan-out's collision model is pinned too (M039/S02):
_name_collision_scale skips a pair only when the painted boxes really
clear the breathing pad on the y axis, so a stagger dropped to a graze
is measured as the collision it is instead of being waved through as a
"different row".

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
    _name_collision_scale,
    _LABEL_GAP_PX,
    _LABEL_SCALE_MAX,
    _paint_person_sheet,
    _person_family_figure,
    _person_figsize,
    _person_graph_positions,
    _staggered_sheet_layout,
    _PERSON_NODE_SIZE,
    _PERSON_SVG_HOVER_FILL,
    _PERSON_SVG_HOVER_STROKE,
    _PERSON_SVG_ROOT_CLASS,
    _set_dot_edge_labels,
    _set_dot_layout_guards,
    _small_png_figsize,
    _write_dot_manual,
    _ImmediateFamilyIndex,
    _render_person_svg_from_flat,
    export_dot,
    immediate_family,
    PERSON_PAGE_URL_TEMPLATE,
    person_page_href,
    render_person_png,
    render_person_svg,
)
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import export_review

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
    assert data["birth_place"] == "sarata"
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
    figure = _person_family_figure(sub, ids["Konrad"])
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


def _fixture_families() -> list[tuple[str, nx.MultiDiGraph, str]]:
    """Every synthetic fixture family in this test module: each
    subject's one-hop subgraph of the three-generation family plus the
    degenerate graphs (a lone subject, a bare-node relative), each
    with its subject's id -- the generational slot layout needs it."""
    g, _ids = _family_graph()
    families = [
        (f"steins/{person.display_name()}", immediate_family(g, person.id), person.id)
        for person in sorted(g.people(), key=lambda p: p.id)
    ]
    lone = PersonGraph()
    subject = lone.get_or_create_person("Bernhard", "Klein", VARIANTS, 0)
    families.append(("klein/loner", immediate_family(lone, subject.id), subject.id))
    odd = PersonGraph()
    konrad = odd.get_or_create_person("Konrad", "Steinmark", VARIANTS, 0)
    odd.add_relationship(Relationship(
        "parent-child", "PX", konrad.id, 0.9,
        Evidence(document_url=URL, search_name="", category="", snippet_text="s", pattern_name="p")))
    families.append(("steinmark/bare-node-relative", immediate_family(odd, konrad.id), konrad.id))
    return families


def _painted_node_centers(figure, sub: nx.MultiDiGraph) -> list[tuple[float, float]]:
    """The painted node centers in display pixels, read from the real
    painted node PathCollection -- the truth the sheet actually saved
    (M009's dynamic label-clearance pass may repaint the sheet with the
    x slots stretched by a measured factor, so a re-simulation of the
    unit-slot layout is no longer what the file shows; the painted node
    collection is). The node collection is the first PathCollection on
    the axes whose offsets count matches the family size (nodes draw
    first in every per-person paint pass)."""
    from matplotlib.collections import PathCollection

    figure.canvas.draw()  # final autoscale pass fills in the real limits
    ax = figure.axes[0]
    nodes = next(
        artist
        for artist in ax.collections
        if type(artist) is PathCollection
        and len(artist.get_offsets()) == sub.number_of_nodes()
    )
    return [
        tuple(ax.transData.transform(tuple(offset)))
        for offset in nodes.get_offsets()
    ]


def _painted_name_boxes(figure) -> list:
    """Every painted node-name window extent on the final sheet: the
    texts with no bbox patch (edge labels carry one -- the established
    discriminator in this module)."""
    figure.canvas.draw()
    renderer = figure.canvas.get_renderer()
    return [
        t.get_window_extent(renderer)
        for t in figure.axes[0].texts
        if t.get_bbox_patch() is None
    ]


def _assert_no_box_intersection(name, box_i, box_j) -> None:
    overlap_x = min(box_i.x1, box_j.x1) - max(box_i.x0, box_j.x0)
    overlap_y = min(box_i.y1, box_j.y1) - max(box_i.y0, box_j.y0)
    assert overlap_x <= 0.0 or overlap_y <= 0.0, (
        f"{name}: painted boxes overlap on both axes -- {box_i} vs {box_j}"
    )


def test_every_fixture_family_keeps_edge_labels_clear_of_the_nodes():
    """The same real geometry, label side: every painted relationship
    label must stay fully clear of the nodes it does not describe --
    never over a node's readable name (the measured placement pass keeps
    every fixture at 0.0px overlap) and outside the drawn node circle
    (the measured gap never dips below the radius itself, 27.1px at the
    canvas dpi)."""
    radius_px = math.sqrt(_PERSON_NODE_SIZE / math.pi) * 100 / 72.0  # canvas dpi
    for name, sub, subject_id in _fixture_families():
        if sub.number_of_edges() == 0:
            continue
        figure = _person_family_figure(sub, subject_id)
        try:
            figure.canvas.draw()
            ax = figure.axes[0]
            renderer = figure.canvas.get_renderer()
            centers = _painted_node_centers(figure, sub)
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
    for name, sub, subject_id in _fixture_families():
        figure = _person_family_figure(sub, subject_id)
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
    for name, sub, subject_id in _fixture_families():
        if sub.number_of_nodes() < 2:
            continue
        figure = _person_family_figure(sub, subject_id)
        try:
            centers = _painted_node_centers(figure, sub)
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


# ------------------------------------------------ dynamic label clearance


def _long_name_family() -> tuple[PersonGraph, str]:
    """A pooled synthetic family whose names are WIDER than a slot is:
    five siblings plus three children give same-row neighbors far closer
    than a rendered name (the shape the operator hit on the real corpus,
    where unit slots painted nine overlapping name pairs -- measured in
    the reproduce run that pinned the scale at 1.397 for this exact
    family shape). Every given and surname stays inside
    SYNTHETIC_POOL_GIVEN / SYNTHETIC_POOL_SURNAMES (scripts/scan_personal_data.py)."""
    g = PersonGraph()
    fam = (
        ("Wilhelmine", "Steinmark"),  # the subject's parents
        ("Sterbweiderich", "Steinmark"),
        ("Konrad", "Steinmark"),  # the subject
        ("Katharina", "Steinmark"),  # long-name siblings: five on one row
        ("Euphrosina", "Steinmark"),
        ("Magdalene", "Steinmark"),
        ("Christiana", "Steinmark"),
        ("Dorothea", "Steinmark"),
        ("Amalie", "Woltdammmann"),  # the spouse
        ("Gottlieb", "Steinmark"),  # three children on the children row
        ("Ludwig", "Steinmark"),
        ("Anna", "Steinmark"),
    )
    ids = {given: g.get_or_create_person(given, surname, VARIANTS, 1).id for given, surname in fam}
    for sibling in ("Katharina", "Euphrosina", "Magdalene", "Christiana", "Dorothea"):
        _edge(g, "parent-child", ids["Sterbweiderich"], ids[sibling])
        _edge(g, "parent-child", ids["Wilhelmine"], ids[sibling])
        _edge(g, "sibling", ids["Konrad"], ids[sibling])
    _edge(g, "parent-child", ids["Sterbweiderich"], ids["Konrad"])
    _edge(g, "parent-child", ids["Wilhelmine"], ids["Konrad"])
    _edge(g, "spouse", ids["Konrad"], ids["Amalie"])
    for child in ("Gottlieb", "Ludwig", "Anna"):
        _edge(g, "parent-child", ids["Konrad"], ids[child])
        _edge(g, "parent-child", ids["Amalie"], ids[child])
    return g, ids["Konrad"]


def test_no_fixture_family_paints_overlapping_node_names():
    """The readable-names contract behind the dynamic spacing pass (the
    M009 operator bug: unit slots are narrower than a rendered name, so
    two same-row names collided): for every fixture family, no two
    painted node-name boxes intersect on both axes -- measured on the
    real painted geometry (window extents), the same way the circle
    contract below it is."""
    for name, sub, subject_id in _fixture_families():
        figure = _person_family_figure(sub, subject_id)
        try:
            boxes = _painted_name_boxes(figure)
        finally:
            plt.close(figure)
        for box_i, box_j in itertools.combinations(boxes, 2):
            _assert_no_box_intersection(name, box_i, box_j)


def test_long_name_family_measures_a_stretch_and_never_overlaps():
    """The dynamic contract the label-clearance pass exists for, over the
    deliberately colliding family: at unit slots the painted names DO
    collide (>9 pairs measured in the reproduce run -- the measure
    demands a scale > 1), and the two-phase repaint answers it -- the
    final sheet's width grew past the unit-slot figsize and no two
    painted name boxes intersect. Every assertion is measured on the
    real painters, not re-simulated."""
    g, subject_id = _long_name_family()
    sub = immediate_family(g, subject_id)

    first, name_texts = _paint_person_sheet(sub, subject_id, 1.0, with_links=False)
    try:
        unit_scale = _name_collision_scale(first, name_texts)
        assert unit_scale > 1.0, (
            f"the fixture must actually collide at unit slots "
            f"(measured scale {unit_scale:.3f})"
        )
    finally:
        plt.close(first)

    figure = _person_family_figure(sub, subject_id)
    try:
        width, _height = figure.get_size_inches()
        unit_width = _person_figsize(sub.number_of_nodes())[0]
        assert width > unit_width + 1e-9, (
            f"the repainted sheet must be wider than the unit-slot sheet "
            f"({width:.2f} in vs {unit_width:.2f} in)"
        )
        boxes = _painted_name_boxes(figure)
        for box_i, box_j in itertools.combinations(boxes, 2):
            _assert_no_box_intersection("long-name family", box_i, box_j)
    finally:
        plt.close(figure)


def test_name_collision_scale_binds_hard_when_centers_coincide():
    """The measure's degenerate guard: two same-row name boxes painted at
    the exact same center have an actual center distance of 0, and the
    required/actual ratio would claim an unbounded stretch -- instead the
    cap answers with _LABEL_SCALE_MAX, so the repaint stays finite."""
    fig = plt.figure(figsize=(4, 4))
    try:
        ax = fig.add_subplot(111)
        first = ax.text(0.5, 0.5, "Katharina Steinmark")
        second = ax.text(0.5, 0.5, "Euphrosina Steinmark")
        fig.canvas.draw()
        assert _name_collision_scale(fig, [first, second]) == _LABEL_SCALE_MAX
    finally:
        plt.close(fig)


# --------------------------------------- vertical fan-out of dense rows

#: Twenty long synthetic-pool given names, each a DISTINCT identity under
#: the variant table (so a fixture's node count is exactly its member
#: count) and every one inside SYNTHETIC_POOL_GIVEN. Wide enough that a
#: dense same-generation row cannot be separated by the documented
#: horizontal stretch alone -- the shape M039's measured fan-out exists
#: for.
_LONG_GIVEN = (
    "Euphrosina", "Christiana", "Wilhelmine", "Magdalene", "Katharina",
    "Elisabeth", "Karolina", "ElSterbweidee", "Barbara", "Johanna", "Pauline",
    "Justine", "Rosina", "Sabine", "Alide", "Marta", "Luise", "Adele",
    "Lydia", "Magdaline",
)


def _dense_sibling_family() -> tuple[PersonGraph, str]:
    """Eighteen long-named siblings on the subject's row, plus both
    parents: at the unit slot grid their painted names collide and the
    measured clearance factor reaches _LABEL_SCALE_MAX, so the horizontal
    stretch alone cannot separate them."""
    g = PersonGraph()
    father = g.get_or_create_person("Sterbweiderich", "Achternkamp", VARIANTS, 1)
    mother = g.get_or_create_person("Wilhelmine", "Quellenfeld", VARIANTS, 1)
    subject = g.get_or_create_person("Konrad", "Achternkamp", VARIANTS, 0)
    for parent in (father, mother):
        _edge(g, "parent-child", parent.id, subject.id)
    for given in _LONG_GIVEN[:18]:
        sibling = g.get_or_create_person(given, "Achternkamp", VARIANTS, 1)
        for parent in (father, mother):
            _edge(g, "parent-child", parent.id, sibling.id)
        _edge(g, "sibling", subject.id, sibling.id)
    return g, subject.id


def _dense_children_family() -> tuple[PersonGraph, str]:
    """Twenty long-named children below the subject and spouse (the
    spouse heads the children's row): the same measured ceiling, but the
    collision lives on the bottom generational row."""
    g = PersonGraph()
    subject = g.get_or_create_person("Konrad", "Sommerweide", VARIANTS, 0)
    spouse = g.get_or_create_person("Amalie", "Winteraue", VARIANTS, 1)
    _edge(g, "spouse", subject.id, spouse.id)
    for given in _LONG_GIVEN:
        child = g.get_or_create_person(given, "Sommerweide", VARIANTS, 1)
        for parent in (subject, spouse):
            _edge(g, "parent-child", parent.id, child.id)
    return g, subject.id


def _small_long_name_family() -> tuple[PersonGraph, str]:
    """A deliberately small dense-name family (three siblings, two
    children): long names stretch the sheet horizontally, but the
    measured factor stays below the ceiling, so every generational row
    must keep its single painted row."""
    g = PersonGraph()
    father = g.get_or_create_person("Sterbweiderich", "Achternkamp", VARIANTS, 1)
    mother = g.get_or_create_person("Wilhelmine", "Quellenfeld", VARIANTS, 1)
    subject = g.get_or_create_person("Konrad", "Achternkamp", VARIANTS, 0)
    for parent in (father, mother):
        _edge(g, "parent-child", parent.id, subject.id)
    for given in ("Euphrosina", "Katharina", "Magdalene"):
        sibling = g.get_or_create_person(given, "Achternkamp", VARIANTS, 1)
        for parent in (father, mother):
            _edge(g, "parent-child", parent.id, sibling.id)
        _edge(g, "sibling", subject.id, sibling.id)
    spouse = g.get_or_create_person("Amalie", "Winteraue", VARIANTS, 1)
    _edge(g, "spouse", subject.id, spouse.id)
    for given in ("Gottlieb", "Ludwig"):
        child = g.get_or_create_person(given, "Achternkamp", VARIANTS, 1)
        for parent in (subject, spouse):
            _edge(g, "parent-child", parent.id, child.id)
    return g, subject.id


def _unit_grid_measurement(sub: nx.MultiDiGraph, subject_id: str) -> tuple[float, int]:
    """(measured clearance factor, painted name-box collisions) for one
    family at the unit slot grid -- the geometry the fan-out must answer,
    measured on the real painters rather than re-simulated."""
    figure, name_texts = _paint_person_sheet(sub, subject_id, 1.0, with_links=False)
    try:
        scale = _name_collision_scale(figure, name_texts)
        boxes = _painted_name_boxes(figure)
        collisions = sum(
            1
            for box_i, box_j in itertools.combinations(boxes, 2)
            if min(box_i.x1, box_j.x1) - max(box_i.x0, box_j.x0) > 0.0
            and min(box_i.y1, box_j.y1) - max(box_i.y0, box_j.y0) > 0.0
        )
    finally:
        plt.close(figure)
    return scale, collisions


def _assert_no_painted_name_box_overlap(figure, name: str) -> None:
    """Every pair of painted node-name boxes must be disjoint -- the same
    measured contract the fixture battery asserts."""
    for box_i, box_j in itertools.combinations(_painted_name_boxes(figure), 2):
        _assert_no_box_intersection(name, box_i, box_j)


def _painted_circle_collisions(figure, sub: nx.MultiDiGraph) -> int:
    """How many painted node-circle pairs overlap: the fan-out's second
    promise -- it must not trade a name collision for a node collision."""
    centers = _painted_node_centers(figure, sub)
    diameter = 2.0 * math.sqrt(_PERSON_NODE_SIZE / math.pi) * figure.dpi / 72.0
    return sum(
        1
        for first, second in itertools.combinations(centers, 2)
        if math.hypot(first[0] - second[0], first[1] - second[1]) < diameter
    )


def _painted_bands_per_row(figure, sub: nx.MultiDiGraph, subject_id: str) -> dict[float, int]:
    """The number of distinct painted y bands each unit-layout
    generational row actually occupies; >1 only where the measured
    fan-out split that row onto sub-rows."""
    centers = dict(zip(sub.nodes, _painted_node_centers(figure, sub)))
    pos = _person_graph_positions(sub, subject_id)
    bands: dict[float, set[float]] = {}
    for node, (_x, y) in pos.items():
        bands.setdefault(y, set()).add(round(centers[node][1], 1))
    return {y: len(ys) for y, ys in bands.items()}


def test_dense_sibling_row_fans_vertically_without_name_or_node_overlap():
    """A same-generation row past the horizontal ceiling is answered
    vertically: the 18-sibling row collides at the unit grid (the measured
    factor is the cap), and the final sheet keeps the documented width cap
    while growing its height, splitting that row onto >= 2 painted y bands
    with every name box disjoint and no node circles touching."""
    g, subject_id = _dense_sibling_family()
    sub = immediate_family(g, subject_id)

    scale, unit_collisions = _unit_grid_measurement(sub, subject_id)
    assert scale == _LABEL_SCALE_MAX, (
        f"the fixture must demand the horizontal ceiling (measured {scale:.3f})"
    )
    assert unit_collisions > 0, "the fixture must actually collide at unit slots"

    figure = _person_family_figure(sub, subject_id)
    try:
        width, height = figure.get_size_inches()
        unit_width, unit_height = _person_figsize(sub.number_of_nodes())
        assert width == pytest.approx(unit_width * _LABEL_SCALE_MAX), (
            f"the fan-out must not widen past the documented horizontal cap "
            f"({width:.2f} in vs {unit_width * _LABEL_SCALE_MAX:.2f} in)"
        )
        assert height > unit_height + 1e-9, (
            f"a dense sibling row must grow the sheet's height "
            f"({height:.2f} in vs {unit_height:.2f} in)"
        )
        _assert_no_painted_name_box_overlap(figure, "dense sibling family")
        assert _painted_circle_collisions(figure, sub) == 0
        middle_y = _person_graph_positions(sub, subject_id)[subject_id][1]
        assert _painted_bands_per_row(figure, sub, subject_id)[middle_y] >= 2, (
            "the colliding sibling row must paint on multiple sub-rows"
        )
    finally:
        plt.close(figure)


def test_dense_children_row_fans_vertically_without_name_or_node_overlap():
    """The bottom generational row gets the same measured answer: 20
    long-named children plus the spouse collide at the unit grid past the
    horizontal ceiling, and the final sheet stays at the width cap but
    paints the children's row on >= 2 sub-rows with no name or node
    overlap."""
    g, subject_id = _dense_children_family()
    sub = immediate_family(g, subject_id)

    scale, unit_collisions = _unit_grid_measurement(sub, subject_id)
    assert scale == _LABEL_SCALE_MAX, (
        f"the fixture must demand the horizontal ceiling (measured {scale:.3f})"
    )
    assert unit_collisions > 0, "the fixture must actually collide at unit slots"

    figure = _person_family_figure(sub, subject_id)
    try:
        width, _height = figure.get_size_inches()
        unit_width = _person_figsize(sub.number_of_nodes())[0]
        assert width == pytest.approx(unit_width * _LABEL_SCALE_MAX), (
            f"the fan-out must not widen past the documented horizontal cap "
            f"({width:.2f} in vs {unit_width * _LABEL_SCALE_MAX:.2f} in)"
        )
        _assert_no_painted_name_box_overlap(figure, "dense children family")
        assert _painted_circle_collisions(figure, sub) == 0
        pos = _person_graph_positions(sub, subject_id)
        bottom_y = min(y for _x, y in pos.values())
        assert _painted_bands_per_row(figure, sub, subject_id)[bottom_y] >= 2, (
            "the colliding children's row must paint on multiple sub-rows"
        )
    finally:
        plt.close(figure)


def test_dense_rows_render_byte_deterministically(tmp_path: Path):
    """The no-RNG contract through the vertical fan-out itself: the same
    family renders to identical bytes twice, so sub-row assignment really
    depends only on the measured geometry (rows top-to-bottom, members
    left-to-right, greedy first-fit -- never iteration order or a salt)."""
    for label, maker in (
        ("siblings", _dense_sibling_family),
        ("children", _dense_children_family),
    ):
        g, subject_id = maker()
        first = tmp_path / f"dense_{label}_first.svg"
        second = tmp_path / f"dense_{label}_second.svg"
        assert render_person_svg(g, subject_id, first, LOGGER) is True, label
        assert render_person_svg(g, subject_id, second, LOGGER) is True, label
        assert first.read_bytes() == second.read_bytes(), label


def test_small_long_name_family_keeps_one_painted_row_per_generation():
    """No spurious stagger: a small family whose long names merely stretch
    the sheet horizontally keeps one painted y band per generational row
    and the exact unit-slot figure height."""
    g, subject_id = _small_long_name_family()
    sub = immediate_family(g, subject_id)

    scale, unit_collisions = _unit_grid_measurement(sub, subject_id)
    assert unit_collisions > 0, "the fixture must exercise the horizontal stretch"
    assert scale < _LABEL_SCALE_MAX, (
        f"a small family must stay below the fan-out ceiling (measured {scale:.3f})"
    )

    figure = _person_family_figure(sub, subject_id)
    try:
        _width, height = figure.get_size_inches()
        unit_height = _person_figsize(sub.number_of_nodes())[1]
        assert height == pytest.approx(unit_height), (
            f"a small family must not grow the sheet vertically "
            f"({height:.2f} in vs {unit_height:.2f} in)"
        )
        _assert_no_painted_name_box_overlap(figure, "small long-name family")
        assert _painted_circle_collisions(figure, sub) == 0
        assert set(_painted_bands_per_row(figure, sub, subject_id).values()) == {1}, (
            "every generational row must keep its single painted row"
        )
    finally:
        plt.close(figure)


def _box_gaps(box_i, box_j) -> tuple[float, float]:
    """(horizontal, vertical) gap between two painted boxes in px:
    positive when the boxes are disjoint on that axis, negative when they
    overlap (the depth of the intersection)."""
    return (
        max(box_i.x0 - box_j.x1, box_j.x0 - box_i.x1),
        max(box_i.y0 - box_j.y1, box_j.y0 - box_i.y1),
    )


def _collapsed_sub_row_layout(sub: nx.MultiDiGraph, subject_id: str) -> dict:
    """The dense sibling family's measured fan-out with every sub-row
    pulled back toward its base row until neighboring sub-rows are only
    (text height + 2px) apart: the painted boxes stay disjoint, but the
    graze is far inside the breathing pad. Built from the real measured
    stagger (same painters, same renderer, same transform) rather than a
    re-simulation, so the red test exercises the geometry the paint path
    can actually produce when a stagger is dropped."""
    name_map: dict = {}
    capped, _texts = _paint_person_sheet(
        sub, subject_id, _LABEL_SCALE_MAX, False, name_map_out=name_map
    )
    try:
        ax = capped.axes[0]
        origin = ax.transData.transform((0.0, 0.0))
        unit_y_px = ax.transData.transform((0.0, 1.0))[1] - origin[1]
        renderer = capped.canvas.get_renderer()
        text_height_px = next(iter(name_map.values())).get_window_extent(
            renderer
        ).height
        base = {
            node: (x * _LABEL_SCALE_MAX, y)
            for node, (x, y) in _person_graph_positions(sub, subject_id).items()
        }
        fanned, _height_scale = _staggered_sheet_layout(capped, name_map, base)
    finally:
        plt.close(capped)

    graze_rows = (text_height_px + 2.0) / unit_y_px
    row_members: dict[float, list[str]] = {}
    for node, (_x, y) in base.items():
        row_members.setdefault(y, []).append(node)
    collapse: dict[float, float] = {}
    for y, nodes in row_members.items():
        levels = sorted({round(fanned[node][1] - y, 9) for node in nodes})
        steps = [b - a for a, b in zip(levels, levels[1:]) if b - a > 1e-9]
        collapse[y] = graze_rows / min(steps) if steps else 0.0
    return {
        node: (
            x,
            base[node][1]
            + (fanned[node][1] - base[node][1]) * collapse[base[node][1]],
        )
        for node, (x, _y) in fanned.items()
    }


def test_collapsed_sub_row_stagger_still_measures_a_collision():
    """RED for the S02 collision-model fix (the pre-fix measure returned
    1.0 on exactly this sheet): the old rule read "different row" off the
    painted y extents, so any pair whose boxes did not intersect
    vertically was skipped. Drop the fan-out to a graze -- adjacent
    sub-rows a couple of pixels apart -- and the names sit horizontally on
    top of each other while their boxes stay vertically disjoint, so the
    row shortcut waved a real collision through as clear. The measure must
    ask how much vertical clearance a pair actually has, not which row it
    thinks the boxes belong to."""
    g, subject_id = _dense_sibling_family()
    sub = immediate_family(g, subject_id)
    collapsed = _collapsed_sub_row_layout(sub, subject_id)

    sheet, name_texts = _paint_person_sheet(
        sub, subject_id, _LABEL_SCALE_MAX, False, pos=collapsed
    )
    try:
        boxes = _painted_name_boxes(sheet)
        grazes = [
            (box_i, box_j)
            for box_i, box_j in itertools.combinations(boxes, 2)
            if 0.0 < _box_gaps(box_i, box_j)[1] < _LABEL_GAP_PX
            and _box_gaps(box_i, box_j)[0] < 0.0
        ]
        assert grazes, (
            "the collapsed stagger must leave vertically disjoint sub-row "
            "boxes that still overlap horizontally"
        )
        # Every one of those grazes is a real horizontal collision the old
        # "vertically separated => different row" shortcut skipped.
        assert _name_collision_scale(sheet, name_texts) > 1.0
    finally:
        plt.close(sheet)


def test_fan_out_sub_rows_clear_the_pad_and_the_model_agrees():
    """GREEN for the same fix, over both dense fixtures: on the real
    fanned sheet the measured scale is 1.0 (nothing left to answer)
    because every pair of painted name boxes really does clear the
    breathing pad on at least one axis. The sub-row floor is what supplies
    the vertical clearance, so the measure's skip is a measured clearance
    and reports the painted result consistently -- the red test's graze is
    the only way past it."""
    for label, maker in (
        ("siblings", _dense_sibling_family),
        ("children", _dense_children_family),
    ):
        g, subject_id = maker()
        sub = immediate_family(g, subject_id)
        figure = _person_family_figure(sub, subject_id)
        try:
            figure.canvas.draw()
            name_texts = [
                t for t in figure.axes[0].texts if t.get_bbox_patch() is None
            ]
            boxes = _painted_name_boxes(figure)
            assert len(boxes) == sub.number_of_nodes(), label
            assert _name_collision_scale(figure, name_texts) <= 1.0, label
            for box_i, box_j in itertools.combinations(boxes, 2):
                horizontal, vertical = _box_gaps(box_i, box_j)
                assert max(horizontal, vertical) >= _LABEL_GAP_PX, (
                    f"{label}: painted name boxes clear only "
                    f"{max(horizontal, vertical):.1f}px, inside the "
                    f"{_LABEL_GAP_PX}px breathing pad"
                )
        finally:
            plt.close(figure)


# ------------------------------------------------ generational slot layout


def _slots(g: PersonGraph, subject_id: str) -> dict:
    """The deterministic generational slot positions of the subject's
    one-hop family: the layout function over the real subgraph."""
    return _person_graph_positions(immediate_family(g, subject_id), subject_id)


def test_slot_layout_rows_and_centering_over_the_fixture_family():
    """Parents top, subject alone centered in the middle with siblings
    flanking, the spouse heading the children's row: the fixture
    family's rows pinned over the real subgraph (Konrad's family: two
    parents, one sibling, one spouse, one child)."""
    g, ids = _family_graph()
    pos = _slots(g, ids["Konrad"])
    subject = pos[ids["Konrad"]]
    assert subject[0] == 0.0  # the subject's column IS the center
    # parents: top row, person-id order left to right, centered as a
    # group on the subject's column and adjacent so their own spouse
    # edge reads between them
    assert pos[ids["Adam"]][1] == pos[ids["Berta"]][1] > subject[1]
    assert pos[ids["Adam"]][0] < pos[ids["Berta"]][0]
    assert pos[ids["Adam"]][0] + pos[ids["Berta"]][0] == 0.0
    assert abs(pos[ids["Adam"]][0] - pos[ids["Berta"]][0]) == 1.0
    # sibling: middle row, flanking the subject (single sibling -> left)
    assert pos[ids["Lina"]][1] == subject[1]
    assert pos[ids["Lina"]][0] == -1.0
    # spouse heads the children's row below; a single marriage with no
    # unattached children drops straight down from the subject
    assert pos[ids["Emma"]][1] == pos[ids["Paul"]][1] < subject[1]
    assert pos[ids["Emma"]][0] == 0.0
    # the child flanks the spouse (single child -> left of the spouse)
    assert pos[ids["Paul"]][0] == -1.0


def test_sibling_flank_order_is_birth_year_oldest_farthest_left():
    """Siblings sort by birth year where recorded, the older half taking
    the left slots with the oldest farthest out, so reading the middle
    row left to right ascends in age on both sides of the subject."""
    g = PersonGraph()
    subject = g.get_or_create_person("Viktor", "Venngrund", VARIANTS, 0)
    by_year = {}
    for given, year in (("Rosa", "1901"), ("Thea", "1903"), ("Ursel", "1905")):
        person = g.get_or_create_person(given, "Venngrund", VARIANTS, 1)
        g.merge_person_attrs(person.id, birth_year=year)
        _edge(g, "sibling", subject.id, person.id)
        by_year[year] = person.id
    pos = _slots(g, subject.id)
    assert pos[by_year["1901"]][0] == -2.0  # oldest: farthest left
    assert pos[by_year["1903"]][0] == -1.0
    assert pos[by_year["1905"]][0] == +1.0  # younger half: right side
    row_y = pos[subject.id][1]
    assert all(pos[pid][1] == row_y for pid in by_year.values())


def test_sibling_year_fallback_is_stable_person_id_order():
    """The documented fallback: a sibling whose birth year is unknown
    follows every known-year sibling regardless of ids, and the
    unknowns sort among themselves by person id."""
    g = PersonGraph()
    subject = g.get_or_create_person("Viktor", "Venngrund", VARIANTS, 0)
    unknowns = [
        g.get_or_create_person(given, "Venngrund", VARIANTS, 1)
        for given in ("Ada", "Cilly")
    ]
    known = g.get_or_create_person("Zora", "Venngrund", VARIANTS, 1)  # later id, known year
    g.merge_person_attrs(known.id, birth_year="1905")
    for person in unknowns + [known]:
        _edge(g, "sibling", subject.id, person.id)
    pos = _slots(g, subject.id)
    # the known year sorts before every unknown even against smaller ids
    assert pos[known.id][0] < min(pos[p.id][0] for p in unknowns)
    first, second = sorted(p.id for p in unknowns)
    assert pos[first][0] < pos[second][0]
    row_y = pos[subject.id][1]
    assert all(pos[pid][1] == row_y for pid in [p.id for p in unknowns] + [known.id])


def _multi_spouse_family():
    """The conservative multi-spouse shape: two spouses each with their
    own child, plus a child of both marriages (ambiguous) and a child
    of the subject alone (unresolvable)."""
    g = PersonGraph()
    subject = g.get_or_create_person("Quirin", "Lang", VARIANTS, 0)
    spouses = [g.get_or_create_person(given, "Lang", VARIANTS, 1) for given in ("Maria", "Nena")]
    own_child = {}
    for spouse, child_given in zip(spouses, ("Anna", "Berta")):
        child = g.get_or_create_person(child_given, "Lang", VARIANTS, 2)
        _edge(g, "spouse", subject.id, spouse.id)
        _edge(g, "parent-child", subject.id, child.id)
        _edge(g, "parent-child", spouse.id, child.id)
        own_child[spouse.id] = child.id
    ambiguous = g.get_or_create_person("Carla", "Lang", VARIANTS, 2)
    unresolvable = g.get_or_create_person("Dora", "Lang", VARIANTS, 2)
    for spouse in spouses:
        _edge(g, "parent-child", spouse.id, ambiguous.id)
    _edge(g, "parent-child", subject.id, ambiguous.id)
    _edge(g, "parent-child", subject.id, unresolvable.id)
    return g, subject, spouses, own_child, ambiguous, unresolvable


def test_multi_spouse_conservative_resolution():
    """The open question resolved conservatively, pinned: spouses order
    left-to-right by person id (the flattened edge shape carries no
    marriage year, so the person-id fallback is the operative tier);
    each spouse anchors the children the subgraph connects to them; a
    child of two spouses (ambiguous step-family) and a child of none
    center under the subject, between the marriage groups."""
    g, subject, spouses, own_child, ambiguous, unresolvable = _multi_spouse_family()
    pos = _slots(g, subject.id)
    subject_y = pos[subject.id][1]
    spouse_order = sorted(s.id for s in spouses)
    assert all(pos[sid][1] < subject_y for sid in spouse_order)
    first_x, second_x = pos[spouse_order[0]][0], pos[spouse_order[1]][0]
    assert first_x < second_x  # spouse order reads left to right
    # each spouse anchors its own child, one slot adjacent and nearer
    # than the other marriage
    for sid in spouse_order:
        child_x, spouse_x = pos[own_child[sid]][0], pos[sid][0]
        other_x = pos[spouse_order[1] if sid == spouse_order[0] else spouse_order[0]][0]
        assert abs(child_x - spouse_x) == 1.0
        assert abs(child_x - spouse_x) < abs(child_x - other_x)
    # the ambiguous and unresolvable children center under the subject
    for node in (ambiguous.id, unresolvable.id):
        assert pos[node][1] < subject_y  # children's row
        assert first_x < pos[node][0] < second_x
        assert abs(pos[node][0]) < 1.0


def test_children_without_a_spouse_center_under_the_subject():
    """No spouse in the sheet: the children still render below the
    subject, centered as a group in birth (person-id fallback) order."""
    g = PersonGraph()
    subject = g.get_or_create_person("Wilhelm", "Ost", VARIANTS, 0)
    kids = [g.get_or_create_person(given, "Ost", VARIANTS, 1) for given in ("Ada", "Bert", "Cora")]
    for kid in kids:
        _edge(g, "parent-child", subject.id, kid.id)
    pos = _slots(g, subject.id)
    subject_y = pos[subject.id][1]
    assert all(pos[k.id][1] < subject_y for k in kids)
    ordered = sorted(k.id for k in kids)
    assert [pos[kid][0] for kid in ordered] == [-1.0, 0.0, 1.0]


def test_single_parent_sits_alone_at_the_top():
    g = PersonGraph()
    subject = g.get_or_create_person("Nora", "Wendt", VARIANTS, 0)
    parent = g.get_or_create_person("Gustav", "Wendt", VARIANTS, 1)
    _edge(g, "parent-child", parent.id, subject.id)
    pos = _slots(g, subject.id)
    assert pos[parent.id][0] == 0.0  # alone, on the subject's column
    assert pos[parent.id][1] > pos[subject.id][1]


def test_spouse_only_family_drops_the_marriage_straight_down():
    """The spouse-only family and the spouse-without-children shape
    (identical here): the spouse sits at the subject's column on the
    children's row, so the marriage edge is a straight vertical line."""
    g = PersonGraph()
    subject = g.get_or_create_person("Rudolf", "Saft", VARIANTS, 0)
    spouse = g.get_or_create_person("Martina", "Saft", VARIANTS, 1)
    _edge(g, "spouse", subject.id, spouse.id)
    pos = _slots(g, subject.id)
    assert pos[subject.id][0] == 0.0
    assert pos[spouse.id][0] == 0.0
    assert pos[spouse.id][1] < pos[subject.id][1]


def test_only_child_is_alone_in_the_middle_row():
    """Only child / no siblings: no node shares the subject's row --
    parents above, children below (Paul's one-hop family: Konrad and
    Emma above, Eva below)."""
    g, ids = _family_graph()
    pos = _slots(g, ids["Paul"])
    subject_y = pos[ids["Paul"]][1]
    for name in ("Konrad", "Emma", "Eva"):
        assert pos[ids[name]][1] != subject_y
    assert set(pos) == {ids[name] for name in ("Paul", "Konrad", "Emma", "Eva")}


def test_multi_spouse_without_unattached_keeps_the_subject_column_clear():
    """Two marriages, every child anchored to its own spouse: the
    groups pack left and right of the subject's column, which stays
    empty on the children's row (no marriage owns it alone), each
    spouse one slot from its own child and in person-id order
    left-to-right."""
    g = PersonGraph()
    subject = g.get_or_create_person("Till", "Regen", VARIANTS, 0)
    spouses = [g.get_or_create_person(given, "Regen", VARIANTS, 1) for given in ("Olga", "Petra")]
    own_child = {}
    for spouse, child_given in zip(spouses, ("Igor", "Jens")):
        child = g.get_or_create_person(child_given, "Regen", VARIANTS, 2)
        _edge(g, "spouse", subject.id, spouse.id)
        _edge(g, "parent-child", subject.id, child.id)
        _edge(g, "parent-child", spouse.id, child.id)
        own_child[spouse.id] = child.id
    pos = _slots(g, subject.id)
    subject_y = pos[subject.id][1]
    order = sorted(s.id for s in spouses)
    assert all(pos[sid][1] < subject_y for sid in order)
    assert pos[order[0]][0] < pos[order[1]][0]
    # the subject's column stays empty between the two marriage groups,
    # with a full empty-slot corridor either side of x=0 and at least
    # one empty slot between the groups
    bottom_x = [pos[pid][0] for pid in list(order) + list(own_child.values())]
    assert all(x != 0.0 for x in bottom_x)
    assert min(abs(x) for x in bottom_x) >= 1.0
    left_x = [x for x in bottom_x if x < 0.0]
    right_x = [x for x in bottom_x if x > 0.0]
    assert max(left_x) < min(right_x) - 1.0
    # each spouse anchors its own child one slot away
    for sid in order:
        assert abs(pos[own_child[sid]][0] - pos[sid][0]) == 1.0


def test_layout_is_deterministic_no_rng():
    """No RNG anywhere: two computations of the same family -- every
    fixture family plus the multi-spouse shape -- yield identical
    positions."""
    for name, sub, subject_id in _fixture_families():
        assert _person_graph_positions(sub, subject_id) == _person_graph_positions(sub, subject_id), name
    g, subject, _spouses, _own, _amb, _unres = _multi_spouse_family()
    sub = immediate_family(g, subject.id)
    assert _person_graph_positions(sub, subject.id) == _person_graph_positions(sub, subject.id)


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


# ---------------------------------------------------------- svg renderer


def _svg_families() -> list[tuple[str, PersonGraph, str]]:
    """(name, graph, subject_id) for the SVG battery: the fixture
    family's one-hop shapes (the full family, the densest one-hop
    case, the spouse-headed and only-child families) plus the
    degenerate graphs the anchor and never-raise contracts must
    survive -- the lone subject (the duplicate-url shape), a
    bare-node relative, and the conservative multi-spouse family."""
    g, ids = _family_graph()
    families = [
        ("steins/Konrad", g, ids["Konrad"]),
        ("steins/Adam", g, ids["Adam"]),  # the densest one-hop case (7 nodes)
        ("steins/Emma", g, ids["Emma"]),  # the spouse-headed family
        ("steins/Paul", g, ids["Paul"]),  # the only-child family
        ("steins/Eva", g, ids["Eva"]),  # the upward-only family
    ]
    lone = PersonGraph()
    subject = lone.get_or_create_person("Bernhard", "Klein", VARIANTS, 0)
    families.append(("klein/loner", lone, subject.id))
    odd = PersonGraph()
    konrad = odd.get_or_create_person("Konrad", "Steinmark", VARIANTS, 0)
    odd.add_relationship(Relationship(
        "parent-child", "PX", konrad.id, 0.9,
        Evidence(document_url=URL, search_name="", category="", snippet_text="s", pattern_name="p")))
    families.append(("steinmark/bare-node-relative", odd, konrad.id))
    ms, ms_subject, *_ = _multi_spouse_family()
    families.append(("lang/multi-spouse", ms, ms_subject.id))
    return families


def test_person_page_href_is_the_link_target_contract():
    """The link-target contract, defined once in graph_export and
    restated by the explorer's serve side (T04) and shell (T05) --
    their drift pins hold their restatements to this exact shape."""
    assert PERSON_PAGE_URL_TEMPLATE == "/?person={person_id}"
    assert person_page_href("P3") == "/?person=P3"


def test_render_person_svg_anchors_every_node_of_every_fixture_family(tmp_path: Path):
    """The clickable contract: exactly one <a xlink:href> per node
    marker and one per node name (two anchors per node), every href
    exactly the link-target URL of that person, over every SVG fixture
    family -- including the lone subject, whose circle keeps its link
    through the duplicate-url shape, and the bare-node relative. The
    node names land as real <text> content (the measured svg.fonttype
    'none' choice -- vector glyph paths would embed none of them)."""
    for name, graph, subject_id in _svg_families():
        sub = immediate_family(graph, subject_id)
        out = tmp_path / f"{subject_id}.svg"
        assert render_person_svg(graph, subject_id, out, LOGGER) is True, name
        text = out.read_text(encoding="utf-8")
        assert text.startswith("<?xml"), name
        anchors = re.findall(r'<a xlink:href="([^"]+)"', text)
        assert len(anchors) == 2 * sub.number_of_nodes(), (name, len(anchors))
        assert set(anchors) == {person_page_href(n) for n in sub.nodes}, name
        # the names are real selectable text elements, not vector paths
        for node, data in sub.nodes(data=True):
            assert (data.get("label") or node) in text, (name, node)


def test_render_person_svg_writes_byte_deterministic_output(tmp_path: Path):
    """Two exports of the same family are identical bytes: the
    <dc:date> timestamp is suppressed (metadata Date=None), the
    svg.hashsalt is fixed (matplotlib salts element ids with a fresh
    uuid4 per render otherwise), and the Creator is pinned (the
    default names the matplotlib version). Nothing machine-dependent
    is embedded -- the remaining layout numbers derive from
    matplotlib's bundled DejaVu Sans metrics."""
    g, ids = _family_graph()
    first = tmp_path / "a.svg"
    second = tmp_path / "b.svg"
    assert render_person_svg(g, ids["Konrad"], first, LOGGER) is True
    assert render_person_svg(g, ids["Konrad"], second, LOGGER) is True
    assert first.read_bytes() == second.read_bytes()
    text = first.read_text(encoding="utf-8")
    assert "<dc:date>" not in text


def test_render_person_svg_of_the_long_name_family_is_byte_deterministic(tmp_path: Path):
    """Byte-reproducibility through the dynamic label-clearance pass
    itself: the stretched family renders through the measured repaint,
    and two exports of it are still identical bytes -- the measured
    factor depends only on the painted labels' own metrics, so the
    same family stretches to the same sheet every time."""
    g, subject_id = _long_name_family()
    first = tmp_path / "a.svg"
    second = tmp_path / "b.svg"
    assert render_person_svg(g, subject_id, first, LOGGER) is True
    assert render_person_svg(g, subject_id, second, LOGGER) is True
    assert first.read_bytes() == second.read_bytes()


def test_render_person_svg_scopes_its_hover_css(tmp_path: Path):
    """The root <svg> carries the hover-scoping class and the internal
    <style> highlights only <a>-wrapped elements under that class,
    with the !important overrides that beat matplotlib's inline style
    attributes -- so nothing else on a page that inlines the SVG can
    light up (M008 T05 verifies the same in the browser)."""
    g, ids = _family_graph()
    out = tmp_path / "P3.svg"
    assert render_person_svg(g, ids["Konrad"], out, LOGGER) is True
    text = out.read_text(encoding="utf-8")
    assert re.search(rf'<svg [^>]*class="{_PERSON_SVG_ROOT_CLASS}"', text)
    # matplotlib itself emits a <style> inside <defs> (global stroke
    # settings); ours is the root element's first child, right after the
    # root opening tag.
    root_end = text.index(">", text.index("<svg "))
    style_open = text.index("<style", root_end)
    style = text[style_open : text.index("</style>", style_open)]
    # the exact rules, whole: selector + valid single-brace body (a
    # double-brace body is invalid CSS a browser silently drops -- the
    # browser legibility check caught exactly that shape once).
    hover_rule = (
        "{ fill: %s !important; stroke: %s !important; }"
        % (_PERSON_SVG_HOVER_FILL, _PERSON_SVG_HOVER_STROKE)
    )
    text_rule = "{ fill: %s !important; }" % _PERSON_SVG_HOVER_STROKE
    assert f".{_PERSON_SVG_ROOT_CLASS} a:hover path {hover_rule}" in style
    assert f".{_PERSON_SVG_ROOT_CLASS} a:hover use {hover_rule}" in style
    assert f".{_PERSON_SVG_ROOT_CLASS} a:hover text {text_rule}" in style
    assert "{{" not in style and "}}" not in style
    assert text.count(f".{_PERSON_SVG_ROOT_CLASS} a:hover") == 3


def test_render_person_svg_never_touches_the_graphviz_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """matplotlib ONLY: the dot-subprocess chain of the PNG path
    retires from the per-person SVG path -- probing for any external
    binary is a hard failure here, and the SVG still renders."""
    def no_binaries(_name):
        raise AssertionError("the SVG path must not probe for external binaries")

    monkeypatch.setattr(shutil, "which", no_binaries)
    g, ids = _family_graph()
    out = tmp_path / "P3.svg"
    assert render_person_svg(g, ids["Konrad"], out, LOGGER) is True
    assert out.read_text(encoding="utf-8").startswith("<?xml")


def test_render_person_svg_returns_false_and_writes_nothing_when_forced_to_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """The never-raise contract, mirroring the PNG's: a forced renderer
    failure returns False, logs the honest warning, and writes no
    file."""
    g, ids = _family_graph()
    out = tmp_path / "P3.svg"
    monkeypatch.setattr("matplotlib.pyplot.savefig", _raise_forced)
    with caplog.at_level(logging.WARNING, logger="test"):
        result = render_person_svg(g, ids["Konrad"], out, LOGGER)
    assert result is False
    assert not out.exists()
    assert "SVG rendering unavailable" in caplog.text


def test_render_person_svg_of_unknown_subject_is_false_without_a_file(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    """Even building the subgraph can fail (an unknown subject): the
    contract catches it, warns, and writes nothing."""
    g, _ids = _family_graph()
    out = tmp_path / "P999.svg"
    with caplog.at_level(logging.WARNING, logger="test"):
        result = render_person_svg(g, "P999", out, LOGGER)
    assert result is False
    assert not out.exists()
    assert "skipping SVG" in caplog.text


# ------------------------------------------- shared incident index (M011 T02)


def _parallel_spouse_graph() -> PersonGraph:
    """The same spouse pair recorded twice, same direction, from two
    different documents: the flat graph carries REAL parallel edges
    (keys 0 and 1) -- the order-sensitive case the index's
    sequence-number dedup must preserve into the render."""
    g = PersonGraph()
    greta = g.get_or_create_person("Greta", "Oster", VARIANTS, 0)
    willem = g.get_or_create_person("Willem", "Oster", VARIANTS, 0)
    for url in (URL, URL + "#second-document"):
        g.add_relationship(Relationship(
            "spouse", greta.id, willem.id, 0.9,
            Evidence(document_url=url, search_name="", category="", snippet_text="s", pattern_name="p")))
    return g


def _multi_family_graph(units: int) -> PersonGraph:
    """Independent 4-person synthetic families -- a couple with two
    children each, so the child's sheet exercises the union-of-incident
    -lists case (the parents' own spouse edge between two people neither
    of which is the subject) -- the growth axis for the whole-graph-walk
    pin (3 families vs 10 families: the index build must stay a single
    walk whatever the corpus size). Every one of the units x 4 people is
    family-edged."""
    g = PersonGraph()
    for u in range(units):
        h = g.get_or_create_person(f"Husband{u}", "Vorster", VARIANTS, 0)
        w = g.get_or_create_person(f"Wife{u}", "Vorster", VARIANTS, 0)
        c1 = g.get_or_create_person(f"Child{u}a", "Vorster", VARIANTS, 1)
        c2 = g.get_or_create_person(f"Child{u}b", "Vorster", VARIANTS, 1)
        _edge(g, "spouse", h.id, w.id)
        _edge(g, "parent-child", h.id, c1.id)
        _edge(g, "parent-child", w.id, c1.id)
        _edge(g, "parent-child", h.id, c2.id)
        _edge(g, "parent-child", w.id, c2.id)
    return g


def _parity_graphs() -> list[PersonGraph]:
    """Every fixture graph the exact-parity pins compare over: the
    three-generation family, the lone subject, the bare-node relative
    (a relationship endpoint never created as a Person), and the
    parallel-spouse-edge graph."""
    g, _ids = _family_graph()
    lone = PersonGraph()
    lone.get_or_create_person("Bernhard", "Klein", VARIANTS, 0)
    odd = PersonGraph()
    konrad = odd.get_or_create_person("Konrad", "Steinmark", VARIANTS, 0)
    odd.add_relationship(Relationship(
        "parent-child", "PX", konrad.id, 0.9,
        Evidence(document_url=URL, search_name="", category="", snippet_text="s", pattern_name="p")))
    return [g, lone, odd, _parallel_spouse_graph()]


def test_endpoint_ids_byproduct_equals_the_whole_graph_walk_the_review_step_used_to_pay():
    """The index's endpoint set is exactly the set review_export's graphs
    step used to compute with its own whole-graph walk: every person id
    appearing in any relationship, both endpoints, duplicates-free."""
    for g in _parity_graphs():
        index = _ImmediateFamilyIndex.build(g)
        walked = {
            endpoint
            for rel in g.relationships()
            for endpoint in (rel.person_a, rel.person_b)
        }
        assert index.endpoint_ids == walked


def test_index_immediate_family_matches_public_builder_exactly():
    """Exact-parity pin over EVERY person of every fixture graph (the
    family-edged ones via their real one-hop shape, the unlinked one
    via its subject-only shape): same node sequence, same node data,
    same edge sequence INCLUDING parallel-edge keys and data dicts --
    the two flat graphs are indistinguishable, so renders cannot
    diverge."""
    for g in _parity_graphs():
        index = _ImmediateFamilyIndex.build(g)
        for person in sorted(g.people(), key=lambda p: p.id):
            mine = index.immediate_family(person.id)
            theirs = immediate_family(g, person.id)
            assert list(mine.nodes) == list(theirs.nodes), person.id
            assert list(mine.nodes(data=True)) == list(theirs.nodes(data=True)), person.id
            assert list(mine.edges(keys=True, data=True)) == list(
                theirs.edges(keys=True, data=True)
            ), person.id


def test_index_preserves_parallel_edge_keys_in_relationship_order():
    """The sharpest order pin: on the parallel-spouse graph both spouse
    edges survive in BOTH builders as two parallel directed edges, in
    the same relationships() order, with keys 0 and 1 -- deduplication
    is by sequence number, never by (u, v) pair or edge value."""
    g = _parallel_spouse_graph()
    index = _ImmediateFamilyIndex.build(g)
    first_id, second_id = sorted(index.endpoint_ids)
    for built in (index.immediate_family(first_id), immediate_family(g, first_id)):
        assert list(built.edges(keys=True)) == [
            (first_id, second_id, 0),
            (first_id, second_id, 1),
        ]


def test_index_immediate_family_of_unknown_subject_raises_keyerror():
    """KeyError parity with the public builder: the unknown-subject
    guard is the FIRST line of the index's method too (graph.get_person
    raises even though the index's incident map would just be empty,
    because the index only ever saw edges, never people)."""
    g, _ids = _family_graph()
    index = _ImmediateFamilyIndex.build(g)
    with pytest.raises(KeyError):
        index.immediate_family("P999")


def test_index_built_families_render_byte_identically_to_the_public_path(tmp_path: Path):
    """The real byte-identity pin: every family-edged person of every
    fixture graph rendered twice -- through the public path
    (immediate_family + render_person_svg) and through the index +
    _render_person_svg_from_flat seam -- produces byte-identical SVG
    files, so the export's graphs step and the one-shot renderer agree
    on every family the store carries."""
    for g in _parity_graphs():
        index = _ImmediateFamilyIndex.build(g)
        for person in sorted(g.people(), key=lambda p: p.id):
            if person.id not in index.endpoint_ids:
                continue  # not family-edged: the graphs step renders nothing
            public = tmp_path / f"public_{person.id}.svg"
            indexed = tmp_path / f"indexed_{person.id}.svg"
            assert render_person_svg(g, person.id, public, LOGGER) is True, person.id
            assert (
                _render_person_svg_from_flat(
                    index.immediate_family(person.id), person.id, indexed, LOGGER
                )
                is True
            ), person.id
            assert public.read_bytes() == indexed.read_bytes(), person.id


def _export_with_graphs_into(tmp_path: Path, units: int) -> dict:
    """The REAL export_review (graphs dir set, every family-edged person
    really rendering) over a units-family synthetic corpus."""
    graph = _multi_family_graph(units)
    return export_review(
        graph,
        {},
        {},
        tmp_path / "Synth_review.json",
        tmp_path / "Synth_review_documents",
        subject_given="Synth",
        subject_surname="Subject",
        review_graphs_dir=tmp_path / "Synth_review_graphs",
        linked_ids=None,
    )


def test_export_review_pays_a_constant_number_of_whole_graph_walks_as_it_grows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """The M011 T02 structural pin: export_review's graphs step builds
    every per-person family from ONE shared incident pass, so the
    number of whole-graph relationships() walks the export pays does
    not grow with the people count -- the old per-render immediate_family's
    two whole-graph walks per person (O(people x edges)) are gone. A
    3-family and a 10-family corpus pay the same number of walks (the
    export's own O(people + edges) passes: cited-url collection, the
    index build, the relationship entries) with every family-edged
    person really rendering."""
    walks = {"n": 0}
    original = PersonGraph.relationships

    def counting(self: PersonGraph):
        walks["n"] += 1
        return original(self)

    monkeypatch.setattr(PersonGraph, "relationships", counting)
    _export_with_graphs_into(tmp_path / "small", 3)
    walks_small = walks["n"]
    _export_with_graphs_into(tmp_path / "big", 10)
    walks_big = walks["n"] - walks_small
    assert walks_big == walks_small, (
        f"whole-graph walks grew with the corpus: {walks_small} (3 families) "
        f"vs {walks_big} (10 families) -- a per-person whole-graph walk "
        "is back in the graphs step"
    )
    # Concretely, the shared pass means a handful of O(P+E) walks, not
    # 2 * people (the big corpus renders 40 SVGs, so ONE per-render walk
    # would have added 80).
    assert walks_small < 10


def test_export_review_every_render_starts_on_the_shared_indexs_walk_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Sharper variant of the structural pin: ZERO whole-graph walks
    happen during the render calls -- the flats handed to
    _render_person_svg_from_flat come from the shared index, not from a
    fresh relationships() walk per render. The 4-family corpus (16
    family-edged people, noisolated) must show every render starting on
    the SAME walk count (the index build's walk already paid) and the
    export finishing with exactly its own extra relationship-entries
    walk after the step (4 units x 4 people, no isolated person)."""
    import odessa_tool.review_export as re_mod

    events: list[str] = []
    original = PersonGraph.relationships

    def recording(self: PersonGraph):
        events.append("walk")
        return original(self)

    def stub_render(flat, person_id, svg_path, logger):
        # Record the walk budget at THIS render's call time.
        events.append(f"render:{events.count('walk')}")
        svg_path.write_bytes(b"stub")
        return True

    monkeypatch.setattr(PersonGraph, "relationships", recording)
    monkeypatch.setattr(re_mod, "_render_person_svg_from_flat", stub_render)
    _export_with_graphs_into(tmp_path, 4)
    render_starts = [int(event.split(":")[1]) for event in events if event.startswith("render:")]
    assert len(render_starts) == 16  # 4 units x 4 family-edged people
    # Every render call started on the identical budget: no walk was
    # paid between or inside any of them.
    assert set(render_starts) == {2}  # cited-urls pass + the ONE index build
    assert events.count("walk") == 3  # +1: the export's own relationship-entries pass