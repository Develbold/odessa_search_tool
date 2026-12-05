"""The people CSV carries per-field statement sources (M065/S03, D196).

D196 decided the CSV is widened in place with one column per dated factual
field -- ``birth_year_sources``, ``birth_place_sources``,
``death_year_sources``, ``death_place_sources`` and
``death_context_sources`` -- rather than split into a second statements
file. Each cell is a JSON array in arrival order whose entries name the
stating document, the raw stated text and whether that statement currently
supplies the derived scalar. A reviewer can therefore see agreement and
disagreement on one row without opening the review export.

INV-05: every URL is ``example.invalid`` and every value is synthetic.
"""

from __future__ import annotations

import csv
import json

from odessa_tool.csv_export import _write_people_csv
from odessa_tool.graph import PersonGraph
from odessa_tool.models import DeathContext, FactSource
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

URL_A = "https://example.invalid/csv_a.txt"
URL_B = "https://example.invalid/csv_b.txt"
URL_C = "https://example.invalid/csv_c.txt"

STATEMENT_SOURCE_COLUMNS = [
    "birth_year_sources",
    "birth_place_sources",
    "death_year_sources",
    "death_place_sources",
    "death_context_sources",
    "emigration_destination_sources",
    "emigration_year_sources",
]

#: The pre-D196 header, in its original order. No existing column moved.
ORIGINAL_HEADER = [
    "id", "stable_id", "given_name", "surname", "other_given_names", "other_surnames",
    "father", "mother", "spouses",
    "sex", "birth_year", "birth_place", "death_year", "death_place",
    "depth_discovered", "notes", "sources",
]


def _rows(graph: PersonGraph, tmp_path):
    path = tmp_path / "people.csv"
    _write_people_csv(graph, path, 0.5)
    with path.open(encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return reader.fieldnames, list(reader)


def _graph_with_three_birth_year_statements() -> tuple[PersonGraph, str]:
    """One person; three documents each state ``birth_year``."""
    graph = PersonGraph()
    person = graph.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    graph.merge_person_attrs(
        person.id,
        sources=[URL_A, URL_B, URL_C],
        fact_sources={"birth_year": FactSource(URL_A, "row a: b. 1896")},
        birth_year="1896",
    )
    graph.merge_person_attrs(
        person.id,
        fact_sources={"birth_year": FactSource(URL_B, "row b: b. 1897")},
        birth_year="1897",
    )
    graph.merge_person_attrs(
        person.id,
        fact_sources={"birth_year": FactSource(URL_C, "row c: b. 1895")},
        birth_year="1895",
    )
    return graph, person.id


def test_sources_columns_are_appended_after_sources_without_moving_any(tmp_path):
    graph, _ = _graph_with_three_birth_year_statements()
    header, _ = _rows(graph, tmp_path)

    assert header[: len(ORIGINAL_HEADER)] == ORIGINAL_HEADER
    assert header[len(ORIGINAL_HEADER):] == STATEMENT_SOURCE_COLUMNS


def test_three_documents_state_one_birth_year_in_one_cell(tmp_path):
    graph, _ = _graph_with_three_birth_year_statements()
    _, (row,) = _rows(graph, tmp_path)

    entries = json.loads(row["birth_year_sources"])
    assert [entry["url"] for entry in entries] == [URL_A, URL_B, URL_C]
    assert [entry["value"] for entry in entries] == ["1896", "1897", "1895"]

    winners = [entry for entry in entries if entry["winner"]]
    assert len(winners) == 1
    assert winners[0]["value"] == row["birth_year"] == "1896"
    assert winners[0]["url"] == URL_A


def test_losing_documents_are_present_with_their_url_and_value(tmp_path):
    graph, _ = _graph_with_three_birth_year_statements()
    _, (row,) = _rows(graph, tmp_path)

    entries = json.loads(row["birth_year_sources"])
    losers = {entry["url"]: entry for entry in entries if not entry["winner"]}
    assert losers[URL_B]["value"] == "1897"
    assert losers[URL_C]["value"] == "1895"


def test_entry_key_set_is_exactly_url_value_winner(tmp_path):
    """D196 omits evidence text: a cell carries the claim, not its rows."""
    graph, _ = _graph_with_three_birth_year_statements()
    _, (row,) = _rows(graph, tmp_path)

    for entry in json.loads(row["birth_year_sources"]):
        assert set(entry) == {"url", "value", "winner"}
        assert "evidence" not in entry


def test_person_without_statements_gets_empty_arrays(tmp_path):
    graph = PersonGraph()
    graph.get_or_create_person("Katharina", "Sterbstift", VARIANTS, 0)
    _, (row,) = _rows(graph, tmp_path)

    for column in STATEMENT_SOURCE_COLUMNS:
        assert json.loads(row[column]) == [], column


def test_death_context_sources_render_the_display_value(tmp_path):
    graph = PersonGraph()
    person = graph.get_or_create_person("Otto", "Brenner", VARIANTS, 0)
    context = DeathContext("World War I", "killed", "1918")
    graph.merge_person_attrs(
        person.id,
        fact_sources={"death_context": FactSource(URL_A, "row: gefallen 1918")},
        death_context=context,
        death_kind="killed",
    )

    _, (row,) = _rows(graph, tmp_path)
    entries = json.loads(row["death_context_sources"])
    assert entries == [
        {"url": URL_A, "value": "World War I|killed|1918", "winner": True}
    ]
    assert entries[0]["value"] == context.display_value()


def test_sex_is_deliberately_excluded_from_the_widened_csv(tmp_path):
    graph, _ = _graph_with_three_birth_year_statements()
    header, _ = _rows(graph, tmp_path)

    assert "sex_sources" not in header


def test_existing_columns_keep_their_values(tmp_path):
    graph, person_id = _graph_with_three_birth_year_statements()
    _, (row,) = _rows(graph, tmp_path)

    assert row["id"] == person_id
    assert row["stable_id"] == graph.person_stable_id(graph.get_person(person_id))
    assert row["given_name"] == "Karl"
    assert row["surname"] == "Stumpp"
    assert row["birth_year"] == "1896"
    assert [url for url in (URL_A, URL_B, URL_C) if url in row["sources"]] == [
        URL_A, URL_B, URL_C,
    ]


def test_place_statements_appear_in_their_own_cell(tmp_path):
    graph = PersonGraph()
    person = graph.get_or_create_person("Maria", "Mueller", VARIANTS, 0)
    graph.merge_person_attrs(
        person.id,
        fact_sources={"birth_place": FactSource(URL_A, "row a: Alexanderhilf")},
        birth_place="Alexanderhilf",
    )
    graph.merge_person_attrs(
        person.id,
        fact_sources={"birth_place": FactSource(URL_B, "row b: Lustdorf")},
        birth_place="Lustdorf",
    )

    _, (row,) = _rows(graph, tmp_path)
    entries = json.loads(row["birth_place_sources"])
    assert [entry["value"] for entry in entries] == ["Alexanderhilf", "Lustdorf"]
    assert json.loads(row["birth_year_sources"]) == []
