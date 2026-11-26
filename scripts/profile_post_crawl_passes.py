"""Profile the post-crawl graph-repair passes and name the dominant sub-pass
(M073/S03).

Why this exists: after a crawl finishes, the export tail is dominated by
graph repair, not by the crawl itself. ``reconcile_family_consistency`` runs
thirteen ordered sub-passes over the whole graph; before M073 each of them
asked ``spouses_of`` / ``children_of`` / ``parents_of`` per person, and each
of those helpers full-scanned every relationship -- O(people x edges). M073
eleven distinct sub-pass methods over the whole graph (twelve calls -- the
duplicate merge runs twice); before M073 each of them asked ``spouses_of`` /
``children_of`` / ``parents_of`` per person, and each of those helpers
full-scanned every relationship -- O(people x edges). M073
thirteen ordered sub-passes over the whole graph; before M073 each of them
asked ``spouses_of`` / ``children_of`` / ``parents_of`` per person, and each
of those helpers full-scanned every relationship -- O(people x edges). M073
made the helpers read one shared adjacency index (one O(E) walk per topology
version) and gave ``_edge_count`` the same treatment, so the passes should be
O(people + edges). This script is the measurement that says whether that
actually happened, and WHICH sub-pass still owns the remaining time.

Method: build a deterministic family-shaped SYNTHETIC graph (numbered
Given####/Surname#### couples over several generations with children, plus
same-named duplicate nodes so the duplicate-merge sub-passes do real work),
then run the REAL ``PersonGraph.reconcile_family_consistency`` under
``cProfile``. Per-sub-pass cumulative time is read back from the profile's
own function statistics -- the sub-passes are the ``_reconcile_* /
_reassign_* / _relocate_* / _merge_* / _split_* / _reattach_* / _link_* /
_withhold_* / _note_*`` methods -- rather than by re-implementing the
orchestration order here, so this script can never drift from the code it
measures.
own function statistics, keyed to the method names ``inspect.getsource``
finds in ``reconcile_family_consistency`` itself (a ``self._x(`` regex over
the orchestrator's source) -- never a hardcoded list, and never by
re-implementing the orchestration order here, so this script cannot drift
from the code it measures. Only DIRECT ``self._x(...)`` calls from the
orchestrator are sub-passes; a private helper a sub-pass calls internally is
excluded rather than counted as a sub-pass of its own.
own function statistics -- the sub-passes are the ``_reconcile_* /
_reassign_* / _relocate_* / _merge_* / _split_* / _reattach_* / _link_* /
_withhold_* / _note_*`` methods -- rather than by re-implementing the
orchestration order here, so this script can never drift from the code it
measures.

OFFLINE by construction: no HTTP, no cache reads, no network import. No real
personal data: every name is generated (Synthetic / Given#### / Surname####).
Nothing is written to disk.

Usage:
    python scripts/profile_post_crawl_passes.py
    python scripts/profile_post_crawl_passes.py --families 40 --top 12
    python scripts/profile_post_crawl_passes.py --csv out.csv
"""

from __future__ import annotations

import argparse
import cProfile
import csv
import inspect
import io
import pstats
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from odessa_tool.graph import PersonGraph  # noqa: E402
from odessa_tool.models import Evidence, Relationship  # noqa: E402
from odessa_tool.normalization import load_variant_table  # noqa: E402


def orchestrated_sub_passes() -> tuple[str, ...]:
    """The sub-pass method names ``reconcile_family_consistency`` calls.

    Read from the orchestrator's OWN source rather than hardcoded, so adding,
    renaming or removing a sub-pass can never leave this profiler reporting a
    stale list. Only direct ``self._x(...)`` calls count: that excludes the
    private helpers a sub-pass calls internally (``_merge_identity`` is
    reached from two different sub-passes and would otherwise be counted as a
    fourteenth sub-pass and double-counted time)."""
    source = inspect.getsource(PersonGraph.reconcile_family_consistency)
    names = set(re.findall(r"self\.(_[a-z][a-z0-9_]*)\(", source))
    return tuple(sorted(names))


def _evidence(url: str) -> Evidence:
    return Evidence(
        document_url=url,
        search_name="",
        category="",
        snippet_text="synthetic evidence",
        pattern_name="synthetic_profile",
    )


def _connect(graph: PersonGraph, kind: str, first: str, second: str, url: str) -> None:
    if kind in ("spouse", "sibling"):
        a, b = sorted((first, second), key=lambda pid: int(pid[1:]))
    else:
        a, b = first, second
    graph.add_relationship(
        Relationship(
            type=kind, person_a=a, person_b=b, confidence=0.9,
            evidence=_evidence(url),
        )
    )


def build_synthetic_graph(families: int) -> PersonGraph:
    """A deterministic several-generation family graph, entirely synthetic.

    Each family is a couple with ``children`` children; every second family
    also mints a SAME-NAMED duplicate of one child carrying its own parent
    edge, so the duplicate-merge and hollow-fragment sub-passes have real
    candidates instead of an empty work list. Names are generated, never
    taken from any source document.
    """
    table = load_variant_table()
    graph = PersonGraph()
    children_per_family = 4
    for family_index in range(families):
        given_a = f"Given{family_index:04d}"
        given_b = f"Spouse{family_index:04d}"
        surname = f"Synthetic{family_index % 7:02d}"
        father = graph.get_or_create_person(given_a, surname, table, 0)
        mother = graph.get_or_create_person(given_b, surname, table, 0)
        _connect(graph, "spouse", father.id, mother.id,
                 f"https://example.invalid/family-{family_index}.txt")
        graph.record_marriage(
            father.id, mother.id, str(1850 + (family_index % 40)), None,
        )
        for child_index in range(children_per_family):
            child = graph.get_or_create_person(
                f"Child{family_index:04d}{child_index}", surname, table, 1,
            )
            _connect(graph, "parent-child", father.id, child.id,
                     f"https://example.invalid/family-{family_index}.txt")
            _connect(graph, "parent-child", mother.id, child.id,
                     f"https://example.invalid/family-{family_index}.txt")
            graph.merge_person_attrs(
                child.id, birth_year=str(1875 + (family_index % 30) + child_index),
            )
            # Every second family also states one child from a second
            # document: a parallel evidence row, the row count the index must
            # keep honest.
            if family_index % 2 == 0:
                _connect(graph, "parent-child", father.id, child.id,
                         f"https://example.invalid/register-{family_index}.txt")
        # A same-named duplicate of the youngest child, carrying its own
        # parent edge -- a merge candidate for the duplicate sub-passes.
        if family_index % 2 == 0:
            duplicate = graph.get_or_create_person(
                f"Child{family_index:04d}{children_per_family - 1}",
                surname, table, 2, identity_suffix=str(1880 + (family_index % 30)),
            )
            _connect(graph, "parent-child", father.id, duplicate.id,
                     f"https://example.invalid/duplicate-{family_index}.txt")
    return graph


def profile_pass(
    graph: PersonGraph, table,
) -> tuple[dict[str, float], float]:
    """Run the real pass under cProfile; return (per-sub-pass cumtime, wall).

    ``cumtime`` (not ``tottime``) is the right column here: a sub-pass that
    spends its time inside a helper still owns that time, and the question
    this script answers is "which sub-pass dominates the tail".
    """
    wanted = set(orchestrated_sub_passes())
    profiler = cProfile.Profile()
    started = time.perf_counter()
    profiler.enable()
    graph.reconcile_family_consistency(table, None)
    profiler.disable()
    wall = time.perf_counter() - started

    stream = io.StringIO()
    stats = pstats.Stats(profiler, stream=stream)
    stats.sort_stats("cumulative")
    sub_passes: dict[str, float] = {}
    for func, (_cc, _nc, _tt, cumtime, _callers) in stats.stats.items():
        name = func[2].split("(")[0]
        if name not in wanted:
            continue
        # A sub-pass re-entered by the orchestrator (the duplicate merge runs
        # twice) aggregates into one row, which is what a reviewer wants.
        sub_passes[name] = sub_passes.get(name, 0.0) + cumtime
    return sub_passes, wall


def _bounded_int(minimum: int, label: str):
    """argparse type: an int >= ``minimum``, rejected with a clear message."""

    def parse(raw: str) -> int:
        try:
            value = int(raw)
        except ValueError:
            raise argparse.ArgumentTypeError(
                f"{label} must be an integer, got {raw!r}"
            ) from None
        if value < minimum:
            raise argparse.ArgumentTypeError(
                f"{label} must be >= {minimum}, got {value}"
            )
        return value

    return parse


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Profile the post-crawl graph-repair sub-passes (M073/S03).",
    )
    parser.add_argument(
        "--families", type=int, default=25,
        help="synthetic families to build (default: 25; ~300 people, ~1500 edges)",
    )
    parser.add_argument(
        "--top", type=int, default=10,
        help="sub-pass rows to print (default: 10)",
        "--families", type=_bounded_int(1, "--families"), default=25,
        help="synthetic families to build (default: 25; ~300 people, ~1500 edges)",
    )
    parser.add_argument(
        "--top", type=_bounded_int(0, "--top"), default=0,
        help="sub-pass rows to print (default: all; 0 means all)",
        "--families", type=int, default=25,
        help="synthetic families to build (default: 25; ~300 people, ~1500 edges)",
    )
    parser.add_argument(
        "--top", type=int, default=10,
        help="sub-pass rows to print (default: 10)",
    )
    parser.add_argument(
        "--csv", type=Path, default=None,
        help="write the per-sub-pass table to this path (CSV)",
    )
    args = parser.parse_args(argv)

    table = load_variant_table()
    graph = build_synthetic_graph(args.families)
    people = sum(1 for _ in graph.people())
    edges = sum(1 for _ in graph.relationships())

    sub_passes, wall = profile_pass(graph, table)
    expected = set(orchestrated_sub_passes())
    missing = sorted(expected - set(sub_passes))
    total = sum(sub_passes.values()) or 1.0

    print(
        f"graph: {people} people, {edges} relationship rows, "
        f"{args.families} synthetic families"
    )
    print(f"reconcile_family_consistency wall: {wall * 1000:.1f} ms")
    print(f"sub-passes measured: {len(sub_passes)} of {len(orchestrated_sub_passes())}")
    print()
    print(f"{'sub-pass':44s} {'cum ms':>10s} {'share':>7s}")
    print("-" * 64)
    for name, cumtime in sorted(sub_passes.items(), key=lambda kv: -kv[1])[: args.top]:
        print(f"{name:44s} {cumtime * 1000:10.1f} {cumtime / total * 100:6.1f}%")
    if not sub_passes:
        print("(no sub-pass frames in the profile -- did the pass run?)")
    else:
        dominant = max(sub_passes.items(), key=lambda kv: kv[1])
        print()
        print(
            f"dominant sub-pass: {dominant[0]} "
            f"({dominant[1] * 1000:.1f} ms, "
            f"{dominant[1] / wall * 100:.1f}% of wall)"
        )
    print(f"sub-passes measured: {len(sub_passes)} of {len(expected)}")
    if missing:
        print(f"missing profile frames: {', '.join(missing)}")
    print()
    print(f"{'sub-pass':44s} {'cum ms':>10s} {'share':>7s}")
    print("-" * 64)
    ranked = sorted(sub_passes.items(), key=lambda kv: -kv[1])
    if args.top > 0:
        ranked = ranked[: args.top]
    for name, cumtime in ranked:
        print(f"{name:44s} {cumtime * 1000:10.1f} {cumtime / total * 100:6.1f}%")
    if not sub_passes:
        # A profiler that measured nothing must FAIL, not print an empty table
        # and exit 0: that is exactly what a drift between the orchestrator's
        # source and this script would look like.
        print(
            "error: no sub-pass frames in the profile -- the orchestrator's "
            "source and this profiler disagree, or the pass did not run"
        )
        return 1
    if missing:
        print(
            "error: the orchestrator calls sub-pass methods this profile never "
            "recorded; refusing to report a partial measurement"
        )
        return 1

    dominant = max(sub_passes.items(), key=lambda kv: kv[1])
    print()
    print(
        f"dominant sub-pass: {dominant[0]} "
        f"({dominant[1] * 1000:.1f} ms, "
        f"{dominant[1] / wall * 100:.1f}% of wall)"
    )
    print(f"sub-passes measured: {len(sub_passes)} of {len(orchestrated_sub_passes())}")
    print()
    print(f"{'sub-pass':44s} {'cum ms':>10s} {'share':>7s}")
    print("-" * 64)
    for name, cumtime in sorted(sub_passes.items(), key=lambda kv: -kv[1])[: args.top]:
        print(f"{name:44s} {cumtime * 1000:10.1f} {cumtime / total * 100:6.1f}%")
    if not sub_passes:
        print("(no sub-pass frames in the profile -- did the pass run?)")
    else:
        dominant = max(sub_passes.items(), key=lambda kv: kv[1])
        print()
        print(
            f"dominant sub-pass: {dominant[0]} "
            f"({dominant[1] * 1000:.1f} ms, "
            f"{dominant[1] / wall * 100:.1f}% of wall)"
        )

    if args.csv is not None:
        with args.csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["sub_pass", "cumulative_seconds", "share_of_wall"])
            for name, cumtime in sorted(sub_passes.items(), key=lambda kv: -kv[1]):
                writer.writerow([name, f"{cumtime:.6f}", f"{cumtime / wall:.6f}"])
        print(f"wrote {args.csv}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
