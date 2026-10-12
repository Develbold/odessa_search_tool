"""Measure the search walk's pop-time classification cost, and the D085
per-version precompute's effect on it (M011/S04 T03).

The walk's pop-time re-classification is load-bearing: SearchQueue.popleft()
re-classifies every pending entry per pop (that re-classification IS the
re-promotion mechanism; CLAUDE.md's search-ordering rules say no separate
reprioritization call exists and none should be added). Pre-S04, every such
_classify call did the FULL work inline: one person_identity_key
normalization + identity-index lookup, then -- when the name resolved to a
person -- two nx.has_path BFS on the parent-child graph followed by a full
NON-VIEW graph.g.to_undirected() deepcopy (networkx copies every node/edge
datum; the M011 profile measured a 31M-deepcopy storm and a 57.5s-cum
lineage share of the warm walk). Post-S04 (D085) the same _classify call is
a memo lookup (resolve results memoized per graph identity version) plus
O(1) set membership (the three root-centric reachability sets rebuilt
lazily once per topology-changing burst by PersonGraph._rebuild_lineage_sets:
two pcg traversals + one component walk over the undirected VIEW).

This script is OFFLINE and TRANSPORT-FREE by construction: no PoliteSession,
no socket, no .odessa_cache, no HTTP at all -- it builds a synthetic
PersonGraph + SearchQueue directly (the same graph API the extraction layer
calls: get_or_create_person, add_relationship, set_generation_root) over
numbered Given#####/Surname##### tokens (INV-05: no real names). Parsing and
extraction are deliberately absent -- they are S02's measured surface; this
walk measures only the queue/graph classification storm. There is no RNG,
no date, and no environment read beyond argv; the walk's pop order is fully
determined by the deterministic schedule and the direct-first strategy's
tier rules, so two runs agree on every count and on the printed record
shape -- only wall columns vary.

The workload mirrors run_crawl's loop shape at the plan's calibration scale
(default --people 200; --queue 100 = the plan's ~100-pending operating
point): popleft (which re-classifies everything pending) -> hit: the popped
person's schedule links, processed like the real relatives loop with one
create/add_relationship/append block per relative (identity and topology
version axes both churn every burst, mixing parent-child edges and spouse
welds) -> append the newly discovered relative names. Family shape: a
binary tree grown from the subject's parents and children (every pool
member one parent link, so descendants, 3-generation-cousin branches, and
the subject's own 2-generation ancestry all appear), spouse welds between
every even partner pair, and an isolate band (~1/13 of the pool, reached
only by name-only mentions: a person exists, is searched, and stays
edge-less -- the INV-03 failed-check-rejects-the-edge shape). The --queue
ceiling drops an append that would push pending past it (the person is
created but never searched), which is how the real enqueue gates' elisions
shape a bounded queue; eligibility here is the not-visited /
not-already-pending / ceiling form, with the real walk's depth and
generation-limit gates mirrored by the pool's finite discovery span rather
than re-derived.

Self-checking expectations: the walk derives its expected contract counts
from its own schedule AS IT RUNS (implementation-truth graph version deltas
plus the append-follows-edge interlock, not hand-waved constants), and the
measured pass asserts them BEFORE any record line is printed, so a memo
regression is a loud non-zero exit with no plausible-looking record:

  - non-view to_undirected() calls during the walk == 0: a wrapper around
    MultiDiGraph.to_undirected passes legal as_view calls through and
    counts any as_view-falsy one;
  - lineage-set rebuilds == the count the schedule's bump/append interlock
    dictates: every add_relationship bump inside the walk is immediately
    followed by that relative's append, whose _classify consults the stale
    sets once (one rebuild per edge bump); the bookkept exceptions are an
    edge whose append the ceiling dropped (its rebuild defers to the next
    classify pass, a whole deferral window collapsing into one rebuild, or
    staying unbuilt at the walk's very end) and the first-per-version
    build itself (one more rebuild);
  - resolve calls == every distinct name's first classify plus one more
    per identity-version change that classify batch happens after (the
    memo clears on graph.identity_version; a pop's create-group bumps it,
    so the next classify batch re-resolves every pending name not yet
    resolved at the new version).

Beside the measured post-S04 walk wall, the script measures the OLD formula
inline as the honest pre-S04 baseline unit (MEM282 pattern: no code toggle,
no pre-change measurement task): the pre-S04 _classify expressed as code --
one person_identity_key resolve plus two nx.has_path on the parent-child
graph plus one NON-VIEW to_undirected plus one nx.has_path on it -- timed
over a deterministic sample of resolved persons on the walk's final (largest)
graph, so the arithmetic pre-S04 equivalent is pops x mean pending x unit.
Measuring the unit on the final graph slightly OVERSTATES the walk's true
mean per-classify cost (mid-walk sizes were smaller); it is reported as a
same-magnitude arithmetic baseline, not an exact replays-along-the-walk
number. Plan-time calibration (gsd_exec 7004a1b6, 179 people / 224 edges,
this machine): old lineage ~3.48 ms/call, ~2.84 ms of it the non-view
to_undirected, resolve ~1 us -- the ~200-pop x ~100-pending warm-run storm
projects ~70 s, matching the profile's 57.5 s cum walk share.

Measured numbers (2026-10-12, M011/S04, same machine/day as the record in
docs/open_tasks.md section 29 -- the same machine as every earlier
scripts/measure_* record).  From the task's own recorded run (default
flags: --people 200 --queue 100; a later run lands in the same band, not
byte-equal timings; the numbers below are the M011/S04 T03 record):

    pool 200 tokens; created 200 persons (0 created-never-searched by the
    100-pending ceiling); 273 add_relationship bumps during the walk (0
    appends the ceiling dropped); identity version churned 199x during the
    walk (the resolve memo's invalidation axis).
    the walk: 200 pops (queue fully drained); pending peak 78, mean pending
    38.1 over those pops; 8,021 classify events (every popleft bucketing
    classifies all pending; append-time and peek_tier classifies included)
    -- every one of which pre-S04 would have cost the full old formula on
    a resolved person.
    D085 post-S04 walk wall: 70.0 ms; lineage-set rebuilds 269 == the
    schedule's interlock expectation (273 walk bumps + the subject
    anchor's first build = 274, of which 5 bumps were absorbed into a
    neighboring rebuild when a same-hit later append already paid them);
    rebuild wall 47.2 ms = 67% of the walk (the two pcg traversals + one
    component walk once per burst are the remaining inherent cost).
    resolve calls 3,926 == the per-distinct-name-per-identity-version
    expectation (3,926, derived in-walk); non-view to_undirected calls
    during the walk: 0; lineage-set membership entries at walk end: 307.
    inline old-formula classify unit on the final graph: 8 samples, mean
    2.11 ms (min 0.02 ms -- ancestor/descendant samples short-circuit
    before the undirected copy; max 5.72 ms -- the collateral/unconnected
    branch pays the full non-view to_undirected deepcopy); 3 non-view
    copies counted in that phase (the pre-S04 cost, measured as data).
    arithmetic pre-S04 equivalent: 200 pops x 38.1 mean pending x 2.11 ms
    ~= 16.0 s; measured walk 0.070 s ~= 230x below it. The plan-time
    projection for the same storm was ~70 s of a 57.5 s-cum warm walk
    (57.5 s cum lineage share) -- the synthetic storm sits on that band
    with the honest caveat that the synthetic walk's pending mass (mean
    38) is smaller than the profile's ~100-pending one.
    --also-large (--people 2000 --queue 100): 1,814 pops (the ceiling
    dropped 713 appends; 182 created-never-searched persons remain), mean pending
    86.0, 159,682 classify events, measured walk 2,572 ms, 2,367 rebuilds
    == the interlock (2,716 walk bumps + first build = 2,717, 350
    absorbed), rebuild wall 2,319 ms = 90% of the walk, resolve 105,778 ==
    expected; unit mean 14.68 ms (max 48.27 ms); arithmetic pre-S04
    equivalent ~= 2,290 s (~38 min) ~= 890x above the measured walk: the
    win holds and widens as the graph grows, while the rebuild share grows
    with it (the remaining cost concentrates in the per-burst rebuilds,
    as the honest remaining-cost statement says).

Usage:
  python scripts/measure_search_walk_cost.py
  python scripts/measure_search_walk_cost.py --people 60 --queue 40  # quick smoke-check
  python scripts/measure_search_walk_cost.py --also-large            # second scale run
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

import networkx as nx

# Always import the odessa_tool that ships next to this script.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table, person_identity_key
from odessa_tool.search_order import SearchQueue

# The INV-05 name material: numbered tokens only; the evidence URL is
# synthetic and never fetched; the search_name is a synthetic subject token.
_SYNTH_URL = "https://example.invalid/synth"
_PATTERN = "synth_walk_cost"
_STRATEGY = "direct-first"  # run_crawl's default strategy

# Samples for the inline old-formula unit measurement (post-walk).
_UNIT_SAMPLES = 8

# Paranoia bound: pops can never exceed the pool (each name pends at most
# once); the cap exists only so a future schedule bug fails fast instead of
# spinning. Never reached by the shipped schedule.
_POP_CAP_FACTOR = 100


def _given(i: int) -> str:
    """The INV-05 numbered given token for pool index i."""
    return f"Given{i:05d}"


def _surname(i: int) -> str:
    """The INV-05 numbered surname token for pool index i."""
    return f"Surname{i:05d}"


def _build_workload(n_people: int) -> dict:
    """The deterministic pool-relative discovery schedule.

    Returns a dict whose `touching` maps pool INDEX -> an ordered list of
    (kind, a, b) link tuples with pool indices as the two ends:

      kind "parent-child": a is the parent, b the child (stored a -> b);
      kind "spouse": a, b a welded couple;
      kind "mention": a is the owner whose pop discovers b as a name-only
      mention (b's person is created and enqueued, no edge: the INV-03
      unlinked shape).

    Parent-child/spouse links are attached to BOTH touching ends (both
    sides attempt them, as two real documents would); the first attempt
    creates/links/enqueues and a later attempt exercises the real
    duplicate-evidence early return plus the enqueue gate. Each name can
    therefore pend at most once, so the queue's pending entries are
    distinct names by construction (the real walk's duplicate-append
    windows are a superset of the same formula's work, not a different
    formula).
    """
    isolate_band = max(1, n_people // 13)
    iso_start = n_people - isolate_band

    pc_links: list[tuple[int, int]] = []  # (parent, child)
    pc_links.append((1, 0))  # the subject's two parents (ancestor tier)
    pc_links.append((2, 0))
    for i in range(n_people):
        if i in (1, 2):
            continue  # the subject's parents: parentless inside the pool
        if i in (3, 4):
            pc_links.append((0, i))  # the subject's children
        elif 5 <= i < iso_start:
            pc_links.append(((i - 1) // 2, i))
    welds: list[tuple[int, int]] = [
        (i, i + 1) for i in range(6, iso_start - 1, 2)
    ]
    mentions: list[tuple[int, int]] = [
        (owner, iso_start + owner) for owner in range(isolate_band)
    ]

    touching: dict[int, list[tuple[str, int, int]]] = {
        i: [] for i in range(n_people)
    }
    for a, b in pc_links:
        touching[a].append(("parent-child", a, b))
        touching[b].append(("parent-child", a, b))
    for x, y in welds:
        touching[x].append(("spouse", x, y))
        touching[y].append(("spouse", x, y))
    for owner, iso in mentions:
        touching[owner].append(("mention", owner, iso))

    return {
        "touching": touching,
        "isolate_band": isolate_band,
        "iso_start": iso_start,
    }


def _old_formula_classify(
    graph: PersonGraph, given: str, surname: str, variant_table,
) -> str:
    """The pre-S04 _classify + lineage() expressed as code (the MEM282
    pattern: the old baseline is measured as behavior, no code toggle):
    one person_identity_key resolve + index lookup, then the old lineage --
    two nx.has_path BFS on the parent-child graph, then a full NON-VIEW
    to_undirected() deepcopy, then one nx.has_path on it. Verbatim the old
    formula the T01 battery carries as its oracle."""
    key = person_identity_key(given, surname, variant_table)
    person_id: str | None = None
    if key.is_matchable:
        person_id = graph._identity_index.get((key.given, key.surname, None))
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
    if (
        undirected.has_node(person_id) and undirected.has_node(root)
        and nx.has_path(undirected, person_id, root)
    ):
        return "collateral"
    return "unconnected"


def _record_for_scale(n_people: int, ceiling: int) -> dict:
    """One walk pass at the given pool/ceiling: build the graph and queue,
    run the measured walk with contract counters, assert the contract
    counts, measure the inline old-formula unit, print the record, return
    it."""
    variant_table = load_variant_table()
    graph = PersonGraph()
    schedule = _build_workload(n_people)
    touching = schedule["touching"]

    # Setup: the subject is created and anchored, and their name enters the
    # queue; the resolve memo sees identity version 1 from here on.
    root_person = graph.get_or_create_person(_given(0), _surname(0), variant_table, 0)
    graph.set_generation_root(root_person.id)
    root_index = 0
    id_of_index: dict[int, str] = {root_index: root_person.id}
    index_of_id: dict[str, int] = {root_person.id: root_index}

    # The queue's resolver: crawl.py's exact _resolve_person_id semantics,
    # counting every call. The memo sits around it in SearchQueue._classify,
    # so this counter measures memo misses -- the per-distinct-name-per-
    # identity-version normalization work D085 bounds.
    resolve_calls = [0]

    def resolver(given: str, surname: str) -> str | None:
        resolve_calls[0] += 1
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            return None
        return graph._identity_index.get((key.given, key.surname, None))

    queue: SearchQueue = SearchQueue(graph, _STRATEGY, resolve=resolver)
    root_entry = (_given(0), _surname(0), 0)
    queue.append(root_entry)  # classifies the subject once (a fresh name)
    pending_names: set[tuple[str, str]] = {(_given(0), _surname(0))}
    visited: set[tuple[str, str]] = set()

    # Behavior-counting wrappers (instance-level, restored in the finally):
    # _classify counts classify events (the storm's size); the rebuild
    # wrapper counts lineage-set rebuilds and their walls.
    classify_calls = [0]
    real_classify = queue._classify

    def classify_wrapper(entry):
        classify_calls[0] += 1
        return real_classify(entry)

    queue._classify = classify_wrapper

    rebuild_count = [0]
    rebuild_wall_ms = [0.0]
    real_rebuild = graph._rebuild_lineage_sets

    def rebuild_wrapper(root_id):
        t0r = time.perf_counter()
        real_rebuild(root_id)
        rebuild_wall_ms[0] += (time.perf_counter() - t0r) * 1000.0
        rebuild_count[0] += 1

    graph._rebuild_lineage_sets = rebuild_wrapper

    # ------------------------------------------------------------------
    # The walk. Self-checking bookkeeping (see the module docstring):
    # expected_resolves and expected_rebuilds derive from the walk's own
    # schedule as it runs, against implementation-truth version deltas.
    # ------------------------------------------------------------------
    expected_resolves = 1  # the subject's own enqueue classify (a fresh name)
    resolved_version = graph.identity_version  # the version the root resolved at
    in_memo_pending = 1  # pending names already resolved at that version
    expected_rebuilds = 0
    lineage_topo_seen: int | None = None  # topo version the sets were last built through
    root_popped = False

    pops = 0
    pending_peak = 0
    pending_sum = 0
    appended_total = 0
    dropped_by_ceiling = 0
    walk_topo_start = graph.topology_version
    walk_identity_start = graph.identity_version

    def _relationship(
        rel_type: str, a_id: str, b_id: str, link_a: int, link_b: int,
    ) -> Relationship:
        # ONE evidence document per pool link: both touching ends' attempts
        # cite the same document, so the second attempt is genuinely
        # duplicate evidence and takes the real early return (no bump).
        return Relationship(
            type=rel_type,
            person_a=a_id,
            person_b=b_id,
            confidence=0.9,
            evidence=Evidence(
                document_url=f"{_SYNTH_URL}/sheet_{link_a:05d}_{link_b:05d}.txt",
                search_name=f"{_given(link_a)} {_surname(link_a)}",
                category="Bessarabian Collection",
                snippet_text="synthetic family sheet rows (numbered tokens)",
                pattern_name=_PATTERN,
            ),
        )

    to_watch_count = [0]
    real_to_undirected = nx.MultiDiGraph.to_undirected

    def to_undirected_wrapper(graph_self, as_view=False):
        if not as_view:
            to_watch_count[0] += 1  # a return of the per-classify deepcopy storm
        return real_to_undirected(graph_self, as_view=as_view)

    nx.MultiDiGraph.to_undirected = to_undirected_wrapper

    walk_t0 = time.perf_counter()
    try:
        while queue and pops < _POP_CAP_FACTOR * n_people:
            pending_before = len(queue)
            pops += 1
            pending_peak = max(pending_peak, pending_before)
            pending_sum += pending_before

            entry = queue.popleft()  # classifies every pending entry (the storm)
            given, surname, depth = entry
            pending_names.discard((given, surname))

            # The batch's resolve expectation: pending names not yet resolved
            # at the current identity version (a create-group's bump cleared
            # them; the batch re-resolves them once).
            if graph.identity_version != resolved_version:
                in_memo_pending = 0
                resolved_version = graph.identity_version
            batch_misses = max(0, pending_before - in_memo_pending)
            expected_resolves += batch_misses
            # After the batch every pending name is resolved at this version;
            # the pop removes exactly one pending entry from the queue.
            in_memo_pending = pending_before - 1

            # The rebuild expectation: the batch's classifies all resolve to
            # created non-root persons (the subject is the only self-classify)
            # except on the very first pop, whose batch holds only the root's
            # own entry; so the batch rebuilds the sets once iff their
            # version is behind the current topology (a ceiling-dropped
            # append's edge bump is paid right here when it is still owed --
            # a later same-hit rebuild already past it owes nothing).
            batch_non_root_members = pending_before - (1 if not root_popped else 0)
            if batch_non_root_members > 0 and (
                lineage_topo_seen is None
                or lineage_topo_seen != graph.topology_version
            ):
                expected_rebuilds += 1
                lineage_topo_seen = graph.topology_version

            key = person_identity_key(given, surname, variant_table)
            identity_tuple = (key.given, key.surname)
            if identity_tuple in visited:
                # The real visited gate (it never fires in this schedule:
                # names pend at most once) -- mirrored for the loop shape.
                queue.append_tier.pop(entry, None)
                if depth == 0:
                    root_popped = True
                continue
            visited.add(identity_tuple)
            if depth == 0:
                root_popped = True

            # In this schedule every enqueued name's person already exists
            # (discovery creates; only the root was created at setup), so the
            # pop's get_or_create returns the existing person -- the same
            # no-bump path run_crawl's pops take for their hits' relatives.
            id_before = graph.identity_version
            person = graph.get_or_create_person(given, surname, variant_table, depth)
            if graph.identity_version != id_before:
                # Unreached in the shipped schedule; implementation-truthful:
                # a bump here cleared the resolve memo.
                in_memo_pending = 0
                resolved_version = graph.identity_version

            # The pop's real tier bookkeeping (run_crawl's exact sequence;
            # peek_tier's classify is a memo hit: no resolve, no rebuild).
            pop_tier = queue.peek_tier(entry)
            queue.append_tier.pop(entry, pop_tier)

            # The hit: this person's schedule links, one block per relative,
            # each block create -> add_relationship -> append (the append
            # follows its own edge: the interlock the rebuild arithmetic
            # pins).
            pool_index = index_of_id[person.id]
            for kind, a, b in touching[pool_index]:
                partner_index = b if pool_index == a else a
                p_given, p_surname = _given(partner_index), _surname(partner_index)

                id_before = graph.identity_version
                partner_id = id_of_index.get(partner_index)
                if partner_id is None:
                    partner_person = graph.get_or_create_person(
                        p_given, p_surname, variant_table, depth
                    )
                    id_of_index[partner_index] = partner_person.id
                    index_of_id[partner_person.id] = partner_index
                else:
                    partner_person = graph.get_person(partner_id)
                if graph.identity_version != id_before:
                    # A new person: the resolve memo was cleared wholesale.
                    in_memo_pending = 0
                    resolved_version = graph.identity_version

                edge_added = False
                if kind != "mention":
                    topo_before = graph.topology_version
                    graph.add_relationship(
                        _relationship(
                            kind, id_of_index[a], id_of_index[b], a, b
                        )
                    )
                    edge_added = graph.topology_version != topo_before

                # The enqueue gate: not visited, not already pending, and
                # pending under the ceiling (the real gates' visited / depth /
                # generation-limit elisions produce exactly this shape: the
                # relative is created but never searched).
                p_key = person_identity_key(p_given, p_surname, variant_table)
                blocked = (
                    (p_key.given, p_key.surname) in visited
                    or (p_given, p_surname) in pending_names
                    or len(queue) >= ceiling
                )
                if blocked:
                    if edge_added and (p_given, p_surname) not in pending_names and (
                        (p_key.given, p_key.surname) not in visited
                    ):
                        # Fresh partner, blocked by the ceiling only: the
                        # person is created but never searched (the real
                        # gates' elision shape); its edge bump's rebuild is
                        # paid at the next classify pass that finds the sets
                        # stale, if any remains.
                        dropped_by_ceiling += 1
                    continue

                queue.append((p_given, p_surname, depth + 1))
                pending_names.add((p_given, p_surname))
                appended_total += 1
                expected_resolves += 1  # a fresh name's first classify resolves
                in_memo_pending += 1
                if edge_added:
                    # The append-follows-edge interlock: the queued classify
                    # just consulted the stale sets -- one rebuild now.
                    expected_rebuilds += 1
                    lineage_topo_seen = graph.topology_version
            # End of hit for this popped person.
    finally:
        # The wrappers must never leak past the walk window (an AssertionError
        # in the walk would otherwise leave them installed for the rest of
        # the process -- a pytest run of the battery, not just this script).
        nx.MultiDiGraph.to_undirected = real_to_undirected
        graph._rebuild_lineage_sets = real_rebuild
        queue._classify = real_classify

    walk_wall_ms = (time.perf_counter() - walk_t0) * 1000.0

    created = len(graph._people)
    relations_added = graph.topology_version - walk_topo_start
    identity_bumps = graph.identity_version - walk_identity_start

    # The loud contract assertions, BEFORE any record line is printed: a
    # memo regression must kill the script with a non-zero exit with no
    # plausible-looking record.
    if to_watch_count[0] != 0:
        raise AssertionError(
            f"the walk made {to_watch_count[0]} non-view to_undirected calls "
            "(the per-classify deepcopy storm is back); refusing to print a record"
        )
    if rebuild_count[0] != expected_rebuilds:
        raise AssertionError(
            f"the walk ran {rebuild_count[0]} lineage-set rebuilds but the "
            f"schedule's bump/append interlock says {expected_rebuilds}; "
            "refusing to print a record"
        )
    if resolve_calls[0] != expected_resolves:
        raise AssertionError(
            f"the walk called the resolver {resolve_calls[0]}x but the "
            f"per-distinct-name-per-identity-version expectation says "
            f"{expected_resolves}; refusing to print a record"
        )

    # ------------------------------------------------------------------
    # The inline old-formula unit on the walk's final graph (the MEM282
    # pre-S04 baseline; the walk's non-view wrapper is uninstalled, so this
    # phase's own copies are data, not a contract violation).
    # ------------------------------------------------------------------
    unit_to_undirected = [0]
    real_unit_to_undirected = nx.MultiDiGraph.to_undirected

    def unit_to_undirected_wrapper(graph_self, as_view=False):
        if not as_view:
            unit_to_undirected[0] += 1
        return real_unit_to_undirected(graph_self, as_view=as_view)

    nx.MultiDiGraph.to_undirected = unit_to_undirected_wrapper
    created_ids = sorted(graph._people, key=lambda pid: int(pid[1:]))
    candidates = [pid for pid in created_ids if pid != root_person.id]
    step = max(1, len(candidates) // _UNIT_SAMPLES)
    candidates = candidates[::step][:_UNIT_SAMPLES]
    unit_ms: list[float] = []
    try:
        for pid in candidates:
            idx = index_of_id[pid]
            t0u = time.perf_counter()
            _ = _old_formula_classify(graph, _given(idx), _surname(idx), variant_table)
            unit_ms.append((time.perf_counter() - t0u) * 1000.0)
    finally:
        nx.MultiDiGraph.to_undirected = real_unit_to_undirected

    # The printed record (only reached when every contract assertion held).
    pending_mean = pending_sum / pops if pops else 0.0
    unit_mean_ms = statistics.mean(unit_ms) if unit_ms else 0.0
    pre_s04_equivalent_ms = pops * pending_mean * unit_mean_ms
    speedup = pre_s04_equivalent_ms / walk_wall_ms if walk_wall_ms > 0.0 else None
    rebuild_share = rebuild_wall_ms[0] / walk_wall_ms if walk_wall_ms > 0.0 else 0.0
    rebuild_absorbed = max(0, relations_added + 1 - rebuild_count[0])
    lineage_set_entries = (
        len(graph._lineage_ancestors)
        + len(graph._lineage_descendants)
        + len(graph._lineage_component)
    )

    _print_record(
        pool=n_people,
        ceiling=ceiling,
        created=created,
        pops=pops,
        appended_total=appended_total,
        dropped_by_ceiling=dropped_by_ceiling,
        relations_added=relations_added,
        identity_bumps=identity_bumps,
        pending_peak=pending_peak,
        pending_mean=pending_mean,
        classify_calls=classify_calls[0],
        walk_wall_ms=walk_wall_ms,
        rebuilds=rebuild_count[0],
        rebuild_wall_ms=rebuild_wall_ms[0],
        rebuild_share=rebuild_share,
        rebuild_absorbed=rebuild_absorbed,
        resolve_calls=resolve_calls[0],
        expected_resolves=expected_resolves,
        to_walk_nonview=to_watch_count[0],
        unit_samples=len(unit_ms),
        unit_mean_ms=unit_mean_ms,
        unit_min_ms=min(unit_ms) if unit_ms else 0.0,
        unit_max_ms=max(unit_ms) if unit_ms else 0.0,
        unit_nonview=unit_to_undirected[0],
        lineage_set_entries=lineage_set_entries,
        pre_s04_equivalent_ms=pre_s04_equivalent_ms,
        speedup=speedup,
    )

    return {
        "people_pool": n_people,
        "queue_ceiling": ceiling,
        "created_people": created,
        "pops": pops,
        "appends": appended_total,
        "ceiling_dropped_appends": dropped_by_ceiling,
        "relations_added": relations_added,
        "identity_bumps_in_walk": identity_bumps,
        "pending_peak": pending_peak,
        "pending_mean_over_pops": round(pending_mean, 1),
        "classify_calls": classify_calls[0],
        "walk_wall_ms": round(walk_wall_ms, 1),
        "rebuilds": rebuild_count[0],
        "rebuild_wall_ms": round(rebuild_wall_ms[0], 1),
        "rebuild_share": round(rebuild_share, 2),
        "rebuild_absorbed": rebuild_absorbed,
        "resolve_calls": resolve_calls[0],
        "resolve_expected": expected_resolves,
        "to_undirected_nonview_calls_in_walk": to_watch_count[0],
        "lineage_set_entries_final": lineage_set_entries,
        "unit_samples": len(unit_ms),
        "old_unit_ms_mean": round(unit_mean_ms, 2),
        "old_unit_ms_min": round(min(unit_ms), 2) if unit_ms else 0.0,
        "old_unit_ms_max": round(max(unit_ms), 2) if unit_ms else 0.0,
        "pre_s04_equivalent_ms": round(pre_s04_equivalent_ms),
        "walk_speedup_vs_pre_s04": round(speedup) if speedup else None,
    }


def _print_record(**fields) -> None:
    """One scale pass's printed record shape (the battery's byte-level
    determinism pin target; only the floats' values may vary)."""
    print(
        f"  workload: pool {fields['pool']} tokens; created {fields['created']} "
        f"persons ({fields['created'] - fields['pops']} created-never-searched "
        f"by the {fields['ceiling']}-pending ceiling); "
        f"{fields['relations_added']} relationship edges added during the "
        f"walk ({fields['dropped_by_ceiling']} appends the ceiling dropped); "
        f"identity version churned {fields['identity_bumps']}x during the "
        "walk (the resolve memo's invalidation axis)."
    )
    print(
        f"  the walk: {fields['pops']} pops; pending peak "
        f"{fields['pending_peak']}, mean pending {fields['pending_mean']:.1f} "
        f"over those pops; {fields['classify_calls']:,} classify events "
        "(every popleft bucketing classifies all pending; append-time and "
        "peek_tier classifies included)."
    )
    print(
        f"  D085 post-S04 walk wall: {fields['walk_wall_ms']:.1f} ms; "
        f"lineage-set rebuilds {fields['rebuilds']} (== the schedule's "
        f"interlock expectation; the walk performed "
        f"{fields['relations_added']} add_relationship bumps + the subject "
        f"anchor's first build = {fields['relations_added'] + 1}, of which "
        f"{fields['rebuild_absorbed']} bump(s) were absorbed into a "
        "neighbor rebuild when a same-hit later append already paid them); "
        f"rebuild wall {fields['rebuild_wall_ms']:.1f} ms = "
        f"{100.0 * fields['rebuild_share']:.1f}% of the walk."
    )
    print(
        f"  resolve calls: {fields['resolve_calls']:,} == the "
        f"per-distinct-name-per-identity-version expectation "
        f"({fields['expected_resolves']:,}); non-view to_undirected calls "
        f"during the walk: {fields['to_walk_nonview']} (the deepcopy storm "
        "is gone); lineage-set membership entries at walk end: "
        f"{fields['lineage_set_entries']} (the memos' O(V + distinct-names) "
        "footprint; both die with their instances)."
    )
    print(
        "  inline old-formula classify unit on the final graph (the MEM282 "
        "pre-S04 baseline, no code toggle):"
    )
    print(
        f"    {fields['unit_samples']} samples; mean {fields['unit_mean_ms']:.2f} ms, "
        f"min {fields['unit_min_ms']:.2f} ms (ancestor/descendant samples "
        f"short-circuit before the undirected copy), max "
        f"{fields['unit_max_ms']:.2f} ms (the collateral/unconnected branch "
        f"pays the full non-view to_undirected deepcopy); "
        f"{fields['unit_nonview']} non-view to_undirected calls counted "
        "in this phase (the pre-S04 cost, measured as data)."
    )
    print(
        f"  arithmetic pre-S04 equivalent: {fields['pops']} pops x "
        f"{fields['pending_mean']:.1f} mean pending x "
        f"{fields['unit_mean_ms']:.2f} ms = "
        f"{fields['pre_s04_equivalent_ms'] / 1000.0:.1f} s; measured walk "
        f"{fields['walk_wall_ms'] / 1000.0:.3f} s"
        + (f" ~= {fields['speedup']:.1f}x below it" if fields["speedup"] else "")
        + " (the plan-time projection for the same storm was ~70 s of a "
        "57.5 s-cum warm walk)."
    )
    print(
        "  honest remaining cost: per-burst lineage-set rebuilds are "
        "inherent (two pcg traversals + one component walk per "
        "topology-changing burst, O(V+E) each; the first build per version "
        "included), and so is one resolve normalization per distinct name "
        "per identity version; the per-classify memo-membership O(1) is "
        "what replaced the pre-S04 per-classify two-has_path-plus-deepcopy."
    )
    print(
        "  mutation-bump contract for future code: any new PersonGraph "
        "mutation path must bump the matching version counter "
        "(identity_version at the new-person path; topology_version at "
        "edge additions and root re-anchoring) or both memos silently serve "
        "stale answers."
    )
    print(
        "  owed operator step (MEM079): the real warm-cache walk wall on "
        "the main checkout stays the operator's measurement -- the "
        "gitignored .odessa_cache is unreachable from worktrees. Warm the "
        "real cache, then run the warm cache-only replay"
    )
    print(
        "    python scripts/reexport_cache_only.py --given <G> --surname <S> \\\n"
        "      --contact <contact> --max-tree-search-depth 1 --max-requests 5000 \\\n"
        "      --cache-dir .odessa_cache"
    )
    print(
        "  and record the run's wall beside the committed synthetic record "
        "above -- never as a substitute for it."
    )


def main(argv: list[str] | None = None) -> dict:
    """Run the measurement and print the record; returns the record dict
    (the battery pins counts, bookkeeping, and printed shape between
    runs; only the wall columns are timing-only)."""
    parser = argparse.ArgumentParser(
        description=(
            "Measure the search walk's pop-time classification cost and the "
            "D085 per-version precompute's effect (M011/S04 T03). Offline, "
            "synthetic graph+queue only -- no transport, no .odessa_cache."
        ),
    )
    parser.add_argument(
        "--people", type=int, default=200,
        help=(
            "pool size: the deterministic family map's token count "
            "(default 200, the plan's warm-run calibration scale)"
        ),
    )
    parser.add_argument(
        "--queue", type=int, default=100,
        help=(
            "the pending-entry ceiling (default 100, the plan's ~100-pending "
            "warm-run operating point); an append that would push pending "
            "past the cap is dropped -- the person is created but never "
            "searched, as the real enqueue gates' elisions are never searched"
        ),
    )
    parser.add_argument(
        "--also-large", action="store_true",
        help=(
            "run a second walk pass at --large-people and print its record "
            "too (shows the win holds as the graph grows)"
        ),
    )
    parser.add_argument(
        "--large-people", type=int, default=2000,
        help="pool size for the --also-large pass (default 2000)",
    )
    args = parser.parse_args(argv)
    if args.people < 2 or args.queue < 1:
        raise SystemExit("error: --people needs >= 2 and --queue needs >= 1")

    print(
        "Synthetic search-walk classification cost "
        "(D085 per-version precompute + resolve memo, M011/S04 T03)"
    )
    print(
        "  offline by construction: a synthetic PersonGraph + SearchQueue "
        "built directly over numbered tokens -- no PoliteSession, no "
        "socket, no .odessa_cache, no transport; the walk's pops come from "
        "the REAL direct-first SearchQueue, and the pre-S04 baseline is "
        "the old formula expressed inline as code (no toggle)."
    )
    print()
    record = _record_for_scale(args.people, args.queue)
    if args.also_large:
        if args.large_people < 2:
            raise SystemExit("error: --large-people needs >= 2")
        print()
        record["also_large"] = _record_for_scale(args.large_people, args.queue)
    return record


if __name__ == "__main__":
    main()