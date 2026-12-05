"""Two distinct dated death events are two identities (R099, M050/S03).

The P240/P249 shape: two death records name the same person, each stating
only a dated death event (a death register states no birth date), and the
events are years apart. Under the M047/S03 note-only policy those facts
merged into one node with a "Sources disagree on death year" note, silently
reading a verified-distinct pair as one person with a source error. The
policy for death-event-anchored identities is the opposite: different
death years are two identities.

The gate is deliberately narrow, and these tests pin both sides of it:

- neither identity states a birth year (the death event is the only dated
  anchor each identity has) -> different death years split;
- a same-year day/month difference is one event reported twice -> one node
  with the plurality disagreement note;
- a birth-anchored identity keeps the M047/S03 policy (see
  ``tests/test_identity_death_only_split.py`` and
  ``tests/test_review_replay.py``'s Heinrich fixture): a death datapoint
  disagreement is a reviewable note, never a split;
- the M032 death-before-birth split keeps its precedence, and a death-only
  fact for a name with no recorded death still merges onto the default.

Every name is drawn from the committed synthetic pool (INV-05).
"""

from __future__ import annotations

from odessa_tool.graph import (
    PersonGraph,
    _COMPOSITE_SUFFIX_PREFIX,
    _composite_identity_suffix,
)
from odessa_tool.models import Person
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

GIVEN = "August"
SURNAME = "Quellenfeld"


def _graph() -> PersonGraph:
    return PersonGraph()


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
    """One document's fact, consumed exactly as odessa_tool/crawl.py's
    person_facts loop consumes it."""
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


KEPT_DISTINCT = "Identity kept distinct"


# -- (a) two death-only facts, different years -> two identities, each
# carrying its own death date and the fixed identity-kept-distinct note.


def test_two_dated_death_events_for_a_death_only_identity_split():
    graph = _graph()

    first = _mention(graph, death_year="3 Sep 1876")
    assert first.death_year == "3 Sep 1876"
    assert not any(n.startswith(KEPT_DISTINCT) for n in first.notes)

    suffix = _resolve(graph, death_year="1 Jan 1878")
    assert suffix == "1878", (
        "a second death event three years later must resolve to its own "
        "canonical death-year identity, not merge onto the default"
    )

    second = _mention(graph, death_year="1 Jan 1878")
    assert second.id != first.id
    assert len(_same_named(graph)) == 2
    assert first.death_year == "3 Sep 1876"
    assert second.death_year == "1 Jan 1878"
    assert any(n.startswith(KEPT_DISTINCT) for n in second.notes)
    assert not any(n.startswith(KEPT_DISTINCT) for n in first.notes)
    # A split is not a source disagreement: no plurality note on either.
    assert not any(n.startswith("Sources disagree") for n in second.notes)


def test_a_repeat_mention_of_the_split_death_event_rejoins_it():
    """Canonicalization keeps repeat mentions of the same death event on
    the same split identity -- one node per real person, not per stated
    death-date shape (INV-02's conservative-duplicate rationale)."""
    graph = _graph()
    first = _mention(graph, death_year="3 Sep 1876")
    second = _mention(graph, death_year="1 Jan 1878")

    repeat = _mention(graph, death_year="1878")
    assert repeat.id == second.id
    assert len(_same_named(graph)) == 2

    original = _mention(graph, death_year="1876")
    assert original.id == first.id


# -- (b) same year, different day -> one node, note-level disagreement.


def test_same_year_day_difference_keeps_one_node_with_a_note():
    graph = _graph()
    first = _mention(graph, death_year="3 Sep 1876")

    suffix = _resolve(graph, death_year="18 Sep 1876")
    assert suffix is None, (
        "a day-level difference inside one year is one death event reported "
        "twice, never a second identity"
    )

    same = _mention(graph, death_year="18 Sep 1876")
    assert same.id == first.id
    assert len(_same_named(graph)) == 1
    assert same.death_year == "3 Sep 1876", "the first-seen date must win"
    note = next(n for n in same.notes if n.startswith("Sources disagree on death year"))
    assert "'3 Sep 1876'" in note and "'18 Sep 1876'" in note
    assert "keeping the first" in note
    assert not any(n.startswith(KEPT_DISTINCT) for n in same.notes)


# -- (c) birth-anchored identities keep M047/S03: a death datapoint
# disagreement is a note, never a split (the gate that protects the
# Gottlieb and Heinrich shapes).


def test_birth_anchored_identity_keeps_the_m047_note_policy():
    graph = _graph()
    person = _mention(
        graph, birth_year="1 Jan 1907", birth_place="Arzis", death_year="1900",
    )

    suffix = _resolve(
        graph, birth_year="1 Jan 1907", birth_place="Arzis", death_year="1950",
    )
    assert suffix is None, (
        "a birth-anchored identity's death datapoint disagreement stays a "
        "reviewable note (M047/S03), not a second identity"
    )

    same = _mention(
        graph, birth_year="1 Jan 1907", birth_place="Arzis", death_year="1950",
    )
    assert same.id == person.id
    assert len(_same_named(graph)) == 1
    assert any(
        n.startswith("Sources disagree on death year") for n in same.notes
    )
    assert not any(n.startswith(KEPT_DISTINCT) for n in same.notes)


def test_birth_anchored_default_absorbs_a_death_only_repeat_with_a_note():
    """The Heinrich replay shape: the default identity has birth data, the
    second document states only a different death year. Birth anchoring
    keeps the fact on the default node with the disagreement note."""
    graph = _graph()
    person = _mention(
        graph, birth_year="12 Jul 1923", death_year="1900",
    )
    assert person.birth_year == "12 Jul 1923"

    suffix = _resolve(graph, death_year="1942")
    assert suffix is None, (
        "the default identity is birth-anchored even though this fact states "
        "no birth data -- M047/S03 keeps it on one node"
    )

    same = _mention(graph, death_year="1942")
    assert same.id == person.id
    assert len(_same_named(graph)) == 1
    assert any(
        n.startswith("Sources disagree on death year") for n in same.notes
    )


# -- (d) M032 death-before-birth keeps its precedence.


def test_death_before_birth_still_splits():
    graph = _graph()
    adult = _mention(graph, birth_year="1 Jan 1907", birth_place="Arzis")

    # 1889 sits inside CONFLICTING_YEAR_GAP_THRESHOLD of 1907; the 1890
    # death preceding the 1907 birth is the physical impossibility. The fact
    # states two vital datums, so since M080/S01 the split key is the
    # composite digest (re-baselined deliberately: the split itself, and its
    # precedence over the death-event rule, is unchanged).
    suffix = _resolve(graph, birth_year="1 Jan 1889", death_year="1890")
    assert suffix == _composite_identity_suffix("1 Jan 1889", None, "1890", None)
    assert suffix.startswith(_COMPOSITE_SUFFIX_PREFIX)

    infant = _mention(graph, birth_year="1 Jan 1889", death_year="1890")
    assert infant.id != adult.id
    assert len(_same_named(graph)) == 2
    assert infant.death_year == "1890"
    assert adult.death_year is None


def test_death_before_birth_precedence_wins_over_the_death_event_rule():
    """The default identity has no birth year but does have a death year,
    and the incoming fact states a birth year that postdates it: the M032
    split fires on the impossibility (suffix from the birth data), not on
    the death-event rule."""
    graph = _graph()
    infant = _mention(graph, death_year="1890")

    suffix = _resolve(graph, birth_year="1 Jan 1907", death_year="1942")
    assert suffix == _composite_identity_suffix("1 Jan 1907", None, "1942", None), (
        "death-before-birth keeps its precedence: the fact's birth year "
        "postdates the default's recorded death (composite key of its two "
        "stated datums)"
    )
    adult = _mention(graph, birth_year="1 Jan 1907", death_year="1942")
    assert adult.id != infant.id
    assert len(_same_named(graph)) == 2


# -- (e) a death-only fact for a name with no recorded death still merges.


def test_death_only_fact_with_no_existing_death_merges_onto_default():
    graph = _graph()
    default = _mention(graph, birth_place="Arzis")

    suffix = _resolve(graph, death_year="3 Sep 1876")
    assert suffix is None, (
        "with no existing death event there is nothing to be distinct from"
    )

    same = _mention(graph, death_year="3 Sep 1876")
    assert same.id == default.id
    assert len(_same_named(graph)) == 1
    assert same.death_year == "3 Sep 1876"
    assert not any(n.startswith(KEPT_DISTINCT) for n in same.notes)


def test_unparseable_death_year_never_splits():
    graph = _graph()
    default = _mention(graph, death_year="unbekannt")

    suffix = _resolve(graph, death_year="1 Jan 1878")
    assert suffix is None, (
        "a death value the machinery cannot read as a year is not evidence "
        "of two people"
    )
    same = _mention(graph, death_year="1 Jan 1878")
    assert same.id == default.id
    assert len(_same_named(graph)) == 1
