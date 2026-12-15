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
import json
import logging
import os
import sys
import time
from pathlib import Path

import pytest

from odessa_tool import crawl
from odessa_tool.cache_store import cache_key, write_entry
from odessa_tool.config import CrawlConfig
from odessa_tool.http_client import CacheMissError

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


# ----------------------------------------------------------------------
# M057/S05 T01: the A/B replay switches. A before/after measurement is only
# an A/B when the "before" half actually turns the pass off, so the field
# rollback flags must reach odessa_tool.cli -- not merely be accepted by
# this runner's own parser.
# ----------------------------------------------------------------------

def _capturing_cli_main(captured):
    """A cli.main stand-in that records argv and writes the search log the
    runner's post-run live-line scan requires."""
    def fake_cli_main(argv):
        captured["argv"] = list(argv)
        out = Path(argv[argv.index("--output-dir") + 1])
        out.mkdir(parents=True, exist_ok=True)
        (out / "search_log_20260101_000000.txt").write_text(
            "00:00:00  DEBUG     POST (cached) https://example.invalid/hsearch\n",
            encoding="utf-8",
        )
        return 0
    return fake_cli_main


def _runner_args(tmp_path, *extra):
    return [
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path / "out"),
        "--cache-dir", str(tmp_path / "cache"),
        *extra,
    ]


def test_cross_document_row_merge_rollback_reaches_the_cli(monkeypatch, tmp_path):
    """--no-cross-document-row-merge (M057) is forwarded to odessa_tool.cli
    alongside the M061 father-split switch."""
    captured: dict[str, list[str]] = {}
    monkeypatch.setattr(_reexport.cli, "main", _capturing_cli_main(captured))
    rc = _reexport.main(_runner_args(
        tmp_path, "--no-cross-document-row-merge",
        "--no-concurrent-union-father-split"))
    assert rc == 0
    assert "--no-cross-document-row-merge" in captured["argv"]
    assert "--no-concurrent-union-father-split" in captured["argv"]


def test_cross_document_row_merge_rollback_absent_by_default(monkeypatch, tmp_path):
    """The default replay runs the merge ON: neither field rollback is
    forwarded unless the caller asks for it."""
    captured: dict[str, list[str]] = {}
    monkeypatch.setattr(_reexport.cli, "main", _capturing_cli_main(captured))
    assert _reexport.main(_runner_args(tmp_path)) == 0
    assert "--no-cross-document-row-merge" not in captured["argv"]
    assert "--no-concurrent-union-father-split" not in captured["argv"]


def test_search_subject_is_forwarded_to_the_cli(monkeypatch, tmp_path):
    """F2: a targeted replay reaches the crawl's explicit-subject path, so the
    operator list cannot be accepted by the runner and silently dropped."""
    captured: dict[str, list[str]] = {}
    monkeypatch.setattr(_reexport.cli, "main", _capturing_cli_main(captured))
    rc = _reexport.main(_runner_args(
        tmp_path, "--search-subject", "Anna Mueller", "--search-subject", "Falk, Karl"))
    assert rc == 0
    argv = captured["argv"]
    assert argv.count("--search-subject") == 2
    assert "Anna Mueller" in argv
    assert "Falk, Karl" in argv


def test_derive_child_search_subjects_rollback_reaches_the_cli(monkeypatch, tmp_path):
    """--no-derive-child-search-subjects (M085) is the FR-02 field rollback:
    a cache warmed by the pre-M085 crawl shape holds no query for a derived
    surname-less child, so the replay must be able to pin the rollback and
    stay zero-request."""
    captured: dict[str, list[str]] = {}
    monkeypatch.setattr(_reexport.cli, "main", _capturing_cli_main(captured))
    rc = _reexport.main(_runner_args(
        tmp_path, "--no-derive-child-search-subjects"))
    assert rc == 0
    assert "--no-derive-child-search-subjects" in captured["argv"]


def test_derive_child_search_subjects_rollback_absent_by_default(
    monkeypatch, tmp_path,
):
    """The default replay runs the derivation ON, exactly like a plain crawl:
    the rollback is forwarded only when the caller asks for it."""
    captured: dict[str, list[str]] = {}
    monkeypatch.setattr(_reexport.cli, "main", _capturing_cli_main(captured))
    assert _reexport.main(_runner_args(tmp_path)) == 0
    assert "--no-derive-child-search-subjects" not in captured["argv"]


def test_blood_eligibility_gate_rollback_reaches_the_cli(monkeypatch, tmp_path):
    """--no-blood-eligibility-gate (M093) is the crawl's default-on gate
    rollback: a replay of the pre-gate traversal shape (and the certificate's
    gate-off posture) needs it forwarded unchanged."""
    captured: dict[str, list[str]] = {}
    monkeypatch.setattr(_reexport.cli, "main", _capturing_cli_main(captured))
    rc = _reexport.main(_runner_args(tmp_path, "--no-blood-eligibility-gate"))
    assert rc == 0
    assert "--no-blood-eligibility-gate" in captured["argv"]


def test_blood_eligibility_gate_rollback_absent_by_default(monkeypatch, tmp_path):
    """The default replay runs the gate ON, exactly like a plain crawl."""
    captured: dict[str, list[str]] = {}
    monkeypatch.setattr(_reexport.cli, "main", _capturing_cli_main(captured))
    assert _reexport.main(_runner_args(tmp_path)) == 0
    assert "--no-blood-eligibility-gate" not in captured["argv"]


def test_gedcom_export_all_is_forwarded_to_the_cli(monkeypatch, tmp_path):
    """The acceptance census reads the blood-spouse-parents closure GEDCOM,
    which only the CLI's --gedcom-export-all opt-in writes: the runner must
    forward it, or a replayed export has no file to census."""
    captured: dict[str, list[str]] = {}
    monkeypatch.setattr(_reexport.cli, "main", _capturing_cli_main(captured))
    assert _reexport.main(_runner_args(tmp_path, "--gedcom-export-all")) == 0
    assert "--gedcom-export-all" in captured["argv"]


def test_gedcom_export_all_absent_by_default(monkeypatch, tmp_path):
    """A default replay stays byte-identical to a plain crawl: the opt-in
    export scopes are not silently added."""
    captured: dict[str, list[str]] = {}
    monkeypatch.setattr(_reexport.cli, "main", _capturing_cli_main(captured))
    assert _reexport.main(_runner_args(tmp_path)) == 0
    assert "--gedcom-export-all" not in captured["argv"]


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

# ----------------------------------------------------------------------
# M021/S01 T02: full-orchestrator integration -- the swallow that the
# session-level test cannot see (site.run_search's per-request except
# Exception used to catch the cache miss and log "Request failed ... no
# live request was issued" instead of propagating).  These drive the REAL
# orchestrator (crawl.run_crawl) with the cache-only session substituted
# for crawl.PoliteSession and only discover_form stubbed, so the real
# search_all_categories -> run_search -> session.post path runs and a cache
# miss must abort the run, never be swallowed into an empty result.
# ----------------------------------------------------------------------

_FORM_CONFIG = {
    "action_url": "https://example.invalid/hsearch",
    "method": "post",
    "query_field_name": "sstring",
    "category_field_name": "CATEGORY",
    "category_map": {"Bessarabian Collection": "bessarabian"},
}


def _fake_discover_form(session, logger):
    # Stub only the search-page GET: the miss we exercise is the search
    # POST, not form discovery, so the form is handed back directly.
    return dict(_FORM_CONFIG)


def _search_post_key(name: str) -> str:
    """The cache key of the search POST site.run_search issues for ``name``
    against the single fake category."""
    return cache_key(
        "POST", _FORM_CONFIG["action_url"], None,
        {"sstring": name, "CATEGORY": "bessarabian"},
    )


def _cache_only_config(tmp_path: Path) -> CrawlConfig:
    return CrawlConfig(
        given_name="Wilhelm", surname="Gruneberg", contact="test@example.invalid",
        max_requests=2, request_delay_seconds=0.0,
        output_dir=tmp_path / "out", cache_dir=tmp_path / "cache",
        categories=["Bessarabian Collection"],
    )


def _run_cache_only_crawl(monkeypatch, config, on_miss="abort"):
    """Substitute the cache-only session for crawl.PoliteSession, stub only
    discover_form, and run the real orchestrator.  Returns (graph, session)."""
    _reexport._CacheOnlyReplaySession._on_miss = on_miss
    holder: list[_reexport._CacheOnlyReplaySession] = []

    class _Capturing(_reexport._CacheOnlyReplaySession):
        def __init__(self, cfg, lgr):
            super().__init__(cfg, lgr)
            holder.append(self)

    monkeypatch.setattr(crawl, "PoliteSession", _Capturing)
    monkeypatch.setattr(crawl, "discover_form", _fake_discover_form)
    logger = logging.getLogger("test_cache_only_crawl")
    graph = crawl.run_crawl(config, logger)
    return graph, holder[0]


def test_full_crawl_aborts_on_cache_miss(monkeypatch, tmp_path):
    """A cache-only replay whose warm cache misses a needed search must
    abort the run: the miss propagates as CacheMissError out of the real
    orchestrator rather than being swallowed by site.run_search's generic
    per-request handler.  (Before T01 this raised no error -- run_search
    logged 'Request failed ... no live request was issued' and returned
    [], so the run 'finished' with zero people and zero live requests.)"""
    config = _cache_only_config(tmp_path)
    with pytest.raises(CacheMissError) as excinfo:
        _run_cache_only_crawl(monkeypatch, config, on_miss="abort")
    assert "cache miss" in str(excinfo.value)
    assert "no live request was issued" in str(excinfo.value)


def test_runner_main_aborts_with_exit_1_and_aborted_line(monkeypatch, tmp_path, capsys):
    """The runner's own main() surfaces the miss as the loud ABORTED line
    and exit code 1 -- the acceptance criterion end to end, not merely the
    orchestrator raising."""
    monkeypatch.setattr(crawl, "discover_form", _fake_discover_form)
    out = tmp_path / "out"
    cache = tmp_path / "cache"
    rc = _reexport.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--max-requests", "2",
        "--output-dir", str(out), "--cache-dir", str(cache),
        "--on-miss", "abort",
    ])
    captured = capsys.readouterr()
    assert rc == 1
    assert "ABORTED on cache miss" in captured.out


def test_full_crawl_fully_covered_completes_with_zero_live_requests(monkeypatch, tmp_path):
    """A warm cache that covers every needed search completes the replay
    with zero live requests: both exact name-order search POSTs and the
    proximity query are served as cache hits, no budget slot is spent, and
    the sentinel session is never reached."""
    config = _cache_only_config(tmp_path)
    for name in ("Wilhelm Gruneberg", "Gruneberg Wilhelm", "Wilhelm w/175 Gruneberg"):
        write_entry(config.cache_dir, _search_post_key(name), {
            "status_code": 200, "url": _FORM_CONFIG["action_url"],
            "text": "", "headers": {}, "request": {},
        })
    graph, session = _run_cache_only_crawl(monkeypatch, config, on_miss="abort")
    assert session.request_count == 0
    assert session.cache_misses == 0
    assert session.cache_hit_count == 3  # two exact orders plus proximity
    # The root is the only person: the empty results page yields no relatives.
    assert len(list(graph.people())) == 1


# ----------------------------------------------------------------------
# M062/S04 T01: the report payload states the producer's own verdict. A
# ``--on-miss empty404`` replay completes with exit 0 even though it served
# cache misses; a consumer must not have to re-derive "this run is degraded"
# from the numbers alone (the M062 emigration census reads it, and refuses a
# report whose flag contradicts its counts).
# ----------------------------------------------------------------------

class _FakeSession:
    def __init__(self, hits=0, misses=0, sampled=0, recorded=None):
        self.cache_hit_count = hits
        self.cache_misses = misses
        self.missed_urls = [f"POST https://example.invalid/{i}" for i in range(sampled)]
        self.misses_recorded = misses if recorded is None else recorded


def _build_report(**overrides):
    kwargs = dict(
        rc=0, session=_FakeSession(hits=12), live=0,
        log_name="search_log_20260101_000000.txt", on_miss="abort", aborted=False,
        scope=None, gate_off=False,
    )
    kwargs.update(overrides)
    return _reexport._build_report(**kwargs)


def test_build_report_clean_replay_is_not_degraded():
    report = _build_report()
    assert report["cache_hits"] == 12
    assert report["misses_served"] == 0
    assert report["degraded"] is False


def test_build_report_served_misses_mark_the_run_degraded():
    report = _build_report(
        session=_FakeSession(hits=4, misses=3, sampled=3), on_miss="empty404")
    assert report["cache_misses"] == 3
    assert report["misses_served"] == 3
    assert report["degraded"] is True


def test_build_report_aborted_run_served_no_miss():
    """An aborted replay stopped at the first miss: no miss was answered."""
    report = _build_report(
        rc=1, session=_FakeSession(hits=0, misses=1, sampled=1), aborted=True)
    assert report["cache_misses"] == 1
    assert report["misses_served"] == 0
    assert report["degraded"] is False
    assert report["aborted"] is True


def test_build_report_without_a_session_is_not_degraded():
    report = _build_report(session=None)
    assert report["cache_hits"] is None
    assert report["cache_misses"] is None
    assert report["misses_served"] == 0
    assert report["degraded"] is False


def test_build_report_copies_the_scope_record():
    """The certificate attests the run's own traversal shape: the five fields
    are copied from the scope artefact, never re-derived (design contract
    8.1/8.3)."""
    scope = {
        "gate_scope": "gated",
        "blood": 322,
        "affinal": 69,
        "in_law_parents": 76,
        "total": 467,
        "excluded_candidates": 12,
        "byproduct_notes": 3,
        "fallback_searches": 0,
        "fallback_cap": 50,
    }
    report = _build_report(scope=scope)
    assert report["gate_scope"] == "gated"
    assert report["scope_blood"] == 322
    assert report["scope_affinal"] == 69
    assert report["scope_in_law_parents"] == 76
    assert report["scope_total"] == 467
    # The other artefact keys stay out of the certificate's field set.
    assert set(report) & {"blood", "affinal", "in_law_parents", "total"} == set()


def test_build_report_without_a_scope_record_is_not_measured():
    """An aborted replay never wrote the terminal scope artefact: the four
    counts are None (never 0) and gate_scope states the flag-derived posture."""
    report = _build_report()
    assert report["gate_scope"] == "gated"
    for field in ("scope_blood", "scope_affinal", "scope_in_law_parents",
                  "scope_total"):
        assert report[field] is None

    gate_off = _build_report(gate_off=True)
    assert gate_off["gate_scope"] == "full"
    assert gate_off["scope_total"] is None


def test_newest_scope_record_selects_the_newest_artefact(tmp_path):
    """The reader mirrors _newest_search_log: the newest scope artefact in
    --output-dir is this run's, and no artefact means None."""
    assert _reexport._newest_scope_record(tmp_path) is None
    older = tmp_path / "Older_scope_summary.json"
    older.write_text(json.dumps({"gate_scope": "full", "total": 1}),
                     encoding="utf-8")
    newer = tmp_path / "Newer_scope_summary.json"
    newer.write_text(json.dumps({"gate_scope": "gated", "total": 467}),
                     encoding="utf-8")
    import os
    os.utime(older, (1_000_000, 1_000_000))
    os.utime(newer, (2_000_000, 2_000_000))
    assert _reexport._newest_scope_record(tmp_path)["gate_scope"] == "gated"


def test_newest_scope_record_treats_a_corrupt_artefact_as_unmeasured(tmp_path):
    """A truncated diagnostic artefact must not cost the whole report: the
    reader mirrors the crawl's non-fatal scope-write contract."""
    (tmp_path / "Wilhelm_Gruneberg_scope_summary.json").write_text(
        '{"gate_scope": "gated", "blood":', encoding="utf-8")
    assert _reexport._newest_scope_record(tmp_path) is None


def test_report_json_written_by_main_carries_the_degraded_fields(monkeypatch, tmp_path):
    """The extracted payload reaches the file main() writes (the wiring, not
    just the helper)."""
    captured: dict[str, list[str]] = {}
    monkeypatch.setattr(_reexport.cli, "main", _capturing_cli_main(captured))
    report_path = tmp_path / "provenance.json"
    rc = _reexport.main(_runner_args(tmp_path, "--report-json", str(report_path)))
    assert rc == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["degraded"] is False
    assert report["misses_served"] == 0


def test_report_json_written_by_main_copies_the_scope_record(monkeypatch, tmp_path):
    """A completed replay's report carries the run's own five scope fields,
    read from the scope artefact it wrote into --output-dir (contract 8.3)."""
    scope = {
        "gate_scope": "gated",
        "blood": 322,
        "affinal": 69,
        "in_law_parents": 76,
        "total": 467,
        "excluded_candidates": 0,
        "byproduct_notes": 0,
        "fallback_searches": 0,
        "fallback_cap": 10,
    }

    def fake_cli_main(argv):
        out = Path(argv[argv.index("--output-dir") + 1])
        out.mkdir(parents=True, exist_ok=True)
        (out / "search_log_20260101_000000.txt").write_text(
            "00:00:00  DEBUG     POST (cached) https://example.invalid/hsearch\n",
            encoding="utf-8",
        )
        (out / "Wilhelm_Gruneberg_scope_summary.json").write_text(
            json.dumps(scope), encoding="utf-8")
        return 0

    monkeypatch.setattr(_reexport.cli, "main", fake_cli_main)
    report_path = tmp_path / "provenance.json"
    rc = _reexport.main(_runner_args(tmp_path, "--report-json", str(report_path)))
    assert rc == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["gate_scope"] == "gated"
    assert report["scope_blood"] == 322
    assert report["scope_affinal"] == 69
    assert report["scope_in_law_parents"] == 76
    assert report["scope_total"] == 467


def test_report_does_not_borrow_a_stale_scope_record(monkeypatch, tmp_path):
    """A COMPLETED run whose own non-fatal scope write failed must not adopt
    the previous run's scope record from a reused ``--output-dir`` (review
    required change 3): ``_newest_scope_record`` accepts only a record whose
    mtime is newer than the pre-run snapshot, so the report falls back to
    the flag posture with counts ``None`` -- never another run's counts."""
    out = tmp_path / "out"
    out.mkdir(parents=True, exist_ok=True)
    stale = {
        "gate_scope": "gated", "blood": 322, "affinal": 69,
        "in_law_parents": 76, "total": 467, "excluded_candidates": 0,
        "byproduct_notes": 0, "fallback_searches": 0, "fallback_cap": 10,
    }
    (out / "Wilhelm_Gruneberg_scope_summary.json").write_text(
        json.dumps(stale), encoding="utf-8")
    # Age the stale record below the snapshot's time resolution.
    old = time.time() - 10.0
    os.utime(out / "Wilhelm_Gruneberg_scope_summary.json", (old, old))

    def fake_cli_main(argv):
        out2 = Path(argv[argv.index("--output-dir") + 1])
        (out2 / "search_log_20260101_000001.txt").write_text(
            "00:00:00  DEBUG     POST (cached) https://example.invalid/hsearch\n",
            encoding="utf-8",
        )
        # The crawl completes (rc 0) but its own scope write FAILS silently
        # (the crawl catches and warns): nothing new is written here.
        return 0

    monkeypatch.setattr(_reexport.cli, "main", fake_cli_main)
    report_path = tmp_path / "provenance.json"
    rc = _reexport.main(_runner_args(tmp_path, "--report-json", str(report_path)))
    assert rc == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["gate_scope"] == "gated", (
        "flag-derived posture, not the stale record's copied counts"
    )
    assert report["scope_blood"] is None and report["scope_total"] is None, (
        "counts this run did not measure stay None -- never another run's"
    )


def test_aborted_report_does_not_borrow_an_older_scope_record(monkeypatch, tmp_path):
    """An aborted replay never reached its own scope artefact, so the four
    counts stay None even when an older summary sits in --output-dir; the
    posture falls back to the flag (contract 8.1)."""
    out = tmp_path / "out"
    out.mkdir(parents=True, exist_ok=True)
    (out / "Older_scope_summary.json").write_text(
        json.dumps({"gate_scope": "full", "blood": 1, "affinal": 0,
                    "in_law_parents": 0, "total": 1}),
        encoding="utf-8",
    )

    def fake_cli_main(argv):
        target = Path(argv[argv.index("--output-dir") + 1])
        (target / "search_log_20260101_000000.txt").write_text(
            "00:00:00  DEBUG     POST (cached) https://example.invalid/hsearch\n",
            encoding="utf-8",
        )
        raise CacheMissError("POST https://example.invalid/hsearch")

    monkeypatch.setattr(_reexport.cli, "main", fake_cli_main)
    report_path = tmp_path / "provenance.json"
    rc = _reexport.main(_runner_args(
        tmp_path, "--report-json", str(report_path),
        "--no-blood-eligibility-gate"))
    assert rc == 1
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["aborted"] is True
    assert report["gate_scope"] == "full"
    for field in ("scope_blood", "scope_affinal", "scope_in_law_parents",
                  "scope_total"):
        assert report[field] is None
    assert report["on_miss"] == "abort"


# ----------------------------------------------------------------------
# M092/S01: full miss recording. The replay used to keep only 20 samples on
# stdout, so the budget-truncated tail of a real corpus could never be
# healed. Every miss is now appended losslessly (method, url, params, data)
# to a gitignored JSONL under BOTH miss policies, and the name-free report
# carries the written count. The payloads never reach stdout or the report
# (INV-05); the replay still writes nothing to the response cache.
# ----------------------------------------------------------------------

def _recording_session(tmp_path: Path, on_miss: str = "abort",
                       name: str = "misses.jsonl"):
    """A cache-only session that records to ``tmp_path/name``."""
    path = tmp_path / name
    _reexport._CacheOnlyReplaySession._record_misses_path = path
    try:
        session = _session(tmp_path, on_miss=on_miss)
    finally:
        _reexport._CacheOnlyReplaySession._record_misses_path = None
    return session, path


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_every_miss_is_recorded_with_the_exact_payloads(tmp_path):
    """GET params and POST data are recorded verbatim -- the payloads the
    warmer must replay to derive a byte-identical cache key."""
    session, path = _recording_session(tmp_path)
    with pytest.raises(CacheMissError):
        session.get("https://example.invalid/docs/a.txt", params={"page": "2"})
    with pytest.raises(CacheMissError):
        session.post(
            "https://example.invalid/hsearch",
            data={"sstring": "Wilhelm Gruneberg", "CATEGORY": "bessarabian"},
        )
    assert _jsonl(path) == [
        {"method": "GET", "url": "https://example.invalid/docs/a.txt",
         "params": {"page": "2"}, "data": None},
        {"method": "POST", "url": "https://example.invalid/hsearch",
         "params": None,
         "data": {"sstring": "Wilhelm Gruneberg", "CATEGORY": "bessarabian"}},
    ]
    assert session.misses_recorded == 2
    assert session.misses_recorded == session.cache_misses


def test_recording_happens_under_both_miss_policies(tmp_path):
    """Abort records then raises; empty404 records then serves the synthetic
    404. A recorded miss is never answered from the cache in either case."""
    abort_session, abort_path = _recording_session(
        tmp_path / "abort", on_miss="abort", name="abort.jsonl")
    with pytest.raises(CacheMissError):
        abort_session.post("https://example.invalid/hsearch",
                           data={"sstring": "Wilhelm Gruneberg"})
    assert [row["method"] for row in _jsonl(abort_path)] == ["POST"]
    assert abort_session.request_count == 0  # abort spends no budget slot

    empty_session, empty_path = _recording_session(
        tmp_path / "empty", on_miss="empty404", name="empty.jsonl")
    resp = empty_session.post("https://example.invalid/hsearch",
                              data={"sstring": "Wilhelm Gruneberg"})
    assert resp.status_code == 404
    assert [row["method"] for row in _jsonl(empty_path)] == ["POST"]
    assert empty_session.misses_recorded == empty_session.cache_misses == 1


def test_hits_are_not_recorded(tmp_path):
    """Recording is a miss log: a served cache hit writes no line and leaves
    the JSONL untouched."""
    session, path = _recording_session(tmp_path, on_miss="empty404")
    key = session._cache_key("POST", "https://example.invalid/hsearch",
                             None, {"sstring": "Wilhelm Gruneberg"})
    write_entry(session.config.cache_dir, key,
                {"status_code": 200, "url": "https://example.invalid/hsearch",
                 "text": "ok", "headers": {}, "request": {}})
    resp = session.post("https://example.invalid/hsearch",
                        data={"sstring": "Wilhelm Gruneberg"})
    assert resp.status_code == 200
    assert session.cache_hit_count == 1
    assert session.misses_recorded == 0
    assert not path.exists()  # nothing recorded, nothing created


def test_the_replay_never_writes_the_cache(tmp_path):
    """A miss is recorded, never healed: the cache directory is unchanged and
    the same request misses again on the next attempt."""
    session, path = _recording_session(tmp_path, on_miss="empty404")
    cache_dir = session.config.cache_dir
    before = sorted(p.name for p in cache_dir.rglob("*"))
    session.post("https://example.invalid/hsearch",
                 data={"sstring": "Wilhelm Gruneberg"})
    assert sorted(p.name for p in cache_dir.rglob("*")) == before
    session.post("https://example.invalid/hsearch",
                 data={"sstring": "Wilhelm Gruneberg"})
    assert session.cache_misses == 2 and session.cache_hit_count == 0
    assert len(_jsonl(path)) == 2


def test_recording_is_off_by_default(tmp_path):
    """No --record-misses means no operator-state file and a 0 count."""
    _reexport._CacheOnlyReplaySession._record_misses_path = None
    session = _session(tmp_path, on_miss="abort")
    with pytest.raises(CacheMissError):
        session.get("https://example.invalid/docs/a.txt")
    assert session.misses_recorded == 0
    assert list(tmp_path.glob("*.jsonl")) == []


def test_unwritable_record_path_fails_loudly_without_payloads(tmp_path):
    """An unusable operator-state path is a loud MissRecordingError naming the
    path and method/URL only -- never the POST body (INV-05)."""
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    session, _ = _recording_session(tmp_path, on_miss="empty404",
                                    name="blocker/misses.jsonl")
    with pytest.raises(_reexport.MissRecordingError) as excinfo:
        session.post("https://example.invalid/hsearch",
                     data={"sstring": "Wilhelm Gruneberg"})
    message = str(excinfo.value)
    assert "misses.jsonl" in message
    assert "example.invalid/hsearch" in message
    assert "Wilhelm" not in message
    assert session.misses_recorded == 0


def test_main_refuses_a_record_path_it_cannot_create(monkeypatch, tmp_path):
    """The pre-flight check fails before the crawl starts, so a replay never
    wastes its wall time on recording it cannot keep."""
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")

    def _must_not_run(argv):  # pragma: no cover - asserted by not raising
        raise AssertionError("the crawl must not start with an unusable record path")

    monkeypatch.setattr(_reexport.cli, "main", _must_not_run)
    rc = _reexport.main(_runner_args(
        tmp_path, "--record-misses", str(blocker / "misses.jsonl")))
    assert rc == 1


def test_main_records_every_miss_and_reports_the_count(monkeypatch, tmp_path, capsys):
    """Stubbed corpus, end to end through main(): the JSONL line count equals
    cache_misses equals the report's misses_recorded, nothing is written to
    the cache, and stdout + the report stay name-free."""
    monkeypatch.setattr(crawl, "discover_form", _fake_discover_form)
    out = tmp_path / "out"
    cache = tmp_path / "cache"
    misses = tmp_path / "misses.jsonl"
    report_path = tmp_path / "provenance.json"
    rc = _reexport.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--max-requests", "500",
        "--output-dir", str(out), "--cache-dir", str(cache),
        "--on-miss", "empty404",
        "--record-misses", str(misses),
        "--report-json", str(report_path),
    ])
    captured = capsys.readouterr()
    assert rc == 0  # the degraded replay completes

    rows = _jsonl(misses)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert len(rows) >= 1
    assert report["cache_misses"] == len(rows)
    assert report["misses_recorded"] == len(rows)
    assert report["degraded"] is True
    assert f"misses_recorded={len(rows)}" in captured.out

    # Every line is one exact request payload (method + url, params/data as
    # received) and the cache directory gained nothing.
    assert {row["method"] for row in rows} <= {"GET", "POST"}
    for row in rows:
        assert set(row) == {"method", "url", "params", "data"}
        assert row["url"].startswith("https://example.invalid/")
    assert list(cache.rglob("*")) == []

    # INV-05: the searched name appears only in the operator-state JSONL.
    # The runner's OWN provenance lines are name-free; two pre-existing
    # surfaces still echo the operator's export basename (the engine's crawl
    # log and the echoed "Wrote review ..." lines), which is runtime output,
    # never a tracked file. The report is name-free in full.
    assert any("Gruneberg" in json.dumps(row) for row in rows)
    own = [line for line in captured.out.splitlines()
           if line.startswith("reexport_cache_only:") and any(
               token in line for token in (
                   "exit=", "cache_hits=", "misses_recorded=", "search log",
                   "MISS ", "report json written", "ABORTED"))]
    assert own  # the runner did print its own provenance
    assert "Gruneberg" not in "\n".join(own)
    assert "Gruneberg" not in report_path.read_text(encoding="utf-8")


def test_aborted_run_writes_the_report_and_the_misses_so_far(monkeypatch, tmp_path):
    """An --on-miss abort run writes both artifacts: the report explains the
    abort and the JSONL keeps the miss the run stopped on."""
    monkeypatch.setattr(crawl, "discover_form", _fake_discover_form)
    out = tmp_path / "out"
    cache = tmp_path / "cache"
    misses = tmp_path / "misses.jsonl"
    report_path = tmp_path / "provenance.json"
    rc = _reexport.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--max-requests", "2",
        "--output-dir", str(out), "--cache-dir", str(cache),
        "--on-miss", "abort",
        "--record-misses", str(misses),
        "--report-json", str(report_path),
    ])
    assert rc == 1
    report = json.loads(report_path.read_text(encoding="utf-8"))
    rows = _jsonl(misses)
    assert report["aborted"] is True
    assert report["cache_misses"] == len(rows) == 1
    assert report["misses_recorded"] == 1
    assert report["misses_served"] == 0  # the aborting miss was never answered
    assert rows[0]["method"] == "POST"
    assert "Gruneberg" not in report_path.read_text(encoding="utf-8")


def test_build_report_carries_misses_recorded():
    report = _build_report(
        session=_FakeSession(hits=4, misses=3, sampled=3), on_miss="empty404")
    assert report["misses_recorded"] == 3
    assert report["misses_recorded"] == report["cache_misses"]
    # Recording off: the count is 0 while the miss count stays truthful.
    assert _build_report(session=_FakeSession(misses=2, recorded=0))[
        "misses_recorded"] == 0
    # No session at all: no count, exactly like the other counts.
    assert _build_report(session=None)["misses_recorded"] is None
