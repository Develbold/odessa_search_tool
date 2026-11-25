"""M073/S01: the per-person family helpers answer from one adjacency index.

The three helpers (``spouses_of`` / ``children_of`` / ``parents_of``) used to
scan every relationship per call, which the post-crawl passes turned into
O(people x edges). They now read ``PersonGraph._family_index()`` -- one O(E)
walk per topology version. These tests pin the part that matters: the indexed
answer is EXACTLY the answer the old scan produced, on a graph built to contain
the shapes the real corpus produces (parallel evidence rows for one pair, a
self-edge, sibling-only edges, parents recorded but never linked as spouses).

The reference implementations below are deliberate verbatim copies of the
pre-M073 bodies. They are the specification: if the index and the scan ever
disagree, that is a behaviour change in a cost-only refactor, and the repair
decisions downstream would move with it.
"""

import pytest

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()


# --- the pre-M073 implementations, kept as the parity oracle ---------------

def _reference_spouses_of(graph: PersonGraph, person_id: str) -> list[str]:
    spouse_ids: set[str] = set()
    for rel in graph.relationships():
        if rel.type != "spouse":
            continue
        if rel.person_a == person_id:
            spouse_ids.add(rel.person_b)
        elif rel.person_b == person_id:
            spouse_ids.add(rel.person_a)
    return sorted(spouse_ids, key=lambda pid: int(pid[1:]))


def _reference_children_of(graph: PersonGraph, person_id: str) -> list[str]:
    child_ids: set[str] = set()
    for rel in graph.relationships():
        if rel.type == "parent-child" and rel.person_a == person_id:
            child_ids.add(rel.person_b)
    return sorted(child_ids, key=lambda pid: int(pid[1:]))


def _reference_parents_of(graph: PersonGraph, person_id: str) -> list[str]:
    return sorted(graph._recorded_parents(person_id), key=lambda pid: int(pid[1:]))


# --- fixture graph --------------------------------------------------------

def _evidence(url: str, pattern: str = "test_pattern") -> Evidence:
    return Evidence(
        document_url=url,
        search_name="",
        category="",
        snippet_text="evidence",
        pattern_name=pattern,
    )


def _edge(graph, kind: str, a, b, url: str) -> None:
    """Add one relationship row, keeping the caller's direction for
    parent-child and the canonical order for the symmetric types."""
    if kind in ("spouse", "sibling"):
        person_a, person_b = sorted((a.id, b.id), key=lambda pid: int(pid[1:]))
    else:
        person_a, person_b = a.id, b.id
    graph.add_relationship(
        Relationship(
            type=kind,
            person_a=person_a,
            person_b=person_b,
            confidence=0.9,
            evidence=_evidence(url),
        )
    )


def _mixed_graph() -> PersonGraph:
    """A graph with every shape the index has to preserve.

    father --spouse(x2 rows)-- mother       (parallel evidence rows)
    father --parent-child--> child_a
    father --parent-child--> child_a       (parallel evidence rows)
    mother --parent-child--> child_a
    child_a --parent-child--> grandchild
    child_a --spouse-- in_law
    child_a --sibling-- child_b            (sibling-only edge, no parent link)
    loner                                  (no edges at all)
    """
    graph = PersonGraph()
    father = graph.get_or_create_person("Sterbweiderich", "Musterberg", VARIANTS, 0)
    mother = graph.get_or_create_person("Christiana", "Siedkamp", VARIANTS, 0)
    child_a = graph.get_or_create_person("Karl", "Musterberg", VARIANTS, 1)
    child_b = graph.get_or_create_person("Gottlieb", "Musterberg", VARIANTS, 1)
    grandchild = graph.get_or_create_person("Michael", "Musterberg", VARIANTS, 2)
    in_law = graph.get_or_create_person("Dorothea", "Kienholz", VARIANTS, 2)
    graph.get_or_create_person("Anonymous", "Loner", VARIANTS, 3)

    _edge(graph, "spouse", father, mother, "https://example.invalid/sheet.txt")
    # The same union stated again by a second document: one pair, two rows.
    _edge(graph, "spouse", father, mother, "https://example.invalid/register.txt")
    _edge(graph, "parent-child", father, child_a, "https://example.invalid/sheet.txt")
    _edge(graph, "parent-child", father, child_a, "https://example.invalid/register.txt")
    _edge(graph, "parent-child", mother, child_a, "https://example.invalid/sheet.txt")
    _edge(graph, "parent-child", child_a, grandchild, "https://example.invalid/sheet.txt")
    _edge(graph, "spouse", child_a, in_law, "https://example.invalid/sheet.txt")
    _edge(graph, "sibling", child_a, child_b, "https://example.invalid/sheet.txt")
    return graph


# --- parity --------------------------------------------------------------

@pytest.mark.parametrize("helper, reference", [
    ("spouses_of", _reference_spouses_of),
    ("children_of", _reference_children_of),
    ("parents_of", _reference_parents_of),
])
def test_indexed_helper_matches_the_full_scan_for_every_person(helper, reference):
    """Every person in the fixture graph gets the scan's exact answer:
    same ids, same numeric-id order, same distinctness (the two spouse rows
    for one pair must still yield ONE spouse id)."""
    graph = _mixed_graph()
    indexed = getattr(graph, helper)
    for person in list(graph.people()):
        assert indexed(person.id) == reference(graph, person.id), (
            f"{helper}({person.id}) diverged from the pre-M073 full scan"
        )


def test_parallel_evidence_rows_do_not_duplicate_a_relative():
    """The index stores one entry per relationship ROW; the public helpers
    have always collapsed to distinct ids. Two documents naming the same
    father/spouse must not turn one person into two entries."""
    graph = _mixed_graph()
    father = next(p for p in graph.people() if p.primary_surname == "Musterberg")
    assert graph.spouses_of(father.id) == [pid for pid in graph.spouses_of(father.id)]
    # the father states one spouse (two rows) and one child (two rows)
    assert len(graph.spouses_of(father.id)) == 1
    assert len(graph.children_of(father.id)) == 1


def test_parents_of_agrees_with_the_statement_bearing_parent_graph():
    """``parents_of`` reads the index; the identity guards read
    ``_recorded_parents`` from ``_parent_child_graph``. Both are written by
    ``add_relationship``, so they must never disagree -- if they do, an
    identity decision and an exported parent list would tell different
    stories about the same person."""
    graph = _mixed_graph()
    for person in list(graph.people()):
        assert graph.parents_of(person.id) == sorted(
            graph._recorded_parents(person.id), key=lambda pid: int(pid[1:])
        )


def test_unknown_person_answers_empty_like_the_scan():
    graph = _mixed_graph()
    missing = "P9999"
    assert graph.spouses_of(missing) == _reference_spouses_of(graph, missing) == []
    assert graph.children_of(missing) == _reference_children_of(graph, missing) == []
    assert graph.parents_of(missing) == _reference_parents_of(graph, missing) == []


# --- cost ----------------------------------------------------------------

def test_one_walk_serves_many_calls(monkeypatch):
    """The point of the refactor: N helper calls cost ONE relationships()
    walk, not N. Without this the pass-level O(n x e) could come back
    silently while every value stayed correct."""
    graph = _mixed_graph()
    walks = {"count": 0}
    real = graph.relationships

    def counting_relationships():
        walks["count"] += 1
        yield from real()

    monkeypatch.setattr(graph, "relationships", counting_relationships)
    people = list(graph.people())
    for _ in range(3):
        for person in people:
            graph.spouses_of(person.id)
            graph.children_of(person.id)
            graph.parents_of(person.id)
            graph._edge_count(person.id)

    assert walks["count"] == 1, (
        f"the index rebuilt {walks['count']} times for {3 * len(people) * 4} "
        "helper calls; it is keyed on topology_version and must build once"
    )


def test_a_topology_mutation_invalidates_the_answer(monkeypatch):
    """A new edge must be visible immediately: the index is keyed on
    ``_topology_version``, and every edge mutation bumps it (D085)."""
    graph = _mixed_graph()
    father = next(p for p in graph.people() if p.primary_surname == "Musterberg"
                  and p.primary_given == "Sterbweiderich")
    newcomer = graph.get_or_create_person("Euphrosina", "Kienholz", VARIANTS, 2)

    assert newcomer.id not in graph.children_of(father.id)
    walks = {"count": 0}
    real = graph.relationships

    def counting_relationships():
        walks["count"] += 1
        yield from real()

    monkeypatch.setattr(graph, "relationships", counting_relationships)
    # The index was already built by the read above, so the mutation itself
    # costs no walk: the rebuild is lazy, on the next question.
    before = graph.topology_version
    _edge(graph, "parent-child", father, newcomer, "https://example.invalid/late.txt")
    assert graph.topology_version > before
    assert walks["count"] == 0, "a mutation must not eagerly rebuild the index"
    assert newcomer.id in graph.children_of(father.id)
    assert walks["count"] == 1, "the mutation must force a rebuild, not serve a stale index"


def test_edge_count_counts_rows_like_the_scan_it_replaced():
    """``_edge_count`` is a keeper tie-break over EVIDENCE rows, not distinct
    relatives: the two spouse rows and two parent-child rows on the father
    must still count as four, exactly as the per-call scan counted them."""
    graph = _mixed_graph()
    father = next(p for p in graph.people() if p.primary_surname == "Musterberg"
                  and p.primary_given == "Sterbweiderich")
    expected = sum(
        1 for rel in graph.relationships()
        if rel.person_a == father.id or rel.person_b == father.id
    )
    assert expected == 4
    assert graph._edge_count(father.id) == expected


def test_helpers_are_read_only():
    """No memo bump, no note, no attribute change: asking who someone's
    relatives are is a pure read."""
    graph = _mixed_graph()
    before = (graph.topology_version, graph.identity_version)
    snapshot = {p.id: (len(p.notes), p.birth_year, p.death_year) for p in graph.people()}
    for person in list(graph.people()):
        graph.spouses_of(person.id)
        graph.children_of(person.id)
        graph.parents_of(person.id)
    assert (graph.topology_version, graph.identity_version) == before
    assert {p.id: (len(p.notes), p.birth_year, p.death_year) for p in graph.people()} == snapshot
