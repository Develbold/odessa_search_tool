"""M085/S02 T02: budget and politeness bounds for derived child subjects.

R125 requires a derived surname-less child subject to be bounded by the same
``max_requests`` budget, ``request_delay_seconds`` politeness and the
per-category / per-person caps as every other search.  Derived subjects are
ordinary queue entries popped through ``search_all_categories(session, ...)``
with the run's single ``PoliteSession``, so those bounds are inherited by
construction -- there is no second transport path.  These tests drive the
*real* ``run_crawl`` orchestrator over a stubbed transport to pin that
inheritance:

* when the request budget is exhausted while an in-flight person is being
  searched, that person finishes (INV-04's soft budget) but an already
  enqueued derived terminal child is never started -- no budget bypass;
* the derived child's search receives the very same run-scoped
  ``PoliteSession`` (carrying ``max_requests``, ``request_delay_seconds`` and
  the caps) as the root's search, rather than a fresh transport path.

A root's own surname-less children sit at depth 1 and are reached by the
ordinary walk; a *derived* terminal subject is only produced by a subject at
depth ``max_tree_search_depth`` (here Anna at depth 1) whose own sheet names a
child one hop further out.  The budget-exhaustion fixture therefore raises on
the depth-1 in-flight subject -- the deepest person that can derive a
beyond-hop child -- which is exactly the invariant boundary being pinned.

All names and places are synthetic pool vocabulary (INV-05); every document
lives at ``example.invalid``.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.http_client import PoliteSession, RequestBudgetExceeded
from odessa_tool.models import SearchHit

_LOGGER_NAME = "test_crawl_child_terminal_budget"

# The root's own document is a marriage only (no children row), so Karl is
# never within the ordinary walk.  Anna -- the root's wife, reached at depth
# 1 -- carries the family sheet whose surname-less child Karl sits one hop
# beyond a max_tree_search_depth of 1, i.e. a genuine derived terminal
# subject rather than an ordinary queue entry.
_ROOT_DOC = "https://example.invalid/otto_marriage.txt"
_ANNA_DOC = "https://example.invalid/anna_family.txt"

_ROOT_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
)
_ANNA_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)


def _drive(
    monkeypatch,
    tmp_path,
    *,
    search_impl,
) -> tuple[list[tuple[str, str]], list[PoliteSession], list[int], PersonGraph, CrawlConfig]:
    """Drive one crawl with a stubbed transport.

    ``search_impl(session, given, surname)`` supplies the hits for one search
    call.  The driver records every ``(given, surname)`` search, the session
    object it was handed, and the ``max_hits`` cap the orchestrator passed, so
    a test can prove the derived child shares the root's transport boundary.
    """
    searches: list[tuple[str, str]] = []
    sessions: list[PoliteSession] = []
    max_hits_seen: list[int] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger,
                                   village_filter, max_hits, state=None):
        searches.append((given, surname))
        sessions.append(session)
        max_hits_seen.append(max_hits)
        return search_impl(session, given, surname)

    def fake_fetch_document(session, url, logger):
        return {_ROOT_DOC: _ROOT_TEXT, _ANNA_DOC: _ANNA_TEXT}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=1,
        max_requests=100,
        request_delay_seconds=1.0,
        contact="test@example.invalid",
        output_dir=tmp_path,
        derive_child_search_subjects=True,
    )
    graph = crawl.run_crawl(config, logging.getLogger(_LOGGER_NAME))
    return searches, sessions, max_hits_seen, graph, config


def _has_person(graph: PersonGraph, given: str, surname: str) -> bool:
    return any(
        p.primary_given == given and p.primary_surname == surname
        for p in graph.people()
    )


def _root_and_anna_hits(given: str, surname: str) -> list[SearchHit] | None:
    if (given, surname) == ("Otto", "Weber"):
        return [SearchHit(document_url=_ROOT_DOC, snippet=_ROOT_TEXT)]
    if (given, surname) == ("Anna", "Mueller"):
        return [SearchHit(document_url=_ANNA_DOC, snippet=_ANNA_TEXT)]
    return None


# ---------------------------------------------------------------------------
# T02.1 -- budget exhaustion finishes the in-flight person, starts nobody new
# ---------------------------------------------------------------------------


def test_budget_exhaustion_never_starts_the_enqueued_derived_child(
    monkeypatch, tmp_path, caplog,
):
    """Anna's search raises ``RequestBudgetExceeded`` on its first call.  The
    orchestrator sets ``allow_over_budget``, finishes Anna (her document is
    processed, so the derived child Karl is genuinely enqueued), then stops
    before starting anyone new.  Karl is therefore never searched: the derived
    subject is bounded by the same ``max_requests`` budget -- no bypass -- even
    though he is a terminal direct subject."""
    caplog.set_level(logging.INFO, logger=_LOGGER_NAME)
    anna_attempts = {"n": 0}

    def search_impl(session, given, surname):
        if (given, surname) == ("Anna", "Mueller"):
            anna_attempts["n"] += 1
            if anna_attempts["n"] == 1:
                raise RequestBudgetExceeded("request budget")
            # The over-budget retry finishes the in-flight person.
            return [SearchHit(document_url=_ANNA_DOC, snippet=_ANNA_TEXT)]
        hits = _root_and_anna_hits(given, surname)
        return hits if hits is not None else []

    searches, sessions, _, graph, _ = _drive(
        monkeypatch, tmp_path, search_impl=search_impl,
    )

    # The root finished normally, and Anna's original call + over-budget
    # retry both ran: the in-flight person was finished rather than left
    # partially searched (INV-04).
    assert searches.count(("Otto", "Weber")) == 1
    assert searches.count(("Anna", "Mueller")) == 2

    # Non-vacuity: the derived seam really enqueued Karl as a terminal direct
    # subject before the budget stop, so the "not searched" assertion below
    # is not about a child that never existed.
    assert any(
        "Derived child search subjects: 1 queued as terminal direct searches"
        in message
        for message in caplog.messages
    ), caplog.messages
    assert _has_person(graph, "Karl", "Weber")

    # The enqueued derived child was never popped/searched: the budget gate
    # stops the loop before starting anyone new.
    assert ("Karl", "Weber") not in searches

    # INV-04: the soft budget let the in-flight person finish.
    assert sessions and sessions[0].allow_over_budget is True


# ---------------------------------------------------------------------------
# T02.2 -- the derived child shares the root's single run-scoped session
# ---------------------------------------------------------------------------


def test_derived_child_search_uses_the_same_run_scoped_session(
    monkeypatch, tmp_path, caplog,
):
    """The derived child's own-name search is popped through the same
    ``search_all_categories`` seam and handed the same ``PoliteSession``
    instance as the root's search.  That one session carries ``max_requests``,
    ``request_delay_seconds`` and the per-category / per-person caps, so the
    derived search inherits the identical budget/delay/caps boundary instead
    of opening a fresh transport path."""
    caplog.set_level(logging.INFO, logger=_LOGGER_NAME)

    def search_impl(session, given, surname):
        hits = _root_and_anna_hits(given, surname)
        return hits if hits is not None else []

    searches, sessions, max_hits_seen, graph, config = _drive(
        monkeypatch, tmp_path, search_impl=search_impl,
    )

    # Non-vacuity: Karl really was a derived terminal subject and really was
    # searched through the ordinary search seam.
    assert ("Karl", "Weber") in searches
    assert _has_person(graph, "Karl", "Weber")
    assert any(
        "Derived child search subjects: 1 queued as terminal direct searches"
        in message
        for message in caplog.messages
    ), caplog.messages

    session_by_name = dict(zip(searches, sessions))
    root_session = session_by_name[("Otto", "Weber")]
    child_session = session_by_name[("Karl", "Weber")]

    # One session object for the whole run; the derived child is not given a
    # fresh transport path.
    assert child_session is root_session
    assert len({id(session) for session in sessions}) == 1
    assert isinstance(child_session, PoliteSession)

    # The shared session carries the run's budget, politeness delay and caps.
    assert child_session.config.max_requests == config.max_requests
    assert (
        child_session.config.request_delay_seconds
        == config.request_delay_seconds
    )
    assert (
        child_session.config.max_hits_per_category
        == config.max_hits_per_category
    )
    assert (
        child_session.config.max_docs_per_person
        == config.max_docs_per_person
    )

    # The per-category cap is also passed identically to the search seam for
    # both the root and the derived child.
    max_hits_by_name = dict(zip(searches, max_hits_seen))
    assert (
        max_hits_by_name[("Karl", "Weber")]
        == max_hits_by_name[("Otto", "Weber")]
        == config.max_hits_per_category
    )
