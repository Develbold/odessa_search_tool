"""Tests for scripts/measure_review_graphs_cost.py (M008/S01 per-person
family SVGs; measured graphs-step cost and the skip-toggle decision).

Uses the importlib.util pattern from tests/test_measure_review_export_cost.py
(which follows tests/test_measure_evidence_cost.py) to load the script
without adding scripts/ to sys.path permanently.

This script is OFFLINE and CACHE-FREE: it never touches .odessa_cache, never
constructs an HTTP session, and never opens a network connection (pins below).
"""

from __future__ import annotations

import importlib.util
import re
import socket
from pathlib import Path

_SCRIPT_PATH = Path(__file__).parent.parent / "scripts" / "measure_review_graphs_cost.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("measure_review_graphs_cost", _SCRIPT_PATH)
    assert spec is not None, (
        "measure_review_graphs_cost.py must stay importable from scripts/ "
        "-- the sync with tests/test_measure_review_graphs_cost.py broke"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_script_is_importable_and_exposes_main():
    mod = _load_script()
    assert hasattr(mod, "main"), "measure_review_graphs_cost.py must expose a main() function"


def test_smoke_run_prints_measurements(capsys):
    """main(["--people", "14"]) runs fast and prints a table row with present/absent
    counts, per-SVG mean/max ms, total wall time, and disk bytes."""
    mod = _load_script()
    mod.main(["--people", "14"])
    out = capsys.readouterr().out

    # Table header must appear.
    assert "mean ms" in out, f"table header not found in output:\n{out}"
    assert "total s" in out, f"table header not found in output:\n{out}"
    assert "disk bytes" in out, f"table header not found in output:\n{out}"

    # The matplotlib-SVG label must appear (it is the only per-person
    # renderer path since M008 T02/T03 retired the Graphviz chain).
    assert "matplotlib (SVG" in out, (
        f"matplotlib (SVG) renderer path not found in output:\n{out}"
    )

    # At least one data row with numeric columns must appear.
    row_pat = re.compile(r"matplotlib \(SVG.*?\d+\.\d")
    assert row_pat.search(out), f"no numeric measurement row found in output:\n{out}"


def test_two_runs_are_identical(capsys):
    """Determinism: two runs with the same arguments produce identical structural
    output (people count, present/absent counts, decision text).  Timing
    values vary between runs and are stripped before comparison."""
    mod = _load_script()

    def _strip_timings(text: str) -> str:
        # Remove floating-point numbers (ms/s timing columns vary between runs).
        text = re.sub(r"\d+\.\d+", "X.X", text)
        # A timing value's printed width varies with its magnitude (a cold
        # first-run mean of 115.6 ms renders one column-pad narrower than a
        # warm 87.0 ms), so the stripped comparison must also collapse the
        # whitespace runs the value's padding controls -- otherwise two runs
        # differ whenever a timing value crosses a digit boundary, which is
        # exactly the cold-process warmup the first run pays.
        return re.sub(r"[ \t]+", " ", text)

    mod.main(["--people", "14"])
    out1 = _strip_timings(capsys.readouterr().out)
    mod.main(["--people", "14"])
    out2 = _strip_timings(capsys.readouterr().out)
    assert out1 == out2, "measure_review_graphs_cost structure is not deterministic"


def test_toggle_decision_and_threshold_printed(capsys):
    """The output names the threshold (30 s) and the decision rule so the
    result is self-documenting for section 24 of docs/open_tasks.md."""
    mod = _load_script()
    mod.main(["--people", "14"])
    out = capsys.readouterr().out
    assert "30 s" in out, f"30 s threshold not printed:\n{out}"
    assert "no toggle" in out or "skip toggle" in out, (
        f"neither 'no toggle' nor 'skip toggle' decision branch named in output:\n{out}"
    )


def test_absent_entries_present(capsys):
    """The synthetic graph has isolated people; the output must report absent > 0
    (those people get 'no-family-edges' entries, not render calls)."""
    mod = _load_script()
    mod.main(["--people", "21"])
    out = capsys.readouterr().out
    # Find the data row: a line starting with "matplotlib (SVG" in the table.
    row_match = re.search(r"^(matplotlib \(SVG[^\n]+)$", out, re.MULTILINE)
    assert row_match, f"no matplotlib (SVG...) data row found in output:\n{out}"
    row = row_match.group(1)
    # Extract the two leading integers (present, absent) from the data columns.
    # The label ends with ")"; after that come the numeric columns.
    after_label = re.sub(r"^matplotlib \(SVG[^)]*\)", "", row).strip()
    nums = re.findall(r"[\d,]+", after_label)
    nums_int = [int(n.replace(",", "")) for n in nums]
    assert len(nums_int) >= 2, (
        f"expected at least 2 numeric columns (present, absent) in data row: {row!r}"
    )
    absent = nums_int[1]
    assert absent >= 1, (
        f"expected at least one absent person (isolated nodes) but got absent={absent}"
    )


def test_docstring_states_offline_and_cache_free():
    """The script's own contract: offline, cache-free, no .odessa_cache access."""
    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert ".odessa_cache" in source, "docstring must state the cache-free contract"
    docstring = _load_script().__doc__ or ""
    lowered = docstring.lower()
    assert "offline" in lowered and "network" in lowered, (
        "docstring must state the offline/no-network contract"
    )


def test_script_never_touches_network_or_cache(monkeypatch, capsys):
    """Behavioural pin: with every socket constructor poisoned, main still
    runs to completion; and the source imports no cache/http module."""
    def _poison(*_args, **_kwargs):
        raise AssertionError("measure_review_graphs_cost must never open a socket")

    monkeypatch.setattr(socket, "socket", _poison)
    monkeypatch.setattr(socket, "create_connection", _poison)

    mod = _load_script()
    mod.main(["--people", "14"])
    capsys.readouterr()

    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    for banned in ("http_client", "cache_store", "urllib", "requests", "socket", "http"):
        assert f"import {banned}" not in source and f"from {banned}" not in source, (
            f"measure_review_graphs_cost must not import {banned!r}"
        )


def test_writes_only_to_a_temp_dir(tmp_path, monkeypatch, capsys):
    """Run from an empty cwd: no stray file may appear outside the script's
    tempfile.TemporaryDirectory."""
    monkeypatch.chdir(tmp_path)
    mod = _load_script()
    mod.main(["--people", "14"])
    capsys.readouterr()
    assert list(tmp_path.iterdir()) == [], (
        f"measure_review_graphs_cost wrote outside its temp dir: "
        f"{[p.name for p in tmp_path.iterdir()]}"
    )
