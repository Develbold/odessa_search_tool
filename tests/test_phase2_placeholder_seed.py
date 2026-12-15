"""M071/S05/T03: the ancestors-first phase-2 sweep must never re-mint a bare
placeholder person at queue pop.

T01 (D220) gave a partially-named family-sheet row a name-independent row
anchor, which makes the placeholder children of a discovered family
parent-child-reachable descendants of the discovered grandparents.  Under the
default ``ancestors-first`` strategy the M027/S02 downward sweep then seeded
those children BY FILED NAME ONLY -- ``('', 'Kessler', 1)`` -- and the queue
pop re-resolved that name with ``get_or_create_person`` without anchor or
suffix.  A given-less key never enters the identity name index (D-08), so the
pop minted a fresh bare Person (no birth data, no edges, no anchor) that
reached ``graph.people()`` exports, and the seeded search ran under a
surname-only phrase.

The fix refuses a non-matchable identity at the name-keyed ENQUEUE gate
(``crawl._identity_gate_allows``): the phase-2 seeder skips it, and the
parent-child fact loop never enqueues it.  That second site matters because
the same ghost is reachable at ``max_tree_search_depth >= 1`` through the
ordinary hop gate under EVERY strategy, not just through the sweep.

These tests pin:

* the measured repro (ancestors-first, depth 0: no 7th bare person, the three
  anchored partial identities and their parents intact);
* the seeder's contract at unit granularity (named descendants still seeded,
  non-matchable descendants refused and counted);
* the named-descendant eligibility expansion still reaching a grandchild at
  depth 0;
* the deeper-hop-gate path staying clean under all three strategies;
* no search ever running under a one-part name;
* direct-first/bfs parity on the same document;
* the one-line phase-2 observability summary.

INV-05: every name is SYNTHETIC_POOL vocabulary (Kessler / Wilhelm / Georg /
Christine / Bergholz / Katharina / Emma) and the placeholder token is the
engine's own "Unknown"; places are the fixtures' Arzis.  Synthetic fixtures
only, no real family data.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship, SearchHit
from odessa_tool.normalization import load_variant_table, person_identity_key
from odessa_tool.search_order import SearchQueue

_LOG = logging.getLogger("test_phase2_placeholder_seed")

_URL = "https://example.invalid/phase2_placeholder_seed.txt"
_ROOT = ("Wilhelm", "Kessler")
_PARTIAL_SURNAME = "Kessler"

# The assessment's repro shape: a named couple, a surname-only wife, two
# placeholder children, and fully-named grandparent rows.  Only the
# grandparents make the placeholder children phase-2 descendants.
_TEXT = (
    "husband:   Kessler         Wilhelm          1865 Arzis\n"
    "wife:      Kessler         ?                1870 Arzis\n"
    "children:  Unknown         1898 Arzis\n"
    "           Unknown         1902 Arzis\n"
    "father:    Kessler         Georg            1840 Arzis\n"
    "mother:    Bergholz        Christine        1844 Arzis\n"
)

# The same shape with a NAMED child: the eligibility expansion the sweep
# exists for must still reach it.
_TEXT_NAMED_CHILD = (
    "husband:   Kessler         Wilhelm          1865 Arzis\n"
    "wife:      Kessler         Katharina        1870 Arzis\n"
    "children:  Emma             1898 Arzis\n"
    "father:    Kessler         Georg            1840 Arzis\n"
    "mother:    Bergholz        Christine        1844 Arzis\n"
)

_STRATEGIES = ("ancestors-first", "direct-first", "bfs")


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


def _run_crawl(
    monkeypatch,
    *,
    strategy: str = "ancestors-first",
    max_tree_search_depth: int = 0,
    text: str = _TEXT,
) -> tuple[PersonGraph, list[tuple[str, str]]]:
    """Run the real orchestrator over stubbed transport.

    Returns the finished graph and the ordered (given, surname) searches it
    performed.
    """
    searched: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None
    ):
        searched.append((g, s))
        if (g, s) == _ROOT:
            return [SearchHit(document_url=_URL, snippet=text)]
        return []

    def fake_fetch_document(session, doc_url, logger):
        return text if doc_url == _URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=_ROOT[0],
        surname=_ROOT[1],
        max_tree_search_depth=max_tree_search_depth,
        max_requests=40,
        search_strategy=strategy,
        contact="test@example.invalid",
        # Orthogonal eligibility axis: the pop-time bare-entry mirror is a
        # defence against a rogue enqueue site, so it must be tested with the
        # pre-gate queue (under the gate the same entry is refused by the
        # predicate before the mirror runs).
        blood_eligibility_gate=False,
    )
    return crawl.run_crawl(config, _LOG), searched


def _given_less(graph: PersonGraph) -> list:
    return [
        p for p in graph.people()
        if not p.primary_given and p.primary_surname == _PARTIAL_SURNAME
    ]


def _bare_ghosts(graph: PersonGraph) -> list:
    """Given-less people with no birth data and no edge at all: exactly the
    node the pop-time re-mint produced (never a source-row identity)."""
    return [
        p for p in _given_less(graph)
        if not p.birth_year
        and not p.birth_place
        and not graph.parents_of(p.id)
        and not graph.children_of(p.id)
    ]


def _anchor(child_id: str, ordinal: int) -> str:
    return f"{_URL}#family-sheet:0:{ordinal}"


def _parent_edge(parent_id: str, child_id: str, tag: str) -> Relationship:
    return Relationship(
        type="parent-child",
        person_a=parent_id,
        person_b=child_id,
        confidence=1.0,
        evidence=Evidence(
            document_url=_URL,
            search_name="synthetic fixture",
            category="",
            snippet_text="",
            pattern_name=tag,
        ),
    )


# ---------------------------------------------------------------------------
# The measured repro: no bare placeholder under ancestors-first
# ---------------------------------------------------------------------------


def test_ancestors_first_phase2_mints_no_bare_placeholder(monkeypatch):
    graph, _ = _run_crawl(monkeypatch, strategy="ancestors-first", max_tree_search_depth=0)

    people = list(graph.people())
    # The source rows only: named couple + two grandparents + wife + 2 children.
    assert len(people) == 6, [
        (p.id, p.primary_given, p.primary_surname, p.birth_year) for p in people
    ]
    assert _bare_ghosts(graph) == [], [
        (p.id, p.primary_given, p.primary_surname) for p in _bare_ghosts(graph)
    ]

    partials = _given_less(graph)
    assert len(partials) == 3
    wife = next(p for p in partials if p.sex == "F")
    children = [p for p in partials if p.sex != "F"]
    assert {p.birth_year for p in children} == {"1898", "1902"}
    assert len(graph.children_of(wife.id)) == 2
    for child in children:
        # Both edges intact: the T01 contract is untouched by the gate.
        assert len(graph.parents_of(child.id)) == 2
    assert wife.id in graph.parents_of(children[0].id)


def test_every_given_less_person_is_a_source_row_identity(monkeypatch):
    """With the gate in place the only given-less people are the anchored
    source rows T01 minted -- there is no unanchored placeholder left."""
    graph, _ = _run_crawl(monkeypatch, strategy="ancestors-first", max_tree_search_depth=0)

    anchored_ids = set(graph._identity_anchor_index.values())
    for person in _given_less(graph):
        assert person.id in anchored_ids, (
            f"{person.id} is given-less but carries no source-row anchor: "
            f"{sorted(graph._identity_anchor_index)}"
        )


# ---------------------------------------------------------------------------
# Seeder contract at unit granularity
# ---------------------------------------------------------------------------


def test_seeder_skips_non_matchable_descendants_and_keeps_named_ones():
    graph = PersonGraph()
    table = load_variant_table()
    root = graph.get_or_create_person(*_ROOT, table, 0)
    graph.set_generation_root(root.id)

    grandparent = graph.get_or_create_person("Georg", "Kessler", table, 1)
    graph.add_relationship(_parent_edge(grandparent.id, root.id, "unit_parent"))
    graph.direct_ancestors.add(grandparent.id)

    placeholder = graph.get_or_create_person(
        "", _PARTIAL_SURNAME, table, 1, identity_anchor=_anchor(root.id, 2),
    )
    graph.add_relationship(_parent_edge(root.id, placeholder.id, "unit_placeholder_child"))

    named = graph.get_or_create_person("Emma", "Kessler", table, 1)
    graph.add_relationship(_parent_edge(root.id, named.id, "unit_named_child"))

    graph.activate_phase2()
    assert graph.is_phase2_descendant(placeholder.id)
    assert graph.is_phase2_descendant(named.id)

    queue = SearchQueue(graph, "ancestors-first")
    seeded, skipped = crawl._seed_phase2_descendants(graph, queue, table, set())

    entries = list(queue)
    assert skipped == 1, "the one given-less descendant must be refused"
    assert seeded == len(entries)
    # Every seeded entry is a searchable full name.
    assert all(given and surname for given, surname, _ in entries), entries
    assert ("Emma", "Kessler") in {(given, surname) for given, surname, _ in entries}
    assert "" not in {given for given, _, _ in entries}
    # The anchored placeholder itself is untouched: still one node, still its
    # anchor, still edge-connected.
    kept = graph.get_person(placeholder.id)
    assert kept.primary_given == ""
    assert graph._identity_anchor_index[_anchor(root.id, 2)] == placeholder.id
    assert root.id in graph.parents_of(placeholder.id)


def test_identity_gate_uses_the_d08_predicate():
    table = load_variant_table()
    assert crawl._identity_gate_allows(person_identity_key("Wilhelm", "Kessler", table))
    assert not crawl._identity_gate_allows(person_identity_key("", "Kessler", table))
    assert not crawl._identity_gate_allows(person_identity_key("Katharina", "", table))
    assert not crawl._identity_gate_allows(person_identity_key("", "", table))


# ---------------------------------------------------------------------------
# The sweep's documented eligibility expansion survives for NAMED descendants
# ---------------------------------------------------------------------------


def test_named_grandchild_is_still_reached_by_the_phase2_sweep(monkeypatch):
    """At depth 0 the hop gate enqueues nobody but the root; only the phase-2
    downward sweep can reach the named child, and it must."""
    graph, searched = _run_crawl(
        monkeypatch, strategy="ancestors-first", max_tree_search_depth=0,
        text=_TEXT_NAMED_CHILD,
    )
    assert graph._phase2_active
    assert ("Emma", "Kessler") in searched, searched
    assert any(
        (p.primary_given, p.primary_surname) == ("Emma", "Kessler")
        for p in graph.people()
    )


# ---------------------------------------------------------------------------
# The deeper-hop-gate path: no bare enqueue under any strategy
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("max_tree_search_depth", [1, 2])
@pytest.mark.parametrize("strategy", _STRATEGIES)
def test_deep_hop_gate_never_enqueues_a_bare_placeholder(
    monkeypatch, strategy, max_tree_search_depth,
):
    """At depth >= 1 the ordinary hop gate admits a placeholder child under
    every strategy; the identity gate must still refuse the entry, so no
    ghost is minted and no one-part search is run."""
    graph, searched = _run_crawl(
        monkeypatch, strategy=strategy, max_tree_search_depth=max_tree_search_depth,
    )
    assert _bare_ghosts(graph) == [], [
        (p.id, p.primary_given, p.primary_surname) for p in _bare_ghosts(graph)
    ]
    assert all(given and surname for given, surname in searched), searched
    assert all(given or surname for given, surname in searched)


# ---------------------------------------------------------------------------
# Strategy parity on this document
# ---------------------------------------------------------------------------


def test_all_three_strategies_agree_on_the_anchored_people(monkeypatch):
    """direct-first and bfs stay rollbacks: on this document the three
    strategies search the same people and reach the same anchored graph."""
    runs = {}
    for strategy in _STRATEGIES:
        graph, searched = _run_crawl(
            monkeypatch, strategy=strategy, max_tree_search_depth=0,
        )
        runs[strategy] = (graph, searched)

    shapes = {
        strategy: sorted(
            (p.primary_given, p.primary_surname, p.birth_year) for p in graph.people()
        )
        for strategy, (graph, _) in runs.items()
    }
    assert shapes["ancestors-first"] == shapes["direct-first"]
    assert shapes["ancestors-first"] == shapes["bfs"]
    assert len(shapes["ancestors-first"]) == 6

    searched_sets = {strategy: set(searched) for strategy, (_, searched) in runs.items()}
    assert searched_sets["ancestors-first"] == searched_sets["direct-first"]
    assert searched_sets["ancestors-first"] == searched_sets["bfs"]


def test_placeholder_search_is_never_attempted(monkeypatch):
    graph, searched = _run_crawl(monkeypatch, strategy="ancestors-first")
    assert ("", _PARTIAL_SURNAME) not in searched
    assert not [call for call in searched if "" in call], searched


# ---------------------------------------------------------------------------
# Observability: one line reporting the sweep's shape
# ---------------------------------------------------------------------------


def test_phase2_summary_reports_the_skipped_placeholder_count(monkeypatch, caplog):
    with caplog.at_level(logging.INFO, logger="test_phase2_placeholder_seed"):
        _run_crawl(monkeypatch, strategy="ancestors-first", max_tree_search_depth=0)

    phase2_lines = [
        record.getMessage() for record in caplog.records
        if "Phase 2 (ancestors-first)" in record.getMessage()
    ]
    assert len(phase2_lines) == 1, phase2_lines
    line = phase2_lines[0]
    # The two placeholder children are the non-matchable descendants; the
    # named couple and grandparents are not descendants at all.
    assert "2 partially-named descendant(s) skipped" in line, line
    assert "D-08" in line


# ---------------------------------------------------------------------------
# Negative surface: the pop itself refuses a poisoned entry (Q7)
# ---------------------------------------------------------------------------


def test_pop_refuses_a_bare_entry_without_minting_a_person(monkeypatch, caplog):
    """Defence in depth: even if a future enqueue site forgets the gate, the
    pop must drop the one-part entry instead of minting a bare placeholder,
    and it must say so."""
    real_seeder = crawl._seed_phase2_descendants

    def seeder_that_forgets_the_gate(graph, queue, variant_table, visited):
        seeded, skipped = real_seeder(graph, queue, variant_table, visited)
        # Simulate the pre-fix sweep entry for a placeholder child.
        queue.append(("", _PARTIAL_SURNAME, 1))
        return seeded, skipped

    monkeypatch.setattr(crawl, "_seed_phase2_descendants", seeder_that_forgets_the_gate)

    with caplog.at_level(logging.WARNING, logger="test_phase2_placeholder_seed"):
        graph, searched = _run_crawl(
            monkeypatch, strategy="ancestors-first", max_tree_search_depth=0,
        )

    assert _bare_ghosts(graph) == [], [
        (p.id, p.primary_given, p.primary_surname) for p in _bare_ghosts(graph)
    ]
    assert ("", _PARTIAL_SURNAME) not in searched
    drop_lines = [
        record.getMessage() for record in caplog.records
        if "action=drop reason=non-matchable" in record.getMessage()
    ]
    assert len(drop_lines) == 1, drop_lines
    # Name-free diagnostic: the structured line carries the depth, never a name.
    assert "depth=1" in drop_lines[0]
    assert _PARTIAL_SURNAME not in drop_lines[0]
