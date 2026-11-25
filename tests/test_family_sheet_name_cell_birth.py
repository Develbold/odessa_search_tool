"""EXTR-01's sibling shape: birth data stated inside a family-sheet name cell.

docs/open_tasks.md section 53 records the shape: a Koblenz family-group
sheet written with a single space between the given-name column and the
birth column lets ``_split_fields`` glue the person's birth date and place
onto the name cell itself (``<Surname>  <Given> <full date> <place>``).
The fused string carries digits, so ``_looks_like_name`` rejects it: the
person fact is dropped while the parent-edge path (which never applied that
shape gate) exports a Person whose name is the whole fused cell.

The fix peels the stated birth data back into the row's own birth fields in
``_row_from_fields``, so:

* the emitted name is a name, and a crawl exports no digit-tainted person;
* the peeled birth date and place are the row's own birth facts, cited by
  the row's own source line like every other field (R015);
* identities that were computed from the fused name are re-derived, because
  the sheet now matches a subject whose cell was fused (the ``mother:`` row
  case below);
* a partially-named row (placeholder name cell plus birth data) keeps its
  name-independent row anchor from T01 while gaining its birth facts.

The peel is narrow: a malformed cell (a trailing remark, a truncated year, a
name carrying digits) is left exactly as parsed -- no birth data is invented.

Synthetic fixtures only (INV-05): every name is from the committed fixture
pool, and no real row text is quoted.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl, extraction
from odessa_tool.config import CrawlConfig
from odessa_tool.extraction import _peel_name_cell_birth, extract_relatives
from odessa_tool.graph import PersonGraph
from odessa_tool.models import SearchHit

_LOG = logging.getLogger("test_family_sheet_name_cell_birth")

_DOC = "https://example.invalid/family_sheet_name_cell_birth.txt"

# Both a wife: row and a mother: (grandparent) row state their own birth date
# and place INSIDE the given-name cell.  Every other row uses the required
# 2+-space column separation.
_HUSBAND_LINE = "husband:   Quellenfeld     Jakob             1865 Sterbweideenstal"
_WIFE_LINE = "wife:      Dornbrunn       Rosina 12 Mar 1879 Arzis"
_CHILD_LINE = "children:  Emil                              1905 Arzis"
_FATHER_LINE = "father:    Quellenfeld     Georg             1845 Sterbweideenstal"
_MOTHER_LINE = "mother:    Woltdammholz        Christine 3 Feb 1848 Arzis"

_SHEET = (
    _HUSBAND_LINE + "\n"
    + _WIFE_LINE + "\n"
    + _CHILD_LINE + "\n"
    + _FATHER_LINE + "\n"
    + _MOTHER_LINE + "\n"
)

_HUSBAND = ("Jakob", "Quellenfeld")


def _facts(result, raw_name: str):
    return [pf for pf in result.person_facts if pf.raw_name == raw_name]


def _edges_to(result, child_name: str):
    return [f for f in result.parent_child_facts if f.child_name == child_name]


# ---------------------------------------------------------------------------
# The wife: name-cell shape
# ---------------------------------------------------------------------------


def test_wife_name_cell_birth_lands_in_its_own_fact():
    result = extract_relatives(_SHEET, *_HUSBAND, _DOC)
    wife = _facts(result, "Rosina Dornbrunn")
    assert len(wife) == 1, [pf.raw_name for pf in result.person_facts]
    fact = wife[0]
    assert fact.birth_year == "12 Mar 1879"
    assert fact.birth_place == "Arzis"


def test_peeled_birth_facts_cite_the_rows_own_source_line():
    result = extract_relatives(_SHEET, *_HUSBAND, _DOC)
    fact = _facts(result, "Rosina Dornbrunn")[0]
    # R015 row evidence: the peeled fields cite exactly the row that stated
    # them, not a fabricated or neighbouring line.
    assert fact.evidence["birth_year"] == _WIFE_LINE
    assert fact.evidence["birth_place"] == _WIFE_LINE


def test_no_person_fact_name_carries_a_date():
    result = extract_relatives(_SHEET, *_HUSBAND, _DOC)
    assert result.person_facts
    for fact in result.person_facts:
        assert not any(ch.isdigit() for ch in fact.raw_name), fact.raw_name


def test_spouse_candidate_uses_the_clean_name_and_birth_data():
    result = extract_relatives(_SHEET, *_HUSBAND, _DOC)
    candidates = [c for c in result.relatives if c.raw_name == "Rosina Dornbrunn"]
    assert len(candidates) == 1, [c.raw_name for c in result.relatives]
    assert candidates[0].birth_year == "12 Mar 1879"
    assert candidates[0].birth_place == "Arzis"


def test_parent_edge_carries_the_clean_name_and_the_rows_birth_data():
    result = extract_relatives(_SHEET, *_HUSBAND, _DOC)
    edges = {f.parent_name: f for f in _edges_to(result, "Emil Quellenfeld")}
    assert "Rosina Dornbrunn" in edges, sorted(edges)
    wife_edge = edges["Rosina Dornbrunn"]
    assert wife_edge.parent_birth_year == "12 Mar 1879"
    assert wife_edge.parent_birth_place == "Arzis"
    # No fused-name parent survives anywhere on the sheet.
    for edge in result.parent_child_facts:
        assert not any(ch.isdigit() for ch in edge.parent_name), edge.parent_name
        assert not any(ch.isdigit() for ch in edge.child_name), edge.child_name


# ---------------------------------------------------------------------------
# The mother: name-cell shape (grandparent row)
# ---------------------------------------------------------------------------


def test_mother_row_name_cell_birth_lands_in_its_own_fact():
    result = extract_relatives(_SHEET, *_HUSBAND, _DOC)
    mother = _facts(result, "Christine Woltdammholz")
    assert len(mother) == 1, [pf.raw_name for pf in result.person_facts]
    assert mother[0].birth_year == "3 Feb 1848"
    assert mother[0].birth_place == "Arzis"
    assert mother[0].evidence["birth_year"] == _MOTHER_LINE

    grandparent_edges = {
        f.parent_name: f for f in _edges_to(result, "Jakob Quellenfeld")
    }
    assert "Christine Woltdammholz" in grandparent_edges
    assert grandparent_edges["Christine Woltdammholz"].parent_birth_year == "3 Feb 1848"


def test_identity_is_rederived_from_the_fused_mother_cell():
    """The fused cell used to hide the sheet from a subject named on it.

    ``is_grandparent`` matches the parsed given/surname cells, so before the
    peel a subject whose row stated ``Christine 3 Feb 1848 Arzis`` was not
    recognized at all and the whole sheet was skipped.  After the peel the
    same document is the subject's own record.
    """
    result = extract_relatives(_SHEET, "Christine", "Woltdammholz", _DOC)
    subject_facts = [pf for pf in result.person_facts if pf.is_subject]
    assert len(subject_facts) == 1, [pf.raw_name for pf in result.person_facts]
    assert subject_facts[0].raw_name == "Christine Woltdammholz"
    assert subject_facts[0].birth_year == "3 Feb 1848"


# ---------------------------------------------------------------------------
# The children-row form of the same collapse
# ---------------------------------------------------------------------------


def test_children_row_name_cell_birth_is_peeled_too():
    """A children row is the same collapse with no surname column.

    ``children:  <Given> <date> <place>`` with a single-space gutter put the
    whole row into the given cell; before the peel that minted a Person whose
    name was ``Christiana 1 Jan 1876 Neu Arcis Quellenfeld`` and no birth data.
    """
    sheet = (
        _HUSBAND_LINE + "\n"
        "wife:      Dornbrunn       Rosina 12 Mar 1879 Arzis\n"
        "children:  Christiana 1 Jan 1876 Neu Arcis\n"
    )
    result = extract_relatives(sheet, *_HUSBAND, _DOC)
    child = _facts(result, "Christiana Quellenfeld")
    assert len(child) == 1, [pf.raw_name for pf in result.person_facts]
    assert child[0].birth_year == "1 Jan 1876"
    assert child[0].birth_place == "Neu Arcis"
    edge = next(
        f for f in result.parent_child_facts if f.child_name == "Christiana Quellenfeld"
    )
    assert edge.child_birth_year == "1 Jan 1876"
    for fact in result.person_facts:
        assert not any(ch.isdigit() for ch in fact.raw_name), fact.raw_name


# ---------------------------------------------------------------------------
# The partially-named row keeps its anchor and gains the birth facts
# ---------------------------------------------------------------------------


def test_partial_name_cell_gains_birth_data_and_keeps_its_row_anchor():
    sheet = (
        _HUSBAND_LINE + "\n"
        "wife:      Dornbrunn       Unknown 12 Mar 1879 Arzis\n"
        + _CHILD_LINE + "\n"
    )
    result = extract_relatives(sheet, *_HUSBAND, _DOC)
    partial = [
        pf for pf in result.person_facts
        if pf.explicit_parts == ("", "Dornbrunn")
    ]
    assert len(partial) == 1, [pf.raw_name for pf in result.person_facts]
    wife = partial[0]
    assert wife.birth_year == "12 Mar 1879"
    assert wife.birth_place == "Arzis"
    # INV-02: the partial identity is still anchored on its own source row,
    # never on the placeholder text.
    assert wife.identity_anchor is not None
    assert wife.identity_anchor.startswith(_DOC + "#family-sheet:")
    edge = next(
        f for f in result.parent_child_facts
        if f.parent_explicit_parts == ("", "Dornbrunn")
    )
    assert edge.parent_birth_year == "12 Mar 1879"
    assert edge.parent_identity_anchor == wife.identity_anchor


# ---------------------------------------------------------------------------
# Negative surface: the peel refuses everything it cannot read confidently
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cell",
    [
        None,
        "",
        "   ",
        "Rosina",                     # no date at all
        "Rosina 12 Mar 1879 d. 1930",  # trailing remark, not a birthplace
        "Rosina 12 Mar 187",          # truncated (3-digit) year
        "Rosina 12 Mar 1879 d.",     # remark tail with no place
        "1879 Rosina 12 Mar 1879",    # name carries a date already
    ],
)
def test_peel_refuses_malformed_name_cells(cell):
    assert _peel_name_cell_birth(cell) is None


def test_properly_separated_rows_are_unchanged():
    """A clean multi-word given name and a proper birth column peel nothing."""
    sheet = (
        _HUSBAND_LINE + "\n"
        "wife:      Dornbrunn       Anna Maria        1879 Arzis\n"
    )
    result = extract_relatives(sheet, *_HUSBAND, _DOC)
    wife = _facts(result, "Anna Maria Dornbrunn")
    assert len(wife) == 1, [pf.raw_name for pf in result.person_facts]
    assert wife[0].birth_year == "1879"
    assert wife[0].birth_place == "Arzis"


@pytest.mark.parametrize(
    ("cell", "expected"),
    [
        ("Rosina 12 Mar 1879 Arzis", ("Rosina", "12 Mar 1879", "Arzis")),
        ("Anna Maria 3 Feb 1848", ("Anna Maria", "3 Feb 1848", None)),
        ("Anna Maria 3 Feb 1848 in Arzis", ("Anna Maria", "3 Feb 1848", "in Arzis")),
        ("? 12 Mar 1879 Arzis", ("?", "12 Mar 1879", "Arzis")),
        ("Rosina 1879 Arzis", ("Rosina", "1879", "Arzis")),
    ],
)
def test_peel_reads_the_documented_shapes(cell, expected):
    assert _peel_name_cell_birth(cell) == expected


def test_parse_is_deterministic_across_a_cleared_memo():
    first = extract_relatives(_SHEET, *_HUSBAND, _DOC)
    extraction._parsed_family_sheets.cache_clear()
    second = extract_relatives(_SHEET, *_HUSBAND, _DOC)

    def snapshot(result):
        return [
            (pf.raw_name, pf.birth_year, pf.birth_place)
            for pf in result.person_facts
        ]

    assert snapshot(first) == snapshot(second)


# ---------------------------------------------------------------------------
# End to end: the crawl exports the clean person, never the fused name
# ---------------------------------------------------------------------------


def _run_crawl(monkeypatch, text: str = _SHEET, url: str = _DOC) -> PersonGraph:
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None
    ):
        if (g, s) == _HUSBAND:
            return [SearchHit(document_url=url, snippet=text)]
        return []

    def fake_fetch_document(session, doc_url, logger):
        return text if doc_url == url else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=_HUSBAND[0],
        surname=_HUSBAND[1],
        max_tree_search_depth=0,
        max_requests=10,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, _LOG)


def test_crawl_mints_the_wife_from_her_clean_name_and_birth_data(monkeypatch):
    graph = _run_crawl(monkeypatch)
    people = [
        p for p in graph.people()
        if p.primary_surname == "Dornbrunn" and p.primary_given == "Rosina"
    ]
    assert len(people) == 1, [(p.primary_given, p.primary_surname) for p in graph.people()]
    wife = people[0]
    assert wife.birth_year == "12 Mar 1879"
    assert wife.birth_place == "Arzis"
    # No digit-tainted person exists anywhere in the exported graph.
    for person in graph.people():
        name = f"{person.primary_given or ''} {person.primary_surname or ''}".strip()
        assert not any(ch.isdigit() for ch in name), name
