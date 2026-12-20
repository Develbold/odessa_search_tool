"""Guards for the five architectural invariants, named.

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

import ast
import importlib.util
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import requests
from bs4 import BeautifulSoup

from odessa_tool import crawl, invariants, site
from odessa_tool.extraction import extract_relatives
from odessa_tool.config import ODESSA_SEARCH_PAGE, CrawlConfig
from odessa_tool.graph import _composite_identity_suffix
from odessa_tool.models import SearchHit
from odessa_tool.tui import CrawlState

from .conftest import load_fixture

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


# -- INV-01, couple-level (M004/S01 T02's widening): one multi-family -----
#
# sheet, two families; each subject must receive only their own couple's
# spouse candidate and grandparent pair. Own synthetic surnames
# (Morgenbach/Dornfeld/Heidekamp/Vennhaus/Lichtenfeld, SYNTHETIC_POOL), so
# this scenario shares no data with the crawl-level scenario above.
_TWO_FAMILY_SHEET = (
    "husband:  Morgenbach   Johann     1880 Friedenstal\n"
    "wife:     Dornfeld     Anna       1884 Arzis\n"
    "children: Emil                    1905\n"
    "father:   Morgenbach   Peter      1850 Friedenstal\n"
    "mother:   Vennhaus     Maria      1855 Arzis\n"
    "husband:  Morgenbach   Friedrich  1878 Tarutino\n"
    "wife:     Heidekamp    Emma       1882 Tarutino\n"
    "father:   Morgenbach   Wilhelm    1845 Friedenstal\n"
    "mother:   Lichtenfeld  Sophie     1848 Friedenstal\n"
)
_TWO_FAMILY_URL = "https://example.invalid/morgenbach-zwei-familien.txt"


def test_inv_01_a_multi_family_sheet_yields_each_subject_its_own_couple():
    """The stronger form of INV-01 (M004/S01 T02): the same sheet yields not
    just different families per subject but the CORRECT couple per subject.
    Extraction-level guard, through the same ``extract_relatives`` surface
    the crawl consumes: for each of the two same-surname husbands, the
    parent edges and the spouse candidate must come only from that
    subject's own couple -- no cross-couple edge in either direction."""
    johann = extract_relatives(
        _TWO_FAMILY_SHEET, "Johann", "Morgenbach", _TWO_FAMILY_URL
    )
    friedrich = extract_relatives(
        _TWO_FAMILY_SHEET, "Friedrich", "Morgenbach", _TWO_FAMILY_URL
    )

    # Johann: parents are exactly his own pair (Peter Morgenbach / Maria
    # Vennhaus); Wilhelm's pair belongs to Friedrich's couple and must not
    # reach Johann in either direction.
    johann_parents = [
        pcf.parent_name for pcf in johann.parent_child_facts
        if pcf.child_name and "Johann" in pcf.child_name
    ]
    assert len(johann_parents) == 2 and (
        any("Peter" in n for n in johann_parents)
        and any("Maria" in n for n in johann_parents)
    ), f"{invariants.INV_01.statement} {invariants.INV_01.consequence}"
    assert not any("Wilhelm" in n or "Sophie" in n for n in johann_parents), (
        f"{invariants.INV_01.statement} {invariants.INV_01.consequence}"
    )
    johann_spouses = [
        rc.raw_name for rc in johann.relatives if rc.relation_type == "spouse"
    ]
    assert len(johann_spouses) == 1 and "Dornfeld" in johann_spouses[0], (
        f"{invariants.INV_01.statement} {invariants.INV_01.consequence}"
    )

    # Friedrich, same document text: HIS pair (Wilhelm Morgenbach / Sophie
    # Lichtenfeld) and his only wife (Emma Heidekamp) -- none of Johann's
    # couple's facts.
    friedrich_parents = [
        pcf.parent_name for pcf in friedrich.parent_child_facts
        if pcf.child_name and "Friedrich" in pcf.child_name
    ]
    assert len(friedrich_parents) == 2 and (
        any("Wilhelm" in n for n in friedrich_parents)
        and any("Sophie" in n for n in friedrich_parents)
    ), f"{invariants.INV_01.statement} {invariants.INV_01.consequence}"
    assert not any("Peter" in n or "Maria" in n for n in friedrich_parents), (
        f"{invariants.INV_01.statement} {invariants.INV_01.consequence}"
    )
    friedrich_spouses = [
        rc.raw_name for rc in friedrich.relatives if rc.relation_type == "spouse"
    ]
    assert len(friedrich_spouses) == 1 and "Heidekamp" in friedrich_spouses[0], (
        f"{invariants.INV_01.statement} {invariants.INV_01.consequence}"
    )


def test_inv_01_guard_is_unaffected_by_the_autouse_memo_clearing_fixture(monkeypatch):
    """tests/conftest.py's autouse clear_memos fixture clears every
    per-call lru_cache (normalize_name, registers._parse_rows,
    registers._refusal_reason, the T04 shared _identity_index,
    extraction's family-sheet parse memos -- _segment_family_group_sheets,
    the T02 shared _parsed_family_sheets, _record_context_birth_data, and
    the T03 shared _scan_blocks) before and after every test.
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
    concrete figures README.md still states in prose (a deliberate
    exception -- it's the user manual, and a user can't be sent to a
    Python module to learn what --max-requests costs). Plan 02-03
    repointed odessa_tool/config.py's CrawlConfig docstring and
    odessa_tool/http_client.py's allow_over_budget comment at this module
    instead of restating the arithmetic, which is why this assertion is
    what keeps README.md's copy honest now. Both figures agree with the
    function as written: 58 for the default all-16-categories/10-document
    shape, and 13 for the single-category shape -- confirmed by reading
    README.md before writing these assertions, not merely assumed."""
    # The default shape: all 16 categories, three queries per category
    # (two exact name orders plus one proximity query), 10 documents per
    # person.
    assert invariants.soft_budget_overshoot(16, 10) == 58, invariants.INV_04.statement

    # The single-category shape.
    assert invariants.soft_budget_overshoot(1, 10) == 13, invariants.INV_04.statement

    # The rollback shape: --no-proximity-search restores the two exact
    # name orders, exactly as before the proximity query existed.
    assert (
        invariants.soft_budget_overshoot(16, 10, queries_per_category=2) == 42
    ), invariants.INV_04.statement
    assert (
        invariants.soft_budget_overshoot(1, 10, queries_per_category=2) == 12
    ), invariants.INV_04.statement

    # The empty case: a run that never searched a category and never
    # fetched a document has no permitted overshoot at all -- the
    # function must say 0 rather than special-casing or clamping.
    assert invariants.soft_budget_overshoot(0, 0) == 0, invariants.INV_04.statement

    # The step either side of a pinned value: one more searched category
    # costs exactly three more permitted requests, because each category
    # is searched in two exact name orders plus one proximity query. Two
    # adjacent pairs, not one lucky point, so the factor is pinned rather
    # than coincidental.
    assert (
        invariants.soft_budget_overshoot(3, 7) - invariants.soft_budget_overshoot(2, 7) == 3
    ), invariants.INV_04.statement
    assert (
        invariants.soft_budget_overshoot(9, 4) - invariants.soft_budget_overshoot(8, 4) == 3
    ), invariants.INV_04.statement

    # An arbitrary non-round pair: exact integer arithmetic, no division
    # anywhere in the function, so there is no rounding, tie-breaking or
    # overflow contract to state -- made explicit here rather than left
    # implied.
    result = invariants.soft_budget_overshoot(5, 3)
    assert result == 18, invariants.INV_04.statement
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
# Two unrelated families that both happen to have a "Bergmann" husband
# and a child named "Ida".  Ida's own birth year+place is identical in both
# sheets, so the birth-data conflict check cannot separate them.  The second
# sheet names ONLY a father (no wife row), so the record states no complete
# parent PAIR -- a lone parent is never a pair and M042/S04's pair split
# deliberately refuses to guess: the 3rd distinct parent is rejected (edge
# withheld, person kept, note naming the two recorded parents).  A complete
# second pair splits the child instead (tests/test_crawl_structural.py).
_INV03_STRUCT_DOC_A_URL = "https://example.invalid/bergmann_a.txt"
_INV03_STRUCT_DOC_B_URL = "https://example.invalid/bergmann_b.txt"
_INV03_STRUCT_FAMILY_A_TEXT = (
    "husband:   Bergmann        Hans             1 Jan 1870 Arzis\n"
    "wife:      Klein           Marta            1 Jan 1873 Arzis\n"
    "children:                  Ida              1 Jan 1900 Arzis\n"
)
_INV03_STRUCT_FAMILY_B_TEXT = (
    "husband:   Bergmann        Paul             1 Jan 1868 Teplitz\n"
    "children:                  Ida              1 Jan 1900 Arzis\n"
)


def test_inv_03_a_rejected_structural_edge_keeps_the_person_a_node_and_a_note(monkeypatch):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Ida", "Bergmann"):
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
        given_name="Ida", surname="Bergmann",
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
    assert people_by_given["Paul"].id not in parents_of_ida

    # Note wording confirmed at odessa_tool/graph.py:609.
    assert any("2 recorded parents" in note for note in ida.notes), (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )


# -- INV-01 on the phase-2 path (M027/S02): subject-relative extraction -------
# still relative to the searched subject during the ancestor-anchored
# downward sweep.  Root Otto Brenner; father Friedrich (ancestor); Otto's son
# Karl has a son Gustav (depth 2) -- beyond the max_tree_search_depth=1 hop
# gate, so ONLY the phase-2 downward sweep reaches him.  Gustav's own sheet
# names his wife Luise; when phase 2 searches Gustav, extraction must anchor
# on Gustav (his wife Luise), never on Otto's wife Anna or Karl's wife Sophie.
# All names SYNTHETIC_POOL (INV-05).
_INV01_P2_OTTO_URL = "https://example.invalid/p2_inv01_otto.txt"
_INV01_P2_OTTO_TEXT = (
    "husband:   Brenner        Otto             1 Jan 1890 Arzis\n"
    "wife:      Weber          Anna             1 Jan 1892 Arzis\n"
    "children:                 Karl             1 Jan 1920 Arzis\n"
)
_INV01_P2_PARENTS_URL = "https://example.invalid/p2_inv01_parents.txt"
_INV01_P2_PARENTS_TEXT = (
    "husband:   Brenner        Friedrich        1 Jan 1860 Arzis\n"
    "wife:      Keller         Marta            1 Jan 1862 Arzis\n"
    "children:                 Otto             1 Jan 1890 Arzis\n"
)
_INV01_P2_KARL_URL = "https://example.invalid/p2_inv01_karl.txt"
_INV01_P2_KARL_TEXT = (
    "husband:   Brenner        Karl             1 Jan 1920 Arzis\n"
    "wife:      Vogt           Sophie           1 Jan 1922 Arzis\n"
    "children:                 Gustav           1 Jan 1945 Arzis\n"
)
_INV01_P2_GUSTAV_URL = "https://example.invalid/p2_inv01_gustav.txt"
_INV01_P2_GUSTAV_TEXT = (
    "husband:   Brenner        Gustav           1 Jan 1945 Arzis\n"
    "wife:      Voigt          Luise            1 Jan 1947 Arzis\n"
)


def test_inv_01_subject_relative_extraction_holds_on_the_phase2_path(monkeypatch):
    """During phase 2 the ancestor-anchored sweep searches Gustav (a depth-2
    descendant reachable ONLY through the phase-2 downward sweep) as its own
    subject, so Gustav's sheet yields Gustav's wife Luise -- never Otto's wife
    Anna or Karl's wife Sophie.  Proves INV-01's subject-relative extraction
    is not weakened by the phase-2 re-anchoring."""
    search_calls: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        search_calls.append((given, surname))
        return {
            ("Otto", "Brenner"): [
                SearchHit(document_url=_INV01_P2_OTTO_URL, snippet=_INV01_P2_OTTO_TEXT),
                SearchHit(document_url=_INV01_P2_PARENTS_URL, snippet=_INV01_P2_PARENTS_TEXT),
            ],
            ("Karl", "Brenner"): [
                SearchHit(document_url=_INV01_P2_KARL_URL, snippet=_INV01_P2_KARL_TEXT),
            ],
            ("Gustav", "Brenner"): [
                SearchHit(document_url=_INV01_P2_GUSTAV_URL, snippet=_INV01_P2_GUSTAV_TEXT),
            ],
        }.get((given, surname), [])

    def fake_fetch_document(session, url, logger):
        return {
            _INV01_P2_OTTO_URL: _INV01_P2_OTTO_TEXT,
            _INV01_P2_PARENTS_URL: _INV01_P2_PARENTS_TEXT,
            _INV01_P2_KARL_URL: _INV01_P2_KARL_TEXT,
            _INV01_P2_GUSTAV_URL: _INV01_P2_GUSTAV_TEXT,
        }.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto", surname="Brenner",
        max_tree_search_depth=1, max_generations=5, max_requests=100,
        search_strategy="ancestors-first", contact="test@example.invalid",
    )
    logger = logging.getLogger("test_invariants")
    graph = crawl.run_crawl(config, logger)

    # Gustav is depth 2 -- reachable ONLY via the phase-2 downward sweep
    # (the max_tree_search_depth=1 hop gate would block him in phase 1).
    assert ("Gustav", "Brenner") in search_calls, (
        f"Gustav must be reached by the phase-2 sweep: {search_calls}"
    )
    assert graph._phase2_active, "phase 2 must be active for the downward sweep"

    people_by_given = {p.primary_given: p for p in graph.people()}
    # Subject-relative: Gustav's own wife is extracted (extraction anchored
    # on Gustav, the searched subject).
    assert "Luise" in people_by_given, (
        f"Gustav's own wife Luise must be extracted when phase 2 searches Gustav. "
        f"{invariants.INV_01.statement} {invariants.INV_01.consequence}"
    )

    # No cross-subject leak: Luise is Gustav's spouse, never Otto's or Karl's.
    gustav = people_by_given["Gustav"]
    otto = people_by_given["Otto"]
    karl = people_by_given["Karl"]
    luise = people_by_given["Luise"]
    spouse_edges = {
        frozenset((r.person_a, r.person_b)) for r in graph.relationships() if r.type == "spouse"
    }
    assert frozenset((gustav.id, luise.id)) in spouse_edges, (
        f"Luise must be Gustav's spouse, not anyone else's. {invariants.INV_01.consequence}"
    )
    assert frozenset((otto.id, luise.id)) not in spouse_edges, (
        "Luise must not attach to Otto -- the extraction must stay subject-relative "
        f"during phase 2. {invariants.INV_01.consequence}"
    )
    assert frozenset((karl.id, luise.id)) not in spouse_edges, (
        "Luise must not attach to Karl -- the extraction must stay subject-relative "
        f"during phase 2. {invariants.INV_01.consequence}"
    )


# -- INV-03 on the phase-2 path (M027/S02): a rejected edge never drops ------
# the person, even when the rejection happens during the ancestor-anchored
# downward sweep.  Root Otto Falk; father Friedrich (ancestor); Otto's sibling
# Emil (a phase-2 descendant) has a child Paul whose birth year is too close
# to Emil's to be plausible, so the parent-child edge is rejected -- but Paul
# stays a Person node with a note, and is never walked further.  All names
# SYNTHETIC_POOL (INV-05): Falk/Voigt, Otto/Friedrich/Marta/Emil/Luise/Hans/
# Paul/Maria.
_INV03_P2_OTTO_URL = "https://example.invalid/p2_inv03_otto.txt"
_INV03_P2_OTTO_TEXT = (
    "husband:   Falk            Friedrich        1 Jan 1860 Arzis\n"
    "wife:      Voigt           Marta            1 Jan 1862 Arzis\n"
    "children:                 Otto             1 Jan 1890 Arzis\n"
    "children:                 Emil             1 Jan 1893 Arzis\n"
)
_INV03_P2_EMIL_URL = "https://example.invalid/p2_inv03_emil.txt"
_INV03_P2_EMIL_TEXT = (
    "husband:   Falk            Emil             1 Jan 1893 Arzis\n"
    "wife:      Voigt           Luise            1 Jan 1895 Arzis\n"
    "children:                 Hans             1 Jan 1920 Arzis\n"
    "children:                 Paul             1 Jan 1898 Arzis\n"
    "children:                 Maria\n"
)


def test_inv_03_a_rejected_edge_on_the_phase2_path_keeps_the_person(monkeypatch):
    """A chronological rejection during the phase-2 downward sweep still
    keeps the rejected person as a node with a note (INV-03), never drops
    them, and never walks them further."""
    search_calls: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        search_calls.append((given, surname))
        return {
            ("Otto", "Falk"): [
                SearchHit(document_url=_INV03_P2_OTTO_URL, snippet=_INV03_P2_OTTO_TEXT),
            ],
            ("Emil", "Falk"): [
                SearchHit(document_url=_INV03_P2_EMIL_URL, snippet=_INV03_P2_EMIL_TEXT),
            ],
        }.get((given, surname), [])

    def fake_fetch_document(session, url, logger):
        return {
            _INV03_P2_OTTO_URL: _INV03_P2_OTTO_TEXT,
            _INV03_P2_EMIL_URL: _INV03_P2_EMIL_TEXT,
        }.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto", surname="Falk",
        max_tree_search_depth=1, max_generations=5, max_requests=100,
        search_strategy="ancestors-first", contact="test@example.invalid",
    )
    logger = logging.getLogger("test_invariants")
    graph = crawl.run_crawl(config, logger)

    # Emil (Otto's sibling, a phase-2 descendant) was searched by the sweep.
    assert ("Emil", "Falk") in search_calls, (
        f"Emil must be searched by the phase-2 sweep: {search_calls}"
    )

    people_by_given = {p.primary_given: p for p in graph.people()}
    # The rejected child Paul still gets a Person/GEDCOM entry (INV-03: the
    # rejection is of the edge, never of the person).
    assert "Paul" in people_by_given, (
        f"the implausible child must still get a Person entry during phase 2. "
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )
    assert "Hans" in people_by_given, "the plausible sibling must be linked"
    assert "Maria" in people_by_given, "the no-birth-data child must be linked"

    paul = people_by_given["Paul"]
    emil = people_by_given["Emil"]

    parent_edges_to_paul = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == paul.id
    }
    assert emil.id not in parent_edges_to_paul, (
        f"the rejected parent-child edge must not be recorded. "
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )

    assert any("Not linked as parent-child" in note for note in paul.notes), (
        f"the rejected person must carry an explanatory note. {invariants.INV_03.consequence}"
    )

    # The rejected person is never walked further.
    assert not any(g == "Paul" for g, _ in search_calls), (
        f"a rejected person must never be walked further. {invariants.INV_03.consequence}"
    )


# -- INV-02 structural half: an import denylist scoped to the identity ---
# path (D-01, D-02), with its bite proved rather than assumed (D-04).
# Entirely module-private to this file (D-10): nothing goes into
# odessa_tool/invariants.py, and nothing goes into tests/fixtures/ -- a
# committed .py that deliberately imports a banned library reads as wrong
# code someone Mueller later "fix".

# The modules on the identity path, resolved the way tests/conftest.py
# resolves FIXTURES_DIR. Explicit and not derived transitively from
# first-party imports -- the crawl is interconnected enough that a
# transitive closure would sweep in most of the package, which is the
# whole-package denylist D-02/D-03 rejected. Extending the identity path
# must be a visible edit to this list.
_IDENTITY_PATH_MODULES: list[Path] = [
    Path(__file__).parent.parent / "odessa_tool" / "normalization.py",
    Path(__file__).parent.parent / "odessa_tool" / "graph.py",
    # M088/S01 alternate-surname derivation gate (derive_alternate_surname_subjects)
    # compares surnames exact-string only via person_identity_key.
    Path(__file__).parent.parent / "odessa_tool" / "crawl.py",
    # graph.py and crawl.py were split into the modules below. The code that
    # was on the identity path moved with them, so the guard follows it.
    *(
        Path(__file__).parent.parent / "odessa_tool" / f"{name}.py"
        for name in (
            "crawl_cell_resolution",
            "crawl_edge_withholding",
            "crawl_gating",
            "crawl_identity",
            "crawl_register_rows",
            "graph_chronology",
            "graph_families",
            "graph_identity",
            "graph_identity_keys",
            "graph_identity_merge",
            "graph_integrity",
            "graph_reconciliation",
            "graph_records",
            "graph_register_cells",
            "graph_spouse_clusters",
            "graph_vital_agreement",
        )
    ),
]

# The six library names D-02 names as fuzzy/edit-distance matchers.
_DENYLISTED_IMPORTS = {"difflib", "rapidfuzz", "fuzzywuzzy", "Levenshtein", "jellyfish", "phonetics"}

# The three call shapes D-02 names.
_DENYLISTED_CALLS = {"SequenceMatcher", "get_close_matches", "ratio"}


def _find_denylisted_identity_imports(module_path: Path) -> list[str]:
    """Read ``module_path``'s source and walk its AST for an import of, or
    a call into, a fuzzy/edit-distance matching library (INV-02). Returns
    one human-readable finding per hit, or an empty list for a clean
    module -- never raising on a module with no imports at all.

    Deliberately an AST walk, never a regex over the file text (D-03): a
    regex fires on any mention of the banned name, including the comment
    explaining why it is banned, and a guard that trips on its own
    explanation is friction that gets it deleted."""
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(module_path))
    findings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in _DENYLISTED_IMPORTS:
                    findings.append(f"{module_path}: imports denylisted library {alias.name!r}")
        elif isinstance(node, ast.ImportFrom):
            module_name = node.module or ""
            root = module_name.split(".")[0]
            if root in _DENYLISTED_IMPORTS:
                findings.append(f"{module_path}: imports from denylisted library {module_name!r}")
            for alias in node.names:
                if alias.name in _DENYLISTED_CALLS:
                    findings.append(
                        f"{module_path}: imports denylisted call shape {alias.name!r} from {module_name!r}"
                    )
        elif isinstance(node, ast.Call):
            func = node.func
            name = None
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            if name in _DENYLISTED_CALLS:
                findings.append(f"{module_path}: calls denylisted shape {name!r}")
    return findings


def test_inv_02_the_import_denylist_checker_fires_on_a_module_that_violates_it(tmp_path):
    """D-04's permanent proof that the checker bites, with no production
    code mutated: a synthetic module written into pytest's tmp_path,
    never a committed fixture."""
    violating = tmp_path / "violating_module.py"
    violating.write_text(
        "import difflib\n"
        "\n"
        "def fuzzy_match(a, b):\n"
        "    return difflib.SequenceMatcher(None, a, b).ratio()\n",
        encoding="utf-8",
    )
    findings = _find_denylisted_identity_imports(violating)
    assert findings, "a module importing difflib and calling SequenceMatcher/.ratio() must not pass silently"
    assert any("difflib" in finding for finding in findings)

    clean = tmp_path / "clean_module.py"
    clean.write_text("VALUE = 1\n", encoding="utf-8")
    assert _find_denylisted_identity_imports(clean) == [], (
        "a module with no imports at all must return a real empty verdict, not raise"
    )


def test_inv_02_the_identity_path_imports_no_fuzzy_matching_library():
    assert _IDENTITY_PATH_MODULES, (
        f"the identity-path tripwire has nothing to check. {invariants.INV_02.consequence}"
    )
    for module_path in _IDENTITY_PATH_MODULES:
        assert module_path.exists(), (
            f"{module_path} does not exist -- a tripwire pointed at a path that no longer "
            f"exists passes silently and impersonates protection. {invariants.INV_02.consequence}"
        )
    for module_path in _IDENTITY_PATH_MODULES:
        findings = _find_denylisted_identity_imports(module_path)
        assert findings == [], (
            f"{invariants.INV_02.statement} {invariants.INV_02.consequence} Findings: {findings}"
        )


def test_inv_02_the_statement_names_the_structural_merge_that_exists():
    """The statement is the contract a contributor reads, and it names the one
    merge that is not name-keyed by its method -- so the prose and the code
    must agree on that name. This does not inspect the predicate (S02's own
    tests do): it pins only that the named entry point is real and that
    extending the statement did not drop the no-similarity clause."""
    from odessa_tool.graph import PersonGraph

    method_name = "_merge_cross_document_same_rows"
    assert hasattr(PersonGraph, method_name), (
        f"INV-02's statement names {method_name}, which does not exist on PersonGraph. "
        f"{invariants.INV_02.statement}"
    )
    assert method_name in invariants.INV_02.statement, (
        "the statement must name the structural exception's entry point so a reader can find "
        f"the place the invariant is implemented. {invariants.INV_02.statement}"
    )
    for clause in ("edit distance", "similarity", "phonetic"):
        assert clause in invariants.INV_02.statement, (
            f"the structural exception must not weaken the no-similarity clause: "
            f"{clause!r} is gone. {invariants.INV_02.statement}"
        )


# -- INV-02 behavioural half: two same-named people with different ------
# birth data stay two distinct Person nodes (shaped like
# tests/test_crawl_identity_conflict.py, not its data).
#
# Gustav Herzog's grandmother "Amalie Reich" -- born 1882 in Sarata.
_INV02_DOC_B_URL = "https://example.invalid/herzog_family.txt"
_INV02_DOC_B_TEXT = (
    "husband:   Herzog          Gustav           1 Jan 1905 Kulm\n"
    "wife:      Falk          Ida              1 Jan 1907 Kulm\n"
    "father:    Herzog          Adolf            1 Jan 1880 Sarata\n"
    "mother:    Reich           Amalie           1 Jan 1882 Sarata\n"
)
# A completely unrelated "Amalie Reich" -- born 1862 in Glueckstal, wife
# of Ludwig Kessler, with her own child Otto.
_INV02_DOC_A_URL = "https://example.invalid/kessler_family.txt"
_INV02_DOC_A_TEXT = (
    "husband:   Kessler         Ludwig           1 Jan 1858 Kassel\n"
    "wife:      Reich           Amalie           1 Jan 1862 Glueckstal\n"
    "children:                  Otto             1 Jan 1888 Kassel\n"
)


def test_inv_02_two_same_named_people_with_different_birth_data_stay_distinct(monkeypatch):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Gustav", "Herzog"):
            return [SearchHit(document_url=_INV02_DOC_B_URL, snippet=_INV02_DOC_B_TEXT)]
        if (given, surname) == ("Amalie", "Reich"):
            return [SearchHit(document_url=_INV02_DOC_A_URL, snippet=_INV02_DOC_A_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return {_INV02_DOC_A_URL: _INV02_DOC_A_TEXT, _INV02_DOC_B_URL: _INV02_DOC_B_TEXT}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Gustav", surname="Herzog",
        max_tree_search_depth=1, max_requests=50, contact="test@example.invalid",
    )
    logger = logging.getLogger("test_invariants")
    graph = crawl.run_crawl(config, logger)

    reichs = [p for p in graph.people() if p.primary_given == "Amalie" and p.primary_surname == "Reich"]
    assert len(reichs) == 2, (
        f"{invariants.INV_02.statement} {invariants.INV_02.consequence}"
    )

    grandmother = next(p for p in reichs if p.birth_place == "Sarata")
    kessler_wife = next(p for p in reichs if p.birth_place == "Glueckstal")
    assert grandmother.birth_year == "1 Jan 1882"
    assert kessler_wife.birth_year == "1 Jan 1862"

    # Note wording confirmed at odessa_tool/graph.py:291.
    assert any("kept distinct" in note for note in kessler_wife.notes), (
        f"{invariants.INV_02.statement} {invariants.INV_02.consequence}"
    )

    gustav = next(p for p in graph.people() if p.primary_given == "Gustav" and p.primary_surname == "Herzog")
    otto = next(p for p in graph.people() if p.primary_given == "Otto")

    gustavs_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == gustav.id
    }
    ottos_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == otto.id
    }
    assert grandmother.id in gustavs_parents, (
        f"{invariants.INV_02.statement} {invariants.INV_02.consequence}"
    )
    assert kessler_wife.id not in gustavs_parents, (
        "the two Amalies' parent sets must be disjoint, or one has silently absorbed the "
        f"other's family. {invariants.INV_02.consequence}"
    )
    assert kessler_wife.id in ottos_parents
    assert grandmother.id not in ottos_parents, (
        "the two Amalies' parent sets must be disjoint, or one has silently absorbed the "
        f"other's family. {invariants.INV_02.consequence}"
    )


# -- INV-02 behavioural half, the rejoin direction (M004/S02): the same ---
# name-only rule runs both ways on a repeated name, so the rejoin must be
# pinned as INV-02-compliant behaviour, not left an unguarded
# implementation detail. Shaped like the distinct-people guard above, not
# its data: root Bernhard Krieger's grandmother "Amalie Braun" -- born
# 1882 in Sarata -- and an unrelated wife of the same name born 1862 in
# Glueckstal (all SYNTHETIC_POOL names).
_INV02_DOC_KRIEGER_URL = "https://example.invalid/krieger_family.txt"
_INV02_DOC_FISCHER_URL = "https://example.invalid/fischer_family.txt"
_INV02_DOC_REPEAT_URL = "https://example.invalid/fischer_repeat.txt"

_INV02_DOC_KRIEGER_TEXT = (
    "husband:   Krieger         Bernhard         1 Jan 1905 Kulm\n"
    "wife:      Voigt           Ida              1 Jan 1907 Kulm\n"
    "father:    Krieger         Adolf            1 Jan 1880 Sarata\n"
    "mother:    Braun           Amalie           1 Jan 1882 Sarata\n"
)
# The unrelated same-named wife: her birth data conflicts with the
# grandmother's on both fields, so she is split off under the 1862
# identity.
_INV02_DOC_FISCHER_TEXT = (
    "husband:   Fischer         Ludwig           1 Jan 1858 Kassel\n"
    "wife:      Braun           Amalie           1 Jan 1862 Glueckstal\n"
    "children:                  Otto             1 Jan 1888 Kassel\n"
)
# The repeat mention: the SAME 1862 person, stated at a different
# precision (bare year beside the unchanged place) with a marriage remark
# so the rejoining document's fact has a relationship surface. Pre-widening
# this minted a third Amalie Braun fragment node.
_INV02_DOC_REPEAT_TEXT = (
    "husband:   Fischer         Ludwig           1 Jan 1858 Kassel\n"
    "wife:      Braun           Amalie           1862 Glueckstal      m. 20 Apr 1885\n"
)


def test_inv_02_a_differently_stated_repeat_mention_rejoins_the_split_identity(monkeypatch, caplog):
    """The widened statement's rejoin half, end to end through the real
    orchestrator (the same crawl-stub scaffolding as the guard above): a
    repeat mention of a split-off same-named identity, stating the same
    birth data at a different precision, must rejoin that identity --
    exactly two Amalie Braun nodes with the repeat's marriage on the
    rejoined node -- because positive agreement is exact data comparison
    only (same year or same normalized place, conflict-free elsewhere),
    and the validated split it rejoins into stays untouched."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Bernhard", "Krieger"):
            return [SearchHit(document_url=_INV02_DOC_KRIEGER_URL, snippet=_INV02_DOC_KRIEGER_TEXT)]
        if (given, surname) == ("Amalie", "Braun"):
            return [
                SearchHit(document_url=_INV02_DOC_FISCHER_URL, snippet=_INV02_DOC_FISCHER_TEXT),
                SearchHit(document_url=_INV02_DOC_REPEAT_URL, snippet=_INV02_DOC_REPEAT_TEXT),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return {
            _INV02_DOC_KRIEGER_URL: _INV02_DOC_KRIEGER_TEXT,
            _INV02_DOC_FISCHER_URL: _INV02_DOC_FISCHER_TEXT,
            _INV02_DOC_REPEAT_URL: _INV02_DOC_REPEAT_TEXT,
        }.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Bernhard", surname="Krieger",
        max_tree_search_depth=1, max_requests=50, contact="test@example.invalid",
    )
    logger = logging.getLogger("test_invariants")
    with caplog.at_level(logging.INFO):
        graph = crawl.run_crawl(config, logger)

    brauns = [
        p for p in graph.people()
        if p.primary_given == "Amalie" and p.primary_surname == "Braun"
    ]
    assert len(brauns) == 2, (
        "the differently-stated repeat mention must rejoin the split-off 1862 identity "
        "instead of minting a third Amalie Braun fragment node. "
        f"{invariants.INV_02.statement} {invariants.INV_02.consequence}"
    )
    grandmother = next(p for p in brauns if p.birth_place == "Sarata")
    fischer_wife = next(p for p in brauns if p.birth_place == "Glueckstal")

    # The rejoined node holds the split document's full date (first-seen
    # wins; the repeat's bare year adds no precision) and its provenance
    # still cites the document whose value won.
    assert fischer_wife.birth_year == "1 Jan 1862", (
        f"{invariants.INV_02.statement} {invariants.INV_02.consequence}"
    )
    assert fischer_wife.fact_provenance["birth_year"].document_url == _INV02_DOC_FISCHER_URL
    assert any("kept distinct" in note for note in fischer_wife.notes), (
        f"{invariants.INV_02.statement} {invariants.INV_02.consequence}"
    )

    # The rejoining document's marriage attaches to the rejoined node, and
    # there is no third same-named node left to dangle it on.
    ludwig = next(p for p in graph.people() if p.primary_given == "Ludwig")
    repeat_marriage = next(
        row for row in graph.recorded_marriages() if row[2] == "20 Apr 1885"
    )
    assert {repeat_marriage[0], repeat_marriage[1]} == {fischer_wife.id, ludwig.id}, (
        "the repeat mention's relationship must land on the rejoined identity, "
        f"not on a minted fragment. {invariants.INV_02.statement} {invariants.INV_02.consequence}"
    )
    assert repeat_marriage[4]["marriage_year"].document_url == _INV02_DOC_REPEAT_URL

    # The validated split survives untouched: the grandmother's birth data
    # and family, and the 1862 person's own child, are exactly as the
    # splitting document recorded them.
    assert grandmother.birth_year == "1 Jan 1882"
    assert grandmother.fact_provenance["birth_year"].document_url == _INV02_DOC_KRIEGER_URL
    otto = next(p for p in graph.people() if p.primary_given == "Otto")
    bernhard = next(p for p in graph.people() if p.primary_given == "Bernhard")
    ottos_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == otto.id
    }
    bernhards_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == bernhard.id
    }
    assert ottos_parents == {fischer_wife.id, ludwig.id}, (
        f"{invariants.INV_02.statement} {invariants.INV_02.consequence}"
    )
    assert grandmother.id in bernhards_parents and fischer_wife.id not in bernhards_parents

    # The rejoin is countable: the [identity-rejoined] reason code names
    # the person and the canonical variant suffix it rejoined.
    rejoined = [m for m in caplog.messages if "[identity-rejoined]" in m]
    assert rejoined, (
        "a routed rejoin must emit its [identity-rejoined] reason code, or the "
        f"rejoin is not observable from a crawl log. {invariants.INV_02.consequence}"
    )
    assert all("Amalie Braun" in m for m in rejoined)
    assert any(
        "split-off identity suffix "
        f"'{_composite_identity_suffix('1 Jan 1862', 'Glueckstal', None, None)}'"
        in m
        for m in rejoined
    )


# -- INV-04 crawl guard: a real PoliteSession, stubbed one layer below ----
# crawl.* (D-13). No other guard in this file drives a real session --
# every other _run()/fake_* helper above replaces crawl.discover_form /
# crawl.search_all_categories / crawl.fetch_document outright, which never
# touches PoliteSession at all. This guard has to, because it asserts the
# soft-budget *arithmetic*, and the whole point of driving a real session
# is that the request count it asserts against comes from real budget
# accounting, not from a stub's own bookkeeping.

# ODESSA_BASE_URL + tests/fixtures/search_form_page.html's own <form
# action="/cgi-bin/query.cgi">. The transport stub below recognizes this
# one URL by name (alongside ODESSA_SEARCH_PAGE); every other URL falls
# through to the synthetic document text.
_INV04_ACTION_URL = "https://odessa3.org/cgi-bin/query.cgi"

# A minimal family-group sheet (same husband:/wife:/children: shape as
# the INV-01/02/03 scenarios above) naming a spouse and a child, so the
# crawl actually has relatives to discover. Karl Stumpp's own name and
# birth year/place are the long-dead public figure already used as this
# project's standing test subject (README.md, docs/test_subjects.md,
# tests/fixtures/search_results_dt.html); the spouse and child are
# invented.
_INV04_DOC_TEXT = (
    "husband:   Stumpp          Karl              15 Jan 1896 Alexanderhilf\n"
    "wife:      Braun           Sophie             3 Mar 1899 Arzis\n"
    "children:                  Friedrich          9 Jul 1922 Arzis\n"
)


class _Inv04StubResponse:
    """Module-private response stand-in carrying exactly the four
    attributes and the one method site.py reads off a response --
    ``status_code``, ``url``, ``text``, ``headers``, ``raise_for_status()``
    -- modeled on ``odessa_tool.http_client._CachedResponse``'s shape
    (D-13's own transport stub, kept test-local rather than importing
    that private class)."""

    def __init__(self, url: str, text: str, status_code: int = 200) -> None:
        self.status_code = status_code
        self.url = url
        self.text = text
        self.headers: dict[str, str] = {"Content-Type": "text/html"}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error for url: {self.url}")


def _install_inv04_transport_stub(monkeypatch) -> list[dict]:
    """Replace ``requests.Session.get``/``.post`` at the class level, not
    on an instance (D-13): the session under test is constructed inside
    ``crawl.run_crawl`` and never handed to the test, so there is no
    instance to patch directly.

    Dispatches on the requested URL: the search page returns
    ``search_form_page.html``, the form's own action URL returns
    ``search_results_dt.html``, and any other URL (the two document URLs
    that fixture links to) returns the synthetic family-group-sheet text
    above. Both fixtures are read through ``conftest.load_fixture`` (D-14)
    rather than inlined -- they are now load-bearing here as well as in
    ``tests/test_parsing.py``, which nothing else says so.

    Returns the call log the guards read back afterwards: every call this
    stub receives, in order, with its URL and submitted params/data. This
    log is for proving nothing escaped to the network and for reading
    back which search names actually reached the transport -- never the
    source of the request count a guard asserts against; that always
    comes from the real ``PoliteSession.request_count``.
    """
    search_form_html = load_fixture("search_form_page.html")
    search_results_html = load_fixture("search_results_dt.html")
    call_log: list[dict] = []

    def _dispatch(url: str, params: dict | None, data: dict | None) -> _Inv04StubResponse:
        call_log.append({"url": url, "params": dict(params or {}), "data": dict(data or {})})
        if url == ODESSA_SEARCH_PAGE:
            return _Inv04StubResponse(url, search_form_html)
        if url == _INV04_ACTION_URL:
            return _Inv04StubResponse(url, search_results_html)
        return _Inv04StubResponse(url, _INV04_DOC_TEXT)

    def _stub_get(self, url, **kwargs):
        return _dispatch(url, kwargs.get("params"), None)

    def _stub_post(self, url, **kwargs):
        return _dispatch(url, kwargs.get("params"), kwargs.get("data"))

    monkeypatch.setattr(requests.Session, "get", _stub_get)
    monkeypatch.setattr(requests.Session, "post", _stub_post)
    return call_log


def _parse_inv04_form_fixture() -> dict:
    """Independently parse the same committed ``search_form_page.html``
    fixture ``site.discover_form`` reads live, without needing a session
    -- going through a real ``discover_form`` call here would itself cost
    a request and complicate the very budget arithmetic under test.
    Mirrors ``discover_form``'s own field extraction (odessa_tool/site.py)
    exactly, so ``categories_searched`` below is derived from the same
    category map the crawl itself discovered, not a hardcoded guess."""
    soup = BeautifulSoup(load_fixture("search_form_page.html"), "lxml")
    form = soup.find("form")
    query_input = form.find("input", {"type": "text"})
    query_field_name = query_input.get("name", "query") if query_input else "query"
    select_el = form.find("select")
    category_map = {
        opt.get_text(strip=True): opt.get("value", opt.get_text(strip=True))
        for opt in select_el.find_all("option")
    } if select_el else {}
    return {"query_field_name": query_field_name, "category_map": category_map}


def _run_inv04_crawl(monkeypatch, *, max_requests: int, max_docs_per_person: int, max_tree_search_depth: int = 0):
    """Drive a real ``PoliteSession``/``site.discover_form``/
    ``site.search_all_categories``/``site.fetch_document`` through the
    transport stub above, and return what the INV-04 guards need: the
    graph, the real session, the stub's call log, and the config.

    The real session is reached through a ``CrawlState`` -- ``tui.py``'s
    pure observer, the only non-invasive handle on the session
    ``run_crawl`` builds for itself; passing one in changes nothing about
    the crawl. ``categories`` is pinned to a single display name the form
    fixture actually offers ("Bessarabian Collection"), so the bound's
    first argument is a known number rather than an accident of the
    fixture's option list. ``request_delay_seconds`` is 0 because, unlike
    every other guard in this file, this one makes real
    ``PoliteSession._throttle()`` calls, which would otherwise blow the
    suite's sub-second budget. ``use_cache`` is False and ``cache_dir`` is
    None so no test writes into a developer's shared ``.odessa_cache``.
    """
    call_log = _install_inv04_transport_stub(monkeypatch)
    config = CrawlConfig(
        given_name="Karl", surname="Stumpp",
        categories=["Bessarabian Collection"],
        max_tree_search_depth=max_tree_search_depth,
        max_requests=max_requests,
        max_docs_per_person=max_docs_per_person,
        request_delay_seconds=0,
        contact="test@example.invalid",
        use_cache=False, cache_dir=None,
    )
    state = CrawlState()
    logger = logging.getLogger("test_invariants")
    graph = crawl.run_crawl(config, logger, state)
    return graph, state.session, call_log, config


def test_inv_04_the_budget_guard_drives_a_real_session(monkeypatch):
    """Proves the scaffolding itself is real before any bound is asserted
    on it (D-13): a real ``PoliteSession.request_count`` is nonzero, and
    every one of those counted requests went through the stub -- nothing
    escaped to the network -- and the fixtures genuinely parsed into
    people rather than silently yielding nothing."""
    graph, session, call_log, _config = _run_inv04_crawl(
        monkeypatch, max_requests=50, max_docs_per_person=10,
    )

    assert session.request_count > 0, (
        "the guard must drive a real PoliteSession rather than assert on its own stub's arithmetic "
        f"(D-13). {invariants.INV_04.statement}"
    )
    assert len(call_log) == session.request_count, (
        "every request the real session counted must have gone through the transport stub -- a "
        "mismatch means a request escaped to the network."
    )
    assert list(graph.people()), (
        "the fixtures must genuinely parse into people via the real discover_form/search_all_"
        "categories/fetch_document path, not silently yield nothing."
    )


def test_inv_04_the_soft_budget_finishes_the_current_person_within_its_stated_bound(monkeypatch):
    """INV-04 states its bound, not just its shape: this guard sizes the
    scenario so the budget genuinely runs out mid-person (``max_requests``
    is crossed by form discovery plus the first search request), lets the
    real ``PoliteSession``/``crawl.py`` retry play out for real -- never
    simulated by raising ``RequestBudgetExceeded`` from a stub -- and
    asserts the resulting overshoot against
    ``invariants.soft_budget_overshoot``."""
    max_requests = 1
    max_docs_per_person = 2
    graph, session, call_log, config = _run_inv04_crawl(
        monkeypatch, max_requests=max_requests, max_docs_per_person=max_docs_per_person,
        max_tree_search_depth=1,  # relatives get discovered and queued, so "nobody new is
        # started" below is proved against people who WOULD have been searched next, not
        # merely against a depth cap that forbids it regardless of the budget.
    )

    overshoot = session.request_count - config.max_requests
    assert overshoot > 0, (
        f"the run must actually go past its budget, or this guard's ceiling is unreachable and "
        f"passes vacuously. {invariants.INV_04.statement} {invariants.INV_04.consequence}"
    )

    form_info = _parse_inv04_form_fixture()
    categories_searched = len(
        site.select_categories(form_info["category_map"], config.categories, logging.getLogger("test_invariants"))
    )
    bound = invariants.soft_budget_overshoot(categories_searched, config.max_docs_per_person)
    assert overshoot <= bound, (
        f"the overshoot must not exceed soft_budget_overshoot({categories_searched}, "
        f"{config.max_docs_per_person}) = {bound}. {invariants.INV_04.statement} {invariants.INV_04.consequence}"
    )

    # The person being searched was finished, not abandoned: both the
    # spouse and the child named on the (retried, now-real) family sheet
    # are in the graph.
    people_by_given = {p.primary_given: p for p in graph.people()}
    assert "Sophie" in people_by_given, (
        f"the person mid-search must be finished, not abandoned. {invariants.INV_04.statement} "
        f"{invariants.INV_04.consequence}"
    )
    assert "Friedrich" in people_by_given, (
        f"the person mid-search must be finished, not abandoned. {invariants.INV_04.statement} "
        f"{invariants.INV_04.consequence}"
    )

    # No new person was started: only the searched person's own three
    # queries (both exact name orders plus the proximity query) ever
    # reached the transport as a submitted query, even though Sophie and
    # Friedrich were discovered and queued (max_tree_search_
    # depth=1 above) and would have been searched next had the budget not
    # run out first.
    query_field = form_info["query_field_name"]
    submitted_names = {
        entry["params"].get(query_field) for entry in call_log if query_field in entry["params"]
    }
    assert submitted_names == {"Karl Stumpp", "Stumpp Karl", "Karl w/175 Stumpp"}, (
        f"only the searched person's own three queries may reach the transport once the budget "
        f"has run out -- a relative's name here means a new person was started. "
        f"{invariants.INV_04.statement} {invariants.INV_04.consequence}"
    )


# -- INV-05: tracked files and git history carry no real personal data. ----
#
# Unlike INV-01..04's behavioural guards, INV-05's guards are checks over the
# repository itself, and its engine lives in scripts/scan_personal_data.py --
# operator-facing tooling outside the odessa_tool package. The guards load it
# by path so they exercise exactly the module the CLI wraps, with no sys.path
# games and no copy of the logic: scripts/ is not an importable package, and
# making it one just for the tests would move the tool without moving its
# user.


def _load_personal_data_scanner():
    """Load scripts/scan_personal_data.py as a module from its repo path."""
    scanner_path = Path(__file__).parent.parent / "scripts" / "scan_personal_data.py"
    spec = importlib.util.spec_from_file_location("scan_personal_data", scanner_path)
    assert spec is not None and spec.loader is not None, (
        "the INV-05 scanner must be importable from scripts/scan_personal_data.py -- "
        "a moved or renamed script makes every guard below fail to even load. "
        f"{invariants.INV_05.statement}"
    )
    module = importlib.util.module_from_spec(spec)
    # Registered under its spec name before exec: Python 3.12's dataclass
    # machinery resolves cls.__module__ through sys.modules, so an unregistered
    # module breaks the scanner's @dataclass definitions at import time.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


scanner = _load_personal_data_scanner()


def test_inv_05_seeded_row_is_detected(tmp_path):
    """INV-05's detection proof, independent of tree state: a canary row
    seeded into a temp file is flagged, while synthetic-pool and sanctioned
    names are not, and a surname that appears on the watchlist ONLY as a
    bigram component never matches as a bare unigram (the bigram rule that
    keeps common-word surnames like ``Mueller``/``Falk`` from false-positive
    on ordinary prose).

    The seeded watchlist is built here from the scanner's own canary
    constants, so no real identifier is committed in this file: the bigram
    partners are the synthetic canary partner, not real given names. The
    one real token used, ``stumpp``, is this project's sanctioned public
    figure (docs/test_subjects.md) -- seeding it as a unigram proves the
    SANCTIONED_ALLOWLIST suppression mechanically rather than trusting it.
    This guard must stay green before, during and after the fixture
    replacement tasks -- it is the proof the detector bites at all."""
    watchlist = scanner.parse_watchlist(
        f"uni:{scanner.SELF_TEST_CANARY}\n"
        f"bi:{scanner.SELF_TEST_CANARY_PARTNER}|Mueller\n"
        f"bi:{scanner.SELF_TEST_CANARY_PARTNER}|Falk\n"
        f"uni:stumpp\n"
    )

    # Every literal below is deliberately NOT in the audit's two row shapes
    # (no comma-pair, no sheet label) AND must form no watchlisted pair: this
    # test proves the WATCHLIST half, and its fixtures live in this committed
    # file -- an audit-shaped or watchlisted-pair literal here would either
    # count the detection proof's own pool-external literals as audit findings
    # forever (a self-referential trap for the replacement task) or re-commit
    # a real two-token identifier the history rewrite removes. The scanner's
    # own --self-test covers the comma-separated register-row forms.

    # The seeded row: a pool-external surname must be flagged.
    seeded = tmp_path / "seeded_row.txt"
    seeded.write_text(
        f"{scanner.SELF_TEST_CANARY.capitalize()} Jakob  3 Jan 1901\n",
        encoding="utf-8",
    )
    seeded_hits = scanner.scan_file(seeded, watchlist)
    assert seeded_hits, (
        "a pool-external surname seeded into a tracked-shaped row must be detected -- "
        "a scanner that stays silent here is no guard at all. "
        f"{invariants.INV_05.statement} {invariants.INV_05.consequence}"
    )
    assert any(
        hit.token_class == "uni" and fold_eq(hit.display, scanner.SELF_TEST_CANARY)
        for hit in seeded_hits
    ), (
        "the seeded canary surname must surface as a unigram hit. "
        f"{invariants.INV_05.statement}"
    )

    # The bigram rule's positive half: the partner token adjacent to a
    # watchlisted bigram component does fire.
    bigram = tmp_path / "bigram_row.txt"
    bigram.write_text(
        f"{scanner.SELF_TEST_CANARY_PARTNER.capitalize()} Mueller  12 Mai 1904\n",
        encoding="utf-8",
    )
    bigram_hits = scanner.scan_file(bigram, watchlist)
    assert any(hit.token_class == "bi" for hit in bigram_hits), (
        "an adjacent partner|Mueller pair must fire as a bigram -- otherwise the "
        "negatives below could pass because the watchlist was dead, not because "
        f"the bigram rule held. {invariants.INV_05.statement}"
    )

    # The negative half, in one file: bare ``Mueller``/``Falk`` never match as
    # unigrams (they are bigram-only here), a pool name is not flagged, and a
    # sanctioned name that IS watchlisted is still suppressed.
    clean = tmp_path / "clean_rows.txt"
    clean.write_text(
        "Mueller  23 Jun 1879\n"
        "Falk Anna  1 Jan 1900\n"
        "Mueller verify the export\n"
        "Mustermann Karl  4 Jan 1900\n"
        "Stumpp Karl  15 Jan 1896\n",
        encoding="utf-8",
    )
    assert scanner.scan_file(clean, watchlist) == [], (
        "bare Mueller/Falk unigrams must not match (bigram rule), synthetic-pool names "
        "must not be flagged, and a watchlisted sanctioned name must be suppressed -- "
        "any hit here is a false positive that would flood every scan. "
        f"{invariants.INV_05.statement}"
    )


def fold_eq(display: str, token: str) -> bool:
    """Compare a Hit's display token to a constant after the scanner's fold."""
    return scanner.fold(display) == scanner.fold(token)


def test_inv_05_no_real_personal_data_in_tracked_files():
    """The watchlist-driven half: every tracked file (minus the scanner's
    documented vendored-content exclusions) must scan clean.

    The watchlist is deliberately UNCOMMITTED operator state (a recorded
    decision): it carries the real identifiers this invariant exists to keep
    out, so committing it would defeat itself. It lives at the repository root
    as ``personal_data_watchlist.txt`` and is explicitly gitignored. The guard
    therefore reads the watchlist only when present -- on a fresh clone it
    skips loudly rather than passing silently, and on the machine that owns the
    watchlist its absence is the failure signal.
    It never reads GSD planning artifacts and works on any fresh clone.

    What a red here has meant, and what it means now. The pre-remediation
    tree carried the real rows the census in docs/open_tasks.md section 10
    (D-17) documents; M001/S01 replaced them with synthetic fixtures of the
    same shape; four later commits reintroduced two identifiers; M058/S02
    re-remediated the tracked tree, so ``--tree`` exits 0 in this checkout.
    The remaining red is history only: the reachable-blob hits that
    ``--history`` reports are parked as M059, and the underscore-joined
    shape the word-boundary watchlist match cannot see stays a recorded
    scanner gap (docs/open_tasks.md section 10), not a green claim. Do not
    weaken this guard in either case -- replace the rows; never edit the
    watchlist to hide a hit."""
    watchlist = scanner.load_watchlist()
    if watchlist is None or watchlist.is_empty:
        pytest.skip(
            "LOUD: no personal-data watchlist found at "
            f"{scanner.DEFAULT_WATCHLIST} -- INV-05's watchlist scan cannot run "
            "without operator state. Expected on fresh clones (the watchlist is "
            "deliberately uncommitted); on the machine that generated the "
            "watchlist this skip is the failure signal. The always-on half of "
            "INV-05 (fixture-shape audit) still runs in that state."
        )
    hits = scanner.scan_tree(watchlist)
    assert not hits, (
        f"{invariants.INV_05.statement} {invariants.INV_05.consequence} "
        f"{len(hits)} watchlist hit(s) across {len({hit.source for hit in hits})} "
        "tracked file(s) -- run `python scripts/scan_personal_data.py --tree` for "
        "the file:line inventory (stdout is never committed)."
    )


def test_inv_05_operator_watchlist_is_rooted_and_gitignored():
    """The operator watchlist's path contract: the repository root, explicitly
    gitignored.

    The file itself is uncommitted operator state, so this guard asserts the
    *path* and the *ignore rule*, never the names inside. The root location is
    what lets the scanner default, the pre-commit hook and the operator find
    the same file; the explicit .gitignore rule is what protects it now that it
    no longer sits under the already-ignored ``.gsd/`` directory.
    """
    assert scanner.DEFAULT_WATCHLIST == Path("personal_data_watchlist.txt"), (
        "the operator watchlist must default to the repository root; a stale "
        ".gsd path would make the pre-commit gate and the scanner disagree. "
        f"{invariants.INV_05.statement}"
    )
    if shutil.which("git") is None:
        pytest.skip("git not available -- cannot run git check-ignore")
    repo_root = Path(__file__).parent.parent
    gitignore = (repo_root / ".gitignore").read_text(encoding="utf-8")
    assert "/personal_data_watchlist.txt" in gitignore, (
        "the tracked .gitignore must carry the explicit root watchlist rule; "
        "relying on the .gsd/ directory rule would leave the moved file exposed. "
        f"{invariants.INV_05.statement}"
    )
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", "personal_data_watchlist.txt"],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    assert ignored.returncode == 0, (
        "personal_data_watchlist.txt must be ignored at the repository root; "
        "the explicit .gitignore rule is the protection, not the .gsd/ "
        f"directory. {invariants.INV_05.statement}"
    )


def test_inv_05_personal_relatives_list_is_rooted_and_gitignored():
    """The generated exact-name list's path and ignore rule.

    The list itself is uncommitted operator state produced by
    ``scripts/generate_relative_names.py``; this guard asserts only the path
    contract and the explicit ignore rule, never the names inside.
    """
    assert scanner.DEFAULT_RELATIVES == Path("personal_relatives.txt"), (
        "the exact-name relatives list must default to the repository root; "
        f"{invariants.INV_05.statement}"
    )
    if shutil.which("git") is None:
        pytest.skip("git not available -- cannot run git check-ignore")
    repo_root = Path(__file__).parent.parent
    gitignore = (repo_root / ".gitignore").read_text(encoding="utf-8")
    assert "/personal_relatives.txt" in gitignore, (
        "the tracked .gitignore must carry the explicit exact-name list rule. "
        f"{invariants.INV_05.statement}"
    )
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", "personal_relatives.txt"],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    assert ignored.returncode == 0, (
        "personal_relatives.txt must be ignored at the repository root. "
        f"{invariants.INV_05.statement}"
    )


def test_inv_05_no_personal_relatives_in_tracked_files():
    """The generated exact-name gate over the tracked tree.

    The list is deliberately uncommitted operator state; a fresh clone has no
    copy and this guard loud-skips. On the machine that owns the review export,
    generate it with ``scripts/generate_relative_names.py``. The gate matches
    multi-token names only and suppresses committed synthetic/sanctioned names,
    so a hit here is a real pool-external relative name in the tracked tree.
    """
    if not scanner.DEFAULT_RELATIVES.exists():
        pytest.skip(
            "LOUD: no personal-relatives list found at "
            f"{scanner.DEFAULT_RELATIVES} -- generate it from the operator "
            "review export with `python scripts/generate_relative_names.py "
            "--review odessa_results/<subject>_review.json`. Expected on a "
            "fresh clone; on the machine that owns the export this skip is "
            "the failure signal."
        )
    hits = scanner.scan_names(
        scanner.DEFAULT_RELATIVES,
        scope="tree",
        full_names_only=True,
        suppress_committed_lexicon=True,
    )
    assert not hits, (
        f"{len(hits)} exact personal-relative name hit(s) across "
        f"{len({hit.source for hit in hits})} tracked file(s) -- replace the "
        f"row(s); never commit them. {invariants.INV_05.statement} "
        f"{invariants.INV_05.consequence}"
    )


def test_inv_05_pre_commit_hook_blocks_a_seeded_violation(tmp_path):
    """The tracked pre-commit hook is the before-commit half of INV-05.

    Three properties, all driven through subprocess (the hook is a shell
    script, not importable): the tracked file exists and calls the scanner;
    without a watchlist it skips loudly and exits 0 (fresh clones must not be
    blocked); and in a temp git repo carrying a copied watchlist plus a
    seeded watchlisted row it exits non-zero and prints the do-not-weaken
    remedy. The seeded identifier is the scanner's synthetic canary, so this
    test never commits or prints a real identifier.
    """
    repo_root = Path(__file__).parent.parent
    hook = repo_root / ".githooks" / "pre-commit"
    assert hook.is_file(), (
        "the tracked pre-commit hook must live at .githooks/pre-commit -- "
        "without it INV-05 only fires after the bad commit exists. "
        f"{invariants.INV_05.statement}"
    )
    hook_text = hook.read_text(encoding="utf-8")
    assert hook_text.startswith("#!/bin/sh"), (
        ".githooks/pre-commit must be a POSIX sh script; git runs it directly. "
        f"{invariants.INV_05.statement}"
    )
    assert hook.stat().st_mode & 0o111, (
        ".githooks/pre-commit must be executable -- an unexecutable hook is "
        "silently ignored by git. "
        f"{invariants.INV_05.statement}"
    )
    assert "scripts/scan_personal_data.py" in hook_text and "--tree" in hook_text, (
        "the hook must invoke the tree scan; a hook that does not call the "
        "scanner is decoration, not a gate. "
        f"{invariants.INV_05.statement}"
    )
    assert "personal_data_watchlist.txt" in hook_text, (
        "the hook must name the uncommitted watchlist path so its skip is "
        "explicit rather than silent. "
        f"{invariants.INV_05.statement}"
    )

    env = os.environ.copy()
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    env["GIT_CEILING_DIRECTORIES"] = str(tmp_path)

    # (b) No watchlist: loud skip, exit 0.
    bare = tmp_path / "no_watchlist"
    bare.mkdir()
    skipped = subprocess.run(
        [str(hook)], cwd=bare, env=env, capture_output=True, text=True
    )
    assert skipped.returncode == 0, (
        "a fresh clone has no uncommitted watchlist and must not be blocked; "
        f"the hook exited {skipped.returncode}. {invariants.INV_05.statement}"
    )
    assert "SKIPPED" in skipped.stderr and "personal_data_watchlist.txt" in skipped.stderr, (
        "the skip must be loud and name the missing watchlist path -- a silent "
        "pass would be a false sense of security. "
        f"{invariants.INV_05.statement}"
    )

    # (c) Temp git repo, copied watchlist, one seeded watchlisted row.
    seeded_repo = tmp_path / "seeded_repo"
    seeded_repo.mkdir()
    subprocess.run(["git", "init", "-q", str(seeded_repo)], check=True)
    copied = ""
    if scanner.DEFAULT_WATCHLIST.exists():
        copied = scanner.DEFAULT_WATCHLIST.read_text(encoding="utf-8")
        if copied and not copied.endswith("\n"):
            # The operator watchlist may lack a trailing newline; appending
            # without this guard would glue the canary onto its last line.
            copied += "\n"
    (seeded_repo / scanner.DEFAULT_WATCHLIST.name).write_text(
        copied + f"uni:{scanner.SELF_TEST_CANARY}\n", encoding="utf-8"
    )
    seeded_row = seeded_repo / "seeded_rows.txt"
    seeded_row.write_text(
        f"{scanner.SELF_TEST_CANARY.capitalize()} Jakob  3 Jan 1901\n",
        encoding="utf-8",
    )
    subprocess.run(
        ["git", "-C", str(seeded_repo), "add", seeded_row.name], check=True
    )

    blocked = subprocess.run(
        [str(hook)], cwd=seeded_repo, env=env, capture_output=True, text=True
    )
    assert blocked.returncode != 0, (
        "a watchlisted row in the tracked tree must be refused before the "
        "commit exists -- the hook exited 0 instead. "
        f"{invariants.INV_05.statement}"
    )
    assert "do not weaken the guard" in blocked.stderr, (
        "the refusal must print the remedy (replace the rows; history is not "
        "cleaned) so the next reader does not weaken the guard. "
        f"{invariants.INV_05.statement}"
    )
    assert scanner.SELF_TEST_CANARY in blocked.stdout + blocked.stderr, (
        "the blocking scan must name the seed it found (the synthetic canary); "
        "a non-zero exit with no hit line would mask a different failure. "
        f"{invariants.INV_05.statement}"
    )


def test_inv_05_verdict_store_is_gitignored():
    """The _review_verdicts.jsonl sidecar must be gitignored regardless of
    where the output directory is -- both the default odessa_results/ location
    and an arbitrary path outside it.

    Skips gracefully when git is unavailable (mirrors the existing INV-05
    guards' style)."""
    if shutil.which("git") is None:
        pytest.skip("git not available -- cannot run git check-ignore")

    repo_root = Path(__file__).parent.parent

    # Standard location, covered by `odessa_results/` catch-all.
    standard = "odessa_results/X_review_verdicts.jsonl"
    result_standard = subprocess.run(
        ["git", "check-ignore", "-q", standard],
        cwd=repo_root,
        capture_output=True,
    )
    assert result_standard.returncode == 0, (
        f"{standard!r} is NOT gitignored -- the verdict store in odessa_results/ "
        "would be committed, violating INV-05"
    )

    # Arbitrary location covered by the explicit `*_review_verdicts.jsonl` line.
    elsewhere = "some_other_dir/family_review_verdicts.jsonl"
    result_elsewhere = subprocess.run(
        ["git", "check-ignore", "-q", elsewhere],
        cwd=repo_root,
        capture_output=True,
    )
    assert result_elsewhere.returncode == 0, (
        f"{elsewhere!r} is NOT gitignored -- a verdict store outside odessa_results/ "
        "would be committed when --output-dir points elsewhere, violating INV-05"
    )


def test_inv_05_fixture_names_come_from_the_synthetic_pool():
    """The always-on, machine-independent half: every name in INV-05's two
    row shapes (sheet label rows, register ``SURNAME, Given`` pairs) across
    tests/*.py and tests/fixtures/** must come from the committed lexicon
    (SYNTHETIC_POOL | SANCTIONED_ALLOWLIST).

    Unlike the watchlist scan this guard needs no operator state, so it
    bites on every clone. Its red set was the full row-name inventory
    awaiting replacement or a conscious pool extension; M058/S02 replaced
    those rows, so the audit is pool-clean here -- run
    `python scripts/scan_personal_data.py --audit` for the file:line
    inventory. Pool-clean is a result to keep, not licence to loosen the
    pool: the next real name that slips in must still fail. The scanner's
    underscore-joined blind spot (docs/open_tasks.md section 10) is a
    documented gap this always-on half does not close either."""
    findings = scanner.audit_names()
    assert not findings, (
        f"{invariants.INV_05.statement} {invariants.INV_05.consequence} "
        f"{len(findings)} row-shaped name(s) outside the committed lexicon across "
        f"{len({finding.source for finding in findings})} file(s) -- replace the "
        "rows with synthetic fixtures of the same shape or consciously extend "
        "SYNTHETIC_POOL; `python scripts/scan_personal_data.py --audit` lists "
        "the file:line inventory."
    )
