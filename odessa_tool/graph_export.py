"""Generic graph export -- the "graph of all data" deliverable, distinct
from the (confidence-gated) GEDCOM file. Exports the *entire* graph,
including low-confidence edges, since this is meant for visual/manual
triage rather than as an authoritative genealogy record."""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

import networkx as nx

from .graph import PersonGraph
from .models import Person, Relationship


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


def _write_dot_manual(flat: nx.MultiDiGraph, path: Path) -> None:
    lines = ["digraph odessa_graph {"]
    for node, data in flat.nodes(data=True):
        label = str(data.get("label", node)).replace('"', '\\"')
        lines.append(f'  "{node}" [label="{label}"];')
    for u, v, data in flat.edges(data=True):
        label = f"{data.get('type', '')} ({data.get('confidence', 0):.2f})".replace('"', '\\"')
        lines.append(f'  "{u}" -> "{v}" [label="{label}"];')
    lines.append("}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def export_dot(graph: PersonGraph, path: Path) -> None:
    flat = _flatten_graph(graph)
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
    draws the same picture."""
    width = min(8.0, 3.0 + 0.35 * node_count)
    height = min(6.0, 2.2 + 0.25 * node_count)
    return width, height


def _draw_person_png_matplotlib(flat: nx.MultiDiGraph, png_path: Path) -> None:
    """matplotlib fallback for the small per-person subgraph. Raises on
    failure -- render_person_png owns the never-raise contract."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    node_count = max(1, flat.number_of_nodes())
    # Seeded layout: deterministic output for the same family; the small
    # node set needs no tuning beyond the seed, unlike the whole tree.
    pos = nx.spring_layout(flat, seed=42)
    labels = {n: d.get("label", n) for n, d in flat.nodes(data=True)}
    figure = plt.figure(figsize=_small_png_figsize(node_count))
    try:
        nx.draw(
            flat,
            pos,
            labels=labels,
            with_labels=True,
            node_size=1200,
            font_size=10 if node_count <= 6 else 8,
            arrows=True,
        )
        png_path.parent.mkdir(parents=True, exist_ok=True)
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
