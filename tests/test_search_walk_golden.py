"""Byte-identity battery for SearchQueue's D085 per-version resolve memo
(M011/S04 T02): memo-vs-oracle equivalence at queue granularity plus the
crawl-level golden pop-sequence pin.

D085 contract: SearchQueue memoizes resolve results in a plain instance
dict keyed by the raw (given, surname), cleared wholesale whenever
graph.identity_version changes -- new-person creation is the only write to
the identity index (write-once), so a resolution can only change through
that bump; edge additions and re-anchoring bump only the topology version
and must leave the memo alone.  The pop-time re-classification itself (the
re-promotion mechanism: tier never stored, re-derived at pop) stays exactly
as before -- only the *computation* is shared per version, so the
old per-call churn (person_identity_key normalization once per classify per
pending entry) vanishes while every tier answer and the entire pop sequence
stay byte-identical.

Golden-capture provenance (non-circular pin): the direct-first and bfs
GOLDEN_* pop sequences were captured from PRE-S04 code -- before any
M011/S04 change --
in this worktree on 2026-10-12 via
`scripts/compare_search_order.py --mode synthetic --max-requests 100`
(gsd_exec b2e0491f), and re-verified to reproduce verbatim on the T01
(pre-T02) state of this worktree immediately before the memo edit
(gsd_exec f32bf61d).  The assertions below therefore prove byte-identity
against a record the change could not have influenced.  If they ever fail,
the change altered ordering semantics -- that is a bug to fix, never a
literal to update.  GOLDEN_ANCESTORS_FIRST is a new M027/S03 pin captured
from the M027 state via the same compare harness (never hand-edited); it is
not a pre-S04 record, so it is marked as such inline above its literal.

INV-05: the golden names come from the committed synthetic fixture family
in scripts/compare_search_order.py (SYNTHETIC_POOL vocabulary); every other
name below is SYNTHETIC_POOL vocabulary too (plan-time probes confirmed
these tokens do not collapse under person_identity_key).  This file carries
no row-shaped name lines, so the fixture-shape audit's surface stays clean.
"""

from __future__ import annotations

import importlib.util
import networkx as nx
from pathlib import Path

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table, person_identity_key
from odessa_tool.search_order import TIER_ORDER, SearchQueue

_SCRIPT_PATH = Path(__file__).parent.parent / "scripts" / "compare_search_order.py"

# ---------------------------------------------------------------------------
# The old per-call formula, inlined verbatim as the oracle (identical to the
# copy in tests/test_lineage_precompute.py).  At queue granularity the
# oracle recomputes every tier per call exactly as pre-S04 code did.
# ---------------------------------------------------------------------------


def _old_lineage(graph, person_id):
    root = graph._generation_root
    if root is None:
        return "unconnected"
    if person_id == root:
        return "self"
    pcg = graph._parent_child_graph
    if pcg.has_node(person_id) and pcg.has_node(root):
        if nx.has_path(pcg, person_id, root):
            return "ancestor"
        if nx.has_path(pcg, root, person_id):
            return "descendant"
    undirected = graph.g.to_undirected()
    if undirected.has_node(person_id) and undirected.has_node(root) and nx.has_path(undirected, person_id, root):
        return "collateral"
    return "unconnected"


# ---------------------------------------------------------------------------
# Resolvers
# ---------------------------------------------------------------------------


class _CountingResolver:
    """Graph-driven resolver with exactly the semantics of crawl.py's
    _resolve_person_id (person_identity_key normalization + identity-index
    lookup, non-matchable keys -> None), wrapped to count calls.  Reads the
    graph's index at call time, so it is the resolver the memo must cache --
    and not a static stub.  This class (not a loop closure) owns the count
    so each instance counts its own calls (the loop-closure late-binding
    variant mis-keyed counts; see T01's battery)."""

    def __init__(self, graph: PersonGraph, table) -> None:
        self._graph = graph
        self._table = table
        self.calls = 0

    def __call__(self, given: str, surname: str) -> str | None:
        self.calls += 1
        key = person_identity_key(given, surname, self._table)
        if not key.is_matchable:
            return None
        return self._graph._identity_index.get((key.given, key.surname, None))


def _graph_with_resolvable_names():
    """root Otto Brenner anchored; father Sterbweiderich Brenner; son Karl
    Brenner (parent-child chain) -- three names whose (given, surname)
    pairs resolve to real persons."""
    graph = PersonGraph()
    table = load_variant_table()
    root = graph.get_or_create_person("Otto", "Brenner", table, 0)
    graph.set_generation_root(root.id)
    father = graph.get_or_create_person("Sterbweiderich", "Brenner", table, 1)
    son = graph.get_or_create_person("Karl", "Brenner", table, 1)
    graph.add_relationship(_rel("parent-child", father.id, root.id))
    graph.add_relationship(_rel("parent-child", root.id, son.id))
    return graph, table, root, father, son


def _rel(rel_type: str, person_a: str, person_b: str, note: str = "sheet") -> Relationship:
    return Relationship(
        type=rel_type,
        person_a=person_a,
        person_b=person_b,
        confidence=0.9,
        evidence=Evidence(
            document_url=f"https://example.invalid/{note}.txt",
            search_name="test",
            category="",
            snippet_text="",
            pattern_name="test",
        ),
    )


# ---------------------------------------------------------------------------
# (a) Resolve-memo battery
# ---------------------------------------------------------------------------


def test_resolve_called_exactly_once_per_distinct_name_per_identity_version():
    """The storm-kill pin: 15 appends of 3 distinct names, a pop, then
    tier_counts + peek_tier + __iter__ over the same pending names, then a
    full drain whose every pop re-classifies the whole queue -- the
    resolver runs EXACTLY once per distinct name across all of it."""
    graph, table, root, father, son = _graph_with_resolvable_names()
    resolver = _CountingResolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolver)

    distinct = [("Otto", "Brenner", 0), ("Sterbweiderich", "Brenner", 1), ("Karl", "Brenner", 1)]
    for _ in range(5):
        for entry in distinct:
            q.append(entry)
    assert resolver.calls == 3, (
        f"append-time classification of 15 entries must memoize per distinct "
        f"name, expected 3 resolver calls, got {resolver.calls}"
    )

    # One pop re-classifies every one of the 15 pending entries.
    q.popleft()
    assert resolver.calls == 3, (
        f"pop-time re-classification of 15 pending entries must hit the "
        f"memo, expected 3 resolver calls, got {resolver.calls}"
    )

    # tier_counts, peek_tier and __iter__ over the same names.
    q.tier_counts()
    for entry in distinct:
        q.peek_tier(entry)
    assert resolver.calls == 3
    list(q)
    assert resolver.calls == 3

    # A full drain: every pop re-classifies every remaining entry.
    while q:
        q.popleft()
    assert resolver.calls == 3, (
        f"drain reclassified {len(distinct) * 5} entries across 15 pops; the "
        f"resolve memo must cap the resolver at one call per distinct name, "
        f"got {resolver.calls}"
    )


def test_new_person_creation_invalidates_memo_and_reresolves_each_name_once():
    """A new person (identity-version bump) re-resolves each distinct name
    exactly once more -- then memoizes again."""
    graph, table, root, father, son = _graph_with_resolvable_names()
    resolver = _CountingResolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolver)
    distinct = [("Otto", "Brenner", 0), ("Sterbweiderich", "Brenner", 1), ("Karl", "Brenner", 1)]
    for entry in distinct:
        q.append(entry)
    assert resolver.calls == 3

    graph.get_or_create_person("Wilhelm", "Brenner", table, 2)  # identity bump
    for entry in distinct:
        q.peek_tier(entry)
    assert resolver.calls == 6, (
        f"after one identity bump each distinct name must re-resolve exactly "
        f"once more (3 + 3), got {resolver.calls}"
    )
    # ...and the refilled memo covers everything again.
    for entry in distinct:
        q.peek_tier(entry)
    list(q)
    q.tier_counts()
    assert resolver.calls == 6


def test_existing_person_return_does_not_invalidate_memo():
    """get_or_create_person returning an existing person never bumps the
    identity version, so the memo keeps every entry and no name
    re-resolves."""
    graph, table, root, father, son = _graph_with_resolvable_names()
    resolver = _CountingResolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolver)
    distinct = [("Otto", "Brenner", 0), ("Sterbweiderich", "Brenner", 1), ("Karl", "Brenner", 1)]
    for entry in distinct:
        q.append(entry)
    baseline_calls = resolver.calls

    version_before = graph.identity_version
    again = graph.get_or_create_person("Sterbweiderich", "Brenner", table, 3)
    assert again.id == father.id, "the re-creation must return the existing person"
    assert graph.identity_version == version_before, (
        "an existing-person return must not bump the identity version"
    )

    for entry in distinct:
        q.peek_tier(entry)
    assert resolver.calls == baseline_calls, (
        "an existing-person return must NOT invalidate the resolve memo"
    )


def test_relationship_edge_invalidates_nothing_in_the_memo():
    """add_relationship bumps only the topology version; edge additions
    cannot change what a (given, surname) resolves to, so the memo survives
    and no name re-resolves (keying on any all-mutation counter would clear
    per edge and reintroduce the O(edges x queue) churn)."""
    graph, table, root, father, son = _graph_with_resolvable_names()
    # The fourth person exists before any classification, so its creation
    # bump lands outside the memo's lifetime.
    spouse = graph.get_or_create_person("August", "Brenner", table, 2)

    resolver = _CountingResolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolver)
    distinct = [("Otto", "Brenner", 0), ("Sterbweiderich", "Brenner", 1), ("Karl", "Brenner", 1)]
    for entry in distinct:
        q.append(entry)
    baseline_calls = resolver.calls

    version_before = graph.identity_version
    graph.add_relationship(_rel("spouse", son.id, spouse.id))
    assert graph.topology_version > 0, "the edge must bump the topology version"
    assert graph.identity_version == version_before, (
        "an edge addition must not bump the identity version"
    )
    for entry in distinct:
        q.peek_tier(entry)
    assert resolver.calls == baseline_calls, (
        "a topology-only bump must NOT invalidate the resolve memo"
    )


def test_none_resolver_never_calls_anything_or_populates_the_memo():
    """The resolve=None path is byte-unchanged: it classifies every entry
    'unconnected' without consulting or populating the memo."""
    graph, table, *_ = _graph_with_resolvable_names()
    resolver = _CountingResolver(graph, table)  # must stay at zero calls
    q = SearchQueue(graph, strategy="direct-first", resolve=None)

    entries = [("Jakob", "Steinmark", 1), ("Bernhard", "Moosbeck", 1)]
    for entry in entries:
        q.append(entry)
    assert q.tier_counts() == {
        "self": 0, "ancestor": 0, "descendant": 0, "collateral": 0, "unconnected": 2,
    }
    assert list(q) == entries, "resolve=None preserves plain arrival order"
    assert q.popleft() == entries[0]
    assert q.popleft() == entries[1]
    assert resolver.calls == 0, "resolve=None must never call a resolver"
    assert q._resolve_memo == {} and q._resolve_memo_version is None, (
        "resolve=None must never populate the memo"
    )


def test_two_queues_over_one_graph_keep_independent_memos():
    """The memo is a plain instance dict per queue, not shared or global:
    each queue resolves for itself, tracks the graph version for itself,
    and one queue's memo state never leaks into the other's."""
    graph, table, root, father, son = _graph_with_resolvable_names()
    r1 = _CountingResolver(graph, table)
    r2 = _CountingResolver(graph, table)
    q1 = SearchQueue(graph, strategy="direct-first", resolve=r1)
    q2 = SearchQueue(graph, strategy="direct-first", resolve=r2)
    assert q1._resolve_memo is not q2._resolve_memo

    entry = ("Sterbweiderich", "Brenner", 1)
    q1.append(entry)
    assert r1.calls == 1 and r2.calls == 0, "q1's classify must not touch q2's memo"
    q2.append(entry)
    assert r2.calls == 1, "an independent memo means q2 resolves for itself"

    # Version tracking is also per queue: bumping the identity version
    # clears each memo lazily at its own next classify.
    graph.get_or_create_person("Wilhelm", "Brenner", table, 2)
    q1.peek_tier(entry)
    assert r1.calls == 2, "q1's memo cleared and refilled on the bump"
    assert r2.calls == 1, "q2's memo state is unaffected by q1's classify"
    q2.peek_tier(entry)
    assert r2.calls == 2, "q2's memo cleared and refilled at its own next classify"


def test_none_then_person_transition_reclassifies_through_the_bump():
    """The None->person transition pin: a name that resolves to None
    classifies 'unconnected'; after get_or_create_person creates the person
    (identity bump) the next classify re-resolves and the tier changes
    exactly as the old formula says -- ancestor for a parent of the root,
    collateral for a person welded into the root's component."""
    graph = PersonGraph()
    table = load_variant_table()
    root = graph.get_or_create_person("Lydia", "Steinmark", table, 0)
    graph.set_generation_root(root.id)
    resolver = _CountingResolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolver)

    ancestor_entry = ("Bernhard", "Moosbeck", 1)
    collateral_entry = ("Oskar", "Farnwald", 1)
    q.append(ancestor_entry)
    q.append(collateral_entry)
    assert resolver.calls == 2
    # The Nones are memoized too: repeated classifications of a name whose
    # resolution is None stay storm-free.
    assert q._resolve_memo == {
        ("Bernhard", "Moosbeck"): None, ("Oskar", "Farnwald"): None,
    }
    assert q._resolve_memo_version == graph.identity_version
    assert q.peek_tier(ancestor_entry) == "unconnected"
    assert q.peek_tier(collateral_entry) == "unconnected"
    assert q.append_tier[ancestor_entry] == "unconnected"
    assert q.append_tier[collateral_entry] == "unconnected"

    # Both persons created (identity bumps), one made a parent of the root
    # and one welded in as a sibling of the root via a shared parent.
    bernhard = graph.get_or_create_person("Bernhard", "Moosbeck", table, 1)
    oskar = graph.get_or_create_person("Oskar", "Farnwald", table, 1)
    shared = graph.get_or_create_person("Gregor", "Steinmark", table, 2)
    graph.add_relationship(_rel("parent-child", shared.id, root.id))
    graph.add_relationship(_rel("parent-child", shared.id, oskar.id))
    graph.add_relationship(_rel("parent-child", bernhard.id, root.id))

    assert q.peek_tier(ancestor_entry) == "ancestor", "None->person through the bump"
    assert q.peek_tier(collateral_entry) == "collateral", "None->person through the bump"
    assert q.peek_tier(ancestor_entry) == _old_lineage(graph, bernhard.id)
    assert q.peek_tier(collateral_entry) == _old_lineage(graph, oskar.id)
    assert resolver.calls == 4, (
        f"two bumps -> each distinct name re-resolves exactly once more "
        f"(2 + 2), got {resolver.calls}"
    )
    # The reclassification drives the pop order: ancestor before collateral.
    assert q.popleft() == ancestor_entry
    assert q.popleft() == collateral_entry


def test_bfs_mode_popleft_classifies_nothing_while_append_tier_memoizes():
    """bfs pops raw arrival order without classifying (resolver counter
    unchanged across pops); the memo is still what append-time
    classification uses, so repeated appends cost one resolve per distinct
    name."""
    graph, table, root, father, son = _graph_with_resolvable_names()
    resolver = _CountingResolver(graph, table)
    q = SearchQueue(graph, strategy="bfs", resolve=resolver)

    distinct = [("Otto", "Brenner", 0), ("Sterbweiderich", "Brenner", 1), ("Karl", "Brenner", 1)]
    for _ in range(4):
        for entry in distinct:
            q.append(entry)
    assert resolver.calls == 3, (
        f"bfs append_tier classification must memoize per distinct name "
        f"(12 appends -> 3 resolves), got {resolver.calls}"
    )
    expected_service = list(distinct) * 4  # arrival order, repeats preserved
    for expected in expected_service:
        assert q.popleft() == expected
        assert resolver.calls == 3, (
            "bfs popleft must classify nothing -- the resolver counter must "
            "not move across pops"
        )
    assert resolver.calls == 3


# ---------------------------------------------------------------------------
# (b) Queue-level differential oracle: the re-promotion byte-identity proof
# ---------------------------------------------------------------------------


class _OldFormulaOracle:
    """Recomputes what pre-S04 code would do, for the real queue's live
    graph: resolve every pending entry per call, bucket by old-formula
    tier, most-direct tier first, arrival order preserved within the tier."""

    def __init__(self, graph: PersonGraph, table) -> None:
        self.graph = graph
        self.table = table
        self.pending: list[tuple[str, str, int]] = []
        # Mirrors q.append_tier: the tier each entry had at ITS last append
        # (duplicate appends of one 3-tuple overwrite).
        self.last_append_tier: dict[tuple[str, str, int], str] = {}

    def old_tier(self, entry: tuple[str, str, int]) -> str:
        given, surname, _ = entry
        key = person_identity_key(given, surname, self.table)
        if not key.is_matchable:
            return "unconnected"
        pid = self.graph._identity_index.get((key.given, key.surname, None))
        if pid is None:
            return "unconnected"
        return _old_lineage(self.graph, pid)

    def old_service_order(self) -> list[tuple[str, str, int]]:
        buckets: dict[str, list[tuple[str, str, int]]] = {t: [] for t in TIER_ORDER}
        for entry in self.pending:
            buckets[self.old_tier(entry)].append(entry)
        ordered: list[tuple[str, str, int]] = []
        for tier in TIER_ORDER:
            ordered.extend(buckets[tier])
        return ordered

    def old_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {t: 0 for t in TIER_ORDER}
        for entry in self.pending:
            counts[self.old_tier(entry)] += 1
        return counts

    def clear_pending(self) -> None:
        self.pending.clear()


def do_append(oracle: _OldFormulaOracle, q: SearchQueue, entry: tuple[str, str, int]) -> None:
    oracle.last_append_tier[entry] = oracle.old_tier(entry)
    oracle.pending.append(entry)
    q.append(entry)
    assert q.append_tier[entry] == oracle.last_append_tier[entry], (
        f"append_tier[{entry!r}]={q.append_tier[entry]!r} but the old formula "
        f"classified the append as {oracle.last_append_tier[entry]!r}"
    )


def do_pop(oracle: _OldFormulaOracle, q: SearchQueue) -> tuple[str, str, int]:
    expected = oracle.old_service_order()[0]
    got = q.popleft()
    assert got == expected, (
        f"popleft -> {got!r} but the old per-call formula pops {expected!r} "
        f"(pending: {oracle.pending!r})"
    )
    oracle.pending.remove(expected)  # first occurrence, like _arrival.remove
    return got


def check_snapshot(oracle: _OldFormulaOracle, q: SearchQueue, context: str) -> None:
    assert q.tier_counts() == oracle.old_counts(), (
        f"{context}: tier_counts {q.tier_counts()} != old-formula counts "
        f"{oracle.old_counts()}"
    )
    assert list(q) == oracle.old_service_order(), (
        f"{context}: __iter__ service order {list(q)!r} != old-formula order "
        f"{oracle.old_service_order()!r}"
    )
    assert q.append_tier == oracle.last_append_tier, (
        f"{context}: append_tier {q.append_tier!r} != the old-formula "
        f"append-time tiers {oracle.last_append_tier!r}"
    )


def test_queue_churn_family_welds_mixed_order_matches_old_formula():
    """Scenario A: the three-generation Steinmark shape, appends before and
    after mutations, a late parent-child promotion of a None-resolving
    name, a spouse-welded isolate, and the root's own name appearing late
    (a 'self' tier).  Every pop's entry, the full sequence, tier_counts,
    append_tier and peek_tier must equal the old-formula expectation."""
    graph = PersonGraph()
    table = load_variant_table()
    root = graph.get_or_create_person("Lydia", "Steinmark", table, 0)
    graph.set_generation_root(root.id)
    father = graph.get_or_create_person("Jakob", "Steinmark", table, 1)
    grandfather = graph.get_or_create_person("Michael", "Steinmark", table, 2)
    shared = graph.get_or_create_person("Gregor", "Steinmark", table, 2)
    uncle = graph.get_or_create_person("Wolthorst", "Steinmark", table, 2)
    graph.add_relationship(_rel("parent-child", grandfather.id, father.id))
    graph.add_relationship(_rel("parent-child", father.id, root.id))
    graph.add_relationship(_rel("parent-child", shared.id, root.id))
    graph.add_relationship(_rel("parent-child", shared.id, uncle.id))

    resolver = _CountingResolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolver)
    oracle = _OldFormulaOracle(graph, table)

    do_append(oracle, q, ("Jakob", "Steinmark", 1))
    do_append(oracle, q, ("Wolthorst", "Steinmark", 2))        # collateral
    do_append(oracle, q, ("Bernhard", "Moosbeck", 1))      # resolves None
    do_append(oracle, q, ("Michael", "Steinmark", 2))      # ancestor, later
    do_append(oracle, q, ("Gregor", "Steinmark", 2))       # ancestor
    check_snapshot(oracle, q, "after first appends")

    assert do_pop(oracle, q) == ("Jakob", "Steinmark", 1)
    assert do_pop(oracle, q) == ("Michael", "Steinmark", 2)
    assert do_pop(oracle, q) == ("Gregor", "Steinmark", 2)
    assert do_pop(oracle, q) == ("Wolthorst", "Steinmark", 2)
    assert do_pop(oracle, q) == ("Bernhard", "Moosbeck", 1)
    assert len(q) == 0 and not oracle.pending

    # Late promotion: Bernhard gains a person AND a parent-of-root edge
    # while nothing new is in flight; the pending Bernhard entry was
    # already popped, so re-queue it and watch it reclassify.
    bernhard = graph.get_or_create_person("Bernhard", "Moosbeck", table, 1)
    oskar = graph.get_or_create_person("Oskar", "Farnwald", table, 2)  # isolate, not yet linked
    graph.add_relationship(_rel("parent-child", bernhard.id, root.id))
    do_append(oracle, q, ("Bernhard", "Moosbeck", 1))
    check_snapshot(oracle, q, "after bernhard promotion append")
    assert do_pop(oracle, q) == ("Bernhard", "Moosbeck", 1)

    # Spouse weld: the previously unlinked Oskar joins the root's
    # component; his name becomes collateral, as does a sibling weld to the
    # uncle that only adds arrival-order churn inside one tier.
    graph.add_relationship(_rel("spouse", oskar.id, uncle.id))
    # duplicate Wolthorst append re-queues the very 3-tuple popped earlier, so
    # the collateral bucket is [Oskar, Wolthorst-dup] in arrival order.
    do_append(oracle, q, ("Oskar", "Farnwald", 2))
    do_append(oracle, q, ("Wolthorst", "Steinmark", 2))
    check_snapshot(oracle, q, "after spouse weld appends")
    assert do_pop(oracle, q) == ("Oskar", "Farnwald", 2), (
        "Oskar was queued before the Wolthorst duplicate; arrival order wins "
        "within the collateral tier"
    )
    assert do_pop(oracle, q) == ("Wolthorst", "Steinmark", 2)

    # The root's own name lands late: 'self' beats every tier.
    do_append(oracle, q, ("Lydia", "Steinmark", 0))
    assert q.peek_tier(("Lydia", "Steinmark", 0)) == "self"
    assert do_pop(oracle, q) == ("Lydia", "Steinmark", 0)

    # A name whose person exists but carries no edge stays unconnected and
    # is never dropped (INV-03 shape through the memo).
    do_append(oracle, q, ("Sabine", "Voigt", 1))  # never created: resolves None
    do_append(oracle, q, ("Oskar", "Farnwald", 2))  # created, welded: collateral
    do_append(oracle, q, ("Adolf", "Moorheide", 1))  # created below, unlinked
    adolf = graph.get_or_create_person("Adolf", "Moorheide", table, 1)
    check_snapshot(oracle, q, "after unlinked person creations")
    assert q.peek_tier(("Adolf", "Moorheide", 1)) == "unconnected"
    assert q.peek_tier(("Sabine", "Voigt", 1)) == "unconnected"
    pops = [do_pop(oracle, q) for _ in range(3)]
    assert pops == [("Oskar", "Farnwald", 2), ("Sabine", "Voigt", 1), ("Adolf", "Moorheide", 1)]


def test_queue_churn_late_promotions_reanchor_and_isolates_match_old_formula():
    """Scenario B: unknown names queue first, an island family is welded in
    with a spouse edge, a parent-child promotion flips an entry from
    unconnected to ancestor, and a mid-flight re-anchoring reclassifies the
    whole queue.  The memo never changes an answer the old formula
    dictates."""
    graph = PersonGraph()
    table = load_variant_table()
    root = graph.get_or_create_person("Elisabeth", "Farnwald", table, 0)
    graph.set_generation_root(root.id)
    father = graph.get_or_create_person("Konrad", "Farnwald", table, 1)
    sibling = graph.get_or_create_person("Daniel", "Farnwald", table, 1)
    graph.add_relationship(_rel("parent-child", father.id, root.id))
    graph.add_relationship(_rel("parent-child", father.id, sibling.id))

    resolver = _CountingResolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolver)
    oracle = _OldFormulaOracle(graph, table)

    # Names whose persons do not exist yet: all unconnected, but their
    # arrival order is preserved.
    do_append(oracle, q, ("Christina", "Woltdammmann", 1))   # later promoted
    do_append(oracle, q, ("Ida", "Ahrensfeld", 2))       # island, later welded
    do_append(oracle, q, ("Gerhard", "Ahrensfeld", 2))   # island, later welded
    do_append(oracle, q, ("Konrad", "Farnwald", 1))      # resolvable ancestor
    check_snapshot(oracle, q, "unknown names first")
    assert do_pop(oracle, q) == ("Konrad", "Farnwald", 1)

    # Island family welded into the root's world with ONE spouse edge;
    # both island names become collateral at the very next classify.
    ida = graph.get_or_create_person("Ida", "Ahrensfeld", table, 2)
    gerhard = graph.get_or_create_person("Gerhard", "Ahrensfeld", table, 2)
    graph.add_relationship(_rel("parent-child", ida.id, gerhard.id))
    graph.add_relationship(_rel("spouse", gerhard.id, sibling.id))
    check_snapshot(oracle, q, "after island weld")
    assert do_pop(oracle, q) == ("Ida", "Ahrensfeld", 2)
    assert do_pop(oracle, q) == ("Gerhard", "Ahrensfeld", 2)

    # Late parent-child promotion lands while the pending Christina entry
    # reclassifies unconnected -> ancestor (no re-append needed: the entry
    # is already queued).
    christina = graph.get_or_create_person("Christina", "Woltdammmann", table, 1)
    graph.add_relationship(_rel("parent-child", christina.id, root.id))
    do_append(oracle, q, ("Daniel", "Farnwald", 1))     # collateral sibling
    do_append(oracle, q, ("Elisabeth", "Farnwald", 0))  # the root: 'self'
    check_snapshot(oracle, q, "after christina promotion")
    assert do_pop(oracle, q) == ("Elisabeth", "Farnwald", 0)
    assert do_pop(oracle, q) == ("Christina", "Woltdammmann", 1)
    assert do_pop(oracle, q) == ("Daniel", "Farnwald", 1)

    # Mid-flight re-anchoring: the root identity moves to the father, the
    # topology version bumps, the resolve memo survives (identity version
    # did not move), and every pending tier follows the old formula, not
    # the stale anchor.
    q.append(("Daniel", "Farnwald", 1))
    oracle.pending.append(("Daniel", "Farnwald", 1))
    oracle.last_append_tier[("Daniel", "Farnwald", 1)] = oracle.old_tier(("Daniel", "Farnwald", 1))
    assert q.append_tier[("Daniel", "Farnwald", 1)] == oracle.last_append_tier[("Daniel", "Farnwald", 1)]
    graph.set_generation_root(father.id)
    check_snapshot(oracle, q, "after re-anchor")
    assert do_pop(oracle, q) == ("Daniel", "Farnwald", 1)

    # Identity mutations after that clear the memo lazily and the answers
    # still match the oracle.
    fresh = graph.get_or_create_person("Wilhelmine", "Quellmoor", table, 1)
    do_append(oracle, q, ("Wilhelmine", "Quellmoor", 1))
    assert q.peek_tier(("Wilhelmine", "Quellmoor", 1)) == _old_lineage(graph, fresh.id)
    assert do_pop(oracle, q) == ("Wilhelmine", "Quellmoor", 1)
    assert len(q) == 0


# ---------------------------------------------------------------------------
# (c) Crawl-level golden-order pin (offline synthetic run_crawl)
# ---------------------------------------------------------------------------

_GOLDEN_CONFIG_KWARGS: dict = dict(
    given_name="Otto", surname="Brenner", max_requests=100,
    max_tree_search_depth=2, max_generations=5, categories=[],
    contact="compare-script@example.invalid",
)

GOLDEN_DIRECT_FIRST: list[tuple[str, str]] = [
    ("Otto Brenner", "self"),
    ("Sterbweiderich Brenner", "ancestor"),
    ("Marta Keller", "ancestor"),
    ("Wilhelm Brenner", "ancestor"),
    ("Martha Fischer", "ancestor"),
    ("Karl Brenner", "descendant"),
    ("Emma Brenner", "descendant"),
    ("Anna Weber", "collateral"),
    ("August Brenner", "collateral"),
    ("Georg Brenner", "collateral"),
    ("Paul Brenner", "collateral"),
]

GOLDEN_BFS: list[tuple[str, str]] = [
    ("Otto Brenner", "self"),
    ("Karl Brenner", "descendant"),
    ("Anna Weber", "collateral"),
    ("Emma Brenner", "descendant"),
    ("Sterbweiderich Brenner", "ancestor"),
    ("Marta Keller", "ancestor"),
    ("August Brenner", "collateral"),
    ("Georg Brenner", "collateral"),
    ("Paul Brenner", "collateral"),
    ("Wilhelm Brenner", "ancestor"),
    ("Martha Fischer", "ancestor"),
]

# ancestors-first (M027/S03): the oldest-first ancestor climb then the
# ancestor-anchored phase-2 downward sweep.  The root's siblings (August,
# Georg, Paul) -- collateral by root-relative lineage -- are reclassified
# 'descendant' because they are descendants of the collected direct-ancestor
# set.  Captured via the same compare harness from the M027 state; a failure
# is a semantic change, never a literal to update.
GOLDEN_ANCESTORS_FIRST: list[tuple[str, str]] = [
    ("Otto Brenner", "self"),
    ("Sterbweiderich Brenner", "ancestor"),
    ("Wilhelm Brenner", "ancestor"),
    ("Martha Fischer", "ancestor"),
    ("Marta Keller", "ancestor"),
    ("Karl Brenner", "descendant"),
    ("Emma Brenner", "descendant"),
    ("August Brenner", "descendant"),
    ("Georg Brenner", "descendant"),
    ("Paul Brenner", "descendant"),
    ("Anna Weber", "collateral"),
]


def _load_compare_script():
    spec = importlib.util.spec_from_file_location("compare_search_order", _SCRIPT_PATH)
    assert spec is not None, (
        "compare_search_order.py must stay importable from scripts/ -- the "
        "golden pin's harness sync broke"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_golden_direct_first_pop_sequence_byte_identical():
    """Driving the real run_crawl over the synthetic fixture (budget 100)
    through the compare harness, the direct-first pop sequence equals the
    pre-S04 (display_name, tier) literal EXACTLY -- pairs, not just names.
    Captured from pre-S04 code, this worktree, 2026-10-12, gsd_exec
    b2e0491f; re-verified on the T01 state before the memo edit
    (gsd_exec f32bf61d).  A failure here is a semantic change, never a
    literal to update."""
    mod = _load_compare_script()
    order, requests = mod._run_strategy("direct-first", _GOLDEN_CONFIG_KWARGS, mode="synthetic")
    assert requests > 0, "the synthetic walk must have run"
    assert order == GOLDEN_DIRECT_FIRST, (
        f"direct-first pop sequence DRIFTED from the pre-S04 golden literal:\n"
        f"  expected: {GOLDEN_DIRECT_FIRST!r}\n"
        f"  observed: {order!r}"
    )


def test_golden_bfs_pop_sequence_byte_identical():
    """Same pin for bfs -- the FIFO sequence including the late
    depth-2-ancestor tail must equal the pre-S04 literal exactly (captured
    from pre-S04 code, this worktree, 2026-10-12, gsd_exec b2e0491f;
    re-verified on the T01 state before the memo edit, gsd_exec f32bf61d).
    A failure here is a semantic change, never a literal to update."""
    mod = _load_compare_script()
    order, requests = mod._run_strategy("bfs", _GOLDEN_CONFIG_KWARGS, mode="synthetic")
    assert requests > 0, "the synthetic walk must have run"
    assert order == GOLDEN_BFS, (
        f"bfs pop sequence DRIFTED from the pre-S04 golden literal:"
        f"\n  captured: {GOLDEN_BFS!r}"
        f"\n  now:      {order!r}"
    )


def test_golden_ancestors_first_pop_sequence_byte_identical():
    """Same pin for ancestors-first (M027/S03): the oldest-first ancestor
    climb then the ancestor-anchored phase-2 downward sweep, with the root's
    siblings reclassified 'descendant'.  Captured from the M027 state via the
    same compare harness; a failure is a semantic change, never a literal to
    update."""
    mod = _load_compare_script()
    order, requests = mod._run_strategy("ancestors-first", _GOLDEN_CONFIG_KWARGS, mode="synthetic")
    assert requests > 0, "the synthetic walk must have run"
    assert order == GOLDEN_ANCESTORS_FIRST, (
        f"ancestors-first pop sequence DRIFTED from the M027 golden literal:"
        f"\n  captured: {GOLDEN_ANCESTORS_FIRST!r}"
        f"\n  now:      {order!r}"
    )


def test_golden_literals_are_mutually_distinct():
    """Guard the pin against a vacuous copy-paste: the two captured
    sequences differ (they only agree through the second element), so each
    test really pins its own strategy's shape."""
    assert sorted(GOLDEN_DIRECT_FIRST) == sorted(GOLDEN_BFS), (
        "both strategies must reach the same (name, tier) PAIRS -- ordering "
        "strategy changes sequence, never the per-person tier"
    )
    assert GOLDEN_DIRECT_FIRST != GOLDEN_BFS
    assert GOLDEN_DIRECT_FIRST[0] == GOLDEN_BFS[0], "only the first entry (the root) agrees"
    assert GOLDEN_DIRECT_FIRST[1] != GOLDEN_BFS[1]

    # ancestors-first reaches the same NAMES as direct-first but reclassifies
    # the root's siblings (collateral -> descendant) under the ancestor-
    # anchored phase-2 scope, so the (name, tier) PAIRS differ -- that is the
    # eligibility expansion (D126) captured at the golden level.
    def _names(order: list[tuple[str, str]]) -> list[str]:
        return sorted(name for name, _ in order)

    assert _names(GOLDEN_ANCESTORS_FIRST) == _names(GOLDEN_DIRECT_FIRST), (
        "ancestors-first and direct-first must reach the same NAMES at this "
        "budget; the expansion reclassifies, it does not drop anyone"
    )
    assert sorted(GOLDEN_ANCESTORS_FIRST) != sorted(GOLDEN_DIRECT_FIRST), (
        "ancestors-first must reclassify the root's siblings (collateral -> "
        "descendant), so its (name, tier) pairs differ from direct-first's"
    )
    assert GOLDEN_ANCESTORS_FIRST[0] == ("Otto Brenner", "self"), (
        "every strategy starts with the root"
    )
