"""Exact-suffix routing on the no-conflict path (M060/S03/T01).

The measured defect: a same-named person split off under their own birth
year collects only the facts that hard-contradict the default identity
(the 1861 death is impossible on the 1882-born default). Every later fact
stating the same 1888 birth data is INSIDE
``CONFLICTING_YEAR_GAP_THRESHOLD`` of the default's 1882 data, so
``resolve_identity_suffix`` saw no conflict and returned ``None`` -- the
fact routed to the 1882 default, and the relatives built from that
document followed it there. The 1888 identity's own birth data is the
data that split it off in the first place; an existing identity indexed
under exactly that canonical suffix is positive, exact evidence, not a
tolerance relaxation.

The contract these tests pin:

- an existing exact-suffix identity receives a fact that states its own
  birth data, even when the year is within tolerance of the default --
  and nothing new is minted (same node, same node count);
- an exact-suffix key that does NOT exist mints nothing: a near-miss year
  (1883, or 1887) keeps the historic default routing, because the
  within-threshold tolerance alone is never a routing signal;
- since M080/S01 a split key can be the composite digest (more than one
  vital datum stated). The rejoin recognises that form: a repeat stating
  the same datums hits the composite key, and a partial repeat (fewer
  datums) rejoins the name's single composite identity only when its
  recorded data is EXACTLY what the fact states -- two composite
  identities make the partial repeat ambiguous and it stays on the
  default;
- a mention that states no birth data at all (including a death-only
  mention) keeps the default path;
- the hot path does one identity-index dict get and never scans the
  variants (pinned by making the scan raise);
- a place-keyed exact suffix routes the same way, since the index key is
  the canonical suffix whatever shape the disambiguating data arrived in
  (INV-02: the machinery's own vocabulary, never an edit distance).

All names are drawn from the committed synthetic pool
(``SYNTHETIC_POOL`` in scripts/scan_personal_data.py); "Johann
Dornbrunn" is this defect's synthetic stand-in and has no real-world
referent (INV-05).
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool.graph import PersonGraph, _COMPOSITE_SUFFIX_PREFIX
from odessa_tool.models import Person
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

_GIVEN, _SURNAME = "Johann", "Dornbrunn"
_BIRTH_PLACE = "Arzis"


def _graph_1882_default() -> tuple[PersonGraph, Person]:
    """The default identity: "Johann Dornbrunn", born 1882, no stated
    birth place (exactly the shape that leaves the 1888 fact inside the
    tolerance and unconflicted)."""
    graph = PersonGraph()
    default = graph.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    graph.merge_person_attrs(default.id, birth_year="3 May 1882")
    return graph, default


def _split_off_1888(graph: PersonGraph) -> Person:
    """The 1888 identity as the crawl actually creates it: a hard
    contradiction (the stated 1861 death precedes the default's 1882
    birth) forces the split. Since M080/S01 the fact states three vital
    datums (birth year, birth place, death year), so the split key is the
    composite digest rather than the bare year -- re-baselined deliberately,
    not regenerated: the routing contract (the 1888 identity's own repeat
    mention lands on it, never the 1882 default) is unchanged.
    """
    suffix = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, "1888", _BIRTH_PLACE, death_year="1861",
    )
    assert suffix is not None, "the hard contradiction must split the 1888 identity"
    assert suffix.startswith(_COMPOSITE_SUFFIX_PREFIX), (
        "a three-datum split must mint the composite key, got "
        f"{suffix!r}"
    )
    person = graph.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 1, identity_suffix=suffix)
    graph.merge_person_attrs(
        person.id, birth_year="1888", birth_place=_BIRTH_PLACE, death_year="1861",
    )
    return person


def _split_suffix(graph: PersonGraph, person: Person) -> str | None:
    key = graph.identity_index_key_for_person(person.id)
    return key[2] if key is not None else None


def _consume(
    graph: PersonGraph, birth_year: str | None, birth_place: str | None,
    death_year: str | None = None, death_place: str | None = None,
) -> Person:
    """One fact through the crawl's resolve -> get_or_create seam."""
    suffix = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, birth_year, birth_place, death_year, death_place,
    )
    return graph.get_or_create_person(
        _GIVEN, _SURNAME, VARIANTS, 2, identity_suffix=suffix,
    )


def _same_named(graph: PersonGraph) -> list[Person]:
    return [p for p in graph.people() if p.primary_given == _GIVEN and p.primary_surname == _SURNAME]


# -- The routing itself --


def test_existing_exact_suffix_identity_receives_the_own_birth_data_fact():
    # The measured shape: 1882 default, existing 1888 identity, and a
    # second document's fact stating 1888 -- within tolerance of 1882, so
    # pre-fix it routed to the default and the 1888 person's own facts
    # landed on the 1882 node. M080/S01 T02: the split key is now composite,
    # so this partial (bare-year) repeat is recognised through the single
    # composite identity the name has, not through a single-datum key.
    graph, default = _graph_1882_default()
    split_off = _split_off_1888(graph)
    split_suffix = _split_suffix(graph, split_off)

    assert graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, "1888", None,
    ) == split_suffix
    landed = _consume(graph, "1888", None)

    assert landed.id == split_off.id
    assert landed.id != default.id
    assert len(_same_named(graph)) == 2, "exact-suffix routing must not mint a node"


def test_composite_repeat_states_its_own_full_data_and_routes():
    # The composite-form key hit: the repeat states the same three datums
    # the split minted from, so the exact composite key routes it.
    graph, default = _graph_1882_default()
    split_off = _split_off_1888(graph)

    landed = _consume(graph, "17 Mar 1888", _BIRTH_PLACE, death_year="1861")

    assert landed.id == split_off.id
    assert landed.id != default.id
    assert len(_same_named(graph)) == 2


def test_full_date_fact_routes_to_the_composite_suffix():
    # A fuller date is the same composite key: the digest canonicalizes the
    # year through _extract_year, so the same person's fuller statement is
    # not a new identity and not the default.
    graph, default = _graph_1882_default()
    split_off = _split_off_1888(graph)

    landed = _consume(graph, "17 Mar 1888", _BIRTH_PLACE)

    assert landed.id == split_off.id
    assert landed.id != default.id
    assert len(_same_named(graph)) == 2


def test_place_keyed_exact_suffix_routes_too():
    # The same rule for the other canonical shape: an identity indexed
    # under a normalized place (no birth year stated) receives a fact
    # stating that place, which does not conflict with the place-less
    # default.
    graph, default = _graph_1882_default()
    place_identity = graph.get_or_create_person(
        _GIVEN, _SURNAME, VARIANTS, 1, identity_suffix=_BIRTH_PLACE,
    )
    graph.merge_person_attrs(place_identity.id, birth_place=_BIRTH_PLACE)

    landed = _consume(graph, None, _BIRTH_PLACE)

    assert landed.id == place_identity.id
    assert landed.id != default.id
    assert len(_same_named(graph)) == 2


# -- The conservative guards: a missing key mints nothing --


def test_nonexistent_exact_suffix_does_not_mint_a_new_identity():
    # 1883 is inside the tolerance of both identities but names no
    # existing key: no new node, no silent pick between the two real
    # people -- the fact routes to the default exactly as before.
    graph, default = _graph_1882_default()
    split_off = _split_off_1888(graph)

    assert graph.resolve_identity_suffix(_GIVEN, _SURNAME, VARIANTS, "1883", None) is None
    landed = _consume(graph, "1883", None)

    assert landed.id == default.id
    assert landed.id != split_off.id
    assert len(_same_named(graph)) == 2


def test_within_tolerance_near_miss_is_not_an_exact_match():
    # 1887 is one year off the existing 1888 identity -- and that is not
    # an exact match. The tolerance is NOT relaxed: only a key that
    # actually exists routes, so the fact stays on the default.
    graph, default = _graph_1882_default()
    split_off = _split_off_1888(graph)

    landed = _consume(graph, "1887", _BIRTH_PLACE)

    assert landed.id == default.id
    assert landed.id != split_off.id
    assert len(_same_named(graph)) == 2


def test_data_less_mention_still_routes_to_the_default():
    # The reviewed E1 control's graph-level shape: a name-only mention
    # states no suffix at all, so nothing can match and the historic
    # default routing stands.
    graph, default = _graph_1882_default()
    split_off = _split_off_1888(graph)

    landed = _consume(graph, None, None)

    assert landed.id == default.id
    assert landed.id != split_off.id
    assert len(_same_named(graph)) == 2


def test_death_only_mention_still_routes_to_the_default():
    # The rule is scoped to the fact's OWN birth data, never death data
    # (nor record-context birth data, which callers pass as None here):
    # a death-only mention states no identity suffix.
    graph, default = _graph_1882_default()
    split_off = _split_off_1888(graph)

    assert graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, None, None, death_year="1888",
    ) is None
    assert split_off.id != default.id


# -- The hot path stays a single dict get --


def test_hot_path_does_no_variant_scan(monkeypatch):
    # An ordinary repeat mention must not pay for the identity-index scan
    # _split_off_variants performs. Both no-conflict outcomes -- an exact
    # key hit and a plain miss -- must resolve without ever reaching it.
    # The composite-sibling recognition reads the per-name map instead.
    graph, default = _graph_1882_default()
    split_off = _split_off_1888(graph)
    split_suffix = _split_suffix(graph, split_off)

    def _boom(*_args, **_kwargs):
        raise AssertionError("resolve_identity_suffix scanned the identity variants on the hot path")

    monkeypatch.setattr(PersonGraph, "_split_off_variants", _boom)

    assert graph.resolve_identity_suffix(_GIVEN, _SURNAME, VARIANTS, "1888", None) == split_suffix
    assert graph.resolve_identity_suffix(_GIVEN, _SURNAME, VARIANTS, "1883", None) is None
    assert split_off.id != default.id


def test_two_composite_identities_make_a_partial_repeat_ambiguous():
    # Two same-named same-year people split off on different places: a bare
    # bare-year repeat names neither one exactly, so the composite-sibling
    # lookahead is ambiguous and the historic default routing stands -- never
    # a silent pick between two real people (INV-02).
    graph, default = _graph_1882_default()
    arzis = _split_off_1888(graph)
    sarata_suffix = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, "1888", "Sarata", death_year="1861",
    )
    assert sarata_suffix is not None and sarata_suffix != _split_suffix(graph, arzis)
    sarata = graph.get_or_create_person(
        _GIVEN, _SURNAME, VARIANTS, 1, identity_suffix=sarata_suffix,
    )
    graph.merge_person_attrs(
        sarata.id, birth_year="1888", birth_place="Sarata", death_year="1861",
    )

    assert graph.resolve_identity_suffix(_GIVEN, _SURNAME, VARIANTS, "1888", None) is None
    landed = _consume(graph, "1888", None)

    assert landed.id == default.id
    assert landed.id not in {arzis.id, sarata.id}
    assert len(_same_named(graph)) == 3


def test_partial_repeat_with_a_different_place_stays_on_the_default():
    # The composite-sibling recognition is EXACT equality, not the
    # within-threshold tolerance: a bare-year-plus-other-place mention does
    # not positively state the 1888/Arzis person's data and must not rejoin it.
    graph, default = _graph_1882_default()
    split_off = _split_off_1888(graph)

    assert graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, "1888", "Sarata",
    ) is None
    landed = _consume(graph, "1888", "Sarata")

    assert landed.id == default.id
    assert landed.id != split_off.id
    assert len(_same_named(graph)) == 2


def test_exact_suffix_rejoin_emits_the_rejoin_reason_code(caplog):
    # Observability: the routing decision is countable in the log, with
    # the same [identity-rejoined] reason code the conflict-path rejoin
    # emits (never a new bespoke format).
    graph, _default = _graph_1882_default()
    _split_off_1888(graph)

    with caplog.at_level(logging.INFO, logger="odessa_tool.graph"):
        graph.resolve_identity_suffix(_GIVEN, _SURNAME, VARIANTS, "1888", None)

    rejoined = [m for m in caplog.messages if "[identity-rejoined]" in m]
    assert rejoined, "the exact-suffix rejoin must emit its [identity-rejoined] reason code"


if __name__ == "__main__":  # pragma: no cover - convenience only
    raise SystemExit(pytest.main([__file__, "-q"]))
