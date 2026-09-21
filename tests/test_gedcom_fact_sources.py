"""GEDCOM per-fact SOUR/PAGE/TEXT citations (R017/R018).

Tests that BIRT/DEAT/SEX facts emit structured source citations from
Person.fact_provenance, and that source records are emitted correctly.
"""

from __future__ import annotations

import re
from pathlib import Path

from gedcom.parser import Parser

from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

URL1 = "https://example.invalid/doc1.txt"
URL2 = "https://example.invalid/doc2.txt"


def _graph_with_birt_provenance(
    birth_year_url: str = URL1,
    birth_year_ev: str = "Karl Stumpp b. 1896",
    birth_place_url: str = URL1,
    birth_place_ev: str = "Karl Stumpp b. 1896",
    death_year_url: str | None = None,
    death_year_ev: str = "",
    sex_url: str | None = None,
    sex_ev: str = "male",
) -> PersonGraph:
    g = PersonGraph()
    person = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    fact_sources: dict[str, FactSource] = {
        "birth_year": FactSource(document_url=birth_year_url, evidence_text=birth_year_ev),
        "birth_place": FactSource(document_url=birth_place_url, evidence_text=birth_place_ev),
    }
    if death_year_url is not None:
        fact_sources["death_year"] = FactSource(document_url=death_year_url, evidence_text=death_year_ev)
    if sex_url is not None:
        fact_sources["sex"] = FactSource(document_url=sex_url, evidence_text=sex_ev)
    attrs: dict = {"birth_year": "1896", "birth_place": "Alexanderhilf"}
    if death_year_url is not None:
        attrs["death_year"] = "1982"
    if sex_url is not None:
        attrs["sex"] = "M"
    g.merge_person_attrs(person.id, fact_sources=fact_sources, **attrs)
    return g


def _sour_xrefs_in_text(text: str) -> list[str]:
    return re.findall(r"2 SOUR (@S\d+@)", text)


def _defined_sour_xrefs(text: str) -> set[str]:
    return set(re.findall(r"0 (@S\d+@) SOUR", text))


def test_birt_citation_carries_page_and_text(tmp_path: Path):
    g = _graph_with_birt_provenance()
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")

    assert "1 BIRT" in text
    assert "2 SOUR @S1@" in text
    assert f"3 PAGE {URL1}" in text
    assert "3 DATA" in text
    assert "4 TEXT Karl Stumpp b. 1896" in text


def test_sex_citation_emitted(tmp_path: Path):
    g = _graph_with_birt_provenance(sex_url=URL1, sex_ev="M found in record")
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")

    # SEX line followed by its citation
    lines = text.splitlines()
    sex_idx = next(i for i, l in enumerate(lines) if l == "1 SEX M")
    assert lines[sex_idx + 1].startswith("2 SOUR @S")
    assert "4 TEXT M found in record" in text


def test_deat_citation_emitted(tmp_path: Path):
    g = _graph_with_birt_provenance(death_year_url=URL2, death_year_ev="died 1982")
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")

    assert "1 DEAT" in text
    assert "4 TEXT died 1982" in text
    # URL2 cited for DEAT
    assert f"3 PAGE {URL2}" in text


def test_same_row_collapses_to_one_citation(tmp_path: Path):
    # birth_year and birth_place from same URL + same evidence → one citation
    g = _graph_with_birt_provenance(
        birth_year_url=URL1, birth_year_ev="row text",
        birth_place_url=URL1, birth_place_ev="row text",
    )
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")

    birt_section_start = text.index("1 BIRT")
    next_top = text.index("\n1 ", birt_section_start + 1) if "\n1 " in text[birt_section_start:] else len(text)
    birt_section = text[birt_section_start:next_top]
    assert birt_section.count("2 SOUR") == 1, "same row must collapse to one citation"


def test_different_docs_produce_two_citations(tmp_path: Path):
    # birth_year from URL1, birth_place from URL2 → two distinct citations
    g = _graph_with_birt_provenance(
        birth_year_url=URL1, birth_year_ev="year row",
        birth_place_url=URL2, birth_place_ev="place row",
    )
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")

    birt_start = text.index("1 BIRT")
    next_top = text.index("\n1 ", birt_start + 1) if "\n1 " in text[birt_start:] else len(text)
    birt_section = text[birt_start:next_top]
    assert birt_section.count("2 SOUR") == 2
    assert URL1 in birt_section
    assert URL2 in birt_section


def test_no_provenance_means_no_sour_lines_and_fact_still_exports(tmp_path: Path):
    g = PersonGraph()
    person = g.get_or_create_person("Maria", "Mueller", VARIANTS, 0)
    # merge without fact_sources → no provenance recorded
    g.merge_person_attrs(person.id, birth_year="1900", birth_place="Odessa")
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")

    assert "1 BIRT" in text
    assert "2 DATE 1900" in text
    assert "2 PLAC Odessa" in text
    assert "2 SOUR" not in text
    assert re.search(r"0 @S\d+@ SOUR", text) is None


def test_empty_evidence_text_emits_visible_empty_text_line(tmp_path: Path):
    g = PersonGraph()
    person = g.get_or_create_person("Anna", "Schreiber", VARIANTS, 0)
    g.merge_person_attrs(
        person.id,
        fact_sources={"birth_year": FactSource(document_url=URL1, evidence_text="")},
        birth_year="1910",
    )
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")

    assert "4 TEXT " in text  # the empty-value TEXT line is present


def test_only_person_ids_excludes_person_and_orphan_source_records(tmp_path: Path):
    g = PersonGraph()
    included = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    excluded = g.get_or_create_person("Other", "Person", VARIANTS, 1)
    # Give each person a unique URL so we can tell them apart
    g.merge_person_attrs(
        included.id,
        fact_sources={"birth_year": FactSource(document_url=URL1, evidence_text="included ev")},
        birth_year="1896",
    )
    g.merge_person_attrs(
        excluded.id,
        fact_sources={"birth_year": FactSource(document_url=URL2, evidence_text="excluded ev")},
        birth_year="1900",
    )
    out = tmp_path / "out.ged"
    write_gedcom(g, out, only_person_ids={included.id})
    text = out.read_text(encoding="utf-8")

    assert URL1 in text
    assert URL2 not in text
    assert "excluded ev" not in text
    assert "included ev" in text
    # no orphan SOUR record for URL2
    defined = _defined_sour_xrefs(text)
    cited = set(_sour_xrefs_in_text(text))
    assert cited == defined


def test_at_sign_newline_and_long_evidence_round_trips(tmp_path: Path):
    long_text = "A" * 250 + "\nnewline here\n@mention@"
    g = PersonGraph()
    person = g.get_or_create_person("Test", "Person", VARIANTS, 0)
    g.merge_person_attrs(
        person.id,
        fact_sources={"birth_year": FactSource(document_url=URL1, evidence_text=long_text)},
        birth_year="1900",
    )
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    # File must be parseable (no structural breakage)
    parser = Parser()
    parser.parse_file(str(out), strict=False)
    root = parser.get_root_child_elements()
    indis = [e for e in root if e.get_tag() == "INDI"]
    assert len(indis) == 1
    # @ signs should be escaped (appear as @@) in the raw file
    text = out.read_text(encoding="utf-8")
    assert "@@mention@@" in text


def test_two_writes_produce_byte_identical_output(tmp_path: Path):
    g = _graph_with_birt_provenance(
        birth_year_url=URL1, birth_year_ev="row1",
        birth_place_url=URL2, birth_place_ev="row2",
        death_year_url=URL1, death_year_ev="death row",
        sex_url=URL2, sex_ev="sex row",
    )
    out1 = tmp_path / "a.ged"
    out2 = tmp_path / "b.ged"
    write_gedcom(g, out1)
    write_gedcom(g, out2)
    assert out1.read_text(encoding="utf-8") == out2.read_text(encoding="utf-8")


def test_sour_xrefs_do_not_collide_with_indi_or_fam_xrefs(tmp_path: Path):
    g = _graph_with_birt_provenance()
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")

    indi_xrefs = set(re.findall(r"0 (@I\d+@) INDI", text))
    fam_xrefs = set(re.findall(r"0 (@F\d+@) FAM", text))
    sour_xrefs = _defined_sour_xrefs(text)
    assert not (indi_xrefs & sour_xrefs), "SOUR xrefs must not alias INDI xrefs"
    assert not (fam_xrefs & sour_xrefs), "SOUR xrefs must not alias FAM xrefs"


def test_all_cited_sour_xrefs_are_defined(tmp_path: Path):
    g = _graph_with_birt_provenance(
        birth_year_url=URL1, birth_year_ev="ev",
        birth_place_url=URL2, birth_place_ev="ev2",
    )
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")

    cited = set(_sour_xrefs_in_text(text))
    defined = _defined_sour_xrefs(text)
    assert cited == defined, f"cited={cited} defined={defined}"
