"""Fusion-risk census for a parent-insensitive identity key (M067/S01 T01).

M067 aligns ``PersonGraph``'s live identity key with the already-correct
``stable_person_id`` (name + birth year/place + death year/place).  Before
that change, a same-named person read twice from different registers can
sit on two nodes because the register's Father/Mother columns disagree --
either a genuine second person (register-only same-name siblings) or one
person whose parent cell shifted between documents.  A birth-death-only
key cannot tell those apart from parents alone, so it would:

* **fix** a *parent-cell shift* -- one person, same name and same
  birth/death data, different recorded parents -- by merging the two
  nodes, and
* **wrongly fuse** two *no-birth-data siblings* -- same name, no birth
  data on either side, different recorded parents -- because the only
  thing keeping them apart was the register parent column (INV-02).

This script is the measuring instrument for that boundary.  It reads a
``<base>_people.csv`` + ``<base>_relationships.csv`` export pair (the
``csv_export`` output) and reports, name-free:

* the number of same-named pairs,
* the **fusion set**: same-named pairs kept distinct ONLY by a recorded
  parent column -- no birth data on either side, different recorded
  parent names, and identical birth/death identity data (so the
  birth-death-only key would put both on one node), plus the people
  involved,
* the same-name split clusters bucketed by cause, in a fixed precedence:
  ``parent_cell_shift`` (option B fixes these), ``birth_year_variance``,
  ``place_variance``, ``no_birth_data_sibling`` (the fusion set),
  ``death_variance``, and ``unclassified`` (anything the four named
  causes do not explain -- reported, never silently dropped).

The census is a *pair* census and a *cluster* census at once: ``same_name_pairs``
counts every unordered pair of matchable people sharing the INV-02 name
key, while ``split_clusters`` counts the name-key groups with two or more
people.  A cluster with three people contributes three pairs but one
cluster.

Recorded corpus context (M067 roadmap): the pre-change Lydia Musterberg
export measures **28 same-name split clusters (61 nodes)**, and D211
records that **18 of those 28** share an identical ``stable_id``.  This
script is the instrument that partitions those 28 by cause; it does not
hard-code the corpus or its counts, so it stays valid for any export and
for the post-S03 re-run that must show zero wrongly-fused pairs.

Definitions, stated so the numbers are reproducible:

* **name key** -- ``normalization.person_identity_key(given, surname)``,
  the INV-02 exact key (normalization + the curated variant table, never
  edit distance).  A row missing either name part is *unmatchable* under
  D-08 and excluded from every group.
* **identity data** -- ``person_identity.identity_key`` over the exported
  birth/death cells.  Two rows ``stable_id``-equal have the same
  birth-death-only content, i.e. a birth-death-only key would fuse them.
* **recorded parents** -- the ``parent-child`` edges in the relationships
  CSV (``person_a`` is the parent), resolved to the parent's INV-02
  **name key**.  Parent *names* are compared rather than node ids because
  the register parent suffix itself is keyed on the parents' names; a
  duplicate parent node must not look like a different parent column.
* **parent-cell shift** -- identity data equal, parents differ, and at
  least one side states birth data.  The birth-death-only key merges
  these (S02's fix).
* **no-birth-data sibling** -- identity data equal, parents differ, and
  neither side states birth data.  These are the pairs the birth-death
  key would wrongly fuse (S03 preserves them).

Limitation, deliberate and documented: an export does not carry the
*provenance* of a parent edge, so the census measures parent-edge
disambiguation, not literally "the register's column".  For the names
this milestone targets the register parent column is the source of those
edges; the distinction is recorded here rather than guessed at in code.

INV-05: the printed surface is counts and fixed bucket names only -- never
a name, a place, a person id, an input path or a timestamp -- so a record
can be pasted into a tracked file.  The script is offline (stdlib csv plus
the pure identity derivation; no network, no cache) and deterministic: two
runs over the same export print identical bytes, and row order does not
change a count.

Usage::

    python scripts/measure_parent_suffix_fusion_risk.py \
        --people odessa_results/MusterWoltdamm_Lydia_people.csv \
        --relationships odessa_results/MusterWoltdamm_Lydia_relationships.csv
    python scripts/measure_parent_suffix_fusion_risk.py --people ... \
        --relationships ... --json

Exit codes: 0 = census recorded; 2 = unusable input (missing file, or a
CSV without the required columns).  Diagnostics go to stderr only, so
stdout stays the name-free report.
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

# Run directly (``python scripts/measure_parent_suffix_fusion_risk.py``) or
# via an editable install -- the repo's other measurement scripts do the same.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from odessa_tool.normalization import (  # noqa: E402
    VariantTable,
    load_variant_table,
)
from odessa_tool.person_identity import (  # noqa: E402
    PersonIdentityKey,
    identity_key,
)

#: Columns the census needs from ``<base>_people.csv``.  Extra columns
#: (father, mother, spouses, notes, ...) are ignored: the parents used
#: here come from the relationships CSV so the census sees every recorded
#: edge, not only the confidence-gated family summary.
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

#: Cluster causes, in report order.  Fixed strings (never a source's
#: wording) so the printed record is name-free and comparable run to run.
PARENT_CELL_SHIFT = "parent_cell_shift"
BIRTH_YEAR_VARIANCE = "birth_year_variance"
PLACE_VARIANCE = "place_variance"
NO_BIRTH_DATA_SIBLING = "no_birth_data_sibling"
DEATH_VARIANCE = "death_variance"
UNCLASSIFIED = "unclassified"
CAUSES = (
    PARENT_CELL_SHIFT,
    BIRTH_YEAR_VARIANCE,
    PLACE_VARIANCE,
    NO_BIRTH_DATA_SIBLING,
    DEATH_VARIANCE,
    UNCLASSIFIED,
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
    def name_key(self) -> tuple[str, str]:
        """The INV-02 ``(given, surname)`` key (D-08 checks it separately)."""
        return self.identity.name_key

    @property
    def is_matchable(self) -> bool:
        return self.identity.is_matchable

    @property
    def stable_id(self) -> str:
        """The full birth-death identity digest (option B's merge key)."""
        return self.identity.stable_id

    @property
    def has_birth_data(self) -> bool:
        """Does this person state a birth year or birth place at all?"""
        return (
            self.identity.birth_year is not None
            or self.identity.birth_place is not None
        )


@dataclass(frozen=True)
class Census:
    """The name-free fusion-risk census for one export pair.

    Every count is derived from the export's content; none is a constant.
    ``clusters_by_cause`` always carries every :data:`CAUSES` key, with
    zero for a cause the export does not exhibit, so the report shape is
    stable.
    """

    people: int
    matchable_people: int
    unmatchable_people: int
    distinct_name_keys: int
    same_name_groups: int
    same_name_pairs: int
    parent_only_pairs: int
    parent_cell_shift_pairs: int
    fusion_risk_pairs: int
    fusion_risk_people: int
    split_clusters: int
    clusters_by_cause: dict[str, int]
    unusable_relationship_edges: int

    @property
    def clusters_fixed_by_birth_death_only_key(self) -> int:
        """Parent-cell-shift clusters option B merges correctly (S02)."""
        return self.clusters_by_cause[PARENT_CELL_SHIFT]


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

    Only ``parent-child`` edges count; spouse/sibling edges carry no
    parent column.  Self-edges and blank endpoints are dropped (they can
    never be a parent column), as are duplicates -- the graph's edges are
    a multigraph per document, but the census asks whether the stated
    parent *names* differ, not how many documents said so.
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
    unmatchable under D-08) cannot contribute a comparable parent column;
    it is counted as an unusable-edge diagnostic rather than silently widening
    or narrowing a parent set.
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


def _pair_classification(
    left: PersonRecord, right: PersonRecord,
) -> str | None:
    """Bucket one same-named pair, or ``None`` if parents do not separate it.

    A pair is "parent-only" when the two records share a birth-death
    identity key (so option B would put them on one node) and their
    recorded parent name sets differ.  It is a parent-cell shift when at
    least one side states birth data, and a no-birth-data sibling (the
    fusion set) when neither does.
    """
    if left.parents == right.parents:
        return None
    if left.stable_id != right.stable_id:
        return None
    if not left.has_birth_data and not right.has_birth_data:
        return NO_BIRTH_DATA_SIBLING
    return PARENT_CELL_SHIFT


def _cluster_cause(records: list[PersonRecord]) -> str:
    """Classify one same-name cluster by the cause that separates it.

    Precedence is deliberate and fixed: a parent-only separation first
    (that is the milestone's subject), then birth year, birth place and
    death differences.  A cluster that none of those explain is
    ``unclassified`` rather than being forced into a named bucket -- the
    census reports what it sees.
    """
    parent_sets = {record.parents for record in records}
    identities = {record.stable_id for record in records}
    parents_differ = len(parent_sets) > 1
    identities_equal = len(identities) == 1
    if identities_equal and parents_differ:
        if all(not record.has_birth_data for record in records):
            return NO_BIRTH_DATA_SIBLING
        return PARENT_CELL_SHIFT
    birth_years = {
        record.identity.birth_year for record in records
    } - {None}
    if len(birth_years) > 1:
        return BIRTH_YEAR_VARIANCE
    birth_places = {
        record.identity.birth_place for record in records
    } - {None}
    if len(birth_places) > 1:
        return PLACE_VARIANCE
    death_data = {
        (record.identity.death_year, record.identity.death_place)
        for record in records
    }
    if len(death_data) > 1:
        return DEATH_VARIANCE
    return UNCLASSIFIED


def census(
    people_rows: Iterable[Mapping[str, str]],
    relationship_rows: Iterable[Mapping[str, str]],
    variant_table: VariantTable | None = None,
) -> Census:
    """Count same-named pairs, the fusion set, and split-cluster causes.

    Pure: the result depends only on the two row streams (plus the
    shipped variant table).  Row order changes nothing -- every grouping
    is a set keyed on content.
    """
    people = build_people(people_rows, variant_table)
    attached, unusable_edges = _attach_parents(people, parent_edges(relationship_rows))

    matchable = [person for person in attached if person.is_matchable]
    groups: dict[tuple[str, str], list[PersonRecord]] = defaultdict(list)
    for person in matchable:
        groups[person.name_key].append(person)

    same_name_groups = 0
    same_name_pairs = 0
    parent_only_pairs = 0
    parent_cell_shift_pairs = 0
    fusion_risk_pairs = 0
    fusion_risk_people: set[str] = set()
    clusters_by_cause = {cause: 0 for cause in CAUSES}

    for key in sorted(groups):
        members = groups[key]
        if len(members) < 2:
            continue
        same_name_groups += 1
        clusters_by_cause[_cluster_cause(members)] += 1
        for left_index, left in enumerate(members):
            for right in members[left_index + 1:]:
                same_name_pairs += 1
                cause = _pair_classification(left, right)
                if cause is None:
                    continue
                parent_only_pairs += 1
                if cause == NO_BIRTH_DATA_SIBLING:
                    fusion_risk_pairs += 1
                    fusion_risk_people.add(left.person_id)
                    fusion_risk_people.add(right.person_id)
                else:
                    parent_cell_shift_pairs += 1

    return Census(
        people=len(attached),
        matchable_people=len(matchable),
        unmatchable_people=len(attached) - len(matchable),
        distinct_name_keys=len(groups),
        same_name_groups=same_name_groups,
        same_name_pairs=same_name_pairs,
        parent_only_pairs=parent_only_pairs,
        parent_cell_shift_pairs=parent_cell_shift_pairs,
        fusion_risk_pairs=fusion_risk_pairs,
        fusion_risk_people=len(fusion_risk_people),
        split_clusters=same_name_groups,
        clusters_by_cause=clusters_by_cause,
        unusable_relationship_edges=unusable_edges,
    )


def render_census(result: Census) -> str:
    """The fixed-order, name-free report text (deterministic by construction)."""
    lines = [
        f"people: {result.people}",
        f"matchable_people: {result.matchable_people}",
        f"unmatchable_people: {result.unmatchable_people}",
        f"distinct_name_keys: {result.distinct_name_keys}",
        f"same_name_groups: {result.same_name_groups}",
        f"same_name_pairs: {result.same_name_pairs}",
        f"parent_only_pairs: {result.parent_only_pairs}",
        f"parent_cell_shift_pairs: {result.parent_cell_shift_pairs}",
        f"fusion_risk_pairs: {result.fusion_risk_pairs}",
        f"fusion_risk_people: {result.fusion_risk_people}",
        f"split_clusters: {result.split_clusters}",
    ]
    for cause in CAUSES:
        lines.append(f"{cause}_clusters: {result.clusters_by_cause[cause]}")
    lines.extend(
        [
            "clusters_fixed_by_birth_death_only_key: "
            f"{result.clusters_fixed_by_birth_death_only_key}",
            f"unusable_relationship_edges: {result.unusable_relationship_edges}",
        ]
    )
    return "\n".join(lines) + "\n"


def render_json(result: Census) -> str:
    """The same census as deterministic JSON (fixed key order via sort)."""
    payload = asdict(result)
    payload["clusters_fixed_by_birth_death_only_key"] = (
        result.clusters_fixed_by_birth_death_only_key
    )
    return json.dumps(payload, sort_keys=True, ensure_ascii=False) + "\n"


def _missing_columns(
    fieldnames: list[str] | None, required: tuple[str, ...],
) -> list[str]:
    present = set(fieldnames or ())
    return [column for column in required if column not in present]


def _read_csv(path: Path, required: tuple[str, ...]) -> list[dict[str, str]] | None:
    """Read one CSV, returning ``None`` (after a stderr diagnostic) on failure.

    Only the file's usability is reported -- never its path, its rows or
    a name -- so a failure still leaves stdout name-free (INV-05).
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
            "Name-free fusion-risk census for a parent-insensitive identity "
            "key, over a <base>_people.csv + <base>_relationships.csv export "
            "(offline, deterministic)."
        )
    )
    parser.add_argument(
        "--people",
        type=Path,
        required=True,
        help="path to <base>_people.csv",
    )
    parser.add_argument(
        "--relationships",
        type=Path,
        required=True,
        help="path to <base>_relationships.csv",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print the census as deterministic JSON instead of the report",
    )
    args = parser.parse_args(argv)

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
