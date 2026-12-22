"""M088/S01 T01: derive alternate-surname terminal search subjects.

A searched person's ``Person.surnames`` set is populated by extraction's
``geb.``/``verh.`` ``self_alias`` harvest (merged in
``crawl.process_search_hit``). A recorded surname that is not the person's
own primary surname is an alternate convention -- a maiden name recorded
beside a married name, or the reverse -- and is a searchable signal for the
same person (FR-03, R137).

``derive_alternate_surname_subjects`` is the pure, conservative gate: it
returns bounded, deterministic, canonically deduped ``(given, alternate
surname)`` pairs and never compares names by similarity (INV-02). These
tests pin the skip rules, the per-person bound and the ordering the
byte-identical rollback test relies on.

INV-05: every name below is synthetic pool vocabulary
(Weber/Mueller/Brenner/Fischer, Otto/Anna/Karl) or a synthetic spelling
variant of it; the variant tables are built inline, never real family data.
"""

from __future__ import annotations

from odessa_tool import crawl, crawl_identity
from odessa_tool.models import Person
from odessa_tool.normalization import VariantTable


def _person(
    *,
    given: str = "Anna",
    surname: str = "Weber",
    surnames: set[str] | None = None,
) -> Person:
    """A minimal Person node carrying just the fields the derivation reads."""
    return Person(
        id="P1",
        primary_given=given,
        primary_surname=surname,
        surnames=set(surnames) if surnames is not None else set(),
    )


def _table(surname_map: dict[str, str] | None = None) -> VariantTable:
    return VariantTable(surname_map or {}, {}, {})


def test_multi_surname_woman_derives_the_non_primary_surname():
    """Default bound: the one alternate convention (Mueller beside Weber)
    is derived, and the primary surname is not."""
    person = _person(surname="Weber", surnames={"Weber", "Mueller"})
    assert crawl.derive_alternate_surname_subjects(person, _table()) == [
        ("Anna", "Mueller"),
    ]


def test_reverse_direction_derives_the_other_surname():
    """A woman recorded primarily under her married name derives the maiden
    name, and vice versa -- the derivation reads the recorded set, not the
    direction the crawl arrived from."""
    person = _person(surname="Mueller", surnames={"Mueller", "Weber"})
    assert crawl.derive_alternate_surname_subjects(person, _table()) == [
        ("Anna", "Weber"),
    ]


def test_spelling_variant_of_the_primary_surname_is_skipped():
    """A curated spelling variant of the person's own surname is not an
    alternate convention: searching it would duplicate the primary search.
    A genuine alternate in the same set still derives."""
    person = _person(
        surname="Mueller",
        surnames={"Müller", "Weber"},
    )
    # "Müller" normalizes to "muller", which the table resolves to the
    # primary's canonical "mueller".
    table = _table({"muller": "mueller"})
    assert crawl.derive_alternate_surname_subjects(person, table) == [
        ("Anna", "Weber"),
    ]


def test_two_spellings_of_one_alternate_yield_one_subject(monkeypatch):
    """Canonical dedup, isolated from the default bound: two source
    spellings that resolve to one canonical alternate surname produce one
    terminal subject, not two."""
    monkeypatch.setattr(
        crawl_identity, "MAX_ALTERNATE_SURNAME_SUBJECTS_PER_PERSON", 5,
    )
    person = _person(
        surname="Weber",
        surnames={"Brenner", "Brener"},
    )
    table = _table({"brener": "brenner"})
    assert crawl.derive_alternate_surname_subjects(person, table) == [
        ("Anna", "Brener"),
    ]


def test_default_bound_keeps_exactly_one_alternate():
    """The conservative per-person bound is one; a person with several
    distinct alternate surnames yields exactly one, choosing the first in
    sorted order."""
    person = _person(
        surname="Weber",
        surnames={"Mueller", "Fischer", "Brenner", "Weber"},
    )
    assert crawl.MAX_ALTERNATE_SURNAME_SUBJECTS_PER_PERSON == 1
    assert crawl.derive_alternate_surname_subjects(person, _table()) == [
        ("Anna", "Brenner"),
    ]


def test_output_is_sorted_deterministically(monkeypatch):
    """Iteration is ``sorted`` regardless of set insertion/hash order, so
    the enqueue sequence (and every byte-identical rollback comparison) is
    stable."""
    monkeypatch.setattr(
        crawl_identity, "MAX_ALTERNATE_SURNAME_SUBJECTS_PER_PERSON", 3,
    )
    person = _person(
        surname="Weber",
        surnames={"Mueller", "Fischer", "Brenner", "Weber"},
    )
    assert crawl.derive_alternate_surname_subjects(person, _table()) == [
        ("Anna", "Brenner"),
        ("Anna", "Fischer"),
        ("Anna", "Mueller"),
    ]


def test_empty_primary_given_yields_no_subjects():
    """D-08: every derived key is non-matchable when the given name is
    empty, so a one-part name can neither resolve nor be searched."""
    person = _person(given="", surname="Weber", surnames={"Weber", "Mueller"})
    assert crawl.derive_alternate_surname_subjects(person, _table()) == []


def test_empty_surname_set_yields_no_subjects():
    person = _person(surname="Weber", surnames=set())
    assert crawl.derive_alternate_surname_subjects(person, _table()) == []


def test_primary_surname_absent_from_set_still_yields_the_recorded_surname():
    """The derivation reads every recorded surname; the primary is only a
    baseline for the same-surname skip, not a required set member."""
    person = _person(surname="Weber", surnames={"Mueller"})
    assert crawl.derive_alternate_surname_subjects(person, _table()) == [
        ("Anna", "Mueller"),
    ]
