"""Warm zero-request battery for T04/S02: pin the held-text recovery's
zero-request guarantee and its golden behavior with a red/green battery,
and keep the S01 ground-truth gate green alongside it.

A synthetic "previous export" (review index + documents store + a
fact-kind recall sidecar, all written through the REAL export_review /
VerdictStore APIs into tmp_path) is re-run through cli.main under a
raising-sentinel session -- the reexport_cache_only ``_NoNetworkSentinel``
precedent: ``PoliteSession``'s ``requests.Session`` is replaced by a
sentinel that raises on any attribute access, so a live request is
structurally impossible, not merely discouraged.  The test then re-reads
the run's own search log and asserts zero non-``(cached)`` live-request
lines, alongside the golden pins:

  (a) R036-verbatim   the recovered fact's evidence_text is a substring
                      of the stored document text;
  (b) replayed marker the inherited document is stamped
                      ``replayed_not_fetched`` in the review index;
  (c) not-recoverable a recall whose person is absent is recorded
                      name-free with its reason;
  (d) fill-missing-only an existing (correct) value is never overwritten;
  (e) no auto-clear    the recovered recall stays live (D076).

INV-05: every name is pooled-synthetic (the same Otto/Anna Weber pair the
T02/T03 batteries use); no gitignored corpus, no network."""

from __future__ import annotations

import json
import logging
import re

import pytest

from odessa_tool import cli, crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.http_client import PoliteSession
from odessa_tool.models import FactSource
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import export_review
from odessa_tool.review_verdicts import VerdictStore, store_path_for_index

_LOG = logging.getLogger("test_held_text_recovery_warm")

_ROOT = ("Otto", "Weber")
_WIFE = ("Anna", "Weber")

# The held family sheet: Otto (husband) with wife Anna, whose death
# ("d. 1895") sits here in a *relative's* sheet -- the previous run held
# this text but never searched Anna as a subject (INV-01 subject-relative).
_FGS_URL = "https://example.invalid/held_family_sheet.txt"
_FGS_TEXT = (
    "husband:   Weber           Otto             1 Jan 1870 Arzis\n"
    "wife:      Weber           Anna             2 Feb 1872 Arzis     d. 1895\n"
)

# A live request is any non-`(cached)` GET/POST line the engine logs
# ("GET  #N url" / "POST #N url"); the raising-sentinel session makes even
# one structurally impossible, and this pattern asserts the run's own
# search log records zero of them (the reexport_cache_only precedent).
_LIVE_LINE = re.compile(r"(?:GET|POST) +#\d+ +https?://\S+")


class _NoNetworkSentinel:
    """Replaces PoliteSession's ``requests.Session``; raises on any use."""

    def __getattr__(self, name: str):
        raise AssertionError(
            f"warm battery: attempted live network call via .{name}(). "
            "No live request may be issued by the held-text recovery path."
        )


class _SentinelSession(PoliteSession):
    """A PoliteSession whose underlying ``requests.Session`` is a raising
    sentinel, so a live request is structurally impossible -- the
    reexport_cache_only ``_NoNetworkSentinel`` precedent, restated here
    because the recovery pass must spend zero live requests."""

    def __init__(self, config: CrawlConfig, logger: logging.Logger) -> None:
        super().__init__(config, logger)
        self.session = _NoNetworkSentinel()  # type: ignore[assignment]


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
    """Every transport is stubbed to return nothing, so the only document
    text this run holds is the inherited held sheet and no live request can
    contribute a fact.  The sentinel session is the structural belt; these
    stubs make the crawl loop complete without touching the session."""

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
    # The raising-sentinel session: any accidental live request raises.
    monkeypatch.setattr(crawl, "PoliteSession", _SentinelSession)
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


def _search_log_text(tmp_path) -> str:
    logs = sorted(tmp_path.glob("search_log_*.txt"), key=lambda p: p.stat().st_mtime)
    assert logs, "no search log written -- the run did not start?"
    return logs[-1].read_text(encoding="utf-8", errors="replace")


def _recovery_lines(log_text: str) -> list[str]:
    return [line for line in log_text.splitlines() if "Held-text recovery:" in line]


# ---------------------------------------------------------------------------
# The warm zero-request run and its golden pins
# ---------------------------------------------------------------------------


def test_warm_recovery_zero_live_requests_and_golden_pins(
    tmp_path, monkeypatch,
):
    """The slice demo (warm half): a fact-kind 'death_year missing' recall
    whose person is present, and whose death sits in a relative's already
    held family sheet, is recovered in the next run with zero live requests
    -- under a raising-sentinel session and a zero-live-line assertion from
    the run's own log -- landing with an R036-verbatim citation and a
    ``replayed_not_fetched`` stamp, a not-recoverable recall recorded
    name-free, and the recovered recall never auto-cleared (D076)."""
    config = _config(tmp_path)
    anna_id = _build_previous_export(tmp_path, config)
    store = VerdictStore(_sidecar(config))
    store.record_recall_fact(person_id=anna_id, field="death_year", value="1895")
    # A second recall whose person the export does not list: it must be
    # recorded name-free as not-recoverable, never silently dropped.
    store.record_recall_fact(
        person_id="person-fixture-missing", field="death_year", value="1890"
    )

    assert _run_cli(monkeypatch, tmp_path) == 0

    # (a) R036-verbatim: the recovered death fact cites a verbatim substring
    # of the stored document text, and carries the recovered value.
    index = _load_index(config)
    anna = _person_entry(index, _WIFE[0])
    assert anna is not None, "recovered person absent from the fresh export"
    death = next((f for f in anna["facts"] if f["field"] == "death_year"), None)
    assert death is not None, "death_year fact not recovered"
    assert death["value"] == "1895"
    assert death["document_url"] == _FGS_URL
    assert death["evidence_text"] and death["evidence_text"] in _FGS_TEXT

    # (b) replayed marker: the inherited document is stamped
    # replayed_not_fetched in the review index.
    entry = _documents_entry(index, _FGS_URL)
    assert entry is not None
    assert entry.get("replayed_not_fetched") is True

    # (e) no auto-clear: the recovered recall is still live (D076).
    assert store.recalls(), "the recovery must never auto-clear a recall"

    # Zero live requests: the run's own search log carries no non-(cached)
    # request line (the sentinel session would have raised on any of them).
    log_text = _search_log_text(tmp_path)
    live_lines = _LIVE_LINE.findall(log_text)
    assert live_lines == [], f"live request lines recorded: {live_lines}"

    # (c) not-recoverable, name-free: the absent-person recall is recorded
    # with its reason, and none of the recovery lines leak a name.
    recovery = _recovery_lines(log_text)
    assert any(
        "not recoverable (person not present in previous export)" in line
        for line in recovery
    )
    assert any("1 recovered" in line and "1 not recoverable" in line for line in recovery)
    assert not any(_WIFE[0] in line or _WIFE[1] in line for line in recovery)


def test_fill_missing_only_correct_value_survives(tmp_path, caplog):
    """(d) fill-missing-only golden pin: the recovery fills the missing
    death_year but never overwrites a value already on the person -- an
    existing (correct) birth_year survives a conflicting held-text year."""
    config = _config(tmp_path)
    anna_id = _build_previous_export(tmp_path, config)
    VerdictStore(_sidecar(config)).record_recall_fact(
        person_id=anna_id, field="death_year", value="1895"
    )

    variant_table = load_variant_table()
    graph = PersonGraph()
    anna = graph.get_or_create_person(_WIFE[0], _WIFE[1], variant_table, 0)
    # An existing correct birth year (a different year than the held text
    # states), with a provenance so it carries a tally.
    graph.merge_person_attrs(
        anna.id,
        birth_year="1873",
        fact_sources={
            "birth_year": FactSource("https://example.invalid/prev_birth.txt", "born 1873")
        },
    )

    document_texts: dict[str, str] = {}
    inherited: set[str] = set()
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        crawl._held_text_recovery(
            config, graph, variant_table, _LOG, document_texts, inherited,
        )

    # Death recovered; the existing birth year is untouched (the held text's
    # "2 Feb 1872" states a different year, and the plurality tie keeps the
    # incumbent rather than overwriting it).
    assert anna.death_year == "1895"
    assert anna.birth_year == "1873"


def test_no_network_sentinel_raises_on_any_live_use():
    """The structural guarantee is real, not a no-op: the sentinel raises on
    ANY attribute access, so a live ``requests`` call through the sentinel
    session is impossible."""
    sentinel = _NoNetworkSentinel()
    with pytest.raises(AssertionError):
        sentinel.get("https://example.invalid/x")
    with pytest.raises(AssertionError):
        sentinel.post("https://example.invalid/x")
