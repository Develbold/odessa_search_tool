"""Identity defect census over an ODESSA CSV export -- offline, read-only.

This is the measuring instrument for the M042 review-verdict work: every
later fix in the milestone claims a before/after number, and this script
produces that number from an existing export without touching the network,
the cache, or the export itself. It never opens a socket, never reads
``.odessa_cache``, and its only imports from the package are the parser's
own placeholder-marker constant. It reads two CSVs (the ``<base>_people.csv``
and ``<base>_relationships.csv`` written by ``odessa_tool.csv_export``) and,
optionally, a crawl run log (``search_log_*.txt``).

Counters
--------

1. ``sibling_pairs_without_shared_parent`` -- unique undirected sibling
   edges whose two endpoints *both* have at least one recorded parent and
   whose parent sets are disjoint. A sibling edge is minted by a register's
   co-children reading, so disjoint recorded parents means the edge bridges
   two families (a merged pair of same-named people). Printed as
   ``<bad> of <total sibling pairs>``.
2. ``name_birth_collisions`` -- groups of two or more distinct person ids
   sharing (casefolded given name, casefolded surname, birth year), plus the
   number of nodes in those groups and the sub-count
   ``identical_parent_set``: groups where every member has the same
   *non-empty* set of recorded parent ids (unambiguous duplicates). The CSV
   export carries ``birth_year`` only -- there is no full birth date column
   -- so the date component of the key is the stated birth year.
3. ``third_parent_rejections`` -- ``WARNING`` log lines carrying
   ``child already has N recorded parents``, the structural rejection
   printed by ``PersonGraph._topology_rejection``. Reported only when a run
   log is supplied; ``n/a`` otherwise.
4. ``duplicate_relationship_rows`` -- rows per canonical
   ``(person_a_id, person_b_id, type)`` key beyond the first, printed as
   ``<extra> extra rows over <pairs> duplicated pairs`` where ``pairs`` is
   the number of keys with more than one row. ``spouse``/``sibling`` are
   symmetric, so their endpoints are sorted for the key; ``parent-child``
   keeps its direction.
5. ``people_with_more_than_two_parents`` -- children with more than two
   distinct recorded parent ids (the state a rejected third parent was
   protecting, so it must stay zero). ``placeholder_surnames`` -- people
   rows whose surname cell is blank or one of ``extraction._NOT_A_NAME``
   (the same marker set the parser refuses to treat as a name).
   ``given_names_with_digits`` -- given-name cells containing a digit
   (a date or film number swept into a name field).
6. ``impossible_parent_child_gap`` -- parent-child rows where BOTH
   endpoints state a birth year and the parent's year is less than 12
   years before the child's (``sanity.MIN_PARENT_CHILD_GAP_YEARS``). This
   is the after-the-fact defect the S04 guard withholds when a child's
   birth date arrives from a later document: such an edge must not exist
   in a healthy export. Endpoints with no stated birth year never count
   (absence of evidence is not a contradiction).

INV-05
------

Output is counts and short aggregate lines only -- never a person name and
never an input path (an export filename itself carries the subject's name).
The script is deterministic: no timestamps, no set-iteration order, no
randomness, and two runs over the same inputs print byte-identical text.

Measured baseline -- Nov 2026 full operator export (2026-11), corpus
described without names per INV-05: one complete crawl of the Odessa site
whose CSV export held a few thousand people and roughly ten thousand
relationship rows.

| counter                                   | measured baseline          |
| ----------------------------------------- | -------------------------- |
| sibling_pairs_without_shared_parent        | 167 of 3,992 sibling pairs |
| name_birth_collisions                      | 91 collisions / 192 nodes  |
| name_birth_collisions.identical_parent_set | 3                          |
| third_parent_rejections                    | 662                        |
| duplicate_relationship_rows                | 893 extra over 702 pairs   |
| impossible_parent_child_gap                | added after the 2026-11 run; first measured run is the baseline |

The last four counters (``people_with_more_than_two_parents``,
``placeholder_surnames``, ``given_names_with_digits`` and
``impossible_parent_child_gap``) were added to the census after that
measurement and have no recorded baseline value; treat the first measured
run as their baseline.

Usage
-----

    python scripts/report_identity_defects.py \\
        --people odessa_results/<subject>_people.csv \\
        --relationships odessa_results/<subject>_relationships.csv
    python scripts/report_identity_defects.py --export-dir odessa_results
    python scripts/report_identity_defects.py --export-dir odessa_results \\
        --log odessa_results/search_log_20261101_120000.txt --with-baseline

Exit codes: 0 on a completed census, 2 on unusable/missing input (argparse
errors). The script never modifies its inputs and writes nothing to disk.

No export ships with the repository: ``odessa_results/`` is gitignored
operator state (INV-05), so the census always runs against an export
produced locally -- or against a synthetic export staged at the same
``<base>_people.csv`` / ``<base>_relationships.csv`` shape when the
operator corpus is absent (as in a fresh worktree).
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

# Ensure the worktree source is found before the editable install, which
# points to the main checkout and may be an older version (same pattern as
# scripts/compare_search_order.py).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool.extraction import _NOT_A_NAME  # noqa: E402  (path setup above)

# Symmetric edge types: (a, b) and (b, a) are the same relationship.
_SYMMETRIC_TYPES = frozenset({"spouse", "sibling"})

# The structural rejection emitted by PersonGraph._topology_rejection; the
# level prefix matters because the plan counts WARNING lines specifically.
_THIRD_PARENT_RE = re.compile(r"\bWARNING\b.*\bchild already has \d+ recorded parents")

# The plausible minimum parent/child birth-year gap (mirrors
# sanity.MIN_PARENT_CHILD_GAP_YEARS) -- kept as a local constant so the
# census stays a counts-only reader with no engine import beyond the
# placeholder marker.
_MIN_PARENT_CHILD_GAP_YEARS = 12
_YEAR_RE = re.compile(r"(\d{3,4})")

# The date label + numbers recorded in the module docstring, kept here so
# --with-baseline can print them for comparison in the same run.
_BASELINE_LABEL = "2026-11 full operator export"
_BASELINE_LINES = (
    "sibling_pairs_without_shared_parent: 167 of 3992",
    "name_birth_collisions: 91 (nodes: 192, identical_parent_set: 3)",
    "third_parent_rejections: 662",
    "duplicate_relationship_rows: 893 extra over 702 pairs",
)


# ---------------------------------------------------------------------------
# Input reading (tolerant: a missing column reads as "", a malformed row is
# counted and skipped rather than crashing the census)
# ---------------------------------------------------------------------------


def _read_rows(path: Path) -> tuple[list[dict[str, str]], int]:
    """Return (rows with a non-empty id, malformed row count).

    The id column is named ``id`` for people and ``person_a_id`` for
    relationships; callers key on the right column, so this helper only
    normalises whitespace and drops wholly blank lines.
    """
    rows: list[dict[str, str]] = []
    malformed = 0
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for raw in reader:
            cleaned = {
                (key or "").strip(): (value or "").strip()
                for key, value in raw.items()
                if key is not None
            }
            if not cleaned or not any(cleaned.values()):
                malformed += 1
                continue
            rows.append(cleaned)
    return rows, malformed


def read_people(path: Path) -> tuple[list[dict[str, str]], int]:
    """Return (rows carrying an id, malformed row count)."""
    rows, malformed = _read_rows(path)
    valid = [row for row in rows if row.get("id")]
    return valid, malformed + (len(rows) - len(valid))


def read_relationships(path: Path) -> tuple[list[dict[str, str]], int]:
    """Return (rows carrying both ids and a relation type, malformed count)."""
    rows, malformed = _read_rows(path)
    valid = [
        row
        for row in rows
        if row.get("person_a_id") and row.get("person_b_id") and row.get("relation_type")
    ]
    return valid, malformed + (len(rows) - len(valid))


# ---------------------------------------------------------------------------
# Census
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Census:
    people_rows: int
    relationship_rows: int
    malformed_people_rows: int
    malformed_relationship_rows: int
    sibling_pairs_total: int
    sibling_pairs_without_shared_parent: int
    name_birth_collisions: int
    name_birth_collision_nodes: int
    identical_parent_set: int
    third_parent_rejections: int | None
    duplicate_relationship_extra_rows: int
    duplicate_relationship_pairs: int
    people_with_more_than_two_parents: int
    placeholder_surnames: int
    given_names_with_digits: int
    impossible_parent_child_gap: int


def _parents_by_child(relationship_rows: list[dict[str, str]]) -> dict[str, set[str]]:
    """child id -> set of recorded parent ids, from parent-child rows.

    The relationships CSV is the complete edge list (``graph.relationships``
    yields every edge regardless of confidence), so it is the single source;
    the people CSV's father/mother columns are a confidence-gated summary.
    """
    parents: dict[str, set[str]] = defaultdict(set)
    for row in relationship_rows:
        if row.get("relation_type") != "parent-child":
            continue
        parent_id = row.get("person_a_id", "")
        child_id = row.get("person_b_id", "")
        if parent_id and child_id:
            parents[child_id].add(parent_id)
    return parents


def _sibling_pairs(relationship_rows: list[dict[str, str]]) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for row in relationship_rows:
        if row.get("relation_type") != "sibling":
            continue
        a, b = row.get("person_a_id", ""), row.get("person_b_id", "")
        if a and b and a != b:
            pairs.add(tuple(sorted((a, b))))
    return pairs


def _duplicate_relationship_rows(relationship_rows: list[dict[str, str]]) -> tuple[int, int]:
    """Return (extra rows beyond the first per key, keys with >1 row)."""
    counts: Counter[tuple[str, str, str]] = Counter()
    for row in relationship_rows:
        a, b = row.get("person_a_id", ""), row.get("person_b_id", "")
        rel_type = row.get("relation_type", "")
        if not a or not b or not rel_type:
            continue
        if rel_type in _SYMMETRIC_TYPES:
            a, b = sorted((a, b))
        counts[(a, b, rel_type)] += 1
    extra = sum(count - 1 for count in counts.values() if count > 1)
    duplicated_pairs = sum(1 for count in counts.values() if count > 1)
    return extra, duplicated_pairs


def _name_birth_collisions(
    people_rows: list[dict[str, str]],
    parents: dict[str, set[str]],
) -> tuple[int, int, int]:
    """Return (collisions, nodes in colliding groups, identical-parent groups)."""
    groups: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    for row in people_rows:
        person_id = row.get("id", "")
        given = row.get("given_name", "").strip().casefold()
        surname = row.get("surname", "").strip().casefold()
        birth_year = row.get("birth_year", "").strip()
        # A missing birth date is not a shared birth date: without it the
        # key would put every same-named person in one bucket.
        if not person_id or not given or not birth_year:
            continue
        groups[(given, surname, birth_year)].append(person_id)

    collisions = 0
    nodes = 0
    identical = 0
    for members in groups.values():
        distinct = sorted(set(members))
        if len(distinct) < 2:
            continue
        collisions += 1
        nodes += len(distinct)
        parent_sets = {frozenset(parents.get(person_id, ())) for person_id in distinct}
        if len(parent_sets) == 1 and next(iter(parent_sets)):
            identical += 1
    return collisions, nodes, identical


def _impossible_parent_child_gaps(
    people_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, str]],
) -> int:
    """Parent-child rows where both endpoints are dated and the parent was
    younger than the plausible minimum at the child's birth.

    The year is read with the same 3-4-digit run the engine's own
    ``_extract_year`` reads; a missing/unparseable year on either side is
    never evidence of a contradiction (both endpoints must be dated)."""
    birth_year: dict[str, int] = {}
    for row in people_rows:
        person_id = row.get("id", "")
        match = _YEAR_RE.search(row.get("birth_year", "") or "")
        if person_id and match:
            birth_year[person_id] = int(match.group(1))
    impossible = 0
    for row in relationship_rows:
        if row.get("relation_type") != "parent-child":
            continue
        parent_year = birth_year.get(row.get("person_a_id", ""))
        child_year = birth_year.get(row.get("person_b_id", ""))
        if parent_year is None or child_year is None:
            continue
        if child_year - parent_year < _MIN_PARENT_CHILD_GAP_YEARS:
            impossible += 1
    return impossible


def census(
    people_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, str]],
    malformed_people_rows: int = 0,
    malformed_relationship_rows: int = 0,
    log_text: str | None = None,
) -> Census:
    parents = _parents_by_child(relationship_rows)
    sibling_pairs = _sibling_pairs(relationship_rows)
    without_shared_parent = sum(
        1
        for a, b in sibling_pairs
        if parents.get(a)
        and parents.get(b)
        and parents[a].isdisjoint(parents[b])
    )
    collisions, collision_nodes, identical = _name_birth_collisions(people_rows, parents)
    extra_rows, duplicated_pairs = _duplicate_relationship_rows(relationship_rows)
    too_many_parents = sum(1 for members in parents.values() if len(members) > 2)
    placeholder_surnames = sum(
        1
        for row in people_rows
        if not row.get("surname", "").strip()
        or row.get("surname", "").strip().casefold() in _NOT_A_NAME
    )
    digits_in_given = sum(
        1 for row in people_rows if any(ch.isdigit() for ch in row.get("given_name", ""))
    )
    third_parent_rejections = None
    if log_text is not None:
        third_parent_rejections = sum(
            1 for line in log_text.splitlines() if _THIRD_PARENT_RE.search(line)
        )
    impossible_gap = _impossible_parent_child_gaps(people_rows, relationship_rows)
    return Census(
        people_rows=len([r for r in people_rows if r.get("id")]),
        relationship_rows=len(
            [
                r
                for r in relationship_rows
                if r.get("person_a_id") and r.get("person_b_id") and r.get("relation_type")
            ]
        ),
        malformed_people_rows=malformed_people_rows,
        malformed_relationship_rows=malformed_relationship_rows,
        sibling_pairs_total=len(sibling_pairs),
        sibling_pairs_without_shared_parent=without_shared_parent,
        name_birth_collisions=collisions,
        name_birth_collision_nodes=collision_nodes,
        identical_parent_set=identical,
        third_parent_rejections=third_parent_rejections,
        duplicate_relationship_extra_rows=extra_rows,
        duplicate_relationship_pairs=duplicated_pairs,
        people_with_more_than_two_parents=too_many_parents,
        placeholder_surnames=placeholder_surnames,
        given_names_with_digits=digits_in_given,
        impossible_parent_child_gap=impossible_gap,
    )


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def format_report(result: Census, with_baseline: bool = False) -> str:
    """Render the name-free, deterministic census text."""
    third_parent = (
        "n/a (no --log given)"
        if result.third_parent_rejections is None
        else str(result.third_parent_rejections)
    )
    lines = [
        "identity defect census -- offline, read-only",
        f"people_rows: {result.people_rows}",
        f"relationship_rows: {result.relationship_rows}",
        f"malformed_people_rows: {result.malformed_people_rows}",
        f"malformed_relationship_rows: {result.malformed_relationship_rows}",
        "sibling_pairs_without_shared_parent: "
        f"{result.sibling_pairs_without_shared_parent} of {result.sibling_pairs_total}",
        "name_birth_collisions: "
        f"{result.name_birth_collisions} "
        f"(nodes: {result.name_birth_collision_nodes}, "
        f"identical_parent_set: {result.identical_parent_set})",
        f"third_parent_rejections: {third_parent}",
        "duplicate_relationship_rows: "
        f"{result.duplicate_relationship_extra_rows} extra over "
        f"{result.duplicate_relationship_pairs} pairs",
        f"people_with_more_than_two_parents: {result.people_with_more_than_two_parents}",
        f"placeholder_surnames: {result.placeholder_surnames}",
        f"given_names_with_digits: {result.given_names_with_digits}",
        f"impossible_parent_child_gap: {result.impossible_parent_child_gap}",
        f"reference_baseline: {_BASELINE_LABEL} (numbers in the module docstring)",
    ]
    if with_baseline:
        lines.append(f"baseline ({_BASELINE_LABEL}):")
        lines.extend(f"  {line}" for line in _BASELINE_LINES)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _single_match(directory: Path, pattern: str) -> Path | None:
    matches = sorted(directory.glob(pattern))
    return matches[0] if len(matches) == 1 else None


def _discover_export_inputs(directory: Path) -> tuple[Path, Path, Path | None]:
    """Find the one export in ``directory``: (people, relationships, log)."""
    people = _single_match(directory, "*_people.csv")
    relationships = _single_match(directory, "*_relationships.csv")
    if people is None or relationships is None:
        raise ValueError(
            f"expected exactly one *_people.csv and one *_relationships.csv in {directory}"
        )
    logs = sorted(directory.glob("search_log_*.txt"))
    return people, relationships, logs[-1] if logs else None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Offline identity-defect census over an ODESSA CSV export "
            "(counts only; never prints names)."
        )
    )
    parser.add_argument(
        "--export-dir",
        type=Path,
        help="export directory; discovers <base>_people.csv, <base>_relationships.csv and the newest log",
    )
    parser.add_argument("--people", type=Path, help="<base>_people.csv")
    parser.add_argument("--relationships", type=Path, help="<base>_relationships.csv")
    parser.add_argument("--log", type=Path, help="crawl run log (search_log_*.txt)")
    parser.add_argument(
        "--with-baseline",
        action="store_true",
        help="also print the recorded Nov 2026 baseline numbers for comparison",
    )
    return parser


def _read_input(parser, reader, path: Path):
    """Run one CSV reader, turning an unreadable file into a usage error."""
    try:
        return reader(path)
    except (OSError, UnicodeDecodeError) as exc:
        parser.error(f"cannot read input file {path}: {exc}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    people_path = args.people
    relationships_path = args.relationships
    log_path = args.log

    if args.export_dir is not None:
        try:
            discovered_people, discovered_relationships, discovered_log = _discover_export_inputs(
                args.export_dir
            )
        except ValueError as exc:
            parser.error(str(exc))
        people_path = people_path or discovered_people
        relationships_path = relationships_path or discovered_relationships
        log_path = log_path or discovered_log

    if people_path is None or relationships_path is None:
        parser.error("give --people and --relationships, or --export-dir")
    for path in (people_path, relationships_path):
        if not path.is_file():
            parser.error(f"input file not found: {path}")

    people_rows, malformed_people = _read_input(parser, read_people, people_path)
    relationship_rows, malformed_relationships = _read_input(
        parser, read_relationships, relationships_path
    )
    log_text = None
    if log_path is not None:
        if not log_path.is_file():
            parser.error(f"log file not found: {log_path}")
        try:
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            parser.error(f"cannot read log file {log_path}: {exc}")

    result = census(
        people_rows,
        relationship_rows,
        malformed_people_rows=malformed_people,
        malformed_relationship_rows=malformed_relationships,
        log_text=log_text,
    )
    sys.stdout.write(format_report(result, with_baseline=args.with_baseline))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
