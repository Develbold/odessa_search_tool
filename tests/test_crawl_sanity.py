"""Integration test for sanity checks applied while walking the crawl
tree: an implausible candidate relative must still get a Person node
(so a GEDCOM entry exists for manual review) but must not be linked to
the subject, and the crawl must not follow that person any further."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_DOC_URL = "https://example.invalid/family_sheet.txt"

# Christian born 1851. Peter's birth year (1861) is only a 10y gap --
# below sanity.MIN_PARENT_CHILD_GAP_YEARS (12) -- so he should be
# rejected as a plausible child. Rosine (1885, 34y gap) is fine.
_FAMILY_SHEET_TEXT = (
    "husband:   Widmer          Christian        11 Dec 1853 Wittenberg\n"
    "wife:      Moosbeck         Anna Maria        5 Apr 1856 Wittenberg\n"
    "children:  Rosine                            1885 Wittenberg\n"
    "           Peter                              1861 Wittenberg\n"
)


def test_run_crawl_unlinks_and_stops_walking_implausible_child(monkeypatch, tmp_path):
    search_calls: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        search_calls.append((given, surname))
        if (given, surname) == ("Christian", "Widmer"):
            return [SearchHit(document_url=_DOC_URL, snippet=_FAMILY_SHEET_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _FAMILY_SHEET_TEXT if url == _DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Christian",
        surname="Widmer",
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_sanity")
    graph = crawl.run_crawl(config, logger)

    people_by_given = {p.primary_given: p for p in graph.people()}
    assert "Peter" in people_by_given, "the implausible child must still get a Person/GEDCOM entry"
    assert "Rosine" in people_by_given

    peter = people_by_given["Peter"]
    rosine = people_by_given["Rosine"]

    def relationships_touching(person_id: str) -> set:
        return {
            (rel.type, rel.person_a, rel.person_b)
            for rel in graph.relationships()
            if person_id in (rel.person_a, rel.person_b)
        }

    assert not relationships_touching(peter.id), "no relationship should have been linked for the implausible child"
    assert relationships_touching(rosine.id), "the plausible child should still be linked"

    assert any("Not linked as parent-child" in note for note in peter.notes)

    assert ("Peter", "Widmer") not in search_calls, "crawl must not walk further from the implausible child"
    assert ("Rosine", "Widmer") in search_calls, "crawl should still walk the plausible child"
