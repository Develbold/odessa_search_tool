"""End-to-end slice: a REG-FM columnar register's labelled Father column
exports ``1 SEX M`` and its Mother column ``1 SEX F`` -- a register
document carried through ``run_crawl`` to a written GEDCOM file (R004,
D-14/D-16). The sex is taken from the column that named the parent, never
from the name text, so a conventionally female given name in the Father
column still exports M."""

from __future__ import annotations

import logging

from gedcom.parser import Parser

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.models import SearchHit

_LOG = logging.getLogger("test_crawl_register_sex")

_DOC_URL = "https://example.invalid/register-sex.txt"

# Synthetic REG-FM register -- the same fixed-width shape (and the same
# invented names) as tests/test_registers.py's _DOC, which test_memoization.py
# already copies for the same reason: it is the reviewed synthetic literal
# for this format.
_REGISTER_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia              20 Oct 1904 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Pauline            25 Oct 1909 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109
Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8
Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14
"""

# D-16 end to end: a conventionally female given name in the Father
# column. Same column geometry, one name swapped.
_FEMALE_FATHER_DOC = _REGISTER_DOC.replace("Sterbweiderich ", "Katharina ")


def _run_crawl(monkeypatch, given: str, surname: str, doc: str):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None
    ):
        if (g, s) == (given, surname):
            return [SearchHit(document_url=_DOC_URL, snippet=doc)]
        return []

    def fake_fetch_document(session, url, logger):
        return doc if url == _DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=given,
        surname=surname,
        max_tree_search_depth=0,
        max_requests=10,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, _LOG)


def _write_gedcom(graph, tmp_path):
    out = tmp_path / "out.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
    return out


def _sex_by_name(path):
    """Map each INDI's display name to its SEX value in the written file."""
    parser = Parser()
    parser.parse_file(str(path), strict=False)
    sexes = {}
    for indi in (e for e in parser.get_root_child_elements() if e.get_tag() == "INDI"):
        name_line = next(
            (c.get_value() for c in indi.get_child_elements() if c.get_tag() == "NAME"), ""
        )
        display = name_line.replace("/", "").strip()
        sexes[display] = next(
            (c.get_value() for c in indi.get_child_elements() if c.get_tag() == "SEX"), None
        )
    return sexes


def test_register_father_column_parent_exports_sex_M_end_to_end(monkeypatch, tmp_path):
    graph = _run_crawl(monkeypatch, "Magdalene", "Steinmark", _REGISTER_DOC)
    by_name = {p.display_name(): p for p in graph.people()}
    assert by_name["Sterbweiderich Steinmark"].sex == "M"
    out = _write_gedcom(graph, tmp_path)
    assert _sex_by_name(out)["Sterbweiderich Steinmark"] == "M"


def test_register_mother_column_parent_exports_sex_F_end_to_end(monkeypatch, tmp_path):
    graph = _run_crawl(monkeypatch, "Magdalene", "Steinmark", _REGISTER_DOC)
    by_name = {p.display_name(): p for p in graph.people()}
    assert by_name["Christiana Quellenfeld"].sex == "F"
    out = _write_gedcom(graph, tmp_path)
    assert _sex_by_name(out)["Christiana Quellenfeld"] == "F"


def test_a_female_name_in_the_father_column_still_exports_sex_M_end_to_end(monkeypatch, tmp_path):
    # D-16 end to end: the column, not the name text, decides the sex.
    graph = _run_crawl(monkeypatch, "Magdalene", "Steinmark", _FEMALE_FATHER_DOC)
    by_name = {p.display_name(): p for p in graph.people()}
    assert by_name["Katharina Steinmark"].sex == "M"
    out = _write_gedcom(graph, tmp_path)
    assert _sex_by_name(out)["Katharina Steinmark"] == "M"
    assert _sex_by_name(out)["Christiana Quellenfeld"] == "F"


def test_register_sex_output_round_trips_with_no_dangling_pointers(monkeypatch, tmp_path):
    graph = _run_crawl(monkeypatch, "Magdalene", "Steinmark", _REGISTER_DOC)
    out = _write_gedcom(graph, tmp_path)
    parser = Parser()
    parser.parse_file(str(out), strict=False)
    root = parser.get_root_child_elements()
    indis = [e for e in root if e.get_tag() == "INDI"]
    assert len(indis) >= 3  # the subject plus both register-sourced parents
    fam_pointers = {e.get_pointer() for e in root if e.get_tag() == "FAM"}
    for indi in indis:
        for child in indi.get_child_elements():
            if child.get_tag() in ("FAMC", "FAMS"):
                assert child.get_value() in fam_pointers