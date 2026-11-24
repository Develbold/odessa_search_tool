"""Offline battery for ``scripts/measure_duplicate_stable_id_census.py``
(M068/S01 T02).

The census is the instrument S02/S03/S04 quote before/after numbers from,
so this battery pins the contract it promises:

* a ``stable_id`` group of three rows is **one** duplicate cluster with
  **two** excess nodes (``sum(size - 1)``), and a group of one is not a
  cluster at all;
* the four attribution buckets each fire on their designed cluster --
  ``parent_set_different`` (incomparable parent name sets),
  ``parent_set_nested`` (one non-empty set a strict subset of another),
  ``parent_set_same`` (identical parent name sets) and
  ``parent_set_missing`` (a member with no recorded parent data);
* parents are compared as INV-02 ``(given, surname)`` name keys, never as
  node ids -- two duplicate parent nodes carrying one name keep a cluster
  in ``parent_set_same`` instead of inventing a difference (D215);
* unmatchable rows (missing given or surname, D-08) stay out of every
  cluster but are still counted, and unusable/malformed relationship
  edges are counted while self/spouse/blank/duplicate edges are dropped;
* the printed surface is name-free and deterministic, and the CLI failure
  paths exit 2 with a diagnostic on stderr and nothing on stdout.

INV-05: every person here is synthetic.  The names come from
``scripts/scan_personal_data.py``'s committed ``SYNTHETIC_POOL`` (Anna,
Johann, Maria, Eva, Otto, Ida, Georg, Peter, Konrad, Braun, Steinmark,
Fischer) and the places are committed place spellings (Sterbweideenstal,
Alt Arcis).  The CSVs are written to ``tmp_path`` only.

The main fixture is deliberately census-shaped, and its numbers are pinned
below (they are a design, not a recorded run):

- sixteen rows, one unmatchable (no given name), five of them parents
  whose own identities are distinct (two Konrad Braun nodes differ only by
  birth year, so they share a *name key* but not a stable id);
- five duplicate clusters of two rows each: different parents, nested
  parents, same parents, missing parent data, and one name-keyed pair
  whose parent *nodes* differ but whose parent *name* does not;
- one singleton stable id and three unusable parent edges (absent parent,
  unmatchable parent, absent child), with a self-edge, blank endpoints, a
  duplicate edge and a spouse edge dropped.
"""

from __future__ import annotations

import csv
import json
import re

from scripts import measure_duplicate_stable_id_census as census

# --- the designed synthetic corpus -----------------------------------------

PEOPLE_FIELDS = (
    "id",
    "given_name",
    "surname",
    "birth_year",
    "birth_place",
    "death_year",
    "death_place",
)
RELATIONSHIP_FIELDS = ("person_a_id", "relation_type", "person_b_id")
PARENT_CHILD = "parent-child"

# (id, given, surname, birth_year, birth_place, death_year, death_place)
MAIN_PEOPLE = (
    # D: same name, no birth data, incomparable parent name sets.
    ("D1", "Anna", "Braun", "", "", "", ""),
    ("D2", "Anna", "Braun", "", "", "", ""),
    # N: same name and birth data, one parent set a strict subset of the
    # other (Georg is stated on both, Peter only on N1).
    ("N1", "Johann", "Steinmark", "1890", "Alt Arcis", "", ""),
    ("N2", "Johann", "Steinmark", "1890", "Alt Arcis", "", ""),
    # S: same name and birth data, identical (single-parent) sets.
    ("S1", "Maria", "Fischer", "1892", "Sterbweideenstal", "", ""),
    ("S2", "Maria", "Fischer", "1892", "Sterbweideenstal", "", ""),
    # M: same name, one member records a parent, the other records none.
    ("M1", "Eva", "Steinmark", "", "", "", ""),
    ("M2", "Eva", "Steinmark", "", "", "", ""),
    # P: same name; two *different* parent nodes carry one name, so the
    # parent name sets are equal and the cluster is "same", not "different".
    ("P1", "Otto", "Fischer", "", "", "", ""),
    ("P2", "Otto", "Fischer", "", "", "", ""),
    # G: a singleton stable id -- never a cluster.
    ("G1", "Ida", "Braun", "1875", "Sterbweideenstal", "", ""),
    # Parents.  Distinct given names (and, for the two Konrad nodes, distinct
    # birth years) keep each parent its own stable id, so none forms a
    # cluster of its own.
    ("PG", "Georg", "Braun", "", "", "", ""),
    ("PP", "Peter", "Braun", "", "", "", ""),
    ("PK1", "Konrad", "Braun", "1800", "Alt Arcis", "", ""),
    ("PK2", "Konrad", "Braun", "1802", "Alt Arcis", "", ""),
    # U: no given name -> unmatchable under D-08, excluded from every group
    # but still counted (and never usable as a parent).
    ("U1", "", "Braun", "", "", "", ""),
)

# (parent, relation_type, child)
MAIN_RELATIONSHIPS = (
    # Different: Anna Braun stated two different fathers.
    ("PG", PARENT_CHILD, "D1"),
    ("PP", PARENT_CHILD, "D2"),
    # Nested: {Georg, Peter} vs {Georg}.
    ("PG", PARENT_CHILD, "N1"),
    ("PP", PARENT_CHILD, "N1"),
    ("PG", PARENT_CHILD, "N2"),
    # Same: one recorded parent each, same name.
    ("PG", PARENT_CHILD, "S1"),
    ("PG", PARENT_CHILD, "S2"),
    # Missing: M1 has a parent, M2 records none.
    ("PK1", PARENT_CHILD, "M1"),
    # Same by name key only: two distinct Konrad Braun nodes.
    ("PK1", PARENT_CHILD, "P1"),
    ("PK2", PARENT_CHILD, "P2"),
    # Duplicate edge: one parent statement, not two.
    ("PG", PARENT_CHILD, "D1"),
    # Self-edge: can never be a parent column, dropped, not "unusable".
    ("D1", PARENT_CHILD, "D1"),
    # A spouse edge carries no parent column.
    ("PG", "spouse", "D1"),
    # Blank endpoints are dropped, never treated as a person.
    ("", PARENT_CHILD, "D1"),
    ("PG", PARENT_CHILD, ""),
    # Unusable: the parent id is absent from the export.
    ("MISSING", PARENT_CHILD, "D1"),
    # Unusable: the parent row is unmatchable under D-08.
    ("U1", PARENT_CHILD, "D1"),
    # Unusable: the child id is absent from the export.
    ("PG", PARENT_CHILD, "MISSING"),
)

# The designed census.  Every count below is derived from the corpus above,
# not copied from a run.
EXPECTED = {
    "people": 16,
    "matchable_people": 15,
    "unmatchable_people": 1,
    "distinct_stable_ids": 10,
    "duplicate_stable_id_clusters": 5,
    "duplicate_nodes": 10,
    "excess_nodes": 5,
    "unusable_relationship_edges": 3,
}

EXPECTED_CLUSTERS_BY_ATTRIBUTION = {
    census.PARENT_SET_DIFFERENT: 1,
    census.PARENT_SET_NESTED: 1,
    census.PARENT_SET_SAME: 2,
    census.PARENT_SET_MISSING: 1,
}

#: Every token that would break INV-05 if it reached stdout.
FORBIDDEN_IN_REPORT = (
    "Anna", "Johann", "Maria", "Eva", "Otto", "Ida",
    "Georg", "Peter", "Konrad",
    "Braun", "Steinmark", "Fischer",
    "Sterbweideenstal", "Alt Arcis", "alt arcis",
    "D1", "D2", "N1", "N2", "S1", "S2", "M1", "M2", "P1", "P2", "G1",
    "PG", "PP", "PK1", "PK2", "U1",
    "corpus_people.csv", "corpus_relationships.csv",
)


# --- helpers ---------------------------------------------------------------


def _people_rows(records=MAIN_PEOPLE):
    return [dict(zip(PEOPLE_FIELDS, record)) for record in records]


def _relationship_rows(records=MAIN_RELATIONSHIPS):
    return [dict(zip(RELATIONSHIP_FIELDS, record)) for record in records]


def _write_csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return path


def _write_main_export(tmp_path):
    people = _write_csv(
        tmp_path / "corpus_people.csv", PEOPLE_FIELDS, _people_rows(),
    )
    relationships = _write_csv(
        tmp_path / "corpus_relationships.csv",
        RELATIONSHIP_FIELDS,
        _relationship_rows(),
    )
    return people, relationships


def _main_census():
    return census.census(_people_rows(), _relationship_rows())


def _attached():
    attached, unusable = census._attach_parents(
        census.build_people(_people_rows()),
        census.parent_edges(_relationship_rows()),
    )
    return {person.person_id: person for person in attached}, unusable


# --- the census counts -----------------------------------------------------


def test_census_counts_match_the_pinned_corpus():
    result = _main_census()

    for field, expected in EXPECTED.items():
        assert getattr(result, field) == expected, (
            f"{field}: designed {expected}, measured {getattr(result, field)}"
        )


def test_every_cluster_lands_in_its_designed_bucket():
    result = _main_census()

    assert result.clusters_by_attribution == EXPECTED_CLUSTERS_BY_ATTRIBUTION
    # Every bucket is present (stable report shape) and the buckets
    # partition the clusters -- one bucket per cluster, no cluster lost.
    assert set(result.clusters_by_attribution) == set(census.ATTRIBUTIONS)
    assert sum(result.clusters_by_attribution.values()) == (
        result.duplicate_stable_id_clusters
    )
    assert result.duplicate_nodes == 2 * result.duplicate_stable_id_clusters
    assert result.excess_nodes == result.duplicate_nodes - (
        result.duplicate_stable_id_clusters
    )


def test_three_node_cluster_is_one_cluster_and_two_excess_nodes():
    people = (
        ("A1", "Anna", "Braun", "", "", "", ""),
        ("A2", "Anna", "Braun", "", "", "", ""),
        ("A3", "Anna", "Braun", "", "", "", ""),
    )

    result = census.census(_people_rows(people), [])

    assert result.people == 3
    assert result.matchable_people == 3
    assert result.distinct_stable_ids == 1
    assert result.duplicate_stable_id_clusters == 1
    assert result.duplicate_nodes == 3
    assert result.excess_nodes == 2
    # No parent data on any member: the missing bucket owns the cluster.
    assert result.clusters_by_attribution[census.PARENT_SET_MISSING] == 1
    assert result.clusters_by_attribution[census.PARENT_SET_DIFFERENT] == 0


def test_singleton_stable_ids_are_not_clusters():
    people = (
        ("G1", "Ida", "Braun", "1875", "Sterbweideenstal", "", ""),
        ("G2", "Gustav", "Fischer", "1876", "Sterbweideenstal", "", ""),
    )

    result = census.census(_people_rows(people), [])

    assert result.people == 2
    assert result.matchable_people == 2
    assert result.distinct_stable_ids == 2
    assert result.duplicate_stable_id_clusters == 0
    assert result.duplicate_nodes == 0
    assert result.excess_nodes == 0
    assert sum(result.clusters_by_attribution.values()) == 0


def test_each_attribution_shape_is_reachable_in_isolation():
    """One corpus per bucket, so each bucket is proven by its own design
    rather than only by the aggregate main fixture."""
    # different: two incomparable single-parent sets.
    different_people = (
        ("X1", "Anna", "Braun", "", "", "", ""),
        ("X2", "Anna", "Braun", "", "", "", ""),
        ("P1", "Georg", "Braun", "", "", "", ""),
        ("P2", "Peter", "Braun", "", "", "", ""),
    )
    different_edges = ((PARENT_CHILD, "P1", "X1"), (PARENT_CHILD, "P2", "X2"))

    # nested: a single-parent set is a strict subset of a two-parent set.
    nested_people = (
        ("Y1", "Johann", "Steinmark", "1890", "Alt Arcis", "", ""),
        ("Y2", "Johann", "Steinmark", "1890", "Alt Arcis", "", ""),
        ("P1", "Georg", "Braun", "", "", "", ""),
        ("P2", "Peter", "Braun", "", "", "", ""),
    )
    nested_edges = (
        (PARENT_CHILD, "P1", "Y1"),
        (PARENT_CHILD, "P1", "Y2"),
        (PARENT_CHILD, "P2", "Y2"),
    )

    # same: identical non-empty sets.
    same_people = (
        ("Z1", "Maria", "Fischer", "1892", "Sterbweideenstal", "", ""),
        ("Z2", "Maria", "Fischer", "1892", "Sterbweideenstal", "", ""),
        ("P1", "Georg", "Braun", "", "", "", ""),
    )
    same_edges = ((PARENT_CHILD, "P1", "Z1"), (PARENT_CHILD, "P1", "Z2"))

    # missing: one member records no parent.
    missing_people = (
        ("W1", "Eva", "Steinmark", "", "", "", ""),
        ("W2", "Eva", "Steinmark", "", "", "", ""),
        ("P1", "Georg", "Braun", "", "", "", ""),
    )
    missing_edges = ((PARENT_CHILD, "P1", "W1"),)

    def _relationships(edges):
        return [
            {"person_a_id": a, "relation_type": rel, "person_b_id": b}
            for rel, a, b in edges
        ]

    cases = {
        census.PARENT_SET_DIFFERENT: (different_people, different_edges),
        census.PARENT_SET_NESTED: (nested_people, nested_edges),
        census.PARENT_SET_SAME: (same_people, same_edges),
        census.PARENT_SET_MISSING: (missing_people, missing_edges),
    }

    for bucket, (people, edges) in cases.items():
        result = census.census(
            _people_rows(people), _relationships(edges),
        )
        assert result.duplicate_stable_id_clusters == 1, bucket
        assert result.excess_nodes == 1, bucket
        assert result.clusters_by_attribution[bucket] == 1, bucket
        other = {
            name: count for name, count in result.clusters_by_attribution.items()
            if name != bucket
        }
        assert set(other.values()) == {0}, (bucket, other)


def test_parent_names_are_compared_by_name_not_node_id():
    """Two distinct parent nodes with one name are one parent statement.

    PK1 and PK2 are different people (distinct birth years, so distinct
    stable ids) whose shared name key must still make the P cluster
    ``parent_set_same`` -- the D215 comparison is on statements, never on
    node handles.
    """
    by_id, unusable = _attached()
    p1, p2 = by_id["P1"], by_id["P2"]
    pk1, pk2 = by_id["PK1"], by_id["PK2"]

    assert pk1.person_id != pk2.person_id
    assert pk1.stable_id != pk2.stable_id, "the two parent nodes are two people"
    assert pk1.name_key == pk2.name_key, "but they state one parent name"
    assert p1.stable_id == p2.stable_id
    assert p1.parents == p2.parents == frozenset({("konrad", "braun")})
    assert unusable == EXPECTED["unusable_relationship_edges"]

    result = _main_census()
    assert result.clusters_by_attribution[census.PARENT_SET_SAME] == 2, (
        "the S cluster plus the P cluster compare equal by parent name"
    )
    assert result.clusters_by_attribution[census.PARENT_SET_DIFFERENT] == 1


# --- before/after drop discipline (M068/S04 T02) ---------------------------


#: The "before" export the drop-discipline test measures.  Two duplicate
#: clusters sit side by side and differ only in how their parent statements
#: compare:
#:
#: * ``Otto Fischer`` twice, each stating one parent named ``Konrad Braun``
#:   from two *different* parent nodes (1800 vs 1802) -- the node-only drift
#:   class, so the cluster is ``parent_set_same``;
#: * ``Anna Braun`` twice, stating incomparable parents (``Georg Braun`` vs
#:   ``Peter Braun``) -- a genuine statement difference, so the cluster is
#:   ``parent_set_different``.
DROP_DISCIPLINE_PEOPLE = (
    # node-only drift class: same child name, same parent statement, distinct
    # parent nodes.
    ("O1", "Otto", "Fischer", "", "", "", ""),
    ("O2", "Otto", "Fischer", "", "", "", ""),
    # genuine statement difference: same child name, incomparable parents.
    ("A1", "Anna", "Braun", "", "", "", ""),
    ("A2", "Anna", "Braun", "", "", "", ""),
    # Parents: the two Konrad nodes differ only by birth year (one name key,
    # two stable ids); Georg/Peter differ by given name.
    ("OK1", "Konrad", "Braun", "1800", "Alt Arcis", "", ""),
    ("OK2", "Konrad", "Braun", "1802", "Alt Arcis", "", ""),
    ("AG", "Georg", "Braun", "", "", "", ""),
    ("AP", "Peter", "Braun", "", "", "", ""),
)

DROP_DISCIPLINE_RELATIONSHIPS = (
    ("OK1", PARENT_CHILD, "O1"),
    ("OK2", PARENT_CHILD, "O2"),
    ("AG", PARENT_CHILD, "A1"),
    ("AP", PARENT_CHILD, "A2"),
)


def test_census_reports_measured_drop_of_node_only_class_and_holds_difference():
    """The instrument reports a measured drop, not a blanket collapse.

    The node-only (``parent_set_same``) cluster collapses -- the residual
    same-statement merge shape removes the duplicate child row and its one
    edge -- so the cluster/excess counts fall by exactly the node-only
    cluster.  The ``parent_set_different`` cluster is held and stays
    attributed: a statement difference is a real split, never counted as
    part of the drop.
    """
    before = census.census(
        _people_rows(DROP_DISCIPLINE_PEOPLE),
        _relationship_rows(DROP_DISCIPLINE_RELATIONSHIPS),
    )

    # Both clusters are present before the merge, one per mechanism.
    assert before.duplicate_stable_id_clusters == 2
    assert before.duplicate_nodes == 4
    assert before.excess_nodes == 2
    assert before.clusters_by_attribution[census.PARENT_SET_SAME] == 1
    assert before.clusters_by_attribution[census.PARENT_SET_DIFFERENT] == 1
    assert before.clusters_by_attribution[census.PARENT_SET_NESTED] == 0
    assert before.clusters_by_attribution[census.PARENT_SET_MISSING] == 0
    # The buckets partition the clusters: every cluster is attributed.
    assert sum(before.clusters_by_attribution.values()) == (
        before.duplicate_stable_id_clusters
    )
    assert before.unusable_relationship_edges == 0

    # "After": the residual same-statement merge collapsed O2 into O1 -- the
    # duplicate child row is gone and its single edge with it.  The
    # statement-differing pair is untouched.
    after_people = tuple(
        record for record in DROP_DISCIPLINE_PEOPLE if record[0] != "O2"
    )
    after_relationships = tuple(
        record
        for record in DROP_DISCIPLINE_RELATIONSHIPS
        if record[2] != "O2"
    )
    after = census.census(
        _people_rows(after_people),
        _relationship_rows(after_relationships),
    )

    assert after.people == before.people - 1
    assert after.duplicate_stable_id_clusters == 1
    assert after.duplicate_nodes == 2
    assert after.excess_nodes == 1
    assert after.clusters_by_attribution[census.PARENT_SET_SAME] == 0
    assert after.clusters_by_attribution[census.PARENT_SET_DIFFERENT] == 1
    assert sum(after.clusters_by_attribution.values()) == (
        after.duplicate_stable_id_clusters
    )

    # The measured drop is exactly the node-only class; the remaining
    # cluster is still attributed, so it cannot be mistaken for a silence.
    assert (
        before.duplicate_stable_id_clusters - after.duplicate_stable_id_clusters
        == before.clusters_by_attribution[census.PARENT_SET_SAME]
    )
    assert (
        before.excess_nodes - after.excess_nodes
        == before.clusters_by_attribution[census.PARENT_SET_SAME]
    )
    assert after.clusters_by_attribution[census.PARENT_SET_DIFFERENT] == (
        before.clusters_by_attribution[census.PARENT_SET_DIFFERENT]
    )
    assert after.clusters_by_attribution[census.PARENT_SET_NESTED] == 0
    assert after.clusters_by_attribution[census.PARENT_SET_MISSING] == 0


def test_unmatchable_rows_are_excluded_from_clusters_but_counted():
    people = (
        ("Z1", "", "Braun", "1890", "Alt Arcis", "", ""),
        ("Z2", "", "Braun", "1892", "Alt Arcis", "", ""),
        ("Z3", "Anna", "", "1880", "Alt Arcis", "", ""),
        ("Z4", "Anna", "", "1880", "Alt Arcis", "", ""),
    )

    result = census.census(_people_rows(people), [])

    assert result.people == 4
    assert result.unmatchable_people == 4
    assert result.matchable_people == 0
    assert result.distinct_stable_ids == 0
    assert result.duplicate_stable_id_clusters == 0
    assert result.excess_nodes == 0
    assert sum(result.clusters_by_attribution.values()) == 0


def test_unmatchable_rows_do_not_join_a_cluster_they_would_otherwise_match():
    """A missing given name keeps a row out of a group it would share a
    stable id with, so it cannot inflate (or explain) the cluster."""
    people = (
        ("A1", "Anna", "Braun", "", "", "", ""),
        ("A2", "Anna", "Braun", "", "", "", ""),
        ("A3", "", "Braun", "", "", "", ""),
    )

    result = census.census(_people_rows(people), [])

    assert result.people == 3
    assert result.unmatchable_people == 1
    assert result.matchable_people == 2
    assert result.duplicate_stable_id_clusters == 1
    assert result.excess_nodes == 1


def test_malformed_relationship_rows_are_dropped_or_counted():
    """Self-edges, blank endpoints, duplicate edges and non-parent-child
    relations are dropped; only edges whose endpoints exist but cannot
    contribute a comparable parent set are counted unusable."""
    people = (
        ("A1", "Anna", "Braun", "", "", "", ""),
        ("A2", "Anna", "Braun", "", "", "", ""),
        ("PA", "Georg", "Braun", "", "", "", ""),
        ("U1", "", "Braun", "", "", "", ""),
    )
    relationships = (
        ("PA", PARENT_CHILD, "A1"),   # good: A1's parent
        ("PA", PARENT_CHILD, "A1"),   # duplicate: deduped
        ("A1", PARENT_CHILD, "A1"),   # self: dropped
        ("PA", "spouse", "A1"),       # non-parent-child: ignored
        ("", PARENT_CHILD, "A1"),     # blank parent: dropped
        ("PA", PARENT_CHILD, ""),     # blank child: dropped
        ("MISSING", PARENT_CHILD, "A1"),  # absent parent: unusable
        ("U1", PARENT_CHILD, "A1"),   # unmatchable parent: unusable
        ("PA", PARENT_CHILD, "MISSING"),  # absent child: unusable
    )

    result = census.census(
        _people_rows(people), _relationship_rows(relationships),
    )

    assert result.unusable_relationship_edges == 3
    by_id, _unusable = _attached_for(people, relationships)
    # Exactly one recorded parent statement (Georg Braun) reaches A1, and
    # the duplicate edge did not widen it.
    assert by_id["A1"].parents == frozenset({("georg", "braun")})
    assert by_id["A2"].parents == frozenset()
    # A2 states nothing while A1 states a parent -> the missing bucket.
    assert result.clusters_by_attribution[census.PARENT_SET_MISSING] == 1


def _attached_for(people, relationships):
    attached, unusable = census._attach_parents(
        census.build_people(_people_rows(people)),
        census.parent_edges(_relationship_rows(relationships)),
    )
    return {person.person_id: person for person in attached}, unusable


def test_empty_export_is_all_zeros():
    result = census.census([], [])

    assert result.people == 0
    assert result.matchable_people == 0
    assert result.unmatchable_people == 0
    assert result.distinct_stable_ids == 0
    assert result.duplicate_stable_id_clusters == 0
    assert result.duplicate_nodes == 0
    assert result.excess_nodes == 0
    assert result.unusable_relationship_edges == 0
    assert set(result.clusters_by_attribution.values()) == {0}


# --- the printed surface ---------------------------------------------------


def test_report_is_name_free_and_carries_every_bucket(tmp_path, capsys):
    people, relationships = _write_main_export(tmp_path)

    assert census.main([
        "--people", str(people), "--relationships", str(relationships),
    ]) == 0

    captured = capsys.readouterr()
    out = captured.out
    assert captured.err == ""

    for field, expected in EXPECTED.items():
        assert f"{field}: {expected}" in out, field
    for bucket, expected in EXPECTED_CLUSTERS_BY_ATTRIBUTION.items():
        assert f"{bucket}_clusters: {expected}" in out, bucket

    # The report is fixed-order: the bucket block sits between excess_nodes
    # and the unusable-edge diagnostic.
    lines = out.splitlines()
    assert lines[0] == f"people: {EXPECTED['people']}"
    assert lines[-1] == (
        f"unusable_relationship_edges: "
        f"{EXPECTED['unusable_relationship_edges']}"
    )
    assert [line.split(":")[0] for line in lines] == [
        "people",
        "matchable_people",
        "unmatchable_people",
        "distinct_stable_ids",
        "duplicate_stable_id_clusters",
        "duplicate_nodes",
        "excess_nodes",
        *[f"{bucket}_clusters" for bucket in census.ATTRIBUTIONS],
        "unusable_relationship_edges",
    ]

    # INV-05: no name, place, person id, input path or timestamp.
    for leaked in FORBIDDEN_IN_REPORT:
        assert leaked.lower() not in out.lower(), leaked
    assert str(tmp_path) not in out
    assert re.search(r"\d{4}-\d{2}-\d{2}", out) is None


def test_two_runs_are_byte_identical(tmp_path, capsys):
    people, relationships = _write_main_export(tmp_path)

    assert census.main([
        "--people", str(people), "--relationships", str(relationships),
    ]) == 0
    first = capsys.readouterr().out
    assert census.main([
        "--people", str(people), "--relationships", str(relationships),
    ]) == 0
    second = capsys.readouterr().out

    assert first == second


def test_shuffled_rows_produce_the_same_census_and_json():
    result = _main_census()
    shuffled = census.census(
        list(reversed(_people_rows())),
        list(reversed(_relationship_rows())),
    )

    assert result == shuffled
    assert census.render_census(result) == census.render_census(shuffled)
    assert census.render_json(result) == census.render_json(shuffled)


def test_json_report_is_deterministic_and_carries_all_buckets(tmp_path, capsys):
    people, relationships = _write_main_export(tmp_path)

    assert census.main([
        "--people", str(people), "--relationships", str(relationships),
        "--json",
    ]) == 0
    first = capsys.readouterr()
    assert census.main([
        "--people", str(people), "--relationships", str(relationships),
        "--json",
    ]) == 0
    second = capsys.readouterr()

    assert first.out == second.out
    assert first.err == "" and second.err == ""

    payload = json.loads(first.out)
    for field, expected in EXPECTED.items():
        assert payload[field] == expected, field
    assert payload["clusters_by_attribution"] == (
        EXPECTED_CLUSTERS_BY_ATTRIBUTION
    )
    # The JSON carries the full bucket map, zero entries included.
    assert set(payload["clusters_by_attribution"]) == set(census.ATTRIBUTIONS)
    for leaked in FORBIDDEN_IN_REPORT:
        assert leaked.lower() not in first.out.lower(), leaked
    assert str(tmp_path) not in first.out


# --- CLI failure paths -----------------------------------------------------


def test_missing_input_file_exits_2_without_stdout(tmp_path, capsys):
    people, relationships = _write_main_export(tmp_path)
    missing = tmp_path / "absent_people.csv"

    assert census.main([
        "--people", str(missing), "--relationships", str(relationships),
    ]) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "input CSV not found" in captured.err
    assert str(missing) not in captured.err, "the diagnostic must stay path-free"


def test_missing_relationships_file_exits_2_without_stdout(tmp_path, capsys):
    people, relationships = _write_main_export(tmp_path)
    missing = tmp_path / "absent_relationships.csv"

    assert census.main([
        "--people", str(people), "--relationships", str(missing),
    ]) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "input CSV not found" in captured.err
    assert str(missing) not in captured.err


def test_people_csv_missing_columns_exits_2_naming_them(tmp_path, capsys):
    people, relationships = _write_main_export(tmp_path)
    broken = _write_csv(
        tmp_path / "broken_people.csv",
        ("id", "given_name", "surname"),
        [{"id": "P1", "given_name": "Anna", "surname": "Braun"}],
    )

    assert census.main([
        "--people", str(broken), "--relationships", str(relationships),
    ]) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "missing required columns" in captured.err
    for column in ("birth_year", "birth_place", "death_year", "death_place"):
        assert column in captured.err, column
    assert str(broken) not in captured.err


def test_relationships_csv_missing_columns_exits_2_naming_them(tmp_path, capsys):
    people, _relationships = _write_main_export(tmp_path)
    broken = _write_csv(
        tmp_path / "broken_relationships.csv",
        ("person_a_id", "person_b_id"),
        [{"person_a_id": "P1", "person_b_id": "P2"}],
    )

    assert census.main([
        "--people", str(people), "--relationships", str(broken),
    ]) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "missing required columns" in captured.err
    assert "relation_type" in captured.err
    assert str(broken) not in captured.err


def test_partial_arguments_exit_2_without_stdout(tmp_path, capsys):
    people, _relationships = _write_main_export(tmp_path)

    assert census.main(["--people", str(people)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "both --people and --relationships" in captured.err

    assert census.main([]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "both --people and --relationships" in captured.err
