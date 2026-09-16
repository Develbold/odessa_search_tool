"""Generation counting on the family graph.

A person's generation is their signed distance from the crawl subject
along parent-child edges: +1 per step towards a parent, -1 per step
towards a child, and 0 across a spouse or sibling edge, which move
sideways within one generation rather than between generations.

This is what ``--max-generations`` bounds, and it is deliberately not the
same thing as the hop distance ``--max-tree-search-depth`` bounds: a
spouse's spouse's spouse is many hops out but still generation 0.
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


def test_root_is_generation_zero():
    graph, _table, root = _graph_with_root()
    assert graph.generation(root.id) == 0


def test_parent_is_one_generation_up_and_child_one_down():
    graph, table, root = _graph_with_root()
    father = graph.get_or_create_person("Jakob", "Steinmark", table, 1)
    child = graph.get_or_create_person("Otto", "Tannberg", table, 1)

    graph.add_relationship(_rel("parent-child", father.id, root.id))
    graph.add_relationship(_rel("parent-child", root.id, child.id))

    assert graph.generation(father.id) == 1
    assert graph.generation(child.id) == -1


def test_spouse_and_sibling_stay_in_the_same_generation():
    graph, table, root = _graph_with_root()
    husband = graph.get_or_create_person("Gottlieb", "Tannberg", table, 1)
    sister = graph.get_or_create_person("Martha", "Steinmark", table, 1)

    graph.add_relationship(_rel("spouse", root.id, husband.id))
    graph.add_relationship(_rel("sibling", root.id, sister.id))

    assert graph.generation(husband.id) == 0
    assert graph.generation(sister.id) == 0


def test_generation_accumulates_across_a_chain_of_marriages():
    """The lateral-spread case that made the old 'linked' count explode:
    walking husband -> his sister -> her husband never leaves generation
    0, however many hops it takes."""
    graph, table, root = _graph_with_root()
    husband = graph.get_or_create_person("Gottlieb", "Tannberg", table, 1)
    his_sister = graph.get_or_create_person("Rosina", "Tannberg", table, 2)
    her_husband = graph.get_or_create_person("Heinrich", "Sternhagen", table, 3)
    his_father = graph.get_or_create_person("Adam", "Sternhagen", table, 4)

    graph.add_relationship(_rel("spouse", root.id, husband.id))
    graph.add_relationship(_rel("sibling", husband.id, his_sister.id))
    graph.add_relationship(_rel("spouse", his_sister.id, her_husband.id))
    graph.add_relationship(_rel("parent-child", his_father.id, her_husband.id))

    assert graph.generation(her_husband.id) == 0, "four hops out, still generation 0"
    assert graph.generation(his_father.id) == 1


def test_generation_propagates_backwards_when_the_child_is_known_first():
    """An edge can arrive with only its *child* end placed -- a
    grandparent row read after the child it belongs to."""
    graph, table, root = _graph_with_root()
    father = graph.get_or_create_person("Jakob", "Steinmark", table, 1)
    grandfather = graph.get_or_create_person("Michael", "Steinmark", table, 2)

    graph.add_relationship(_rel("parent-child", grandfather.id, father.id))
    assert graph.generation(grandfather.id) is None, "not yet reachable from the root"

    graph.add_relationship(_rel("parent-child", father.id, root.id))

    assert graph.generation(father.id) == 1
    assert graph.generation(grandfather.id) == 2, "placed by propagation through the father"


def test_generation_is_unknown_for_an_unconnected_person():
    graph, table, _root = _graph_with_root()
    stranger = graph.get_or_create_person("Daniel", "Ahrensfeld", table, 1)
    assert graph.generation(stranger.id) is None


def test_count_relatives_bounds_ancestors_but_not_descendants():
    """--max-generations is an ancestor bound only (5 up by default);
    descendants are left to the tree-search-depth cap."""
    graph, table, root = _graph_with_root()
    people = [root]
    # Four generations up, four down.
    for step in range(1, 5):
        up = graph.get_or_create_person(f"Up{step}", "Steinmark", table, step)
        graph.add_relationship(_rel("parent-child", up.id, people[-1].id))
        people.append(up)
    down_from = root
    for step in range(1, 5):
        down = graph.get_or_create_person(f"Down{step}", "Tannberg", table, step)
        graph.add_relationship(_rel("parent-child", down_from.id, down.id))
        down_from = down

    # root + 4 ancestors + 4 descendants
    assert graph.count_relatives(max_generations=5) == 9
    # Cutting to 2 generations up drops Up3 and Up4, and nothing below.
    assert graph.count_relatives(max_generations=2) == 7


def test_count_relatives_excludes_people_never_linked_to_the_root():
    graph, table, root = _graph_with_root()
    husband = graph.get_or_create_person("Gottlieb", "Tannberg", table, 1)
    graph.add_relationship(_rel("spouse", root.id, husband.id))
    graph.get_or_create_person("Daniel", "Ahrensfeld", table, 1)  # same-named stranger

    assert graph.count_relatives(max_generations=5) == 2
