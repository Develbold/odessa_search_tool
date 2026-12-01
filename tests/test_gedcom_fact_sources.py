"""GEDCOM per-fact SOUR/PAGE/TEXT citations (R017/R018).

Tests that BIRT/DEAT/SEX facts emit structured source citations from
Person.fact_provenance, and that source records are emitted correctly.
"""

from __future__ import annotations

import re
from pathlib import Path

from gedcom.parser import Parser

import json

from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import export_review

VARIANTS = load_variant_table()

URL1 = "https://example.invalid/doc1.txt"
URL2 = "https://example.invalid/doc2.txt"


def _evidence(url="https://example.invalid/a.txt"):
    return Evidence(document_url=url, search_name="", category="", snippet_text="evidence", pattern_name="test_pattern")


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


def _graph_with_marriage_provenance(
    marriage_year_url: str = URL1,
    marriage_year_ev: str = "married 1932 row",
    marriage_place_url: str = URL1,
    marriage_place_ev: str = "married 1932 row",
) -> PersonGraph:
    g = PersonGraph()
    husband = g.get_or_create_person("Otto", "Brenner", VARIANTS, 0)
    wife = g.get_or_create_person("Anna", "Weber", VARIANTS, 1)
    g.merge_person_attrs(husband.id, sex="M")
    g.merge_person_attrs(wife.id, sex="F")
    g.add_relationship(Relationship("spouse", husband.id, wife.id, 0.8, _evidence()))
    g.record_marriage(
        husband.id, wife.id, "1932", "Friedenstal",
        fact_sources={
            "marriage_year": FactSource(document_url=marriage_year_url, evidence_text=marriage_year_ev),
            "marriage_place": FactSource(document_url=marriage_place_url, evidence_text=marriage_place_ev),
        },
    )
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


def test_sex_provenance_is_a_note_not_an_invalid_citation(tmp_path: Path):
    """GEDCOM 5.5.1 gives SEX no subordinate structures, and Gramps rejects
    a citation there ("Tag recognized but not supported") and skips it.
    The provenance travels in the INDI NOTE block instead."""
    g = _graph_with_birt_provenance(sex_url=URL1, sex_ev="M found in record")
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")
    lines = text.splitlines()

    sex_idx = next(i for i, l in enumerate(lines) if l == "1 SEX M")
    # Nothing is subordinate to SEX at all (invalid GEDCOM, Gramps warning).
    assert lines[sex_idx + 1].startswith("1 "), (
        f"SEX must have no subordinate lines; got {lines[sex_idx + 1]!r}"
    )
    assert f'Sex stated as M. Source: {URL1} -- "M found in record"' in text


def test_no_sex_line_carries_a_subordinate_citation(tmp_path: Path):
    """Regression guard for the Gramps import bug: no ``2 SOUR`` (or any
    subordinate line) may ever follow a ``1 SEX`` line."""
    g = _graph_with_birt_provenance(
        death_year_url=URL2, death_year_ev="died 1982",
        sex_url=URL1, sex_ev="M found in record",
    )
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    lines = out.read_text(encoding="utf-8").splitlines()

    for idx, line in enumerate(lines):
        if not line.startswith("1 SEX "):
            continue
        assert idx + 1 == len(lines) or lines[idx + 1].startswith("1 "), (
            f"subordinate line under SEX: {lines[idx + 1]!r}"
        )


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


# ---------------------------------------------------------------------------
# MARR citations (T02): the MARR emit path cites FamilyGroup.marriage_provenance
# with the same SOUR/PAGE/TEXT shape as BIRT/DEAT.
# ---------------------------------------------------------------------------

def test_marr_citation_carries_page_and_text(tmp_path: Path):
    g = _graph_with_marriage_provenance()
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")

    assert "1 MARR" in text
    assert "2 DATE 1932" in text
    assert "2 PLAC Friedenstal" in text
    assert "2 SOUR @S1@" in text
    assert f"3 PAGE {URL1}" in text
    assert "3 DATA" in text
    assert "4 TEXT married 1932 row" in text


def test_marr_same_row_collapses_to_one_citation(tmp_path: Path):
    g = _graph_with_marriage_provenance(
        marriage_year_url=URL1, marriage_year_ev="m. row",
        marriage_place_url=URL1, marriage_place_ev="m. row",
    )
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")

    marr_start = text.index("1 MARR")
    next_top = text.index("\n1 ", marr_start + 1) if "\n1 " in text[marr_start:] else len(text)
    marr_section = text[marr_start:next_top]
    assert marr_section.count("2 SOUR") == 1, "same row must collapse to one MARR citation"


def test_marr_different_docs_produce_two_citations(tmp_path: Path):
    g = _graph_with_marriage_provenance(
        marriage_year_url=URL1, marriage_year_ev="year row",
        marriage_place_url=URL2, marriage_place_ev="place row",
    )
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")

    marr_start = text.index("1 MARR")
    next_top = text.index("\n1 ", marr_start + 1) if "\n1 " in text[marr_start:] else len(text)
    marr_section = text[marr_start:next_top]
    assert marr_section.count("2 SOUR") == 2
    assert URL1 in marr_section
    assert URL2 in marr_section


def test_marr_no_provenance_emits_no_sour_and_still_exports(tmp_path: Path):
    g = PersonGraph()
    husband = g.get_or_create_person("Otto", "Brenner", VARIANTS, 0)
    wife = g.get_or_create_person("Anna", "Weber", VARIANTS, 1)
    g.merge_person_attrs(husband.id, sex="M")
    g.merge_person_attrs(wife.id, sex="F")
    g.add_relationship(Relationship("spouse", husband.id, wife.id, 0.8, _evidence()))
    g.record_marriage(husband.id, wife.id, "1932", "Friedenstal")  # no fact_sources
    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")

    assert "1 MARR" in text
    assert "2 DATE 1932" in text
    assert "2 PLAC Friedenstal" in text
    assert "2 SOUR" not in text
    assert re.search(r"0 @S\d+@ SOUR", text) is None


def test_marr_citation_matches_review_export_provenance(tmp_path: Path):
    """The MARR citation names the same document URL and matched row
    text that the review export's marriage provenance records (R017)."""
    url = "https://example.invalid/sheet.txt"
    snippet = "wife row with the m. remark"
    g = _graph_with_marriage_provenance(
        marriage_year_url=url, marriage_year_ev=snippet,
        marriage_place_url=url, marriage_place_ev=snippet,
    )
    # The graph's own record must agree with what the GEDCOM cites.
    ((_, _, year, place, prov),) = g.recorded_marriages()
    assert prov["marriage_year"].document_url == url
    assert prov["marriage_year"].evidence_text == snippet

    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")
    assert "1 MARR" in text
    assert f"3 PAGE {url}" in text
    assert f"4 TEXT {snippet}" in text


def test_marr_citation_matches_review_export_index(tmp_path: Path):
    """End-to-end cross-surface check: the MARR SOUR/PAGE/TEXT citation in
    the GEDCOM names the exact document URL and evidence snippet that the
    review export's marriages section records for each marriage field
    (R017/R036), not merely the graph's internal provenance."""
    year_url = "https://example.invalid/register-marriage.txt"
    year_ev = "Otto Brenner m. Anna Weber 1932"
    place_url = "https://example.invalid/family-sheet.txt"
    place_ev = "married at Friedenstal"
    g = _graph_with_marriage_provenance(
        marriage_year_url=year_url, marriage_year_ev=year_ev,
        marriage_place_url=place_url, marriage_place_ev=place_ev,
    )

    # The review export's own serialized index for the marriage facts.
    index_path = tmp_path / "review.json"
    export_review(
        g, {}, {},
        index_path, tmp_path / "review_documents",
        subject_given="Otto", subject_surname="Brenner",
        linked_ids=None, review_graphs_dir=None,
    )
    index = json.loads(index_path.read_text(encoding="utf-8"))
    assert len(index["marriages"]) == 1
    marriage = index["marriages"][0]
    review_by_field = {
        f["field"]: (f["document_url"], f["evidence_text"])
        for f in marriage["facts"]
    }

    out = tmp_path / "out.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")

    # The MARR block must cite both provenance rows with the review
    # export's recorded document URL (PAGE) and evidence snippet (TEXT).
    marr_start = text.index("1 MARR")
    next_top = text.index("\n1 ", marr_start + 1) if "\n1 " in text[marr_start:] else len(text)
    marr_section = text[marr_start:next_top]
    for field, (doc_url, ev_text) in review_by_field.items():
        assert doc_url in marr_section, f"{field}: review URL {doc_url!r} not cited"
        assert ev_text in marr_section, f"{field}: review snippet {ev_text!r} not cited"
    assert f"3 PAGE {year_url}" in marr_section
    assert f"3 PAGE {place_url}" in marr_section
    assert f"4 TEXT {year_ev}" in marr_section
    assert f"4 TEXT {place_ev}" in marr_section
