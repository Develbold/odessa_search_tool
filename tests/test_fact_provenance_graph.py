"""R016 at the graph layer: ``merge_person_attrs`` records, per field,
the FactSource of the value that won -- first-set, or a date refinement
that replaces the value. An equal, conflicting, or place-merged second
value never overwrites the incumbent's provenance; a fact merged without
``fact_sources`` leaves provenance absent; conflict-note semantics and
wording are unchanged (MEM026)."""

from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

_URL_A = "https://example.invalid/source-a.txt"
_URL_B = "https://example.invalid/source-b.txt"


def _person_with(field: str, value: str, source: FactSource | None):
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    fact_sources = {field: source} if source is not None else None
    g.merge_person_attrs(p.id, **{field: value}, fact_sources=fact_sources)
    return g, p


def test_first_set_records_the_fact_source():
    _, p = _person_with("birth_year", "1902", FactSource(_URL_A, "row A"))
    assert p.birth_year == "1902"
    assert p.fact_provenance["birth_year"] == FactSource(_URL_A, "row A")


def test_equal_second_value_keeps_the_incumbents_provenance():
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1902", fact_sources={"birth_year": FactSource(_URL_A, "row A")})
    # The same value again, from a different document: the value is
    # already there, so the incumbent's citation stays.
    g.merge_person_attrs(p.id, birth_year="1902", fact_sources={"birth_year": FactSource(_URL_B, "row B")})
    assert p.birth_year == "1902"
    assert p.fact_provenance["birth_year"] == FactSource(_URL_A, "row A")


def test_date_refinement_replaces_value_and_provenance():
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1902", fact_sources={"birth_year": FactSource(_URL_A, "row A")})
    # The register states the same birth more precisely.
    g.merge_person_attrs(
        p.id, birth_year="20 Oct 1902", fact_sources={"birth_year": FactSource(_URL_B, "row B")}
    )
    assert p.birth_year == "20 Oct 1902"
    assert p.fact_provenance["birth_year"] == FactSource(_URL_B, "row B")


def test_date_refinement_without_provenance_keeps_the_incumbents():
    # The refiner carries no provenance of its own: the value still wins,
    # but overwriting the incumbent's citation would fabricate attribution
    # -- so the incumbent's stays.
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1902", fact_sources={"birth_year": FactSource(_URL_A, "row A")})
    g.merge_person_attrs(p.id, birth_year="20 Oct 1902")
    assert p.birth_year == "20 Oct 1902"
    assert p.fact_provenance["birth_year"] == FactSource(_URL_A, "row A")


def test_conflicting_second_value_keeps_value_and_provenance_and_the_note():
    g = PersonGraph()
    p = g.get_or_create_person("Jakob", "Tannberg", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1847", fact_sources={"birth_year": FactSource(_URL_A, "row A")})
    g.merge_person_attrs(p.id, birth_year="1891", fact_sources={"birth_year": FactSource(_URL_B, "row B")})
    # The far-years gap case: first value still wins (unchanged behavior),
    # and the note that names the disagreement is still emitted.
    assert p.birth_year == "1847"
    assert p.fact_provenance["birth_year"] == FactSource(_URL_A, "row A")
    assert any("conflicting birth year" in note for note in p.notes)

    # Byte-identical note semantics and wording (MEM026): a graph that
    # went through the same merges with no provenance at all produces the
    # same notes.
    g2 = PersonGraph()
    p2 = g2.get_or_create_person("Jakob", "Tannberg", VARIANTS, 0)
    g2.merge_person_attrs(p2.id, birth_year="1847")
    g2.merge_person_attrs(p2.id, birth_year="1891")
    assert p.notes == p2.notes


def test_place_merge_keeps_the_incumbents_provenance():
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_place="Neu Arzis", fact_sources={"birth_place": FactSource(_URL_A, "row A")})
    # One village under two house styles: the first spelling survives and
    # the merge is only reported, so the surviving spelling's document
    # stays the citation.
    g.merge_person_attrs(p.id, birth_place="Neu Arcis", fact_sources={"birth_place": FactSource(_URL_B, "row B")})
    assert p.birth_place == "neu arcis"
    assert p.fact_provenance["birth_place"] == FactSource(_URL_A, "row A")
    assert any("Place spellings merged" in note for note in p.notes)


def test_no_fact_sources_records_no_provenance():
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1902", birth_place="Sterbweideenstal", sex="M")
    assert p.birth_year == "1902"
    assert p.fact_provenance == {}


def test_absent_or_none_field_records_nothing_and_overwrites_nothing():
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(
        p.id,
        birth_year="1902",
        birth_place="Sterbweideenstal",
        # Provenance for only one of the two winning fields, plus a None
        # entry: the other field's win records nothing.
        fact_sources={"birth_year": FactSource(_URL_A, "row A"), "birth_place": None},
    )
    assert p.fact_provenance == {"birth_year": FactSource(_URL_A, "row A")}
    assert p.birth_place == "Sterbweideenstal"
    # A later None entry must not clear an incumbent's provenance either.
    g.merge_person_attrs(p.id, birth_year="1902", fact_sources={"birth_year": None})
    assert p.fact_provenance["birth_year"] == FactSource(_URL_A, "row A")


def test_provenance_recorded_only_for_fields_that_won():
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1902", fact_sources={"birth_year": FactSource(_URL_A, "row A")})
    # A second value the merge discards (far-years conflict) must not add
    # the losing document's citation to any field.
    g.merge_person_attrs(p.id, birth_year="1891", fact_sources={"birth_year": FactSource(_URL_B, "row B")})
    assert list(p.fact_provenance) == ["birth_year"]
    assert p.fact_provenance["birth_year"].document_url == _URL_A