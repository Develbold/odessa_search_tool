"""M085/S02 T01: dedup-completeness acceptance for derived child subjects.

R124 requires that no derived surname-less child's own-name search runs
twice -- not across a document being re-read for a second subject, and not
when the same family row arrives under a second URL.  INV-02 forbids any
similarity-based dedup, so the key is the canonical ``(given, surname)``
pair: two children both called Karl but carrying different family surnames
are two people, searched once each.  INV-03 forbids deriving a child whose
parent-child edge the engine declined to link; the person stays, the search
does not happen.

The S01 seam already dedups through the run-scoped
``terminal_subject_identities`` set, the pop-time ``visited_identities``
gate and the per-hit ``enqueued_children`` D264 skip.  This file drives the
*real* orchestrator over a stubbed transport to pin those behaviours at the
crawl boundary: every ``(given, surname)`` handed to ``search_all_categories``
is recorded and counted.

All names and places are synthetic pool vocabulary (INV-05); every document
lives at ``example.invalid``.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import SearchHit

_LOGGER_NAME = "test_crawl_child_terminal_dedup"


def _run(
    monkeypatch,
    tmp_path,
    *,
    given: str = "Otto",
    surname: str = "Weber",
    max_depth: int = 1,
    documents: dict[str, str],
    hits_by_name: dict[tuple[str, str], str],
    derive: bool = True,
) -> tuple[list[tuple[str, str]], list[str], PersonGraph]:
    """Drive one crawl with a stubbed transport.

    Returns ``(searches, fetches, graph)`` where ``searches`` records every
    ``(given, surname)`` passed to the search seam and ``fetches`` every
    document URL fetched (a held-text re-read must not fetch again).
    """
    searches: list[tuple[str, str]] = []
    fetches: list[str] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger,
                                   village_filter, max_hits, state=None):
        searches.append((given, surname))
        url = hits_by_name.get((given, surname))
        if url is None:
            return []
        return [SearchHit(document_url=url, snippet=documents[url])]

    def fake_fetch_document(session, url, logger):
        fetches.append(url)
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=given,
        surname=surname,
        max_tree_search_depth=max_depth,
        max_requests=100,
        contact="test@example.invalid",
        output_dir=tmp_path,
        derive_child_search_subjects=derive,
    )
    graph = crawl.run_crawl(config, logging.getLogger(_LOGGER_NAME))
    return searches, fetches, graph


def _has_person(graph: PersonGraph, given: str, surname: str) -> bool:
    return any(
        p.primary_given == given and p.primary_surname == surname
        for p in graph.people()
    )


def _relationship_exists(
    graph: PersonGraph,
    a_given: str,
    a_surname: str,
    b_given: str,
    b_surname: str,
) -> bool:
    people = list(graph.people())
    a = next(
        (p for p in people if p.primary_given == a_given and p.primary_surname == a_surname),
        None,
    )
    b = next(
        (p for p in people if p.primary_given == b_given and p.primary_surname == b_surname),
        None,
    )
    if a is None or b is None:
        return False
    return any(
        {rel.person_a, rel.person_b} == {a.id, b.id} and rel.type == "parent-child"
        for rel in graph.relationships()
    )


# ---------------------------------------------------------------------------
# T01.1 -- cross-read: one shared sheet, read for both spouses
# ---------------------------------------------------------------------------

_SHARED_DOC = "https://example.invalid/shared_weber_family.txt"
_SHARED_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)


def test_shared_sheet_re_read_for_second_spouse_searches_child_once(
    monkeypatch, tmp_path, caplog,
):
    """Both Otto's and Anna's searches surface the same URL.  The document is
    fetched once, re-read from held text for Anna, and Karl's own-name search
    runs exactly once; the derived seam reports the skip."""
    caplog.set_level(logging.INFO, logger=_LOGGER_NAME)
    searches, fetches, graph = _run(
        monkeypatch, tmp_path,
        documents={_SHARED_DOC: _SHARED_TEXT},
        hits_by_name={
            ("Otto", "Weber"): _SHARED_DOC,
            ("Anna", "Mueller"): _SHARED_DOC,
        },
    )

    assert searches.count(("Karl", "Weber")) == 1
    # The shared document costs one request; the second subject re-reads the
    # held text rather than fetching again.
    assert fetches.count(_SHARED_DOC) == 1
    assert _has_person(graph, "Karl", "Weber")
    assert any(
        "Derived child search subjects: 0 queued as terminal direct searches (1 skipped"
        in message
        for message in caplog.messages
    ), caplog.messages


# ---------------------------------------------------------------------------
# T01.2 -- cross-document: same family row under two distinct URLs
# ---------------------------------------------------------------------------

_OTTO_HIT_DOC = "https://example.invalid/otto_weber_family.txt"
_ANNA_HIT_DOC = "https://example.invalid/anna_weber_family.txt"
_CROSS_DOCUMENT_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)


def test_same_family_row_under_two_urls_searches_child_once(monkeypatch, tmp_path):
    """The identical family-sheet content is served under two different URLs
    (Otto's hit and Anna's hit).  Both documents are fetched, but the derived
    child identity is canonical, so Karl is searched exactly once."""
    searches, fetches, graph = _run(
        monkeypatch, tmp_path,
        documents={
            _OTTO_HIT_DOC: _CROSS_DOCUMENT_TEXT,
            _ANNA_HIT_DOC: _CROSS_DOCUMENT_TEXT,
        },
        hits_by_name={
            ("Otto", "Weber"): _OTTO_HIT_DOC,
            ("Anna", "Mueller"): _ANNA_HIT_DOC,
        },
    )

    assert searches.count(("Karl", "Weber")) == 1
    # Non-vacuity: both documents really were fetched/processed, so the single
    # search is dedup, not a document that never arrived.
    assert fetches.count(_OTTO_HIT_DOC) == 1
    assert fetches.count(_ANNA_HIT_DOC) == 1
    assert _has_person(graph, "Karl", "Weber")


# ---------------------------------------------------------------------------
# T01.3 -- canonical identity: two different Karls are never collapsed
# ---------------------------------------------------------------------------

_ROOT_DOC = "https://example.invalid/friedrich_weber_family.txt"
_OTTO_OWN_DOC = "https://example.invalid/otto_own_family.txt"
_MARIA_OWN_DOC = "https://example.invalid/maria_brenner_family.txt"

_ROOT_TEXT = (
    "husband:   Weber           Friedrich        1 Jan 1870 Arzis\n"
    "wife:      Mueller         Wilhelmine       1 Jan 1872 Arzis\n"
    "children:                  Otto             1 Jan 1900 Arzis\n"
    "                          Maria            1 Jan 1902 Arzis\n"
)
_OTTO_OWN_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Fischer         Berta            1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)
# Maria is the wife in the Brenner couple, so the surname-less child row
# inherits Brenner -- the same given name Karl, a different canonical person.
_MARIA_OWN_TEXT = (
    "husband:   Brenner         Gustav           1 Jan 1898 Arzis\n"
    "wife:      Weber           Maria            1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1926 Arzis\n"
)


def test_two_karls_with_different_family_surnames_are_each_searched_once(
    monkeypatch, tmp_path, caplog,
):
    """Otto (depth 1) and Maria (depth 1) are at the depth bound, so both of
    their surname-less children called Karl are beyond the ordinary walk and
    become derived terminal subjects.  The dedup key is the canonical
    ``(given, surname)`` pair: ``Karl Weber`` and ``Karl Brenner`` are two
    people, each searched once -- never collapsed on the given name alone.
    """
    caplog.set_level(logging.INFO, logger=_LOGGER_NAME)
    searches, _, graph = _run(
        monkeypatch, tmp_path,
        given="Friedrich", surname="Weber", max_depth=1,
        documents={
            _ROOT_DOC: _ROOT_TEXT,
            _OTTO_OWN_DOC: _OTTO_OWN_TEXT,
            _MARIA_OWN_DOC: _MARIA_OWN_TEXT,
        },
        hits_by_name={
            ("Friedrich", "Weber"): _ROOT_DOC,
            ("Otto", "Weber"): _OTTO_OWN_DOC,
            ("Maria", "Weber"): _MARIA_OWN_DOC,
        },
    )

    assert searches.count(("Karl", "Weber")) == 1
    assert searches.count(("Karl", "Brenner")) == 1
    # Both distinct canonical identities exist; the same given name was not
    # treated as evidence of the same person (INV-02).
    assert ("Karl", "Weber") in searches
    assert ("Karl", "Brenner") in searches
    # Non-vacuity: both pairs were enqueued by the derived-subject seam as
    # terminal direct searches -- neither came through the ordinary walk.
    queued_as_terminal = [
        message for message in caplog.messages
        if "Derived child search subjects: 1 queued as terminal direct searches (0 skipped"
        in message
    ]
    assert len(queued_as_terminal) == 2, caplog.messages
    assert _has_person(graph, "Karl", "Weber")
    assert _has_person(graph, "Karl", "Brenner")


# ---------------------------------------------------------------------------
# T01.4 -- positive linkage: a refused edge is not a search subject (INV-03)
# ---------------------------------------------------------------------------

_IMPOSSIBLE_DOC = "https://example.invalid/impossible_child_family.txt"
_IMPOSSIBLE_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1890 Arzis\n"
)


def test_child_with_refused_edge_is_not_searched_but_keeps_its_person(
    monkeypatch, tmp_path,
):
    """Karl's stated birth (1890) precedes his father's (1900), so
    ``sanity.check_parent_child`` rejects the edge.  A refused edge is not a
    search subject, so the derived name is withheld -- but INV-03 keeps the
    person node in the graph."""
    searches, _, graph = _run(
        monkeypatch, tmp_path,
        documents={_IMPOSSIBLE_DOC: _IMPOSSIBLE_TEXT},
        hits_by_name={("Otto", "Weber"): _IMPOSSIBLE_DOC},
    )

    assert ("Karl", "Weber") not in searches
    assert not _relationship_exists(graph, "Otto", "Weber", "Karl", "Weber")
    # INV-03: the failed check rejected the edge, never the person.
    assert _has_person(graph, "Karl", "Weber")
