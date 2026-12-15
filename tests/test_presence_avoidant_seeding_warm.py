"""Warm zero-request battery for S03/T03: pin the presence-avoidant seed
gate's zero-request guarantee and its golden behavior with a red/green
battery, and keep the S01 ground-truth gate green alongside it.

A synthetic "previous export" (a real review index written through the
REAL ``export_review`` writer into tmp_path, carrying a present relative
with a vital fact) is re-run through cli.main under a raising-sentinel
session -- the reexport_cache_only ``_NoNetworkSentinel`` precedent:
``PoliteSession``'s ``requests.Session`` is replaced by a sentinel that
raises on any attribute access, so a live request is structurally
impossible, not merely discouraged.  The test then re-reads the run's own
search log and asserts zero non-``(cached)`` live-request lines, alongside
the golden pins:

  (a) present-suppressed the present-person recall is not re-seeded --
      zero seeded subjects, the name-free summary line reports
      "0 seeded search subject(s)" with the "not re-seeded: already
      present" count;
  (b) zero-requests  the run issues zero live requests (the search log
      carries no non-(cached) GET/POST line, and the sentinel would have
      raised);
  (c) absent-seeds    an absent-person recall still seeds;
  (d) cold-identity   a cold run (no previous export) or a different base
      seeds every full-named person-kind recall exactly as D090 (no
      suppression, no "not re-seeded" count);
  (e) no-auto-clear   the recalls stay live (D076).

INV-05: every name is pooled-synthetic (Otto Weber, Anna Ahrensfeld and
Friedrich Kessler, the same synthetic names the S03 T01/T02 batteries
use); no gitignored corpus, no network.  The recalled persons carry a
distinct surname so their name never leaks into the name-free summary
(whose sidecar path embeds the root's base name "Weber_Otto")."""

from __future__ import annotations

import logging
import re

import pytest

from odessa_tool import cli, crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.http_client import PoliteSession
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import export_review
from odessa_tool.review_verdicts import VerdictStore, store_path_for_index

_LOG = logging.getLogger("test_presence_avoidant_seeding_warm")

_ROOT = ("Otto", "Weber")
_PRESENT_SEED = ("Anna", "Ahrensfeld")
_ABSENT_SEED = ("Friedrich", "Kessler")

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
            "No live request may be issued by the presence-avoidant seed gate."
        )


class _SentinelSession(PoliteSession):
    """A PoliteSession whose underlying ``requests.Session`` is a raising
    sentinel, so a live request is structurally impossible -- the
    reexport_cache_only ``_NoNetworkSentinel`` precedent, restated here
    because the seed gate must spend zero live requests."""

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
    """Write a real previous review export whose subject Otto Weber is
    accompanied by a present person Anna Ahrensfeld carrying a vital birth
    fact (the presence seam reads a vital fact as presence).  Returns
    Anna's id."""
    variant_table = load_variant_table()
    prev_graph = PersonGraph()
    otto = prev_graph.get_or_create_person(_ROOT[0], _ROOT[1], variant_table, 0)
    prev_graph.set_generation_root(otto.id)
    anna = prev_graph.get_or_create_person(_PRESENT_SEED[0], _PRESENT_SEED[1], variant_table, 1)
    prev_graph.merge_person_attrs(otto.id, birth_year="1870")
    prev_graph.merge_person_attrs(anna.id, birth_year="1872")

    export_review(
        prev_graph, {}, {}, _index_path(config), _documents_dir(config),
        subject_given=_ROOT[0], subject_surname=_ROOT[1],
        linked_ids=None, review_graphs_dir=None,
    )
    return anna.id


def _stub_transport(monkeypatch, search_calls) -> None:
    """Every transport is stubbed to return nothing (and record the search
    subject names), so the only subjects this run searches are the root and
    whatever the seed gate keeps.  The sentinel session is the structural
    belt; these stubs make the crawl loop complete without touching the
    session."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None
    ):
        search_calls.append((g, s))
        return []

    def fake_fetch_document(session, url, logger):
        return ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)


def _run_cli(monkeypatch, tmp_path) -> int:
    search_calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, search_calls)
    # The raising-sentinel session: any accidental live request raises.
    monkeypatch.setattr(crawl, "PoliteSession", _SentinelSession)
    exit_code = cli.main([
        "--given", _ROOT[0], "--surname", _ROOT[1],
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
        "--formats", "review",
        # The presence-avoidant seeding gate is orthogonal to the M093
        # blood-affinal traversal gate: run this battery gate-off so it
        # exercises its own mechanism in isolation (the same pre-M093
        # posture the golden pins were recorded under).
        "--no-blood-eligibility-gate",
    ])
    return exit_code


def _search_log_text(tmp_path) -> str:
    logs = sorted(tmp_path.glob("search_log_*.txt"), key=lambda p: p.stat().st_mtime)
    assert logs, "no search log written -- the run did not start?"
    return logs[-1].read_text(encoding="utf-8", errors="replace")


def _seeding_lines(log_text: str) -> list[str]:
    return [line for line in log_text.splitlines() if "Recall seeding:" in line]


def _presence_avoidant_lines(log_text: str) -> list[str]:
    return [line for line in log_text.splitlines() if "Presence-avoidant seeding:" in line]


# ---------------------------------------------------------------------------
# The warm zero-request run and its golden pins
# ---------------------------------------------------------------------------


def test_warm_present_recall_zero_seeds_zero_live_requests(
    tmp_path, monkeypatch,
):
    """The slice demo (warm half): a live person-kind recall whose person is
    already present in the previous export is NOT re-seeded -- zero seeded
    subjects, zero live requests under a raising-sentinel session, the
    name-free summary reports "0 seeded search subject(s)" with the
    "not re-seeded: already present" count, and the recall is never
    auto-cleared (D076)."""
    config = _config(tmp_path)
    _build_previous_export(tmp_path, config)
    store = VerdictStore(_sidecar(config))
    rec = store.record_recall_person(given=_PRESENT_SEED[0], surname=_PRESENT_SEED[1])

    assert _run_cli(monkeypatch, tmp_path) == 0

    # (a) present-suppressed: zero seeded subjects, "not re-seeded" count.
    log_text = _search_log_text(tmp_path)
    summaries = _seeding_lines(log_text)
    assert len(summaries) == 1
    msg = summaries[0]
    assert "1 live recall(s)" in msg
    assert "0 seeded search subject(s)" in msg
    assert "1 not re-seeded: already present" in msg
    assert "0 fact-kind skipped" in msg and "0 partial-name skipped" in msg

    # Name-free: the summary and the per-recall suppression line name the
    # recall's fact_id, never a person name.
    assert _PRESENT_SEED[0] not in msg and _PRESENT_SEED[1] not in msg
    avoidant = _presence_avoidant_lines(log_text)
    assert len(avoidant) == 1
    assert rec["fact_id"] in avoidant[0]
    assert _PRESENT_SEED[0] not in avoidant[0] and _PRESENT_SEED[1] not in avoidant[0]

    # (e) no-auto-clear: the recall is still live (D076).
    assert store.recalls(), "the seed gate must never auto-clear a recall"

    # (b) zero-requests: the run's own search log carries no non-(cached)
    # request line (the sentinel session would have raised on any of them).
    live_lines = _LIVE_LINE.findall(log_text)
    assert live_lines == [], f"live request lines recorded: {live_lines}"


def test_warm_absent_recall_still_seeds(tmp_path, monkeypatch):
    """(c) absent-seeds golden pin: an absent-person recall still seeds even
    in a warm same-base run where another present recall is suppressed.  The
    summary reports one seeded subject and one not-re-seeded, name-free."""
    config = _config(tmp_path)
    _build_previous_export(tmp_path, config)
    store = VerdictStore(_sidecar(config))
    store.record_recall_person(given=_PRESENT_SEED[0], surname=_PRESENT_SEED[1])
    store.record_recall_person(given=_ABSENT_SEED[0], surname=_ABSENT_SEED[1])

    search_calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, search_calls)
    monkeypatch.setattr(crawl, "PoliteSession", _SentinelSession)
    assert cli.main([
        "--given", _ROOT[0], "--surname", _ROOT[1],
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
        "--formats", "review",
        # The absent seed is an out-of-ring person, so the blood gate must
        # be off for the seeding mechanism to be tested in isolation.
        "--no-blood-eligibility-gate",
    ]) == 0

    # The absent person seeds (searched after the root), the present one
    # does not.
    assert _ROOT in search_calls
    assert _ABSENT_SEED in search_calls
    assert _PRESENT_SEED not in search_calls

    log_text = _search_log_text(tmp_path)
    summaries = _seeding_lines(log_text)
    assert len(summaries) == 1
    msg = summaries[0]
    assert "2 live recall(s)" in msg
    assert "1 seeded search subject(s)" in msg
    assert "1 not re-seeded: already present" in msg
    # Name-free: neither recalled person's name leaks into the summary.
    assert _ABSENT_SEED[0] not in msg and _ABSENT_SEED[1] not in msg
    assert _PRESENT_SEED[0] not in msg and _PRESENT_SEED[1] not in msg

    assert store.recalls(), "the seed gate must never auto-clear a recall"


def test_cold_run_byte_identity(tmp_path, monkeypatch):
    """(d) cold-identity golden pin: a cold run (no previous export) seeds
    every full-named person-kind recall exactly as D090 -- no suppression,
    no "not re-seeded" count, no presence-avoidant line."""
    config = _config(tmp_path)
    # No previous export written: a fresh tmp_path is a cold run.
    VerdictStore(_sidecar(config)).record_recall_person(
        given=_PRESENT_SEED[0], surname=_PRESENT_SEED[1],
    )

    search_calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, search_calls)
    monkeypatch.setattr(crawl, "PoliteSession", _SentinelSession)
    assert cli.main([
        "--given", _ROOT[0], "--surname", _ROOT[1],
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
        "--formats", "review",
        # Cold-run identity is the pre-gate shape; keep the blood gate off
        # so this pin tests the cold seeding path, not the blood filter.
        "--no-blood-eligibility-gate",
    ]) == 0

    assert search_calls == [_ROOT, _PRESENT_SEED]

    log_text = _search_log_text(tmp_path)
    summaries = _seeding_lines(log_text)
    assert len(summaries) == 1
    msg = summaries[0]
    assert "1 live recall(s)" in msg
    assert "1 seeded search subject(s)" in msg
    assert "0 not re-seeded: already present" in msg
    # No presence-avoidant suppression line on a cold run.
    assert _presence_avoidant_lines(log_text) == []


def test_different_base_does_not_suppress(tmp_path, monkeypatch):
    """(d) same-base scoping: a previous export for a DIFFERENT root living
    in the same dir does not suppress a recall -- the gate reads only the
    export whose base matches this run's own."""
    config = _config(tmp_path)
    # A different base's export carries Anna, but this run must not read it.
    other = CrawlConfig(
        given_name="Hans", surname="Steinmark",
        max_tree_search_depth=2, max_requests=50,
        contact="test@example.invalid", output_dir=tmp_path,
        fetch_full_documents=False,
    )
    variant_table = load_variant_table()
    other_graph = PersonGraph()
    root = other_graph.get_or_create_person("Hans", "Steinmark", variant_table, 0)
    other_graph.set_generation_root(root.id)
    other_graph.get_or_create_person(_PRESENT_SEED[0], _PRESENT_SEED[1], variant_table, 1)
    other_graph.merge_person_attrs(root.id, birth_year="1860")
    export_review(
        other_graph, {}, {}, tmp_path / f"{other.export_base_name}_review.json",
        tmp_path / f"{other.export_base_name}_review_documents",
        subject_given="Hans", subject_surname="Steinmark",
        linked_ids=None, review_graphs_dir=None,
    )

    VerdictStore(_sidecar(config)).record_recall_person(
        given=_PRESENT_SEED[0], surname=_PRESENT_SEED[1],
    )

    search_calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, search_calls)
    monkeypatch.setattr(crawl, "PoliteSession", _SentinelSession)
    assert cli.main([
        "--given", _ROOT[0], "--surname", _ROOT[1],
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
        "--formats", "review",
        # The recalled person is out-of-ring, so the blood gate must be off
        # for the same-base scoping assertion to exercise the seed gate.
        "--no-blood-eligibility-gate",
    ]) == 0

    assert search_calls == [_ROOT, _PRESENT_SEED]
    log_text = _search_log_text(tmp_path)
    summaries = _seeding_lines(log_text)
    assert len(summaries) == 1
    assert "1 seeded search subject(s)" in summaries[0]
    assert "0 not re-seeded: already present" in summaries[0]
    assert _presence_avoidant_lines(log_text) == []


def test_no_network_sentinel_raises_on_any_live_use():
    """The structural guarantee is real, not a no-op: the sentinel raises on
    ANY attribute access, so a live ``requests`` call through the sentinel
    session is impossible."""
    sentinel = _NoNetworkSentinel()
    with pytest.raises(AssertionError):
        sentinel.get("https://example.invalid/x")
    with pytest.raises(AssertionError):
        sentinel.post("https://example.invalid/x")
