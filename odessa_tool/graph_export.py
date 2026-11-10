"""Generic graph export -- the "graph of all data" deliverable, distinct
from the (confidence-gated) GEDCOM file. Exports the *entire* graph,
including low-confidence edges, since this is meant for visual/manual
triage rather than as an authoritative genealogy record."""

from __future__ import annotations

import hashlib
import itertools
import json
import logging
import math
import re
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

#: The breathing pad, in canvas px, two painted node-name boxes must keep
#: on top of their measured widths (antialiasing and rounding live in
#: it); required per colliding pair by the dynamic label-clearance pass
#: (see _name_collision_scale). It is also the vertical clearance below
#: which the measure treats a pair as adjacent -- two boxes disjoint on y
#: by less than this are still measured for horizontal clearance, so a
#: collapsed sub-row stagger cannot slip through as "different row".
_LABEL_GAP_PX = 6.0

#: The hard ceiling of the measured x scale (see _name_collision_scale):
#: bounds a pathological label set the way _small_png_figsize bounds the
#: node count. Real and pooled family names measure far below it.
_LABEL_SCALE_MAX = 4.0

#: The vertical distance, in layout-row units, between the sub-rows of a
#: generational row once the measured fan-out splits it (see
#: _staggered_sheet_layout). One layout row is one unit; the fan-out grows
#: the figure's height by the same factor it grows the painted y span, so
#: this stays a fixed painted gap and can never be squeezed by a crowded
#: sheet. It is a FLOOR: the fan-out raises it whenever the measured y
#: transform says half a row would not clear the fixed _PERSON_NODE_SIZE
#: marker plus the breathing pad, so a sub-row split can never trade a
#: name collision for a node collision.
_SUBROW_Y_DELTA = 0.5


def _person_node_attrs(person: Person, stable_id: str) -> dict:
    """The primitive node attributes every graph export carries. Shared
    by the whole-tree export and the per-person immediate-family
    subgraph, so the two can never drift apart -- a field added here
    surfaces in both. ``stable_id`` is the path-independent content id
    (``PersonGraph.person_stable_id``, D150), additive beside the in-run
    node id so a cross-crawl reader can bind a node without relying on
    the renumbered ``P<n>`` handle."""
    return dict(
        label=person.display_name(),
        stable_id=stable_id,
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
        flat.add_node(person.id, **_person_node_attrs(person, graph.person_stable_id(person)))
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
            person = graph.get_person(pid)
            flat.add_node(pid, **_person_node_attrs(person, graph.person_stable_id(person)))
        except KeyError:
            flat.add_node(pid)  # bare node, as _flatten_graph's auto-created nodes are
    for rel in graph.relationships():
        if rel.person_a in family_ids and rel.person_b in family_ids:
            flat.add_edge(rel.person_a, rel.person_b, **_relationship_edge_attrs(rel))
    return flat


class _ImmediateFamilyIndex:
    """One shared pass over the PersonGraph's relationships backing every
    per-person immediate-family build of a single export (M011 T02):
    each relationship gets a sequence number (its position in
    graph.relationships()' iteration order) and is appended to BOTH
    endpoints' incident lists, and the endpoint set -- every person id
    appearing in any relationship, exactly the set review_export's
    graphs step used to walk the whole graph for itself -- comes out as
    the byproduct.

    The export graphs step used to pay TWO whole-graph walks per
    rendered person (the public immediate_family's selection pass and
    its edge-filter pass): O(people x edges). Building this index ONCE
    and answering every family question from the incident lists keeps
    the whole step O(people + edges), which also keeps the content-hash
    pass (T03) O(people + edges) instead of re-paying a per-person
    family build. This is the honest form of the roadmap's "the
    per-person graph build stops walking the whole PersonGraph per
    render": the measured per-person render cost is pure matplotlib, so
    the walk, not a deepcopy, is what this index removes.

    EXACT-PARITY CONTRACT, pinned over the whole fixture battery in
    tests/test_person_graph_render.py (node sequence, edge sequence
    including parallel-edge keys and data dicts, byte-identical
    renders): immediate_family(person_id) must produce exactly what the
    public immediate_family(graph, person_id) produces. The sequence
    numbers make that hold by construction -- the union of the family
    members' incident lists, deduplicated and taken in sequence order,
    IS the public builder's edge-filter pass (graph.relationships()
    iterates its underlying edges in that same order), so the flat
    graph's edge insertion order, which the rendered SVG's artist draw
    order (z-order of the arrow patches) depends on, is reproduced
    exactly. The index is a snapshot: the graph is not mutated between
    build and use (the export reads only), and an unknown subject still
    raises KeyError through the same get_person guard the public
    builder leads with."""

    def __init__(self, graph: PersonGraph) -> None:
        self._graph = graph
        self._relationships: list[Relationship] = []
        self._incident: dict[str, list[int]] = {}
        self.endpoint_ids: set[str] = set()
        for seq, rel in enumerate(graph.relationships()):
            self._relationships.append(rel)
            self._incident.setdefault(rel.person_a, []).append(seq)
            self._incident.setdefault(rel.person_b, []).append(seq)
            self.endpoint_ids.add(rel.person_a)
            self.endpoint_ids.add(rel.person_b)

    @classmethod
    def build(cls, graph: PersonGraph) -> "_ImmediateFamilyIndex":
        """The ONE whole-graph relationships walk an export pays per run:
        every per-person family and the endpoint set come out of this
        single pass."""
        return cls(graph)

    def immediate_family(self, person_id: str) -> nx.MultiDiGraph:
        """Exactly the public immediate_family(graph, person_id), built
        from the shared incident lists instead of two whole-graph walks:
        family_ids is the subject plus the other endpoints of its own
        incident edges (the same self-edge exclusion the public
        builder's selection pass has), and the family edges are the
        union of every family member's incident list -- which captures
        neighbor-neighbor edges like the parents' spouse edge on a
        child's sheet -- deduplicated by sequence number and taken in
        sequence order, restricted to edges whose BOTH endpoints are
        family members (the union alone would also admit a
        family-member's edge into an out-of-family relative, which the
        public builder's filter drops)."""
        self._graph.get_person(person_id)  # unknown subject: raise, don't render a wrong or empty graph
        family_ids = {person_id}
        for seq in self._incident.get(person_id, ()):
            rel = self._relationships[seq]
            if rel.person_a == person_id and rel.person_b != person_id:
                family_ids.add(rel.person_b)
            elif rel.person_b == person_id and rel.person_a != person_id:
                family_ids.add(rel.person_a)
        family_seqs: set[int] = set()
        for fid in family_ids:
            family_seqs.update(self._incident.get(fid, ()))
        flat = nx.MultiDiGraph()
        for pid in sorted(family_ids):
            try:
                person = self._graph.get_person(pid)
                flat.add_node(pid, **_person_node_attrs(person, self._graph.person_stable_id(person)))
            except KeyError:
                flat.add_node(pid)  # bare node, as _flatten_graph's auto-created nodes are
        for seq in sorted(family_seqs):
            rel = self._relationships[seq]
            if rel.person_a in family_ids and rel.person_b in family_ids:
                flat.add_edge(rel.person_a, rel.person_b, **_relationship_edge_attrs(rel))
        return flat


def _family_content_hash(flat: nx.MultiDiGraph, subject_id: str) -> str:
    """Content hash of one per-person immediate-family flat graph (M011
    T03, D082): the sha256 hexdigest over the canonical JSON payload

        {"subject": <subject id>,
         "nodes": [[<node id>, {<attr>: <value> ...}], ...],
         "edges": [[<u>, <v>, <key>, {<attr>: <value> ...}], ...]}    (edge order kept)

    with json.dumps(..., sort_keys=True, ensure_ascii=False). sort_keys
    orders the dict keys while the LISTS keep the flat graph's own
    insertion order -- node ids in sorted-family order, edges in the
    exact sequence the renderer drew -- so the payload pins every byte
    of the family a re-render would reproduce.

    The hash MUST cover the subject id and the node ids, not just the
    family's shape: every node's SVG carries person-page hyperlinks that
    embed the person ids (person_page_href), so two structurally
    identical families for two different persons must hash DIFFERENTLY
    -- otherwise a warm re-export could skip person B's render and serve
    person A's SVG (with A's links) on B's person page. Node and edge
    attrs are covered because a family sheet's content IS its labels and
    evidence -- a changed birth year or confidence is a changed sheet.

    This hashes CONTENT, not the renderer: the byte-deterministic
    renderer (svg.hashsalt pinned, Date=None metadata, fixed Creator --
    the MEM231/section-24 reproducibility pins) makes hash(family
    content) determine the SVG bytes, which is exactly what makes the
    render skip observationally silent. A future renderer whose output
    bytes change for the same content must invalidate every recorded
    hash by bumping the sidecar's schema (review_export's sidecar
    contract) -- never by re-salting this hash.

    All attribute values are the str/int/float primitives
    _person_node_attrs/_relationship_edge_attrs build, so this is a
    pure function of (flat, subject_id).
    """
    payload = {
        "subject": subject_id,
        "nodes": [[nid, dict(flat.nodes[nid])] for nid in flat.nodes],
        "edges": [
            [u, v, key, dict(data)]
            for u, v, key, data in flat.edges(keys=True, data=True)
        ],
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()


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
    the render stays honest, just compressed). The layout is the
    deterministic generational slot computation
    (_person_graph_positions) -- no RNG -- so the same family always
    draws the same picture. Nodes draw at the fixed _PERSON_NODE_SIZE
    (matplotlib marker area, points^2); _person_graph_positions keeps
    same-row neighbors a full slot apart so nothing overlaps at that
    size (measured in tests/test_person_graph_render.py) -- and the
    sheet painters stretch that grid dynamically whenever the painted
    label geometry says a same-row pair would collide
    (_person_family_figure_common, measured on the real renderer),
    fanning a row onto vertically-gapped sub-rows when the horizontal
    stretch would have to exceed _LABEL_SCALE_MAX
    (_staggered_sheet_layout)."""
    width = min(8.0, 3.0 + 0.35 * node_count)
    height = min(6.0, 2.2 + 0.25 * node_count)
    return width, height


def _person_figsize(node_count: int, x_scale: float = 1.0) -> tuple[float, float]:
    """The per-person sheet's figure size: _small_png_figsize's documented
    node-count shape, with the width multiplied by the measured
    label-clearance scale (see _name_collision_scale). Widening the slot
    grid WITHOUT widening the figure leaves every physical gap exactly as
    tight as before -- the same pixels merely map to more data units --
    so the measured scale multiplies both together and the sheet grows
    the physical gap it needs; bbox_inches='tight' crops the saved bytes
    to the painted extent, so the grown width only reaches the output
    when the labels demand it. The node-count cap continues to bound the
    unit-slot sheet; the scale itself is bounded by _LABEL_SCALE_MAX.
    When the measured requirement reaches that ceiling the width can no
    longer answer it, so height -- not this width -- carries the fan-out
    (_staggered_sheet_layout)."""
    width, height = _small_png_figsize(node_count)
    return width * x_scale, height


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

# The three generational rows of the per-person sheet (see
# _person_graph_positions): parents on top, the subject with its
# siblings in the middle, the marriage(s) and children below. Fixed y
# values one unit apart; x is a slot grid around the subject's column.
_ROW_Y_PARENTS = 2.0
_ROW_Y_MIDDLE = 1.0
_ROW_Y_CHILDREN = 0.0


def _birth_year(attrs: dict) -> int | None:
    """A node's recorded birth year as an int, or None when the
    flattened birth_year attribute is absent (a bare node) or carries
    no four-digit year. The first 4-digit run is the year ('abt 1905'
    -> 1905); anything else honestly declines to order."""
    match = re.search(r"\d{4}", str(attrs.get("birth_year") or ""))
    return int(match.group()) if match else None


def _birth_order(flat: nx.MultiDiGraph, nodes: list) -> list:
    """The documented order rule for a row's flanking members: birth
    year ascending where recorded (oldest left); a node whose year is
    unknown follows every known year, in stable person-id order -- the
    documented fallback, because ids are the only other stable key the
    flattened node shape carries."""

    def key(node):
        year = _birth_year(flat.nodes[node])
        return (0, year, node) if year is not None else (1, 0, node)

    return sorted(nodes, key=key)


def _flank_offsets(ordered: list) -> dict:
    """Left/right slot offsets for an ordered (oldest-first) flanker
    list around its anchor column: the older half ((n+1)//2 of them)
    takes the left slots with the oldest farthest out, the younger half
    the right slots nearest in -- so reading the row left to right
    ascends the same order on both sides of the anchor, and the
    anchor's own column is left free (the anchor node sits there)."""
    left = ordered[: (len(ordered) + 1) // 2]
    right = ordered[(len(ordered) + 1) // 2 :]
    offsets = {node: float(-(len(left) - j)) for j, node in enumerate(left)}
    offsets.update({node: float(j + 1) for j, node in enumerate(right)})
    return offsets


_ROLE_PRIORITY = ("parent", "spouse", "child", "sibling")


def _subject_roles(flat: nx.MultiDiGraph, subject_id: str) -> dict:
    """Every one-hop node classified by its edge(s) to the subject:
    parent (a parent-child edge into the subject), spouse, child (a
    parent-child edge out of the subject), sibling -- first match in
    that fixed priority when messy data gives one node several kinds.
    An edge of an unrecognized type parks its node in the sibling tier
    (the honest last resort: it is a one-hop relative of unrecorded
    kind, and the sibling flank is where unclassifiable company sits).
    Returns role -> person-id-sorted node lists."""
    kinds: dict[str, set] = {}
    for u, v, data in flat.edges(data=True):
        if u != subject_id and v != subject_id:
            continue
        other = v if u == subject_id else u
        if other == subject_id:
            continue  # defensive: a self-loop classifies nobody
        edge_type = data.get("type")
        if edge_type == "parent-child":
            kind = "child" if u == subject_id else "parent"
        elif edge_type == "spouse":
            kind = "spouse"
        else:  # "sibling", or an unrecognized type (see docstring)
            kind = "sibling"
        kinds.setdefault(other, set()).add(kind)
    roles: dict[str, list] = {role: [] for role in _ROLE_PRIORITY}
    for node in sorted(kinds):
        for role in _ROLE_PRIORITY:
            if role in kinds[node]:
                roles[role].append(node)
                break
    return roles


def _child_spouse_anchor(flat: nx.MultiDiGraph, child: str, spouses: list) -> str | None:
    """The one spouse the subgraph itself anchors a child to: a
    parent-child edge with the spouse as the parent (the stored
    parent -> child direction) and this child as the child. None when
    the shape Siedkamp not resolve -- no spouse in the sheet is the child's
    parent, or more than one is (an ambiguous step-family) -- and the
    conservative answer in both cases is to center the child under the
    subject rather than guess which marriage it belongs to."""
    anchors = {
        u
        for u, v, data in flat.edges(data=True)
        if data.get("type") == "parent-child" and v == child and u in spouses
    }
    return next(iter(anchors)) if len(anchors) == 1 else None


def _person_graph_positions(flat: nx.MultiDiGraph, subject_id: str) -> dict:
    """Deterministic generational slot layout for the per-person
    immediate family: three fixed rows computed purely from the
    flattened one-hop subgraph and the subject id -- no RNG, no
    iteration, no convergence, so two computations of the same family
    yield identical positions (pinned by test; this replaced the
    seeded spring_layout used through M007). Returns node id ->
    (x, y), the shape nx.draw takes. The figure painter may multiply
    these x values by a measured label-clearance factor
    (_person_sheet_positions) and, past that factor's ceiling, fan a row
    onto vertically-gapped sub-rows (_staggered_sheet_layout); this
    function itself always answers the unit slot grid -- scale-free, so
    the fixture pins measure the layout this module promises, not a
    renderer's current font metrics.

    Rows (fixed y, x slots around the subject's column x=0):
    - top row: the subject's parents, person-id order left to right,
      centered as a group on the subject's column -- two parents sit
      adjacent so their own spouse edge (present in the subgraph)
      reads between them; a single parent sits alone at x=0.
    - middle row: the subject alone at x=0, its siblings flanking left
      and right in _birth_order (oldest farthest left; the older half
      of the sibling list takes the left side).
    - bottom row: the marriage(s) and children, the spouse(s)
      anchoring the children's row. A single spouse with no unattached
      children sits at x=0 so the marriage edge drops straight down
      from the subject, its children flanking it in _birth_order. Each
      child attaches to the one spouse the subgraph names as its
      parent (_child_spouse_anchor); a child no spouse resolves to (or
      an ambiguous step-family shape) joins the unattached children,
      which center under the subject as a group -- they may occupy
      x=0 itself, the subject sits a row above. With unattached
      children present, or several spouses, the spouse groups pack
      around that center in spouse order -- first half left, the rest
      right, one empty slot between neighboring groups, the subject's
      column kept clear between the two sides -- so reading the row
      left to right is still spouse order.

    Spouse order is stable person-id order: the flattened edge shape
    (type/confidence/pattern/source_url/evidence) carries no marriage
    year, so the marriage-year tier of the ordering rule has nothing
    to read today -- the person-id fallback is the operative tier and
    stays stable for the same family across runs.

    A node carrying several relationship kinds to the subject takes
    exactly one role, first match in the parent > spouse > child >
    sibling priority (_subject_roles); a node whose edge type is
    unrecognized flanks the subject like a sibling."""
    roles = _subject_roles(flat, subject_id)
    pos = {subject_id: (0.0, _ROW_Y_MIDDLE)}

    # Top row: parents centered as a group on the subject's column.
    parents = roles["parent"]  # already person-id sorted
    for i, node in enumerate(parents):
        pos[node] = (i - (len(parents) - 1) / 2.0, _ROW_Y_PARENTS)

    # Middle row: siblings flank the subject, oldest farthest left.
    for node, offset in _flank_offsets(_birth_order(flat, roles["sibling"])).items():
        pos[node] = (offset, _ROW_Y_MIDDLE)

    # Bottom row: spouse-anchored child groups around the unattached
    # children's span.
    spouses = roles["spouse"]
    attached = {spouse: [] for spouse in spouses}
    unattached = []
    for child in roles["child"]:
        anchor = _child_spouse_anchor(flat, child, spouses)
        if anchor is None:
            unattached.append(child)
        else:
            attached[anchor].append(child)
    groups = [(spouse, _birth_order(flat, attached[spouse])) for spouse in spouses]
    unattached = _birth_order(flat, unattached)

    if not groups:
        # No marriage in the sheet: the children (if any) center under
        # the subject as a group, birth order left to right.
        for i, node in enumerate(unattached):
            pos[node] = (i - (len(unattached) - 1) / 2.0, _ROW_Y_CHILDREN)
    elif not unattached and len(groups) == 1:
        # The dominant real shape: the marriage drops straight down from
        # the subject; the children flank their spouse.
        spouse, kids = groups[0]
        pos[spouse] = (0.0, _ROW_Y_CHILDREN)
        for node, offset in _flank_offsets(kids).items():
            pos[node] = (offset, _ROW_Y_CHILDREN)
    else:
        # Unattached children and/or several marriages: the unattached
        # span centers on the subject's column; the spouse groups pack
        # around it in spouse order, one empty slot between neighbors.
        u_span = (len(unattached) - 1) / 2.0 if unattached else 0.0
        for i, node in enumerate(unattached):
            pos[node] = (i - u_span, _ROW_Y_CHILDREN)
        groups_left = groups[: (len(groups) + 1) // 2]
        groups_right = groups[(len(groups) + 1) // 2 :]
        cursor = -u_span - 2.0  # right edge of the innermost left group
        for spouse, kids in reversed(groups_left):
            offsets = _flank_offsets(kids)
            spouse_x = cursor - max(offsets.values(), default=0.0)
            pos[spouse] = (spouse_x, _ROW_Y_CHILDREN)
            for node, offset in offsets.items():
                pos[node] = (spouse_x + offset, _ROW_Y_CHILDREN)
            cursor = spouse_x + min(offsets.values(), default=0.0) - 2.0
        cursor = u_span + 2.0  # left edge of the innermost right group
        for spouse, kids in groups_right:
            offsets = _flank_offsets(kids)
            spouse_x = cursor - min(offsets.values(), default=0.0)
            pos[spouse] = (spouse_x, _ROW_Y_CHILDREN)
            for node, offset in offsets.items():
                pos[node] = (spouse_x + offset, _ROW_Y_CHILDREN)
            cursor = spouse_x + max(offsets.values(), default=0.0) + 2.0
    return pos


def _person_sheet_positions(
    flat: nx.MultiDiGraph, subject_id: str, x_scale: float
) -> dict:
    """The per-person sheet's layout at one x scale: the deterministic
    unit-slot generational layout (_person_graph_positions, which stays
    scale-free and is measured over the fixture battery), with every x
    coordinate multiplied by the measured label-clearance factor. The y
    rows never stretch here -- the generational separation is already
    far above any text height. The vertical fan-out is a separate
    measured decision taken over the painted sheet
    (_staggered_sheet_layout), so this function keeps answering the same
    three-row grid at any x scale."""
    pos = _person_graph_positions(flat, subject_id)
    if x_scale == 1.0:
        return pos
    return {node: (x * x_scale, y) for node, (x, y) in pos.items()}


def _name_collision_scale(figure, name_texts, gap_px: float = _LABEL_GAP_PX) -> float:
    """The measured x-scale factor (>= 1.0) that separates this painted
    sheet's node-name labels: any two name boxes that are NOT already
    clear of each other on the y axis -- their vertical gap is narrower
    than the breathing pad gap_px, whether their painted extents overlap
    (the same generational row) or only graze (two sub-rows of a vertical
    fan-out) -- must sit (width_i + width_j)/2 + gap_px apart center to
    center, and the returned factor is the tightest such pair's
    required/actual ratio, so the one repaint that follows multiplies
    every such gap by exactly what the widest pair needs (a same-factor
    scale multiplies every physical gap while painted text never changes
    width -- the ratio holds by construction).

    The skip is a MEASURED clearance, never a row assumption: a pair is
    passed untouched only when its painted boxes really do clear the
    breathing pad on the y axis (a full generational row, or a fan-out
    sub-row at least _SUBROW_Y_DELTA / the marker floor away). A
    narrower stagger -- a dropped or half-collapsed fan-out -- leaves two
    name boxes disjoint by a pixel or two while still grazing, and that
    pair must still be measured; reading "different row" off the painted
    y extents instead would wave it through as clear.

    Measured on this figure's real renderer, over the NAME artists only:
    the same labels, fixed font sizes and fonts always measure the same
    factor, so renders stay byte-deterministic through this pass. Edge
    labels are deliberately not consulted -- they place themselves
    against the final geometry through _place_edge_labels, whose own
    placement already keeps every label clear of every name box, and
    baking them in here would make the two passes fight."""
    renderer = figure.canvas.get_renderer()
    boxes = [t.get_window_extent(renderer) for t in name_texts]
    worst = 1.0
    for box_i, box_j in itertools.combinations(boxes, 2):
        vertical_gap = max(
            min(box_i.y0, box_i.y1) - max(box_j.y0, box_j.y1),
            min(box_j.y0, box_j.y1) - max(box_i.y0, box_i.y1),
        )
        if vertical_gap >= gap_px:
            continue  # real painted clearance on the y axis: nothing to answer
        required = 0.5 * (box_i.width + box_j.width) + gap_px
        actual = abs((box_i.x0 + box_i.width / 2.0) - (box_j.x0 + box_j.width / 2.0))
        if actual <= 0.0:  # degenerate coincidence: bound hard
            return _LABEL_SCALE_MAX
        worst = max(worst, required / actual)
    return min(max(worst, 1.0), _LABEL_SCALE_MAX)


def _paint_person_sheet(
    flat: nx.MultiDiGraph,
    subject_id: str,
    x_scale: float,
    with_links: bool,
    *,
    pos: dict | None = None,
    height_scale: float = 1.0,
    name_map_out: dict | None = None,
) -> tuple:
    """One paint pass of the per-person immediate-family sheet: the
    granular calls nx.draw makes internally, in the same order (nodes,
    then edges with arrows, then the node names) plus ax.set_axis_off()
    which nx.draw also performs -- the exact shape every per-person
    renderer has drawn since M007 -- then the collision-aware
    _place_edge_labels pass on the fixed transform. `with_links` bakes
    the clickable store's hyperlinks (see _person_family_figure_svg):
    per-point urls on the one node PathCollection (the single-node hole
    is defeated there) plus per-artist urls on each name Text.

    `pos` is the explicit layout to paint (default: the measured
    horizontal grid _person_sheet_positions at `x_scale`);
    `height_scale` grows the figure's height -- the vertical fan-out's
    counterpart to `x_scale` (see _staggered_sheet_layout), which leaves
    the x geometry untouched. `name_map_out`, when given, receives the
    node-id -> name Text mapping so the caller can measure per-node
    boxes instead of the anonymous `name_texts` list.

    Returns (figure, name_texts); _person_family_figure_common owns the
    figure's lifetime and closes every figure it receives."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    node_count = max(1, flat.number_of_nodes())
    if pos is None:
        pos = _person_sheet_positions(flat, subject_id, x_scale)
    labels = {n: d.get("label", n) for n, d in flat.nodes(data=True)}
    font_size = 10 if node_count <= 6 else 8
    width, height = _person_figsize(node_count, x_scale)
    figure = plt.figure(figsize=(width, height * height_scale))
    try:
        ax = figure.add_subplot(111)
        nodes = nx.draw_networkx_nodes(flat, pos, ax=ax, node_size=_PERSON_NODE_SIZE)
        if with_links:
            urls = [person_page_href(node) for node in flat.nodes]
            if len(urls) == 1:
                urls.append(urls[0])  # the single-node hole: see the SVG builder
            nodes.set_urls(urls)
        nx.draw_networkx_edges(flat, pos, ax=ax, arrows=True)
        names = nx.draw_networkx_labels(
            flat, pos, labels=labels, ax=ax, font_size=font_size
        )
        if name_map_out is not None:
            name_map_out.update(names)
        if with_links:
            for node, name in names.items():
                name.set_url(person_page_href(node))
        ax.set_axis_off()
        figure.canvas.draw()  # fix the autoscaled transform before placement
        _place_edge_labels(flat, pos, ax, max(6, font_size - 3))
    except Exception:
        plt.close(figure)
        raise
    return figure, list(names.values())


def _staggered_sheet_layout(
    figure, name_map: dict, pos: dict
) -> tuple[dict, float]:
    """The measured vertical fan-out of one painted per-person sheet.

    Called only when the painted names demand a horizontal stretch past
    _LABEL_SCALE_MAX (see _person_family_figure_common): widening the
    grid can no longer answer the collision, so this redistributes each
    generational row's members onto vertically-gapped sub-rows instead.

    Every step is measured on the real renderer geometry it receives --
    the painted name boxes of `figure` and that figure's live data
    transform -- and every choice is deterministic: rows are walked
    top-to-bottom, members left-to-right by their painted x, and each
    member takes the first sub-row whose previous member it clears, else
    opens the next sub-row (birth order is already baked into the row's
    x order by _person_graph_positions, so a sub-row reads oldest-first
    exactly like the single-row layout). No RNG, no iteration: the same
    family always draws the same picture.

    Clearance is the same measured rule _name_collision_scale applies --
    (width_i + width_j)/2 + _LABEL_GAP_PX px between two same-row name
    centers -- plus the fixed marker diameter, so a sub-row also keeps
    the _PERSON_NODE_SIZE circles apart. Sub-rows sit at least
    _SUBROW_Y_DELTA apart (the top row fans upward, later rows
    downward, every row below pushed by the rows above it); the floor
    rises to the marker diameter plus the breathing pad measured as a
    fraction of a layout row, so the fan-out can never trade a name
    collision for a node collision even on the smallest painted sheet.
    Because that floor always leaves more than _LABEL_GAP_PX px of
    painted vertical clearance between neighboring sub-rows, packing
    each sub-row on the horizontal rule only is sound -- and
    _name_collision_scale still verifies the painted result against the
    real boxes, so a stagger narrower than this floor would be measured
    as the collision it is rather than waved through as "different row".
    `height_scale` grows the figure by the painted y span's growth, so a
    fixed gap stays a fixed gap.

    Returns (staggered pos, height_scale); the caller paints that layout
    with the same x_scale it measured here."""
    ax = figure.axes[0]
    renderer = figure.canvas.get_renderer()
    # px per one layout unit on this painted transform (axes are linear).
    origin = ax.transData.transform((0.0, 0.0))
    unit_x_px = ax.transData.transform((1.0, 0.0))[0] - origin[0]
    unit_y_px = ax.transData.transform((0.0, 1.0))[1] - origin[1]
    if not math.isfinite(unit_x_px) or unit_x_px <= 0.0:  # degenerate axes
        unit_x_px = 1.0
    node_diameter_px = 2.0 * math.sqrt(_PERSON_NODE_SIZE / math.pi) * figure.dpi / 72.0
    subrow_delta = _SUBROW_Y_DELTA
    if math.isfinite(unit_y_px) and unit_y_px > 0.0:
        subrow_delta = max(
            subrow_delta, (node_diameter_px + _LABEL_GAP_PX) / unit_y_px
        )

    rows: dict[float, list] = {}
    for node, (_x, y) in pos.items():
        rows.setdefault(y, []).append(node)

    # Greedy first-fit packing: a member joins the first sub-row whose
    # last member it clears, else opens a new one.
    subrow_index: dict[str, int] = {}
    for row_nodes in rows.values():
        open_subrows: list[dict] = []  # [{"last": node, "half_width": px}]
        for node in sorted(row_nodes, key=lambda n: (pos[n][0], n)):
            half_width = name_map[node].get_window_extent(renderer).width / 2.0
            for index, subrow in enumerate(open_subrows):
                distance = (pos[node][0] - pos[subrow["last"]][0]) * unit_x_px
                required = max(
                    half_width + subrow["half_width"] + _LABEL_GAP_PX,
                    node_diameter_px,
                )
                if distance >= required:
                    subrow["last"] = node
                    subrow["half_width"] = half_width
                    subrow_index[node] = index
                    break
            else:
                open_subrows.append({"last": node, "half_width": half_width})
                subrow_index[node] = len(open_subrows) - 1

    # Vertical assignment: the top row fans upward, every later row fans
    # downward from a base pushed below the rows already fanned above it.
    ordered_rows = sorted(rows, reverse=True)
    offsets: dict[str, float] = {}
    shift = 0.0
    for position, y in enumerate(ordered_rows):
        depth = max(subrow_index[node] for node in rows[y])
        for node in rows[y]:
            fan = subrow_index[node] * subrow_delta
            offsets[node] = fan if position == 0 else fan - shift
        if position > 0:
            shift += depth * subrow_delta

    staggered = {
        node: (x, y + offsets[node]) for node, (x, y) in pos.items()
    }
    old_span = max(y for _x, y in pos.values()) - min(y for _x, y in pos.values())
    new_span = max(y for _x, y in staggered.values()) - min(
        y for _x, y in staggered.values()
    )
    height_scale = max(1.0, new_span / old_span) if old_span > 0.0 else 1.0
    return staggered, height_scale


def _staggered_person_sheet(
    flat: nx.MultiDiGraph, subject_id: str, with_links: bool
):
    """The measured vertical fan-out path of the per-person sheet: paint
    once at the _LABEL_SCALE_MAX horizontal ceiling -- the widest the
    documented slot stretch may go -- and, only if that still leaves two
    painted name boxes colliding, split the colliding rows onto
    sub-rows (_staggered_sheet_layout) and paint once more.

    A family whose measured requirement merely reaches the ceiling
    without actually colliding therefore keeps the single-row sheet; the
    pathological shape pays at most three paints total (unit grid, cap
    grid, fanned grid), and every measurement happens on this figure's
    real renderer, so the result stays byte-deterministic. Returns the
    open figure it decides on; the caller closes anything else."""
    import matplotlib.pyplot as plt

    name_map: dict = {}
    capped, capped_texts = _paint_person_sheet(
        flat,
        subject_id,
        _LABEL_SCALE_MAX,
        with_links,
        name_map_out=name_map,
    )
    if _name_collision_scale(capped, capped_texts) <= 1.0:
        return capped  # the ceiling alone separated the labels
    try:
        pos = _person_sheet_positions(flat, subject_id, _LABEL_SCALE_MAX)
        staggered, height_scale = _staggered_sheet_layout(capped, name_map, pos)
        sheet, _texts = _paint_person_sheet(
            flat,
            subject_id,
            _LABEL_SCALE_MAX,
            with_links,
            pos=staggered,
            height_scale=height_scale,
        )
        return sheet
    finally:
        plt.close(capped)


def _person_family_figure_common(
    flat: nx.MultiDiGraph, subject_id: str, with_links: bool
):
    """Build the per-person immediate-family figure with the dynamic
    label-clearance contract (the M009 operator fix: unit slots are
    narrower than a rendered name at corpus length, so same-row names
    collided): paint the sheet at the unit slot grid, measure the
    painted name labels on the real renderer (_name_collision_scale),
    and -- only when a same-row pair would overlap -- repaint ONCE with
    the x slots and the figure width both multiplied by the measured
    factor, so the physical gap the labels need actually appears.

    At most two paints, by construction: scaling slots and figure by the
    same factor multiplies every physical same-row gap by exactly that
    factor while painted text never changes width, so the repaint
    satisfies the tightest pair by design and a second measure pass is
    intentionally not spent. When no pair collides -- the common family
    -- the sheet costs one paint and paints exactly as it did before
    this pass existed.

    One exception carries the contract past the documented horizontal
    ceiling: when the measured factor reaches _LABEL_SCALE_MAX the slot
    stretch is spent, and a remaining collision is answered vertically
    instead -- _staggered_person_sheet fans the colliding rows onto
    sub-rows and grows the figure's height, never its width, so the
    result stays bounded the way the cap promises. The same vertical
    answer is the defensive fallback if an in-cap stretch ever paints a
    residual collision (the measured promise is exact in theory, so this
    path exists only so the readable-names contract can never be left
    unenforced by a geometry quirk)."""
    first, name_texts = _paint_person_sheet(flat, subject_id, 1.0, with_links)
    scale = _name_collision_scale(first, name_texts)
    if scale <= 1.0:
        return first
    import matplotlib.pyplot as plt

    try:
        if scale >= _LABEL_SCALE_MAX:
            return _staggered_person_sheet(flat, subject_id, with_links)
        repainted, repainted_texts = _paint_person_sheet(
            flat, subject_id, scale, with_links
        )
        if _name_collision_scale(repainted, repainted_texts) <= 1.0:
            return repainted
        try:
            return _staggered_person_sheet(flat, subject_id, with_links)
        finally:
            plt.close(repainted)  # residual: answer the collision vertically
    finally:
        plt.close(first)


def _person_family_figure(flat: nx.MultiDiGraph, subject_id: str):
    """Build the per-person immediate-family matplotlib figure:
    deterministic generational positions (see _person_graph_positions,
    which needs the subject's id), node labels, and every edge labeled
    with its relationship type through the same _edge_label string the
    DOT path writes -- aggregated per unordered pair and drawn once
    between the two nodes, in a small horizontal font so the text
    stays legible and inside the sheet.

    The draw is two-phase: nodes and edges first (with the node names),
    whose artists fix the axes transform, then the collision-aware label
    placement pass on the fixed transform -- plus the shared dynamic
    label-clearance pass (_person_family_figure_common), which may
    repaint once with the x slots stretched when same-row names collide,
    or fan the rows onto sub-rows when that stretch hits its ceiling.
    Returns the open figure; _draw_person_png_matplotlib saves and
    closes it, and tests capture it to measure the real painted
    geometry."""
    return _person_family_figure_common(flat, subject_id, with_links=False)


def _draw_person_png_matplotlib(
    flat: nx.MultiDiGraph, person_id: str, png_path: Path
) -> None:
    """matplotlib fallback for the small per-person subgraph. Raises on
    failure -- render_person_png owns the never-raise contract."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figure = _person_family_figure(flat, person_id)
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
        _draw_person_png_matplotlib(flat, person_id, png_path)
        return True
    except Exception as exc:  # noqa: BLE001 -- PNG is a nice-to-have, never fatal
        logger.warning("PNG rendering unavailable for %s (%s); skipping.", person_id, exc)
        return False


# --------------------------------------------------------- per-person SVG

#: The hover-scoping class every per-person SVG carries on its root
#: <svg> element. The internal <style> _scoped_hover_style injects
#: scopes every selector by it, so the highlight stays inside this one
#: graph -- including once the explorer inlines the SVG into a page
#: (M008 T05), where an SVG's internal <style> becomes document-global
#: CSS: nothing that is not under this class, and inside it nothing
#: without an <a>, can light up.
_PERSON_SVG_ROOT_CLASS = "odessa-family-graph"

#: The fixed svg.hashsalt of the per-person SVG renders. matplotlib
#: salts every generated element id with a fresh uuid4 per render when
#: the rcParam is None, which would make two exports of the same family
#: differ byte-for-byte in their clip-path ids.
_PERSON_SVG_HASHSALT = "odessa-tool"

#: The hover highlight colors of the per-person SVG (scoped by
#: _PERSON_SVG_ROOT_CLASS; see _scoped_hover_style).
_PERSON_SVG_HOVER_FILL = "#ffcc33"
_PERSON_SVG_HOVER_STROKE = "#b26b00"

#: The link-target contract of the per-person SVG (defined here, once;
#: M008 T04's serve side and T05's shell restate it locally -- the
#: explorer source pin forbids importing this module there -- and their
#: drift pins hold the restatements to this template, the
#: _GRAPH_NAME_RE precedent): every node's hyperlink is the explorer
#: shell's person-selection URL, a query param on the shell root (e.g.
#: "/?person=P3"), so a node click is native anchor navigation -- same
#: tab, new tab, middle click -- with no JavaScript in the graph.
PERSON_PAGE_URL_TEMPLATE = "/?person={person_id}"


def person_page_href(person_id: str) -> str:
    """The explorer shell person-selection URL for one person id -- the
    href every node of a per-person SVG carries (see
    PERSON_PAGE_URL_TEMPLATE). Person ids are "P" plus digits, so the
    value needs no URL quoting."""
    return PERSON_PAGE_URL_TEMPLATE.format(person_id=person_id)


def _scoped_hover_style(svg_bytes: bytes) -> bytes:
    """Finish a saved per-person SVG: stamp the hover-scoping class on
    the root <svg> element and inject the <style> that highlights a
    hovered node -- plain CSS, no JavaScript (the T02 spike outcome:
    matplotlib cannot scope this itself, so the bytes get deterministic
    string surgery after the save).

    The rules need !important because matplotlib bakes each circle's
    fill/stroke and each text's font shorthand into inline style
    attributes, which otherwise beat any stylesheet rule. The path and
    use selectors cover both shapes the SVG backend emits for a point
    of a path collection (the optimized branch draws <use> elements
    referencing <defs>, the plain branch <path>s). The hover highlight
    is per anchor: the circle's anchor holds only the marker, the
    name's only the text, and plain CSS cannot cross the two sibling
    groups -- hovering the circle lights the circle, hovering the name
    lights the name, which is the granularity the contract claims.

    Deterministic: the root <svg> is the first "<svg " in the file (the
    DOCTYPE carries no such token), the class lands inside its opening
    tag and the <style> becomes the root element's first child, so two
    exports of the same family still produce identical bytes."""
    text = svg_bytes.decode("utf-8")
    root_open = text.index("<svg ")
    root_end = text.index(">", root_open)  # end of the root opening tag
    class_attr = f' class="{_PERSON_SVG_ROOT_CLASS}"'
    hover_rule = "{ fill: %s !important; stroke: %s !important; }" % (
        _PERSON_SVG_HOVER_FILL,
        _PERSON_SVG_HOVER_STROKE,
    )
    text_rule = "{ fill: %s !important; }" % _PERSON_SVG_HOVER_STROKE
    style_block = (
        '<style type="text/css">\n'
        f'.{_PERSON_SVG_ROOT_CLASS} a:hover path {hover_rule}\n'
        f'.{_PERSON_SVG_ROOT_CLASS} a:hover use {hover_rule}\n'
        f'.{_PERSON_SVG_ROOT_CLASS} a:hover text {text_rule}\n'
        '</style>\n'
    )
    head = text[:root_end] + class_attr + ">" + style_block
    return (head + text[root_end + 1 :]).encode("utf-8")


def _person_family_figure_svg(flat: nx.MultiDiGraph, subject_id: str):
    """Build the per-person immediate-family figure for the SVG render:
    the same paint pass as the PNG figure (shared through
    _paint_person_sheet / _person_family_figure_common -- nodes, edges
    and node names first (whose artists fix the axes transform), then
    the collision-aware _place_edge_labels pass, plus the dynamic
    label-clearance repaint), over the same deterministic
    _person_graph_positions layout, but with every node's marker and
    name carrying its own hyperlink. That is why the SVG render path
    exists separately: nx.draw paints all nodes as ONE PathCollection,
    and per-node <a xlink:href> wrapping in the saved SVG needs
    per-point urls on that collection (set_urls, aligned with
    list(flat.nodes) -- the order draw_networkx_nodes passes the points
    in) plus per-artist urls on each name Text (set_url) -- both
    mechanisms measured to land as anchors in the M008 T02 spike.

    The single-node hole: matplotlib's Collection.draw takes a
    single-path fast path through draw_markers when a collection holds
    exactly one url, and the SVG backend's draw_markers ignores urls --
    so the lone-subject family's circle would silently lose its link.
    The duplicate-url append in _paint_person_sheet (two identical
    urls; the extra one is never consumed by the one-point iteration)
    defeats that gate, pinned by the anchor-count test over the loner
    fixture.

    Everything else mirrors the PNG figure exactly: node markers draw
    through nx.draw_networkx_nodes (the same artist nx.draw would
    paint, at the same _PERSON_NODE_SIZE, so the measured
    label-clearance geometry of the PNG path still holds), edges and
    names through nx.draw_networkx_edges / nx.draw_networkx_labels (the
    same granular calls nx.draw makes internally, in the same order),
    the same figure size, font sizes and edge-label pass, and
    ax.set_axis_off() which nx.draw also performs. Returns the open
    figure; _draw_person_svg_matplotlib saves and closes it."""
    return _person_family_figure_common(flat, subject_id, with_links=True)


def _render_person_svg_bytes_from_flat(
    flat: nx.MultiDiGraph, person_id: str
) -> bytes:
    """Render one per-person family sheet to SVG bytes, without touching
    the filesystem. Raises on failure -- callers own the never-raise /
    error-reporting contract.

    This is the shared render body for the export-time writer
    (``_draw_person_svg_matplotlib``) and the explorer's on-demand
    renderer (``review_graph_render``). Keeping one body means a lazily
    rendered sheet is byte-identical to an export-time rendered one for
    the same flat graph: same figure builder, same rc_context, same
    metadata, same post-save hover-style surgery.

    The rc_context pins the two determinism levers at save time (fonttype
    and hashsalt are consulted during rendering, not figure creation):
    svg.fonttype 'none' is the measured T02 choice -- real selectable
    <text> elements instead of vector glyph paths, 2.2-2.3x smaller on
    the densest fixture families (measured on the shipped two-phase
    figure: Adam's 7-node family 45,519B as path glyphs vs 19,497B as
    text) -- and the fixed hashsalt keeps the generated element ids
    stable. The metadata suppresses the <dc:date> timestamp (matplotlib's
    default would break the byte-determinism contract) and pins the
    Creator (the default names the matplotlib version)."""
    import io

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figure = _person_family_figure_svg(flat, person_id)
    try:
        buffer = io.BytesIO()
        with matplotlib.rc_context(
            {"svg.fonttype": "none", "svg.hashsalt": _PERSON_SVG_HASHSALT}
        ):
            plt.savefig(
                buffer,
                format="svg",
                bbox_inches="tight",
                metadata={"Date": None, "Creator": "odessa-tool"},
            )
        return _scoped_hover_style(buffer.getvalue())
    finally:
        plt.close(figure)


def _draw_person_svg_matplotlib(
    flat: nx.MultiDiGraph, person_id: str, svg_path: Path
) -> None:
    """matplotlib SVG writer for the per-person family sheet. Raises on
    failure -- render_person_svg owns the never-raise contract.

    The save itself lives in ``_render_person_svg_bytes_from_flat`` (the
    shared byte-deterministic body); this writer only puts those bytes on
    disk."""
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_bytes(_render_person_svg_bytes_from_flat(flat, person_id))


def _render_person_svg_from_flat(
    flat: nx.MultiDiGraph, person_id: str, svg_path: Path, logger: logging.Logger
) -> bool:
    """The render body of render_person_svg over an ALREADY-BUILT
    immediate-family flat graph: try/_draw_person_svg_matplotlib/except
    with the same warning text, the same never-raise contract (returns
    False, writes nothing on failure) and the same monkeypatch seams
    (plt.savefig inside _draw_person_svg_matplotlib). The index-driven
    caller renders through this seam when the family came from the
    shared _ImmediateFamilyIndex instead of the public one-shot builder,
    so the graph is never re-walked per render -- and tests monkeypatch
    this seam exactly where render_person_svg used to be patched."""
    try:
        _draw_person_svg_matplotlib(flat, person_id, svg_path)
        return True
    except Exception as exc:  # noqa: BLE001 -- SVG is a nice-to-have, never fatal
        logger.warning("SVG rendering unavailable for %s (%s); skipping.", person_id, exc)
        return False


def render_person_svg(
    graph: PersonGraph, person_id: str, svg_path: Path, logger: logging.Logger
) -> bool:
    """Best-effort per-person SVG of the subject's immediate family
    (immediate_family): the clickable M008 store. Never raises:
    returns False and logs a warning on any failure -- including even
    building the subgraph -- mirroring render_person_png's contract so
    one person's SVG can never abort an export that renders hundreds.
    The flat build stays on the public one-shot immediate_family; the
    render body (the never-raise try/except with the same warning text)
    lives in _render_person_svg_from_flat, the seam the index-driven
    export graphs step also calls.

    matplotlib ONLY: the Graphviz-first chain (shutil.which("dot")
    subprocess) of the PNG path renders raster sheets and cannot bake
    per-node hyperlinks, so it retires from the per-person SVG path
    entirely -- while the whole-tree render_png / export_dot paths
    stay untouched. Every node (circle and name) hyperlinks to the
    explorer shell's person-selection URL (person_page_href, the
    link-target contract), the bytes carry the scoped hover CSS, and
    two exports of the same family are byte-identical (no date, no
    uuid salt, fixed creator)."""
    try:
        flat = immediate_family(graph, person_id)
    except Exception as exc:  # noqa: BLE001 -- best-effort contract
        logger.warning(
            "Immediate-family graph for %s unavailable (%s); skipping SVG.", person_id, exc
        )
        return False
    return _render_person_svg_from_flat(flat, person_id, svg_path, logger)
