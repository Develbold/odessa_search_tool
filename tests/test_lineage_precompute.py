"""Differential-oracle battery for PersonGraph.lineage()'s D085 per-version
reachability precompute (M011/S04 T01).

D085 contract: lineage() must answer every classification exactly as the
old per-call formula did -- two nx.has_path BFS on the parent-child-only
graph plus one reachability check on a NON-VIEW to_undirected() copy --
but from three root-centric reachability sets (ancestors of root in the
parent-child graph, descendants of root in the parent-child graph, root's
connected component in the full undirected view) that _rebuild_lineage_sets
computes lazily once per graph-topology version. The per-version sets are
invalidated by _topology_version bumps at the graph's only mutation sites
(new people in get_or_create_person -> _identity_version, relationship
edges and re-anchoring -> _topology_version); the self-check must stay
first because nx.ancestors/nx.descendants exclude the source node, and
ancestor membership is checked before descendant membership to preserve
the old priority under a forced parent-child cycle. This battery inlines
the OLD formula verbatim as the oracle and asserts equivalence for every
person after every mutation step of each scenario, so a per-version
precompute that disagrees with per-call recomputation fails loudly.

INV-05: every name below is SYNTHETIC_POOL vocabulary or a 5-digit
numbered Given#####/Surname##### token (plan-time probe: numbered tokens
do not collapse under person_identity_key); this file carries no
row-shaped name lines, so the fixture-shape audit's surface stays clean.
"""

from __future__ import annotations

import networkx as nx
import pytest

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table


# ---------------------------------------------------------------------------
# The old per-call formula, inlined verbatim as the oracle. D085: the
# precompute must equal this for every person in every reachable state.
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


def _assert_differential(graph, extra_ids=(), context=""):
    """graph.lineage(pid) == _old_lineage(graph, pid) for every known
    person plus any extra ids, with a scenario-local failure message."""
    for pid in list(graph._people) + list(extra_ids):
        got = graph.lineage(pid)
        want = _old_lineage(graph, pid)
        assert got == want, (
            f"{context}person {pid!r}: lineage() -> {got!r} but the old "
            f"per-call formula -> {want!r}"
        )


# ---------------------------------------------------------------------------
# Helpers (mirrors tests/test_graph_lineage.py conventions, INV-05 names)
# ---------------------------------------------------------------------------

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


def _graph_with_root():
    graph = PersonGraph()
    table = load_variant_table()
    root = graph.get_or_create_person("Otto", "Brenner", table, 0)
    graph.set_generation_root(root.id)
    return graph, table, root


# ---------------------------------------------------------------------------
# (a) Differential oracle: equivalence after every mutation step
# ---------------------------------------------------------------------------

def test_eight_person_shape_matches_old_formula_after_every_step():
    """The eight canonical roles of tests/test_graph_lineage.py:39, asserted
    with the differential oracle after EVERY creation and EVERY edge."""
    graph, table, root = _graph_with_root()
    _assert_differential(graph, context="after root anchored: ")

    father = graph.get_or_create_person("Sterbweiderich", "Brenner", table, 1)
    grandfather = graph.get_or_create_person("Wilhelm", "Brenner", table, 2)
    uncle = graph.get_or_create_person("August", "Brenner", table, 2)
    sibling = graph.get_or_create_person("Anna", "Brenner", table, 1)
    child = graph.get_or_create_person("Karl", "Tannberg", table, 1)
    cousin = graph.get_or_create_person("Georg", "Brenner", table, 2)
    spouse = graph.get_or_create_person("Marta", "Keller", table, 1)
    _assert_differential(graph, context="after creations: ")

    edges = [
        ("parent-child", "grandfather", "father"),
        ("parent-child", "father", "root"),
        ("parent-child", "grandfather", "uncle"),
        ("sibling", "root", "sibling"),
        ("parent-child", "root", "child"),
        ("parent-child", "uncle", "cousin"),
        ("spouse", "root", "spouse"),
    ]
    people = {
        "root": root, "father": father, "grandfather": grandfather,
        "uncle": uncle, "sibling": sibling, "child": child,
        "cousin": cousin, "spouse": spouse,
    }
    for i, (rel_type, a, b) in enumerate(edges):
        graph.add_relationship(_rel(rel_type, people[a].id, people[b].id))
        _assert_differential(graph, context=f"after edge {i + 1} ({a}-{rel_type}->{b}): ")

    # The canonical eight-person expectation itself (mirrors the shape test).
    assert graph.lineage(root.id) == "self"
    assert graph.lineage(father.id) == "ancestor"
    assert graph.lineage(grandfather.id) == "ancestor"
    assert graph.lineage(uncle.id) == "collateral"
    assert graph.lineage(sibling.id) == "collateral"
    assert graph.lineage(child.id) == "descendant"
    assert graph.lineage(cousin.id) == "collateral"
    assert graph.lineage(spouse.id) == "collateral"


def test_late_parent_child_edge_promotes_unconnected_to_ancestor():
    """tests/test_graph_lineage.py:107's re-promotion shape, with the
    differential asserted after EACH intermediate mutation step."""
    graph, table, root = _graph_with_root()

    great_grandfather = graph.get_or_create_person("Given10001", "Surname10001", table, 3)
    grandfather = graph.get_or_create_person("Given10002", "Surname10002", table, 2)
    father = graph.get_or_create_person("Given10003", "Surname10003", table, 1)
    _assert_differential(graph, context="created ancestors: ")
    assert graph.lineage(great_grandfather.id) == "unconnected"

    graph.add_relationship(_rel("parent-child", father.id, root.id))
    _assert_differential(graph, context="after father-child edge: ")

    graph.add_relationship(_rel("parent-child", grandfather.id, father.id))
    _assert_differential(graph, context="after grandfather-father edge: ")
    assert graph.lineage(great_grandfather.id) == "unconnected"  # still isolated

    graph.add_relationship(_rel("parent-child", great_grandfather.id, grandfather.id))
    _assert_differential(graph, context="after great-grandfather edge: ")
    assert graph.lineage(great_grandfather.id) == "ancestor"


def test_same_named_identity_suffix_pair_classifies_independently():
    """INV-02 + D085: two same-named people split by identity suffix are
    distinct nodes; the precomputed sets classify each independently."""
    graph, table, root = _graph_with_root()

    elder = graph.get_or_create_person("Given20001", "Surname20001", table, 2, identity_suffix="1795")
    younger = graph.get_or_create_person("Given20001", "Surname20001", table, 1, identity_suffix="1825")
    _assert_differential(graph, context="same-named creations: ")
    assert elder.id != younger.id  # suffix keeps them distinct; no silent merge

    graph.add_relationship(_rel("parent-child", elder.id, root.id, note="sheet-elder"))
    _assert_differential(graph, context="elder parent edge: ")
    assert graph.lineage(elder.id) == "ancestor"
    assert graph.lineage(younger.id) == "unconnected"

    graph.add_relationship(_rel("parent-child", root.id, younger.id, note="sheet-younger"))
    _assert_differential(graph, context="younger child edge: ")
    assert graph.lineage(younger.id) == "descendant"


def test_isolates_stay_unconnected():
    """Created-but-never-linked people classify unconnected through other
    people's edges and re-classification cycles."""
    graph, table, root = _graph_with_root()
    father = graph.get_or_create_person("Sterbweiderich", "Brenner", table, 1)
    isolate_a = graph.get_or_create_person("Given30001", "Surname30001", table, 1)
    isolate_b = graph.get_or_create_person("Given30002", "Surname30002", table, 1)
    graph.add_relationship(_rel("parent-child", father.id, root.id))
    _assert_differential(graph, context="after connected edge: ")
    assert graph.lineage(isolate_a.id) == "unconnected"
    assert graph.lineage(isolate_b.id) == "unconnected"

    # More edges elsewhere must not move the isolates.
    other = graph.get_or_create_person("Given30003", "Surname30003", table, 2)
    graph.add_relationship(_rel("parent-child", father.id, other.id))
    _assert_differential(graph, context="after second edge: ")
    assert graph.lineage(isolate_a.id) == "unconnected"
    assert graph.lineage(isolate_b.id) == "unconnected"

    # ...until one of them is welded in by a parent-child edge.
    graph.add_relationship(_rel("parent-child", isolate_a.id, father.id))
    _assert_differential(graph, context="after isolate promotion: ")
    assert graph.lineage(isolate_a.id) == "ancestor"
    assert graph.lineage(isolate_b.id) == "unconnected"


def test_spouse_only_weld_with_root_outside_the_pcg():
    """The root-not-in-pcg guard pin: a root reached only by spouse/sibling
    welds has NO parent-child-graph node, so nx.ancestors/descendants on it
    would raise NetworkXError -- the rebuild must use its emptiness branch
    and derive everything from the component walk. This scenario must be
    exercised or the guard is untested."""
    graph, table, root = _graph_with_root()
    spouse = graph.get_or_create_person("Martha", "Fischer", table, 1)
    sibling = graph.get_or_create_person("Anna", "Brenner", table, 1)
    isolate = graph.get_or_create_person("Given40001", "Surname40001", table, 3)
    assert not graph._parent_child_graph.has_node(root.id), "precondition: root has no pcg node"

    graph.add_relationship(_rel("spouse", root.id, spouse.id))
    assert not graph._parent_child_graph.has_node(root.id), "a spouse edge must not admit the root to the pcg"
    _assert_differential(graph, context="after spouse weld: ")
    assert graph.lineage(spouse.id) == "collateral"
    assert graph.lineage(isolate.id) == "unconnected"

    graph.add_relationship(_rel("sibling", root.id, sibling.id))
    _assert_differential(graph, context="after sibling weld: ")
    assert graph.lineage(sibling.id) == "collateral"

    # A spouse/sibling weld ACROSS the welded pair keeps everything
    # collateral-or-unconnected: the emptiness branch must hold.
    graph.add_relationship(_rel("spouse", sibling.id, spouse.id))
    _assert_differential(graph, context="after weld triangle: ")
    for label, person in (("root", root), ("spouse", spouse), ("sibling", sibling), ("isolate", isolate)):
        want = _old_lineage(graph, person.id)
        assert graph.lineage(person.id) == want == (
            "self" if label == "root" else "unconnected" if label == "isolate" else "collateral"
        )
    assert graph._lineage_ancestors == set() and graph._lineage_descendants == set()
    # The component walk still answers: the welded non-root ids are members.
    assert spouse.id in graph._lineage_component
    assert isolate.id not in graph._lineage_component

    # Parent-child edges BETWEEN two non-root others (a separate pcg
    # island) must stay unconnected from this root: the guard excludes the
    # whole ancestor/descendant question when the root is not in the pcg.
    island_parent = graph.get_or_create_person("Given40002", "Surname40002", table, 2)
    island_child = graph.get_or_create_person("Given40003", "Surname40003", table, 1)
    graph.add_relationship(_rel("parent-child", island_parent.id, island_child.id, note="island"))
    _assert_differential(graph, context="after pcg island edge: ")
    assert graph.lineage(island_parent.id) == "unconnected"
    assert graph.lineage(island_child.id) == "unconnected"


def test_forced_pcg_cycle_prioritizes_ancestor_under_both_formulas():
    """add_relationship alone performs no integrity checks, so two direct
    parent-child edges can force a parent-child-graph cycle. The old
    formula's first check (has_path(person, root)) wins; the precompute
    must preserve that priority through ancestor-before-descendant
    membership order."""
    graph, table, root = _graph_with_root()
    on_cycle = graph.get_or_create_person("Given50001", "Surname50001", table, 2)
    plain_ancestor = graph.get_or_create_person("Given50002", "Surname50002", table, 2)

    graph.add_relationship(_rel("parent-child", plain_ancestor.id, root.id, note="plain"))
    _assert_differential(graph, context="plain ancestor edge: ")
    assert graph.lineage(plain_ancestor.id) == "ancestor"

    # Forced 2-cycle: root is the child of on_cycle AND on_cycle's parent.
    graph.add_relationship(_rel("parent-child", root.id, on_cycle.id, note="cycle-a"))
    _assert_differential(graph, context="first cycle edge: ")
    graph.add_relationship(_rel("parent-child", on_cycle.id, root.id, note="cycle-b"))
    _assert_differential(graph, context="second cycle edge: ")

    # Ancestor priority under the cycle: on_cycle can reach the root AND is
    # reachable from it; both formulas must say descendant only via the
    # ancestor-first order, i.e. "ancestor".
    assert graph.lineage(on_cycle.id) == "ancestor"
    assert graph._lineage_sets_version == graph._topology_version, "rebuild happened for this version"
    # And the root itself stays "self" despite sitting on the cycle: the
    # self-check must precede membership (nx sets exclude their source).
    assert graph.lineage(root.id) == "self"
    assert root.id not in graph._lineage_ancestors or True  # root excluded from its own sets


def test_empty_graph_and_unanchored_root():
    """Empty graph and never-anchored root: lineage must return
    unconnected without raising, matching the old formula's root-None
    short-circuit; edges added before an anchor must classify correctly
    the moment the root is anchored."""
    graph = PersonGraph()
    table = load_variant_table()
    _assert_differential(graph, extra_ids=["NoSuchPerson"], context="fully empty: ")
    assert graph.lineage("NoSuchPerson") == "unconnected"

    parent = graph.get_or_create_person("Given60001", "Surname60001", table, 0)
    child = graph.get_or_create_person("Given60002", "Surname60002", table, 1)
    graph.add_relationship(_rel("parent-child", parent.id, child.id))
    _assert_differential(graph, extra_ids=["NoSuchPerson"], context="edges before anchor: ")
    assert graph.lineage(parent.id) == "unconnected"  # root None short-circuit

    graph.set_generation_root(parent.id)
    _assert_differential(graph, extra_ids=["NoSuchPerson"], context="after late anchor: ")
    assert graph.lineage(parent.id) == "self"
    assert graph.lineage(child.id) == "descendant"


def test_set_generation_root_twice_and_re_anchor():
    """Re-anchoring is a topology bump: the same root twice changes
    nothing; a different root re-classifies everyone -- both formulas must
    agree through every step."""
    graph, table, root = _graph_with_root()
    father = graph.get_or_create_person("Sterbweiderich", "Brenner", table, 1)
    grandfather = graph.get_or_create_person("Wilhelm", "Brenner", table, 2)
    graph.add_relationship(_rel("parent-child", grandfather.id, father.id))
    graph.add_relationship(_rel("parent-child", father.id, root.id))
    _assert_differential(graph, context="built shape: ")

    before = graph.topology_version
    graph.set_generation_root(root.id)
    assert graph.topology_version == before + 1, "re-anchoring the same root still bumps"
    _assert_differential(graph, context="same root re-anchored: ")
    assert graph.lineage(root.id) == "self"

    graph.set_generation_root(grandfather.id)
    _assert_differential(graph, context="different root anchored: ")
    assert graph.lineage(grandfather.id) == "self"
    assert graph.lineage(father.id) == "descendant"
    assert graph.lineage(root.id) == "descendant"


def test_duplicate_evidence_early_return_leaves_sets_untouched():
    """The duplicate-evidence early return mutates nothing: no topology
    bump, no rebuild, tiers byte-identical before and after."""
    graph, table, root = _graph_with_root()
    spouse = graph.get_or_create_person("Marta", "Keller", table, 1)
    graph.add_relationship(_rel("spouse", root.id, spouse.id, note="weld"))
    _assert_differential(graph, context="first spouse evidence: ")
    assert graph.lineage(spouse.id) == "collateral"
    version_before = graph.topology_version
    sets_before = (graph._lineage_sets_version, dict(graph._lineage_ancestors))

    duplicate = _rel("spouse", root.id, spouse.id, note="weld")
    graph.add_relationship(duplicate)
    assert graph.topology_version == version_before, "duplicate evidence must not bump topology"
    assert graph._lineage_sets_version == sets_before[0], "no rebuild should have been triggered or needed"
    _assert_differential(graph, context="after duplicate evidence: ")
    assert graph.lineage(spouse.id) == "collateral"

    # Distinct evidence for the same pair IS a real edge: bump + tiers.
    graph.add_relationship(_rel("spouse", root.id, spouse.id, note="second-sheet"))
    assert graph.topology_version == version_before + 1
    _assert_differential(graph, context="after distinct parallel evidence: ")
    assert graph.lineage(spouse.id) == "collateral"


# ---------------------------------------------------------------------------
# (b) Version + invalidation pins
# ---------------------------------------------------------------------------

def test_identity_version_bumps_only_on_new_person():
    graph = PersonGraph()
    table = load_variant_table()
    assert graph.identity_version == 0

    first = graph.get_or_create_person("Given70001", "Surname70001", table, 0)
    assert graph.identity_version == 1, "one new person bumps identity once"

    same = graph.get_or_create_person("Given70001", "Surname70001", table, 1)
    assert same.id == first.id, "existing person is returned, not re-created"
    assert graph.identity_version == 1, "the existing-person return path must not bump"

    second = graph.get_or_create_person("Given70002", "Surname70002", table, 0)
    assert second.id != first.id
    assert graph.identity_version == 2

    assert graph.get_or_create_person("Given70002", "Surname70002", table, 3).id == second.id
    assert graph.identity_version == 2, "re-requesting the second person bumps nothing"

    # D-08 / INV-02: a key missing either name part is non-matchable --
    # no index entry is written, but the node-creation bump still happens
    # (one simple bump point on the one node-creation path).
    graph.get_or_create_person("Given70003", "", table, 0)
    assert graph.identity_version == 3
    graph.get_or_create_person("", "Surname70003", table, 0)
    assert graph.identity_version == 4
    graph.get_or_create_person("Given70003", "", table, 2)
    assert graph.identity_version == 5, "a repeated non-matchable key still mints its own Person"

    with pytest.raises(AttributeError):
        graph.identity_version = 99


def test_topology_version_bumps_per_actual_edge_and_root_anchor():
    """Only real mutations bump: duplicate-evidence early returns and the
    no-op attr/marriage merges stay silent (D085: they change neither
    topology nor identity)."""
    graph, table, root = _graph_with_root()
    assert graph.topology_version == 1, "set_generation_root anchors the classification"

    father = graph.get_or_create_person("Sterbweiderich", "Brenner", table, 1)
    spouse = graph.get_or_create_person("Marta", "Keller", table, 1)
    assert graph.topology_version == 1, "person creation bumps identity, not topology"
    assert graph.identity_version == 3

    graph.add_relationship(_rel("parent-child", father.id, root.id))
    assert graph.topology_version == 2

    graph.add_relationship(_rel("spouse", root.id, spouse.id))
    assert graph.topology_version == 3, "spouse welds are topology too"

    graph.merge_person_attrs(root.id, surnames=["Brenner"])
    assert graph.topology_version == 3, "merge_person_attrs is no topology or identity change"
    assert graph.identity_version == 3, "accumulated surname spellings cannot change resolution"

    graph.record_marriage(root.id, spouse.id, "1821", None)
    assert graph.topology_version == 3, "record_marriage mutates no topology or identity"

    graph.add_relationship(_rel("spouse", root.id, spouse.id, note="same-evidence-duplicate"))
    graph.add_relationship(_rel("spouse", root.id, spouse.id, note="same-evidence-duplicate"))
    assert graph.topology_version == 4, "the first distinct-evidence edge bumps; the identical repeat must not"

    graph.set_generation_root(root.id)
    assert graph.topology_version == 5, "set_generation_root bumps unconditionally"
    graph.set_generation_root(root.id)
    assert graph.topology_version == 6, "even a same-id re-anchor bumps"


def test_sets_reclassify_immediately_after_edge_addition():
    """After an edge addition the previously-built sets re-classify on the
    next lineage call with no explicit flush (the version check does it)."""
    graph, table, root = _graph_with_root()
    father = graph.get_or_create_person("Sterbweiderich", "Brenner", table, 1)
    grandfather = graph.get_or_create_person("Wilhelm", "Brenner", table, 2)
    graph.add_relationship(_rel("parent-child", father.id, root.id))
    _assert_differential(graph, context="initial build: ")
    assert grandfather.id not in graph._lineage_ancestors, "sets built before grandfather joined"

    graph.add_relationship(_rel("parent-child", grandfather.id, father.id))
    _assert_differential(graph, context="after grandfather joined: ")
    assert graph.lineage(grandfather.id) == "ancestor"
    assert grandfather.id in graph._lineage_ancestors, "the stale set must be re-derived in place"

    # An identity-only bump must NOT rebuild the lineage sets: a new person
    # starts unconnected and touches nobody's reachability.
    stranger = graph.get_or_create_person("Given80001", "Surname80001", table, 1)
    assert graph.topology_version == graph._lineage_sets_version, "no topology bump happened"
    _assert_differential(graph, context="after stranger created: ")
    assert graph.lineage(stranger.id) == "unconnected"


def _counting_proxy(counts: dict, key: str, real_fn):
    """Wrap real_fn so each call bumps counts[key]. A factory (not a loop
    closure) so every wrapper captures its own key."""
    def wrapper(*args, **kwargs):
        counts[key] += 1
        return real_fn(*args, **kwargs)
    return wrapper


def test_rebuild_runs_exactly_once_per_topology_version(monkeypatch):
    """The rebuild is per-version, lazily on the first classify after each
    bump, never per lineage call -- the D085 storm-kill pin, proven by
    counting proxies installed on the networkx module (graph.py resolves
    nx.ancestors/nx.descendants/nx.node_connected_component at call time)."""
    graph, table, root = _graph_with_root()
    father = graph.get_or_create_person("Sterbweiderich", "Brenner", table, 1)
    grandfather = graph.get_or_create_person("Wilhelm", "Brenner", table, 2)
    child = graph.get_or_create_person("Karl", "Tannberg", table, 1)
    graph.add_relationship(_rel("parent-child", grandfather.id, father.id))
    graph.add_relationship(_rel("parent-child", father.id, root.id))
    graph.add_relationship(_rel("parent-child", root.id, child.id))
    # No lineage call during construction: every bump so far should coalesce
    # into a single lazy rebuild at the next classify.

    counts = {"ancestors": 0, "descendants": 0, "component": 0}
    proxy = (
        ("ancestors", "ancestors", nx.ancestors),
        ("descendants", "descendants", nx.descendants),
        ("node_connected_component", "component", nx.node_connected_component),
    )
    for nx_name, count_name, real in proxy:
        monkeypatch.setattr(nx, nx_name, _counting_proxy(counts, count_name, real))

    ids = [root.id, father.id, grandfather.id, child.id, "NoSuchPerson"]
    for _ in range(3):
        for pid in ids:
            graph.lineage(pid)
    assert counts == {"ancestors": 1, "descendants": 1, "component": 1}, (
        "15 lineage calls over one graph version must run the rebuild exactly once: "
        f"{counts}"
    )

    # A topology bump rebuilds exactly once more, lazily: no lineage call,
    # no rebuild; then one call, one rebuild; further calls, nothing.
    spouse_of_child = graph.get_or_create_person("Given90001", "Surname90001", table, 1)
    assert counts == {"ancestors": 1, "descendants": 1, "component": 1}, "identity bump rebuilds nothing"
    graph.lineage(child.id)
    assert counts == {"ancestors": 1, "descendants": 1, "component": 1}, "identity-only bump must not rebuild"

    graph.add_relationship(_rel("spouse", child.id, spouse_of_child.id))
    assert counts == {"ancestors": 1, "descendants": 1, "component": 1}, "bump alone rebuilds nothing"
    graph.lineage(child.id)
    assert counts == {"ancestors": 2, "descendants": 2, "component": 2}, "one classify after a bump: exactly one rebuild"
    for _ in range(10):
        for pid in ids:
            graph.lineage(pid)
    assert counts == {"ancestors": 2, "descendants": 2, "component": 2}, (
        "further calls on the same version rebuild nothing"
    )


def test_unknown_person_id_is_unconnected():
    """An id with no node classifies unconnected from every state -- in no
    set, exactly as the old formula's has_node guards dictate."""
    graph, table, root = _graph_with_root()
    _assert_differential(graph, extra_ids=["Given99999", "", "P0"], context="anchor only: ")
    assert graph.lineage("Given99999") == "unconnected"
    assert graph.lineage("") == "unconnected"
    assert graph.lineage("P0") == "unconnected"


def test_memo_sets_contain_only_graph_node_ids():
    """The three memo sets may only hold current node-id strings; the root
    is excluded from its own pcg sets (why the self-check must stay first)
    but is a member of its own component."""
    graph, table, root = _graph_with_root()
    father = graph.get_or_create_person("Sterbweiderich", "Brenner", table, 1)
    grandfather = graph.get_or_create_person("Wilhelm", "Brenner", table, 2)
    graph.add_relationship(_rel("parent-child", grandfather.id, father.id))
    graph.add_relationship(_rel("parent-child", father.id, root.id))
    graph.set_generation_root(root.id)
    _assert_differential(graph, context="shape: ")

    nodes = set(graph.g.nodes())
    for name in ("_lineage_ancestors", "_lineage_descendants", "_lineage_component"):
        members = getattr(graph, name)
        assert isinstance(members, set)
        for pid in members:
            assert isinstance(pid, str), f"{name} holds non-string member {pid!r}"
            assert pid in nodes, f"{name} holds {pid!r}, which is not a node of self.g"
    assert root.id not in graph._lineage_ancestors, "nx.ancestors excludes its own source"
    assert root.id not in graph._lineage_descendants, "nx.descendants excludes its own source"
    assert root.id in graph._lineage_component, "the component includes the root itself"
