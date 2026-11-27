"""Offline comparison harness for direct-first vs bfs search ordering.

This script never issues a network request in either mode:
  --mode synthetic  runs the real crawl.run_crawl twice against stubbed transport.
  --mode cache      replays against a real on-disk response cache with a
                    cache-only session; exits 2 if the search form is not cached.

The per-strategy tier numbers come from the run's own persisted metric --
``<output_dir>/<export_base_name>_tier_histogram.json``, written by
``crawl.run_crawl`` (M072/S02) from the graph's per-person tier
classification.  The script used to re-derive them by hand-parsing the
per-pop ``[depth N] Searching for <name> (tier: ...)`` log lines; it now
reads the artefact instead, so the numbers it prints are the same ones a
later operator reads off disk, not a second reading of the log stream.

Usage:
  python scripts/compare_search_order.py
  python scripts/compare_search_order.py --mode synthetic --max-requests 8
  python scripts/compare_search_order.py --mode cache --cache-dir .odessa_cache \\
      --given Karl --surname Stumpp

INV-05: all synthetic names come from SYNTHETIC_POOL in scripts/scan_personal_data.py.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import tempfile
from pathlib import Path
from typing import Any

# Ensure the worktree source is found before the editable install, which
# points to the main checkout and may be an older version.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool import crawl
from odessa_tool.cache_store import cache_key, read_entry
from odessa_tool.config import CrawlConfig, ODESSA_SEARCH_PAGE
from odessa_tool.http_client import PoliteSession, RequestBudgetExceeded, _CachedResponse
from odessa_tool.models import SearchHit

# ---------------------------------------------------------------------------
# Synthetic fixture family (all names from SYNTHETIC_POOL — INV-05)
# Root: Otto Brenner
# Ancestors depth 1: Friedrich Brenner (father), Marta Keller (mother)
# Ancestors depth 2: Wilhelm Brenner (grandfather), Martha Fischer (grandmother)
# Descendants: Karl Brenner (son), Emma Brenner (daughter)
# Collateral: August Brenner + Georg Brenner + Paul Brenner (siblings), Anna Weber (spouse)
# ---------------------------------------------------------------------------

_URL_NUCLEAR = "https://example.invalid/otto_nuclear.txt"
_URL_PARENTS = "https://example.invalid/otto_parents.txt"
_URL_GRANDPARENTS = "https://example.invalid/friedrich_grandparents.txt"

# Otto as husband; reveals spouse and children.
_TEXT_NUCLEAR = (
    "husband:   Brenner        Otto             1 Jan 1890 Arzis\n"
    "wife:      Weber          Anna             1 Jan 1892 Arzis\n"
    "children:                 Karl             1 Jan 1920 Arzis\n"
    "children:                 Emma             1 Jan 1922 Arzis\n"
)

# Otto as child of Friedrich/Marta; reveals parents and siblings (collateral).
# Three extra siblings (Georg, Paul) ensure BFS exhausts the budget on
# collateral before reaching depth-2 ancestors under a budget of 8.
_TEXT_PARENTS = (
    "husband:   Brenner        Friedrich        1 Jan 1860 Arzis\n"
    "wife:      Keller         Marta            1 Jan 1862 Arzis\n"
    "children:                 Otto             1 Jan 1890 Arzis\n"
    "children:                 August           1 Jan 1893 Arzis\n"
    "children:                 Georg            1 Jan 1895 Arzis\n"
    "children:                 Paul             1 Jan 1897 Arzis\n"
)

# Friedrich as child of Wilhelm/Martha; reveals depth-2 ancestors.
_TEXT_GRANDPARENTS = (
    "husband:   Brenner        Wilhelm          1 Jan 1835 Arzis\n"
    "wife:      Fischer        Martha           1 Jan 1837 Arzis\n"
    "children:                 Friedrich        1 Jan 1860 Arzis\n"
)

_KNOWN_ANCESTORS = frozenset({"Friedrich", "Marta", "Wilhelm", "Martha"})

# ---------------------------------------------------------------------------
# Budget-aware search stub
# ---------------------------------------------------------------------------

class _BudgetedSearchStub:
    """Wraps a fixture search function and enforces max_requests at the
    search-call level — mirroring how PoliteSession.get raises
    RequestBudgetExceeded — so the crawl's INV-04 over-budget path is
    exercised correctly with stubbed transport."""

    def __init__(self, fixture_fn: Any, config: CrawlConfig) -> None:
        self._fn = fixture_fn
        self._config = config
        self.calls = 0

    def __call__(
        self, session: PoliteSession, form_config: dict,
        given: str, surname: str, logger: logging.Logger,
        village_filter: list, max_hits: int, state: Any = None,
    ) -> list[SearchHit]:
        if self.calls >= self._config.max_requests and not session.allow_over_budget:
            raise RequestBudgetExceeded(
                f"Synthetic budget of {self._config.max_requests} exhausted"
            )
        self.calls += 1
        return self._fn(
            session, form_config, given, surname, logger, village_filter, max_hits, state
        )


# ---------------------------------------------------------------------------
# Synthetic fixture stubs
# ---------------------------------------------------------------------------

def _make_synthetic_stubs(config: CrawlConfig) -> tuple[Any, _BudgetedSearchStub, Any]:
    docs = {
        _URL_NUCLEAR: _TEXT_NUCLEAR,
        _URL_PARENTS: _TEXT_PARENTS,
        _URL_GRANDPARENTS: _TEXT_GRANDPARENTS,
    }

    def fake_discover_form(session: Any, logger: logging.Logger) -> dict:
        return {}

    def fake_search(
        session: Any, form_config: dict, given: str, surname: str,
        logger: logging.Logger, village_filter: list, max_hits: int, state: Any = None,
    ) -> list[SearchHit]:
        key = (given, surname)
        if key == ("Otto", "Brenner"):
            return [
                SearchHit(document_url=_URL_NUCLEAR, snippet=_TEXT_NUCLEAR),
                SearchHit(document_url=_URL_PARENTS, snippet=_TEXT_PARENTS),
            ]
        if key == ("Friedrich", "Brenner"):
            return [SearchHit(document_url=_URL_GRANDPARENTS, snippet=_TEXT_GRANDPARENTS)]
        return []

    def fake_fetch_document(session: Any, url: str, logger: logging.Logger) -> str:
        return docs.get(url, "")

    budgeted = _BudgetedSearchStub(fake_search, config)
    return fake_discover_form, budgeted, fake_fetch_document


# ---------------------------------------------------------------------------
# Cache-only session for --mode cache
# ---------------------------------------------------------------------------

class _CacheOnlySession(PoliteSession):
    """A PoliteSession subclass that serves only from the on-disk cache.

    On a cache miss, returns a minimal 404-like response instead of making
    a live request. Asserts that requests.Session.get/post are never called.
    """

    def __init__(self, config: CrawlConfig, logger: logging.Logger) -> None:
        super().__init__(config, logger)
        # Disable the underlying requests.Session entirely so any accidental
        # call raises AttributeError rather than silently going to the network.
        self.session = _NoNetworkSentinel()  # type: ignore[assignment]
        self.cache_hits = 0
        self.cache_misses = 0

    def _serve_from_cache(self, method: str, url: str,
                          params: dict | None, data: dict | None) -> _CachedResponse:
        key = self._cache_key(method, url, params, data)
        entry = read_entry(self.config.cache_dir, key)
        if entry is not None:
            self.cache_hit_count += 1
            self.cache_hits += 1
            return _CachedResponse(entry)
        self.cache_misses += 1
        return _CachedResponse({"status_code": 404, "url": url, "text": ""})

    def get(self, url: str, **kwargs: Any) -> _CachedResponse:  # type: ignore[override]
        params = kwargs.get("params")
        return self._serve_from_cache("GET", url, params, None)

    def post(self, url: str, **kwargs: Any) -> _CachedResponse:  # type: ignore[override]
        params = kwargs.get("params")
        data = kwargs.get("data")
        return self._serve_from_cache("POST", url, params, data)


class _NoNetworkSentinel:
    """Raises on any attribute access to catch accidental live requests."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(
            f"Cache-only mode: attempted live network call via .{name}(). "
            "No network requests are permitted in --mode cache."
        )


# ---------------------------------------------------------------------------
# Persisted tier histogram (the run's durable metric)
# ---------------------------------------------------------------------------

#: The five tier labels ``PersonGraph.lineage()`` returns, most-direct first.
#: Printed in this order so a zero tier shows up where a reader expects it.
_TIER_ORDER = ("self", "ancestor", "descendant", "collateral", "unconnected")


class _HistogramUnavailable(RuntimeError):
    """A crawl finished but its persisted tier histogram cannot be read.

    Raised instead of falling back to the log stream: the whole point of the
    artefact is that the numbers are read once, from disk, rather than
    re-derived from console text that log config can drop.
    """


def _histogram_path(config: CrawlConfig) -> Path:
    return config.output_dir / f"{config.export_base_name}{crawl.TIER_HISTOGRAM_SUFFIX}"


def _read_and_consume_histogram(config: CrawlConfig) -> dict:
    """Read (and delete) one run's persisted tier histogram.

    Consumed rather than left in place because both strategies share one
    output dir: the second run overwrites the same path, so a leftover file
    read after a failed write would silently report the previous run's
    numbers.  Deleting here means a missing file is always "this run did not
    persist one", never "a stale one survived".
    """
    path = _histogram_path(config)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise _HistogramUnavailable(
            f"no tier histogram was persisted at {path}; "
            "this run has no tier numbers to report"
        ) from exc
    except (OSError, ValueError) as exc:
        raise _HistogramUnavailable(
            f"cannot read the tier histogram at {path}: {exc}"
        ) from exc
    finally:
        path.unlink(missing_ok=True)

    # Fail closed on a malformed artefact rather than printing zeros: a
    # histogram that cannot be trusted is not a measurement of zero people.
    for key in ("search_order", "search_tiers", "graph_tiers"):
        if key not in payload:
            raise _HistogramUnavailable(
                f"tier histogram at {path} is missing the {key!r} block"
            )
    if not isinstance(payload["search_order"], list):
        raise _HistogramUnavailable(
            f"tier histogram at {path} has a non-list search_order"
        )
    for key in ("search_tiers", "graph_tiers"):
        if not isinstance(payload[key], dict):
            raise _HistogramUnavailable(
                f"tier histogram at {path} has a non-object {key!r}"
            )
    return payload


def _search_order_from(payload: dict) -> list[tuple[str, str]]:
    """The persisted (display name, tier) pairs, in the order they were served.

    This is the same sequence the per-pop ``Searching for ... (tier: ...)``
    log lines carried; the difference is that it is read from the run's own
    artefact instead of re-parsed out of console text.
    """
    order: list[tuple[str, str]] = []
    for entry in payload["search_order"]:
        if not isinstance(entry, dict) or "name" not in entry or "tier" not in entry:
            raise _HistogramUnavailable(
                "tier histogram has a search_order entry without name/tier"
            )
        order.append((str(entry["name"]), str(entry["tier"])))
    return order


# ---------------------------------------------------------------------------
# Run one strategy
# ---------------------------------------------------------------------------

def _run_strategy(
    strategy: str,
    config_kwargs: dict,
    *,
    mode: str,
    cache_dir: Path | None = None,
) -> tuple[dict, int]:
    """Run crawl.run_crawl with the given strategy and read its tier histogram.

    Returns (search_order, requests_used) where search_order is the
    (display name, tier) sequence read from the artefact
    ``crawl.write_tier_histogram`` persisted for this run -- the same pairs
    the log lines carried, minus the log parsing.  A run that persisted
    nothing (or persisted an unreadable artefact) raises
    ``_HistogramUnavailable``; the numbers are never re-derived from the log
    stream and never silently defaulted to zeros.
    """
    config = CrawlConfig(
        search_strategy=strategy,
        request_delay_seconds=0.0,
        use_cache=(mode == "cache"),
        cache_dir=cache_dir,
        fetch_full_documents=True,
        **config_kwargs,
    )

    logger = logging.getLogger(f"compare_search_order.{strategy}")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if mode == "synthetic":
        disc, search_stub, fetch_stub = _make_synthetic_stubs(config)
        saved_discover = crawl.discover_form
        saved_search = crawl.search_all_categories
        saved_fetch = crawl.fetch_document
        try:
            crawl.discover_form = disc
            crawl.search_all_categories = search_stub
            crawl.fetch_document = fetch_stub
            crawl.run_crawl(config, logger)
        finally:
            crawl.discover_form = saved_discover
            crawl.search_all_categories = saved_search
            crawl.fetch_document = saved_fetch
        requests_used = search_stub.calls

    else:  # cache
        saved_session_cls = crawl.PoliteSession
        session_holder: list[_CacheOnlySession] = []

        class _CapturingCacheSession(_CacheOnlySession):
            def __init__(self, cfg: CrawlConfig, lgr: logging.Logger) -> None:
                super().__init__(cfg, lgr)
                session_holder.append(self)

        try:
            crawl.PoliteSession = _CapturingCacheSession  # type: ignore[attr-defined]
            crawl.run_crawl(config, logger)
        finally:
            crawl.PoliteSession = saved_session_cls  # type: ignore[attr-defined]

        requests_used = session_holder[0].cache_hits if session_holder else 0

    payload = _read_and_consume_histogram(config)
    return _search_order_from(payload), requests_used


# ---------------------------------------------------------------------------
# Reporting helpers
# ---------------------------------------------------------------------------

def _tier_counts(search_order: list[tuple[str, str]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for _, tier in search_order:
        counts[tier] = counts.get(tier, 0) + 1
    return counts


def _ancestors_reached(search_order: list[tuple[str, str]]) -> set[str]:
    return {name for name, tier in search_order if tier == "ancestor"}


def _print_strategy_report(strategy: str, order: list[tuple[str, str]], requests: int) -> None:
    print(f"\n{'─' * 60}")
    print(f"Strategy: {strategy}   (requests used: {requests})")
    print(f"{'─' * 60}")
    print(f"  {'#':<4} {'Name':<30} Tier")
    print(f"  {'─'*4} {'─'*30} {'─'*12}")
    for i, (name, tier) in enumerate(order, 1):
        print(f"  {i:<4} {name:<30} {tier}")
    counts = _tier_counts(order)
    print()
    print("  Tier counts:")
    for tier in _TIER_ORDER:
        if tier in counts:
            print(f"    {tier:<14}: {counts[tier]}")
    print(f"  Ancestors reached: {sorted(_ancestors_reached(order))}")


# ---------------------------------------------------------------------------
# Synthetic mode: verify form-cache entry before entering cache mode
# ---------------------------------------------------------------------------

def _check_form_in_cache(cache_dir: Path) -> bool:
    form_key = cache_key("GET", ODESSA_SEARCH_PAGE, None, None)
    entry = read_entry(cache_dir, form_key)
    return entry is not None


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Compare direct-first vs bfs search ordering. "
            "This script never issues a network request in either mode."
        ),
    )
    parser.add_argument(
        "--mode", choices=["synthetic", "cache"], default="synthetic",
        help="synthetic: stubbed offline fixture; cache: replay from --cache-dir (no network).",
    )
    parser.add_argument(
        "--cache-dir", type=Path, default=None,
        help="On-disk response cache directory (required for --mode cache).",
    )
    parser.add_argument("--given", default="Otto", help="Root person given name.")
    parser.add_argument("--surname", default="Brenner", help="Root person surname.")
    parser.add_argument(
        "--max-requests", type=int, default=8,
        help=(
            "Request budget. In synthetic mode, 8 lets direct-first reach depth-2 ancestors "
            "while BFS exhausts the budget on collateral before reaching them."
        ),
    )
    parser.add_argument("--max-tree-search-depth", type=int, default=2)
    parser.add_argument("--max-generations", type=int, default=5)
    parser.add_argument(
        "--categories", nargs="*", default=[],
        help="Limit search to these categories (empty = all).",
    )
    args = parser.parse_args(argv)

    if args.mode == "cache":
        if args.cache_dir is None:
            print("ERROR: --cache-dir is required for --mode cache.", file=sys.stderr)
            return 2
        cache_dir = args.cache_dir.expanduser().resolve()
        if not cache_dir.is_dir():
            print(f"ERROR: cache directory not found: {cache_dir}", file=sys.stderr)
            return 2
        if not _check_form_in_cache(cache_dir):
            print(
                f"ERROR: The ODESSA search form page is not in the cache at {cache_dir}.\n"
                "Run a live crawl first to populate the cache, then re-run with --mode cache.\n"
                "This script cannot fall back to the network — it always exits 2 on a cache miss\n"
                "for the search form.",
                file=sys.stderr,
            )
            return 2
    else:
        cache_dir = None

    config_kwargs: dict = dict(
        given_name=args.given,
        surname=args.surname,
        max_requests=args.max_requests,
        max_tree_search_depth=args.max_tree_search_depth,
        max_generations=args.max_generations,
        categories=args.categories,
        contact="compare-script@example.invalid",
    )

    print(f"compare_search_order.py — mode={args.mode}, budget={args.max_requests}")
    if args.mode == "cache":
        print(f"  cache-dir: {cache_dir}")
        print(f"  subject: {args.given} {args.surname}")

    # Both strategies must run under one identical config (the comparison is
    # order-only); a scratch output dir lives in config_kwargs so it is shared
    # by both runs and never litters the operator's odessa_results/.  The
    # per-run tier histogram is written there and consumed after each run.
    results: dict[str, tuple[list[tuple[str, str]], int]] = {}
    with tempfile.TemporaryDirectory(prefix="compare-search-order-") as scratch:
        config_kwargs["output_dir"] = Path(scratch)
        for strategy in ("direct-first", "bfs"):
            try:
                order, requests = _run_strategy(
                    strategy, config_kwargs, mode=args.mode, cache_dir=cache_dir,
                )
            except _HistogramUnavailable as exc:
                print(f"ERROR: {strategy}: {exc}", file=sys.stderr)
                return 1
            results[strategy] = (order, requests)
            _print_strategy_report(strategy, order, requests)

    df_order, _df_req = results["direct-first"]
    bfs_order, _bfs_req = results["bfs"]

    df_ancestors = _ancestors_reached(df_order)
    bfs_ancestors = _ancestors_reached(bfs_order)
    df_only = df_ancestors - bfs_ancestors
    bfs_only = bfs_ancestors - df_ancestors
    shared = df_ancestors & bfs_ancestors

    print(f"\n{'═' * 60}")
    print("VERDICT")
    print(f"{'═' * 60}")
    print(f"  Budget:                  {args.max_requests} requests per strategy")
    print(f"  direct-first ancestors:  {sorted(df_ancestors)} ({len(df_ancestors)})")
    print(f"  bfs ancestors:           {sorted(bfs_ancestors)} ({len(bfs_ancestors)})")
    print(f"  shared:                  {sorted(shared)}")
    print(f"  direct-first only:       {sorted(df_only)}")
    print(f"  bfs only:                {sorted(bfs_only)}")
    print(
        "  metric:                  read from the per-run tier histogram "
        f"(*{crawl.TIER_HISTOGRAM_SUFFIX})"
    )

    if args.mode == "synthetic":
        if len(df_ancestors) > len(bfs_ancestors):
            print(
                f"\n  PASS: direct-first reached {len(df_ancestors)} ancestors vs "
                f"bfs {len(bfs_ancestors)} — direct-first wins under this budget."
            )
            return 0
        else:
            print(
                f"\n  FAIL: direct-first did not reach strictly more ancestors than bfs "
                f"({len(df_ancestors)} vs {len(bfs_ancestors)}). "
                "Check fixture or budget setting.",
                file=sys.stderr,
            )
            return 1
    else:
        # Cache mode: report only, never assert (real cache shape not controllable)
        print(
            f"\n  INFO: cache-mode comparison printed above. "
            "No assertion is made (real cache shape is not controllable)."
        )
        return 0


if __name__ == "__main__":
    sys.exit(main())
