"""Warm the on-disk response cache by healing recorded cache misses.

The sentinel replay (``scripts/reexport_cache_only.py``) can never write the
cache: a miss is recorded to a JSONL (``--record-misses``) and the run either
aborts or completes degraded. This script is the other half of that pair: it
reads the recorded misses and heals them -- deliberately, politely, and
resumably -- so the next replay is a hit instead of a miss.

The one correctness requirement is that the warmer and the replay derive the
*same* cache key. Rather than reimplementing the formula (which would silently
warm wrong entries and leave the replay missing forever), every entry is
fetched through a REAL ``odessa_tool.http_client.PoliteSession``::

    key  = session._cache_key(method, url, params, data)
    resp = session.get(url, params=params)   # or session.post(url, ..., data=data)

so three things are inherited, never duplicated:

  * ``_cache_key`` -- the byte-identical v1 key formula (cache_store.cache_key);
  * ``_cache_write`` -- the standard write path, including the ``>= 400 never
    cached`` filter and the atomic gzip write;
  * the politeness stack -- the inter-request delay (``--delay``, default
    1.0s), the descriptive User-Agent carrying ``--contact``, the retry
    adapter, and the robots.txt-disallowed-path handling.

Input: the JSONL ``--record-misses`` wrote -- one JSON object per line with the
exact payload the replay's ``_serve`` received::

    {"method": "POST", "url": "...", "params": null, "data": {...}}

``params``/``data`` are replayed verbatim (a recorded ``null`` is passed as an
absent kwarg, exactly as the original request had it), which is what makes the
key match. Extra keys in a line are ignored; a malformed line stops the round
loudly, naming only the line number and the expected shape -- never the line
content, whose POST body carries the searched person's name (INV-05).

Idempotence and resume: before fetching, each entry's key is read through
``cache_store.read_entry``. An entry already present is counted
``already_cached`` and costs no request and no delay, so a re-run heals nothing
and an interrupted pass resumes for free. ``--max-warm N`` caps the number of
*new fetches* per invocation (already-cached skips are free and never consume
the cap); the rest stay in the file for the next round.

Round report (stdout and, with ``--report-json``, a JSON file) -- counts only,
never a name, payload, or cache path:

    already_cached  entry already in the cache (skipped, no request)
    healed          fetched 2xx and written to the cache
    http_error      answered >= 400; reported and NOT written (standard filter)
    network_failed  the transport raised; reported, nothing written

Plus ``misses_total``, ``warmed_attempted``, ``not_attempted`` (left for the
next round -- cap or fatal stop), ``delay_seconds``, ``max_warm``,
``fail_on_error`` and ``exit``.

Exit codes: 0 normally (a capped round that healed some entries is normal);
with ``--fail-on-error``, non-zero when any entry could not be healed
(``http_error`` or ``network_failed``). An unreadable/malformed ``--misses``
file, or a 2xx answer that left no readable entry at the derived key (the
key-divergence failure this design exists to make loud), also exits non-zero.

INV-05: this script embeds no names. The subject arrives only inside the
gitignored input JSONL, the contact only as a runtime argument, and every
report is counts-only. Logging stays at INFO so ``PoliteSession``'s debug
lines (which carry request URLs) are never emitted by this script.

Usage:
  python scripts/warm_cache_misses.py \
      --misses odessa_results/misses.jsonl --contact <contact> \
      --cache-dir .odessa_cache --delay 1.0 --report-json odessa_results/warm.json
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

# Ensure the worktree source is found before an editable install that may
# point at another checkout (same preamble as scripts/reexport_cache_only.py).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool import cache_store
from odessa_tool.config import CrawlConfig
from odessa_tool.http_client import PoliteSession

_LOGGER_NAME = "warm_cache_misses"


class MissFileError(RuntimeError):
    """The ``--misses`` JSONL is unreadable or not the recorded shape.

    The message carries the path, the line number and the expected field shape
    only -- never the line content or a payload value (INV-05).
    """


class WarmWriteError(RuntimeError):
    """A 2xx answer left no readable cache entry at the derived key.

    This is the key-divergence failure mode the warmer exists to make
    impossible to miss: the fetch succeeded, the write path ran, and still the
    entry the next replay will look for is absent. Failing loudly here beats
    reporting a round as healed that a replay would miss again.
    """


@dataclass
class _RoundCounts:
    """Mutable per-round counters -- counts only, never a payload."""

    already_cached: int = 0
    healed: int = 0
    http_error: int = 0
    network_failed: int = 0
    #: New fetches attempted this round (healed + http_error + network_failed).
    attempted: int = 0
    #: Entries inspected this round (attempts plus already-cached skips).
    processed: int = 0


def _read_misses(path: Path) -> list[dict]:
    """Parse the recorded-misses JSONL into the four replayable fields.

    Blank lines are skipped (an append-only file closed per miss can end with
    a trailing newline). Anything else that is not ``{method: GET|POST,
    url: str, params: dict|null, data: dict|null}`` stops the round: a warmer
    that guessed at a malformed line would warm a key the replay never asks
    for. Every error message names the line number and the expected shape,
    never the line's content (the POST body carries the searched name).
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise MissFileError(
            f"--misses {path} is unreadable: {exc.strerror or exc}") from exc

    entries: list[dict] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            raise MissFileError(
                f"--misses {path} line {lineno}: not a JSON object "
                f"(payloads are never echoed)") from None
        if not isinstance(row, dict):
            raise MissFileError(
                f"--misses {path} line {lineno}: expected a JSON object "
                f"(payloads are never echoed)")
        method = row.get("method")
        if method not in ("GET", "POST"):
            raise MissFileError(
                f"--misses {path} line {lineno}: expected method 'GET' or "
                f"'POST' (payloads are never echoed)")
        if not isinstance(row.get("url"), str):
            raise MissFileError(
                f"--misses {path} line {lineno}: expected a string url "
                f"(payloads are never echoed)")
        params = row.get("params")
        data = row.get("data")
        for field_name, value in (("params", params), ("data", data)):
            if value is not None and not isinstance(value, dict):
                raise MissFileError(
                    f"--misses {path} line {lineno}: expected {field_name} to "
                    f"be an object or null (payloads are never echoed)")
        # Keep exactly the four fields the replay records; a future producer
        # may add metadata, and it must never disturb the key payload.
        entries.append({"method": method, "url": row["url"],
                        "params": params, "data": data})
    return entries


def _build_config(args: argparse.Namespace, attempts: int) -> CrawlConfig:
    """The session config for one warming round.

    The request budget is set to the number of new fetches this round may
    attempt, so ``PoliteSession``'s budget guard can never truncate a round
    mid-list (already-cached skips cost no slot). ``user_agent`` derives from
    ``contact`` exactly as a live crawl's does -- the descriptive UA is part of
    the inherited politeness stack.
    """
    return CrawlConfig(
        given_name="",
        surname="",
        contact=args.contact,
        max_requests=max(attempts, 1),
        request_delay_seconds=args.delay,
        cache_dir=Path(args.cache_dir),
        use_cache=True,
        refresh_cache=False,
    )


def _fetch_one(session: PoliteSession, config: CrawlConfig, key: str,
               entry: dict, logger: logging.Logger) -> str:
    """Heal one entry through the session; return the outcome class name.

    The recorded payload is replayed verbatim: a recorded ``null`` params/data
    is passed as an absent kwarg (what the original request had), an empty
    dict stays ``{}``. ``PoliteSession`` derives the key, throttles, fetches,
    and writes through its standard path -- including the ``>= 400 never
    cached`` filter, so an error answer is counted and never written.

    Transport failures stay per-entry: a 3-4 hour pass must not die on one
    dead link. They are counted and reported, and ``--fail-on-error`` turns
    them into a non-zero exit at the end. A 2xx answer that left no readable
    entry raises ``WarmWriteError`` instead: that is a key divergence, which
    must stop the round rather than report a lie.
    """
    kwargs: dict[str, Any] = {}
    if entry["params"] is not None:
        kwargs["params"] = entry["params"]
    if entry["method"] == "POST" and entry["data"] is not None:
        kwargs["data"] = entry["data"]

    try:
        if entry["method"] == "GET":
            resp = session.get(entry["url"], **kwargs)
        else:
            resp = session.post(entry["url"], **kwargs)
    except requests.RequestException as exc:
        # Exception type only: the message may echo the URL, never a payload.
        logger.warning("network failure (%s) on %s %s",
                       type(exc).__name__, entry["method"], entry["url"])
        return "network_failed"

    if resp.status_code >= 400:
        logger.warning("HTTP %d on %s %s -- not cached (standard filter)",
                       resp.status_code, entry["method"], entry["url"])
        return "http_error"

    if cache_store.read_entry(config.cache_dir, key) is None:
        raise WarmWriteError(
            f"a 2xx answer left no cache entry at the derived key "
            f"(method {entry['method']}); the warmer and the replay would "
            f"disagree -- stopping this round")
    return "healed"


def _warm_entries(entries: list[dict], config: CrawlConfig,
                  max_warm: int | None, counts: _RoundCounts,
                  logger: logging.Logger) -> None:
    """Walk the recorded misses, healing each uncached one.

    ``counts`` is mutated in place so a fatal stop still reports the progress
    that was made. The session is the real ``PoliteSession``; tests stub the
    transport one layer below it (class-level ``requests.Session.get/post``),
    which keeps every step of this function production code.
    """
    session = PoliteSession(config, logger)

    for entry in entries:
        if max_warm is not None and counts.attempted >= max_warm:
            break
        # The identity check is the session's own key derivation, read through
        # cache_store: the warmer literally asks the same function the replay
        # will ask.
        key = session._cache_key(
            entry["method"], entry["url"], entry["params"], entry["data"])
        if cache_store.read_entry(config.cache_dir, key) is not None:
            counts.already_cached += 1
            counts.processed += 1
            continue

        counts.attempted += 1
        counts.processed += 1
        outcome = _fetch_one(session, config, key, entry, logger)
        if outcome == "healed":
            counts.healed += 1
            if counts.healed % 100 == 0:
                # Name-free progress line for a multi-hour pass.
                logger.info("progress: healed=%d already_cached=%d "
                            "http_error=%d network_failed=%d",
                            counts.healed, counts.already_cached,
                            counts.http_error, counts.network_failed)
        elif outcome == "http_error":
            counts.http_error += 1
        elif outcome == "network_failed":
            counts.network_failed += 1


def _build_report(counts: _RoundCounts, *, misses_total: int, delay: float,
                  max_warm: int | None, fail_on_error: bool,
                  exit_code: int) -> dict:
    """The round's name-free payload.

    Counts and configuration only: no name, no URL, no payload, no cache path.
    ``not_attempted`` is what the next round still owns -- entries left by
    ``--max-warm`` or by a fatal stop; zero on a completed uncapped round.
    """
    return {
        "already_cached": counts.already_cached,
        "healed": counts.healed,
        "http_error": counts.http_error,
        "network_failed": counts.network_failed,
        "misses_total": misses_total,
        "warmed_attempted": counts.attempted,
        "not_attempted": misses_total - counts.processed,
        "delay_seconds": delay,
        "max_warm": max_warm,
        "fail_on_error": fail_on_error,
        "exit": exit_code,
    }


def _summary_line(report: dict) -> str:
    """One name-free stdout line with the four outcome counts."""
    return (
        "warm_cache_misses: "
        f"already_cached={report['already_cached']} "
        f"healed={report['healed']} "
        f"http_error={report['http_error']} "
        f"network_failed={report['network_failed']} "
        f"misses_total={report['misses_total']} "
        f"not_attempted={report['not_attempted']} "
        f"exit={report['exit']}"
    )


def _positive_or_zero(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("expected an integer") from None
    if number < 0:
        raise argparse.ArgumentTypeError("expected a non-negative integer")
    return number


def _non_negative_float(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("expected a number") from None
    if number < 0:
        raise argparse.ArgumentTypeError("expected a non-negative number")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Heal recorded cache misses through the real polite "
                    "session (never reimplements the cache key).")
    parser.add_argument("--misses", type=Path, required=True, metavar="PATH",
                        help="the JSONL --record-misses wrote (method, url, "
                             "params, data per line); gitignored operator state")
    parser.add_argument("--cache-dir", default=".odessa_cache",
                        help="the response cache to heal (default: .odessa_cache)")
    parser.add_argument("--delay", type=_non_negative_float, default=1.0,
                        help="inter-request delay in seconds (default: 1.0 -- "
                             "never go below it against the live site)")
    parser.add_argument("--max-warm", type=_positive_or_zero, default=None,
                        metavar="N",
                        help="cap the number of NEW fetches this invocation makes "
                             "(already-cached skips are free and never consume "
                             "the cap); the rest stay for the next round")
    parser.add_argument("--contact", required=True,
                        help="User-Agent contact string (a runtime argument; "
                             "never stored by this script)")
    parser.add_argument("--report-json", type=Path, default=None, metavar="PATH",
                        help="write the name-free round report as JSON here "
                             "(gitignored location)")
    parser.add_argument("--fail-on-error", action="store_true",
                        help="exit non-zero when any entry could not be healed "
                             "(an http_error or a network failure)")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
    )
    logger = logging.getLogger(_LOGGER_NAME)

    try:
        entries = _read_misses(Path(args.misses))
    except MissFileError as exc:
        print(f"warm_cache_misses: {exc}")
        return 1

    # A capped round can make at most --max-warm fetches; an uncapped round at
    # most one per recorded line. The budget is exactly that, so the session's
    # own guard never truncates the round it was asked to run.
    attempts = (len(entries) if args.max_warm is None
                else min(args.max_warm, len(entries)))
    config = _build_config(args, attempts)

    counts = _RoundCounts()
    fatal: str | None = None
    logger.info("warming %d recorded miss(es) through the polite session "
                "(delay=%.1fs, max_warm=%s, already-cached skips are free)",
                len(entries), args.delay,
                "all" if args.max_warm is None else args.max_warm)
    try:
        _warm_entries(entries, config, args.max_warm, counts, logger)
    except (WarmWriteError, OSError) as exc:
        # A disk write failure or a key divergence: keep the progress already
        # made on disk (entries are written atomically, per entry), report it,
        # and stop loudly. The next round resumes from the cache itself.
        fatal = str(exc)

    failures = counts.http_error + counts.network_failed
    exit_code = 1 if (fatal is not None or
                      (args.fail_on_error and failures)) else 0
    report = _build_report(
        counts,
        misses_total=len(entries),
        delay=args.delay,
        max_warm=args.max_warm,
        fail_on_error=args.fail_on_error,
        exit_code=exit_code,
    )

    print(_summary_line(report))
    if fatal is not None:
        print(f"warm_cache_misses: ABORTED: {fatal}")
    if args.report_json is not None:
        target = Path(args.report_json)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps(report, indent=2, sort_keys=True) + "\n",
                encoding="utf-8")
        except OSError as exc:
            print(f"warm_cache_misses: cannot write --report-json {target}: "
                  f"{exc.strerror or exc}")
            return 1
        print("warm_cache_misses: report json written")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
