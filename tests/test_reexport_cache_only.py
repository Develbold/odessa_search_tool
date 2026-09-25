"""Offline tests for scripts/reexport_cache_only.py (M006/S01 T06).

The cache-only re-export runner is the enforcement half of the plan's
"cache-replay only, no live request may be issued" constraint: its session
must never touch the network (a sentinel replaces requests.Session), a
cache miss must either abort loudly or degrade to a 404-like response
with the miss counted, the miss message must never carry a query body
(names ride in POST data -- INV-05), and the post-run live-line scan must
count the engine's own "GET  #N"/"POST #N" debug lines as live while
"(cached)" lines are not. All names here come from SYNTHETIC_POOL; every
document URL is example.invalid.
"""

from __future__ import annotations

import importlib.util
import logging
import sys
from pathlib import Path

import pytest

from odessa_tool.config import CrawlConfig
from odessa_tool.http_client import _CachedResponse

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "reexport_cache_only.py"
_spec = importlib.util.spec_from_file_location("reexport_cache_only", _SCRIPT)
_reexport = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("reexport_cache_only", _reexport)
_spec.loader.exec_module(_reexport)


def _session(tmp_path: Path, on_miss: str = "abort") -> _reexport._CacheOnlyReplaySession:
    _reexport._CacheOnlyReplaySession._on_miss = on_miss
    config = CrawlConfig(
        given_name="Wilhelm", surname="Gruneberg", contact="test@example.invalid",
        max_requests=2, request_delay_seconds=0.0, output_dir=tmp_path,
        cache_dir=tmp_path / "cache",
    )
    config.cache_dir.mkdir(parents=True, exist_ok=True)
    return _reexport._CacheOnlyReplaySession(config, logging.getLogger("test"))


def test_miss_on_abort_raises_without_query_body(tmp_path):
    """Abort mode: a cache miss raises; the message names method and URL
    only -- never the POST body (the query fields carry the searched
    name, INV-05)."""
    session = _session(tmp_path, on_miss="abort")
    try:
        session.post("https://example.invalid/hsearch",
                     data={"sstring": "Wilhelm Gruneberg", "CATEGORY": "Census"})
        raise AssertionError("expected CacheMissError")
    except _reexport.CacheMissError as exc:
        message = str(exc)
        assert "example.invalid/hsearch" in message
        assert "Wilhelm" not in message and "sstring" not in message
    assert session.cache_misses == 1
    assert session.cache_hit_count == 0
    assert session.request_count == 0  # abort spends no budget slot
    # And the sentinel refuses every real-network path outright.
    try:
        session.session.get("https://example.invalid/anything")
        raise AssertionError("expected AssertionError from the sentinel")
    except AssertionError as exc:
        assert "live network call" in str(exc)


def test_miss_on_empty404_counts_a_budget_slot_and_reports(tmp_path):
    """empty404 mode: the miss returns a 404-like response, consumes a
    budget slot exactly as a live request would, and misses are counted
    and sampled for the runner's report."""
    session = _session(tmp_path, on_miss="empty404")
    resp = session.post("https://example.invalid/hsearch",
                        data={"sstring": "Wilhelm Gruneberg"})
    assert resp.status_code == 404
    assert session.cache_misses == 1
    assert session.request_count == 1
    assert any("POST https://example.invalid/hsearch" in u for u in session.missed_urls)
    # A cached entry is served as a hit, costing no budget slot.
    from odessa_tool.cache_store import write_entry
    key = session._cache_key("POST", "https://example.invalid/hsearch",
                             None, {"sstring": "Wilhelm Gruneberg"})
    write_entry(session.config.cache_dir, key,
                {"status_code": 200, "url": "https://example.invalid/hsearch",
                 "text": "ok", "headers": {}, "request": {}})
    resp2 = session.post("https://example.invalid/hsearch",
                         data={"sstring": "Wilhelm Gruneberg"})
    assert resp2.status_code == 200 and resp2.text == "ok"
    assert session.cache_hit_count == 1 and session.cache_misses == 1


def test_live_line_scan_counts_only_non_cached_request_lines(tmp_path):
    """The post-run scan: the engine's 'GET  #N'/'POST #N' debug lines are
    live requests; '(cached)' lines are not; other log lines never count."""
    log = tmp_path / "search_log_20260924_000000.txt"
    log.write_text(
        "20:00:00  DEBUG     POST (cached) https://example.invalid/hsearch\n"
        "20:00:00  DEBUG     POST #970 https://example.invalid/hsearch\n"
        "20:00:01  DEBUG     GET  (cached) https://example.invalid/docs/a.txt\n"
        "20:00:01  DEBUG     GET  #12 https://example.invalid/docs/b.txt\n"
        "20:00:02  INFO      Searching for someone (tier: self)\n",
        encoding="utf-8",
    )
    live, samples = _reexport._count_live_request_lines(log)
    assert live == 2
    assert samples == [
        "20:00:00  DEBUG     POST #970 https://example.invalid/hsearch",
        "20:00:01  DEBUG     GET  #12 https://example.invalid/docs/b.txt",
    ]    # A cached-only log reads as zero live requests.
    cached_only = tmp_path / "search_log_20260924_000001.txt"
    cached_only.write_text(
        "20:00:00  DEBUG     POST (cached) https://example.invalid/hsearch\n",
        encoding="utf-8",
    )
    assert _reexport._count_live_request_lines(cached_only)[0] == 0