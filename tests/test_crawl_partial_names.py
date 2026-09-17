"""End-to-end tests: partially-named rows (exactly one usable name cell)
become one Person that exports a D-10 GEDCOM name line and never merges
with another person who shares only that part."""

from __future__ import annotations

import logging

from gedcom.parser import Parser

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.models import SearchHit

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_LOG = logging.getLogger("test_crawl_partial_names")


def _run_crawl(monkeypatch, doc_url: str, text: str, given: str, surname: str):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None
    ):
        if (g, s) == (given, surname):
            return [SearchHit(document_url=doc_url, snippet=text)]
        return []

    def fake_fetch_document(session, url, logger):
        return text if url == doc_url else ""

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


# ---------------------------------------------------------------------------
# Shape 1: given name present, surname missing (placeholder)
# ---------------------------------------------------------------------------

_DOC_MISSING_SURNAME = "https://example.invalid/missing_surname.txt"
_TEXT_MISSING_SURNAME = (
    "husband:   Ehrenhold       Georg            1870 Arzis\n"
    "wife:      unknown         Katharina        1875 Arzis\n"
    "children:                  Sterbweiderich        1898 Arzis\n"
)


def test_given_only_wife_becomes_one_person(monkeypatch):
    graph = _run_crawl(monkeypatch, _DOC_MISSING_SURNAME, _TEXT_MISSING_SURNAME, "Georg", "Ehrenhold")
    people_by_given = {p.primary_given: p for p in graph.people()}
    # Katharina has only given name (surname cell = "unknown" = placeholder)
    assert "Katharina" in people_by_given
    katharina = people_by_given["Katharina"]
    assert katharina.primary_surname == ""


def test_given_only_person_gedcom_name_line(monkeypatch, tmp_path):
    graph = _run_crawl(monkeypatch, _DOC_MISSING_SURNAME, _TEXT_MISSING_SURNAME, "Georg", "Ehrenhold")
    out = tmp_path / "out.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
    text = out.read_text(encoding="utf-8")
    # D-10: empty surname → "Given //"
    assert "1 NAME Katharina //" in text


def test_given_only_person_gedcom_round_trips(monkeypatch, tmp_path):
    graph = _run_crawl(monkeypatch, _DOC_MISSING_SURNAME, _TEXT_MISSING_SURNAME, "Georg", "Ehrenhold")
    out = tmp_path / "out.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
    parser = Parser()
    parser.parse_file(str(out), strict=False)
    root = parser.get_root_child_elements()
    indis = [e for e in root if e.get_tag() == "INDI"]
    assert len(indis) >= 1
    # No dangling pointers: all FAMC/FAMS xrefs resolve to a FAM pointer
    fam_pointers = {e.get_pointer() for e in root if e.get_tag() == "FAM"}
    for indi in indis:
        for child in indi.get_child_elements():
            if child.get_tag() in ("FAMC", "FAMS"):
                assert child.get_value() in fam_pointers


# ---------------------------------------------------------------------------
# Shape 2: surname present, given name missing (placeholder)
# ---------------------------------------------------------------------------

_DOC_MISSING_GIVEN = "https://example.invalid/missing_given.txt"
_TEXT_MISSING_GIVEN = (
    "husband:   Dornbrunn       Wilhelm          1865 Arzis\n"
    "wife:      Kessler         ?                1870 Arzis\n"
    "children:                  Emma             1895 Arzis\n"
)


def test_surname_only_wife_becomes_one_person(monkeypatch):
    graph = _run_crawl(monkeypatch, _DOC_MISSING_GIVEN, _TEXT_MISSING_GIVEN, "Wilhelm", "Dornbrunn")
    people_by_surname = {p.primary_surname: p for p in graph.people()}
    # Kessler wife has only surname (given name cell = "?" = placeholder)
    assert "Kessler" in people_by_surname
    kessler = people_by_surname["Kessler"]
    assert kessler.primary_given == ""


def test_surname_only_person_gedcom_name_line(monkeypatch, tmp_path):
    graph = _run_crawl(monkeypatch, _DOC_MISSING_GIVEN, _TEXT_MISSING_GIVEN, "Wilhelm", "Dornbrunn")
    out = tmp_path / "out.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
    text = out.read_text(encoding="utf-8")
    # D-10: empty given → "/Surname/" with no leading space
    assert "1 NAME /Kessler/" in text


def test_surname_only_person_gedcom_round_trips(monkeypatch, tmp_path):
    graph = _run_crawl(monkeypatch, _DOC_MISSING_GIVEN, _TEXT_MISSING_GIVEN, "Wilhelm", "Dornbrunn")
    out = tmp_path / "out.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
    parser = Parser()
    parser.parse_file(str(out), strict=False)
    root = parser.get_root_child_elements()
    indis = [e for e in root if e.get_tag() == "INDI"]
    assert len(indis) >= 1
    fam_pointers = {e.get_pointer() for e in root if e.get_tag() == "FAM"}
    for indi in indis:
        for child in indi.get_child_elements():
            if child.get_tag() in ("FAMC", "FAMS"):
                assert child.get_value() in fam_pointers


# ---------------------------------------------------------------------------
# Drop edge: neither cell usable → no person, even with a birth year
# ---------------------------------------------------------------------------

_DOC_BOTH_PLACEHOLDERS = "https://example.invalid/both_placeholders.txt"
_TEXT_BOTH_PLACEHOLDERS = (
    "husband:   Ehrenhold       Georg            1870 Arzis\n"
    "wife:      unknown         none             1880 Arzis\n"
)


def test_row_with_no_usable_cell_is_dropped_despite_birth_year(monkeypatch):
    graph = _run_crawl(
        monkeypatch, _DOC_BOTH_PLACEHOLDERS, _TEXT_BOTH_PLACEHOLDERS, "Georg", "Ehrenhold"
    )
    names = {(p.primary_given, p.primary_surname) for p in graph.people()}
    assert ("", "unknown") not in names
    assert ("none", "") not in names
    assert ("", "") not in names
    # Only the fully-named husband exists.
    assert names == {("Georg", "Ehrenhold")}


# ---------------------------------------------------------------------------
# Edges: empty document and single-row block
# ---------------------------------------------------------------------------

_DOC_EMPTY = "https://example.invalid/empty.txt"


def test_empty_document_yields_no_partial_people(monkeypatch):
    """An empty document extracts nothing: the only person present is the
    search root subject itself (which always has both name parts)."""
    graph = _run_crawl(monkeypatch, _DOC_EMPTY, "", "Georg", "Ehrenhold")
    people = list(graph.people())
    assert len(people) == 1  # just the root subject
    assert (people[0].primary_given, people[0].primary_surname) == ("Georg", "Ehrenhold")


def test_single_row_block_wife_only(monkeypatch):
    """A one-family-sheet document with no children row still exports the
    partially-named wife (plus the root subject, which the crawl always
    creates from the search terms)."""
    text = (
        "husband:   Ehrenhold       Georg            1870 Arzis\n"
        "wife:      unknown         Katharina        1875 Arzis\n"
    )
    graph = _run_crawl(monkeypatch, _DOC_EMPTY, text, "Georg", "Ehrenhold")
    partial = [
        p for p in graph.people()
        if not p.primary_given or not p.primary_surname
    ]
    assert len(partial) == 1
    assert (partial[0].primary_given, partial[0].primary_surname) == ("Katharina", "")
