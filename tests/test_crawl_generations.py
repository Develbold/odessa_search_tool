"""``--max-generations`` bounds how far up the crawl walks.

Separate from ``--max-tree-search-depth``, which bounds hops: a chain of
ancestors is one hop per generation, so only the generation cap stops a
lineage being followed indefinitely once the hop budget is generous.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit
from odessa_tool.tui import CrawlState

_LOGGER = logging.getLogger("test_crawl_generations")

# Each sheet names one couple and their child, so following the child ->
# parent direction climbs exactly one generation per searched person.
_SHEETS = {
    "gen1": (
        "husband:   Kessler        Jakob             1 Mar 1875 Neu Arzis   m. 1900 in Neu Arzis\n"
        "wife:      Zimmer          Katharina         5 Apr 1878 Neu Arzis\n"
        "children:                  Lydia            20 Oct 1902 Neu Arzis\n"
    ),
    "gen2": (
        "husband:   Kessler        Michael           2 Feb 1845 Neu Arzis   m. 1870 in Neu Arzis\n"
        "wife:      Roth            Rosina            8 Jun 1848 Neu Arzis\n"
        "children:                  Jakob             1 Mar 1875 Neu Arzis\n"
    ),
    "gen3": (
        "husband:   Kessler        Andreas           4 Apr 1815 Neu Arzis   m. 1840 in Neu Arzis\n"
        "wife:      Sterbgrund           Barbara           9 Sep 1818 Neu Arzis\n"
        "children:                  Michael           2 Feb 1845 Neu Arzis\n"
    ),
    "gen4": (
        "husband:   Kessler        Johann            6 Jun 1790 Neu Arzis   m. 1812 in Neu Arzis\n"
        "wife:      Wahl            Christina         3 Mar 1792 Neu Arzis\n"
        "children:                  Andreas           4 Apr 1815 Neu Arzis\n"
    ),
    # Downwards from Lydia, one generation per sheet.
    "desc1": (
        "husband:   Rehberg       Gottlieb         15 Dec 1902 Sterbweideenstal  m. 1923 in Sterbweideenstal\n"
        "wife:      Kessler        Lydia            20 Oct 1902 Neu Arzis\n"
        "children:                  Otto             16 Aug 1924 Sterbweideenstal\n"
    ),
    "desc2": (
        "husband:   Rehberg       Otto             16 Aug 1924 Sterbweideenstal  m. 1948 in Sterbweideenstal\n"
        "wife:      Vennbrook            Alide             3 Jul 1926 Sterbweideenstal\n"
        "children:                  Erwin             9 Feb 1950 Sterbweideenstal\n"
    ),
    "desc3": (
        "husband:   Rehberg       Erwin             9 Feb 1950 Sterbweideenstal  m. 1972 in Stuttgart\n"
        "wife:      Ahllohe           ElSterbweidee          4 Nov 1951 Stuttgart\n"
        "children:                  Sabine           21 Jun 1974 Stuttgart\n"
    ),
}

# Which sheet each searchable person turns up on.
_HITS = {
    ("Lydia", "Kessler"): ["gen1", "desc1"],
    ("Otto", "Rehberg"): ["desc1", "desc2"],
    ("Erwin", "Rehberg"): ["desc2", "desc3"],
    ("Jakob", "Kessler"): ["gen1", "gen2"],
    ("Michael", "Kessler"): ["gen2", "gen3"],
    ("Andreas", "Kessler"): ["gen3", "gen4"],
    ("Johann", "Kessler"): ["gen4"],
}


def _run(monkeypatch, *, max_generations: int, max_tree_search_depth: int = 10):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None
    ):
        return [
            SearchHit(document_url=f"https://example.invalid/{name}.txt", snippet=_SHEETS[name])
            for name in _HITS.get((given, surname), [])
        ]

    def fake_fetch_document(session, url, logger):
        return _SHEETS[url.rsplit("/", 1)[1].removesuffix(".txt")]

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Lydia",
        surname="Kessler",
        max_tree_search_depth=max_tree_search_depth,
        max_generations=max_generations,
        max_requests=200,
        contact="test@example.invalid",
    )
    state = CrawlState()
    graph = crawl.run_crawl(config, _LOGGER, state=state)
    # The identity keys crawl.py actually searched, lowercased by
    # person_identity_key -- who was *visited*, as distinct from who was
    # merely created as a fact on somebody else's sheet.
    return graph, {given for given, _surname in state.visited}


def test_generation_cap_stops_the_lineage_being_climbed(monkeypatch):
    _graph, searched = _run(monkeypatch, max_generations=2)

    assert "jakob" in searched, "generation 1 is within the cap"
    assert "michael" in searched, "generation 2 is within the cap"
    assert "andreas" not in searched, "generation 3 is past a cap of 2"
    assert "johann" not in searched


def test_an_ancestor_past_the_cap_is_still_recorded_just_not_searched(monkeypatch):
    """The cap bounds who gets *searched*, not who exists. A father named
    on the last in-range sheet is still worth having in the export -- the
    crawl just does not spend requests chasing his own family."""
    graph, searched = _run(monkeypatch, max_generations=2)
    andreas = next(p for p in graph.people() if p.primary_given == "Andreas")

    assert graph.generation(andreas.id) == 3
    assert "andreas" not in searched


def test_a_wider_cap_follows_the_lineage_further(monkeypatch):
    _graph, searched = _run(monkeypatch, max_generations=5)

    assert {"jakob", "michael", "andreas", "johann"} <= searched


def test_the_generation_cap_does_not_bound_descendants(monkeypatch):
    """Lydia's children and grandchildren are searched at generation -1
    and -2 even under an ancestor cap that stops the climb immediately."""
    graph, searched = _run(monkeypatch, max_generations=0)

    assert "jakob" not in searched, "generation 1 is past a cap of 0"
    assert {"otto", "erwin"} <= searched, "descendants are not bounded by the cap"

    erwin = next(p for p in graph.people() if p.primary_given == "Erwin")
    sabine = next(p for p in graph.people() if p.primary_given == "Sabine")
    assert graph.generation(erwin.id) == -2
    assert graph.generation(sabine.id) == -3
