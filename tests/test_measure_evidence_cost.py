"""Tests for scripts/measure_evidence_cost.py (R019).

Uses the importlib.util pattern from tests/test_registers_refusals.py to
load the script without adding scripts/ to sys.path permanently.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT_PATH = Path(__file__).parent.parent / "scripts" / "measure_evidence_cost.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("measure_evidence_cost", _SCRIPT_PATH)
    assert spec is not None, (
        "measure_evidence_cost.py must stay importable from scripts/ "
        "-- the sync with tests/test_measure_evidence_cost.py broke"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_script_is_importable():
    mod = _load_script()
    assert hasattr(mod, "main"), "measure_evidence_cost.py must expose a main() function"


def test_all_three_totals_printed_and_order_correct(capsys):
    """baseline < matched-row < block, all three sizes print, two runs are identical."""
    mod = _load_script()

    mod.main(["--people", "200"])
    out1 = capsys.readouterr().out

    mod.main(["--people", "200"])
    out2 = capsys.readouterr().out

    # Both runs produce identical output (determinism)
    assert out1 == out2, "Two runs of measure_evidence_cost produce different output"

    # All three label strings appear in the output
    assert "baseline" in out1
    assert "matched-row" in out1
    assert "block" in out1

    # Extract the three byte totals in order (they appear on consecutive
    # table rows after the header/separator lines)
    import re
    byte_values = [int(m.replace(",", "")) for m in re.findall(r"[\d,]{6,}", out1)]
    assert len(byte_values) >= 3, f"Expected at least 3 byte totals in output; got: {byte_values}"

    # Find the row values: baseline, matched-row, block appear in that order
    # Extract them from the lines that contain the labels
    def _row_bytes(label: str) -> int:
        for line in out1.splitlines():
            if label in line:
                nums = [int(m.replace(",", "")) for m in re.findall(r"[\d,]{5,}", line)]
                if nums:
                    return nums[0]
        raise AssertionError(f"Could not find byte total for label {label!r}")

    baseline = _row_bytes("baseline")
    matched = _row_bytes("matched-row")
    block_size = _row_bytes("block")

    assert matched > baseline, (
        f"matched-row ({matched}) must exceed baseline ({baseline})"
    )
    assert matched < block_size, (
        f"matched-row ({matched}) must be smaller than block ({block_size})"
    )


def test_full_response_projection_appears_in_output(capsys):
    mod = _load_script()
    mod.main(["--people", "100"])
    out = capsys.readouterr().out
    assert "Full-response" in out or "full-response" in out or "full_resp" in out or "GB" in out, (
        "Full-response arithmetic projection must be printed"
    )


def test_determinism_across_people_counts(capsys):
    """Two runs with the same --people value produce identical byte totals."""
    mod = _load_script()

    mod.main(["--people", "150"])
    out_a = capsys.readouterr().out

    mod.main(["--people", "150"])
    out_b = capsys.readouterr().out

    assert out_a == out_b, "measure_evidence_cost is not deterministic"
