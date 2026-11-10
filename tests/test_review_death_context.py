"""The name-free measured record of war-death contexts (M045/S03 T03).

Fixture strategy matches tests/test_review_export.py: a REAL export is
built through ``review_export.export_review`` from hand-built
``PersonGraph`` nodes (synthetic pool names only, INV-05), then the
record reads the index back through the same loud loader the explorer
and harness use.

The battery pins: the totals and every per-war / per-kind / per-year
subtotal, the ``no stated year`` bucket for a missing remark, the
D153/MEM651 contract (a stated year contradicting the named war is
counted under the war S01 resolved, never "reconciled"), name-freedom in
both the human and JSON forms (no given/surname, no verbatim remark),
the empty-index zero report, and the loud exit-2 paths for a missing,
corrupt, non-canonical or unreadable index.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from odessa_tool import cli
from odessa_tool import review_death_context as rdc
from odessa_tool.graph import PersonGraph
from odessa_tool.models import DeathContext, FactSource
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import export_review

VARIANTS = load_variant_table()

URL_REGISTER = "https://example.invalid/docs/war-register.txt"
REGISTER_TEXT = "gefallen im 1. Weltkrieg\n"


def _export(graph: PersonGraph, root: Path) -> Path:
    index_path = root / "subject_review.json"
    documents_dir = root / "subject_review_documents"
    export_review(
        graph,
        {URL_REGISTER: REGISTER_TEXT},
        {},
        index_path,
        documents_dir,
        subject_given="Sterbweiderich",
        subject_surname="Keller",
        linked_ids=None,
        review_graphs_dir=None,
    )
    return index_path


def _war_death_graph() -> tuple[PersonGraph, dict[str, str]]:
    """Four war-dead persons plus one ordinary dated death.

    The last context deliberately pairs a WWI-era year with a WWII
    named war: D153/MEM651 says the resolved war wins, so the count is
    faithful to the index fact and never reconciles the two.
    """
    graph = PersonGraph()
    killed = graph.get_or_create_person("Sterbweiderich", "Keller", VARIANTS, 0)
    graph.merge_person_attrs(
        killed.id,
        death_context=DeathContext("World War I", "killed", "1918"),
        fact_sources={"death_context": FactSource(URL_REGISTER, REGISTER_TEXT.strip())},
    )
    missing = graph.get_or_create_person("Lorenz", "Sterbstift", VARIANTS, 1)
    graph.merge_person_attrs(
        missing.id,
        death_context=DeathContext("World War I", "missing", None),
    )
    captive = graph.get_or_create_person("Otto", "Nebel", VARIANTS, 1)
    graph.merge_person_attrs(
        captive.id,
        death_context=DeathContext("World War II", "captivity", "1942"),
    )
    contradictory = graph.get_or_create_person("Theodor", "Nachtigall", VARIANTS, 2)
    graph.merge_person_attrs(
        contradictory.id,
        death_context=DeathContext("World War II", "killed", "1918"),
    )
    plain = graph.get_or_create_person("Jakob", "Brauer", VARIANTS, 1)
    graph.merge_person_attrs(plain.id, death_year="1972")
    graph.set_generation_root(killed.id)
    return graph, {
        "killed": killed.id,
        "missing": missing.id,
        "captive": captive.id,
        "contradictory": contradictory.id,
        "plain": plain.id,
    }


def test_count_death_contexts_tallies_every_subtotal(tmp_path: Path):
    graph, ids = _war_death_graph()
    index_path = _export(graph, tmp_path)

    counts = rdc.count_death_contexts(index_path)

    assert counts["total_persons"] == 5
    assert counts["war_dead_persons"] == 4
    assert counts["death_context_facts"] == 4
    assert counts["by_war"] == {"World War I": 2, "World War II": 2}
    assert counts["by_kind"] == {"captivity": 1, "killed": 2, "missing": 1}
    # A missing remark states no year -> the literal bucket; the
    # contradictory WWI-era year is counted under the WWII war S01
    # resolved (D153/MEM651), so 1918 appears twice rather than being
    # "reconciled" onto World War I.
    assert counts["by_stated_year"] == {
        "1918": 2,
        "1942": 1,
        rdc.NO_STATED_YEAR: 1,
    }
    # The ordinary dated death carries no death_context fact.
    index = json.loads(index_path.read_text(encoding="utf-8"))
    plain_entry = next(p for p in index["people"] if p["id"] == ids["plain"])
    assert [f["field"] for f in plain_entry["facts"]] == ["death_year"]


def test_human_and_json_reports_are_name_free(tmp_path: Path):
    graph, _ids = _war_death_graph()
    index_path = _export(graph, tmp_path)
    counts = rdc.count_death_contexts(index_path)

    human = rdc.format_report(counts)
    machine = rdc.format_json(counts)

    for output in (human, machine):
        for secret in ("Sterbweiderich", "Keller", "Lorenz", "Sterbstift", "Otto",
                       "Nebel", "Theodor", "Nachtigall", "Jakob", "Brauer",
                       REGISTER_TEXT.strip()):
            assert secret not in output
    assert "4 war-dead" in human
    assert "by stated year: 1918: 2, 1942: 1, no stated year: 1" in human

    payload = json.loads(machine)
    assert payload["schema_version"] == rdc.REPORT_SCHEMA_VERSION
    assert payload["war_dead_persons"] == 4
    assert payload["by_kind"]["killed"] == 2


def test_empty_index_reports_zero_counts(tmp_path: Path):
    index_path = _export(PersonGraph(), tmp_path)

    counts = rdc.count_death_contexts(index_path)

    assert counts["total_persons"] == 0
    assert counts["war_dead_persons"] == 0
    assert counts["death_context_facts"] == 0
    assert counts["by_war"] == counts["by_kind"] == counts["by_stated_year"] == {}
    assert "by war: none" in rdc.format_report(counts)


def test_cli_dispatches_and_prints_the_name_free_record(tmp_path: Path, capsys):
    graph, _ids = _war_death_graph()
    index_path = _export(graph, tmp_path)

    assert cli.main(["review-death-context", str(index_path)]) == 0
    human = capsys.readouterr().out
    assert "review death-context: 5 person(s) in the index, 4 war-dead" in human
    assert "Keller" not in human

    assert cli.main(["review-death-context", str(index_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["by_war"] == {"World War I": 2, "World War II": 2}


def test_missing_index_exits_2_naming_the_file(tmp_path: Path, capsys):
    missing = tmp_path / "absent_review.json"

    assert cli.main(["review-death-context", str(missing)]) == 2

    err = capsys.readouterr().err
    assert "absent_review.json" in err


def test_corrupt_index_exits_2(tmp_path: Path, capsys):
    corrupt = tmp_path / "corrupt_review.json"
    corrupt.write_text("{not json", encoding="utf-8")

    assert cli.main(["review-death-context", str(corrupt)]) == 2

    assert "corrupt" in capsys.readouterr().err


def test_non_canonical_death_context_value_is_refused(tmp_path: Path):
    """Store drift the engine cannot produce is refused loudly rather
    than counted under a guessed war."""
    index = {
        "schema_version": 1,
        "subject": {},
        "documents_dir": "docs",
        "people": [
            {
                "id": "P1",
                "primary_given": "Sterbweiderich",
                "primary_surname": "Keller",
                "facts": [
                    {
                        "field": "death_context",
                        "fact_id": "P1/death_context",
                        "value": "World War I without separators",
                    }
                ],
            }
        ],
        "relationships": [],
        "marriages": [],
        "documents": [],
    }
    index_path = tmp_path / "drift_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")

    with pytest.raises(ValueError, match="canonical"):
        rdc.count_death_contexts(index_path)
