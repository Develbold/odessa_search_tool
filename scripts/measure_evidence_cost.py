"""Measure the export-size cost of per-fact evidence at the ~46 000-individual
scale (docs/open_tasks.md section 4, R019, D030).

Three synthetic corpora are built and written to a temporary directory:

  baseline    -- no provenance at all (the pre-S05 state)
  matched-row -- each fact cites its matched register/sheet row (~80-100 chars)
  block       -- each fact cites the first 400 chars of the document block

Evidence strings are calibrated from real parser output: row.raw strings
come from _segment_family_group_sheets/_parse_family_group_sheet_block on
the inline sample sheet, and the block snippet is 400 chars from the same
block.  Modular variation (i % len(samples)) ensures determinism.

Usage:
  python scripts/measure_evidence_cost.py
  python scripts/measure_evidence_cost.py --people 2000
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

# Importable when run from the repo root (pip install -e .) or directly.
from odessa_tool.extraction import (
    _parse_family_group_sheet_block,
    _segment_family_group_sheets,
)
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource
from odessa_tool.normalization import load_variant_table

# The corpus anchors from docs/open_tasks.md section 4 and section 5/6:
#   ~46,000 individuals with birth/death/sex facts (MusterWoltdamm_Lydia.ged baseline)
#   median cached document: ~175 KB
#   largest cached document: 3.3 MB
#   full unfiltered export: 67 MB
_ANCHOR_N_PEOPLE = 46_000
_ANCHOR_MEDIAN_DOC_KB = 175
_ANCHOR_LARGEST_DOC_MB = 3.3
_ANCHOR_FULL_EXPORT_MB = 67

# Known-parseable family sheet used for evidence calibration.
# Same line format as test_crawl_family_linking.py / test_crawl_fact_sources_e2e.py.
_CALIBRATION_SHEET = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
    "                           Elise             3 Jun 1925 Waldheim\n"
)


def _collect_evidence_strings() -> tuple[list[str], list[str]]:
    """Return (row_strings, block_strings) from real parser output.

    row_strings: the raw line text from each PersonRow in the calibration sheet
    block_strings: the [:400] block snippet from the same block
    """
    blocks = _segment_family_group_sheets(_CALIBRATION_SHEET)
    row_strings: list[str] = []
    block_strings: list[str] = []

    for block_lines in blocks:
        sheet = _parse_family_group_sheet_block(block_lines)
        if sheet is None:
            continue
        block_text = "\n".join(block_lines)
        block_strings.append(block_text[:400])
        for row in (*sheet.husbands, *sheet.wives, *sheet.children):
            if row.raw:
                row_strings.append(row.raw)
        for row in (sheet.husband_father, sheet.husband_mother,
                    sheet.wife_father, sheet.wife_mother):
            if row is not None and row.raw:
                row_strings.append(row.raw)

    # Safety fallback: if the calibration sheet produced no results (should
    # not happen with the known-good text above), use hard-coded strings
    # whose lengths match the typical shape observed in real crawls.
    if not row_strings:
        row_strings = [
            "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942",
            "wife:      Brauer          Anna             3 Mar 1901 Tarutino",
        ]
    if not block_strings:
        block_strings = [(_CALIBRATION_SHEET * 4)[:400]]

    return row_strings, block_strings


def _build_corpus(
    n_people: int,
    row_samples: list[str],
    block_samples: list[str],
    evidence_mode: str,   # "none" | "matched_row" | "block"
) -> PersonGraph:
    """Build a deterministic synthetic PersonGraph of n_people individuals.

    Each person gets birth_year + birth_place + sex provenance; every second
    person (i % 2 == 0) also gets death_year.  Evidence strings cycle through
    the supplied samples with modular indexing -- no randomness anywhere.
    """
    variants = load_variant_table()
    graph = PersonGraph()
    url = "https://example.invalid/corpus_doc.txt"

    for i in range(n_people):
        given = f"Given{i:06d}"
        surname = f"Surname{i:06d}"
        person = graph.get_or_create_person(given, surname, variants, 0)

        birth_year = str(1850 + (i % 100))
        birth_place = f"Village{i % 50}"
        sex = "M" if i % 2 == 0 else "F"
        has_death = (i % 2 == 0)
        death_year = str(1920 + (i % 40)) if has_death else None

        fact_sources: dict[str, FactSource] | None = None
        if evidence_mode != "none":
            samples = row_samples if evidence_mode == "matched_row" else block_samples
            ev = samples[i % len(samples)]
            fact_sources = {
                "birth_year": FactSource(url, ev),
                "birth_place": FactSource(url, ev),
                "sex": FactSource(url, ev),
            }
            if has_death:
                fact_sources["death_year"] = FactSource(url, ev)

        attrs: dict = {
            "birth_year": birth_year,
            "birth_place": birth_place,
            "sex": sex,
        }
        if has_death:
            attrs["death_year"] = death_year

        graph.merge_person_attrs(person.id, fact_sources=fact_sources, **attrs)

    return graph


def _measure(n_people: int, row_samples: list[str], block_samples: list[str]) -> dict[str, int]:
    """Write three GEDCOMs to a temp dir and return {mode: file_bytes}."""
    results: dict[str, int] = {}
    with tempfile.TemporaryDirectory() as tmpdir:
        base = Path(tmpdir)
        for mode in ("none", "matched_row", "block"):
            graph = _build_corpus(n_people, row_samples, block_samples, mode)
            out = base / f"{mode}.ged"
            write_gedcom(graph, out)
            results[mode] = out.stat().st_size
    return results


def _fmt_bytes(b: int) -> str:
    return f"{b:>12,}"


def _fmt_mb(b: int) -> str:
    return f"{b / 1_048_576:>7.1f}"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Measure GEDCOM export-size cost of per-fact evidence (R019).",
    )
    parser.add_argument(
        "--people", type=int, default=_ANCHOR_N_PEOPLE,
        help=f"Number of synthetic individuals (default {_ANCHOR_N_PEOPLE})",
    )
    args = parser.parse_args(argv)
    n = args.people

    row_samples, block_samples = _collect_evidence_strings()

    print(f"Evidence calibration anchors:")
    print(f"  row_samples:   {len(row_samples)} strings, "
          f"lengths {sorted(len(s) for s in row_samples)}")
    print(f"  block_samples: {len(block_samples)} strings, "
          f"lengths {sorted(len(s) for s in block_samples)}")
    print()

    sizes = _measure(n, row_samples, block_samples)

    baseline = sizes["none"]
    matched = sizes["matched_row"]
    block = sizes["block"]

    def pct(x: int) -> str:
        return f"+{(x - baseline) / baseline * 100:.1f}%"

    print(f"Synthetic corpus: {n:,} individuals")
    print(f"  each person has birth_year + birth_place + sex provenance")
    print(f"  every 2nd person also has death_year provenance")
    print()
    header = f"{'Evidence corpus':<16}  {'Bytes':>12}  {'MB':>7}  {'Premium vs baseline':>20}"
    print(header)
    print("-" * len(header))
    print(f"{'baseline':<16}  {_fmt_bytes(baseline)}  {_fmt_mb(baseline)}  {'(reference)':>20}")
    print(f"{'matched-row':<16}  {_fmt_bytes(matched)}  {_fmt_mb(matched)}  {pct(matched):>20}")
    print(f"{'block':<16}  {_fmt_bytes(block)}  {_fmt_mb(block)}  {pct(block):>20}")
    print()

    # Full-response arithmetic projection (rejected; never materialized):
    # If each fact cited the full median document (175 KB) instead of just
    # its matched row, the export would grow by:
    #   ~46k people × 3 facts × 175 KB median = ~24 GB  (rejected)
    full_resp_gb = (_ANCHOR_N_PEOPLE * 3 * _ANCHOR_MEDIAN_DOC_KB) / (1024 * 1024)
    print(f"Full-response arithmetic projection (rejected -- never materialized):")
    print(f"  {_ANCHOR_N_PEOPLE:,} people × 3 facts × {_ANCHOR_MEDIAN_DOC_KB} KB median doc"
          f" ≈ {full_resp_gb:.1f} GB")
    print(f"  Decision: matched-row (row.raw or row.raw[:400]) chosen against "
          f"the measured {pct(matched)} premium.")
    print()
    print("Anchors used:")
    print(f"  ~{_ANCHOR_N_PEOPLE:,} individuals  (MusterWoltdamm_Lydia.ged baseline)")
    print(f"  {_ANCHOR_MEDIAN_DOC_KB} KB median cached document (docs/open_tasks.md §5)")
    print(f"  {_ANCHOR_LARGEST_DOC_MB} MB largest cached document")
    print(f"  {_ANCHOR_FULL_EXPORT_MB} MB full unfiltered export (baseline)")


if __name__ == "__main__":
    main()
