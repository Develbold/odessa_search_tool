"""Pin for the death-row guard's second-read idempotence (M094 review
required change 2).

A dated death register row whose only corroboration channel is its parent
cells lands on a b-less, parent-pair-split identity. On a SECOND read of the
same document (re-run/replay seams) that identity is now pre-existing and
already carries its recorded parents -- which is exactly the parent-cell
channel the predicate consults. The guard must consult the predicate for the
b-less landing identity too: before the fix it skipped that check, fell into
"not corroborated", and persisted a false withhold note on an identity whose
death is already recorded (or routed the death onto a different same-named
person, leaving both carrying the identical death).

Synthetic-pool names only (INV-05). Drives the real engine through the
``process_search_hit`` seam (queue=None) so the register parser, identity
routing, attribution guard and parent-cell recording all run.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_URL = "https://example.invalid/death-register.txt"

_REG_HEADER = (
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge  Birthplace"
)


def _reg_row(name, day_month, year_place, father, mother, pge="14", origin=""):
    return (
        f"{name:<30}{day_month:<7}{year_place:<19}{father:<16}{mother:<25}"
        f"{'2766533/1':<10}{pge:<5}{origin}"
    )


def _register(title, rows):
    return "\n".join([title, "", _REG_HEADER, *rows]) + "\n"


# Two same-named Peter rows force split_by_parents, so each death row routes
# to its own parent-pair-split (b-less) identity rather than the name default.
_DEATH_TEXT = _register(
    "Neu Arcis Death Records",
    [
        _reg_row("Kienholz, Peter", "28 Dec", "1864 Neu Arcis", "Friedrich", "Quellmoor, Rosine", pge="14"),
        _reg_row("Kienholz, Peter", "23 Feb", "1973 Portland", "Konrad", "Bergholz, Karoline", pge="31"),
        _reg_row("Kienholz, Christina", "20 Oct", "1867 Neu Arcis", "Peter", "Quellmoor, Rosine", pge="15"),
        _reg_row("Dornfeld, Jakob", "28 Dec", "1861 Neu Arcis", "Johann", "Quellmoor, Eva", pge="109"),
        _reg_row("Kessler, Magdalene", "15 Jul", "1860 Arzis", "Friedrich", "Weber, Christina", pge="18"),
    ],
)


def _peters(graph):
    return [
        person for person in graph.people()
        if person.primary_given == "Peter" and person.primary_surname == "Kienholz"
    ]


def _read(graph, person):
    crawl.process_search_hit(
        graph, person, "Peter", "Kienholz", _DEATH_TEXT, _URL, 0,
        None, _VARIANTS, logging.getLogger("test_death_guard_second_read"),
        queue=None,
    )


def test_second_read_does_not_false_withhold_the_recorded_death():
    """The 1864 death row, re-read after its parent cells were recorded,
    must stay on its b-less identity with no false withhold note."""
    graph = PersonGraph()
    person = graph.get_or_create_person("Peter", "Kienholz", _VARIANTS, 0)

    _read(graph, person)
    first = _peters(graph)
    deaths_1864 = [p for p in first if p.death_year == "28 Dec 1864"]
    assert len(deaths_1864) == 1, [(p.id, p.death_year) for p in first]
    identity_1864 = deaths_1864[0]

    _read(graph, person)

    peters = _peters(graph)
    # Still exactly one 1864 death identity (no duplicate, no route).
    deaths_1864 = [p for p in peters if p.death_year == "28 Dec 1864"]
    assert len(deaths_1864) == 1, [(p.id, p.death_year, p.notes) for p in peters]
    identity = deaths_1864[0]
    assert identity.id == identity_1864.id

    # The death is still recorded and NOT false-withheld.
    assert identity.death_year == "28 Dec 1864"
    withheld = [
        note for note in identity.notes
        if "Withheld death_year" in note
    ]
    assert withheld == [], identity.notes
    # INV-03: the two same-named death identities stay two people.
    assert len([p for p in peters if p.death_year]) == 2, [
        (p.id, p.death_year) for p in peters
    ]
