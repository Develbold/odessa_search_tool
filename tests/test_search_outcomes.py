"""Per-category search outcome telemetry (R143 / FR-04).

``search_all_categories`` already computes, per category, how many query
orders it attempted and how many hits survived dedup and the village
filter.  ``run_search`` already knows when an order died with a network/
HTTP error -- but it logs a WARNING and returns ``[]``, which is
indistinguishable from a genuinely empty result.  These tests pin the
counts-only records that close that gap: one per searched category with an
``empty`` / ``kept`` / ``error`` outcome, and the exception-kind list that
lets the error case be recognised without storing any message text.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import site
from odessa_tool.config import CrawlConfig
from odessa_tool.http_client import CacheMissError, RequestBudgetExceeded
from odessa_tool.models import SearchHit

_CATEGORY_MAP = {
    "Bessarabian Collection": "bess",
    "Bibliography": "bib",
}

_FORM_CONFIG = {
    "action_url": "https://example.invalid/search.cgi",
    "method": "get",
    "query_field_name": "query",
    "category_field_name": "db",
    "category_map": _CATEGORY_MAP,
}


class _FakeSession:
    """The telemetry accumulators a real PoliteSession now owns, plus the
    run config the search path reads. Requests are stubbed separately."""

    def __init__(self, categories: list[str], proximity_search: bool = True):
        self.config = CrawlConfig(
            given_name="Karl", surname="Stumpp",
            contact="test@example.invalid", categories=categories,
            proximity_search=proximity_search,
        )
        self.search_outcomes: list[dict] = []
        self.search_error_kinds: list[str] = []
        self.search_context: dict | None = None


class _Response:
    def __init__(self, status_code: int = 200, text: str = ""):
        self.status_code = status_code
        self.text = text
        self.url = "https://example.invalid/result"
        self.headers = {"Content-Type": "text/html"}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


# ----------------------------------------------------------------------
# run_search: the error-kind accumulator
# ----------------------------------------------------------------------


class _RequestSession(_FakeSession):
    def __init__(self, *, response=None, error=None):
        super().__init__(categories=[])
        self._response = response
        self._error = error

    def _do_request(self):
        if self._error is not None:
            raise self._error
        return self._response

    def get(self, *args, **kwargs):
        return self._do_request()

    def post(self, *args, **kwargs):
        return self._do_request()


def _run_one_search(session) -> list[SearchHit]:
    return site.run_search(
        session, _FORM_CONFIG, "Karl Stumpp", "Bessarabian Collection", "bess",
        logging.getLogger("test_search_outcomes"),
    )


def test_run_search_records_the_exception_type_on_a_network_failure():
    class ConnectionReset(OSError):
        pass

    session = _RequestSession(error=ConnectionReset("connection reset"))
    assert _run_one_search(session) == []
    assert session.search_error_kinds == ["ConnectionReset"]


def test_run_search_records_nothing_on_success():
    session = _RequestSession(response=_Response(text="<html></html>"))
    _run_one_search(session)
    assert session.search_error_kinds == []


def test_run_search_leaves_the_accumulator_untouched_on_budget_exhaustion():
    session = _RequestSession(error=RequestBudgetExceeded("budget"))
    with pytest.raises(RequestBudgetExceeded):
        _run_one_search(session)
    assert session.search_error_kinds == []


def test_run_search_leaves_the_accumulator_untouched_on_a_cache_miss_abort():
    session = _RequestSession(error=CacheMissError("cache-only replay"))
    with pytest.raises(CacheMissError):
        _run_one_search(session)
    assert session.search_error_kinds == []


# ----------------------------------------------------------------------
# search_all_categories: one counts-only record per category
# ----------------------------------------------------------------------


def _run_categories(monkeypatch, session, *, hits_by_category=None, errors=None):
    """Drive the real search_all_categories with stubbed run_search.

    ``hits_by_category`` maps display name -> list of SearchHit per order.
    ``errors`` is a set of display names whose every order should simulate
    a swallowed network error (recorded on the session like the real
    ``run_search`` does).
    """
    hits_by_category = hits_by_category or {}
    errors = errors or set()

    def fake_run_search(session, form_config, name, category_display, category_value, logger):
        if category_display in errors:
            # Mirror site.run_search's generic error branch: record the kind
            # and return no hits.
            session.search_error_kinds.append("ConnectionReset")
            return []
        return list(hits_by_category.get(category_display, []))

    monkeypatch.setattr(site, "run_search", fake_run_search)
    site.search_all_categories(
        session, _FORM_CONFIG, "Karl", "Stumpp",
        logging.getLogger("test_search_outcomes"), [], 20,
    )


def _hit(url: str) -> SearchHit:
    return SearchHit(title="t", snippet="s", document_url=url)


def test_zero_hit_category_records_empty(monkeypatch):
    session = _FakeSession(categories=[])
    _run_categories(monkeypatch, session)
    assert [r["outcome"] for r in session.search_outcomes] == ["empty", "empty"]
    empty = session.search_outcomes[0]
    assert empty["hits"] == 0
    assert empty["kept"] == 0


def test_category_with_surviving_hits_records_kept(monkeypatch):
    session = _FakeSession(categories=["Bessarabian Collection"])
    _run_categories(
        monkeypatch, session,
        hits_by_category={"Bessarabian Collection": [_hit("https://x/1")]},
    )
    assert len(session.search_outcomes) == 1
    record = session.search_outcomes[0]
    assert record["outcome"] == "kept"
    assert record["kept"] == 1
    # The same document returned by all three orders dedups to one hit.
    assert record["hits"] == 3


def test_an_errored_order_records_error_even_when_other_orders_hit(monkeypatch):
    session = _FakeSession(categories=["Bessarabian Collection"])

    calls = {"n": 0}

    def fake_run_search(session, form_config, name, category_display, category_value, logger):
        calls["n"] += 1
        if calls["n"] == 1:
            session.search_error_kinds.append("ConnectionReset")
            return []
        return [_hit(f"https://x/{calls['n']}")]

    monkeypatch.setattr(site, "run_search", fake_run_search)
    site.search_all_categories(
        session, _FORM_CONFIG, "Karl", "Stumpp",
        logging.getLogger("test_search_outcomes"), [], 20,
    )
    record = session.search_outcomes[0]
    assert record["outcome"] == "error"
    # The successful orders are still counted honestly.
    assert record["hits"] == 2
    assert record["kept"] == 2


def test_a_fully_errored_category_still_records_error(monkeypatch):
    session = _FakeSession(categories=["Bessarabian Collection"])
    _run_categories(monkeypatch, session, errors={"Bessarabian Collection"})
    record = session.search_outcomes[0]
    assert record["outcome"] == "error"
    assert record["hits"] == 0
    assert record["kept"] == 0


def test_orders_attempted_is_two_without_proximity_and_three_with_it(monkeypatch):
    for proximity, expected in ((False, 2), (True, 3)):
        session = _FakeSession(categories=["Bessarabian Collection"], proximity_search=proximity)
        _run_categories(monkeypatch, session)
        assert session.search_outcomes[0]["orders_attempted"] == expected


def test_record_shape_is_counts_only_in_fixed_key_order(monkeypatch):
    session = _FakeSession(categories=["Bessarabian Collection"])
    _run_categories(monkeypatch, session)
    record = session.search_outcomes[0]
    assert list(record) == ["category", "orders_attempted", "hits", "kept", "outcome"]
    assert record["category"] == "Bessarabian Collection"
    for key in ("orders_attempted", "hits", "kept"):
        assert isinstance(record[key], int)
    assert record["outcome"] in {"kept", "empty", "error"}


def test_a_session_without_the_accumulators_is_tolerated(monkeypatch):
    """Every existing caller/stub keeps working: no attribute is required."""

    class _Bare:
        def __init__(self):
            self.config = CrawlConfig(
                given_name="Karl", surname="Stumpp",
                contact="test@example.invalid", categories=[],
            )

    def fake_run_search(session, form_config, name, category_display, category_value, logger):
        return []

    monkeypatch.setattr(site, "run_search", fake_run_search)
    assert site.search_all_categories(
        _Bare(), _FORM_CONFIG, "Karl", "Stumpp",
        logging.getLogger("test_search_outcomes"), [], 20,
    ) == []
