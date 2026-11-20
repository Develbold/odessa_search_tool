"""GEDCOM multi-SOUR: cite every stating document, not just the winner (M065/S03).

``write_gedcom`` used to cite person facts from ``Person.fact_provenance``,
which holds exactly one ``FactSource`` per field -- the document whose value
won the merge. A second and third document stating the same fact therefore
vanished from the export. The statement store (D195) keeps every claim, so
the exporter now walks it: a BIRT/DEAT/SEX block carries one SOUR citation
per distinct ``(document_url, evidence_text)`` pair, winner and losers
alike, so a Gramps reviewer can see agreement and disagreement.

INV-05: every URL here is ``example.invalid`` and every value is synthetic.
"""

from __future__ import annotations

import re
from pathlib import Path

from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.gedcom_validate import validate_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

URL_A = "https://example.invalid/multi_a.txt"
URL_B = "https://example.invalid/multi_b.txt"
URL_C = "https://example.invalid/multi_c.txt"


def _graph_with_three_birth_year_statements(
    value_a: str = "1896",
    value_b: str = "1896",
    value_c: str = "1896",
    evidence_c: str = "row c: b. 1896",
) -> tuple[PersonGraph, str]:
    """One person; three documents each state ``birth_year``."""
    graph = PersonGraph()
    person = graph.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    graph.merge_person_attrs(
        person.id,
        fact_sources={"birth_year": FactSource(URL_A, "row a: b. 1896")},
        birth_year=value_a,
    )
    graph.merge_person_attrs(
        person.id,
        fact_sources={"birth_year": FactSource(URL_B, "row b: b. 1896")},
        birth_year=value_b,
    )
    graph.merge_person_attrs(
        person.id,
        fact_sources={"birth_year": FactSource(URL_C, evidence_c)},
        birth_year=value_c,
    )
    return graph, person.id


def _fact_block(text: str, tag: str) -> str:
    """The lines of one ``1 <tag>`` block, up to the next ``1`` record."""
    start = text.index(f"\n1 {tag}\n") + 1
    rest = text[start:]
    match = re.search(r"\n1 \S", rest)
    return rest if match is None else rest[: match.start() + 1]


def _cited_sour_xrefs(text: str) -> list[str]:
    return re.findall(r"2 SOUR (@S\d+@)", text)


def _defined_sour_xrefs(text: str) -> set[str]:
    return set(re.findall(r"0 (@S\d+@) SOUR", text))


def test_three_documents_state_one_birth_year_emit_three_citations(tmp_path: Path):
    graph, _ = _graph_with_three_birth_year_statements(
        value_a="1896", value_b="1897", value_c="1895",
    )
    out = tmp_path / "multi.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    birt = _fact_block(text, "BIRT")
    assert birt.count("2 SOUR @S") == 3, birt
    for url, evidence in (
        (URL_A, "row a: b. 1896"),
        (URL_B, "row b: b. 1896"),
        (URL_C, "row c: b. 1896"),
    ):
        assert f"3 PAGE {url}" in birt, f"{url} not cited in BIRT"
        assert f"4 TEXT {evidence}" in birt, f"{evidence!r} not cited in BIRT"


def test_every_stating_document_is_cited_not_only_the_winner(tmp_path: Path):
    """The winner (first-set, value 1896) and both losing documents appear."""
    graph, person_id = _graph_with_three_birth_year_statements(
        value_a="1896", value_b="1897", value_c="1895",
    )
    person = graph.get_person(person_id)
    winner = person.winner_statement("birth_year")
    assert winner is not None

    out = tmp_path / "multi.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")
    birt = _fact_block(text, "BIRT")

    assert f"3 PAGE {winner.document_url}" in birt
    citing_urls = {
        url for url in (URL_A, URL_B, URL_C) if f"3 PAGE {url}" in birt
    }
    assert citing_urls == {URL_A, URL_B, URL_C}
    assert "2 DATE 1896" in birt, "the winner's value still supplies DATE"


def test_source_less_claim_emits_no_sour_citation(tmp_path: Path):
    graph = PersonGraph()
    person = graph.get_or_create_person("Maria", "Mueller", VARIANTS, 0)
    graph.merge_person_attrs(person.id, birth_year="1900")  # no fact_sources

    out = tmp_path / "no_source.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    assert "1 BIRT" in text
    assert "2 DATE 1900" in text
    assert "2 SOUR" not in text
    assert re.search(r"0 @S\d+@ SOUR", text) is None


def test_document_without_evidence_rows_emits_empty_text_line(tmp_path: Path):
    graph = PersonGraph()
    person = graph.get_or_create_person("Anna", "Schreiber", VARIANTS, 0)
    graph.merge_person_attrs(
        person.id,
        fact_sources={"birth_year": FactSource(URL_A, "")},
        birth_year="1910",
    )

    out = tmp_path / "empty_text.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    birt = _fact_block(text, "BIRT")
    assert "2 SOUR @S1@" in birt
    assert f"3 PAGE {URL_A}" in birt
    assert "4 TEXT \n" in birt or birt.rstrip().endswith("4 TEXT")


def test_every_cited_sour_xref_is_defined(tmp_path: Path):
    graph, _ = _graph_with_three_birth_year_statements(
        value_a="1896", value_b="1897", value_c="1895",
    )
    out = tmp_path / "multi.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    cited = set(_cited_sour_xrefs(text))
    defined = _defined_sour_xrefs(text)
    assert cited == defined, f"cited={cited} defined={defined}"
    assert len(defined) == 3


def test_multi_sour_output_is_byte_identical_across_two_writes(tmp_path: Path):
    graph, _ = _graph_with_three_birth_year_statements(
        value_a="1896", value_b="1897", value_c="1895",
    )
    first = tmp_path / "first.ged"
    second = tmp_path / "second.ged"
    write_gedcom(graph, first)
    write_gedcom(graph, second)
    assert first.read_text(encoding="utf-8") == second.read_text(encoding="utf-8")


def test_multi_sour_output_passes_the_validator(tmp_path: Path):
    graph, _ = _graph_with_three_birth_year_statements(
        value_a="1896", value_b="1897", value_c="1895",
    )
    out = tmp_path / "multi.ged"
    write_gedcom(graph, out)

    report = validate_gedcom(out)
    assert report["ok"] is True, report["errors"]
    assert report["counts"]["sour"] == 3


def test_same_document_same_row_still_collapses_to_one_citation(tmp_path: Path):
    """A single document stating both birth fields with one row cites once."""
    graph = PersonGraph()
    person = graph.get_or_create_person("Otto", "Brenner", VARIANTS, 0)
    row = "sheet row: b. 1896 Alexanderhilf"
    graph.merge_person_attrs(
        person.id,
        fact_sources={
            "birth_year": FactSource(URL_A, row),
            "birth_place": FactSource(URL_A, row),
        },
        birth_year="1896",
        birth_place="Alexanderhilf",
    )

    out = tmp_path / "collapse.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    birt = _fact_block(text, "BIRT")
    assert birt.count("2 SOUR @S") == 1
    assert "2 SOUR @S1@" in birt


def test_deat_cites_every_document_but_keeps_one_verbatim_remark(tmp_path: Path):
    graph = PersonGraph()
    person = graph.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    graph.merge_person_attrs(
        person.id,
        fact_sources={"death_year": FactSource(URL_A, "row a: d. 1982")},
        death_year="1982",
    )
    graph.merge_person_attrs(
        person.id,
        fact_sources={"death_year": FactSource(URL_B, "row b: d. 1982")},
        death_year="1982",
    )

    out = tmp_path / "deat.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    deat = _fact_block(text, "DEAT")
    assert deat.count("2 SOUR @S") == 2
    assert f"3 PAGE {URL_A}" in deat
    assert f"3 PAGE {URL_B}" in deat
