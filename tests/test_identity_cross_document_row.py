"""Cross-document same-row identity merge (M057/S02, sub-pass 7).

Two source families can transcribe ONE family-sheet row and disagree on a
middle name (same parents, same full birth date, same siblings). The name key
can never fold them and INV-02 forbids string similarity, so the only honest
evidence is structural: one family row, two documents, no single document
asserting both. ``PersonGraph.reconcile_family_consistency`` runs the merge as
sub-pass 7 and refuses every ambiguous pair.

These tests build the shapes directly on a ``PersonGraph`` and assert them as
data: the returned ``FamilyConsistencyChange`` records (action/reason/person
ids) plus the resulting graph. Every name is a ``SYNTHETIC_POOL`` name and
every URL is ``example.invalid`` (INV-05); no document text enters a ledger
line or a reviewer note.

The interaction pins (index/version/ordering invariants, the no-op second
call) live in this same file -- the merge sits inside a pass that already
moves deaths and withholds edges, so its contracts must be asserted, not
inspected.
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence, Person
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_identity_cross_document_row")

_DOC_ONE = "https://example.invalid/synthetic-doc-one.txt"
_DOC_TWO = "https://example.invalid/synthetic-doc-two.txt"


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

def _person(graph: PersonGraph, given: str, surname: str, **attrs) -> Person:
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0)
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _edge(
    graph: PersonGraph, a_id: str, b_id: str, rel_type: str, url: str,
) -> None:
    graph.add_relationship(Relationship(
        type=rel_type,
        person_a=a_id,
        person_b=b_id,
        confidence=1.0,
        evidence=Evidence(
            document_url=url,
            search_name="",
            category="",
            snippet_text="synthetic row",
            pattern_name="synthetic",
        ),
    ))


def _has_edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str) -> bool:
    return any(
        rel.type == rel_type
        and rel.person_a == a_id
        and rel.person_b == b_id
        for rel in graph.relationships()
    )


def _parent_edge_documents(graph: PersonGraph, parent_id: str, child_id: str) -> set[str]:
    return {
        rel.evidence.document_url or ""
        for rel in graph.relationships()
        if rel.type == "parent-child"
        and rel.person_a == parent_id
        and rel.person_b == child_id
    }


def _cross_document_merges(changes) -> list:
    return [
        change for change in changes
        if change.action == "merge-identity" and change.reason == "cross-document-row"
    ]


class RowFamily:
    """The building blocks of one synthetic family-sheet row pair."""

    def __init__(
        self, graph: PersonGraph, father: Person, mother: Person,
        other_mother: Person, co_children: list[Person],
    ):
        self.graph = graph
        self.father = father
        self.mother = mother
        self.other_mother = other_mother
        self.co_children = co_children


def _build_row_graph(
    *,
    first_given: str = "Otto Emil",
    second_given: str = "Otto Oskar",
    first_birth: str = "15 Apr 1919",
    second_birth: str = "15 Apr 1919",
    first_place: str = "Sarata",
    second_place: str = "Sarata",
    first_doc: str = _DOC_ONE,
    second_doc: str = _DOC_TWO,
    co_child_count: int = 2,
    second_parents: str = "same",
    sibling_edge: bool = False,
    first_sex: str | None = None,
    second_sex: str | None = None,
) -> tuple[PersonGraph, RowFamily, Person, Person]:
    """Build a two-document family sheet whose child row differs in a given
    name across the two documents.

    Returns ``(graph, family, first, second)`` where ``first``/``second`` are
    the two candidate identities (either may survive the merge)."""
    graph = PersonGraph()
    father = _person(
        graph, "Gottlieb", "Kienholz",
        birth_year="2 Feb 1880", birth_place="Sarata", sex="M",
    )
    mother = _person(
        graph, "Rosina", "Quellmoor",
        birth_year="3 Mar 1884", birth_place="Sarata", sex="F",
    )
    other_mother = _person(
        graph, "Magdalena", "Dornfeld",
        birth_year="5 May 1888", birth_place="Sarata", sex="F",
    )
    _edge(graph, father.id, mother.id, "spouse", _DOC_ONE)

    first = _person(
        graph, first_given, "Kienholz",
        birth_year=first_birth, birth_place=first_place, sex=first_sex,
    )
    second = _person(
        graph, second_given, "Kienholz",
        birth_year=second_birth, birth_place=second_place, sex=second_sex,
    )

    _edge(graph, father.id, first.id, "parent-child", first_doc)
    _edge(graph, mother.id, first.id, "parent-child", first_doc)

    if second_parents == "same":
        second_father_id, second_mother_id = father.id, mother.id
    elif second_parents == "other":
        second_father_id, second_mother_id = father.id, other_mother.id
    else:  # pragma: no cover - defensive
        raise AssertionError(f"unknown second_parents mode {second_parents!r}")
    _edge(graph, second_father_id, second.id, "parent-child", second_doc)
    _edge(graph, second_mother_id, second.id, "parent-child", second_doc)

    if sibling_edge:
        _edge(graph, first.id, second.id, "sibling", second_doc)

    co_children = []
    for given, birth_year in (("Gustav", "15 Apr 1912"), ("Konrad", "3 Jun 1915"), ("Heinrich", "7 Jul 1922"))[
        :co_child_count
    ]:
        child = _person(graph, given, "Kienholz", birth_year=birth_year, birth_place="Sarata")
        _edge(graph, father.id, child.id, "parent-child", _DOC_ONE)
        _edge(graph, mother.id, child.id, "parent-child", _DOC_ONE)
        co_children.append(child)

    family = RowFamily(graph, father, mother, other_mother, co_children)
    return graph, family, first, second


def _assert_refused(graph, first, second, changes) -> None:
    """Both identities survive and no cross-document merge was recorded."""
    assert first.id in [person.id for person in graph.people()]
    assert second.id in [person.id for person in graph.people()]
    assert _cross_document_merges(changes) == []


# ---------------------------------------------------------------------------
# 1. The merge case
# ---------------------------------------------------------------------------

def test_two_transcriptions_of_one_row_merge_into_one_node():
    graph, family, first, second = _build_row_graph()

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    merges = _cross_document_merges(changes)
    assert len(merges) == 1
    merge = merges[0]
    assert merge.person_id in (first.id, second.id)
    duplicate_id = second.id if merge.person_id == first.id else first.id
    assert merge.related_ids == (duplicate_id,)
    assert merge.birth_year is not None

    survivor = graph.get_person(merge.person_id)
    assert duplicate_id not in [person.id for person in graph.people()]
    assert survivor.given_names == {"Otto Emil", "Otto Oskar"}

    # The reviewer note names both spellings, is name-only (no document text)
    # and reaches the survivor.
    notes = [note for note in survivor.notes if "verify this merge is correct" in note]
    assert len(notes) == 1
    assert "'Otto Emil'" in notes[0] and "'Otto Oskar'" in notes[0]
    assert "synthetic row" not in notes[0]
    assert "example.invalid" not in notes[0]

    # Both documents' parent-child evidence survived the merge.
    for parent in (family.father, family.mother):
        assert _parent_edge_documents(graph, parent.id, survivor.id) == {
            _DOC_ONE, _DOC_TWO,
        }
        assert _has_edge(graph, parent.id, survivor.id, "parent-child")

    # The co-children still hang off the same parents, untouched.
    for child in family.co_children:
        assert _has_edge(graph, family.father.id, child.id, "parent-child")


def test_merge_survivor_keeps_the_richer_identity():
    """The keeper scoring is the duplicate merge's own: fact count first."""
    graph, _family, first, second = _build_row_graph()
    # Give the later-created identity an extra fact so it must win.
    graph.merge_person_attrs(second.id, death_year="2 Aug 1943")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    merges = _cross_document_merges(changes)
    assert len(merges) == 1
    assert merges[0].person_id == second.id
    assert merges[0].related_ids == (first.id,)
    survivor = graph.get_person(second.id)
    assert survivor.death_year == "2 Aug 1943"


# ---------------------------------------------------------------------------
# 2. Refusals -- every ambiguous shape stays two identities
# ---------------------------------------------------------------------------

def test_refuses_when_one_document_lists_both_children():
    """The twin guard: a single document asserting both is two people."""
    graph, _family, first, second = _build_row_graph(
        first_doc=_DOC_ONE, second_doc=_DOC_ONE,
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    _assert_refused(graph, first, second, changes)


def test_refuses_when_day_or_month_differs():
    graph, _family, first, second = _build_row_graph(
        second_birth="16 Apr 1919",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    _assert_refused(graph, first, second, changes)


def test_refuses_year_only_birth_dates():
    """A year-only date is the twin-ambiguous shape, not a full date."""
    graph, _family, first, second = _build_row_graph(
        first_birth="1919", second_birth="1919",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    _assert_refused(graph, first, second, changes)


def test_refuses_differing_birth_places():
    graph, _family, first, second = _build_row_graph(
        second_place="Neu Arcis",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    _assert_refused(graph, first, second, changes)


def test_refuses_a_single_co_child():
    graph, _family, first, second = _build_row_graph(co_child_count=1)

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    _assert_refused(graph, first, second, changes)


def test_refuses_differing_parent_sets():
    graph, _family, first, second = _build_row_graph(second_parents="other")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    _assert_refused(graph, first, second, changes)


def test_refuses_a_direct_sibling_edge():
    graph, _family, first, second = _build_row_graph(sibling_edge=True)

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    _assert_refused(graph, first, second, changes)
    assert _has_edge(graph, first.id, second.id, "sibling")


def test_refuses_when_a_parent_edge_has_no_document_url():
    """A blank document URL cannot be shown to be a different document, so
    the twin guard treats it as a match and refuses."""
    graph, _family, first, second = _build_row_graph(second_doc="")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    _assert_refused(graph, first, second, changes)


def test_refuses_differing_stated_sex():
    graph, _family, first, second = _build_row_graph(
        first_sex="M", second_sex="F",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    _assert_refused(graph, first, second, changes)


# ---------------------------------------------------------------------------
# 3. Idempotency -- a second reconcile call does nothing
# ---------------------------------------------------------------------------

def test_second_reconcile_call_records_no_cross_document_change():
    graph, _family, _first, _second = _build_row_graph()
    first_changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)
    assert len(_cross_document_merges(first_changes)) == 1

    second_changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _cross_document_merges(second_changes) == []


# ---------------------------------------------------------------------------
# 4. Interaction pins: index, versions, split suffix
# ---------------------------------------------------------------------------

def test_merge_consolidates_the_identity_index_to_one_key():
    graph, _family, first, second = _build_row_graph()

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)
    survivor_id = _cross_document_merges(changes)[0].person_id
    merged_id = second.id if survivor_id == first.id else first.id

    keys = [
        key for key, person_id in graph._identity_index.items()
        if person_id == survivor_id
    ]
    assert len(keys) == 1
    assert keys[0][2] is None  # the canonical unsuffixed key
    assert all(person_id != merged_id for person_id in graph._identity_index.values())


def test_merge_bumps_both_version_counters():
    graph, _family, first, second = _build_row_graph()
    identity_before = graph._identity_version
    topology_before = graph._topology_version

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)
    assert len(_cross_document_merges(changes)) == 1

    assert graph._identity_version > identity_before
    assert graph._topology_version > topology_before


def test_merge_removes_the_duplicate_from_every_topology_set():
    graph, _family, first, second = _build_row_graph()
    assert second.id in graph._people

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)
    merged_id = _cross_document_merges(changes)[0].related_ids[0]

    assert merged_id not in graph._people
    assert not graph._parent_child_graph.has_node(merged_id)
    assert merged_id not in graph._generation
    assert merged_id not in graph._phase2_descendants


def test_merge_consolidates_a_split_off_suffix_to_one_unsuffixed_key():
    """A duplicate created under a split identity suffix still consolidates
    to exactly one canonical (unsuffixed) key after the merge."""
    graph = PersonGraph()
    father = _person(
        graph, "Gottlieb", "Kienholz",
        birth_year="2 Feb 1880", birth_place="Sarata", sex="M",
    )
    mother = _person(
        graph, "Rosina", "Quellmoor",
        birth_year="3 Mar 1884", birth_place="Sarata", sex="F",
    )
    co_one = _person(graph, "Gustav", "Kienholz", birth_year="15 Apr 1912")
    co_two = _person(graph, "Konrad", "Kienholz", birth_year="3 Jun 1915")
    for child in (co_one, co_two):
        _edge(graph, father.id, child.id, "parent-child", _DOC_ONE)
        _edge(graph, mother.id, child.id, "parent-child", _DOC_ONE)

    first = _person(
        graph, "Otto Emil", "Kienholz",
        birth_year="15 Apr 1919", birth_place="Sarata",
    )
    second = graph.get_or_create_person(
        "Otto Oskar", "Kienholz", _VARIANTS, 0, identity_suffix="1919",
    )
    graph.merge_person_attrs(second.id, birth_year="15 Apr 1919", birth_place="Sarata")
    _edge(graph, father.id, first.id, "parent-child", _DOC_ONE)
    _edge(graph, mother.id, first.id, "parent-child", _DOC_ONE)
    _edge(graph, father.id, second.id, "parent-child", _DOC_TWO)
    _edge(graph, mother.id, second.id, "parent-child", _DOC_TWO)

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    merges = _cross_document_merges(changes)
    assert len(merges) == 1
    survivor_id = merges[0].person_id
    keys = [
        key for key, person_id in graph._identity_index.items()
        if person_id == survivor_id
    ]
    assert len(keys) == 1
    assert keys[0][2] is None


def test_pair_already_merged_as_a_same_name_duplicate_is_not_double_merged():
    """A candidate pair whose duplicate vanished in the same-name merge (or
    any earlier sub-pass) is skipped without raising."""
    graph, _family, first, second = _build_row_graph()
    # Simulate an earlier sub-pass removing the duplicate before sub-pass 7
    # runs: the candidate list is rebuilt from live people, so the vanished
    # id contributes no pair.
    graph._merge_identity(first.id, second.id, "duplicate-identity", [], _LOG)
    before = graph._identity_version

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _cross_document_merges(changes) == []
    assert only_person_named(graph, "Otto") is not None
    assert graph._identity_version >= before


def test_same_name_merge_removes_the_hollow_restatement_first():
    """The duplicate-merge sub-pass runs BEFORE sub-pass 7, so a hollow
    same-named restatement is already gone when the cross-document candidate
    set is built: exactly one duplicate merge and exactly one cross-document
    merge are recorded, both on live ids, and nothing raises."""
    graph, _family, first, second = _build_row_graph()
    # A hollow restatement of the second identity, minted into its own
    # (suffixed) node by an earlier pass and carrying no facts and no edges.
    ghost = graph.get_or_create_person(
        "Otto Oskar", "Kienholz", _VARIANTS, 0, identity_suffix="1919",
    )
    assert ghost.id not in (first.id, second.id)

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    same_name = [
        change for change in changes
        if change.action == "merge-identity" and change.reason == "duplicate-identity"
    ]
    assert len(same_name) == 1
    assert ghost.id in (same_name[0].person_id, *same_name[0].related_ids)
    assert ghost.id not in graph._people

    cross = _cross_document_merges(changes)
    assert len(cross) == 1
    touched = {cross[0].person_id, *cross[0].related_ids}
    assert ghost.id not in touched
    assert first.id in touched or second.id in touched
    assert len([person for person in graph.people()
                if person.primary_surname == "Kienholz"
                and person.primary_given.startswith("Otto")]) == 1


def test_cross_document_pass_ignores_a_duplicate_removed_mid_pass():
    """Two eligible pairs in one group: the first merge must not leave a
    stale id for the second iteration, and no id may be merged twice."""
    graph, family, first, second = _build_row_graph()
    # A third transcription of the same row (third document) so the group
    # holds three ids and the pass has to re-read the live candidate list.
    third = _person(
        graph, "Otto Wilhelm", "Kienholz",
        birth_year="15 Apr 1919", birth_place="Sarata",
    )
    third_doc = "https://example.invalid/synthetic-doc-three.txt"
    _edge(graph, family.father.id, third.id, "parent-child", third_doc)
    _edge(graph, family.mother.id, third.id, "parent-child", third_doc)

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    cross = _cross_document_merges(changes)
    merged_away = [
        person_id for change in cross for person_id in change.related_ids
    ]
    # Every id is merged at most once and every ledger id was live when it
    # was recorded; the pass never raises on the ids a prior merge removed.
    assert len(merged_away) == len(set(merged_away))
    assert all(change.person_id in graph._people for change in cross)
    survivors = [person for person in graph.people()
                 if person.primary_surname == "Kienholz"
                 and person.primary_given.startswith("Otto")]
    assert len(survivors) == 1
    assert {first.id, second.id, third.id} >= {
        person_id for change in cross
        for person_id in (change.person_id, *change.related_ids)
    }


def only_person_named(graph: PersonGraph, given_prefix: str) -> Person | None:
    matches = [
        person for person in graph.people()
        if person.primary_given.startswith(given_prefix)
    ]
    assert len(matches) == 1
    return matches[0]
