"""Proof that the subject-independent half of per-document parsing runs
once per document text, not once per subject who reads it.

``registers._parse_rows``, ``registers._refusal_reason``, the T04 shared
``registers._identity_index`` and
``extraction._segment_family_group_sheets`` are all keyed on the document
text itself, never the document URL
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

import dataclasses
import logging

from odessa_tool import crawl, extraction, parsing, registers
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit
from odessa_tool.normalization import PersonKey, normalize_name
from odessa_tool.parsing import split_paragraphs
from odessa_tool.tui import CrawlState
from tests.fixtures.register_refusal_classes import (
    COMBINED_FATHER_MOTHER_DOC,
    TOO_FEW_DATA_ROWS_DOC,
)

# A register document -- fixed-width columns, not labelled family-sheet
# rows -- built from the literal already in tests/test_registers.py
# (`_DOC`), so `_parse_rows` finds a real header and returns real rows.
_REGISTER_URL = "https://example.invalid/register-memo.txt"
_REGISTER_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia              20 Oct 1904 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Pauline            25 Oct 1909 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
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
    assert "Friedrich Steinmark" in names, "the father must still be found from the register row"
    assert "Christiana Quellenfeld" in names, "the mother must still be found from the register row"

    info = registers._parse_rows.cache_info()
    assert info.misses == 1, info
    # T03: the record-context builder now feeds the register rows into its
    # document-level map by re-reading the SAME cached parse -- its body
    # runs exactly once per document (the context memo), so that first
    # body call takes one hit. T04 adds exactly ONE more hit per document:
    # the shared identity index's cold build re-reads the same cached
    # parse (a memo hit, not a re-parse) before grouping the rows. Every
    # subject's register_candidates call is also a hit: one parse per
    # document, one extra cached parse re-read for the identity index,
    # never a per-subject re-derivation of anything.
    #
    # M053/S03 T02 adds TWO more document-level hits, both memoized per
    # document and neither per subject: the per-name stated-event map
    # (``_stated_child_birth_data``) and the per-pair scoping places
    # (``_pair_scope_places``) each re-read the same cached parse once.
    # The crawl reads record context twice per subject (once in the
    # extraction seam, once in the conflict/route gate), and the second
    # read is a context-memo hit that re-reads the parse -- so the
    # constant is the per-subject extraction hit above, one hit for the
    # context body, one for the identity index, and one each for the two
    # S03/T02 maps.
    assert info.hits == len(state.visited) + 3, info


# -- registers._identity_index (M011/S02 T04: the shared identity map) ----

# A register with the same name on TWO rows, in a fixed document order and
# deliberately NOT adjacent -- the first-encounter row-order pin the shared
# index's group-by must preserve (synthetic names on the geometry
# tests/test_memoization.py's _REGISTER_DOC literal already documents; the
# two Lydias differ in birth year, so the rows are two people, separable).
_ROW_ORDER_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia              20 Oct 1904 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Pauline            25 Oct 1909 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109
Steinmark, Lydia              14 Jun 1916 Neu Arcis     Peter           Ehrenfels, Justine       2766534/1 14
Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8
Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14
"""


def test_identity_index_is_memoized_on_the_same_string_object():
    a = registers._identity_index(_REGISTER_DOC)
    b = registers._identity_index(_REGISTER_DOC)
    assert a is b, "every subject must see the identical identity map in the identical order"
    info = registers._identity_index.cache_info()
    assert info.misses == 1 and info.hits == 1, info

    # The battery's own shape: one key per parsed row's _identity (this
    # doc's six rows hold six distinct identities), values are tuples of
    # the memoized _Row objects themselves -- the same objects the parse
    # memo handed to every subject, in first-encounter row order.
    rows = registers._parse_rows(_REGISTER_DOC)
    assert set(a) == {registers._identity(r.given, r.surname) for r in rows}
    assert all(isinstance(key, PersonKey) for key in a), a
    lydia = a.get(registers._identity("Lydia", "Steinmark"), ())
    assert len(lydia) == 1 and lydia[0] is rows[0], (lydia, rows[:1])


def test_identity_index_shares_one_entry_for_byte_equal_distinct_strings():
    # A distinct string object with the same content -- not the object
    # crawl.document_texts would hand back, but content-equal -- must
    # still be one memo entry: the memo keys on equality, not identity.
    duplicate = "".join(list(_REGISTER_DOC))
    assert duplicate == _REGISTER_DOC and duplicate is not _REGISTER_DOC
    registers._identity_index(_REGISTER_DOC)
    registers._identity_index(duplicate)
    info = registers._identity_index.cache_info()
    assert info.misses == 1, info


def test_identity_index_of_empty_text_is_one_ordinary_memo_entry():
    # Empty rows -> empty mapping, as an ordinary (key, value) memo entry.
    assert registers._identity_index("") == {}
    info = registers._identity_index.cache_info()
    assert info.misses == 1, info


def test_identity_index_keys_a_snippet_and_the_full_document_separately():
    # crawl.py:123 can pass hit.snippet instead of the full document for
    # the same URL, whenever max_docs_per_person stopped the fetch (D-01)
    # -- a snippet's identity map must never share a memo entry with the
    # full text's: the header-only snippet parses to no rows (it holds no
    # event kind), so an empty map, while the full document yields the
    # row map. A URL key would serve the full document's rows to this
    # snippet's reader -- the wrong-rows aliasing D-01 exists to make a
    # miss.
    registers._identity_index(_REGISTER_SNIPPET)
    registers._identity_index(_REGISTER_DOC)
    snippet_index = registers._identity_index(_REGISTER_SNIPPET)
    assert snippet_index == {}, snippet_index
    assert set(registers._identity_index(_REGISTER_DOC)), "the full document must group real rows"
    info = registers._identity_index.cache_info()
    assert info.misses == 2, info


def test_every_test_starts_with_an_empty_identity_index_memo():
    info = registers._identity_index.cache_info()
    assert info.hits == 0 and info.misses == 0, info


def test_a_register_document_read_by_n_subjects_is_identity_scanned_once(monkeypatch):
    """The T04 win, pinned at the seam the measure script counts: N
    subjects through the real ``extract_relatives`` cost ONE per-row
    identity pass (the shared index's cold build, on subject 1) plus one
    want lookup per subject -- NOT the per-subject row re-scan (rows x
    (1 + subjects), the pre-T04 shape this replaces). R083 adds a second,
    equally-memoized identity pass over the register's parent cells (the
    sibling/spouse ``_relationship_index``), which is also built once per
    document, never once per subject."""
    real_identity = registers._identity
    calls: list[tuple[str, str]] = []

    def _counting_identity(given, surname):
        calls.append((given, surname))
        return real_identity(given, surname)

    monkeypatch.setattr(registers, "_identity", _counting_identity)

    subjects = (("Lydia", "Steinmark"), ("Magdalena", "Steinmark"), ("Karl", "Stumpp"))
    results = [
        extraction.extract_relatives(_REGISTER_DOC, given, surname, _REGISTER_URL)
        for given, surname in subjects
    ]
    assert results[0].person_facts, "the matching subject's extraction must really run"
    assert any(f.raw_name == "Magdalene Steinmark" for f in results[1].person_facts), (
        "the variant-spelled subject must still match through the shared index"
    )
    assert not results[2].person_facts, "an absent subject matches nothing (the empty lookup is a miss, not an error)"

    rows = registers._parse_rows(_REGISTER_DOC)  # memo hit -- no identity calls
    # R083: the sibling/spouse index resolves the father and mother identity
    # of every row that names both -- two _identity calls per such row, once
    # per document (memoized), never once per subject.
    parent_calls = sum(2 for r in rows if r.father_name() and r.mother_name())
    assert len(calls) == len(rows) + parent_calls + len(subjects), (
        f"one per-row identity pass + one per-parent-cell pass per document "
        f"plus one want lookup per subject expected, got {len(calls)} calls for "
        f"{len(rows)} rows, {parent_calls} parent-cell identities and {len(subjects)} "
        f"subjects (pre-T04 shape: rows x (1 + subjects) = "
        f"{len(rows) * (1 + len(subjects))})"
    )
    # And the row pass really is the cold build on subject 1: subject 1's
    # want lookup first, then all rows in document order, then the
    # parent-cell pass, then each later subject's want lookup only.
    assert calls[0] == subjects[0], calls
    assert calls[1:1 + len(rows)] == [(r.given, r.surname) for r in rows], calls
    assert calls[-(len(subjects) - 1):] == list(subjects[1:]), calls

    info = registers._identity_index.cache_info()
    # misses==1 (one cold build); hits is 2 (the two later subjects' direct
    # lookups) + 1 (``_relationship_index``'s own cold build reads the
    # already-built index once more) + 1 (M053/S03 T02's ``_fusing_pairs``
    # probe, which reads the index instead of re-normalizing rows) + 1
    # (M094/S02 T03's ``_row_name_groups`` reverse map, which reads the index
    # once per document instead of re-resolving each row's identity) = 5.
    # The conftest memo fixture clears that reverse map too, so the count is
    # cold-start determinism, not run order.
    assert info.misses == 1 and info.hits == 5, info
    rel_info = registers._relationship_index.cache_info()
    # S06: the absent name-row subject also reaches the spouse lookup, so
    # the shared relationship memo now serves BOTH later subjects.
    assert rel_info.misses == 1 and rel_info.hits == 2, rel_info


def test_same_name_rows_match_in_document_row_order_through_the_index():
    """The index groups same-name rows in FIRST-ENCOUNTER row order, so
    register_candidates' matching list -- and every PersonFact it emits --
    stays in document row order: exactly the order the per-subject list
    comprehension it replaced yielded (byte-identical output, not merely
    same-set output)."""
    r = registers.register_candidates(_ROW_ORDER_DOC, "Lydia", "Steinmark", _REGISTER_URL)
    lydia_facts = [f for f in r.person_facts if f.raw_name == "Lydia Steinmark"]
    assert [f.birth_year for f in lydia_facts] == ["20 Oct 1904", "14 Jun 1916"], lydia_facts

    # Same shape read straight off the shared index: one key, two rows,
    # document order.
    index = registers._identity_index(_ROW_ORDER_DOC)
    grouped = index.get(registers._identity("Lydia", "Steinmark"), ())
    assert [row.birth_year for row in grouped] == ["20 Oct 1904", "14 Jun 1916"], grouped


def test_identity_index_keys_through_the_variant_vocabulary_not_raw_spellings():
    """The index keys rows on the SAME ``_identity`` vocabulary, never on
    raw spellings: a register writes a subject's name with a different
    spelling than the family sheets that named her ("Magdalene" there,
    "Magdalena" here) -- the deliberate reason register matching resolves
    through the variant table at all. The shipped variant-vocabulary pair
    tests/test_registers.py's
    test_subject_matching_goes_through_the_variant_table already covers is
    the pin (no new variant pairs invented here); a raw-spelling key would
    serve only subjects who spell their name the way the register does."""
    # The two spellings collapse to one identity key through the shipped
    # table -- the exact key the index groups rows under:
    register_spelling = registers._identity("Magdalene", "Steinmark")
    subject_spelling = registers._identity("Magdalena", "Steinmark")
    assert register_spelling == subject_spelling, (register_spelling, subject_spelling)
    assert ("Magdalene", "Steinmark") != ("Magdalena", "Steinmark"), (
        "the variant pair must really differ in raw spelling for this pin to mean anything"
    )

    index = registers._identity_index(_REGISTER_DOC)
    matched = index.get(subject_spelling, ())
    assert [row.given for row in matched] == ["Magdalene"], matched

    # And through the public path: the variant-spelled subject still gets
    # the register row's fact after the rewire.
    r = registers.register_candidates(_REGISTER_DOC, "Magdalena", "Steinmark", _REGISTER_URL)
    assert any(f.raw_name == "Magdalene Steinmark" for f in r.person_facts)


# -- registers._refusal_reason --------------------------------------------

# A refused register document -- the too-few-data-rows literal already in
# tests/test_registers_refusals.py (via
# tests/fixtures/register_refusal_classes.py), so the memo pins the same
# class the refusal suite asserts for it.
_REFUSED_DOC = TOO_FEW_DATA_ROWS_DOC
# The header line alone: the same-URL snippet case (D-01, crawl.py:123).
# Still a columnar register, still refused -- but it refuses earlier, at
# the record-kind gate, so a URL-keyed memo would have served the full
# document's too-few-data-rows verdict to this text.
_REFUSED_SNIPPET = _REFUSED_DOC.splitlines()[2] + "\n"


def test_refusal_reason_is_memoized_on_the_same_string_object():
    registers._refusal_reason.cache_clear()
    verdict = registers._refusal_reason(_REFUSED_DOC)

    assert verdict == registers.REFUSAL_TOO_FEW_DATA_ROWS
    assert registers._refusal_reason(_REFUSED_DOC) == verdict, (
        "the memo must serve the first call's verdict on every later call"
    )
    info = registers._refusal_reason.cache_info()
    assert info.misses == 1 and info.hits == 1, info


def test_a_second_refused_texts_verdict_stays_put_on_recall():
    # The memoized verdict for a second refused text equals the value the
    # first call on that text returned -- the combined-father-mother
    # literal (also from the refusal fixture module) derives its own
    # verdict per distinct text and serves it unchanged thereafter.
    registers._refusal_reason.cache_clear()
    first = registers._refusal_reason(COMBINED_FATHER_MOTHER_DOC)
    again = registers._refusal_reason(COMBINED_FATHER_MOTHER_DOC)

    assert first == again == registers.REFUSAL_COMBINED_FATHER_MOTHER
    info = registers._refusal_reason.cache_info()
    assert info.misses == 1 and info.currsize == 1, info


def test_refusal_reason_keys_a_snippet_and_the_full_document_separately():
    # crawl.py:123 can pass hit.snippet instead of the full document for
    # the same URL, whenever max_docs_per_person stopped the fetch (D-01)
    # -- a verdict derived from the full text must never be served for the
    # snippet (or the reverse): the full document refuses as
    # too-few-data-rows while the header-only snippet refuses earlier, at
    # the record-kind gate.
    registers._refusal_reason.cache_clear()
    full = registers._refusal_reason(_REFUSED_DOC)
    snippet = registers._refusal_reason(_REFUSED_SNIPPET)

    assert full == registers.REFUSAL_TOO_FEW_DATA_ROWS
    assert snippet == registers.REFUSAL_KIND_UNDECIDABLE and snippet != full
    info = registers._refusal_reason.cache_info()
    assert info.misses == 2, info


def test_a_refused_document_read_by_two_subjects_is_refusal_scanned_once(caplog):
    # D082: two subjects over the same refused document text cost ONE
    # refusal scan (misses == 1, one memo entry), while the honest DEBUG
    # "register refused (%s): %s" line still fires per visit -- the memo
    # removes the re-derivation, not the per-visit log.
    registers._refusal_reason.cache_clear()
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        first = registers.register_candidates(
            _REFUSED_DOC, "Georg", "Quellenfeld", _REGISTER_URL)
        second = registers.register_candidates(
            _REFUSED_DOC, "Wilhelm", "Quellenfeld", _REGISTER_URL)

    for result in (first, second):
        assert not result.person_facts, "a refused register emits no facts"
        assert not result.parent_child_facts, "a refused register emits no facts"
    refusals = [
        r for r in caplog.records
        if "register refused" in r.getMessage()
    ]
    assert len(refusals) == 2, [r.getMessage() for r in refusals]
    assert all(_REGISTER_URL in r.getMessage() for r in refusals), refusals
    info = registers._refusal_reason.cache_info()
    assert info.misses == 1 and info.hits == 1 and info.currsize == 1, info


def test_every_test_starts_with_an_empty_refusal_reason_memo():
    info = registers._refusal_reason.cache_info()
    assert info.hits == 0 and info.misses == 0, info


# -- extraction._segment_family_group_sheets ------------------------------

# A family-group-sheet document -- two families on one page -- built from
# the literal already in tests/test_crawl_document_reuse.py
# (`_DOC`/`_SNIPPET`), so `_segment_family_group_sheets` finds real
# blocks.
_SHEET_URL = "https://example.invalid/leipzig-memo.txt"
_SHEET_DOC = (
    "husband:   Ahrensfeld          Johann            24 Feb 1898 Leipzig\n"
    "wife:      Steinmark        Magdalena         25 Dec 1894 Friedenstal\n"
    "father:    Ahrensfeld          Adam               7 Dec 1870 Leipzig\n"
    "mother:    Bergholz       Maria              8 Jun 1875 Kulm\n"
    "\n"
    "husband:   Ahrensfeld          Daniel            14 Dec 1909 Leipzig    m. 12 Nov 1933 in Leipzig\n"
    "wife:      Quirlbach            Maria             23 May 1909 Leipzig\n"
    "children:                  Arnold            23 Apr 1935 Leipzig\n"
    "father:    Ahrensfeld          Adam               7 Dec 1870 Leipzig\n"
    "mother:    Bergholz       Maria              8 Jun 1875 Kulm\n"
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
    """Post-T02 shape (M011/S02): the segment/parse/index stack is fully
    shared downstream -- nothing in the per-subject production path reads
    ``_segment_family_group_sheets`` directly any more; the ONE consumer
    of it is ``_parsed_family_sheets``'s builder body, which calls it
    exactly once per document. N subjects each re-read the document text
    (INV-01) but re-parse nothing."""
    state = CrawlState()
    graph = _run_sheet_crawl(monkeypatch, state)

    names = {p.display_name() for p in graph.people()}
    assert "Daniel Ahrensfeld" in names, "the second sheet's husband was never created"
    assert "Arnold Ahrensfeld" in names, "and neither were his children"

    # N subjects re-read the document (INV-01's document_texts re-read)...
    assert len(state.visited) >= 2, ("the document must actually be re-read "
                                     "by more than one subject for this pin to mean anything (INV-01)")
    # ...but its segmentation runs once per document, consumed only by the
    # shared per-document parse builder.
    info = extraction._segment_family_group_sheets.cache_info()
    assert info.misses == 1, info
    assert info.hits == 0, info
    # And the shared parsed-sheet memo itself carries the crawl-level
    # D-01/D-02 miss-once shape (hit by every subject's sheet scan; a
    # sheet document reaches register_candidates' no-rows refusal before
    # it would touch the context memo, so one call per subject).
    ps_info = extraction._parsed_family_sheets.cache_info()
    assert ps_info.misses == 1, ps_info
    # The context memo itself is parsed once and hit by every subsequent
    # subject, the same per-document memo shape.
    ctx_info = extraction._record_context_birth_data.cache_info()
    assert ctx_info.misses == 1, ctx_info
    assert ctx_info.hits == len(state.visited) - 1, ctx_info


# -- extraction._parsed_family_sheets (M011/S02 T02: the shared parse) ----


def test_parsed_family_sheets_is_memoized_on_the_same_string_object():
    entries = extraction._parsed_family_sheets(_SHEET_DOC)
    assert entries is extraction._parsed_family_sheets(_SHEET_DOC), (
        "every subject must see the identical (block_lines, sheet) entries in the identical order"
    )
    info = extraction._parsed_family_sheets.cache_info()
    assert info.misses == 1 and info.hits == 1, info

    # The battery's own shape: the entries are one per block, in block
    # order, carrying the block's lines and its parsed sheet.
    blocks = extraction._segment_family_group_sheets(_SHEET_DOC)
    assert len(entries) == len(blocks) == 2
    lines0, sheet0 = entries[0]
    assert lines0 == tuple(blocks[0]) and "\n".join(lines0) == "\n".join(blocks[0])
    assert sheet0 is not None and sheet0.husband.full_name() == "Johann Ahrensfeld"


def test_parsed_family_sheets_shares_one_entry_for_byte_equal_distinct_strings():
    # D-01/D-02 sibling battery: a distinct string object with the same
    # content must still be one memo entry -- the memo keys on equality,
    # not identity.
    duplicate = "".join(list(_SHEET_DOC))
    assert duplicate == _SHEET_DOC and duplicate is not _SHEET_DOC
    extraction._parsed_family_sheets(_SHEET_DOC)
    extraction._parsed_family_sheets(duplicate)
    info = extraction._parsed_family_sheets.cache_info()
    assert info.misses == 1, info


def test_parsed_family_sheets_of_empty_text_is_one_ordinary_memo_entry():
    assert extraction._parsed_family_sheets("") == ()
    info = extraction._parsed_family_sheets.cache_info()
    assert info.misses == 1, info


def test_parsed_family_sheets_keys_a_snippet_and_the_full_document_separately():
    # crawl.py:123 can pass hit.snippet instead of the full document for
    # the same URL, whenever max_docs_per_person stopped the fetch (D-01)
    # -- a snippet's parse must never share a memo entry with the full
    # text's: the father-line snippet is one block whose parse returns
    # None (no husband/wife row), the full text two parsed blocks. A URL
    # key would serve the full document's parsed sheets to this snippet's
    # reader -- the wrong-parse aliasing D-01 exists to make a miss.
    extraction._parsed_family_sheets(_SHEET_SNIPPET)
    extraction._parsed_family_sheets(_SHEET_DOC)
    snippet_entries = extraction._parsed_family_sheets(_SHEET_SNIPPET)
    assert len(snippet_entries) == 1 and snippet_entries[0][1] is None, snippet_entries
    info = extraction._parsed_family_sheets.cache_info()
    assert info.misses == 2, info


def test_every_test_starts_with_an_empty_parsed_family_sheets_memo():
    info = extraction._parsed_family_sheets.cache_info()
    assert info.hits == 0 and info.misses == 0, info


def test_a_family_sheet_document_read_by_two_subjects_is_block_parsed_once_through_the_public_path(
    monkeypatch,
):
    """The T02 win, pinned at the seam the measure script counts: TWO
    subjects through the real ``extract_relatives`` cost ONE parse per
    block over the whole pair of extractions. Pre-T02 this was
    (1 + subjects) x blocks -- each subject's record-context pass plus its
    own candidates loop re-parsed every block."""
    captures: list[int] = []
    real_parse = extraction._parse_family_group_sheet_block

    def _counting(lines):
        sheet = real_parse(lines)
        captures.append(1)
        return sheet

    monkeypatch.setattr(extraction, "_parse_family_group_sheet_block", _counting)

    first = extraction.extract_relatives(_SHEET_DOC, "Johann", "Ahrensfeld", _SHEET_URL)
    second = extraction.extract_relatives(_SHEET_DOC, "Daniel", "Ahrensfeld", _SHEET_URL)
    assert first.person_facts and second.person_facts, "both extractions must really run"

    blocks = extraction._segment_family_group_sheets(_SHEET_DOC)
    assert len(captures) == len(blocks), (
        f"one parse per block per document expected, got {len(captures)} parses "
        f"for {len(blocks)} blocks across two subjects"
    )
    # Two subjects, two blocks: the pre-T02 shape would have been 6 parses
    # (each subject's candidates pass re-parsing both blocks, plus the
    # first subject's cold record-context pass) -- sharing must actually
    # drop it to one parse per block once per document.
    assert len(captures) < 2 * len(blocks), captures


def test_two_subjects_extract_from_the_same_shared_sheet_objects(monkeypatch):
    """The sharing is real, not copy-per-subject: the memo hands the exact
    same parsed-sheet object (id equality) to every reader of the document,
    so the second subject's extraction reads the first's parse rather than
    a fresh copy."""
    seen_sheets: list[int] = []
    real_parse = extraction._parse_family_group_sheet_block

    def _recording_parse(lines):
        sheet = real_parse(lines)
        seen_sheets.append(id(sheet))
        return sheet

    monkeypatch.setattr(extraction, "_parse_family_group_sheet_block", _recording_parse)
    extraction.extract_relatives(_SHEET_DOC, "Johann", "Ahrensfeld", _SHEET_URL)
    extraction.extract_relatives(_SHEET_DOC, "Magdalena", "Steinmark", _SHEET_URL)

    # Only the cold builder pass ever parsed; the same sheet objects it
    # built serve both subjects. The memo return is byte-stable object
    # identity across subjects:
    entries = extraction._parsed_family_sheets(_SHEET_DOC)
    info = extraction._parsed_family_sheets.cache_info()
    assert info.misses == 1, info
    assert seen_sheets == [id(sheet) for _lines, sheet in entries if sheet is not None], (
        "the parse-time identity must be the memo's identity -- one object per block, shared"
    )


# -- extraction._scan_blocks (M011/S02 T03: the shared normalized scan) ---


def _per_subject_context_windows_reference(
    document_text: str, subject_given: str, subject_surname: str,
) -> list[str]:
    """The PRE-T03 per-subject ``_context_windows`` algorithm, verbatim, as
    the equivalence reference the shared-scan rewrite must still satisfy
    (mirrors how the golden battery pins bytes against the pre-refactor
    tree): split_paragraphs + a per-paragraph mentions_subject, then
    document_text.splitlines + strip + a per-line mentions_subject, each
    block normalized through normalize_name, with every gate in place --
    the ``len(paragraphs) > 1`` gate, the oversized-paragraph
    ("count-newlines < 20") rejection on the RAW paragraph, the
    ``[document_text]`` if ``document_text.strip() else []`` fallback,
    and the ``lines[max(0, i-1):min(len, i+4)]`` window slices joined
    over the RAW stripped lines.
    """
    _MAX_PARAGRAPH_LINES = 20
    norm_given = normalize_name(subject_given)
    norm_surname = normalize_name(subject_surname)

    def mentions_subject(block: str) -> bool:
        norm_block = normalize_name(block)
        if norm_given and norm_surname:
            return norm_given in norm_block and norm_surname in norm_block
        return (bool(norm_surname) and norm_surname in norm_block) or (
            bool(norm_given) and norm_given in norm_block
        )

    paragraphs = split_paragraphs(document_text)
    if len(paragraphs) > 1:
        matched = [
            p
            for p in paragraphs
            if mentions_subject(p) and p.count("\n") < _MAX_PARAGRAPH_LINES
        ]
        if matched:
            return matched

    lines = [line.strip() for line in document_text.splitlines() if line.strip()]
    if not lines:
        return [document_text] if document_text.strip() else []

    hit_indices = [i for i, line in enumerate(lines) if mentions_subject(line)]
    if not hit_indices:
        return []

    windows: list[str] = []
    for i in hit_indices:
        start, end = max(0, i - 1), min(len(lines), i + 4)
        windows.append("\n".join(lines[start:end]))
    return windows


# A ONE-paragraph register document (header + rows, no blank line): the
# ``len(paragraphs) > 1`` gate fails, so the windowing takes the line
# path -- the shape a flat single-block ODESSA table arrives in.
_ONE_PARAGRAPH_REGISTER_DOC = "\n".join(_REGISTER_DOC.splitlines()[2:])


def test_scan_blocks_is_memoized_on_the_same_string_object():
    blocks = extraction._scan_blocks(_SHEET_DOC)
    assert blocks is extraction._scan_blocks(_SHEET_DOC), (
        "every subject must see the identical scan blocks in the identical order"
    )
    info = extraction._scan_blocks.cache_info()
    assert info.misses == 1 and info.hits == 1, info

    # The battery's own shape: four index-aligned tuples -- raw and
    # normalized paragraphs, raw and normalized lines -- aligned against
    # the exact expressions the pre-memo path built per subject.
    paragraphs_raw, paragraphs_norm, lines_stripped, lines_norm = blocks
    assert paragraphs_raw == tuple(parsing.split_paragraphs(_SHEET_DOC))
    assert lines_stripped == tuple(
        line.strip() for line in _SHEET_DOC.splitlines() if line.strip()
    )
    assert len(paragraphs_raw) == len(paragraphs_norm) == 2
    assert len(lines_stripped) == len(lines_norm)
    for raw, norm in zip(paragraphs_raw, paragraphs_norm):
        assert norm == normalize_name(raw), (raw, norm)
    for raw, norm in zip(lines_stripped, lines_norm):
        assert norm == normalize_name(raw), (raw, norm)


def test_scan_blocks_shares_one_entry_for_byte_equal_distinct_strings():
    # D-01/D-02 sibling battery: a distinct string object with the same
    # content must still be one memo entry -- the memo keys on equality,
    # not identity.
    duplicate = "".join(list(_SHEET_DOC))
    assert duplicate == _SHEET_DOC and duplicate is not _SHEET_DOC
    extraction._scan_blocks(_SHEET_DOC)
    extraction._scan_blocks(duplicate)
    info = extraction._scan_blocks.cache_info()
    assert info.misses == 1, info


def test_scan_blocks_of_empty_text_is_one_ordinary_memo_entry():
    assert extraction._scan_blocks("") == ((), (), (), ())
    info = extraction._scan_blocks.cache_info()
    assert info.misses == 1, info


def test_scan_blocks_keys_a_snippet_and_the_full_document_separately():
    # crawl.py:123 can pass hit.snippet instead of the full document for
    # the same URL, whenever max_docs_per_person stopped the fetch (D-01)
    # -- a snippet's scan blocks must never share a memo entry with the
    # full text's: the father-line snippet has one line and no
    # multi-paragraph split, while the full sheet document has five
    # lines and two paragraphs.
    extraction._scan_blocks(_SHEET_SNIPPET)
    extraction._scan_blocks(_SHEET_DOC)
    snippet_blocks = extraction._scan_blocks(_SHEET_SNIPPET)
    assert snippet_blocks[0] == tuple(parsing.split_paragraphs(_SHEET_SNIPPET)), snippet_blocks
    assert snippet_blocks[2] == (_SHEET_SNIPPET.strip(),), snippet_blocks
    info = extraction._scan_blocks.cache_info()
    assert info.misses == 2, info


def test_every_test_starts_with_an_empty_scan_blocks_memo():
    info = extraction._scan_blocks.cache_info()
    assert info.hits == 0 and info.misses == 0, info


def test_a_family_sheet_document_read_by_n_subjects_is_scanned_once(monkeypatch):
    """The T03 win, pinned at the seam the measure script counts: N
    subjects through the real ``extract_relatives`` read one shared scan
    -- ``extraction.split_paragraphs`` (and its parsing-module sibling,
    double-bound exactly like the seam-stable measure proxy) runs ONCE
    per document, not once per subject. Pre-T03 every subject's
    ``_context_windows`` re-split the whole document (split counted once
    per subject); post-T03 it is once per document.
    """
    real_split = parsing.split_paragraphs
    calls: list[int] = []

    def _counting_split(text):
        calls.append(1)
        return real_split(text)

    monkeypatch.setattr(parsing, "split_paragraphs", _counting_split)
    monkeypatch.setattr(extraction, "split_paragraphs", _counting_split)

    results = [
        extraction.extract_relatives(_SHEET_DOC, given, surname, _SHEET_URL)
        for given, surname in (
            ("Johann", "Ahrensfeld"),
            ("Magdalena", "Steinmark"),
            ("Adam", "Ahrensfeld"),
            ("Karl", "Stumpp"),
        )
    ]
    assert results[0].person_facts and results[1].person_facts, (
        "the matching subjects' extractions must really run"
    )

    info = extraction._scan_blocks.cache_info()
    assert info.misses == 1 and info.hits == 3, info
    assert len(calls) == 1, (
        f"one split_paragraphs call per document expected, got {len(calls)} "
        "-- the per-subject re-scan must be gone"
    )


@dataclasses.dataclass
class _WindowScenario:
    name: str
    document_text: str
    given: str
    surname: str
    # "paragraph" or "line" -- pinned so the equivalence cannot pass
    # vacuously on the wrong path: a paragraph-path scenario's windows
    # must be whole shared paragraphs, a line-path scenario's a join of
    # the shared lines.
    expect_path: str
    expected_windows: int


def _oversized_paragraph_doc() -> str:
    """A three-paragraph document whose ONLY subject mention sits on one
    line of an oversized middle paragraph (24 newlines -- far over the
    20-line paragraph gate): the paragraph path matches nothing, so the
    windowing must fall through to the tight line path."""
    middle = "\n".join(
        ("Karl Stumpp married Maria Mueller on line %d of one huge table" % n)
        if n == 12 else ("Filler, Person%d 19%02d Somewhere 16-R57/%d" % (n, n, n))
        for n in range(1, 26)
    )
    return (
        "Intro paragraph with neither name mentioned at all.\n"
        "\n"
        + middle + "\n"
        "\n"
        "Closing paragraph, also without either name."
    )


_WINDOW_SCENARIOS = (
    _WindowScenario(
        "matching subject on a multi-paragraph family-sheet doc (paragraph path)",
        _SHEET_DOC, "Magdalena", "Steinmark", "paragraph", 1,
    ),
    _WindowScenario(
        "matching subject on a one-paragraph register doc (line path)",
        _ONE_PARAGRAPH_REGISTER_DOC, "Lydia", "Steinmark", "line", 1,
    ),
    _WindowScenario(
        "empty doc has no windows",
        "", "Lydia", "Steinmark", "line", 0,
    ),
    _WindowScenario(
        "mention trapped in an oversized paragraph falls through to the line path",
        _oversized_paragraph_doc(), "Karl", "Stumpp", "line", 1,
    ),
    _WindowScenario(
        "surname-only subject on the one-paragraph register doc (line path)",
        _ONE_PARAGRAPH_REGISTER_DOC, "", "Steinmark", "line", 3,
    ),
    _WindowScenario(
        "surname-only subject on a multi-paragraph sheet doc (paragraph path)",
        _SHEET_DOC, "", "Steinmark", "paragraph", 1,
    ),
    _WindowScenario(
        "absent subject has empty windows on a multi-paragraph doc",
        _SHEET_DOC, "Karl", "Stumpp", "line", 0,
    ),
    _WindowScenario(
        "absent subject has empty windows on the one-paragraph register doc",
        _ONE_PARAGRAPH_REGISTER_DOC, "Karl", "Stumpp", "line", 0,
    ),
)


def test_scan_block_backing_keeps_context_windows_byte_equal_to_the_per_subject_shape():
    """The T03 byte-equality proof: for every shape the shared rewrite
    risks -- both paths, the oversized-paragraph fallthrough, the empty
    fallback, the one-name-known disjunction, and the absent subject --
    the rewritten ``_context_windows`` returns the pre-T03 per-subject
    algorithm's windows EXACTLY (window strings feed the prose PATTERNS,
    so byte-equality here is what makes the whole extract byte-identical)."""
    for scenario in _WINDOW_SCENARIOS:
        shared = extraction._context_windows(
            scenario.document_text, scenario.given, scenario.surname)
        reference = _per_subject_context_windows_reference(
            scenario.document_text, scenario.given, scenario.surname)
        assert shared == reference, (
            f"{scenario.name}: shared-scan windows differ from the "
            f"per-subject reference; shared={shared!r} reference={reference!r}"
        )
        assert len(shared) == scenario.expected_windows, (
            f"{scenario.name}: expected {scenario.expected_windows} windows, "
            f"got {len(shared)}: {shared!r}"
        )
        # Path pins, so the equivalence cannot pass vacuously:
        if scenario.expect_path == "paragraph":
            raw_paragraphs = extraction._scan_blocks(scenario.document_text)[0]
            assert len(raw_paragraphs) > 1, scenario.name
            assert shared == [
                p for p in raw_paragraphs
                if normalize_name(scenario.given) in normalize_name(p)
                and normalize_name(scenario.surname) in normalize_name(p)
                and p.count("\n") < 20
            ], (scenario.name, "a paragraph-path window must be a whole shared paragraph")
        else:
            raw_lines = extraction._scan_blocks(scenario.document_text)[2]
            for window in shared:
                assert window in "\n".join(raw_lines), (
                    scenario.name,
                    "a line-path window must be a join of the document's own lines",
                )

    # The oversized-paragraph scenario really did fall through: its
    # windows are tight per-line slices, never the oversized paragraph.
    oversized = _WINDOW_SCENARIOS[3]
    windows = extraction._context_windows(oversized.document_text, "Karl", "Stumpp")
    assert windows, "the oversized-paragraph scenario must still produce windows"
    for window in windows:
        assert window.count("\n") <= 4, (
            "a line-path window spans at most 5 lines, got "
            f"{len(window.splitlines())}: {window!r}"
        )
