"""Integration test for two related real-world bugs found reviewing a
live crawl's GEDCOM output: children of a family-group sheet only got
linked to whichever parent the crawl subject happened to match (never
the other parent), and husband/wife slots in the derived FamilyGroup
were assigned arbitrarily because Person.sex was never populated."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_DOC_URL = "https://example.invalid/family_sheet.txt"

_FAMILY_SHEET_TEXT = (
    "husband:   Tannberg       Gottlieb          15 Dec 1904 Friedenstal   m. 1 May 1925 in Friedenstal\n"
    "wife:      Steinmark        Lydia             20 Oct 1904 Neu Arzis\n"
    "children:                  Otto              16 Aug 1926 Friedenstal\n"
    "                           Emma              15 May 1929 Friedenstal           d. 1927\n"
)


def test_run_crawl_links_both_parents_with_correct_sex(monkeypatch):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Lydia", "Steinmark"):
            return [SearchHit(document_url=_DOC_URL, snippet=_FAMILY_SHEET_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _FAMILY_SHEET_TEXT if url == _DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Lydia",
        surname="Steinmark",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_family_linking")
    graph = crawl.run_crawl(config, logger)

    people_by_given = {p.primary_given: p for p in graph.people()}
    assert people_by_given["Lydia"].sex == "F"
    assert people_by_given["Gottlieb"].sex == "M"

    families = graph.families()
    assert len(families) == 1, "husband, wife, and both children must land in one family group"
    fam = families[0]

    assert graph.get_person(fam.husb_id).primary_given == "Gottlieb"
    assert graph.get_person(fam.wife_id).primary_given == "Lydia"

    child_names = {graph.get_person(cid).primary_given for cid in fam.child_ids}
    assert child_names == {"Otto", "Emma"}

    # M005/T001: the family-sheet row that produced the spouse candidate
    # also states that relative's own name, so both name kinds mint with the
    # row-isolated citation (N4) -- not the whole block's other rows.
    gottlieb = people_by_given["Gottlieb"]
    given_claims = gottlieb.statements_for("name")
    full_claims = gottlieb.statements_for("name_surname")
    assert [statement.value for statement in given_claims] == ["Gottlieb"]
    assert [statement.value for statement in full_claims] == ["Gottlieb Tannberg"]
    for statement in given_claims + full_claims:
        assert statement.document_url == _DOC_URL
        assert statement.evidence, "a name claim must cite its source"
        evidence_text = statement.evidence[0].evidence_text
        assert evidence_text.startswith("husband:")
        assert "wife:" not in evidence_text


_FAMILY_SHEET_WITH_GRANDPARENTS_TEXT = _FAMILY_SHEET_TEXT + (
    "father:    Tannberg       Karl               1 Mar 1860 Friedenstal           d. 1923 in Friedenstal\n"
    "mother:    Kienholz          Katharina         22 Sep 1880 Neusatz               d. in Neu Friedenstal\n"
)


def test_run_crawl_links_husbands_own_parents_even_when_subject_is_wife(monkeypatch):
    # Real-world bug: Gottlieb's parents (Karl Tannberg, Katharina
    # Kienholz) are named right in his marriage record with Lydia, but
    # were dropped entirely because the crawl subject (Lydia) matched
    # the wife's row, not the husband's -- grandparent-linking only ever
    # ran for whichever spouse's row matched the subject.
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Lydia", "Steinmark"):
            return [SearchHit(document_url=_DOC_URL, snippet=_FAMILY_SHEET_WITH_GRANDPARENTS_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _FAMILY_SHEET_WITH_GRANDPARENTS_TEXT if url == _DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Lydia",
        surname="Steinmark",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_family_linking")
    graph = crawl.run_crawl(config, logger)

    people_by_given = {p.primary_given: p for p in graph.people()}
    assert "Karl" in people_by_given, "Gottlieb's father must still get a Person/GEDCOM entry"
    assert "Katharina" in people_by_given

    gottlieb = people_by_given["Gottlieb"]
    parent_ids_of_gottlieb = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == gottlieb.id
    }
    assert people_by_given["Karl"].id in parent_ids_of_gottlieb
    assert people_by_given["Katharina"].id in parent_ids_of_gottlieb
