"""Smoke tests for scripts/compare_search_order.py (M005 S03 T04).

The acceptance harness is only a proof if CI runs it: these tests execute
its synthetic mode in-process, pin the order-only comparison (same config,
same budget, only the strategy differs), prove the harness restores every
engine seam it stubs, and prove cache mode issues no network request.

Uses the importlib.util pattern from tests/test_measure_evidence_cost.py
to load the script without adding scripts/ to sys.path permanently.
Offline only (INV-05: synthetic fixture names); cache-mode tests use a
tmp_path cache dir, never a real cache.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import re
from pathlib import Path

import pytest

from odessa_tool import crawl

_SCRIPT_PATH = Path(__file__).parent.parent / "scripts" / "compare_search_order.py"

# The documented budget where the harness's fixture separates the
# strategies: direct-first reaches the depth-2 ancestors, bfs exhausts
# the budget on collateral first (see scripts/compare_search_order.py).
_BUDGET_ARGS = ["--mode", "synthetic", "--max-requests", "8"]


def _load_script():
    spec = importlib.util.spec_from_file_location("compare_search_order", _SCRIPT_PATH)
    assert spec is not None, (
        "compare_search_order.py must stay importable from scripts/ "
        "-- the sync with tests/test_compare_search_order.py broke"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ancestor_count(out: str, strategy: str) -> int:
    """Parse 'N ancestors:  [...] (M)' from the script's verdict block."""
    match = re.search(rf"{re.escape(strategy)} ancestors:.*\((\d+)\)", out)
    assert match is not None, (
        f"verdict block does not report an ancestor count for {strategy!r}; "
        f"output was:\n{out[-2000:]}"
    )
    return int(match.group(1))


# ---------------------------------------------------------------------------
# Importability
# ---------------------------------------------------------------------------


def test_script_is_importable():
    mod = _load_script()
    assert hasattr(mod, "main"), "compare_search_order.py must expose a main() function"


# ---------------------------------------------------------------------------
# Synthetic mode: exit 0, direct-first reaches strictly more ancestors
# ---------------------------------------------------------------------------


def test_synthetic_mode_exits_0_and_direct_first_reaches_more_ancestors(capsys):
    mod = _load_script()

    rc = mod.main(_BUDGET_ARGS)
    out = capsys.readouterr().out

    assert rc == 0, "the synthetic comparison failed on the current engine"
    # Both per-strategy reports printed.
    assert "Strategy: direct-first" in out
    assert "Strategy: bfs" in out

    df_ancestors = _ancestor_count(out, "direct-first")
    bfs_ancestors = _ancestor_count(out, "bfs")
    assert df_ancestors > bfs_ancestors, (
        f"direct-first must reach strictly more ancestors than bfs under the "
        f"same budget (got direct-first {df_ancestors} vs bfs {bfs_ancestors})"
    )
    assert "PASS" in out, "the verdict block must declare the comparison a PASS"


# ---------------------------------------------------------------------------
# The comparison is order-only: same config, same budget, same engine path
# ---------------------------------------------------------------------------


def test_both_strategies_run_under_one_identical_config(monkeypatch):
    mod = _load_script()

    built: list = []
    original_config_cls = mod.CrawlConfig

    def _recording_config_cls(*args, **kwargs):
        cfg = original_config_cls(*args, **kwargs)
        built.append(cfg)
        return cfg

    monkeypatch.setattr(mod, "CrawlConfig", _recording_config_cls)

    engine_calls: list = []
    original_run_crawl = crawl.run_crawl

    def _recording_run_crawl(config, logger, **kwargs):
        engine_calls.append(config)
        return original_run_crawl(config, logger, **kwargs)

    monkeypatch.setattr(crawl, "run_crawl", _recording_run_crawl)

    rc = mod.main(_BUDGET_ARGS)
    assert rc == 0

    assert len(built) == 2, "expected exactly one CrawlConfig per strategy"
    df_cfg, bfs_cfg = built
    assert df_cfg.search_strategy == "direct-first"
    assert bfs_cfg.search_strategy == "bfs"

    # Identical apart from search_strategy -- notably the same budget.
    def _without_strategy(cfg):
        return {
            f.name: getattr(cfg, f.name)
            for f in dataclasses.fields(cfg)
            if f.name != "search_strategy"
        }

    assert _without_strategy(df_cfg) == _without_strategy(bfs_cfg), (
        "eligibility is not what changed: the two runs must share one config "
        "and one budget, differing only in search_strategy"
    )
    assert df_cfg.max_requests == bfs_cfg.max_requests == 8

    # Both strategies went through the same engine entry point -- the
    # enqueue gates (eligibility) live inside run_crawl and are shared.
    assert engine_calls == [df_cfg, bfs_cfg]


# ---------------------------------------------------------------------------
# The script must not leave the engine stubbed for the rest of the suite
# ---------------------------------------------------------------------------


def test_synthetic_run_restores_every_engine_seam():
    mod = _load_script()
    before = (
        crawl.discover_form,
        crawl.search_all_categories,
        crawl.fetch_document,
        crawl.PoliteSession,
    )

    rc = mod.main(_BUDGET_ARGS)

    assert rc == 0
    after = (
        crawl.discover_form,
        crawl.search_all_categories,
        crawl.fetch_document,
        crawl.PoliteSession,
    )
    assert after == before, (
        "compare_search_order left crawl's transport seams stubbed -- a test "
        "importing it would corrupt the rest of the suite"
    )


def test_cache_run_restores_PoliteSession_even_when_the_cache_cannot_serve(tmp_path):
    """The cache branch swaps crawl.PoliteSession; the finally must restore
    it even when the run aborts (empty cache -> 404-like form response ->
    the crawl fails before searching anyone)."""
    mod = _load_script()
    original = crawl.PoliteSession

    empty_cache = tmp_path / "cache"
    empty_cache.mkdir()
    config_kwargs = dict(
        given_name="Otto", surname="Brenner", max_requests=8,
        max_tree_search_depth=2, max_generations=5, categories=[],
        contact="compare-script@example.invalid",
    )

    # main() exits 2 before reaching this branch (form-not-cached check),
    # so the cache-mode leg is driven directly through _run_strategy.  The
    # raised exception's shape is the engine's failure mode, not the point
    # here -- the point is that PoliteSession is restored even on that path.
    with pytest.raises(Exception):  # noqa: B017
        mod._run_strategy(
            "direct-first", config_kwargs, mode="cache", cache_dir=empty_cache,
        )

    assert crawl.PoliteSession is original, (
        "compare_search_order left crawl.PoliteSession substituted after a "
        "cache-mode run"
    )


# ---------------------------------------------------------------------------
# Cache mode issues no network request: empty cache dir -> exit 2
# ---------------------------------------------------------------------------


def test_cache_mode_with_empty_cache_dir_exits_2_without_attempting_a_fetch(
    tmp_path, monkeypatch, capsys,
):
    mod = _load_script()
    empty_cache = tmp_path / "cache"
    empty_cache.mkdir()

    # Guard: nothing on this path may build a session, let alone fetch.
    def _must_not_construct(config, logger):
        raise AssertionError(
            "cache mode must reject an unservable cache on disk alone -- "
            "no session may be constructed, no fetch attempted"
        )

    monkeypatch.setattr(crawl, "PoliteSession", _must_not_construct)

    rc = mod.main(["--mode", "cache", "--cache-dir", str(empty_cache)])

    assert rc == 2, "an empty cache dir must exit 2, not fall back to the network"
    err = capsys.readouterr().err
    assert "search form" in err, "the exit-2 message must name the missing search form"
    assert "cannot fall back to the network" in err, (
        "the exit-2 message must state that the script never falls back to the network"
    )