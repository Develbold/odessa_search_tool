"""Regression tests for register-relative birth-data propagation.

``register_sibling`` candidates were emitted without the sibling's own birth
data, so every same-named register sibling resolved to the single default
node, fusing distinct real people (an INV-02 violation). The observed
symptom: a birth-register sibling (same name, distinct birth year) fused onto
a family-sheet child of the same name, and the resulting spurious sibling
edge blocked the legitimate parent-child edge from the husband -- so the
child was never linked as a member of the marriage's family.

These tests guard the fix in ``registers.py`` that propagates the sibling
row's birth data into the ``register_sibling`` candidate. All fixtures use
the committed synthetic name pool (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit
from odessa_tool.registers import register_candidates

_REGISTER_URL = "https://example.invalid/reg186.txt"
_SHEET_URL = "https://example.invalid/sheet.txt"

# A REG-FM birth register where "Weber, Gustav" (b. 1887) and "Weber, Maria"
# (b. 1883) share the same parent pair (Sterbweiderich + Wilhelmine Rehberg), so
# the two rows are full register siblings. The extra unrelated rows satisfy
# the register parser's minimum-data-row gate.
_REGISTER = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Weber, Maria                  31 Dec 1883 Neu Arcis     Sterbweiderich       Rehberg, Wilhelmine      1766532/2 94  49
Weber, Gustav                 24 Dec 1887 Neu Arcis     Sterbweiderich       Rehberg, Wilhelmine      1766532/2 109 32
Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109
Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8
Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14
Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
"""

# A Koblenz family sheet where husband "Gustav Weber" (b. 1892) and wife
# "Lydia Steinmark" have a child "Maria" (b. 1925) -- a *different* Maria
# Weber than the register's 1883 Maria.
_SHEET = (
    "husband:   Weber           Gustav             7 Mar 1892 Neu Arzis             m. 6 Feb 1914 in Alt Arzis\n"
    "wife:      Steinmark       Lydia              5 Mar 1891 Neu Sarata\n"
    "children:                  Maria              9 May 1925 Neu Arzis\n"
)


def test_register_sibling_carries_the_sibling_rows_birth_data():
    """The register sibling candidate must carry the sibling row's own
    birth data, so identity resolution can split it from another same-named
    person. Fails before the fix (candidate has birth_year=None)."""
    r = register_candidates(_REGISTER, "Gustav", "Weber", _REGISTER_URL)
    sibling = next(c for c in r.candidates if c.relation_type == "sibling")
    assert sibling.raw_name == "Maria Weber"
    assert sibling.birth_year == "31 Dec 1883"
    assert sibling.birth_place == "Neu Arcis"


def test_register_sibling_does_not_fuse_onto_the_family_sheet_child(monkeypatch):
    """End-to-end: the register's 1883 Maria Weber and the family sheet's
    1925 Maria Weber must resolve to two distinct Person nodes, and the 1925
    node must still receive its parent-child edge from the husband. Fails
    before the fix (one fused Maria node; the parent-child edge is blocked
    by a spurious sibling edge)."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Gustav", "Weber"):
            return [
                SearchHit(document_url=_REGISTER_URL, snippet=_REGISTER),
                SearchHit(document_url=_SHEET_URL, snippet=_SHEET),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return {_REGISTER_URL: _REGISTER, _SHEET_URL: _SHEET}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Gustav",
        surname="Weber",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_register_sibling_birth_data")
    graph = crawl.run_crawl(config, logger)

    marias = [p for p in graph.people() if p.primary_given == "Maria" and "Weber" in p.surnames]
    assert len(marias) == 2, "register Maria (1883) must not fuse onto sheet Maria (1925)"

    by_birth = {p.birth_year: p for p in marias}
    assert "31 Dec 1883" in by_birth
    assert "9 May 1925" in by_birth

    maria_1925 = by_birth["9 May 1925"]
    parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == maria_1925.id
    }
    assert parents, "Maria Weber (1925) is linked as a child of the marriage"
