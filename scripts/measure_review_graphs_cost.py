"""Measure the per-person SVG rendering cost for the review graphs store
(M008/S01 per-person family SVGs; the graphs step of export_review), and
since M011/S01 T05 the warm re-export record: the SAME export_review runs
a SECOND time into the SAME temp store, which is the pass that exercises
the M011 content-hash render skip (D082).

This script is OFFLINE and CACHE-FREE by construction: it never touches
.odessa_cache, never constructs an HTTP session, and never opens a
network connection (tests/test_measure_review_graphs_cost.py pins both
by monkeypatching socket and by asserting no cache/http import).  It
builds a deterministic family-shaped synthetic graph -- numbered
Given####/Surname#### couples across 2-3 generations with 1-3 children
each (so most of the ~200 people have one-hop family edges), plus a few
isolated people to exercise honest absent entries -- runs the REAL
export_review twice (fresh full render, then re-export into the same
store) with a review_graphs_dir into a temporary directory, and records:
per-SVG mean/max wall ms, total graphs-step wall time, total SVG disk
bytes, present/absent counts from the returned summary, and -- per pass
(M011 T05) -- wall time, render-call count through the seam proxy, and
the rendered/unchanged counts from the summary's graphs_rendered /
graphs_unchanged keys.

The renderer is matplotlib ONLY -- the single per-person path since
M008 T02/T03 retired the Graphviz-first chain from the per-person store
(the dot subprocess cannot bake per-node hyperlinks), so there is no
forced-matplotlib/natural-chain pair to measure anymore.  Nothing is
written outside a temp dir.

Measured numbers (2026-10-12, M011/S01 T05, --people 200, system python3
= CPython 3.12.3 with matplotlib 3.6.3 on Linux 6.17.0-42-generic -- the
same machine as every earlier section-24 entry; see docs/open_tasks.md
section 24).  The script's two passes, from the task's own recorded run
(gsd_exec 50a21e74; a later run lands in the same band, not byte-equal
timings):

    pass  present  absent  render calls  unchanged  wall s
    1     189      10      189           0          18.33 s   (mean 96.7 ms, max 411.8 ms, 1,903,216 disk bytes incl. sidecar)
    2     189      10      0             189        0.02 s    (speedup 1015x)

    Regression record: a second --people 200 run landed at 19.26 s, and
    the M009-ERA code -- the exact 2e82ee5-era script whose Oct-8 run
    recorded the 17.11 s baseline -- run TODAY on this machine measures
    18.12 s (mean 95.8 ms).  Today's old-code (18.12 s) and
    new-code (18.33 s / 19.26 s) numbers overlap completely: the M011
    shared-index build and the per-family sha256 introduced no
    first-export slowdown (they cost microseconds against ~189 x ~95 ms
    matplotlib draws), and the gap to the Oct-8 figure is machine-state
    drift, not code -- on today's machine old AND new code write
    byte-identical SVG stores (1,888,168 bytes of SVG; + the 15,048-byte
    _content_hashes.json sidecar = the recorded 1,903,216 disk bytes),
    while the stretch diagnostics show the SAME 108/189 stretched sheets
    at slightly smaller factors (today 1.126-1.305 mean 1.260 vs M009's
    1.150-1.332 mean 1.287): the machine's font metrics moved a little
    since Oct 8; sheet sizes and timings moved with them.

    Skip record: pass 2 (re-export into the SAME store) makes 0 render
    calls and reports unchanged=189 (graphs_unchanged) / rendered=0
    (graphs_rendered) in ~0.02 s in BOTH recorded runs (speedup ~1000x
    on an unchanged 189-family store) -- a warm re-export pays index
    rebuild + content hashing + JSON writing only, and every P<n>.svg,
    the review index, and the sidecar stay byte-identical to pass 1's
    outputs (byte-identity pinned separately in
    tests/test_review_export.py).

    Decision context, honestly restated: the 30 s revisit threshold was
    about a --no-review-graphs opt-out that would DROP store content.
    The M011 skip addresses the warm re-run cost without dropping any
    store content, so the no-toggle decision stands for first exports.

    History (M009 SVG-era single fresh pass, 2026-10-08, with the M009
    label-clearance repaint -- measured by wrapping _name_collision_scale,
    108 of 189 sheets stretched, factors 1.150-1.332 mean 1.287):
    199 / 189 / 10 / 90.5 ms / 380.5 ms / 17.11 s / 1,922,157 bytes.
    History (M008 SVG-era, pre-label-clearance): 199 / 189 / 10 /
    74.4 ms / 294.8 ms / 14.08 s / 1,885,107 bytes (the clickable SVG
    cost ~5 s over the PNG-era 8.99 s, still far under the toggle
    threshold).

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
    """Run export_review with a review_graphs_dir TWICE into the same temp
    store (M011 T05: pass 1 is the fresh-store full render, pass 2 is the
    warm re-export that exercises the M011 content-hash render skip);
    wrap the per-person SVG render seam (_render_person_svg_from_flat --
    the seam the M011 shared-incident-index graphs step calls) with a
    call-through timing proxy, attributing every timed call to the pass
    it ran in; return per-pass measured stats."""
    import odessa_tool.review_export as _rev_mod

    real_render = _rev_mod._render_person_svg_from_flat
    per_pass_render_ms: list[list[float]] = [[], []]
    pass_no = [0]  # the pass the timing proxy currently attributes renders to

    def _timed_render(flat, person_id, svg_path, logger):
        t0 = time.monotonic()
        ok = real_render(flat, person_id, svg_path, logger)
        per_pass_render_ms[pass_no[0]].append((time.monotonic() - t0) * 1000.0)
        return ok

    _rev_mod._render_person_svg_from_flat = _timed_render

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            index_path = base / "Synth_review.json"
            documents_dir = base / "Synth_review_documents"
            graphs_dir = base / "Synth_review_graphs"

            counts: list[dict] = []
            walls_ms: list[float] = []
            for pass_index in (0, 1):
                pass_no[0] = pass_index  # renders this pass adds to its own list
                t_graphs_start = time.monotonic()
                c = export_review(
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
                walls_ms.append((time.monotonic() - t_graphs_start) * 1000.0)
                counts.append(c)

            disk_bytes = (
                sum(p.stat().st_size for p in graphs_dir.iterdir())
                if graphs_dir.exists()
                else 0
            )
    finally:
        _rev_mod._render_person_svg_from_flat = real_render

    return {
        # Stable single-pass keys (pass 1): the pre-M011 output shape that
        # the script's existing tests and the older measured-numbers blocks pin.
        "present": counts[0]["graphs"]["present"],
        "absent": counts[0]["graphs"]["absent"],
        "svg_times_ms": per_pass_render_ms[0],
        "total_graphs_ms": walls_ms[0],
        "disk_bytes": disk_bytes,
        # M011 T05 per-pass re-export record.  Render calls are counted
        # through the seam proxy; rendered/unchanged come from the summary's
        # graphs_rendered / graphs_unchanged keys (M011 T03).
        "pass1_render_calls": len(per_pass_render_ms[0]),
        "pass1_rendered": counts[0]["graphs_rendered"],
        "pass1_unchanged": counts[0]["graphs_unchanged"],
        "pass2_present": counts[1]["graphs"]["present"],
        "pass2_absent": counts[1]["graphs"]["absent"],
        "pass2_wall_ms": walls_ms[1],
        "pass2_render_calls": len(per_pass_render_ms[1]),
        "pass2_svg_times_ms": per_pass_render_ms[1],
        "pass2_rendered": counts[1]["graphs_rendered"],
        "pass2_unchanged": counts[1]["graphs_unchanged"],
    }


def _fmt(n: int) -> str:
    return f"{n:,}"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Measure per-person SVG rendering cost for the review graphs store "
            "(M008/S01) and the warm re-export skip record (M011/S01 T05). "
            "Offline, cache-free, synthetic data, temp dir only."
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

    # M011 T05: the per-pass re-export record.  Pass 1 is the table row
    # above (the fresh full render); pass 2 re-exports into the SAME
    # store dir and exercises the content-hash render skip.
    p1_wall_s = total_s
    p2_wall_s = stats["pass2_wall_ms"] / 1000.0
    print()
    print("Re-export record (same store dir; M011/S01 content-hash render skip, D082):")
    print(
        f"  pass 1 (fresh store, full render): wall s {p1_wall_s:.2f}, "
        f"{stats['pass1_render_calls']} render calls, "
        f"{stats['pass1_unchanged']} unchanged (rendered={stats['pass1_rendered']})"
    )
    print(
        f"  pass 2 (re-export, skip pass):     wall s {p2_wall_s:.2f}, "
        f"{stats['pass2_render_calls']} render calls, "
        f"{stats['pass2_present']} present, "
        f"{stats['pass2_unchanged']} unchanged (rendered={stats['pass2_rendered']})"
    )
    if p2_wall_s > 0.0:
        print(
            f"  skip speedup: {p1_wall_s / p2_wall_s:.1f}x on this warm re-export "
            f"(pass 1 wall / pass 2 wall)"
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
    print(
        "M011 update: the warm re-run cost is addressed WITHOUT dropping store "
        "content by the content-hash render skip (a warm pass renders only "
        "changed families -- the pass-2 line above is that record), so the "
        "no-toggle decision stands for first exports; the revisit threshold "
        "remains about a --no-review-graphs opt-out, which no longer exists as "
        "a cost argument."
    )

    # Print the owed operator step for docs/open_tasks.md section 24.
    print()
    print(
        "Owed operator step (M011 restatement): measure the REAL store's warm "
        "re-export with the same script shape (main checkout; the worktree has "
        "no .odessa_cache).  Warm the store with the section-23 cache replay, "
        "then measure the re-export pass into the SAME store and record the "
        "rendered/unchanged breakdown in section 24."
    )
    print(
        "  Exact command shape (warm the store):\n"
        "    python scripts/reexport_cache_only.py --given <G> --surname <S> \\\n"
        "      --contact <contact> --max-tree-search-depth 2 --max-generations 5 \\\n"
        "      --max-requests 5000 \\\n"
        "      --output-dir odessa_results --cache-dir .odessa_cache\n"
        "  Then measure the skip record by re-exporting into the SAME store:\n"
        "    odessa-tool --given <G> --surname <S> --contact <contact> \\\n"
        "      --review-only --output-dir odessa_results \\\n"
        "      --cache-dir .odessa_cache --yes\n"
        "  and read the \"Wrote review graphs (N present, N absent, N rendered,\n"
        "  N unchanged)\" log line (or <base>_review.json's graphs_rendered /\n"
        "  graphs_unchanged keys)."
    )


if __name__ == "__main__":
    main()