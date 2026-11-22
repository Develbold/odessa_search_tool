"""M060/S05: two same-named people whose stated birth years sit inside the
merge tolerance must stay two people.

The measured real-corpus shape: two sons of one couple who share a name and
state 1882 and 1888 (six years apart, inside
``CONFLICTING_YEAR_GAP_THRESHOLD`` = 18). The 1888 identity is minted from
its own register row; the family rows of both then resolve onto the 1882
default, which leaves the 1888 node childless by construction, and the
family-consistency pass collapsed it as a hollow duplicate -- irreversibly.

Two guards are pinned here, both on synthetic names only (INV-05):

1. ``_duplicate_merge_allowed`` refuses a merge when both identities STATE a
   birth year and the years differ. Same-year pairs (the intentional
   P27/P4873 collapse) and data-less nodes are unaffected.
2. ``resolve_exact_birth_year_variant`` routes a row whose own stated year
   equals an existing split-off identity's recorded year to that identity,
   so the family rows land on the right person and the first guard never
   needs to fire. It is exact (same year, no tolerance) and returns None for
   a near-miss year or an ambiguous year.
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_same_name_exact_year_split")

_SURNAME = "Heidegrund"
_GIVEN = "Gerhard"
_URL = "https://example.invalid/m060_exact_year.txt"


def _person(graph, given=_GIVEN, surname=_SURNAME, *, birth_year=None, suffix=None):
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0, identity_suffix=suffix)
    if birth_year is not None:
        graph.merge_person_attrs(person.id, birth_year=birth_year)
    return person


def _edge(graph, a_id, b_id, rel_type="parent-child"):
    graph.add_relationship(Relationship(
        type=rel_type,
        person_a=a_id,
        person_b=b_id,
        confidence=1.0,
        evidence=Evidence(
            document_url=_URL,
            search_name="",
            category="",
            snippet_text="synthetic row",
            pattern_name="synthetic",
        ),
    ))


def _two_sons():
    """The measured shape: one couple, two same-named sons stating 1882 and
    1888, the younger one childless (his family rows resolved elsewhere)."""
    graph = PersonGraph()
    father = _person(graph, "Jakob", _SURNAME, birth_year="1855")
    mother = _person(graph, "Rosina", "Krieger", birth_year="1858")
    keeper = _person(graph, birth_year="21 Feb 1882")
    duplicate = _person(graph, birth_year="1888", suffix="register-parents jakob heidegrund rosina krieger")
    for son in (keeper, duplicate):
        _edge(graph, father.id, son.id)
        _edge(graph, mother.id, son.id)
    # The keeper carries the family the couple's sheets state; the 1888 son
    # states no family of his own in the graph.
    wife = _person(graph, "Katharina", "Lichtenfeld", birth_year="1884")
    _edge(graph, keeper.id, wife.id, "spouse")
    child = _person(graph, "Marta", _SURNAME, birth_year="1903")
    _edge(graph, keeper.id, child.id)
    _edge(graph, wife.id, child.id)
    return graph, keeper, duplicate


def test_duplicate_merge_is_refused_when_both_state_different_birth_years():
    graph, keeper, duplicate = _two_sons()

    allowed = graph._duplicate_merge_allowed(
        keeper.id, duplicate.id, [keeper.id, duplicate.id],
    )

    assert allowed is False, (
        "a childless same-named sibling stating a different birth year must not "
        "be merged away as a hollow duplicate"
    )


def test_duplicate_merge_still_allowed_for_the_same_stated_year():
    """The intentional P27/P4873 collapse: same stated 1882 data stays a
    duplicate. This is the control the guard must not break."""
    graph, keeper, _duplicate = _two_sons()
    same_year = _person(graph, birth_year="21 Feb 1882", suffix="1882")
    father_id = next(pid for pid in graph.parents_of(keeper.id))
    _edge(graph, father_id, same_year.id)
    mother_id = [pid for pid in graph.parents_of(keeper.id) if pid != father_id][0]
    _edge(graph, mother_id, same_year.id)

    allowed = graph._duplicate_merge_allowed(
        keeper.id, same_year.id, [keeper.id, same_year.id],
    )

    assert allowed is True, "the same-year duplicate collapse must stay allowed"


def test_data_less_duplicate_is_unaffected_by_the_guard():
    graph, keeper, _duplicate = _two_sons()
    data_less = _person(graph, suffix="distinct-from-placeholder")

    allowed = graph._duplicate_merge_allowed(
        keeper.id, data_less.id, [keeper.id, data_less.id],
    )

    assert allowed is True, "a node stating no birth year states no year to disagree with"


def test_exact_birth_year_variant_routes_to_the_matching_split_off_identity():
    graph, _keeper, duplicate = _two_sons()

    suffix = graph.resolve_exact_birth_year_variant(
        _GIVEN, _SURNAME, _VARIANTS, "1888",
    )

    assert suffix == "register-parents jakob heidegrund rosina krieger"
    routed = graph.get_or_create_person(_GIVEN, _SURNAME, _VARIANTS, 0, identity_suffix=suffix)
    assert routed.id == duplicate.id


def test_exact_birth_year_variant_declines_a_near_miss_year():
    graph, _keeper, _duplicate = _two_sons()

    assert graph.resolve_exact_birth_year_variant(
        _GIVEN, _SURNAME, _VARIANTS, "1883",
    ) is None, "a near-miss year is not exact evidence and must keep the default"


def test_exact_birth_year_variant_declines_when_the_rollback_flag_is_off():
    graph, _keeper, _duplicate = _two_sons()
    graph.exact_suffix_identity_route = False

    assert graph.resolve_exact_birth_year_variant(
        _GIVEN, _SURNAME, _VARIANTS, "1888",
    ) is None, "the field rollback must restore pre-M060 routing exactly"


def test_exact_birth_year_variant_declines_an_ambiguous_year():
    graph, _keeper, _duplicate = _two_sons()
    _person(graph, birth_year="1888", suffix="1888")

    assert graph.resolve_exact_birth_year_variant(
        _GIVEN, _SURNAME, _VARIANTS, "1888",
    ) is None, "two identities stating the same year is not a routing signal"


# ---------------------------------------------------------------------------
# The record's own stated family mints the split identity (M060/S05)
# ---------------------------------------------------------------------------
#
# The measured shape the guards above only stop in the merge direction: the
# 1888 identity has to be MINTED from the row that states 1888, or the row's
# family (spouse + children) lands on the 1882 default and the two real
# families fuse. The evidence is the record's own family, compared against
# the family the default identity positively records.


def _family_default():
    """The default identity with a recorded family: b. 1882, wife Katharina
    and one child, plus its own parents. Deliberately NO existing 1888
    identity -- the mint is what these tests exercise, while the rejoin test
    seeds its own."""
    graph = PersonGraph()
    father = _person(graph, "Jakob", _SURNAME, birth_year="1855")
    mother = _person(graph, "Rosina", "Krieger", birth_year="1858")
    keeper = _person(graph, birth_year="21 Feb 1882")
    for parent in (father, mother):
        _edge(graph, parent.id, keeper.id)
    wife = _person(graph, "Katharina", "Lichtenfeld", birth_year="1884")
    _edge(graph, keeper.id, wife.id, "spouse")
    child = _person(graph, "Marta", _SURNAME, birth_year="1903")
    _edge(graph, keeper.id, child.id)
    _edge(graph, wife.id, child.id)
    return graph, keeper


def test_stated_family_mints_a_second_identity_for_a_different_stated_year():
    graph, keeper = _family_default()

    suffix = graph.resolve_stated_family_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "1888",
        couple_members=[("Elisabetha", "Dornfeld"), ("Emma", _SURNAME)],
    )

    assert suffix == "1888"
    minted = graph.get_or_create_person(
        _GIVEN, _SURNAME, _VARIANTS, 1, identity_suffix=suffix,
    )
    assert minted.id != keeper.id
    graph.merge_person_attrs(minted.id, birth_year="1888", birth_place="Sterbweideenstal")
    assert len([
        person for person in graph.people()
        if person.primary_given == _GIVEN and person.primary_surname == _SURNAME
        and person.birth_year is not None and "1888" in person.birth_year
    ]) == 1


def test_stated_family_route_declines_when_the_family_is_shared():
    graph, _keeper = _family_default()

    # The default already records Katharina Lichtenfeld as this person's
    # wife: the row states the same family, so there is nothing to split.
    assert graph.resolve_stated_family_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "1888",
        couple_members=[("Katharina", "Lichtenfeld"), ("Emma", _SURNAME)],
    ) is None


def test_stated_family_route_declines_when_the_default_has_no_recorded_family():
    # Absence of a recorded family is not a statement that the default lacks
    # this one (INV-02's conservative side): a bare default with only a birth
    # year keeps the historic routing.
    graph = PersonGraph()
    bare = _person(graph, birth_year="21 Feb 1882")

    assert graph.resolve_stated_family_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "1888",
        couple_members=[("Elisabetha", "Dornfeld")],
    ) is None
    assert bare.birth_year == "21 Feb 1882"


def test_stated_family_route_declines_the_same_stated_year():
    graph, keeper = _family_default()

    # An equal stated year is not two people: the intentional same-year
    # duplicate collapse must keep working.
    assert graph.resolve_stated_family_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "21 Feb 1882",
        couple_members=[("Elisabetha", "Dornfeld")],
    ) is None


def test_stated_family_route_declines_without_a_stated_family():
    graph, _keeper = _family_default()

    assert graph.resolve_stated_family_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "1888",
    ) is None, "a row that states no family is a fact, not a second person"


def test_stated_family_route_honours_the_rollback_flag():
    graph, _keeper = _family_default()
    graph.exact_suffix_identity_route = False

    assert graph.resolve_stated_family_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "1888",
        couple_members=[("Elisabetha", "Dornfeld")],
    ) is None, "the field rollback must restore pre-M060 routing exactly"


def test_stated_family_route_rejoins_an_existing_exact_year_identity():
    graph, _keeper = _family_default()
    existing = _person(graph, birth_year="1888", suffix="register-parents")
    graph.merge_person_attrs(
        existing.id, birth_place="Sterbweideenstal",
    )

    suffix = graph.resolve_stated_family_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "1888",
        couple_members=[("Elisabetha", "Dornfeld")],
    )

    assert suffix == "registerparents"
    assert graph.get_or_create_person(
        _GIVEN, _SURNAME, _VARIANTS, 1, identity_suffix=suffix,
    ).id == existing.id


def test_the_birth_parent_pair_is_not_re_decided_by_this_route():
    """The pair the row was BORN into belongs to the existing parent-pair
    split, not here (one signal, one home). A full stated parent pair that
    differs from the recorded one is ignored by this route: only the family
    the row FORMS is its evidence."""
    graph, _keeper = _family_default()

    assert graph.resolve_stated_family_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "1888",
    ) is None


# ---------------------------------------------------------------------------
# The row-scoped family derivation (the "13 spouses" guard, M060/S05)
# ---------------------------------------------------------------------------
# A compilation document repeats one name across dozens of unrelated sheets.
# Collecting the family by name+year over the whole document is how one row
# collects thirteen spouses, so the crawl derives it from the parent-child
# facts that share the row's OWN evidence snippet -- the record's own
# geometry -- and nothing else.

def _block(parent, child, co_parent=None, *, child_birth_year=None, snippet="block"):
    from odessa_tool.extraction import ParentChildFact
    return ParentChildFact(
        parent_name=parent,
        child_name=child,
        document_url=_URL,
        evidence_snippet=snippet,
        co_parent_name=co_parent,
        child_birth_year=child_birth_year,
    )


def _row_fact(lines):
    from odessa_tool.extraction import PersonFact
    evidence = {"birth_year": lines[0]}
    if len(lines) > 1:
        evidence["birth_place"] = lines[1]
    return PersonFact(
        "Gerhard Heidegrund",
        birth_year="1888",
        document_url=_URL,
        evidence=evidence,
    )


def _key(given, surname):
    from odessa_tool.normalization import person_identity_key
    key = person_identity_key(given, surname, _VARIANTS)
    return (key.given, key.surname)


def test_row_family_ignores_another_block_that_names_the_same_person():
    from odessa_tool import crawl

    own_block = (
        "husband:  Heidegrund  Gerhard  1888 Sterbweideenstal\n"
        "wife:     Dornfeld    Elisabetha\n"
    )
    # The compilation's other sheet names the same person and year, with its
    # own remark -- the row's own line is only inside its OWN block.
    other_block = (
        "husband:  Heidegrund  Gerhard  1888 Sterbweideensthal\n"
        "wife:     Braun       Marta\n"
    )
    blocks = crawl._row_stated_family_blocks([
        # The row's OWN block.
        _block("Gerhard Heidegrund", "Emma Heidegrund", "Elisabetha Dornfeld", snippet=own_block),
        _block("Elisabetha Dornfeld", "Emma Heidegrund", "Gerhard Heidegrund", snippet=own_block),
        # An unrelated block of the compilation naming the same person+year.
        _block("Gerhard Heidegrund", "Otto Heidegrund", "Marta Braun", snippet=other_block),
        _block("Marta Braun", "Otto Heidegrund", "Gerhard Heidegrund", snippet=other_block),
    ])
    row = _row_fact(["husband:  Heidegrund  Gerhard  1888 Sterbweideenstal"])

    couple = crawl._row_stated_family_members(
        blocks, row, _GIVEN, _SURNAME, _VARIANTS,
    )

    assert set(couple) == {
        _key("Elisabetha", "Dornfeld"), _key("Emma", _SURNAME),
    }, f"the other block's family leaked into the row scope: {couple}"
    # The whole-document sweep this guards against would have collected
    # Marta Braun and Otto Heidegrund too.
    assert _key("Marta", "Braun") not in set(couple)
    assert _key("Otto", _SURNAME) not in set(couple)


def test_row_family_derives_nothing_for_a_child_row():
    """A child row's father/mother cells are the existing parent-pair
    split's evidence, not the family the row forms -- so this route derives
    nothing from them (and can never mint off a mere spelling difference)."""
    from odessa_tool import crawl

    block = (
        "husband:  Heidegrund  Gerhard  1888 Sterbweideenstal\n"
        "                       Emma       1 Jan 1914 Sterbweideenstal\n"
    )
    blocks = crawl._row_stated_family_blocks([
        _block("Gerhard Heidegrund", "Emma Heidegrund", "Elisabetha Dornfeld", snippet=block),
        _block("Elisabetha Dornfeld", "Emma Heidegrund", "Gerhard Heidegrund", snippet=block),
    ])
    row = _row_fact(["                       Emma       1 Jan 1914 Sterbweideenstal"])

    assert crawl._row_stated_family_members(
        blocks, row, "Emma", _SURNAME, _VARIANTS,
    ) == []


def test_row_family_withholds_a_fact_that_states_no_co_parent():
    """A parent-child fact that names only one parent is not a couple: no
    family is derived from it."""
    from odessa_tool import crawl

    block = "father:   Heidegrund  Gerhard  1888 Sterbweideenstal\n"
    blocks = crawl._row_stated_family_blocks([
        _block("Gerhard Heidegrund", "Emma Heidegrund", None, snippet=block),
    ])
    row = _row_fact(["father:   Heidegrund  Gerhard  1888 Sterbweideenstal"])

    assert crawl._row_stated_family_members(
        blocks, row, _GIVEN, _SURNAME, _VARIANTS,
    ) == []




# ---------------------------------------------------------------------------
# The measured warm-cache shape: no unsuffixed default at all (M060/S05)
# ---------------------------------------------------------------------------
# The first replay after the family route landed still fused the 1888 facts,
# and the reason was structural rather than a missing rule: the name's only
# identity was a register-parent-pair variant, and every same-named row
# rejoined IT (there was no unsuffixed default key for the cheaper checks to
# read). A mint that only ever consults the default cannot fire on that
# corpus, so the route now takes the identity the row would actually join.

_PAIR_SUFFIX = "register-parents jakob heidegrund rosina krieger"
_PAIR_SUFFIX_CANONICAL = "register-parents jakob heidegrund rosina krieger"
_PLACE = "Sterbweideenstal"


def _parent_pair_group():
    """The measured corpus's shape: one same-name identity, minted from a
    register row as a parent-pair split, with no unsuffixed default beside
    it -- plus a recorded wife and child so it has a family of its own."""
    graph = PersonGraph()
    keeper = _person(graph, birth_year="21 Feb 1882", suffix=_PAIR_SUFFIX)
    graph.merge_person_attrs(keeper.id, birth_place=_PLACE)
    wife = _person(graph, "Katharina", "Lichtenfeld", birth_year="1884")
    _edge(graph, keeper.id, wife.id, "spouse")
    child = _person(graph, "Marta", _SURNAME, birth_year="1903")
    _edge(graph, keeper.id, child.id)
    return graph, keeper


def test_repeat_mention_rejoins_the_parent_pair_variant_without_a_default():
    graph, keeper = _parent_pair_group()

    assert graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "21 Feb 1882", _PLACE,
    ) == _PAIR_SUFFIX_CANONICAL
    # The other stated year agrees under the tolerance and the place, so the
    # pre-mint routing sends it to the same identity -- the fusion defect.
    assert graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "1888", _PLACE,
    ) == _PAIR_SUFFIX_CANONICAL


def test_stated_family_mints_against_the_variant_the_row_would_join():
    graph, keeper = _parent_pair_group()

    joined = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "1888", _PLACE,
    )
    # The cheap precheck reads the identity the row would join, not the
    # (absent) default key.
    assert graph.identity_year_differs(
        _GIVEN, _SURNAME, _VARIANTS, "1888", identity_suffix=joined,
    ) is True

    suffix = graph.resolve_stated_family_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "1888",
        couple_members=[("Elisabetha", "Dornfeld"), ("Emma", _SURNAME)],
        identity_suffix=joined,
    )

    assert suffix == "1888"
    minted = graph.get_or_create_person(
        _GIVEN, _SURNAME, _VARIANTS, 1, identity_suffix=suffix,
    )
    assert minted.id != keeper.id


def test_variant_mint_declines_when_the_row_states_the_joined_year():
    graph, _keeper = _parent_pair_group()

    assert graph.identity_year_differs(
        _GIVEN, _SURNAME, _VARIANTS, "21 Feb 1882",
        identity_suffix=_PAIR_SUFFIX_CANONICAL,
    ) is False


def test_variant_mint_declines_when_the_stated_family_is_shared():
    graph, _keeper = _parent_pair_group()

    assert graph.resolve_stated_family_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "1888",
        couple_members=[("Katharina", "Lichtenfeld"), ("Emma", _SURNAME)],
        identity_suffix=_PAIR_SUFFIX_CANONICAL,
    ) is None


# ---------------------------------------------------------------------------
# Exact-year preference among agreeing variants (M060/S05)
# ---------------------------------------------------------------------------
# Once the split identity exists, a repeat mention of either person is
# "agreed" by BOTH variants under the tolerance+place predicate: the 1882
# pair variant and the minted 1888 identity. Without a tie-break the repeat
# mention mints yet another default node, which is how the corrected shape
# would decay on the second document. The tie-break is exact-year evidence
# only, the same class as the exact-suffix rejoin.

def _pair_and_minted():
    graph, keeper = _parent_pair_group()
    minted = _person(graph, birth_year="1888", suffix="1888")
    graph.merge_person_attrs(minted.id, birth_place=_PLACE)
    return graph, keeper, minted


def test_repeat_mention_of_the_split_year_rejoins_the_split_identity():
    graph, keeper, minted = _pair_and_minted()

    assert graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "1888", _PLACE,
    ) == "1888"
    assert graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "21 Feb 1882", _PLACE,
    ) == _PAIR_SUFFIX_CANONICAL
    assert keeper.id != minted.id


def test_exact_year_preference_declines_when_two_variants_state_the_year():
    graph, _keeper, _minted = _pair_and_minted()
    # A place-keyed split that ALSO records the same birth year (a canonical
    # suffix naming a year folds onto the year key, so the second identity
    # has to be keyed by its place to be a second index entry at all).
    other = _person(graph, birth_year="1888", suffix="Sarata")

    assert graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "1888", _PLACE,
    ) is None, "two identities stating the same year is not a routing signal"


def test_exact_year_preference_declines_a_near_miss_year():
    graph, _keeper, _minted = _pair_and_minted()

    assert graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, _VARIANTS, "1889", _PLACE,
    ) is None, "a near-miss year is not exact evidence"
