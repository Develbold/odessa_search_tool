"""Measure the person-identity collision/merge rate of one export (M048/S03 T03).

Reads a ``<base>_people.csv`` written by
``odessa_tool.csv_export._write_people_csv`` and reports how often the
path-independent identity contract in ``odessa_tool.person_identity``
(D150) cannot tell two rows apart:

- ``people`` -- rows read (one row per exported person).
- ``unmatchable_people`` -- rows whose given name or surname is empty
  after INV-02 normalization.  They are deliberately excluded from every
  key grouping below: D-08 says a key missing either name part must
  never be used for identity matching, so counting such rows as a
  collision would manufacture a false merge.
- ``distinct_name_keys`` -- distinct INV-02 ``(given, surname)`` keys
  among matchable rows.
- ``name_collisions`` / ``name_collision_rate`` -- name keys shared by
  more than one person, and that count over ``distinct_name_keys``.
- ``distinct_identity_keys`` -- distinct full identity keys (name plus
  the canonical birth/death data) among matchable rows.
- ``identity_collisions`` / ``identity_collision_rate`` -- full identity
  keys shared by more than one person ("residual collision": the two
  rows state the same name *and* the same birth/death data, or state no
  birth/death data at all), and that count over
  ``distinct_identity_keys``.  These are the duplicates INV-02 leaves
  for a human to merge; the contract never guesses a split.
- ``merged_person_ids`` / ``merged_person_rate`` -- distinct person ids
  that share their stable id with at least one other person.  A
  ``k``-person group contributes ``k``, not ``k - 1``, so this counts
  *people involved*, not collision groups; the rate is over matchable
  people.  (``identity_collisions`` counts groups, this counts people --
  the two numbers answer different questions.)

The report is **name-free** (INV-05): it prints counts and exact ``x/y``
rates only, never a name, a place, a person id, an input path or a
timestamp.  It is deterministic: two runs over the same CSV are
byte-identical, and shuffling the CSV's row order does not change a
single count.  It is offline (stdlib csv + the pure person_identity
derivation; no network, no cache).

Usage::

    python scripts/measure_person_identity.py odessa_results/MusterWoltdamm_Lydia_people.csv

Exit codes: 0 = report written; 2 = unusable input (missing file, or a
CSV without the required columns).  Diagnostics go to stderr only, so
stdout stays the name-free report.
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path

# Run directly (``python scripts/measure_person_identity.py ...``) or via
# an editable install -- the repo's other measurement scripts do the same.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from odessa_tool.person_identity import identity_key  # noqa: E402

#: The columns this census needs from ``<base>_people.csv``.  Extra
#: columns (father, spouses, notes, ...) are ignored; a missing one is a
#: hard error rather than a silently blank datum.
REQUIRED_COLUMNS = (
    "id",
    "given_name",
    "surname",
    "birth_year",
    "birth_place",
    "death_year",
    "death_place",
)


def _cell(row: Mapping[str, str], column: str) -> str:
    """One CSV cell as a stripped string (``None``/absent -> ``""``)."""
    return (row.get(column) or "").strip()


def _person_id(row: Mapping[str, str], position: int) -> str:
    """The row's id, with a deterministic fallback for a blank cell.

    A blank id should not happen in a real export, but two blank ids must
    not silently collapse into "one person" for the merge count either.
    The fallback is positional, so the same file always yields the same
    grouping.
    """
    return _cell(row, "id") or f"row-{position}"


def census(rows: Iterable[Mapping[str, str]]) -> dict[str, int]:
    """Count name keys, identity keys, and the merges they imply.

    Pure: depends only on the rows (``csv.DictReader`` yields mappings),
    never on file order for any count -- every grouping is a set of
    person ids under a content key.
    """
    total_people = 0
    matchable_people = 0
    unmatchable_people = 0
    name_groups: dict[tuple[str, str], set[str]] = defaultdict(set)
    identity_groups: dict[str, set[str]] = defaultdict(set)

    for position, row in enumerate(rows, start=1):
        total_people += 1
        person_id = _person_id(row, position)
        key = identity_key(
            _cell(row, "given_name"),
            _cell(row, "surname"),
            birth_year=_cell(row, "birth_year") or None,
            birth_place=_cell(row, "birth_place") or None,
            death_year=_cell(row, "death_year") or None,
            death_place=_cell(row, "death_place") or None,
        )
        if not key.is_matchable:
            unmatchable_people += 1
            continue
        matchable_people += 1
        name_groups[key.name_key].add(person_id)
        identity_groups[key.stable_id].add(person_id)

    name_collisions = sum(1 for ids in name_groups.values() if len(ids) > 1)
    identity_collisions = sum(
        1 for ids in identity_groups.values() if len(ids) > 1
    )
    merged_person_ids = sum(
        len(ids) for ids in identity_groups.values() if len(ids) > 1
    )

    return {
        "people": total_people,
        "unmatchable_people": unmatchable_people,
        "distinct_name_keys": len(name_groups),
        "name_collisions": name_collisions,
        "distinct_identity_keys": len(identity_groups),
        "identity_collisions": identity_collisions,
        "merged_person_ids": merged_person_ids,
        # Denominators kept beside the counts so the rates are inspectable
        # and never a rounded, machine-specific float.
        "matchable_people": matchable_people,
    }


def _rate(numerator: int, denominator: int) -> str:
    """An exact ``x/y`` rate (``0/0`` for an empty corpus, never 0.0)."""
    return f"{numerator}/{denominator}"


def render_census(counts: Mapping[str, int]) -> str:
    """The fixed-order, name-free report text (deterministic by construction)."""
    return "\n".join(
        (
            f"people: {counts['people']}",
            f"unmatchable_people: {counts['unmatchable_people']}",
            f"distinct_name_keys: {counts['distinct_name_keys']}",
            f"name_collisions: {counts['name_collisions']}",
            "name_collision_rate: "
            + _rate(counts["name_collisions"], counts["distinct_name_keys"]),
            f"distinct_identity_keys: {counts['distinct_identity_keys']}",
            f"identity_collisions: {counts['identity_collisions']}",
            "identity_collision_rate: "
            + _rate(
                counts["identity_collisions"], counts["distinct_identity_keys"]
            ),
            f"merged_person_ids: {counts['merged_person_ids']}",
            "merged_person_rate: "
            + _rate(counts["merged_person_ids"], counts["matchable_people"]),
        )
    ) + "\n"


def _missing_columns(fieldnames: list[str] | None) -> list[str]:
    present = set(fieldnames or ())
    return [column for column in REQUIRED_COLUMNS if column not in present]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Name-free person-identity collision/merge census for a "
            "<base>_people.csv export (offline, deterministic)."
        )
    )
    parser.add_argument("people_csv", type=Path, help="path to <base>_people.csv")
    args = parser.parse_args(argv)

    path: Path = args.people_csv
    if not path.is_file():
        # stderr only: the report surface (stdout) stays name/path-free.
        print("error: people CSV not found", file=sys.stderr)
        return 2

    # utf-8-sig tolerates a spreadsheet-added BOM and is identical to
    # utf-8 for the exporter's own output.
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = _missing_columns(reader.fieldnames)
        if missing:
            print(
                "error: people CSV is missing required columns: "
                + ", ".join(missing),
                file=sys.stderr,
            )
            return 2
        counts = census(reader)

    sys.stdout.write(render_census(counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
