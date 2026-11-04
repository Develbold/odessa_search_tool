"""Presence-seam semantics (S02 T01): identity-true present-person lookup.

Pins the seam's contract with synthetic fixtures only (INV-05: pooled
synthetic "Mustermann" names, no real personal data, no gitignored
corpus, no network): a person with facts is present; a bare exact-key node
is not; a person with only an edge is present; a variant-linked spelling
resolves to the same key; two same-key persons split by birth data both
appear under the key and are disambiguated by their facts; an absent
previous index yields None (cold run).

The seam is read-only: it builds the export's lookups and returns values,
never writes, never guesses (INV-02 exact keys only).
"""

from pathlib import Path

from odessa_tool import presence
from odessa_tool.normalization import VariantTable, person_identity_key
from odessa_tool.review_harness import DocumentStore, ReviewExport


def _fact(field: str, value: str) -> dict:
    """One synthetic vital fact entry (field + value)."""
    return {"field": field, "fact_id": f"F/{field}", "value": value}


def _build_export(people, relationships=(), marriages=(), variant_table=None):
    """Build a synthetic ReviewExport from (id, given, surname, facts) rows.

    ``people`` is an iterable of (id, given, surname, facts) tuples; the
    variant table is injectable so a variant-linked-spelling test can force
    two spellings onto one key without depending on the real table's
    contents.
    """
    variant_table = variant_table or VariantTable({}, {}, {})
    people_entries = []
    people_by_id = {}
    person_keys = {}
    for pid, given, surname, facts in people:
        entry = {
            "id": pid,
            "primary_given": given,
            "primary_surname": surname,
            "given_names": [given],
            "surnames": [surname],
            "depth_discovered": 0,
            "generation": 0,
            "notes": [],
            "warnings": [],
            "sources": [],
            "facts": list(facts),
        }
        people_entries.append(entry)
        people_by_id[pid] = entry
        person_keys[pid] = person_identity_key(given, surname, variant_table)
    index = {
        "schema_version": 1,
        "documents_dir": "docs",
        "subject": {},
        "people": people_entries,
        "relationships": list(relationships),
        "marriages": list(marriages),
        "documents": [],
    }
    return ReviewExport(
        index_path=Path("synthetic_review.json"),
        documents_dir=Path("docs"),
        index=index,
        people_by_id=people_by_id,
        person_keys=person_keys,
        facts_by_id={},
        documents=DocumentStore([], Path("docs")),
        variant_table=variant_table,
    )


# --- present vs bare-node ---------------------------------------------------


def test_person_with_facts_is_present():
    export = _build_export([
        ("p1", "Anna", "Mustermann", [_fact("birth_year", "1880")]),
        ("p2", "Johann", "Mustermann", []),  # bare node, no edges
    ])
    assert presence.present_person_ids(export) == {"p1"}


def test_bare_exact_key_node_is_not_present():
    # A person with no vital facts and no edges is NOT presence (MEM320,
    # MEM309): the searched-but-empty shape carries nothing learned.
    export = _build_export([
        ("p1", "Anna", "Mustermann", []),
        ("p2", "Johann", "Mustermann", []),
    ])
    assert presence.present_person_ids(export) == set()


def test_person_with_only_edge_is_present():
    # Presence is "at least one vital fact OR at least one edge": a person
    # with no vital facts but a relationship edge still counts as present.
    export = _build_export(
        [
            ("p1", "Anna", "Mustermann", []),
            ("p2", "Johann", "Mustermann", [_fact("birth_year", "1880")]),
        ],
        relationships=[
            {"type": "parent-child", "person_a": "p1", "person_b": "p2"},
        ],
    )
    assert presence.present_person_ids(export) == {"p1", "p2"}


def test_marriage_edge_counts_as_presence():
    export = _build_export(
        [
            ("p1", "Anna", "Mustermann", []),
            ("p2", "Johann", "Mustermann", []),
        ],
        marriages=[
            {"person_a": "p1", "person_b": "p2", "facts": []},
        ],
    )
    assert presence.present_person_ids(export) == {"p1", "p2"}


# --- identity keys ----------------------------------------------------------


def test_variant_linked_spelling_resolves_to_same_key():
    # Two different spellings resolve through the variant table to one
    # identity key (D-08 exact, never fuzzy): they collapse in the
    # presence-by-key map.
    variant_table = VariantTable(
        {}, {"catharina": "katharina"}, {},
    )
    export = _build_export(
        [
            ("p1", "Catharina", "Mustermann", [_fact("birth_year", "1880")]),
            ("p2", "Katharina", "Mustermann", [_fact("birth_year", "1880")]),
        ],
        variant_table=variant_table,
    )
    by_key = presence.presence_by_identity_key(export)
    assert by_key == {("katharina", "mustermann"): ["p1", "p2"]}


def test_two_same_key_persons_split_by_birth_data_both_appear_under_key():
    # Two persons sharing one identity key (INV-02: split identities, two
    # different people) both appear under the key, and their own vital
    # facts disambiguate which split a recall names -- never edit distance.
    export = _build_export([
        ("p1", "Anna", "Mustermann", [_fact("birth_year", "1880"),
                                       _fact("birth_place", "Odessa")]),
        ("p2", "Anna", "Mustermann", [_fact("birth_year", "1890"),
                                       _fact("birth_place", "Koblenz")]),
    ])
    present = presence.present_person_ids(export)
    assert present == {"p1", "p2"}
    by_key = presence.presence_by_identity_key(export)
    assert by_key == {("anna", "mustermann"): ["p1", "p2"]}
    # Each split disambiguates by its own birth facts.
    assert presence.identity_key_for(export, "p1") == person_identity_key(
        "Anna", "Mustermann", export.variant_table)
    assert presence.identity_key_for(export, "p2") == person_identity_key(
        "Anna", "Mustermann", export.variant_table)


def test_identity_key_for_returns_person_key():
    export = _build_export([
        ("p1", "Anna", "Mustermann", [_fact("birth_year", "1880")]),
    ])
    key = presence.identity_key_for(export, "p1")
    assert key.given == "anna"
    assert key.surname == "mustermann"


def test_presence_by_identity_key_excludes_bare_nodes():
    # A bare node shares a key with a present person but is not indexed as
    # present itself (presence is per-person, not per-key).
    export = _build_export([
        ("p1", "Anna", "Mustermann", [_fact("birth_year", "1880")]),
        ("p2", "Anna", "Mustermann", []),  # bare, no edges
    ])
    assert presence.present_person_ids(export) == {"p1"}
    assert presence.presence_by_identity_key(export) == {
        ("anna", "mustermann"): ["p1"],
    }


def test_empty_export_yields_empty_sets():
    # No people, no edges: presence is empty, and the by-key map is empty.
    export = _build_export([])
    assert presence.present_person_ids(export) == set()
    assert presence.presence_by_identity_key(export) == {}


# --- cold run ---------------------------------------------------------------


def test_load_previous_export_absent_index_yields_none(tmp_path):
    # An absent previous index is a clean cold-run sentinel: None, never an
    # exception.
    result = presence.load_previous_export(tmp_path, "sample")
    assert result is None


def test_load_previous_export_loads_real_index(tmp_path):
    import json

    index = {
        "schema_version": 1,
        "documents_dir": "docs",
        "subject": {},
        "people": [
            {"id": "p1", "primary_given": "Anna", "primary_surname": "Mustermann",
             "given_names": ["Anna"], "surnames": ["Mustermann"],
             "depth_discovered": 0, "generation": 0, "notes": [], "warnings": [],
             "sources": [], "facts": [_fact("birth_year", "1880")]},
        ],
        "relationships": [],
        "marriages": [],
        "documents": [],
    }
    (tmp_path / "sample_review.json").write_text(json.dumps(index), encoding="utf-8")

    export = presence.load_previous_export(tmp_path, "sample")
    assert export is not None
    assert presence.present_person_ids(export) == {"p1"}
    assert presence.presence_by_identity_key(export) == {
        ("anna", "mustermann"): ["p1"],
    }
