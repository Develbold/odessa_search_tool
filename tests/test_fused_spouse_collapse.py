"""End-to-end battery for the M075/S01 fused-spouse collapse.

``docs/open_tasks.md`` section 86 records the measured shape: one
family-sheet patriarch exports as three nodes sharing one ``stable_id``
(three duplicate rows, two excess). The fused-spouse pass split the two
foreign spouse clusters off the patriarch into fresh identities, and those
fresh identities copy the patriarch's vitals -- hence his ``stable_id`` --
so the duplicate-``stable_id`` census saw a fused-spouse cluster instead of
the two unions that belong to his same-named son and grandson.

M075/S01 makes the pass re-attribute such a cluster onto the one existing
same-named descendant whose stated birth year positively agrees, minting no
Person. This battery drives the *whole* path rather than the internals:

    public PersonGraph surface -> ``csv_export.export_csv`` -> the M068
    duplicate-``stable_id`` census (``scripts.measure_duplicate_stable_id_census``)

and pins the four claims the slice demo makes:

* both foreign unions land on the son and the grandson (their exported
  ``spouses`` cells name their own wives);
* the patriarch stays exactly one node carrying only his own wife;
* the census over the collapsed export reports **no** duplicate cluster;
* the same census over the pre-fix split shape -- reproduced by the same
  fixture with no descendant to receive the foreign unions -- still reports
  exactly the fused-spouse cluster (one cluster, three duplicate nodes, two
  excess), so the drop is the collapse and not a census blind spot;
* the conservative boundary (two agreeing descendants) still mints, and the
  census still sees the residual it leaves.

INV-02 is the point of the fixture: a name match alone never moves an edge,
so the control and boundary cases are asserted to stay split.

INV-05: every person and place here is synthetic. The surnames come from
``scripts/scan_personal_data.py``'s committed ``SYNTHETIC_POOL``
(``dornbrunn``, ``farnwald``, ``kienholz``, ``winteraue``) and the given
names (Karl, Katharina, Anna) are pooled too. The CSVs are written to
``tmp_path`` only.
"""

from __future__ import annotations

import csv

from odessa_tool import csv_export
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table
from scripts import measure_duplicate_stable_id_census as census

# Synthetic surname from scripts/scan_personal_data.py's SYNTHETIC_POOL.
SURNAME = "Dornbrunn"

VARIANTS = load_variant_table()


def _evidence() -> Evidence:
    return Evidence(
        document_url="https://example.invalid/fused.txt",
        search_name="",
        category="",
        snippet_text="evidence",
        pattern_name="test_pattern",
    )


def _spouse(graph: PersonGraph, given: str, surname: str, birth_year: str):
    """Create a spouse person and record its stated birth year."""
    person = graph.get_or_create_person(given, surname, VARIANTS, 1)
    graph.merge_person_attrs(person.id, birth_year=birth_year)
    return person


def _marry(graph: PersonGraph, a, b) -> None:
    graph.add_relationship(Relationship(
        type="spouse",
        person_a=a.id,
        person_b=b.id,
        confidence=0.9,
        evidence=_evidence(),
    ))


def _parent_of(graph: PersonGraph, parent, child) -> None:
    graph.add_relationship(Relationship(
        type="parent-child",
        person_a=parent.id,
        person_b=child.id,
        confidence=0.9,
        evidence=_evidence(),
    ))


def _child_of(graph: PersonGraph, parent, child, co_parent) -> None:
    """Record both parent cells of one child."""
    _parent_of(graph, parent, child)
    _parent_of(graph, co_parent, child)


def _same_named_identity(graph: PersonGraph, given, surname, birth_year, suffix):
    """A separate identity under the same name, forced apart by an identity
    suffix exactly as the crawl mints one from a conflicting document
    (M060/S05)."""
    person = graph.get_or_create_person(
        given, surname, VARIANTS, 1, identity_suffix=suffix,
    )
    graph.merge_person_attrs(person.id, birth_year=birth_year)
    return person


def _build_fused_family(graph: PersonGraph, *, with_descendants: bool):
    """The section-86 shape: one patriarch fused with three unions.

    His own wife is born 1825; the other two unions hold the wives of his
    same-named son (1870) and grandson (1914), each far more than
    ``CONFLICTING_YEAR_GAP_THRESHOLD`` from his own 1830. With
    ``with_descendants`` the son (b. 1867) and grandson (b. 1910) already
    exist as their own same-named nodes -- the people the foreign edges
    actually belong to -- and one child of the son's union was fused onto
    the patriarch too.
    """
    patriarch = graph.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    graph.merge_person_attrs(patriarch.id, birth_year="1830")
    wife = _spouse(graph, "Katharina", "Farnwald", "1825")
    son_wife = _spouse(graph, "Katharina", "Kienholz", "1870")
    grandson_wife = _spouse(graph, "Katharina", "Winteraue", "1914")
    _marry(graph, patriarch, wife)
    _marry(graph, patriarch, son_wife)
    _marry(graph, patriarch, grandson_wife)

    members = {
        "patriarch": patriarch,
        "wife": wife,
        "son_wife": son_wife,
        "grandson_wife": grandson_wife,
    }
    if not with_descendants:
        return members

    son = _same_named_identity(graph, "Karl", SURNAME, "1867", "1867")
    grandson = _same_named_identity(graph, "Karl", SURNAME, "1910", "1910")
    _parent_of(graph, patriarch, son)
    _parent_of(graph, son, grandson)
    anna = graph.get_or_create_person("Anna", SURNAME, VARIANTS, 2)
    _child_of(graph, patriarch, anna, son_wife)
    members.update(son=son, grandson=grandson, anna=anna)
    return members


def _census_over_export(graph: PersonGraph, tmp_path):
    """Run the real export -> census path and return (Census, people rows).

    ``csv_export.export_csv`` writes the review-export pair the census
    consumes; the rows are read back exactly as the standalone script reads
    them, so the test exercises the shipped instrument rather than a
    re-implementation of it."""
    people_path = tmp_path / "people.csv"
    relationships_path = tmp_path / "relationships.csv"
    csv_export.export_csv(graph, people_path, relationships_path)
    with people_path.open(newline="", encoding="utf-8-sig") as handle:
        people_rows = list(csv.DictReader(handle))
    with relationships_path.open(newline="", encoding="utf-8-sig") as handle:
        relationship_rows = list(csv.DictReader(handle))
    return census.census(people_rows, relationship_rows), people_rows


def _assert_census_saw_every_person(graph: PersonGraph, result) -> None:
    """Refuse a vacuous census: an export whose columns drifted would make
    every row unmatchable (D-08) and report zero duplicate clusters for the
    wrong reason. Every person written must be counted and matchable."""
    assert result.people == len(list(graph.people()))
    assert result.matchable_people == result.people
    assert result.unmatchable_people == 0


def test_fused_spouse_collapse_reattributes_both_foreign_unions_to_the_descendants(
    tmp_path,
):
    """The slice demo: the patriarch exports as one node with his correct
    spouse; the two foreign spouse edges land on the son and the grandson;
    the duplicate-``stable_id`` census drops the fused-spouse cluster."""
    graph = PersonGraph()
    members = _build_fused_family(graph, with_descendants=True)
    patriarch = members["patriarch"]
    son = members["son"]
    grandson = members["grandson"]

    people_before = len(list(graph.people()))
    splits = graph.split_fused_spouses()

    # No identity is minted: both foreign clusters move onto existing nodes.
    assert splits == 0
    assert len(list(graph.people())) == people_before
    assert graph.spouses_of(patriarch.id) == [members["wife"].id]
    assert graph.spouses_of(son.id) == [members["son_wife"].id]
    assert graph.spouses_of(grandson.id) == [members["grandson_wife"].id]

    patriarch_stable_id = graph.person_stable_id(patriarch)
    stable_ids = [graph.person_stable_id(person) for person in graph.people()]
    # The patriarch is exactly one node, and no stable_id is duplicated:
    # the residual the slice exists to remove is gone, not merely hidden.
    assert stable_ids.count(patriarch_stable_id) == 1
    assert len(stable_ids) == len(set(stable_ids))

    result, people_rows = _census_over_export(graph, tmp_path)
    _assert_census_saw_every_person(graph, result)

    assert result.duplicate_stable_id_clusters == 0
    assert result.duplicate_nodes == 0
    assert result.excess_nodes == 0
    assert result.clusters_by_attribution == {
        bucket: 0 for bucket in census.ATTRIBUTIONS
    }
    assert result.distinct_stable_ids == result.people

    # Export-level demo: each person's row names the spouse the source
    # actually recorded for that person.
    rows_by_id = {row["id"]: row for row in people_rows}
    assert rows_by_id[patriarch.id]["spouses"] == "Katharina Farnwald"
    assert rows_by_id[son.id]["spouses"] == "Katharina Kienholz"
    assert rows_by_id[grandson.id]["spouses"] == "Katharina Winteraue"


def test_fused_spouse_collapse_census_reports_the_residual_the_split_used_to_mint(
    tmp_path,
):
    """Control: the same fixture with no same-named descendant keeps the
    pre-M075 behaviour -- two splits, three rows sharing one ``stable_id`` --
    and the census reports that fused-spouse cluster exactly. This is what
    proves the collapse above is a behavioural change and not a census that
    stopped counting."""
    graph = PersonGraph()
    members = _build_fused_family(graph, with_descendants=False)
    patriarch = members["patriarch"]

    assert graph.split_fused_spouses() == 2

    patriarch_stable_id = graph.person_stable_id(patriarch)
    stable_ids = [graph.person_stable_id(person) for person in graph.people()]
    assert stable_ids.count(patriarch_stable_id) == 3

    result, _ = _census_over_export(graph, tmp_path)
    _assert_census_saw_every_person(graph, result)

    assert result.duplicate_stable_id_clusters == 1
    assert result.duplicate_nodes == 3
    assert result.excess_nodes == 2
    # None of the three rows records a parent, so the cluster attributes to
    # the missing-parent bucket -- the bucket section 86 records.
    assert result.clusters_by_attribution == {
        census.PARENT_SET_MISSING: 1,
        census.PARENT_SET_SAME: 0,
        census.PARENT_SET_NESTED: 0,
        census.PARENT_SET_DIFFERENT: 0,
    }


def test_fused_spouse_collapse_refuses_ambiguous_agreement_and_the_census_sees_it(
    tmp_path,
):
    """Boundary: two same-named descendants both positively agree with the
    one foreign union. The pass must not pick one (INV-02: never a name
    guess), so it falls back to the old split -- and the census still sees
    the same-``stable_id`` duplicate that refusal leaves behind."""
    graph = PersonGraph()
    patriarch = graph.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    graph.merge_person_attrs(patriarch.id, birth_year="1830")
    wife = _spouse(graph, "Katharina", "Farnwald", "1825")
    son_wife = _spouse(graph, "Katharina", "Kienholz", "1870")
    _marry(graph, patriarch, wife)
    _marry(graph, patriarch, son_wife)

    # Both descendants sit within the 18-year tolerance of the 1870 wife:
    # 1867 (3 years) and 1869 (1 year). Either could be the groom; the pass
    # must refuse to decide and keep the pre-M075 split.
    older = _same_named_identity(graph, "Karl", SURNAME, "1867", "1867")
    younger = _same_named_identity(graph, "Karl", SURNAME, "1869", "1869")
    _parent_of(graph, patriarch, older)
    _parent_of(graph, patriarch, younger)

    assert graph.split_fused_spouses() == 1

    stable_ids = [graph.person_stable_id(person) for person in graph.people()]
    assert stable_ids.count(graph.person_stable_id(patriarch)) == 2

    result, _ = _census_over_export(graph, tmp_path)
    _assert_census_saw_every_person(graph, result)

    assert result.duplicate_stable_id_clusters == 1
    assert result.duplicate_nodes == 2
    assert result.excess_nodes == 1
    # The pre-existing descendants are not spouse-linked to the foreign
    # wife, and the minted copy records no parent: the residual stays where
    # the conservative fallback put it.
    assert result.clusters_by_attribution == {
        census.PARENT_SET_MISSING: 1,
        census.PARENT_SET_SAME: 0,
        census.PARENT_SET_NESTED: 0,
        census.PARENT_SET_DIFFERENT: 0,
    }
