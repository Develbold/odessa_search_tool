"""The date-disagreement note must name what actually disagrees (M050/S05).

Before this split every date-level plurality note said "birth year", so a
reviewer comparing ``1 Jan 1906`` against ``18 Jan 1906`` was pointed at the
year -- the one component the two sources agree on. The note label now follows
the parsed components:

- same year, differing day/month -> ``birth date`` with the component named;
- different years -> ``birth year``;
- a value with no readable year -> ``birth date`` with ``year unclear``.

The tally text and the keeping/swapped verdict are deliberately unchanged;
only the label and the leading phrase move. Death data keeps its established
``death year`` wording (M047/S03).
"""

from __future__ import annotations

from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

_SRC_A = FactSource("https://example.invalid/wording_a.txt", "row a")
_SRC_B = FactSource("https://example.invalid/wording_b.txt", "row b")


def _person(graph: PersonGraph):
    return graph.get_or_create_person("Dorothea", "Gruneberg", VARIANTS, 0)


def _note(person) -> str:
    return next(
        n for n in person.notes if n.startswith("Sources disagree on birth")
    )


def test_same_year_day_difference_is_a_birth_date_not_a_birth_year():
    """1 Jan 1906 vs 18 Jan 1906: the year agrees, the day does not."""
    g = PersonGraph()
    p = _person(g)
    g.merge_person_attrs(p.id, birth_year="1 Jan 1906", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Jan 1906", fact_sources={"birth_year": _SRC_B})

    note = _note(p)
    assert note.startswith("Sources disagree on birth date: ") or note.startswith(
        "Sources disagree on birth date ("
    ), note
    assert "birth year" not in note, "same-year day difference must not claim a year disagreement"
    assert "day differs" in note, "the note must name the component that actually differs"
    assert "'1 Jan 1906'" in note and "'18 Jan 1906'" in note
    assert "keeping the first" in note


def test_same_year_month_difference_is_a_birth_date_with_month_named():
    g = PersonGraph()
    p = _person(g)
    g.merge_person_attrs(p.id, birth_year="1 Mar 1862", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Jun 1862", fact_sources={"birth_year": _SRC_B})

    note = _note(p)
    assert note.startswith("Sources disagree on birth date")
    assert "month" in note and "differ" in note
    assert "birth year" not in note


def test_different_years_stay_a_birth_year_disagreement():
    """18 Jan 1906 vs 18 Jan 1908: the day/month agree, the year does not."""
    g = PersonGraph()
    p = _person(g)
    g.merge_person_attrs(p.id, birth_year="18 Jan 1906", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Jan 1908", fact_sources={"birth_year": _SRC_B})

    note = _note(p)
    assert note.startswith("Sources disagree on birth year: "), note
    assert "birth date" not in note


def test_one_side_without_a_year_is_a_birth_date_with_year_unclear():
    g = PersonGraph()
    p = _person(g)
    g.merge_person_attrs(p.id, birth_year="18 Jan", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Jan 1906", fact_sources={"birth_year": _SRC_B})

    note = _note(p)
    assert note.startswith("Sources disagree on birth date: "), note
    assert "year unclear" in note.lower()
    assert "birth year" not in note


def test_death_year_keeps_its_current_year_wording():
    """The death-year path deliberately keeps "death year" (M047/S03) -- its
    callers already established that the years are what disagrees."""
    g = PersonGraph()
    p = _person(g)
    g.merge_person_attrs(p.id, death_year="1919", fact_sources={"death_year": _SRC_A})
    g.merge_person_attrs(p.id, death_year="1945", fact_sources={"death_year": _SRC_B})

    note = next(n for n in p.notes if n.startswith("Sources disagree on death"))
    assert note.startswith("Sources disagree on death year: "), note
    assert "death date" not in note


def test_death_same_year_day_difference_also_keeps_the_year_wording():
    g = PersonGraph()
    p = _person(g)
    g.merge_person_attrs(p.id, death_year="3 Sep 1876", fact_sources={"death_year": _SRC_A})
    g.merge_person_attrs(p.id, death_year="18 Sep 1876", fact_sources={"death_year": _SRC_B})

    note = next(n for n in p.notes if n.startswith("Sources disagree on death"))
    assert note.startswith("Sources disagree on death year: "), note
    assert "'3 Sep 1876'" in note and "'18 Sep 1876'" in note


def test_label_switch_replaces_the_note_instead_of_accumulating():
    """A later disagreement on a different component must leave ONE note for
    the field, whichever label the earlier note used."""
    g = PersonGraph()
    p = _person(g)
    g.merge_person_attrs(p.id, birth_year="1 Jan 1906", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Jan 1906", fact_sources={"birth_year": _SRC_B})
    assert _note(p).startswith("Sources disagree on birth date")

    g.merge_person_attrs(p.id, birth_year="18 Jan 1908", fact_sources={"birth_year": _SRC_B})
    notes = [n for n in p.notes if n.startswith("Sources disagree on birth")]
    assert len(notes) == 1, notes
    assert notes[0].startswith("Sources disagree on birth year")
