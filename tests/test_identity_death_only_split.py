"""Death-only discrepancy must never split an otherwise identical identity
(M047/S03/T01).

The Gottlieb-shape defect: two documents agree on a person's name, birth
date and birth place and disagree only on a death datapoint. Before this
change the death-year disagreement was surfaced through
``_describe_conflict`` as "Possible distinct person merged: conflicting
death year ... -- likely two different same-named people", a note that
misreads one person with a death-data source error as two people. The
hollow duplicate next to the real node was minted purely on that wording
(and, separately, on the resolve path's death-derived suffix fallback).

The contract pinned here:

- ``resolve_identity_suffix`` never returns a suffix for a death-only
  discrepancy: birth agreement suppresses the death-before-birth signal,
  and the split loop iterates birth fields only. A death year or place
  that disagrees while name + birth date + birth place agree stays on the
  default identity (one node).
- ``merge_person_attrs`` records "Sources disagree on death year/place"
  (both values plus "Verify against the source documents") and never
  "Possible distinct person merged" for a death field.
- The M032 death-before-birth split and the birth-field conflict
  dispositions are unchanged -- a name/birth conflict still splits (or,
  when merged directly, still says "Possible distinct person merged"),
  and death-before-birth still returns a death suffix.

Every name is drawn from the committed synthetic pool (INV-05): "August
Quellenfeld" and the place names are the same synthetic stand-ins
tests/test_death_data_identity_signal.py uses.
"""

from __future__ import annotations

from odessa_tool.graph import PersonGraph, _composite_identity_suffix
from odessa_tool.models import Person
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

GIVEN = "August"
SURNAME = "Quellenfeld"


def _graph_with_default(
    birth_year: str | None = "1 Jan 1907",
    birth_place: str | None = "Arzis",
    death_year: str | None = None,
    death_place: str | None = None,
) -> tuple[PersonGraph, Person]:
    """The default (unsuffixed) identity for one synthetic same-named
    person, its stored facts already merged."""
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
    """One document's fact for this person, consumed exactly as
    odessa_tool/crawl.py's person_facts loop consumes it."""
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


# -- (a) death-year-only discrepancy: name + birth date + birth place all
# agree, the death years are far apart -- one node with a disagreement note.


def test_death_year_only_discrepancy_keeps_one_node_with_a_note():
    graph, default = _graph_with_default(death_year="1900")

    suffix = _resolve(
        graph,
        birth_year="1 Jan 1907",
        birth_place="Arzis",
        death_year="1950",
    )
    assert suffix is None, "a death-only discrepancy must never mint a suffix"

    same = _mention(
        graph,
        birth_year="1 Jan 1907",
        birth_place="Arzis",
        death_year="1950",
    )
    assert same.id == default.id
    assert len(_same_named(graph)) == 1

    note = next(
        n for n in same.notes if "Sources disagree on death year" in n
    )
    assert "'1900'" in note and "'1950'" in note
    assert "Verify against the source documents." in note
    assert not any("Possible distinct person merged" in n for n in same.notes)
    assert not any("Identity kept distinct" in n for n in same.notes)
    # The incumbent death year survives; the disagreement is a note only.
    assert same.death_year == "1900"


# -- (b) death-place-only discrepancy: same shape, a different death place.


def test_death_place_only_discrepancy_keeps_one_node_with_a_note():
    graph, default = _graph_with_default(death_place="Arzis")

    suffix = _resolve(
        graph,
        birth_year="1 Jan 1907",
        birth_place="Arzis",
        death_place="Tarutino",
    )
    assert suffix is None, "a death place must never mint a suffix"

    same = _mention(
        graph,
        birth_year="1 Jan 1907",
        birth_place="Arzis",
        death_place="Tarutino",
    )
    assert same.id == default.id
    assert len(_same_named(graph)) == 1

    note = next(
        n for n in same.notes if "Sources disagree on death place" in n
    )
    assert "arzis" in note.lower() and "tarutino" in note.lower()
    assert "Verify against the source documents." in note
    assert not any("Possible distinct person merged" in n for n in same.notes)
    assert not any("Identity kept distinct" in n for n in same.notes)


# -- (c) name/birth conflicts stay M032-identical: a birth-year conflict
# still splits on the resolve path, and a direct merged birth-year conflict
# still carries the merged-identity note (the note death fields no longer
# get).


def test_birth_year_conflict_still_splits():
    graph, default = _graph_with_default(birth_year="1 Jan 1907", birth_place="Arzis")

    suffix = _resolve(graph, birth_year="1870", birth_place="Arzis")
    assert suffix == _composite_identity_suffix("1870", "Arzis", None, None)

    other = _mention(graph, birth_year="1870", birth_place="Arzis")
    assert other.id != default.id
    assert len(_same_named(graph)) == 2
    assert any(n.startswith("Identity kept distinct") for n in other.notes)


def test_birth_place_conflict_still_splits():
    graph, default = _graph_with_default(birth_year="1 Jan 1907", birth_place="Arzis")

    suffix = _resolve(graph, birth_year="1 Jan 1907", birth_place="Tarutino")
    assert suffix is not None, "a birth-place conflict must still split"

    other = _mention(graph, birth_year="1 Jan 1907", birth_place="Tarutino")
    assert other.id != default.id
    assert len(_same_named(graph)) == 2
    assert any(n.startswith("Identity kept distinct") for n in other.notes)


def test_direct_birth_conflict_merge_keeps_the_m032_merged_identity_note():
    """No resolve step (the same-sheet/register merge path): the birth-year
    conflict note is byte-identical to M032 -- only death fields changed."""
    graph, default = _graph_with_default(birth_year="1890", birth_place="Arzis")

    graph.merge_person_attrs(default.id, birth_year="1940")
    note = next(
        n for n in default.notes if n.startswith("Possible distinct person merged")
    )
    assert "conflicting birth year" in note
    assert "'1890'" in note and "'1940'" in note


# -- (e) boundary shapes: a death value the date parser cannot read still
# falls back to the ordinary disagreement note (never the merged-identity
# note), and a fact with no vital data at all resolves to the default.


def test_unparseable_death_year_shape_still_never_claims_a_merged_identity():
    graph, default = _graph_with_default(death_year="abt 1900")

    same = _mention(
        graph,
        birth_year="1 Jan 1907",
        birth_place="Arzis",
        death_year="1950",
    )
    assert same.id == default.id
    assert len(_same_named(graph)) == 1
    assert any(
        n.startswith("Sources disagree on death year")
        for n in same.notes
    )
    assert not any("Possible distinct person merged" in n for n in same.notes)


def test_fact_with_no_vital_data_resolves_to_the_default():
    graph, default = _graph_with_default()
    assert _resolve(graph) is None
    assert len(_same_named(graph)) == 1
    assert default.birth_year == "1 Jan 1907"


# -- (d) death-before-birth (M032) still splits: name/birth may even be
# inside the threshold, the physical impossibility is the signal. These
# mirror tests/test_death_data_identity_signal.py's scenarios; that file
# stays green unchanged.


def test_death_before_birth_still_splits():
    graph, default = _graph_with_default(birth_year="1 Jan 1907", birth_place="Arzis")

    # 1889 is inside CONFLICTING_YEAR_GAP_THRESHOLD of 1907, so the birth
    # data alone does not split; the 1890 death preceding the 1907 birth
    # does.
    suffix = _resolve(graph, birth_year="1 Jan 1889", death_year="1890")
    assert suffix == _composite_identity_suffix("1 Jan 1889", None, "1890", None)

    infant = _mention(graph, birth_year="1 Jan 1889", death_year="1890")
    assert infant.id != default.id
    assert len(_same_named(graph)) == 2
    assert infant.death_year == "1890"
    assert default.death_year is None


def test_death_before_birth_with_agreeing_birth_data_does_not_split():
    """Birth agreement suppresses the death-before-birth signal: an
    impossible death on an identity whose own birth data positively agrees
    is a lifespan data error (check_lifespan), not a second person."""
    graph, default = _graph_with_default(birth_year="1 Jan 1907", birth_place="Arzis")

    suffix = _resolve(
        graph,
        birth_year="1 Jan 1907",
        birth_place="Arzis",
        death_year="1890",
    )
    assert suffix is None
    assert len(_same_named(graph)) == 1
