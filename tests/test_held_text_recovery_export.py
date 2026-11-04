"""Offline battery for T03: the held-text recovery's inherited documents
are stamped ``replayed_not_fetched`` in the review export, recovered facts
read as present-with-facts-citing-held-text in the verify-present
checklist (R036), the recovered recall carries the name-free
"recovered from held text, awaiting your clear" marker, and a cold run
stays byte-identical (no flags).

Every test drives the REAL cli.main / run_crawl / export_review /
VerdictStore / audit_missing_people APIs against synthetic fixtures in
tmp_path -- no test reads a gitignored output directory (INV-05: all
names are pooled-synthetic, the same Otto/Anna Weber pair the T02
battery uses)."""

from __future__ import annotations

import json
import logging

from odessa_tool import cli, crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import export_review
from odessa_tool.review_verdicts import VerdictStore, store_path_for_index
from scripts import audit_missing_people as audit

_LOG = logging.getLogger("test_held_text_recovery_export")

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


def _index_path(config: CrawlConfig):
    return config.output_dir / f"{config.export_base_name}_review.json"


def _documents_dir(config: CrawlConfig):
    return config.output_dir / f"{config.export_base_name}_review_documents"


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
    prev_graph.merge_person_attrs(otto.id, birth_year="1870")
    prev_graph.merge_person_attrs(anna.id, birth_year="1872")

    export_review(
        prev_graph, {_FGS_URL: _FGS_TEXT}, {}, _index_path(config), _documents_dir(config),
        subject_given=_ROOT[0], subject_surname=_ROOT[1],
        linked_ids=None, review_graphs_dir=None,
    )
    return anna.id


def _stub_transport(monkeypatch) -> None:
    """All transport stubbed: every search returns nothing and every fetch
    returns empty -- so the only document text this run holds is the
    inherited held sheet, and no live request can contribute a fact."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        return []

    def fake_fetch(session, url, logger):
        return ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)


def _run_cli(monkeypatch, tmp_path) -> int:
    _stub_transport(monkeypatch)
    return cli.main([
        "--given", _ROOT[0], "--surname", _ROOT[1],
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
        "--formats", "review",
    ])


def _load_index(config: CrawlConfig) -> dict:
    return json.loads(_index_path(config).read_text(encoding="utf-8"))


def _documents_entry(index: dict, url: str) -> dict | None:
    return next((e for e in index["documents"] if e["url"] == url), None)


def _person_entry(index: dict, given: str) -> dict | None:
    return next((p for p in index["people"] if p["primary_given"] == given), None)


def _stored_payload(config: CrawlConfig, entry: dict) -> dict:
    return json.loads(
        (_documents_dir(config) / entry["document"]).read_text(encoding="utf-8")
    )


# ---------------------------------------------------------------------------
# The warm export: inherited document stamped replayed_not_fetched, R036
# ---------------------------------------------------------------------------


def test_inherited_document_stamped_replayed_not_fetched_and_cited(
    tmp_path, monkeypatch,
):
    """The slice demo (export half): a cli.main re-run whose held-text
    recovery inherits the previous export's family sheet writes a review
    export that stamps that document ``replayed_not_fetched`` in both the
    index and the per-document payload, and the recovered death fact cites
    text that really appears in the stored document (R036)."""
    config = _config(tmp_path)
    anna_id = _build_previous_export(tmp_path, config)
    VerdictStore(_sidecar(config)).record_recall_fact(
        person_id=anna_id, field="death_year", value="1895"
    )

    assert _run_cli(monkeypatch, tmp_path) == 0

    index = _load_index(config)
    entry = _documents_entry(index, _FGS_URL)
    assert entry is not None, "inherited document missing from the documents store"
    assert entry["kind"] == "document"
    # The inherited document is stamped replayed_not_fetched in the index.
    assert entry.get("replayed_not_fetched") is True

    # ... and in the per-document JSON payload, while its text/shape are
    # untouched (the flag is additive).
    payload = _stored_payload(config, entry)
    assert payload.get("replayed_not_fetched") is True
    assert payload["text"] == _FGS_TEXT
    assert payload["kind"] == "document"

    # R036: the recovered death fact cites a verbatim substring of the
    # stored document text, and the value is the recovered death year.
    anna = _person_entry(index, _WIFE[0])
    assert anna is not None, "recovered person absent from the fresh export"
    death = next((f for f in anna["facts"] if f["field"] == "death_year"), None)
    assert death is not None, "death_year fact not recovered"
    assert death["value"] == "1895"
    assert death["document_url"] == _FGS_URL
    assert death["evidence_text"] and death["evidence_text"] in _FGS_TEXT


def test_verify_present_reads_recovered_person_with_facts_citing_held_text(
    tmp_path, monkeypatch,
):
    """The --verify-present checklist reads the recovered person as
    present-with-facts-citing-held-text (verdict recovered), while the
    recall stays open (no auto-clear -- D076)."""
    config = _config(tmp_path)
    anna_id = _build_previous_export(tmp_path, config)
    store = VerdictStore(_sidecar(config))
    store.record_recall_fact(person_id=anna_id, field="death_year", value="1895")

    assert _run_cli(monkeypatch, tmp_path) == 0

    # The fact-kind recall is still live (not auto-cleared): D076.
    assert store.recalls(), "the recovery must never auto-clear a recall"

    additions = tmp_path / "additions.txt"
    additions.write_text(f"{_WIFE[0]} {_WIFE[1]}\n", encoding="utf-8")
    out_dir = tmp_path / "verify_out"
    out_dir.mkdir()
    report = audit.run_verify_present(
        _index_path(config), additions_path=additions, output_dir=out_dir,
    )

    row = next(
        r for r in report["persons"] if r["filed_given"] == _WIFE[0]
    )
    assert row["verdict"] == "recovered"
    assert row["checks"]["index-present"]["outcome"] == "exact-present"
    facts = row["checks"]["facts-cite-held-text"]
    assert facts["status"] == "pass"
    assert facts["evidence"]["cited-checked"] > 0


def test_recovered_recall_carries_name_free_awaiting_clear_marker(
    tmp_path, caplog,
):
    """The recovered recall carries the name-free 'recovered from held
    text, awaiting your clear' marker -- it reads as recovered, not
    missing, but is never auto-cleared (D076)."""
    config = _config(tmp_path)
    anna_id = _build_previous_export(tmp_path, config)
    VerdictStore(_sidecar(config)).record_recall_fact(
        person_id=anna_id, field="death_year", value="1895"
    )

    variant_table = load_variant_table()
    graph = PersonGraph()
    graph.get_or_create_person(_ROOT[0], _ROOT[1], variant_table, 0)
    document_texts: dict[str, str] = {}
    inherited: set[str] = set()
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        crawl._held_text_recovery(
            config, graph, variant_table, _LOG, document_texts, inherited,
        )

    messages = [r.getMessage() for r in caplog.records]
    assert any(
        "recovered" in m and "from held text, awaiting your clear" in m for m in messages
    ), f"missing the awaiting-clear marker in: {messages}"
    # Name-free: the recovered recall line never carries the person's name.
    assert not any(_WIFE[0] in m for m in messages)


# ---------------------------------------------------------------------------
# Cold run: byte-identical, no replayed_not_fetched flags
# ---------------------------------------------------------------------------


def test_cold_run_produces_no_replayed_not_fetched_flags(tmp_path, monkeypatch):
    """A cold run (no previous export) writes an export with no
    ``replayed_not_fetched`` flag anywhere -- byte-identical to today."""
    config = _config(tmp_path)
    assert _run_cli(monkeypatch, tmp_path) == 0

    index = _load_index(config)
    for entry in index["documents"]:
        assert "replayed_not_fetched" not in entry
    for entry in index["documents"]:
        if entry.get("document") is None:
            continue
        payload = _stored_payload(config, entry)
        assert "replayed_not_fetched" not in payload
