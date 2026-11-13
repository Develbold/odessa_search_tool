"""Committed synthetic reproduction of the recorded date-conflict satellite
finding (M001/S06 T02): the same person's (given, surname) appearing in two
source documents with disagreeing birth dates.

S02's live UAT never ran (deferred per D-12), so the disposition is decided
on the recorded SHAPE alone, under D-08 and INV-02:

- Branch A -- the two documents' birth years sit further apart than
  ``CONFLICTING_YEAR_GAP_THRESHOLD`` (odessa_tool/graph.py): the second
  document's fact resolves through ``PersonGraph.resolve_identity_suffix`` to
  an identity suffix and becomes a SECOND person node carrying the
  "Identity kept distinct ... verify this split is correct" note. Split,
  never silently blend.
- Branch B -- same or close years with a disagreeing day or month: one
  person node; ``PersonGraph.merge_person_attrs`` appends the
  "Sources disagree on birth date ... keeping the first. Verify against the
  source documents." note and the first-seen date wins.

Each branch is proved twice: at the graph layer with direct ``PersonGraph``
calls (tests/test_graph.py style) and end to end through ``run_crawl`` with
two sheet-shaped stub documents (the stub protocol of
tests/test_crawl_partial_names.py; the crawl's parent-fact path calls
``resolve_identity_suffix`` at odessa_tool/crawl.py:165). Both notes must
reach the written GEDCOM as INDI NOTE lines (the person-notes export at
odessa_tool/gedcom_export.py:249-259) and the written file must round-trip
with no dangling pointers.

Every committed name is drawn from the committed synthetic pool
(``SYNTHETIC_POOL`` in scripts/scan_personal_data.py) and every name pair is
invented: the real recorded pair stays in ``open_problem.md`` and is
referenced by path only in docs/open_tasks.md section 14 -- never by name,
never as a row (INV-05/MEM012; the always-on fixture-shape audit in
tests/test_invariants.py covers this file).
"""

from __future__ import annotations

import logging

from gedcom.parser import Parser

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import CONFLICTING_YEAR_GAP_THRESHOLD, PersonGraph
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_date_conflict_disposition")

VARIANTS = load_variant_table()

# ---------------------------------------------------------------------------
# The synthetic scenario: one parent couple named on two compilation sheets
# (all names from the committed synthetic pool; every name pair is invented).
# ---------------------------------------------------------------------------

_HUSBAND_GIVEN = "Otto"
_HUSBAND_SURNAME = "Ahrensfeld"
_WIFE_GIVEN = "Marta"
_WIFE_SURNAME = "Winteraue"
_CHILD_A_GIVEN = "Sterbweiderich"  # the child named on the first sheet
_CHILD_B_GIVEN = "Anna"  # the child named on the second sheet
_PLACE = "Kassel"

# Branch A: the two sheets place her birth further apart than one full
# CONFLICTING_YEAR_GAP_THRESHOLD -- derived from the constant so the scenario
# stays valid if the threshold is ever retuned.
_FAR_YEAR_FIRST = "1862"
_FAR_YEAR_SECOND = str(int(_FAR_YEAR_FIRST) + CONFLICTING_YEAR_GAP_THRESHOLD + 10)

# Branch B: the same year, disagreeing on the day (and a month-level
# companion for the graph-layer guard).
_NEAR_DATE_FIRST = "1 Mar 1862"
_NEAR_DATE_SECOND = "18 Mar 1862"
_NEAR_DATE_MONTH_CLASH = "18 Jun 1862"

_DOC_A_URL = "https://example.invalid/date_conflict_a.txt"
_DOC_B_URL = "https://example.invalid/date_conflict_b.txt"
_DOC_C_URL = "https://example.invalid/date_conflict_c.txt"

# A third child name for the three-sheet plurality scenario.
_CHILD_C_GIVEN = "Konrad"


def _sheet(child_given: str, child_year: str, wife_birth: str) -> str:
    """One family-group sheet naming the same couple. The wife's birth date
    is the branch variable; everything else stays fixed so a failing branch
    can only be caused by the date disagreement."""
    husband_given = _HUSBAND_GIVEN
    husband_surname = _HUSBAND_SURNAME
    wife_given = _WIFE_GIVEN
    wife_surname = _WIFE_SURNAME
    place = _PLACE
    return (
        f"husband:   {husband_surname}       {husband_given}          1858 {place}\n"
        f"wife:      {wife_surname}       {wife_given}          {wife_birth} {place}\n"
        f"children:                  {child_given}          {child_year} {place}\n"
    )


def _run_two_sheet_crawl(monkeypatch, doc_a: str, doc_b: str) -> PersonGraph:
    """Crawl-stub protocol shared with tests/test_crawl_partial_names.py:
    monkeypatch the three crawl.* entry points a real crawl uses for network
    access, so no request ever leaves the process. Both sheets are hits for
    the husband's own search -- the recorded finding's shape (the same woman
    on two of one couple's sheets)."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None
    ):
        if (given, surname) == (_HUSBAND_GIVEN, _HUSBAND_SURNAME):
            return [
                SearchHit(document_url=_DOC_A_URL, snippet=doc_a),
                SearchHit(document_url=_DOC_B_URL, snippet=doc_b),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return {_DOC_A_URL: doc_a, _DOC_B_URL: doc_b}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=_HUSBAND_GIVEN,
        surname=_HUSBAND_SURNAME,
        max_tree_search_depth=1,
        max_requests=10,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, _LOG)


def _people_named(graph, given: str, surname: str):
    return [
        p for p in graph.people()
        if p.primary_given == given and p.primary_surname == surname
    ]


def _parents_of(graph, person_id: str) -> set[str]:
    return {
        rel.person_a
        for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == person_id
    }


def _assert_no_dangling_pointers(path) -> None:
    parser = Parser()
    parser.parse_file(str(path), strict=False)
    root = parser.get_root_child_elements()
    indi_pointers = {e.get_pointer() for e in root if e.get_tag() == "INDI"}
    fam_pointers = {e.get_pointer() for e in root if e.get_tag() == "FAM"}
    assert indi_pointers
    for indi in (e for e in root if e.get_tag() == "INDI"):
        for child in indi.get_child_elements():
            if child.get_tag() in ("FAMC", "FAMS"):
                assert child.get_value() in fam_pointers
    for fam in (e for e in root if e.get_tag() == "FAM"):
        for child in fam.get_child_elements():
            if child.get_tag() in ("HUSB", "WIFE", "CHIL"):
                assert child.get_value() in indi_pointers


# ---------------------------------------------------------------------------
# Branch A, graph layer: far-apart birth years split, with the distinct-
# identity note on the second node (D-08/INV-02).
# ---------------------------------------------------------------------------


def test_branch_a_graph_far_apart_birth_years_split_with_the_distinct_identity_note():
    gap = int(_FAR_YEAR_SECOND) - int(_FAR_YEAR_FIRST)
    assert gap > CONFLICTING_YEAR_GAP_THRESHOLD, (
        "the scenario must sit beyond the conflict threshold, or Branch A "
        "would be exercising the day-disagreement rule instead"
    )
    g = PersonGraph()
    wife_first = g.get_or_create_person(_WIFE_GIVEN, _WIFE_SURNAME, VARIANTS, 0)
    g.merge_person_attrs(wife_first.id, birth_year=_FAR_YEAR_FIRST, birth_place=_PLACE)

    suffix = g.resolve_identity_suffix(
        _WIFE_GIVEN, _WIFE_SURNAME, VARIANTS, _FAR_YEAR_SECOND, _PLACE
    )
    assert suffix is not None, (
        "a birth year beyond CONFLICTING_YEAR_GAP_THRESHOLD must resolve to an "
        "identity suffix -- that is the split signal (INV-02/D-08)"
    )
    wife_second = g.get_or_create_person(
        _WIFE_GIVEN, _WIFE_SURNAME, VARIANTS, 1, identity_suffix=suffix
    )
    g.merge_person_attrs(wife_second.id, birth_year=_FAR_YEAR_SECOND, birth_place=_PLACE)

    assert wife_second.id != wife_first.id, (
        "far-apart years must yield two person nodes -- split, never silently blend"
    )
    assert wife_first.birth_year == _FAR_YEAR_FIRST
    assert wife_second.birth_year == _FAR_YEAR_SECOND
    assert any(
        "Identity kept distinct" in note and "verify this split is correct" in note
        for note in wife_second.notes
    )
    assert not any("kept distinct" in note for note in wife_first.notes)


# ---------------------------------------------------------------------------
# Branch B, graph layer: same year with a disagreeing day or month keeps one
# person, appends the Sources-disagree note, and keeps the first-seen date.
# ---------------------------------------------------------------------------


def test_branch_b_graph_day_disagreement_keeps_one_person_and_records_the_note():
    g = PersonGraph()
    wife = g.get_or_create_person(_WIFE_GIVEN, _WIFE_SURNAME, VARIANTS, 0)
    g.merge_person_attrs(wife.id, birth_year=_NEAR_DATE_FIRST, birth_place=_PLACE)

    # A day-level disagreement must never feed the identity split (INV-02):
    # the second fact resolves to no suffix, so the crawl keeps one node.
    assert g.resolve_identity_suffix(
        _WIFE_GIVEN, _WIFE_SURNAME, VARIANTS, _NEAR_DATE_SECOND, _PLACE
    ) is None

    g.merge_person_attrs(wife.id, birth_year=_NEAR_DATE_SECOND, birth_place=_PLACE)
    assert wife.birth_year == _NEAR_DATE_FIRST, "the first-seen date must win"
    note = next(n for n in wife.notes if "Sources disagree" in n)
    assert "Sources disagree on birth date" in note
    assert _NEAR_DATE_FIRST in note and _NEAR_DATE_SECOND in note
    assert "keeping the first" in note
    assert "Verify against the source documents" in note


def test_branch_b_graph_month_disagreement_keeps_one_person_and_records_the_note():
    g = PersonGraph()
    wife = g.get_or_create_person(_WIFE_GIVEN, _WIFE_SURNAME, VARIANTS, 0)
    g.merge_person_attrs(wife.id, birth_year=_NEAR_DATE_FIRST, birth_place=_PLACE)
    assert g.resolve_identity_suffix(
        _WIFE_GIVEN, _WIFE_SURNAME, VARIANTS, _NEAR_DATE_MONTH_CLASH, _PLACE
    ) is None
    g.merge_person_attrs(wife.id, birth_year=_NEAR_DATE_MONTH_CLASH, birth_place=_PLACE)
    assert wife.birth_year == _NEAR_DATE_FIRST
    note = next(n for n in wife.notes if "Sources disagree" in n)
    assert _NEAR_DATE_FIRST in note and _NEAR_DATE_MONTH_CLASH in note


def test_branch_b_graph_close_year_only_difference_has_plurality_note_but_no_split():
    # Two close-but-different bare years now trigger the plurality policy:
    # a note is added and the majority value wins; identity is never split.
    g = PersonGraph()
    wife = g.get_or_create_person(_WIFE_GIVEN, _WIFE_SURNAME, VARIANTS, 0)
    g.merge_person_attrs(wife.id, birth_year="1862", birth_place=_PLACE)
    assert g.resolve_identity_suffix(
        _WIFE_GIVEN, _WIFE_SURNAME, VARIANTS, "1863", _PLACE
    ) is None
    g.merge_person_attrs(wife.id, birth_year="1863", birth_place=_PLACE)
    assert wife.birth_year == "1862"  # tie (1 source each, no FactSource), first wins
    note = next((n for n in wife.notes if n.startswith("Sources disagree on birth year")), None)
    assert note is not None, "a within-threshold year difference must now produce a Sources-disagree note"
    assert "1862" in note and "1863" in note


# ---------------------------------------------------------------------------
# Branch A, end to end: two sheets, far-apart years -- two nodes, the note
# reaching the written GEDCOM, no dangling pointers.
# ---------------------------------------------------------------------------


def test_branch_a_two_sheets_split_the_wife_and_note_survives_into_the_gedcom(
    monkeypatch, tmp_path
):
    doc_a = _sheet(_CHILD_A_GIVEN, "1886", _FAR_YEAR_FIRST)
    doc_b = _sheet(_CHILD_B_GIVEN, "1905", _FAR_YEAR_SECOND)
    graph = _run_two_sheet_crawl(monkeypatch, doc_a, doc_b)

    wives = _people_named(graph, _WIFE_GIVEN, _WIFE_SURNAME)
    assert len(wives) == 2, (
        "the far-apart birth years must split the wife into two person nodes"
    )
    wife_first = next(p for p in wives if p.birth_year == _FAR_YEAR_FIRST)
    wife_second = next(p for p in wives if p.birth_year == _FAR_YEAR_SECOND)
    assert any("Identity kept distinct" in note for note in wife_second.notes)
    assert not any("kept distinct" in note for note in wife_first.notes)

    # The two identities stay separate people end to end: each sheet's child
    # links to the mother that sheet describes, never to the other one.
    child_a = next(p for p in graph.people() if p.primary_given == _CHILD_A_GIVEN)
    child_b = next(p for p in graph.people() if p.primary_given == _CHILD_B_GIVEN)
    assert wife_first.id in _parents_of(graph, child_a.id)
    assert wife_second.id not in _parents_of(graph, child_a.id)
    assert wife_second.id in _parents_of(graph, child_b.id)
    assert wife_first.id not in _parents_of(graph, child_b.id)

    out = tmp_path / "branch_a.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
    text = out.read_text(encoding="utf-8")
    assert text.count(f"1 NAME {_WIFE_GIVEN} /{_WIFE_SURNAME}/") == 2
    note_line = next(
        line for line in text.splitlines()
        if line.startswith("1 NOTE Identity kept distinct")
    )
    assert "verify this split is correct" in note_line
    assert "2 DATE 1862" in text and "2 DATE 1890" in text
    _assert_no_dangling_pointers(out)


# ---------------------------------------------------------------------------
# Branch B, end to end: two sheets, day-level disagreement -- one node, the
# note reaching the written GEDCOM, first-seen date in the export.
# ---------------------------------------------------------------------------


def test_branch_b_two_sheets_keep_one_wife_and_note_survives_into_the_gedcom(
    monkeypatch, tmp_path
):
    doc_a = _sheet(_CHILD_A_GIVEN, "1886", _NEAR_DATE_FIRST)
    doc_b = _sheet(_CHILD_B_GIVEN, "1905", _NEAR_DATE_SECOND)
    graph = _run_two_sheet_crawl(monkeypatch, doc_a, doc_b)

    wives = _people_named(graph, _WIFE_GIVEN, _WIFE_SURNAME)
    assert len(wives) == 1, (
        "a day-level disagreement must never split the person (INV-02)"
    )
    wife = wives[0]
    assert wife.birth_year == _NEAR_DATE_FIRST, "the first-seen date must win"
    assert any(
        "Sources disagree on birth date" in note and _NEAR_DATE_SECOND in note
        for note in wife.notes
    )

    out = tmp_path / "branch_b.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
    text = out.read_text(encoding="utf-8")
    assert text.count(f"1 NAME {_WIFE_GIVEN} /{_WIFE_SURNAME}/") == 1
    note_line = next(
        line for line in text.splitlines()
        if line.startswith("1 NOTE Sources disagree on birth date")
    )
    assert _NEAR_DATE_FIRST in note_line and _NEAR_DATE_SECOND in note_line
    assert "Verify against the source documents" in note_line
    # The export carries the first-seen date (GEDCOM month code uppercased).
    assert "2 DATE 1 MAR 1862" in text
    _assert_no_dangling_pointers(out)


# ---------------------------------------------------------------------------
# Branch C -- plurality swap: three sheets, first gives one date, next two
# give a different date. The majority value must win and its note must survive
# into the written GEDCOM.
# ---------------------------------------------------------------------------


def _run_three_sheet_crawl(monkeypatch, doc_a: str, doc_b: str, doc_c: str) -> PersonGraph:
    """Like _run_two_sheet_crawl but with a third sheet -- same monkeypatch
    protocol; the third document url is _DOC_C_URL."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None
    ):
        if (given, surname) == (_HUSBAND_GIVEN, _HUSBAND_SURNAME):
            return [
                SearchHit(document_url=_DOC_A_URL, snippet=doc_a),
                SearchHit(document_url=_DOC_B_URL, snippet=doc_b),
                SearchHit(document_url=_DOC_C_URL, snippet=doc_c),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return {_DOC_A_URL: doc_a, _DOC_B_URL: doc_b, _DOC_C_URL: doc_c}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=_HUSBAND_GIVEN,
        surname=_HUSBAND_SURNAME,
        max_tree_search_depth=1,
        max_requests=15,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, _LOG)


def test_branch_c_plurality_swap_majority_date_wins_and_note_reaches_gedcom(
    monkeypatch, tmp_path
):
    # Three sheets: doc_a gives _NEAR_DATE_FIRST (1 citation), docs b+c give
    # _NEAR_DATE_SECOND (2 citations). The plurality policy must swap to the
    # majority value and record it in the GEDCOM.
    doc_a = _sheet(_CHILD_A_GIVEN, "1886", _NEAR_DATE_FIRST)
    doc_b = _sheet(_CHILD_B_GIVEN, "1905", _NEAR_DATE_SECOND)
    doc_c = _sheet(_CHILD_C_GIVEN, "1912", _NEAR_DATE_SECOND)
    graph = _run_three_sheet_crawl(monkeypatch, doc_a, doc_b, doc_c)

    wives = _people_named(graph, _WIFE_GIVEN, _WIFE_SURNAME)
    assert len(wives) == 1, "plurality swap must never split the person (INV-02)"
    wife = wives[0]
    assert wife.birth_year == _NEAR_DATE_SECOND, (
        "2 citations for the second date must win over 1 for the first"
    )
    note = next(
        (n for n in wife.notes if n.startswith("Sources disagree on birth date")), None
    )
    assert note is not None
    assert _NEAR_DATE_FIRST in note and _NEAR_DATE_SECOND in note
    assert "2 sources" in note
    assert "swapped to plurality value" in note

    out = tmp_path / "branch_c.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
    text = out.read_text(encoding="utf-8")
    assert text.count(f"1 NAME {_WIFE_GIVEN} /{_WIFE_SURNAME}/") == 1
    note_line = next(
        line for line in text.splitlines()
        if line.startswith("1 NOTE Sources disagree on birth date")
    )
    assert _NEAR_DATE_FIRST in note_line and _NEAR_DATE_SECOND in note_line
    assert "swapped to plurality value" in note_line
    assert "Verify against the source documents" in note_line
    # The export carries the plurality winner (GEDCOM month code uppercased).
    assert "2 DATE 18 MAR 1862" in text
    _assert_no_dangling_pointers(out)