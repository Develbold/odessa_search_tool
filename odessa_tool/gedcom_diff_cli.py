"""Command-line surface for the semantic GEDCOM diff (``odessa_tool.gedcom_diff``).

Compare two GEDCOM exports of the same crawl and report what *actually*
changed -- added/removed/changed individuals and families -- keyed by the
stable ``_STID`` tag, so the ``P<n>``/``_SID`` renumbering that a plain text
diff reports as spurious changes is ignored.

Installed as the ``odessa-diff`` console command::

    odessa-diff before.ged after.ged
    odessa-diff --json before.ged after.ged
    odessa-diff --unified before.ged after.ged
    odessa-diff --exit-code before.ged after.ged

Exit codes:

* ``0`` -- no differences (or the default human-facing run, which always
  exits 0 so it can't trip a shell script by accident);
* ``1`` -- differences exist *and* ``--exit-code`` was passed (the
  ``git diff --exit-code`` convention);
* ``2`` -- usage or IO error (a path that cannot be read, or a GEDCOM file
  outside the grammar).

INV-05: this module embeds no personal data; GEDCOM paths arrive only as
runtime arguments, and the diff reports names that are already in those files.
"""

from __future__ import annotations

import argparse
import difflib
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .gedcom_diff import GedcomDiff, GedcomParseError, diff_gedcom


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Semantic diff between two GEDCOM exports: report added/removed/"
            "changed individuals and families, keyed by the stable _STID tag "
            "so renumbering noise is ignored."
        ),
    )
    parser.add_argument("before", metavar="BEFORE", help="the earlier GEDCOM file")
    parser.add_argument("after", metavar="AFTER", help="the later GEDCOM file")
    parser.add_argument(
        "--json",
        action="store_true",
        help="print the diff as JSON instead of a human report",
    )
    parser.add_argument(
        "--unified",
        action="store_true",
        help="print a plain line-level unified diff instead of the semantic report",
    )
    parser.add_argument(
        "--exit-code",
        action="store_true",
        help="exit 1 when the two files differ, 0 when identical",
    )
    return parser


def _render_field(field) -> str:
    if field.before is None:
        return f"{field.tag}: (added)"
    if field.after is None:
        return f"{field.tag}: (removed)"
    return f"{field.tag}: {', '.join(field.before)} -> {', '.join(field.after)}"


def _render_group(name: str, changes) -> list[str]:
    added = sum(1 for c in changes if c.kind == "added")
    removed = sum(1 for c in changes if c.kind == "removed")
    changed = sum(1 for c in changes if c.kind == "changed")
    lines = [f"{name}: added={added} removed={removed} changed={changed}"]
    for change in changes:
        if change.kind == "added":
            lines.append(f"  + {change.label}")
        elif change.kind == "removed":
            lines.append(f"  - {change.label}")
        else:
            lines.append(f"  ~ {change.label}")
            for field in change.fields:
                lines.append(f"      {_render_field(field)}")
    return lines


def _render_human(diff: GedcomDiff) -> str:
    lines = _render_group("INDI", diff.indis)
    lines += _render_group("FAM", diff.fams)
    return "\n".join(lines)


def _to_dict(diff: GedcomDiff) -> dict:
    return {
        "indis": [asdict(c) for c in diff.indis],
        "fams": [asdict(c) for c in diff.fams],
    }


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"{path}: cannot read: {exc}", file=sys.stderr)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    before_path = Path(args.before)
    after_path = Path(args.after)
    try:
        before_text = _read(before_path)
        after_text = _read(after_path)
    except OSError:
        return 2

    has_changes = False
    if args.unified:
        print("\n".join(difflib.unified_diff(
            before_text.splitlines(), after_text.splitlines(),
            fromfile=before_path.name, tofile=after_path.name, lineterm="",
        )))
        has_changes = before_text != after_text
    else:
        try:
            diff = diff_gedcom(before_text, after_text)
        except GedcomParseError as exc:
            # A malformed file is a caller-error, not a diff finding: report
            # it in the usage/IO class (exit 2). An unhandled traceback would
            # exit 1 -- indistinguishable from "differences exist" when the
            # caller passes --exit-code.
            print(f"malformed GEDCOM input: {exc}", file=sys.stderr)
            return 2
        has_changes = bool(diff.indis or diff.fams)
        if args.json:
            print(json.dumps(_to_dict(diff), indent=2, ensure_ascii=True))
        else:
            print(_render_human(diff))

    if args.exit_code and has_changes:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
