"""S01 "After this" demo (M047): a full family sheet survives extraction.

The Gottlieb shape: one family sheet names a husband, two wives and six
children. A second document (a death sheet for the first wife, on a
*different* URL) states her death year before the marriage year the family
sheet itself records. Pre-M047 the chronology gate threw that marriage away,
which silently deleted a real wife from a sheet that was otherwise fully
extracted.

After M047 the marriage is kept and both spouses carry a reviewable
`Marriage to ... kept with death/marriage conflict:` note, while the rest of
the sheet -- the second wife and all six children -- is extracted normally.

All names and places here are synthetic (INV-05)."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_DEATH_SHEET_URL = "https://example.invalid/tannenfeld_death_sheet.txt"
_FAMILY_SHEET_URL = "https://example.invalid/tannenfeld_family_sheet.txt"

# Doc A: the first wife's death documented by itself -- a different document
# from the one that states the marriage below, and it states no marriage.
_DEATH_SHEET_TEXT = (
    "husband:   Tannenfeld      Gottlieb          2 Feb 1862 Wittenberg\n"
    "wife:      Dornbrunn       Anna Maria        5 Apr 1870 Wittenberg   d. 1890 in Wittenberg\n"
)

# Doc B: the full family sheet -- husband, two wives, six children. The first
# wife's row claims the 1900 marriage (after the death year doc A recorded);
# the second wife's row states the earlier 1882 marriage.
_FAMILY_SHEET_TEXT = (
    "husband:   Tannenfeld      Gottlieb          2 Feb 1862 Wittenberg\n"
    "wife:      Dornbrunn       Anna Maria        5 Apr 1870 Wittenberg   m. 8 Jan 1900 in Wittenberg\n"
    "wife:      Kienholz        Elisabeth        12 Mar 1864 Wittenberg   m. 3 Jun 1882 in Wittenberg\n"
    "children:                  Emil              7 Feb 1883 Wittenberg\n"
    "                           Rosine            1 Apr 1886 Wittenberg\n"
    "                           Peter            19 Jul 1889 Wittenberg\n"
    "                           Karolina          2 Sep 1892 Wittenberg\n"
    "                           Wilhelm          14 May 1895 Wittenberg\n"
    "                           Marta            23 Nov 1898 Wittenberg\n"
)

_CHILD_GIVEN_NAMES = ("Emil", "Rosine", "Peter", "Karolina", "Wilhelm", "Marta")


def _run(monkeypatch, config: CrawlConfig, logger_name: str):
    documents = {_DEATH_SHEET_URL: _DEATH_SHEET_TEXT, _FAMILY_SHEET_URL: _FAMILY_SHEET_TEXT}

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        # The death sheet must be read before the family sheet: the external
        # death year has to be on the graph when the marriage is checked.
        if (given, surname) == ("Gottlieb", "Tannenfeld"):
            return [
                SearchHit(document_url=_DEATH_SHEET_URL, snippet=_DEATH_SHEET_TEXT),
                SearchHit(document_url=_FAMILY_SHEET_URL, snippet=_FAMILY_SHEET_TEXT),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    return crawl.run_crawl(config, logging.getLogger(logger_name))


def _config() -> CrawlConfig:
    return CrawlConfig(
        given_name="Gottlieb",
        surname="Tannenfeld",
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
    )


def _by_given(graph) -> dict[str, object]:
    return {p.primary_given: p for p in graph.people()}


def test_two_wife_six_child_sheet_is_fully_extracted_with_the_conflict_noted(monkeypatch):
    graph = _run(monkeypatch, _config(), "test_crawl_marriage_sheet_preserved")
    people = _by_given(graph)

    # --- the whole sheet is extracted: two wives and all six children -------
    assert "Anna Maria" in people, sorted(people)
    assert "Elisabeth" in people, sorted(people)
    for given in _CHILD_GIVEN_NAMES:
        assert given in people, f"{given} missing from {sorted(people)}"

    husband = people["Gottlieb"]
    first_wife = people["Anna Maria"]
    second_wife = people["Elisabeth"]

    # The first wife's death year still comes from the death sheet (doc A).
    assert first_wife.death_year == "1890"
    assert first_wife.fact_provenance["death_year"].document_url == _DEATH_SHEET_URL

    # --- both marriages on the sheet are recorded, none dropped -------------
    marriages = {
        frozenset((a, b)): (year, place)
        for a, b, year, place, _sources in graph.recorded_marriages()
    }
    assert frozenset((husband.id, first_wife.id)) in marriages, marriages
    assert frozenset((husband.id, second_wife.id)) in marriages, marriages
    assert marriages[frozenset((husband.id, first_wife.id))][0] == "8 Jan 1900"
    assert marriages[frozenset((husband.id, second_wife.id))][0] == "3 Jun 1882"

    # --- the conflicting marriage is kept and flagged on BOTH spouses ------
    for owner, other in ((husband, first_wife), (first_wife, husband)):
        conflict_notes = [
            note for note in owner.notes
            if note.startswith(f"Marriage to {other.display_name()} kept with death/marriage conflict:")
        ]
        assert conflict_notes, owner.notes
        assert "marriage year 1900" in conflict_notes[0]
        assert "death year 1890" in conflict_notes[0]
        assert not any("not recorded" in note for note in owner.notes), owner.notes

    # The second (clean) marriage carries no conflict note either way.
    assert not any("kept with death/marriage conflict" in note for note in second_wife.notes)


def test_all_six_children_are_linked_to_the_father(monkeypatch):
    graph = _run(monkeypatch, _config(), "test_crawl_marriage_sheet_preserved_children")
    people = _by_given(graph)
    husband = people["Gottlieb"]

    parent_child_pairs = {
        (rel.person_a, rel.person_b) if rel.type == "parent-child" else (rel.person_b, rel.person_a)
        for rel in graph.relationships()
        if rel.type == "parent-child"
    }
    for given in _CHILD_GIVEN_NAMES:
        child = people[given]
        assert (husband.id, child.id) in parent_child_pairs, (
            f"{given} is a Person node but is not linked to its father: {sorted(parent_child_pairs)}"
        )
