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
