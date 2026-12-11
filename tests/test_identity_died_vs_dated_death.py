"""A date-less 'died' and a dated death are two identities (the died-child
vs dated-death-adult shape).

A family-sheet child row that says only "died" (no date) is a terminal
person -- died young, no recorded marriage or descendants -- while a dated
death ("d. 1897 in Leipzig") anchors a different lifecycle. The two records
are DISJOINT (the child states a birth, the adult states a dated death), so
``_distinct_dated_death_events`` (two DATED deaths at different years) never
fires and the pair fused into one node.

``resolve_identity_suffix`` now threads ``death_context``: a date-less
``died`` (``kind == "died"``, ``year is None``) contradicts a dated death in
either direction, splitting the pair -- gated on no positive birth agreement,
so a shared birth datum still reads them as one person with a death-detail
disagreement (the M047/S03 shape).

The gate is deliberately narrow and these tests pin both sides of it:

- a date-less "died" fact splits from a dated-death default (forward), and
  a dated-death fact splits from a date-less "died" default (reverse);
- positive birth agreement suppresses the split (one node, note only);
- a date-less "missing" (disappearance) is NOT a death and never splits;
- a dated death beside no death signal at all is silence, never evidence.

Every name is drawn from the committed synthetic pool (INV-05) --
"August Quellenfeld" is this defect's synthetic stand-in, the same pool
``tests/test_identity_death_event_split.py`` uses.
"""

from __future__ import annotations

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import DeathContext, Evidence, Person
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

GIVEN = "August"
SURNAME = "Quellenfeld"

DIED = DeathContext(war="unstated", kind="died")
MISSING = DeathContext(war="unstated", kind="missing")


def _graph() -> PersonGraph:
    return PersonGraph()


def _resolve(
    graph: PersonGraph,
    birth_year: str | None = None,
    birth_place: str | None = None,
    death_year: str | None = None,
    death_place: str | None = None,
    death_context: DeathContext | None = None,
    fact_parent_names: tuple[tuple[str, str], ...] | None = None,
) -> str | None:
    return graph.resolve_identity_suffix(
        GIVEN, SURNAME, VARIANTS,
        birth_year, birth_place, death_year, death_place, death_context,
        fact_parent_names,
    )


def _mention(
    graph: PersonGraph,
    birth_year: str | None = None,
    birth_place: str | None = None,
    death_year: str | None = None,
    death_place: str | None = None,
    death_context: DeathContext | None = None,
) -> Person:
    """One document's fact, consumed exactly as odessa_tool/crawl.py's
    person_facts loop consumes it (death_context threaded through)."""
    suffix = _resolve(
        graph, birth_year, birth_place, death_year, death_place, death_context,
    )
    person = graph.get_or_create_person(
        GIVEN, SURNAME, VARIANTS, 1, identity_suffix=suffix,
    )
    graph.merge_person_attrs(
        person.id,
        birth_year=birth_year,
        birth_place=birth_place,
        death_year=death_year,
        death_place=death_place,
        death_context=death_context,
    )
    return person


def _same_named(graph: PersonGraph) -> list[Person]:
    return [
        p for p in graph.people()
        if p.primary_given == GIVEN and p.primary_surname == SURNAME
    ]


KEPT_DISTINCT = "Identity kept distinct"


def test_date_less_died_child_splits_from_a_dated_death_identity():
    """The forward direction: the dated-death wife is the default, the
    "died" child (birth 1884, no dated death) arrives later and must split."""
    graph = _graph()
    first = _mention(graph, death_year="1897", death_place="Leipzig")
    assert first.death_year == "1897"
    assert first.death_context is None

    suffix = _resolve(graph, birth_year="1884", death_context=DIED)
    assert suffix == "1884", (
        "a date-less 'died' child stating its own birth year must resolve to "
        "its own identity, not merge onto the dated-death default"
    )

    second = _mention(graph, birth_year="1884", death_context=DIED)
    assert second.id != first.id
    assert len(_same_named(graph)) == 2
    assert first.death_year == "1897"
    assert first.birth_year is None
    assert second.birth_year == "1884"
    assert second.death_context is not None and second.death_context.kind == "died"
    assert second.death_year is None


def test_dated_death_splits_from_a_date_less_died_identity():
    """The reverse direction: the "died" child is the default, the dated
    death arrives later and must split off its own identity."""
    graph = _graph()
    first = _mention(graph, birth_year="1884", death_context=DIED)
    assert first.birth_year == "1884"
    assert first.death_year is None

    suffix = _resolve(graph, death_year="1897", death_place="Leipzig")
    assert suffix is not None, (
        "a dated death for a name whose default is a date-less 'died' child "
        "must resolve to its own identity"
    )

    second = _mention(graph, death_year="1897", death_place="Leipzig")
    assert second.id != first.id
    assert len(_same_named(graph)) == 2
    assert first.birth_year == "1884"
    assert first.death_year is None
    assert second.death_year == "1897"
    assert second.birth_year is None


def test_positive_birth_agreement_suppresses_the_split():
    """Both sides share a birth year: one person with a death-detail
    disagreement (M047/S03 shape), never a split."""
    graph = _graph()
    first = _mention(graph, birth_year="1884", death_year="1897", death_place="Leipzig")

    suffix = _resolve(graph, birth_year="1884", death_context=DIED)
    assert suffix is None, (
        "a shared birth year reads the date-less 'died' as a less-detailed "
        "death note on the same person, not a second identity"
    )

    second = _mention(graph, birth_year="1884", death_context=DIED)
    assert second.id == first.id
    assert len(_same_named(graph)) == 1
    assert first.death_year == "1897"


def test_date_less_missing_is_not_a_death_and_never_splits():
    """A disappearance ('missing'/'vermisst') is not a dated death; it must
    not split a name from a dated-death identity."""
    graph = _graph()
    first = _mention(graph, death_year="1897", death_place="Leipzig")

    suffix = _resolve(graph, birth_year="1884", death_context=MISSING)
    assert suffix is None, (
        "a 'missing' remark is a disappearance, never a death, so it cannot "
        "split the dated-death default"
    )

    second = _mention(graph, birth_year="1884", death_context=MISSING)
    assert second.id == first.id
    assert len(_same_named(graph)) == 1


def test_dated_death_beside_no_death_signal_is_silence():
    """A dated death on one side and NO death signal on the other is the
    ordinary merge, unchanged."""
    graph = _graph()
    first = _mention(graph, death_year="1897", death_place="Leipzig")

    suffix = _resolve(graph, birth_year="1884")
    assert suffix is None, (
        "a fact with no death signal of its own must keep merging the "
        "dated-death default (silence, never evidence)"
    )

    second = _mention(graph, birth_year="1884")
    assert second.id == first.id
    assert len(_same_named(graph)) == 1


def _add_parent(graph: PersonGraph, child_id: str, given: str, surname: str) -> Person:
    parent = graph.get_or_create_person(given, surname, VARIANTS, 0)
    graph.add_relationship(Relationship(
        type="parent-child", person_a=parent.id, person_b=child_id,
        confidence=0.85,
        evidence=Evidence(
            document_url="https://example.invalid/parent.txt",
            search_name="", category="", snippet_text="", pattern_name="pcf",
        ),
    ))
    return parent


def test_same_parents_suppress_the_died_vs_dated_death_split():
    """A 'died' child and a dated death that name the SAME parents are one
    person (the death register merely dates the 'died' remark): no split."""
    graph = _graph()
    default = _mention(graph, death_year="1897", death_place="Leipzig")
    _add_parent(graph, default.id, "Friedrich", "Quellenfeld")
    _add_parent(graph, default.id, "Karoline", "Bergholz")

    suffix = _resolve(
        graph, birth_year="1884", death_context=DIED,
        fact_parent_names=(("Friedrich", "Quellenfeld"), ("Karoline", "Bergholz")),
    )
    assert suffix is None, (
        "matching parents on both records is positive evidence of one person; "
        "the died-vs-dated-death split must not fire"
    )


def test_mismatched_parents_do_not_suppress_the_split():
    """The dated-death identity has no recorded parents (a wife, not a
    child), so the fact's parents are not an agreement signal -- split."""
    graph = _graph()
    _mention(graph, death_year="1897", death_place="Leipzig")

    suffix = _resolve(
        graph, birth_year="1884", death_context=DIED,
        fact_parent_names=(("Friedrich", "Quellenfeld"), ("Karoline", "Bergholz")),
    )
    assert suffix == "1884", (
        "a parent-less dated-death identity is a different person from a "
        "parented 'died' child; the split must still fire"
    )


def test_birth_agreement_gate_suppresses_split_without_the_mint_guard():
    """The died-vs-dated-death split's own birth-agreement gate holds even
    when the agreeing-fact mint guard is switched off."""
    graph = PersonGraph(source_less_mint_guard=False)
    _mention(graph, birth_year="1884", death_year="1897", death_place="Leipzig")

    suffix = _resolve(graph, birth_year="1884", death_context=DIED)
    assert suffix is None, (
        "a shared birth datum reads the 'died' child and the dated death as one "
        "person; the split must not fire even without the mint guard"
    )
