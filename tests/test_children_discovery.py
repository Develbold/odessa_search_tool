"""Children discovery (T004): a cold search of a family sheet must reach the
surname-less child rows as individuals.

The gap this file pins: a family sheet records its children from rows that
carry only a given name (extraction inherits the sheet's surname), so a cold
search by a child's own name can never find them on its own -- the child only
exists as an edge endpoint of the parent's visit.  The fix queues each
family-sheet child the visited sheet states as a *terminal direct search
subject* at ``max_tree_search_depth`` (the contract ``search_subjects`` and
the review recall seeds already use): the child's own search runs, its own
document supplies its own facts, and its document discovers nothing further.

The offline proof enters through the real cold-search orchestrator
(``crawl.run_crawl``) with an empty cache, no review sidecar and no
pre-seeded ``search_subjects``; the transport is stubbed at the crawl module
seam, the convention every crawl test uses.  All names are drawn from the
committed synthetic pool (INV-05).  The operator's real case-001 identities
are never copied into this file: the live test loads them at runtime from
``verification-fixtures.json`` (path + case id only) and is skipped unless
``ODESSA_LIVE_TESTS`` is set.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import pytest
import requests

from odessa_tool import crawl, http_client
from odessa_tool.config import CrawlConfig
from odessa_tool.http_client import PoliteSession
from odessa_tool.invariants import soft_budget_overshoot
from odessa_tool.models import SearchHit

_LOGGER = logging.getLogger("test_children_discovery")

# ===========================================================================
# Synthetic corpus: three generations of one family, every child row written
# surname-less the way the operator's family sheets write them.
# ===========================================================================

_ROOT = ("Gottlieb", "Tannberg")
_CHILD = ("Otto", "Tannberg")
_SIBLING = ("Emma", "Tannberg")
_GRANDCHILD_A = ("Gustav", "Tannberg")
_GRANDCHILD_B = ("Marta", "Tannberg")
_GREAT_GRANDCHILD = ("Konrad", "Tannberg")

_ROOT_URL = "https://example.invalid/t004_root_sheet.txt"
_CHILD_URL = "https://example.invalid/t004_child_sheet.txt"
_GRANDCHILD_A_URL = "https://example.invalid/t004_grandchild_a_sheet.txt"
_GRANDCHILD_B_URL = "https://example.invalid/t004_grandchild_b_sheet.txt"

_ROOT_TEXT = (
    "husband:   Tannberg       Gottlieb          1 Jan 1890 Arzis\n"
    "wife:      Kienholz       Christiana        1 Jan 1892 Arzis\n"
    "children:                  Otto             1 Jan 1920 Arzis\n"
    "children:                  Emma             1 Jan 1922 Arzis\n"
)
# The second-generation sheet: its children rows are the surname-less shape
# the fix exists for.  Otto's stated death comes from his own document (not
# the parent's sheet), so finding it proves the child's own search ran.
_CHILD_TEXT = (
    "husband:   Tannberg       Otto             1 Jan 1920 Arzis   d. 1963 in Arzis\n"
    "wife:      Vogt           Berta            1 Jan 1922 Arzis\n"
    "children:                  Gustav           1 Jan 1945 Arzis\n"
    "children:                  Marta            1 Jan 1947 Arzis\n"
)
_GRANDCHILD_A_TEXT = (
    "husband:   Tannberg       Gustav           1 Jan 1945 Arzis   d. 2000 in Arzis\n"
    "wife:      Dornbrunn      Ida              1 Jan 1946 Arzis\n"
    "children:                  Konrad           1 Jan 1970 Arzis\n"
)
_GRANDCHILD_B_TEXT = (
    "wife:      Tannberg       Marta            1 Jan 1947 Arzis   d. 1948 in Arzis\n"
)

_DOCS = {
    _ROOT_URL: _ROOT_TEXT,
    _CHILD_URL: _CHILD_TEXT,
    _GRANDCHILD_A_URL: _GRANDCHILD_A_TEXT,
    _GRANDCHILD_B_URL: _GRANDCHILD_B_TEXT,
}
_HITS = {
    _ROOT: [_ROOT_URL],
    _CHILD: [_CHILD_URL],
    _GRANDCHILD_A: [_GRANDCHILD_A_URL],
    _GRANDCHILD_B: [_GRANDCHILD_B_URL],
}


def _stub_transport(monkeypatch, calls: list, docs=None, hits=None) -> None:
    """Stub the three transport seams on the crawl module.

    ``calls`` records every by-name search in arrival order -- the observable
    that says which people the run searched (and by which name).
    """
    docs = _DOCS if docs is None else docs
    hits = _HITS if hits is None else hits

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        calls.append((given, surname))
        return [
            SearchHit(document_url=url, snippet=docs[url])
            for url in hits.get((given, surname), [])
        ]

    def fake_fetch_document(session, url, logger):
        return docs.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)


def _cold_config(tmp_path, *, flag=True, depth=1, max_requests=100) -> CrawlConfig:
    """The ordinary cold-search entry: no sidecar, no explicit subjects."""
    return CrawlConfig(
        given_name=_ROOT[0],
        surname=_ROOT[1],
        max_tree_search_depth=depth,
        max_generations=5,
        max_requests=max_requests,
        contact="test@example.invalid",
        output_dir=tmp_path,
        cache_dir=tmp_path / "cache",
        search_family_sheet_children=flag,
    )


def _run_cold(monkeypatch, tmp_path, *, flag=True, depth=1) -> tuple[list, object]:
    calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, calls)
    config = _cold_config(tmp_path, flag=flag, depth=depth)
    graph = crawl.run_crawl(config, _LOGGER)
    return calls, graph


def _person(graph, pair):
    return next(
        (p for p in graph.people()
         if (p.primary_given, p.primary_surname) == pair),
        None,
    )


# ---------------------------------------------------------------------------
# 1. The cold proof: the fix discovers and searches the surname-less children
# ---------------------------------------------------------------------------


def test_cold_search_by_a_childs_own_name_reaches_the_family_sheet_children(
    monkeypatch, tmp_path,
):
    """Root -> its sheet's surname-less child -> that child's own sheet ->
    the child's own children, each found by its OWN name.

    The run starts with an empty cache, no review sidecar and no pre-seeded
    subjects, so neither child subject can have been handed in: the pairs
    the run searched are the discovery the fix is supposed to make.
    """
    config = _cold_config(tmp_path)
    # The cold-search preconditions, asserted rather than assumed.
    assert config.search_subjects == ()
    assert not (tmp_path / "cache").exists()
    assert not (tmp_path / "Tannberg_Gottlieb_review_verdicts.jsonl").exists()
    assert not (tmp_path / "Tannberg_Gottlieb_review.json").exists()

    calls, graph = _run_cold(monkeypatch, tmp_path)

    # The root is searched first; the sheet's child is searched by its own
    # name -- the first rung of the fix.
    assert calls[0] == _ROOT
    assert _CHILD in calls
    # The child's own document supplied the child's own death (the parent's
    # sheet states no death for Otto), so the child really was searched as an
    # individual, not merely recorded as an edge endpoint.
    child = _person(graph, _CHILD)
    assert child is not None
    assert child.death_year == "1963"
    assert child.fact_provenance["death_year"].document_url == _CHILD_URL

    # The non-vacuous part: the two surname-less children ON Otto's sheet are
    # discovered and searched by their own names, once each, even though no
    # hop gate could have queued them (Otto is visited at the depth bound).
    for expected in (_GRANDCHILD_A, _GRANDCHILD_B):
        assert calls.count(expected) == 1, (expected, calls)

    gustav = _person(graph, _GRANDCHILD_A)
    marta = _person(graph, _GRANDCHILD_B)
    assert gustav is not None and marta is not None
    # Each grandchild's own document merged its own stated death.
    assert gustav.death_year == "2000"
    assert gustav.fact_provenance["death_year"].document_url == _GRANDCHILD_A_URL
    assert marta.death_year == "1948"
    assert marta.fact_provenance["death_year"].document_url == _GRANDCHILD_B_URL
    # ... and both are individuals on the graph, not notes on their parents.
    assert gustav.depth_discovered == config.max_tree_search_depth
    assert marta.depth_discovered == config.max_tree_search_depth


def test_the_rollback_flag_restores_the_pre_fix_search(monkeypatch, tmp_path):
    """``search_family_sheet_children=False`` is the non-vacuous control.

    With the flag off the grandchildren are still recorded from their
    parent's sheet (INV-03: the person keeps a node and the edge), but their
    own names are never searched and their own documents never merge: the
    pre-fix behaviour, byte for byte, and proof the assertions above are the
    fix's doing rather than the fixture's.
    """
    calls, graph = _run_cold(monkeypatch, tmp_path, flag=False)

    assert calls[0] == _ROOT
    assert _CHILD in calls
    for not_searched in (_GRANDCHILD_A, _GRANDCHILD_B):
        assert not_searched not in calls
        person = _person(graph, not_searched)
        assert person is not None, "INV-03: the person is still recorded"
        assert person.death_year is None, "no own-document search, no own facts"


def test_depth_zero_stays_root_only(monkeypatch, tmp_path):
    """``max_tree_search_depth=0`` is the root-only contract: the fix never
    turns it into a child crawl."""
    calls, _graph = _run_cold(monkeypatch, tmp_path, depth=0)
    assert calls == [_ROOT]


# ---------------------------------------------------------------------------
# 2. Terminal-subject semantics: one search per discovered child, no cascade
# ---------------------------------------------------------------------------


def test_a_discovered_childs_own_document_discovers_nothing_further(
    monkeypatch, tmp_path,
):
    """A discovered child is a TERMINAL subject: its own sheet's children are
    recorded as people but never queued for a search of their own.

    Gustav's sheet names Konrad.  With the terminal contract Konrad exists on
    the graph and is never searched; without it the added path would cascade
    one more generation at the same depth.  The same pin covers the explicit
    subject / recall-seed contract the fix reuses.
    """
    calls, graph = _run_cold(monkeypatch, tmp_path)

    assert _GRANDCHILD_A in calls
    assert _GREAT_GRANDCHILD not in calls, "a terminal subject must not cascade"
    konrad = _person(graph, _GREAT_GRANDCHILD)
    assert konrad is not None, "INV-03: the child is still recorded as a person"
    # The edge from Gustav's sheet was recorded, so Konrad is reachable as a
    # relative -- he is simply not a search subject.
    assert konrad.id in {
        rel.person_b for rel in graph.relationships()
        if rel.type == "parent-child"
        and rel.person_a == _person(graph, _GRANDCHILD_A).id
    }


# ---------------------------------------------------------------------------
# 3. INV-03: only a recorded parent-child edge sources a search subject
# ---------------------------------------------------------------------------


def _rejected_edge_config(tmp_path) -> CrawlConfig:
    return CrawlConfig(
        given_name="Otto",
        surname="Tannberg",
        max_tree_search_depth=1,
        max_generations=5,
        max_requests=10,
        contact="test@example.invalid",
        output_dir=tmp_path,
        cache_dir=tmp_path / "cache",
    )


def test_a_withheld_parent_child_edge_never_sources_a_search(monkeypatch, tmp_path):
    """The sanity gate rejects a 1770 child of an 1880 parent: the child keeps
    its node and its INV-03 note, and no search subject is minted from the
    refused edge."""
    url = "https://example.invalid/t004_rejected_edge.txt"
    text = (
        "husband:   Tannberg       Otto             1 Jan 1880 Arzis\n"
        "children:                  Gustav           1 Jan 1770 Arzis\n"
    )
    calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, calls, docs={url: text}, hits={("Otto", "Tannberg"): [url]})

    graph = crawl.run_crawl(_rejected_edge_config(tmp_path), _LOGGER)

    assert calls == [("Otto", "Tannberg")]
    gustav = _person(graph, _GRANDCHILD_A)
    assert gustav is not None
    assert any(
        "Not linked as parent-child" in note
        for note in gustav.notes
    ), gustav.notes


# ---------------------------------------------------------------------------
# 4. N4: the polite-use posture is unchanged, test-pinned
# ---------------------------------------------------------------------------


def test_the_run_uses_one_polite_session_with_the_default_delay_and_contact(
    monkeypatch, tmp_path,
):
    """Exactly one PoliteSession serves every search and document fetch; its
    delay is the default 1 s and its contact rides in the User-Agent."""
    constructed: list[PoliteSession] = []
    seen: list[int] = []

    class RecordingPoliteSession(PoliteSession):
        def __init__(self, config, logger):
            super().__init__(config, logger)
            constructed.append(self)

    calls: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        seen.append(id(session))
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        seen.append(id(session))
        calls.append((given, surname))
        return [
            SearchHit(document_url=url, snippet=_DOCS[url])
            for url in _HITS.get((given, surname), [])
        ]

    def fake_fetch_document(session, url, logger):
        seen.append(id(session))
        return _DOCS.get(url, "")

    monkeypatch.setattr(crawl, "PoliteSession", RecordingPoliteSession)
    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = _cold_config(tmp_path)
    crawl.run_crawl(config, _LOGGER)

    assert len(constructed) == 1, "one session for the whole run"
    assert seen and set(seen) == {id(constructed[0])}
    session = constructed[0]
    assert session.config.request_delay_seconds == 1.0
    assert "contact: test@example.invalid" in session.session.headers["User-Agent"]


class _FrozenClock:
    """A monotonic clock that advances only by the sleeps it records."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class _StubResponse:
    def __init__(self, url: str, text: str) -> None:
        self.status_code = 200
        self.url = url
        self.text = text
        self.headers = {"Content-Type": "text/html"}

    def raise_for_status(self) -> None:
        return None


def test_the_default_one_second_spacing_is_enforced_by_the_session(monkeypatch, tmp_path):
    """The added search path rides the same throttle as every other request:
    the default 1 s spacing is real, not a config-only claim."""
    clock = _FrozenClock()
    monkeypatch.setattr(http_client, "time", clock)
    monkeypatch.setattr(
        requests.Session, "get",
        lambda self, url, **kwargs: _StubResponse(url, "synthetic"),
    )

    config = CrawlConfig(
        given_name=_ROOT[0],
        surname=_ROOT[1],
        contact="test@example.invalid",
        request_delay_seconds=1.0,
        cache_dir=tmp_path / "cache",
    )
    session = PoliteSession(config, _LOGGER)
    session.get("https://example.invalid/t004_first")
    session.get("https://example.invalid/t004_second")

    assert len(clock.sleeps) == 1
    assert clock.sleeps[0] == pytest.approx(1.0)


def test_the_added_search_path_obeys_the_request_budget(monkeypatch, tmp_path):
    """A real PoliteSession, mid-child budget cutoff: INV-04's documented soft
    overshoot finishes the in-flight child and stops -- the other discovered
    child is never started."""
    docs = dict(_DOCS)
    hits = dict(_HITS)
    search_calls: list[tuple[str, str]] = []

    def _install_transport_stub():
        def _stub_get(self, url, **kwargs):
            return _StubResponse(url, docs.get(url, "synthetic"))

        def _stub_post(self, url, **kwargs):
            return _StubResponse(url, "synthetic")

        monkeypatch.setattr(requests.Session, "get", _stub_get)
        monkeypatch.setattr(requests.Session, "post", _stub_post)

    _install_transport_stub()
    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        search_calls.append((given, surname))
        # The real PoliteSession does the counting and raises here.
        for query in (f"{given} {surname}", f"{surname} {given}"):
            session.post("https://example.invalid/t004_search", data={"query": query})
        return [
            SearchHit(document_url=url, snippet=docs[url])
            for url in hits.get((given, surname), [])
        ]

    def fake_fetch_document(session, url, logger):
        session.get(url)  # the real PoliteSession counts this fetch too
        return docs.get(url, "")

    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    constructed: list[PoliteSession] = []

    class RecordingPoliteSession(PoliteSession):
        def __init__(self, config, logger):
            super().__init__(config, logger)
            constructed.append(self)

    monkeypatch.setattr(crawl, "PoliteSession", RecordingPoliteSession)

    max_requests = 10
    config = _cold_config(tmp_path, max_requests=max_requests)
    config.use_cache = False
    config.cache_dir = None

    graph = crawl.run_crawl(config, _LOGGER)

    assert len(constructed) == 1
    session = constructed[0]
    # The run is bounded by the soft-budget overshoot, not by the crawl loop.
    assert session.allow_over_budget is True, "the budget must have cut the run"
    assert max_requests < session.request_count <= (
        max_requests + soft_budget_overshoot(1, config.max_docs_per_person)
    ), session.request_count
    assert ("Gustav", "Tannberg") in search_calls
    assert ("Marta", "Tannberg") not in search_calls, "the second child never started"
    # The in-flight child's own document still merged (INV-04).
    gustav = _person(graph, _GRANDCHILD_A)
    assert gustav is not None and gustav.death_year == "2000"


# ---------------------------------------------------------------------------
# 5. N5: the wrapper's scraped seam stays byte-stable
# ---------------------------------------------------------------------------

_FOUR_FORMATS = (
    "    -> %s (%s)",
    "    Request failed for %r / %s: %s",
    "Failed to fetch document %s: %s",
    "Crawl finished: %d people, %d relationships, %d requests used "
    "(%d served from cache).",
)


def test_the_wrapper_scraped_log_formats_and_query_orders_are_unchanged():
    """N5: the four log-format derivations the odessa_mcp wrapper scrapes and
    the two-order literal query survive the children fix byte-stable."""
    crawl_source = Path(crawl.__file__).read_text(encoding="utf-8")
    site_source = Path(crawl.__file__).parent.joinpath("site.py").read_text(encoding="utf-8")
    both = crawl_source + "\n" + site_source

    for fmt in _FOUR_FORMATS:
        assert fmt in both, fmt

    # The two word orders, still both issued for every category.
    assert 'given_first = f"{given} {surname}"' in site_source
    assert 'surname_first = f"{surname} {given}"' in site_source
    assert "for name in (given_first, surname_first)" in site_source


# ---------------------------------------------------------------------------
# 6. The operator's live case-001 signoff (env-gated; identities runtime-only)
# ---------------------------------------------------------------------------

_FIXTURE_PATH = Path(__file__).resolve().parent.parent / "verification-fixtures.json"


@pytest.mark.skipif(
    not os.environ.get("ODESSA_LIVE_TESTS"),
    reason="live odessa3.org signoff: set ODESSA_LIVE_TESTS=1 to run",
)
def test_live_case_001_children_are_reachable_by_their_own_names(tmp_path):
    """The gated operator signoff: one cold crawl from case-001's subject
    reaches every individual the fixture records.

    The fixture is referenced by its repo-root path and case id only; its
    identities are read at runtime and never copied into this file.  A live
    run needs the operator's contact (``ODESSA_LIVE_CONTACT``) and must be
    opted into explicitly.
    """
    if not _FIXTURE_PATH.exists():
        pytest.skip("verification-fixtures.json is not present in this checkout")
    contact = os.environ.get("ODESSA_LIVE_CONTACT")
    if not contact:
        pytest.skip("set ODESSA_LIVE_CONTACT for the live signoff")

    fixture = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
    case = next(c for c in fixture["cases"] if c["case_id"] == "case-001")

    config = CrawlConfig(
        given_name=case["given_name"],
        surname=case["surname"],
        max_tree_search_depth=2,
        max_generations=5,
        max_requests=int(os.environ.get("ODESSA_LIVE_MAX_REQUESTS", "60")),
        contact=contact,
        output_dir=tmp_path,
        cache_dir=tmp_path / "cache",
    )
    graph = crawl.run_crawl(config, _LOGGER)

    people = {
        (p.primary_given, p.primary_surname) for p in graph.people()
    }
    for individual in case["individuals"]:
        parts = individual["name"].split()
        assert (parts[0], parts[-1]) in people, (
            "case-001 individual not reached as an individual by a cold search"
        )
