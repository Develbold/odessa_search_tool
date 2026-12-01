"""M077: the same-content duplicate evidence classes.

``PersonGraph._identity_evidence`` is the single decision the same-content
duplicate collapse is built on.  It names the positive link that proves two
same-name identities are one person's records:

* ``IDENTITY_EVIDENCE_EXACT`` -- identical complete birth data;
* ``IDENTITY_EVIDENCE_FRAGMENT`` -- one side is a family-less fragment whose
  recorded parent names are a subset of the fuller node's (a dropped cell,
  not a different statement); and
* ``IDENTITY_EVIDENCE_UNION`` -- two family-bearing nodes whose recorded
  families are the two halves of one union.

The legacy guards for two real people still refuse: a direct edge, a stated
different parent, differing birth years, disjoint surviving families, two
dated death events, and a third data-bearing account the fragment could
equally restate.

This battery pins each class through the shipped public surface
(``get_or_create_person`` / ``merge_person_attrs`` / ``add_relationship``
then ``reconcile_family_consistency``), the same surface the crawl writes
through, plus the negative guards and the field rollback.

INV-05: every person, surname and place here is synthetic.
"""

from __future__ import annotations

import logging

from odessa_tool.graph import (
    IDENTITY_EVIDENCE_EXACT,
    IDENTITY_EVIDENCE_FRAGMENT,
    IDENTITY_EVIDENCE_UNION,
    PersonGraph,
    build_parent_statement,
)
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_identity_evidence")

_DOC = "https://example.invalid/m077-identity-evidence.txt"

SUBJECT = ("Gerhard", "Heidegrund")
PLACE = "Sarata"
OTHER_PLACE = "Alt Arcis"
FATHER = ("Jakob", "Heidegrund")
MOTHER = ("Katharina", "Lichtenfeld")
OTHER_PARENT = ("Ida", "Dornfeld")
WIFE = ("Marta", "Moosbeck")
OTHER_WIFE = ("Lena", "Winteraue")
OLDER_HUSBAND = ("Gottlieb", "Kienholz")
YOUNGER_HUSBAND = ("Christian", "Kienholz")


def _evidence(url: str = _DOC) -> Evidence:
    return Evidence(
        document_url=url,
        search_name="",
        category="",
        snippet_text="fixture",
        pattern_name="synthetic",
    )


def _person(graph, name, birth_year=None, *, suffix=None, sex=None, place=None):
    given, surname = name
    person = graph.get_or_create_person(
        given, surname, VARIANTS, 0, identity_suffix=suffix,
    )
    attrs = {}
    if birth_year:
        attrs["birth_year"] = birth_year
    if place:
        attrs["birth_place"] = place
    if sex:
        attrs["sex"] = sex
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _link(graph, parent, child, *, statement=None, url=_DOC):
    graph.add_relationship(Relationship(
        type="parent-child",
        person_a=parent.id,
        person_b=child.id,
        confidence=0.9,
        evidence=_evidence(url),
        parent_statement=statement,
    ))


def _statement(name, birth_year=None, place=None):
    return build_parent_statement(
        name[0], name[1], birth_year, place, VARIANTS,
    )


def _marry(graph, first, second):
    graph.add_relationship(Relationship(
        type="spouse",
        person_a=first.id,
        person_b=second.id,
        confidence=0.9,
        evidence=_evidence(),
    ))


def _merges(changes):
    return [
        change for change in changes
        if change.action == "merge-identity"
    ]


def _survivors(graph, given=SUBJECT[0], surname=SUBJECT[1]):
    return [
        person for person in graph.people()
        if (person.primary_given, person.primary_surname) == (given, surname)
    ]


def _fragment_pair(
    *, fragment_parents=(FATHER,), account_parents=(FATHER, MOTHER),
    fragment_year=None, fragment_place=PLACE,
):
    """One account (full pair, wife, children) plus a family-less fragment
    with the same name and birth data, recording a subset of the parents."""
    graph = PersonGraph()
    nodes = {}
    for name, year in {
        FATHER: "1840",
        MOTHER: "1845",
        OTHER_PARENT: "1842",
        WIFE: "1884",
    }.items():
        nodes[name] = _person(graph, name, year)
    account = _person(
        graph, SUBJECT, "1 Jan 1882", place=PLACE, sex="M",
    )
    for name in account_parents:
        _link(graph, nodes[name], account, statement=_statement(name))
    _marry(graph, account, nodes[WIFE])
    for given, year in (("Marta", "1903"), ("Christiana", "1905")):
        child = _person(graph, (given, SUBJECT[1]), year, suffix=year)
        _link(graph, account, child)
    # The fragment states no birth year (the date-less register row shape);
    # the shared parent name is its positive identity link.
    fragment = _person(
        graph, SUBJECT, fragment_year, suffix="frag",
        place=fragment_place, sex="M",
    )
    for name in fragment_parents:
        _link(graph, nodes[name], fragment, statement=_statement(name))
    return graph, account, fragment, nodes


# ---------------------------------------------------------------------------
# FRAGMENT: the dropped-parent-cell shape (the reported duplicate family)
# ---------------------------------------------------------------------------

def test_fragment_with_a_dropped_parent_cell_merges():
    graph, account, fragment, nodes = _fragment_pair(fragment_parents=(FATHER,))

    evidence = graph._identity_evidence(
        account.id, fragment.id, [account.id, fragment.id], VARIANTS,
    )
    assert evidence == IDENTITY_EVIDENCE_FRAGMENT

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert len(_merges(changes)) == 1
    survivors = _survivors(graph)
    assert len(survivors) == 1
    survivor = survivors[0]
    assert {graph.get_person(pid).primary_given for pid in graph.parents_of(survivor.id)} == {
        FATHER[0], MOTHER[0],
    }
    assert graph.spouses_of(survivor.id) == [nodes[WIFE].id]


def test_date_less_fragment_merges_into_a_dated_account():
    """The date-less register row (no birth year) is a fragment of the dated
    account, not a second person: missing data is silence, a shared parent
    name is the positive link."""
    graph, account, fragment, nodes = _fragment_pair()
    graph.merge_person_attrs(account.id, birth_year="1880")

    evidence = graph._identity_evidence(
        account.id, fragment.id, [account.id, fragment.id], VARIANTS,
    )
    assert evidence == IDENTITY_EVIDENCE_FRAGMENT

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)
    assert len(_merges(changes)) == 1
    assert len(_survivors(graph)) == 1


# ---------------------------------------------------------------------------
# EXACT_CONTENT: identical complete birth data
# ---------------------------------------------------------------------------

def test_identical_complete_birth_data_merges():
    graph = PersonGraph()
    wife = _person(graph, WIFE, "1884", sex="F")
    account = _person(graph, SUBJECT, "1 Jan 1882", place=PLACE, sex="M")
    _marry(graph, account, wife)
    child = _person(graph, ("Marta", SUBJECT[1]), "1903", suffix="1903")
    _link(graph, account, child)
    twin = _person(graph, SUBJECT, "1 Jan 1882", suffix="twin", place=PLACE, sex="M")

    evidence = graph._identity_evidence(
        account.id, twin.id, [account.id, twin.id], VARIANTS,
    )
    assert evidence == IDENTITY_EVIDENCE_EXACT

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)
    assert len(_merges(changes)) == 1
    assert len(_survivors(graph)) == 1


# ---------------------------------------------------------------------------
# UNION_HALVES: one node holds the spouse, the other the children
# ---------------------------------------------------------------------------

def test_spouse_and_children_split_across_duplicates_merge():
    graph = PersonGraph()
    wife = _person(graph, WIFE, "1884", sex="F")
    husband_with_children = _person(
        graph, SUBJECT, "1 Jan 1882", place=PLACE, sex="M",
    )
    for given, year in (("Marta", "1903"), ("Christiana", "1905")):
        child = _person(graph, (given, SUBJECT[1]), year, suffix=year)
        _link(graph, husband_with_children, child)
        _link(graph, wife, child)
    husband_with_spouse = _person(
        graph, SUBJECT, "1882", suffix="spouse", place=PLACE, sex="M",
    )
    _marry(graph, husband_with_spouse, wife)

    evidence = graph._identity_evidence(
        husband_with_children.id, husband_with_spouse.id,
        [husband_with_children.id, husband_with_spouse.id], VARIANTS,
    )
    assert evidence == IDENTITY_EVIDENCE_UNION

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)
    assert len(_merges(changes)) == 1
    survivor = _survivors(graph)[0]
    assert graph.spouses_of(survivor.id) == [wife.id]
    assert len(graph.children_of(survivor.id)) == 2


# ---------------------------------------------------------------------------
# The negative guards: two real people stay split
# ---------------------------------------------------------------------------

def test_a_stated_different_parent_stays_split():
    graph, account, fragment, _ = _fragment_pair(
        fragment_parents=(OTHER_PARENT,),
    )
    assert graph._identity_evidence(
        account.id, fragment.id, [account.id, fragment.id], VARIANTS,
    ) is None
    assert _merges(graph.reconcile_family_consistency(VARIANTS, _LOG)) == []
    assert len(_survivors(graph)) == 2


def test_a_third_stated_parent_is_not_a_missing_cell():
    """The fragment CARRYING an extra parent is a different statement (and a
    structurally invalid third parent), never a dropped cell."""
    graph, account, fragment, _ = _fragment_pair()
    extra = _person(graph, OTHER_PARENT, "1842", sex="F")
    _link(graph, extra, fragment, statement=_statement(OTHER_PARENT))
    assert graph._identity_evidence(
        account.id, fragment.id, [account.id, fragment.id], VARIANTS,
    ) is None


def test_differing_birth_years_stay_split():
    graph, account, fragment, _ = _fragment_pair()
    graph.merge_person_attrs(fragment.id, birth_year="1 Jan 1890")
    assert graph._identity_evidence(
        account.id, fragment.id, [account.id, fragment.id], VARIANTS,
    ) is None


def test_two_surviving_families_without_a_union_stay_split():
    graph = PersonGraph()
    first = _person(graph, SUBJECT, "1 Jan 1882", place=PLACE, sex="M")
    first_wife = _person(graph, WIFE, "1884", sex="F")
    _marry(graph, first, first_wife)
    first_child = _person(graph, ("Marta", SUBJECT[1]), "1903", suffix="1903")
    _link(graph, first, first_child)
    second = _person(graph, SUBJECT, "1 Jan 1882", suffix="other", place=PLACE, sex="M")
    second_wife = _person(graph, OTHER_WIFE, "1886", sex="F")
    _marry(graph, second, second_wife)
    second_child = _person(graph, ("Gottlieb", SUBJECT[1]), "1905", suffix="1905")
    _link(graph, second, second_child)

    assert graph._identity_evidence(
        first.id, second.id, [first.id, second.id], VARIANTS,
    ) is None
    assert _merges(graph.reconcile_family_consistency(VARIANTS, _LOG)) == []


def test_two_distinct_death_events_stay_split():
    graph, account, fragment, _ = _fragment_pair()
    graph.merge_person_attrs(account.id, death_year="1950")
    graph.merge_person_attrs(fragment.id, death_year="1930")
    assert graph._identity_evidence(
        account.id, fragment.id, [account.id, fragment.id], VARIANTS,
    ) is None


def test_a_direct_edge_stays_split():
    graph, account, fragment, _ = _fragment_pair()
    _marry(graph, account, fragment)
    assert graph._identity_evidence(
        account.id, fragment.id, [account.id, fragment.id], VARIANTS,
    ) is None


def test_a_third_competing_account_keeps_the_fragment_split():
    """The fragment states no place, so it could restate either account.
    Picking one would be a guess (INV-02)."""
    graph, account, fragment, _ = _fragment_pair(fragment_place=None)
    other = _person(
        graph, SUBJECT, "1 Jan 1882", suffix="other", place=OTHER_PLACE, sex="M",
    )
    group = [account.id, fragment.id, other.id]
    assert graph._identity_evidence(
        account.id, fragment.id, group, VARIANTS,
    ) is None


# ---------------------------------------------------------------------------
# A merged impossible spouse edge is withheld, not created
# ---------------------------------------------------------------------------

def test_moved_generation_gap_spouse_edge_is_withheld_not_created():
    graph = PersonGraph()
    older = _person(graph, OLDER_HUSBAND, "1854", sex="M")
    younger = _person(graph, YOUNGER_HUSBAND, "1925", sex="M")
    # Account A: the real wife and two children fathered by `older`.
    account = _person(graph, SUBJECT, "14 May 1857", place=PLACE, sex="F")
    _marry(graph, account, older)
    for given, year in (("Marta", "1880"), ("Christiana", "1882")):
        child = _person(graph, (given, SUBJECT[1]), year, suffix=year)
        _link(graph, older, child)
        _link(graph, account, child)
    # Duplicate B: the wrong-generation spouse edge plus one child fathered
    # by `older`.
    duplicate = _person(
        graph, SUBJECT, "14 May 1857", suffix="dup", place=PLACE, sex="F",
    )
    _marry(graph, duplicate, younger)
    child = _person(graph, ("Gottlieb", SUBJECT[1]), "1884", suffix="1884")
    _link(graph, older, child)
    _link(graph, duplicate, child)

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert len(_merges(changes)) == 1
    survivor = _survivors(graph)[0]
    assert survivor.id == account.id
    assert graph.spouses_of(survivor.id) == [older.id]
    assert younger.id not in graph.spouses_of(survivor.id)
    withheld = [
        change for change in changes
        if change.action == "withhold-spouse"
        and change.reason == "moved-generation-gap"
    ]
    assert len(withheld) == 1
    assert any("cannot be one marriage" in note for note in survivor.notes)
    assert any("cannot be one marriage" in note for note in younger.notes)


# ---------------------------------------------------------------------------
# Rollback and idempotency
# ---------------------------------------------------------------------------

def test_field_rollback_restores_the_legacy_refusal():
    graph, account, fragment, _ = _fragment_pair()
    assert graph._duplicate_merge_allowed(
        account.id, fragment.id, [account.id, fragment.id],
        variant_table=VARIANTS, same_content_duplicate_merge=False,
    ) is False

    changes = graph.reconcile_family_consistency(
        VARIANTS, _LOG, same_content_duplicate_merge=False,
    )
    assert _merges(changes) == []
    assert len(_survivors(graph)) == 2


def test_a_second_reconcile_is_idempotent():
    graph, _, _, _ = _fragment_pair()
    graph.reconcile_family_consistency(VARIANTS, _LOG)
    before = (
        len(graph.people()),
        sorted(rel.person_a + rel.person_b for rel in graph.relationships()),
    )
    assert graph.reconcile_family_consistency(VARIANTS, _LOG) == []
    after = (
        len(graph.people()),
        sorted(rel.person_a + rel.person_b for rel in graph.relationships()),
    )
    assert after == before


def test_generation_impossible_spouse_only_fragment_merges_as_exact_content():
    """The measured grandparent-derivation shape: a same-named fragment holds
    only one spouse edge to a partner born more than a generation away and no
    children. That is not a second family; the pair is EXACT_CONTENT and the
    merge withholds the impossible edge."""
    graph = PersonGraph()
    older = _person(graph, OLDER_HUSBAND, "1854", sex="M")
    younger = _person(graph, YOUNGER_HUSBAND, "1925", sex="M")
    account = _person(graph, SUBJECT, "14 May 1857", place=PLACE, sex="F")
    _marry(graph, account, older)
    for given, year in (("Marta", "1880"), ("Christiana", "1882")):
        child = _person(graph, (given, SUBJECT[1]), year, suffix=year)
        _link(graph, older, child)
        _link(graph, account, child)
    fragment = _person(
        graph, SUBJECT, "14 May 1857", suffix="frag", place=PLACE, sex="F",
    )
    _marry(graph, fragment, younger)

    assert graph._only_implausible_spouse_family(fragment.id) is True
    assert graph._identity_evidence(
        account.id, fragment.id, [account.id, fragment.id], VARIANTS,
    ) == IDENTITY_EVIDENCE_EXACT

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)
    assert len(_merges(changes)) == 1
    survivor = _survivors(graph)[0]
    assert survivor.id == account.id
    assert graph.spouses_of(survivor.id) == [older.id]
    assert younger.id not in graph.spouses_of(survivor.id)
    assert any(
        change.action == "withhold-spouse"
        and change.reason == "moved-generation-gap"
        for change in changes
    )
