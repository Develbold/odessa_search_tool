"""Offline tests for scripts/warm_cache_misses.py (M092/S02 T01).

The warmer heals the misses the sentinel replay recorded. Its whole point is
that it never reimplements the cache key: each entry is fetched through a real
``PoliteSession`` and the key the replay will look for is the key the session
wrote. These tests therefore keep ``PoliteSession`` and the on-disk
``cache_store`` real, and stub only the transport one layer below it
(class-level ``requests.Session.get/post``, the pattern
``tests/test_http_client.py`` uses), so every test here issues **zero live
requests** (R152).

Covered: round-trip key identity (a warmed miss is a replay hit), skip-if-cached
idempotence, the ``--max-warm`` cap and its boundary, the delay/throttle,
>=400 answers reported as ``http_error`` and never written, transport failures
counted per entry, the name-free report (INV-05), resume after interruption,
and the malformed-input/negative surface.

All names are synthetic; every URL is example.invalid.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import re
import sys
from pathlib import Path

import pytest
import requests

from odessa_tool import cache_store, crawl
from odessa_tool.config import CrawlConfig

_ROOT = Path(__file__).resolve().parent.parent


def _load_script(module_name: str, relative: str):
    spec = importlib.util.spec_from_file_location(module_name, _ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(module_name, module)
    spec.loader.exec_module(module)
    return module


_warm = _load_script("warm_cache_misses", "scripts/warm_cache_misses.py")
_reexport = _load_script("reexport_cache_only", "scripts/reexport_cache_only.py")

_GET_URL = "https://example.invalid/docs/a.txt"
_POST_URL = "https://example.invalid/hsearch"
_POST_DATA = {"sstring": "Wilhelm Gruneberg", "CATEGORY": "Census"}


# ----------------------------------------------------------------------
# Stub transport -- one layer below the real PoliteSession
# ----------------------------------------------------------------------

class _Missing:
    """Distinguishes 'kwarg absent' from an explicit ``None``."""


_MISSING = _Missing()


class _StubResponse:
    """Exactly what ``PoliteSession._cache_write`` reads off a response."""

    def __init__(self, url: str, text: str = "synthetic response body",
                 status_code: int = 200) -> None:
        self.status_code = status_code
        self.url = url
        self.text = text
        self.headers = {"Content-Type": "text/html"}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error for url: {self.url}")


def _install_transport(monkeypatch, responder=None):
    """Patch ``requests.Session.get/post`` and return the (method, url, params,
    data) call log. ``responder(method, url, kwargs)`` may raise to simulate a
    transport failure; the default answers 200 with a synthetic body."""
    calls: list[dict] = []

    def _respond(method: str, url: str, kwargs: dict) -> _StubResponse:
        calls.append({
            "method": method,
            "url": url,
            "params": kwargs.get("params", _MISSING),
            "data": kwargs.get("data", _MISSING),
        })
        if responder is None:
            return _StubResponse(url)
        return responder(method, url, kwargs)

    def _stub_get(self, url, **kwargs):
        return _respond("GET", url, kwargs)

    def _stub_post(self, url, **kwargs):
        return _respond("POST", url, kwargs)

    monkeypatch.setattr(requests.Session, "get", _stub_get)
    monkeypatch.setattr(requests.Session, "post", _stub_post)
    return calls


def _write_misses(path: Path, rows: list[dict]) -> Path:
    path.write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows),
        encoding="utf-8")
    return path


def _get_entry(**overrides) -> dict:
    row = {"method": "GET", "url": _GET_URL, "params": None, "data": None}
    row.update(overrides)
    return row


def _post_entry(**overrides) -> dict:
    row = {"method": "POST", "url": _POST_URL, "params": None,
           "data": _POST_DATA}
    row.update(overrides)
    return row


def _run(tmp_path: Path, *extra: str) -> list[str]:
    return [
        "--misses", str(tmp_path / "misses.jsonl"),
        "--contact", "test@example.invalid",
        "--cache-dir", str(tmp_path / "cache"),
        "--delay", "0",
        "--report-json", str(tmp_path / "warm.json"),
        *extra,
    ]


def _report(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "warm.json").read_text(encoding="utf-8"))


# ----------------------------------------------------------------------
# Round-trip key identity: the core R150 risk
# ----------------------------------------------------------------------

def test_a_warmed_miss_is_served_as_a_cache_hit_by_the_sentinel_replay(
        monkeypatch, tmp_path):
    """The whole contract in one test: the replay records a GET and a POST, the
    warmer heals both into a cache, and the replay then serves both as hits --
    proving warmer and replay derive the same key."""
    calls = _install_transport(monkeypatch)
    _write_misses(tmp_path / "misses.jsonl", [
        _get_entry(params={"page": "2"}),
        _post_entry(),
    ])
    assert _warm.main(_run(tmp_path)) == 0
    report = _report(tmp_path)
    assert (report["already_cached"], report["healed"],
            report["http_error"], report["network_failed"]) == (0, 2, 0, 0)
    assert [call["method"] for call in calls] == ["GET", "POST"]

    # Explicit key identity against the store's own formula, for both shapes.
    for method, url, params, data in (
        ("GET", _GET_URL, {"page": "2"}, None),
        ("POST", _POST_URL, None, _POST_DATA),
    ):
        key = cache_store.cache_key(method, url, params, data)
        assert cache_store.read_entry(tmp_path / "cache", key) is not None

    # And the sentinel replay itself hits both -- no miss, no live request.
    _reexport._CacheOnlyReplaySession._on_miss = "abort"
    _reexport._CacheOnlyReplaySession._record_misses_path = None
    config = CrawlConfig(
        given_name="Wilhelm", surname="Gruneberg",
        contact="test@example.invalid", max_requests=10,
        request_delay_seconds=0.0, output_dir=tmp_path / "out",
        cache_dir=tmp_path / "cache",
    )
    replay = _reexport._CacheOnlyReplaySession(config, logging.getLogger("replay"))
    get_resp = replay.get(_GET_URL, params={"page": "2"})
    post_resp = replay.post(_POST_URL, data=_POST_DATA)
    assert get_resp.status_code == post_resp.status_code == 200
    assert get_resp.text == post_resp.text == "synthetic response body"
    assert replay.cache_hit_count == 2
    assert replay.cache_misses == 0


def test_the_written_entry_carries_the_recorded_payload_as_provenance(
        monkeypatch, tmp_path):
    """The standard write path records the request it served; the warmer's
    request carries the recorded params/data and the honest empty search
    context (it never guesses a name)."""
    _install_transport(monkeypatch)
    _write_misses(tmp_path / "misses.jsonl", [_post_entry()])
    assert _warm.main(_run(tmp_path)) == 0
    entry = cache_store.read_entry(
        tmp_path / "cache", cache_store.cache_key("POST", _POST_URL, None, _POST_DATA))
    assert entry["request"]["method"] == "POST"
    assert entry["request"]["url"] == _POST_URL
    assert entry["request"]["data"] == _POST_DATA
    assert entry["request"]["params"] is None
    assert entry["request"]["search_name"] == ""
    assert entry["request"]["search_category"] == ""


def test_recorded_payloads_reach_the_transport_verbatim(monkeypatch, tmp_path):
    """``null`` params/data are passed as absent kwargs (what the original
    request had); an empty dict stays ``{}`` -- never silently rewritten."""
    calls = _install_transport(monkeypatch)
    _write_misses(tmp_path / "misses.jsonl", [
        _get_entry(),                                   # params null
        _get_entry(url="https://example.invalid/docs/b.txt", params={}),
        _post_entry(data={}),
        _post_entry(url="https://example.invalid/hsearch2",
                    params={"page": "3"}, data={"sstring": "Wilhelm Gruneberg"}),
    ])
    assert _warm.main(_run(tmp_path)) == 0
    assert calls[0]["params"] is _MISSING and calls[0]["data"] is _MISSING
    assert calls[1]["params"] == {} and calls[1]["data"] is _MISSING
    assert calls[2]["data"] == {} and calls[2]["params"] is _MISSING
    assert calls[3]["params"] == {"page": "3"}
    assert calls[3]["data"] == {"sstring": "Wilhelm Gruneberg"}


# ----------------------------------------------------------------------
# Idempotence and resume
# ----------------------------------------------------------------------

def test_a_second_round_heals_nothing_and_costs_nothing(monkeypatch, tmp_path):
    """Skip-if-cached: a re-run heals 0, issues no transport call, and even
    with a 1s delay configured it never sleeps (no request, no delay)."""
    calls = _install_transport(monkeypatch)
    _write_misses(tmp_path / "misses.jsonl", [_get_entry(), _post_entry()])
    assert _warm.main(_run(tmp_path)) == 0
    assert len(calls) == 2

    sleeps: list[float] = []
    monkeypatch.setattr("odessa_tool.http_client.time.sleep", sleeps.append)
    args = _run(tmp_path, "--delay", "1.0")
    assert _warm.main(args) == 0
    second = _report(tmp_path)
    assert second["healed"] == 0
    assert second["already_cached"] == 2
    assert second["warmed_attempted"] == 0
    assert second["not_attempted"] == 0
    assert len(calls) == 2          # nothing re-fetched
    assert sleeps == []             # and no politeness delay was owed


def test_an_interrupted_pass_resumes_for_free(monkeypatch, tmp_path):
    """The cap models an interruption: the first round heals one entry, the
    second skips it (already_cached) and heals the rest -- progress persists
    per entry on disk, so a re-run never repays a healed request."""
    calls = _install_transport(monkeypatch)
    _write_misses(tmp_path / "misses.jsonl", [
        _get_entry(url="https://example.invalid/docs/1.txt"),
        _get_entry(url="https://example.invalid/docs/2.txt"),
        _get_entry(url="https://example.invalid/docs/3.txt"),
    ])
    assert _warm.main(_run(tmp_path, "--max-warm", "1")) == 0
    first = _report(tmp_path)
    assert (first["healed"], first["already_cached"],
            first["not_attempted"]) == (1, 0, 2)

    assert _warm.main(_run(tmp_path)) == 0
    second = _report(tmp_path)
    assert second["already_cached"] == 1
    assert second["healed"] == 2
    assert second["not_attempted"] == 0
    assert len(calls) == 3


def test_max_warm_caps_only_new_fetches(monkeypatch, tmp_path):
    """Already-cached skips are free and never consume the cap: with two of
    three entries warm, --max-warm 1 still heals the one uncached entry."""
    calls = _install_transport(monkeypatch)
    _write_misses(tmp_path / "misses.jsonl", [
        _get_entry(url="https://example.invalid/docs/1.txt"),
        _get_entry(url="https://example.invalid/docs/2.txt"),
        _get_entry(url="https://example.invalid/docs/3.txt"),
    ])
    # Warm the first two, then heal the third under a cap of one.
    assert _warm.main(_run(tmp_path, "--max-warm", "2")) == 0
    assert len(calls) == 2
    assert _warm.main(_run(tmp_path, "--max-warm", "1")) == 0
    report = _report(tmp_path)
    assert (report["already_cached"], report["healed"],
            report["warmed_attempted"], report["not_attempted"]) == (2, 1, 1, 0)
    assert len(calls) == 3


def test_max_warm_zero_is_a_free_scan(monkeypatch, tmp_path):
    """The boundary: --max-warm 0 fetches nothing but still reports what the
    cache already covers."""
    calls = _install_transport(monkeypatch)
    _write_misses(tmp_path / "misses.jsonl", [_get_entry(), _post_entry()])
    assert _warm.main(_run(tmp_path, "--max-warm", "0")) == 0
    report = _report(tmp_path)
    assert (report["healed"], report["already_cached"],
            report["not_attempted"]) == (0, 0, 2)
    assert calls == []


def test_an_empty_misses_file_is_a_clean_no_op(monkeypatch, tmp_path):
    calls = _install_transport(monkeypatch)
    (tmp_path / "misses.jsonl").write_text("\n\n", encoding="utf-8")
    assert _warm.main(_run(tmp_path)) == 0
    report = _report(tmp_path)
    assert report["misses_total"] == 0
    assert (report["already_cached"], report["healed"],
            report["http_error"], report["network_failed"]) == (0, 0, 0, 0)
    assert calls == []


# ----------------------------------------------------------------------
# Politeness: the delay is inherited from PoliteSession, not bypassed
# ----------------------------------------------------------------------

def test_the_configured_delay_is_honored_between_requests(monkeypatch, tmp_path):
    """Two fetches under --delay 1.0 owe exactly one inter-request sleep of
    (at most) the configured delay; the first request never sleeps."""
    _install_transport(monkeypatch)
    _write_misses(tmp_path / "misses.jsonl", [_get_entry(), _post_entry()])
    sleeps: list[float] = []
    monkeypatch.setattr("odessa_tool.http_client.time.sleep", sleeps.append)

    assert _warm.main(_run(tmp_path, "--delay", "1.0")) == 0
    assert len(sleeps) == 1
    assert 0.5 < sleeps[0] <= 1.0


def test_delay_zero_never_sleeps(monkeypatch, tmp_path):
    _install_transport(monkeypatch)
    _write_misses(tmp_path / "misses.jsonl", [_get_entry(), _post_entry()])
    sleeps: list[float] = []
    monkeypatch.setattr("odessa_tool.http_client.time.sleep", sleeps.append)
    assert _warm.main(_run(tmp_path, "--delay", "0")) == 0
    assert sleeps == []


def test_negative_delay_is_refused(monkeypatch, tmp_path):
    _install_transport(monkeypatch)
    _write_misses(tmp_path / "misses.jsonl", [_get_entry()])
    with pytest.raises(SystemExit):
        _warm.main(_run(tmp_path, "--delay", "-1"))


# ----------------------------------------------------------------------
# Error answers and transport failures
# ----------------------------------------------------------------------

def test_404_and_5xx_are_http_errors_and_are_never_written(monkeypatch, tmp_path):
    """The inherited >=400 filter: both answers are reported, neither becomes
    a cache entry, and a plain round still exits 0."""
    def responder(method, url, kwargs):
        return _StubResponse(url, status_code=404 if method == "GET" else 500)

    _install_transport(monkeypatch, responder)
    _write_misses(tmp_path / "misses.jsonl", [
        _get_entry(),                                  # 404
        _post_entry(),                                 # 500
    ])
    assert _warm.main(_run(tmp_path)) == 0
    report = _report(tmp_path)
    assert (report["healed"], report["http_error"],
            report["network_failed"]) == (0, 2, 0)
    cache_dir = tmp_path / "cache"
    assert [p for p in cache_dir.rglob("*") if p.is_file()] == []
    for method, url, params, data in (
        ("GET", _GET_URL, None, None),
        ("POST", _POST_URL, None, _POST_DATA),
    ):
        assert cache_store.read_entry(
            cache_dir, cache_store.cache_key(method, url, params, data)) is None


def test_fail_on_error_turns_unhealable_entries_into_a_non_zero_exit(
        monkeypatch, tmp_path):
    def responder(method, url, kwargs):
        return _StubResponse(url, status_code=404)

    _install_transport(monkeypatch, responder)
    _write_misses(tmp_path / "misses.jsonl", [_get_entry()])
    assert _warm.main(_run(tmp_path, "--fail-on-error")) == 1
    assert _report(tmp_path)["exit"] == 1


def test_a_transport_failure_is_counted_per_entry_and_does_not_stop_the_round(
        monkeypatch, tmp_path):
    """One dead link must not kill a multi-hour pass: it is counted, the round
    continues, and --fail-on-error is what makes it non-zero at the end."""
    def responder(method, url, kwargs):
        if url.endswith("/bad.txt"):
            raise requests.ConnectionError("synthetic transport failure")
        return _StubResponse(url)

    _install_transport(monkeypatch, responder)
    _write_misses(tmp_path / "misses.jsonl", [
        _get_entry(url="https://example.invalid/docs/bad.txt"),
        _get_entry(url="https://example.invalid/docs/good.txt"),
    ])
    assert _warm.main(_run(tmp_path)) == 0
    report = _report(tmp_path)
    assert (report["network_failed"], report["healed"]) == (1, 1)
    good_key = cache_store.cache_key(
        "GET",
        "https://example.invalid/docs/good.txt",
        None,
        None,
    )
    assert cache_store.read_entry(tmp_path / "cache", good_key) is not None

    assert _warm.main(_run(tmp_path, "--fail-on-error")) == 1
    retry = _report(tmp_path)
    assert retry["network_failed"] == 1
    assert retry["already_cached"] == 1


def test_a_2xx_that_left_no_entry_stops_the_round_loudly(monkeypatch, tmp_path):
    """The key-divergence guard: if the write path somehow leaves nothing at
    the derived key, the round aborts (rc 1, report still written) instead of
    reporting a healed entry a replay would miss."""
    _install_transport(monkeypatch)
    monkeypatch.setattr(cache_store, "write_entry", lambda *a, **k: None)
    _write_misses(tmp_path / "misses.jsonl", [
        _get_entry(url="https://example.invalid/docs/1.txt"),
        _get_entry(url="https://example.invalid/docs/2.txt"),
    ])
    assert _warm.main(_run(tmp_path)) == 1
    report = _report(tmp_path)
    assert report["healed"] == 0
    assert report["exit"] == 1
    assert report["not_attempted"] == 1


# ----------------------------------------------------------------------
# INV-05: the report and stdout stay name-free
# ----------------------------------------------------------------------

def test_the_round_report_is_name_free(monkeypatch, tmp_path, capsys):
    _install_transport(monkeypatch)
    _write_misses(tmp_path / "misses.jsonl", [_post_entry()])
    assert _warm.main(_run(tmp_path)) == 0
    captured = capsys.readouterr()
    report_text = (tmp_path / "warm.json").read_text(encoding="utf-8")

    assert "Gruneberg" not in report_text
    assert "Gruneberg" not in captured.out
    assert "Gruneberg" not in captured.err
    # The payload lives only in the operator-state input/output JSONL.
    assert "Gruneberg" in (tmp_path / "misses.jsonl").read_text(encoding="utf-8")
    # And the stdout summary carries the four counts.
    assert "already_cached=0" in captured.out
    assert "healed=1" in captured.out
    assert "http_error=0" in captured.out
    assert "network_failed=0" in captured.out


# ----------------------------------------------------------------------
# Negative surface: malformed operator state
# ----------------------------------------------------------------------

def _must_not_fetch(monkeypatch):
    def responder(method, url, kwargs):  # pragma: no cover - asserted unused
        raise AssertionError("no fetch may happen for an invalid --misses file")

    _install_transport(monkeypatch, responder)


@pytest.mark.parametrize("line", [
    "not json at all",
    json.dumps(["a", "list"]),
    json.dumps({"method": "PUT", "url": _GET_URL, "params": None, "data": None}),
    json.dumps({"method": "GET", "params": None, "data": None}),
    json.dumps({"method": "GET", "url": _GET_URL, "params": "not-an-object"}),
    json.dumps({"method": "POST", "url": _POST_URL, "data": "Wilhelm"}),
])
def test_malformed_misses_lines_stop_the_round_without_echoing_payloads(
        monkeypatch, tmp_path, capsys, line):
    _must_not_fetch(monkeypatch)
    (tmp_path / "misses.jsonl").write_text(line + "\n", encoding="utf-8")
    assert _warm.main(_run(tmp_path)) == 1
    captured = capsys.readouterr()
    assert "line 1" in captured.out
    # The payload is never echoed -- not the JSON text, not a name.
    assert "Wilhelm" not in captured.out
    assert line not in captured.out
    assert not (tmp_path / "warm.json").exists()


def test_a_missing_misses_file_fails_loudly(monkeypatch, tmp_path, capsys):
    _must_not_fetch(monkeypatch)
    assert _warm.main(_run(tmp_path)) == 1
    captured = capsys.readouterr()
    assert "misses.jsonl" in captured.out
    assert "unreadable" in captured.out


def test_blank_lines_are_skipped(monkeypatch, tmp_path):
    _install_transport(monkeypatch)
    (tmp_path / "misses.jsonl").write_text(
        "\n" + json.dumps(_get_entry()) + "\n\n", encoding="utf-8")
    assert _warm.main(_run(tmp_path)) == 0
    assert _report(tmp_path)["healed"] == 1


# ----------------------------------------------------------------------
# The pure report builder
# ----------------------------------------------------------------------

def test_build_report_carries_the_four_outcome_counts_and_the_rest():
    counts = _warm._RoundCounts(
        already_cached=3, healed=4, http_error=1, network_failed=2,
        attempted=7, processed=10)
    report = _warm._build_report(
        counts, misses_total=12, delay=1.0, max_warm=5,
        fail_on_error=True, exit_code=1)
    assert report["already_cached"] == 3
    assert report["healed"] == 4
    assert report["http_error"] == 1
    assert report["network_failed"] == 2
    assert report["misses_total"] == 12
    assert report["warmed_attempted"] == 7
    assert report["not_attempted"] == 2
    assert report["delay_seconds"] == 1.0
    assert report["max_warm"] == 5
    assert report["fail_on_error"] is True
    assert report["exit"] == 1
    assert set(report) == {
        "already_cached", "healed", "http_error", "network_failed",
        "misses_total", "warmed_attempted", "not_attempted",
        "delay_seconds", "max_warm", "fail_on_error", "exit",
    }


def test_summary_line_is_name_free_and_carries_the_counts():
    counts = _warm._RoundCounts(already_cached=1, healed=2, http_error=3,
                               network_failed=4, attempted=9, processed=10)
    report = _warm._build_report(
        counts, misses_total=11, delay=1.0, max_warm=None,
        fail_on_error=False, exit_code=0)
    line = _warm._summary_line(report)
    for expected in ("already_cached=1", "healed=2", "http_error=3",
                     "network_failed=4", "misses_total=11", "exit=0"):
        assert expected in line


# ----------------------------------------------------------------------
# M092/S02 T02: record -> warm -> replay, end to end through both CLIs
# ----------------------------------------------------------------------

_FORM = {
    "action_url": "https://example.invalid/hsearch",
    "method": "post",
    "query_field_name": "sstring",
    "category_field_name": "CATEGORY",
    "category_map": {"Bessarabian Collection": "bessarabian"},
}
_DOC_URL = "https://example.invalid/docs/warm_round_trip.txt"
_RESULTS_PAGE = (
    "<html><body>\n"
    f'<h3>File: <a href="{_DOC_URL}">synthetic record</a></h3>\n'
    "<pre>Wilhelm Gruneberg 1880 synthetic village record</pre>\n"
    "</body></html>\n"
)
_NO_RESULTS_PAGE = (
    "<html><body><p>No information found in this category.</p></body></html>\n"
)
_INERT_DOC = "Synthetic village note with no extractable family relationships.\n"


def _fake_discover_form(session, logger):
    """The search surface is stubbed so the JSONL round-trips only the
    requests these tests are about (the POST searches and the document GETs
    those results unlock); everything below discover_form is production."""
    return dict(_FORM)


def _replay_argv(tmp_path: Path, misses: Path, report: Path, on_miss: str,
                 record: bool = True) -> list[str]:
    argv = [
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path / "out"),
        "--cache-dir", str(tmp_path / "cache"),
        "--max-requests", "500",
        "--max-docs-per-person", "10",
        "--max-tree-search-depth", "1",
        "--max-generations", "2",
        "--on-miss", on_miss,
        "--report-json", str(report),
    ]
    if record:
        argv += ["--record-misses", str(misses)]
    return argv


def _run_replay(tmp_path: Path, misses: Path, report: Path, on_miss: str,
                record: bool = True) -> int:
    _reexport._CacheOnlyReplaySession._on_miss = on_miss
    _reexport._CacheOnlyReplaySession._record_misses_path = misses if record else None
    try:
        return _reexport.main(
            _replay_argv(tmp_path, misses, report, on_miss, record))
    finally:
        _reexport._CacheOnlyReplaySession._on_miss = "abort"
        _reexport._CacheOnlyReplaySession._record_misses_path = None


def _warm_argv(tmp_path: Path, misses: Path, report: Path) -> list[str]:
    return [
        "--misses", str(misses),
        "--contact", "test@example.invalid",
        "--cache-dir", str(tmp_path / "cache"),
        "--delay", "0",
        "--report-json", str(report),
    ]


def _empty_responder(method: str, url: str, kwargs: dict) -> _StubResponse:
    """The single-round warm: the search answer is the site's own no-results
    banner, so the replay discovers no document and needs no second round."""
    if method == "POST" and url == _FORM["action_url"]:
        return _StubResponse(url, text=_NO_RESULTS_PAGE)
    raise AssertionError(f"unexpected warm request: {method} {url}")


def _warm_responder(method: str, url: str, kwargs: dict) -> _StubResponse:
    """Serve the warmed search POST with a results page linking one document,
    and that document with inert text. The results page is what makes the
    next replay discover a document GET it could not see while degraded."""
    if method == "POST" and url == _FORM["action_url"]:
        return _StubResponse(url, text=_RESULTS_PAGE)
    if method == "GET" and url == _DOC_URL:
        return _StubResponse(url, text=_INERT_DOC)
    raise AssertionError(f"unexpected warm request: {method} {url}")


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_record_warm_replay_heals_every_recorded_miss_and_is_green_under_abort(
        monkeypatch, tmp_path):
    """The end-to-end R150 proof: a degraded replay records its misses, the
    warmer heals them into the same cache directory, and the next replay is
    a clean, zero-live-request run that a default ``--on-miss abort`` accepts.

    The warmed search answer is a no-results page, so this round is exactly
    one warm pass; the second-order case is the next test.
    """
    monkeypatch.setattr(crawl, "discover_form", _fake_discover_form)

    # 1. Record on a cold cache. Every request is a search POST; empty404
    #    completes the degraded replay and writes each payload verbatim.
    record_misses = tmp_path / "misses-1.jsonl"
    record_report = tmp_path / "replay-1.json"
    assert _run_replay(tmp_path, record_misses, record_report,
                       on_miss="empty404") == 0
    rows = [json.loads(line) for line in
            record_misses.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert rows and {row["method"] for row in rows} == {"POST"}
    recorded_report = _read_json(record_report)
    assert recorded_report["misses_recorded"] == len(rows) > 0
    assert recorded_report["degraded"] is True

    # 2. Warm those misses through the real PoliteSession (transport stubbed).
    calls = _install_transport(monkeypatch, _empty_responder)
    warm_report = tmp_path / "warm-1.json"
    assert _warm.main(_warm_argv(tmp_path, record_misses, warm_report)) == 0
    healed = _read_json(warm_report)
    assert (healed["already_cached"], healed["healed"],
            healed["http_error"], healed["network_failed"]) == (0, len(rows), 0, 0)
    assert len(calls) == len(rows)
    assert len([p for p in (tmp_path / "cache").rglob("*") if p.is_file()]) == len(rows)

    # A second warm pass is the idempotent no-op the protocol relies on.
    assert _warm.main(_warm_argv(tmp_path, record_misses,
                                  tmp_path / "warm-1b.json")) == 0
    again = _read_json(tmp_path / "warm-1b.json")
    assert again["healed"] == 0 and again["already_cached"] == len(rows)
    assert len(calls) == len(rows)

    # 3. Replay against the warmed cache: zero misses, green under abort.
    final_misses = tmp_path / "misses-2.jsonl"
    final_report = tmp_path / "replay-2.json"
    assert _run_replay(tmp_path, final_misses, final_report,
                       on_miss="abort") == 0
    clean = _read_json(final_report)
    assert clean["misses_recorded"] == 0
    assert clean["cache_misses"] == 0
    assert clean["cache_hits"] == len(rows)
    assert clean["aborted"] is False and clean["degraded"] is False
    assert clean["live_requests"] == 0
    assert clean["search_log_live_request_lines"] == 0
    assert [line for line in
            final_misses.read_text(encoding="utf-8").splitlines() if line.strip()] == []


def test_a_healed_search_unlocks_a_second_order_document_miss_and_the_loop_converges(
        monkeypatch, tmp_path):
    """Second-order misses are expected: on a degraded replay the search POSTs
    miss, so the documents behind their results are never discovered. Healing
    the search answers unlocks one document GET, which the next record round
    captures; healing that converges the loop (misses 3 -> 1 -> 0)."""
    monkeypatch.setattr(crawl, "discover_form", _fake_discover_form)

    # Round 1: record the cold-cache search POSTs and heal them.
    misses_1 = tmp_path / "misses-1.jsonl"
    assert _run_replay(tmp_path, misses_1, tmp_path / "replay-1.json",
                       on_miss="empty404") == 0
    search_rows = [json.loads(line) for line in
                   misses_1.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert search_rows and all(row["method"] == "POST" for row in search_rows)

    calls = _install_transport(monkeypatch, _warm_responder)
    assert _warm.main(_warm_argv(tmp_path, misses_1, tmp_path / "warm-1.json")) == 0
    assert _read_json(tmp_path / "warm-1.json")["healed"] == len(search_rows)

    # Round 2: the searches now hit, the unlocked document GET misses.
    misses_2 = tmp_path / "misses-2.jsonl"
    assert _run_replay(tmp_path, misses_2, tmp_path / "replay-2.json",
                       on_miss="empty404") == 0
    second_rows = [json.loads(line) for line in
                   misses_2.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert [(row["method"], row["url"]) for row in second_rows] == [
        ("GET", _DOC_URL),
    ]
    assert _read_json(tmp_path / "replay-2.json")["misses_recorded"] == 1

    # The certificate is sensitive to that second-order miss: an abort replay
    # before the document is healed stops on it instead of passing.
    assert _run_replay(tmp_path, tmp_path / "misses-abort.jsonl",
                       tmp_path / "replay-abort.json", on_miss="abort",
                       record=False) == 1
    aborted = _read_json(tmp_path / "replay-abort.json")
    assert aborted["aborted"] is True
    assert aborted["cache_misses"] == 1 and aborted["degraded"] is False

    # Warm round 2: heal the document GET (the transport call log grows by one).
    assert _warm.main(_warm_argv(tmp_path, misses_2, tmp_path / "warm-2.json")) == 0
    second_warm = _read_json(tmp_path / "warm-2.json")
    assert (second_warm["healed"], second_warm["already_cached"]) == (1, 0)
    assert len(calls) == len(search_rows) + 1

    # Round 3: the loop has converged; abort is green with zeros.
    final_misses = tmp_path / "misses-3.jsonl"
    assert _run_replay(tmp_path, final_misses, tmp_path / "replay-3.json",
                       on_miss="abort") == 0
    final = _read_json(tmp_path / "replay-3.json")
    assert final["misses_recorded"] == 0
    assert final["cache_misses"] == 0
    assert final["cache_hits"] == len(search_rows) + 1
    assert final["aborted"] is False and final["degraded"] is False
    assert [line for line in
            final_misses.read_text(encoding="utf-8").splitlines() if line.strip()] == []


# ----------------------------------------------------------------------
# README pin: the documented protocol cannot drift from the script's flags
# ----------------------------------------------------------------------

_README_WARM_MARKER = "#### Replay-cache verification: record, warm, replay"


def _readme_warm_section() -> str:
    readme = (_ROOT / "README.md").read_text(encoding="utf-8")
    assert _README_WARM_MARKER in readme, (
        "README.md lost the warming-protocol subsection; the record -> warm -> "
        "replay contract is no longer documented")
    section = readme.split(_README_WARM_MARKER, 1)[1]
    return section.split("\n## ", 1)[0]


def test_readme_documents_every_warmer_flag_and_the_whole_protocol():
    """The script's own argparse is the source of truth for its flags (the
    same pattern tests/test_docs_search_order.py uses for --strategy): adding
    or renaming one fails here instead of silently leaving README stale.

    The consent/pacing line is pinned to the recorded execution discipline
    (MEM1512 / MEM1521): the warm pass is operator-executed, and the agent
    never issues the warm requests. An earlier README revision licensed an
    agent-executed pass; that phrasing is superseded and must not return.
    """
    section = _readme_warm_section()
    source = (_ROOT / "scripts" / "warm_cache_misses.py").read_text(
        encoding="utf-8")
    flags = set(re.findall(r'add_argument\("(--[a-z0-9-]+)"', source))
    assert flags, "could not read the warmer's flags from its argparse calls"
    for flag in sorted(flags):
        assert flag in section, (
            f"README.md's warming subsection does not document {flag}")

    for required in (
        "scripts/reexport_cache_only.py",
        "scripts/warm_cache_misses.py",
        "--record-misses",
        "--on-miss abort",
        "misses_recorded=0",
        "already_cached", "healed", "http_error", "network_failed",
        ">=400",
        "user-consented", "operator-executed",
        "agent never issues the warm requests",
        "5-8k requests", "1s pacing",
        "runtime argument", "never as tracked data",
        "Second-order misses",
    ):
        assert required in section, (
            f"README.md's warming subsection no longer documents {required!r}")

    # The superseded agent-executed license must not come back: only the
    # operator's warm run may seed .odessa_cache (MEM1512, MEM1521).
    assert "agent-executed" not in section, (
        "README.md's warming subsection reintroduced the superseded "
        "'agent-executed' warm-pass license; the live pass is "
        "operator-executed and the agent never issues the warm requests."
    )
