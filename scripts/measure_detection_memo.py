"""Measure the format-detection memo collapse over the warm response cache.

Runs a bounded crawl in-process with the cache-only replay session from
``scripts/reexport_cache_only.py`` (a raising ``_NoNetworkSentinel``
underlying ``requests.Session``, so a live request is structurally
impossible), then reads the two M090 detection memos' ``cache_info()``
*before* the process exits.  ``functools.lru_cache`` is per-process, so the
counters must be read here; a separate CLI invocation would always read
zero.

Two independent memoized call paths reach document-format detection:
``non_bessarabian.parse_document_cached`` -> ``parse_document`` ->
``detect_document_format_details`` (the non-Bessarabian seam) and
``extraction._is_psl_prose_layout`` -> ``detect_psl_layout`` ->
``detect_document_format_details`` (the PROSE gate).  A cache miss on
``_detect_with_satellite_parsers`` is therefore one distinct document
detected; a hit is one redundant subject-document detection collapsed.
The printed collapse factor is ``(hits + misses) / misses``.

Warm-cache shape accommodation (documented deviation): the on-disk cache
was warmed by an engine vintage that issued one query form per
(name, category) -- e.g. given-first *or* surname-first, never both plus
the proximity form.  A current-engine replay would therefore miss on the
uncached second/third form even though every cached search hit is present.
This runner installs a ``site.run_search`` gate that skips an uncached
query form instead of issuing it (the cache-only session would abort), and
counts the skips.  The gate never reads or writes the network; every
issued search and every fetched document is a warm cache hit.

INV-05: this script is name-free.  The subject arrives only as runtime
arguments; nothing real is embedded or printed -- the output is integer
counts and a derived factor.

Usage:
  python scripts/measure_detection_memo.py \
      --given <given> --surname <surname> \
      --max-tree-search-depth 1 --max-generations 1 --max-docs-per-person 10 \
      --cache-dir .odessa_cache --output-dir odessa_results/measure_detection_memo

The output directory must be a gitignored location (both defaults are).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any, Callable

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool import cli, crawl, non_bessarabian
from odessa_tool import site as site_module
from odessa_tool.cache_store import cache_key, read_entry
from odessa_tool.http_client import CacheMissError

try:  # `python scripts/measure_detection_memo.py`
    from reexport_cache_only import _CacheOnlyReplaySession
except ImportError:  # `python -m scripts.measure_detection_memo`
    from scripts.reexport_cache_only import _CacheOnlyReplaySession

#: Name-free output contract: only the label, integer counts, the cache
#: bounds and the derived factor may appear on a measurement line.
_MEASUREMENT_LINE_RE = re.compile(
    r"^[a-z][a-z-]*: misses=\d+ hits=\d+ currsize=\d+ maxsize=\d+ "
    r"collapse=\d+\.\d{2}x$"
)


def collapse_factor(hits: int, misses: int) -> float:
    """``(hits + misses) / misses``; 1.0 when nothing was detected.

    ``misses == 0`` is the degenerate empty-corpus case: no detection ran,
    so there is nothing to collapse and the honest factor is 1.0 rather
    than a division-by-zero or an infinite factor.
    """
    if misses <= 0:
        return 1.0
    return (hits + misses) / misses


def format_memo_line(label: str, info: Any) -> str:
    """One name-free line for an ``lru_cache.cache_info()`` snapshot."""
    factor = collapse_factor(info.hits, info.misses)
    return (
        f"{label}: misses={info.misses} hits={info.hits} "
        f"currsize={info.currsize} maxsize={info.maxsize} "
        f"collapse={factor:.2f}x"
    )


def _query_is_cached(
    form_config: dict, query: str, category_value: str,
    reader: Callable[[str], Any],
) -> bool:
    """Is this exact (name order, category) search request on disk?

    ``reader`` is ``cache_store.read_entry``-shaped and returns ``None`` on
    a miss; it is a parameter so the cache-shape gate is testable without a
    real cache directory.
    """
    params = {
        form_config["query_field_name"]: query,
        form_config["category_field_name"]: category_value,
    }
    if form_config["method"].lower() == "post":
        key = cache_key("POST", form_config["action_url"], None, params)
    else:
        key = cache_key("GET", form_config["action_url"], params, None)
    return reader(key) is not None


def _install_cached_query_gate(
    reader: Callable[[str], Any], skipped: list[int],
) -> Callable[..., Any]:
    """Skip uncached query forms instead of letting the replay abort.

    Returns the original ``site.run_search`` so the caller can restore it.
    A skipped query returns ``[]`` exactly as a query with no hits would;
    the caller reports the skip count so a degraded search shape is never
    mistaken for a genuinely empty one.
    """
    original = site_module.run_search

    def run_search(session, form_config, query, category_display,
                   category_value, logger):
        if not _query_is_cached(form_config, query, category_value, reader):
            skipped[0] += 1
            return []
        return original(
            session, form_config, query, category_display, category_value, logger)

    site_module.run_search = run_search  # type: ignore[assignment]
    return original


def _build_cli_argv(args: argparse.Namespace) -> list[str]:
    """The bounded cache-replay argv, kept as a function so it is testable."""
    return [
        "--given", args.given,
        "--surname", args.surname,
        "--contact", args.contact,
        "--max-tree-search-depth", str(args.max_tree_search_depth),
        "--max-generations", str(args.max_generations),
        "--max-requests", str(args.max_requests),
        "--max-docs-per-person", str(args.max_docs_per_person),
        "--delay", "0",  # cache reads only; pacing would measure nothing
        "--output-dir", args.output_dir,
        "--cache-dir", args.cache_dir,
        # A bounded replay keeps the subject set the root search produced:
        # derived/alternate subjects add query forms the older warm cache
        # never held, and the gate would skip them anyway.
        "--no-alternate-surname-search",
        "--no-derive-child-search-subjects",
        "--yes",
    ]


def run_measurement(args: argparse.Namespace) -> dict[str, Any]:
    """Run the bounded cache-only crawl and read the memos in-process."""
    non_bessarabian._detect_registry_core_details.cache_clear()
    non_bessarabian._detect_with_satellite_parsers.cache_clear()

    cache_dir = Path(args.cache_dir)
    reader = lambda key: read_entry(cache_dir, key)  # noqa: E731
    skipped = [0]
    original_run_search = _install_cached_query_gate(reader, skipped)
    original_session = crawl.PoliteSession
    _CacheOnlyReplaySession._on_miss = "abort"
    crawl.PoliteSession = _CacheOnlyReplaySession  # type: ignore[assignment]

    rc = 0
    aborted = False
    try:
        rc = cli.main(_build_cli_argv(args))
    except CacheMissError:
        rc = 1
        aborted = True
    finally:
        crawl.PoliteSession = original_session  # type: ignore[assignment]
        site_module.run_search = original_run_search  # type: ignore[assignment]

    chain = non_bessarabian._detect_with_satellite_parsers.cache_info()
    core = non_bessarabian._detect_registry_core_details.cache_info()
    return {
        "rc": rc,
        "aborted": aborted,
        "skipped_uncached_queries": skipped[0],
        "chain": chain,
        "core": core,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="In-process detection-memo collapse over the warm cache.")
    parser.add_argument("--given", required=True,
                        help="subject given name(s); never printed (INV-05)")
    parser.add_argument("--surname", required=True,
                        help="subject surname; never printed (INV-05)")
    parser.add_argument("--contact", default="measure-detection-memo@example.invalid",
                        help="User-Agent contact string (no live request is issued)")
    parser.add_argument("--cache-dir", default=".odessa_cache")
    parser.add_argument("--output-dir", default="odessa_results/measure_detection_memo")
    parser.add_argument("--max-tree-search-depth", type=int, default=1)
    parser.add_argument("--max-generations", type=int, default=1)
    parser.add_argument("--max-requests", type=int, default=5,
                        help="budget the live run this cache warmed ran under; cache "
                             "hits are free, so this only mirrors its stopping point")
    parser.add_argument("--max-docs-per-person", type=int, default=10)
    args = parser.parse_args(argv)

    result = run_measurement(args)
    print(
        "measure_detection_memo: cache-only replay "
        f"rc={result['rc']} aborted={result['aborted']} "
        f"skipped_uncached_queries={result['skipped_uncached_queries']}"
    )
    chain_line = format_memo_line("chain", result["chain"])
    core_line = format_memo_line("core", result["core"])
    print(f"measure_detection_memo: {chain_line}")
    print(f"measure_detection_memo: {core_line}")

    # Done-when: a real collapse on the warm corpus -- at least one distinct
    # document detected and at least one redundant detection collapsed --
    # and no abort.  A run that only proves the memos exist is not a
    # measurement, so it exits nonzero.
    if result["rc"] != 0 or result["aborted"]:
        return 1
    if result["chain"].misses < 1 or result["chain"].hits < 1:
        print("measure_detection_memo: no chain collapse measured", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
