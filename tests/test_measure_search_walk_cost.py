"""Tests for scripts/measure_search_walk_cost.py (M011/S04 T03: the D085
search-walk measurement record -- the measured post-S04 walk wall beside
the inline old-formula pre-S04 baseline unit, the rebuild share, and the
exact per-version contract counts the walk's schedule derives for itself).

Uses the importlib.util pattern from tests/test_measure_cache_read_cost.py
(which follows tests/test_measure_evidence_cost.py) to load the script
without adding scripts/ to sys.path permanently.

The script is OFFLINE and TRANSPORT-FREE by construction: it builds a
synthetic PersonGraph + SearchQueue over numbered tokens, never touches
.odessa_cache, constructs no PoliteSession, and never opens a socket
(pins below). It writes nothing anywhere (the chdir-empty pin).

INV-05: the script's synthetic pool uses numbered Given#####/Surname#####
tokens only; this battery itself carries no other name material, so the
fixture-shape audit's surface stays clean.
"""

from __future__ import annotations

import importlib.util
import re
import socket
from pathlib import Path

_SCRIPT_PATH = Path(__file__).parent.parent / "scripts" / "measure_search_walk_cost.py"

# Timing-only keys of the record dict: values that legitimately vary between
# two runs on the same machine (walls, wall-derived ratios, and the old-unit
# mean the pre-S04 equivalent inherits). Every other key (counts, schedule
# bookkeeping, derived arithmetic of deterministic counts) must be identical
# across runs.
_TIMING_ONLY_KEYS = frozenset(
    {
        "walk_wall_ms",
        "rebuild_wall_ms",
        "rebuild_share",
        "old_unit_ms_mean",
        "old_unit_ms_min",
        "old_unit_ms_max",
        "pre_s04_equivalent_ms",
        "walk_speedup_vs_pre_s04",
    }
)


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "measure_search_walk_cost", _SCRIPT_PATH
    )
    assert spec is not None, (
        "measure_search_walk_cost.py must stay importable from scripts/ "
        "-- the sync with tests/test_measure_search_walk_cost.py broke"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_script_is_importable_and_main_returns_the_record():
    mod = _load_script()
    record = mod.main(["--people", "60", "--queue", "40"])
    assert isinstance(record, dict), (
        "main() must return the record dict (the battery's determinism and "
        "count pins are record-based)"
    )
    for key in (
        "people_pool", "queue_ceiling", "created_people", "pops", "appends",
        "relations_added", "identity_bumps_in_walk", "pending_peak",
        "pending_mean_over_pops", "classify_calls", "walk_wall_ms",
        "rebuilds", "rebuild_wall_ms", "rebuild_share", "resolve_calls",
        "resolve_expected", "to_undirected_nonview_calls_in_walk",
        "lineage_set_entries_final", "unit_samples", "old_unit_ms_mean",
        "pre_s04_equivalent_ms", "walk_speedup_vs_pre_s04",
        "ceiling_dropped_appends", "rebuild_absorbed",
    ):
        assert key in record, f"record is missing the {key!r} field"


def test_smoke_run_prints_record_fields(capsys):
    """A small --people/--queue run is fast and prints every record field's
    section line."""
    mod = _load_script()
    record = mod.main(["--people", "60", "--queue", "40"])
    out = capsys.readouterr().out

    assert "D085" in out and "SearchQueue" in out and "direct-first" in out, (
        f"header not found:\n{out}"
    )
    for marker in (
        "workload: pool 60 tokens",
        "created 60 persons",
        "relationship edges added during the",
        "the walk:",
        "classify events",
        "D085 post-S04 walk wall:",
        "lineage-set rebuilds",
        "resolve calls:",
        "non-view to_undirected calls during the walk: 0",
        "inline old-formula classify unit on the final graph",
        "arithmetic pre-S04 equivalent:",
        "honest remaining cost:",
        "mutation-bump contract for future code:",
        "owed operator step (MEM079):",
        "reexport_cache_only.py",
        "never as a substitute for it",
    ):
        assert marker in out, f"{marker!r} not printed:\n{out}"
    assert f"{record['classify_calls']:,} classify events" in out, out
    assert re.search(r"walk wall: \d+\.\d+ ms", out), (
        f"no numeric walk wall found in output:\n{out}"
    )


def test_record_counts_match_the_d085_contract():
    """The record's counts pin the D085 contract at the measurement surface:
    zero non-view to_undirected calls in the walk, rebuilds == the interlock
    expectation, resolves == the per-distinct-name-per-identity-version
    expectation, and the memos' bounded footprint."""
    mod = _load_script()
    record = mod.main(["--people", "60", "--queue", "40"])
    assert record["to_undirected_nonview_calls_in_walk"] == 0, (
        "the walk must make ZERO non-view to_undirected calls (the deepcopy "
        "storm the precompute kills); a non-zero count would reproduce the "
        "per-classify networkx copy path"
    )
    assert record["resolve_calls"] == record["resolve_expected"], (
        "every resolve call must be a per-distinct-name-per-identity-version "
        "miss (the memo absorbing the storm)"
    )
    assert record["unit_samples"] == 8, "the old-formula unit's sample plan"
    assert record["rebuilds"] >= 1, "the first lineage-set build is a rebuild"
    assert record["rebuilds"] <= record["relations_added"] + 1, (
        "rebuilds cannot exceed one per topology bump plus the anchor's "
        "first build"
    )
    assert record["rebuilds"] == (
        record["relations_added"] + 1 - record["rebuild_absorbed"]
    ), "rebuilds == bumps + first build, minus bumps absorbed by neighbors"
    assert record["pending_peak"] <= record["queue_ceiling"], (
        "the workload's queue never exceeds the --queue ceiling"
    )
    assert record["created_people"] >= record["pops"] >= 1, (
        "every popped name was a created person (discovery creates)"
    )
    assert record["identity_bumps_in_walk"] >= 1 and record["relations_added"] >= 1, (
        "the walk must churn BOTH version axes (identity and topology)"
    )
    assert record["lineage_set_entries_final"] > 0, (
        "the per-version reachability sets must be built and held at walk end"
    )


def test_no_ceiling_drops_regime_has_no_limbo_and_full_drain():
    """With a ceiling high enough that no append is dropped, the walk runs
    to a full drain of the whole pool: pops == created == pool tokens, and
    zero ceiling drops."""
    mod = _load_script()
    record = mod.main(["--people", "48", "--queue", "100000"])
    assert record["created_people"] == record["people_pool"], (
        f"the pool must be fully discovered at a generous ceiling: "
        f"{record['created_people']} of {record['people_pool']}"
    )
    assert record["pops"] == record["created_people"], (
        "no ceiling drops means every created person was searched: "
        f"pops {record['pops']} vs created {record['created_people']}"
    )
    assert record["ceiling_dropped_appends"] == 0
    assert record["to_undirected_nonview_calls_in_walk"] == 0


def test_low_ceiling_regime_drops_some_appends():
    """The ceiling's honest effect: with a tight ceiling, fresh relatives'
    appends get dropped and stay created-never-searched (the real enqueue
    gates' elision shape); the walk still drains, still chews both version
    axes, and still satisfies every contract count."""
    mod = _load_script()
    record = mod.main(["--people", "60", "--queue", "4"])
    assert record["ceiling_dropped_appends"] > 0, (
        "a tight ceiling must actually drop appends in this schedule"
    )
    assert record["created_people"] - record["pops"] > 0, (
        f"created {record['created_people']} but popped only "
        f"{record['pops']}: the dropped relatives were never searched"
    )
    assert record["pending_peak"] <= record["queue_ceiling"]
    assert record["to_undirected_nonview_calls_in_walk"] == 0
    assert record["resolve_calls"] == record["resolve_expected"]
    assert record["rebuilds"] == (
        record["relations_added"] + 1 - record["rebuild_absorbed"]
    )


def test_two_runs_are_identical_counts_and_bookkeeping():
    """Determinism: two runs produce identical counts and bookkeeping (no
    RNG, no dates, no environment reads beyond argv, direct-first pop order
    fully determined); only the wall columns may vary."""
    mod = _load_script()
    argv = ["--people", "90", "--queue", "30"]
    record1 = mod.main(argv)
    record2 = mod.main(argv)
    for key, value1 in record1.items():
        if key in _TIMING_ONLY_KEYS:
            continue
        assert record2[key] == value1, (
            f"record key {key!r} is not deterministic across two runs: "
            f"{value1!r} vs {record2[key]!r}"
        )


def test_two_runs_print_deterministic_output(capsys):
    """Determinism at the printed-output level: with floats (timings,
    means, ratios) stripped and whitespace collapsed, two runs' outputs
    are identical -- the printed record shape is a stable artifact."""
    mod = _load_script()

    def _strip(timings: str) -> str:
        text = re.sub(r"\d+\.\d+", "X.X", timings)
        return re.sub(r"[ \t]+", " ", text)

    argv = ["--people", "90", "--queue", "30"]
    mod.main(argv)
    out1 = _strip(capsys.readouterr().out)
    mod.main(argv)
    out2 = _strip(capsys.readouterr().out)
    assert out1 == out2, "the printed record shape is not deterministic"


def test_docstring_states_offline_and_transport_free():
    """The script's own contract: offline, transport-free, no socket, no
    real cache."""
    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert ".odessa_cache" in source, "docstring must state the real-cache-free contract"
    docstring = _load_script().__doc__ or ""
    lowered = docstring.lower()
    assert "offline" in lowered, "docstring must state the offline contract"
    assert "socket" in lowered, "docstring must state the no-socket contract"
    assert "politesession" in lowered, (
        "docstring must state the no-PoliteSession (transport-free) contract"
    )
    assert "persongraph" in lowered and "searchqueue" in lowered, (
        "docstring must state the synthetic graph+queue construction"
    )


def test_script_never_opens_a_socket_or_writes_anything(monkeypatch, capsys, tmp_path):
    """Behavioural pins: with every socket constructor poisoned, main still
    runs to completion; run from an empty cwd, no file materializes at all
    (so .odessa_cache is never created), and the returned record never
    carries a filesystem path."""
    def _poison(*_args, **_kwargs):
        raise AssertionError("measure_search_walk_cost must never open a socket")

    monkeypatch.setattr(socket, "socket", _poison)
    monkeypatch.setattr(socket, "create_connection", _poison)
    monkeypatch.chdir(tmp_path)

    mod = _load_script()
    record = mod.main(["--people", "60", "--queue", "40"])
    capsys.readouterr()

    assert list(tmp_path.iterdir()) == [], (
        f"the script wrote outside memory: {[p.name for p in tmp_path.iterdir()]}"
    )
    corpus = repr(record)
    assert ".odessa_cache" not in corpus, (
        f"the record must never name the real cache dir: {corpus}"
    )


def test_source_imports_no_transport_stack_and_is_deterministic():
    """The script's source imports no live-site modules or transport stack
    (search_order.py's own no-crawl-import rule, mirrored here) and none of
    the nondeterminism sources."""
    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    for banned in ("socket", "urllib", "requests", "site", "crawl", "cli",
                   "random", "datetime", "os", "lru_cache", "tracemalloc"):
        pattern = re.compile(
            rf"^[ \t]*(?:import|from)\s+(?:[a-z_]+\.)?{banned}\b", re.MULTILINE
        )
        assert not pattern.search(source), (
            f"measure_search_walk_cost must not import {banned!r} (banned: "
            f"the transport stack, live-site modules, and nondeterminism "
            f"sources)"
        )
    assert "ODESSA_" not in source, (
        "the script must not reference the live-site constants (ODESSA_BASE_URL, "
        "ODESSA_SEARCH_PAGE, ...)"
    )
    assert "os.environ" not in source and "getenv" not in source, (
        "the script must read no environment state beyond argv"
    )


def test_walk_wall_is_far_below_the_arithmetic_pre_s04_equivalent():
    """The measured relation the slice demo claims, at the plan's default
    scale: the measured post-S04 walk wall is far below the arithmetic
    pre-S04 equivalent (pops x mean pending x the old-formula unit). The
    margin stays loose (5x-class) -- the counts, not the walls, are the
    loud regression signal; the recorded numbers live in the script
    docstring and docs/open_tasks.md section 29, not here."""
    mod = _load_script()
    record = mod.main([])  # the default scale: --people 200 --queue 100
    assert record["walk_wall_ms"] > 0.0, "the walk must take measurable wall"
    assert record["old_unit_ms_mean"] > 0.0, "the old unit must take measurable wall"
    assert record["walk_wall_ms"] * 5.0 < record["pre_s04_equivalent_ms"], (
        f"the measured walk ({record['walk_wall_ms']:.1f} ms) should be far "
        f"below the arithmetic pre-S04 equivalent "
        f"({record['pre_s04_equivalent_ms']:.0f} ms)"
    )
    assert record["to_undirected_nonview_calls_in_walk"] == 0
    # and the same margin on the --also-large pass (small overrides for the
    # suite's runtime; the shape of the contract is scale-independent):
    large = mod.main(["--people", "40", "--also-large", "--large-people", "80"])
    assert "also_large" in large, "the --also-large pass must land in the record"
    assert large["also_large"]["to_undirected_nonview_calls_in_walk"] == 0
    assert large["also_large"]["resolve_calls"] == large["also_large"]["resolve_expected"]
    assert large["also_large"]["rebuilds"] == (
        large["also_large"]["relations_added"] + 1
        - large["also_large"]["rebuild_absorbed"]
    )
    assert large["also_large"]["pending_peak"] <= large["queue_ceiling"]


def test_docstring_carries_the_measured_numbers_block():
    """The script docstring carries the measured-numbers block this task
    landed: the same-machine/same-day record marker (MEM273/L021) and the
    measured magnitudes the slice demo promised."""
    docstring = _load_script().__doc__ or ""
    normalized = re.sub(r"\s+", " ", docstring)
    assert "Measured numbers" in normalized, (
        "docstring must carry the measured-numbers block"
    )
    assert "M011/S04" in normalized, "docstring must name the milestone/slice"
    assert "same machine/day as the record in docs/open_tasks.md" in normalized, (
        "docstring must mark the same-machine same-day discipline (MEM273/L021)"
    )
    assert "walk wall" in normalized and "rebuild" in normalized and "resolve" in normalized, (
        "docstring must record the walk wall, the rebuild count/share, and "
        "the resolve count"
    )
    assert "pre-S04" in normalized and "3.48 ms" in normalized, (
        "docstring must carry the plan-time calibration magnitudes beside "
        "the measured record"
    )


def test_output_states_the_honest_remaining_cost_and_the_contract(capsys):
    """The printed record must state (a) the honest remaining-cost mechanism
    (per-burst rebuilds and per-name-per-version normalization remain
    inherent) and (b) the mutation-bump contract for future code, plus the
    owed operator step beside the committed synthetic record."""
    mod = _load_script()
    mod.main(["--people", "60", "--queue", "40"])
    out = capsys.readouterr().out
    for marker in (
        "honest remaining cost:",
        "per-burst lineage-set rebuilds are inherent",
        "one resolve normalization per distinct name per identity version",
        "mutation-bump contract for future code:",
        "must bump the matching version counter",
        "owed operator step (MEM079):",
        "beside the committed synthetic record",
        "never as a substitute for it",
    ):
        assert marker in out, f"{marker!r} not printed:\n{out}"