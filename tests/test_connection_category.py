"""Connection categories: sibling/spouse-side/in-law/multi-marriage and
disconnected, plus the kin/origin ``None`` rule and the read-only memo
contract.

Synthetic-pool names only (INV-05). Every fixture is an in-memory graph;
nothing here touches the network or the on-disk cache.
"""

from __future__ import annotations

from odessa_tool.graph import PersonGraph
from odessa_tool.kinship import (
    CONNECTION_DISCONNECTED,
    CONNECTION_IN_LAW,
    CONNECTION_MULTI_MARRIAGE,
    CONNECTION_SIBLING,
    CONNECTION_SPOUSE_SIDE,
    connection_category,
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


def _connection_fixture() -> tuple[PersonGraph, dict[str, object]]:
    """One synthetic graph holding every connection class.

    ``root`` is a blood child of ``father``/``mother`` and married to
    ``spouse`` (affinal). Off the blood line:

    * ``sibling`` -- sibling edge to the root, no shared parent recorded, so
      connection without descent;
    * ``in_law`` -- the sibling's spouse (one marriage step, not first);
    * ``multi`` -- the in-law's other spouse (two marriage steps);
    * ``spouse_side`` -- the root's spouse's child by another marriage;
    * ``spouse_other`` -- the root's spouse's other spouse: this path starts
      with a spouse edge *and* carries two, which pins the documented
      precedence (``spouse-side-family`` wins over ``multi-marriage-chain``);
    * ``disconnected`` -- no edge at all.
    """
    graph = PersonGraph()
    people = {
        "root": _p(graph, "Lydia", "Steinmark"),
        "father": _p(graph, "Jakob", "Steinmark"),
        "mother": _p(graph, "Anna", "Farnwald"),
        "spouse": _p(graph, "Adele", "Tannberg"),
        "sibling": _p(graph, "Pauline", "Steinmark"),
        "in_law": _p(graph, "Farndbrook", "Moosbeck"),
        "multi": _p(graph, "Gerda", "Winteraue"),
        "spouse_side": _p(graph, "Emil", "Kienholz"),
        "spouse_other": _p(graph, "Klara", "Tannberg"),
        "disconnected": _p(graph, "Ida", "Winteraue"),
    }
    _pc(graph, people["father"], people["root"])
    _pc(graph, people["mother"], people["root"])
    graph.add_relationship(_rel("spouse", people["root"], people["spouse"]))
    # Sibling edge with no shared recorded parent: connected, not blood.
    graph.add_relationship(_rel("sibling", people["root"], people["sibling"]))
    graph.add_relationship(_rel("spouse", people["sibling"], people["in_law"]))
    # The in-law's other marriage: two spouse edges, none of them first.
    graph.add_relationship(_rel("spouse", people["in_law"], people["multi"]))
    # The root's spouse's child by another marriage.
    _pc(graph, people["spouse"], people["spouse_side"])
    # The root's spouse's other spouse: first edge is a spouse edge.
    graph.add_relationship(_rel("spouse", people["spouse"], people["spouse_other"]))
    return graph, people


def test_connection_category_strings_are_pinned():
    """The exact strings are the export contract; the constants may not drift
    from the plan's vocabulary."""
    assert CONNECTION_SIBLING == "sibling-connected"
    assert CONNECTION_SPOUSE_SIDE == "spouse-side-family"
    assert CONNECTION_IN_LAW == "in-law-of-relative"
    assert CONNECTION_MULTI_MARRIAGE == "multi-marriage-chain"
    assert CONNECTION_DISCONNECTED == "disconnected"


def test_every_connection_class_and_the_kin_none_rule():
    graph, people = _connection_fixture()
    root_id = people["root"].id

    expected = {
        "root": None,  # the origin is never a connection category
        "father": None,  # blood
        "mother": None,  # blood
        "spouse": None,  # affinal (spouse of a blood relative)
        "sibling": "sibling-connected",
        "in_law": "in-law-of-relative",
        "multi": "multi-marriage-chain",
        "spouse_side": "spouse-side-family",
        # Precedence: a path that starts with a spouse edge is
        # spouse-side-family even when a second marriage step follows.
        "spouse_other": "spouse-side-family",
        "disconnected": "disconnected",
    }
    assert {
        role: connection_category(graph, root_id, person.id)
        for role, person in people.items()
    } == expected


def test_disconnected_person_has_no_relationship_path():
    graph, people = _connection_fixture()
    root_id = people["root"].id
    assert connection_category(graph, root_id, people["disconnected"].id) == (
        "disconnected"
    )
    # The disconnected person is a real Person with no kinship entry either.
    assert graph.connected_people(root_id) == {
        person.id for role, person in people.items() if role != "disconnected"
    }


def test_unknown_person_id_returns_none():
    graph, people = _connection_fixture()
    assert connection_category(graph, people["root"].id, "P999") is None


def test_unknown_root_leaves_everyone_disconnected():
    """A stale/unknown root must not raise: no edge reaches it."""
    graph, people = _connection_fixture()
    assert connection_category(graph, "P999", people["root"].id) == "disconnected"
    assert connection_category(graph, "P999", "P999") is None


def test_equal_length_paths_prefer_the_one_without_marriage():
    """Among equally short paths the spouse-free one classifies the person,
    so a genuine sibling route beats a marriage route of the same length."""
    graph = PersonGraph()
    root = _p(graph, "Lydia", "Steinmark")
    marriage_route = _p(graph, "Pauline", "Steinmark")
    sibling_route = _p(graph, "Rosina", "Steinmark")
    target = _p(graph, "Emil", "Kienholz")
    graph.add_relationship(_rel("sibling", root, marriage_route))
    graph.add_relationship(_rel("sibling", root, sibling_route))
    graph.add_relationship(_rel("spouse", marriage_route, target))
    graph.add_relationship(_rel("sibling", sibling_route, target))
    # Both routes are two hops; the marriage-free one wins.
    assert connection_category(graph, root.id, target.id) == "sibling-connected"


def test_parent_child_cycle_does_not_hang_or_raise():
    """add_relationship does not reject a hand-built cycle, so the
    connection walk must stay total on corrupt topology."""
    graph = PersonGraph()
    first = _p(graph, "Lydia", "Steinmark")
    second = _p(graph, "Jakob", "Steinmark")
    _pc(graph, first, second)
    _pc(graph, second, first)

    # A two-node cycle has no lowest common ancestor, so neither end is
    # blood: the one hop between them carries no spouse edge.
    assert connection_category(graph, first.id, second.id) == "sibling-connected"
    assert connection_category(graph, first.id, first.id) is None


def test_connection_category_is_read_only():
    graph, people = _connection_fixture()
    root_id = people["root"].id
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

    first = {
        person.id: connection_category(graph, root_id, person.id)
        for person in graph.people()
    }
    second = {
        person.id: connection_category(graph, root_id, person.id)
        for person in graph.people()
    }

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
    graph, people = _connection_fixture()
    root_id = people["root"].id
    disconnected_id = people["disconnected"].id
    assert connection_category(graph, root_id, disconnected_id) == "disconnected"

    # Topology change: the isolated person gains a sibling edge to the root.
    graph.add_relationship(_rel("sibling", people["root"], people["disconnected"]))
    assert connection_category(graph, root_id, disconnected_id) == (
        "sibling-connected"
    )

    # Identity-only change: a new Person with no edges is disconnected.
    newcomer = _p(graph, "Marta", "Kienholz")
    assert connection_category(graph, root_id, newcomer.id) == "disconnected"


def test_connection_category_per_graph_not_shared():
    """Two structurally identical graphs must not share one category table."""
    first_graph, first_people = _connection_fixture()
    second_graph, second_people = _connection_fixture()
    first = connection_category(
        first_graph, first_people["root"].id, first_people["multi"].id
    )
    second = connection_category(
        second_graph, second_people["root"].id, second_people["multi"].id
    )
    assert (first, second) == ("multi-marriage-chain", "multi-marriage-chain")
