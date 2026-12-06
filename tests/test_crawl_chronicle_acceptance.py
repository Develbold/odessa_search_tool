"""M082/S04/T01: crawl-level CHRONICLE acceptance (final integrated scenario).

S03 proved the registry seam in isolation: a chronicle document's subject row
yields a dated ``PersonFact`` and its relationship rows yield review
candidates, never graph edges (D208).  This suite closes the milestone at the
orchestrator, not at that seam:

* ``crawl.run_crawl`` over stubbed transport reads the fetched chronicle and
  the subject node carries the stated birth year, place and sex;
* the document's review-gated candidates, captured into a real
  ``CandidateStore`` and accepted, become the document path's parent-child and
  spouse edges through ``crawl.apply_accepted_candidates`` -- including the
  recorded marriage year;
* a row left ``pending`` reaches nothing (the D208/INV-03 boundary at apply).

The legacy narrative ``PATTERNS`` scanner also runs on this text during the
crawl and may mint its own extraction-seam edges (docs/open_tasks.md section
96, pre-existing and out of scope here).  Every relationship assertion below
therefore identifies the review-gate edge by its ``pattern_name``; it never
asserts the crawl graph is empty of parent/spouse edges.

The fixture is synthetic (INV-05): committed-pool names and places only, in
the chronicle layout's own given-first ``, born`` grammar.  All transport is
stubbed and the on-disk cache is disabled.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool import non_bessarabian as nb
from odessa_tool.candidate_facts import CandidateStore, candidate_stable_id
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table

CHRONICLE_URL = "https://example.invalid/bess/chron/testdorf.txt"

#: Three given-first rows clear the detector's floor.  The first is the
#: subject's own: stated birth, two named parents, a marriage with a year.
CHRONICLE_TEXT = "\n".join(
    [
        "Testdorf village chronicle, 1880-1920",
        "",
        "Anna Mustermann, born 12 Oct 1888 in Testdorf, daughter of Johann "
        "Mustermann and Maria Weber, married Karl Adler in 1910",
        "Johann Adler, born 3 Mar 1890 in Alt Arcis, son of Georg Adler and "
        "Anna Kessler",
        "Maria Weber, born 7 Jul 1894 in Testdorf, daughter of Karl Weber and "
        "Anna Vogt",
    ]
)

SUBJECT = ("Anna", "Mustermann")
_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_crawl_chronicle_acceptance")
_LOG.addHandler(logging.NullHandler())


def _stub_transport(monkeypatch) -> None:
    """Only the subject search finds the chronicle; everyone else finds
    nothing, so the crawl is bounded and spends no real request."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search(
        session, form_config, given, surname, logger, village_filter,
        max_hits, state=None,
    ):
        if (given, surname) == SUBJECT:
            return [SearchHit(document_url=CHRONICLE_URL, snippet=CHRONICLE_TEXT)]
        return []

    def fake_fetch(session, url, logger):
        if url == CHRONICLE_URL:
            return CHRONICLE_TEXT
        return ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)


def _run_crawl(monkeypatch):
    _stub_transport(monkeypatch)
    config = CrawlConfig(
        given_name=SUBJECT[0],
        surname=SUBJECT[1],
        max_tree_search_depth=1,
        max_requests=5,
        contact="test@example.invalid",
        cache_dir=None,
        use_cache=False,
    )
    return crawl.run_crawl(config, _LOG)


def _subject(graph):
    for person in graph.people():
        if person.primary_given == SUBJECT[0] and person.primary_surname == SUBJECT[1]:
            return person
    raise AssertionError("the subject node was not created by the crawl")


def _chronicle_store(tmp_path) -> tuple[CandidateStore, list]:
    """Capture the document's review-gated candidates in a real store."""
    store = CandidateStore(tmp_path / "chronicle_candidates.jsonl")
    result = nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, *SUBJECT, CHRONICLE_URL, candidate_store=store,
    )
    return store, result.candidates


def _accept(store: CandidateStore, candidate) -> None:
    store.set_status(candidate_stable_id(candidate), "accepted")


def _edges_with_pattern(graph, pattern_name: str):
    return [
        rel
        for rel in graph.relationships()
        if rel.evidence.pattern_name == pattern_name
    ]


# ---------------------------------------------------------------------------
# The fetched chronicle's dated fact reaches the subject node
# ---------------------------------------------------------------------------


def test_crawl_reads_the_subject_dated_fact_from_a_fetched_chronicle(monkeypatch):
    graph = _run_crawl(monkeypatch)
    subject = _subject(graph)
    assert subject.birth_year == "1888"
    assert subject.birth_place == "Testdorf"
    assert subject.sex == "F"


# ---------------------------------------------------------------------------
# Accepted candidates become the document path's edges
# ---------------------------------------------------------------------------


def test_accepting_chronicle_candidates_produces_parent_and_marriage_edges(
    monkeypatch, tmp_path,
):
    graph = _run_crawl(monkeypatch)
    store, candidates = _chronicle_store(tmp_path)

    parent_row = next(
        candidate
        for candidate in candidates
        if candidate.kind == "parent-child"
        and candidate.subject_name == "Johann Mustermann"
        and candidate.relative_name == "Anna Mustermann"
    )
    marriage_row = next(
        candidate for candidate in candidates if candidate.kind == "marriage"
    )
    _accept(store, parent_row)
    _accept(store, marriage_row)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)
    assert len(result.applied) == 2, result.counts()

    (parent_edge,) = _edges_with_pattern(
        graph, "non_bessarabian_chronicle_parent_child_candidate",
    )
    assert parent_edge.type == "parent-child"
    subject = _subject(graph)
    parent = next(
        person
        for person in graph.people()
        if person.primary_given == "Johann"
        and person.primary_surname == "Mustermann"
    )
    assert (parent_edge.person_a, parent_edge.person_b) == (parent.id, subject.id)

    (marriage_edge,) = _edges_with_pattern(
        graph, "non_bessarabian_chronicle_marriage_candidate",
    )
    assert marriage_edge.type == "spouse"
    spouse = next(
        person
        for person in graph.people()
        if person.primary_given == "Karl" and person.primary_surname == "Adler"
    )
    assert {marriage_edge.person_a, marriage_edge.person_b} == {subject.id, spouse.id}

    recorded = [
        row for row in graph.recorded_marriages()
        if {row[0], row[1]} == {subject.id, spouse.id} and row[2] == "1910"
    ]
    assert recorded, f"marriage year 1910 not recorded: {graph.recorded_marriages()}"


# ---------------------------------------------------------------------------
# Pending stays pending: no edge at apply (D208/INV-03 boundary)
# ---------------------------------------------------------------------------


def test_pending_chronicle_candidate_adds_no_edge(monkeypatch, tmp_path):
    graph = _run_crawl(monkeypatch)
    store, candidates = _chronicle_store(tmp_path)

    maria_row = next(
        candidate
        for candidate in candidates
        if candidate.kind == "parent-child"
        and candidate.subject_name == "Maria Weber"
        and candidate.relative_name == "Anna Mustermann"
    )
    # Nothing is accepted: the Maria row stays pending through apply.
    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    assert not result.applied
    assert all(outcome.status == "pending" for outcome in result.skipped)

    # The load-bearing D208 boundary: the pending Maria row minted no
    # review-gate edge.  The legacy narrative seam may add its own edge from
    # this text under a different pattern (out of scope, see module note), so
    # the assertion is scoped by the review-gate pattern, never graph-empty.
    assert not _edges_with_pattern(
        graph, "non_bessarabian_chronicle_parent_child_candidate",
    )
