"""Shape test for PersonGraph.lineage(): ancestor / descendant / collateral
classification from parent-child reachability.

T02 extends this file with the edge-case battery (identity splits, partial
graphs, re-promotion, label-independence).
"""

from __future__ import annotations

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table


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


def _graph_with_root() -> tuple[PersonGraph, object, object]:
    graph = PersonGraph()
    table = load_variant_table()
    root = graph.get_or_create_person("Lydia", "Steinmark", table, 0)
    graph.set_generation_root(root.id)
    return graph, table, root


def test_eight_person_shape():
    """The eight canonical roles: root, father, grandfather, uncle, sibling,
    child, cousin, spouse.  Generation conflates father and uncle (+1 each)
    and conflates sibling/cousin/spouse (all 0); lineage must distinguish
    all eight correctly."""
    graph, table, root = _graph_with_root()

    father = graph.get_or_create_person("Jakob", "Steinmark", table, 1)
    grandfather = graph.get_or_create_person("Michael", "Steinmark", table, 2)
    uncle = graph.get_or_create_person("Wolthorst", "Steinmark", table, 2)
    sibling = graph.get_or_create_person("Anna", "Steinmark", table, 1)
    child = graph.get_or_create_person("Otto", "Tannberg", table, 1)
    cousin = graph.get_or_create_person("Wilhelm", "Steinmark", table, 2)
    spouse = graph.get_or_create_person("Gottlieb", "Tannberg", table, 1)

    # root <- father <- grandfather
    graph.add_relationship(_rel("parent-child", grandfather.id, father.id))
    graph.add_relationship(_rel("parent-child", father.id, root.id))
    # uncle is sibling of father (shares grandfather), NOT a direct ancestor
    graph.add_relationship(_rel("parent-child", grandfather.id, uncle.id))
    # root -> sibling (lateral)
    graph.add_relationship(_rel("sibling", root.id, sibling.id))
    # root -> child (descendant)
    graph.add_relationship(_rel("parent-child", root.id, child.id))
    # uncle -> cousin (uncle's child = root's cousin)
    graph.add_relationship(_rel("parent-child", uncle.id, cousin.id))
    # root <-> spouse (lateral)
    graph.add_relationship(_rel("spouse", root.id, spouse.id))

    assert graph.lineage(root.id) == "self"
    assert graph.lineage(father.id) == "ancestor"
    assert graph.lineage(grandfather.id) == "ancestor"
    assert graph.lineage(uncle.id) == "collateral"
    assert graph.lineage(sibling.id) == "collateral"
    assert graph.lineage(child.id) == "descendant"
    assert graph.lineage(cousin.id) == "collateral"
    assert graph.lineage(spouse.id) == "collateral"


def test_same_named_people_split_by_identity_suffix_classify_independently():
    """INV-02: two Johann Y people with different identity suffixes must be
    distinct nodes, and their lineage must reflect their actual graph position."""
    graph, table, root = _graph_with_root()

    johann_1790 = graph.get_or_create_person("Johann", "Yberg", table, 2, identity_suffix="1790")
    johann_1820 = graph.get_or_create_person("Johann", "Yberg", table, 1, identity_suffix="1820")

    # 1790 ancestor: Johann_1790 -> root
    graph.add_relationship(_rel("parent-child", johann_1790.id, root.id))
    # 1820 descendant: root -> Johann_1820
    graph.add_relationship(_rel("parent-child", root.id, johann_1820.id))

    assert johann_1790.id != johann_1820.id
    assert graph.lineage(johann_1790.id) == "ancestor"
    assert graph.lineage(johann_1820.id) == "descendant"


def test_person_with_no_parent_child_edge_is_unconnected_not_collateral():
    """A created-but-never-linked person is unconnected, not collateral.
    S02 keys re-promotion off this distinction."""
    graph, table, root = _graph_with_root()
    stranger = graph.get_or_create_person("Karl", "Fremder", table, 1)

    result = graph.lineage(stranger.id)
    assert result == "unconnected"
    assert result != "collateral"


def test_late_parent_child_edge_promotes_unconnected_to_ancestor():
    """Re-promotion proof: adding a parent-child edge to a previously unconnected
    node immediately makes them an ancestor.  _parent_child_graph is maintained
    incrementally, so no caching can silently break this."""
    graph, table, root = _graph_with_root()

    great_grandfather = graph.get_or_create_person("Heinz", "Urvater", table, 3)
    grandfather = graph.get_or_create_person("Fritz", "Urvater", table, 2)
    father = graph.get_or_create_person("Hans", "Urvater", table, 1)

    assert graph.lineage(great_grandfather.id) == "unconnected"

    graph.add_relationship(_rel("parent-child", father.id, root.id))
    graph.add_relationship(_rel("parent-child", grandfather.id, father.id))
    assert graph.lineage(great_grandfather.id) == "unconnected"  # still isolated

    graph.add_relationship(_rel("parent-child", great_grandfather.id, grandfather.id))
    assert graph.lineage(great_grandfather.id) == "ancestor"


def test_spouse_and_sibling_edges_never_confer_ancestry():
    """Label-independence guard: spouse and sibling edges alone must never
    produce ancestor or descendant — only collateral."""
    graph, table, root = _graph_with_root()

    spouse = graph.get_or_create_person("Berta", "Tannberg", table, 1)
    sibling = graph.get_or_create_person("Clara", "Steinmark", table, 1)
    spouse_of_sibling = graph.get_or_create_person("Dietrich", "Huber", table, 1)

    graph.add_relationship(_rel("spouse", root.id, spouse.id))
    graph.add_relationship(_rel("sibling", root.id, sibling.id))
    graph.add_relationship(_rel("spouse", sibling.id, spouse_of_sibling.id))

    for person in (spouse, sibling, spouse_of_sibling):
        result = graph.lineage(person.id)
        assert result == "collateral", f"expected collateral, got {result!r} for {person.id}"
        assert result != "ancestor"
        assert result != "descendant"


def test_lineage_before_a_root_is_anchored_is_unconnected():
    """Partially-discovered-graph case: no set_generation_root() call means
    every person is unconnected.  Must not raise."""
    graph = PersonGraph()
    table = load_variant_table()
    person = graph.get_or_create_person("Werner", "Proband", table, 0)

    assert graph.lineage(person.id) == "unconnected"


def test_uncle_and_father_share_a_generation_but_not_a_tier():
    """Pin the reason this slice exists: generation conflates uncle and father
    (+1 each), but lineage must separate them."""
    graph, table, root = _graph_with_root()

    grandfather = graph.get_or_create_person("Gregor", "Altmann", table, 2)
    father = graph.get_or_create_person("Rudolf", "Altmann", table, 1)
    uncle = graph.get_or_create_person("SiegSterbweide", "Altmann", table, 1)

    graph.add_relationship(_rel("parent-child", grandfather.id, father.id))
    graph.add_relationship(_rel("parent-child", grandfather.id, uncle.id))
    graph.add_relationship(_rel("parent-child", father.id, root.id))

    assert graph.generation(father.id) == graph.generation(uncle.id)
    assert graph.lineage(father.id) == "ancestor"
    assert graph.lineage(uncle.id) == "collateral"


def test_cousin_and_spouse_share_the_root_generation_but_are_not_the_root():
    """Mirror case: root, spouse, and cousin can share generation 0, but only
    the root is 'self'; the others must be 'collateral'."""
    graph, table, root = _graph_with_root()

    grandfather = graph.get_or_create_person("Philipp", "Woltdammmann", table, 2)
    father = graph.get_or_create_person("Tobias", "Woltdammmann", table, 1)
    uncle = graph.get_or_create_person("Ulrich", "Woltdammmann", table, 1)
    cousin = graph.get_or_create_person("Veronika", "Woltdammmann", table, 2)
    spouse = graph.get_or_create_person("Wolfgang", "Tannberg", table, 1)

    graph.add_relationship(_rel("parent-child", grandfather.id, father.id))
    graph.add_relationship(_rel("parent-child", grandfather.id, uncle.id))
    graph.add_relationship(_rel("parent-child", father.id, root.id))
    graph.add_relationship(_rel("parent-child", uncle.id, cousin.id))
    graph.add_relationship(_rel("spouse", root.id, spouse.id))

    assert graph.generation(root.id) == 0
    assert graph.generation(cousin.id) == 0
    assert graph.generation(spouse.id) == 0

    assert graph.lineage(root.id) == "self"
    assert graph.lineage(cousin.id) == "collateral"
    assert graph.lineage(spouse.id) == "collateral"
