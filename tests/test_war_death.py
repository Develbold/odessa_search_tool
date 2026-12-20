"""War-death remark parsing (M045/S01).

``war_death.parse_war_death`` is the pure parsing core: it reads a
free-text remark as a ``DeathContext`` (war, kind, optional year) and
returns None for everything else.  The six canonical forms from the
slice plan are pinned here, plus year/range variants and the negatives
that matter for over-matching in real documents: the surname ``Krieg``
(a name, not a war reference), narrative prose, a plain dated death and
a sentence that merely mentions a war year.
"""

from __future__ import annotations

import pytest

from odessa_tool.models import DeathContext
from odessa_tool.war_death import (
    WORLD_WAR_I,
    WORLD_WAR_II,
    parse_war_death,
    war_reference,
)


@pytest.mark.parametrize(
    ("text", "war"),
    [
        ("WWI", WORLD_WAR_I),
        ("WW", WORLD_WAR_I),
        ("1. Weltkrieg", WORLD_WAR_I),
        ("World War II", WORLD_WAR_II),
        ("WW2", WORLD_WAR_II),
        ("Leipzig", None),
        ("Friedenstal", None),
        ("", None),
    ],
)
def test_war_reference_is_the_name_only_half(text: str, war: str | None) -> None:
    assert war_reference(text) == war


@pytest.mark.parametrize(
    ("remark", "war", "kind"),
    [
        ("d. in WW", WORLD_WAR_I, "died"),
        ("killed in WW", WORLD_WAR_I, "killed"),
        ("missing in WW", WORLD_WAR_I, "missing"),
        ("gefallen im 1. Weltkrieg", WORLD_WAR_I, "killed"),
        ("vermisst im 1. Weltkrieg", WORLD_WAR_I, "missing"),
        ("gestorben im 1. Weltkrieg", WORLD_WAR_I, "died"),
    ],
)
def test_canonical_war_death_forms(remark: str, war: str, kind: str) -> None:
    assert parse_war_death(remark) == DeathContext(war=war, kind=kind, year=None)


@pytest.mark.parametrize(
    ("remark", "war", "kind", "year"),
    [
        ("d. in WW 1917", WORLD_WAR_I, "died", "1917"),
        ("vermisst 1914-1918", WORLD_WAR_I, "missing", "1914-1918"),
        ("vermisst 1914\u20131918", WORLD_WAR_I, "missing", "1914-1918"),
        ("killed in WWII", WORLD_WAR_II, "killed", None),
        ("missing in World War II 1943", WORLD_WAR_II, "missing", "1943"),
        ("gefallen im 2. Weltkrieg", WORLD_WAR_II, "killed", None),
        ("vermisst 1939-1945", WORLD_WAR_II, "missing", "1939-1945"),
        ("died in captivity in WW", WORLD_WAR_I, "captivity", None),
        ("prisoner of war in World War II", WORLD_WAR_II, "captivity", None),
        ("gestorben in Gefangenschaft im 1. Weltkrieg", WORLD_WAR_I, "captivity", None),
    ],
)
def test_war_year_variants(remark: str, war: str, kind: str, year: str | None) -> None:
    assert parse_war_death(remark) == DeathContext(war=war, kind=kind, year=year)


@pytest.mark.parametrize(
    "remark",
    [
        "Krieg",
        "Anna Krieg",
        "his father fought in the war",
        "d. 1927",
        "d. 13 Jun 1929 in Friedenstal",
        "the war ended in 1918",
        "served in World War I",
        "",
        "   ",
    ],
)
def test_non_war_death_remarks_return_none(remark: str) -> None:
    assert parse_war_death(remark) is None


def test_a_year_outside_a_world_war_does_not_invent_a_war() -> None:
    # A death verb plus a peaceful year must not be forced into a war.
    assert parse_war_death("gestorben 1927") is None


def test_death_context_is_frozen_and_year_defaults_to_none() -> None:
    context = parse_war_death("d. in WW")
    assert context is not None
    assert context.year is None
    with pytest.raises(Exception):
        context.kind = "missing"  # type: ignore[misc]


def test_parser_is_pure_and_repeatable() -> None:
    first = parse_war_death("vermisst im 1. Weltkrieg")
    second = parse_war_death("vermisst im 1. Weltkrieg")
    assert first == second
