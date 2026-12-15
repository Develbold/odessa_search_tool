"""Cache-only re-export: replay a review export through the current engine.

Regenerates an export (including the whole-document review index and
documents store) against an already-warm on-disk response cache without
issuing a single live network request -- the cache-replay re-export the
review-harness measurement notes call for (docs/open_tasks.md section 21's
measurement note). Modeled on scripts/compare_search_order.py's --mode
cache: the crawl's PoliteSession is replaced by a cache-only session whose
underlying ``requests.Session`` is a raising sentinel, so a live request is
structurally impossible, not merely discouraged.

Two miss policies:

  --on-miss abort (default)  a cache miss raises immediately; the run ends
                             loudly with the miss count and the first miss's
                             method and URL (never the POST body: query
                             strings carry the searched names, INV-05).
  --on-miss empty404         a cache miss returns a minimal 404-like
                             response so the run completes; the export is
                             then DEGRADED -- report the miss count with it,
                             never present it as a clean replay.

Either way the runner afterwards re-reads the run's own search log and
asserts it records zero live request lines ("GET  #N"/"POST #N" -- cache
hits log "(cached)" instead), then prints the review-store counts the CLI
logged, so a caller can verify "0 fetched documents, cache hits only" from
the run's own log.

Recall seeding interplay (D076, M010/S03): when the re-run's output
directory holds a live ``<base>_review_verdicts.jsonl`` for the same
root, the crawl now automatically seeds the reviewer's missing-person
recalls as extra by-name search subjects -- names the previous run never
searched, so a warm cache cannot serve them and every seed's search is a
guaranteed miss. The miss policies are the honest answers to that:
the default ``--on-miss abort`` fails loudly before any live request is
issued (the sentinel session makes one structurally impossible anyway);
``--on-miss empty404`` completes the replay degraded -- the seeds land
as searched-but-empty persons -- and the printed miss count must be
reported with that export, never presented as a clean replay.

A/B measurement switches: ``--no-concurrent-union-father-split`` (M061),
``--no-cross-document-row-merge`` (M057) and ``--no-source-less-mint-guard``
(M064/S03) are forwarded to the crawl unchanged. Same corpus, same cache,
same requests -- only the named pass differs -- so a "before" replay with the
switch and an "after" replay without it isolate that pass's effect without
depending on the operator export's own engine vintage.

``--no-blood-eligibility-gate`` (M093) forwards the crawl's blood-eligibility
rollback, so a replay can run the pre-gate traversal shape against a cache
warmed before the gate existed. It is also the flag the aborted-run report
reads to state its own posture (section 8.1 of the design contract).

``--record-misses PATH`` appends one JSON object per cache miss to PATH, with
the exact payload ``_serve`` received -- ``method``, ``url``, ``params``,
``data``. Recording happens under BOTH miss policies: an ``abort`` miss is
recorded and then raises, an ``empty404`` miss is recorded and then answered
with the synthetic 404, so an aborted run keeps every miss it reached. The
file is gitignored operator state (the payloads carry the searched names,
INV-05) and is the input ``scripts/warm_cache_misses.py`` heals from; the
in-memory 20-sample stdout list stays for quick diagnosis only. Recording is
append-only: a miss is never written to the response cache by this runner.

``--report-json PATH`` writes the run's own provenance as one name-free JSON
object (exit code, cache hit/miss counts, ``misses_recorded``, live-request
counts, the search log's live-request line count, the log's filename, the
miss sample count, ``misses_served`` and a producer-side ``degraded`` boolean
that is true exactly when at least one miss was served). It also attests the
traversal posture: ``gate_scope`` plus the four scope-ring counts, copied from
the run's own ``<base>_scope_summary.json`` (never re-derived). It is written
on an aborted run too, so a consumer never has to scrape stdout;
``scripts/m064_replay_census.py`` reads it when present and falls back to the
printed lines otherwise, and ``scripts/m062_emigration_census.py`` refuses a
report whose ``degraded`` flag contradicts the counts it carries. Write it to
a gitignored location.

Usage:
  python scripts/reexport_cache_only.py --given <given> --surname <surname> \
      --contact <contact> --max-tree-search-depth 2 --max-generations 5 \
      --max-requests 5000 \
      --output-dir odessa_results --cache-dir .odessa_cache

INV-05: this script is name-free -- the subject and contact arrive only as
runtime arguments; nothing real is embedded here. All output files go to
--output-dir, which must be a gitignored location (the default is).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

# Ensure the worktree source is found before an editable install that may
# point at another checkout (same preamble as scripts/compare_search_order.py).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool import cli, crawl
from odessa_tool.cache_store import read_entry
from odessa_tool.config import CrawlConfig
from odessa_tool.http_client import CacheMissError, PoliteSession, _CachedResponse


class _NoNetworkSentinel:
    """Replaces PoliteSession's ``requests.Session``; raises on any use."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(
            f"Cache-only re-export: attempted live network call via .{name}(). "
            "No live request may be issued by this runner."
        )


class MissRecordingError(RuntimeError):
    """``--record-misses`` could not append a miss to its JSONL.

    The recording request is the point of the run (it feeds the warmer), so
    an unwritable path stops the replay loudly instead of silently dropping
    the payload the operator asked to keep. The message names the path and
    the request method/URL only -- never the POST body (INV-05).
    """


class _CacheOnlyReplaySession(PoliteSession):
    """Serves every request from the on-disk cache; never touches the net.

    Cache hits are counted and cost no budget slot (PoliteSession's own
    accounting). Misses either raise (``--on-miss abort``) or return a
    404-like empty response (``--on-miss empty404``) -- a miss is never
    written to the cache, so the operator's warm cache is left untouched.

    When ``record_misses_path`` is set, EVERY miss is appended losslessly to
    that JSONL as ``{method, url, params, data}`` before the miss policy
    runs, so an aborted run keeps every miss it reached (M092/S01). The
    file is gitignored operator state; the payloads carry searched names,
    which is why no payload ever reaches stdout or the report (INV-05).
    """

    def __init__(self, config: CrawlConfig, logger) -> None:
        super().__init__(config, logger)
        self.session = _NoNetworkSentinel()  # type: ignore[assignment]
        self.cache_misses = 0
        self.missed_urls: list[str] = []
        # main() sets the class attribute before the crawl starts; a test may
        # instead assign the instance attribute directly.
        self.record_misses_path: Path | None = self._record_misses_path
        self.misses_recorded = 0
        self._record_misses_dir_ready = False

    _record_misses_path: Path | None = None

    def _record_miss(self, method: str, url: str, params: dict | None,
                     data: dict | None) -> None:
        """Append one miss verbatim; the payloads are recorded as received.

        No normalisation: an absent ``params`` is written as JSON null and an
        empty dict as ``{}``, so the warmer replays byte-identical inputs and
        the cache-key derivation matches. The file is opened/closed per miss
        and flushed by the close, so a crash or abort leaves every already
        recorded line on disk.
        """
        path = self.record_misses_path
        if path is None:
            return
        payload = {"method": method, "url": url, "params": params, "data": data}
        try:
            if not self._record_misses_dir_ready:
                path.parent.mkdir(parents=True, exist_ok=True)
                self._record_misses_dir_ready = True
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        except OSError as exc:
            raise MissRecordingError(
                f"--record-misses could not append to {path} for {method} {url}: "
                f"{exc.strerror or exc} -- no live request was issued"
            ) from exc
        self.misses_recorded += 1

    def _serve(self, method: str, url: str, params: dict | None,
               data: dict | None) -> _CachedResponse:
        key = self._cache_key(method, url, params, data)
        entry = read_entry(self.config.cache_dir, key)
        if entry is not None:
            self.cache_hit_count += 1
            # The same '(cached)' debug line the live PoliteSession logs on
            # a hit, so the run's search log keeps its cache-hit audit
            # surface (a cache-only run's log must read "cache hits only").
            self.logger.debug("%s (cached) %s", "GET " if method == "GET" else "POST", url)
            return _CachedResponse(entry)
        self.cache_misses += 1
        if len(self.missed_urls) < 20:
            self.missed_urls.append(f"{method} {url}")
        # Record before the policy branch: the abort policy raises next, and
        # the miss it stopped on must still be in the operator's JSONL.
        self._record_miss(method, url, params, data)
        if self._on_miss == "abort":
            raise CacheMissError(
                f"cache miss on {method} {url} -- the warm cache does not "
                f"cover this replay; no live request was issued"
            )
        # The empty404 path consumes a budget slot exactly as a live request
        # would, so --max-requests still polices a degraded replay.
        self._check_budget(url)
        self.request_count += 1
        return _CachedResponse({"status_code": 404, "url": url, "text": "",
                                "headers": {}})

    _on_miss = "abort"

    def get(self, url: str, **kwargs: Any) -> _CachedResponse:  # type: ignore[override]
        return self._serve("GET", url, kwargs.get("params"), None)

    def post(self, url: str, **kwargs: Any) -> _CachedResponse:  # type: ignore[override]
        return self._serve("POST", url, kwargs.get("params"), kwargs.get("data"))


def _build_cli_argv(args: argparse.Namespace) -> list[str]:
    """The ``odessa_tool.cli`` argv this runner replays with.

    Kept as a function so the field-rollback switches it forwards (the
    M061 father split and the M057 cross-document-row merge) are pinned by
    a unit test: a switch that silently stops reaching the crawl would
    turn an A/B replay's two halves into the same run.
    """
    argv = [
        "--given", args.given, "--surname", args.surname,
        "--contact", args.contact,
        "--max-tree-search-depth", str(args.max_tree_search_depth),
        "--max-generations", str(args.max_generations),
        "--max-requests", str(args.max_requests),
        "--max-docs-per-person", str(args.max_docs_per_person),
        "--delay", "0",  # cache reads: pacing is meaningless, no live request either way
        "--output-dir", args.output_dir,
        "--cache-dir", args.cache_dir,
        "--yes",
    ]
    if args.no_concurrent_union_father_split:
        argv.append("--no-concurrent-union-father-split")
    for subject in args.search_subject:
        argv.extend(["--search-subject", subject])
    if args.no_cross_document_row_merge:
        argv.append("--no-cross-document-row-merge")
    if args.no_source_less_mint_guard:
        argv.append("--no-source-less-mint-guard")
    if args.no_alternate_surname_search:
        # M088/S01: the alternate-surname search is default-on and appends
        # queries a pre-M088 warm cache does not hold, so the zero-request
        # replay pins its field rollback (R142).
        argv.append("--no-alternate-surname-search")
    if args.no_derive_child_search_subjects:
        # M085/S02: the surname-less child terminal-subject derivation is
        # default-on and appends the child's own-name queries, which a
        # pre-M085 warm cache does not hold for the same reason.
        argv.append("--no-derive-child-search-subjects")
    if args.no_blood_eligibility_gate:
        # M093: the blood-eligibility gate is default-on, so a pre-gate
        # traversal replay (and the certificate's gate-off posture) needs
        # the crawl's rollback forwarded unchanged.
        argv.append("--no-blood-eligibility-gate")
    if args.allow_out_of_scope_subject:
        # M093: forward the terminal override so a replay whose recorded
        # explicit subject is out-of-ring reaches the gated-override posture
        # instead of dying in the pre-flight in-band rc-2 refusal.
        argv.append("--allow-out-of-scope-subject")
    if args.ambiguity_fallback_max_requests is not None:
        # M093: the scheduler's request cap, forwarded when the operator
        # replays an A/B pair with a non-default bound.
        argv.extend([
            "--ambiguity-fallback-max-requests",
            str(args.ambiguity_fallback_max_requests),
        ])
    if args.gedcom_export_all:
        # The acceptance census reads <base>_blood_spouse_parents_closure.ged,
        # which the CLI only writes behind this opt-in. Forwarding the alias
        # (not the four individual flags) keeps the runner's argv the same
        # spelling an operator would use by hand.
        argv.append("--gedcom-export-all")
    return argv


def _build_report(
    *, rc: int, session: "_CacheOnlyReplaySession | None", live: int,
    log_name: str, on_miss: str, aborted: bool,
    scope: dict | None = None, gate_off: bool = False,
) -> dict:
    """The runner's name-free provenance payload.

    Kept as a function so a consumer's contract is testable without driving a
    whole crawl. Two derived fields make the producer's reading explicit
    instead of leaving every consumer to re-derive it:

    * ``misses_served`` -- cache misses that were answered with the 404-like
      empty response (so the run completed partially). An aborted run served
      none: it stopped at the first miss.
    * ``degraded`` -- true exactly when at least one miss was served. A
      ``--on-miss empty404`` replay is therefore marked degraded by its own
      producer, so a consumer cannot mistake completion for a clean replay.

    ``misses_recorded`` counts the misses appended to ``--record-misses``
    (0 when recording was not requested, ``None`` when the crawl never
    produced a session). On a completed recorded run it equals
    ``cache_misses``; on an aborted run it equals the misses reached so far,
    which is one more than ``misses_served`` (the aborting miss was recorded
    but not answered).

    The five traversal fields are copied from the run's own scope record
    (``<base>_scope_summary.json``), never re-derived: ``gate_scope`` and the
    four ``scope_`` counts. ``gate_scope`` is the posture the *run* recorded
    about itself; when no scope record exists (the run aborted before the
    artefact was written) the four counts are ``None`` -- never 0, because a
    zero count is a measurement this run did not make -- and ``gate_scope``
    falls back to the flag-derived posture: ``full`` when the rollback was
    passed, ``gated`` otherwise.

    Counts and reason strings only -- never a URL, a query body or a person
    name (INV-05).
    """
    misses = session.cache_misses if session is not None else None
    misses_served = 0 if (session is None or aborted) else (misses or 0)
    if scope is None:
        gate_scope = "full" if gate_off else "gated"
        scope_blood = scope_affinal = scope_in_law_parents = scope_total = None
    else:
        gate_scope = scope["gate_scope"]
        scope_blood = scope["blood"]
        scope_affinal = scope["affinal"]
        scope_in_law_parents = scope["in_law_parents"]
        scope_total = scope["total"]
    return {
        "exit": rc,
        "cache_hits": session.cache_hit_count if session is not None else None,
        "cache_misses": misses,
        "misses_recorded": session.misses_recorded if session is not None else None,
        "live_requests": 0 if session is not None else None,
        "search_log_live_request_lines": live,
        "search_log": log_name,
        "missed_samples": len(session.missed_urls) if session is not None else 0,
        "on_miss": on_miss,
        "aborted": aborted,
        "misses_served": misses_served,
        "degraded": bool(misses_served > 0),
        "gate_scope": gate_scope,
        "scope_blood": scope_blood,
        "scope_affinal": scope_affinal,
        "scope_in_law_parents": scope_in_law_parents,
        "scope_total": scope_total,
    }


def _newest_search_log(output_dir: Path) -> Path:
    logs = sorted(output_dir.glob("search_log_*.txt"), key=lambda p: p.stat().st_mtime)
    if not logs:
        raise SystemExit(f"no search log written under {output_dir} -- the run did not start?")
    return logs[-1]


def _newest_scope_record(output_dir: Path, *, not_before_mtime: float | None = None) -> dict | None:
    """This run's own ``<base>_scope_summary.json``, or ``None``.

    Mirrors ``_newest_search_log``, with one honesty guard the reused
    ``--output-dir`` case needs (review required change 3): when
    *not_before_mtime* is given, a record whose mtime is not strictly newer
    was written by an EARLIER run and is never attributed to this one -- a
    completed run whose own non-fatal scope write failed must not silently
    adopt the previous run's counts into its report and certificate.  The
    record is consumed verbatim -- the certificate copies ``gate_scope`` and
    the four ring counts and never re-derives them (design contract 8.3).
    """
    records = sorted(
        output_dir.glob(f"*{crawl.SCOPE_SUMMARY_SUFFIX}"),
        key=lambda p: p.stat().st_mtime,
    )
    if not records:
        return None
    newest = records[-1]
    if not_before_mtime is not None and newest.stat().st_mtime <= not_before_mtime:
        return None
    try:
        return json.loads(newest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        # Symmetric with the crawl's non-fatal scope-write contract: a corrupt
        # or unreadable diagnostic artefact must not cost the whole report.
        # The filename is not echoed because it carries the subject's name.
        print(
            "reexport_cache_only: unreadable scope record "
            f"({type(exc).__name__}); reporting an unmeasured scope",
            file=sys.stderr,
        )
        return None


def _count_live_request_lines(log_path: Path) -> tuple[int, list[str]]:
    """Live request lines are the engine's own 'GET  #N url'/'POST #N url'
    debug lines; cache hits are logged with a '(cached)' marker instead."""
    live_pattern = re.compile(r"(?:GET|POST) +#\d+ +https?://\S+")
    hits = 0
    samples: list[str] = []
    with open(log_path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if live_pattern.search(line):
                hits += 1
                if len(samples) < 5:
                    samples.append(line.strip())
    return hits, samples


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Cache-replay re-export of a review session (no live requests).")
    parser.add_argument("--given", required=True)
    parser.add_argument("--surname", required=True)
    parser.add_argument("--contact", required=True,
                        help="User-Agent contact string (never stored by this script)")
    parser.add_argument("--output-dir", default="odessa_results")
    parser.add_argument("--cache-dir", default=".odessa_cache")
    parser.add_argument("--max-tree-search-depth", type=int, default=2)
    parser.add_argument("--max-generations", type=int, default=5)
    parser.add_argument("--max-requests", type=int, default=5000,
                        help="The budget guard the replay runs under; a fully "
                             "cached replay never spends a slot (hits are free)")
    parser.add_argument("--max-docs-per-person", type=int, default=10,
                        help="Per-person document-fetch cap the replay runs under "
                             "(default 10, the crawl default). Hits beyond the cap "
                             "are processed from their search SNIPPET instead of the "
                             "full document text -- a different code path, so a "
                             "replay meant to mirror a capped run must pass the same "
                             "value.")
    parser.add_argument("--search-subject", action="append", default=[], metavar="NAME",
                        help="Forwarded to the crawl: an explicit terminal direct search "
                             "subject (repeatable; 'Given Surname' or 'Surname, Given'). A targeted "
                             "replay names the people the ordinary traversal never searches.")
    parser.add_argument("--no-concurrent-union-father-split", action="store_true",
                        help="Replay with the M061 concurrent-union father split OFF. "
                             "Same corpus, same cache, same requests -- only the split "
                             "differs, which is the before/after baseline a split "
                             "measurement needs.")
    parser.add_argument("--no-cross-document-row-merge", action="store_true",
                        help="Replay with the M057 cross-document family-row merge OFF. "
                             "Same corpus, same cache, same requests -- only the merge "
                             "differs, which is the before/after baseline a merge "
                             "measurement needs (the flag itself is the crawl's "
                             "--no-cross-document-row-merge rollback).")
    parser.add_argument("--no-source-less-mint-guard", action="store_true",
                        help="Replay with the M064/S03 source-less mint guard OFF. "
                             "Same corpus, same cache, same requests -- only the guard "
                             "differs, so the pre-M064 minting behaviour is the "
                             "before half of an A/B measurement (the flag itself is "
                             "the crawl's --no-source-less-mint-guard rollback).")
    parser.add_argument("--no-alternate-surname-search", action="store_true",
                        help="Replay with the M088/S01 alternate-surname search OFF. "
                             "Same corpus, same cache; the flag is the crawl's "
                             "--no-alternate-surname-search rollback, so a replay "
                             "against a cache warmed by the pre-M088 crawl shape "
                             "stays zero-request.")
    parser.add_argument("--no-derive-child-search-subjects", action="store_true",
                        help="Replay with the M085/S02 surname-less child "
                             "terminal-subject derivation OFF. Same corpus, same "
                             "cache; the flag is the crawl's "
                             "--no-derive-child-search-subjects rollback, so a replay "
                             "against a cache warmed by the pre-M085 crawl shape "
                             "stays zero-request.")
    parser.add_argument("--no-blood-eligibility-gate", action="store_true",
                        help="Replay with the M093 blood-eligibility gate OFF. The "
                             "flag is the crawl's --no-blood-eligibility-gate "
                             "rollback, so a replay against a cache warmed by the "
                             "pre-M093 traversal stays zero-request; a report from a "
                             "run with no scope artefact then states gate_scope "
                             "'full' about itself.")
    parser.add_argument("--allow-out-of-scope-subject", action="store_true",
                        help="Forward the crawl's M093 terminal override so a replay "
                             "whose recorded explicit subject sits outside the ring "
                             "stays zero-request: without it, the replay's pre-flight "
                             "refusal (in-band rc 2) aborts the replay against a "
                             "gated warm-record cache just like the live run it "
                             "mirrors. The report records 'gated-override' from the "
                             "run's own scope artefact.")
    parser.add_argument("--ambiguity-fallback-max-requests", type=int, default=None,
                        help="Forward a different bound for the M093 ambiguity "
                             "fallback's request cap. The replay inherits the crawl's "
                             "default (96) when omitted; forwarding a value keeps an "
                             "A/B replay's two halves measuring the same scheduler.")
    parser.add_argument("--gedcom-export-all", action="store_true",
                        help="Forward --gedcom-export-all to the crawl so the replay writes "
                             "every opt-in GEDCOM scope (including "
                             "<base>_blood_spouse_parents_closure.ged, the acceptance census "
                             "input). Off by default; the default replay writes the same "
                             "files as a plain crawl.")
    parser.add_argument("--report-json", type=Path, default=None,
                        help="write the run's name-free provenance as JSON here "
                             "(written on an aborted run too; gitignored location)")
    parser.add_argument("--record-misses", type=Path, default=None, metavar="PATH",
                        help="append every cache miss (method, url, params, data) "
                             "as one JSON object per line to PATH -- gitignored "
                             "operator state, the input scripts/warm_cache_misses.py "
                             "heals from. Off by default; recording is append-only "
                             "and never writes the response cache.")
    parser.add_argument("--on-miss", choices=["abort", "empty404"], default="abort",
                        help="abort: fail loudly on the first cache miss; "
                             "empty404: complete the run degraded (report misses)")
    args = parser.parse_args(argv)

    argv_cli = _build_cli_argv(args)

    _CacheOnlyReplaySession._on_miss = args.on_miss
    _CacheOnlyReplaySession._record_misses_path = args.record_misses
    if args.record_misses is not None:
        # Fail before the crawl if the operator-state path is unusable: a run
        # whose recording silently could not start would waste the replay and
        # leave nothing for the warmer to heal.
        try:
            args.record_misses.parent.mkdir(parents=True, exist_ok=True)
            with open(args.record_misses, "a", encoding="utf-8"):
                pass
        except OSError as exc:
            print(f"reexport_cache_only: cannot open --record-misses "
                  f"{args.record_misses}: {exc.strerror or exc}")
            return 1
    original = crawl.PoliteSession
    holder: list[_CacheOnlyReplaySession] = []
    # Run-boundary marker for the scope record: a reused --output-dir may
    # still hold the PREVIOUS run's <base>_scope_summary.json; a record whose
    # mtime is not newer than this snapshot was written by that earlier run
    # and must never be attributed to this one (review required change 3) --
    # including a completed run whose own non-fatal scope write failed.
    scope_records_before = sorted(
        Path(args.output_dir).glob(f"*{crawl.SCOPE_SUMMARY_SUFFIX}"),
        key=lambda p: p.stat().st_mtime,
    )
    scope_record_floor = (
        scope_records_before[-1].stat().st_mtime if scope_records_before else None
    )

    class _Capturing(_CacheOnlyReplaySession):
        def __init__(self, cfg: CrawlConfig, lgr) -> None:
            super().__init__(cfg, lgr)
            holder.append(self)

    crawl.PoliteSession = _Capturing  # type: ignore[attr-defined]
    rc = 0
    aborted = False
    try:
        rc = cli.main(argv_cli)
    except CacheMissError as exc:
        print(f"reexport_cache_only: ABORTED on cache miss: {exc}")
        rc = 1
        aborted = True
    except MissRecordingError as exc:
        # Recording was requested and the JSONL could not be written: the
        # operator state the warmer needs would silently lose a payload, so
        # the replay stops instead of reporting a run it cannot document.
        print(f"reexport_cache_only: ABORTED on miss recording: {exc}")
        rc = 1
        aborted = True
    finally:
        crawl.PoliteSession = original  # type: ignore[attr-defined]

    session = holder[0] if holder else None
    print(f"reexport_cache_only: exit={rc}")
    if session is not None:
        print(f"reexport_cache_only: cache_hits={session.cache_hit_count} "
              f"cache_misses={session.cache_misses} live_requests=0 (sentinel session)")
        if args.record_misses is not None:
            # Count only -- the payloads live in the operator-state JSONL.
            print(f"reexport_cache_only: misses_recorded={session.misses_recorded}")
        for missed in session.missed_urls:
            print(f"reexport_cache_only: MISS {missed}")

    log_path = _newest_search_log(Path(args.output_dir))
    live, samples = _count_live_request_lines(log_path)
    print(f"reexport_cache_only: search log {log_path.name} live-request lines={live}")
    for sample in samples:
        print(f"reexport_cache_only: LIVE LINE SAMPLE {sample}")

    store_log = Path(args.output_dir)
    review_lines = []
    for log in sorted(store_log.glob("search_log_*.txt"), key=lambda p: p.stat().st_mtime):
        text = log.read_text(encoding="utf-8", errors="replace")
        review_lines = [line.strip() for line in text.splitlines()
                        if "Wrote review" in line]
        if review_lines:
            break
    for line in review_lines:
        print(f"reexport_cache_only: {line}")

    if args.report_json is not None:
        # Name-free provenance only: counts, the log's filename and the miss
        # sample count -- never a URL, a query body or a person name (INV-05).
        # Written before the exit decision so an aborted run carries its own
        # explanation as data, not just as text a consumer must scrape.
        # The scope record belongs to this run only when the crawl completed
        # AND wrote the artefact inside this run's window: an aborted replay
        # never reached the terminal scope artefact, and a completed run
        # whose own scope write failed must not adopt an older summary in
        # --output-dir -- it is another run's and must not be attributed to
        # this one.
        scope_record = (
            None if aborted
            else _newest_scope_record(Path(args.output_dir), not_before_mtime=scope_record_floor)
        )
        report = _build_report(
            rc=rc,
            session=session,
            live=live,
            log_name=log_path.name,
            on_miss=args.on_miss,
            aborted=aborted,
            scope=scope_record,
            gate_off=args.no_blood_eligibility_gate,
        )
        target = Path(args.report_json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print("reexport_cache_only: report json written")

    if rc != 0 or live != 0 or (session is not None and session.cache_misses and
                                args.on_miss == "abort"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())