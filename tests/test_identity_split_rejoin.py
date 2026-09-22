"""Red tests for the same-named split-fragment defect (S02/T01): a repeat
mention of a legitimately split-off same-named identity fragments that
identity across extra Person nodes instead of rejoining it.

Measured against the live engine at plan time: ``resolve_identity_suffix``
only ever consults the default (unsuffixed) identity and returns the raw
stated value as the split suffix, so one real person fragments across
nodes when a repeat mention states the same birth data differently --

- full date "22 Sep 1899" vs bare "1899" (3 Person nodes for 2 people),
- a noisy year "1897" against a variant recorded "22 Sep 1899",
- a place stated raw-different ("Tarutino" vs "tarutino,"),
- extraction's same-sheet collision suffix "1905" vs a later
  "15 Mar 1905" mention (2 nodes for 1 person -- no default identity
  exists, so ``resolve_identity_suffix`` returns None and the fact mints
  a fresh unsuffixed node).

The contract these tests pin for the engine change (canonicalize the
identity suffix at the ``get_or_create_person`` index choke point, and
route a repeat fact to the single existing split-off variant whose
recorded birth data positively agrees under the existing
``_describe_conflict`` predicates):

- the suffix comparison vocabulary stays the machinery's own --
  year extraction for gap checks, curated place groups for house
  styles. No edit distance, no fuzzy matching, ever (INV-02).
- with zero agreeing variants, or two or more, the engine keeps minting
  a new identity: a conservative duplicate a human can merge in Gramps
  is the lesser evil (INV-02's own rationale, mirrored by the guards
  below).
- a rejoin never re-merges the validated split: the split-off node and
  the default node stay distinct with their birth data unchanged.

The conservative guards (multiple-agreeing, no-agreeing, split-survival)
are expected to pass against the current engine already -- they pin what
must NOT change, so the engine change can only turn the fragment tests
green, not quietly widen identity matching.

Every committed name is drawn from the committed synthetic pool
(``SYNTHETIC_POOL`` in scripts/scan_personal_data.py) -- "August
Quellenfeld" is this defect's synthetic stand-in. No name pair here has
a real-world referent (INV-05)."""

from __future__ import annotations

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Person
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()


def _quellenfeld_graph() -> tuple[PersonGraph, Person]:
    """A graph holding only the default "August Quellenfeld": born
    1 Jan 1871 in Arzis, recorded under the unsuffixed identity key."""
    graph = PersonGraph()
    default = graph.get_or_create_person("August", "Quellenfeld", VARIANTS, 0)
    graph.merge_person_attrs(default.id, birth_year="1 Jan 1871", birth_place="Arzis")
    return graph, default


def _mention(
    graph: PersonGraph, birth_year: str | None, birth_place: str | None,
) -> Person:
    """The crawl's fact-consumption pattern for one birth-data mention
    of "August Quellenfeld" (odessa_tool/crawl.py's person_facts loop):
    resolve the identity suffix for the fact, mint-or-reuse the node
    under that suffix, and merge the fact's own birth data into it.
    Mirrors the measured fragment reproductions exactly."""
    suffix = graph.resolve_identity_suffix("August", "Quellenfeld", VARIANTS, birth_year, birth_place)
    person = graph.get_or_create_person("August", "Quellenfeld", VARIANTS, 1, identity_suffix=suffix)
    graph.merge_person_attrs(person.id, birth_year=birth_year, birth_place=birth_place)
    return person


def _split_off(graph: PersonGraph, birth_year: str | None, birth_place: str | None) -> Person:
    """The first mention of the split-off person: their birth data
    conflicts with the default identity, so the engine legitimately
    splits them off under their own identity suffix."""
    suffix = graph.resolve_identity_suffix("August", "Quellenfeld", VARIANTS, birth_year, birth_place)
    assert suffix is not None, (
        "the first mention must legitimately split (conflict with the default "
        "identity) -- this scenario is a validated split, not a no-op"
    )
    person = graph.get_or_create_person("August", "Quellenfeld", VARIANTS, 1, identity_suffix=suffix)
    graph.merge_person_attrs(person.id, birth_year=birth_year, birth_place=birth_place)
    return person


def _same_named(graph: PersonGraph) -> list[Person]:
    return [
        p for p in graph.people()
        if p.primary_given == "August" and p.primary_surname == "Quellenfeld"
    ]


# -- The fragment class: a repeat mention of the same split-off person --
# states their birth data at a different precision/shape, and the engine
# mints an extra fragment node instead of rejoining the split identity.
# These are the red tests: they must fail for the documented
# fragmentation reason until the engine change lands, and then hold
# forever (no xfail -- the red-to-green signal is the proof).


def test_repeat_mention_at_full_date_rejoins_the_split_off_identity():
    # Shape A, full-date-first ordering (the measured primary): the
    # split-off "August Quellenfeld" was minted under the suffix
    # "22 Sep 1899"; the repeat mention of the same person states the
    # bare year "1899". Pre-fix the bare year is a DIFFERENT index key,
    # so a third node is minted: 3 nodes for 2 people.
    graph, default = _quellenfeld_graph()
    split_off = _split_off(graph, "22 Sep 1899", "Tarutino")

    repeat = _mention(graph, "1899", "Tarutino")

    assert repeat.id == split_off.id, (
        "the repeat mention must rejoin the existing split-off identity, "
        "not mint a fragment node for the same person"
    )
    assert len(_same_named(graph)) == 2
    # The split-off node holds the merged facts: the full date was seen
    # first and the bare year adds no precision, so first-seen wins.
    assert split_off.birth_year == "22 Sep 1899"
    assert split_off.birth_place == "Tarutino"
    assert default.birth_year == "1 Jan 1871"


def test_repeat_mention_at_bare_year_first_rejoins_too():
    # Shape A, bare-year-first ordering: the engine change must be
    # order-independent. The split is minted under "1899"; the repeat
    # mention states the full "22 Sep 1899".
    graph, default = _quellenfeld_graph()
    split_off = _split_off(graph, "1899", "Tarutino")

    repeat = _mention(graph, "22 Sep 1899", "Tarutino")

    assert repeat.id == split_off.id, (
        "a repeat mention stated at higher precision must rejoin the same "
        "split-off identity regardless of which precision arrived first"
    )
    assert len(_same_named(graph)) == 2
    # Merged facts in this order: the full date is a refinement of the
    # bare year, so merge_person_attrs' refinement rule upgrades it.
    assert split_off.birth_year == "22 Sep 1899"
    assert split_off.birth_place == "Tarutino"
    assert default.birth_year == "1 Jan 1871"


def test_noisy_year_repeat_rejoins_the_single_positively_agreeing_variant():
    # A noisy repeat ("1897" -- source noise, 2 years off) must route to
    # the single split-off variant whose recorded birth data positively
    # agrees under the existing conflict predicates (gap 2 <= the year
    # threshold, place equal) -- 26 years from the default, so it is
    # still a split-path fact and must not mint a third node.
    graph, default = _quellenfeld_graph()
    split_off = _split_off(graph, "22 Sep 1899", "Tarutino")

    repeat = _mention(graph, "1897", "Tarutino")

    assert repeat.id == split_off.id
    assert len(_same_named(graph)) == 2
    assert split_off.birth_year == "22 Sep 1899"  # first-seen wins on the node's own record
    assert split_off.birth_place == "Tarutino"


def test_place_canonicalization_rejoins_a_place_suffixed_split():
    # A split distinguished by place only (no birth year stated), where
    # two documents state the same place as raw-different but
    # normalize_place-equal strings ("Tarutino" vs "tarutino,"). Pre-fix
    # the two raw suffixes are two index keys: two nodes for one person.
    # Not a curated-group pair -- the split itself is by raw difference,
    # and both strings are the same village under punctuation/case noise.
    graph, default = _quellenfeld_graph()
    split_off = _split_off(graph, None, "Tarutino")

    repeat = _mention(graph, None, "tarutino,")

    assert repeat.id == split_off.id
    assert len(_same_named(graph)) == 2
    assert split_off.birth_place == "Tarutino"


def test_same_sheet_collision_suffix_rejoins_a_later_full_date_mention():
    # Shape B (the measured no-default fragment): extraction's
    # same-sheet collision created a suffixed-only identity ("1905", no
    # default identity exists at all); a later mention of the same
    # person states the full date. Pre-fix resolve_identity_suffix finds
    # no default and returns None, so the fact mints a fresh unsuffixed
    # node: 2 nodes for 1 person.
    graph = PersonGraph()
    collided = graph.get_or_create_person("August", "Quellenfeld", VARIANTS, 1, identity_suffix="1905")
    graph.merge_person_attrs(collided.id, birth_year="1905")

    later = _mention(graph, "15 Mar 1905", None)

    assert later.id == collided.id
    assert len(_same_named(graph)) == 1


def test_no_default_variant_consultation_lands_agreeing_fact_on_the_variant():
    # Shape B's mirror: the variant exists (no default identity), and a
    # new fact states data that agrees positively with it. The fact must
    # land on the variant -- NOT mint a fresh competing default node.
    graph = PersonGraph()
    variant = graph.get_or_create_person("August", "Quellenfeld", VARIANTS, 1, identity_suffix="1905")
    graph.merge_person_attrs(variant.id, birth_year="1905", birth_place="Tarutino")

    fact = _mention(graph, "15 Mar 1905", "Tarutino")

    assert fact.id == variant.id
    assert len(_same_named(graph)) == 1


# -- Conservative guards: pin what must NOT change. Expected green --
# already, before and after the engine change. The engine must never
# over-merge: a duplicate node a human merges in Gramps is the lesser
# evil (INV-02), and the validated splits stay untouched.


def test_multiple_agreeing_variants_stay_conservative():
    # Two split-off variants ("1899" and "1905", both far from the
    # default 1871) and a repeat "1900" that agrees positively with BOTH
    # under the thresholded predicates: the engine must mint a NEW
    # identity (a duplicate for a human to merge), never silently pick
    # between two real people.
    graph, default = _quellenfeld_graph()
    variant_a = _split_off(graph, "1899", None)
    variant_b = _split_off(graph, "1905", None)

    repeat = _mention(graph, "1900", None)

    assert repeat.id not in {default.id, variant_a.id, variant_b.id}
    assert len(_same_named(graph)) == 4
    assert variant_a.birth_year == "1899"
    assert variant_b.birth_year == "1905"


def test_repeat_disagreeing_with_every_variant_mints_a_new_identity():
    # The repeat's data conflicts with the default AND disagrees with
    # every split-off variant (51 years from the variant, a different
    # place): a third same-named person -- mint a new identity, never a
    # silent merge into either existing node.
    graph, default = _quellenfeld_graph()
    split_off = _split_off(graph, "22 Sep 1899", "Tarutino")

    repeat = _mention(graph, "1950", "Sarata")

    assert repeat.id not in {default.id, split_off.id}
    assert len(_same_named(graph)) == 3
    assert repeat.birth_year == "1950"
    assert repeat.birth_place == "Sarata"


def test_rejoin_never_re_merges_the_validated_split():
    # After a rejoin the split itself must survive untouched: the
    # split-off node stays distinct from the default node with its birth
    # data unchanged and its "Identity kept distinct" note present, and
    # the default node never absorbs the split-off person's facts.
    graph, default = _quellenfeld_graph()
    split_off = _split_off(graph, "22 Sep 1899", "Tarutino")

    _mention(graph, "1899", "Tarutino")

    assert split_off.id != default.id
    assert default.birth_year == "1 Jan 1871"
    assert default.birth_place == "Arzis"
    assert split_off.birth_year == "22 Sep 1899"
    assert split_off.birth_place == "Tarutino"
    assert any("kept distinct" in note for note in split_off.notes)
    assert default.notes == []


def test_no_default_and_no_shared_stated_pair_mints_a_new_identity():
    # The agreement rule's boundary: a variant exists (no default
    # identity) but the new fact shares no stated data pair with it
    # (variant recorded a birth year only, the fact states a birth
    # place only) -- nothing positively agrees, so the fact must mint a
    # fresh identity rather than rejoin a person it never compared
    # against.
    graph = PersonGraph()
    variant = graph.get_or_create_person("August", "Quellenfeld", VARIANTS, 1, identity_suffix="1905")
    graph.merge_person_attrs(variant.id, birth_year="1905")

    fact = _mention(graph, None, "Arzis")

    assert fact.id != variant.id
    assert len(_same_named(graph)) == 2
    assert variant.birth_year == "1905"