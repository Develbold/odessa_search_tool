"""run_crawl's document-capture out-params (R036): the caller passes dicts
in, reads them after -- the CrawlState populate pattern.

document_texts stays INV-01's re-read store keyed by URL; only its
allocation moves (a caller-supplied dict IS the working store, a None
allocates a fresh one exactly as before). snippet_texts collects the
snippet the engine actually processed wherever a hit's processed text
stayed the snippet: full-document fetching off, a fetch that returned
nothing, or the per-person document cap reached -- first processed
snippet wins, a fetched full text supersedes it at review-export time.

Fixture style follows tests/test_crawl_fact_sources_e2e.py: all transport
stubbed, synthetic pool names only.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl, review_export
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import SearchHit

_FGS_URL = "https://example.invalid/fgs_doc.txt"
_FGS_FULL_TEXT = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino     m. 1922\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
)
_FGS_SNIPPET = "Gruneberg Wilhelm 1895 Waldheim - Brauer Anna (snippet only)"
_ALTERNATE_URL = "https://example.invalid/other_doc.txt"


def _config(**overrides) -> CrawlConfig:
    defaults = dict(
        given_name="Wilhelm",
        surname="Gruneberg",
        max_tree_search_depth=0,
        max_requests=50,
        contact="test@example.invalid",
    )
    defaults.update(overrides)
    return CrawlConfig(**defaults)


def _stub_transport(monkeypatch, hits: list[SearchHit], fetch_results: list[str] | None = None):
    """Stub all transport: the subject search returns ``hits``, every other
    search returns nothing, and fetch_document returns the given results
    in order (defaulting to the full FGS text forever)."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        if (g, s) == ("Wilhelm", "Gruneberg"):
            return list(hits)
        return []

    fetch_calls: list[str] = []

    def fake_fetch(session, url, logger):
        fetch_calls.append(url)
        if fetch_results is None:
            return _FGS_FULL_TEXT
        index = min(len(fetch_calls) - 1, len(fetch_results) - 1)
        return fetch_results[index]

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)
    return fetch_calls


def test_fetched_text_lands_in_the_callers_document_texts_dict(monkeypatch):
    """A passed document_texts dict IS the working store: the fetched
    document's url -> full response text lands in the caller's dict."""
    _stub_transport(
        monkeypatch,
        [SearchHit(document_url=_FGS_URL, snippet=_FGS_SNIPPET)],
    )
    document_texts: dict[str, str] = {}
    snippet_texts: dict[str, str] = {}

    graph = crawl.run_crawl(
        _config(), logging.getLogger("test_review_docs"),
        document_texts=document_texts, snippet_texts=snippet_texts,
    )

    assert document_texts == {_FGS_URL: _FGS_FULL_TEXT}
    assert snippet_texts == {}
    # The crawl really extracted from the fetched text: the subject's
    # birth facts came from the full response, not the bare snippet.
    person = next(p for p in graph.people() if p.primary_surname == "Gruneberg")
    assert person.birth_year == "15 Dec 1895"
    assert person.birth_place == "Waldheim"


def test_no_fetch_config_records_the_processed_snippets(monkeypatch):
    """fetch_full_documents=False: every hit's processed text stayed the
    snippet, so snippet_texts records url -> snippet and document_texts
    stays empty."""
    _stub_transport(
        monkeypatch,
        [SearchHit(document_url=_FGS_URL, snippet=_FGS_SNIPPET)],
    )
    document_texts: dict[str, str] = {}
    snippet_texts: dict[str, str] = {}

    crawl.run_crawl(
        _config(fetch_full_documents=False), logging.getLogger("test_review_docs"),
        document_texts=document_texts, snippet_texts=snippet_texts,
    )

    assert document_texts == {}
    assert snippet_texts == {_FGS_URL: _FGS_SNIPPET}


def test_fetched_url_records_no_snippet(monkeypatch):
    """With fetching on, the fetched URL's snippet is never recorded: the
    full text is what the engine processed."""
    _stub_transport(
        monkeypatch,
        [SearchHit(document_url=_FGS_URL, snippet=_FGS_SNIPPET)],
    )
    document_texts: dict[str, str] = {}
    snippet_texts: dict[str, str] = {}

    crawl.run_crawl(
        _config(), logging.getLogger("test_review_docs"),
        document_texts=document_texts, snippet_texts=snippet_texts,
    )

    assert _FGS_URL in document_texts
    assert snippet_texts == {}


def test_fetch_returning_nothing_records_the_snippet(monkeypatch):
    """A fetch that returns nothing leaves the hit on its snippet: the
    snippet is recorded even though fetching was on."""
    _stub_transport(
        monkeypatch,
        [SearchHit(document_url=_FGS_URL, snippet=_FGS_SNIPPET)],
        fetch_results=[""],
    )
    document_texts: dict[str, str] = {}
    snippet_texts: dict[str, str] = {}

    crawl.run_crawl(
        _config(), logging.getLogger("test_review_docs"),
        document_texts=document_texts, snippet_texts=snippet_texts,
    )

    assert document_texts == {}
    assert snippet_texts == {_FGS_URL: _FGS_SNIPPET}


def test_per_person_doc_cap_records_the_snippet(monkeypatch):
    """A per-person document cap of 0 fetches nothing: the hit's processed
    text stays the snippet, so it is recorded."""
    _stub_transport(
        monkeypatch,
        [SearchHit(document_url=_FGS_URL, snippet=_FGS_SNIPPET)],
    )
    document_texts: dict[str, str] = {}
    snippet_texts: dict[str, str] = {}

    crawl.run_crawl(
        _config(max_docs_per_person=0), logging.getLogger("test_review_docs"),
        document_texts=document_texts, snippet_texts=snippet_texts,
    )

    assert document_texts == {}
    assert snippet_texts == {_FGS_URL: _FGS_SNIPPET}


def test_late_fetch_leaves_both_entries_and_document_wins_at_export(monkeypatch, tmp_path):
    """A document fetched mid-run after an earlier snippet-only hit leaves
    BOTH entries (first snippet in snippet_texts, full text in
    document_texts); the review exporter's precedence resolves it -- the
    stored document is the fetched full text, kind=document."""
    _stub_transport(
        monkeypatch,
        [
            # Two hits for the same URL: the first fetch returns nothing
            # (snippet-only), the second (same run) fetches the full text.
            SearchHit(document_url=_FGS_URL, snippet=_FGS_SNIPPET),
            SearchHit(document_url=_FGS_URL, snippet=_FGS_FULL_TEXT),
        ],
        fetch_results=["", _FGS_FULL_TEXT],
    )
    document_texts: dict[str, str] = {}
    snippet_texts: dict[str, str] = {}

    crawl.run_crawl(
        _config(), logging.getLogger("test_review_docs"),
        document_texts=document_texts, snippet_texts=snippet_texts,
    )

    assert document_texts == {_FGS_URL: _FGS_FULL_TEXT}
    assert snippet_texts == {_FGS_URL: _FGS_SNIPPET}

    counts = review_export.export_review(
        PersonGraph(), document_texts, snippet_texts,
        tmp_path / "review.json", tmp_path / "docs",
        subject_given="Wilhelm", subject_surname="Gruneberg",
        review_graphs_dir=None,
        linked_ids=None,
    )
    import json
    index = json.loads((tmp_path / "review.json").read_text(encoding="utf-8"))
    entry = next(e for e in index["documents"] if e["url"] == _FGS_URL)
    assert entry["kind"] == "document", "fetched full text must win over the recorded snippet"
    # The stored text lives in the per-document file, not the index entry.
    stored = json.loads((tmp_path / "docs" / entry["document"]).read_text(encoding="utf-8"))
    assert stored["text"] == _FGS_FULL_TEXT
    assert counts["documents"] == 1 and counts["snippet"] == 0


def test_first_processed_snippet_wins(monkeypatch):
    """Two unfetchable hits for the same URL: the FIRST processed snippet
    is the one recorded (setdefault), not the later one."""
    _stub_transport(
        monkeypatch,
        [
            SearchHit(document_url=_FGS_URL, snippet=_FGS_SNIPPET),
            SearchHit(document_url=_FGS_URL, snippet="a later different snippet"),
        ],
        fetch_results=["", ""],
    )
    document_texts: dict[str, str] = {}
    snippet_texts: dict[str, str] = {}

    crawl.run_crawl(
        _config(), logging.getLogger("test_review_docs"),
        document_texts=document_texts, snippet_texts=snippet_texts,
    )

    assert snippet_texts == {_FGS_URL: _FGS_SNIPPET}


def test_empty_document_url_creates_no_phantom_entry(monkeypatch):
    """The empty string is not a URL: a hit without a document_url records
    nothing in either dict (no phantom '' key for the store to trip on)."""
    _stub_transport(
        monkeypatch,
        [SearchHit(document_url="", snippet=_FGS_SNIPPET)],
    )
    document_texts: dict[str, str] = {}
    snippet_texts: dict[str, str] = {}

    crawl.run_crawl(
        _config(), logging.getLogger("test_review_docs"),
        document_texts=document_texts, snippet_texts=snippet_texts,
    )

    assert document_texts == {}
    assert snippet_texts == {}


def test_run_crawl_without_out_params_behaves_exactly_as_before(monkeypatch):
    """Backward-compat pin: no out-params means a fresh internal store --
    the returned graph must be identical to the out-param run's."""
    _stub_transport(
        monkeypatch,
        [SearchHit(document_url=_FGS_URL, snippet=_FGS_SNIPPET)],
    )
    plain_graph = crawl.run_crawl(_config(), logging.getLogger("test_review_docs"))

    _stub_transport(
        monkeypatch,
        [SearchHit(document_url=_FGS_URL, snippet=_FGS_SNIPPET)],
    )
    document_texts: dict[str, str] = {}
    snippet_texts: dict[str, str] = {}
    out_param_graph = crawl.run_crawl(
        _config(), logging.getLogger("test_review_docs"),
        document_texts=document_texts, snippet_texts=snippet_texts,
    )

    def _shape(graph):
        return sorted(
            (p.id, p.primary_given, p.primary_surname, p.birth_year, p.birth_place)
            for p in graph.people()
        )

    assert _shape(plain_graph) == _shape(out_param_graph)
    assert document_texts == {_FGS_URL: _FGS_FULL_TEXT}
