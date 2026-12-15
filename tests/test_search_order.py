"""Tests for SearchQueue in odessa_tool/search_order.py.

Uses hand-built PersonGraph instances following the style of
tests/test_graph_lineage.py.
"""

from __future__ import annotations

import pytest

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.search_order import STRATEGIES, TIER_ORDER, SearchQueue

# ---------------------------------------------------------------------------
# Helpers (mirrors test_graph_lineage.py conventions)
# ---------------------------------------------------------------------------

def _rel(rel_type: str, person_a: str, person_b: str) -> Relationship:
    return Relationship(
        type=rel_type,
        person_a=person_a,
        person_b=person_b,
        confidence=0.9,
        evidence=Evidence(
            document_url="https://example.invalid/sheet.txt",
            search_name="test",
            category="",
            snippet_text="",
            pattern_name="test",
        ),
    )


def _build_graph():
    """A small graph: root <- father <- grandfather, and a collateral uncle."""
    graph = PersonGraph()
    table = load_variant_table()
    root = graph.get_or_create_person("Lydia", "Steinmark", table, 0)
    graph.set_generation_root(root.id)
    father = graph.get_or_create_person("Jakob", "Steinmark", table, 1)
    grandfather = graph.get_or_create_person("Michael", "Steinmark", table, 2)
    uncle = graph.get_or_create_person("Wolthorst", "Steinmark", table, 2)
    graph.add_relationship(_rel("parent-child", grandfather.id, father.id))
    graph.add_relationship(_rel("parent-child", father.id, root.id))
    graph.add_relationship(_rel("parent-child", grandfather.id, uncle.id))
    return graph, table, root, father, grandfather, uncle


def _make_resolver(graph, table):
    """A resolver that looks up person_id by (given, surname) in the graph."""
    from odessa_tool.normalization import person_identity_key

    def resolve(given: str, surname: str) -> str | None:
        key = person_identity_key(given, surname, table)
        return graph._identity_index.get((key.given, key.surname, None))

    return resolve


# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

def test_tier_order_values():
    assert TIER_ORDER == ("self", "ancestor", "descendant", "collateral", "unconnected")


def test_strategies_values():
    assert set(STRATEGIES) == {"direct-first", "bfs", "ancestors-first"}


# ---------------------------------------------------------------------------
# Tier precedence: ancestor queued after collateral is popped first
# ---------------------------------------------------------------------------

def test_ancestor_queued_after_collateral_is_popped_first():
    graph, table, _root, _father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolve)

    collateral_entry = ("Wolthorst", "Steinmark", 2)   # uncle → collateral
    ancestor_entry = ("Jakob", "Steinmark", 1)      # father → ancestor

    q.append(collateral_entry)
    q.append(ancestor_entry)

    first = q.popleft()
    assert first == ancestor_entry, f"expected ancestor first, got {first}"


# ---------------------------------------------------------------------------
# Arrival order preserved within one tier
# ---------------------------------------------------------------------------

def test_arrival_order_within_tier_is_fifo():
    graph, table, _root, _father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolve)

    # Two ancestors appended in order: grandfather then father
    q.append(("Michael", "Steinmark", 2))   # grandfather
    q.append(("Jakob", "Steinmark", 1))     # father

    first = q.popleft()
    second = q.popleft()
    assert first == ("Michael", "Steinmark", 2), "grandfather should come first (arrival order)"
    assert second == ("Jakob", "Steinmark", 1)


# ---------------------------------------------------------------------------
# bfs mode: exact arrival FIFO regardless of tiers
# ---------------------------------------------------------------------------

def test_bfs_mode_is_plain_fifo():
    graph, table, _root, _father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(graph, strategy="bfs", resolve=resolve)

    collateral_entry = ("Wolthorst", "Steinmark", 2)
    ancestor_entry = ("Jakob", "Steinmark", 1)

    q.append(collateral_entry)
    q.append(ancestor_entry)

    # bfs always returns in arrival order
    assert q.popleft() == collateral_entry
    assert q.popleft() == ancestor_entry


# ---------------------------------------------------------------------------
# Re-promotion at the structure level
# ---------------------------------------------------------------------------

def test_repromotion_unconnected_becomes_ancestor_before_collateral():
    """Append a person classifying 'unconnected', add the parent-child edge
    so they become an ancestor, then assert popleft returns them ahead of an
    already-queued collateral."""
    graph = PersonGraph()
    table = load_variant_table()
    root = graph.get_or_create_person("Lydia", "Steinmark", table, 0)
    graph.set_generation_root(root.id)
    collateral = graph.get_or_create_person("Wolthorst", "Steinmark", table, 2)
    new_ancestor = graph.get_or_create_person("Heinz", "Vorfahre", table, 1)

    # Build a collateral link so Wolthorst resolves to 'collateral'
    shared = graph.get_or_create_person("Gregor", "Steinmark", table, 2)
    graph.add_relationship(_rel("parent-child", shared.id, root.id))
    graph.add_relationship(_rel("parent-child", shared.id, collateral.id))

    resolve = _make_resolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolve)

    collateral_entry = ("Wolthorst", "Steinmark", 2)    # collateral at enqueue
    ancestor_entry = ("Heinz", "Vorfahre", 1)       # unconnected at enqueue

    q.append(collateral_entry)
    q.append(ancestor_entry)

    # Before the edge: Heinz is unconnected (served after collateral)
    assert q.peek_tier(ancestor_entry) == "unconnected"

    # Now add the parent-child edge that makes Heinz an ancestor
    graph.add_relationship(_rel("parent-child", new_ancestor.id, root.id))

    # After the edge: Heinz reclassifies as ancestor and is served first
    assert q.peek_tier(ancestor_entry) == "ancestor"
    first = q.popleft()
    assert first == ancestor_entry, f"re-promoted ancestor should come first, got {first}"


# ---------------------------------------------------------------------------
# __iter__ yields 3-tuples in service order
# ---------------------------------------------------------------------------

def test_iter_yields_3tuples_in_service_order():
    graph, table, _root, _father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolve)

    collateral_entry = ("Wolthorst", "Steinmark", 2)
    ancestor_entry = ("Jakob", "Steinmark", 1)
    q.append(collateral_entry)
    q.append(ancestor_entry)

    items = list(q)
    assert len(items) == 2
    # All items must be plain 3-tuples
    for item in items:
        assert len(item) == 3, f"expected 3-tuple, got {item!r}"
    # Ancestor should appear before collateral in service order
    assert items[0] == ancestor_entry
    assert items[1] == collateral_entry


def test_iter_bfs_yields_arrival_order():
    graph, _table, _root, _father, _grandfather, _uncle = _build_graph()
    q = SearchQueue(graph, strategy="bfs")

    entries = [("Wolthorst", "Steinmark", 2), ("Jakob", "Steinmark", 1)]
    for e in entries:
        q.append(e)

    assert list(q) == entries


# ---------------------------------------------------------------------------
# __len__ and __bool__
# ---------------------------------------------------------------------------

def test_len_and_bool():
    graph, _table, *_ = _build_graph()
    q = SearchQueue(graph, strategy="bfs")

    assert len(q) == 0
    assert not bool(q)

    q.append(("A", "B", 0))
    assert len(q) == 1
    assert bool(q)

    q.popleft()
    assert len(q) == 0
    assert not bool(q)


def test_len_tracks_appends_and_pops():
    graph, table, _root, _father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolve)

    for i in range(3):
        q.append(("Jakob", "Steinmark", i))
    assert len(q) == 3

    q.popleft()
    assert len(q) == 2


# ---------------------------------------------------------------------------
# popleft on empty raises IndexError
# ---------------------------------------------------------------------------

def test_popleft_empty_raises_index_error():
    graph, *_ = _build_graph()
    q = SearchQueue(graph)
    with pytest.raises(IndexError):
        q.popleft()


def test_popleft_empty_after_drain_raises():
    graph, _table, *_ = _build_graph()
    q = SearchQueue(graph, strategy="bfs")
    q.append(("A", "B", 0))
    q.popleft()
    with pytest.raises(IndexError):
        q.popleft()


# ---------------------------------------------------------------------------
# Unresolvable name classifies 'unconnected' and is served last
# ---------------------------------------------------------------------------

def test_unresolvable_name_served_last_not_dropped():
    """A name not in the graph classifies 'unconnected' and is returned
    last, never dropped (INV-03 shape)."""
    graph, table, _root, _father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolve)

    unknown_entry = ("Unknown", "Stranger", 1)
    ancestor_entry = ("Jakob", "Steinmark", 1)

    q.append(unknown_entry)
    q.append(ancestor_entry)

    first = q.popleft()
    second = q.popleft()

    assert first == ancestor_entry, "known ancestor should come before unknown"
    assert second == unknown_entry, "unknown (unconnected) should still be served, not dropped"


def test_no_resolver_classifies_unconnected():
    """When resolve=None, every entry classifies as 'unconnected'."""
    graph, *_ = _build_graph()
    q = SearchQueue(graph, strategy="direct-first", resolve=None)

    e1 = ("A", "B", 1)
    e2 = ("C", "D", 2)
    q.append(e1)
    q.append(e2)

    # Both unconnected — arrival order preserved within the tier
    assert q.popleft() == e1
    assert q.popleft() == e2


# ---------------------------------------------------------------------------
# tier_counts
# ---------------------------------------------------------------------------

def test_tier_counts_bfs():
    graph, *_ = _build_graph()
    q = SearchQueue(graph, strategy="bfs")
    q.append(("A", "B", 0))
    q.append(("C", "D", 1))
    counts = q.tier_counts()
    assert counts == {"bfs": 2}


def test_tier_counts_direct_first():
    graph, table, _root, _father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolve)

    q.append(("Wolthorst", "Steinmark", 2))    # collateral
    q.append(("Jakob", "Steinmark", 1))    # ancestor
    q.append(("Unknown", "X", 0))          # unconnected

    counts = q.tier_counts()
    assert counts["ancestor"] == 1
    assert counts["collateral"] == 1
    assert counts["unconnected"] == 1
    assert counts["self"] == 0
    assert counts["descendant"] == 0


# ---------------------------------------------------------------------------
# peek_tier
# ---------------------------------------------------------------------------

def test_peek_tier_returns_current_classification():
    graph, table, _root, _father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(graph, strategy="direct-first", resolve=resolve)

    ancestor_entry = ("Jakob", "Steinmark", 1)
    assert q.peek_tier(ancestor_entry) == "ancestor"

    collateral_entry = ("Wolthorst", "Steinmark", 2)
    assert q.peek_tier(collateral_entry) == "collateral"


# ---------------------------------------------------------------------------
# ancestors-first: phase-1 ancestor climb (M027/S01)
# ---------------------------------------------------------------------------

def _build_four_generation_graph():
    """root <- father <- grandfather <- great-grandfather, plus a
    descendant (child) and a collateral (uncle).  Generations: root 0,
    father 1, grandfather 2, great-grandfather 3."""
    graph = PersonGraph()
    table = load_variant_table()
    root = graph.get_or_create_person("Lydia", "Steinmark", table, 0)
    graph.set_generation_root(root.id)
    father = graph.get_or_create_person("Jakob", "Steinmark", table, 1)
    grandfather = graph.get_or_create_person("Michael", "Steinmark", table, 2)
    great_grandfather = graph.get_or_create_person("Heinz", "Steinmark", table, 3)
    uncle = graph.get_or_create_person("Wolthorst", "Steinmark", table, 2)
    child = graph.get_or_create_person("Otto", "Tannberg", table, 1)

    graph.add_relationship(_rel("parent-child", great_grandfather.id, grandfather.id))
    graph.add_relationship(_rel("parent-child", grandfather.id, father.id))
    graph.add_relationship(_rel("parent-child", father.id, root.id))
    graph.add_relationship(_rel("parent-child", grandfather.id, uncle.id))
    graph.add_relationship(_rel("parent-child", root.id, child.id))
    return graph, table, root, father, grandfather, great_grandfather, uncle, child


def test_ancestors_first_serves_ancestors_oldest_first():
    """Under ancestors-first the ancestor tier is served oldest-first, by
    generation descending, independent of arrival order."""
    graph, table, _root, _father, _grandfather, _great_grandfather, _uncle, _child = \
        _build_four_generation_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(graph, strategy="ancestors-first", resolve=resolve)

    # Enqueue the three ancestors in REVERSE age order (father first) to
    # prove the ordering is by generation, not arrival.
    q.append(("Jakob", "Steinmark", 1))      # father (generation 1)
    q.append(("Michael", "Steinmark", 2))    # grandfather (generation 2)
    q.append(("Heinz", "Steinmark", 3))      # great-grandfather (generation 3)

    assert q.popleft() == ("Heinz", "Steinmark", 3)      # oldest first
    assert q.popleft() == ("Michael", "Steinmark", 2)
    assert q.popleft() == ("Jakob", "Steinmark", 1)      # youngest last


def test_ancestors_first_arrival_tie_break_within_generation():
    """Two ancestors at the same generation keep arrival order (stable sort)."""
    graph, table, _root, _father, grandfather, _great_grandfather, _uncle, _child = \
        _build_four_generation_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(graph, strategy="ancestors-first", resolve=resolve)

    # A second great-grandparent (generation 3) via a distinct parent line.
    great_grandmother = graph.get_or_create_person("Wilhelmine", "Steinmark", table, 3)
    graph.add_relationship(_rel("parent-child", great_grandmother.id, grandfather.id))

    q.append(("Wilhelmine", "Steinmark", 3))
    q.append(("Heinz", "Steinmark", 3))

    assert q.popleft() == ("Wilhelmine", "Steinmark", 3)
    assert q.popleft() == ("Heinz", "Steinmark", 3)


def test_ancestors_first_leaves_other_tiers_ordered_as_direct_first():
    """Under ancestors-first, only the ancestor tier is re-ordered; the
    descendant/collateral/unconnected tiers keep the same relative
    precedence as direct-first (ancestor < descendant < collateral <
    unconnected)."""
    graph, table, _root, _father, _grandfather, _great_grandfather, _uncle, _child = \
        _build_four_generation_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(graph, strategy="ancestors-first", resolve=resolve)

    unknown_entry = ("Unknown", "Stranger", 1)       # unconnected
    descendant_entry = ("Otto", "Tannberg", 1)        # descendant
    collateral_entry = ("Wolthorst", "Steinmark", 2)     # collateral
    ancestor_entry = ("Jakob", "Steinmark", 1)       # ancestor

    q.append(unknown_entry)
    q.append(descendant_entry)
    q.append(collateral_entry)
    q.append(ancestor_entry)

    assert q.popleft() == ancestor_entry
    assert q.popleft() == descendant_entry
    assert q.popleft() == collateral_entry
    assert q.popleft() == unknown_entry


def test_ancestors_first_iter_matches_popleft_order():
    """__iter__ under ancestors-first yields the same oldest-first order
    popleft returns, without mutating the queue."""
    graph, table, _root, _father, _grandfather, _great_grandfather, _uncle, _child = \
        _build_four_generation_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(graph, strategy="ancestors-first", resolve=resolve)

    q.append(("Jakob", "Steinmark", 1))
    q.append(("Michael", "Steinmark", 2))
    q.append(("Heinz", "Steinmark", 3))

    assert list(q) == [
        ("Heinz", "Steinmark", 3),
        ("Michael", "Steinmark", 2),
        ("Jakob", "Steinmark", 1),
    ]
    # Iteration must not have drained the queue
    assert len(q) == 3


# ---------------------------------------------------------------------------
# No circular import: search_order must not import crawl
# ---------------------------------------------------------------------------

def test_no_crawl_import():
    import importlib
    import sys

    # Reload to ensure we see the actual imports
    mod_name = "odessa_tool.search_order"
    if mod_name in sys.modules:
        mod = sys.modules[mod_name]
    else:
        mod = importlib.import_module(mod_name)
    source_file = mod.__file__
    with open(source_file) as f:
        source = f.read()
    assert "import crawl" not in source, "search_order.py must not import crawl (circular)"


# ---------------------------------------------------------------------------
# Blood-scope eligibility gate (M093/S02, SPEC 13.1)
#
# The predicate is injected exactly like resolve; these unit tests use plain
# closures over the live blood scope ring, so a graph mutation re-scopes the
# queue the same way crawl.py's gate does.  All names are synthetic.
# ---------------------------------------------------------------------------

def _scope_eligible(graph, root):
    """A gate closure backed by the live kinship ring (a plain lambda)."""
    from odessa_tool.kinship import blood_scope_ids

    return lambda given, surname, person_id: (
        person_id is not None
        and person_id in blood_scope_ids(graph, root.id)
    )


def _add_blood_child(graph, father, given, surname, table, depth=1):
    """Create a person and link father -> person, making it blood to the root."""
    person = graph.get_or_create_person(given, surname, table, depth)
    graph.add_relationship(_rel("parent-child", father.id, person.id))
    return person


def test_gate_admits_only_in_scope_entries():
    graph, table, root, _father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(
        graph, strategy="direct-first", resolve=resolve,
        eligible=_scope_eligible(graph, root),
    )

    out_of_scope = ("Ida", "Winteraue", 1)  # not recorded in the graph
    in_scope = ("Jakob", "Steinmark", 1)    # root's father, blood
    q.append(out_of_scope)
    q.append(in_scope)

    assert q.popleft() == in_scope, "the in-scope entry must be served"
    assert not q, "only the refused entry remains, so the gate is closed"
    assert len(q) == 1, "refused entry is retained, not deleted"
    with pytest.raises(IndexError):
        q.popleft()
    assert q.excluded_names == {("Ida", "Winteraue")}


def test_gate_retains_an_ineligible_entry_for_a_later_version():
    graph, table, root, father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(
        graph, strategy="direct-first", resolve=resolve,
        eligible=_scope_eligible(graph, root),
    )
    entry = ("Ida", "Winteraue", 1)
    q.append(entry)

    assert len(q) == 1
    assert not q
    with pytest.raises(IndexError):
        q.popleft()
    assert len(q) == 1, "refusal must not delete the entry"

    # A later discovery creates the person and records a blood edge: the
    # graph counters move, the queue's resolve memo clears, and the retained
    # entry is re-scoped into the ring.
    _add_blood_child(graph, father, "Ida", "Winteraue", table)

    assert q
    assert q.popleft() == entry
    assert len(q) == 0
    assert q.excluded_names == {("Ida", "Winteraue")}, (
        "sticky: the earlier refusal is remembered even after a later "
        "admission re-scopes the name (SPEC section 2.2)"
    )


@pytest.mark.parametrize("strategy", ["ancestors-first", "direct-first", "bfs"])
def test_gate_applies_under_all_three_strategies(strategy):
    graph, table, root, _father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(
        graph, strategy=strategy, resolve=resolve,
        eligible=_scope_eligible(graph, root),
    )

    out_of_scope = ("Ida", "Winteraue", 1)
    in_scope = ("Jakob", "Steinmark", 1)
    q.append(out_of_scope)
    q.append(in_scope)

    assert q.popleft() == in_scope
    assert not q, f"gate must refuse the out-of-scope person under {strategy}"
    with pytest.raises(IndexError):
        q.popleft()
    assert len(q) == 1, f"refused entry must be retained under {strategy}"
    assert q.excluded_names == {("Ida", "Winteraue")}


def test_gate_off_leaves_the_pop_sequence_byte_identical():
    graph, table, _root, _father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    entries = [
        ("Wolthorst", "Steinmark", 2),  # collateral tier
        ("Jakob", "Steinmark", 1),      # ancestor
        ("Michael", "Steinmark", 2),    # ancestor, older
    ]

    def _pop_sequence(queue):
        for entry in entries:
            queue.append(entry)
        popped = []
        while queue:
            popped.append(queue.popleft())
        return popped

    explicit_off = _pop_sequence(SearchQueue(
        graph, strategy="ancestors-first", resolve=resolve, eligible=None,
    ))
    default_off = _pop_sequence(SearchQueue(
        graph, strategy="ancestors-first", resolve=resolve,
    ))

    golden = [
        ("Michael", "Steinmark", 2),    # oldest ancestor first
        ("Jakob", "Steinmark", 1),
        ("Wolthorst", "Steinmark", 2),  # then collateral
    ]
    assert explicit_off == golden
    assert default_off == explicit_off, "eligible=None must be the pre-gate path"


def test_tier_order_stays_the_five_labels():
    assert TIER_ORDER == (
        "self", "ancestor", "descendant", "collateral", "unconnected",
    )
    assert len(TIER_ORDER) == 5, "eligibility is orthogonal to tier"


def test_excluded_names_accumulates_distinct_names():
    graph, table, root, _father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(
        graph, strategy="direct-first", resolve=resolve,
        eligible=_scope_eligible(graph, root),
    )
    q.append(("Ida", "Winteraue", 1))
    q.append(("Ida", "Winteraue", 2))  # same refused name, second entry
    q.append(("Jakob", "Steinmark", 1))

    assert q.popleft() == ("Jakob", "Steinmark", 1)
    # One popleft scans the whole service order, so the refused name is
    # recorded on the same pass that serves Jakob (deterministic in
    # arrival order); the admitted first occurrence stops the recording.
    assert q.excluded_names == {("Ida", "Winteraue")}, "refusals recorded on the serving pass"

    with pytest.raises(IndexError):
        q.popleft()
    assert q.excluded_names == {("Ida", "Winteraue")}, "recorded once, not twice"
    assert len(q) == 2, "both refused entries survive"


def test_gate_records_refusals_beyond_the_last_eligible_entry():
    """A refused name enqueued AFTER the last eligible entry is recorded on
    the first popleft that scans the order -- the artefact never depends
    on how far the serving walk happened to reach (review finding 5's
    scan-order sensitivity)."""
    graph, table, root, _father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(
        graph, strategy="bfs", resolve=resolve,
        eligible=_scope_eligible(graph, root),
    )
    late_refused = ("Ida", "Winteraue", 1)
    q.append(("Jakob", "Steinmark", 1))
    q.append(late_refused)  # after the last eligible entry

    # bfs serves the arrival head without ever scanning past it under the
    # old walk; the whole-order scan records the late refusal now.
    assert q.popleft() == ("Jakob", "Steinmark", 1)
    assert q.excluded_names == {("Ida", "Winteraue")}, (
        "the late refused name is recorded even though the walk served "
        "the head first"
    )


def test_popleft_raises_index_error_when_only_ineligible_remains():
    graph, table, root, father, _grandfather, _uncle = _build_graph()
    resolve = _make_resolver(graph, table)
    q = SearchQueue(
        graph, strategy="direct-first", resolve=resolve,
        eligible=_scope_eligible(graph, root),
    )
    entry = ("Ida", "Winteraue", 1)
    q.append(entry)

    assert not q
    with pytest.raises(IndexError):
        q.popleft()
    assert len(q) == 1

    _add_blood_child(graph, father, "Ida", "Winteraue", table)

    assert q
    assert q.popleft() == entry
    assert not q
    with pytest.raises(IndexError):
        q.popleft()
