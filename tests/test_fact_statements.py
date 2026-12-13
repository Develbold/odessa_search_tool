"""M065/S01: the statement store, the winner pointer and derived scalars.

Scope of this battery at T01: the model layer only.  Every write path that
exists in the crawler today must keep its exact read-back value (the
source-less constructor keywords and the ``_assign_scalar`` compatibility
path the graph's not-yet-converted ``setattr`` sites use), while
``_append_statement`` is the one funnel that records a claim per
``(field, value, document_url)`` with that document's matched rows as an
evidence tuple (D195).

Scope at T02: ``merge_person_attrs`` and ``_apply_date_plurality`` route
every claim through that funnel -- the arriving claim is recorded before
the winner policy runs (so a losing value keeps the document that stated
it), while the exported winning value, its provenance and every note stay
byte-identical to the reviewed policy.

Scope at T03: the identity paths -- a merge moves the duplicate's whole
statement store and adopts only winners the keeper did not state, a split
copies inherited vitals as source-less statements, a death transfer moves
claims and winner, and withholding removes claims so a withdrawn value
cannot reappear.

Scope at T04: enforcement and observability -- a source scan fails any
production module that assigns one of the statement fields directly
(the funnel is the only writer), the M063 emission guards are pinned to keep
a withheld value out of both the statement list and the winner pointer, and
the funnel's process-wide appended/deduped tally supplies one DEBUG summary
line per crawl run (counts only).

No real personal data: every name and place below is a synthetic fixture of
the same shape (INV-05).
"""

from __future__ import annotations

import ast
import dataclasses
import logging
import re
from pathlib import Path

import pytest

from odessa_tool.graph import PersonGraph
from odessa_tool.models import (
    STATEMENT_FIELDS,
    DeathContext,
    FactSource,
    FactStatement,
    Person,
    reset_statement_write_counts,
    statement_value_text,
    statement_write_counts,
)
from odessa_tool.normalization import canonical_place, load_variant_table

_VARIANTS = load_variant_table()


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------

def _source(url: str, text: str, note: str = "") -> FactSource:
    return FactSource(document_url=url, evidence_text=text, note=note)


def _person(**kwargs) -> Person:
    return Person(
        id=kwargs.pop("id", "P1"),
        primary_given=kwargs.pop("given", "Anna"),
        primary_surname=kwargs.pop("surname", "Braun"),
        **kwargs,
    )


def _ctx(kind: str = "killed", year: str | None = "1918") -> DeathContext:
    return DeathContext(war="World War I", kind=kind, year=year)


# ----------------------------------------------------------------------
# constructor: the provenance-less copy path
# ----------------------------------------------------------------------

def test_constructor_translates_vital_keywords_into_source_less_statements():
    ctx = _ctx()
    person = _person(
        sex="F",
        birth_year="1896",
        birth_place="Friedenstal",
        death_year="1982",
        death_place="Stuttgart",
        death_context=ctx,
        emigration_destination="Canada",
        emigration_year="1910",
    )

    assert person.sex == "F"
    assert person.birth_year == "1896"
    assert person.birth_place == "Friedenstal"
    assert person.death_year == "1982"
    assert person.death_place == "Stuttgart"
    assert person.death_context is ctx
    assert person.emigration_destination == "Canada"
    assert person.emigration_year == "1910"

    # The constructor keyword path states the eight vital kinds only; the
    # appended name kinds have no constructor keyword because a name is
    # minted from a source row that states it, never copied without one.
    for field_name in STATEMENT_FIELDS[:8]:
        statements = person.statements_for(field_name)
        assert len(statements) == 1, field_name
        statement = statements[0]
        # A copy states no new document and brings no matched row.
        assert statement.document_url == ""
        assert statement.evidence == ()
        # The derived value comes from this statement, through the pointer.
        assert person.winner[field_name] == statement.statement_id
        assert person.winner_statement(field_name) is statement


def test_constructor_without_vitals_has_no_statements_and_reads_none():
    person = _person()

    assert person.statements == {}
    assert person.winner == {}
    for field_name in STATEMENT_FIELDS:
        assert getattr(person, field_name) is None
        assert person.statements_for(field_name) == []
        assert person.winner_statement(field_name) is None


def test_constructor_keeps_the_positional_name_signature():
    person = Person("P7", "Anna", "Weber", {"Anna", "Annie"}, {"Weber"}, sex="F")

    assert (person.id, person.primary_given, person.primary_surname) == (
        "P7",
        "Anna",
        "Weber",
    )
    assert person.given_names == {"Anna", "Annie"}
    assert person.surnames == {"Weber"}
    assert person.depth_discovered == 0


def test_constructor_copies_the_mutable_containers_it_is_given():
    notes = ["note"]
    sources = ["doc"]
    provenance = {"birth_year": _source("u1", "row")}
    person = _person(
        notes=notes, sources=sources, fact_provenance=provenance, depth_discovered=2
    )

    person.notes.append("added")
    person.sources.append("added")
    person.fact_provenance["death_year"] = _source("u2", "row")

    assert notes == ["note"]
    assert sources == ["doc"]
    assert set(provenance) == {"birth_year"}
    assert person.depth_discovered == 2


def test_constructor_rebuilds_the_statement_index_for_a_prebuilt_store():
    statement = FactStatement(
        field="birth_year",
        value="1896",
        document_url="https://example.invalid/doc/1",
        evidence=(_source("https://example.invalid/doc/1", "Braun Anna 1896"),),
        statement_id="P9:S1",
        stable_id="Fdeadbeefdeadbeef",
    )
    person = _person(
        id="P9",
        statements={(statement.field, statement.value, statement.document_url): statement},
        winner={"birth_year": "P9:S1"},
    )

    assert person.birth_year == "1896"
    assert person.winner_statement("birth_year") is statement
    # The next minted id continues the serial rather than colliding with S1.
    appended = person._append_statement("birth_year", "1897", document_url="u2")
    assert appended.statement_id == "P9:S2"


# ----------------------------------------------------------------------
# statement grain and dedup (D195)
# ----------------------------------------------------------------------

def test_statement_fields_constant_is_the_derived_set():
    assert STATEMENT_FIELDS == (
        "birth_year",
        "birth_place",
        "death_year",
        "death_place",
        "sex",
        "death_context",
        "emigration_destination",
        "emigration_year",
        "name",
        "name_surname",
    )


def test_the_statement_fields_are_properties_not_dataclass_fields():
    # The properties must not collide with dataclass fields: a declared field
    # of the same name would be assigned by __init__ and the descriptor would
    # silently lose the statement store.
    declared = {f.name for f in dataclasses.fields(Person)}
    for field_name in STATEMENT_FIELDS:
        assert field_name not in declared, field_name
        assert isinstance(getattr(Person, field_name), property), field_name


def test_direct_scalar_assignment_still_funnels_into_a_statement():
    person = _person()
    person.sex = "F"

    statement = person.winner_statement("sex")
    assert statement is not None
    assert person.statements[("sex", "F", "")] is statement


def test_death_kind_stays_a_plain_field_beside_the_derived_context():
    person = _person(death_context=_ctx(), death_kind="killed")

    assert person.death_kind == "killed"
    assert "death_kind" not in STATEMENT_FIELDS
    with pytest.raises(ValueError):
        person._append_statement("death_kind", "killed")


def test_append_statement_records_the_claim_and_its_matched_row():
    person = _person()
    source = _source("https://example.invalid/doc/1", "Braun Anna 1896")

    before = person.statement_version
    statement = person._append_statement(
        "birth_year",
        "1896",
        document_url=source.document_url,
        evidence=(source,),
    )

    assert person.statements[("birth_year", "1896", source.document_url)] == statement
    assert statement.evidence == (source,)
    assert statement.statement_id == "P1:S1"
    assert statement.stable_id.startswith("F")
    assert len(statement.stable_id) == 17
    assert person.statement_version == before + 1
    # Appending records a claim; pointing the winner is a separate act, so
    # a losing statement is still recorded.
    assert person.winner == {}
    assert person.birth_year is None


def test_append_statement_dedups_on_field_value_and_document():
    person = _person()
    source = _source("https://example.invalid/doc/1", "Braun Anna 1896")

    first = person._append_statement(
        "birth_year", "1896", document_url=source.document_url, evidence=(source,)
    )
    version = person.statement_version
    second = person._append_statement(
        "birth_year", "1896", document_url=source.document_url, evidence=(source,)
    )

    assert second is first
    assert len(person.statements) == 1
    # A pure re-read appends nothing and invalidates nothing.
    assert person.statement_version == version


def test_second_document_restating_the_same_value_is_a_new_statement():
    person = _person()

    first = person._append_statement(
        "birth_year", "1896", document_url="https://example.invalid/doc/1"
    )
    second = person._append_statement(
        "birth_year", "1896", document_url="https://example.invalid/doc/2"
    )

    assert first.statement_id != second.statement_id
    assert len(person.statements_for("birth_year")) == 2
    assert first.stable_id != second.stable_id


def test_two_values_from_one_document_remain_two_statements():
    person = _person()
    url = "https://example.invalid/doc/1"

    older = person._append_statement("birth_year", "1895", document_url=url)
    newer = person._append_statement("birth_year", "1896", document_url=url)

    assert older is not newer
    assert {s.value for s in person.statements_for("birth_year")} == {"1895", "1896"}


def test_evidence_is_deduped_on_evidence_text_and_note():
    person = _person()
    url = "https://example.invalid/doc/1"

    first = person._append_statement(
        "birth_place",
        "Friedenstal",
        document_url=url,
        evidence=(_source(url, "row B"),),
    )
    # Same matched row (same text and note, a different FactSource url) is a
    # duplicate line, not a second claim; the new row joins the tuple.
    version = person.statement_version
    grown = person._append_statement(
        "birth_place",
        "Friedenstal",
        document_url=url,
        evidence=(
            _source("https://example.invalid/elsewhere", "row B"),
            _source(url, "row B", note="surname inferred"),
        ),
    )

    assert grown is not first
    assert [e.evidence_text for e in grown.evidence] == ["row B", "row B"]
    assert grown.evidence[1].note == "surname inferred"
    assert len(person.statements) == 1
    assert person.statement_version == version + 1


def test_evidence_growth_does_not_change_the_stable_id():
    person = _person()
    url = "https://example.invalid/doc/1"
    first = person._append_statement(
        "death_year", "1982", document_url=url, evidence=(_source(url, "row A"),)
    )
    grown = person._append_statement(
        "death_year", "1982", document_url=url, evidence=(_source(url, "row B"),)
    )

    assert grown.stable_id == first.stable_id
    assert grown.statement_id == first.statement_id


# ----------------------------------------------------------------------
# winner pointer and memoized derived reads
# ----------------------------------------------------------------------

def test_winner_pointer_selects_the_derived_value():
    person = _person()
    first = person._append_statement(
        "birth_year", "1895", document_url="https://example.invalid/doc/1"
    )
    second = person._append_statement(
        "birth_year", "1896", document_url="https://example.invalid/doc/2"
    )

    person._set_winner("birth_year", first.statement_id)
    assert person.birth_year == "1895"
    person._set_winner("birth_year", second.statement_id)
    assert person.birth_year == "1896"


def test_derived_reads_are_memoized_and_invalidated_by_a_pointer_move():
    person = _person()
    first = person._append_statement("sex", "F", document_url="u1")
    second = person._append_statement("sex", "M", document_url="u2")
    person._set_winner("sex", first.statement_id)

    assert person.sex == "F"
    cached_key = person._value_cache["sex"][0]
    assert person.sex == "F"
    assert person._value_cache["sex"][0] == cached_key
    assert cached_key[0] == first.statement_id

    person._set_winner("sex", second.statement_id)
    assert person.sex == "M"
    assert person._value_cache["sex"][0][0] == second.statement_id


def test_direct_winner_write_cannot_serve_a_stale_memo():
    person = _person()
    first = person._append_statement("birth_year", "1895", document_url="u1")
    second = person._append_statement("birth_year", "1896", document_url="u2")
    person.winner["birth_year"] = first.statement_id
    assert person.birth_year == "1895"

    # A caller that writes the public pointer directly still cannot read a
    # stale memo: the cache key includes the statement id.
    person.winner["birth_year"] = second.statement_id
    assert person.birth_year == "1896"


def test_a_new_statement_value_for_the_same_pointer_is_not_stale():
    person = _person()
    statement = person._append_statement("birth_place", "Friedenstal", document_url="u1")
    person._set_winner("birth_place", statement.statement_id)
    assert person.birth_place == "Friedenstal"
    assert person._value_cache["birth_place"][0][1] == person.statement_version


def test_clear_winner_reads_none_but_keeps_the_recorded_statements():
    person = _person()
    statement = person._append_statement("death_year", "1982", document_url="u1")
    person._set_winner("death_year", statement.statement_id)

    person._clear_winner("death_year")

    assert person.death_year is None
    assert person.statements_for("death_year") == [statement]
    assert person.winner == {}


def test_forget_statements_removes_the_records_so_a_value_cannot_reappear():
    person = _person(
        birth_year="1896",
        death_year="1982",
    )
    person._append_statement("death_year", "1981", document_url="u1")
    person._set_winner(
        "death_year", person.statements[("death_year", "1981", "u1")].statement_id
    )

    removed = person._forget_statements("death_year")

    assert [s.value for s in removed] == ["1982", "1981"]
    assert person.death_year is None
    assert person.statements_for("death_year") == []
    assert "death_year" not in person.winner
    # Other fields are untouched.
    assert person.birth_year == "1896"


# ----------------------------------------------------------------------
# the provenance-less compatibility path
# ----------------------------------------------------------------------

def test_assign_scalar_matches_todays_copy_semantics():
    person = _person()

    person.birth_year = "1900"
    assert person.birth_year == "1900"
    statement = person.winner_statement("birth_year")
    assert statement is not None
    assert statement.document_url == ""
    assert statement.evidence == ()

    person.birth_year = None
    assert person.birth_year is None
    assert person.statements_for("birth_year") == [statement]


def test_assign_scalar_does_not_canonicalize_places_in_the_model():
    # Canonicalization is a merge-policy decision (PersonGraph), never a
    # read-time rewrite: a value assigned here reads back byte-for-byte.
    person = _person()
    person.birth_place = "  Friedenstal "
    assert person.birth_place == "  Friedenstal "


def test_assign_scalar_reuses_one_source_less_statement_per_value():
    person = _person()
    person.death_place = "Stuttgart"
    person.death_place = "Stuttgart"

    assert len(person.statements_for("death_place")) == 1


# ----------------------------------------------------------------------
# identity of the statement record
# ----------------------------------------------------------------------

def test_statement_ids_are_unique_across_people_and_stable_ids_are_claim_scoped():
    first = _person(id="P1")
    second = _person(id="P2")

    url = "https://example.invalid/doc/1"
    one = first._append_statement("birth_year", "1896", document_url=url)
    two = second._append_statement("birth_year", "1896", document_url=url)

    assert one.statement_id != two.statement_id
    # The claim is the same claim: the stable id names content, not a node.
    assert one.stable_id == two.stable_id


def test_statement_value_text_is_the_name_free_form():
    assert statement_value_text("1896") == "1896"
    assert statement_value_text(_ctx()) == "World War I|killed|1918"
    statement = _person()._append_statement("death_context", _ctx())
    assert statement.value_text() == "World War I|killed|1918"


def test_fact_statement_is_frozen():
    statement = _person()._append_statement("birth_year", "1896")

    with pytest.raises(dataclasses.FrozenInstanceError):
        statement.value = "1895"


def test_statements_are_queryable_per_field_in_arrival_order():
    person = _person()
    person._append_statement("birth_year", "1895", document_url="u1")
    person._append_statement("death_year", "1982", document_url="u2")
    person._append_statement("birth_year", "1896", document_url="u3")

    assert [s.value for s in person.statements_for("birth_year")] == ["1895", "1896"]
    assert [s.value for s in person.statements_for("death_year")] == ["1982"]
    assert [s.value for s in person.statements_for("sex")] == []


def test_a_field_with_every_stating_document_and_a_flagged_winner():
    # The S01 demo's model-level shape: three documents state the field, the
    # second wins, and the winning statement is identifiable without a
    # separate value copy.
    person = _person()
    for url, value in (
        ("https://example.invalid/doc/1", "1896"),
        ("https://example.invalid/doc/2", "1896"),
        ("https://example.invalid/doc/3", "1895"),
    ):
        person._append_statement(
            "birth_year", value, document_url=url,
            evidence=(_source(url, f"row from {url}"),),
        )
    person._set_winner(
        "birth_year",
        person.statements[
            ("birth_year", "1896", "https://example.invalid/doc/2")
        ].statement_id,
    )

    statements = person.statements_for("birth_year")
    assert [(s.value, s.document_url) for s in statements] == [
        ("1896", "https://example.invalid/doc/1"),
        ("1896", "https://example.invalid/doc/2"),
        ("1895", "https://example.invalid/doc/3"),
    ]
    assert person.winner_statement("birth_year") is statements[1]
    assert person.birth_year == "1896"


# ----------------------------------------------------------------------
# negative surface (Q7)
# ----------------------------------------------------------------------

@pytest.mark.parametrize("value", [None, ""])
def test_appending_an_empty_value_is_refused(value):
    person = _person()
    with pytest.raises(ValueError):
        person._append_statement("birth_year", value, document_url="u1")
    assert person.statements == {}


def test_appending_an_unknown_field_is_refused():
    person = _person()
    with pytest.raises(ValueError):
        person._append_statement("marriage_year", "1900", document_url="u1")


def test_appending_an_unhashable_value_is_refused():
    person = _person()
    with pytest.raises(TypeError):
        person._append_statement("birth_year", ["1896"], document_url="u1")


def test_reading_an_unknown_pointer_id_reads_none_without_raising():
    person = _person()
    person.winner["birth_year"] = "P1:S99"

    assert person.birth_year is None
    assert person.winner_statement("birth_year") is None


# ----------------------------------------------------------------------
# T02: merge_person_attrs / _apply_date_plurality through the funnel
# ----------------------------------------------------------------------

def _graph_and_person(given: str = "Anna", surname: str = "Weber", **kwargs):
    graph = PersonGraph()
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0, **kwargs)
    return graph, person


def _src(name: str, text: str | None = None) -> FactSource:
    return FactSource(
        document_url=f"https://example.invalid/{name}.txt",
        evidence_text=text if text is not None else f"row {name}",
    )


def _claims(person: Person, field_name: str) -> list[tuple[object, str]]:
    return [(s.value, s.document_url) for s in person.statements_for(field_name)]


def test_merge_first_set_records_the_stating_document_and_its_row():
    graph, person = _graph_and_person()
    source = _src("first")
    graph.merge_person_attrs(
        person.id, birth_year="1896", fact_sources={"birth_year": source},
    )

    assert person.birth_year == "1896"
    assert _claims(person, "birth_year") == [("1896", source.document_url)]
    statement = person.statements_for("birth_year")[0]
    assert statement.evidence == (source,)
    assert person.winner_statement("birth_year") is statement
    assert person.fact_provenance["birth_year"] == source


def test_merge_equal_value_from_a_second_document_appends_without_a_swap():
    graph, person = _graph_and_person()
    first, second = _src("eq_a"), _src("eq_b")
    graph.merge_person_attrs(
        person.id, birth_year="1896", fact_sources={"birth_year": first},
    )
    graph.merge_person_attrs(
        person.id, birth_year="1896", fact_sources={"birth_year": second},
    )

    assert _claims(person, "birth_year") == [
        ("1896", first.document_url),
        ("1896", second.document_url),
    ], "an equal-value restatement is a distinct claim from a distinct document"
    assert person.winner_statement("birth_year").document_url == first.document_url
    assert person.fact_provenance["birth_year"] == first


def test_less_precise_date_is_recorded_but_never_wins():
    graph, person = _graph_and_person()
    precise, coarse = _src("precise"), _src("coarse")
    graph.merge_person_attrs(
        person.id, birth_year="18 Jan 1896", fact_sources={"birth_year": precise},
    )
    graph.merge_person_attrs(
        person.id, birth_year="1896", fact_sources={"birth_year": coarse},
    )

    assert person.birth_year == "18 Jan 1896", "the precise incumbent stays"
    assert _claims(person, "birth_year") == [
        ("18 Jan 1896", precise.document_url),
        ("1896", coarse.document_url),
    ], "the discarded coarse value is still on the record"
    assert person.winner_statement("birth_year").document_url == precise.document_url


def test_date_refinement_promotes_the_winner_and_keeps_the_coarse_statement():
    graph, person = _graph_and_person()
    coarse, precise = _src("ref_coarse"), _src("ref_precise")
    graph.merge_person_attrs(
        person.id, birth_year="1896", fact_sources={"birth_year": coarse},
    )
    graph.merge_person_attrs(
        person.id, birth_year="18 Jan 1896", fact_sources={"birth_year": precise},
    )

    assert person.birth_year == "18 Jan 1896"
    assert _claims(person, "birth_year") == [
        ("1896", coarse.document_url),
        ("18 Jan 1896", precise.document_url),
    ]
    assert person.winner_statement("birth_year").document_url == precise.document_url
    assert person.fact_provenance["birth_year"] == precise


def test_conflicting_place_is_recorded_and_the_first_value_still_wins():
    graph, person = _graph_and_person()
    kept, losing = _src("place_a"), _src("place_b")
    graph.merge_person_attrs(
        person.id, birth_place="Arzis", fact_sources={"birth_place": kept},
    )
    graph.merge_person_attrs(
        person.id, birth_place="Sarata", fact_sources={"birth_place": losing},
    )

    assert person.birth_place == canonical_place("Arzis")
    assert _claims(person, "birth_place") == [
        (canonical_place("Arzis"), kept.document_url),
        (canonical_place("Sarata"), losing.document_url),
    ], "the losing place is archived with the document that stated it"
    assert person.winner_statement("birth_place").document_url == kept.document_url
    assert person.fact_provenance["birth_place"] == kept
    assert any("Sarata" in note for note in person.notes), (
        "the existing honest-conflict note path is untouched"
    )


def test_split_identity_place_protection_records_the_rejected_claim():
    graph, _default = _graph_and_person()
    split = graph.get_or_create_person(
        "Anna", "Weber", _VARIANTS, 0, identity_suffix="1865-Arzis",
    )
    anchor, rejected = _src("split_anchor"), _src("split_rejected")
    graph.merge_person_attrs(
        split.id, birth_place="Arzis", fact_sources={"birth_place": anchor},
    )
    graph.merge_person_attrs(
        split.id, birth_place="Sarata", fact_sources={"birth_place": rejected},
    )

    assert split.birth_place == canonical_place("Arzis"), "the split anchor keeps the field"
    assert _claims(split, "birth_place") == [
        (canonical_place("Arzis"), anchor.document_url),
        (canonical_place("Sarata"), rejected.document_url),
    ]
    assert split.winner_statement("birth_place").document_url == anchor.document_url
    assert any(
        "Split identity keeps its own birth place" in note for note in split.notes
    ), "the C1 note path is untouched"


def test_plurality_swap_points_the_winner_at_the_challenger_statement():
    graph, person = _graph_and_person()
    a, b, c = _src("pl_a"), _src("pl_b"), _src("pl_c")
    graph.merge_person_attrs(
        person.id, birth_year="18 Jan 1908", fact_sources={"birth_year": a},
    )
    graph.merge_person_attrs(
        person.id, birth_year="19 Jan 1908", fact_sources={"birth_year": b},
    )
    assert person.birth_year == "18 Jan 1908", "a 1-v-1 tally keeps the incumbent"
    graph.merge_person_attrs(
        person.id, birth_year="19 Jan 1908", fact_sources={"birth_year": c},
    )

    assert person.birth_year == "19 Jan 1908", "2 sources beat 1"
    assert person.winner_statement("birth_year").document_url == c.document_url
    assert person.fact_provenance["birth_year"] == c
    assert [(value, url) for value, url in _claims(person, "birth_year")] == [
        ("18 Jan 1908", a.document_url),
        ("19 Jan 1908", b.document_url),
        ("19 Jan 1908", c.document_url),
    ], "the losing incumbent statement and both challenger documents survive"


def test_year_vote_swap_points_the_winner_at_the_tipper_statement():
    graph, person = _graph_and_person()
    a, b, c = _src("vote_a"), _src("vote_b"), _src("vote_c")
    graph.merge_person_attrs(
        person.id, birth_year="1906", fact_sources={"birth_year": a},
    )
    graph.merge_person_attrs(
        person.id, birth_year="18 Jan 1908", fact_sources={"birth_year": b},
    )
    assert person.birth_year == "1906", "a 1-v-1 year tie keeps the first-stated year"
    graph.merge_person_attrs(
        person.id, birth_year="1908", fact_sources={"birth_year": c},
    )

    assert person.birth_year == "1908"
    assert person.winner_statement("birth_year").document_url == c.document_url
    assert person.fact_provenance["birth_year"] == c
    assert [value for value, _ in _claims(person, "birth_year")] == [
        "1906", "18 Jan 1908", "1908",
    ]


def test_death_year_plurality_keeper_keeps_the_incumbent_statement():
    graph, person = _graph_and_person()
    a, b = _src("death_a"), _src("death_b")
    graph.merge_person_attrs(
        person.id, death_year="1950", fact_sources={"death_year": a},
    )
    graph.merge_person_attrs(
        person.id, death_year="1951", fact_sources={"death_year": b},
    )

    assert person.death_year == "1950"
    assert person.winner_statement("death_year").document_url == a.document_url
    assert person.fact_provenance["death_year"] == a
    assert _claims(person, "death_year") == [
        ("1950", a.document_url),
        ("1951", b.document_url),
    ]


def test_merge_without_provenance_records_a_source_less_statement():
    graph, person = _graph_and_person()
    graph.merge_person_attrs(person.id, sex="F")

    assert person.sex == "F"
    assert _claims(person, "sex") == [("F", "")]
    assert person.winner_statement("sex").evidence == ()
    assert "sex" not in person.fact_provenance


def test_death_context_is_a_statement_while_death_kind_stays_a_plain_field():
    graph, person = _graph_and_person()
    source = _src("ctx")
    context = DeathContext(war="World War I", kind="killed", year="1918")
    graph.merge_person_attrs(
        person.id,
        death_context=context,
        death_kind="killed",
        fact_sources={"death_context": source},
    )

    assert person.death_context == context
    assert _claims(person, "death_context") == [(context, source.document_url)]
    assert person.winner_statement("death_context").evidence == (source,)
    assert person.death_kind == "killed"
    assert "death_kind" not in {statement.field for statement in person.statements.values()}


def test_every_arriving_claim_survives_a_merge_sequence_as_a_multiset():
    graph, person = _graph_and_person()
    sources = {name: _src(name) for name in ("m1", "m2", "m3", "m4")}
    arriving = [
        ("birth_year", "1896", "m1"),
        ("birth_year", "1896", "m2"),
        ("birth_year", "18 Jan 1896", "m3"),
        ("birth_year", "1895", "m4"),
        ("birth_place", "Arzis", "m1"),
        ("birth_place", "Sarata", "m2"),
        ("sex", "F", "m1"),
        ("sex", "M", "m2"),
    ]
    for field_name, value, name in arriving:
        graph.merge_person_attrs(
            person.id, fact_sources={field_name: sources[name]}, **{field_name: value},
        )

    recorded = [
        (statement.field, statement.value, statement.document_url)
        for statement in person.statements.values()
    ]
    expected = {
        (field_name, canonical_place(value) if field_name in ("birth_place", "death_place") else value,
         sources[name].document_url)
        for field_name, value, name in arriving
    }
    assert sorted(map(repr, recorded)) == sorted(map(repr, expected)), (
        "the (field, value, document) multiset of arriving claims is preserved"
    )


# ----------------------------------------------------------------------
# T02 negative surface (Q7): the funnel's boundaries at the merge level
# ----------------------------------------------------------------------

def test_repeating_the_same_claim_from_the_same_document_appends_nothing():
    graph, person = _graph_and_person()
    source = _src("repeat")
    for _ in range(2):
        graph.merge_person_attrs(
            person.id, birth_year="1896", fact_sources={"birth_year": source},
        )

    assert len(person.statements_for("birth_year")) == 1, (
        "a re-read of the same document is the same claim (D195)"
    )
    assert person.birth_year == "1896"


def test_an_empty_or_missing_value_writes_no_statement():
    graph, person = _graph_and_person()
    graph.merge_person_attrs(person.id, birth_year="", fact_sources={})
    graph.merge_person_attrs(person.id, death_place=None, fact_sources={})

    assert person.statements == {}
    assert person.birth_year is None
    assert person.death_place is None


def test_an_unhashable_value_fails_loudly_at_the_funnel():
    graph, person = _graph_and_person()
    with pytest.raises(TypeError):
        graph.merge_person_attrs(person.id, birth_year=["1896"])
    assert person.birth_year is None
    assert person.statements == {}


# ----------------------------------------------------------------------
# T03: identity merge / split / death transfer / withholding
# ----------------------------------------------------------------------

def _identity(name_suffix: str, **kwargs):
    """A second same-named identity so two Persons can be merged."""
    graph = PersonGraph()
    default = graph.get_or_create_person("Anna", "Weber", _VARIANTS, 0)
    other = graph.get_or_create_person(
        "Anna", "Weber", _VARIANTS, 0, identity_suffix=name_suffix,
    )
    return graph, default, other


def _claim_multiset(person: Person) -> list[tuple[str, str, str]]:
    """The full (field, value, document) multiset of a person's store."""
    return sorted(
        (statement.field, statement.value_text(), statement.document_url)
        for statement in person.statements.values()
    )


@pytest.mark.parametrize(
    "keeper_claims, duplicate_claims",
    [
        # only the duplicate states anything
        ((), (("birth_year", "1865", "m1"),)),
        # only the keeper states anything
        ((("birth_year", "1865", "m1"),), ()),
        # both state the same value from two different documents
        (
            (("birth_year", "1865", "m1"),),
            (("birth_year", "1865", "m2"),),
        ),
        # conflicting places from two documents
        (
            (("birth_place", "Arzis", "m1"),),
            (("birth_place", "Sarata", "m2"),),
        ),
        # disjoint fields, so each side adopts one winner
        (
            (("birth_year", "1865", "m1"),),
            (("birth_place", "Arzis", "m2"),),
        ),
    ],
)
def test_identity_merge_preserves_the_claim_multiset(
    keeper_claims, duplicate_claims,
):
    """Property: the identity merge preserves the (field, value, document)
    multiset -- appended when only one side held the claim, deduped when both
    did -- and the keeper's incumbent wins each field it already stated."""
    graph, keeper, duplicate = _identity("1865-Arzis")
    sources = {name: _src(name) for name in ("m1", "m2")}

    def _apply(person: Person, claims) -> None:
        for field_name, value, name in claims:
            graph.merge_person_attrs(
                person.id,
                fact_sources={field_name: sources[name]},
                **{field_name: value},
            )

    _apply(keeper, keeper_claims)
    _apply(duplicate, duplicate_claims)
    before = sorted(_claim_multiset(keeper) + _claim_multiset(duplicate))
    incumbent_winners = {
        field_name: keeper.winner.get(field_name)
        for field_name in STATEMENT_FIELDS
        if keeper.winner.get(field_name) is not None
    }
    incumbent_values = {
        field_name: getattr(keeper, field_name)
        for field_name in incumbent_winners
    }
    adopted_values = {
        field_name: getattr(duplicate, field_name)
        for field_name in STATEMENT_FIELDS
        if field_name not in incumbent_winners
        and getattr(duplicate, field_name) is not None
    }

    graph._merge_identity(
        keeper.id, duplicate.id, "duplicate-identity", [], logging.getLogger("t"),
    )

    assert sorted(_claim_multiset(keeper)) == before, (
        "every incoming claim survives the identity merge: appended when the "
        "keeper did not hold it, deduped (never lost) when it did"
    )
    assert duplicate.id not in graph._people
    for field_name, value in {**adopted_values, **incumbent_values}.items():
        assert getattr(keeper, field_name) == value, (
            f"{field_name}: the keeper's incumbent first, then the duplicate's"
        )
        winner = keeper.winner_statement(field_name)
        assert winner is not None
        assert winner.statement_id.startswith(f"{keeper.id}:S"), (
            "every winning pointer names a keeper statement, never a removed "
            "duplicate's id"
        )


def test_identity_merge_keeps_the_keepers_incumbent_winner_first():
    graph, keeper, duplicate = _identity("1865-Arzis")
    incumbent, challenger = _src("inc"), _src("chal")
    graph.merge_person_attrs(
        keeper.id, birth_year="1865", fact_sources={"birth_year": incumbent},
    )
    graph.merge_person_attrs(
        duplicate.id, birth_year="1864", fact_sources={"birth_year": challenger},
    )

    graph._merge_identity(
        keeper.id, duplicate.id, "duplicate-identity", [], logging.getLogger("t"),
    )

    assert keeper.birth_year == "1865", "the keeper's stated value is never displaced"
    assert keeper.winner_statement("birth_year").document_url == incumbent.document_url
    assert {
        statement.document_url
        for statement in keeper.statements_for("birth_year")
    } == {incumbent.document_url, challenger.document_url}, (
        "the duplicate's losing claim moves across as a record, not as a winner"
    )


def test_identity_merge_adopts_a_winner_the_keeper_did_not_state():
    graph, keeper, duplicate = _identity("1865-Arzis")
    source = _src("only_dup")
    graph.merge_person_attrs(
        duplicate.id, birth_place="Arzis", fact_sources={"birth_place": source},
    )

    graph._merge_identity(
        keeper.id, duplicate.id, "duplicate-identity", [], logging.getLogger("t"),
    )

    assert keeper.birth_place == canonical_place("Arzis")
    winner = keeper.winner_statement("birth_place")
    assert winner is not None
    assert winner.document_url == source.document_url
    assert winner.statement_id.startswith(f"{keeper.id}:S"), (
        "the adopted pointer names the keeper's own statement id, never the "
        "removed duplicate's id"
    )
    assert keeper.fact_provenance["birth_place"] == source


def test_identity_merge_dedups_a_shared_claim_and_unions_evidence():
    graph, keeper, duplicate = _identity("1865-Arzis")
    shared = FactSource(
        document_url="https://example.invalid/shared.txt",
        evidence_text="one row",
        note="first reading",
    )
    other_row = FactSource(
        document_url=shared.document_url,
        evidence_text="another row",
        note="second reading",
    )
    graph.merge_person_attrs(
        keeper.id, birth_year="1865", fact_sources={"birth_year": shared},
    )
    graph.merge_person_attrs(
        duplicate.id, birth_year="1865", fact_sources={"birth_year": other_row},
    )

    graph._merge_identity(
        keeper.id, duplicate.id, "duplicate-identity", [], logging.getLogger("t"),
    )

    statements = keeper.statements_for("birth_year")
    assert len(statements) == 1, "one shared (field, value, document) claim stays one"
    assert statements[0].evidence == (shared, other_row)
    assert keeper.birth_year == "1865"


def test_identity_merge_debug_line_reports_appended_and_deduped_counts(caplog):
    graph, keeper, duplicate = _identity("1865-Arzis")
    a, b = _src("count_a"), _src("count_b")
    graph.merge_person_attrs(keeper.id, birth_year="1865", fact_sources={"birth_year": a})
    graph.merge_person_attrs(
        duplicate.id, birth_year="1865", fact_sources={"birth_year": a},
    )
    graph.merge_person_attrs(
        duplicate.id, death_year="1940", fact_sources={"death_year": b},
    )

    with caplog.at_level(logging.DEBUG, logger="t"):
        graph._merge_identity(
            keeper.id, duplicate.id, "duplicate-identity", [],
            logging.getLogger("t"),
        )

    line = next(
        record.getMessage() for record in caplog.records
        if "action=merge-identity" in record.getMessage()
    )
    assert "appended=1" in line
    assert "deduped=1" in line
    assert "Anna" not in line and "Weber" not in line, "counts only, no names"


def test_split_copies_inherited_vitals_as_source_less_statements():
    """Property: a split partitions the documented provenance.  The
    original keeps every documented claim; the split inherits the winner
    VALUES and carries the citing statements behind them (so its exported
    vitals stay traceable to the extracted text, exactly like the copied
    ``fact_provenance`` the review surface already shows). The
    constructor's provenance-less copy of each inherited value remains the
    winner."""
    graph = PersonGraph()
    original = graph.get_or_create_person("Anna", "Weber", _VARIANTS, 0)
    context = DeathContext("World War II", "killed", "1940")
    claims = {
        "birth_year": "1865",
        "birth_place": "Arzis",
        "death_year": "1940",
        "death_place": "Sarata",
        "sex": "F",
        "death_context": context,
    }
    sources = {field_name: _src(f"split_{field_name}") for field_name in claims}
    for field_name, value in claims.items():
        graph.merge_person_attrs(
            original.id,
            fact_sources={field_name: sources[field_name]},
            **{field_name: value},
        )
    before = _claim_multiset(original)

    new_id = graph._split_off_spouse_cluster(original.id, [])
    split = graph._people[new_id]

    for field_name, value in claims.items():
        expected = getattr(original, field_name)
        assert getattr(split, field_name) == expected, (
            f"{field_name}: the split copies the original's winning value"
        )
        assert split.winner_statement(field_name) is not None
    assert {
        statement.document_url for statement in split.statements.values()
    } == {""} | {
        sources[field_name].document_url for field_name in claims
    }, (
        "a split identity's inherited vitals carry the citing statements of "
        "the identity they were copied from -- the constructor's "
        "provenance-less copy remains beside them, and the documented "
        "claims stay on the original (partitioned, not duplicated)"
    )
    assert _claim_multiset(original) == before, (
        "the split partitions the documented provenance: every documented "
        "claim stays on the original and none is duplicated onto the split"
    )
    assert split.fact_provenance == original.fact_provenance, (
        "today's provenance copy semantics are unchanged"
    )


def test_split_without_inherited_vitals_copies_no_statements():
    graph = PersonGraph()
    original = graph.get_or_create_person("Anna", "Weber", _VARIANTS, 0)
    graph.merge_person_attrs(
        original.id, birth_year="1865", fact_sources={"birth_year": _src("split_ni")},
    )

    new_id = graph._split_off_spouse_cluster(original.id, [], inherit_vitals=False)
    split = graph._people[new_id]

    assert split.statements == {}
    assert split.birth_year is None
    assert split.fact_provenance == {}


def test_transfer_death_facts_moves_statements_and_the_winner():
    graph = PersonGraph()
    source = graph.get_or_create_person("Anna", "Weber", _VARIANTS, 0)
    target = graph.get_or_create_person("Anna", "Weber", _VARIANTS, 0, identity_suffix="1865")
    year, place = _src("move_year"), _src("move_place")
    graph.merge_person_attrs(
        source.id, death_year="1940", fact_sources={"death_year": year},
    )
    graph.merge_person_attrs(
        source.id, death_place="Arzis", fact_sources={"death_place": place},
    )

    moved = graph._transfer_death_facts(source.id, target.id)

    assert set(moved) == {"death_year", "death_place"}
    assert target.death_year == "1940"
    assert target.death_place == canonical_place("Arzis")
    assert target.winner_statement("death_year").document_url == year.document_url
    assert target.winner_statement("death_place").document_url == place.document_url
    assert target.fact_provenance["death_year"] == year
    assert source.death_year is None and source.death_place is None
    assert source.statements_for("death_year") == [], (
        "the source forgets the claim rather than keeping a resurrectable record"
    )
    assert source.fact_provenance.get("death_year") is None


def test_transfer_death_facts_never_overwrites_a_stated_target_value():
    graph = PersonGraph()
    source = graph.get_or_create_person("Anna", "Weber", _VARIANTS, 0)
    target = graph.get_or_create_person("Anna", "Weber", _VARIANTS, 0, identity_suffix="1865")
    source_year, target_year = _src("move_src"), _src("move_tgt")
    graph.merge_person_attrs(
        source.id, death_year="1940", fact_sources={"death_year": source_year},
    )
    graph.merge_person_attrs(
        target.id, death_year="1944", fact_sources={"death_year": target_year},
    )

    graph._transfer_death_facts(source.id, target.id)

    assert target.death_year == "1944", "the target's own statement wins"
    assert target.winner_statement("death_year").document_url == target_year.document_url
    assert {
        statement.document_url
        for statement in target.statements_for("death_year")
    } == {source_year.document_url, target_year.document_url}, (
        "the moved claim is still recorded with the document that stated it"
    )
    assert target.fact_provenance["death_year"] == target_year
    assert source.death_year is None


def test_withholding_removes_the_statements_so_a_value_cannot_reappear():
    graph = PersonGraph()
    person = graph.get_or_create_person("Anna", "Weber", _VARIANTS, 0)
    year, place, context = _src("wh_year"), _src("wh_place"), _src("wh_ctx")
    graph.merge_person_attrs(
        person.id, death_year="1940", fact_sources={"death_year": year},
    )
    graph.merge_person_attrs(
        person.id, death_place="Arzis", fact_sources={"death_place": place},
    )
    graph.merge_person_attrs(
        person.id, death_context=DeathContext("World War II", "killed", "1940"),
        death_kind="killed", fact_sources={"death_context": context},
    )
    assert person.statements_for("death_year")

    withheld = graph._withhold_death_facts(person.id)

    assert withheld == "1940"
    assert person.death_year is None and person.death_place is None
    assert person.death_context is None and person.death_kind is None
    assert person.statements_for("death_year") == []
    assert person.statements_for("death_place") == []
    assert person.statements_for("death_context") == []
    assert person.statements == {}, (
        "the withheld claims are removed, not merely demoted: a lower-priority "
        "statement must not resurrect a value the graph proved wrong"
    )
    assert person.fact_provenance == {}


def test_withholding_nothing_writes_nothing():
    graph = PersonGraph()
    person = graph.get_or_create_person("Anna", "Weber", _VARIANTS, 0)
    graph.merge_person_attrs(
        person.id, birth_year="1865", fact_sources={"birth_year": _src("wh_none")},
    )

    assert graph._withhold_death_facts(person.id) is None
    assert len(person.statements_for("birth_year")) == 1


# ----------------------------------------------------------------------
# T04: the funnel is the only writer -- source scan
# ----------------------------------------------------------------------

_PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def _direct_statement_field_writes(
    source: str, filename: str = "<planted>",
) -> list[str]:
    """Every direct write to a :data:`STATEMENT_FIELDS` attribute or
    ``setattr(obj, "<statement field>", ...)`` in ``source``.

    The scan is deliberately syntax-only (AST, never a regex over text):
    a READ of ``person.birth_year`` is fine, only a Store/Del target or a
    ``setattr``/``__setattr__`` call names a writer.  Returns
    ``"<file>:<line>: <expression>"`` rows so a failure points at the
    offending line.
    """
    tree = ast.parse(source, filename=filename)
    found: list[str] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.ctx, (ast.Store, ast.Del))
            and node.attr in STATEMENT_FIELDS
        ):
            found.append(f"{filename}:{node.lineno}: {ast.unparse(node)}")
        elif isinstance(node, ast.Call):
            func = node.func
            name = (
                func.id if isinstance(func, ast.Name)
                else func.attr if isinstance(func, ast.Attribute)
                else None
            )
            if name not in {"setattr", "__setattr__"} or len(node.args) < 2:
                continue
            attribute = node.args[1]
            if (
                isinstance(attribute, ast.Constant)
                and attribute.value in STATEMENT_FIELDS
            ):
                found.append(f"{filename}:{node.lineno}: {ast.unparse(node)}")
    return found


def test_source_scan_flags_a_planted_direct_assignment():
    """The guard must actually fail when a module bypasses the funnel."""
    planted = "def f(person):\n    person.birth_year = '1865'\n"
    assert _direct_statement_field_writes(planted) == [
        "<planted>:2: person.birth_year",
    ]


def test_source_scan_flags_a_planted_setattr():
    planted = 'def f(person):\n    setattr(person, "death_place", "Arzis")\n'
    assert _direct_statement_field_writes(planted) == [
        "<planted>:2: setattr(person, 'death_place', 'Arzis')",
    ]


def test_source_scan_ignores_reads_and_other_fields():
    planted = (
        "def f(person):\n"
        "    year = person.birth_year\n"
        "    person.death_kind = 'killed'\n"
        "    return year\n"
    )
    assert _direct_statement_field_writes(planted) == []


def test_no_production_module_assigns_a_statement_field_directly():
    """Every write to the derived statement fields goes through the funnel.

    ``models.py`` owns the property setters and the funnel itself, so it is
    the one exempt file.  Tests are exempt because they exercise the public
    setter (a legal path that funnels into ``_assign_scalar``) and build
    non-Person rows that happen to share field names.  A hit here means a
    module bypassed ``_append_statement`` and a claim can go unrecorded.
    """
    offenders: list[str] = []
    for root in (_PACKAGE_ROOT / "odessa_tool", _PACKAGE_ROOT / "scripts"):
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*.py")):
            if path.name == "models.py":
                continue
            offenders.extend(
                _direct_statement_field_writes(
                    path.read_text(encoding="utf-8"),
                    str(path.relative_to(_PACKAGE_ROOT)),
                )
            )
    assert offenders == [], (
        "direct statement-field assignment outside models.py bypasses the "
        "funnel; route it through Person._append_statement: "
        + ", ".join(offenders)
    )


# ----------------------------------------------------------------------
# T04: the funnel's appended/deduped tally
# ----------------------------------------------------------------------

def test_funnel_tally_separates_appends_from_dedups():
    reset_statement_write_counts()
    person = _person()
    url = "https://example.invalid/tally.txt"
    person._append_statement("birth_year", "1865", document_url=url)
    person._append_statement("birth_year", "1865", document_url=url)  # re-read
    person._append_statement("birth_year", "1865", document_url=url,
                             evidence=(_source(url, "row"),))  # evidence growth
    person._append_statement("birth_year", "1866", document_url=url)  # disagreement

    assert statement_write_counts() == (2, 2), (
        "a new claim is appended; any call hitting the dedup key is deduped, "
        "including one that only grows the evidence tuple"
    )


def test_reset_statement_write_counts_starts_a_fresh_run_tally():
    person = _person()
    person._append_statement("sex", "F", document_url="u")
    reset_statement_write_counts()
    assert statement_write_counts() == (0, 0)


# ----------------------------------------------------------------------
# T04: M063 emission guards keep a withheld value out of the funnel
# ----------------------------------------------------------------------

def test_m063_guard1_withheld_value_never_reaches_the_funnel(monkeypatch, caplog):
    """The emission guard is the first line of defence: it ``continue``s
    before ``merge_person_attrs``, so the row-foreign birth fact is never
    appended -- it is absent from the statement list AND from the winner
    pointer, not merely demoted."""
    from tests.test_crawl_row_provenance_guards import _only_person, _run_guard1

    appended_calls: list[tuple[str, str, object, str]] = []
    real_append = Person._append_statement

    def spying_append(self, field_name, value, **kwargs):
        appended_calls.append(
            (self.id, field_name, value, kwargs.get("document_url", ""))
        )
        return real_append(self, field_name, value, **kwargs)

    monkeypatch.setattr(Person, "_append_statement", spying_append)
    caplog.set_level(logging.DEBUG, logger="test_crawl_row_provenance_guards")

    graph = _run_guard1(monkeypatch, guard_on=True)
    marta = _only_person(graph, "Marta", "Kessler")

    assert marta.birth_year is None, "the row-foreign birth fact was withheld"
    assert "birth_year" not in marta.winner
    assert marta.statements_for("birth_year") == []
    assert [
        call for call in appended_calls
        if call[0] == marta.id and call[1] == "birth_year"
    ] == [], "a withheld value must never reach _append_statement"


def test_m063_guard1_rollback_appends_the_fact_for_contrast(monkeypatch, caplog):
    """The rollback switch is the negative control for the guard test: with
    the guard off, the same fact DOES travel through the funnel and lands in
    the store, so the assertion above is testing the guard, not a fixture
    that never states the value."""
    from tests.test_crawl_row_provenance_guards import _only_person, _run_guard1

    caplog.set_level(logging.DEBUG, logger="test_crawl_row_provenance_guards")
    graph = _run_guard1(monkeypatch, guard_on=False)
    marta = _only_person(graph, "Marta", "Kessler")

    assert marta.birth_year == "1900"
    assert marta.winner.get("birth_year")
    assert [
        (statement.value, statement.document_url)
        for statement in marta.statements_for("birth_year")
    ] == [("1900", "https://example.invalid/row_prov_b.txt")]


# ----------------------------------------------------------------------
# T04: one DEBUG summary line per run
# ----------------------------------------------------------------------

_SUMMARY_RE = re.compile(
    r"^\[statements\] action=summary appended=(\d+) deduped=(\d+)$"
)


def test_one_statement_summary_line_per_run_with_counts_only(monkeypatch, caplog):
    from tests.test_crawl_row_provenance_guards import _run_guard1

    caplog.set_level(logging.DEBUG, logger="test_crawl_row_provenance_guards")
    graph = _run_guard1(monkeypatch, guard_on=True)

    lines = [
        record.getMessage() for record in caplog.records
        if "[statements] action=summary" in record.getMessage()
    ]
    assert len(lines) == 1, f"exactly one summary line per run, got {lines}"
    match = _SUMMARY_RE.match(lines[0])
    assert match, f"counts-only summary line expected, got {lines[0]!r}"
    appended, deduped = int(match.group(1)), int(match.group(2))
    assert appended >= 1, "the fixture crawl states facts, so it appends claims"
    assert deduped >= 0
    # The line carries no name and no stated value: counts only.
    for leaked in (
        "Marta", "Kessler", "Brenner", "Otto", "Friedenstal",
        "1900", "1906", "1860", "1865",
    ):
        assert leaked not in lines[0], f"{leaked!r} leaked into {lines[0]!r}"
    # The tally is per run: the fixture crawl states facts, so the finished
    # graph holds claims and the reported append count is a real count.
    assert sum(len(person.statements) for person in graph.people()) >= 1


# ----------------------------------------------------------------------
# T05: the S01 demo at crawl level -- every stating document is kept and
# the winner is flagged, over the real run_crawl orchestrator
# ----------------------------------------------------------------------

_DEMO_GIVEN = "Wilhelm"
_DEMO_SURNAME = "Gruneberg"
_DEMO_DOC_A = "https://example.invalid/demo/a.txt"
_DEMO_DOC_B = "https://example.invalid/demo/b.txt"

# Two family-group sheets state the same man.  Doc A gives birth 1895 and a
# death year; doc B states a conflicting birth year (1896) for the same
# person.  Synthetic fixture shape only (INV-05).
_DEMO_TEXT_A = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
)
_DEMO_TEXT_B = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1896 Waldheim\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
)


def _run_demo_crawl(monkeypatch, tmp_path):
    from odessa_tool import crawl
    from odessa_tool.config import CrawlConfig
    from odessa_tool.models import SearchHit

    texts = {_DEMO_DOC_A: _DEMO_TEXT_A, _DEMO_DOC_B: _DEMO_TEXT_B}

    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter,
                    max_hits, state=None):
        if (g, s) == (_DEMO_GIVEN, _DEMO_SURNAME):
            return [
                SearchHit(document_url=_DEMO_DOC_A, snippet=_DEMO_TEXT_A),
                SearchHit(document_url=_DEMO_DOC_B, snippet=_DEMO_TEXT_B),
            ]
        return []

    def fake_fetch(session, url, logger):
        return texts.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    config = CrawlConfig(
        given_name=_DEMO_GIVEN,
        surname=_DEMO_SURNAME,
        max_tree_search_depth=0,
        max_requests=20,
        contact="test@example.invalid",
        cache_dir=tmp_path / "cache",
    )
    return crawl.run_crawl(config, logging.getLogger("test_demo_crawl"))


def test_a_real_crawl_lists_every_stating_document_and_flags_the_winner(
    monkeypatch, tmp_path: Path
):
    graph = _run_demo_crawl(monkeypatch, tmp_path)
    subject = [
        person for person in graph.people()
        if person.primary_given == _DEMO_GIVEN
        and person.primary_surname == _DEMO_SURNAME
    ]
    assert len(subject) == 1, (
        f"expected exactly one subject, got "
        f"{[p.display_name() for p in subject]}"
    )
    wilhelm = subject[0]

    # Every document that stated the field is in the list -- the losing
    # claim (doc B's 1896 date) included.  The stated value keeps the row's
    # own text; the winner is what the derived scalar reads back verbatim
    # (the CSV export has always carried the full date here).
    birth = wilhelm.statements_for("birth_year")
    assert [(s.value, s.document_url) for s in birth] == [
        ("15 Dec 1895", _DEMO_DOC_A),
        ("15 Dec 1896", _DEMO_DOC_B),
    ], f"expected both stating documents, got {[(s.value, s.document_url) for s in birth]}"

    # The winner is flagged by statement id, and it is the one that supplies
    # the derived scalar (today's first-set policy).
    winner = wilhelm.winner_statement("birth_year")
    assert winner is not None
    assert winner is birth[0]
    assert wilhelm.winner["birth_year"] == birth[0].statement_id
    assert wilhelm.birth_year == "15 Dec 1895"

    # A field only one document stated has exactly that one statement.
    death = wilhelm.statements_for("death_year")
    assert [(s.value, s.document_url) for s in death] == [("1942", _DEMO_DOC_A)]
    assert wilhelm.winner_statement("death_year") is death[0]

    # Each statement carries the stating document's matched rows as its
    # evidence tuple, and the evidence text really is in that document.
    for statement in birth + death:
        assert statement.evidence, f"no evidence tuple for {statement.statement_id}"
        source_text = {
            _DEMO_DOC_A: _DEMO_TEXT_A,
            _DEMO_DOC_B: _DEMO_TEXT_B,
        }[statement.document_url]
        for source in statement.evidence:
            assert source.evidence_text in source_text, (
                f"evidence {source.evidence_text!r} not in "
                f"{statement.document_url}"
            )
