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


def _flatten_graph(graph: PersonGraph) -> nx.MultiDiGraph:
    """Build a copy with only primitive node/edge attributes, since
    GraphML/DOT can't serialize dataclasses or sets directly."""
    flat = nx.MultiDiGraph()
    for person in graph.people():
        flat.add_node(
            person.id,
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
    for rel in graph.relationships():
        flat.add_edge(
            rel.person_a,
            rel.person_b,
            type=rel.type,
            confidence=rel.confidence,
            pattern=rel.evidence.pattern_name,
            source_url=rel.evidence.document_url,
            evidence=rel.evidence.snippet_text[:300],
        )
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
