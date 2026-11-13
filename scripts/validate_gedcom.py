"""Command-line surface for the read-only GEDCOM validator (M052/S04).

``odessa_tool.gedcom_validate`` is the acceptance check for the hand-rolled
writer: it reads an exported file back and reports structural breakage
(errors) and allowed-but-notable findings (warnings). This script is a thin
command-line wrapper over it -- it adds no validation rule of its own, so
the module and the CLI can never disagree about what "valid" means.

Usage::

    python scripts/validate_gedcom.py <file.ged> [<file2.ged> ...]
    python scripts/validate_gedcom.py --json <file.ged> [<file2.ged> ...]

Exit codes:

* ``0`` -- every file is ``ok`` (no errors);
* ``1`` -- at least one file has errors;
* ``2`` -- usage or IO error (a path that cannot be read, or no paths).

Read-only by construction: each file is opened once for reading by the
validator and never written, moved or repaired. A failing check names the
record and the reference and leaves the file byte-for-byte as it was (the
same boundary MEM046/the review audit honours).

The human report is one compact block per file::

    file.ged: ok (INDI=3 FAM=1 SOUR=1, unique _SID=3, duplicate _STID groups=0)
      error: duplicate_sid at @I2@: _SID P1 is not unique: shared by @I1@, @I2@
      warning: duplicate_stid at @I1@: _STID stid-x is shared by @I1@, @I2@

``--json`` prints the validator's report dicts as one JSON array (one entry
per file, ``path`` included) and nothing else on stdout, so a caller can
consume the report without parsing prose.

INV-05: this script embeds no personal data; GEDCOM paths arrive only as
runtime arguments.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Ensure the worktree source is found before an editable install that may
# point at another checkout (same preamble as scripts/compare_search_order.py).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool.gedcom_validate import validate_gedcom  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only structural validation of GEDCOM files. Reports "
            "INDI/FAM/SOUR counts, duplicate _SID errors, duplicate _STID "
            "warning groups and dangling references; never writes the file."
        ),
    )
    parser.add_argument(
        "paths",
        nargs="+",
        metavar="GEDCOM",
        help="one or more GEDCOM files to validate",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print the report dicts as a JSON array instead of a human report",
    )
    return parser


def _print_human(report: dict) -> None:
    counts = report["counts"]
    status = "ok" if report["ok"] else "FAIL"
    print(
        f"{report['path']}: {status} "
        f"(INDI={counts['indi']} FAM={counts['fam']} SOUR={counts['sour']}, "
        f"unique _SID={counts['unique_sid']}, "
        f"duplicate _STID groups={counts['duplicate_stid_groups']})"
    )
    for issue in report["errors"]:
        where = f" at {issue['record']}" if issue.get("record") else ""
        print(f"  error: {issue['code']}{where}: {issue['message']}")
    for issue in report["warnings"]:
        where = f" at {issue['record']}" if issue.get("record") else ""
        print(f"  warning: {issue['code']}{where}: {issue['message']}")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    reports: list[dict] = []
    for raw_path in args.paths:
        path = Path(raw_path)
        try:
            reports.append(validate_gedcom(path))
        except OSError as exc:
            # A missing/unreadable file is a caller error, not a finding
            # about the GEDCOM (see gedcom_validate's docstring), so it
            # gets the usage/IO exit code instead of the error code.
            print(f"{path}: cannot read: {exc}", file=sys.stderr)
            return 2

    if args.json:
        print(json.dumps(reports, indent=2, ensure_ascii=True))
    else:
        for report in reports:
            _print_human(report)

    return 0 if all(report["ok"] for report in reports) else 1


if __name__ == "__main__":
    raise SystemExit(main())
