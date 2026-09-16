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
        "husband:   Steinmark        Jakob             1 Mar 1877 Neu Arzis   m. 1902 in Neu Arzis\n"
        "wife:      Kienholz          Katharina         5 Apr 1880 Neu Arzis\n"
        "children:                  Lydia            20 Oct 1904 Neu Arzis\n"
    ),
    "gen2": (
        "husband:   Steinmark        Michael           2 Feb 1847 Neu Arzis   m. 1872 in Neu Arzis\n"
        "wife:      Winteraue            Rosina            8 Jun 1850 Neu Arzis\n"
        "children:                  Jakob             1 Mar 1877 Neu Arzis\n"
    ),
    "gen3": (
        "husband:   Steinmark        Andreas           4 Apr 1817 Neu Arzis   m. 1842 in Neu Arzis\n"
        "wife:      Sommerweide           Barbara           9 Sep 1820 Neu Arzis\n"
        "children:                  Michael           2 Feb 1847 Neu Arzis\n"
    ),
    "gen4": (
        "husband:   Steinmark        Johann            6 Jun 1792 Neu Arzis   m. 1814 in Neu Arzis\n"
        "wife:      Sonnenwald            Christina         3 Mar 1794 Neu Arzis\n"
        "children:                  Andreas           4 Apr 1817 Neu Arzis\n"
    ),
    # Downwards from Lydia, one generation per sheet.
    "desc1": (
        "husband:   Tannberg       Gottlieb         15 Dec 1904 Sterbweideenstal  m. 1925 in Sterbweideenstal\n"
        "wife:      Steinmark        Lydia            20 Oct 1904 Neu Arzis\n"
        "children:                  Otto             16 Aug 1926 Sterbweideenstal\n"
    ),
    "desc2": (
        "husband:   Tannberg       Otto             16 Aug 1926 Sterbweideenstal  m. 1950 in Sterbweideenstal\n"
        "wife:      Heidekamp            Alide             3 Jul 1928 Sterbweideenstal\n"
        "children:                  Erwin             9 Feb 1952 Sterbweideenstal\n"
    ),
    "desc3": (
        "husband:   Tannberg       Erwin             9 Feb 1952 Sterbweideenstal  m. 1974 in Stuttgart\n"
        "wife:      Sternhagen           ElSterbweidee          4 Nov 1953 Stuttgart\n"
        "children:                  Sabine           21 Jun 1976 Stuttgart\n"
    ),
}

# Which sheet each searchable person turns up on.
_HITS = {
    ("Lydia", "Steinmark"): ["gen1", "desc1"],
    ("Otto", "Tannberg"): ["desc1", "desc2"],
    ("Erwin", "Tannberg"): ["desc2", "desc3"],
    ("Jakob", "Steinmark"): ["gen1", "gen2"],
    ("Michael", "Steinmark"): ["gen2", "gen3"],
    ("Andreas", "Steinmark"): ["gen3", "gen4"],
    ("Johann", "Steinmark"): ["gen4"],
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
        surname="Steinmark",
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
