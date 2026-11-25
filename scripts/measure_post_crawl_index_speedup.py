"""Before/after wall-clock for the M073 index, measured in-process.

The differential and digest pins in ``tests/test_post_crawl_output_stability.py``
prove the refactor is cost-only. This script answers the other half of the
question: did it actually make the tail cheap? It builds one synthetic graph,
runs the post-crawl tail with the pre-M073 full-scan helpers monkeypatched back
onto ``PersonGraph``, then runs the same tail on the same shape with the
indexed helpers, and prints both walls plus the speed-up.

Run:  python scripts/measure_post_crawl_index_speedup.py
      python scripts/measure_post_crawl_index_speedup.py --families 60

Offline and synthetic by construction: no HTTP, no cache, no disk writes, and
every name is generated.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from odessa_tool.graph import PersonGraph  # noqa: E402
from odessa_tool.normalization import load_variant_table  # noqa: E402

from profile_post_crawl_passes import build_synthetic_graph  # noqa: E402

_LOG = logging.getLogger("measure_post_crawl_index_speedup")


def _scan_spouses_of(graph, person_id):
    ids = set()
    for rel in graph.relationships():
        if rel.type != "spouse":
            continue
        if rel.person_a == person_id:
            ids.add(rel.person_b)
        elif rel.person_b == person_id:
            ids.add(rel.person_a)
    return sorted(ids, key=lambda pid: int(pid[1:]))


def _scan_children_of(graph, person_id):
    ids = set()
    for rel in graph.relationships():
        if rel.type == "parent-child" and rel.person_a == person_id:
            ids.add(rel.person_b)
    return sorted(ids, key=lambda pid: int(pid[1:]))


def _scan_parents_of(graph, person_id):
    return sorted(graph._recorded_parents(person_id), key=lambda pid: int(pid[1:]))


def _scan_edge_count(graph, person_id):
    return sum(
        1 for rel in graph.relationships()
        if rel.person_a == person_id or rel.person_b == person_id
    )


_SCAN = {
    "spouses_of": _scan_spouses_of,
    "children_of": _scan_children_of,
    "parents_of": _scan_parents_of,
    "_edge_count": _scan_edge_count,
}


def _run(families: int, scan: bool, table) -> float:
    graph = build_synthetic_graph(families)
    saved = {}
    if scan:
        for name, func in _SCAN.items():
            saved[name] = getattr(PersonGraph, name)
            setattr(PersonGraph, name, func)
    try:
        started = time.perf_counter()
        graph.reconcile_family_consistency(table, _LOG)
        graph.split_fused_spouses()
        graph.flag_multiple_spouses()
        return time.perf_counter() - started
    finally:
        for name, func in saved.items():
            setattr(PersonGraph, name, func)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--families", type=int, default=40)
    args = parser.parse_args(argv)

    table = load_variant_table()
    probe = build_synthetic_graph(args.families)
    people = sum(1 for _ in probe.people())
    edges = sum(1 for _ in probe.relationships())
    del probe

    scan_wall = _run(args.families, scan=True, table=table)
    indexed_wall = _run(args.families, scan=False, table=table)

    print(f"graph: {people} people, {edges} rows, {args.families} synthetic families")
    print(f"pre-M073 full-scan helpers: {scan_wall * 1000:9.1f} ms")
    print(f"M073 indexed helpers:       {indexed_wall * 1000:9.1f} ms")
    if indexed_wall > 0:
        print(f"speed-up:                   {scan_wall / indexed_wall:9.2f}x")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
