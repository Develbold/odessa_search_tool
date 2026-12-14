"""Per-category search outcome telemetry (R143 / FR-04).

``search_all_categories`` already computes, per category, which query
orders it attempted and how many hits survived dedup and the village
filter.  ``run_search`` already knows when an order died with a network/
HTTP error -- but it logs a WARNING and returns ``[]``, which is
indistinguishable from a genuinely empty result.  These tests pin the
per-category records that close that gap: one per searched category with an
``empty`` / ``kept`` / ``error`` outcome, the attempted search orders (the
caller-supplied search subjects -- in a multi-person crawl, crawl-discovered
relatives included -- never hit titles, snippets or row text), and the
exception-kind list that lets the error case be recognised without storing
any message text.
"""

from __future__ import annotations

import json
import logging

import pytest

from odessa_tool import crawl, site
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
# search_all_categories: one record per category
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


def test_record_carries_the_attempted_orders_name_list(monkeypatch):
    """FR-04: the record names the search orders it attempted -- the exact
    caller-supplied strings, given-first then surname-first, plus the
    proximity form when that query is enabled."""
    window = site.PROXIMITY_SEARCH_WINDOW
    session = _FakeSession(categories=["Bessarabian Collection"])
    _run_categories(monkeypatch, session)
    assert session.search_outcomes[0]["orders"] == [
        "Karl Stumpp", "Stumpp Karl", f"Karl w/{window} Stumpp",
    ]


def test_orders_name_list_always_matches_the_attempted_count(monkeypatch):
    for proximity, expected in ((False, 2), (True, 3)):
        session = _FakeSession(categories=["Bessarabian Collection"], proximity_search=proximity)
        _run_categories(monkeypatch, session)
        record = session.search_outcomes[0]
        assert isinstance(record["orders"], list)
        assert all(isinstance(order, str) for order in record["orders"])
        assert len(record["orders"]) == record["orders_attempted"] == expected


def test_record_shape_is_fixed_key_order_with_the_caller_orders(monkeypatch):
    session = _FakeSession(categories=["Bessarabian Collection"])
    _run_categories(monkeypatch, session)
    record = session.search_outcomes[0]
    assert list(record) == [
        "category", "orders", "orders_attempted", "hits", "kept", "outcome",
    ]
    assert record["category"] == "Bessarabian Collection"
    assert isinstance(record["orders"], list)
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


# ----------------------------------------------------------------------
# crawl.write_search_outcomes: the persisted artefact's contract
# ----------------------------------------------------------------------

# Synthetic caller-supplied search subjects only (INV-05): the record may
# name the orders the caller itself searched, never a discovered name.
_CALLER_ORDERS = ["Karl Stumpp", "Stumpp Karl"]
_CALLER_ORDERS_WITH_PROXIMITY = [
    *_CALLER_ORDERS, f"Karl w/{site.PROXIMITY_SEARCH_WINDOW} Stumpp",
]


def _records() -> list[dict]:
    return [
        {
            "category": "Bessarabian Collection",
            "orders": _CALLER_ORDERS_WITH_PROXIMITY,
            "orders_attempted": 3,
            "hits": 4,
            "kept": 2,
            "outcome": "kept",
        },
        {
            "category": "Bibliography",
            "orders": _CALLER_ORDERS,
            "orders_attempted": 2,
            "hits": 0,
            "kept": 0,
            "outcome": "empty",
        },
        {
            "category": "Odessa Gazette",
            "orders": _CALLER_ORDERS_WITH_PROXIMITY,
            "orders_attempted": 3,
            "hits": 1,
            "kept": 0,
            "outcome": "error",
        },
    ]


def _write(tmp_path):
    path = tmp_path / "fresh-output" / f"Weber_Otto{crawl.SEARCH_OUTCOMES_SUFFIX}"
    payload = crawl.write_search_outcomes(_records(), path)
    return payload, path


def test_writer_suffix_is_the_documented_name():
    assert crawl.SEARCH_OUTCOMES_SUFFIX == "_search_outcomes.json"


def test_writer_creates_the_parent_directory(tmp_path):
    _, path = _write(tmp_path)
    assert path.is_file()
    assert path.parent == tmp_path / "fresh-output"


def test_writer_has_fixed_top_level_key_order_and_trailing_newline(tmp_path):
    _, path = _write(tmp_path)
    raw = path.read_bytes()
    assert list(json.loads(raw)) == ["categories"]
    assert raw.endswith(b"\n")


def test_writer_is_byte_identical_across_two_writes(tmp_path):
    _, first = _write(tmp_path / "a")
    _, second = _write(tmp_path / "b")
    assert first.read_bytes() == second.read_bytes()


def test_writer_returns_the_payload_it_wrote(tmp_path):
    payload, path = _write(tmp_path)
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert payload == on_disk
    assert payload["categories"] == _records()


def test_writer_shape_is_category_orders_and_counts_only(tmp_path):
    """Category strings, the caller's own search orders, integer counts and an
    outcome enum only: no hit title, snippet or row text anywhere (INV-05)."""
    _, path = _write(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    allowed = {"category", "orders", "orders_attempted", "hits", "kept", "outcome"}
    caller_orders = set(_CALLER_ORDERS_WITH_PROXIMITY)

    for record in payload["categories"]:
        assert set(record) == allowed
        assert isinstance(record["category"], str)
        assert isinstance(record["orders"], list)
        # Every recorded name is one the caller itself supplied as a subject.
        assert set(record["orders"]) <= caller_orders
        for key in ("orders_attempted", "hits", "kept"):
            assert isinstance(record[key], int)
        assert record["outcome"] in {"kept", "empty", "error"}


def test_a_category_with_zero_search_attempts_persists_an_empty_orders_list(tmp_path):
    """Zero attempts is an empty list -- never ``None``, never a failure."""
    record = {
        "category": "History Books",
        "orders": [],
        "orders_attempted": 0,
        "hits": 0,
        "kept": 0,
        "outcome": "empty",
    }
    path = tmp_path / "fresh-output" / f"Weber_Otto{crawl.SEARCH_OUTCOMES_SUFFIX}"
    payload = crawl.write_search_outcomes([record], path)

    assert payload["categories"][0]["orders"] == []
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["categories"][0]["orders"] == []


# ----------------------------------------------------------------------
# Crawl wiring: written next to the tier histogram, never fatal
# ----------------------------------------------------------------------

_ROOT_DOC_URL = "https://example.invalid/otto_family.txt"
_ROOT_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
)
_CHILD_DOC_URL = "https://example.invalid/karl_family.txt"
_CHILD_TEXT = (
    "husband:   Weber           Karl             1 Jan 1925 Arzis\n"
    "wife:      Kessler         Lydia            1 Jan 1927 Arzis\n"
)

_CRAWL_LOG = logging.getLogger("test_search_outcomes_crawl")


class _Transport:
    """Stub transport for crawl-level wiring tests.

    ``search_all_categories`` is stubbed (T02 exercises the writer wiring);
    the stub records one per-category outcome per searched person on the real
    session, exactly as ``site.search_all_categories`` would.
    """

    def __init__(self) -> None:
        self.searches: list[tuple[str, str]] = []

    def discover_form(self, session, logger):
        return {}

    def search_all_categories(
        self, session, form_config, given, surname, logger,
        village_filter, max_hits, state=None,
    ):
        self.searches.append((given, surname))
        session.search_outcomes.append({
            "category": "Bessarabian Collection",
            "orders": [
                f"{given} {surname}",
                f"{surname} {given}",
                f"{given} w/{site.PROXIMITY_SEARCH_WINDOW} {surname}",
            ],
            "orders_attempted": 3,
            "hits": 1,
            "kept": 1,
            "outcome": "kept",
        })
        if (given, surname) == ("Otto", "Weber"):
            return [SearchHit(document_url=_ROOT_DOC_URL, snippet=_ROOT_TEXT)]
        if (given, surname) == ("Karl", "Weber"):
            return [SearchHit(document_url=_CHILD_DOC_URL, snippet=_CHILD_TEXT)]
        return []

    def fetch_document(self, session, url, logger):
        return {_ROOT_DOC_URL: _ROOT_TEXT, _CHILD_DOC_URL: _CHILD_TEXT}.get(url, "")


def _install_transport(monkeypatch) -> _Transport:
    transport = _Transport()
    monkeypatch.setattr(crawl, "discover_form", transport.discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", transport.search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", transport.fetch_document)
    return transport


def _crawl_config(tmp_path):
    return CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
        output_dir=tmp_path / "results",
        cache_dir=tmp_path / "cache",
        use_cache=False,
    )


def test_crawl_writes_outcomes_next_to_the_tier_histogram(tmp_path, monkeypatch, caplog):
    transport = _install_transport(monkeypatch)

    with caplog.at_level(logging.INFO, logger=_CRAWL_LOG.name):
        crawl.run_crawl(_crawl_config(tmp_path), _CRAWL_LOG)

    output_dir = tmp_path / "results"
    outcomes_path = output_dir / f"Weber_Otto{crawl.SEARCH_OUTCOMES_SUFFIX}"
    histogram_path = output_dir / f"Weber_Otto{crawl.TIER_HISTOGRAM_SUFFIX}"
    assert outcomes_path.is_file()
    assert histogram_path.is_file()
    assert outcomes_path.parent == histogram_path.parent

    payload = json.loads(outcomes_path.read_text(encoding="utf-8"))
    assert list(payload) == ["categories"]
    # One record per person actually searched, all classifying as kept.
    assert len(payload["categories"]) == len(transport.searches)
    assert [record["outcome"] for record in payload["categories"]] == [
        "kept"
    ] * len(transport.searches)

    messages = [record.getMessage() for record in caplog.records]
    assert any(
        message.startswith("Wrote search outcomes:")
        and str(outcomes_path) in message
        and f"{len(transport.searches)} category searches" in message
        and "kept" in message
        for message in messages
    ), messages


def _graph_shape(graph) -> tuple[list[str], list[tuple[str, str, str]]]:
    """The graph as observable, order-insensitive structure (no ids)."""
    people = sorted(person.display_name() for person in graph.people())
    relationships = sorted(
        (rel.type, rel.person_a, rel.person_b) for rel in graph.relationships()
    )
    return people, relationships


def test_writer_failure_warns_and_never_fails_the_crawl(tmp_path, monkeypatch, caplog):
    _install_transport(monkeypatch)

    # A control run with the writer intact: the failure run below must return
    # exactly this graph (people AND relationships) -- a diagnostic artefact
    # can never change what the graph sees.
    control = crawl.run_crawl(_crawl_config(tmp_path / "control"), _CRAWL_LOG)
    caplog.clear()

    def boom(records, path):
        raise OSError("deliberate write failure")

    monkeypatch.setattr(crawl, "write_search_outcomes", boom)

    with caplog.at_level(logging.INFO, logger=_CRAWL_LOG.name):
        graph = crawl.run_crawl(_crawl_config(tmp_path / "failed"), _CRAWL_LOG)

    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING
        and record.getMessage().startswith("Search outcomes failed")
    ]
    assert len(warnings) == 1, warnings
    assert "OSError" in warnings[0]
    assert "deliberate write failure" in warnings[0]

    # Non-fatal: the crawl still returns the full graph (the same graph the
    # tier histogram describes), and no partial artefact is left behind.
    histogram = json.loads(
        (tmp_path / "failed" / "results" / f"Weber_Otto{crawl.TIER_HISTOGRAM_SUFFIX}")
        .read_text(encoding="utf-8")
    )
    assert len(list(graph.people())) == histogram["graph_people"] == 2
    assert _graph_shape(graph) == _graph_shape(control)
    assert not (
        tmp_path / "failed" / "results" / f"Weber_Otto{crawl.SEARCH_OUTCOMES_SUFFIX}"
    ).exists()


def test_writer_tolerates_an_empty_record_list(tmp_path):
    path = tmp_path / "empty" / f"Weber_Otto{crawl.SEARCH_OUTCOMES_SUFFIX}"
    payload = crawl.write_search_outcomes([], path)

    assert payload == {"categories": []}
    assert json.loads(path.read_text(encoding="utf-8")) == {"categories": []}


# ----------------------------------------------------------------------
# End-to-end acceptance: the REAL search_all_categories through run_crawl
# ----------------------------------------------------------------------

#: Three categories so one person's search can prove all three outcomes.
_CRAWL_FORM_CONFIG = {
    "action_url": "https://example.invalid/search.cgi",
    "method": "get",
    "query_field_name": "query",
    "category_field_name": "db",
    "category_map": {
        "Bessarabian Collection": "bess",
        "Bibliography": "bib",
        "Odessa Gazette": "gaz",
    },
}

_ACCEPTANCE_DOC_URL = "https://example.invalid/acceptance.txt"


def _acceptance_run_search(session, form_config, name, category_display, category_value, logger):
    """Simulate the three per-category states through the real caller.

    ``search_all_categories`` (real, unpatched) snapshots
    ``session.search_error_kinds`` per category, so appending here is what its
    error branch would do -- the real ``run_search`` does exactly this.
    """
    if category_display == "Bessarabian Collection":
        return [SearchHit(document_url=_ACCEPTANCE_DOC_URL, snippet="")]
    if category_display == "Bibliography":
        if session.search_error_kinds is not None:
            session.search_error_kinds.append("ConnectionReset")
        return []
    return []  # Odessa Gazette: genuinely nothing


def _install_real_search(monkeypatch) -> None:
    """Stub only the seams around the real search path.

    ``crawl.search_all_categories`` is deliberately NOT stubbed: this is the
    end-to-end acceptance path through the real orchestrator, the real
    ``site.search_all_categories`` and the real ``PoliteSession``.
    """
    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: _CRAWL_FORM_CONFIG)
    monkeypatch.setattr(crawl, "fetch_document", lambda session, url, logger: "")
    monkeypatch.setattr(site, "run_search", _acceptance_run_search)


def test_real_search_path_persists_empty_error_and_kept_through_run_crawl(
    tmp_path, monkeypatch
):
    _install_real_search(monkeypatch)

    graph = crawl.run_crawl(_crawl_config(tmp_path), _CRAWL_LOG)

    output_dir = tmp_path / "results"
    outcomes_path = output_dir / f"Weber_Otto{crawl.SEARCH_OUTCOMES_SUFFIX}"
    histogram_path = output_dir / f"Weber_Otto{crawl.TIER_HISTOGRAM_SUFFIX}"
    assert outcomes_path.is_file()
    assert histogram_path.is_file()
    assert outcomes_path.parent == histogram_path.parent

    payload = json.loads(outcomes_path.read_text(encoding="utf-8"))
    assert list(payload) == ["categories"]
    records = payload["categories"]
    # One person searched, one record per category in form-map order.
    assert len(records) == 3, records
    assert [record["outcome"] for record in records] == ["kept", "error", "empty"]
    assert [record["category"] for record in records] == [
        "Bessarabian Collection", "Bibliography", "Odessa Gazette",
    ]

    kept, error, empty = records
    # The kept category: three orders returned the same document, deduped to
    # one surviving hit (hits counts raw, kept counts survivors).
    assert (kept["orders_attempted"], kept["hits"], kept["kept"]) == (3, 3, 1)
    assert (empty["orders_attempted"], empty["hits"], empty["kept"]) == (3, 0, 0)
    # The errored category is distinguishable from the empty one.
    assert (error["orders_attempted"], error["hits"], error["kept"]) == (3, 0, 0)

    # The hit carried no row text, so the graph holds only the root person.
    assert len(list(graph.people())) == 1

    # INV-05: the only name values are the search orders the caller supplied
    # as its own subjects -- never a hit title, snippet, row text or
    # exception message.
    serialized = outcomes_path.read_text(encoding="utf-8")
    assert "ConnectionReset" not in serialized
    for record in records:
        assert isinstance(record["orders"], list)
        assert record["orders"] == [
            "Otto Weber", "Weber Otto",
            f"Otto w/{site.PROXIMITY_SEARCH_WINDOW} Weber",
        ]


def test_telemetry_write_leaves_the_graph_byte_identical(tmp_path, monkeypatch):
    """Writing the artefact (or not) changes nothing the graph sees, and the
    tier histogram agrees with the returned graph."""
    _install_real_search(monkeypatch)
    control = crawl.run_crawl(_crawl_config(tmp_path / "with-artefact"), _CRAWL_LOG)

    # A run whose writer is a no-op: same transport, same real search path.
    monkeypatch.setattr(
        crawl, "write_search_outcomes",
        lambda records, path: {"categories": records},
    )
    without_artefact = crawl.run_crawl(_crawl_config(tmp_path / "without-artefact"), _CRAWL_LOG)

    assert _graph_shape(control) == _graph_shape(without_artefact)

    histogram = json.loads(
        (
            tmp_path / "with-artefact" / "results"
            / f"Weber_Otto{crawl.TIER_HISTOGRAM_SUFFIX}"
        ).read_text(encoding="utf-8")
    )
    assert histogram["graph_people"] == len(list(control.people()))
    assert sum(histogram["graph_tiers"].values()) == histogram["graph_people"]
    assert not (
        tmp_path / "without-artefact" / "results"
        / f"Weber_Otto{crawl.SEARCH_OUTCOMES_SUFFIX}"
    ).exists()


def test_telemetry_recording_is_a_pure_observer(tmp_path, monkeypatch):
    """A session that discards every telemetry append still produces the
    same graph, and an honestly empty artefact (no fabricated counts)."""
    _install_real_search(monkeypatch)
    control = crawl.run_crawl(_crawl_config(tmp_path / "recording"), _CRAWL_LOG)

    class _DiscardList(list):
        def append(self, item):  # recording is deliberately a no-op
            pass

    class _NoTelemetrySession(crawl.PoliteSession):
        def __init__(self, config, logger):
            super().__init__(config, logger)
            self.search_outcomes = _DiscardList()
            self.search_error_kinds = _DiscardList()

    monkeypatch.setattr(crawl, "PoliteSession", _NoTelemetrySession)
    silent = crawl.run_crawl(_crawl_config(tmp_path / "silent"), _CRAWL_LOG)

    assert _graph_shape(control) == _graph_shape(silent)
    silent_payload = json.loads(
        (
            tmp_path / "silent" / "results"
            / f"Weber_Otto{crawl.SEARCH_OUTCOMES_SUFFIX}"
        ).read_text(encoding="utf-8")
    )
    assert silent_payload == {"categories": []}
