"""Crawl-level proof that a person named only by a given name on someone
else's family sheet is reachable.

The reported bug: searching for a child who has no record of their own
(the child row carries only the given name; the family surname appears on
the parents' rows) exports no relationships, because neither exact
``Given Surname`` nor ``Surname Given`` phrase occurs in the document.
ODESSA's documented proximity query (``Given w/100 Surname``) reaches the
sheet, and the ordinary subject-relative extraction then links the child
to both parents and the sibling.

All names are SYNTHETIC_POOL names (INV-05)."""

from __future__ import annotations

import logging

from odessa_tool import crawl, site
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_DOC_URL = "https://example.invalid/tannberg_sheet.txt"
_FAMILY_SHEET = (
    "husband:   Tannberg       Gottlieb          15 Dec 1904 Friedenstal\n"
    "wife:      Moosbeck       Anna              20 Oct 1904 Neu Arzis\n"
    "children:                  Otto              16 Aug 1926 Friedenstal\n"
    "                           Lydia             15 May 1929 Friedenstal\n"
)
_FORM_CONFIG = {
    "action_url": "https://example.invalid/search.cgi",
    "method": "post",
    "query_field_name": "query",
    "category_field_name": "db",
    "category_map": {"Bessarabian Collection": "bess"},
}
_PROXIMITY_QUERY = "Lydia w/100 Tannberg"


def _run_crawl(monkeypatch, tmp_path, *, proximity_search: bool):
    searched: list[str] = []

    def fake_discover_form(session, logger):
        return dict(_FORM_CONFIG)

    def fake_run_search(session, form_config, name, category_display, category_value, logger):
        searched.append(name)
        if name == _PROXIMITY_QUERY:
            return [SearchHit(
                search_name=name,
                category=category_display,
                title="Synthetic family sheet",
                snippet=_FAMILY_SHEET,
                document_url=_DOC_URL,
            )]
        return []

    def fake_fetch_document(session, url, logger):
        return _FAMILY_SHEET if url == _DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(site, "run_search", fake_run_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Lydia",
        surname="Tannberg",
        categories=["Bessarabian Collection"],
        proximity_search=proximity_search,
        max_tree_search_depth=1,
        max_generations=5,
        max_requests=50,
        request_delay_seconds=0,
        contact="test@example.invalid",
        output_dir=tmp_path,
        cache_dir=None,
        use_cache=False,
        export_formats=[],
        kinship_graph=False,
    )
    graph = crawl.run_crawl(config, logging.getLogger("test_crawl_implicit_record"))
    return graph, searched


def test_proximity_query_links_a_child_named_only_by_given_name(monkeypatch, tmp_path):
    graph, searched = _run_crawl(monkeypatch, tmp_path, proximity_search=True)

    assert _PROXIMITY_QUERY in searched, (
        "the crawl must issue ODESSA's proximity query; the exact phrase "
        "'Lydia Tannberg' never occurs in the family sheet"
    )
    people = {person.primary_given: person for person in graph.people()}
    assert set(people) == {"Lydia", "Gottlieb", "Anna", "Otto"}

    lydia = people["Lydia"]
    parent_ids = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == lydia.id
    }
    assert parent_ids == {people["Gottlieb"].id, people["Anna"].id}, (
        "the child-only subject must be linked to both parents"
    )

    families = graph.families()
    assert len(families) == 1, f"one family expected, got {len(families)}"
    (family,) = families
    assert {family.husb_id, family.wife_id} == {
        people["Gottlieb"].id, people["Anna"].id,
    }
    assert {graph.get_person(child_id).primary_given for child_id in family.child_ids} == {
        "Lydia", "Otto",
    }


def test_no_proximity_search_reproduces_the_reported_miss(monkeypatch, tmp_path):
    """Non-vacuous control: without the proximity query the crawl never
    reaches the sheet and exports the root alone, exactly as reported."""
    graph, searched = _run_crawl(monkeypatch, tmp_path, proximity_search=False)

    assert _PROXIMITY_QUERY not in searched
    assert [person.primary_given for person in graph.people()] == ["Lydia"]
    assert list(graph.relationships()) == []
