"""Byte-identical extraction regression guard (D-11).

This is the permanent CI half of proving "unchanged output" across the
memoization work in this phase: it pins ``extract_relatives`` output over
the synthetic ``tests/fixtures/`` corpus in a committed golden file, and
fails loudly rather than passing vacuously if that coverage ever drops to
zero. It proves less than the real corpus -- the before/after proof over
the private 243MB cache is the harness in plan 01-02, run locally against
the pre-phase commit, which is where PERF-01's "measured before and after
on the same document" is actually satisfied.
"""

from __future__ import annotations

import json

from scripts.extraction_snapshot import snapshot_extraction

from .conftest import FIXTURES_DIR, load_fixture

GOLDEN_PATH = FIXTURES_DIR / "extraction_golden.json"
GOLDEN_SUBJECTS = [
    ("document_family_group_sheet.txt", "Karl", "Stumpp"),
    ("document_german_narrative.txt", "Katharina", "Mustermann"),
]


def _generate() -> dict[str, str]:
    generated = {}
    for fixture_name, given, surname in GOLDEN_SUBJECTS:
        text = load_fixture(fixture_name)
        url = f"https://example.invalid/{fixture_name}"
        generated[f"{fixture_name}|{given}|{surname}"] = snapshot_extraction(
            text, given, surname, url
        )
    return generated


def test_extraction_output_matches_golden():
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    generated = _generate()
    for key, expected in golden.items():
        assert generated.get(key) == expected, f"extraction output changed for {key}"


def test_golden_coverage_is_not_vacuous():
    # A golden file that covered zero fixtures, or a fixture that quietly
    # stopped being generated, must fail here rather than reporting
    # agreement over nothing.
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    generated = _generate()
    assert set(golden) == set(generated)
    assert len(golden) == len(GOLDEN_SUBJECTS)
