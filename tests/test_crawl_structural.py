"""Integration tests for the remaining graph-structural-integrity checks:
a 3rd distinct parent recorded for one child (M042/S04 splits the child by
the record's own parent pair instead of rejecting the edge), and a
relationship type that contradicts one already recorded between the same
two people."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table

_DOC_A_URL = "https://example.invalid/family_a.txt"
_DOC_B_URL = "https://example.invalid/family_b.txt"

# Two unrelated real families that both happen to have a "Weber" husband
# and a child named "Otto" -- name-only identity matching collapses both
# "Otto Weber" children into one Person, so the second sheet's parents
# would be a 3rd and 4th distinct parent for the same child.  Otto's own
# birth year+place is deliberately identical in both sheets, so the
# birth-data conflict check cannot separate them; since M042/S04 the
# record's own parent PAIR is the signal that splits them (one identity per
# pair), instead of rejecting the second family's parents.
_FAMILY_A_TEXT = (
    "husband:   Weber           Friedrich        1 Jan 1870 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1873 Arzis\n"
    "children:                  Otto             1 Jan 1900 Arzis\n"
)
_FAMILY_B_TEXT = (
    "husband:   Weber           Karl             1 Jan 1868 Teplitz\n"
    "wife:      Schmidt         Berta            1 Jan 1871 Teplitz\n"
    "children:                  Otto             1 Jan 1900 Arzis\n"
)


def test_run_crawl_splits_a_third_parent_onto_the_pair_identity(monkeypatch):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Otto", "Weber"):
            return [
                SearchHit(document_url=_DOC_A_URL, snippet=_FAMILY_A_TEXT),
                SearchHit(document_url=_DOC_B_URL, snippet=_FAMILY_B_TEXT),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return {_DOC_A_URL: _FAMILY_A_TEXT, _DOC_B_URL: _FAMILY_B_TEXT}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_structural")
    graph = crawl.run_crawl(config, logger)

    otti = [p for p in graph.people() if p.primary_given == "Otto"]
    by_id = {p.id: p for p in graph.people()}

    def _parent_names(child) -> frozenset[tuple[str, str]]:
        return frozenset(
            (by_id[rel.person_a].primary_given, by_id[rel.person_a].primary_surname)
            for rel in graph.relationships()
            if rel.type == "parent-child" and rel.person_b == child.id
        )

    # Endpoint SETS, never node counts: each Otto identity carries exactly
    # one family's parent pair, and both relationships survive the split.
    pair_sets = {_parent_names(otto) for otto in otti}
    assert frozenset({("Friedrich", "Weber"), ("Anna", "Mueller")}) in pair_sets
    assert frozenset({("Karl", "Weber"), ("Berta", "Schmidt")}) in pair_sets, (
        "the second family's parent pair must keep its parent-child edges on "
        "a distinct Otto identity instead of being rejected"
    )
    assert not any("2 recorded parents" in note for otto in otti for note in otto.notes)


_MARRIED_TEXT = "Otto Weber married Anna Weber in 1905."
_SIBLING_SHEET_TEXT = (
    "husband:   Weber           Adam             1 Jan 1850 Arzis\n"
    "wife:      Mueller         Eva              1 Jan 1853 Arzis\n"
    "children:                  Otto             1 Jan 1880 Arzis\n"
    "                           Anna             1 Jan 1882 Arzis\n"
)
# One document naming Otto and Anna as spouses (prose, processed first)
# and, further down, as siblings (family-sheet children list, processed
# after) -- both about the same two Person nodes. Only the first-
# established relation type may stand; the contradictory second one
# must be rejected rather than asserted alongside it.
_SPOUSE_THEN_SIBLING_TEXT = _MARRIED_TEXT + "\n\n" + _SIBLING_SHEET_TEXT


def test_run_crawl_rejects_a_second_same_sex_parent(monkeypatch):
    """Two family sheets name the same child under two different fathers.

    Both parents are positively recorded M, so one of the two edges is a
    linking error. INV-03 rejects the second edge, keeps both people, and
    notes the child -- it must not become a same-sex FAM in the export.
    """
    doc_a = "https://example.invalid/father_a.txt"
    doc_b = "https://example.invalid/father_b.txt"
    father_a = (
        "husband:   Weber           Friedrich        1 Jan 1870 Arzis\n"
        "children:                  Otto             1 Jan 1900 Arzis\n"
    )
    father_b = (
        "husband:   Weber           Karl             1 Jan 1868 Teplitz\n"
        "children:                  Otto             1 Jan 1900 Arzis\n"
    )

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Otto", "Weber"):
            return [
                SearchHit(document_url=doc_a, snippet=father_a),
                SearchHit(document_url=doc_b, snippet=father_b),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return {doc_a: father_a, doc_b: father_b}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    graph = crawl.run_crawl(config, logging.getLogger("test_crawl_structural"))

    otto = [
        p for p in graph.people()
        if p.primary_given == "Otto" and p.primary_surname == "Weber"
    ]
    assert len(otto) == 1, "the second parent edge is rejected; the child is not split"
    child = otto[0]
    parent_edges = [
        rel for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == child.id
    ]
    assert len(parent_edges) == 1, (
        "only the first father edge survives; the second same-sex parent edge "
        f"must be withheld, got {len(parent_edges)}"
    )
    assert graph.get_person(parent_edges[0].person_a).sex == "M"
    assert any("same-sex parent pair" in note for note in child.notes), (
        f"the rejected edge must leave an INV-03 note on the child: {child.notes}"
    )
    assert {p.primary_given for p in graph.people() if p.primary_surname == "Weber"} >= {
        "Friedrich", "Karl", "Otto",
    }, "both men stay as people even though one edge is rejected"
    child_families = [fam for fam in graph.families() if child.id in fam.child_ids]
    assert len(child_families) == 1
    assert (child_families[0].husb_id is None) != (child_families[0].wife_id is None), (
        "the surviving family is single-parent, not a same-sex couple"
    )


def test_run_crawl_rejects_a_relation_type_that_contradicts_an_existing_one(monkeypatch):
    doc_url = "https://example.invalid/contradiction.txt"

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Otto", "Weber"):
            return [SearchHit(document_url=doc_url, snippet=_SPOUSE_THEN_SIBLING_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _SPOUSE_THEN_SIBLING_TEXT if url == doc_url else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_structural")
    graph = crawl.run_crawl(config, logger)

    people_by_given = {p.primary_given: p for p in graph.people()}
    otto, anna = people_by_given["Otto"], people_by_given["Anna"]

    rel_types = {
        rel.type for rel in graph.relationships()
        if {rel.person_a, rel.person_b} == {otto.id, anna.id}
    }
    # the prose "married" mention is extracted before the family-sheet
    # sibling candidate, so spouse is established first and sibling is
    # the one rejected as contradictory -- never both at once
    assert rel_types == {"spouse"}


# Real-world bug: a son named after his father ("Friedrich Weber", both
# the husband and one of the children) collapses into one Person node.
# That node then looks like both a parent (of every child, via the
# family-sheet parent-child fact) and a sibling (of the other children,
# via the family-sheet sibling candidate) of the same people -- whichever
# gets processed first used to win by accident of extraction order,
# sometimes orphaning a child from their real parents' FAM.
_NAME_COLLISION_SHEET_TEXT = (
    "husband:   Weber           Friedrich        1 Jan 1870 Arzis\n"
    "wife:      Mueller         Christina        1 Jan 1873 Arzis\n"
    "children:                  Otto             1 Jan 1900 Arzis\n"
    "                           Friedrich        1 Jan 1902 Arzis\n"
)


def test_run_crawl_prefers_parent_child_over_conflicting_sibling(monkeypatch):
    doc_url = "https://example.invalid/name_collision.txt"

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Otto", "Weber"):
            return [SearchHit(document_url=doc_url, snippet=_NAME_COLLISION_SHEET_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _NAME_COLLISION_SHEET_TEXT if url == doc_url else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_structural")
    graph = crawl.run_crawl(config, logger)

    people = list(graph.people())
    otto = next(p for p in people if p.primary_given == "Otto")
    friedrichs = [p for p in people if p.primary_given == "Friedrich" and p.primary_surname == "Weber"]
    # The father and his same-named son are now correctly kept as two
    # distinct people (identity_suffix, disambiguated by birth year),
    # rather than one node that looks like both Otto's parent and his
    # sibling -- so there's no contradiction left to tie-break at all.
    assert len(friedrichs) == 2, "father and son named Friedrich must be kept as distinct people"
    father = next(p for p in friedrichs if p.birth_year == "1 Jan 1870")
    brother = next(p for p in friedrichs if p.birth_year == "1 Jan 1902")
    assert any("kept distinct" in note for note in brother.notes)

    families = graph.families()
    assert len(families) == 1, "Otto and his brother must land in one family group, not fragments"
    fam = families[0]
    assert graph.get_person(fam.husb_id).id == father.id
    assert set(fam.child_ids) == {otto.id, brother.id}
    assert otto.id in families[0].child_ids


# ----------------------------------------------------------------------
# M029/S01/T05: the family-sheet sibling clique regression. A single
# visit with the PARENT as the subject must link every child to every
# sibling (a full 3-edge clique), not a star around whichever child the
# crawl happened to search first. The child row carries only the given
# name, so a child's full name almost never appears as a contiguous
# phrase in the source; searching a child by name finds nothing, and the
# old subject-is-sibling path (which only fired when a child was the
# subject) left the clique as a star. Names are SYNTHETIC_POOL (INV-05).
# ----------------------------------------------------------------------

_SIBLING_CLIQUE_PARENT_SHEET = (
    "husband:   Weber           Gustav          1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna            1 Jan 1902 Arzis\n"
    "children:                  Karl            1 Jan 1925 Arzis\n"
    "                           Otto            1 Jan 1927 Arzis\n"
    "                           Berta           1 Jan 1929 Arzis\n"
)


def test_sibling_clique_parent_subject_links_every_child_to_every_sibling():
    table = load_variant_table()
    graph = PersonGraph()

    # The subject is the WIFE (a parent), not any child.
    anna = graph.get_or_create_person("Anna", "Mueller", table, 0)
    crawl.process_search_hit(
        graph, anna, "Anna", "Mueller", _SIBLING_CLIQUE_PARENT_SHEET,
        "https://example.invalid/weber_parent_clique.txt", 0, None, table,
        logging.getLogger("test_crawl_structural_sibling_clique"), queue=None,
    )

    children = [
        p for p in graph.people()
        if p.primary_surname == "Weber"
        and p.primary_given in ("Karl", "Otto", "Berta")
    ]
    assert len(children) == 3, [(p.primary_given, p.id) for p in children]
    child_ids = {p.id for p in children}

    # Every child must hold a sibling edge to BOTH of the other two
    # children -- a full 3-edge clique, not a star.
    neighbors: dict[str, set[str]] = {pid: set() for pid in child_ids}
    for rel in graph.relationships():
        if rel.type != "sibling":
            continue
        if rel.person_a in child_ids and rel.person_b in child_ids:
            neighbors[rel.person_a].add(rel.person_b)
            neighbors[rel.person_b].add(rel.person_a)
    for pid, others in neighbors.items():
        assert others == child_ids - {pid}, (pid, others)
