"""Pin the path-independent person-identity contract (M048/S03, D150).

``odessa_tool/person_identity.py`` derives a cross-crawl id from a person's
*content* -- the INV-02 name key plus canonicalized birth/death data -- so
a re-crawl that renumbers every ``P<n>`` handle leaves it untouched.  These
tests pin the three promises that make that useful, and the limit that
makes it honest:

(a) order independence: the same content in two discovery orders (hence
    two different ``P<n>`` assignments) yields the same stable ids;
(b) the duplicate/split boundary: identical stated birth data collapses to
    one id, a differing birth year splits (the corpus's three-node
    same-name shape);
(c) the residual collision: same-named people are split only by stated
    birth/death data, so two with none share an id -- INV-02's deliberate
    "leave it for a human to merge, never guess" outcome, which T03's
    census measures rather than asserts away;
(d) determinism: repeated calls and variant-table-resolved spellings derive
    the same id.

Synthetic names and dates only (INV-05); every surname used here is already
in ``scripts/scan_personal_data.py``'s committed synthetic pool, and the
dates are invented.  The test file also pins the module's local copy of the
year/place canonicalization in agreement with ``graph._canonical_identity_suffix``
until S04 promotes the real helper.
"""

from __future__ import annotations

import re

import pytest

from odessa_tool import person_identity
from odessa_tool.graph import _canonical_identity_suffix
from odessa_tool.normalization import load_variant_table
from odessa_tool.person_identity import (
    PersonIdentityKey,
    canonical_identity_datum,
    identity_key,
    stable_person_id,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _content(
    given: str,
    surname: str,
    *,
    birth_year: str | None = None,
    birth_place: str | None = None,
    death_year: str | None = None,
    death_place: str | None = None,
):
    """One person's content, in the shape the contract keys on."""
    return {
        "given": given,
        "surname": surname,
        "birth_year": birth_year,
        "birth_place": birth_place,
        "death_year": death_year,
        "death_place": death_place,
    }


def _stable_id(content: dict) -> str:
    return stable_person_id(**content)


#: One small synthetic population spanning the interesting shapes: a plain
#: person, a same-named person split by year, a same-named person split by
#: place, two who share a surname only, and one with no birth/death data.
_SYNTHETIC_POPULATION = (
    _content("Anna", "Braun", birth_year="1896", birth_place="Sterbweideenstal"),
    _content("Anna", "Braun", birth_year="1899", birth_place="Sterbweideenstal"),
    _content("Anna", "Braun", birth_year="1896", birth_place="Gnadental"),
    _content("Karl", "Braun", birth_year="1896", birth_place="Sterbweideenstal"),
    _content("Emil", "Steinmark", death_year="1954", death_place="Sterbweideenstal"),
    _content("Maria", "Steinmark"),
)


# ---------------------------------------------------------------------------
# (a) Cross-order stability
# ---------------------------------------------------------------------------


def test_stable_ids_do_not_depend_on_discovery_order_or_p_number():
    """P<n> is a discovery-order handle; the stable id must not see it.

    Two crawls that meet the same six people in opposite orders assign the
    opposite ``P<n>`` handles (that is exactly graph._new_id's renumbering
    across re-crawls), but every person's content-derived id is unchanged.
    """
    forward_order = list(_SYNTHETIC_POPULATION)
    reverse_order = list(reversed(_SYNTHETIC_POPULATION))

    forward = {
        _content_key(person): (f"P{position}", _stable_id(person))
        for position, person in enumerate(forward_order, start=1)
    }
    reverse = {
        _content_key(person): (f"P{position}", _stable_id(person))
        for position, person in enumerate(reverse_order, start=1)
    }

    assert set(forward) == set(reverse)
    assert {content: stable for content, (_, stable) in forward.items()} == {
        content: stable for content, (_, stable) in reverse.items()
    }
    # The handles genuinely differ -- so the equality above is about the
    # stable id, not about two identical enumerations.
    differing = [
        content
        for content in forward
        if forward[content][0] != reverse[content][0]
    ]
    assert differing, "the two orders must assign different P<n> handles"
    # And within one order the stable ids are distinct for distinct content.
    assert len({stable for _, stable in forward.values()}) == len(forward)


def _content_key(content: dict) -> tuple:
    """A hashable, name-free-ish projection for dict keys in the test."""
    return (
        content["given"],
        content["surname"],
        content["birth_year"],
        content["birth_place"],
        content["death_year"],
        content["death_place"],
    )


def test_stable_id_is_a_pure_function_of_content():
    """Calling twice -- or after unrelated derivations -- changes nothing."""
    person = _SYNTHETIC_POPULATION[0]
    first = _stable_id(person)
    for other in _SYNTHETIC_POPULATION[1:]:
        _stable_id(other)  # unrelated work must not perturb the derivation
    assert _stable_id(person) == first
    assert _stable_id(dict(person)) == first
    assert _stable_id(person) == first


def test_stable_id_is_a_full_40_char_sha1_hex_digest():
    """The id is a plain content digest, not a P<n>-shaped handle."""
    stable = stable_person_id("Anna", "Braun", birth_year="1896")
    assert re.fullmatch(r"[0-9a-f]{40}", stable)


# ---------------------------------------------------------------------------
# (b) Duplicate collapse vs. split -- the three-node same-name shape
# ---------------------------------------------------------------------------


def test_identical_birth_data_collapses_to_one_stable_id():
    """Two mentions of one person, however their birth data is shaped."""
    bare = stable_person_id(
        "Anna", "Braun", birth_year="1896", birth_place="Sterbweideenstal"
    )
    full_date = stable_person_id(
        "Anna", "Braun", birth_year="12 Mar 1896", birth_place="Sterbweideenstal"
    )
    noisy_place = stable_person_id(
        "Anna", "Braun", birth_year="1896", birth_place="Sterbweideensthal"
    )
    assert bare == full_date == noisy_place


def test_same_name_different_birth_year_splits():
    """The three-node shape: two 1896 duplicates plus one born 1899.

    The two 1896/Sterbweideenstal mentions are one person (one id); the 1899
    mention is a second person (a different id).  This is the corpus shape
    the census in T03 reports on.
    """
    duplicate_a = stable_person_id(
        "Gottlieb", "Braun", birth_year="1896", birth_place="Sterbweideenstal"
    )
    duplicate_b = stable_person_id(
        "Gottlieb", "Braun", birth_year="1896", birth_place="Sterbweideenstal"
    )
    later_birth = stable_person_id(
        "Gottlieb", "Braun", birth_year="1899", birth_place="Sterbweideenstal"
    )

    assert duplicate_a == duplicate_b
    assert duplicate_a != later_birth
    assert len({duplicate_a, duplicate_b, later_birth}) == 2


def test_same_name_different_birth_place_splits():
    here = stable_person_id(
        "Anna", "Braun", birth_year="1896", birth_place="Sterbweideenstal"
    )
    elsewhere = stable_person_id(
        "Anna", "Braun", birth_year="1896", birth_place="Gnadental"
    )
    assert here != elsewhere


def test_same_name_different_death_data_splits():
    """Death data is part of the key, not just birth data."""
    first = stable_person_id(
        "Emil", "Steinmark", birth_year="1870", death_year="1940"
    )
    second = stable_person_id(
        "Emil", "Steinmark", birth_year="1870", death_year="1944"
    )
    assert first != second


def test_differing_name_splits():
    assert stable_person_id("Anna", "Braun", birth_year="1896") != stable_person_id(
        "Maria", "Braun", birth_year="1896"
    )


def test_stated_data_changes_the_id():
    """A person's id is their content: learning a birth year re-mints it.

    Pinned so the boundary is explicit -- "unchanged data keeps the same
    id" is the promise, not "a person keeps one id forever regardless of
    what the sources say".
    """
    bare = stable_person_id("Anna", "Braun")
    dated = stable_person_id("Anna", "Braun", birth_year="1896")
    assert bare != dated


# ---------------------------------------------------------------------------
# (c) The residual collision, stated rather than hidden
# ---------------------------------------------------------------------------


def test_same_name_people_are_split_by_birth_data():
    ids = {
        stable_person_id("Karl", "Braun", birth_year=year)
        for year in ("1896", "1899", "1902")
    }
    assert len(ids) == 3


def test_same_name_with_no_birth_data_is_the_documented_residual_collision():
    """Two same-named people with no dates are indistinguishable by design.

    INV-02 forbids edit distance and forbids guessing a split, so these
    share one id.  That is the limit the census measures; a human merges.
    """
    first = stable_person_id("Maria", "Steinmark")
    second = stable_person_id("Maria", "Steinmark")
    assert first == second

    key = identity_key("Maria", "Steinmark")
    assert key.birth_year is None
    assert key.birth_place is None
    assert key.death_year is None
    assert key.death_place is None
    # The name is complete -- the collision is missing data, not a broken name.
    assert key.is_matchable


def test_undated_and_dated_same_named_people_are_distinct():
    undated = stable_person_id("Maria", "Steinmark")
    dated = stable_person_id("Maria", "Steinmark", birth_year="1896")
    assert undated != dated


# ---------------------------------------------------------------------------
# (d) Determinism and variant-table resolution
# ---------------------------------------------------------------------------


def test_repeated_calls_are_deterministic():
    content = _content(
        "Anna", "Braun", birth_year="1896", birth_place="Sterbweideenstal"
    )
    assert len({_stable_id(content) for _ in range(5)}) == 1


def test_variant_spellings_resolve_to_one_stable_id():
    """Curated variant groups fold spellings; never edit distance (INV-02)."""
    table = load_variant_table()
    plain = stable_person_id(
        "Johann", "Steinmark", birth_year="1896", variant_table=table
    )
    variant = stable_person_id(
        "Hans", "Steynmark", birth_year="1896", variant_table=table
    )
    assert plain == variant


def test_variant_resolution_matches_the_shipped_table_by_default():
    """No explicit table means the shipped table -- the crawl's own vocabulary."""
    assert (
        stable_person_id("Johann", "Steinmark", birth_year="1896")
        == stable_person_id(
            "Hans", "Steynmark", birth_year="1896", variant_table=load_variant_table()
        )
    )


def test_identity_key_is_a_frozen_value_comparable_key():
    """Equal content means equal keys, so the id is a property of the key."""
    first = identity_key("Anna", "Braun", birth_year="1896", birth_place="Sterbweideenstal")
    second = identity_key(
        "Anna", "Braun", birth_year="12 Mar 1896", birth_place="Sterbweideensthal"
    )
    assert first == second
    assert isinstance(first, PersonIdentityKey)
    assert first.name_key == ("anna", "braun")
    assert first.stable_id == second.stable_id


# ---------------------------------------------------------------------------
# Pinned agreement with graph._canonical_identity_suffix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "1896",
        "12 Mar 1896",
        "abt 1896",
        "Sterbweideenstal",
        "Sterbweideensthal",
        "Neu Arcis",
        "gnadenthal",
    ],
)
def test_canonical_datum_agrees_with_the_graph_helper(value: str):
    """The module's pinned copy reads informative values exactly like graph.py.

    S04 promotes the graph helper; until then this test is the pin that
    keeps the copy from drifting.
    """
    assert canonical_identity_datum(value) == _canonical_identity_suffix(value)


@pytest.mark.parametrize("blank", [None, "", "   ", ",", "---"])
def test_blank_values_are_not_stated_rather_than_empty_string(blank):
    """Deliberate refinement: valueless input is one identity, not two.

    ``graph._canonical_identity_suffix`` returns ``""`` for a valueless
    string while this module reports ``None``, so an exported empty cell and
    a missing value do not become different people.
    """
    assert canonical_identity_datum(blank) is None


# ---------------------------------------------------------------------------
# Dependency and malformed-input boundaries (Q5 / Q7)
# ---------------------------------------------------------------------------


def test_missing_variant_data_bubbles_instead_of_degrading(monkeypatch):
    """The one external dependency is the packaged name_variants.json.

    If it cannot be read, the derivation must fail loudly rather than fall
    back to an unvariant-resolved name space (which would split one person
    into one id per spelling).  lru_cache does not cache exceptions, so the
    default path recovers on the next call.
    """

    def missing_table():
        raise FileNotFoundError("name_variants.json")

    person_identity._shipped_variant_table.cache_clear()
    monkeypatch.setattr(person_identity, "load_variant_table", missing_table)
    try:
        with pytest.raises(FileNotFoundError):
            identity_key("Anna", "Braun")
    finally:
        monkeypatch.undo()
        person_identity._shipped_variant_table.cache_clear()

    # Restored loader works again -- no poisoned memo, no swallowed failure.
    assert identity_key("Anna", "Braun").stable_id


def test_non_text_disambiguating_input_bubbles_instead_of_coercing():
    """A caller passing a non-string date gets a TypeError, not a silent id."""
    with pytest.raises(TypeError):
        canonical_identity_datum(1896)  # type: ignore[arg-type]
