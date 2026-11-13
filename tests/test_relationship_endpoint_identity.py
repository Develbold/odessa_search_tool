"""M050/S03 T03: the crawl's candidate -> endpoint identity seam.

A ``RelationCandidate`` reaches the crawl's relatives loop carrying (or not
carrying) an explicit endpoint identity. This suite pins the three decisions
that seam now makes, through the REAL engine seam
``crawl.process_search_hit`` (queue-less, the ``_replay`` shape
``review_replay`` uses) with only extraction stubbed:

- an explicit ``identity_suffix`` (T01's register parent pair) wins over the
  same-named default node;
- a dated candidate whose birth data conflicts with the resolved endpoint is
  routed to a distinct identity (never attached to the conflicting node);
- a candidate stating neither birth data nor an identity suffix cannot be
  attached to a default node once the name covers more than one real person
  (withheld edge, DEBUG ledger line, no person note -- M050/S05 T01).

Everything below runs offline and needs no transport: ``process_search_hit``
takes the document text and the extracted candidates directly. Candidate
names are drawn from ``SYNTHETIC_POOL`` (``scripts/scan_personal_data.py``);
no real personal data is carried (INV-05).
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
_LOG = logging.getLogger("test_relationship_endpoint_identity")

_URL = "https://example.invalid/relationship-endpoint-identity.txt"
_SUBJECT = ("Gottlieb", "Weber")
_PARENT_PAIR = "register-parents Johann Weber Mueller Maria"


# ---------------------------------------------------------------------------
# Harness: the real relatives loop, extraction stubbed
# ---------------------------------------------------------------------------

def _sibling_candidate(
    raw_name: str,
    *,
    birth_year: str | None = None,
    birth_place: str | None = None,
    identity_suffix: str | None = None,
    identity_source: str | None = None,
) -> RelationCandidate:
    return RelationCandidate(
        raw_name=raw_name,
        relation_type="sibling",
        role="subject-is-sibling",
        confidence=0.85,
        pattern_name="register_sibling",
        evidence_snippet="register row text that must never reach the ledger",
        document_url=_URL,
        birth_year=birth_year,
        birth_place=birth_place,
        identity_suffix=identity_suffix,
        identity_source=identity_source,
    )


def _subject(graph: PersonGraph):
    subject = graph.get_or_create_person(*_SUBJECT, _VARIANTS, 0)
    graph.merge_person_attrs(subject.id, birth_year="1 Jan 1870", birth_place="Arzis")
    return subject


def _run_seam(monkeypatch, graph: PersonGraph, subject, candidates) -> None:
    result = ExtractionResult(relatives=list(candidates))
    monkeypatch.setattr(crawl, "extract_relatives", lambda *a, **k: result)
    crawl.process_search_hit(
        graph, subject, subject.primary_given, subject.primary_surname,
        "stub document text", _URL, 0, config=None,
        variant_table=_VARIANTS, logger=_LOG, queue=None,
    )


def _has_edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str) -> bool:
    return any(
        rel.type == rel_type and {rel.person_a, rel.person_b} == {a_id, b_id}
        for rel in graph.relationships()
    )


def _assert_endpoints_exist(graph: PersonGraph) -> None:
    known = {p.id for p in graph.people()}
    assert all(
        rel.person_a in known and rel.person_b in known
        for rel in graph.relationships()
    ), "every relationship endpoint must resolve to an existing person"


def _ledger_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "[candidate-ledger]" in r.getMessage()]


def _default_relative(graph: PersonGraph, given: str, surname: str, birth_year: str):
    """Pre-create the same-named default identity a record must NOT fuse
    onto, carrying the conflicting birth year."""
    person = graph.get_or_create_person(given, surname, _VARIANTS, 1)
    graph.merge_person_attrs(person.id, birth_year=birth_year, birth_place="Arzis")
    return person


# ---------------------------------------------------------------------------
# Explicit endpoint identity wins over the default node
# ---------------------------------------------------------------------------

def test_candidate_identity_suffix_wins_over_the_default_node(monkeypatch, caplog):
    graph = PersonGraph()
    subject = _subject(graph)
    default_relative = _default_relative(graph, "Sterbweiderich", "Weber", "1 Jan 1916")

    candidate = _sibling_candidate(
        "Sterbweiderich Weber",
        identity_suffix=_PARENT_PAIR,
        identity_source="parent-pair",
    )
    with caplog.at_level(logging.DEBUG):
        _run_seam(monkeypatch, graph, subject, [candidate])

    variants = graph.identity_variants("Sterbweiderich", "Weber", _VARIANTS)
    assert len(variants) == 1, "the row's parent pair must mint one distinct identity"
    distinct = variants[0]
    assert distinct.id != default_relative.id
    assert distinct.birth_year is None, "a date-less row states no birth data to merge"

    assert _has_edge(graph, subject.id, distinct.id, "sibling"), (
        "the register sibling must attach to the parent-pair identity"
    )
    assert not _has_edge(graph, subject.id, default_relative.id, "sibling"), (
        "the date-less row must not fuse onto the same-named default person"
    )

    admit = [line for line in _ledger_lines(caplog) if "decision=admit" in line]
    assert len(admit) == 1
    assert "reason=identity-suffix" in admit[0]
    assert "identity_source=parent-pair" in admit[0]
    assert "register row text that must never reach the ledger" not in caplog.text
    _assert_endpoints_exist(graph)


# ---------------------------------------------------------------------------
# A dated candidate conflicts with the resolved endpoint -> distinct identity
# ---------------------------------------------------------------------------

def test_conflicting_birth_year_candidate_splits_instead_of_attaching(monkeypatch):
    graph = PersonGraph()
    subject = _subject(graph)
    default_relative = _default_relative(graph, "Sterbweiderich", "Weber", "1 Jan 1916")

    candidate = _sibling_candidate(
        "Sterbweiderich Weber", birth_year="8 May 1878", birth_place="Arzis",
    )
    _run_seam(monkeypatch, graph, subject, [candidate])

    variants = graph.identity_variants("Sterbweiderich", "Weber", _VARIANTS)
    assert len(variants) == 1
    split = variants[0]
    assert split.birth_year == "8 May 1878", "the split identity keeps its own birth year"
    assert not _has_edge(graph, subject.id, default_relative.id, "sibling")
    assert _has_edge(graph, subject.id, split.id, "sibling")
    _assert_endpoints_exist(graph)


def test_identity_suffix_endpoint_conflict_retries_on_birth_data(monkeypatch, caplog):
    """The explicit suffix routed the candidate onto a node that records a
    conflicting birth year; the retry with the candidate's own birth data
    splits it instead of attaching to the contradiction."""
    graph = PersonGraph()
    subject = _subject(graph)
    parent_pair_node = graph.get_or_create_person(
        "Sterbweiderich", "Weber", _VARIANTS, 1, identity_suffix=_PARENT_PAIR,
    )
    graph.merge_person_attrs(
        parent_pair_node.id, birth_year="1 Jan 1916", birth_place="Arzis",
    )

    candidate = _sibling_candidate(
        "Sterbweiderich Weber",
        birth_year="8 May 1878",
        birth_place="Arzis",
        identity_suffix=_PARENT_PAIR,
        identity_source="parent-pair",
    )
    with caplog.at_level(logging.DEBUG):
        _run_seam(monkeypatch, graph, subject, [candidate])

    split = graph.get_or_create_person("Sterbweiderich", "Weber", _VARIANTS, 1)
    assert split.id != parent_pair_node.id
    assert split.birth_year == "8 May 1878"
    assert _has_edge(graph, subject.id, split.id, "sibling")
    assert not _has_edge(graph, subject.id, parent_pair_node.id, "sibling")

    admit = [line for line in _ledger_lines(caplog) if "decision=admit" in line]
    assert len(admit) == 1
    assert "reason=conflict-resolved" in admit[0]
    _assert_endpoints_exist(graph)


def test_unresolvable_endpoint_conflict_withholds_the_edge(monkeypatch, caplog):
    """Neither the explicit suffix nor the birth-data retry lands on a node
    that agrees with the candidate: the edge is withheld, the refusal is
    recorded on the DEBUG candidate ledger, and both Person nodes stay."""
    graph = PersonGraph()
    subject = _subject(graph)
    # The default identity and the suffix identity both already record a
    # conflicting birth year (a first-wins merge can genuinely produce this).
    _default_relative(graph, "Sterbweiderich", "Weber", "1 Jan 1916")
    conflicting = graph.get_or_create_person(
        "Sterbweiderich", "Weber", _VARIANTS, 1, identity_suffix="1878",
    )
    graph.merge_person_attrs(conflicting.id, birth_year="1 Jan 1916")

    candidate = _sibling_candidate(
        "Sterbweiderich Weber",
        birth_year="8 May 1878",
        identity_suffix="1878",
        identity_source="parent-pair",
    )
    with caplog.at_level(logging.DEBUG):
        _run_seam(monkeypatch, graph, subject, [candidate])

    assert not any(
        rel.type == "sibling" and subject.id in (rel.person_a, rel.person_b)
        for rel in graph.relationships()
    ), "a contradictory endpoint must not receive the edge"
    assert not any(
        note.startswith("Not linked as sibling to Gottlieb Weber")
        for note in conflicting.notes
    ), (
        "a never-admitted candidate records the refusal on the ledger, not as a "
        "warning-shaped person note"
    )

    withheld = [line for line in _ledger_lines(caplog) if "decision=withhold" in line]
    assert len(withheld) == 1
    assert "reason=endpoint-conflict" in withheld[0]
    _assert_endpoints_exist(graph)


# ---------------------------------------------------------------------------
# Identity-less candidates cannot pick a default when the name is ambiguous
# ---------------------------------------------------------------------------

def test_data_less_candidate_cannot_attach_when_two_identities_exist(monkeypatch, caplog):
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
    assert not any(
        note.startswith("Not linked as sibling to Gottlieb Weber")
        for note in default_karl.notes
    ), "a never-admitted candidate must not leave a warning-shaped person note"

    withheld = [line for line in _ledger_lines(caplog) if "decision=withhold" in line]
    assert len(withheld) == 1
    assert "reason=ambiguous-identity" in withheld[0]
    _assert_endpoints_exist(graph)


def test_data_less_candidate_still_attaches_when_only_one_identity_exists(monkeypatch):
    """Non-vacuity control: an unambiguous single-person name keeps the
    pre-M050 behaviour -- a data-less sibling row attaches to the default."""
    graph = PersonGraph()
    subject = _subject(graph)
    only_karl = graph.get_or_create_person("Karl", "Weber", _VARIANTS, 1)

    candidate = _sibling_candidate("Karl Weber")
    _run_seam(monkeypatch, graph, subject, [candidate])

    assert _has_edge(graph, subject.id, only_karl.id, "sibling")
    assert len(graph.identity_variants("Karl", "Weber", _VARIANTS)) == 0
    _assert_endpoints_exist(graph)
