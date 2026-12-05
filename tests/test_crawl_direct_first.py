"""Acceptance battery for tiered search ordering over the real crawl.run_crawl
orchestrator.

Covers:
  - Tier ordering: ancestors before descendants, direct-line before collateral
  - Re-promotion ordering: ancestor discovered late still beats earlier-enqueued collateral
  - Strategy-identical eligibility: same people searched with both strategies
  - BFS preserves prior FIFO order
  - Negative / failure-mode cases (Q7)

Stays offline using the same monkeypatch pattern as tests/test_crawl_budget.py:
  monkeypatch.setattr(crawl, "discover_form", ...)
  monkeypatch.setattr(crawl, "search_all_categories", ...)
  monkeypatch.setattr(crawl, "fetch_document", ...)

INV-05: all names are from SYNTHETIC_POOL (scan_personal_data.py) — no real
personal data.  Synthetic fixture family:
  Root: Otto Brenner
  Ancestors (depth 1): Friedrich Brenner (father), Marta Keller (mother)
  Ancestors (depth 2): Wilhelm Brenner (grandfather), Martha Fischer (grandmother)
  Descendants: Karl Brenner (son), Emma Brenner (daughter)
  Collateral: August Brenner (sibling), Anna Weber (spouse)
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.http_client import RequestBudgetExceeded
from odessa_tool.models import SearchHit

# ---------------------------------------------------------------------------
# Synthetic fixture family (all names from SYNTHETIC_POOL — INV-05)
# ---------------------------------------------------------------------------

_URL_NUCLEAR = "https://example.invalid/otto_nuclear.txt"
_URL_PARENTS = "https://example.invalid/otto_parents.txt"
_URL_GRANDPARENTS = "https://example.invalid/friedrich_grandparents.txt"

# Otto as husband; reveals wife (collateral) and children (descendants).
_TEXT_NUCLEAR = (
    "husband:   Brenner        Otto             1 Jan 1890 Arzis\n"
    "wife:      Weber          Anna             1 Jan 1892 Arzis\n"
    "children:                 Karl             1 Jan 1920 Arzis\n"
    "children:                 Emma             1 Jan 1922 Arzis\n"
)

# Otto as child of Friedrich/Marta; reveals parents (ancestors) and sibling August.
_TEXT_PARENTS = (
    "husband:   Brenner        Friedrich        1 Jan 1860 Arzis\n"
    "wife:      Keller         Marta            1 Jan 1862 Arzis\n"
    "children:                 Otto             1 Jan 1890 Arzis\n"
    "children:                 August           1 Jan 1893 Arzis\n"
)

# Friedrich as child of Wilhelm/Martha; reveals grandparents.
_TEXT_GRANDPARENTS = (
    "husband:   Brenner        Wilhelm          1 Jan 1835 Arzis\n"
    "wife:      Fischer        Martha           1 Jan 1837 Arzis\n"
    "children:                 Friedrich        1 Jan 1860 Arzis\n"
)

_KNOWN_ANCESTORS = {"Friedrich", "Marta", "Wilhelm", "Martha"}
_KNOWN_DESCENDANTS = {"Karl", "Emma"}
_KNOWN_COLLATERAL = {"August", "Anna"}
_ALL_RELATIVES = _KNOWN_ANCESTORS | _KNOWN_DESCENDANTS | _KNOWN_COLLATERAL


def _make_stubs(
    hits_for_otto: list[SearchHit],
    hits_for_friedrich: list[SearchHit] | None = None,
    *,
    extra_hits: dict[tuple[str, str], list[SearchHit]] | None = None,
):
    """Return (fake_discover_form, fake_search_all_categories, fake_fetch_document).

    hits_for_otto and hits_for_friedrich are per-person hit lists.  All
    other people return no hits.  extra_hits overrides specific (given, surname) pairs.
    """
    docs: dict[str, str] = {
        _URL_NUCLEAR: _TEXT_NUCLEAR,
        _URL_PARENTS: _TEXT_PARENTS,
        _URL_GRANDPARENTS: _TEXT_GRANDPARENTS,
        # M078/S02: Karl's own-family sheet is fetched as full text too;
        # a snippet-only hit mints no relationship edge, so the phase-2
        # sweep would never see the grandchild it discovers here.
        _URL_KARL_FAMILY: _TEXT_KARL_FAMILY,
    }

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None
    ):
        key = (given, surname)
        if extra_hits and key in extra_hits:
            return extra_hits[key]
        if key == ("Otto", "Brenner"):
            return hits_for_otto
        if hits_for_friedrich is not None and key == ("Friedrich", "Brenner"):
            return hits_for_friedrich
        return []

    def fake_fetch_document(session, url, logger):
        return docs.get(url, "")

    return fake_discover_form, fake_search_all_categories, fake_fetch_document


def _config(
    *,
    max_tree_search_depth: int = 2,
    max_requests: int = 500,
    strategy: str = "direct-first",
) -> CrawlConfig:
    return CrawlConfig(
        given_name="Otto",
        surname="Brenner",
        max_tree_search_depth=max_tree_search_depth,
        max_generations=5,
        max_requests=max_requests,
        search_strategy=strategy,
        contact="test@example.invalid",
    )


def _run(config, stubs, monkeypatch) -> list[tuple[str, str]]:
    """Run the crawl with stubs, return ordered list of (given, surname) searched."""
    fake_discover, fake_search, fake_fetch = stubs
    monkeypatch.setattr(crawl, "discover_form", fake_discover)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    search_calls: list[tuple[str, str]] = []

    def recording_search(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        search_calls.append((given, surname))
        return fake_search(session, form_config, given, surname, logger, village_filter, max_hits, state)

    monkeypatch.setattr(crawl, "search_all_categories", recording_search)
    logger = logging.getLogger("test_crawl_direct_first")
    crawl.run_crawl(config, logger)
    return search_calls


# ---------------------------------------------------------------------------
# Tier ordering: ancestors → descendants → collateral
# ---------------------------------------------------------------------------

def test_ancestors_searched_before_descendants_and_collateral(monkeypatch):
    """With a budget that admits all three tiers, every ancestor identity appears
    in the search-call sequence before any descendant, and every direct-line
    identity before any collateral.

    Assertion: positions in the recorded sequence, not an exact hardcoded list.
    """
    hits_for_otto = [
        SearchHit(document_url=_URL_NUCLEAR, snippet=_TEXT_NUCLEAR),
        SearchHit(document_url=_URL_PARENTS, snippet=_TEXT_PARENTS),
    ]
    hits_for_friedrich = [
        SearchHit(document_url=_URL_GRANDPARENTS, snippet=_TEXT_GRANDPARENTS),
    ]
    stubs = _make_stubs(hits_for_otto, hits_for_friedrich)
    calls = _run(_config(max_tree_search_depth=2), stubs, monkeypatch)

    given_names = [g for g, _ in calls]

    # All expected relatives must be searched (non-trivial fixture guard)
    assert _ALL_RELATIVES.issubset(set(given_names)), (
        f"Not all relatives searched. Missing: {_ALL_RELATIVES - set(given_names)}"
    )
    assert len(_ALL_RELATIVES) > 2, "fixture must span at least two tiers"

    # Every ancestor is searched before every descendant
    ancestor_positions = [i for i, g in enumerate(given_names) if g in _KNOWN_ANCESTORS]
    descendant_positions = [i for i, g in enumerate(given_names) if g in _KNOWN_DESCENDANTS]
    assert ancestor_positions, "no ancestor searches recorded"
    assert descendant_positions, "no descendant searches recorded"
    assert max(ancestor_positions) < min(descendant_positions), (
        "at least one ancestor was searched after a descendant: "
        f"ancestors@{ancestor_positions}, descendants@{descendant_positions}"
    )

    # Every direct-line person (ancestor or descendant) is searched before every collateral
    direct_positions = ancestor_positions + descendant_positions
    collateral_positions = [i for i, g in enumerate(given_names) if g in _KNOWN_COLLATERAL]
    assert collateral_positions, "no collateral searches recorded"
    assert max(direct_positions) < min(collateral_positions), (
        "at least one direct-line person was searched after a collateral: "
        f"direct@{direct_positions}, collateral@{collateral_positions}"
    )


# ---------------------------------------------------------------------------
# Re-promotion: late-discovered ancestor beats earlier-enqueued collateral
# ---------------------------------------------------------------------------

def test_late_discovered_ancestor_searched_before_earlier_queued_collateral(monkeypatch):
    """The ancestor Friedrich is discovered in Hit 2 of Otto's search, meaning
    Anna and Karl/Emma (collateral/descendants from Hit 1) are enqueued
    before Friedrich.  In direct-first mode Friedrich must still be searched
    before Anna (earlier-enqueued collateral).

    This tests the pop-time re-classification guarantee: ordering is decided
    at pop time, not arrival time, so a late-discovered ancestor preempts
    all earlier-queued collateral entries.
    """
    # Hit ordering: nuclear first (enqueues Anna/Karl/Emma), parents second
    # (enqueues Friedrich/Marta/August).  Anna is enqueued before Friedrich.
    hits_for_otto = [
        SearchHit(document_url=_URL_NUCLEAR, snippet=_TEXT_NUCLEAR),
        SearchHit(document_url=_URL_PARENTS, snippet=_TEXT_PARENTS),
    ]
    stubs = _make_stubs(hits_for_otto, hits_for_friedrich=[])
    calls = _run(_config(max_tree_search_depth=1), stubs, monkeypatch)

    given_names = [g for g, _ in calls]
    assert "Friedrich" in given_names, "Friedrich (ancestor) must be searched"
    assert "Anna" in given_names, "Anna (collateral) must be searched"

    friedrich_pos = given_names.index("Friedrich")
    anna_pos = given_names.index("Anna")
    assert friedrich_pos < anna_pos, (
        f"Friedrich (ancestor, enqueued late) must be searched before Anna "
        f"(collateral, enqueued first). "
        f"Got Friedrich@{friedrich_pos}, Anna@{anna_pos} in: {given_names}"
    )


def test_late_discovered_ancestor_log_promotion(monkeypatch, caplog):
    """When the crawl re-classifies an entry at pop time, it logs a re-promotion
    message.  This test verifies no error is raised during the ordering and the
    ancestor-before-collateral ordering holds; the log line is advisory.
    """
    hits_for_otto = [
        SearchHit(document_url=_URL_NUCLEAR, snippet=_TEXT_NUCLEAR),
        SearchHit(document_url=_URL_PARENTS, snippet=_TEXT_PARENTS),
    ]
    stubs = _make_stubs(hits_for_otto, hits_for_friedrich=[])
    with caplog.at_level(logging.INFO, logger="test_crawl_direct_first"):
        calls = _run(_config(max_tree_search_depth=1), stubs, monkeypatch)

    given_names = [g for g, _ in calls]
    assert given_names.index("Friedrich") < given_names.index("Anna")


# ---------------------------------------------------------------------------
# Strategy-identical eligibility
# ---------------------------------------------------------------------------

def test_strategy_identical_eligibility(monkeypatch):
    """The set of people searched is identical between direct-first and bfs;
    only the sequence differs.  Guards against one strategy silently skipping
    people the other would find.

    ancestors-first is an eligibility EXPANSION, not a pure re-ordering: at
    the same depth gate it climbs to older ancestors beyond the
    max_tree_search_depth hop gate, so it searches a strict superset of the
    direct-first set (D126).
    """
    hits_for_otto = [
        SearchHit(document_url=_URL_NUCLEAR, snippet=_TEXT_NUCLEAR),
        SearchHit(document_url=_URL_PARENTS, snippet=_TEXT_PARENTS),
    ]
    hits_for_friedrich = [
        SearchHit(document_url=_URL_GRANDPARENTS, snippet=_TEXT_GRANDPARENTS),
    ]

    searched: dict[str, list[tuple[str, str]]] = {}
    for strategy in ("direct-first", "bfs"):
        stubs = _make_stubs(hits_for_otto, hits_for_friedrich)
        calls = _run(_config(max_tree_search_depth=2, strategy=strategy), stubs, monkeypatch)
        searched[strategy] = calls

    df_set = set(searched["direct-first"])
    bfs_set = set(searched["bfs"])

    assert df_set == bfs_set, (
        f"Eligibility differs between strategies. "
        f"direct-first only: {df_set - bfs_set}, bfs only: {bfs_set - df_set}"
    )
    # Non-trivial: more than two people, spanning at least two tiers
    all_given = {g for g, _ in df_set}
    tiers_present = sum([
        bool(_KNOWN_ANCESTORS & all_given),
        bool(_KNOWN_DESCENDANTS & all_given),
        bool(_KNOWN_COLLATERAL & all_given),
    ])
    assert tiers_present >= 2, (
        f"Fixture covers fewer than 2 tiers; strengthen the fixture. Found: {all_given}"
    )
    assert len(df_set) > 2, f"Only {len(df_set)} people searched — fixture is too sparse"

    # Sequences must differ (ordering genuinely changes)
    assert searched["direct-first"] != searched["bfs"], (
        "direct-first and bfs produced identical search order — "
        "one of them is not working correctly"
    )

    # ancestors-first is an eligibility EXPANSION (D126): at the same depth
    # gate it climbs to older ancestors beyond the hop gate, so it searches a
    # strict superset of the direct-first set.
    df1_calls = _run(
        _config(max_tree_search_depth=1, strategy="direct-first"),
        _make_stubs(hits_for_otto, hits_for_friedrich),
        monkeypatch,
    )
    af1_calls = _run(
        _config(max_tree_search_depth=1, strategy="ancestors-first"),
        _make_stubs(hits_for_otto, hits_for_friedrich),
        monkeypatch,
    )
    df1_set = set(df1_calls)
    af1_set = set(af1_calls)
    assert df1_set < af1_set, (
        "ancestors-first must be an eligibility EXPANSION over direct-first "
        f"(a strict superset) at the same depth gate: "
        f"direct-first-only={sorted(df1_set - af1_set)}, "
        f"ancestors-first-only={sorted(af1_set - df1_set)}"
    )


# ---------------------------------------------------------------------------
# BFS is plain FIFO order
# ---------------------------------------------------------------------------

def test_bfs_search_order_is_fifo(monkeypatch):
    """BFS strategy produces arrival (FIFO) order for the fixture.

    With BFS, the search-call sequence matches the enqueue order:
    Otto → Karl, Emma, Anna (from Hit 1) → Friedrich, Marta, August (from Hit 2)
    → Wilhelm, Martha (from Friedrich's search).
    """
    hits_for_otto = [
        SearchHit(document_url=_URL_NUCLEAR, snippet=_TEXT_NUCLEAR),
        SearchHit(document_url=_URL_PARENTS, snippet=_TEXT_PARENTS),
    ]
    hits_for_friedrich = [
        SearchHit(document_url=_URL_GRANDPARENTS, snippet=_TEXT_GRANDPARENTS),
    ]
    stubs = _make_stubs(hits_for_otto, hits_for_friedrich)
    calls = _run(_config(max_tree_search_depth=2, strategy="bfs"), stubs, monkeypatch)
    given_names = [g for g, _ in calls]

    assert given_names[0] == "Otto"

    # Depth-1 Hit-1 arrivals come before depth-1 Hit-2 arrivals in BFS
    depth1_hit1 = ["Karl", "Emma", "Anna"]   # from nuclear doc
    depth1_hit2 = ["Friedrich", "Marta", "August"]  # from parents doc
    for h1 in depth1_hit1:
        if h1 not in given_names:
            continue
        for h2 in depth1_hit2:
            if h2 not in given_names:
                continue
            assert given_names.index(h1) < given_names.index(h2), (
                f"BFS: {h1!r} (Hit-1 arrival) must precede {h2!r} (Hit-2 arrival). "
                f"Order: {given_names}"
            )

    # All depth-1 people appear before depth-2 people in BFS
    depth2_names = {"Wilhelm", "Martha"}
    if depth2_names.issubset(set(given_names)):
        d2_min_pos = min(given_names.index(n) for n in depth2_names)
        d1_all = depth1_hit1 + depth1_hit2
        d1_max_pos = max((given_names.index(n) for n in d1_all if n in given_names), default=-1)
        assert d1_max_pos < d2_min_pos, (
            f"BFS: all depth-1 people must be searched before depth-2. "
            f"d1_max@{d1_max_pos}, d2_min@{d2_min_pos}, order={given_names}"
        )


# ---------------------------------------------------------------------------
# Negative / failure-mode tests (Q7)
# ---------------------------------------------------------------------------

def test_solo_root_no_relatives_completes_without_error(monkeypatch):
    """A root with no relatives at all completes without raising and searches
    exactly the root person.
    """
    stubs = _make_stubs(hits_for_otto=[])
    calls = _run(_config(), stubs, monkeypatch)
    assert calls == [("Otto", "Brenner")], (
        f"Expected only the root to be searched, got: {calls}"
    )


def test_unconnected_person_is_still_searched_not_dropped(monkeypatch):
    """A person who stays collateral for the whole run is searched, not dropped.
    Dropping any person would silently discard potentially relevant records.

    Sophie Vogt is discovered via a lateral edge (spouse of Karl, Otto's son).
    She has no documents and remains collateral.  She must appear in the
    search-call list, searched after all direct-line people.
    """
    _URL_KARL = "https://example.invalid/karl_family.txt"
    _TEXT_KARL = (
        "husband:   Brenner        Karl             1 Jan 1920 Arzis\n"
        "wife:      Vogt           Sophie           1 Jan 1922 Arzis\n"
    )

    extra: dict[tuple[str, str], list[SearchHit]] = {
        ("Otto", "Brenner"): [SearchHit(document_url=_URL_NUCLEAR, snippet=_TEXT_NUCLEAR)],
        ("Karl", "Brenner"): [SearchHit(document_url=_URL_KARL, snippet=_TEXT_KARL)],
    }

    def fake_discover(session, logger):
        return {}

    def fake_search(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        return extra.get((given, surname), [])

    def fake_fetch(session, url, logger):
        return {_URL_NUCLEAR: _TEXT_NUCLEAR, _URL_KARL: _TEXT_KARL}.get(url, "")

    search_calls: list[tuple[str, str]] = []

    def recording_search(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        search_calls.append((given, surname))
        return fake_search(session, form_config, given, surname, logger, village_filter, max_hits, state)

    monkeypatch.setattr(crawl, "discover_form", fake_discover)
    monkeypatch.setattr(crawl, "search_all_categories", recording_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    config = _config(max_tree_search_depth=2)
    logger = logging.getLogger("test_crawl_direct_first")
    crawl.run_crawl(config, logger)

    searched_given = {g for g, _ in search_calls}
    assert "Sophie" in searched_given, (
        f"Sophie Vogt (collateral spouse) was dropped from the crawl. "
        f"Searched: {searched_given}"
    )
    # Karl is descendant of Otto; Sophie is collateral — Karl must come first
    given_names = [g for g, _ in search_calls]
    assert given_names.index("Karl") < given_names.index("Sophie"), (
        "Karl (descendant) must be searched before Sophie (collateral spouse)"
    )


def test_tight_budget_direct_first_finishes_current_person_before_stopping(monkeypatch):
    """Under a tight max_requests, direct-first still honours INV-04: the
    person being searched when the budget runs out is finished before the
    crawl stops.  No new person is started after the budget is exceeded.

    Mirrors tests/test_crawl_budget.py but on the direct-first path.
    """
    _DOC_URL = "https://example.invalid/otto_tight.txt"
    _TEXT_TIGHT = (
        "husband:   Brenner        Otto             1 Jan 1890 Arzis\n"
        "wife:      Weber          Anna             1 Jan 1892 Arzis\n"
        "children:                 Karl             1 Jan 1920 Arzis\n"
    )
    search_calls: list[tuple[str, str]] = []

    def fake_discover(session, logger):
        return {}

    def fake_search_budget(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        search_calls.append((given, surname))
        if (given, surname) == ("Otto", "Brenner"):
            if not session.allow_over_budget:
                raise RequestBudgetExceeded("budget hit mid-search")
            return [SearchHit(document_url=_DOC_URL, snippet=_TEXT_TIGHT)]
        return []

    def fake_fetch(session, url, logger):
        return _TEXT_TIGHT if url == _DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_budget)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    config = CrawlConfig(
        given_name="Otto",
        surname="Brenner",
        max_tree_search_depth=2,
        max_requests=1,
        search_strategy="direct-first",
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_direct_first")
    graph = crawl.run_crawl(config, logger)

    # Otto's search was finished (family fully discovered)
    people_by_given = {p.primary_given: p for p in graph.people()}
    assert "Anna" in people_by_given
    assert "Karl" in people_by_given

    # No new person started after budget was exceeded
    assert set(search_calls) == {("Otto", "Brenner")}, (
        f"New searches started after budget exceeded: "
        f"{set(search_calls) - {('Otto', 'Brenner')}}"
    )


# ---------------------------------------------------------------------------
# ancestors-first phase-1 (M027/S01): ancestor climb beyond the hop gate
# ---------------------------------------------------------------------------

def _run_graph(config, stubs, monkeypatch):
    """Run the crawl with stubs; return (ordered_search_calls, graph)."""
    fake_discover, fake_search, fake_fetch = stubs
    monkeypatch.setattr(crawl, "discover_form", fake_discover)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    search_calls: list[tuple[str, str]] = []

    def recording_search(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        search_calls.append((given, surname))
        return fake_search(session, form_config, given, surname, logger, village_filter, max_hits, state)

    monkeypatch.setattr(crawl, "search_all_categories", recording_search)
    logger = logging.getLogger("test_crawl_direct_first")
    graph = crawl.run_crawl(config, logger)
    return search_calls, graph


def _full_fixture_hits():
    """Otto's nuclear + parents sheets, and Friedrich's grandparents sheet."""
    hits_for_otto = [
        SearchHit(document_url=_URL_NUCLEAR, snippet=_TEXT_NUCLEAR),
        SearchHit(document_url=_URL_PARENTS, snippet=_TEXT_PARENTS),
    ]
    hits_for_friedrich = [
        SearchHit(document_url=_URL_GRANDPARENTS, snippet=_TEXT_GRANDPARENTS),
    ]
    return _make_stubs(hits_for_otto, hits_for_friedrich)


def test_ancestors_first_phase1_reaches_oldest_ancestors_beyond_hop_gate(monkeypatch):
    """Under ancestors-first the ancestor up-climb is bounded by
    max_generations, not the max_tree_search_depth hop gate: with
    max_tree_search_depth=1 the grandparents (Wilhelm/Martha, depth 2) are
    still searched, and served oldest-first (before the still-pending
    mother Marta)."""
    calls, graph = _run_graph(
        _config(max_tree_search_depth=1, strategy="ancestors-first"),
        _full_fixture_hits(),
        monkeypatch,
    )
    given_names = [g for g, _ in calls]

    # Grandparents (depth 2) searched despite the depth-1 hop gate.
    assert "Wilhelm" in given_names, f"grandfather Wilhelm not climbed to: {given_names}"
    assert "Martha" in given_names, f"grandmother Martha not climbed to: {given_names}"

    # Oldest-first: grandparents (generation 2) served before the
    # still-pending mother Marta (generation 1).
    assert given_names.index("Wilhelm") < given_names.index("Marta"), (
        f"grandfather should precede mother (oldest-first): {given_names}"
    )

    # Phase-1 collection: every climbed direct ancestor is recorded for
    # phase 2 re-anchoring.
    people_by_id = {p.id: p for p in graph.people()}
    ancestor_given = {people_by_id[pid].primary_given for pid in graph.direct_ancestors}
    assert {"Friedrich", "Marta", "Wilhelm", "Martha"}.issubset(ancestor_given), (
        f"direct_ancestors missing a climbed ancestor: {ancestor_given}"
    )


def test_direct_first_does_not_climb_beyond_hop_gate(monkeypatch):
    """direct-first keeps the max_tree_search_depth hop gate exactly as
    before: with depth=1 the grandparents are NOT searched, and the phase-1
    direct-ancestor set stays empty (ancestors-first is non-default)."""
    calls, graph = _run_graph(
        _config(max_tree_search_depth=1, strategy="direct-first"),
        _full_fixture_hits(),
        monkeypatch,
    )
    given_names = [g for g, _ in calls]

    assert "Wilhelm" not in given_names, (
        f"direct-first climbed beyond the hop gate: {given_names}"
    )
    assert "Martha" not in given_names, (
        f"direct-first climbed beyond the hop gate: {given_names}"
    )
    # Phase-1 is not performed under direct-first.
    assert graph.direct_ancestors == set()


# ---------------------------------------------------------------------------
# ancestors-first phase-2 (M027/S02): ancestor-anchored downward descendant
# enumeration, budget-bounded (no generation/depth cap).  All names are
# SYNTHETIC_POOL (INV-05): Karl/Vogt/Sophie/Gustav/Brenner.
# ---------------------------------------------------------------------------

_URL_KARL_FAMILY = "https://example.invalid/karl_family.txt"
# Karl's own family: wife Sophie (a spouse married into the family) and son
# Gustav (Otto's grandchild, depth 2 -- beyond the max_tree_search_depth=1
# hop gate that only the phase-2 downward sweep can cross).
_TEXT_KARL_FAMILY = (
    "husband:   Brenner        Karl             1 Jan 1920 Arzis\n"
    "wife:      Vogt           Sophie           1 Jan 1922 Arzis\n"
    "children:                 Gustav           1 Jan 1945 Arzis\n"
)


def _full_fixture_with_grandchild():
    """The full ancestor set plus Karl's own family, so phase 2 has a deep
    descendant (Gustav, a grandchild) to sweep toward."""
    hits_for_otto = [
        SearchHit(document_url=_URL_NUCLEAR, snippet=_TEXT_NUCLEAR),
        SearchHit(document_url=_URL_PARENTS, snippet=_TEXT_PARENTS),
    ]
    hits_for_friedrich = [
        SearchHit(document_url=_URL_GRANDPARENTS, snippet=_TEXT_GRANDPARENTS),
    ]
    return _make_stubs(
        hits_for_otto, hits_for_friedrich,
        extra_hits={("Karl", "Brenner"): [SearchHit(document_url=_URL_KARL_FAMILY, snippet=_TEXT_KARL_FAMILY)]},
    )


def test_ancestors_first_phase2_enumerates_descendants_beyond_the_hop_gate(monkeypatch):
    """Phase 2 re-anchors on the collected direct ancestors and sweeps their
    descendants downward with no depth/generation cap: the grandchild Gustav
    (depth 2, beyond the max_tree_search_depth=1 hop gate) and the
    collateral-through-ancestor August (Otto's sibling, a child of Friedrich)
    are both searched.  Sophie -- Karl's spouse, married into the family, not
    a descendant of the ancestor set -- is NOT swept (sideways spread stays
    hop-capped)."""
    calls, graph = _run_graph(
        _config(max_tree_search_depth=1, strategy="ancestors-first"),
        _full_fixture_with_grandchild(),
        monkeypatch,
    )
    given_names = [g for g, _ in calls]

    # Gustav is a grandchild (depth 2): the phase-1 hop gate alone would
    # never enqueue him; only the phase-2 downward sweep reaches him.
    assert "Gustav" in given_names, (
        f"grandchild Gustav must be reached by the phase-2 downward sweep: {given_names}"
    )
    # August is collateral by root-relative lineage (Otto's sibling) but a
    # descendant of Friedrich -- the ancestor-anchored scope must reach him.
    assert "August" in given_names, (
        f"collateral-through-ancestor August must be reached by phase 2: {given_names}"
    )
    # Sophie is Karl's spouse (married in): not a descendant of the ancestor
    # set, so the downward sweep must not enumerate her (sideways spread
    # remains hop-capped at max_tree_search_depth=1).
    assert "Sophie" not in given_names, (
        f"the married-in spouse Sophie must not be swept by phase 2: {given_names}"
    )

    # Phase 1 (ancestor climb) completes before phase 2 (downward sweep):
    # every ancestor is searched before the phase-2-only reachables.
    ancestor_positions = [i for i, g in enumerate(given_names) if g in _KNOWN_ANCESTORS]
    assert ancestor_positions, "no ancestor searches recorded"
    for g in ("Gustav", "August"):
        assert max(ancestor_positions) < given_names.index(g), (
            f"{g} must be searched after the ancestor climb (phase 1 before phase 2): {given_names}"
        )

    # Phase 2 genuinely activated, ancestor-anchored.
    assert graph._phase2_active, "phase 2 must be active after the ancestor climb"
    assert graph.direct_ancestors, "the ancestor set must be non-empty for phase 2"


def test_direct_first_and_bfs_do_not_activate_phase2(monkeypatch):
    """Phase 2 is ancestors-first-only: direct-first and bfs never collect
    direct_ancestors and never activate the downward sweep, so their enqueue
    gates stay byte-identical to before M027 (is_phase2_descendant is always
    False)."""
    for strategy in ("direct-first", "bfs"):
        calls, graph = _run_graph(
            _config(max_tree_search_depth=2, strategy=strategy),
            _full_fixture_hits(),
            monkeypatch,
        )
        assert graph.direct_ancestors == set(), (
            f"{strategy} must not collect direct ancestors: {graph.direct_ancestors}"
        )
        assert not graph._phase2_active, f"{strategy} must not activate phase 2"
        assert graph._phase2_descendants == set(), (
            f"{strategy} must not compute a phase-2 descendant scope: {graph._phase2_descendants}"
        )
        # No person may classify as a phase-2 descendant under these
        # strategies.
        assert not any(graph.is_phase2_descendant(p.id) for p in graph.people()), (
            f"{strategy} must leave is_phase2_descendant False for every person"
        )
