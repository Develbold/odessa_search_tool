"""Tests for scripts/measure_extraction_cost.py (M011/S02's
extraction-cost record script: the seam-stable counters and the complete
before/after wall record -- T01's pre-refactor baseline, T05's
post-refactor re-measure).

Uses the importlib.util pattern from tests/test_measure_review_graphs_cost.py
(which follows tests/test_measure_evidence_cost.py) to load the script
without adding scripts/ to sys.path permanently.

This script is OFFLINE and CACHE-FREE: it never touches .odessa_cache,
never constructs an HTTP session, and never opens a network connection
(pins below).  Its corpora are synthetic letter-numbered tokens only
(no real names), built in memory and measured in memory -- the script
writes nothing to disk at all.
"""

from __future__ import annotations

import importlib.util
import re
import socket
from pathlib import Path

_SCRIPT_PATH = Path(__file__).parent.parent / "scripts" / "measure_extraction_cost.py"

# The smoke scale: small enough to run in milliseconds, big enough that
# every seam counter is a real count over real extraction work (not the
# degenerate zero shapes the smallest scales can collapse to).
_SMOKE = ["--sheets", "40", "--rows", "60", "--subjects", "2"]


def _load_script():
    spec = importlib.util.spec_from_file_location("measure_extraction_cost", _SCRIPT_PATH)
    assert spec is not None, (
        "measure_extraction_cost.py must stay importable from scripts/ "
        "-- the sync with tests/test_measure_extraction_cost.py broke"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _table_rows(out: str) -> dict[str, dict[str, float]]:
    """Parse the two corpus table rows into their columns: wall s, mean
    s/subject (floats) and the four integer counter columns (block parses,
    identity, splits, facts)."""
    rows = {}
    for label in ("family-group sheets", "REG-FM register"):
        match = re.search(
            rf"^{re.escape(label)}\s+"
            rf"([\d.]+)\s+([\d.]+)\s+"
            rf"([\d.,]+)\s+([\d.,]+)\s+([\d.,]+)\s+([\d.,]+)\s*$",
            out, re.MULTILINE,
        )
        assert match is not None, f"no table row for {label!r} in output:\n{out}"
        wall, mean = float(match.group(1)), float(match.group(2))
        ints = [int(n.replace(",", "")) for n in match.groups()[2:]]
        rows[label] = {
            "wall_s": wall, "mean_s": mean,
            "block_parses": ints[0], "identity": ints[1],
            "splits": ints[2], "facts": ints[3],
        }
    return rows


def test_script_is_importable_and_exposes_main():
    mod = _load_script()
    assert hasattr(mod, "main"), "measure_extraction_cost.py must expose a main() function"


def test_smoke_run_prints_measurements(capsys):
    """main(_SMOKE) runs fast and prints both corpora's table rows with
    wall, per-subject mean, and the three seam counters."""
    mod = _load_script()
    mod.main(_SMOKE)
    out = capsys.readouterr().out
    assert "block parses" in out, f"table header not found in output:\n{out}"
    assert "identity" in out, f"table header not found in output:\n{out}"
    assert "splits" in out, f"table header not found in output:\n{out}"
    rows = _table_rows(out)
    sheet, register = rows["family-group sheets"], rows["REG-FM register"]
    # At smoke scale a fully-warm sweep's wall can round to 0.00 -- the
    # counter columns are the real proof here (see the formula tests);
    # these rows only prove both corpora recorded their columns.
    assert sheet["wall_s"] >= 0.0 and register["wall_s"] >= 0.0, "both corpora must record wall time"
    assert sheet["block_parses"] > 0, "the sheet corpus must record real block parses"
    assert register["identity"] > 0, "the register corpus must record real identity calls"
    assert sheet["facts"] > 0 and register["facts"] > 0, "both corpora must emit subject-relative facts"


def test_two_runs_are_identical(capsys):
    """Determinism: two runs with the same arguments produce identical
    structural output (corpus sizes, counters, expectations text).  Timing
    values vary between runs and are stripped before comparison."""
    mod = _load_script()

    def _strip_timings(text: str) -> str:
        text = re.sub(r"\d+\.\d+", "X.X", text)
        # A timing value's printed width varies with its magnitude (a cold
        # first-run mean renders one column-pad narrower than a warm one),
        # so the stripped comparison must also collapse the whitespace runs
        # the value's padding controls.
        return re.sub(r"[ \t]+", " ", text)

    mod.main(_SMOKE)
    out1 = _strip_timings(capsys.readouterr().out)
    mod.main(_SMOKE)
    out2 = _strip_timings(capsys.readouterr().out)
    assert out1 == out2, "measure_extraction_cost structure is not deterministic"


def test_counter_values_lay_on_the_current_stage_formulas(capsys):
    """The three seam counters must land exactly on the formulas the
    S02 stage currently stands on, so each stage's recorded counters mean
    what the docstring says they mean:

    - block parses = sheets x 1 (T02's shared per-document parse memo: one
      parse per block per document; was (1 + subjects) x blocks at the
      T01 pre-refactor baseline that T05's record keeps).
    - identity = rows + subjects + 2 x rows (T04's shared identity index:
      the rows' one per-document normalization pass plus one want lookup
      per subject, PLUS R083's sibling/spouse relationship index resolving
      each row's father and mother cells once per document -- 2 _identity
      calls per row that names both parents; was rows + subjects before
      R083, and (rows + 1) x subjects at the T03 stage).
    - splits = 1 (T03's shared scan-block builder: one
      parsing.split_paragraphs call per document, consumed by every
      subject from the _scan_blocks memo; was subjects at the T02 stage,
      and T01's baseline carries that per-subject figure).
    """
    mod = _load_script()
    mod.main(_SMOKE)
    out = capsys.readouterr().out
    rows = _table_rows(out)
    sheets, n_rows, subjects = 40, 60, 2
    assert rows["family-group sheets"]["block_parses"] == sheets, rows
    # R083: every register row names both a father and a mother, so the
    # sibling/spouse index adds 2 _identity calls per row to T04's
    # rows + subjects.
    assert rows["REG-FM register"]["identity"] == n_rows + subjects + 2 * n_rows, rows
    assert rows["family-group sheets"]["splits"] == 1, rows
    assert rows["REG-FM register"]["splits"] == 1, rows
    # Subject-relative work is real, not vacuous, on both corpora.
    assert rows["family-group sheets"]["facts"] > 0, rows
    assert rows["REG-FM register"]["facts"] > 0, rows


def test_the_subject_relative_work_is_the_planned_shape(capsys):
    """The register sweep must emit the plan-time probe's per-row shape:
    the row's own fact plus the two parent-cell mentions for every
    matching row. At the smoke scale (--subjects 2) each subject's name
    appears 10 times (five rows per block, stride 48), and -- since S02's
    parent-pair split (M032) now emits parentage for same-named rows that
    differ only in their Father/Mother columns -- every matching row emits
    its own fact plus the father-cell and mother-cell mentions: the
    subject-row count x 3, the measured baseline the shared identity map
    feeds post-refactor."""
    mod = _load_script()
    mod.main(_SMOKE)
    out = capsys.readouterr().out
    rows = _table_rows(out)
    # --rows 60 --subjects 2: rows where i % 48 < 10 name a subject (20
    # rows total, 10 per subject); each emits its own fact + the
    # father-cell and mother-cell mentions (S02 parent-pair split), so
    # 20 x 3 facts.
    assert rows["REG-FM register"]["facts"] == 60, rows
    # The sheet corpus's subjects sit in one block in every 2; each
    # matching block's grandparent emission must emit real facts.
    assert rows["family-group sheets"]["facts"] > 0, rows


def test_never_touches_network_or_cache(monkeypatch, capsys):
    """Behavioural pin: with every socket constructor poisoned, main still
    runs to completion; and the source imports no cache/http module."""
    def _poison(*_args, **_kwargs):
        raise AssertionError("measure_extraction_cost must never open a socket")

    monkeypatch.setattr(socket, "socket", _poison)
    monkeypatch.setattr(socket, "create_connection", _poison)

    mod = _load_script()
    mod.main(_SMOKE)
    capsys.readouterr()

    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    for banned in ("http_client", "polite_session", "cache_store", "odessa_cache", "urllib", "requests", "socket", "http"):
        banned_line = f"import {banned}"
        assert banned_line not in source and f"from {banned}" not in source, (
            f"measure_extraction_cost must not import {banned!r}"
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


def test_docstring_carries_the_complete_before_after_record():
    """The complete wall record (mirroring
    test_t05_docstring_records_the_measured_200_run in
    tests/test_measure_review_graphs_cost.py): the docstring carries BOTH
    sides of the M011/S02 record -- the T01 pre-refactor baseline and the
    T05 post-refactor re-measure side by side -- with the seam-stable
    counter drops, the honest residual (the subject-relative window
    pattern scan deliberately not shared), and the owed operator step
    (compare_extraction.py over the private cache, D-09)."""
    docstring = _load_script().__doc__ or ""
    # Both sides of the record, explicitly stamped for the slice and
    # marked for the same-machine same-day comparison the record stands
    # on (MEM273/L021: wall numbers do not compare across days).
    assert "PRE-REFACTOR BASELINE" in docstring, "the T01 before side must stay recorded"
    assert "POST-REFACTOR" in docstring, "the T05 after side must be recorded"
    assert "M011/S02 T01" in docstring and "M011/S02 T05" in docstring
    assert "same machine" in docstring and "same day" in docstring
    assert "CPython 3.12.3" in docstring
    # The measured numbers on both sides: every wall and every seam
    # counter, and the drop arrows carrying the refactor's proof.
    for number in ("6.44", "1.89", "4.00", "1.48", "165,000", "15,000",
                   "300,010", "30,010", "165,000 -> 15,000", "300,010 -> 30,010",
                   "10 -> 1", "30,070", "18,750"):
        assert number in docstring, f"measured number {number!r} missing from the docstring record"
    # The honest residual: the subject-relative window pattern scan
    # (PATTERNS regex loop over the subject's mention windows) is
    # deliberately NOT shared -- the per-subject floor, INV-01's own work.
    assert "PATTERNS" in docstring or "window pattern scan" in docstring
    assert "extract_relatives self-time" in docstring
    assert "deliberately NOT shared" in docstring
    assert "INV-01" in docstring
    # The owed operator step is restated, never fabricated as done.
    assert "compare_extraction.py" in docstring and "D-09" in docstring
    assert "operator" in docstring and "243MB" in docstring


def test_writes_nothing_anywhere(tmp_path, monkeypatch, capsys):
    """Run from an empty cwd: the script writes no file at all -- the
    corpora are built and measured entirely in memory."""
    monkeypatch.chdir(tmp_path)
    mod = _load_script()
    mod.main(_SMOKE)
    capsys.readouterr()
    assert list(tmp_path.iterdir()) == [], (
        f"measure_extraction_cost wrote outside nothing: "
        f"{[p.name for p in tmp_path.iterdir()]}"
    )


def test_the_seam_proxies_are_uninstalled_after_the_run(capsys):
    """The call-through proxies must be restored cleanly: after main()
    returns, every wrapped binding is again the real function it was
    before -- the suite's other tests must never inherit a counting
    proxy from this script's main()."""
    import odessa_tool.extraction as extraction
    import odessa_tool.parsing as parsing
    import odessa_tool.registers as registers

    real_block = extraction._parse_family_group_sheet_block
    real_identity = registers._identity
    real_splits = parsing.split_paragraphs

    mod = _load_script()
    mod.main(_SMOKE)
    capsys.readouterr()

    assert extraction._parse_family_group_sheet_block is real_block
    assert registers._identity is real_identity
    assert parsing.split_paragraphs is real_splits
    # The double-bound split seam: extraction's imported binding must be
    # restored to the same real function as well.
    assert extraction.split_paragraphs is real_splits


def test_the_corpora_parse_to_the_planned_shapes():
    """The synthetic corpora must yield exactly the block and row counts
    the docstring's formulas are stated over: --sheets blocks from the
    sheet corpus and --rows parsed rows from the register corpus (the
    plan-time geometry that actually parses)."""
    mod = _load_script()
    from odessa_tool import extraction, registers

    sheet = mod.build_sheet_corpus(40, 2)
    blocks = extraction._segment_family_group_sheets(sheet)
    assert len(blocks) == 40, len(blocks)

    register = mod.build_register_corpus(60, 2)
    rows = registers._parse_rows(register)
    assert len(rows) == 60, len(rows)

    extraction._segment_family_group_sheets.cache_clear()
    extraction._record_context_birth_data.cache_clear()
    registers._parse_rows.cache_clear()
    registers._refusal_reason.cache_clear()