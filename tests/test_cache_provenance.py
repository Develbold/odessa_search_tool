"""Provenance guards: every cache entry written by a real search or a
real crawl names the request that produced it (R013).

The two producers that actually know the context are wired in
``odessa_tool/site.py`` and ``odessa_tool/crawl.py``: ``run_search`` sets
``session.search_context`` around its single request, and the crawl's
hit loop sets it around each document fetch (the hit that surfaced the
document). ``site.discover_form``'s search-page GET runs with no context
and must honestly record empty name/category strings. The
stale-attribution guard pins the ``finally``-clear discipline: a request
issued after a search must not inherit that search's name.

Offline only, via the D-13 transport-stub pattern from
tests/test_invariants.py's INV-04 guards: ``requests.Session.get``/
``.post`` are replaced at the class level -- the session under test is
constructed inside ``crawl.run_crawl`` or directly by these tests and
never reaches the network. Unlike the INV-04 guards these runs cache to
a tmp ``cache_dir`` (``use_cache=True``), so every written entry can be
read back and its ``request`` record asserted.
"""

from __future__ import annotations

import logging

import pytest
import requests
from bs4 import BeautifulSoup

from odessa_tool import cache_store, crawl, site
from odessa_tool.config import CrawlConfig, ODESSA_BASE_URL, ODESSA_SEARCH_PAGE
from odessa_tool.http_client import PoliteSession, RequestBudgetExceeded
from odessa_tool.tui import CrawlState

from .conftest import load_fixture

_CATEGORY = "Bessarabian Collection"


def _parsed_form() -> dict:
    """Parse the committed search-page fixture exactly the way
    ``site.discover_form`` reads it live (same field extraction, same
    action absolutization), without needing a session -- so the cache
    keys asserted below are computed from the form the pipeline really
    used, not from a hardcoded guess."""
    soup = BeautifulSoup(load_fixture("search_form_page.html"), "lxml")
    form = soup.find("form")
    action = form.get("action", "")
    if action.startswith("http"):
        action_url = action
    elif action.startswith("/"):
        action_url = ODESSA_BASE_URL + action
    else:
        action_url = ODESSA_BASE_URL + "/" + action
    query_input = form.find("input", {"type": "text"})
    select_el = form.find("select")
    return {
        "action_url": action_url,
        "method": form.get("method", "get").lower(),
        "query_field_name": query_input.get("name", "query") if query_input else "query",
        "category_field_name": select_el.get("name", "db") if select_el else "db",
        "category_map": {
            opt.get_text(strip=True): opt.get("value", opt.get_text(strip=True))
            for opt in select_el.find_all("option")
        } if select_el else {},
    }


# The document URLs the committed search-results fixture links,
# absolutized the way parsing._absolutize does against ODESSA_BASE_URL.
_DOC_URLS = (
    ODESSA_BASE_URL + "/collections/families/stumpp_family.txt",
    ODESSA_BASE_URL + "/collections/obits/stumpp_obit.txt",
)

# A minimal synthetic family-group sheet (the same husband:/wife:/
# children: shape as tests/test_invariants.py's INV-04 text) served for
# every non-fixture URL, so the crawl's document-fetch path runs for
# real. Karl Stumpp is the project's standing long-dead public test
# subject (README.md, docs/test_subjects.md); the spouse and child are
# invented.
_DOC_TEXT = (
    "husband:   Stumpp          Karl              15 Jan 1896 Alexanderhilf\n"
    "wife:      Braun           Sophie             3 Mar 1899 Arzis\n"
    "children:                  Friedrich          9 Jul 1922 Arzis\n"
)


class _StubResponse:
    """Test-local response stand-in carrying exactly the four attributes
    and the one method site.py reads off a response -- ``status_code``,
    ``url``, ``text``, ``headers``, ``raise_for_status()`` -- modeled on
    tests/test_invariants.py's ``_Inv04StubResponse``."""

    def __init__(self, url: str, text: str, status_code: int = 200) -> None:
        self.status_code = status_code
        self.url = url
        self.text = text
        self.headers: dict[str, str] = {"Content-Type": "text/html"}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error for url: {self.url}")


def _install_transport_stub(monkeypatch, get_behaviour=None, post_behaviour=None):
    """Replace ``requests.Session.get``/``.post`` at the class level, not
    on an instance (D-13): the session under test is constructed inside
    ``crawl.run_crawl`` or by these tests and there is no single instance
    to patch. Dispatches the search page and the form's own action URL
    (the committed results fixture) and the synthetic document text for
    every other URL. ``get_behaviour``/``post_behaviour`` optionally
    replace the default dispatch (failure-path tests raising
    network/budget errors). Returns the call log."""
    search_form_html = load_fixture("search_form_page.html")
    search_results_html = load_fixture("search_results_dt.html")
    action_url = _parsed_form()["action_url"]
    calls: list[dict] = []

    def _stub_get(self, url, **kwargs):
        calls.append({"method": "GET", "url": url, "params": kwargs.get("params")})
        if get_behaviour is not None:
            return get_behaviour(url, **kwargs)
        if url == ODESSA_SEARCH_PAGE:
            return _StubResponse(url, search_form_html)
        if url == action_url:
            return _StubResponse(url, search_results_html)
        return _StubResponse(url, _DOC_TEXT)

    def _stub_post(self, url, **kwargs):
        calls.append({"method": "POST", "url": url, "data": kwargs.get("data")})
        if post_behaviour is not None:
            return post_behaviour(url, **kwargs)
        return _StubResponse(url, search_results_html)

    monkeypatch.setattr(requests.Session, "get", _stub_get)
    monkeypatch.setattr(requests.Session, "post", _stub_post)
    return calls


def _config(tmp_path, **overrides) -> CrawlConfig:
    defaults = dict(
        given_name="Karl", surname="Stumpp",
        categories=[_CATEGORY],
        request_delay_seconds=0,
        contact="test@example.invalid",
        use_cache=True,
        cache_dir=tmp_path / "cache",
    )
    defaults.update(overrides)
    return CrawlConfig(**defaults)


def _read_back_entries(cache_dir) -> dict[str, dict]:
    """Every entry written to the cache, keyed by its bare v1 sha256
    cache key (the filename minus its ``.json``/``.json.gz`` suffix).
    Fails the test if any written entry is unreadable or lacks a request
    record -- the R013 sweep over a whole run."""
    entries: dict[str, dict] = {}
    for path, entry in cache_store.iter_entries(cache_dir):
        assert entry is not None, f"entry {path.name} was written but cannot be read back"
        record = entry.get("request")
        assert record is not None, f"entry {path.name} was written without a request record (R013)"
        assert record.get("at"), f"entry {path.name}'s request record carries no fetched-at timestamp"
        name = path.name
        if name.endswith(cache_store.GZ_SUFFIX):
            key = name[: -len(cache_store.GZ_SUFFIX)]
        else:
            key = name[: -len(cache_store.PLAIN_SUFFIX)]
        entries[key] = entry
    return entries


def _entry_for(config: CrawlConfig, method: str, url: str,
               params: dict | None = None, data: dict | None = None) -> dict | None:
    key = cache_store.cache_key(method, url, params, data)
    return cache_store.read_entry(config.cache_dir, key)


def test_run_search_records_the_searched_name_and_category(monkeypatch, tmp_path):
    """A real ``run_search`` through a real PoliteSession caches its
    search under a request record naming the searched name and the
    display category (R013), and the ``finally`` leaves the session
    context-less once the search's single request window closes. The
    search-page GET that ``discover_form`` issued first honestly records
    empty name/category."""
    _install_transport_stub(monkeypatch)
    config = _config(tmp_path)
    logger = logging.getLogger("test_cache_provenance")
    session = PoliteSession(config, logger)

    form_config = site.discover_form(session, logger)
    name = "Stumpp Karl"
    hits = site.run_search(
        session, form_config, name, _CATEGORY, form_config["category_map"][_CATEGORY], logger,
    )

    assert hits, "the committed results fixture must parse into hits"
    assert session.search_context is None, (
        "run_search must clear the context in its finally once its single request window closes"
    )

    params = {
        form_config["query_field_name"]: name,
        form_config["category_field_name"]: form_config["category_map"][_CATEGORY],
    }
    entry = _entry_for(config, "GET", form_config["action_url"], params=params)
    assert entry is not None, "the search's own request must be written to the cache"
    record = entry["request"]
    assert record["search_name"] == name
    assert record["search_category"] == _CATEGORY
    assert record["method"] == "GET"
    assert record["url"] == form_config["action_url"]
    assert record["params"] == params
    assert record["data"] is None

    page_entry = _entry_for(config, "GET", ODESSA_SEARCH_PAGE)
    assert page_entry is not None, "the form-discovery GET must be written to the cache"
    assert page_entry["request"]["search_name"] == ""
    assert page_entry["request"]["search_category"] == ""


def test_run_search_records_the_post_branch_too(monkeypatch, tmp_path):
    """Both form-method branches set the context before issuing their
    single request: with the same fixture form switched to POST, the
    written record still names the search and records the POST body."""
    _install_transport_stub(monkeypatch)
    config = _config(tmp_path)
    logger = logging.getLogger("test_cache_provenance")
    session = PoliteSession(config, logger)

    form_config = dict(_parsed_form())
    form_config["method"] = "post"
    name = "Karl Stumpp"
    hits = site.run_search(
        session, form_config, name, _CATEGORY, form_config["category_map"][_CATEGORY], logger,
    )

    assert hits
    assert session.search_context is None
    params = {
        form_config["query_field_name"]: name,
        form_config["category_field_name"]: form_config["category_map"][_CATEGORY],
    }
    entry = _entry_for(config, "POST", form_config["action_url"], data=params)
    assert entry is not None, "the POST search must be written to the cache"
    record = entry["request"]
    assert record["search_name"] == name
    assert record["search_category"] == _CATEGORY
    assert record["method"] == "POST"
    assert record["data"] == params
    assert record["params"] is None


def test_a_contextless_get_after_a_search_does_not_inherit_the_search(monkeypatch, tmp_path):
    """The stale-attribution guard: because ``run_search`` clears the
    context in its ``finally``, a later, unrelated request issued on the
    same session honestly records empty name/category instead of the
    previous search's name -- the failure mode a forgotten clear would
    produce."""
    _install_transport_stub(monkeypatch)
    config = _config(tmp_path)
    logger = logging.getLogger("test_cache_provenance")
    session = PoliteSession(config, logger)

    form_config = site.discover_form(session, logger)
    site.run_search(
        session, form_config, "Karl Stumpp", _CATEGORY, form_config["category_map"][_CATEGORY], logger,
    )

    other_url = ODESSA_BASE_URL + "/help.html"
    session.get(other_url)

    entry = _entry_for(config, "GET", other_url)
    assert entry is not None
    record = entry["request"]
    assert record["search_name"] == "", (
        "a context-less GET issued after a search must not inherit the search's name"
    )
    assert record["search_category"] == ""


def test_the_context_is_cleared_when_a_search_fails_on_the_network(monkeypatch, tmp_path):
    """A network failure inside the request window must not leak the
    search's context onto later requests: ``run_search`` swallows the
    error into no hits, and the ``finally`` still cleared the context.
    No entry is written for a request that never produced a response."""
    form_fields = _parsed_form()

    def failing_get(url, **kwargs):
        if url == form_fields["action_url"]:
            raise requests.ConnectionError("stub network down")
        if url == ODESSA_SEARCH_PAGE:
            return _StubResponse(url, load_fixture("search_form_page.html"))
        return _StubResponse(url, _DOC_TEXT)

    _install_transport_stub(monkeypatch, get_behaviour=failing_get)
    config = _config(tmp_path)
    logger = logging.getLogger("test_cache_provenance")
    session = PoliteSession(config, logger)

    form_config = site.discover_form(session, logger)
    hits = site.run_search(
        session, form_config, "Karl Stumpp", _CATEGORY, form_config["category_map"][_CATEGORY], logger,
    )

    assert hits == [], "a network failure is swallowed into no hits, not a crash"
    assert session.search_context is None, (
        "the finally must clear the context even when the request failed"
    )
    params = {
        form_config["query_field_name"]: "Karl Stumpp",
        form_config["category_field_name"]: form_config["category_map"][_CATEGORY],
    }
    assert _entry_for(config, "GET", form_fields["action_url"], params=params) is None, (
        "a request that never produced a response must not be cached"
    )


def test_the_context_is_cleared_when_the_budget_is_exceeded_mid_search(monkeypatch, tmp_path):
    """``RequestBudgetExceeded`` re-raised out of ``run_search`` must
    pass through the ``finally`` too: the real budget guard trips (the
    search page spent the budget), the exception propagates, and the
    session is left context-less for whatever runs next."""
    _install_transport_stub(monkeypatch)
    config = _config(tmp_path, max_requests=1)
    logger = logging.getLogger("test_cache_provenance")
    session = PoliteSession(config, logger)

    form_config = site.discover_form(session, logger)
    with pytest.raises(RequestBudgetExceeded):
        site.run_search(
            session, form_config, "Karl Stumpp", _CATEGORY,
            form_config["category_map"][_CATEGORY], logger,
        )

    assert session.search_context is None, (
        "the finally must clear the context even when the budget exception propagates"
    )


def test_crawl_records_provenance_on_every_entry_it_writes(monkeypatch, tmp_path):
    """End to end with the real ``run_crawl``: the form-discovery GET
    honestly records empty name/category, both name-order searches
    record the name actually queried, and every document entry records
    the search hit that surfaced it (R013). ``max_tree_search_depth=0``
    keeps the crawl to the root person so the entry set is exactly
    enumerable."""
    _install_transport_stub(monkeypatch)
    config = _config(tmp_path, max_tree_search_depth=0, max_requests=50, max_docs_per_person=2)
    logger = logging.getLogger("test_cache_provenance")
    graph = crawl.run_crawl(config, logger)
    assert list(graph.people()), "the fixtures must parse into people"

    entries = _read_back_entries(config.cache_dir)
    form = _parsed_form()

    # The search-page GET ran with no context: honest empties.
    page_key = cache_store.cache_key("GET", ODESSA_SEARCH_PAGE, None, None)
    assert page_key in entries, "the form-discovery GET must be cached"
    page_record = entries[page_key]["request"]
    assert page_record["method"] == "GET"
    assert page_record["url"] == ODESSA_SEARCH_PAGE
    assert page_record["search_name"] == ""
    assert page_record["search_category"] == ""

    # Both exact name orders and the proximity query were searched; each
    # search entry names the query it actually issued.
    category_value = form["category_map"][_CATEGORY]
    for name in ("Karl Stumpp", "Stumpp Karl", "Karl w/100 Stumpp"):
        params = {form["query_field_name"]: name, form["category_field_name"]: category_value}
        key = cache_store.cache_key("GET", form["action_url"], params, None)
        assert key in entries, f"the {name!r} search must be cached"
        record = entries[key]["request"]
        assert record["search_name"] == name
        assert record["search_category"] == _CATEGORY

    # Every document entry records the hit that surfaced it. The kept
    # hits come from the first (given-first) query -- search_all_
    # categories dedupes per category, keeping the first occurrence --
    # so the recorded search_name is the given-first spelling.
    doc_entries = {
        path: entry for path, entry in entries.items()
        if entry["request"]["method"] == "GET" and entry["request"]["url"] in _DOC_URLS
    }
    assert len(doc_entries) == len(_DOC_URLS), (
        "both linked documents must have been fetched and cached"
    )
    for path, entry in doc_entries.items():
        record = entry["request"]
        assert record["search_name"] == "Karl Stumpp", (
            f"document entry {path} must carry the hit's search name, got {record['search_name']!r}"
        )
        assert record["search_category"] == _CATEGORY

    # The whole run wrote exactly: form discovery, three searches (two
    # exact name orders plus proximity) and two documents.
    assert len(entries) == 6, (
        f"expected exactly the form-discovery GET, the three search queries and the two "
        f"document GETs; got {sorted(entries)}"
    )


def test_the_over_budget_document_retry_stays_inside_the_searchs_window(monkeypatch, tmp_path):
    """crawl.py's ``finally`` wraps BOTH fetch attempts -- the normal
    call and the budget-exhausted retry -- so the entry written by the
    retry (not just the first attempt) records the hit's search name and
    category. The budget is sized to cover exactly form discovery plus
    the two name-order searches, so the first document fetch trips the
    real budget guard and crawl.py's over-budget retry plays out for
    real."""
    _install_transport_stub(monkeypatch)
    config = _config(tmp_path, max_tree_search_depth=0, max_requests=3, max_docs_per_person=2)
    logger = logging.getLogger("test_cache_provenance")
    state = CrawlState()
    crawl.run_crawl(config, logger, state)

    assert state.session.request_count > config.max_requests, (
        "the scenario must genuinely trip the budget mid-documents for the retry path to be exercised"
    )
    assert state.session.search_context is None, (
        "the crawl must leave the session context-less when it returns"
    )

    entries = _read_back_entries(config.cache_dir)
    doc_entries = {
        path: entry for path, entry in entries.items()
        if entry["request"]["method"] == "GET" and entry["request"]["url"] in _DOC_URLS
    }
    assert doc_entries, "documents must have been fetched (including the over-budget retry)"
    for path, entry in doc_entries.items():
        record = entry["request"]
        assert record["search_name"] == "Karl Stumpp", (
            f"the retry-written entry {path} must still carry the hit's search name, "
            f"got {record['search_name']!r}"
        )
        assert record["search_category"] == _CATEGORY