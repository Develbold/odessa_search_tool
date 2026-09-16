"""Integration test for cross-document identity-conflict splitting: two
different real people sharing a name, discovered via entirely separate,
unrelated family sheets (not the same-sheet collision covered by
identity_suffix at parse time), should be kept as distinct Person nodes
instead of one blended into both families.

Modeled on a real bug: two different "Katharina Kienholz"s (a grandmother
in one family, an unrelated wife in another) were merged into one
Person that ended up structurally part of both families at once."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_DOC_B_URL = "https://example.invalid/mueller_family.txt"
_DOC_A_URL = "https://example.invalid/fischer_family.txt"

# Karl Mueller's grandmother "Anna Weber" -- born 1878 in Neusatz.
_DOC_B_TEXT = (
    "husband:   Mueller         Karl             1 Jan 1900 Teplitz\n"
    "wife:      Schmidt         Berta            1 Jan 1902 Teplitz\n"
    "father:    Mueller         Gustav           1 Jan 1878 Neusatz\n"
    "mother:    Weber           Anna             1 Jan 1878 Neusatz\n"
)
# A completely unrelated "Anna Weber" -- born 1866 in Sarata, wife of
# Sterbweiderich Fischer, with her own child Otto.
_DOC_A_TEXT = (
    "husband:   Fischer         Sterbweiderich        1 Jan 1860 Arzis\n"
    "wife:      Weber           Anna             1 Jan 1866 Sarata\n"
    "children:                  Otto             1 Jan 1890 Arzis\n"
)


def test_run_crawl_keeps_unrelated_same_named_people_from_different_documents_distinct(monkeypatch):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Karl", "Mueller"):
            return [SearchHit(document_url=_DOC_B_URL, snippet=_DOC_B_TEXT)]
        if (given, surname) == ("Anna", "Weber"):
            return [SearchHit(document_url=_DOC_A_URL, snippet=_DOC_A_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return {_DOC_A_URL: _DOC_A_TEXT, _DOC_B_URL: _DOC_B_TEXT}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Karl",
        surname="Mueller",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_identity_conflict")
    graph = crawl.run_crawl(config, logger)

    annas = [p for p in graph.people() if p.primary_given == "Anna" and p.primary_surname == "Weber"]
    assert len(annas) == 2, "the two unrelated Anna Webers must be kept distinct"

    grandmother = next(p for p in annas if p.birth_place == "Neusatz")
    fischer_wife = next(p for p in annas if p.birth_place == "Sarata")
    assert grandmother.birth_year == "1 Jan 1878"
    assert fischer_wife.birth_year == "1 Jan 1866"
    assert any("kept distinct" in note for note in fischer_wife.notes)

    karl = next(p for p in graph.people() if p.primary_given == "Karl" and p.primary_surname == "Mueller")
    otto = next(p for p in graph.people() if p.primary_given == "Otto")

    karls_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == karl.id
    }
    ottos_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == otto.id
    }
    assert grandmother.id in karls_parents
    assert fischer_wife.id not in karls_parents
    assert fischer_wife.id in ottos_parents
    assert grandmother.id not in ottos_parents
