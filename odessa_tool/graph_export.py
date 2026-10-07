"""Generic graph export -- the "graph of all data" deliverable, distinct
from the (confidence-gated) GEDCOM file. Exports the *entire* graph,
including low-confidence edges, since this is meant for visual/manual
triage rather than as an authoritative genealogy record."""

from __future__ import annotations

import logging
import math
import shutil
import subprocess
import tempfile
from pathlib import Path

import networkx as nx

from .graph import PersonGraph
from .models import Person, Relationship

# The per-person sheet's node marker area (matplotlib scatter size,
# points^2). The zero-overlap layout contract is derived from it, which is
# why it is a named constant both the draw call and the tests use.
_PERSON_NODE_SIZE = 1200

# Candidate label_pos offsets each relationship label tries along its edge
# (from the midpoint outward, deterministic order); the first offset whose
# painted box clears the nodes wins -- see _place_edge_labels. The dense
# outer steps exist for short edges where the midpoint can never clear.
_EDGE_LABEL_PLACEMENT_TRIES = (0.5, 0.42, 0.58, 0.34, 0.66, 0.26, 0.74, 0.18, 0.82)


def _person_node_attrs(person: Person) -> dict:
    """The primitive node attributes every graph export carries. Shared
    by the whole-tree export and the per-person immediate-family
    subgraph, so the two can never drift apart -- a field added here
    surfaces in both."""
    return dict(
        label=person.display_name(),
        given_names=", ".join(sorted(person.given_names)),
        surnames=", ".join(sorted(person.surnames)),
        sex=person.sex or "",
        birth_year=person.birth_year or "",
        birth_place=person.birth_place or "",
        death_year=person.death_year or "",
        death_place=person.death_place or "",
        depth_discovered=person.depth_discovered,
        sources=", ".join(person.sources),
    )


def _relationship_edge_attrs(rel: Relationship) -> dict:
    """The primitive edge attributes every graph export carries --
    GraphML/DOT/matplotlib writers need primitives only (see
    _person_node_attrs for the shared-with-the-per-person-subgraph
    mirror contract)."""
    return dict(
        type=rel.type,
        confidence=rel.confidence,
        pattern=rel.evidence.pattern_name,
        source_url=rel.evidence.document_url,
        evidence=rel.evidence.snippet_text[:300],
    )


def _flatten_graph(graph: PersonGraph) -> nx.MultiDiGraph:
    """Build a copy with only primitive node/edge attributes, since
    GraphML/DOT can't serialize dataclasses or sets directly."""
    flat = nx.MultiDiGraph()
    for person in graph.people():
        flat.add_node(person.id, **_person_node_attrs(person))
    for rel in graph.relationships():
        flat.add_edge(rel.person_a, rel.person_b, **_relationship_edge_attrs(rel))
    return flat


def immediate_family(graph: PersonGraph, person_id: str) -> nx.MultiDiGraph:
    """The subject plus their exact one-hop family, as a renderable
    MultiDiGraph of the same primitive shape _flatten_graph produces.

    One hop means exactly one relationship edge away from the subject in
    either direction: parents and children via parent-child edges (the
    stored parent -> child direction is what preserves ancestry in the
    subgraph), spouses and siblings via the symmetric spouse/sibling
    edges no matter which way they were stored. Grandparents,
    grandchildren, aunts/uncles, nieces/nephews and a spouse's parents
    sit two hops away through someone else and are therefore excluded
    -- even though relationships mentioning them (e.g. their parent-child
    edge to the subject's parent) exist in the graph, only relationships
    with BOTH endpoints inside the node set are copied, so the edges
    that do render are the real family shape: the parents' own spouse
    edge between them, sibling edges among siblings, and each child's
    edge from its other parent.

    An unknown subject id raises KeyError (callers iterate people(), so
    every subject exists); a relationship whose endpoint was never
    created as a Person is tolerated as a bare, attribute-less node,
    mirroring exactly what _flatten_graph's add_edge does with the same
    shape -- one bad edge cannot keep a family's PNG from rendering."""
    graph.get_person(person_id)  # unknown subject: raise, don't render a wrong or empty graph
    family_ids = {person_id}
    for rel in graph.relationships():
        if rel.person_a == person_id and rel.person_b != person_id:
            family_ids.add(rel.person_b)
        elif rel.person_b == person_id and rel.person_a != person_id:
            family_ids.add(rel.person_a)
    flat = nx.MultiDiGraph()
    for pid in sorted(family_ids):
        try:
            flat.add_node(pid, **_person_node_attrs(graph.get_person(pid)))
        except KeyError:
            flat.add_node(pid)  # bare node, as _flatten_graph's auto-created nodes are
    for rel in graph.relationships():
        if rel.person_a in family_ids and rel.person_b in family_ids:
            flat.add_edge(rel.person_a, rel.person_b, **_relationship_edge_attrs(rel))
    return flat


def export_graphml(graph: PersonGraph, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    nx.write_graphml(_flatten_graph(graph), path)


def _edge_label(data: dict) -> str:
    """The single canonical relationship-label string for an edge's
    flattened attributes: `type (confidence:.2f)`. Both renderers label
    through this one function -- _write_dot_manual (the Graphviz path)
    and the matplotlib fallback's edge-label placement -- so the two can
    never drift apart. Only _write_dot_manual applies DOT quote-escaping
    on top of it."""
    return f"{data.get('type', '')} ({data.get('confidence', 0):.2f})"


def _aggregated_edge_labels(flat: nx.MultiDiGraph) -> dict[tuple[str, str], str]:
    """One label per unordered node pair, joined with ' / ' when a pair
    carries more than one relationship record (e.g. a spouse edge stored
    in both directions).

    draw_networkx_edge_labels needs a plain dict keyed by edge tuples:
    keyed directly on a MultiDiGraph's directed edges it would stack one
    label per parallel edge at the same midpoint, so the matplotlib
    fallback draws the aggregated form -- unordered, because a directed
    edge (u, v) and its opposite direction (v, u) label the same line
    between the same two people."""
    grouped: dict[tuple[str, str], list[str]] = {}
    for u, v, _key, data in flat.edges(data=True, keys=True):
        pair = (u, v) if str(u) <= str(v) else (v, u)
        grouped.setdefault(pair, []).append(_edge_label(data))
    return {pair: " / ".join(sorted(labels)) for pair, labels in grouped.items()}


def _write_dot_manual(flat: nx.MultiDiGraph, path: Path) -> None:
    lines = ["digraph odessa_graph {"]
    # Graph-level dot attributes, present only when render_person_png set
    # them (see _set_dot_layout_guards); the whole-tree export_dot path
    # carries none and its output must stay byte-identical.
    graph_attrs = flat.graph.get("graph", {})
    if graph_attrs:
        attrs = ", ".join(f"{key}={value}" for key, value in sorted(graph_attrs.items()))
        lines.append(f"  graph [{attrs}];")
    for node, data in flat.nodes(data=True):
        label = str(data.get("label", node)).replace('"', '\\"')
        lines.append(f'  "{node}" [label="{label}"];')
    for u, v, data in flat.edges(data=True):
        label = _edge_label(data).replace('"', '\\"')
        lines.append(f'  "{u}" -> "{v}" [label="{label}"];')
    lines.append("}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def export_dot(graph: PersonGraph | nx.MultiDiGraph, path: Path) -> None:
    """Write the dot markup for a PersonGraph (the whole-tree export: the
    graph is flattened here, no graph attributes are set) or for an
    already-flattened MultiDiGraph (render_person_png's per-person
    sheet: used as-is, so the layout guards the caller set on
    flat.graph["graph"] survive to both writers) -- before M007 T01 the
    per-person call passed a flat graph that the unconditional
    _flatten_graph then crashed on, silently degrading every per-person
    Graphviz render to the matplotlib fallback on machines with dot."""
    flat = graph if isinstance(graph, nx.MultiDiGraph) else _flatten_graph(graph)
    try:
        from networkx.drawing.nx_pydot import write_dot

        path.parent.mkdir(parents=True, exist_ok=True)
        write_dot(flat, path)
    except ImportError:
        _write_dot_manual(flat, path)


def render_png(graph: PersonGraph, png_path: Path, logger: logging.Logger) -> bool:
    """Best-effort PNG render. Never raises: returns False and logs a
    warning if neither Graphviz nor matplotlib is available."""
    dot_binary = shutil.which("dot")
    if dot_binary:
        tmp_path = Path(tempfile.mkstemp(suffix=".dot")[1])
        try:
            export_dot(graph, tmp_path)
            subprocess.run(
                [dot_binary, "-Tpng", str(tmp_path), "-o", str(png_path)],
                check=True,
                capture_output=True,
            )
            return True
        except Exception as exc:  # noqa: BLE001 -- best-effort fallback path
            logger.warning("Graphviz rendering failed (%s); falling back to matplotlib.", exc)
        finally:
            tmp_path.unlink(missing_ok=True)

    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        flat = _flatten_graph(graph)
        pos = nx.spring_layout(flat, seed=42)
        labels = {n: d.get("label", n) for n, d in flat.nodes(data=True)}
        plt.figure(figsize=(12, 12))
        nx.draw(flat, pos, labels=labels, with_labels=True, node_size=800, font_size=7, arrows=True)
        png_path.parent.mkdir(parents=True, exist_ok=True)
        plt.savefig(png_path, dpi=150, bbox_inches="tight")
        plt.close()
        return True
    except Exception as exc:  # noqa: BLE001 -- PNG is a nice-to-have, never fatal
        logger.warning("PNG rendering unavailable (%s); skipping.", exc)
        return False


def _set_dot_layout_guards(flat: nx.MultiDiGraph) -> None:
    """The Graphviz graph-level attributes the per-person sheet needs:
    nodes must never overlap and splines stay straight -- where a dense
    small one-hop family can still collide in the dot renderer.

    Nested under flat.graph["graph"] because that is the key networkx's
    to_pydot promotes to dot graph attributes: a top-level
    flat.graph["overlap"] would be silently ignored when pydot writes
    the file. _write_dot_manual reads the same dict, so the manual writer
    (executed when pydot is absent) emits them into the digraph header
    too. Graphviz semantics: overlap=false forbids node overlap (true
    would *permit* it) and splines=false keeps the edges straight. Set
    only by render_person_png -- the whole-tree export_dot path sets no
    graph attributes and its output stays byte-identical."""
    flat.graph["graph"] = {key: "false" for key in ("overlap", "splines")}


def _set_dot_edge_labels(flat: nx.MultiDiGraph) -> None:
    """Stamp every edge of the per-person flat subgraph with its
    relationship-type label (_edge_label) before export_dot. networkx's
    to_pydot copies edge attributes verbatim and synthesizes no label,
    and _relationship_edge_attrs deliberately carries no label key (it
    is the shared whole-tree shape) -- without this stamp the
    pydot-written per-person DOT rendered unlabeled edges, which only
    went unnoticed while every per-person dot render degraded to the
    matplotlib fallback on dot machines (see export_dot). Per-person
    only, exactly like the layout guards: _write_dot_manual keeps
    computing its own label string (it ignores a stamped label key),
    and the whole-tree export_dot path never runs this helper, so its
    DOT stays byte-identical. The matplotlib fallback reads its labels
    from type/confidence via _edge_label too -- a stamped key cannot
    drift them apart."""
    for _u, _v, _key, data in flat.edges(data=True, keys=True):
        data["label"] = _edge_label(data)


def _small_png_figsize(node_count: int) -> tuple[float, float]:
    """Figure size for the 1-15 node immediate-family subgraphs that
    render_person_png draws (the documented tuning choice).

    The whole-tree renderer's fixed 12x12 canvas exists to fit hundreds
    of nodes and sets its labels at 7pt -- both wrong for a per-person
    sheet that a reviewer reads one family at a time: on a 12x12 canvas
    a 4-node family is a speck, and 7pt labels are unreadable at a
    glance. The small-graph figure therefore grows only with the node
    count -- about 3.4x2.5 inches for a half-filled family, capped at
    8x6 once the one-hop set fills up -- and labels render at 10pt for
    small families, 8pt at the ceiling sizes. The cap also bounds an
    unexpectedly large subgraph instead of growing the figure unbounded
    (past 15 nodes the one-hop contract has already broken somewhere;
    the render stays honest, just compressed). spring_layout is seeded
    (seed=42, as in the whole-tree renderer) so the same family always
    draws the same picture. Nodes draw at the fixed _PERSON_NODE_SIZE
    (matplotlib marker area, points^2); _person_graph_positions raises
    the matching inter-node spacing so nothing overlaps at that size."""
    width = min(8.0, 3.0 + 0.35 * node_count)
    height = min(6.0, 2.2 + 0.25 * node_count)
    return width, height


def _box_overlap_depth(box_a, box_b) -> float:
    """How deep two display-px boxes intersect (0.0 when disjoint)."""
    overlap_x = min(box_a.x1, box_b.x1) - max(box_a.x0, box_b.x0)
    overlap_y = min(box_a.y1, box_b.y1) - max(box_a.y0, box_b.y0)
    if overlap_x > 0.0 and overlap_y > 0.0:
        return min(overlap_x, overlap_y)
    return 0.0


def _circle_overlap_depth(box, cx: float, cy: float, radius_px: float) -> float:
    """How deep a display-px box reaches into a node circle centered at
    (cx, cy); 0.0 when the box stays outside. The drawn marker is round,
    so a circle, not an ellipse."""
    dx = max(box.x0 - cx, 0.0, cx - box.x1)
    dy = max(box.y0 - cy, 0.0, cy - box.y1)
    return max(0.0, radius_px - math.hypot(dx, dy))


def _probe_extent(ax, renderer, text: str, x: float, y: float, label_font_size: int):
    """An invisible probe text with the exact default bbox
    draw_networkx_edge_labels paints its labels in (the patch adds real
    padding around the glyphs, and the centered anchoring matches), so
    the probed box is exactly the box the real label would cover there.
    The probe never affects autoscale and is removed before anything is
    kept."""
    probe = ax.text(
        x, y, text, fontsize=label_font_size, alpha=0.0,
        horizontalalignment="center", verticalalignment="center",
        bbox={"boxstyle": "round", "ec": (1.0, 1.0, 1.0), "fc": (1.0, 1.0, 1.0)},
    )
    try:
        return probe.get_window_extent(renderer)
    finally:
        probe.remove()


def _place_edge_labels(flat: nx.MultiDiGraph, pos: dict, ax, label_font_size: int) -> list:
    """Paint every aggregated relationship label on the family sheet, with
    a per-label placement pass in a fixed order: each label tries its
    candidate offsets along the edge and takes the first whose painted box
    clears every node circle and every node-name text; groups of labels
    that settle on the same offset are painted in one
    draw_networkx_edge_labels call per offset -- the same aggregating
    API, just not all at one label_pos, which measurably cannot avoid
    covering a node name on the denser one-hop families. When no offset
    along the line clears, the least-bad positions are additionally
    nudged perpendicular to the edge (both sides tried, painted as plain
    center-anchored text with the same white round box, zorder kept at
    the edge-label layer) -- draw_networkx_edge_labels can only place
    along the line. A label with no clear placement anywhere falls back
    to the least-bad probed position: a graze beats a missing label.
    Returns the drawn label artists."""
    aggregated = _aggregated_edge_labels(flat)
    if not aggregated:
        return []

    renderer = ax.figure.canvas.get_renderer()
    to_px = ax.transData.transform
    to_data = ax.transData.inverted().transform
    radius_px = math.sqrt(_PERSON_NODE_SIZE / math.pi) * ax.figure.dpi / 72.0
    node_centers_px = [tuple(to_px(pos[n])) for n in flat.nodes]
    node_name_boxes = [t.get_window_extent(renderer) for t in ax.texts]

    def conflict_depth(label: str, x: float, y: float) -> tuple[float, float]:
        """(name overlap depth, circle overlap depth) for a candidate
        label position: smaller is better; 0/0 means clear."""
        extent = _probe_extent(ax, renderer, label, x, y, label_font_size)
        name_depth = max(
            (_box_overlap_depth(extent, box) for box in node_name_boxes),
            default=0.0,
        )
        circle_depth = max(
            (_circle_overlap_depth(extent, cx, cy, radius_px * 1.05)
             for cx, cy in node_centers_px),
            default=0.0,
        )
        return name_depth, circle_depth

    aligned_groups: dict[float, dict[tuple[str, str], str]] = {}
    nudged_artists = []
    for pair, label in sorted(aggregated.items()):
        (xu, yu), (xv, yv) = pos[pair[0]], pos[pair[1]]

        # Candidate placements, insertion-ordered: along the line first
        # (labels belong on their edge), then perpendicular nudges. The
        # winner is the first fully clear one -- min() with a numeric key
        # keeps the earlier candidate on ties, so the fixed try order
        # doubles as the preference order.
        candidates: list[tuple[float, str, object]] = []
        best_along = None  # (score, offset) of the least-bad along-line try
        for offset in _EDGE_LABEL_PLACEMENT_TRIES:
            x, y = xu + offset * (xv - xu), yu + offset * (yv - yu)
            name_depth, circle_depth = conflict_depth(label, x, y)
            # a covered name weighs far more than a grazed circle rim
            score = name_depth * 1000.0 + circle_depth
            candidates.append((score, "aligned", offset))
            if best_along is None or score < best_along[0]:
                best_along = (score, offset)

        if candidates[0][0] <= 0.0:
            aligned_groups[0.5] = aligned_groups.get(0.5, {})
            aligned_groups[0.5][pair] = label
            continue

        if len(node_centers_px) > 1:
            # perpendicular nudges off the two most central along-line
            # positions, both sides of the line, at a ladder of distances:
            # a name's 10pt text box is much wider than a label is tall, so
            # the smallest nudge (half the label box + a 6px clearance) may
            # not clear it yet -- the ladder grows to about two name widths.
            probe = _probe_extent(ax, renderer, label, 0.0, 0.0, label_font_size)
            box_h = probe.height
            for nudge_px in (box_h / 2.0 + 6.0, box_h + 10.0, 1.6 * box_h + 12.0):
                for offset in (_EDGE_LABEL_PLACEMENT_TRIES[0], best_along[1]):
                    x_mid, y_mid = xu + offset * (xv - xu), yu + offset * (yv - yu)
                    (ux, uy), (vx, vy) = to_px((xu, yu)), to_px((xv, yv))
                    dxp, dyp = vx - ux, vy - uy
                    length = math.hypot(dxp, dyp) or 1.0
                    (mx, my) = to_px((x_mid, y_mid))
                    for side in (1.0, -1.0):
                        xp, yp = mx - side * dyp / length * nudge_px, my + side * dxp / length * nudge_px
                        x, y = to_data([xp, yp])
                        name_depth, circle_depth = conflict_depth(label, float(x), float(y))
                        score = name_depth * 1000.0 + circle_depth
                        candidates.append((score, "nudged", (float(x), float(y))))

        score, kind, placement = min(candidates, key=lambda c: c[0])
        if kind == "aligned":
            offset = placement
            aligned_groups.setdefault(offset, {})[pair] = label
        else:
            x, y = placement
            nudged_artists.append(
                ax.text(
                    x, y, label,
                    fontsize=label_font_size,
                    horizontalalignment="center", verticalalignment="center",
                    zorder=1,  # same layer draw_networkx_edge_labels paints labels on
                    bbox={"boxstyle": "round", "ec": (1.0, 1.0, 1.0), "fc": (1.0, 1.0, 1.0)},
                )
            )

    texts = {}
    for offset in sorted(aligned_groups):
        texts.update(
            nx.draw_networkx_edge_labels(
                flat,
                pos,
                edge_labels=aligned_groups[offset],
                node_size=_PERSON_NODE_SIZE,
                font_size=label_font_size,
                rotate=False,  # horizontal: legible at small sheet sizes, never rotated into a figure edge
                label_pos=offset,
                ax=ax,
            )
        )
    return list(texts.values()) + nudged_artists

def _person_graph_positions(flat: nx.MultiDiGraph) -> dict:
    """Seeded deterministic spring layout for the per-person immediate
    family, tuned for a zero-overlap sheet of the 1-15 node one-hop set
    (measured against the rendered node diameter -- see the overlap test
    in tests/test_person_graph_render.py):

    - k=2.5: spring_layout's n-dependent default (1/sqrt(n), about 0.4
      for a six-person family) lets the densest small families overlap;
      raising k lifts the worst fixture family to about 1.7x the node
      diameter;
    - iterations=50, spring_layout's own default: the Fruchterman-
      Reingold equilibrium that MORE iterations converge to pulls the
      dense small graphs (6 nodes, 9-11 edges) INTO collapse -- under
      converged, the seeded initial spread is what separates them. This
      is not a bug: the fixed iterations bound is part of the tuning.

    The seed stays 42 -- the same family always draws the same picture,
    same as the whole-tree renderer; _small_png_figsize documents why
    1-15 is the tuned range."""
    return nx.spring_layout(flat, seed=42, k=2.5, iterations=50)


def _person_family_figure(flat: nx.MultiDiGraph):
    """Build the per-person immediate-family matplotlib figure: seeded
    spaced-out positions, node labels, and every edge labeled with its
    relationship type through the same _edge_label string the DOT path
    writes -- aggregated per unordered pair and drawn once between the
    two nodes, in a small horizontal font so the text stays legible and
    inside the sheet.

    The draw is two-phase: nodes and edges first (with the node names),
    whose artists fix the axes transform, then the collision-aware label
    placement pass on the fixed transform. Returns the open figure;
    _draw_person_png_matplotlib saves and closes it, and tests capture it
    to measure the real painted geometry."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    node_count = max(1, flat.number_of_nodes())
    pos = _person_graph_positions(flat)
    labels = {n: d.get("label", n) for n, d in flat.nodes(data=True)}
    font_size = 10 if node_count <= 6 else 8
    figure = plt.figure(figsize=_small_png_figsize(node_count))
    try:
        ax = figure.add_subplot(111)
        nx.draw(
            flat,
            pos,
            ax=ax,
            labels=labels,
            with_labels=True,
            node_size=_PERSON_NODE_SIZE,
            font_size=font_size,
            arrows=True,
        )
        figure.canvas.draw()  # fix the autoscaled transform before placement
        _place_edge_labels(flat, pos, ax, max(6, font_size - 3))
    except Exception:
        plt.close(figure)
        raise
    return figure


def _draw_person_png_matplotlib(flat: nx.MultiDiGraph, png_path: Path) -> None:
    """matplotlib fallback for the small per-person subgraph. Raises on
    failure -- render_person_png owns the never-raise contract."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figure = _person_family_figure(flat)
    try:
        png_path.parent.mkdir(parents=True, exist_ok=True)
        # plt.savefig (the current figure, just returned by
        # _person_family_figure) rather than the instance method: the
        # never-raise contract test monkeypatches this exact seam.
        plt.savefig(png_path, dpi=150, bbox_inches="tight")
    finally:
        plt.close(figure)


def render_person_png(
    graph: PersonGraph, person_id: str, png_path: Path, logger: logging.Logger
) -> bool:
    """Best-effort per-person PNG of the subject's immediate-family
    subgraph (immediate_family). Never raises: returns False and logs a
    warning on any failure -- including even building the subgraph --
    so one person's PNG can never abort an export that renders hundreds.
    Graphviz-first (shutil.which("dot"), rendering the small subgraph
    through the shared DOT path) with the matplotlib fallback tuned for
    the 1-15 node set (see _small_png_figsize), mirroring render_png's
    best-effort contract."""
    try:
        flat = immediate_family(graph, person_id)
    except Exception as exc:  # noqa: BLE001 -- best-effort fallback path
        logger.warning("Immediate-family graph for %s unavailable (%s); skipping PNG.", person_id, exc)
        return False

    dot_binary = shutil.which("dot")
    if dot_binary:
        tmp_path = Path(tempfile.mkstemp(suffix=".dot")[1])
        try:
            # Graphviz-level layout guards and the relationship-type edge
            # labels for the small sheet (see _set_dot_layout_guards /
            # _set_dot_edge_labels); stamped only on the per-person flat
            # subgraph, never on the whole-tree export's graph.
            _set_dot_layout_guards(flat)
            _set_dot_edge_labels(flat)
            export_dot(flat, tmp_path)
            # A bounded timeout: a <=15-node graph renders in milliseconds;
            # a hung dot process must degrade to the matplotlib fallback,
            # not stall the whole export.
            subprocess.run(
                [dot_binary, "-Tpng", str(tmp_path), "-o", str(png_path)],
                check=True,
                capture_output=True,
                timeout=30,
            )
            return True
        except Exception as exc:  # noqa: BLE001 -- best-effort fallback path
            logger.warning(
                "Graphviz rendering failed for %s (%s); falling back to matplotlib.", person_id, exc
            )
        finally:
            tmp_path.unlink(missing_ok=True)

    try:
        _draw_person_png_matplotlib(flat, png_path)
        return True
    except Exception as exc:  # noqa: BLE001 -- PNG is a nice-to-have, never fatal
        logger.warning("PNG rendering unavailable for %s (%s); skipping.", person_id, exc)
        return False
