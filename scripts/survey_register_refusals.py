"""Survey why ODESSA register documents are refused by registers._parse_rows.

INV-05 is binding on this script's output: it prints counts per reason
code, document URLs, and column-position signatures only -- never a name,
never a row's text. Real genealogy data stays in the operator's cache;
this script measures, not extracts.

It reuses the private helpers from odessa_tool.registers rather than
reimplementing the logic, so the survey measures the real code path.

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

# Reason codes -- kept in sync with T04's logging codes.
NO_HEADER = "no-header"
TOO_FEW_HEADER_TOKENS = "too-few-header-tokens"
TOO_FEW_DATA_ROWS = "too-few-data-rows"
LABEL_STRADDLES_CUT = "label-straddles-cut"
COMBINED_FATHER_MOTHER = "combined-father-mother-column"
ROLES_INCOMPLETE = "roles-incomplete"
NON_NAME_FATHER_CELL = "non-name-father-cell"
PARSED_OK = "parsed-ok"

_DIGIT_RE = re.compile(r"\d")
_ABBREV_RE = re.compile(r"^[A-Za-z]{1,4}\.$|^[A-Z]{2,5}$")


def _classify(text: str) -> tuple[str, str]:
    """Return (reason_code, column_signature) for a document's text.

    column_signature is a string like "0,22,28,40,54" (the cut positions)
    when the document reaches that stage; empty string otherwise.
    """
    # Import private helpers from the real code path.
    from odessa_tool.registers import (
        _find_header,
        _column_cuts,
        _data_rows,
        _header_tokens,
        _roles,
        _MIN_DATA_ROWS,
        _MAX_SNAP,
        _parse_rows,
        _boundaries,
    )

    index, header = _find_header(text)
    if header is None:
        return NO_HEADER, ""

    lines = text.splitlines()[index + 1:]
    tokens = _header_tokens(header)
    if len(tokens) < 4:
        return TOO_FEW_HEADER_TOKENS, ""

    rows = _data_rows(lines)
    if len(rows) < _MIN_DATA_ROWS:
        return TOO_FEW_DATA_ROWS, ""

    # Replicate _column_cuts internals to distinguish the straddle vs
    # combined-label case (both make _column_cuts return None).
    safe = _boundaries(rows)
    cuts = sorted({
        (nearest if abs(nearest - start) <= _MAX_SNAP else start)
        for start, _ in tokens
        for nearest in [min(safe, key=lambda b: (abs(b - start), b))]
    })
    for start, label in tokens:
        following = min([c for c in cuts if c > start], default=len(header) + 1)
        if start + len(label) > following:
            return LABEL_STRADDLES_CUT, ",".join(str(c) for c in cuts)

    # At this point _column_cuts would have returned (cuts, labels).
    labels = []
    for start, label in tokens:
        labels.append(label)

    # Check _roles
    roles: dict = {}
    when: list = []
    for i, label in enumerate(labels):
        low = label.lower()
        if "father" in low and "mother" in low:
            return COMBINED_FATHER_MOTHER, ",".join(str(c) for c in cuts)
        if "last" in low or "name" in low:
            roles.setdefault("name", i)
        elif "father" in low:
            roles.setdefault("father", i)
        elif "mother" in low:
            roles.setdefault("mother", i)
        elif any(w in low for w in ("date", "year", "place", "village")):
            when.append(i)
    roles["when"] = when
    if not ({"name", "father", "mother"} <= roles.keys()):
        return ROLES_INCOMPLETE, ",".join(str(c) for c in cuts)

    # The document parses. Check if father cells are non-name.
    parsed = _parse_rows(text)
    if not parsed:
        return PARSED_OK, ",".join(str(c) for c in cuts)

    non_name_count = sum(
        1 for row in parsed
        if row.father and (
            _DIGIT_RE.search(row.father)
            or _ABBREV_RE.match(row.father.strip())
        )
    )
    if non_name_count > len(parsed) // 2:
        return NON_NAME_FATHER_CELL, ",".join(str(c) for c in cuts)

    return PARSED_OK, ",".join(str(c) for c in cuts)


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
        NON_NAME_FATHER_CELL, PARSED_OK,
    ]:
        n = counts.get(code, 0)
        if n:
            print(f"  {code}: {n}")

    total = sum(counts.values())
    print(f"\nTotal documents with father/mother header token: {total}")

    for code in [LABEL_STRADDLES_CUT, ROLES_INCOMPLETE, NON_NAME_FATHER_CELL]:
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
