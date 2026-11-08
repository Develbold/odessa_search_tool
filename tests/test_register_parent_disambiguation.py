"""Crawl-level S02 proof: the fused-mother reproduction (M032/S02 T03).

Four same-named deceased women in one death register, distinguished ONLY by
the register's Father/Mother columns -- no birth data (a death-kind row
states none), and death-year conflict is deliberately NOT a split signal
(D134). The S02 parent-pair split must produce four distinct nodes, each
carrying its own death year and its own parentage, rather than one fused
node that keeps whichever parent pair the document listed first.

This is the crawl-level proof of the unit-level split pinned in
tests/test_registers.py -- the real orchestrator over stubbed transport,
exactly the test_crawl_budget convention. Every name is from the committed
synthetic pool (INV-05): Mueller/Weber/Dornfeld/Steinmark/Quellenfeld/
Woltdammmann/Kessler.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_LOG = logging.getLogger("test_register_parent_disambiguation")

_REG_HEADER = (
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge"
)

_URL = "https://example.invalid/maria-mueller-death-register.txt"


def _row(name, date, year_place, father, mother, film, pge):
    """One fixed-width register row in the reviewed REG-FM column geometry
    (byte-identical to tests/test_registers.py's layout)."""
    return (
        f"{name:<29}{date:<7}{year_place:<19}{father:<16}{mother:<24}{film:<10}{pge}"
    )


# A pure death register: four same-named "Mueller, Maria" rows, each a
# DIFFERENT parent pair and death year, plus one unrelated row to satisfy
# the parser's five-row minimum. A death-kind row states no birth data (its
# when-blob is the DEATH date), so neither the birth-year/place split nor
# S01's death-before-birth split can separate these four -- the only
# distinguishing signal is the Father/Mother columns (S02).
FOUR_WOMEN_DOC = "\n".join([
    "Neu Arcis Death Records, 1850-1930 (R. Vennhaus)",
    "",
    _REG_HEADER,
    _row("Mueller, Maria", "14 Feb", "1867 Arzis", "Johann", "Quellenfeld, Christina", "1766533/1", "14"),
    _row("Mueller, Maria", "2 Mar", "1871 Arzis", "Wilhelm", "Woltdammmann, Rosina", "1766533/1", "15"),
    _row("Mueller, Maria", "5 Apr", "1878 Arzis", "Georg", "Dornfeld, Justine", "1766533/1", "16"),
    _row("Mueller, Maria", "3 Jun", "1929 Arzis", "Sterbweiderich", "Steinmark, Anna", "1766533/1", "17"),
    _row("Kessler, Magdalene", "15 Jul", "1860 Arzis", "Sterbweiderich", "Weber, Christina", "2766533/1", "18"),
]) + "\n"

_DOCS = {_URL: FOUR_WOMEN_DOC}

# Each woman's own death year -> the father/mother her parentage must route
# to (never a shared fused pair).
_EXPECTED_PARENTS = {
    "14 Feb 1867": {"Johann Mueller", "Christina Quellenfeld"},
    "2 Mar 1871": {"Wilhelm Mueller", "Rosina Woltdammmann"},
    "5 Apr 1878": {"Georg Mueller", "Justine Dornfeld"},
    "3 Jun 1929": {"Sterbweiderich Mueller", "Anna Steinmark"},
}

# The S02 split's fixed note -- verbatim from graph.get_or_create_person.
# It embeds no parent name by construction (INV-05).
_IDENTITY_KEPT_DISTINCT_NOTE = (
    "Identity kept distinct from another same-named person (disambiguated by birth/"
    "death data or register parent columns) -- verify this split is correct."
)


def _run_crawl(monkeypatch, given, surname):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None
    ):
        if (g, s) == (given, surname):
            return [SearchHit(document_url=_URL, snippet=FOUR_WOMEN_DOC)]
        return []

    def fake_fetch_document(session, url, logger):
        return _DOCS.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    return crawl.run_crawl(
        CrawlConfig(
            given_name=given, surname=surname, max_tree_search_depth=2,
            max_requests=100, contact="test@example.invalid",
            use_cache=False, cache_dir=None,
        ),
        _LOG,
    )


def _parents_of(graph, person_id):
    return {
        graph.get_person(rel.person_a).display_name()
        for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == person_id
    }


def test_four_same_named_women_split_by_parent_pair(monkeypatch):
    graph = _run_crawl(monkeypatch, "Maria", "Mueller")

    # The four deceased women are four DISTINCT identities under one name,
    # each carrying its own death year -- no first-wins fusion of 1867 onto
    # all four.
    split_nodes = [
        graph._people[pid]
        for (g, s, suffix), pid in graph._identity_index.items()
        if (g, s) == ("maria", "mueller")
    ]
    split_nodes = [p for p in split_nodes if p.death_year is not None]
    assert len(split_nodes) == 4, (
        f"expected four distinct Maria Mueller identities, got {[p.death_year for p in split_nodes]}"
    )
    assert {p.death_year for p in split_nodes} == set(_EXPECTED_PARENTS), (
        f"each node must carry its own death year, got {[p.death_year for p in split_nodes]}"
    )
    assert len({p.id for p in split_nodes}) == 4, "the four women must be four distinct nodes"

    # Each woman's parentage routes to her OWN father/mother, never a shared
    # fused parent pair.
    for node in split_nodes:
        assert _parents_of(graph, node.id) == _EXPECTED_PARENTS[node.death_year], (
            f"{node.death_year} must link to {_EXPECTED_PARENTS[node.death_year]}, "
            f"got {_parents_of(graph, node.id)}"
        )

    # Every split node carries the S02 fixed note, and the note text embeds
    # no parent name (INV-05: the note is a fixed string, not a name dump).
    for node in split_nodes:
        assert _IDENTITY_KEPT_DISTINCT_NOTE in node.notes, node.notes
        for note in node.notes:
            for parent in {
                "Johann", "Wilhelm", "Georg", "Sterbweiderich",
                "Quellenfeld", "Woltdammmann", "Dornfeld", "Steinmark",
            }:
                assert parent not in note, (
                    f"a split note must not embed a parent name, got: {note!r}"
                )
