"""Measure the per-person SVG rendering cost for the review graphs store
(M008/S01 per-person family SVGs; the graphs step of export_review).

This script is OFFLINE and CACHE-FREE by construction: it never touches
.odessa_cache, never constructs an HTTP session, and never opens a
network connection (tests/test_measure_review_graphs_cost.py pins both
by monkeypatching socket and by asserting no cache/http import).  It
builds a deterministic family-shaped synthetic graph -- numbered
Given####/Surname#### couples across 2-3 generations with 1-3 children
each (so most of the ~200 people have one-hop family edges), plus a few
isolated people to exercise honest absent entries -- runs the REAL
export_review with a review_graphs_dir into a temporary directory, and
records: per-SVG mean/max wall ms, total graphs-step wall time, total
SVG disk bytes, and present/absent counts from the returned summary.

The renderer is matplotlib ONLY -- the single per-person path since
M008 T02/T03 retired the Graphviz-first chain from the per-person store
(the dot subprocess cannot bake per-node hyperlinks), so there is no
forced-matplotlib/natural-chain pair to measure anymore.  Nothing is
written outside a temp dir.

Measured numbers (2026-10-08, --people 200, matplotlib SVG path through the
M009 measured label-clearance repaint; see docs/open_tasks.md section 24):

    people  present  absent  mean ms  max ms  total s  disk bytes
    199       189      10     90.5 ms  380.5 ms  17.11 s  1,922,157 bytes

    Decision: total wall time 17.11 s << 30 s threshold -> still no skip toggle
    needed.  The M009 label-clearance pass costs one extra paint on the sheets
    whose painted name labels collide: measured by wrapping _name_collision_scale,
    108 of the 189 rendered sheets stretched (57%, measured factors 1.150-1.332,
    mean 1.287) on this graph's wide uniform synthetic names ("Given0000
    Surname0000"), moving the M008 SVG numbers from 14.08 s / 74.4 ms mean per SVG
    to 17.11 s / 90.5 ms (+~22%).  Real shorter names stretch less, and
    _LABEL_SCALE_MAX caps the stretch.  The store stays byte-reproducible through
    the measured pass (the factor reads only the painted labels' own metrics).

    History (M008 SVG-era, pre-label-clearance): 199 / 189 / 10 / 74.4 ms /
    294.8 ms / 14.08 s / 1,885,107 bytes (the clickable SVG cost ~5 s over the
    PNG-era 8.99 s, still far under the toggle threshold).

Usage:
  python scripts/measure_review_graphs_cost.py
  python scripts/measure_review_graphs_cost.py --people 20  # quick smoke-check
"""

from __future__ import annotations

import argparse
import statistics
import sys
import tempfile
import time
from pathlib import Path

# Always import the odessa_tool that ships next to this script.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import export_review

# Unique URLs per family unit so parent-child edges appear in the index.
_BASE_URL = "https://example.invalid/synth"


def _make_evidence(unit_id: int, kind: str) -> Evidence:
    return Evidence(
        document_url=f"{_BASE_URL}/unit_{unit_id:04d}.txt",
        search_name="Given0000 Surname0000",
        category="Bessarabian Collection",
        snippet_text=f"family unit {unit_id} {kind}",
        pattern_name=f"synth_{kind}",
    )


def _build_family_graph(n_people: int) -> PersonGraph:
    """Deterministic family-shaped graph with approximately n_people people.

    Structure (3 tiers, 7 people per unit):
    - G0 couple (H0, W0) with 2 G0 children (C0a, C0b)
    - G1 couple: C0a as husband + outside spouse W1
    - G1 children: 2 children (GC0, GC1) of C0a + W1
    - Plus n_isolated isolated people (no edges, exercise absent entries)

    Parent-child edges: G0->C0a, G0->C0b, G1->GC0, G1->GC1
    Spouse edge: H0-W0, C0a-W1

    This gives ~7*(n_people//7) family people + n_isolated isolated people,
    so most people have one-hop family edges and a few have none.
    """
    variants = load_variant_table()
    graph = PersonGraph()

    n_isolated = max(3, n_people // 20)
    n_family_people = n_people - n_isolated
    n_units = max(1, n_family_people // 7)

    pid = 0  # sequential person index, used in Given####/Surname####

    def _new_person(sex: str, birth_year: int) -> str:
        nonlocal pid
        given = f"Given{pid:04d}"
        # 50 distinct synthetic surnames (no real names, INV-05)
        surname = f"Surname{pid % 50:04d}"
        p = graph.get_or_create_person(given, surname, variants, 0)
        graph.merge_person_attrs(
            p.id,
            fact_sources={},
            sex=sex,
            birth_year=str(birth_year),
        )
        pid += 1
        return p.id

    def _add_rel(a: str, b: str, rel_type: str, unit: int) -> None:
        graph.add_relationship(
            Relationship(
                type=rel_type,  # type: ignore[arg-type]
                person_a=a,
                person_b=b,
                confidence=0.9,
                evidence=_make_evidence(unit, rel_type.replace("-", "_")),
            )
        )

    base_year = 1850

    for u in range(n_units):
        # G0 couple
        h0 = _new_person("M", base_year + (u % 40))
        w0 = _new_person("F", base_year + 2 + (u % 40))
        _add_rel(h0, w0, "spouse", u)

        # G0 children
        c0a = _new_person("M", base_year + 25 + (u % 40))
        c0b = _new_person("F", base_year + 27 + (u % 40))
        _add_rel(h0, c0a, "parent-child", u)
        _add_rel(w0, c0a, "parent-child", u)
        _add_rel(h0, c0b, "parent-child", u)
        _add_rel(w0, c0b, "parent-child", u)

        # G1 couple: C0a + outside spouse
        w1 = _new_person("F", base_year + 25 + (u % 40))
        _add_rel(c0a, w1, "spouse", u)

        # G1 children
        gc0 = _new_person("M", base_year + 50 + (u % 40))
        gc1 = _new_person("F", base_year + 52 + (u % 40))
        _add_rel(c0a, gc0, "parent-child", u)
        _add_rel(w1, gc0, "parent-child", u)
        _add_rel(c0a, gc1, "parent-child", u)
        _add_rel(w1, gc1, "parent-child", u)
        # 7 people per unit

    # Isolated people (no edges, Siedkamp get reason="no-family-edges")
    for i in range(n_isolated):
        _new_person("M" if i % 2 == 0 else "F", 1900 + i)

    return graph


def _measure_graphs(
    graph: PersonGraph,
    document_texts: dict[str, str],
) -> dict:
    """Run export_review with a review_graphs_dir; wrap render_person_svg
    with a call-through timing proxy; return measured stats."""
    import odessa_tool.review_export as _rev_mod

    svg_times_ms: list[float] = []
    real_render = _rev_mod.render_person_svg

    def _timed_render(g, person_id, svg_path, logger):
        t0 = time.monotonic()
        ok = real_render(g, person_id, svg_path, logger)
        svg_times_ms.append((time.monotonic() - t0) * 1000.0)
        return ok

    _rev_mod.render_person_svg = _timed_render

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            index_path = base / "Synth_review.json"
            documents_dir = base / "Synth_review_documents"
            graphs_dir = base / "Synth_review_graphs"

            t_graphs_start = time.monotonic()
            counts = export_review(
                graph,
                document_texts,
                {},
                index_path,
                documents_dir,
                subject_given="Synth",
                subject_surname="Subject",
                review_graphs_dir=graphs_dir,
                linked_ids=None,
            )
            t_graphs_total = (time.monotonic() - t_graphs_start) * 1000.0

            disk_bytes = (
                sum(p.stat().st_size for p in graphs_dir.iterdir())
                if graphs_dir.exists()
                else 0
            )
    finally:
        _rev_mod.render_person_svg = real_render

    return {
        "present": counts["graphs"]["present"],
        "absent": counts["graphs"]["absent"],
        "svg_times_ms": svg_times_ms,
        "total_graphs_ms": t_graphs_total,
        "disk_bytes": disk_bytes,
    }


def _fmt(n: int) -> str:
    return f"{n:,}"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Measure per-person SVG rendering cost for the review graphs store "
            "(M008/S01).  Offline, cache-free, synthetic data, temp dir only."
        ),
    )
    parser.add_argument(
        "--people", type=int, default=200,
        help="Approximate number of synthetic people (default 200; the "
             "threshold decision in docs/open_tasks.md section 24 is "
             "derived from the --people 200 run)",
    )
    args = parser.parse_args(argv)
    n = args.people

    graph = _build_family_graph(n)
    actual_people = sum(1 for _ in graph.people())

    # Build minimal document_texts so the exporter has something to store
    # (one synthetic text per unit URL).
    document_texts: dict[str, str] = {}
    for url in {
        r.evidence.document_url
        for r in graph.relationships()
        if r.evidence.document_url
    }:
        document_texts[url] = (
            "husband:  Given0000  Surname0000  1 Jan 1850  Waldheim\n"
            "wife:     Given0001  Surname0001  3 Mar 1852  Waldheim\n"
        )

    print(f"Synthetic graph: {_fmt(actual_people)} people")

    print("  Renderer: matplotlib (SVG) -- the only per-person path since M008 T02/T03;")
    print("  the Graphviz-first chain retired from the per-person store.")
    print()

    header = (
        f"{'renderer path':<45}  {'present':>9}  {'absent':>7}  "
        f"{'mean ms':>9}  {'max ms':>8}  {'total s':>8}  {'disk bytes':>12}"
    )
    print(header)
    print("-" * len(header))

    label = "matplotlib (SVG; the only per-person path)"
    stats = _measure_graphs(graph, document_texts)
    times = stats["svg_times_ms"]
    mean_ms = statistics.mean(times) if times else 0.0
    max_ms = max(times) if times else 0.0
    total_s = stats["total_graphs_ms"] / 1000.0
    print(
        f"{label:<45}  "
        f"{_fmt(stats['present']):>9}  "
        f"{_fmt(stats['absent']):>7}  "
        f"{mean_ms:>8.1f}  "
        f"{max_ms:>8.1f}  "
        f"{total_s:>8.2f}  "
        f"{_fmt(stats['disk_bytes']):>12}"
    )

    print()
    print(
        f"Toggle threshold: total graphs-step wall time <= ~30 s (well under a "
        f"live crawl's own runtime; a cache replay pays it once per export)."
    )
    print(
        "Decision rule: if total wall time (matplotlib SVG path, ~200 people) "
        "<= 30 s -> no toggle needed (record revisit threshold); "
        "> 30 s -> implement skip toggle."
    )

    # Print the owed operator step for docs/open_tasks.md section 24.
    print()
    print(
        "Owed operator step: warm-cache replay measurement (main checkout; "
        "scripts/reexport_cache_only.py detached-dispatch + poll per the "
        "section-23 runbook, then record the graphs-step cost on the real "
        "~200-person export in section 24)."
    )
    print(
        "  Exact command shape:\n"
        "    python scripts/reexport_cache_only.py --given <G> --surname <S> \\\n"
        "      --contact <contact> --max-tree-search-depth 2 --max-generations 5 \\\n"
        "      --max-requests 5000 \\\n"
        "      --output-dir odessa_results --cache-dir .odessa_cache\n"
        "  Then measure the graphs-step time from the run's log or by re-running\n"
        "  the export with --formats review after the cache replay."
    )


if __name__ == "__main__":
    main()
