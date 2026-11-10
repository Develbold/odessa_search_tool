"""Pin ``PersonGraph.person_stable_id``: the production wiring of D150.

``odessa_tool/person_identity.py`` (M048/S03) defines the cross-crawl
identity contract; M048/S04 promotes it into the graph as an on-demand
accessor so every exporter and the review index can read the same id
without changing ``P<n>`` (which stays the in-run handle, D150).

The promises pinned here:

(a) the graph accessor returns exactly what
    ``person_identity.stable_person_id`` returns for the same content and
    a full 40-char sha1 hex digest;
(b) two graphs that meet the same people in opposite creation orders
    assign opposite ``P<n>`` handles but identical stable ids;
(c) differing birth/death data changes the id;
(d) the id is computed from the person's FINAL fields, so data merged in
    later by ``merge_person_attrs`` is part of it;
(e) calling the accessor never perturbs ``P<n>`` numbering, the identity
    index, or the graph's D085 version counters.

Synthetic names and invented dates only (INV-05); every surname here is
already in ``scripts/scan_personal_data.py``'s committed synthetic pool.
"""

from __future__ import annotations

import re

import pytest

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Person
from odessa_tool.normalization import load_variant_table
from odessa_tool.person_identity import stable_person_id

_SHA1 = re.compile(r"^[0-9a-f]{40}$")


def _table():
    return load_variant_table()


def _person(
    given: str,
    surname: str,
    *,
    birth_year: str | None = None,
    birth_place: str | None = None,
    death_year: str | None = None,
    death_place: str | None = None,
) -> Person:
    """A standalone Person in the shape the accessor reads.

    The accessor intentionally takes any Person (it is a pure function of
    the exported fields), so the identity tests need no graph membership.
    """
    return Person(
        id="P0",
        primary_given=given,
        primary_surname=surname,
        birth_year=birth_year,
        birth_place=birth_place,
        death_year=death_year,
        death_place=death_place,
    )


def _content(
    given: str,
    surname: str,
    *,
    birth_year: str | None = None,
    birth_place: str | None = None,
    death_year: str | None = None,
    death_place: str | None = None,
) -> dict:
    return {
        "given": given,
        "surname": surname,
        "birth_year": birth_year,
        "birth_place": birth_place,
        "death_year": death_year,
        "death_place": death_place,
    }


def _content_key(content: dict) -> tuple:
    return (
        content["given"],
        content["surname"],
        content["birth_year"],
        content["birth_place"],
        content["death_year"],
        content["death_place"],
    )


_SYNTHETIC_POPULATION = (
    _content("Anna", "Braun", birth_year="1896", birth_place="Sterbweideenstal"),
    _content("Karl", "Braun", birth_year="1896", birth_place="Sterbweideenstal"),
    _content("Emil", "Steinmark", death_year="1954", death_place="Sterbweideenstal"),
    _content("Maria", "Steinmark"),
)


# ---------------------------------------------------------------------------
# (a) Contract agreement
# ---------------------------------------------------------------------------


def test_accessor_matches_the_identity_contract():
    graph = PersonGraph()
    person = _person(
        "Anna", "Braun", birth_year="1896", birth_place="Sterbweideenstal"
    )

    assert graph.person_stable_id(person) == stable_person_id(
        "Anna", "Braun", birth_year="1896", birth_place="Sterbweideenstal"
    )


def test_accessor_returns_a_full_sha1_hex_digest():
    graph = PersonGraph()
    for content in _SYNTHETIC_POPULATION:
        stable = graph.person_stable_id(
            _person(content["given"], content["surname"],
                    birth_year=content["birth_year"],
                    birth_place=content["birth_place"],
                    death_year=content["death_year"],
                    death_place=content["death_place"])
        )
        assert _SHA1.fullmatch(stable)


def test_accessor_is_deterministic_and_order_independent():
    graph = PersonGraph()
    person = _person("Anna", "Braun", birth_year="1896", birth_place="Sterbweideenstal")
    first = graph.person_stable_id(person)
    assert graph.person_stable_id(person) == first
    assert graph.person_stable_id(
        _person("Anna", "Braun", birth_year="1896", birth_place="Sterbweideenstal")
    ) == first


# ---------------------------------------------------------------------------
# (b) Two creation orders, opposite P<n>, identical stable ids
# ---------------------------------------------------------------------------


def _crawl_like_graph(contents: tuple[dict, ...]) -> PersonGraph:
    """Create one graph in the given order, merging birth/death data."""
    graph = PersonGraph()
    table = _table()
    for depth, content in enumerate(contents):
        person = graph.get_or_create_person(
            content["given"], content["surname"], table, depth
        )
        graph.merge_person_attrs(
            person.id,
            **{
                key: content[key]
                for key in ("birth_year", "birth_place", "death_year", "death_place")
                if content[key] is not None
            },
        )
    return graph


def test_two_creation_orders_produce_the_same_stable_ids():
    forward_graph = _crawl_like_graph(_SYNTHETIC_POPULATION)
    reverse_graph = _crawl_like_graph(tuple(reversed(_SYNTHETIC_POPULATION)))

    forward = {
        _content_key(content): (person.id, forward_graph.person_stable_id(person))
        for content, person in zip(
            _SYNTHETIC_POPULATION,
            sorted(forward_graph.people(), key=lambda p: int(p.id[1:])),
        )
    }
    reverse = {
        _content_key(content): (person.id, reverse_graph.person_stable_id(person))
        for content, person in zip(
            reversed(_SYNTHETIC_POPULATION),
            sorted(reverse_graph.people(), key=lambda p: int(p.id[1:])),
        )
    }

    assert set(forward) == set(reverse)
    assert {key: stable for key, (_, stable) in forward.items()} == {
        key: stable for key, (_, stable) in reverse.items()
    }
    # The P<n> handles genuinely differ, so the equality is about the
    # stable id rather than two identical enumerations.
    assert any(forward[key][0] != reverse[key][0] for key in forward)


# ---------------------------------------------------------------------------
# (c) Differing birth/death data changes the id
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "changed",
    [
        {"birth_year": "1899"},
        {"birth_place": "Gnadental"},
        {"death_year": "1954"},
        {"death_place": "Gnadental"},
    ],
)
def test_differing_vital_data_changes_the_id(changed: dict):
    graph = PersonGraph()
    base = _content("Anna", "Braun", birth_year="1896", birth_place="Sterbweideenstal")
    variant = {**base, **changed}

    def stable(content: dict) -> str:
        return graph.person_stable_id(
            _person(
                content["given"], content["surname"],
                birth_year=content["birth_year"],
                birth_place=content["birth_place"],
                death_year=content["death_year"],
                death_place=content["death_place"],
            )
        )

    assert stable(base) != stable(variant)
    assert stable(variant) == stable_person_id(
        "Anna", "Braun",
        birth_year=variant["birth_year"],
        birth_place=variant["birth_place"],
        death_year=variant["death_year"],
        death_place=variant["death_place"],
    )


def test_same_named_people_split_by_birth_year_have_distinct_ids():
    graph = PersonGraph()
    table = _table()
    people = []
    for birth_year in ("1896", "1899"):
        person = graph.get_or_create_person(
            "Anna", "Braun", table, 0, identity_suffix=birth_year
        )
        graph.merge_person_attrs(
            person.id, birth_year=birth_year, birth_place="Sterbweideenstal"
        )
        people.append(graph.get_person(person.id))

    assert len(people) == 2
    assert graph.person_stable_id(people[0]) != graph.person_stable_id(people[1])


# ---------------------------------------------------------------------------
# (d) Computed from FINAL fields, not at creation time
# ---------------------------------------------------------------------------


def test_id_reflects_data_merged_after_creation():
    graph = PersonGraph()
    table = _table()
    person = graph.get_or_create_person("Maria", "Steinmark", table, 0)

    before = graph.person_stable_id(person)
    assert before == stable_person_id("Maria", "Steinmark")

    graph.merge_person_attrs(person.id, birth_year="1896")

    after = graph.person_stable_id(graph.get_person(person.id))
    assert after != before
    assert after == stable_person_id("Maria", "Steinmark", birth_year="1896")


# ---------------------------------------------------------------------------
# (e) Read-only: no effect on P<n>, the identity index, or versions
# ---------------------------------------------------------------------------


def test_accessor_does_not_touch_graph_state_or_numbering():
    graph = PersonGraph()
    table = _table()
    first = graph.get_or_create_person("Anna", "Braun", table, 0)
    second = graph.get_or_create_person("Karl", "Braun", table, 1)

    next_id = graph._next_id
    index = dict(graph._identity_index)
    identity_version = graph.identity_version
    topology_version = graph.topology_version

    for person in (first, second):
        graph.person_stable_id(person)

    assert graph._next_id == next_id
    assert graph._identity_index == index
    assert graph.identity_version == identity_version
    assert graph.topology_version == topology_version

    third = graph.get_or_create_person("Emil", "Steinmark", table, 2)
    assert third.id == "P3"


def test_calling_the_accessor_never_changes_p_numbering():
    table = _table()
    quiet = PersonGraph()
    noisy = PersonGraph()

    quiet_ids = [
        quiet.get_or_create_person(given, surname, table, depth).id
        for depth, (given, surname) in enumerate(
            (("Anna", "Braun"), ("Karl", "Braun"), ("Emil", "Steinmark"))
        )
    ]
    noisy_ids = []
    for depth, (given, surname) in enumerate(
        (("Anna", "Braun"), ("Karl", "Braun"), ("Emil", "Steinmark"))
    ):
        person = noisy.get_or_create_person(given, surname, table, depth)
        noisy.person_stable_id(person)
        noisy_ids.append(person.id)

    assert noisy_ids == quiet_ids == ["P1", "P2", "P3"]
