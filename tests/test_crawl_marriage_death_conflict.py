"""Integration tests for the provenance-aware marriage chronology gate
(M047/S01, D047).

A marriage year that falls after a spouse's recorded death year used to
discard the marriage unconditionally, which silently dropped a real wife
from a family sheet whose own marriage year was a stronger datapoint than
a bare death remark read from some other document. Now only an *external*
death year (provenance on a different document than the marriage fact)
keeps the marriage -- with a reviewable conflict note on both spouses --
while a too-young marriage, a same-document contradiction, or a death year
with no usable provenance keeps the pre-M047 `not recorded` skip.

All names and places here are synthetic (INV-05)."""

from __future__ import annotations

import logging

from odessa_tool import crawl, sanity
from odessa_tool.config import CrawlConfig
from odessa_tool.extraction import MarriageFact
from odessa_tool.models import FactSource, Person, SearchHit

_DEATH_SHEET_URL = "https://example.invalid/tannenfeld_death_sheet.txt"
_MARRIAGE_SHEET_URL = "https://example.invalid/tannenfeld_marriage_sheet.txt"

# Doc A: the subject's own family sheet, stating the wife's death in 1890
# and no marriage at all. This is where the wife's death_year provenance
# is established, on a document that is NOT the one carrying the marriage.
_DEATH_SHEET_TEXT = (
    "husband:   Tannenfeld      Gottlieb          2 Feb 1862 Wittenberg\n"
    "wife:      Dornbrunn       Anna Maria        5 Apr 1870 Wittenberg   d. 1890 in Wittenberg\n"
    "children:                  Emil              1 Jan 1892 Wittenberg\n"
)

# Doc B: the same couple's sheet, naming a marriage in 1900 -- after the
# death year doc A recorded, but the marriage year is stated here.
_MARRIAGE_SHEET_TEXT = (
    "husband:   Tannenfeld      Gottlieb          2 Feb 1862 Wittenberg   m. 12 Jun 1900 in Wittenberg\n"
    "wife:      Dornbrunn       Anna Maria        5 Apr 1870 Wittenberg\n"
    "children:                  Emil              1 Jan 1892 Wittenberg\n"
)


def _run(
    monkeypatch,
    config: CrawlConfig,
    documents: dict[str, str],
    hits_by_name: dict[tuple[str, str], list[str]],
    logger_name: str,
):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        urls = hits_by_name.get((given, surname), [])
        return [SearchHit(document_url=url, snippet=documents[url]) for url in urls]

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)
    return crawl.run_crawl(config, logging.getLogger(logger_name))


def _config(**overrides) -> CrawlConfig:
    values = dict(
        given_name="Gottlieb",
        surname="Tannenfeld",
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
    )
    values.update(overrides)
    return CrawlConfig(**values)


def _couple(graph):
    husband = next(p for p in graph.people() if p.primary_given == "Gottlieb")
    wife = next(p for p in graph.people() if p.primary_given == "Anna Maria")
    return husband, wife


def _recorded_marriage_years(graph) -> list[str | None]:
    return [year for _a, _b, year, _place, _sources in graph.recorded_marriages()]


# --- external death year: keep the marriage, note the conflict --------------


def test_external_death_year_keeps_the_marriage_with_a_conflict_note(monkeypatch):
    graph = _run(
        monkeypatch,
        _config(),
        {_DEATH_SHEET_URL: _DEATH_SHEET_TEXT, _MARRIAGE_SHEET_URL: _MARRIAGE_SHEET_TEXT},
        {
            ("Gottlieb", "Tannenfeld"): [_DEATH_SHEET_URL, _MARRIAGE_SHEET_URL],
        },
        "test_crawl_marriage_death_conflict_external",
    )

    husband, wife = _couple(graph)
    assert "12 Jun 1900" in _recorded_marriage_years(graph), graph.recorded_marriages()

    # The death year stays attributed to doc A, the marriage to doc B.
    assert wife.death_year == "1890"
    assert wife.fact_provenance["death_year"].document_url == _DEATH_SHEET_URL

    for owner, other in ((husband, wife), (wife, husband)):
        conflict_notes = [
            note for note in owner.notes
            if note.startswith(f"Marriage to {other.display_name()} kept with death/marriage conflict:")
        ]
        assert conflict_notes, owner.notes
        assert "marriage year 1900" in conflict_notes[0]
        assert "death year 1890" in conflict_notes[0]
        assert not any(
            "not recorded" in note for note in owner.notes
        ), owner.notes


# --- same-document death year: still rejected -------------------------------


def test_same_document_death_year_still_rejects_the_marriage(monkeypatch):
    same_doc_text = (
        "husband:   Tannenfeld      Gottlieb          2 Feb 1862 Wittenberg   m. 12 Jun 1900 in Wittenberg\n"
        "wife:      Dornbrunn       Anna Maria        5 Apr 1870 Wittenberg   d. 1890 in Wittenberg\n"
        "children:                  Emil              1 Jan 1892 Wittenberg\n"
    )
    graph = _run(
        monkeypatch,
        _config(),
        {_MARRIAGE_SHEET_URL: same_doc_text},
        {("Gottlieb", "Tannenfeld"): [_MARRIAGE_SHEET_URL]},
        "test_crawl_marriage_death_conflict_same_document",
    )

    husband, wife = _couple(graph)
    assert graph.recorded_marriages() == [], graph.recorded_marriages()
    assert wife.fact_provenance["death_year"].document_url == _MARRIAGE_SHEET_URL

    for owner, other in ((husband, wife), (wife, husband)):
        prefix = f"Marriage to {other.display_name()} not recorded: marriage year 1900"
        assert any(note.startswith(prefix) for note in owner.notes), owner.notes
        assert not any("kept with death/marriage conflict" in note for note in owner.notes)


# --- too young: still rejected ----------------------------------------------


def test_too_young_marriage_is_still_rejected(monkeypatch):
    too_young_text = (
        "husband:   Tannenfeld      Gottlieb          2 Feb 1862 Wittenberg   m. 10 Mar 1875 in Wittenberg\n"
        "wife:      Dornbrunn       Anna Maria        5 Apr 1870 Wittenberg\n"
    )
    graph = _run(
        monkeypatch,
        _config(),
        {_MARRIAGE_SHEET_URL: too_young_text},
        {("Gottlieb", "Tannenfeld"): [_MARRIAGE_SHEET_URL]},
        "test_crawl_marriage_death_conflict_too_young",
    )

    husband, wife = _couple(graph)
    assert graph.recorded_marriages() == []
    assert any(
        note.startswith(f"Marriage to {wife.display_name()} not recorded:")
        and "years old at marriage" in note
        for note in husband.notes
    ), husband.notes
    assert not any("kept with death/marriage conflict" in note for note in husband.notes)


# --- death year with no usable provenance: still rejected --------------------


def test_death_year_with_missing_provenance_is_not_external():
    """The helper is the provenance gate itself: a death year the graph
    carries without provenance (or with an empty URL) cannot be known to be
    external, so the pre-M047 rejection stands."""
    husband = Person(
        id="p1", primary_given="Gottlieb", primary_surname="Tannenfeld",
        birth_year="2 Feb 1862",
    )
    wife = Person(
        id="p2", primary_given="Anna Maria", primary_surname="Dornbrunn",
        birth_year="5 Apr 1870", death_year="1890",
    )
    marriage = MarriageFact(
        "Gottlieb Tannenfeld", "Anna Maria Dornbrunn", "12 Jun 1900", "Wittenberg",
        _MARRIAGE_SHEET_URL,
    )

    violation = sanity.check_marriage(husband, wife, marriage.marriage_year)
    assert violation is not None and violation.kind == sanity.MARRIAGE_AFTER_DEATH
    assert crawl._external_death_conflict_spouse(husband, wife, marriage) is None

    # An empty death provenance URL is equally unusable.
    wife.fact_provenance["death_year"] = FactSource("", "")
    assert crawl._external_death_conflict_spouse(husband, wife, marriage) is None

    # And the same document is not external either.
    wife.fact_provenance["death_year"] = FactSource(_MARRIAGE_SHEET_URL, "")
    assert crawl._external_death_conflict_spouse(husband, wife, marriage) is None

    # Only a different, non-empty document URL qualifies.
    wife.fact_provenance["death_year"] = FactSource(_DEATH_SHEET_URL, "")
    assert crawl._external_death_conflict_spouse(husband, wife, marriage) is wife
