"""Per-document fetch outcome telemetry (R144 / FR-05).

``site.fetch_document`` already logs a WARNING and returns ``None`` when a
document fetch fails -- which is indistinguishable from a document that was
never linked.  These tests pin the counts-only records that close that gap:
a successful fetch records ``{"url", "outcome": "ok"}`` and a failed fetch
records ``{"url", "outcome": "failed", "error_kind": <exception type>}``.
The record never carries exception message text or any person text (INV-05).
"""

from __future__ import annotations

import json
import logging

import pytest

from odessa_tool import crawl, site
from odessa_tool.config import CrawlConfig
from odessa_tool.http_client import CacheMissError, RequestBudgetExceeded
from odessa_tool.models import SearchHit

_LOGGER = logging.getLogger("test_fetch_outcomes")


class _Response:
    def __init__(self, status_code: int = 200, text: str = "plain text"):
        self.status_code = status_code
        self.text = text
        self.url = "https://example.invalid/doc"
        self.headers = {"Content-Type": "text/plain"}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FetchSession:
    """The fetch telemetry accumulator a real PoliteSession owns, with a
    stubbed single document request."""

    def __init__(self, response=None, error: Exception | None = None):
        self.fetch_outcomes: list[dict] = []
        self._response = response or _Response()
        self._error = error

    def get(self, url: str, **kwargs):
        if self._error is not None:
            raise self._error
        return self._response


def test_ok_fetch_records_url_and_outcome_in_key_order():
    session = _FetchSession()
    assert site.fetch_document(session, "https://example.invalid/doc", _LOGGER) == "plain text"
    assert session.fetch_outcomes == [{"url": "https://example.invalid/doc", "outcome": "ok"}]
    assert list(session.fetch_outcomes[0]) == ["url", "outcome"]


def test_network_failure_records_error_kind_and_never_the_message():
    class ConnectionReset(OSError):
        pass

    session = _FetchSession(error=ConnectionReset("secret message text"))
    assert site.fetch_document(session, "https://example.invalid/doc", _LOGGER) is None
    assert session.fetch_outcomes == [{
        "url": "https://example.invalid/doc",
        "outcome": "failed",
        "error_kind": "ConnectionReset",
    }]
    assert list(session.fetch_outcomes[0]) == ["url", "outcome", "error_kind"]
    assert "secret message text" not in repr(session.fetch_outcomes)


def test_http_error_status_records_error_kind():
    session = _FetchSession(response=_Response(status_code=500))
    assert site.fetch_document(session, "https://example.invalid/doc", _LOGGER) is None
    assert session.fetch_outcomes == [{
        "url": "https://example.invalid/doc",
        "outcome": "failed",
        "error_kind": "RuntimeError",
    }]


def test_empty_url_records_nothing():
    session = _FetchSession()
    assert site.fetch_document(session, "", _LOGGER) is None
    assert session.fetch_outcomes == []


def test_budget_exhaustion_records_nothing_and_is_reraised():
    session = _FetchSession(error=RequestBudgetExceeded("budget"))
    with pytest.raises(RequestBudgetExceeded):
        site.fetch_document(session, "https://example.invalid/doc", _LOGGER)
    assert session.fetch_outcomes == []


def test_cache_miss_records_nothing_and_is_reraised():
    session = _FetchSession(error=CacheMissError("cache-only replay"))
    with pytest.raises(CacheMissError):
        site.fetch_document(session, "https://example.invalid/doc", _LOGGER)
    assert session.fetch_outcomes == []


def test_session_without_the_accumulator_is_tolerated():
    class _StubSession:
        """Mirrors scripts/audit_missing_people.py's bare session."""

        def __init__(self):
            self._response = _Response()

        def get(self, url: str, **kwargs):
            return self._response

    assert site.fetch_document(_StubSession(), "https://example.invalid/doc", _LOGGER) == "plain text"


def test_session_without_the_accumulator_tolerates_a_failed_fetch():
    class _StubSession:
        def get(self, url: str, **kwargs):
            raise ConnectionError("boom")

    assert site.fetch_document(_StubSession(), "https://example.invalid/doc", _LOGGER) is None


# ----------------------------------------------------------------------
# crawl.write_fetch_outcomes: the persisted artefact's contract
# ----------------------------------------------------------------------


def _fetch_records() -> list[dict]:
    return [
        {"url": "https://example.invalid/ok.txt", "outcome": "ok"},
        {
            "url": "https://example.invalid/failed.txt",
            "outcome": "failed",
            "error_kind": "ConnectionError",
        },
    ]


def _write_fetches(tmp_path):
    path = tmp_path / "fresh-output" / f"Weber_Otto{crawl.FETCH_OUTCOMES_SUFFIX}"
    payload = crawl.write_fetch_outcomes(_fetch_records(), path)
    return payload, path


def test_writer_suffix_is_the_documented_name():
    assert crawl.FETCH_OUTCOMES_SUFFIX == "_fetch_outcomes.json"


def test_writer_creates_the_parent_directory(tmp_path):
    _, path = _write_fetches(tmp_path)
    assert path.is_file()
    assert path.parent == tmp_path / "fresh-output"


def test_writer_has_fixed_top_level_key_order_and_trailing_newline(tmp_path):
    _, path = _write_fetches(tmp_path)
    raw = path.read_bytes()
    assert list(json.loads(raw)) == ["fetches"]
    assert raw.endswith(b"\n")


def test_writer_is_byte_identical_across_two_writes(tmp_path):
    _, first = _write_fetches(tmp_path / "a")
    _, second = _write_fetches(tmp_path / "b")
    assert first.read_bytes() == second.read_bytes()


def test_writer_returns_the_payload_it_wrote(tmp_path):
    payload, path = _write_fetches(tmp_path)
    assert payload == json.loads(path.read_text(encoding="utf-8"))
    assert payload["fetches"] == _fetch_records()


def test_writer_shape_is_counts_only(tmp_path):
    """URL, outcome enum and (on failure) an exception type name only: no
    person text and no exception message anywhere (INV-05-safe)."""
    _, path = _write_fetches(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    allowed = {"url", "outcome", "error_kind"}

    for record in payload["fetches"]:
        assert set(record) <= allowed
        assert isinstance(record["url"], str)
        assert record["outcome"] in {"ok", "failed"}
        if "error_kind" in record:
            assert record["outcome"] == "failed"
            assert isinstance(record["error_kind"], str)
    assert "Otto" not in path.read_text(encoding="utf-8")


def test_writer_tolerates_an_empty_record_list(tmp_path):
    path = tmp_path / "empty" / f"Weber_Otto{crawl.FETCH_OUTCOMES_SUFFIX}"
    payload = crawl.write_fetch_outcomes([], path)

    assert payload == {"fetches": []}
    assert json.loads(path.read_text(encoding="utf-8")) == {"fetches": []}


# ----------------------------------------------------------------------
# Crawl wiring: written next to the tier histogram and search outcomes,
# never fatal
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

_CRAWL_LOG = logging.getLogger("test_fetch_outcomes_crawl")


class _Transport:
    """Stub transport for the crawl-wiring tests.

    ``fetch_document`` is stubbed here (T03 drives the real one end to end);
    the stub mirrors the real seam's telemetry by appending the same
    counts-only record to the real session's accumulator.
    """

    def __init__(self) -> None:
        self.fetches: list[tuple[str, str]] = []

    def discover_form(self, session, logger):
        return {}

    def search_all_categories(
        self, session, form_config, given, surname, logger,
        village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Otto", "Weber"):
            return [SearchHit(document_url=_ROOT_DOC_URL, snippet=_ROOT_TEXT)]
        if (given, surname) == ("Karl", "Weber"):
            return [SearchHit(document_url=_CHILD_DOC_URL, snippet=_CHILD_TEXT)]
        return []

    def fetch_document(self, session, url, logger):
        session.fetch_outcomes.append({"url": url, "outcome": "ok"})
        self.fetches.append((url, "ok"))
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


def test_crawl_writes_fetch_outcomes_next_to_the_other_artefacts(
    tmp_path, monkeypatch, caplog
):
    transport = _install_transport(monkeypatch)

    with caplog.at_level(logging.INFO, logger=_CRAWL_LOG.name):
        crawl.run_crawl(_crawl_config(tmp_path), _CRAWL_LOG)

    output_dir = tmp_path / "results"
    fetch_path = output_dir / f"Weber_Otto{crawl.FETCH_OUTCOMES_SUFFIX}"
    histogram_path = output_dir / f"Weber_Otto{crawl.TIER_HISTOGRAM_SUFFIX}"
    search_path = output_dir / f"Weber_Otto{crawl.SEARCH_OUTCOMES_SUFFIX}"
    assert fetch_path.is_file()
    assert fetch_path.parent == histogram_path.parent == search_path.parent

    payload = json.loads(fetch_path.read_text(encoding="utf-8"))
    assert list(payload) == ["fetches"]
    # One record per document the stub actually fetched, in fetch order.
    assert payload["fetches"] == [
        {"url": url, "outcome": "ok"} for url, _outcome in transport.fetches
    ]

    messages = [record.getMessage() for record in caplog.records]
    assert any(
        message.startswith("Wrote fetch outcomes:")
        and str(fetch_path) in message
        and f"({len(transport.fetches)} fetches: {len(transport.fetches)} ok, 0 failed)"
        in message
        for message in messages
    ), messages


def _graph_shape(graph) -> tuple[list[str], list[tuple[str, str, str]]]:
    """The graph as observable, order-insensitive structure (no ids)."""
    people = sorted(person.display_name() for person in graph.people())
    relationships = sorted(
        (rel.type, rel.person_a, rel.person_b) for rel in graph.relationships()
    )
    return people, relationships


def test_writer_failure_warns_once_and_never_fails_the_crawl(
    tmp_path, monkeypatch, caplog
):
    _install_transport(monkeypatch)

    # A control run with the writer intact: the failure run below must return
    # exactly this graph -- a diagnostic artefact can never change what the
    # graph sees.
    control = crawl.run_crawl(_crawl_config(tmp_path / "control"), _CRAWL_LOG)
    caplog.clear()

    def boom(records, path):
        raise OSError("deliberate write failure")

    monkeypatch.setattr(crawl, "write_fetch_outcomes", boom)

    with caplog.at_level(logging.INFO, logger=_CRAWL_LOG.name):
        graph = crawl.run_crawl(_crawl_config(tmp_path / "failed"), _CRAWL_LOG)

    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING
        and record.getMessage().startswith("Fetch outcomes failed")
    ]
    assert len(warnings) == 1, warnings
    assert "OSError" in warnings[0]
    assert "deliberate write failure" in warnings[0]

    # Non-fatal: the crawl still returns the full graph, and no partial
    # artefact is left behind.
    histogram = json.loads(
        (tmp_path / "failed" / "results" / f"Weber_Otto{crawl.TIER_HISTOGRAM_SUFFIX}")
        .read_text(encoding="utf-8")
    )
    assert len(list(graph.people())) == histogram["graph_people"] == 2
    assert _graph_shape(graph) == _graph_shape(control)
    assert not (
        tmp_path / "failed" / "results" / f"Weber_Otto{crawl.FETCH_OUTCOMES_SUFFIX}"
    ).exists()


def test_crawl_with_no_fetches_writes_an_honestly_empty_artefact(
    tmp_path, monkeypatch
):
    """No fetch means no fabricated record: {"fetches": []}."""
    _install_transport(monkeypatch)

    def search_nothing(
        session, form_config, given, surname, logger,
        village_filter, max_hits, state=None,
    ):
        return []

    monkeypatch.setattr(crawl, "search_all_categories", search_nothing)

    crawl.run_crawl(_crawl_config(tmp_path), _CRAWL_LOG)

    fetch_path = (
        tmp_path / "results" / f"Weber_Otto{crawl.FETCH_OUTCOMES_SUFFIX}"
    )
    assert json.loads(fetch_path.read_text(encoding="utf-8")) == {"fetches": []}
