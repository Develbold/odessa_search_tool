"""Tests for scripts/measure_review_graphs_cost.py (M008/S01 per-person
family SVGs; measured graphs-step cost and the skip-toggle decision;
since M011/S01 T05 also the warm re-export record through the
content-hash render skip).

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

import pytest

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


# ---------------------------------------------------------------------------
# M011/S01 T05: the per-pass re-export record (content-hash render skip).
# ---------------------------------------------------------------------------

_RECORD_PAT = re.compile(
    r"^  pass (?P<pass>[12]) \((?P<kind>[^)]+)\):\s+wall s (?P<wall>[0-9.]+), "
    r"(?P<calls>[0-9,]+) render calls, "
    r"(?:(?P<present>[0-9,]+) present, )?"
    r"(?P<unchanged>[0-9,]+) unchanged \(rendered=(?P<rendered>[0-9,]+)\)$",
    re.MULTILINE,
)


def _parse_reexport_record(out: str) -> dict[str, dict[str, int | str]]:
    """Parse the per-pass record lines into per-pass dicts of the counted
    ints (plus the wall-clock string, kept as the printed string so the
    timing assertions can compare the two passes against each other).  Each
    pass must appear exactly once."""
    line1 = re.search(r"^  pass 1 \([^\n]+\)$", out, re.MULTILINE)
    line2 = re.search(r"^  pass 2 \([^\n]+\)$", out, re.MULTILINE)
    assert line1 is not None, f"pass 1 record line missing from output:\n{out}"
    assert line2 is not None, f"pass 2 record line missing from output:\n{out}"
    m1 = _RECORD_PAT.match(line1.group(0))
    m2 = _RECORD_PAT.match(line2.group(0))
    assert m1 is not None, f"pass 1 line does not match the record shape: {line1.group(0)!r}"
    assert m2 is not None, f"pass 2 line does not match the record shape: {line2.group(0)!r}"
    return {
        "1": m1.groupdict(),
        "2": m2.groupdict(),
    }


def test_reexport_record_reports_both_passes(capsys):
    """M011 T05: main must report a record for BOTH passes -- wall time,
    render-call count through the seam timing proxy, and the unchanged/
    rendered counts from the summary's graphs_rendered/graphs_unchanged
    keys."""
    mod = _load_script()
    mod.main(["--people", "14"])
    out = capsys.readouterr().out
    parsed = _parse_reexport_record(out)
    p1, p2 = parsed["1"], parsed["2"]
    assert int(p1["calls"]) >= 1, "the fresh first pass must make at least one render call"
    assert int(p1["unchanged"]) == 0, (
        "a fresh-store first pass must count 0 unchanged (nothing was recorded before it)"
    )
    assert int(p1["rendered"]) == int(p1["calls"]), (
        "the first pass's seam render calls must equal its graphs_rendered count"
    )
    # The skip record itself: ~zero renders, everything unchanged.
    assert int(p2["calls"]) == 0, (
        f"the content-hash skip must make ZERO render calls on the re-export, "
        f"got {p2['calls']}"
    )
    assert int(p2["rendered"]) == 0, "the skip pass must report graphs_rendered == 0"
    assert int(p2["unchanged"]) == int(p1["rendered"]), (
        "the skip pass must count unchanged == the first pass's render count "
        "(every family re-verified as content-identical)"
    )


def test_reexport_skip_pass_wall_is_far_below_the_full_render(capsys):
    """The skip record must show the re-export paying far less wall time than
    the full render over the same store (measured ratios run ~100x at the
    smoke scale; the assertion keeps a ~5x margin for load noise -- the
    measured numbers for the recorded scale live in the script docstring and
    docs/open_tasks.md section 24, not here)."""
    mod = _load_script()
    mod.main(["--people", "14"])
    out = capsys.readouterr().out
    parsed = _parse_reexport_record(out)
    wall1 = float(parsed["1"]["wall"])
    wall2 = float(parsed["2"]["wall"])
    assert wall1 > 0.0, "the full-render pass must take measurable wall time"
    assert wall2 < wall1 / 5, (
        f"the skip pass ({wall2}s) should pay far less wall time than the full "
        f"render ({wall1}s)"
    )


def test_reexport_record_present_count_stable_across_passes(capsys):
    """A warm re-export of an unchanged store must keep the present count
    stable across passes -- every skipped person still gets exactly the
    index entry a successful render writes (T03's contract), so pass-2
    present must equal the table row's pass-1 present."""
    mod = _load_script()
    mod.main(["--people", "14"])
    out = capsys.readouterr().out
    parsed = _parse_reexport_record(out)
    present2 = int(parsed["2"]["present"])
    row = re.search(r"^(matplotlib \(SVG[^\n]+)$", out, re.MULTILINE)
    assert row is not None, f"no matplotlib (SVG) table row in output:\n{out}"
    after_label = re.sub(r"^matplotlib \(SVG[^)]*\)", "", row.group(1)).strip()
    nums = [int(n.replace(",", "")) for n in re.findall(r"[\d,]+", after_label)]
    present1 = nums[0]
    assert present2 == present1, (
        f"pass 2 present ({present2}) must equal pass 1 present ({present1}): "
        "the skip writes the same index entries"
    )


def test_t05_docstring_records_the_measured_200_run():
    """The script docstring carries the measured --people 200 two-pass block:
    a pass-1 regression record and a pass-2 skip record with a near-zero
    render-call count, plus the honest decision-context restatement."""
    docstring = _load_script().__doc__ or ""
    assert "pass" in docstring and "unchanged" in docstring, (
        "docstring must record the two-pass table"
    )
    assert "skip record" in docstring.lower(), "docstring must state the skip record"
    assert "regression record" in docstring.lower(), (
        "docstring must state the first-pass regression record"
    )
    assert "no-toggle decision stands" in docstring, (
        "docstring must restate the honest toggle-decision context"
    )


# ---------------------------------------------------------------------------
# M039/S02 T02: the stress-family record (the vertical-fan-out case the
# normal 1-15 node store never exercises).
# ---------------------------------------------------------------------------


def _mini_stress_family():
    """A tiny real family for the measurement-path tests: the stress fixture
    plumbing must be exercised without paying for a 32-inch dense sheet."""
    from odessa_tool.graph import PersonGraph
    from odessa_tool.models import Evidence, Relationship
    from odessa_tool.normalization import load_variant_table

    variants = load_variant_table()
    graph = PersonGraph()
    subject = graph.get_or_create_person("Konrad", "Steinmark", variants, 0)
    parent = graph.get_or_create_person("Adam", "Steinmark", variants, 1)
    graph.add_relationship(
        Relationship(
            "parent-child",
            parent.id,
            subject.id,
            0.9,
            Evidence(
                document_url="https://example.invalid/mini",
                search_name="",
                category="",
                snippet_text="s",
                pattern_name="p",
            ),
        )
    )
    return graph, subject.id


def test_measure_stress_sheet_records_geometry_cost_and_determinism():
    """`_measure_stress_sheet` must measure the real painted geometry (name
    boxes disjoint, node circles clear), time BOTH real renderers, and report
    byte-determinism -- the overlap-free guarantee and the cost in one row."""
    mod = _load_script()
    rows = mod._measure_stress_fixtures(
        repeats=2, fixtures=[("mini", _mini_stress_family)]
    )
    assert len(rows) == 1
    row = rows[0]
    assert row["label"] == "mini"
    assert row["nodes"] >= 2
    assert row["name_boxes"] == row["nodes"], "one painted name box per node"
    assert row["name_box_pairs"] == row["name_boxes"] * (row["name_boxes"] - 1) // 2
    assert row["name_overlaps"] == 0, "the measured guarantee must hold"
    assert row["circle_collisions"] == 0, "the measured guarantee must hold"
    assert row["svg_mean_ms"] > 0.0 and row["png_mean_ms"] > 0.0, (
        "both real renderers must be timed, not assumed"
    )
    assert len(row["svg_times_ms"]) == 2 and len(row["png_times_ms"]) == 2
    assert row["deterministic"] is True, "the same family must render identical SVG bytes"
    assert row["svg_bytes"] > 0


def test_stress_record_is_printed_by_main(capsys):
    """`main --stress-fixtures` prints the pastable record: the fixture rows,
    the overlap-free guarantee, the D138 measured trigger, and determinism.

    Runs the real S01 battery fixtures once per path (~10 s): this is the
    documented way the section-24 number is reproduced, so the printed shape
    itself is pinned."""
    mod = _load_script()
    mod.main(["--people", "14", "--stress-fixtures", "--stress-repeats", "1"])
    out = capsys.readouterr().out
    assert "M039 stress-family record" in out, out
    assert "dense-siblings" in out and "dense-children" in out and "small-control" in out, out
    assert "name ovl" in out and "circle ovl" in out, out
    assert "Overlap-free guarantee" in out, out
    assert "Trigger (D138)" in out, out
    assert "byte-deterministic across renders: True" in out, out
    # The stress record must not replace the store record it extends.
    assert "mean ms" in out and "pass 2 (re-export" in out, out


def test_stress_record_skips_cleanly_when_the_battery_is_unavailable(monkeypatch, capsys):
    """A wheel install without the test tree must not crash the measurement:
    the store record still prints and the stress section degrades to a
    one-line skip with the reason (Q5 failure path)."""
    mod = _load_script()
    monkeypatch.setattr(mod, "_stress_fixture_makers", lambda: (None, "ImportError: no tests"))
    mod.main(["--people", "14", "--stress-fixtures"])
    out = capsys.readouterr().out
    assert "Stress-family record skipped: stress fixtures unavailable (ImportError: no tests)" in out, out
    assert "mean ms" in out, out  # the store record still printed


def test_measure_stress_sheet_raises_instead_of_recording_a_failed_render(monkeypatch):
    """A renderer that reports failure must abort the measurement (Q7): a
    missing sheet can never be recorded as a suspiciously cheap number."""
    import odessa_tool.graph_export as graph_export

    monkeypatch.setattr(graph_export, "render_person_svg", lambda *_a, **_k: False)
    mod = _load_script()
    with pytest.raises(RuntimeError, match="SVG render failed"):
        mod._measure_stress_fixtures(repeats=1, fixtures=[("mini", _mini_stress_family)])


def test_render_failure_is_not_swallowed_as_a_skip(monkeypatch, capsys):
    """Only the unavailable-battery case degrades to a printed skip; a failed
    render must surface as a non-zero exit, never as a harmless-looking
    'skipped' line (Q5 failure path)."""
    mod = _load_script()

    def _boom(**_kwargs):
        raise RuntimeError("SVG render failed for stress fixture mini")

    monkeypatch.setattr(mod, "_measure_stress_fixtures", _boom)
    with pytest.raises(RuntimeError, match="SVG render failed"):
        mod.main(["--people", "14", "--stress-fixtures"])
    assert "Stress-family record skipped" not in capsys.readouterr().out
