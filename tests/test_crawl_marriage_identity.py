"""Integration tests for marriages landing on the right one of two
same-named people.

A marriage fact carries its own spouses' birth data, so -- exactly like
a parent-child fact -- it can resolve each spouse to the Person that
document is actually about, rather than to whichever identity happens to
be the *default* one under that name after an identity split.

Both tests are modeled on the same real failure: a marriage recorded on
one couple's sheet was checked against, and blamed on, an unrelated
same-named person's birth dates -- producing a bogus "too young at
marriage" violation and discarding a perfectly good marriage."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_MUELLER_URL = "https://example.invalid/mueller_family.txt"
_FISCHER_URL = "https://example.invalid/fischer_family.txt"

# Karl Mueller's grandmother "Anna Weber" -- born 1878 in Neusatz. She is
# discovered first, so she owns the default (unsuffixed) "Anna Weber"
# identity, and any later Anna Weber has to be split off from her.
_MUELLER_TEXT = (
    "husband:   Mueller         Karl             1 Jan 1900 Teplitz\n"
    "wife:      Schmidt         Berta            1 Jan 1902 Teplitz\n"
    "father:    Mueller         Gustav           1 Jan 1878 Neusatz\n"
    "mother:    Weber           Anna             1 Jan 1878 Neusatz\n"
)
# A completely unrelated "Anna Weber" -- born 1866 in Sarata, wife of
# Sterbweiderich Fischer, married in 1885 (age 19; the 1878 grandmother above
# would have been 7).
_FISCHER_TEXT = (
    "husband:   Fischer         Sterbweiderich        1 Jan 1860 Arzis   m. 5 May 1885 in Arzis\n"
    "wife:      Weber           Anna             1 Jan 1866 Sarata\n"
    "children:                  Otto             1 Jan 1890 Arzis\n"
)


def _run(config: CrawlConfig, documents: dict[str, str], searches, monkeypatch, logger_name: str):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        url = searches.get((given, surname))
        return [SearchHit(document_url=url, snippet=documents[url])] if url else []

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)
    return crawl.run_crawl(config, logging.getLogger(logger_name))


def test_marriage_attaches_to_the_spouse_the_document_is_about(monkeypatch):
    graph = _run(
        CrawlConfig(
            given_name="Karl",
            surname="Mueller",
            max_tree_search_depth=1,
            max_requests=50,
            contact="test@example.invalid",
        ),
        {_MUELLER_URL: _MUELLER_TEXT, _FISCHER_URL: _FISCHER_TEXT},
        {("Karl", "Mueller"): _MUELLER_URL, ("Anna", "Weber"): _FISCHER_URL},
        monkeypatch,
        "test_crawl_marriage_identity",
    )

    annas = [p for p in graph.people() if p.primary_given == "Anna" and p.primary_surname == "Weber"]
    assert len(annas) == 2, "the two unrelated Anna Webers must be kept distinct"
    grandmother = next(p for p in annas if p.birth_place == "Neusatz")
    fischer_wife = next(p for p in annas if p.birth_place == "sarata")
    Sterbweiderich = next(p for p in graph.people() if p.primary_given == "Sterbweiderich")

    fischer_family = next(fam for fam in graph.families() if fam.husb_id == Sterbweiderich.id)
    assert fischer_family.wife_id == fischer_wife.id
    assert fischer_family.marriage_year == "5 May 1885"
    assert fischer_family.marriage_place == "arzis"

    # The grandmother has no connection to this marriage at all, so it
    # must neither be checked against her dates nor noted on her.
    assert not any("Marriage to" in note for note in grandmother.notes)
    assert not any("Marriage to" in note for note in fischer_wife.notes)
    assert not any("Marriage to" in note for note in Sterbweiderich.notes)


# Two same-named couples on two sheets of one document: the marriage
# year the spouse-candidate check uses must come from the couple it was
# recorded for, not from whichever sheet's marriage was indexed last
# under the same pair of names. The younger couple married in 1925; if
# the older couple's 1885 marriage is looked up for them instead, the
# wife is "born" 17 years after her own wedding.
_TWO_COUPLES_URL = "https://example.invalid/fischer_two_generations.txt"
_TWO_COUPLES_TEXT = (
    "husband:   Fischer         Sterbweiderich        1 Jan 1900 Teplitz  m. 10 Jun 1925 in Teplitz\n"
    "wife:      Weber           Anna             1 Jan 1902 Teplitz\n"
    "children:                  Emil             1 Jan 1930 Teplitz\n"
    "\n"
    "husband:   Fischer         Sterbweiderich        1 Jan 1860 Arzis    m. 5 May 1885 in Arzis\n"
    "wife:      Weber           Anna             1 Jan 1866 Sarata\n"
    "children:                  Otto             1 Jan 1890 Arzis\n"
)


def test_spouse_candidate_uses_its_own_couples_marriage_year(monkeypatch):
    graph = _run(
        CrawlConfig(
            given_name="Sterbweiderich",
            surname="Fischer",
            max_tree_search_depth=0,
            max_requests=50,
            contact="test@example.invalid",
        ),
        {_TWO_COUPLES_URL: _TWO_COUPLES_TEXT},
        {("Sterbweiderich", "Fischer"): _TWO_COUPLES_URL},
        monkeypatch,
        "test_crawl_marriage_identity",
    )

    young_anna = next(
        p for p in graph.people()
        if p.primary_given == "Anna" and p.primary_surname == "Weber" and p.birth_place == "teplitz"
    )
    young_Sterbweiderich = next(
        p for p in graph.people()
        if p.primary_given == "Sterbweiderich" and p.birth_place == "teplitz"
    )

    assert not any("Not linked as spouse" in note for note in young_anna.notes)
    assert any(
        rel.type == "spouse" and {rel.person_a, rel.person_b} == {young_anna.id, young_Sterbweiderich.id}
        for rel in graph.relationships()
    )
