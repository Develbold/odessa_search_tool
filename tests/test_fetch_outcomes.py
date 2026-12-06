"""Per-document fetch outcome telemetry (R144 / FR-05).

``site.fetch_document`` already logs a WARNING and returns ``None`` when a
document fetch fails -- which is indistinguishable from a document that was
never linked.  These tests pin the counts-only records that close that gap:
a successful fetch records ``{"url", "outcome": "ok"}`` and a failed fetch
records ``{"url", "outcome": "failed", "error_kind": <exception type>}``.
The record never carries exception message text or any person text (INV-05).
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import site
from odessa_tool.http_client import CacheMissError, RequestBudgetExceeded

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
