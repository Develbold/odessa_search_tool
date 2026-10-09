"""Proof that the subject-independent half of per-document parsing runs
once per document text, not once per subject who reads it.

``registers._parse_rows`` and ``extraction._segment_family_group_sheets``
are both keyed on the document text itself, never the document URL
(D-01): the same URL can carry a ~1500-char snippet at one point in a
crawl and the full document at another (``crawl.py:123``, whenever the
per-person ``max_docs_per_person`` cap stopped the fetch before this URL
was reached), so a URL-keyed memo would risk serving a snippet-derived
parse to a later subject holding the full text, or the reverse -- wrong
output, not a cache miss. Every subject still gets its own subject-
relative reading of whatever the memo hands back;
``tests/test_crawl_document_reuse.py`` is the guard proving that half
never breaks.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl, extraction, registers
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit
from odessa_tool.tui import CrawlState

# A register document -- fixed-width columns, not labelled family-sheet
# rows -- built from the literal already in tests/test_registers.py
# (`_DOC`), so `_parse_rows` finds a real header and returns real rows.
_REGISTER_URL = "https://example.invalid/register-memo.txt"
_REGISTER_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia              20 Oct 1904 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Pauline            25 Oct 1909 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109
Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8
Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14
"""
_REGISTER_SNIPPET = _REGISTER_DOC.splitlines()[2] + "\n"  # header line alone


def _run_register_crawl(monkeypatch, state: CrawlState | None = None):
    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})
    monkeypatch.setattr(
        crawl, "search_all_categories",
        lambda session, fc, given, surname, logger, vf, mh, state=None: [
            SearchHit(document_url=_REGISTER_URL, snippet=_REGISTER_SNIPPET)
        ],
    )
    monkeypatch.setattr(crawl, "fetch_document", lambda session, url, logger: _REGISTER_DOC)
    config = CrawlConfig(
        given_name="Lydia", surname="Steinmark",
        max_tree_search_depth=3, max_requests=100, contact="test@example.invalid",
        use_cache=False, cache_dir=None,
    )
    return crawl.run_crawl(config, logging.getLogger("test_memoization"), state)


# -- registers._parse_rows -----------------------------------------------


def test_parse_rows_is_memoized_on_the_same_string_object():
    a = registers._parse_rows(_REGISTER_DOC)
    b = registers._parse_rows(_REGISTER_DOC)
    assert a is b, "every subject must see the identical rows in the identical order"
    info = registers._parse_rows.cache_info()
    assert info.misses == 1 and info.hits == 1, info


def test_parse_rows_shares_one_entry_for_byte_equal_distinct_strings():
    # A distinct string object with the same content -- not the object
    # crawl.document_texts would hand back, but content-equal -- must
    # still be one memo entry: the memo keys on equality, not identity.
    duplicate = "".join(list(_REGISTER_DOC))
    assert duplicate == _REGISTER_DOC and duplicate is not _REGISTER_DOC
    registers._parse_rows(_REGISTER_DOC)
    registers._parse_rows(duplicate)
    info = registers._parse_rows.cache_info()
    assert info.misses == 1, info


def test_parse_rows_of_empty_text_is_one_ordinary_memo_entry():
    assert registers._parse_rows("") == []
    info = registers._parse_rows.cache_info()
    assert info.misses == 1, info


def test_parse_rows_keys_a_snippet_and_the_full_document_separately():
    # crawl.py:123 can pass hit.snippet instead of the full document for
    # the same URL, whenever max_docs_per_person stopped the fetch
    # (D-01) -- the snippet must never share a memo entry with the full
    # text.
    registers._parse_rows(_REGISTER_SNIPPET)
    registers._parse_rows(_REGISTER_DOC)
    info = registers._parse_rows.cache_info()
    assert info.misses == 2, info


def test_every_test_starts_with_an_empty_parse_rows_memo():
    info = registers._parse_rows.cache_info()
    assert info.hits == 0 and info.misses == 0, info


def test_a_register_document_read_by_n_subjects_is_parsed_once(monkeypatch):
    state = CrawlState()
    graph = _run_register_crawl(monkeypatch, state)

    names = {p.display_name() for p in graph.people()}
    assert "Sterbweiderich Steinmark" in names, "the father must still be found from the register row"
    assert "Christiana Quellenfeld" in names, "the mother must still be found from the register row"

    info = registers._parse_rows.cache_info()
    assert info.misses == 1, info
    # T03: the record-context builder now feeds the register rows into its
    # document-level map by re-reading the SAME cached parse. Its body runs
    # exactly once per document (the context memo) -- that first body call
    # takes the one miss -- and every subject's register_candidates call is
    # a hit: n visits, n hits, one miss, still parsed once per document.
    assert info.hits == len(state.visited), info


# -- extraction._segment_family_group_sheets ------------------------------

# A family-group-sheet document -- two families on one page -- built from
# the literal already in tests/test_crawl_document_reuse.py
# (`_DOC`/`_SNIPPET`), so `_segment_family_group_sheets` finds real
# blocks.
_SHEET_URL = "https://example.invalid/leipzig-memo.txt"
_SHEET_DOC = (
    "husband:   Ahrensfeld          Johann            24 Feb 1898 Leipzig\n"
    "wife:      Steinmark        Magdalena         25 Dec 1894 Sterbweideenstal\n"
    "father:    Ahrensfeld          Adam               7 Dec 1870 Leipzig\n"
    "mother:    Woltdammholz       Maria              8 Jun 1875 Kulm\n"
    "\n"
    "husband:   Ahrensfeld          Daniel            14 Dec 1909 Leipzig    m. 12 Nov 1933 in Leipzig\n"
    "wife:      Quirlbach            Maria             23 May 1909 Leipzig\n"
    "children:                  Arnold            23 Apr 1935 Leipzig\n"
    "father:    Ahrensfeld          Adam               7 Dec 1870 Leipzig\n"
    "mother:    Woltdammholz       Maria              8 Jun 1875 Kulm\n"
)
_SHEET_SNIPPET = "father:    Ahrensfeld          Adam               7 Dec 1870 Leipzig\n"


def _run_sheet_crawl(monkeypatch, state: CrawlState | None = None):
    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})
    monkeypatch.setattr(
        crawl, "search_all_categories",
        lambda session, fc, given, surname, logger, vf, mh, state=None: [
            SearchHit(document_url=_SHEET_URL, snippet=_SHEET_SNIPPET)
        ],
    )
    monkeypatch.setattr(crawl, "fetch_document", lambda session, url, logger: _SHEET_DOC)
    config = CrawlConfig(
        given_name="Johann", surname="Ahrensfeld",
        max_tree_search_depth=3, max_requests=100, contact="test@example.invalid",
        use_cache=False, cache_dir=None,
    )
    return crawl.run_crawl(config, logging.getLogger("test_memoization"), state)


def test_segment_family_group_sheets_is_memoized_on_the_same_string_object():
    a = extraction._segment_family_group_sheets(_SHEET_DOC)
    b = extraction._segment_family_group_sheets(_SHEET_DOC)
    assert a is b, "every subject must see the identical blocks in the identical order"
    info = extraction._segment_family_group_sheets.cache_info()
    assert info.misses == 1 and info.hits == 1, info


def test_segment_family_group_sheets_shares_one_entry_for_byte_equal_distinct_strings():
    duplicate = "".join(list(_SHEET_DOC))
    assert duplicate == _SHEET_DOC and duplicate is not _SHEET_DOC
    extraction._segment_family_group_sheets(_SHEET_DOC)
    extraction._segment_family_group_sheets(duplicate)
    info = extraction._segment_family_group_sheets.cache_info()
    assert info.misses == 1, info


def test_segment_family_group_sheets_of_empty_text_is_one_ordinary_memo_entry():
    assert extraction._segment_family_group_sheets("") == []
    info = extraction._segment_family_group_sheets.cache_info()
    assert info.misses == 1, info


def test_segment_family_group_sheets_keys_a_snippet_and_the_full_document_separately():
    extraction._segment_family_group_sheets(_SHEET_SNIPPET)
    extraction._segment_family_group_sheets(_SHEET_DOC)
    info = extraction._segment_family_group_sheets.cache_info()
    assert info.misses == 2, info


def test_every_test_starts_with_an_empty_segment_family_group_sheets_memo():
    info = extraction._segment_family_group_sheets.cache_info()
    assert info.hits == 0 and info.misses == 0, info


def test_a_family_sheet_document_read_by_n_subjects_is_parsed_once(monkeypatch):
    state = CrawlState()
    graph = _run_sheet_crawl(monkeypatch, state)

    names = {p.display_name() for p in graph.people()}
    assert "Daniel Ahrensfeld" in names, "the second sheet's husband was never created"
    assert "Arnold Ahrensfeld" in names, "and neither were his children"

    info = extraction._segment_family_group_sheets.cache_info()
    assert info.misses == 1, info
    # D074: the record-context builder consumes the SAME cached segment
    # parse (never re-parses), which adds exactly one extra hit on the
    # first read -- the visit that built the context memo while the
    # segment memo was still cold for this document.
    assert info.hits == len(state.visited), info
    # And the context memo itself is parsed once and hit by every
    # subsequent subject, the same per-document memo shape.
    ctx_info = extraction._record_context_birth_data.cache_info()
    assert ctx_info.misses == 1, ctx_info
    assert ctx_info.hits == len(state.visited) - 1, ctx_info
