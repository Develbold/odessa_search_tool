"""The cleaned same-name duplicate collapses to one identity (M060/S04 T01).

S02 removed the borrowed death and the parent harvest that made a same-named
child's identity look independent; S03 stopped new spouse/relative edges from
being resolved onto the wrong same-named endpoint and added a post-crawl
repair for edges already recorded that way. What is left of the measured
1882 Johann duplicate (P27 / P4873) is a node that states the same birth data
and the same parent pair as its survivor and carries no family of its own --
exactly the redundant restatement ``_duplicate_merge_allowed`` is for.

Two behaviours are pinned here:

1. The cleaned shape merges in the pass that sees it: one survivor, both
   recorded spellings, one child set, ``reason=duplicate-identity``.
2. A duplicate whose only family structure was a BORROWED spouse edge is
   hollow only after sub-pass 4 moves that edge onto the identity its source
   row describes. Sub-pass 3's earlier refusal was correct when it ran, so the
   merge is re-run once the repair has acted. The re-run uses the same
   conservative predicate -- no tolerance is relaxed and no similarity
   measure is added -- so the controls below still hold: a duplicate with a
   distinct dated death, a conflicting parent pair, or a family of its own
   stays a separate person, and two data-bearing same-name fathers are never
   collapsed.

Every name here comes from the committed synthetic pool (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_same_name_duplicate_rejoin")
_URL = "https://example.invalid/synthetic-duplicate-rejoin.txt"

_GIVEN, _SURNAME = "Johann", "Kienholz"
_SPELLING = "Johannes"
_FATHER = ("Michael", "Kienholz")
_MOTHER = ("Anna", "Moosbeck")
_WIFE = ("Johanna", "Braun")
_1888_WIFE = ("Elisabetha", "Dornfeld")
# The 1882 family's own six children (pool given names, plausible years for a
# b. 1882 father).
_CHILDREN = (
    ("Christiana", "1903"),
    ("Magdalene", "1905"),
    ("Sophia", "1907"),
    ("Wilhelm", "1909"),
    ("Johannes", "1911"),
    ("Friedrich", "1913"),
)


def _person(
    graph: PersonGraph, given: str, surname: str, *,
    suffix: str | None = None, **attrs,
):
    person = graph.get_or_create_person(
        given, surname, _VARIANTS, 0, identity_suffix=suffix,
    )
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str, **evidence):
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
            **evidence,
        ),
    ))


def _changes(changes, action, reason=None):
    return [
        change for change in changes
        if change.action == action and (reason is None or change.reason == reason)
    ]


def _same_named(graph: PersonGraph, *years: str):
    """The same-name adult identities under test, filtered by the birth year
    they state (a child called Johannes is a different person, not a member
    of the adult identity group)."""
    wanted = years or ("1882",)
    return [
        person for person in graph.people()
        if person.primary_surname == _SURNAME
        and person.primary_given in {_GIVEN, _SPELLING}
        and person.birth_year is not None
        and any(year in person.birth_year for year in wanted)
    ]


def _cleaned_shape() -> tuple[PersonGraph, object, object]:
    """The cleaned 1882 duplicate: same name spelling pair, same stated birth
    data, the same parent pair, and -- after S02/S03 removed the borrowed
    death and spouse -- no family of its own. The survivor carries the wife
    and the six children."""
    graph = PersonGraph()
    father = _person(graph, *_FATHER, birth_year="1855", sex="M")
    mother = _person(graph, *_MOTHER, birth_year="1858", sex="F")
    # The measured shape exactly: the DEFAULT (unsuffixed) identity and a
    # second node minted under the explicit "1882" identity key while the
    # default wrongly carried a contradictory datum. Both now state the same
    # birth data, so the suffix key is the only thing keeping them apart.
    keeper = _person(
        graph, _GIVEN, _SURNAME,
        birth_year="1 Jan 1882", birth_place="Sarata", sex="M",
    )
    duplicate = _person(
        graph, _SPELLING, _SURNAME, suffix="1882",
        birth_year="1 Jan 1882", birth_place="Sarata", sex="M",
    )
    for person in (keeper, duplicate):
        _edge(graph, father.id, person.id, "parent-child")
        _edge(graph, mother.id, person.id, "parent-child")
    wife = _person(graph, *_WIFE, birth_year="1884", sex="F")
    _edge(graph, keeper.id, wife.id, "spouse")
    for given, year in _CHILDREN:
        child = _person(graph, given, _SURNAME, suffix=year, birth_year=year)
        _edge(graph, keeper.id, child.id, "parent-child")
    return graph, keeper, duplicate


# ---------------------------------------------------------------------------
# 1. The cleaned shape merges in the pass that sees it
# ---------------------------------------------------------------------------

def test_cleaned_1882_duplicate_collapses_to_one_identity():
    graph, keeper, duplicate = _cleaned_shape()
    assert keeper.id != duplicate.id

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    merges = _changes(changes, "merge-identity", "duplicate-identity")
    assert len(merges) == 1, [change.action for change in changes]
    assert merges[0].person_id == keeper.id
    assert merges[0].related_ids == (duplicate.id,)

    # One survivor, carrying both recorded spellings.
    survivors = _same_named(graph)
    assert len(survivors) == 1, [p.display_name() for p in survivors]
    survivor = survivors[0]
    assert survivor.id == keeper.id
    assert {_GIVEN, _SPELLING} <= survivor.given_names
    assert duplicate.id not in {person.id for person in graph.people()}

    # One child set: six children, each attached exactly once.
    children = graph.children_of(survivor.id)
    assert len(children) == len(_CHILDREN)
    assert {graph.get_person(cid).primary_given for cid in children} == {
        given for given, _ in _CHILDREN
    }
    # Johanna Braun is still the one recorded union.
    spouse_ids = graph.spouses_of(survivor.id)
    assert len(spouse_ids) == 1
    assert graph.get_person(spouse_ids[0]).display_name() == " ".join(_WIFE)


def test_rejoin_is_idempotent():
    graph, _, _ = _cleaned_shape()
    graph.reconcile_family_consistency(_VARIANTS, _LOG)
    before = (
        len(graph.people()),
        sorted(rel.person_a + rel.person_b for rel in graph.relationships()),
    )

    assert graph.reconcile_family_consistency(_VARIANTS, _LOG) == []
    after = (
        len(graph.people()),
        sorted(rel.person_a + rel.person_b for rel in graph.relationships()),
    )
    assert after == before


# ---------------------------------------------------------------------------
# 2. A duplicate hollow only AFTER the spouse repair still merges
# ---------------------------------------------------------------------------

def test_duplicate_holding_only_the_borrowed_union_merges_after_the_repair():
    """The measured ordering defect: sub-pass 3 ran while the duplicate still
    carried the borrowed spouse edge, so it had family structure and was
    refused; sub-pass 4 then moved that edge onto the 1888 identity the
    source row actually describes, leaving the duplicate hollow. One pass
    must still end as one identity -- a second crawl-level call is not
    available in the field."""
    graph, keeper, duplicate = _cleaned_shape()
    # The 1888 identity its source row describes, positively agreeing with
    # the edge's own stated data (year and place), while the 1882 duplicate
    # it was resolved onto contradicts it.
    johannes_1888 = _person(
        graph, _SPELLING, _SURNAME, suffix="1888",
        birth_year="1 Jan 1888", birth_place="Arzis", sex="M",
    )
    wife_1888 = _person(graph, *_1888_WIFE, birth_year="1890", sex="F")
    # The borrowed union sits on the DUPLICATE, stamped with the row's own
    # reading -- the P27--P335 shape S03 T03 repairs.
    _edge(
        graph, duplicate.id, wife_1888.id, "spouse",
        candidate_person_id=duplicate.id,
        candidate_birth_year="1 Jan 1888",
        candidate_birth_place="Arzis",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    moves = _changes(changes, "reassign-spouse")
    assert len(moves) == 1, [change.action for change in changes]
    assert moves[0].person_id == johannes_1888.id

    merges = _changes(changes, "merge-identity", "duplicate-identity")
    assert len(merges) == 1, [change.action for change in changes]
    assert merges[0].related_ids == (duplicate.id,)
    # The repair ran BEFORE the merge that its move made possible.
    assert [c.action for c in changes] == ["reassign-spouse", "merge-identity"]

    survivors = _same_named(graph, "1882", "1888")
    # The 1882 identity (merged) and the 1888 identity stay two people.
    assert len(survivors) == 2, [p.display_name() for p in survivors]
    merged = next(p for p in survivors if p.id == keeper.id)
    assert merged.birth_place == "Sarata"
    assert len(graph.spouses_of(merged.id)) == 1
    assert len(graph.children_of(merged.id)) == len(_CHILDREN)
    # Elisabetha moved with the edge onto the 1888 identity.
    assert wife_1888.id in graph.spouses_of(johannes_1888.id)
    assert duplicate.id not in {person.id for person in graph.people()}


# ---------------------------------------------------------------------------
# Controls: the predicate stays conservative
# ---------------------------------------------------------------------------

def test_duplicate_with_a_distinct_dated_death_is_not_merged():
    """Two distinct dated death events are two people (the R099 split
    signal), never a duplicate restatement -- even when every other datum
    agrees."""
    graph, keeper, duplicate = _cleaned_shape()
    graph.merge_person_attrs(duplicate.id, death_year="1 Jan 1950")
    graph.merge_person_attrs(keeper.id, death_year="1 Jan 1960")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "merge-identity", "duplicate-identity") == []
    assert len(_same_named(graph)) == 2


def test_duplicate_with_a_conflicting_parent_pair_is_not_merged():
    """A different recorded mother is a different person; two non-empty,
    disagreeing parent sets are never collapsed."""
    graph, keeper, duplicate = _cleaned_shape()
    other_mother = _person(graph, "Ida", "Dornfeld", birth_year="1862", sex="F")
    _edge(graph, other_mother.id, duplicate.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "merge-identity", "duplicate-identity") == []
    assert len(_same_named(graph)) == 2


def test_duplicate_with_its_own_family_is_not_merged():
    """A second wife and children of its own is independent family
    structure: hollow-ness is the licence to collapse, never the shared
    name alone."""
    graph, keeper, duplicate = _cleaned_shape()
    own_wife = _person(graph, "Marta", "Moosbeck", birth_year="1886", sex="F")
    _edge(graph, duplicate.id, own_wife.id, "spouse")
    own_child = _person(
        graph, "Gottlieb", _SURNAME, suffix="1915", birth_year="1915",
    )
    _edge(graph, duplicate.id, own_child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "merge-identity", "duplicate-identity") == []
    assert len(_same_named(graph)) == 2
    assert own_child.id in graph.children_of(duplicate.id)


def test_two_data_bearing_same_name_fathers_are_never_merged():
    """Two same-named fathers, each with its own wife, children and stated
    birth data, share no relative: the choice between them would be a guess
    (INV-02)."""
    graph = PersonGraph()
    # Two non-year suffixes, so the index keys stay distinct while both
    # nodes state the same birth data (a year-bearing suffix would
    # canonicalize onto the other node's key and not mint a second person).
    first = _person(
        graph, _GIVEN, _SURNAME, suffix="first",
        birth_year="1 Jan 1882", birth_place="Sarata", sex="M",
    )
    second = _person(
        graph, _GIVEN, _SURNAME, suffix="second",
        birth_year="1 Jan 1882", birth_place="Sarata", sex="M",
    )
    assert first.id != second.id
    for father, wife_name, child_name, child_year in (
        (first, "Johanna", "Christiana", "1903"),
        (second, "Marta", "Gottlieb", "1904"),
    ):
        wife = _person(graph, wife_name, "Braun", birth_year="1884", sex="F")
        _edge(graph, father.id, wife.id, "spouse")
        child = _person(
            graph, child_name, _SURNAME, suffix=child_year, birth_year=child_year,
        )
        _edge(graph, father.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "merge-identity", "duplicate-identity") == []
    assert len(_same_named(graph)) == 2


# ---------------------------------------------------------------------------
# M080/S03: a duplicate of the FATHER must not be folded into the
# father's dateless same-named CHILD.
#
# The measured family-sheet shape: the father states b.1841/d.1908, the
# children list carries a year-less same-named row (place only), and the
# crawl splits that row to `distinct-from-{father}` with both parent edges.
# Other documents leave duplicate nodes of the father in the same name
# group. A content-equality duplicate merge of one of those into the child
# re-imports the father's vitals and re-forms the father-as-own-child pair
# (the @I16@/@I278@ shape). The guard is content-specific -- a duplicate of
# the CHILD still merges (pinned above) -- and refuses only the
# parent-content-into-child fold.
# ---------------------------------------------------------------------------

def test_father_duplicate_is_not_folded_into_his_place_only_same_named_child():
    graph = PersonGraph()
    father = _person(
        graph, "Gottlieb", "Ehrenhold",
        birth_year="9 Nov 1841", birth_place="Lichtental",
        death_year="1908", death_place="Lichtental", sex="M",
    )
    father_duplicate = _person(
        graph, "Gottlieb", "Ehrenhold",
        suffix="1841",
        birth_year="9 Nov 1841", birth_place="Lichtental",
        death_year="1908", death_place="Lichtental", sex="M",
    )
    mother = _person(
        graph, "Rosina", "Moosbeck",
        birth_year="22 Nov 1844", birth_place="Lichtental", sex="F",
    )
    child = _person(
        graph, "Gottlieb", "Ehrenhold",
        suffix=f"distinct-from-{father.id}",
        birth_place="Lichtental", sex="M",
    )
    _edge(graph, father.id, child.id, "parent-child")
    _edge(graph, mother.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)
    merges = _changes(changes, "merge-identity", "duplicate-identity")

    assert all(
        {change.person_id, *change.related_ids} != {child.id, father_duplicate.id}
        and not (
            change.person_id == child.id
            and father_duplicate.id in change.related_ids
        )
        and not (
            change.person_id == father_duplicate.id
            and child.id in change.related_ids
        )
        for change in merges
    ), [change.action for change in changes]

    # The child keeps only its own stated place -- never the father's year
    # or death -- so its content id stays different and E4b cannot form.
    surviving_child = graph.get_person(child.id)
    assert surviving_child.birth_year is None
    assert surviving_child.death_year is None and surviving_child.death_place is None
    assert surviving_child.birth_place == "Lichtental"
    assert graph.person_stable_id(surviving_child) != graph.person_stable_id(
        graph.get_person(father.id),
    )
    # Both parent edges still point at the child identity.
    assert set(graph.parents_of(child.id)) == {father.id, mother.id}
