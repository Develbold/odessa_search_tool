"""End-to-end proof that the D150 stable person id survives a change of crawl
order, and so is a real cross-crawl identity rather than an in-run handle.

Runs the real ``crawl.run_crawl`` orchestrator twice over the same synthetic
fixture under two different search strategies, then compares
``PersonGraph.person_stable_id`` for every person keyed by the INV-02
name+content.  The two orders assign different ``P<n>`` handles to the same
people; the stable ids must stay byte-identical.

Offline: same monkeypatch pattern as ``tests/test_crawl_direct_first.py`` and
``tests/test_crawl_budget.py`` -- only the three transport seams are stubbed
(``crawl.discover_form``, ``crawl.search_all_categories``,
``crawl.fetch_document``); the orchestrator, extraction, merging, graph and
the stable-id accessor are the real code.

INV-05: every name is from SYNTHETIC_POOL.  Synthetic fixture family:
  Root: Otto Brenner
  Spouse: Anna Weber; children Karl Brenner, Emma Brenner
  Parents: Sterbweiderich Brenner + Marta Keller; sibling August Brenner
  Grandparents: Wilhelm Brenner + Martha Fischer
  Karl's own family: spouse Sophie Vogt, child Gustav Brenner
The Karl family document is what forces the two strategies to mint different
P<n> handles (Sophie/Gustav land at P8/P9 under BFS but P10/P11 under
direct-first, and the grandparents swap places accordingly).
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl
from odessa_tool.person_identity import stable_person_id
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

# ---------------------------------------------------------------------------
# Synthetic fixture family (all names from SYNTHETIC_POOL — INV-05)
# ---------------------------------------------------------------------------

_URL_NUCLEAR = "https://example.invalid/otto_nuclear.txt"
_URL_PARENTS = "https://example.invalid/otto_parents.txt"
_URL_GRANDPARENTS = "https://example.invalid/Sterbweiderich_grandparents.txt"
_URL_KARL = "https://example.invalid/karl_family.txt"

_TEXT_NUCLEAR = (
    "husband:   Brenner        Otto             1 Jan 1890 Arzis\n"
    "wife:      Weber          Anna             1 Jan 1892 Arzis\n"
    "children:                 Karl             1 Jan 1920 Arzis\n"
    "children:                 Emma             1 Jan 1922 Arzis\n"
)

_TEXT_PARENTS = (
    "husband:   Brenner        Sterbweiderich        1 Jan 1860 Arzis\n"
    "wife:      Keller         Marta            1 Jan 1862 Arzis\n"
    "children:                 Otto             1 Jan 1890 Arzis\n"
    "children:                 August           1 Jan 1893 Arzis\n"
)

_TEXT_GRANDPARENTS = (
    "husband:   Brenner        Wilhelm          1 Jan 1835 Arzis\n"
    "wife:      Fischer        Martha           1 Jan 1837 Arzis\n"
    "children:                 Sterbweiderich        1 Jan 1860 Arzis\n"
)

_TEXT_KARL = (
    "husband:   Brenner        Karl             1 Jan 1920 Arzis\n"
    "wife:      Vogt           Sophie           1 Jan 1922 Arzis\n"
    "children:                 Gustav           1 Jan 1945 Arzis\n"
)

_DOCS = {
    _URL_NUCLEAR: _TEXT_NUCLEAR,
    _URL_PARENTS: _TEXT_PARENTS,
    _URL_GRANDPARENTS: _TEXT_GRANDPARENTS,
    _URL_KARL: _TEXT_KARL,
}

_HITS = {
    ("Otto", "Brenner"): [
        SearchHit(document_url=_URL_NUCLEAR, snippet=_TEXT_NUCLEAR),
        SearchHit(document_url=_URL_PARENTS, snippet=_TEXT_PARENTS),
    ],
    ("Sterbweiderich", "Brenner"): [
        SearchHit(document_url=_URL_GRANDPARENTS, snippet=_TEXT_GRANDPARENTS),
    ],
    ("Karl", "Brenner"): [
        SearchHit(document_url=_URL_KARL, snippet=_TEXT_KARL),
    ],
}

_STRATEGIES = ("direct-first", "bfs")

# INV-02 name key + the person's stated vital content: the identity the stable
# id is supposed to be a pure function of.
_ContentKey = tuple[str, str, str | None, str | None, str | None, str | None]


def _content_key(person) -> _ContentKey:
    return (
        person.primary_given,
        person.primary_surname,
        person.birth_year,
        person.birth_place,
        person.death_year,
        person.death_place,
    )


def _stable_id_map(graph) -> dict[_ContentKey, str]:
    """Map every person's name+content to the graph's stable id."""
    return {_content_key(person): graph.person_stable_id(person) for person in graph.people()}


def _p_handle_map(graph) -> dict[_ContentKey, str]:
    """Map every person's name+content to the in-run P<n> handle."""
    return {_content_key(person): person.id for person in graph.people()}


def _run_crawl(strategy: str, monkeypatch, *, docs: dict[str, str] | None = None):
    """Run the real orchestrator with stubbed transport; return the graph.

    ``docs`` overrides single document texts, which drives the changed-content
    negative case below without mutating any module-level fixture state.
    """
    docs = _DOCS if docs is None else docs

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None
    ):
        return _HITS.get((given, surname), [])

    def fake_fetch_document(session, url, logger):
        return docs.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto",
        surname="Brenner",
        max_tree_search_depth=2,
        max_generations=5,
        max_requests=500,
        search_strategy=strategy,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, logging.getLogger("test_cross_strategy_stable_ids"))


# ---------------------------------------------------------------------------
# The demo: same content, two crawl orders, identical stable ids
# ---------------------------------------------------------------------------

def test_stable_ids_are_byte_identical_across_two_crawl_orders(monkeypatch):
    """Every person whose content is unchanged keeps the same stable id when
    the crawl runs under direct-first and then under BFS."""
    graphs = {strategy: _run_crawl(strategy, monkeypatch) for strategy in _STRATEGIES}
    ids = {strategy: _stable_id_map(graphs[strategy]) for strategy in _STRATEGIES}

    direct, bfs = ids["direct-first"], ids["bfs"]

    # Non-trivial fixture guard: the two runs saw the same people.
    assert direct, "crawl produced no people — fixture is broken"
    assert set(direct) == set(bfs), (
        "the two strategies must search the same people for this fixture; "
        f"direct-first only: {set(direct) - set(bfs)}, bfs only: {set(bfs) - set(direct)}"
    )
    assert len(direct) >= 10, f"fixture too sparse: only {len(direct)} people"

    # The invariant: unchanged content -> the identical cross-crawl id.
    mismatches = {
        key: (direct[key], bfs[key])
        for key in direct
        if direct[key] != bfs[key]
    }
    assert not mismatches, f"stable ids changed with crawl order: {mismatches}"


def test_stable_ids_are_identical_while_p_handles_renumber(monkeypatch):
    """The contrast the demo rests on: P<n> is an order-dependent in-run
    handle (here Sophie/Gustav and the grandparents swap P numbers), while the
    stable id does not move."""
    graphs = {strategy: _run_crawl(strategy, monkeypatch) for strategy in _STRATEGIES}
    handles = {strategy: _p_handle_map(graphs[strategy]) for strategy in _STRATEGIES}
    ids = {strategy: _stable_id_map(graphs[strategy]) for strategy in _STRATEGIES}

    assert set(handles["direct-first"]) == set(handles["bfs"])
    assert handles["direct-first"] != handles["bfs"], (
        "fixture no longer exercises renumbering; the cross-order proof needs "
        "two orders that actually mint different P<n> handles"
    )
    assert ids["direct-first"] == ids["bfs"]


# ---------------------------------------------------------------------------
# Contract cross-check: the graph accessor is the pure S03 function
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("strategy", _STRATEGIES)
def test_graph_accessor_matches_person_identity_contract(strategy, monkeypatch):
    """For every crawled person the graph accessor equals the pure contract
    function over the person's final fields, and is a 40-char lowercase sha1."""
    graph = _run_crawl(strategy, monkeypatch)
    people = list(graph.people())
    assert people, "crawl produced no people"
    for person in people:
        stable_id = graph.person_stable_id(person)
        assert stable_id == stable_person_id(
            person.primary_given,
            person.primary_surname,
            birth_year=person.birth_year,
            birth_place=person.birth_place,
            death_year=person.death_year,
            death_place=person.death_place,
        )
        assert len(stable_id) == 40
        assert stable_id == stable_id.lower()
        assert all(ch in "0123456789abcdef" for ch in stable_id)


# ---------------------------------------------------------------------------
# Negative / boundary cases (Q7)
# ---------------------------------------------------------------------------

def test_a_changed_birth_year_changes_the_stable_id_across_runs(monkeypatch):
    """The stable id is content, not a name-only key: restating one person's
    birth year must change that person's id across two otherwise identical
    runs (the same name key, different content)."""
    baseline = _run_crawl("direct-first", monkeypatch)
    baseline_ids = _stable_id_map(baseline)

    changed_docs = dict(_DOCS)
    changed_docs[_URL_NUCLEAR] = _TEXT_NUCLEAR.replace(
        "Otto             1 Jan 1890", "Otto             1 Jan 1891"
    )
    changed_docs[_URL_PARENTS] = _TEXT_PARENTS.replace(
        "Otto             1 Jan 1890", "Otto             1 Jan 1891"
    )
    changed = _run_crawl("direct-first", monkeypatch, docs=changed_docs)
    changed_ids = _stable_id_map(changed)

    otto_before = next(key for key in baseline_ids if key[:2] == ("Otto", "Brenner"))
    otto_after = next(key for key in changed_ids if key[:2] == ("Otto", "Brenner"))

    assert baseline_ids[otto_before] != changed_ids[otto_after], (
        "restating a birth year left the stable id unchanged — the id is not "
        "derived from the person's content"
    )
    # The name key is the same; only the stated date differed.
    assert otto_before[:2] == otto_after[:2]


def test_every_crawled_person_carries_a_present_stable_id(monkeypatch):
    """No crawled person is left without a cross-crawl id: the accessor is
    total over the graph (it maps absent data to a fixed "not stated" value
    rather than returning empty), and repeated calls are deterministic."""
    graph = _run_crawl("bfs", monkeypatch)
    people = list(graph.people())
    assert people, "crawl produced no people"
    for person in people:
        first = graph.person_stable_id(person)
        assert first, f"person {person.id} got an empty stable id"
        assert graph.person_stable_id(person) == first

    # Distinct people with distinct content keep distinct ids in this fixture.
    ids = [graph.person_stable_id(person) for person in people]
    assert len(set(ids)) == len(ids), "stable ids collapsed for distinct fixture people"


def test_collecting_stable_ids_does_not_mutate_p_handles(monkeypatch):
    """Reading the accessor is side-effect free: the P<n> handle set and the
    graph's next-id counter are identical before and after collecting ids."""
    graph = _run_crawl("direct-first", monkeypatch)
    handles_before = [person.id for person in graph.people()]
    next_id_before = graph._next_id

    for person in graph.people():
        graph.person_stable_id(person)

    assert [person.id for person in graph.people()] == handles_before
    assert graph._next_id == next_id_before
