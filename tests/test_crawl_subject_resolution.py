"""Integration test for the BFS subject-resolution gap: the crawl queue
only ever stores (given, surname, depth), with no identity_suffix, so a
person who has already been split into multiple same-named identities
resolves back to whichever is the *default* node when later popped as
the crawl subject herself -- not necessarily the one the document being
processed for that visit is actually about.

Modeled on a real bug found reviewing Gramps imports: Gottlieb Moorheide
showed a spurious spouse edge to the *wrong* "Katharina Kienholz" because
relationship candidates built from a document that was actually about a
different, same-named "Anna Weber" got attached to whichever "Anna
Weber" node the BFS had already resolved as the crawl subject.

Uses the same Anna Weber / Fischer / Mueller scenario as
test_crawl_identity_conflict.py: Karl Mueller's grandmother "Anna Weber"
(born 1878 Neusatz) is discovered via Karl's own family sheet, then
gets her own subject visit at depth 1 -- but her search there returns a
document about a completely unrelated "Anna Weber" (born 1866 Sarata,
wife of Sterbweiderich Fischer)."""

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
# Sterbweiderich Fischer, with her own child Otto. This is the document Anna
# Weber's own subject-visit search happens to return -- it is NOT about
# Karl's grandmother, even though the BFS resolves her as the same
# (default, unsuffixed) Person node the grandmother already occupies.
_DOC_A_TEXT = (
    "husband:   Fischer         Sterbweiderich        1 Jan 1860 Arzis\n"
    "wife:      Weber           Anna             1 Jan 1866 Sarata\n"
    "children:                  Otto             1 Jan 1890 Arzis\n"
)


def _run(monkeypatch):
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
    logger = logging.getLogger("test_crawl_subject_resolution")
    return crawl.run_crawl(config, logger)


def test_run_crawl_does_not_attach_spouse_edge_from_a_different_same_named_subjects_document(monkeypatch):
    graph = _run(monkeypatch)

    annas = [p for p in graph.people() if p.primary_given == "Anna" and p.primary_surname == "Weber"]
    assert len(annas) == 2, "the two unrelated Anna Webers must still be kept distinct"
    grandmother = next(p for p in annas if p.birth_place == "Neusatz")
    fischer_wife = next(p for p in annas if p.birth_place == "Sarata")

    Sterbweiderich = next(p for p in graph.people() if p.primary_given == "Sterbweiderich" and p.primary_surname == "Fischer")

    # The spouse candidate from Doc A ("husband: Sterbweiderich Fischer") must
    # not be attached to the grandmother -- the BFS-resolved (default,
    # unsuffixed) "Anna Weber" node -- since Doc A's own account of its
    # subject (born 1866 Sarata) conflicts with the grandmother's already-
    # recorded birth data (born 1878 Neusatz).
    grandmother_spouse_ids = {
        rel.person_a if rel.person_b == grandmother.id else rel.person_b
        for rel in graph.relationships()
        if rel.type == "spouse" and grandmother.id in (rel.person_a, rel.person_b)
    }
    assert Sterbweiderich.id not in grandmother_spouse_ids

    # Belt-and-suspenders: no spouse edge from the grandmother to anyone
    # was fabricated by this document either way.
    assert grandmother_spouse_ids == set()

    # A note documents why, on the node that Doc A's search hit was filed
    # against.
    assert any("not linked" in note.lower() for note in grandmother.notes)

    # Otto (Doc A's child) must still end up correctly linked to the
    # *Fischer* wife, not the grandmother -- parent_child_facts resolves
    # independently of the BFS-resolved subject node and is unaffected by
    # this fix.
    otto = next(p for p in graph.people() if p.primary_given == "Otto")
    ottos_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == otto.id
    }
    assert fischer_wife.id in ottos_parents
    assert grandmother.id not in ottos_parents
