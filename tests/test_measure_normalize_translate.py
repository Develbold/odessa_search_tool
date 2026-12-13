"""Offline battery for ``scripts/measure_normalize_translate.py`` (M090/S02 T03).

The script is the slice demo's measuring instrument: it must carry a verbatim
copy of the pre-rewrite pipeline, build a deterministic name-free load, prove
byte-identity against the real ``normalize_name``, and print only label+number
lines (no names, no paths, no timestamps -- INV-05).

These tests pin the pure logic (factor arithmetic, exit policy, load shape) and
one real end-to-end run of ``main`` at a small row count, so a regression in the
script's contract fails without depending on machine speed.
"""

from __future__ import annotations

import re

import pytest

from scripts import measure_normalize_translate as measure

_NAME_FREE_LINE = re.compile(r"[a-z_]+: [0-9]+(?:\.[0-9]+)?")
_ROW_SHAPE = re.compile(
    r"[0-9]{2} [A-Z][a-z]{2} [0-9]{4} +Surname[0-9]{5} +Given[0-9]{5}ä?"
    r" +Place[0-9]{3} +ev +Bl\. [0-9]{6} +ledig *"
)


# ---------------------------------------------------------------------------
# Speed-up factor arithmetic and its degenerate guards
# ---------------------------------------------------------------------------


def test_speedup_factor_is_old_over_new():
    assert measure._speedup_factor(2.0, 1.0) == 2.0
    assert measure._speedup_factor(0.6, 0.2) == pytest.approx(3.0)


def test_speedup_factor_degenerate_new_wall_is_one():
    assert measure._speedup_factor(1.0, 0.0) == 1.0
    assert measure._speedup_factor(1.0, -0.5) == 1.0


def test_speedup_factor_non_improving_is_clamped_to_one():
    # old <= new: the rewrite did not win, so report no fabricated factor.
    assert measure._speedup_factor(1.0, 1.0) == 1.0
    assert measure._speedup_factor(0.5, 1.0) == 1.0
    assert measure._speedup_factor(0.0, 0.0) == 1.0


# ---------------------------------------------------------------------------
# Exit policy: guard + real speed-up both required
# ---------------------------------------------------------------------------


def test_exit_code_requires_guard_and_speedup():
    assert measure._exit_code(True, 2.5) == 0
    assert measure._exit_code(False, 2.5) == 1
    assert measure._exit_code(True, 1.0) == 1
    assert measure._exit_code(True, 0.9) == 1


# ---------------------------------------------------------------------------
# The synthetic load
# ---------------------------------------------------------------------------


def test_build_load_is_deterministic_and_unique():
    first = measure._build_load(500, 90)
    second = measure._build_load(500, 90)
    assert first == second
    assert len(first) == 500
    # Every row carries its index, so no two rows are the same string and the
    # memo cannot collapse a timed pass into repeated hits.
    assert len(set(first)) == 500


def test_build_load_rows_are_the_profile_width_and_name_free():
    load = measure._build_load(400, 90)
    assert all(len(row) == 105 for row in load)
    for row in load:
        assert _ROW_SHAPE.fullmatch(row), row
        # Name-free: the only alphabetic tokens are the fixed field labels and
        # the month token; every name slot is a numbered synthetic token.
        assert "Given" in row and "Surname" in row
        assert not re.search(r"\b(?!Given|Surname|Place|Jan|Feb|Mar|Apr|May|"
                             r"Jun|Jul|Aug|Sep|Oct|Nov|Dec|ev|Bl|ledig)[A-Za-z]{3,}\b",
                             row), row


def test_build_load_has_a_deterministic_accented_fraction():
    load = measure._build_load(400, 90)
    accented = [row for row in load if not row.isascii()]
    # One in every _ACCENT_EVERY rows carries the non-ASCII exercise.
    assert len(accented) == 400 // measure._ACCENT_EVERY
    assert all("ä" in row for row in accented)


def test_build_load_seed_changes_the_month_day_draws():
    assert measure._build_load(50, 1) != measure._build_load(50, 2)


# ---------------------------------------------------------------------------
# Byte-identity guard (the rewrite must not change an answer)
# ---------------------------------------------------------------------------


def test_reference_pipeline_matches_the_real_normalize_on_the_load():
    for row in measure._build_load(500, 90):
        assert measure.normalize_name(row) == measure._reference_normalize(row), row


# ---------------------------------------------------------------------------
# End-to-end: name-free numeric lines, exit 0 on the synthetic load
# ---------------------------------------------------------------------------


def test_main_prints_name_free_numeric_lines_and_exits_zero(capsys):
    rc = measure.main(["--rows", "8000", "--repeats", "2"])
    out = capsys.readouterr().out

    assert rc == 0, out
    lines = out.strip().splitlines()
    assert lines[0] == "measure: normalize_name_translate"
    assert len(lines) == 7, out
    for line in lines[1:]:
        assert _NAME_FREE_LINE.fullmatch(line), line

    # The guard line and the factor line carry the demo's evidence.
    assert "byte_identical_guard: 1" in out
    speedup = float(out.rsplit("speedup: ", 1)[1])
    assert speedup > 1.0

    # Name-free (INV-05): no synthetic token, field label, or path leaks.
    for leaked in ("Surname", "Given", "Place", "ledig", "scripts/", ".gsd/"):
        assert leaked not in out, leaked
    assert re.search(r"\d{4}-\d{2}-\d{2}", out) is None


def test_measure_record_fields_are_deterministic_across_runs():
    first = measure._measure(rows=300, seed=90, repeats=1)
    second = measure._measure(rows=300, seed=90, repeats=1)

    for key in ("rows", "accent_rows", "byte_identical"):
        assert first[key] == second[key], key
    assert first["rows"] == 300
    assert first["accent_rows"] == 300 // measure._ACCENT_EVERY
    assert first["byte_identical"] is True


def test_empty_load_is_an_honest_no_measurement():
    # No rows means no work: the factor degenerates to 1.0, so the exit
    # condition fails instead of reporting a fabricated speed-up.
    assert measure._build_load(0, 90) == []
    record = measure._measure(rows=0, repeats=1)
    assert record["rows"] == 0
    assert record["speedup"] == 1.0
    assert record["exit_code"] == 1
