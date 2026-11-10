"""MRCA kinship calculator: ancestor depths, the term table, min-degree on
multiple paths, affinal/connected flags, and the read-only/memo contract.

Synthetic-pool names only (INV-05). All fixtures are in-memory graphs; nothing
here touches the network or the on-disk cache.
"""

from __future__ import annotations

import pytest

from odessa_tool.graph import PersonGraph
from odessa_tool.kinship import (
    Kinship,
    ancestor_depths,
    kinship_of,
    kinship_term,
)
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()


def _rel(rel_type: str, person_a, person_b) -> Relationship:
    return Relationship(
        type=rel_type,
        person_a=person_a.id,
        person_b=person_b.id,
        confidence=0.9,
        evidence=Evidence(
            document_url="https://example.invalid/sheet.txt",
            search_name="test",
            category="",
            snippet_text="synthetic fixture edge",
            pattern_name="test",
        ),
    )


def _p(graph: PersonGraph, given: str, surname: str):
    return graph.get_or_create_person(given, surname, VARIANTS, 0)


def _pc(graph: PersonGraph, parent, child) -> None:
    """Record a parent -> child edge (the only edge that confers kinship)."""
    graph.add_relationship(_rel("parent-child", parent, child))


def _pedigree() -> tuple[PersonGraph, dict[str, object]]:
    """One synthetic family covering every role in the term table.

    ``adam`` (great-grandparent)
    ├── ``michael`` (grandparent)
    │   ├── ``jakob`` (father) ── ``anna`` (mother)
    │   │   ├── ``root`` ── ``adele`` ── ``emil``   (child, grandchild)
    │   │   ├── ``otto`` (sibling) ── ``magdalena`` (niece/nephew)
    │   │   └── ``pauline`` (sibling edge only: missing-parent-link case)
    │   └── ``rosina`` (aunt/uncle) ── ``wilhelm`` (first cousin)
    │                                    └── ``berta`` (first cousin once removed)
    └── ``christian`` (grandparent's sibling)
        └── ``konrad`` (parent's cousin)
            └── ``erwin`` (second cousin) ── ``sabine`` (affinal)
                                             └── ``gustav`` (unrelated but connected)

    ``ida`` is isolated and therefore unconnected.
    """
    graph = PersonGraph()
    people = {
        "adam": _p(graph, "Adam", "Steinmark"),
        "michael": _p(graph, "Michael", "Steinmark"),
        "jakob": _p(graph, "Jakob", "Steinmark"),
        "anna": _p(graph, "Anna", "Farnwald"),
        "root": _p(graph, "Lydia", "Steinmark"),
        "otto": _p(graph, "Otto", "Steinmark"),
        "magdalena": _p(graph, "Magdalena", "Steinmark"),
        "pauline": _p(graph, "Pauline", "Steinmark"),
        "adele": _p(graph, "Adele", "Tannberg"),
        "emil": _p(graph, "Emil", "Tannberg"),
        "rosina": _p(graph, "Rosina", "Steinmark"),
        "wilhelm": _p(graph, "Wilhelm", "Steinmark"),
        "berta": _p(graph, "Berta", "Steinmark"),
        "christian": _p(graph, "Christian", "Steinmark"),
        "konrad": _p(graph, "Konrad", "Steinmark"),
        "erwin": _p(graph, "Erwin", "Steinmark"),
        "sabine": _p(graph, "Sabine", "Farnwald"),
        "gustav": _p(graph, "Gustav", "Moosbeck"),
        "ida": _p(graph, "Ida", "Winteraue"),
    }
    _pc(graph, people["adam"], people["michael"])
    _pc(graph, people["adam"], people["christian"])
    _pc(graph, people["michael"], people["jakob"])
    _pc(graph, people["michael"], people["rosina"])
    _pc(graph, people["jakob"], people["root"])
    _pc(graph, people["anna"], people["root"])
    _pc(graph, people["jakob"], people["otto"])
    _pc(graph, people["anna"], people["otto"])
    _pc(graph, people["root"], people["adele"])
    _pc(graph, people["adele"], people["emil"])
    _pc(graph, people["otto"], people["magdalena"])
    _pc(graph, people["rosina"], people["wilhelm"])
    _pc(graph, people["wilhelm"], people["berta"])
    _pc(graph, people["christian"], people["konrad"])
    _pc(graph, people["konrad"], people["erwin"])
    graph.add_relationship(_rel("spouse", people["erwin"], people["sabine"]))
    graph.add_relationship(_rel("spouse", people["sabine"], people["gustav"]))
    # Sibling edge with no shared recorded parent: connected, not blood.
    graph.add_relationship(_rel("sibling", people["root"], people["pauline"]))
    return graph, people


@pytest.mark.parametrize(
    ("up_root", "up_person", "expected"),
    [
        # Direct ancestors.
        (1, 0, "parent"),
        (2, 0, "grandparent"),
        (3, 0, "great-grandparent"),
        (4, 0, "great-great-grandparent"),
        # Direct descendants.
        (0, 1, "child"),
        (0, 2, "grandchild"),
        (0, 3, "great-grandchild"),
        (0, 4, "great-great-grandchild"),
        # Sibling and the sibling-side ladders, both orientations.
        (1, 1, "sibling"),
        (2, 1, "aunt/uncle"),
        (3, 1, "great-aunt/uncle"),
        (4, 1, "great-great-aunt/uncle"),
        (1, 2, "niece/nephew"),
        (1, 3, "great-niece/nephew"),
        # Cousins.
        (2, 2, "first cousin"),
        (3, 3, "second cousin"),
        (4, 4, "third cousin"),
        (2, 3, "first cousin once removed"),
        (3, 2, "first cousin once removed"),
        (2, 4, "first cousin twice removed"),
        (3, 5, "second cousin twice removed"),
        # Boundaries.
        (0, 0, "self"),
        (-1, -1, "unrelated"),
    ],
)
def test_kinship_term_table(up_root, up_person, expected):
    assert kinship_term(up_root, up_person) == expected


def test_ancestor_depths_are_minimum_upward_depths():
    graph, people = _pedigree()
    depths = ancestor_depths(graph, people["root"].id)
    assert depths == {
        people["root"].id: 0,
        people["jakob"].id: 1,
        people["anna"].id: 1,
        people["michael"].id: 2,
        people["adam"].id: 3,
    }
    # An isolated person is its own only ancestor.
    assert ancestor_depths(graph, people["ida"].id) == {people["ida"].id: 0}


def test_pedigree_terms_and_degrees():
    graph, people = _pedigree()
    kinship = kinship_of(graph, people["root"].id)

    def check(role: str, degree: int | None, removal: int | None, term: str) -> Kinship:
        person = people[role]
        entry = kinship[person.id]
        assert (entry.degree, entry.removal, entry.term) == (degree, removal, term), role
        return entry

    self_entry = check("root", 0, 0, "self")
    assert self_entry.up_root == 0 and self_entry.up_person == 0
    assert self_entry.connected is True and self_entry.affinal is False

    check("jakob", 1, 1, "parent")
    check("anna", 1, 1, "parent")
    check("michael", 2, 2, "grandparent")
    check("adam", 3, 3, "great-grandparent")
    check("adele", 1, 1, "child")
    check("emil", 2, 2, "grandchild")
    check("otto", 2, 0, "sibling")
    check("rosina", 3, 1, "aunt/uncle")
    check("magdalena", 3, 1, "niece/nephew")
    check("wilhelm", 4, 0, "first cousin")
    check("berta", 5, 1, "first cousin once removed")
    check("erwin", 6, 0, "second cousin")

    # MRCA semantics: an ancestor *above* the nearest common ancestor is not
    # a second path. Wilhelm's nearest common ancestor is Michael (depth 2
    # each); Adam (depth 3 each) is above Michael, so only (4, 0) is a path.
    assert kinship[people["wilhelm"].id].paths == frozenset({(4, 0)})
    assert kinship[people["rosina"].id].paths == frozenset({(3, 1)})

    # The chosen path's depths always reproduce degree/removal.
    for entry in kinship.values():
        if entry.degree is not None:
            assert entry.up_root + entry.up_person == entry.degree
            assert abs(entry.up_root - entry.up_person) == entry.removal
            assert (entry.degree, entry.removal) == min(entry.paths)


def test_connected_affinal_and_unrelated_flags():
    graph, people = _pedigree()
    kinship = kinship_of(graph, people["root"].id)

    affinal = kinship[people["sabine"].id]
    assert (affinal.degree, affinal.removal) == (None, None)
    assert affinal.term == "affinal"
    assert affinal.affinal is True
    assert affinal.connected is True

    # One marriage step further: connected through marriage, but not the
    # spouse of a blood relative, so unrelated rather than affinal.
    in_law = kinship[people["gustav"].id]
    assert (in_law.degree, in_law.term, in_law.affinal) == (None, "unrelated", False)
    assert in_law.connected is True

    # Sibling edge with no shared parent: connection without descent.
    missing_parent = kinship[people["pauline"].id]
    assert (missing_parent.degree, missing_parent.term, missing_parent.affinal) == (
        None,
        "unrelated",
        False,
    )
    assert missing_parent.connected is True

    isolated = kinship[people["ida"].id]
    assert (isolated.degree, isolated.term, isolated.affinal, isolated.connected) == (
        None,
        "unrelated",
        False,
        False,
    )


def test_second_path_keeps_every_degree_and_minimum_wins():
    """A sibling is also reachable at second-cousin depth through a second,
    independent common-ancestor line (pedigree collapse). The minimum
    (degree, removal) is the classification; every path is retained."""
    graph = PersonGraph()
    root = _p(graph, "Lydia", "Steinmark")
    father = _p(graph, "Jakob", "Steinmark")
    mother = _p(graph, "Anna", "Farnwald")
    sibling = _p(graph, "Otto", "Steinmark")
    # Sibling path: two shared parents.
    _pc(graph, father, root)
    _pc(graph, mother, root)
    _pc(graph, father, sibling)
    _pc(graph, mother, sibling)
    # Independent second path, three generations up on each side to adam.
    root_extra = _p(graph, "Gustav", "Kienholz")
    root_mid = _p(graph, "Bernhard", "Kienholz")
    sibling_extra = _p(graph, "Oskar", "Kienholz")
    sibling_mid = _p(graph, "Emil", "Kienholz")
    shared = _p(graph, "Adam", "Kienholz")
    _pc(graph, root_extra, root)
    _pc(graph, root_mid, root_extra)
    _pc(graph, shared, root_mid)
    _pc(graph, sibling_extra, sibling)
    _pc(graph, sibling_mid, sibling_extra)
    _pc(graph, shared, sibling_mid)

    entry = kinship_of(graph, root.id)[sibling.id]
    assert entry.paths == frozenset({(2, 0), (6, 0)})
    assert (entry.degree, entry.removal) == (2, 0)
    assert (entry.up_root, entry.up_person) == (1, 1)
    assert entry.term == "sibling"


def test_kinship_is_read_only_and_memoized():
    graph, people = _pedigree()
    topology_before = graph.topology_version
    identity_before = graph.identity_version
    people_before = sorted(
        (person.id, person.primary_given, person.primary_surname)
        for person in graph.people()
    )
    relationships_before = sorted(
        (rel.type, rel.person_a, rel.person_b, rel.evidence.document_url)
        for rel in graph.relationships()
    )

    first = kinship_of(graph, people["root"].id)
    second = kinship_of(graph, people["root"].id)

    assert first is second, "the memo must return the same map for an unchanged graph"
    assert first == second
    assert graph.topology_version == topology_before
    assert graph.identity_version == identity_before
    assert sorted(
        (person.id, person.primary_given, person.primary_surname)
        for person in graph.people()
    ) == people_before
    assert sorted(
        (rel.type, rel.person_a, rel.person_b, rel.evidence.document_url)
        for rel in graph.relationships()
    ) == relationships_before


def test_memo_invalidates_on_topology_and_identity_changes():
    graph, people = _pedigree()
    root_id = people["root"].id
    first = kinship_of(graph, root_id)

    # Topology change: link the isolated person into the shared ancestry.
    _pc(graph, people["adam"], people["ida"])
    second = kinship_of(graph, root_id)
    assert second is not first
    assert second[people["ida"].id].degree is not None

    # Identity-only change: a new, edgeless Person must appear in the map.
    newcomer = _p(graph, "Marta", "Winteraue")
    third = kinship_of(graph, root_id)
    assert third is not second
    assert newcomer.id in third
    assert third[newcomer.id] == Kinship(
        degree=None,
        removal=None,
        up_root=-1,
        up_person=-1,
        term="unrelated",
        paths=frozenset(),
        affinal=False,
        connected=False,
    )


def _two_node_graph() -> tuple[PersonGraph, object]:
    graph = PersonGraph()
    root = _p(graph, "Lydia", "Steinmark")
    parent = _p(graph, "Jakob", "Steinmark")
    _pc(graph, parent, root)
    return graph, root


def test_parent_child_cycle_does_not_hang_or_raise():
    """add_relationship does not reject a hand-built cycle, so the calculator
    must stay total on corrupt topology: BFS terminates and every Person gets
    an entry rather than raising or looping."""
    graph = PersonGraph()
    first = _p(graph, "Lydia", "Steinmark")
    second = _p(graph, "Jakob", "Steinmark")
    _pc(graph, first, second)
    _pc(graph, second, first)

    kinship = kinship_of(graph, first.id)
    assert set(kinship) == {first.id, second.id}
    assert kinship[first.id].term == "self"


def test_unknown_root_is_survivable():
    """A stale/unknown root id must not raise: every real Person is simply
    unrelated and unconnected from it."""
    graph, people = _pedigree()
    kinship = kinship_of(graph, "P999")
    assert set(kinship) == {person.id for person in graph.people()}
    entry = kinship[people["root"].id]
    assert (entry.degree, entry.term, entry.connected) == (None, "unrelated", False)


def test_memo_is_per_graph_not_shared_across_graphs():
    """Two structurally identical graphs have identical root ids and version
    counters; a single module-level (root, version) key would hand one
    graph's map to the other. The WeakKeyDictionary keeps them apart."""
    first_graph, first_root = _two_node_graph()
    second_graph, second_root = _two_node_graph()
    assert (first_root.id, first_graph.topology_version, first_graph.identity_version) == (
        second_root.id,
        second_graph.topology_version,
        second_graph.identity_version,
    )

    first_map = kinship_of(first_graph, first_root.id)
    second_map = kinship_of(second_graph, second_root.id)

    assert first_map is not second_map
    assert first_map == second_map
