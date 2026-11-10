"""The people CSV is the flat view a human actually reviews, so every
note the crawl attached for review has to survive into it -- identity
splits, sanity violations, and sources contradicting each other."""

from __future__ import annotations

import csv

from odessa_tool.csv_export import _write_people_csv
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()


def _people_rows(graph: PersonGraph, tmp_path):
    path = tmp_path / "people.csv"
    _write_people_csv(graph, path, 0.5)
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_people_csv_carries_review_notes(tmp_path):
    g = PersonGraph()
    p = g.get_or_create_person("Magdalena", "Steinmark", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Jan 1906")
    g.merge_person_attrs(p.id, birth_year="18 Jan 1908")

    (row,) = _people_rows(g, tmp_path)
    assert row["birth_year"] == "1 Jan 1906"
    assert "18 Jan 1908" in row["notes"]


def test_people_csv_notes_column_is_empty_when_there_is_nothing_to_flag(tmp_path):
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1896")

    (row,) = _people_rows(g, tmp_path)
    assert row["notes"] == ""


def test_people_csv_stable_id_sits_beside_the_in_run_id(tmp_path):
    """D150: the additive cross-crawl identity is a column of its own,
    immediately after ``id`` -- P<n> stays the in-run handle and every
    pre-existing column keeps its position."""
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1896", birth_place="Alexanderhilf")

    path = tmp_path / "people.csv"
    _write_people_csv(g, path, 0.5)
    with path.open(encoding="utf-8") as f:
        reader = csv.DictReader(f)
        header = reader.fieldnames
        (row,) = list(reader)

    assert header[:3] == ["id", "stable_id", "given_name"]
    assert row["id"] == p.id
    assert row["stable_id"] == g.person_stable_id(p)
    assert len(row["stable_id"]) == 40
    assert row["birth_place"] == "Alexanderhilf"


def test_people_csv_stable_id_survives_blank_vital_data(tmp_path):
    """Boundary: a person with no birth/death data still gets a stable id
    (the name key alone), so the column is never empty for a real row --
    the documented S03 collision limit, not a missing value."""
    g = PersonGraph()
    p = g.get_or_create_person("Katharina", "Sterbstift", VARIANTS, 0)

    (row,) = _people_rows(g, tmp_path)
    assert row["stable_id"] == g.person_stable_id(p)
    assert len(row["stable_id"]) == 40
    assert row["birth_year"] == "" and row["death_year"] == ""
