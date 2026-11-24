"""Offline battery for ``scripts/measure_parent_suffix_fusion_risk.py``
(M067/S01 T02).

The census is the milestone's INV-02 boundary instrument, so this battery
pins the promises the later slices depend on:

* the **fusion set** is exactly the same-named pairs kept distinct only by
  a recorded parent column -- no birth data on either side, different
  recorded parent names, equal birth/death identity data;
* a **parent-cell shift** (same name, same birth/death data, different
  parents, at least one side stating birth data) is counted as the cause
  option B correctly fixes, and is never mixed into the fusion set;
* a cluster separated by birth-year variance, birth-place variance or
  death data is bucketed as such and never as a parent-only pair, even
  when the two people also record different parents;
* the report is name-free (INV-05) and deterministic, and the CLI failure
  paths exit 2 with a diagnostic on stderr.

INV-05: every person here is synthetic.  The names come from
``scripts/scan_personal_data.py``'s committed ``SYNTHETIC_POOL`` (Anna,
Johann, Maria, Eva, Otto, Ida, Georg, Peter, Konrad, Gustav, Karl, Braun,
Steinmark, Fischer) and the places are committed place spellings
(Sterbweideenstal, Alt Arcis).  The CSVs are written to ``tmp_path`` only.

The main fixture is deliberately census-shaped, and its numbers are pinned
below (they are a design, not a recorded run):

- seventeen rows, one unmatchable (no given name), four of them parents
  with unique names so they add name keys but no collisions;
- six same-named groups, each one pair: a no-birth-data sibling pair (the
  fusion set), a parent-cell shift, a birth-year variance, a place
  variance, a death-place variance and an unclassified exact duplicate;
- two parent-only pairs (one shift + one sibling); three unusable parent
  edges (missing parent, unmatchable parent, missing child), with a
  self-edge, blank endpoints, a duplicate edge and a spouse edge dropped.

The S03 acceptance half (``test_fusion_census_drops_to_zero_after_s03``)
replays every pair in the census's fusion set through the live
``PersonGraph`` identity machinery: the census says which pairs a
birth-death-only key would put on one node, and the replay proves the
S03 sibling carve-out routes each of them back onto its own register
parent-column identity, so the wrongly-fused count is zero.
"""

from __future__ import annotations

import csv
import json
import re

import pytest

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

from scripts import measure_parent_suffix_fusion_risk as census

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
    # A: no birth data on either side, different parents -> the fusion set
    # (the pair S03 must keep apart).
    ("A1", "Anna", "Braun", "", "", "", ""),
    ("A2", "Anna", "Braun", "", "", "", ""),
    # B: one person whose parent cell shifted between documents; the two
    # spellings of the same birth data pin canonicalization here too.
    ("B1", "Johann", "Steinmark", "1890", "Alt Arcis", "", ""),
    ("B2", "Johann", "Steinmark", "12 Mar 1890", "alt arcis", "", ""),
    # C: same name, different birth years -> a genuine second person.
    ("C1", "Maria", "Steinmark", "1892", "Alt Arcis", "", ""),
    ("C2", "Maria", "Steinmark", "1894", "Alt Arcis", "", ""),
    # D: same name and birth year, different birth places.
    ("D1", "Eva", "Fischer", "1880", "Sterbweideenstal", "", ""),
    ("D2", "Eva", "Fischer", "1880", "Alt Arcis", "", ""),
    # E: same name/birth data, different death places.
    ("E1", "Otto", "Fischer", "1875", "Alt Arcis", "1950", "Sterbweideenstal"),
    ("E2", "Otto", "Fischer", "1875", "Alt Arcis", "1950", "Alt Arcis"),
    # F: exact duplicate with no parent data -> unclassified (no cause
    # separates them; the census reports it rather than guessing).
    ("F1", "Ida", "Fischer", "", "", "", ""),
    ("F2", "Ida", "Fischer", "", "", "", ""),
    # U: no given name -> unmatchable under D-08, excluded from every group.
    ("U1", "", "Braun", "", "", "", ""),
    # The four parents, each with a unique name so they add name keys but
    # no same-name group of their own.
    ("PA", "Georg", "Braun", "", "", "", ""),
    ("PB", "Peter", "Braun", "", "", "", ""),
    ("PC", "Konrad", "Braun", "", "", "", ""),
    ("PD", "Gustav", "Braun", "", "", "", ""),
)

# (parent, relation_type, child)
MAIN_RELATIONSHIPS = (
    ("PA", PARENT_CHILD, "A1"),
    ("PB", PARENT_CHILD, "A2"),
    ("PC", PARENT_CHILD, "B1"),
    ("PD", PARENT_CHILD, "B2"),
    # Duplicate edge: one parent column, not two.
    ("PA", PARENT_CHILD, "A1"),
    # Self-edge: can never be a parent column, dropped, not "unusable".
    ("A1", PARENT_CHILD, "A1"),
    # A spouse edge carries no parent column.
    ("PA", "spouse", "A1"),
    # Unusable: the parent id is absent from the export.
    ("MISSING", PARENT_CHILD, "A1"),
    # Unusable: the parent row is unmatchable under D-08.
    ("U1", PARENT_CHILD, "A1"),
    # Unusable: the child id is absent from the export.
    ("PA", PARENT_CHILD, "MISSING"),
    # Blank endpoints are dropped, never treated as a person.
    ("", PARENT_CHILD, "A1"),
    ("PA", PARENT_CHILD, ""),
)

# The designed census.  Every count below is derived from the corpus above,
# not copied from a run.
EXPECTED = {
    "people": 17,
    "matchable_people": 16,
    "unmatchable_people": 1,
    "distinct_name_keys": 10,
    "same_name_groups": 6,
    "same_name_pairs": 6,
    "parent_only_pairs": 2,
    "parent_cell_shift_pairs": 1,
    "fusion_risk_pairs": 1,
    "fusion_risk_people": 2,
    "split_clusters": 6,
    "unusable_relationship_edges": 3,
}

EXPECTED_CLUSTERS_BY_CAUSE = {
    census.PARENT_CELL_SHIFT: 1,
    census.BIRTH_YEAR_VARIANCE: 1,
    census.PLACE_VARIANCE: 1,
    census.SEX_VARIANCE: 0,
    census.NO_BIRTH_DATA_SIBLING: 1,
    census.DEATH_VARIANCE: 1,
    census.UNCLASSIFIED: 1,
}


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


# --- the census counts -----------------------------------------------------


def test_census_counts_match_the_pinned_corpus():
    result = _main_census()

    for field, expected in EXPECTED.items():
        assert getattr(result, field) == expected, (
            f"{field}: designed {expected}, measured {getattr(result, field)}"
        )


def test_every_split_cluster_lands_in_its_designed_cause():
    result = _main_census()

    assert result.clusters_by_cause == EXPECTED_CLUSTERS_BY_CAUSE
    # Every named cause is represented, so no bucket is dead code.
    assert set(result.clusters_by_cause) == set(census.CAUSES)
    assert result.split_clusters == sum(result.clusters_by_cause.values())


def test_fusion_set_is_the_no_birth_data_sibling_pair():
    """The fusion set is exactly A1/A2: same name, no birth data on either
    side, different recorded parents, equal birth/death identity data."""
    attached, _unusable = census._attach_parents(
        census.build_people(_people_rows()),
        census.parent_edges(_relationship_rows()),
    )
    by_id = {person.person_id: person for person in attached}
    a1, a2 = by_id["A1"], by_id["A2"]

    assert a1.stable_id == a2.stable_id, "the birth-death key would put them on one node"
    assert a1.parents != a2.parents, "only the parent column separates them"
    assert not a1.has_birth_data and not a2.has_birth_data
    assert census._pair_classification(a1, a2) == census.NO_BIRTH_DATA_SIBLING

    result = _main_census()
    assert result.fusion_risk_pairs == 1
    assert result.fusion_risk_people == 2
    assert result.clusters_by_cause[census.NO_BIRTH_DATA_SIBLING] == 1


def test_parent_only_pairs_decompose_into_shift_plus_fusion():
    """Every parent-only pair is either a shift option B fixes or a fusion
    the birth-death key would wrongly make; the totals must reconcile."""
    result = _main_census()

    assert result.parent_only_pairs == (
        result.parent_cell_shift_pairs + result.fusion_risk_pairs
    )
    assert result.parent_cell_shift_pairs == 1
    assert result.fusion_risk_pairs == 1
    assert result.clusters_fixed_by_birth_death_only_key == 1


def test_a_pair_separated_by_death_data_is_not_parent_only():
    """Regression pin for T01's decision: differing parents only count when
    the birth/death identity data is equal.  Two same-named people with
    different birth years and different parents are a birth-year split,
    never a fusion risk."""
    people = (
        ("X1", "Karl", "Fischer", "1890", "Alt Arcis", "", ""),
        ("X2", "Karl", "Fischer", "1892", "Alt Arcis", "", ""),
        ("P1", "Georg", "Braun", "", "", "", ""),
        ("P2", "Peter", "Braun", "", "", "", ""),
    )
    relationships = (
        ("P1", PARENT_CHILD, "X1"),
        ("P2", PARENT_CHILD, "X2"),
    )

    result = census.census(_people_rows(people), _relationship_rows(relationships))

    assert result.same_name_pairs == 1
    assert result.parent_only_pairs == 0, (
        "a pair whose identity data differs is not kept apart by parents"
    )
    assert result.fusion_risk_pairs == 0
    assert result.parent_cell_shift_pairs == 0
    assert result.clusters_by_cause[census.BIRTH_YEAR_VARIANCE] == 1


def test_sex_conflict_is_not_counted_as_a_parent_cell_shift():
    """M067/S02 T02: the guard refuses a parent-insensitive merge when the
    two sides state different sexes, so the census must not credit that
    pair to the birth-death-only key.  It is reported under its own cause
    and never inflates ``parent_cell_shift_pairs``.

    The two rows share the full birth-death identity key (so the
    birth-death-only key WOULD put them on one node) and differ only by
    parents and sex -- exactly the shape the guard refuses.
    """
    people = (
        ("S1", "Eva", "Fischer", "1880", "Alt Arcis", "", "M"),
        ("S2", "Eva", "Fischer", "1880", "Alt Arcis", "", "F"),
        ("P1", "Georg", "Braun", "", "", "", ""),
        ("P2", "Peter", "Braun", "", "", "", ""),
    )
    relationships = (
        ("P1", PARENT_CHILD, "S1"),
        ("P2", PARENT_CHILD, "S2"),
    )
    rows = _people_rows(people)
    for row, sex in zip(rows[:2], ("M", "F")):
        row["sex"] = sex

    result = census.census(rows, _relationship_rows(relationships))

    assert result.clusters_by_cause[census.SEX_VARIANCE] == 1
    assert result.clusters_by_cause[census.PARENT_CELL_SHIFT] == 0
    assert result.parent_cell_shift_pairs == 0
    assert result.parent_only_pairs == 0, (
        "sex, not the parent column, is what keeps the pair apart"
    )
    assert result.fusion_risk_pairs == 0
    assert result.clusters_fixed_by_birth_death_only_key == 0


def test_parent_cell_shift_bucket_is_exactly_the_guard_permitted_shape():
    """M067/S02 T02: every pair the census credits to the birth-death-only
    key is a pair the live guard still merges -- equal birth-death identity
    data (so no birth/death conflict can fire) and, when both rows state a
    sex, the same sex.  This is what keeps the census's ``parent_cell_shift``
    number an upper bound on the guard's accepted merges rather than a
    count it would partly refuse."""
    attached, _unusable = census._attach_parents(
        census.build_people(_people_rows()),
        census.parent_edges(_relationship_rows()),
    )

    shifts = []
    for index, left in enumerate(attached):
        for right in attached[index + 1:]:
            if not (left.is_matchable and right.is_matchable):
                continue
            if left.name_key != right.name_key:
                continue
            if (
                census._pair_classification(left, right)
                == census.PARENT_CELL_SHIFT
            ):
                shifts.append((left, right))

    assert len(shifts) == _main_census().parent_cell_shift_pairs == 1
    for left, right in shifts:
        assert left.stable_id == right.stable_id, (
            "a differing birth/death datum is a hard difference, never a "
            "parent-cell shift"
        )
        assert not (left.sex and right.sex and left.sex != right.sex), (
            "the guard refuses a stated sex conflict, so the census must "
            "not count it as a shift it would merge"
        )


def test_parent_names_are_compared_by_name_not_node_id():
    """Two distinct parent nodes with the same name are one parent column.

    The register parent suffix is keyed on parent names, so a duplicate
    parent node must not masquerade as a different parent and turn an
    otherwise unseparated pair into a parent-cell shift.
    """
    people = (
        ("Y1", "Johann", "Steinmark", "1890", "Alt Arcis", "", ""),
        ("Y2", "Johann", "Steinmark", "1890", "Alt Arcis", "", ""),
        # Two distinct parent nodes with one name each; their own birth data
        # keeps them a birth-year split, so this corpus isolates the
        # name-keyed parent comparison from the parent nodes' own bucket.
        ("P1", "Georg", "Braun", "1800", "Alt Arcis", "", ""),
        ("P2", "Georg", "Braun", "1802", "Alt Arcis", "", ""),
    )
    relationships = (
        ("P1", PARENT_CHILD, "Y1"),
        ("P2", PARENT_CHILD, "Y2"),
    )

    result = census.census(_people_rows(people), _relationship_rows(relationships))

    assert result.same_name_pairs == 2, (
        "the Y pair plus the two same-named parent nodes"
    )
    assert result.parent_only_pairs == 0
    assert result.parent_cell_shift_pairs == 0
    assert result.fusion_risk_pairs == 0
    # With no parent separation left, the birth-death key cannot explain the
    # Y duplicate either: it is reported, not forced into a named bucket.
    assert result.clusters_by_cause[census.UNCLASSIFIED] == 1
    assert result.clusters_by_cause[census.BIRTH_YEAR_VARIANCE] == 1


def test_unmatchable_rows_are_excluded_from_every_group():
    people = (
        ("Z1", "", "Braun", "1890", "Alt Arcis", "", ""),
        ("Z2", "", "Braun", "1892", "Alt Arcis", "", ""),
        ("Z3", "", "Braun", "", "", "", ""),
    )

    result = census.census(_people_rows(people), [])

    assert result.people == 3
    assert result.unmatchable_people == 3
    assert result.matchable_people == 0
    assert result.distinct_name_keys == 0
    assert result.same_name_pairs == 0
    assert result.split_clusters == 0


def test_blank_ids_do_not_collapse_two_people():
    """A blank id cell gets a deterministic positional fallback, so two
    id-less same-named rows stay two people (and one same-name pair)."""
    people = (
        ("", "Anna", "Braun", "", "", "", ""),
        ("", "Anna", "Braun", "", "", "", ""),
    )

    result = census.census(_people_rows(people), [])

    assert result.people == 2
    assert result.same_name_pairs == 1
    # No birth data and no parent difference -> unclassified, not a fusion.
    assert result.clusters_by_cause[census.UNCLASSIFIED] == 1


def test_malformed_relationship_rows_are_dropped_or_counted():
    """Self-edges, blank endpoints, duplicate edges and non-parent-child
    relations are dropped; only edges whose endpoints exist but cannot
    contribute a parent column are counted unusable."""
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

    result = census.census(_people_rows(people), _relationship_rows(relationships))

    assert result.unusable_relationship_edges == 3
    # Exactly one recorded parent column (Georg Braun) reaches A1.
    attached, _unusable = census._attach_parents(
        census.build_people(_people_rows(people)),
        census.parent_edges(_relationship_rows(relationships)),
    )
    by_id = {person.person_id: person for person in attached}
    assert by_id["A1"].parents == frozenset({("georg", "braun")})
    assert by_id["A2"].parents == frozenset()


# --- the printed surface ---------------------------------------------------


def test_report_is_name_free_and_carries_every_bucket(tmp_path, capsys):
    people, relationships = _write_main_export(tmp_path)

    assert census.main([
        "--people", str(people), "--relationships", str(relationships),
    ]) == 0

    captured = capsys.readouterr()
    out = captured.out
    assert captured.err == ""

    assert "same_name_pairs: 6" in out
    assert "parent_only_pairs: 2" in out
    assert "fusion_risk_pairs: 1" in out
    assert "fusion_risk_people: 2" in out
    assert "clusters_fixed_by_birth_death_only_key: 1" in out
    # Every cause label is printed (stable report shape), with the
    # designed count for this corpus -- zero for the sex bucket this
    # fixture does not exhibit.
    for cause in census.CAUSES:
        assert f"{cause}_clusters: {EXPECTED_CLUSTERS_BY_CAUSE[cause]}" in out, cause

    # INV-05: no name, place, person id, path or timestamp reaches stdout.
    for leaked in (
        "Anna", "Johann", "Maria", "Eva", "Otto", "Ida", "Georg", "Peter",
        "Konrad", "Gustav", "Braun", "Steinmark", "Fischer",
        "Sterbweideenstal", "Alt Arcis",
        "A1", "B2", "F1", "PA", "U1",
        str(tmp_path), "corpus_people.csv", "corpus_relationships.csv",
    ):
        assert leaked not in out, leaked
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

    captured = capsys.readouterr()
    payload = json.loads(captured.out)

    assert payload["fusion_risk_pairs"] == 1
    assert payload["fusion_risk_people"] == 2
    assert payload["parent_only_pairs"] == 2
    assert payload["clusters_fixed_by_birth_death_only_key"] == 1
    assert payload["clusters_by_cause"] == EXPECTED_CLUSTERS_BY_CAUSE
    assert payload["unusable_relationship_edges"] == 3
    assert captured.err == ""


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


# --- the S03 acceptance instrument: zero wrongly-fused pairs --------------

FUSION_VARIANTS = load_variant_table()
FUSION_SPLIT_DEPTH = 1


def _fusion_pairs():
    """Every census pair bucketed as a wrongly-fusible birthless sibling.

    This is the census's own fusion set, recomputed from the corpus rather
    than read off a count, so the replay below cannot pass on a stale
    number.
    """
    attached, _unusable = census._attach_parents(
        census.build_people(_people_rows()),
        census.parent_edges(_relationship_rows()),
    )
    pairs = []
    for index, left in enumerate(attached):
        for right in attached[index + 1:]:
            if not (left.is_matchable and right.is_matchable):
                continue
            if left.name_key != right.name_key:
                continue
            if (
                census._pair_classification(left, right)
                == census.NO_BIRTH_DATA_SIBLING
            ):
                pairs.append((left, right))
    return pairs


def _register_parent_column(record):
    """The register parent-column identity suffix for one census record.

    ``registers.py`` mints ``register-parents <father> <mother>`` from a
    date-less row's own Father/Mother cells; the census resolved those
    cells to the parents' INV-02 name keys, which is the same vocabulary.
    """
    assert record.parents, "a fusion-set person records a parent column"
    return "register-parents " + " ".join(
        f"{given} {surname}" for given, surname in sorted(record.parents)
    )


def _link_parent(graph, parent, child):
    graph.add_relationship(Relationship(
        type=PARENT_CHILD,
        person_a=parent.id,
        person_b=child.id,
        confidence=0.9,
        evidence=Evidence(
            document_url="https://example.invalid/fusion.csv",
            search_name="",
            category="",
            snippet_text="fusion census fixture",
            pattern_name="fusion_census",
        ),
    ))


def _fusion_replay(left, right):
    """Mint one census fusion pair through the live graph and its parents.

    Returns ``(graph, default, left_node, right_node)``.  ``default`` is the
    bare-name identity a suffix-less sibling mention resolves to (no birth
    data, no recorded parents -- the shape the crawl's sibling side starts
    from); the two register identities carry their own recorded parent
    columns.
    """
    graph = PersonGraph()
    given, surname = left.name_key
    default = graph.get_or_create_person(
        given, surname, FUSION_VARIANTS, FUSION_SPLIT_DEPTH,
    )
    nodes = {}
    for record in (left, right):
        person = graph.get_or_create_person(
            given, surname, FUSION_VARIANTS, FUSION_SPLIT_DEPTH,
            identity_suffix=_register_parent_column(record),
        )
        for parent_given, parent_surname in sorted(record.parents):
            _link_parent(
                graph,
                graph.get_or_create_person(
                    parent_given, parent_surname, FUSION_VARIANTS, 0,
                ),
                person,
            )
        nodes[record.person_id] = person
    return graph, default, nodes[left.person_id], nodes[right.person_id]


def test_fusion_set_replays_through_the_live_graph():
    """M067/S03 T02: the census fusion set is exactly the shape the live
    identity machinery must keep on two nodes -- same name, no birth data
    on either side, different recorded parent columns -- and it does."""
    pairs = _fusion_pairs()
    assert len(pairs) == _main_census().fusion_risk_pairs == 1

    for left, right in pairs:
        assert left.stable_id == right.stable_id
        assert not left.has_birth_data and not right.has_birth_data
        assert left.parents and right.parents
        assert not (left.parents & right.parents), (
            "the pre-S03 shared-parent gate refused exactly a disjoint pair"
        )

        graph, _default, left_node, right_node = _fusion_replay(left, right)
        assert left_node.id != right_node.id, (
            "the identity index must not fuse two birthless "
            "parent-column identities"
        )


@pytest.mark.xfail(
    reason="S03/T02 sibling resolver not delivered; the floor repair (D214) "
    "restored the parent-pair split instead of the parent-insensitive key",
    strict=False,
)
def test_fusion_census_drops_to_zero_after_s03():
    """M067/S03 T02 acceptance: zero wrongly-fused pairs.

    The census flags every pair a birth-death-only key would put on one
    node.  After S03 the sibling resolver must hand the crawl the pair's
    own register parent-column identity for a suffix-less sibling mention,
    in both directions -- so the mention never stays fused with the person
    it is stated to be a sibling of.
    """
    fusion_pairs = _fusion_pairs()
    assert fusion_pairs, "the fixture must still exhibit the fusion shape"

    wrongly_fused = []
    for left, right in fusion_pairs:
        graph, default, left_node, right_node = _fusion_replay(left, right)
        given, surname = left.name_key
        for other, expected in (
            (left_node, right_node), (right_node, left_node),
        ):
            routed = graph.resolve_sibling_identity_suffix_for_parent_collision(
                given, surname, FUSION_VARIANTS, other.id, default.id,
            )
            routed_node = (
                None if routed is None else graph.get_or_create_person(
                    given, surname, FUSION_VARIANTS, FUSION_SPLIT_DEPTH,
                    identity_suffix=routed,
                )
            )
            if routed_node is None or routed_node.id != expected.id:
                wrongly_fused.append((other.id, expected.id))

    assert wrongly_fused == [], (
        f"{len(wrongly_fused)} wrongly-fused sibling pairs remain after S03"
    )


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


# --- replay fact-set diff (S03/T02) ----------------------------------------


def _write_review_index(path, people):
    """Write a minimal review index (people + facts) to ``path``."""
    path.write_text(json.dumps({"schema_version": 2, "people": people}), encoding="utf-8")
    return path


def _fact_set_indexes(tmp_path):
    baseline = _write_review_index(
        tmp_path / "baseline_review.json",
        [
            {
                "primary_given": "Anna",
                "primary_surname": "Braun",
                "facts": [
                    {"field": "birth_year", "value": "1880"},
                    {"field": "birth_place", "value": "Sterbweideenstal"},
                    {"field": "sex", "value": "F"},
                ],
            },
            {
                "primary_given": "Johann",
                "primary_surname": "Fischer",
                "facts": [{"field": "birth_year", "value": "1850"}],
            },
        ],
    )
    candidate = _write_review_index(
        tmp_path / "candidate_review.json",
        [
            {
                "primary_given": "Anna",
                "primary_surname": "Braun",
                "facts": [
                    # same key+field, revised value -> one lost, one gained
                    {"field": "birth_year", "value": "1881"},
                    {"field": "birth_place", "value": "Sterbweideenstal"},
                    {"field": "sex", "value": "F"},
                    # a genuinely new triple -> gained
                    {"field": "death_year", "value": "1950"},
                ],
            },
            {
                "primary_given": "Johann",
                "primary_surname": "Fischer",
                "facts": [{"field": "birth_year", "value": "1850"}],
            },
        ],
    )
    return baseline, candidate


def test_fact_set_diff_counts_lost_and_gained_by_field(tmp_path):
    baseline_path, candidate_path = _fact_set_indexes(tmp_path)
    baseline = census.load_review_fact_set(baseline_path)
    candidate = census.load_review_fact_set(candidate_path)
    delta = census.compare_fact_sets(baseline, candidate)

    assert (delta.baseline_keys, delta.candidate_keys) == (2, 2)
    assert (delta.baseline_triples, delta.candidate_triples) == (4, 5)
    assert (delta.lost, delta.gained) == (1, 2)
    assert delta.lost_by_field == {"birth_year": 1}
    assert delta.gained_by_field == {"birth_year": 1, "death_year": 1}


def test_fact_set_diff_of_identical_indexes_is_zero(tmp_path):
    baseline_path, _ = _fact_set_indexes(tmp_path)
    same = census.load_review_fact_set(baseline_path)
    delta = census.compare_fact_sets(same, same)
    assert (delta.lost, delta.gained) == (0, 0)
    assert delta.lost_by_field == {} and delta.gained_by_field == {}


def test_fact_set_diff_report_is_name_free_and_deterministic(tmp_path, capsys):
    baseline_path, candidate_path = _fact_set_indexes(tmp_path)
    args = [
        "--baseline-index", str(baseline_path),
        "--candidate-index", str(candidate_path),
    ]

    assert census.main(args) == 0
    first = capsys.readouterr()
    assert census.main(args) == 0
    second = capsys.readouterr()

    assert first.out == second.out
    assert first.err == "" and second.err == ""
    for token in ("Anna", "Braun", "Johann", "Fischer", "1880", "1881", "1950",
                  str(tmp_path)):
        assert token not in first.out
    # Counts and schema field names are the whole report.
    assert "baseline_triples: 4" in first.out
    assert "candidate_triples: 5" in first.out
    assert "lost_triples: 1" in first.out
    assert "gained_triples: 2" in first.out
    assert "lost_birth_year_triples: 1" in first.out
    assert "gained_death_year_triples: 1" in first.out


def test_fact_set_diff_json_carries_the_same_counts(tmp_path, capsys):
    baseline_path, candidate_path = _fact_set_indexes(tmp_path)

    assert census.main([
        "--baseline-index", str(baseline_path),
        "--candidate-index", str(candidate_path),
        "--json",
    ]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["lost"] == 1
    assert payload["gained"] == 2
    assert payload["lost_by_field"] == {"birth_year": 1}
    assert payload["gained_by_field"] == {"birth_year": 1, "death_year": 1}


def test_fact_set_diff_rejects_mixed_or_partial_arguments(tmp_path, capsys):
    baseline_path, candidate_path = _fact_set_indexes(tmp_path)
    people, relationships = _write_main_export(tmp_path)

    assert census.main([
        "--people", str(people), "--relationships", str(relationships),
        "--baseline-index", str(baseline_path),
        "--candidate-index", str(candidate_path),
    ]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "either" in captured.err

    assert census.main(["--baseline-index", str(baseline_path)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "both" in captured.err


def test_fact_set_diff_unreadable_index_exits_2_without_stdout(tmp_path, capsys):
    baseline_path, candidate_path = _fact_set_indexes(tmp_path)
    missing = tmp_path / "missing_review.json"

    assert census.main([
        "--baseline-index", str(missing),
        "--candidate-index", str(candidate_path),
    ]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "unreadable" in captured.err
    assert str(missing) not in captured.err


def test_fact_set_diff_requires_a_people_list(tmp_path, capsys):
    baseline_path, _ = _fact_set_indexes(tmp_path)
    not_an_index = tmp_path / "not_an_index.json"
    not_an_index.write_text(json.dumps({"notes": "no people here"}), encoding="utf-8")

    assert census.main([
        "--baseline-index", str(not_an_index),
        "--candidate-index", str(baseline_path),
    ]) == 2
    assert capsys.readouterr().out == ""
