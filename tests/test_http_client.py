import json
import logging
from datetime import datetime, timezone

import pytest
import requests

from odessa_tool import cache_store
from odessa_tool.config import CrawlConfig
from odessa_tool.http_client import PoliteSession, RequestBudgetExceeded


def _session(max_requests=2, tmp_path=None, **overrides):
    config = CrawlConfig(
        given_name="Test",
        surname="Person",
        contact="test@example.invalid",
        max_requests=max_requests,
        request_delay_seconds=0,
        cache_dir=tmp_path,
        **overrides,
    )
    return PoliteSession(config, logging.getLogger("test_http_client"))


def test_check_budget_raises_once_limit_reached(tmp_path):
    session = _session(max_requests=1, tmp_path=tmp_path)
    session.request_count = 1
    with pytest.raises(RequestBudgetExceeded):
        session._check_budget("https://example.invalid/x")


def test_check_budget_allows_over_budget_when_flag_set(tmp_path):
    session = _session(max_requests=1, tmp_path=tmp_path)
    session.request_count = 5  # already well over budget
    session.allow_over_budget = True
    session._check_budget("https://example.invalid/x")  # must not raise


def test_check_budget_still_under_limit_does_not_raise(tmp_path):
    session = _session(max_requests=5, tmp_path=tmp_path)
    session.request_count = 2
    session._check_budget("https://example.invalid/x")  # must not raise


# ---- Cache storage through a real PoliteSession -------------------------
#
# The transport is stubbed one layer below, at the class level, exactly
# as the INV-04 guards in tests/test_invariants.py do (D-13): the session
# under test owns a real requests.Session, so there is no instance to
# patch directly. The stub response carries the four attributes the
# cache write path reads (status_code/url/text/headers), like
# _Inv04StubResponse there.

_CACHE_URL = "https://odessa3.org/collections/example/doc.html"


class _StubResponse:
    """Minimal response stand-in: exactly what PoliteSession reads."""

    def __init__(self, url: str, text: str, status_code: int = 200) -> None:
        self.status_code = status_code
        self.url = url
        self.text = text
        self.headers: dict[str, str] = {"Content-Type": "text/html"}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error for url: {self.url}")


def _install_transport_stub(monkeypatch, text="synthetic response body") -> list[tuple[str, str]]:
    """Class-level requests.Session.get/post stub returning _StubResponse.
    Returns the (method, url) call log -- the proof nothing re-fetched."""
    calls: list[tuple[str, str]] = []

    def _stub_get(self, url, **kwargs):
        calls.append(("GET", url))
        return _StubResponse(url, text)

    def _stub_post(self, url, **kwargs):
        calls.append(("POST", url))
        return _StubResponse(url, text)

    monkeypatch.setattr(requests.Session, "get", _stub_get)
    monkeypatch.setattr(requests.Session, "post", _stub_post)
    return calls


def test_live_fetch_writes_a_compressed_entry(monkeypatch, tmp_path):
    calls = _install_transport_stub(monkeypatch)
    session = _session(tmp_path=tmp_path)
    session.get(_CACHE_URL)

    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    assert (tmp_path / f"{key}.json.gz").exists()
    assert not (tmp_path / f"{key}.json").exists()  # never a plain shadow
    entry = cache_store.read_entry(tmp_path, key)
    assert entry["status_code"] == 200
    assert entry["text"] == "synthetic response body"
    assert len(calls) == 1


def test_same_url_replays_as_a_cache_hit_without_a_second_transport_call(monkeypatch, tmp_path):
    calls = _install_transport_stub(monkeypatch)
    session = _session(tmp_path=tmp_path)
    first = session.get(_CACHE_URL)
    second = session.get(_CACHE_URL)

    assert first.text == second.text
    assert session.cache_hit_count == 1
    assert len(calls) == 1


def test_hand_written_plain_v1_entry_is_served_without_any_transport_call(
    monkeypatch, tmp_path
):
    """The zero-refetch guarantee (R012): a pre-migration plain cache
    replays from disk -- migration is never a reason to re-hit the site."""
    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    (tmp_path / f"{key}.json").write_text(
        json.dumps({"status_code": 200, "url": _CACHE_URL,
                    "text": "legacy plain body", "headers": {}}),
        encoding="utf-8")
    calls = _install_transport_stub(monkeypatch)
    session = _session(tmp_path=tmp_path)

    resp = session.get(_CACHE_URL)

    assert resp.text == "legacy plain body"
    assert resp.status_code == 200
    assert session.cache_hit_count == 1
    assert calls == []  # zero re-fetch


def test_corrupt_gz_entry_falls_back_to_the_plain_sibling(monkeypatch, tmp_path):
    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    (tmp_path / f"{key}.json.gz").write_bytes(b"\x1f\x8b garbage")
    (tmp_path / f"{key}.json").write_text(
        json.dumps({"status_code": 200, "url": _CACHE_URL,
                    "text": "plain survivor", "headers": {}}),
        encoding="utf-8")
    calls = _install_transport_stub(monkeypatch)
    session = _session(tmp_path=tmp_path)

    assert session.get(_CACHE_URL).text == "plain survivor"
    assert session.cache_hit_count == 1
    assert calls == []


def test_use_cache_false_writes_nothing(monkeypatch, tmp_path):
    calls = _install_transport_stub(monkeypatch)
    # Deliberately cache_dir=tmp_path too: the use_cache guard, not a
    # None dir, must be what keeps the disk untouched.
    session = _session(max_requests=5, tmp_path=tmp_path, use_cache=False)
    session.get(_CACHE_URL)

    assert list(tmp_path.iterdir()) == []  # nothing written anywhere
    assert len(calls) == 1  # the fetch went live


def test_missing_cache_dir_is_created_on_first_write(monkeypatch, tmp_path):
    _install_transport_stub(monkeypatch)
    cache_dir = tmp_path / "does" / "not" / "exist"
    session = _session(tmp_path=cache_dir)
    session.get(_CACHE_URL)

    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    assert (cache_dir / f"{key}.json.gz").exists()


def test_request_record_without_context_honestly_records_empties(monkeypatch, tmp_path):
    _install_transport_stub(monkeypatch)
    session = _session(tmp_path=tmp_path)
    session.get(_CACHE_URL)

    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    record = cache_store.read_entry(tmp_path, key)["request"]
    assert record["method"] == "GET"
    assert record["url"] == _CACHE_URL
    assert record["params"] is None
    assert record["data"] is None
    assert record["search_name"] == ""
    assert record["search_category"] == ""
    fetched_at = datetime.fromisoformat(record["at"])
    assert fetched_at.tzinfo == timezone.utc
    assert fetched_at.microsecond == 0  # seconds precision


def test_request_record_carries_the_search_context_when_set(monkeypatch, tmp_path):
    _install_transport_stub(monkeypatch)
    session = _session(tmp_path=tmp_path)
    session.search_context = {
        "search_name": "Stumpp Karl",
        "search_category": "Bessarabian Collection",
    }
    session.post("https://odessa3.org/cgi-bin/search.exe", data={"query": "Stumpp Karl"})

    key = cache_store.cache_key(
        "POST", "https://odessa3.org/cgi-bin/search.exe", None, {"query": "Stumpp Karl"}
    )
    record = cache_store.read_entry(tmp_path, key)["request"]
    assert record["search_name"] == "Stumpp Karl"
    assert record["search_category"] == "Bessarabian Collection"
    assert record["method"] == "POST"
    assert record["data"] == {"query": "Stumpp Karl"}


def test_refresh_cache_overwrite_removes_the_plain_sibling(monkeypatch, tmp_path):
    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    plain = tmp_path / f"{key}.json"
    plain.write_text(
        json.dumps({"status_code": 200, "url": _CACHE_URL,
                    "text": "stale body", "headers": {}}),
        encoding="utf-8")
    calls = _install_transport_stub(monkeypatch, text="fresh body")
    session = _session(tmp_path=tmp_path, refresh_cache=True)

    resp = session.get(_CACHE_URL)

    assert resp.text == "fresh body"
    assert len(calls) == 1  # refresh_cache ignores the entry, fetches live
    assert not plain.exists()  # the rewrite leaves no plain shadow behind
    entry = cache_store.read_entry(tmp_path, key)
    assert entry["text"] == "fresh body"
    assert entry["request"]["at"]  # the fresh record is complete
