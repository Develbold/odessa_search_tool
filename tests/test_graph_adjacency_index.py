"""M073/S01: the per-person family helpers answer from one adjacency index.

The three helpers (``spouses_of`` / ``children_of`` / ``parents_of``) used to
scan every relationship per call, which the post-crawl passes turned into
O(people x edges). They now read ``PersonGraph._family_index()`` -- one O(E)
walk per topology version. These tests pin the part that matters: the indexed
answer is EXACTLY the answer the old scan produced, on a graph built to contain
the shapes the real corpus produces (parallel evidence rows for one pair, a
self-edge, sibling-only edges, parents recorded but never linked as spouses).
the shapes the real corpus produces (parallel evidence rows for one pair, the
same union stated by two documents, sibling-only edges, parents recorded but
never linked as spouses).
the shapes the real corpus produces (parallel evidence rows for one pair, a
self-edge, sibling-only edges, parents recorded but never linked as spouses).

The reference implementations below are deliberate verbatim copies of the
pre-M073 bodies. They are the specification: if the index and the scan ever
disagree, that is a behaviour change in a cost-only refactor, and the repair
decisions downstream would move with it.
"""

import hashlib
import importlib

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
    father = graph.get_or_create_person("Friedrich", "Steinmark", VARIANTS, 0)
    mother = graph.get_or_create_person("Christiana", "Quellenfeld", VARIANTS, 0)
    child_a = graph.get_or_create_person("Karl", "Steinmark", VARIANTS, 1)
    child_b = graph.get_or_create_person("Gottlieb", "Steinmark", VARIANTS, 1)
    grandchild = graph.get_or_create_person("Michael", "Steinmark", VARIANTS, 2)
    in_law = graph.get_or_create_person("Dorothea", "Kienholz", VARIANTS, 2)
    father = graph.get_or_create_person("Sterbweiderich", "Fademark", VARIANTS, 0)
    mother = graph.get_or_create_person("Christiana", "Wollenberg", VARIANTS, 0)
    child_a = graph.get_or_create_person("Karl", "Fademark", VARIANTS, 1)
    child_b = graph.get_or_create_person("Gottlieb", "Fademark", VARIANTS, 1)
    grandchild = graph.get_or_create_person("Michael", "Fademark", VARIANTS, 2)
    in_law = graph.get_or_create_person("Dorothea", "Kienbusch", VARIANTS, 2)
    father = graph.get_or_create_person("Friedrich", "Steinmark", VARIANTS, 0)
    mother = graph.get_or_create_person("Christiana", "Quellenfeld", VARIANTS, 0)
    child_a = graph.get_or_create_person("Karl", "Steinmark", VARIANTS, 1)
    child_b = graph.get_or_create_person("Gottlieb", "Steinmark", VARIANTS, 1)
    grandchild = graph.get_or_create_person("Michael", "Steinmark", VARIANTS, 2)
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
    father = next(p for p in graph.people() if p.primary_surname == "Steinmark")
    father = next(p for p in graph.people() if p.primary_surname == "Fademark")
    father = next(p for p in graph.people() if p.primary_surname == "Steinmark")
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
    father = next(p for p in graph.people() if p.primary_surname == "Steinmark"
                  and p.primary_given == "Friedrich")
    newcomer = graph.get_or_create_person("Euphrosina", "Kienholz", VARIANTS, 2)
    father = next(p for p in graph.people() if p.primary_surname == "Fademark"
                  and p.primary_given == "Sterbweiderich")
    newcomer = graph.get_or_create_person("Euphrosina", "Kienbusch", VARIANTS, 2)
    father = next(p for p in graph.people() if p.primary_surname == "Steinmark"
                  and p.primary_given == "Friedrich")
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


def test_repointing_a_parent_edge_onto_already_recorded_evidence_invalidates():
    """A re-point that collapses onto an edge already recorded from the same
    document must still invalidate the index.

    ``_repoint_parent_edges`` removes the old row before calling
    ``add_relationship``, and that call returns early (without a topology
    bump) when the same evidence is already recorded for the new parent --
    so the removal has to bump the counter itself. Otherwise ``parents_of``
    keeps naming the parent whose edge was just removed, while
    ``_recorded_parents`` (the pcg read the identity guards use) already
    says otherwise. Pre-M073 the full scan returned the truth here, so a
    stale answer would be a behaviour change, not just a cheaper one.
    """
    graph = _mixed_graph()
    old = graph.get_or_create_person("Adam", "Fademark", VARIANTS, 0)
    keeper = graph.get_or_create_person("Adam", "Kienbusch", VARIANTS, 0)
    child = graph.get_or_create_person("Kind", "Fademark", VARIANTS, 1)
    shared = _evidence("https://example.invalid/shared.txt")
    for parent in (old, keeper):
        graph.add_relationship(
            Relationship(
                type="parent-child", person_a=parent.id, person_b=child.id,
                confidence=0.9, evidence=shared,
            )
        )

    # Build (and thereby freeze) the index before the mutation.
    assert set(graph.parents_of(child.id)) == {old.id, keeper.id}

    assert graph._repoint_parent_edges(old.id, keeper.id, child.id) is True
    assert graph.parents_of(child.id) == sorted(
        graph._recorded_parents(child.id), key=lambda pid: int(pid[1:])
    )
    assert old.id not in graph.parents_of(child.id)


def test_edge_count_counts_rows_like_the_scan_it_replaced():
    """``_edge_count`` is a keeper tie-break over EVIDENCE rows, not distinct
    relatives: the two spouse rows and two parent-child rows on the father
    must still count as four, exactly as the per-call scan counted them."""
    graph = _mixed_graph()
    father = next(p for p in graph.people() if p.primary_surname == "Steinmark"
                  and p.primary_given == "Friedrich")
    father = next(p for p in graph.people() if p.primary_surname == "Fademark"
                  and p.primary_given == "Sterbweiderich")
    father = next(p for p in graph.people() if p.primary_surname == "Steinmark"
                  and p.primary_given == "Friedrich")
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


# --- parity on the suite's existing graph fixtures (T02) ------------------
#
# The oracle above runs on a purpose-built graph: the shapes someone thought
# to draw. T02 closes the remaining gap by running the SAME oracle over the
# graphs the rest of the suite already trusts -- the review/export fixtures,
# the kinship fixture, the post-crawl repair fixture (two unions, parallel
# rows, a same-named duplicate, a withheld impossible edge) and a graph the
# real crawl orchestrator built through its stubbed transport.
#
# Those are the graphs whose SHAPE other decisions are pinned on. A helper
# that answered differently there would move a repair decision far from this
# file, which is exactly the failure a cost-only refactor must not have.
#
# The builders are imported from the sibling test modules rather than copied:
# if one is renamed or changes signature this file fails at collection time,
# and that is the intended coupling signal -- the corpus IS the claim.


def _test_module(name: str):
    return importlib.import_module(f"tests.{name}")


def _gedcom_kinship_graph() -> PersonGraph:
    graph, _person_ids = _test_module("test_gedcom_blood_exports")._build_graph()
    return graph


def _crawl_impossible_parent_graph() -> PersonGraph:
    module = _test_module("test_crawl_impossible_parent_child")
    return module._build_graph(module._DOC_B_IMPOSSIBLE)


def _post_crawl_repair_input_graph() -> PersonGraph:
    return _test_module("test_post_crawl_output_stability")._build_graph()


_GRAPH_FIXTURE_BUILDERS = {
    "review-explorer": lambda: _test_module("test_review_explorer")._build_graph(),
    "review-export": lambda: _test_module("test_review_export")._build_graph(),
    "review-cross-cycle": lambda: _test_module("test_review_cross_cycle")._build_graph(),
    "gedcom-kinship": _gedcom_kinship_graph,
    "post-crawl-repair-input": _post_crawl_repair_input_graph,
    "crawl-impossible-parent": _crawl_impossible_parent_graph,
}


def _numeric_id(person_id: str) -> int:
    return int(person_id[1:])


def _ordered_people(graph: PersonGraph):
    return sorted(graph.people(), key=lambda person: _numeric_id(person.id))


_HELPERS = (
    ("spouses_of", lambda graph, pid: graph.spouses_of(pid), _reference_spouses_of),
    ("children_of", lambda graph, pid: graph.children_of(pid), _reference_children_of),
    ("parents_of", lambda graph, pid: graph.parents_of(pid), _reference_parents_of),
)


def _assert_parity(graph: PersonGraph, label: str) -> None:
    """Every person in ``graph``: indexed helper == the pre-M073 full scan,
    same ids, same order, same distinctness."""
    for person in _ordered_people(graph):
        for name, indexed_fn, scan_fn in _HELPERS:
            assert indexed_fn(graph, person.id) == scan_fn(graph, person.id), (
                f"[{label}] {name}({person.id}) diverged from the pre-M073 scan"
            )


def _helper_dump(graph: PersonGraph, *, indexed: bool) -> bytes:
    """The three helpers' whole answer for the whole graph, canonically.

    ``indexed=True`` reads the production helpers; ``indexed=False`` runs the
    pre-M073 scan. Byte equality of the two dumps is the cost-only claim:
    same people, same ids, same order, same emptiness."""
    lines: list[str] = []
    for person in _ordered_people(graph):
        for name, indexed_fn, scan_fn in _HELPERS:
            ids = indexed_fn(graph, person.id) if indexed else scan_fn(graph, person.id)
            lines.append(f"{name}|{person.id}|{' '.join(ids)}")
    return "\n".join(lines).encode("utf-8")


@pytest.mark.parametrize("label", sorted(_GRAPH_FIXTURE_BUILDERS))
def test_indexed_helpers_match_the_scan_on_the_suite_fixture_graphs(label):
    """The parity oracle, run over the graphs the suite already uses."""
    graph = _GRAPH_FIXTURE_BUILDERS[label]()
    assert len(list(graph.people())) >= 3, (
        f"[{label}] fixture graph is too small to be evidence"
    )
    _assert_parity(graph, label)


@pytest.mark.parametrize("label", sorted(_GRAPH_FIXTURE_BUILDERS))
def test_helper_answers_are_byte_identical_to_the_scan(label):
    """Byte-identical, not merely equivalent: the refactor changed cost only.

    The non-vacuity guards matter as much as the digest -- an empty graph
    would make "identical" trivially true, so the dump must cover every
    person and must contain at least one non-empty answer."""
    graph = _GRAPH_FIXTURE_BUILDERS[label]()
    indexed = _helper_dump(graph, indexed=True)
    scanned = _helper_dump(graph, indexed=False)
    people_count = len(list(graph.people()))

    assert people_count >= 3, f"[{label}] fixture graph is too small to be evidence"
    assert indexed.count(b"\n") + 1 == 3 * people_count, (
        f"[{label}] the dump must cover all three helpers for every person"
    )
    assert any(line.rsplit(b"|", 1)[1] for line in indexed.split(b"\n")), (
        f"[{label}] the dump records no relationship answer at all"
    )

    assert hashlib.sha256(indexed).hexdigest() == hashlib.sha256(scanned).hexdigest()
    assert indexed == scanned


def test_parity_survives_each_step_of_the_post_crawl_repair_tail():
    """The index's one real failure mode is a mutation path that changes
    adjacency without bumping ``topology_version``. Pin parity after EACH
    step of the export tail, on the fixture built to give every step real
    work (two unions, parallel evidence rows, a same-named duplicate, a
    withheld impossible child).

    Built fresh here rather than reused from the parametrized corpus above,
    because this test mutates the graph."""
    module = _test_module("test_post_crawl_output_stability")
    graph = module._build_graph()
    _assert_parity(graph, "post-crawl repair input")

    steps = (
        (
            "reconcile_family_consistency",
            lambda: graph.reconcile_family_consistency(module._VARIANTS, module._LOG),
        ),
        ("split_fused_spouses", graph.split_fused_spouses),
        ("flag_multiple_spouses", graph.flag_multiple_spouses),
    )
    people_before = len(list(graph.people()))
    relationships_before = len(list(graph.relationships()))
    for name, step in steps:
        step()
        _assert_parity(graph, f"after {name}")

    # Non-vacuity: the tail must actually have reshaped the graph, otherwise
    # "parity survived the passes" says nothing about the mutation paths.
    assert len(list(graph.people())) > people_before, (
        "the concurrent-union split must have minted a second father identity"
    )
    assert len(list(graph.relationships())) != relationships_before, (
        "reconcile must have withheld at least one edge"
    )


def test_indexed_helpers_match_the_scan_on_a_crawl_built_graph(monkeypatch):
    """The real orchestrator's output, not a hand-built graph.

    ``crawl.run_crawl`` with the direct-first acceptance battery's stubbed
    transport produces the graph the search-order tests reason about: parent
    edges from family sheets, spouse edges, sibling-only rows. The crawl is
    offline by construction (all three transport seams are monkeypatched),
    so this stays in the fast suite."""
    module = _test_module("test_crawl_direct_first")
    _calls, graph = module._run_graph(
        module._config(max_tree_search_depth=2, strategy="ancestors-first"),
        module._full_fixture_hits(),
        monkeypatch,
    )

    relationships = list(graph.relationships())
    assert len(list(graph.people())) >= 6, "the stubbed crawl produced too few people"
    assert len(relationships) >= 6, "the stubbed crawl produced too few relationships"
    assert {rel.type for rel in relationships} & {"spouse", "parent-child"}, (
        "the crawl-built graph must carry family edges, or parity is vacuous"
    )

    _assert_parity(graph, "crawl-built")
    assert _helper_dump(graph, indexed=True) == _helper_dump(graph, indexed=False)

