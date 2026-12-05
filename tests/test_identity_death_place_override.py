"""Cross-document same-place death-before-birth split (M070/S02).

Before this change ``resolve_identity_suffix`` suppressed the death-before-
birth signal whenever the two facts positively agreed on any birth datum.
A shared birth PLACE was enough, so two same-named people from one village
whose facts arrived in different documents -- one died before the other
was born -- stayed fused: the infant's death year leaked onto the adult's
identity and the later marriage was refused.

The override is deliberately narrow and stays on INV-02's conservative
side. It fires only when BOTH sides state a birth year, those years are
different, and one side's death precedes the other's birth. Equal stated
years (or a missing year on either side) keep the M047/S03 policy: a
death-before-birth on an otherwise-identical identity is a lifespan data
error, not a second person.

Every name is drawn from the committed synthetic pool (INV-05).
"""

from __future__ import annotations

from odessa_tool.graph import PersonGraph, _composite_identity_suffix
from odessa_tool.models import Person
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

GIVEN = "August"
SURNAME = "Quellenfeld"
PLACE = "Arzis"


def _graph_with_default(
    birth_year: str | None = "1 Jan 1907",
    birth_place: str | None = PLACE,
    death_year: str | None = None,
    death_place: str | None = None,
) -> tuple[PersonGraph, Person]:
    graph = PersonGraph()
    default = graph.get_or_create_person(GIVEN, SURNAME, VARIANTS, 0)
    graph.merge_person_attrs(
        default.id,
        birth_year=birth_year,
        birth_place=birth_place,
        death_year=death_year,
        death_place=death_place,
    )
    return graph, default


def _resolve(
    graph: PersonGraph,
    birth_year: str | None = None,
    birth_place: str | None = None,
    death_year: str | None = None,
    death_place: str | None = None,
) -> str | None:
    return graph.resolve_identity_suffix(
        GIVEN, SURNAME, VARIANTS,
        birth_year, birth_place, death_year, death_place,
    )


def _mention(
    graph: PersonGraph,
    birth_year: str | None = None,
    birth_place: str | None = None,
    death_year: str | None = None,
    death_place: str | None = None,
) -> Person:
    suffix = _resolve(graph, birth_year, birth_place, death_year, death_place)
    person = graph.get_or_create_person(
        GIVEN, SURNAME, VARIANTS, 1, identity_suffix=suffix,
    )
    graph.merge_person_attrs(
        person.id,
        birth_year=birth_year,
        birth_place=birth_place,
        death_year=death_year,
        death_place=death_place,
    )
    return person


def _same_named(graph: PersonGraph) -> list[Person]:
    return [
        p for p in graph.people()
        if p.primary_given == GIVEN and p.primary_surname == SURNAME
    ]


def test_same_place_death_before_birth_splits_on_distinct_stated_years():
    """The §38 residual's cross-document shape: the adult (b. 1907) owns
    the default identity; the infant's fact (b. 1894, d. 1890) shares the
    village but is provably a different person -- its death precedes the
    adult's birth."""
    graph, adult = _graph_with_default(
        birth_year="1 Jan 1907", birth_place=PLACE,
    )

    suffix = _resolve(
        graph,
        birth_year="1 Jan 1894",
        birth_place=PLACE,
        death_year="1890",
    )
    assert suffix == _composite_identity_suffix("1 Jan 1894", PLACE, "1890", None)

    infant = _mention(
        graph,
        birth_year="1 Jan 1894",
        birth_place=PLACE,
        death_year="1890",
    )
    assert infant.id != adult.id
    assert len(_same_named(graph)) == 2
    assert infant.death_year == "1890"
    # The infant's impossible death never reaches the adult.
    assert adult.death_year is None
    assert any(n.startswith("Identity kept distinct") for n in infant.notes)


def test_reverse_direction_same_place_death_before_birth_splits():
    """The same impossibility from the other arrival order: the infant's
    record is the default and the adult's later fact states a birth after
    the recorded death."""
    graph, infant = _graph_with_default(
        birth_year="1 Jan 1894", birth_place=PLACE, death_year="1890",
    )

    suffix = _resolve(
        graph,
        birth_year="1 Jan 1907",
        birth_place=PLACE,
    )
    assert suffix == _composite_identity_suffix("1 Jan 1907", PLACE, None, None)

    adult = _mention(graph, birth_year="1 Jan 1907", birth_place=PLACE)
    assert adult.id != infant.id
    assert len(_same_named(graph)) == 2
    assert infant.death_year == "1890"
    assert adult.death_year is None


def test_same_stated_birth_year_keeps_the_data_error_policy():
    """Equal stated birth years: a death before that birth is a lifespan
    data error on ONE person, so the identity stays merged (M047/S03)."""
    graph, default = _graph_with_default(
        birth_year="1 Jan 1907", birth_place=PLACE,
    )

    suffix = _resolve(
        graph, birth_year="1 Jan 1907", birth_place=PLACE, death_year="1890",
    )
    assert suffix is None
    same = _mention(
        graph, birth_year="1 Jan 1907", birth_place=PLACE, death_year="1890",
    )
    assert same.id == default.id
    assert len(_same_named(graph)) == 1


def test_missing_birth_year_keeps_the_data_error_policy():
    """A place-only fact (no stated birth year) cannot establish DISTINCT
    stated years, so the narrow override declines and the impossible death
    stays the M047/S03 data-error reading."""
    graph, default = _graph_with_default(
        birth_year="1 Jan 1907", birth_place=PLACE,
    )

    suffix = _resolve(
        graph, birth_place=PLACE, death_year="1890",
    )
    assert suffix is None
    same = _mention(graph, birth_place=PLACE, death_year="1890")
    assert same.id == default.id
    assert len(_same_named(graph)) == 1


def test_different_place_death_before_birth_still_splits():
    """The pre-existing path is untouched: no place agreement, a death
    before the other's birth still splits on the stated years."""
    graph, default = _graph_with_default(
        birth_year="1 Jan 1907", birth_place=PLACE,
    )

    suffix = _resolve(
        graph,
        birth_year="1 Jan 1894",
        birth_place="Tarutino",
        death_year="1890",
    )
    assert suffix == _composite_identity_suffix("1 Jan 1894", "Tarutino", "1890", None)
    other = _mention(
        graph,
        birth_year="1 Jan 1894",
        birth_place="Tarutino",
        death_year="1890",
    )
    assert other.id != default.id
    assert len(_same_named(graph)) == 2


def test_curated_place_spelling_variant_still_counts_as_agreement_and_splits():
    """The shared village may be written under two house styles.

    The place agreement the override outranks is ``normalize_place``-equal,
    not byte-equal (the machinery's own curated fold, INV-02 -- no new
    comparison): "Arzis" vs "Arcis" is one village, so the physical
    impossibility still separates the two people instead of being read as
    a place conflict that would split for the wrong reason.
    """
    graph, adult = _graph_with_default(
        birth_year="1 Jan 1907", birth_place="Arzis",
    )

    suffix = _resolve(
        graph,
        birth_year="1 Jan 1894",
        birth_place="Arcis",
        death_year="1890",
    )
    assert suffix == _composite_identity_suffix("1 Jan 1894", PLACE, "1890", None)

    infant = _mention(
        graph,
        birth_year="1 Jan 1894",
        birth_place="Arcis",
        death_year="1890",
    )
    assert infant.id != adult.id
    assert len(_same_named(graph)) == 2
    assert infant.death_year == "1890"
    assert adult.death_year is None
    assert any(n.startswith("Identity kept distinct") for n in infant.notes)


def test_source_less_fact_keeps_the_provenance_guard_despite_the_override():
    """The override splits a SOURCED impossibility; provenance still wins.

    A fact that carries no citing document for its vital data may not mint
    a competing identity (M064/S03's source-less mint guard). The override
    outranks the *agreeing-fact* half of that guard -- an impossible death
    is not an ambiguous agreement -- but not the provenance half: the fact
    stays on the default identity with the withheld-split note. Precedence
    is asserted at the routing seam, before any merge could leak the death.
    """
    graph, adult = _graph_with_default(
        birth_year="1 Jan 1907", birth_place=PLACE,
    )

    suffix = graph.resolve_identity_suffix(
        GIVEN, SURNAME, VARIANTS,
        "1 Jan 1894", PLACE, "1890",
        source_less=True,
    )
    assert suffix is None
    assert len(_same_named(graph)) == 1
    assert any("source-less birth datapoint" in n for n in adult.notes)
    assert not any(n.startswith("Identity kept distinct") for n in adult.notes)


def test_agreement_on_year_but_not_place_still_splits_despite_override():
    """The override does not swallow an ordinary birth-place conflict: two
    stated years that differ and a differing place split exactly as
    before, whether or not a death is stated."""
    graph, default = _graph_with_default(
        birth_year="1 Jan 1907", birth_place=PLACE,
    )

    suffix = _resolve(
        graph,
        birth_year="1 Jan 1894",
        birth_place="Tarutino",
        death_year="1890",
    )
    assert suffix == _composite_identity_suffix("1 Jan 1894", "Tarutino", "1890", None)
    other = _mention(
        graph,
        birth_year="1 Jan 1894",
        birth_place="Tarutino",
        death_year="1890",
    )
    assert other.id != default.id
    assert any(n.startswith("Identity kept distinct") for n in other.notes)
