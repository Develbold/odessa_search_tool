"""Duplicate ``stable_id`` census for a review export (M068/S01 T01).

M068 stops the *parent-pair* identity split from minting a new person for a
difference that exists only at node level (D215).  Before that change, one
child read from one sheet row could be minted several times because the
resolved duplicate parent *nodes* differed even though the recorded parent
*statements* did not.  The measured shape on the operator export is the
milestone's baseline, and this script is the instrument that reproduces it
from an export alone -- no crawl, no cache, no network:

* **263 duplicate ``stable_id`` clusters** (335 excess nodes),
* of which **150** differ only in parent set, **39** are nested,
  **6** state the same (non-empty) parent set, and **67** have a member
  with no recorded parent data at all.

The script reads a ``<base>_people.csv`` + ``<base>_relationships.csv``
export pair (the ``csv_export`` output, review export), re-derives each
matchable row's identity with :mod:`odessa_tool.person_identity`, groups the
rows by ``stable_id``, and reports -- name-free:

* the row and matchability counts,
* ``distinct_stable_ids``: how many distinct identities the export carries,
* ``duplicate_stable_id_clusters``: ``stable_id`` groups with two or more
  rows (a group of one is not a cluster),
* ``duplicate_nodes``: the rows that sit in such a cluster (``sum(size)``),
* ``excess_nodes``: the surplus nodes the duplicate grouping creates,
  ``sum(size - 1)`` -- i.e. how many rows a merge would have to collapse,
* one line per attribution bucket, and
* ``unusable_relationship_edges``: parent edges that cannot contribute a
  comparable parent set.

Definitions, stated so the counts are reproducible:

* **stable id** -- ``person_identity.identity_key(...).stable_id`` over the
  exported ``given_name``/``surname``/``birth_year``/``birth_place``/
  ``death_year``/``death_place`` cells.  It is the full birth-death identity
  digest, derived from content only (never from a ``P<n>`` handle), so row
  order and discovery order cannot change a count.
* **matchable** -- D-08: a row missing either name part is *unmatchable* and
  excluded from every cluster (two rows sharing only a surname are not one
  person).  These rows are still counted in ``unmatchable_people``.
* **parent set** -- the ``parent-child`` edges in the relationships CSV
  (``person_a`` is the parent), resolved to the parent's INV-02
  ``(given, surname)`` **name key**.  Parent *names* are compared rather
  than node ids: the D215 decision compares parent statements, so two
  duplicate parent nodes carrying one name are one parent, never two
  (INV-02).  Spouse/sibling/self edges, blank endpoints and duplicate edges
  are dropped; an edge whose parent or child is absent from the people CSV,
  or whose parent is unmatchable, is counted as *unusable*.
* **attribution** -- every cluster lands in exactly one bucket, in this
  fixed precedence (it is exhaustive, so the buckets partition the
  clusters):

  1. ``parent_set_missing`` -- any member has an empty parent set;
  2. ``parent_set_same`` -- all member parent sets are equal (non-empty);
  3. ``parent_set_nested`` -- one non-empty set is a strict subset of
     another;
  4. ``parent_set_different`` -- otherwise (all non-empty, differing and
     incomparable).

INV-02: comparison is exact on the derived name key -- no edit distance,
no phonetic key, no similarity score, ever.

INV-05: the printed surface is counts and fixed bucket names only -- never
a name, a place, a person id, an input path or a timestamp -- so a record
can be pasted into a tracked file.  The script is offline (stdlib ``csv``
plus the pure identity derivation) and deterministic: two runs over the
same export print identical bytes, and row order does not change a count.
Diagnostics (a missing file, a CSV without the required columns) go to
stderr only, so stdout stays the name-free report.

Usage::

    python3 scripts/measure_duplicate_stable_id_census.py \
        --people odessa_results/<base>_people.csv \
        --relationships odessa_results/<base>_relationships.csv
    python3 scripts/measure_duplicate_stable_id_census.py --people ... \
        --relationships ... --json

Exit codes: 0 = census recorded; 2 = unusable input (missing file or a CSV
without the required columns).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

# Run directly (``python scripts/measure_duplicate_stable_id_census.py``) or
# via an editable install -- the repo's other measurement scripts do the same.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from odessa_tool.normalization import VariantTable, load_variant_table  # noqa: E402
from odessa_tool.person_identity import (  # noqa: E402
    PersonIdentityKey,
    identity_key,
)

#: Columns the census needs from ``<base>_people.csv``.  Extra columns
#: (father, mother, spouses, notes, ...) are ignored: the parents used here
#: come from the relationships CSV so the census sees every recorded edge.
REQUIRED_PEOPLE_COLUMNS = (
    "id",
    "given_name",
    "surname",
    "birth_year",
    "birth_place",
    "death_year",
    "death_place",
)

#: Columns the census needs from ``<base>_relationships.csv``.
REQUIRED_RELATIONSHIP_COLUMNS = (
    "person_a_id",
    "relation_type",
    "person_b_id",
)

#: Attribution buckets, in report order.  Fixed strings (never a source's
#: wording) so the printed record is name-free and comparable run to run.
PARENT_SET_DIFFERENT = "parent_set_different"
PARENT_SET_NESTED = "parent_set_nested"
PARENT_SET_SAME = "parent_set_same"
PARENT_SET_MISSING = "parent_set_missing"
ATTRIBUTIONS = (
    PARENT_SET_DIFFERENT,
    PARENT_SET_NESTED,
    PARENT_SET_SAME,
    PARENT_SET_MISSING,
)

#: The relationship type whose ``person_a`` is the parent (models.py).
_PARENT_CHILD = "parent-child"


@dataclass(frozen=True)
class PersonRecord:
    """One exported person, reduced to the census's comparison surface."""

    person_id: str
    identity: PersonIdentityKey
    parents: frozenset[tuple[str, str]] = frozenset()

    @property
    def stable_id(self) -> str:
        """The full birth-death identity digest (the grouping key)."""
        return self.identity.stable_id

    @property
    def name_key(self) -> tuple[str, str]:
        """The INV-02 ``(given, surname)`` key used as the parent statement."""
        return self.identity.name_key

    @property
    def is_matchable(self) -> bool:
        """D-08: both name parts are present, so the row may be matched."""
        return self.identity.is_matchable


@dataclass(frozen=True)
class Census:
    """The name-free duplicate-``stable_id`` census for one export pair.

    Every count is derived from the export's content; none is a constant.
    ``distinct_stable_ids`` and every cluster count are over *matchable*
    rows only (D-08); ``people``/``unmatchable_people`` cover the whole
    export so a row cannot disappear from the accounting.
    ``clusters_by_attribution`` always carries every :data:`ATTRIBUTIONS`
    key, with zero for a bucket the export does not exhibit, so the report
    shape is stable.
    """

    people: int
    matchable_people: int
    unmatchable_people: int
    distinct_stable_ids: int
    duplicate_stable_id_clusters: int
    duplicate_nodes: int
    excess_nodes: int
    clusters_by_attribution: dict[str, int]
    unusable_relationship_edges: int


def _cell(row: Mapping[str, str], column: str) -> str:
    """One CSV cell as a stripped string (``None``/absent -> ``""``)."""
    return (row.get(column) or "").strip()


def _person_id(row: Mapping[str, str], position: int) -> str:
    """The row's id, with a deterministic fallback for a blank cell.

    An export should never carry a blank id, but two blank ids must not
    silently collapse into "one person" either.  The fallback is
    positional, so the same file always yields the same grouping.
    """
    return _cell(row, "id") or f"row-{position}"


def build_people(
    rows: Iterable[Mapping[str, str]],
    variant_table: VariantTable | None = None,
) -> list[PersonRecord]:
    """Project the people CSV rows onto :class:`PersonRecord`.

    Pure: depends only on the rows plus the shipped (memoized) variant
    table.  Parent edges are attached later by :func:`census`.
    """
    table = load_variant_table() if variant_table is None else variant_table
    records: list[PersonRecord] = []
    for position, row in enumerate(rows, start=1):
        records.append(
            PersonRecord(
                person_id=_person_id(row, position),
                identity=identity_key(
                    _cell(row, "given_name"),
                    _cell(row, "surname"),
                    birth_year=_cell(row, "birth_year") or None,
                    birth_place=_cell(row, "birth_place") or None,
                    death_year=_cell(row, "death_year") or None,
                    death_place=_cell(row, "death_place") or None,
                    variant_table=table,
                ),
            )
        )
    return records


def parent_edges(rows: Iterable[Mapping[str, str]]) -> list[tuple[str, str]]:
    """The ``(parent_id, child_id)`` pairs recorded by the relationships CSV.

    Only ``parent-child`` edges count; spouse/sibling edges carry no parent
    column.  Self-edges and blank endpoints are dropped (they can never be
    a parent column), as are duplicates -- the graph's edges are a
    multigraph per document, but the census asks whether the stated parent
    *names* differ, not how many documents said so.
    """
    edges: set[tuple[str, str]] = set()
    for row in rows:
        if _cell(row, "relation_type") != _PARENT_CHILD:
            continue
        parent = _cell(row, "person_a_id")
        child = _cell(row, "person_b_id")
        if parent and child and parent != child:
            edges.add((parent, child))
    return sorted(edges)


def _attach_parents(
    people: list[PersonRecord],
    edges: Iterable[tuple[str, str]],
) -> tuple[list[PersonRecord], int]:
    """Return the people with parent name keys attached, plus unusable edges.

    An edge whose parent is not in the people CSV (or whose parent name is
    unmatchable under D-08) cannot contribute a comparable parent set; it is
    counted as an unusable-edge diagnostic rather than silently widening or
    narrowing a parent set.
    """
    by_id = {person.person_id: person for person in people}
    parent_keys: dict[str, set[tuple[str, str]]] = defaultdict(set)
    unusable = 0
    for parent_id, child_id in edges:
        parent = by_id.get(parent_id)
        child = by_id.get(child_id)
        if child is None or parent is None or not parent.is_matchable:
            unusable += 1
            continue
        parent_keys[child_id].add(parent.name_key)
    attached = [
        PersonRecord(
            person_id=person.person_id,
            identity=person.identity,
            parents=frozenset(parent_keys.get(person.person_id, ())),
        )
        for person in people
    ]
    return attached, unusable


def _cluster_attribution(records: list[PersonRecord]) -> str:
    """Classify one duplicate-``stable_id`` cluster's parent sets.

    Precedence is deliberate, fixed and exhaustive, so every cluster lands
    in exactly one bucket.  A member with no recorded parent data dominates:
    the cluster cannot be attributed to a parent-set *difference* when one
    side states nothing.  Otherwise equal non-empty sets are "same", a
    strict subset relation is "nested", and anything left (all non-empty,
    differing and incomparable) is "different".

    Parents are compared by INV-02 name key, so two duplicate parent nodes
    carrying the same name compare equal -- never "different" (D215).
    """
    parent_sets = [record.parents for record in records]
    if any(not parent_set for parent_set in parent_sets):
        return PARENT_SET_MISSING
    distinct = set(parent_sets)
    if len(distinct) == 1:
        return PARENT_SET_SAME
    for left in distinct:
        for right in distinct:
            if left < right:
                return PARENT_SET_NESTED
    return PARENT_SET_DIFFERENT


def census(
    people_rows: Iterable[Mapping[str, str]],
    relationship_rows: Iterable[Mapping[str, str]],
    variant_table: VariantTable | None = None,
) -> Census:
    """Count duplicate ``stable_id`` clusters and attribute each by parent set.

    Pure: the result depends only on the two row streams (plus the shipped
    variant table).  Row order changes nothing -- every grouping is keyed on
    content and every bucket count is an integer sum.
    """
    people = build_people(people_rows, variant_table)
    attached, unusable_edges = _attach_parents(
        people, parent_edges(relationship_rows),
    )

    matchable = [person for person in attached if person.is_matchable]
    groups: dict[str, list[PersonRecord]] = defaultdict(list)
    for person in matchable:
        groups[person.stable_id].append(person)

    duplicate_stable_id_clusters = 0
    duplicate_nodes = 0
    excess_nodes = 0
    clusters_by_attribution = {bucket: 0 for bucket in ATTRIBUTIONS}

    for stable_id in sorted(groups):
        members = groups[stable_id]
        if len(members) < 2:
            continue
        duplicate_stable_id_clusters += 1
        duplicate_nodes += len(members)
        excess_nodes += len(members) - 1
        clusters_by_attribution[_cluster_attribution(members)] += 1

    return Census(
        people=len(attached),
        matchable_people=len(matchable),
        unmatchable_people=len(attached) - len(matchable),
        distinct_stable_ids=len(groups),
        duplicate_stable_id_clusters=duplicate_stable_id_clusters,
        duplicate_nodes=duplicate_nodes,
        excess_nodes=excess_nodes,
        clusters_by_attribution=clusters_by_attribution,
        unusable_relationship_edges=unusable_edges,
    )


def render_census(result: Census) -> str:
    """The fixed-order, name-free report text (deterministic by construction)."""
    lines = [
        f"people: {result.people}",
        f"matchable_people: {result.matchable_people}",
        f"unmatchable_people: {result.unmatchable_people}",
        f"distinct_stable_ids: {result.distinct_stable_ids}",
        (
            "duplicate_stable_id_clusters: "
            f"{result.duplicate_stable_id_clusters}"
        ),
        f"duplicate_nodes: {result.duplicate_nodes}",
        f"excess_nodes: {result.excess_nodes}",
    ]
    for bucket in ATTRIBUTIONS:
        lines.append(
            f"{bucket}_clusters: {result.clusters_by_attribution[bucket]}"
        )
    lines.append(
        f"unusable_relationship_edges: {result.unusable_relationship_edges}"
    )
    return "\n".join(lines) + "\n"


def render_json(result: Census) -> str:
    """The same census as deterministic JSON (fixed key order via sort)."""
    return json.dumps(asdict(result), sort_keys=True, ensure_ascii=False) + "\n"


def _missing_columns(
    fieldnames: list[str] | None, required: tuple[str, ...],
) -> list[str]:
    present = set(fieldnames or ())
    return [column for column in required if column not in present]


def _read_csv(path: Path, required: tuple[str, ...]) -> list[dict[str, str]] | None:
    """Read one CSV, returning ``None`` (after a stderr diagnostic) on failure.

    Only the file's usability is reported -- never its path, its rows or a
    name -- so a failure still leaves stdout name-free (INV-05).
    """
    if not path.is_file():
        print("error: input CSV not found", file=sys.stderr)
        return None
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = _missing_columns(reader.fieldnames, required)
        if missing:
            print(
                "error: CSV is missing required columns: " + ", ".join(missing),
                file=sys.stderr,
            )
            return None
        return list(reader)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Name-free duplicate stable_id census over a "
            "<base>_people.csv + <base>_relationships.csv export pair, with "
            "parent-set attribution (offline, deterministic)."
        )
    )
    parser.add_argument(
        "--people",
        type=Path,
        help="path to <base>_people.csv",
    )
    parser.add_argument(
        "--relationships",
        type=Path,
        help="path to <base>_relationships.csv",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print the census as deterministic JSON instead of the report",
    )
    args = parser.parse_args(argv)

    if args.people is None or args.relationships is None:
        print(
            "error: the census needs both --people and --relationships",
            file=sys.stderr,
        )
        return 2

    people_rows = _read_csv(args.people, REQUIRED_PEOPLE_COLUMNS)
    if people_rows is None:
        return 2
    relationship_rows = _read_csv(
        args.relationships, REQUIRED_RELATIONSHIP_COLUMNS,
    )
    if relationship_rows is None:
        return 2

    result = census(people_rows, relationship_rows)
    sys.stdout.write(render_json(result) if args.json else render_census(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
