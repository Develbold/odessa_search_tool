"""Guards for the four architectural invariants, named.

Every test in this file names the invariant it guards, in the test's own
name (`test_inv_01_...`), so a `pytest -q` failure's one-line summary
already says which architectural rule broke -- not just which symptom
appeared. The assert messages quote `invariants.py`'s own `statement` and
`consequence` text for the same invariant, rather than restating it here
ad-hoc: `invariants.py` is now the single place these rules live.

This file does not restate what each invariant *is* -- that's
`odessa_tool/invariants.py`'s job. It only proves that breaking one is
caught, and caught by name.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl, invariants
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

# -- INV-01 scenario: a two-family document, its own synthetic names -------
#
# Shaped like tests/test_crawl_document_reuse.py's fixture (crawl root
# matches the first sheet; a person reached from that first sheet -- a
# father -- is the husband of the second sheet further down the same
# document) but with its own surnames/given names so the two files never
# share scenario data.
_DOC_URL = "https://example.invalid/rehberg.txt"
_TEXT = (
    "husband:   Rehberg         Wilhelm           11 Mar 1889 Rehberg\n"
    "wife:      Kessler         Elisabeth          2 Sep 1891 Kandel\n"
    "father:    Rehberg         Gustav             4 Jan 1861 Rehberg\n"
    "mother:    Vogt            Christine          9 Apr 1864 Sarata\n"
    "\n"
    "husband:   Rehberg         Gustav             4 Jan 1861 Rehberg    m. 3 Jun 1885 in Rehberg\n"
    "wife:      Baumann         Rosine             6 Jul 1863 Sarata\n"
    "children:                  Emil              17 Oct 1887 Rehberg\n"
    "father:    Rehberg         Konrad            15 Feb 1832 Rehberg\n"
    "mother:    Adler           Barbara           20 Nov 1835 Kandel\n"
)
# What the search result alone shows -- the matched line, not the sheet.
_SNIPPET = "father:    Rehberg         Gustav             4 Jan 1861 Rehberg\n"


def _run(monkeypatch):
    """Crawl-stub scaffolding shared by this file's behavioural guards
    (D-11): monkeypatch the three crawl.* entry points a real crawl uses
    for network access, so no session is ever exercised and no request
    leaves the process. A fifth copy of this idiom (every tests/test_crawl_*.py
    file carries its own) is the accepted cost of not promoting a shared
    fixture into conftest.py this phase."""
    fetches: list[str] = []

    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})
    monkeypatch.setattr(
        crawl, "search_all_categories",
        lambda session, fc, given, surname, logger, vf, mh, state=None: [
            SearchHit(document_url=_DOC_URL, snippet=_SNIPPET)
        ],
    )

    def fake_fetch_document(session, url, logger):
        fetches.append(url)
        return _TEXT

    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Wilhelm", surname="Rehberg",
        max_tree_search_depth=3, max_requests=100, contact="test@example.invalid",
        use_cache=False, cache_dir=None,
    )
    graph = crawl.run_crawl(config, logging.getLogger("test_invariants"))
    return graph, fetches


def test_inv_01_a_document_is_re_read_for_every_subject_that_finds_it(monkeypatch):
    graph, fetches = _run(monkeypatch)

    # First half: the people named only on the second sheet -- reached via
    # Gustav, who was discovered from the first sheet -- are present. If
    # the document were consumed once by whoever found it first (Wilhelm),
    # Gustav's own second family below would never be read.
    names = {p.display_name() for p in graph.people()}
    assert "Gustav Rehberg" in names, invariants.INV_01.consequence
    assert "Rosine Baumann" in names, invariants.INV_01.consequence
    assert "Emil Rehberg" in names, invariants.INV_01.consequence

    # Second half: that re-read cost no request, no delay and no budget
    # slot -- the document was fetched exactly once across the whole run.
    assert fetches.count(_DOC_URL) == 1, (
        f"{invariants.INV_01.statement} {invariants.INV_01.consequence}"
    )


def test_inv_01_guard_is_unaffected_by_the_autouse_memo_clearing_fixture(monkeypatch):
    """tests/conftest.py's autouse clear_memos fixture clears three
    per-call lru_caches (normalize_name, registers._parse_rows,
    extraction._segment_family_group_sheets) before and after every test.
    document_texts, the dict INV-01 is actually about, is a per-run dict
    local to crawl.run_crawl, not one of those caches -- so the two are
    orthogonal by construction. Proved here rather than assumed: this
    guard's fetch count must be identical whether it runs alone or as
    part of the full suite, and the full suite runs under the same
    autouse fixture as every other test in this file, so simply running
    inside the suite is the proof."""
    _, fetches = _run(monkeypatch)
    assert fetches.count(_DOC_URL) == 1


def test_inv_04_the_soft_budget_bound_is_the_arithmetic_the_docstrings_state():
    """Pure-function test, deliberately separate from any crawl-level
    INV-04 guard: it asserts soft_budget_overshoot() against the two
    concrete figures odessa_tool/config.py's CrawlConfig docstring,
    odessa_tool/http_client.py's allow_over_budget comment, and README.md
    all commit to in prose today. All three agree with the function as
    written: 42 for the default all-16-categories/10-document shape, and
    12 for the single-category shape -- confirmed by reading each source
    before writing these assertions, not merely assumed."""
    # The default shape: all 16 categories, both name orders, 10
    # documents per person.
    assert invariants.soft_budget_overshoot(16, 10) == 42, invariants.INV_04.statement

    # The single-category shape.
    assert invariants.soft_budget_overshoot(1, 10) == 12, invariants.INV_04.statement

    # The empty case: a run that never searched a category and never
    # fetched a document has no permitted overshoot at all -- the
    # function must say 0 rather than special-casing or clamping.
    assert invariants.soft_budget_overshoot(0, 0) == 0, invariants.INV_04.statement

    # The step either side of a pinned value: one more searched category
    # costs exactly two more permitted requests, because each category is
    # searched in both name orders. Two adjacent pairs, not one lucky
    # point, so the factor is pinned rather than coincidental.
    assert (
        invariants.soft_budget_overshoot(3, 7) - invariants.soft_budget_overshoot(2, 7) == 2
    ), invariants.INV_04.statement
    assert (
        invariants.soft_budget_overshoot(9, 4) - invariants.soft_budget_overshoot(8, 4) == 2
    ), invariants.INV_04.statement

    # An arbitrary non-round pair: exact integer arithmetic, no division
    # anywhere in the function, so there is no rounding, tie-breaking or
    # overflow contract to state -- made explicit here rather than left
    # implied.
    result = invariants.soft_budget_overshoot(5, 3)
    assert result == 13, invariants.INV_04.statement
    assert isinstance(result, int), invariants.INV_04.statement


# -- INV-03 scenario 1: a chronological rejection, its own synthetic ------
# family (mirrors tests/test_crawl_sanity.py's shape, not its data).
#
# Emil born 1856. Bruno's birth year (1865) is only a 9y gap -- below
# sanity.MIN_PARENT_CHILD_GAP_YEARS (12) -- so he must be rejected as an
# implausible child. Adele (1888, a 32y gap) is comfortably plausible.
# Clara carries no birth year at all and must still be linked normally --
# proving the rejection is caused by conflicting data, never by its
# absence.
_INV03_CHRONO_DOC_URL = "https://example.invalid/falk_family.txt"
_INV03_CHRONO_FAMILY_SHEET_TEXT = (
    "husband:   Falk            Emil              5 Mar 1856 Sarata\n"
    "wife:      Voigt           Luise            12 Jun 1860 Sarata\n"
    "children:  Adele                             1888 Sarata\n"
    "           Bruno                              1865 Sarata\n"
    "           Clara\n"
)


def test_inv_03_a_rejected_chronological_edge_keeps_the_person_a_node_and_a_note(monkeypatch):
    search_calls: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        search_calls.append((given, surname))
        if (given, surname) == ("Emil", "Falk"):
            return [SearchHit(document_url=_INV03_CHRONO_DOC_URL, snippet=_INV03_CHRONO_FAMILY_SHEET_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _INV03_CHRONO_FAMILY_SHEET_TEXT if url == _INV03_CHRONO_DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Emil", surname="Falk",
        max_tree_search_depth=2, max_requests=50, contact="test@example.invalid",
    )
    logger = logging.getLogger("test_invariants")
    graph = crawl.run_crawl(config, logger)

    people_by_given = {p.primary_given: p for p in graph.people()}
    assert "Bruno" in people_by_given, (
        f"the implausible child must still get a Person/GEDCOM entry. "
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )
    assert "Adele" in people_by_given
    assert "Clara" in people_by_given
    bruno = people_by_given["Bruno"]
    adele = people_by_given["Adele"]
    clara = people_by_given["Clara"]

    def relationships_touching(person_id: str) -> set:
        return {
            (rel.type, rel.person_a, rel.person_b)
            for rel in graph.relationships()
            if person_id in (rel.person_a, rel.person_b)
        }

    assert not relationships_touching(bruno.id), (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )
    assert relationships_touching(adele.id), (
        "the plausible sibling must still be linked, or this guard would pass by "
        f"rejecting everyone. {invariants.INV_03.statement}"
    )
    assert relationships_touching(clara.id), (
        "a child with no birth year at all must be linked normally -- a rejection "
        f"must be caused by conflicting data, never by its absence. {invariants.INV_03.consequence}"
    )

    # Note wording confirmed at odessa_tool/crawl.py:317.
    assert any("Not linked as parent-child" in note for note in bruno.notes), (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )

    assert ("Bruno", "Falk") not in search_calls, (
        f"a rejected person must never be walked further. {invariants.INV_03.consequence}"
    )
    assert ("Adele", "Falk") in search_calls, (
        "the plausible sibling must still be searched, or this guard would pass by rejecting everyone."
    )


# -- INV-03 scenario 2: a structural rejection, its own synthetic --------
# families (mirrors tests/test_crawl_structural.py's shape, not its data).
#
# Two unrelated families that both happen to have a "Woltdammmann" husband
# and a child named "Ida" -- name-only identity matching collapses both
# "Ida Woltdammmann" children into one Person, so the second sheet's parents
# would be a 3rd and 4th distinct parent for the same child. Ida's own
# birth year+place is deliberately identical in both sheets so the
# identity-conflict check doesn't split them apart first -- this guard is
# specifically about the too-many-parents check.
_INV03_STRUCT_DOC_A_URL = "https://example.invalid/bergmann_a.txt"
_INV03_STRUCT_DOC_B_URL = "https://example.invalid/bergmann_b.txt"
_INV03_STRUCT_FAMILY_A_TEXT = (
    "husband:   Woltdammmann        Hans             1 Jan 1870 Arzis\n"
    "wife:      Klein           Marta            1 Jan 1873 Arzis\n"
    "children:                  Ida              1 Jan 1900 Arzis\n"
)
_INV03_STRUCT_FAMILY_B_TEXT = (
    "husband:   Woltdammmann        Paul             1 Jan 1868 Teplitz\n"
    "wife:      Sauer           Lina             1 Jan 1871 Teplitz\n"
    "children:                  Ida              1 Jan 1900 Arzis\n"
)


def test_inv_03_a_rejected_structural_edge_keeps_the_person_a_node_and_a_note(monkeypatch):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Ida", "Woltdammmann"):
            return [
                SearchHit(document_url=_INV03_STRUCT_DOC_A_URL, snippet=_INV03_STRUCT_FAMILY_A_TEXT),
                SearchHit(document_url=_INV03_STRUCT_DOC_B_URL, snippet=_INV03_STRUCT_FAMILY_B_TEXT),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return {
            _INV03_STRUCT_DOC_A_URL: _INV03_STRUCT_FAMILY_A_TEXT,
            _INV03_STRUCT_DOC_B_URL: _INV03_STRUCT_FAMILY_B_TEXT,
        }.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Ida", surname="Woltdammmann",
        max_tree_search_depth=1, max_requests=50, contact="test@example.invalid",
    )
    logger = logging.getLogger("test_invariants")
    graph = crawl.run_crawl(config, logger)

    people_by_given = {p.primary_given: p for p in graph.people()}
    assert "Ida" in people_by_given, (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )
    ida = people_by_given["Ida"]

    parents_of_ida = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == ida.id
    }
    assert len(parents_of_ida) == 2, (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )
    assert people_by_given["Hans"].id in parents_of_ida
    assert people_by_given["Marta"].id in parents_of_ida

    # Both rejected parents still get a Person/GEDCOM entry -- the
    # rejection is of the edge, never of the person.
    assert "Paul" in people_by_given, (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )
    assert "Lina" in people_by_given, (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )
    assert people_by_given["Paul"].id not in parents_of_ida
    assert people_by_given["Lina"].id not in parents_of_ida

    # Note wording confirmed at odessa_tool/graph.py:609.
    assert any("2 recorded parents" in note for note in ida.notes), (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )
