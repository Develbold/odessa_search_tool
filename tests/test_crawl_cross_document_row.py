"""Crawl-level acceptance for the cross-document family-row merge (M057/S03).

Graph-level tests (tests/test_identity_cross_document_row.py) prove the
predicate over a hand-built ``PersonGraph``. This module proves the same
merge through the REAL ``crawl.run_crawl`` orchestrator, with transport
stubbed exactly as tests/test_crawl_direct_first.py does:

  - the post-crawl family-consistency pass sees the finished,
    document-complete graph (both transcription rows ingested);
  - the merge runs before the birth/death link and export, and only one
    survivor reaches the returned graph;
  - the rollback flag ``CrawlConfig.merge_cross_document_rows=False``
    (``--no-cross-document-row-merge``) leaves both transcriptions intact;
  - the twin guard holds end to end: one document asserting both names
    keeps two people in both flag states;
  - a partial (year-only) birth date refuses at crawl level too.

The ledger is the crawl's only merge-observability surface: the pass writes
one DEBUG ``[family-consistency]`` line per correction, and this module
captures those lines off the logger handed to ``run_crawl``.

INV-05: every name is invented and every URL is ``example.invalid`` -- no
real personal data enters this file.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

# ---------------------------------------------------------------------------
# Synthetic two-transcription family sheet (INV-05)
# ---------------------------------------------------------------------------

_URL_DOC_A = "https://example.invalid/row_transcription_a.txt"
_URL_DOC_B = "https://example.invalid/row_transcription_b.txt"
_URL_TWIN = "https://example.invalid/row_twin_sheet.txt"

# The couple both documents agree on, plus two co-children they both list.
# Two co-children are the predicate's structural requirement beyond the pair.
_SHEET_HEAD = (
    "husband:   Brenner        Sterbweiderich        1 Mar 1880 Sarata\n"
    "wife:      Keller         Marta            2 Apr 1884 Sarata\n"
)
_CO_CHILDREN = (
    "children:                 Emma             1 Jun 1921 Sarata\n"
    "children:                 Karl             3 Jul 1923 Sarata\n"
)

# The measured shape: one family-sheet row transcribed twice, disagreeing on
# the middle name, with the identical FULL birth date (day/month/year) and
# place, so the predicate's date clauses hold and only the given name differs.
_DOC_A_TEXT = _SHEET_HEAD + (
    "children:                 Otto Emil        15 Apr 1919 Sarata\n"
    + _CO_CHILDREN
)
_DOC_B_TEXT = _SHEET_HEAD + (
    "children:                 Otto Oskar       15 Apr 1919 Sarata\n"
    + _CO_CHILDREN
)

# Twin control: ONE document lists both names as children of the same couple
# on the same day -- the positive statement of two people the twin guard must
# honour.
_TWIN_TEXT = _SHEET_HEAD + (
    "children:                 Otto Emil        15 Apr 1919 Sarata\n"
    "children:                 Otto Oskar       15 Apr 1919 Sarata\n"
    + _CO_CHILDREN
)

# Partial-date control: the same pair with only a birth YEAR stated. A
# year-only date is the twin-ambiguous shape, so the predicate refuses.
_DOC_A_YEAR_ONLY = _SHEET_HEAD + (
    "children:                 Otto Emil        1919 Sarata\n"
    + _CO_CHILDREN
)
_DOC_B_YEAR_ONLY = _SHEET_HEAD + (
    "children:                 Otto Oskar       1919 Sarata\n"
    + _CO_CHILDREN
)

_SHARED_BIRTH_DATE = "15 Apr 1919"
_COUPLE = ("Sterbweiderich", "Brenner")
_LOG = logging.getLogger("test_crawl_cross_document_row")

# ---------------------------------------------------------------------------
# Stubbed transport + ledger capture
# ---------------------------------------------------------------------------


class _LedgerCapture(logging.Handler):
    """Collect the pass's name-free DEBUG ledger lines."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if "[family-consistency]" in message:
            self.lines.append(message)


def _run_crawl(
    monkeypatch,
    *,
    documents: dict[str, str],
    merge: bool,
) -> tuple[object, list[str]]:
    """Run the real orchestrator over the supplied documents; return the
    finished ``PersonGraph`` and the captured family-consistency ledger."""
    hits = [SearchHit(document_url=url, snippet=text) for url, text in documents.items()]

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits,
        state=None,
    ):
        if (given, surname) == _COUPLE:
            return list(hits)
        return []

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=_COUPLE[0],
        surname=_COUPLE[1],
        # One category, shallow depth: the two documents are the subject's
        # own hits, and every discovered child searches to no hits.
        max_tree_search_depth=1,
        max_generations=2,
        max_requests=50,
        contact="test@example.invalid",
        use_cache=False,
        cache_dir=None,
        # Keep the module side-effect free: the kinship export writes files.
        kinship_graph=False,
        merge_cross_document_rows=merge,
    )

    capture = _LedgerCapture()
    _LOG.addHandler(capture)
    _LOG.setLevel(logging.DEBUG)
    try:
        graph = crawl.run_crawl(config, _LOG)
    finally:
        _LOG.removeHandler(capture)
    return graph, capture.lines


# ---------------------------------------------------------------------------
# Graph assertions
# ---------------------------------------------------------------------------


def _people_with_birth(graph, birth_year: str):
    return [person for person in graph.people() if person.birth_year == birth_year]


def _person(graph, given: str):
    matches = [person for person in graph.people() if person.primary_given == given]
    assert len(matches) == 1, (
        f"expected exactly one {given}, got {[p.display_name() for p in matches]}"
    )
    return matches[0]


def _parent_document_urls(graph, parent_id: str, child_id: str) -> set[str]:
    return {
        rel.evidence.document_url
        for rel in graph.relationships()
        if rel.type == "parent-child"
        and rel.person_a == parent_id
        and rel.person_b == child_id
    }


def _cross_document_row_lines(lines: list[str]) -> list[str]:
    return [line for line in lines if "reason=cross-document-row" in line]


def _assert_two_transcriptions_keep_both_documents(
    graph, birth_year: str = _SHARED_BIRTH_DATE,
) -> None:
    """The pair survived the crawl as two differently-named identities, each
    with the same parent pair -- i.e. the only thing separating them is the
    predicate the caller is testing (flag / twin guard / partial date)."""
    first, second = _people_with_birth(graph, birth_year)
    assert {first.primary_given, second.primary_given} == {"Otto Emil", "Otto Oskar"}
    father = _person(graph, "Sterbweiderich")
    mother = _person(graph, "Marta")
    for person in (first, second):
        assert set(graph.parents_of(person.id)) == {father.id, mother.id}


# ---------------------------------------------------------------------------
# 1. The merge runs end to end in the real orchestrator
# ---------------------------------------------------------------------------


def test_two_documents_one_row_merge_to_one_survivor(monkeypatch):
    documents = {_URL_DOC_A: _DOC_A_TEXT, _URL_DOC_B: _DOC_B_TEXT}
    graph, ledger = _run_crawl(monkeypatch, documents=documents, merge=True)

    survivors = _people_with_birth(graph, _SHARED_BIRTH_DATE)
    assert len(survivors) == 1, (
        "expected the two transcriptions to merge into one node, got "
        f"{[p.display_name() for p in survivors]}"
    )
    survivor = survivors[0]

    # Both spellings landed on the survivor (the merge unions given_names).
    assert survivor.given_names == {"Otto Emil", "Otto Oskar"}

    # The birth fact's document provenance names BOTH documents: each row
    # stated the same full date, and the merge moves the duplicate's date
    # tallies onto the keeper (graph._date_tallies is the D075 corroboration
    # store behind fact_provenance).
    birth_tallies = graph._date_tallies.get(survivor.id, {}).get("birth_year", {})
    assert birth_tallies.get(_SHARED_BIRTH_DATE) == {_URL_DOC_A, _URL_DOC_B}

    # The single winning citation is one of the two rows and names the date.
    birth_source = survivor.fact_provenance["birth_year"]
    assert birth_source.document_url in {_URL_DOC_A, _URL_DOC_B}
    assert _SHARED_BIRTH_DATE in birth_source.evidence_text

    # Both documents' parent-child evidence survived the merge: this identity
    # is backed by both transcriptions, for both parents.
    father = _person(graph, "Sterbweiderich")
    mother = _person(graph, "Marta")
    for parent in (father, mother):
        assert _parent_document_urls(graph, parent.id, survivor.id) == {
            _URL_DOC_A, _URL_DOC_B,
        }

    # The crawl's ledger reported exactly one cross-document-row merge, and
    # the reviewer note names both spellings (name-only, no document text).
    merges = _cross_document_row_lines(ledger)
    assert len(merges) == 1
    assert f"person={survivor.id}" in merges[0]
    notes = [note for note in survivor.notes if "verify this merge is correct" in note]
    assert len(notes) == 1
    assert "'Otto Emil'" in notes[0] and "'Otto Oskar'" in notes[0]
    assert "children:" not in notes[0]


# ---------------------------------------------------------------------------
# 2. The rollback flag keeps both transcriptions
# ---------------------------------------------------------------------------


def test_rollback_flag_keeps_both_transcriptions(monkeypatch):
    documents = {_URL_DOC_A: _DOC_A_TEXT, _URL_DOC_B: _DOC_B_TEXT}
    graph, ledger = _run_crawl(monkeypatch, documents=documents, merge=False)

    assert len(_people_with_birth(graph, _SHARED_BIRTH_DATE)) == 2
    _assert_two_transcriptions_keep_both_documents(graph)
    assert _cross_document_row_lines(ledger) == []


# ---------------------------------------------------------------------------
# 3. Twin control: one document asserting both is two people
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("merge", [True, False])
def test_one_document_asserting_both_names_keeps_two_people(monkeypatch, merge):
    graph, ledger = _run_crawl(
        monkeypatch, documents={_URL_TWIN: _TWIN_TEXT}, merge=merge,
    )

    assert len(_people_with_birth(graph, _SHARED_BIRTH_DATE)) == 2
    _assert_two_transcriptions_keep_both_documents(graph)
    # The refusal reason is specifically the twin guard: one document asserts
    # both rows, so their parent-child edge documents INTERSECT.
    first, second = _people_with_birth(graph, _SHARED_BIRTH_DATE)
    for parent in (_person(graph, "Sterbweiderich"), _person(graph, "Marta")):
        shared = (
            _parent_document_urls(graph, parent.id, first.id)
            & _parent_document_urls(graph, parent.id, second.id)
        )
        assert shared == {_URL_TWIN}
    assert _cross_document_row_lines(ledger) == []


# ---------------------------------------------------------------------------
# 4. Negative control: a year-only birth date refuses at crawl level
# ---------------------------------------------------------------------------


def test_year_only_birth_date_refuses_the_merge(monkeypatch):
    documents = {_URL_DOC_A: _DOC_A_YEAR_ONLY, _URL_DOC_B: _DOC_B_YEAR_ONLY}
    graph, ledger = _run_crawl(monkeypatch, documents=documents, merge=True)

    assert len(_people_with_birth(graph, "1919")) == 2
    _assert_two_transcriptions_keep_both_documents(graph, "1919")
    assert _cross_document_row_lines(ledger) == []
