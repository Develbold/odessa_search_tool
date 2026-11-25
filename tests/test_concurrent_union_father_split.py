"""The post-crawl concurrent-union father split (M061/S02).

The measured shape: one name has children by two wives, the two unions'
stated childbearing windows interleave, and nothing else distinguishes the
men -- so the crawl fused two same-named fathers into one Person with two
wives. The children's dates are the structural evidence: one man cannot have
been having children by two women at once.

These tests build the states directly on a ``PersonGraph`` so the pass is
asserted as data: the returned ``FamilyConsistencyChange`` records and the
resulting graph. Every name is from the committed synthetic pool (INV-05);
no document text or real personal data enters a fixture.
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_concurrent_union_father_split")
_URL = "https://example.invalid/synthetic-concurrent-union.txt"


def _person(graph: PersonGraph, given: str, surname: str, **attrs):
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0)
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str) -> None:
    graph.add_relationship(Relationship(
        type=rel_type,
        person_a=a_id,
        person_b=b_id,
        confidence=1.0,
        evidence=Evidence(
            document_url=_URL,
            search_name="",
            category="",
            snippet_text="synthetic row",
            pattern_name="synthetic",
        ),
    ))


def _child(graph: PersonGraph, given: str, surname: str, birth_year: str, *parents):
    child = _person(graph, given, surname, birth_year=birth_year)
    for parent in parents:
        _edge(graph, parent.id, child.id, "parent-child")
    return child


def _split_changes(changes):
    return [
        change for change in changes
        if change.action == "split-concurrent-union-father"
    ]


def _fathers(graph: PersonGraph, given: str, surname: str):
    return [
        person for person in graph.people()
        if person.primary_given == given and person.primary_surname == surname
    ]


def _family(graph: PersonGraph, father_id: str):
    """(spouse ids, child ids) actually linked to this father."""
    return set(graph.spouses_of(father_id)), set(graph.children_of(father_id))


def _karl_shaped_graph(*, first_years, second_years, spouses=True):
    """One father node with two unions, each holding dated children.

    ``first_years``/``second_years`` are the unions' stated child birth years.
    ``spouses=False`` leaves the unions as co-parent pairs only (no spouse
    edge), which is still a recorded union.
    """
    graph = PersonGraph()
    father = _person(graph, "Ludwig", "Kienholz", sex="M")
    juliana = _person(graph, "Anna", "Kienholz", sex="F")
    dorothea = _person(graph, "Christine", "Quellmoor", sex="F")
    if spouses:
        _edge(graph, father.id, juliana.id, "spouse")
        _edge(graph, father.id, dorothea.id, "spouse")
        graph.record_marriage(father.id, juliana.id, "1876", "Neu Arcis")
        graph.record_marriage(father.id, dorothea.id, "1878", "Neu Arcis")
    for index, year in enumerate(first_years):
        _child(graph, f"Gottlieb{index}", "Kienholz", f"{year}",
               father, juliana)
    for index, year in enumerate(second_years):
        _child(graph, f"Euphrosina{index}", "Kienholz", f"{year}",
               father, dorothea)
    return graph, father, juliana, dorothea


# ---------------------------------------------------------------------------
# 1. The Karl-shaped case: interleaved windows split into two fathers
# ---------------------------------------------------------------------------

def test_interleaved_union_windows_split_into_two_fathers(caplog):
    graph, father, juliana, dorothea = _karl_shaped_graph(
        first_years=["1877", "1881", "1885"],
        second_years=["1879", "1883", "1887"],
    )
    with caplog.at_level(logging.DEBUG, logger="test_concurrent_union_father_split"):
        changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    splits = _split_changes(changes)
    assert len(splits) == 1
    split = splits[0]
    assert split.reason == "overlapping-childbearing-windows"
    assert split.person_id == father.id
    assert len(split.related_ids) == 1
    new_father_id = split.related_ids[0]

    fathers = _fathers(graph, "Ludwig", "Kienholz")
    assert {person.id for person in fathers} == {father.id, new_father_id}

    # The older union (first child 1877) stays on the original father; the
    # newer union (first child 1879) and its spouse move to the new one.
    kept_spouses, kept_children = _family(graph, father.id)
    moved_spouses, moved_children = _family(graph, new_father_id)
    assert kept_spouses == {juliana.id}
    assert moved_spouses == {dorothea.id}
    assert len(kept_children) == 3
    assert len(moved_children) == 3
    assert kept_children & moved_children == set()
    # Each child keeps exactly one of the two fathers (plus its own mother).
    for child_id in kept_children | moved_children:
        fathers_of_child = set(graph.parents_of(child_id)) - {juliana.id, dorothea.id}
        assert fathers_of_child <= {father.id, new_father_id}
        assert len(fathers_of_child) == 1
    for child_id in kept_children:
        assert dorothea.id not in graph.parents_of(child_id)
    for child_id in moved_children:
        assert juliana.id not in graph.parents_of(child_id)

    # The recorded marriages follow their unions: the kept union's marriage
    # stays on the original father, the moved union's moves with its spouse.
    marriages = {
        (person_a, person_b): (year, place)
        for person_a, person_b, year, place, _provenance
        in graph.recorded_marriages()
    }
    assert (min(father.id, juliana.id), max(father.id, juliana.id)) in marriages
    assert (
        min(new_father_id, dorothea.id), max(new_father_id, dorothea.id)
    ) in marriages
    # The moved edge keeps its source evidence (provenance is not re-invented).
    moved_spouse_edges = [
        rel for rel in graph.relationships()
        if rel.type == "spouse"
        and {rel.person_a, rel.person_b} == {new_father_id, dorothea.id}
    ]
    assert moved_spouse_edges
    assert all(
        rel.evidence.document_url == _URL for rel in moved_spouse_edges
    )

    # Both fathers carry the explanatory note.
    assert any("split this person's two recorded unions" in note
               for note in graph.get_person(father.id).notes)
    assert any("created this same-named identity" in note
               for note in graph.get_person(new_father_id).notes)

    # The ledger line is name-free and carries ids and the documented reason.
    lines = [record.message for record in caplog.records
             if "split-concurrent-union-father" in record.message]
    assert len(lines) == 1
    assert "action=split-concurrent-union-father" in lines[0]
    assert "reason=overlapping-childbearing-windows" in lines[0]
    assert f"person={father.id}" in lines[0]
    assert f"related={new_father_id}" in lines[0]
    assert "Ludwig" not in lines[0]
    assert "Kienholz" not in lines[0]
    assert "Quellmoor" not in lines[0]


def test_co_parent_only_unions_split_without_a_spouse_edge():
    graph, father, juliana, dorothea = _karl_shaped_graph(
        first_years=["1877", "1881"],
        second_years=["1879", "1883"],
        spouses=False,
    )
    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    splits = _split_changes(changes)
    assert len(splits) == 1
    new_father_id = splits[0].related_ids[0]
    # No spouse edge existed to move, but the children did move.
    assert graph.spouses_of(father.id) == []
    assert graph.spouses_of(new_father_id) == []
    assert len(graph.children_of(father.id)) == 2
    assert len(graph.children_of(new_father_id)) == 2


# ---------------------------------------------------------------------------
# 2. The remarriage guard: adjacent windows stay one father
# ---------------------------------------------------------------------------

def test_adjacent_window_remarriage_stays_one_father():
    # First wife's last child 1873, second wife's first child 1874: a serial
    # remarriage, one shared boundary year at most -- never two men.
    graph, father, juliana, dorothea = _karl_shaped_graph(
        first_years=["1870", "1873"],
        second_years=["1874", "1877"],
    )
    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _split_changes(changes) == []
    assert len(_fathers(graph, "Ludwig", "Kienholz")) == 1
    assert set(graph.spouses_of(father.id)) == {juliana.id, dorothea.id}


def test_single_shared_year_without_interleaving_is_a_remarriage():
    # Windows touch on one year only (1873) and no birth falls strictly
    # inside the other window: the guard refuses.
    graph, father, juliana, dorothea = _karl_shaped_graph(
        first_years=["1871", "1873"],
        second_years=["1873", "1875"],
    )
    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _split_changes(changes) == []
    assert len(_fathers(graph, "Ludwig", "Kienholz")) == 1


# ---------------------------------------------------------------------------
# 3. Data completeness refusals
# ---------------------------------------------------------------------------

def test_one_dated_child_refuses():
    graph, father, juliana, dorothea = _karl_shaped_graph(
        first_years=["1877", "1885"],
        second_years=["1879"],  # only one dated child in this union
    )
    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _split_changes(changes) == []
    assert len(_fathers(graph, "Ludwig", "Kienholz")) == 1


def test_missing_dates_refuse():
    graph = PersonGraph()
    father = _person(graph, "Ludwig", "Kienholz", sex="M")
    juliana = _person(graph, "Anna", "Kienholz", sex="F")
    dorothea = _person(graph, "Christine", "Quellmoor", sex="F")
    _edge(graph, father.id, juliana.id, "spouse")
    _edge(graph, father.id, dorothea.id, "spouse")
    for index in range(2):
        _child(graph, f"Gottlieb{index}", "Kienholz", "",
               father, juliana)
        _child(graph, f"Euphrosina{index}", "Kienholz", "",
               father, dorothea)
    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _split_changes(changes) == []
    assert len(_fathers(graph, "Ludwig", "Kienholz")) == 1


def test_unparseable_stated_date_refuses():
    graph, father, juliana, dorothea = _karl_shaped_graph(
        first_years=["1877", "1885"],
        second_years=["1879", "1883"],
    )
    # A stated birth cell with no year anywhere refuses the whole candidate.
    for child_id in graph.children_of(father.id):
        graph.get_person(child_id).birth_year = "unknown"
    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _split_changes(changes) == []
    assert len(_fathers(graph, "Ludwig", "Kienholz")) == 1


# ---------------------------------------------------------------------------
# 4. Structural refusals
# ---------------------------------------------------------------------------

def test_direct_edge_between_the_two_mothers_refuses():
    graph, father, juliana, dorothea = _karl_shaped_graph(
        first_years=["1877", "1881"],
        second_years=["1879", "1883"],
    )
    # Two co-parents already joined by a recorded edge cannot be two
    # concurrent unions -- the census's ``direct_edge`` refusal.
    _edge(graph, juliana.id, dorothea.id, "sibling")
    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _split_changes(changes) == []
    assert len(_fathers(graph, "Ludwig", "Kienholz")) == 1


def test_unrecorded_second_parent_is_never_a_union():
    # Children with only the father recorded are an ABSENT mother cell, not a
    # second union: the pass must never mint an identity out of an absence.
    graph = PersonGraph()
    father = _person(graph, "Ludwig", "Kienholz", sex="M")
    juliana = _person(graph, "Anna", "Kienholz", sex="F")
    _edge(graph, father.id, juliana.id, "spouse")
    _child(graph, "Gottlieb", "Kienholz", "1877", father, juliana)
    _child(graph, "Euphrosina", "Kienholz", "1879", father)
    _child(graph, "Sophie", "Kienholz", "1883", father)
    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _split_changes(changes) == []
    assert len(_fathers(graph, "Ludwig", "Kienholz")) == 1


def test_three_unions_refuse():
    graph = PersonGraph()
    father = _person(graph, "Ludwig", "Kienholz", sex="M")
    mothers = [
        _person(graph, "Anna", "Kienholz", sex="F"),
        _person(graph, "Christine", "Quellmoor", sex="F"),
        _person(graph, "Justine", "Quellmoor", sex="F"),
    ]
    for index, mother in enumerate(mothers):
        _edge(graph, father.id, mother.id, "spouse")
        _child(graph, f"Gottlieb{index}", "Kienholz", str(1877 + index),
               father, mother)
        _child(graph, f"Euphrosina{index}", "Kienholz", str(1880 + index),
               father, mother)
    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _split_changes(changes) == []
    assert len(_fathers(graph, "Ludwig", "Kienholz")) == 1


# ---------------------------------------------------------------------------
# 5. Idempotency
# ---------------------------------------------------------------------------

def test_second_reconcile_call_is_a_no_op():
    graph, father, juliana, dorothea = _karl_shaped_graph(
        first_years=["1877", "1881", "1885"],
        second_years=["1879", "1883", "1887"],
    )
    first = graph.reconcile_family_consistency(_VARIANTS, _LOG)
    assert len(_split_changes(first)) == 1
    new_father_id = _split_changes(first)[0].related_ids[0]
    before = {
        person.id: (
            set(graph.spouses_of(person.id)),
            set(graph.children_of(person.id)),
        )
        for person in graph.people()
    }

    second = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _split_changes(second) == []
    # The duplicate merge runs BEFORE the split on every call, so a no-op
    # second call is also the statement that it did not re-fuse the pair.
    assert [change for change in second if change.reason == "duplicate-identity"] == []
    after = {
        person.id: (
            set(graph.spouses_of(person.id)),
            set(graph.children_of(person.id)),
        )
        for person in graph.people()
    }
    assert before == after
    assert len(_fathers(graph, "Ludwig", "Kienholz")) == 2
    assert new_father_id in {person.id for person in graph.people()}
    assert father.id in {person.id for person in graph.people()}


# ---------------------------------------------------------------------------
# 6. Ordering, D085 counters and identity-index interactions (T02)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 7. The dated-children gate counts children, not evidence rows (M061/S05)
# ---------------------------------------------------------------------------

def test_one_dated_child_recorded_twice_refuses():
    """One dated child recorded by two documents is ONE dated child.

    The measured corpus shape (M061/S05): the Karl replay's Dorothea union
    holds a single child, Karoline b. 1884, recorded by both a family sheet
    and a register row. ``_family_index()`` lists that child once per
    relationship ROW, so before the dedupe a single child satisfied
    ``MIN_DATED_CHILDREN_PER_CONCURRENT_UNION`` and the pass minted a father
    the census refuses (``one_dated_child``). The gate is dated CHILDREN, so
    this must not split -- and the same graph with a genuinely second dated
    child must, so the refusal is about the count and not about the shape.
    """
    graph, father, juliana, dorothea = _karl_shaped_graph(
        first_years=["1877", "1881", "1885"],
        second_years=["1879"],
    )
    # The same child's edge recorded again by a second document.
    _edge(graph, father.id,
          _child(graph, "Euphrosina0", "Kienholz", "1879", father, dorothea).id,
          "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _split_changes(changes) == []
    assert len(_fathers(graph, "Ludwig", "Kienholz")) == 1
    assert set(graph.spouses_of(father.id)) == {juliana.id, dorothea.id}

    # The twin with two DISTINCT dated children in the second union splits.
    twin, _twin_father, _twin_juliana, twin_dorothea = _karl_shaped_graph(
        first_years=["1877", "1881", "1885"],
        second_years=["1879", "1884"],
    )
    assert len(_split_changes(
        twin.reconcile_family_consistency(_VARIANTS, _LOG))) == 1
    assert twin_dorothea.id  # the moved union's partner survives the split


def _hollow_same_name_duplicate(graph: PersonGraph, given: str, surname: str):
    """A hollow restatement under its own index suffix.

    No vital facts and no edges: the merge predicate's "hollow" branch
    (``_has_no_vital_facts``) is exactly the death-move-remnant shape the
    duplicate merge exists to collapse, and its own suffixed index key keeps
    ``get_or_create_person`` from handing back the existing father.
    """
    return graph.get_or_create_person(
        given, surname, _VARIANTS, 0, identity_suffix="1880",
    )


def test_split_runs_after_the_duplicate_merge_in_the_same_pass():
    graph, father, juliana, dorothea = _karl_shaped_graph(
        first_years=["1877", "1881", "1885"],
        second_years=["1879", "1883", "1887"],
    )
    # One stated vital fact on the survivor both anchors the duplicate merge
    # and keeps the split candidate a father-side shape.
    graph.merge_person_attrs(father.id, birth_year="1850")
    hollow = _hollow_same_name_duplicate(graph, "Ludwig", "Kienholz")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    # Sub-pass 4 (duplicate merge) and sub-pass 7 (this split) both act, in
    # that order: the merge cannot have seen the minted father (it does not
    # exist yet) and the split cannot have been decided on a graph that had
    # not yet been de-duplicated.
    assert [(change.action, change.reason) for change in changes] == [
        ("merge-identity", "duplicate-identity"),
        ("split-concurrent-union-father", "overlapping-childbearing-windows"),
    ]
    assert hollow.id not in graph._people

    # And the merge did not undo the split: two fathers, one union each.
    assert len(_split_changes(changes)) == 1
    new_father_id = _split_changes(changes)[0].related_ids[0]
    assert {person.id for person in _fathers(graph, "Ludwig", "Kienholz")} == {
        father.id, new_father_id,
    }
    assert set(graph.spouses_of(father.id)) == {juliana.id}
    assert set(graph.spouses_of(new_father_id)) == {dorothea.id}
    assert len(graph.children_of(father.id)) == 3
    assert len(graph.children_of(new_father_id)) == 3


def test_split_bumps_both_d085_counters_and_invalidates_the_family_index():
    graph, father, juliana, dorothea = _karl_shaped_graph(
        first_years=["1877", "1881"],
        second_years=["1879", "1883"],
    )
    identity_before = graph.identity_version
    topology_before = graph.topology_version

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert len(_split_changes(changes)) == 1
    new_father_id = _split_changes(changes)[0].related_ids[0]
    # D085: the mint is one new Person -> one identity bump; the mint plus
    # the edge-move batch are two topology bumps (the node itself and the
    # moved spouse/child edges). SearchQueue's resolve memo and the shared
    # family index are keyed on these counters, so both must move.
    assert graph.identity_version == identity_before + 1
    assert graph.topology_version == topology_before + 2

    # The family index is keyed on topology_version: if the split had moved
    # edges without bumping, these reads would still show all four children
    # (and both spouses) on the original father.
    spouses_by, children_by, _parents_by = graph._family_index()
    assert set(spouses_by.get(father.id, ())) == {juliana.id}
    assert set(spouses_by.get(new_father_id, ())) == {dorothea.id}
    assert set(children_by.get(father.id, ())) == set(graph.children_of(father.id))
    assert set(children_by.get(new_father_id, ())) == set(graph.children_of(new_father_id))
    assert len(children_by.get(father.id, ())) == 2
    assert len(children_by.get(new_father_id, ())) == 2


def test_identity_index_keeps_one_entry_per_identity_and_skips_the_mint():
    graph, father, juliana, dorothea = _karl_shaped_graph(
        first_years=["1877", "1881"],
        second_years=["1879", "1883"],
    )
    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)
    new_father_id = _split_changes(changes)[0].related_ids[0]

    # Index hygiene: the survivor keeps its one canonical default entry and
    # the minted father is deliberately NOT indexed -- a post-crawl
    # ``distinct-from-{id}`` suffix would be canonicalized by
    # ``_canonical_identity_suffix`` (a 3-4 digit P-id reads as a birth
    # year), exactly the reason ``_split_off_spouse_cluster`` and
    # ``_mint_adult_identity_for_family`` also stay unindexed.
    entries = {
        key: person_id
        for key, person_id in graph._identity_index.items()
        if key[:2] == ("ludwig", "kienholz")
    }
    assert entries == {("ludwig", "kienholz", None): father.id}
    assert new_father_id not in graph._identity_index.values()

    # One canonical index entry per Person -- the invariant _merge_identity
    # documents -- and no key left naming a node that no longer exists.
    counts: dict[str, int] = {}
    for person_id in graph._identity_index.values():
        counts[person_id] = counts.get(person_id, 0) + 1
    assert set(counts.values()) == {1}
    assert all(person_id in graph._people for person_id in graph._identity_index.values())

    # The unindexed mint is the accepted residual (a repeat mention resolves
    # to the survivor), but the people-based identity view -- the one the
    # census and the duplicate merge read -- does enumerate both fathers.
    assert graph.identity_variants("Ludwig", "Kienholz", _VARIANTS) == ()
    assert any(
        {father.id, new_father_id} <= set(group)
        for group in graph._identity_groups(_VARIANTS)
    )


def test_duplicate_merge_refuses_to_re_fuse_the_two_fathers():
    graph, father, juliana, dorothea = _karl_shaped_graph(
        first_years=["1877", "1881"],
        second_years=["1879", "1883"],
    )
    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)
    new_father_id = _split_changes(changes)[0].related_ids[0]

    # The mechanism, not just the absence of a merge: the pair holds two
    # disjoint unions with concurrent dated windows, so the conservative
    # duplicate predicate refuses it.
    assert graph._holds_concurrent_union_evidence(father.id, new_father_id) is True
    assert graph._duplicate_merge_allowed(
        father.id, new_father_id, [father.id, new_father_id],
    ) is False

    # Running the merge pass directly (what a second reconcile call does
    # first) is therefore a no-op, and each father keeps its own family.
    merge_changes: list = []
    graph._merge_duplicate_identities(_VARIANTS, merge_changes, _LOG)
    assert merge_changes == []
    assert {person.id for person in _fathers(graph, "Ludwig", "Kienholz")} == {
        father.id, new_father_id,
    }
    assert set(graph.spouses_of(father.id)) == {juliana.id}
    assert set(graph.spouses_of(new_father_id)) == {dorothea.id}


# ---------------------------------------------------------------------------
# 7. The field rollback (M061/S04/T01)
# ---------------------------------------------------------------------------

def test_rollback_skips_the_split_sub_pass(caplog):
    """``split_concurrent_union_fathers=False`` restores the fused shape
    exactly: one father keeps both unions, no identity is minted, and the
    ledger carries no split line."""
    graph, father, juliana, dorothea = _karl_shaped_graph(
        first_years=["1877", "1881", "1885"],
        second_years=["1879", "1883", "1887"],
    )
    people_before = len(graph._people)

    with caplog.at_level(logging.DEBUG, logger="test_concurrent_union_father_split"):
        changes = graph.reconcile_family_consistency(
            _VARIANTS, _LOG, split_concurrent_union_fathers=False,
        )

    assert _split_changes(changes) == []
    assert len(graph._people) == people_before
    assert {person.id for person in _fathers(graph, "Ludwig", "Kienholz")} == {
        father.id,
    }
    # Both unions survive on the one father, marriages included.
    assert set(graph.spouses_of(father.id)) == {juliana.id, dorothea.id}
    assert graph._marriages[frozenset({father.id, juliana.id})] == ("1876", "Neu Arcis")
    assert graph._marriages[frozenset({father.id, dorothea.id})] == ("1878", "Neu Arcis")
    assert len(graph.children_of(father.id)) == 6
    assert not any(
        "concurrent union" in note for note in father.notes
    ), father.notes

    messages = [record.getMessage() for record in caplog.records]
    assert not any(
        "action=split-concurrent-union-father" in message for message in messages
    ), messages
