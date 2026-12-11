"""End-to-end: a date-less 'died' child splits from a dated-death wife (M091).

The real orchestrator (``crawl.run_crawl``) with stub transport: one document
states a wife who died on a dated day, a second document states two same-named
children -- one recorded as "died" (no date), one with a later birth year. The
date-less "died" child and the dated-death wife are two different people, so
the graph must hold three distinct same-named identities, not two.

This pins the crawl wiring: extraction emits the ``death_context`` for the
"died" child, ``process_search_hit`` threads it into ``resolve_identity_suffix``,
and the routing split (no positive birth agreement) keeps them apart.

All names are drawn from the committed synthetic pool (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_LOG = logging.getLogger("test_crawl_died_child_identity_split")

_DOC_A_URL = "https://example.invalid/died_child_split_a.txt"
_DOC_B_URL = "https://example.invalid/died_child_split_b.txt"
_DOC_C_URL = "https://example.invalid/died_child_split_c.txt"

# Document A: the dated-death wife (no birth year) of the root subject.
_DOC_A = (
    "husband:   Tannenberg      Adam             1 Jan 1868 Leipzig\n"
    "wife:      Quellenfeld     Maria                                     d. 1897 in Leipzig\n"
    "children:                  Johann           1 Jan 1896 Leipzig\n"
)

# Document B: two same-named children -- one "died" (date-less), one born
# later and married (so she has family structure of her own).
_DOC_B = (
    "husband:   Quellenfeld     Friedrich        1 Jan 1854 Arzis\n"
    "wife:      Bergholz        Karoline         1 Jan 1851 Tarutino\n"
    "children:                  Maria            1884                        died\n"
    "children:                  Maria            30 Sep 1885                 m. Karl Tannberg\n"
)

# Document C: the grandparent couple -- the husband's own "m." remark states
# the marriage year, and the wife is the b.1885 Maria. The father's surname
# matches the wife (the wife's parents), like the real shape.
_DOC_C = (
    "husband:   Dornfeld        Emil             1 Jan 1913 Arzis\n"
    "wife:      Tannberg        Anna             1 Jan 1918 Arzis\n"
    "children:                  Ida              1 Jan 1941 Arzis\n"
    "father:    Tannberg        Karl             13 Nov 1883 Arzis             m. 7 Jan 1910 in Arzis\n"
    "mother:    Quellenfeld     Maria            30 Sep 1885 Arzis\n"
)


def test_died_child_splits_from_dated_death_wife_end_to_end(monkeypatch):
    search_calls: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        search_calls.append((given, surname))
        if (given, surname) == ("Adam", "Tannenberg"):
            return [SearchHit(document_url=_DOC_A_URL, snippet=_DOC_A)]
        if (given, surname) == ("Maria", "Quellenfeld"):
            return [SearchHit(document_url=_DOC_B_URL, snippet=_DOC_B)]
        return []

    def fake_fetch(session, url, logger):
        return {_DOC_A_URL: _DOC_A, _DOC_B_URL: _DOC_B}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    config = CrawlConfig(
        given_name="Adam",
        surname="Tannenberg",
        max_tree_search_depth=3,
        max_requests=50,
        contact="test@example.invalid",
    )
    graph = crawl.run_crawl(config, _LOG)

    marias = [
        p for p in graph.people()
        if p.primary_given == "Maria" and p.primary_surname == "Quellenfeld"
    ]
    # The "died" child (b.1884, date-less died) and the dated-death wife
    # (d.1897) are two distinct people -- they must not fuse onto one node.
    died_child = next(
        p for p in marias
        if p.birth_year == "1884"
        and p.death_context is not None and p.death_context.kind == "died"
    )
    wife = next(
        p for p in marias if p.death_year == "1897"
    )
    assert died_child.id != wife.id, (
        "the date-less 'died' child and the dated-death wife must be two "
        "identities, not one fused node"
    )
    assert died_child.death_year is None, (
        "the 'died' child carries no dated death (the wife's 1897 must not leak)"
    )
    assert wife.birth_year != "1884", (
        "the dated-death wife must not absorb the died child's birth year"
    )


def test_three_documents_leave_three_marias_and_the_spouse_on_the_right_one(monkeypatch):
    """The full shape: the grandparent spouse edge resolves onto the
    dated-death default before the b.1885 identity exists, then the
    death-before-marriage reassignment moves it to the b.1885 Maria."""
    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Adam", "Tannenberg"):
            return [SearchHit(document_url=_DOC_A_URL, snippet=_DOC_A)]
        if (given, surname) == ("Maria", "Quellenfeld"):
            # The children sheet first (mints b.1884 'died' and b.1885), then
            # the grandparent sheet (its spouse edge resolves to b.1885 via the
            # exact-suffix rejoin).
            return [
                SearchHit(document_url=_DOC_B_URL, snippet=_DOC_B),
                SearchHit(document_url=_DOC_C_URL, snippet=_DOC_C),
            ]
        return []

    def fake_fetch(session, url, logger):
        return {_DOC_A_URL: _DOC_A, _DOC_B_URL: _DOC_B, _DOC_C_URL: _DOC_C}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    config = CrawlConfig(
        given_name="Adam",
        surname="Tannenberg",
        max_tree_search_depth=3,
        max_requests=50,
        contact="test@example.invalid",
    )
    graph = crawl.run_crawl(config, _LOG)

    marias = [
        p for p in graph.people()
        if p.primary_given == "Maria" and p.primary_surname == "Quellenfeld"
    ]
    assert len(marias) == 3, (
        "expected three distinct Maria Quellenfeld identities, got: "
        + repr([(p.id, p.birth_year, p.death_year) for p in marias])
    )

    wife = next(p for p in marias if p.death_year == "1897")
    died_child = next(
        p for p in marias
        if p.birth_year == "1884"
        and p.death_context is not None and p.death_context.kind == "died"
    )
    bride = next(p for p in marias if p.birth_year == "30 Sep 1885")

    # The spouse edge must sit on the b.1885 bride, not the d.1897 wife.
    karls = [
        p for p in graph.people()
        if p.primary_given == "Karl" and p.primary_surname == "Tannberg"
    ]
    assert len(karls) == 1
    karl = karls[0]
    karl_spouses = graph.spouses_of(karl.id)
    assert bride.id in karl_spouses, (
        "Karl's spouse edge must be the b.1885 Maria, not the d.1897 wife"
    )
    assert wife.id not in karl_spouses
    assert died_child.id not in karl_spouses


def test_reverse_hit_order_still_yields_three_marias_and_the_edge(monkeypatch):
    """The grandparent sheet arriving BEFORE the children sheet must still
    produce three identities and Karl married to the b.1885 bride."""
    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Adam", "Tannenberg"):
            return [SearchHit(document_url=_DOC_A_URL, snippet=_DOC_A)]
        if (given, surname) == ("Maria", "Quellenfeld"):
            return [
                SearchHit(document_url=_DOC_C_URL, snippet=_DOC_C),
                SearchHit(document_url=_DOC_B_URL, snippet=_DOC_B),
            ]
        return []

    def fake_fetch(session, url, logger):
        return {_DOC_A_URL: _DOC_A, _DOC_B_URL: _DOC_B, _DOC_C_URL: _DOC_C}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    config = CrawlConfig(
        given_name="Adam",
        surname="Tannenberg",
        max_tree_search_depth=3,
        max_requests=50,
        contact="test@example.invalid",
    )
    graph = crawl.run_crawl(config, _LOG)

    marias = [
        p for p in graph.people()
        if p.primary_given == "Maria" and p.primary_surname == "Quellenfeld"
    ]
    bride = next(
        p for p in marias
        if p.birth_year == "30 Sep 1885" and p.death_year is None
    )
    wife = next(p for p in marias if p.death_year == "1897")
    assert bride.id != wife.id, (
        "the grandparent-first order must still keep the b.1885 bride apart "
        "from the d.1897 wife"
    )
    karls = [
        p for p in graph.people()
        if p.primary_given == "Karl" and p.primary_surname == "Tannberg"
    ]
    assert len(karls) == 1
    karl = karls[0]
    assert bride.id in graph.spouses_of(karl.id), (
        "Karl's spouse edge must be the b.1885 bride in either hit order"
    )
    assert wife.id not in graph.spouses_of(karl.id)
