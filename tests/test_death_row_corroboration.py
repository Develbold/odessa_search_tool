"""The death-row corroboration predicate (M094/S01 T02, R165).

A dated death row in a columnar register (or a GEDLIST death line) states only
the deceased's name and the event; it carries no birth data of its own. Name
alone cannot choose between two same-named identities -- the measured shape is
the b.1809 father's 28 Dec 1864 death (event place "Neu Arcis", stated origin
"Poland") merging onto his b.1844 Neu Arcis son. ``PersonGraph.
death_row_corroborates_identity`` therefore requires a POSITIVE, equality-only
statement before an existing identity may receive such a death:

* the row's stated ORIGIN equals the identity's recorded birth place
  (``normalize_place``-equal, both stated);
* the row's own stated birth data positively agrees with the identity's
  recorded birth data (``_fact_positively_agrees_with_variant``: every stated
  pair conflict-free and at least one pair equal);
* a name in the row's parent cells resolves to one of the identity's recorded
  parents.

Missing data is silence, never agreement, and no similarity/edit distance is
ever consulted (INV-02). When no identity corroborates the row it corroborates
nobody (the 1973 Portland class); when exactly one other same-named identity
corroborates it, the crawl routes the death there.

Every name here is from the committed synthetic pool (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_death_row_corroboration")
_URL = "https://example.invalid/synthetic-death-corroboration.txt"


def _person(graph: PersonGraph, given: str, surname: str, *, suffix=None, **attrs):
    person = graph.get_or_create_person(
        given, surname, _VARIANTS, 0, identity_suffix=suffix,
    )
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _parent_edge(graph: PersonGraph, parent_id: str, child_id: str) -> None:
    graph.add_relationship(Relationship(
        type="parent-child",
        person_a=parent_id,
        person_b=child_id,
        confidence=1.0,
        evidence=Evidence(
            document_url=_URL,
            search_name="",
            category="",
            snippet_text="synthetic row",
            pattern_name="synthetic",
        ),
    ))


def _corroborates(graph: PersonGraph, person_id: str, **kwargs) -> bool:
    kwargs.setdefault("variant_table", _VARIANTS)
    return graph.death_row_corroborates_identity(person_id, **kwargs)


# ---------------------------------------------------------------------------
# Channel (a): the row's stated origin equals the recorded birth place
# ---------------------------------------------------------------------------

def test_origin_corroborates_a_recorded_birth_place_equality():
    graph = PersonGraph()
    father = _person(graph, "Peter", "Kienholz", suffix="elder", birth_place="Poland")

    assert _corroborates(graph, father.id, origin_place="Poland") is True
    # normalize_place removes case/punctuation noise, the machinery's own
    # equality -- not a similarity comparison.
    assert _corroborates(graph, father.id, origin_place="  pOLAND ") is True


def test_origin_is_silent_when_the_identity_states_no_birth_place():
    graph = PersonGraph()
    person = _person(graph, "Gottlieb", "Kienholz")

    assert _corroborates(graph, person.id, origin_place="Poland") is False


def test_origin_never_matches_a_near_miss_place(monkeypatch):
    """INV-02: no similarity, no edit distance. Two spellings that one
    village under two house styles would need the curated place groups to
    equate; a bare letter difference is NOT corroboration."""
    graph = PersonGraph()
    father = _person(graph, "Peter", "Kienholz", suffix="elder", birth_place="Poland")

    assert _corroborates(graph, father.id, origin_place="Polen") is False


def test_origin_is_silent_for_a_name_less_origin():
    graph = PersonGraph()
    father = _person(graph, "Peter", "Kienholz", suffix="elder", birth_place="Poland")

    assert _corroborates(graph, father.id, origin_place=None) is False


# ---------------------------------------------------------------------------
# Channel (b): the row's own stated birth data positively agrees
# ---------------------------------------------------------------------------

def test_stated_birth_year_agreement_corroborates():
    graph = PersonGraph()
    person = _person(
        graph, "Gottlieb", "Kienholz", birth_year="1844", birth_place="Neu Arcis",
    )

    # Same year, stated fuller date on the row: equal under _extract_year.
    assert _corroborates(graph, person.id, stated_birth_year="15 May 1844") is True
    assert _corroborates(graph, person.id, stated_birth_place="Neu Arcis") is True


def test_stated_birth_data_that_conflicts_never_corroborates():
    graph = PersonGraph()
    person = _person(graph, "Gottlieb", "Kienholz", birth_year="1844")

    assert _corroborates(graph, person.id, stated_birth_year="1809") is False


def test_stated_birth_data_with_no_equal_pair_is_silence():
    """Every both-stated pair must be conflict-free, but at least one pair
    must be EQUAL: two merely non-conflicting datapoints are not an
    agreement (the within-threshold tolerance alone never corroborates)."""
    graph = PersonGraph()
    person = _person(graph, "Gottlieb", "Kienholz", birth_year="1844")

    # 1846 sits inside the conflict threshold but is a different year.
    assert _corroborates(graph, person.id, stated_birth_year="1846") is False


# ---------------------------------------------------------------------------
# Channel (c): the row's parent cells name a recorded parent
# ---------------------------------------------------------------------------

def test_parent_cell_name_matching_a_recorded_parent_corroborates():
    graph = PersonGraph()
    father = _person(graph, "Peter", "Kienholz", suffix="elder")
    child = _person(
        graph, "Gottlieb", "Kienholz", suffix="son", birth_year="1844",
    )
    _parent_edge(graph, father.id, child.id)

    assert _corroborates(
        graph, child.id, parent_cell_names=(("Peter", "Kienholz"),),
    ) is True


def test_parent_cell_channel_is_silent_without_a_recorded_parent():
    graph = PersonGraph()
    person = _person(graph, "Gottlieb", "Kienholz")

    assert _corroborates(
        graph, person.id, parent_cell_names=(("Peter", "Kienholz"),),
    ) is False


def test_unrelated_parent_cell_name_never_corroborates():
    graph = PersonGraph()
    father = _person(graph, "Peter", "Kienholz", suffix="elder")
    child = _person(graph, "Gottlieb", "Kienholz", suffix="son")
    _parent_edge(graph, father.id, child.id)

    assert _corroborates(
        graph, child.id, parent_cell_names=(("Johann", "Kienholz"),),
    ) is False


# ---------------------------------------------------------------------------
# Refuse and route verdicts
# ---------------------------------------------------------------------------

def test_no_signal_corroborates_nobody():
    """The 1973 Portland class: a dated death line with no origin, no stated
    birth data and no parent cells corroborates no existing identity."""
    graph = PersonGraph()
    son = _person(
        graph, "Peter", "Kienholz", suffix="son", birth_year="1844",
        birth_place="Neu Arcis",
    )
    father = _person(
        graph, "Peter", "Kienholz", suffix="elder", birth_year="1809",
        birth_place="Poland",
    )

    for person_id in (son.id, father.id):
        assert _corroborates(graph, person_id) is False


def test_route_verdict_exactly_one_other_same_named_identity_corroborates():
    """The crawl's routing input: the name-resolved default (the son) is not
    corroborated, and exactly one OTHER same-named identity (the father,
    whose recorded birth place equals the row's stated origin) is -- so the
    death routes there instead of onto the son."""
    graph = PersonGraph()
    son = _person(
        graph, "Peter", "Kienholz", suffix="son", birth_year="1844",
        birth_place="Neu Arcis",
    )
    father = _person(
        graph, "Peter", "Kienholz", suffix="elder", birth_year="1809",
        birth_place="Poland",
    )

    same_named = graph.existing_identities("Peter", "Kienholz", _VARIANTS)
    corroborating = [
        person for person in same_named
        if person.id != son.id
        and _corroborates(graph, person.id, origin_place="Poland")
    ]

    assert _corroborates(graph, son.id, origin_place="Poland") is False
    assert [person.id for person in corroborating] == [father.id]


def test_predicate_is_read_only():
    """The predicate answers a question; it never mints, splits or records."""
    graph = PersonGraph()
    father = _person(graph, "Peter", "Kienholz", suffix="elder", birth_place="Poland")
    before_people = sorted(graph._people)
    before_identities = dict(graph._identity_index)

    assert _corroborates(graph, father.id, origin_place="Poland") is True
    assert _corroborates(graph, "I999", origin_place="Poland") is False

    assert sorted(graph._people) == before_people
    assert dict(graph._identity_index) == before_identities
