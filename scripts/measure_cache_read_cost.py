"""Measure the cache read cost for the on-disk HTTP response cache and the
D084 per-run read-memo effect (M011/S03 T03): a repeated read of the same
cache key re-inflates gzip and re-parses JSON -- the per-read cost the memo
eliminates -- and costs ~nothing per memo hit.

This script is OFFLINE and REAL-CACHE-FREE by construction: it builds a
synthetic cache inside a tempfile.TemporaryDirectory via
cache_store.write_entry, never touches .odessa_cache, constructs no network
session beyond a PoliteSession over that temp cache_dir, and never opens a
socket. The offline guarantee is also structural, not merely statistical:
the measured sessions run with max_requests=0 and no over-budget allowance,
so any attempt to take the live request path would raise
RequestBudgetExceeded before a byte could leave the process -- and no such
attempt can happen anyway, because every measured get() is a warm cache hit
by construction (the entry is seeded on disk first).

Deterministic: no RNG, no dates, no environment reads beyond argv. The
synthetic entry text is arithmetic-cycled numbered rows, and
cache_store.write_entry writes mtime=0 gzip, so two runs produce identical
counts and identical byte totals; only the wall-number columns vary.

The synthetic hot entry, honestly stated: the real hot band is a ~396KB gz
document entry holding ~3.1M chars (M011 plan-phase profile). A too-
repetitive row text compresses pathologically -- the plan-time probe's
2.0M-char repetitive text collapsed to 7.2KB gz -- so the rows carry DIVERSE
numbered Given#####/Surname##### tokens with varying day/month/year dates
and synthetic-pool place vocabulary (the reviewed, committed place tokens),
and the script REPORTS the actual gz size it produced rather than assuming a
number.

The record (printed, and returned by main() for its test battery):
    the entry's gz size and char count;
    the first-disk-read wall -- the mean over several FRESH PoliteSessions,
      each reading the entry once (a fresh session reads the key once, then
      dies with its memo; that is the honest per-first-read cost, and the
      pre-memo per-repeated-get cost);
    the memo re-hit wall -- within one warmed session, N repeated get() of
      the same URL, timed per hit (after the one populating read, every hit
      returns the memoized parsed response);
    the read_entry call counts -- the warm pass of that session did exactly
      one read_entry call for the entry's key and the N repeated gets cost
      zero more;
    the pre-memo equivalent -- N x first-disk-read -- beside the measured
      memo-active repeated-pass wall (the re-hit share ~0);
    a tracemalloc residency record for the repeat pass's session: the memo
      holds the parsed response text once per distinct key read this run
      (for non-HTML documents the .text str object is the same object
      document_texts stores, so no extra copy), and the repeated-get pass
      adds ~0 more.

Measured numbers (2026-10-12, M011/S03, same machine/day as the record in
docs/open_tasks.md section 28 -- the same machine as every earlier
scripts/measure_* record).  From the task's own recorded run (default
flags: --chars 3100000 --repeats 40; a later run lands in the same band,
not byte-equal timings):

    entry: 3,100,067 chars in 26,304 rows; 517,183 gz bytes (ratio 6.0x --
      the real hot band is ~396KB gz; both sit ~75x above the pathological
      7.2KB plan-time probe, and the ratio gap to the real ~7.8x band is
      the synthetic rows' character-level entropy, reported rather than
      matched)
    first disk read: mean 10.9 ms over 8 fresh sessions (min 9.8 ms; one
      read_entry call per session -- 8 reads for 8 sessions) -- pre-memo,
      every repeated get of the key costs this again
    memo re-hit: mean 5.4 us per get over 40 repeated gets (~2000x below
      the first read; 0 extra read_entry calls; cache_hit_count 41 -- 41
      served requests, 40 of them memo hits)
    40-get repeated pass: pre-memo equivalent ~435 ms, memo-active
      0.22 ms (re-hit share ~0) -- the hot-entry repeated-read cost drops
      from ~20ms-order to ~0, as the slice demo promised
    memo residency: +2.96 MiB traced current after the populating read
      (the parsed response text held once per distinct key read this run;
      re-hits add ~0); traced peak +9.36 MiB includes the one populating
      read's gzip-inflate / JSON-parse transients

The honest read of the record: the synthetic entry's 517KB gz sits on the
real hot band's order of magnitude, its first-read mean (10.9 ms) sits on
the real-band ~20ms order of magnitude, and the memo re-hit sits at
microseconds -- the measured surface is a faithful model of the hot-entry
claim, with both magnitudes reported rather than assumed.

Usage:
  python scripts/measure_cache_read_cost.py
  python scripts/measure_cache_read_cost.py --chars 60000   # quick smoke-check
"""

from __future__ import annotations

import argparse
import logging
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

# Always import the odessa_tool that ships next to this script.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from odessa_tool import cache_store
from odessa_tool.config import CrawlConfig
from odessa_tool.http_client import PoliteSession

# One fresh session per timed first read: a fresh session reads the entry
# from disk once, then dies with its own memo. Deliberately a module
# constant, not a flag: the plan's optional surface is --chars/--repeats.
FIRST_READ_SESSIONS = 8

# The measured entry: a document-style response (Content-Type text/html,
# like the real hot register-document entries), served from the synthetic
# cache by the same v1 cache-key formula the real fetches key on.
_ENTRY_URL = "https://example.invalid/synth/hot_register_document.html"

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
# Synthetic-pool place vocabulary: the reviewed, committed place tokens
# (odessa_tool/data/name_variants.json place_groups) the INV-05 scanner
# treats as load-bearing parsing data -- never watchlisted, never real names.
_PLACES = (
    "Arzis", "Sterbweideenstal", "Sarata", "Hoffnungstal", "Kassel",
    "Neudorf", "Woltstiftliebental", "Lichtental", "Dennewitz", "Borodino",
)
_KINDS = ("birth", "marriage", "death")


def _build_entry_text(n_chars: int) -> tuple[str, int]:
    """Deterministic synthetic document text of at least n_chars chars.

    Diverse numbered rows -- the diversity is required for a realistic gzip
    ratio (a too-repetitive text collapses to an unrealistic fraction of its
    size; see the docstring). Every token is arithmetic-cycled: numbered
    Given#####/Surname##### person tokens with large coprime steps, day
    1-28, month names on a 12-cycle, years 1830-1910 / 1840-1914, and the
    committed place vocabulary, so consecutive rows share no column value.
    Returns (text, n_rows).
    """
    rows: list[str] = []
    size = 0
    i = 0
    while size < n_chars or not rows:
        row = (
            f"#{i}: {_KINDS[i % 3]}:  Given{i % 100000:05d}"
            f" Surname{(i * 7 + 3) % 100000:05d}"
            f"  {(i % 28) + 1} {_MONTHS[(i // 3) % 12]} {1830 + (i % 81)}"
            f" {_PLACES[(i // 5) % 10]}"
            f"      parents:  Given{(i * 3 + 11) % 100000:05d}"
            f" Surname{(i * 13 + 5) % 100000:05d}"
            f"  {1840 + ((i * 3) % 75)}"
            f" {_PLACES[(i * 7 + 1) % 10]}\n"
        )
        rows.append(row)
        size += len(row)
        i += 1
    return "".join(rows), len(rows)


def _make_config(cache_dir: Path) -> CrawlConfig:
    """The measured session's config: the temp cache_dir, cache on, refresh
    off, and max_requests=0 -- the structural offline guard (any live
    attempt would raise before a socket could exist). The numbered-token
    subject names and empty contact are synthetic by INV-05; the name fields
    are never used on the warm hit path (only the entry text is)."""
    return CrawlConfig(
        given_name="Given00000",
        surname="Surname00000",
        contact="",
        cache_dir=cache_dir,
        use_cache=True,
        refresh_cache=False,
        max_requests=0,
        request_delay_seconds=0.0,
    )


class _CountingReadEntry:
    """Counting proxy over cache_store.read_entry (the T02 counting-proxy
    shape, installed on the module attribute http_client resolves at call
    time); the script installs it for the measured phases and restores the
    real function in a finally."""

    def __init__(self) -> None:
        self.calls = 0
        self._real = cache_store.read_entry

    def __call__(self, cache_dir: Path | str | None, key: str) -> dict | None:
        self.calls += 1
        return self._real(cache_dir, key)


def _fmt(n: int) -> str:
    """Thousand-separated integer, one formatting home."""
    return f"{n:,}"


def main(argv: list[str] | None = None) -> dict:
    """Run the measurement and print the record; returns the record dict
    (the battery compares counts/byte totals between two runs and strips the
    timing-only keys)."""
    parser = argparse.ArgumentParser(
        description=(
            "Measure the on-disk response cache's per-read cost and the D084 "
            "per-run read-memo effect (M011/S03 T03). Offline, synthetic "
            "cache in a temp dir only -- .odessa_cache is never touched."
        ),
    )
    parser.add_argument(
        "--chars", type=int, default=3_100_000,
        help=(
            "target character count of the synthetic hot entry's text "
            "(default 3100000 -- the real hot entry band is ~3.1M chars / "
            "~396KB gz; the script reports the actual gz size it produced)"
        ),
    )
    parser.add_argument(
        "--repeats", type=int, default=40,
        help="repeated gets of the same key within the warmed session (default 40)",
    )
    args = parser.parse_args(argv)
    chars = args.chars
    repeats = args.repeats

    logger = logging.getLogger("measure_cache_read_cost")

    counter = _CountingReadEntry()
    with tempfile.TemporaryDirectory() as tmpdir:
        cache_dir = Path(tmpdir)

        # Seed the synthetic hot entry through the REAL cache store.
        text, n_rows = _build_entry_text(chars)
        key = cache_store.cache_key("GET", _ENTRY_URL, None, None)
        entry = {
            "status_code": 200,
            "url": _ENTRY_URL,
            "text": text,
            "headers": {"Content-Type": "text/html; charset=utf-8"},
            # A static synthetic request record (no dates): the read path
            # never reads it, the entry shape just stays realistic.
            "request": {
                "method": "GET", "url": _ENTRY_URL, "params": None,
                "data": None, "search_name": "", "search_category": "",
                "at": "(synthetic measurement entry; carries no timestamp)",
            },
        }
        cache_store.write_entry(cache_dir, key, entry)
        gz_path, _plain_path = cache_store.entry_paths(cache_dir, key)
        gz_bytes = gz_path.stat().st_size

        print(
            "Synthetic cache-read cost (D084 per-run read memo, M011/S03 T03)"
        )
        print(
            f"  entry: {_fmt(len(text))} chars in {_fmt(n_rows)} rows;"
            f" {_fmt(gz_bytes)} gz bytes (ratio {len(text) / gz_bytes:.1f}x;"
            f" the real hot band is ~396KB gz / ~7.8x)"
        )
        print(
            "  cache: a tempfile.TemporaryDirectory, synthetic entries only;"
            " .odessa_cache is never touched; the measured gets run through a"
            " REAL PoliteSession over that temp cache_dir, and the measured"
            " sessions run with max_requests=0, so a live request is"
            " impossible: every measured get is a warm cache hit."
        )
        print()

        cache_store.read_entry = counter  # counting proxy installed
        try:
            # Phase 1 -- first disk read: one FRESH session per read.
            first_ms: list[float] = []
            first_reads = 0
            for _ in range(FIRST_READ_SESSIONS):
                session = PoliteSession(_make_config(cache_dir), logger)
                t0 = time.monotonic()
                resp = session.get(_ENTRY_URL)
                first_ms.append((time.monotonic() - t0) * 1000.0)
                assert resp.text == text, "the cached entry's text must round-trip"
                assert session.request_count == 0, (
                    "a served cache hit must never take the live path"
                )
                first_reads = counter.calls
                session = None  # the session (and its memo) dies here
            first_read_mean_ms = statistics.mean(first_ms)
            first_read_min_ms = min(first_ms)

            # Phase 2 -- memo re-hits: one warmed session, one populating
            # read, then N timed repeated gets.
            warm_session = PoliteSession(_make_config(cache_dir), logger)
            counter.calls = 0
            warm_resp = warm_session.get(_ENTRY_URL)  # the one disk read, untimed
            assert warm_resp.text == text, "warm entry text must round-trip"
            reads_for_key = counter.calls  # the populating read's call
            if reads_for_key != 1:
                raise AssertionError(
                    f"the warm get must cost exactly one read_entry call, got {reads_for_key}"
                )
            counter.calls = 0  # the pass's count: the N re-hits must add 0
            re_hit_ms: list[float] = []
            for _ in range(repeats):
                t0 = time.monotonic()
                hit = warm_session.get(_ENTRY_URL)
                re_hit_ms.append((time.monotonic() - t0) * 1000.0)
                assert hit is warm_resp, "every re-hit must return the memoized object"
            re_hit_reads = counter.calls  # must be 0: the memo serves them all
            re_hit_total_ms = sum(re_hit_ms)
            re_hit_mean_ms = (
                statistics.mean(re_hit_ms) if re_hit_ms else 0.0
            )
            cache_hit_count = warm_session.cache_hit_count  # repeats + 1

            # Phase 3 -- the memo's residency during a repeated-get pass:
            # trace from before a fresh session's populating read through its
            # N re-hits; the traced current after the populating read is the
            # memo's residency (the parsed response text, held once per
            # distinct key read this run), and the re-hit pass adds ~0 more.
            tracemalloc.start()
            try:
                trace_session = PoliteSession(_make_config(cache_dir), logger)
                traced_resp = trace_session.get(_ENTRY_URL)  # populating read, untimed
                assert traced_resp.text == text, "traced warm entry text must round-trip"
                residency_after_read, peak_after_read = tracemalloc.get_traced_memory()
                for _ in range(repeats):
                    trace_session.get(_ENTRY_URL)
                residency_after_rehits, peak_after_rehits = tracemalloc.get_traced_memory()
            finally:
                # The tracer must never leak past the phase (an AssertionError
                # here would otherwise keep tracing for the rest of the
                # process -- a pytest run of the battery, not just this script).
                tracemalloc.stop()
        finally:
            cache_store.read_entry = counter._real  # restore the real reader

        pre_memo_equivalent_ms = repeats * first_read_mean_ms
        memo_active_pass_ms = re_hit_total_ms

        print(
            f"first disk read (one FRESH session per read, {FIRST_READ_SESSIONS} sessions):"
        )
        print("  " + " ".join(f"{ms:.1f}" for ms in first_ms) + " ms")
        print(
            f"  mean {first_read_mean_ms:.1f} ms per first disk read"
            f" (min {first_read_min_ms:.1f} ms);"
            f" read_entry calls: {first_reads}"
            f" (one per session; reads == sessions)"
        )
        print()
        print(
            f"memo re-hits (one warmed session; its first get paid the one"
            f" disk read, then {repeats} repeated gets):"
        )
        print(
            f"  read_entry calls for the entry's key across the whole warm"
            f" session: {reads_for_key} (the populating first get);"
            f" the {repeats} repeated gets: {re_hit_reads}"
        )
        print(
            f"  re-hit wall: mean {re_hit_mean_ms * 1000.0:.1f} us per get;"
            f" total {re_hit_total_ms:.2f} ms for {repeats} gets"
        )
        print(
            f"  cache_hit_count: {cache_hit_count}"
            f" ({cache_hit_count} served requests,"
            f" {cache_hit_count - 1} of them memo hits)"
        )
        print()
        print(
            f"pre-memo equivalent vs measured memo-active wall"
            f" ({repeats} repeated gets):"
        )
        print(
            f"  pre-memo: {repeats} x {first_read_mean_ms:.1f} ms ="
            f" {pre_memo_equivalent_ms:.1f} ms (each repeated get re-inflates"
            f" the gzip and re-parses the JSON)"
        )
        print(
            f"  memo-active: {memo_active_pass_ms:.2f} ms (re-hit share ~0);"
            f" speedup on the repeated-get pass: ~"
            f"{pre_memo_equivalent_ms / memo_active_pass_ms:.1f}x"
            if memo_active_pass_ms > 0.0
            else f"  memo-active: {memo_active_pass_ms:.2f} ms"
        )
        print()
        print("memo residency (tracemalloc; the Q6 record for the repeat pass's session):")
        print(
            f"  traced current after the populating read:"
            f" +{residency_after_read / 1048576.0:.2f} MiB;"
            f" after the {repeats} re-hits: +{residency_after_rehits / 1048576.0:.2f} MiB"
            f" (re-hits add ~0)"
        )
        print(
            f"  traced peak: +{peak_after_rehits / 1048576.0:.2f} MiB"
            f" (peak includes the one populating read's gzip-inflate /"
            f" JSON-parse transients)"
        )
        print(
            "  the memo holds the parsed response text once per distinct key"
            " read this run; for non-HTML documents the .text str object is"
            " the same object document_texts stores, so there is no extra"
            " copy."
        )
        print()
        print(
            "owed operator step (M011 restatement): the real-corpus warm-cache"
            " contribution stays the operator's measurement on the main"
            " checkout -- the gitignored .odessa_cache is unreachable from"
            " worktrees (MEM079). Warm the real cache, then run the warm"
            " cache-only replay"
        )
        print(
            "    python scripts/reexport_cache_only.py --given <G> --surname <S> \\\n"
            "      --contact <contact> --max-tree-search-depth 1 --max-requests 5000 \\\n"
            "      --cache-dir .odessa_cache"
        )
        print(
            "  and record the run's wall against the M011 S01-era baseline,"
            " reporting it BESIDE the committed synthetic record above -- never"
            " as a substitute for it."
        )

    return {
        "entry_url": _ENTRY_URL,
        "cache_dir": str(cache_dir),
        "chars_requested": chars,
        "rows": n_rows,
        "text_chars": len(text),
        "entry_gz_bytes": gz_bytes,
        "gzip_ratio": round(len(text) / gz_bytes, 1),
        "first_read_sessions": FIRST_READ_SESSIONS,
        "first_reads_total": first_reads,
        "first_read_ms": first_ms,
        "first_read_ms_mean": first_read_mean_ms,
        "first_read_ms_min": first_read_min_ms,
        "repeats": repeats,
        "gets_in_pass": repeats + 1,
        "read_entry_calls_for_key": reads_for_key,
        "re_hit_reads_in_pass": re_hit_reads,
        "re_hit_ms_total": re_hit_total_ms,
        "re_hit_ms_mean": re_hit_mean_ms,
        "cache_hit_count": cache_hit_count,
        "pre_memo_equivalent_ms": pre_memo_equivalent_ms,
        "memo_active_pass_ms": memo_active_pass_ms,
        "re_hit_speedup": (
            pre_memo_equivalent_ms / memo_active_pass_ms
            if memo_active_pass_ms > 0.0
            else None
        ),
        "memo_residency_bytes": residency_after_read,
        "memo_peak_bytes": peak_after_rehits,
        "memo_peak_after_read_bytes": peak_after_read,
        "re_hit_pass_residency_delta_bytes": residency_after_rehits - residency_after_read,
    }


if __name__ == "__main__":
    main()