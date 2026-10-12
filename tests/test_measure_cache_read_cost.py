"""Tests for scripts/measure_cache_read_cost.py (M011/S03 T03: the D084
per-run cache-read memo's measured record -- first-disk-read wall vs memo
re-hit wall, read_entry call counts, pre-memo equivalent arithmetic, and
the tracemalloc residency record).

Uses the importlib.util pattern from tests/test_measure_review_graphs_cost.py
(which follows tests/test_measure_evidence_cost.py) to load the script
without adding scripts/ to sys.path permanently.

The script is OFFLINE and REAL-CACHE-FREE: it builds its synthetic cache
inside a tempfile.TemporaryDirectory via cache_store.write_entry, never
touches .odessa_cache, constructs no network session beyond a PoliteSession
over that temp cache_dir, and never opens a socket (pins below). It is
additionally structurally offline: the measured sessions run with
max_requests=0, so any live-path attempt would raise RequestBudgetExceeded
before a byte could leave the process.

INV-05: the script's synthetic entry uses numbered Given#####/Surname#####
tokens and the committed reviewed place vocabulary only; this battery itself
carries no row-shaped names, so the fixture-shape audit's surface stays clean.
"""

from __future__ import annotations

import importlib.util
import re
import socket
import tempfile
from pathlib import Path

_SCRIPT_PATH = Path(__file__).parent.parent / "scripts" / "measure_cache_read_cost.py"

# Timing-only keys of the record dict: values that legitimately vary between
# two runs on the same machine. Every other key (counts, byte totals,
# derived ratios of deterministic counts) must be identical -- the plan's
# determinism contract.
_TIMING_ONLY_KEYS = frozenset(
    {
        "cache_dir",  # a fresh temp path per run
        "first_read_ms",
        "first_read_ms_mean",
        "first_read_ms_min",
        "re_hit_ms_total",
        "re_hit_ms_mean",
        "pre_memo_equivalent_ms",
        "memo_active_pass_ms",
        "re_hit_speedup",
        "memo_residency_bytes",
        "memo_peak_bytes",
        "memo_peak_after_read_bytes",
        "re_hit_pass_residency_delta_bytes",
    }
)


def _load_script():
    spec = importlib.util.spec_from_file_location("measure_cache_read_cost", _SCRIPT_PATH)
    assert spec is not None, (
        "measure_cache_read_cost.py must stay importable from scripts/ "
        "-- the sync with tests/test_measure_cache_read_cost.py broke"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_script_is_importable_and_main_returns_the_record():
    mod = _load_script()
    record = mod.main(["--chars", "60000"])
    assert isinstance(record, dict), (
        "main() must return the record dict (the battery's determinism and "
        "count pins are record-based, like plan item 2 says)"
    )
    for key in (
        "text_chars", "rows", "entry_gz_bytes", "gzip_ratio",
        "first_read_sessions", "first_reads_total", "first_read_ms_mean",
        "repeats", "read_entry_calls_for_key", "re_hit_reads_in_pass",
        "re_hit_ms_total", "re_hit_ms_mean", "cache_hit_count",
        "pre_memo_equivalent_ms", "memo_active_pass_ms",
        "memo_residency_bytes", "memo_peak_bytes",
    ):
        assert key in record, f"record is missing the {key!r} field"


def test_smoke_run_prints_record_fields(capsys):
    """A small --chars run is fast and prints every record field's line."""
    mod = _load_script()
    record = mod.main(["--chars", "60000"])
    out = capsys.readouterr().out

    # The entry line reports the actual gz size produced, never an assumed one.
    assert "gz bytes (ratio" in out, f"entry gz size not reported:\n{out}"
    assert f"{record['entry_gz_bytes']:,} gz bytes" in out, (
        f"the entry line must carry the measured gz byte count {record['entry_gz_bytes']}:\n{out}"
    )
    # The through-the-real-PoliteSession statement and the D084 marker.
    assert "D084" in out and "PoliteSession" in out, f"header not found:\n{out}"
    # Every measured field's section header.
    for marker in (
        "first disk read (one FRESH session per read",
        "memo re-hits (one warmed session",
        "read_entry calls for the entry's key",
        "re-hit wall: mean",
        "cache_hit_count:",
        "pre-memo equivalent vs measured memo-active wall",
        "memo residency (tracemalloc",
    ):
        assert marker in out, f"{marker!r} not printed:\n{out}"
    # A numeric measurement row (the per-session first-read list).
    assert re.search(r"mean \d+\.\d+ ms per first disk read", out), (
        f"no numeric first-read mean found in output:\n{out}"
    )


def test_record_counts_match_the_memo_contract():
    """The record's counts pin the memo contract at the measurement surface:
    one disk read per fresh session, one read_entry call per distinct key in
    the warm pass, zero re-hit reads, and cache_hit_count counting every
    served request."""
    mod = _load_script()
    record = mod.main(["--chars", "80000"])
    assert record["first_read_sessions"] == 8, "the plan's fresh-session count"
    assert record["first_reads_total"] == record["first_read_sessions"], (
        "each fresh session must cost exactly one disk read (reads == sessions)"
    )
    assert record["read_entry_calls_for_key"] == 1, (
        "N repeated gets of the same key must cost exactly ONE read_entry call "
        "in that session (the populating first get)"
    )
    assert record["re_hit_reads_in_pass"] == 0, (
        "the repeated-get pass must be served entirely from the memo: 0 reads"
    )
    assert record["gets_in_pass"] == record["repeats"] + 1, (
        "the warm pass is 1 populating get + repeats re-hits"
    )
    assert record["cache_hit_count"] == record["gets_in_pass"], (
        "cache_hit_count keeps its per-served-request meaning (memo hits count)"
    )
    assert record["text_chars"] >= record["chars_requested"], (
        "the entry text is at least the requested char count"
    )
    assert record["entry_gz_bytes"] > 0, "the gz size must be measured, not assumed"
    assert record["memo_residency_bytes"] > 0, (
        "the memo must hold the parsed response text once (non-zero residency)"
    )


def test_two_runs_are_identical_counts_and_bytes():
    """Determinism: two runs produce identical counts and byte totals (the
    gzip write is mtime=0 and the text is arithmetic-cycled); timings,
    tracemalloc numbers and the temp cache path may vary."""
    mod = _load_script()
    argv = ["--chars", "60000"]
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
    MiB sizes, speedup ratios) stripped and whitespace collapsed, two runs'
    outputs are identical -- the printed record shape is a stable artifact."""
    mod = _load_script()

    def _strip(timings: str) -> str:
        text = re.sub(r"\d+\.\d+", "X.X", timings)
        return re.sub(r"[ \t]+", " ", text)

    argv = ["--chars", "60000"]
    mod.main(argv)
    out1 = _strip(capsys.readouterr().out)
    mod.main(argv)
    out2 = _strip(capsys.readouterr().out)
    assert out1 == out2, "the printed record shape is not deterministic"


def test_docstring_states_offline_and_real_cache_free():
    """The script's own contract: offline, real-cache-free, no socket."""
    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert ".odessa_cache" in source, "docstring must state the real-cache-free contract"
    docstring = _load_script().__doc__ or ""
    lowered = docstring.lower()
    assert "offline" in lowered, "docstring must state the offline contract"
    assert "socket" in lowered, "docstring must state the no-socket contract"
    assert "tempfile.temporarydirectory" in lowered, (
        f"docstring must state the temp-dir synthetic cache construction; got:\n{lowered[:400]}"
    )


def test_script_never_opens_a_socket_or_the_real_cache(monkeypatch, capsys, tmp_path):
    """Behavioural pins: with every socket constructor poisoned, main still
    runs to completion; the constructed config's cache_dir is a temp path
    (never .odessa_cache); and run from an empty cwd, no file materializes
    outside the script's own TemporaryDirectory (so no .odessa_cache dir)."""
    def _poison(*_args, **_kwargs):
        raise AssertionError("measure_cache_read_cost must never open a socket")

    monkeypatch.setattr(socket, "socket", _poison)
    monkeypatch.setattr(socket, "create_connection", _poison)
    monkeypatch.chdir(tmp_path)

    mod = _load_script()
    record = mod.main(["--chars", "60000"])
    capsys.readouterr()

    cache_dir = record["cache_dir"]
    assert ".odessa_cache" not in cache_dir, (
        f"the constructed config must never point at the real cache: {cache_dir}"
    )
    assert Path(cache_dir).is_relative_to(Path(tempfile.gettempdir())), (
        f"the constructed cache_dir must live in the platform temp dir: {cache_dir}"
    )
    assert list(tmp_path.iterdir()) == [], (
        f"the script wrote outside its own TemporaryDirectory: "
        f"{[p.name for p in tmp_path.iterdir()]}"
    )


def test_source_imports_no_live_site_constants_and_is_deterministic():
    """The script's source imports no live-site modules or constants (it
    must learn nothing about where real responses come from) and none of the
    nondeterminism sources."""
    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    for banned in ("socket", "urllib", "requests", "site", "crawl", "cli", "random", "datetime", "os"):
        pattern = re.compile(
            rf"^[ \t]*(?:import|from)\s+(?:[a-z_]+\.)?{banned}\b", re.MULTILINE
        )
        assert not pattern.search(source), (
            f"measure_cache_read_cost must not import {banned!r} (banned: "
            f"live-site modules, the transport stack, and nondeterminism sources)"
        )
    assert "ODESSA_" not in source, (
        "the script must not reference the live-site constants (ODESSA_BASE_URL, "
        "ODESSA_SEARCH_PAGE, ...)"
    )
    assert "os.environ" not in source and "getenv" not in source, (
        "the script must read no environment state beyond argv"
    )


def test_re_hit_wall_is_far_below_the_first_read():
    """The measured relation the slice demo claims: the memo re-hit wall is
    orders of magnitude below the first-disk-read wall (measured ~2000x at
    the recorded scale; the assertion keeps a 5x margin for load noise --
    the recorded numbers live in the script docstring and docs/open_tasks.md
    section 28, not here)."""
    mod = _load_script()
    record = mod.main(["--chars", "120000"])
    assert record["first_read_ms_mean"] > 0.0, "the first read must take measurable wall"
    assert record["re_hit_ms_mean"] < record["first_read_ms_mean"] / 5.0, (
        f"the memo re-hit ({record['re_hit_ms_mean'] * 1000.0:.1f} us) should be far "
        f"below the first disk read ({record['first_read_ms_mean']:.1f} ms)"
    )


def test_pre_memo_equivalent_arithmetic_is_recorded():
    """The honest pre-memo baseline is arithmetic, not a code toggle: the
    record's pre_memo_equivalent_ms must equal repeats x first_read_ms_mean,
    and the memo-active pass must be far below it."""
    mod = _load_script()
    record = mod.main(["--chars", "60000"])
    expected = record["repeats"] * record["first_read_ms_mean"]
    assert abs(record["pre_memo_equivalent_ms"] - expected) < 1e-9, (
        "pre_memo_equivalent_ms must be N x first_read_ms_mean exactly"
    )
    assert record["memo_active_pass_ms"] < record["pre_memo_equivalent_ms"] / 5.0, (
        "the memo-active repeated-get pass must be far below the pre-memo equivalent"
    )


def test_docstring_carries_the_measured_numbers_block():
    """The script docstring carries the measured-numbers block this task
    landed: the same-machine/same-day record marker (MEM273/L021) and the
    measured magnitudes the slice demo promised."""
    docstring = _load_script().__doc__ or ""
    # Wrapped lines make multi-word pins whitespace-sensitive -- match on a
    # whitespace-collapsed projection (the house batteries' stripping rule).
    normalized = re.sub(r"\s+", " ", docstring)
    assert "Measured numbers" in normalized, (
        "docstring must carry the measured-numbers block"
    )
    assert "M011/S03" in normalized, "docstring must name the milestone/slice"
    assert "same machine/day as the record in docs/open_tasks.md" in normalized, (
        "docstring must mark the same-machine same-day discipline (MEM273/L021)"
    )
    assert "read_entry" in normalized and "re-hit" in normalized, (
        "docstring must record the first-read and re-hit walls"
    )


def test_output_reports_the_owed_operator_step(capsys):
    """The printed record names the owed operator step (the real-corpus
    warm-cache measurement on the main checkout, MEM079) and its replay
    command -- it is reported beside the synthetic record, never as a
    substitute for it."""
    mod = _load_script()
    mod.main(["--chars", "60000"])
    out = capsys.readouterr().out
    assert "owed operator step" in out, f"owed operator step not printed:\n{out}"
    assert "reexport_cache_only.py" in out, (
        f"the replay command must be named in the owed step:\n{out}"
    )
    assert "never as a substitute for it" in out, (
        f"the beside-not-substitute rule must be stated:\n{out}"
    )