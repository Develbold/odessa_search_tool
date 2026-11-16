"""Survey why ODESSA register documents are refused by registers._parse_rows.

INV-05 is binding on this script's output: it prints counts per reason
code, document URLs, and column-position signatures only -- never a name,
never a row's text. Real genealogy data stays in the operator's cache;
this script measures, not extracts.

Every verdict comes from the runtime's own helpers
(``registers._refusal_reason`` for a refusal, ``registers._parse_rows`` for
the non-name-father-cell class, ``registers._column_cuts`` for the column
signature). The script must not re-derive role or straddle logic of its
own: a duplicated copy silently drifts from the parser (the column-0 name
fallback landed in ``_roles`` but not in this script, so documents the
runtime parses were still reported as roles-incomplete), and a drifted
histogram is worse than no histogram -- it names the wrong class as the
next fix.

Usage:
  python scripts/survey_register_refusals.py
  python scripts/survey_register_refusals.py --cache-dir /path/to/.odessa_cache
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

# Reason codes -- kept in sync with odessa_tool.registers' REFUSAL_* constants.
NO_HEADER = "no-header"
TOO_FEW_HEADER_TOKENS = "too-few-header-tokens"
TOO_FEW_DATA_ROWS = "too-few-data-rows"
LABEL_STRADDLES_CUT = "label-straddles-cut"
COMBINED_FATHER_MOTHER = "combined-father-mother-column"
ROLES_INCOMPLETE = "roles-incomplete"
KIND_UNDECIDABLE = "kind-undecidable"
KIND_DISAGREES = "kind-disagrees"
MULTI_SECTION = "multi-section"
NON_NAME_FATHER_CELL = "non-name-father-cell"
PARSED_OK = "parsed-ok"

_DIGIT_RE = re.compile(r"\d")
_ABBREV_RE = re.compile(r"^[A-Za-z]{1,4}\.$|^[A-Z]{2,5}$")


def _column_signature(text: str) -> str:
    """The cut positions ("0,22,28,40,54") when the document's columns were
    established, else an empty string.

    Diagnostic only: it lets a reader compare two documents of the same
    layout without printing a single row.
    """
    from odessa_tool.registers import _column_cuts, _data_rows, _find_header

    index, header = _find_header(text)
    if header is None:
        return ""
    established = _column_cuts(header, _data_rows(text.splitlines()[index + 1:]))
    if established is None:
        return ""
    cuts, _labels = established
    return ",".join(str(c) for c in cuts)


def _classify(text: str) -> tuple[str, str]:
    """Return (reason_code, column_signature) for a document's text.

    A refusal is exactly what the runtime's refusal scan reports; a document
    that parses is either ``parsed-ok`` or ``non-name-father-cell`` (rows
    parsed, but most Father cells are digit-bearing or dotted abbreviations,
    so no parent edge can be emitted for them). Nothing here re-implements
    the parser's decision.
    """
    from odessa_tool.registers import (
        _data_rows,
        _find_header,
        _header_tokens,
        _MIN_DATA_ROWS,
        _MIN_HEADER_TOKENS,
        _parse_rows,
        _refusal_reason,
    )

    index, header = _find_header(text)
    if header is None:
        return NO_HEADER, ""
    if len(_header_tokens(header)) < _MIN_HEADER_TOKENS:
        return TOO_FEW_HEADER_TOKENS, ""

    signature = _column_signature(text)
    # The refusal scan applies the kind, row-count, column and role checks in
    # the parser's own order and names the class it stopped on -- including
    # the kinds and the multi-section compilation.
    reason = _refusal_reason(text)
    if reason is not None:
        return reason, signature

    parsed = _parse_rows(text)
    if not parsed:
        # Rows are present (the refusal scan found none of its own reasons)
        # but none of them survived name/parent-column extraction. Report
        # parsed-ok: nothing was refused, there is simply nothing to emit.
        return PARSED_OK, signature

    non_name_count = sum(
        1 for row in parsed
        if row.father and (
            _DIGIT_RE.search(row.father)
            or _ABBREV_RE.match(row.father.strip())
        )
    )
    if non_name_count > len(parsed) // 2:
        return NON_NAME_FATHER_CELL, signature

    return PARSED_OK, signature


def survey(cache_dir: Path) -> None:
    from odessa_tool.cache_store import iter_entries

    entries = list(iter_entries(cache_dir))
    if not entries:
        print(f"No cache entries found in {cache_dir}", file=sys.stderr)
        return

    counts: Counter[str] = Counter()
    by_code: dict[str, list[str]] = {}

    for path, data in entries:
        if data is None:
            continue
        text = data.get("text", "")
        url = data.get("url", str(path.name))

        # Only classify documents that have at least a father/mother header
        # line somewhere -- search results and other non-register pages are
        # not our target.
        if "father" not in text.lower() or "mother" not in text.lower():
            continue

        code, sig = _classify(text)
        counts[code] += 1
        by_code.setdefault(code, []).append(f"{url} [{sig}]" if sig else url)

    print("Reason code histogram:")
    for code in [
        NO_HEADER, TOO_FEW_HEADER_TOKENS, TOO_FEW_DATA_ROWS,
        LABEL_STRADDLES_CUT, COMBINED_FATHER_MOTHER, ROLES_INCOMPLETE,
        KIND_UNDECIDABLE, KIND_DISAGREES, MULTI_SECTION,
        NON_NAME_FATHER_CELL, PARSED_OK,
    ]:
        n = counts.get(code, 0)
        if n:
            print(f"  {code}: {n}")

    total = sum(counts.values())
    print(f"\nTotal documents with father/mother header token: {total}")

    for code in [
        LABEL_STRADDLES_CUT, ROLES_INCOMPLETE, NON_NAME_FATHER_CELL,
        KIND_UNDECIDABLE, KIND_DISAGREES, MULTI_SECTION,
    ]:
        urls = by_code.get(code, [])
        if urls:
            print(f"\n{code} documents:")
            for u in urls:
                print(f"  {u}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Classify why ODESSA register documents are refused by "
            "registers._parse_rows. Prints counts and reason codes only -- "
            "never names or row text (INV-05)."
        )
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        help="Path to .odessa_cache directory (default: $ODESSA_CACHE_DIR or .odessa_cache)",
    )
    args = parser.parse_args(argv)

    import os
    cache_dir = Path(args.cache_dir) if args.cache_dir else Path(
        os.environ.get("ODESSA_CACHE_DIR", ".odessa_cache")
    )
    if not cache_dir.is_dir():
        print(f"Cache directory not found: {cache_dir}", file=sys.stderr)
        print("No cache reachable from this worktree -- skipping survey.", file=sys.stderr)
        sys.exit(0)

    survey(cache_dir)


if __name__ == "__main__":
    main()
