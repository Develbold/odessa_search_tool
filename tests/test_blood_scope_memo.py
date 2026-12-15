"""The blood-affinal eligibility ring memo (M093/S02).

``kinship.blood_scope_ids`` / ``kinship.blood_scope_counts`` are the gate's one
source of truth: the ring is blood plus affinal plus the recorded parents of
affinal people (SPEC section 2), memoized per graph on the two existing D085
counters (SPEC section 5.1). These tests pin the six obligations of SPEC
section 13.2 -- the oracle agreement, the mutation-path invalidation (with the
mutator list re-derived from the live ``graph.py`` source, never hardcoded),
the one-hop shape, the degenerate root, the read-only contract, and the
single-entry counts view.

Every name below is drawn from ``scripts/scan_personal_data.py``'s
``SYNTHETIC_POOL`` (INV-05); every fixture is an in-memory graph, so nothing
here touches the network or the on-disk cache.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from odessa_tool import kinship
from odessa_tool.graph import PersonGraph
from odessa_tool.kinship import blood_scope_counts, blood_scope_ids
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table
from tests.test_blood_scope_contract import _mutation_sites

VARIANTS = load_variant_table()
LOG = logging.getLogger("test_blood_scope_memo")
GRAPH_PATH = Path(__file__).resolve().parents[1] / "odessa_tool" / "graph.py"
DOC_URL = "https://example.invalid/synthetic-scope.txt"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _person(graph: PersonGraph, given: str, surname: str, suffix: str | None = None,
            **attrs):
    person = graph.get_or_create_person(
        given, surname, VARIANTS, 0, identity_suffix=suffix,
    )
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _edge(graph: PersonGraph, person_a, person_b, rel_type: str,
          document_url: str = DOC_URL) -> None:
    """Record one synthetic edge; endpoints may be Person objects or ids."""
    a_id = person_a.id if hasattr(person_a, "id") else person_a
    b_id = person_b.id if hasattr(person_b, "id") else person_b
    graph.add_relationship(Relationship(
        type=rel_type,
        person_a=a_id,
        person_b=b_id,
        confidence=0.9,
        evidence=Evidence(
            document_url=document_url,
            search_name="",
            category="",
            snippet_text="synthetic fixture edge",
            pattern_name="synthetic",
        ),
    ))


def _scope_graph() -> tuple[PersonGraph, dict[str, object]]:
    """The minimal ring: blood line, one affinal spouse, both her parents.

    ``disconnected`` carries no recorded edge, so it is the out-of-ring
    control. Ring = {root, father, mother, sibling} + {spouse} +
    {spouse_father, spouse_mother}.
    """
    graph = PersonGraph()
    people: dict[str, object] = {
        "root": _person(graph, "Lydia", "Steinmark"),
        "father": _person(graph, "Jakob", "Steinmark"),
        "mother": _person(graph, "Anna", "Farnwald"),
        "sibling": _person(graph, "Pauline", "Steinmark"),
        "spouse": _person(graph, "Adele", "Tannberg"),
        "spouse_father": _person(graph, "Gustav", "Moosbeck"),
        "spouse_mother": _person(graph, "Sabine", "Moosbeck"),
        "disconnected": _person(graph, "Ida", "Winteraue"),
    }
    _edge(graph, people["father"], people["root"], "parent-child")
    _edge(graph, people["mother"], people["root"], "parent-child")
    _edge(graph, people["father"], people["sibling"], "parent-child")
    _edge(graph, people["root"], people["spouse"], "spouse")
    _edge(graph, people["spouse_father"], people["spouse"], "parent-child")
    _edge(graph, people["spouse_mother"], people["spouse"], "parent-child")
    return graph, people


def _fresh_scope(graph: PersonGraph, root_id: str) -> frozenset[str]:
    """The ring recomputed with both memos dropped -- the test's oracle.

    Dropping ``_MEMO`` as well as ``_SCOPE_MEMO`` means the answer cannot be
    served from any cached classification, so a stale scope memo would show
    up as a disagreement instead of hiding behind ``kinship_of``'s own entry.
    """
    kinship._SCOPE_MEMO.pop(graph, None)
    kinship._MEMO.pop(graph, None)
    return blood_scope_ids(graph, root_id)


# ---------------------------------------------------------------------------
# 1. The memoized set equals a fresh recompute after both counters are bumped
# ---------------------------------------------------------------------------

def test_scope_memo_matches_oracle() -> None:
    graph, people = _scope_graph()
    root_id = people["root"].id
    before = blood_scope_ids(graph, root_id)
    assert kinship._SCOPE_MEMO[graph][0] == (
        root_id, graph.topology_version, graph.identity_version,
    )
    assert before == _fresh_scope(graph, root_id)

    # Bump both counters through the public surface: a new orphan Person
    # (identity) and a parent-child edge that brings an in-scope person into
    # the ring (topology).
    newcomer = _person(graph, "Konrad", "Adler")
    grandparent = _person(graph, "Wilhelm", "Steinmark")
    _edge(graph, grandparent, people["father"], "parent-child")
    assert graph.identity_version > 0 and graph.topology_version > 0

    served = blood_scope_ids(graph, root_id)
    assert kinship._SCOPE_MEMO[graph][0] == (
        root_id, graph.topology_version, graph.identity_version,
    )
    assert served == _fresh_scope(graph, root_id)
    assert grandparent.id in served
    assert newcomer.id not in served


# ---------------------------------------------------------------------------
# 2. Every audited mutator invalidates the memo (list re-derived from source)
# ---------------------------------------------------------------------------

def _audited_mutators() -> set[str]:
    """The incrementing methods of the live ``graph.py`` (SPEC 5.2 audit)."""
    _sites, methods = _mutation_sites(GRAPH_PATH.read_text(encoding="utf-8"))
    return methods


def _scenario_new_orphan(graph: PersonGraph, root_id: str) -> bool:
    _person(graph, "Emil", "Kienholz")
    return False


def _scenario_withhold_parent_edge(graph: PersonGraph, root_id: str) -> bool:
    father = next(
        person.id for person in graph.people()
        if person.primary_given == "Jakob"
    )
    removed = graph.withhold_relationship(
        father, root_id, "parent-child", "synthetic note",
    )
    assert removed == 1
    return True


def _scenario_set_generation_root(graph: PersonGraph, root_id: str) -> bool:
    graph.set_generation_root(root_id)
    return False


def _scenario_add_parent_edge(graph: PersonGraph, root_id: str) -> bool:
    newcomer = _person(graph, "Konrad", "Adler")
    _edge(graph, newcomer, root_id, "parent-child")
    return True


def _scenario_reattribute_spouse_cluster(graph: PersonGraph, root_id: str) -> bool:
    """Move a duplicate identity's spouse onto the real subject."""
    duplicate = _person(graph, "Lydia", "Steinmark", suffix="1871")
    assert duplicate.id != root_id
    spouse = _person(graph, "Gerda", "Winteraue")
    _edge(graph, duplicate, spouse, "spouse")
    graph._reattribute_spouse_cluster(duplicate.id, root_id, [spouse.id])
    return True


def _scenario_split_off_spouse_cluster(graph: PersonGraph, root_id: str) -> bool:
    spouse = _person(graph, "Adele", "Tannberg")
    _edge(graph, root_id, spouse, "spouse")
    graph._split_off_spouse_cluster(root_id, [spouse.id])
    return True


def _scenario_repoint_parent_edges(graph: PersonGraph, root_id: str) -> bool:
    old_parent = next(
        person.id for person in graph.people()
        if person.primary_given == "Jakob"
    )
    new_parent = _person(graph, "Jakob", "Steinmark", suffix="1872")
    assert new_parent.id != old_parent
    moved = graph._repoint_parent_edges(old_parent, new_parent.id, root_id)
    assert moved
    return True


def _scenario_merge_identity(graph: PersonGraph, root_id: str) -> bool:
    keeper = next(
        person.id for person in graph.people() if person.primary_given == "Jakob"
    )
    duplicate = _person(graph, "Jakob", "Steinmark", suffix="1872")
    assert duplicate.id != keeper
    # Distinct document evidence, so the merge adds a real parallel row
    # instead of dropping an exact duplicate.
    _edge(
        graph, duplicate, root_id, "parent-child",
        document_url="https://example.invalid/synthetic-scope-merge.txt",
    )
    graph._merge_identity(keeper, duplicate.id, "synthetic duplicate", [], LOG)
    assert all(person.id != duplicate.id for person in graph.people())
    # The ring did move (the duplicate was an in-scope parent, the keeper
    # already was too), so the merged identity is the ring's only member for
    # that role; against the pre-scenario ring the id set is therefore equal.
    return False


def _scenario_reassign_mismatched_spouse_edges(
    graph: PersonGraph, root_id: str,
) -> bool:
    contradicted = _person(graph, "Klara", "Tannberg", birth_place="Arzis")
    agreeing = _person(
        graph, "Klara", "Tannberg", suffix="1861", birth_place="Sarata",
    )
    assert agreeing.id != contradicted.id
    partner = _person(graph, "Emil", "Kienholz")
    graph.add_relationship(Relationship(
        type="spouse",
        person_a=contradicted.id,
        person_b=partner.id,
        confidence=0.9,
        evidence=Evidence(
            document_url=DOC_URL,
            search_name="",
            category="",
            snippet_text="synthetic candidate row",
            pattern_name="synthetic",
            candidate_person_id=contradicted.id,
            candidate_birth_place="Sarata",
        ),
    ))
    graph._reassign_mismatched_spouse_edges(VARIANTS, [], LOG)
    # The edge moved onto the one same-named identity the row agrees with.
    assert any(
        rel.type == "spouse"
        and {rel.person_a, rel.person_b} == {agreeing.id, partner.id}
        for rel in graph.relationships()
    )
    return False


def _scenario_move_family_to_identity(graph: PersonGraph, root_id: str) -> bool:
    spouse = _person(graph, "Adele", "Tannberg")
    child = _person(graph, "Emma", "Steinmark")
    target = _person(graph, "Gerda", "Winteraue")
    _edge(graph, root_id, spouse, "spouse")
    _edge(graph, root_id, child, "parent-child")
    graph._move_family_to_identity(root_id, target.id, [spouse.id], [child.id])
    return True


def _scenario_mint_adult_identity_for_family(
    graph: PersonGraph, root_id: str,
) -> bool:
    graph._mint_adult_identity_for_family(root_id)
    return False


def _scenario_split_concurrent_union_fathers(
    graph: PersonGraph, root_id: str,
) -> bool:
    """One father, two interleaved childbearing windows (M061/S02 shape)."""
    father = _person(graph, "Ludwig", "Kienholz", sex="M")
    first_wife = _person(graph, "Anna", "Kienholz", sex="F")
    second_wife = _person(graph, "Christine", "Quellmoor", sex="F")
    _edge(graph, father, first_wife, "spouse")
    _edge(graph, father, second_wife, "spouse")
    for index, year in enumerate(("1877", "1881", "1885")):
        child = _person(graph, f"Gottlieb{index}", "Kienholz", birth_year=year)
        _edge(graph, father, child, "parent-child")
        _edge(graph, first_wife, child, "parent-child")
    for index, year in enumerate(("1879", "1883", "1887")):
        child = _person(graph, f"Euphrosina{index}", "Kienholz", birth_year=year)
        _edge(graph, father, child, "parent-child")
        _edge(graph, second_wife, child, "parent-child")
    graph._split_concurrent_union_fathers(VARIANTS, [], LOG)
    # The second union moved onto a freshly minted father identity.
    assert any(
        person.primary_given == "Ludwig" and person.id != father.id
        for person in graph.people()
    )
    return False


def _scenario_mint_concurrent_union_father_identity(
    graph: PersonGraph, root_id: str,
) -> bool:
    graph._mint_concurrent_union_father_identity(root_id)
    return False


_SCENARIOS = {
    "get_or_create_person": _scenario_new_orphan,
    "withhold_relationship": _scenario_withhold_parent_edge,
    "set_generation_root": _scenario_set_generation_root,
    "add_relationship": _scenario_add_parent_edge,
    "_reattribute_spouse_cluster": _scenario_reattribute_spouse_cluster,
    "_split_off_spouse_cluster": _scenario_split_off_spouse_cluster,
    "_repoint_parent_edges": _scenario_repoint_parent_edges,
    "_merge_identity": _scenario_merge_identity,
    "_reassign_mismatched_spouse_edges": _scenario_reassign_mismatched_spouse_edges,
    "_move_family_to_identity": _scenario_move_family_to_identity,
    "_mint_adult_identity_for_family": _scenario_mint_adult_identity_for_family,
    "_split_concurrent_union_fathers": _scenario_split_concurrent_union_fathers,
    "_mint_concurrent_union_father_identity": (
        _scenario_mint_concurrent_union_father_identity
    ),
}


def test_scenario_map_covers_the_audited_mutators() -> None:
    """A new bump site added to ``graph.py`` fails here until it is classified.

    This is the re-derivation half of the obligation: the parametrized test
    below is generated from the source, so an unclassified mutator can never
    silently enter the tree (SPEC 5.2's audit method).
    """
    assert set(_SCENARIOS) == _audited_mutators()


@pytest.mark.parametrize("method", sorted(_SCENARIOS))
def test_every_public_mutator_invalidates_the_scope_memo(method: str) -> None:
    graph, people = _scope_graph()
    root_id = people["root"].id
    before = blood_scope_ids(graph, root_id)
    key_before = kinship._SCOPE_MEMO[graph][0]
    assert key_before == (root_id, graph.topology_version, graph.identity_version)

    changes_ring = _SCENARIOS[method](graph, root_id)

    after = blood_scope_ids(graph, root_id)
    key_after = kinship._SCOPE_MEMO[graph][0]
    # The recomputed answer is observed: the memo entry now carries the new
    # counter tuple, so the call above could not have been served from the
    # pre-mutation entry.
    assert key_after != key_before
    assert key_after == (root_id, graph.topology_version, graph.identity_version)
    # ... and it agrees with a fully cache-free recompute.
    assert after == _fresh_scope(graph, root_id)
    if changes_ring:
        assert after != before
    else:
        assert after == before


# ---------------------------------------------------------------------------
# 3. The set is exactly blood plus affinal plus the parents of affinal people
# ---------------------------------------------------------------------------

def test_scope_is_kinship_plus_one_hop() -> None:
    graph = PersonGraph()
    people = {
        "root": _person(graph, "Lydia", "Steinmark"),
        "father": _person(graph, "Jakob", "Steinmark"),
        "mother": _person(graph, "Anna", "Farnwald"),
        "sibling": _person(graph, "Pauline", "Steinmark"),
        "grandparent": _person(graph, "Wilhelm", "Steinmark"),
        "uncle": _person(graph, "Ludwig", "Steinmark"),
        "cousin": _person(graph, "Marta", "Steinmark"),
        "spouse": _person(graph, "Adele", "Tannberg"),
        "spouse_father": _person(graph, "Gustav", "Moosbeck"),
        "spouse_mother": _person(graph, "Sabine", "Moosbeck"),
        # Off-ring controls:
        "spouse_sibling": _person(graph, "Gerda", "Moosbeck"),
        "spouse_other_spouse": _person(graph, "Emil", "Kienholz"),
        "spouse_child": _person(graph, "Ida", "Kienholz"),
        "stepparent": _person(graph, "Klara", "Winteraue"),
        "two_marriage_hops": _person(graph, "Konrad", "Dornbrunn"),
        "disconnected": _person(graph, "Sophie", "Heidekamp"),
    }
    # Blood line: grandparent -> father -> root/sibling; grandparent -> uncle
    # -> cousin.
    _edge(graph, people["grandparent"], people["father"], "parent-child")
    _edge(graph, people["father"], people["root"], "parent-child")
    _edge(graph, people["mother"], people["root"], "parent-child")
    _edge(graph, people["father"], people["sibling"], "parent-child")
    _edge(graph, people["grandparent"], people["uncle"], "parent-child")
    _edge(graph, people["uncle"], people["cousin"], "parent-child")
    # Affinal line plus its one-hop parents and the off-ring neighbours.
    _edge(graph, people["root"], people["spouse"], "spouse")
    _edge(graph, people["spouse_father"], people["spouse"], "parent-child")
    _edge(graph, people["spouse_mother"], people["spouse"], "parent-child")
    _edge(graph, people["spouse_father"], people["spouse_sibling"], "parent-child")
    _edge(graph, people["spouse_mother"], people["spouse_sibling"], "parent-child")
    _edge(graph, people["spouse"], people["spouse_other_spouse"], "spouse")
    _edge(graph, people["spouse"], people["spouse_child"], "parent-child")
    _edge(graph, people["spouse_other_spouse"], people["spouse_child"], "parent-child")
    _edge(graph, people["spouse_father"], people["stepparent"], "spouse")
    _edge(graph, people["spouse_other_spouse"], people["two_marriage_hops"], "spouse")

    ring = blood_scope_ids(graph, people["root"].id)

    expected = {
        people[name].id
        for name in (
            # blood (including the origin as its own degree-0 relative)
            "root", "father", "mother", "sibling", "grandparent", "uncle",
            "cousin",
            # affinal: exactly one recorded spouse step from a blood person
            "spouse",
            # in-law parents: both recorded parents of the affinal person
            "spouse_father", "spouse_mother",
        )
    }
    assert ring == expected
    for name in (
        "spouse_sibling", "spouse_other_spouse", "spouse_child",
        "stepparent", "two_marriage_hops", "disconnected",
    ):
        assert people[name].id not in ring, f"{name} must stay out of the ring"
    assert blood_scope_counts(graph, people["root"].id) == (7, 1, 2, 10)


# ---------------------------------------------------------------------------
# 4. An absent root degenerates to the root alone
# ---------------------------------------------------------------------------

def test_scope_degenerate_root_is_the_root_only() -> None:
    graph, _people = _scope_graph()
    assert blood_scope_ids(graph, "P999") == frozenset({"P999"})
    assert blood_scope_counts(graph, "P999") == (1, 0, 0, 1)


# ---------------------------------------------------------------------------
# 5. Both views are pure reads
# ---------------------------------------------------------------------------

def test_scope_does_not_mutate_the_graph() -> None:
    graph, people = _scope_graph()
    root_id = people["root"].id
    topology_before = graph.topology_version
    identity_before = graph.identity_version
    edge_count_before = len(list(graph.relationships()))
    person_count_before = len(list(graph.people()))
    notes_before = {
        person.id: tuple(person.notes) for person in graph.people()
    }

    first = blood_scope_ids(graph, root_id)
    counts = blood_scope_counts(graph, root_id)
    second = blood_scope_ids(graph, root_id)

    assert first is second
    assert len(first) == counts[3]
    assert graph.topology_version == topology_before
    assert graph.identity_version == identity_before
    assert len(list(graph.relationships())) == edge_count_before
    assert len(list(graph.people())) == person_count_before
    assert {
        person.id: tuple(person.notes) for person in graph.people()
    } == notes_before


# ---------------------------------------------------------------------------
# 6. The counts view is served from the same memo entry as the set view
# ---------------------------------------------------------------------------

def test_counts_view_matches_the_set_view() -> None:
    graph, people = _scope_graph()
    root_id = people["root"].id

    blood_scope_ids(graph, root_id)
    entry_after_ids = kinship._SCOPE_MEMO[graph]
    counts = blood_scope_counts(graph, root_id)
    entry_after_counts = kinship._SCOPE_MEMO[graph]
    assert entry_after_ids is entry_after_counts, "one entry must serve both views"

    ring = entry_after_counts[1]
    blood, affinal, in_law_parents, total = counts
    assert total == len(ring)
    assert blood + affinal + in_law_parents == total

    # Still true after a mutation that moves the ring.
    _edge(graph, _person(graph, "Konrad", "Adler"), people["root"], "parent-child")
    ring = blood_scope_ids(graph, root_id)
    blood, affinal, in_law_parents, total = blood_scope_counts(graph, root_id)
    assert total == len(ring)
    assert blood + affinal + in_law_parents == total
    assert blood == 5  # root, father, mother, sibling, new parent
    assert len(kinship._SCOPE_MEMO) >= 1
