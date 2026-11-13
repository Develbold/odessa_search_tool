"""M050/S05 T01: relationship warnings come only from ADMITTED candidates.

An identity-withheld candidate was never admitted as a relationship: the
record never told the engine *which* same-named person it means. Such a
refusal must not leave a warning-shaped ``Not linked as ...`` note on a
Person, because review payloads consume those notes as actionable findings.
The identity decision is recorded on the DEBUG candidate ledger instead
(person IDs and vocabulary only, never document text).

A candidate that passes the identity guard and is *then* rejected by a
genuine chronological or structural check keeps the existing WARNING note --
that is the case where the record names a person the graph knows and the
dates themselves say the edge is impossible.

Both tests drive the REAL crawl relatives loop (``crawl.process_search_hit``,
queue-less) with only extraction stubbed, so the assertions are engine
behaviour rather than a mock. All names come from ``SYNTHETIC_POOL``
(``scripts/scan_personal_data.py``); no real personal data is carried
(INV-05).
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl
from odessa_tool.extraction import ExtractionResult
from odessa_tool.graph import PersonGraph
from odessa_tool.models import RelationCandidate
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_warning_provenance")
_URL = "https://example.invalid/warning-provenance.txt"
_SUBJECT = ("Gottlieb", "Weber")


# ---------------------------------------------------------------------------
# Harness: the real relatives loop, extraction stubbed
# ---------------------------------------------------------------------------

def _run_seam(monkeypatch, graph: PersonGraph, subject, candidates) -> None:
    result = ExtractionResult(relatives=list(candidates))
    monkeypatch.setattr(crawl, "extract_relatives", lambda *a, **k: result)
    crawl.process_search_hit(
        graph, subject, subject.primary_given, subject.primary_surname,
        "stub document text", _URL, 0, config=None,
        variant_table=_VARIANTS, logger=_LOG, queue=None,
    )


def _ledger_lines(caplog) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if "[candidate-ledger]" in record.getMessage()
    ]


def _has_edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str) -> bool:
    return any(
        rel.type == rel_type and {rel.person_a, rel.person_b} == {a_id, b_id}
        for rel in graph.relationships()
    )


def _subject(graph: PersonGraph):
    subject = graph.get_or_create_person(*_SUBJECT, _VARIANTS, 0)
    graph.merge_person_attrs(subject.id, birth_year="1 Jan 1870")
    return subject


def _sibling_candidate(raw_name: str) -> RelationCandidate:
    return RelationCandidate(
        raw_name=raw_name,
        relation_type="sibling",
        role="subject-is-sibling",
        confidence=0.85,
        pattern_name="register_sibling",
        evidence_snippet="register row text that must never reach a warning",
        document_url=_URL,
    )


# ---------------------------------------------------------------------------
# Withheld (never admitted) candidate -> ledger only, no person note
# ---------------------------------------------------------------------------

def test_withheld_date_less_sibling_creates_no_warning_note(monkeypatch, caplog):
    """Two same-named identities exist and the date-less sibling mention
    states nothing that picks one. The identity guard withholds the edge;
    the refusal is a ledger decision, not a ``Not linked as sibling`` note."""
    graph = PersonGraph()
    subject = _subject(graph)
    default_karl = graph.get_or_create_person("Karl", "Weber", _VARIANTS, 1)
    split_karl = graph.get_or_create_person(
        "Karl", "Weber", _VARIANTS, 1, identity_suffix="1878",
    )

    candidate = _sibling_candidate("Karl Weber")
    with caplog.at_level(logging.DEBUG):
        _run_seam(monkeypatch, graph, subject, [candidate])

    assert not _has_edge(graph, subject.id, default_karl.id, "sibling")
    assert not _has_edge(graph, subject.id, split_karl.id, "sibling")

    # The never-admitted candidate leaves no warning-shaped person note on
    # either identity. Both Person nodes stay (INV-03: the edge, never the
    # person).
    assert not any(
        "Not linked as sibling" in note
        for person in (default_karl, split_karl)
        for note in person.notes
    ), "an identity-withheld candidate must not create a relationship warning note"

    withheld = [line for line in _ledger_lines(caplog) if "decision=withhold" in line]
    assert len(withheld) == 1, "the candidate ledger records exactly one decision"
    assert "reason=ambiguous-identity" in withheld[0], (
        "the ledger names the identity reason for the refusal"
    )
    assert "document text" not in caplog.text


# ---------------------------------------------------------------------------
# Admitted candidate rejected by a genuine chronological check -> warning note
# ---------------------------------------------------------------------------

def test_impossible_parent_child_still_creates_its_warning_note(monkeypatch, caplog):
    """The candidate passes identity (a new, unambiguous same-named child) and
    is only then rejected because the child's birth precedes the parent's.
    That is a real chronological mismatch, so the existing WARNING note and
    log line must be preserved -- and the ledger shows the admit before the
    rejection."""
    graph = PersonGraph()
    subject = _subject(graph)  # Gottlieb b. 1 Jan 1870

    candidate = RelationCandidate(
        raw_name="Sterbweiderich Weber",
        relation_type="parent-child",
        role="subject-is-parent-list",
        confidence=0.9,
        pattern_name="family_sheet_parent_child_fact",
        evidence_snippet="family sheet row text",
        document_url=_URL,
        birth_year="1 Jan 1820",  # a child born 50 years before its parent
    )
    with caplog.at_level(logging.DEBUG):
        _run_seam(monkeypatch, graph, subject, [candidate])

    child = next(
        person for person in graph.people() if person.primary_given == "Sterbweiderich"
    )
    assert not _has_edge(graph, subject.id, child.id, "parent-child")

    assert any(
        note.startswith("Not linked as parent-child to Gottlieb Weber")
        and "birth-year gap" in note
        for note in child.notes
    ), "an admitted candidate rejected by a genuine chronological check keeps its note"

    # The record is not silent: the refusal is a WARNING log, unlike the
    # INFO/ledger-only identity refusal above.
    assert any(
        record.levelno == logging.WARNING and "Not linking" in record.getMessage()
        for record in caplog.records
    )

    admits = [line for line in _ledger_lines(caplog) if "decision=admit" in line]
    assert len(admits) == 1, "the candidate passed identity before the structural rejection"
    assert "relation=parent-child" in admits[0]


def test_withheld_candidate_does_not_log_a_warning(monkeypatch, caplog):
    """A never-admitted candidate is a soft refusal: INFO/DEBUG only. The
    WARNING channel belongs to candidates the graph actually knows and the
    dates reject."""
    graph = PersonGraph()
    subject = _subject(graph)
    graph.get_or_create_person("Karl", "Weber", _VARIANTS, 1)
    graph.get_or_create_person("Karl", "Weber", _VARIANTS, 1, identity_suffix="1878")

    with caplog.at_level(logging.DEBUG):
        _run_seam(monkeypatch, graph, subject, [_sibling_candidate("Karl Weber")])

    assert not any(
        record.levelno >= logging.WARNING for record in caplog.records
    ), "withholding an identity-less candidate must not emit a WARNING"
