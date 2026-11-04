"""Offline battery for T02/D099 held-text recovery: a live fact-kind
recall whose person is genuinely present in the previous export is
re-derived from already-held full-text documents through the real engine
path (process_search_hit, queue-less) with zero live requests, filling
the recalled field AND every other findable missing vital field with
R036-verbatim citations.  ``merge_person_attrs`` is fill-missing-only, so
an existing value is never overwritten (the S01 floor gate).

Every previous export is written through the REAL ``export_review`` /
``VerdictStore`` APIs into tmp_path -- no test reads a gitignored output
directory (INV-05: all names are pooled-synthetic)."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import export_review
from odessa_tool.review_verdicts import VerdictStore, store_path_for_index

_LOG = logging.getLogger("test_held_text_recovery")

_ROOT = ("Otto", "Weber")
_WIFE = ("Anna", "Weber")

# The held family sheet: Otto (husband) with wife Anna, whose death
# ("d. 1895") sits here in a *relative's* sheet -- the previous run held
# this text but never searched Anna as a subject, so her death was never
# extracted (INV-01 subject-relative).  The recovery re-derives it with
# Anna as subject.
_FGS_URL = "https://example.invalid/held_family_sheet.txt"
_FGS_TEXT = (
    "husband:   Weber           Otto             1 Jan 1870 Arzis\n"
    "wife:      Weber           Anna             2 Feb 1872 Arzis     d. 1895\n"
)


def _config(tmp_path) -> CrawlConfig:
    return CrawlConfig(
        given_name=_ROOT[0],
        surname=_ROOT[1],
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
        output_dir=tmp_path,
        fetch_full_documents=False,
    )


def _sidecar(config: CrawlConfig):
    return store_path_for_index(config.output_dir / f"{config.export_base_name}_review.json")


def _build_previous_export(tmp_path, config: CrawlConfig) -> str:
    """Write a previous review export whose subject Otto Weber has a wife
    Anna Weber present with a birth year but NO death year (the field the
    recall names).  The held family sheet is stored as a kind=document
    entry so the recovery can inherit its text.  Returns Anna's id."""
    variant_table = load_variant_table()
    prev_graph = PersonGraph()
    otto = prev_graph.get_or_create_person(_ROOT[0], _ROOT[1], variant_table, 0)
    prev_graph.set_generation_root(otto.id)
    anna = prev_graph.get_or_create_person(_WIFE[0], _WIFE[1], variant_table, 1)
    # Present with a vital fact each; Anna's death is deliberately absent.
    prev_graph.merge_person_attrs(otto.id, birth_year="1870")
    prev_graph.merge_person_attrs(anna.id, birth_year="1872")

    index_path = config.output_dir / f"{config.export_base_name}_review.json"
    documents_dir = config.output_dir / f"{config.export_base_name}_review_documents"
    export_review(
        prev_graph,
        {_FGS_URL: _FGS_TEXT},
        {},
        index_path,
        documents_dir,
        subject_given=_ROOT[0],
        subject_surname=_ROOT[1],
        linked_ids=None,
        review_graphs_dir=None,
    )
    return anna.id


def _stub_transport(monkeypatch, search_calls, fetch_calls):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None
    ):
        search_calls.append((g, s))
        return []

    def fake_fetch_document(session, url, logger):
        fetch_calls.append(url)
        return ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)


def _person_by_name(graph, name: tuple[str, str]):
    return next(
        (p for p in graph.people() if (p.primary_given, p.primary_surname) == name),
        None,
    )


# ---------------------------------------------------------------------------
# The recovery itself
# ---------------------------------------------------------------------------


def test_fact_recall_recovers_death_from_relative_sheet_zero_requests(
    tmp_path, monkeypatch, caplog,
):
    """The slice demo: a 'death_year missing' recall whose person is
    present, and whose death sits in a relative's already-held family
    sheet, is recovered in the graph with an R036-verbatim citation and
    zero live requests (no document was fetched -- the text was inherited)."""
    config = _config(tmp_path)
    anna_id = _build_previous_export(tmp_path, config)
    VerdictStore(_sidecar(config)).record_recall_fact(
        person_id=anna_id, field="death_year", value="1895"
    )

    search_calls: list[tuple[str, str]] = []
    fetch_calls: list[str] = []
    _stub_transport(monkeypatch, search_calls, fetch_calls)

    document_texts: dict[str, str] = {}
    inherited: set[str] = set()
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(
            config, _LOG, document_texts=document_texts, inherited_document_urls=inherited,
        )

    anna = _person_by_name(graph, _WIFE)
    assert anna is not None
    assert anna.death_year == "1895"

    # R036: the recovered death cites text that really appears in the
    # inherited document.
    source = anna.fact_provenance.get("death_year")
    assert source is not None
    assert source.document_url == _FGS_URL
    assert source.evidence_text and source.evidence_text in _FGS_TEXT

    # Zero live requests: the document was inherited, never fetched, and
    # the root's own (stubbed) search returned nothing.
    assert _FGS_URL not in fetch_calls
    assert search_calls == [_ROOT]

    # The inherited text and url were surfaced to the caller.
    assert document_texts.get(_FGS_URL) == _FGS_TEXT
    assert _FGS_URL in inherited

    # Name-free summary: recovered count, no names.
    summaries = [
        r.getMessage() for r in caplog.records if "Held-text recovery:" in r.getMessage()
    ]
    assert any("1 recovered" in m and "0 not recoverable" in m for m in summaries)
    assert not any("Anna" in m for m in summaries)


def test_fill_missing_only_existing_value_untouched(tmp_path, caplog):
    """The S01 floor gate: the recovery fills the missing death_year but
    never overwrites a value already present on the person -- an existing
    correct birth_year survives a conflicting held-text year (the
    plurality tie keeps the incumbent)."""
    config = _config(tmp_path)
    anna_id = _build_previous_export(tmp_path, config)
    VerdictStore(_sidecar(config)).record_recall_fact(
        person_id=anna_id, field="death_year", value="1895"
    )

    variant_table = load_variant_table()
    graph = PersonGraph()
    anna = graph.get_or_create_person(_WIFE[0], _WIFE[1], variant_table, 0)
    # Existing correct birth year (a different year than the held text
    # states), with a provenance so it carries a tally.
    graph.merge_person_attrs(
        anna.id,
        birth_year="1873",
        fact_sources={"birth_year": FactSource("https://example.invalid/prev_birth.txt", "born 1873")},
    )

    document_texts: dict[str, str] = {}
    inherited: set[str] = set()
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        crawl._held_text_recovery(
            config, graph, variant_table, _LOG, document_texts, inherited,
        )

    # Death recovered; existing birth year untouched -- the held text's
    # "2 Feb 1872" states a different year (1872 vs 1873), and the
    # plurality tie keeps the incumbent rather than overwriting it.
    assert anna.death_year == "1895"
    assert anna.birth_year == "1873"


# ---------------------------------------------------------------------------
# Cold run and not-recoverable reasons
# ---------------------------------------------------------------------------


def test_cold_run_no_previous_export_is_noop(tmp_path, monkeypatch, caplog):
    config = _config(tmp_path)
    # No previous export, and a sidecar that names a fact recall -- the
    # recall is not seeded (person-kind only) and nothing is recovered.
    VerdictStore(_sidecar(config)).record_recall_fact(
        person_id="person-fixture-1", field="death_year", value="1895"
    )
    search_calls: list[tuple[str, str]] = []
    fetch_calls: list[str] = []
    _stub_transport(monkeypatch, search_calls, fetch_calls)

    inherited: set[str] = set()
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG, inherited_document_urls=inherited)

    # No one was recovered: only the root exists, no death fact anywhere.
    assert len(list(graph.people())) == 1
    assert _person_by_name(graph, _WIFE) is None
    assert inherited == set()
    assert not any("Held-text recovery:" in r.getMessage() for r in caplog.records)


def test_recall_for_person_not_present_is_not_recoverable(tmp_path, caplog):
    config = _config(tmp_path)
    _build_previous_export(tmp_path, config)
    # A person id the export does not list.
    VerdictStore(_sidecar(config)).record_recall_fact(
        person_id="person-fixture-missing", field="death_year", value="1895"
    )

    variant_table = load_variant_table()
    graph = PersonGraph()
    graph.get_or_create_person(_ROOT[0], _ROOT[1], variant_table, 0)
    inherited: set[str] = set()
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        crawl._held_text_recovery(config, graph, variant_table, _LOG, {}, inherited)

    assert _person_by_name(graph, _WIFE) is None
    assert any(
        "not recoverable (person not present in previous export)" in r.getMessage()
        for r in caplog.records
    )


def test_recall_whose_field_is_not_in_held_text_is_not_recoverable(tmp_path, caplog):
    config = _config(tmp_path)
    anna_id = _build_previous_export(tmp_path, config)
    # sex is a valid recall field, but the held sheet states no sex for
    # the wife's own row the recovery re-derives -- the field stays missing.
    VerdictStore(_sidecar(config)).record_recall_fact(
        person_id=anna_id, field="death_place", value="Arzis"
    )

    variant_table = load_variant_table()
    graph = PersonGraph()
    graph.get_or_create_person(_ROOT[0], _ROOT[1], variant_table, 0)
    inherited: set[str] = set()
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        crawl._held_text_recovery(config, graph, variant_table, _LOG, {}, inherited)

    assert any(
        "not recoverable (held text lacks the field)" in r.getMessage()
        for r in caplog.records
    )


def test_corrupt_previous_export_degrades_to_no_recovery_not_raise(
    tmp_path, monkeypatch, caplog,
):
    """A corrupt review index must not abort the live crawl: the recovery
    pass degrades to zero work with a name-free warning (the crawl's own
    search still proceeds)."""
    config = _config(tmp_path)
    # A corrupt (non-JSON) previous index in the output dir.
    (config.output_dir / f"{config.export_base_name}_review.json").write_text(
        "{not valid json\n", encoding="utf-8"
    )
    VerdictStore(_sidecar(config)).record_recall_fact(
        person_id="person-fixture-1", field="death_year", value="1895"
    )

    search_calls: list[tuple[str, str]] = []
    fetch_calls: list[str] = []
    _stub_transport(monkeypatch, search_calls, fetch_calls)

    inherited: set[str] = set()
    with caplog.at_level(logging.WARNING, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG, inherited_document_urls=inherited)

    # No crash, no recovery, the root's search still ran.
    assert search_calls == [_ROOT]
    assert inherited == set()
    assert len(list(graph.people())) == 1
    assert any(
        "Held-text recovery skipped: cannot load previous export" in r.getMessage()
        for r in caplog.records
    )
