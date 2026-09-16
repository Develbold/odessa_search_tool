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
