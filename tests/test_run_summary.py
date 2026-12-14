"""Terminal run-summary telemetry (R145 / FR-06).

The crawl's closing tally -- final people, relationships, requests used,
cache-served count, budget and category count -- is otherwise only readable
by hand-parsing the terminal ``"Crawl finished:"`` log line, which log
rotation can lose.  These tests pin the persisted
``<export_base_name>_run_summary.json`` artefact: six fixed-key-order integer
counts with no person text anywhere (INV-05), written under the M072
non-fatal artefact contract, next to the tier histogram, the search outcomes
and the fetch outcomes.

All names below are synthetic fixtures; no real personal data (INV-05).
"""

from __future__ import annotations

import json
import logging
import re

import pytest
import requests

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph_export import export_graphml
from odessa_tool.models import SearchHit

_LOGGER = logging.getLogger("test_run_summary")

RUN_SUMMARY_KEYS = [
    "people",
    "relationships",
    "requests",
    "cache_served",
    "budget",
    "categories",
]


# ----------------------------------------------------------------------
# crawl.write_run_summary: the persisted artefact's contract
# ----------------------------------------------------------------------


def _summary() -> dict:
    return {
        "people": 3,
        "relationships": 2,
        "requests": 10,
        "cache_served": 4,
        "budget": 50,
        "categories": 2,
    }


def _write_summary(tmp_path, summary=None, directory="fresh-output"):
    path = tmp_path / directory / f"Weber_Otto{crawl.RUN_SUMMARY_SUFFIX}"
    payload = crawl.write_run_summary(summary if summary is not None else _summary(), path)
    return payload, path


def test_writer_suffix_is_the_documented_name():
    assert crawl.RUN_SUMMARY_SUFFIX == "_run_summary.json"


def test_writer_creates_the_parent_directory(tmp_path):
    _, path = _write_summary(tmp_path)
    assert path.is_file()
    assert path.parent == tmp_path / "fresh-output"


def test_writer_has_fixed_top_level_key_order_and_trailing_newline(tmp_path):
    _, path = _write_summary(tmp_path)
    raw = path.read_bytes()
    assert list(json.loads(raw)) == RUN_SUMMARY_KEYS
    assert raw.endswith(b"\n")


def test_writer_is_byte_identical_across_two_writes(tmp_path):
    _, first = _write_summary(tmp_path / "a", directory="one")
    _, second = _write_summary(tmp_path / "b", directory="two")
    assert first.read_bytes() == second.read_bytes()


def test_writer_returns_the_payload_it_wrote(tmp_path):
    payload, path = _write_summary(tmp_path)
    assert payload == json.loads(path.read_text(encoding="utf-8"))
    assert payload == _summary()


def test_writer_shape_is_counts_only(tmp_path):
    """Every persisted value is an integer: no person name, birth/death value
    or row text can reach the artefact (INV-05-safe)."""
    _, path = _write_summary(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert list(payload) == RUN_SUMMARY_KEYS
    # Flat, counts-only: every value is an integer and no value is a string,
    # so no person name, value or row text can ride along (INV-05-safe).
    for key, value in payload.items():
        assert isinstance(value, int) and not isinstance(value, bool), key
    assert not any(isinstance(value, str) for value in payload.values())


def test_writer_persists_only_the_six_documented_keys(tmp_path):
    """Extra caller keys are dropped by the writer, so the on-disk key order
    (and therefore the bytes) stay fixed by the writer, not the caller."""
    noisy = dict(_summary(), note="not-a-count")
    _, path = _write_summary(tmp_path, summary=noisy)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert list(payload) == RUN_SUMMARY_KEYS
    assert "not-a-count" not in path.read_text(encoding="utf-8")


def test_writer_tolerates_zero_counts(tmp_path):
    """A genuinely empty run persists honest zeroes, not fabricated counts."""
    zeros = {key: 0 for key in RUN_SUMMARY_KEYS}
    payload, path = _write_summary(tmp_path, summary=zeros)
    assert payload == zeros
    assert json.loads(path.read_text(encoding="utf-8")) == zeros


# ----------------------------------------------------------------------
# Crawl wiring: REAL run_crawl + REAL fetch seam, stubbed transport
# ----------------------------------------------------------------------

_ROOT_DOC_URL = "https://example.invalid/otto_family.txt"
_ROOT_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
)
_CHILD_DOC_URL = "https://example.invalid/karl_family.txt"
_CHILD_TEXT = (
    "husband:   Weber           Karl             1 Jan 1925 Arzis\n"
    "wife:      Kessler         Lydia            1 Jan 1927 Arzis\n"
)

_CRAWL_LOG = logging.getLogger("test_run_summary_crawl")

_FINISHED_RE = re.compile(
    r"Crawl finished: (\d+) people, (\d+) relationships, "
    r"(\d+) requests used \((\d+) served from cache\)\."
)


class _Response:
    def __init__(self, text: str = "", url: str = ""):
        self.status_code = 200
        self.text = text
        self.url = url
        self.headers = {"Content-Type": "text/plain"}

    def raise_for_status(self) -> None:
        pass


def _install_real_fetch_transport(monkeypatch) -> None:
    """Stub form discovery, category search and the inner HTTP transport;
    leave the real ``crawl.fetch_document`` (``site.fetch_document``) and
    ``PoliteSession.get`` running, so the session request/cache counters the
    summary reports are incremented by the code the live crawl runs."""

    def discover_form(session, logger):
        return {}

    def search_all_categories(
        session, form_config, given, surname, logger,
        village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Otto", "Weber"):
            hits = [SearchHit(document_url=_ROOT_DOC_URL, snippet="")]
        elif (given, surname) == ("Karl", "Weber"):
            hits = [SearchHit(document_url=_CHILD_DOC_URL, snippet="")]
        else:
            hits = []
        # Mirror the real seam's per-category telemetry record.
        session.search_outcomes.append({
            "category": "Bessarabian Collection",
            "orders": [f"{given} {surname}", f"{surname} {given}"],
            "orders_attempted": 2,
            "hits": len(hits),
            "kept": len(hits),
            "outcome": "kept" if hits else "empty",
        })
        return hits

    def fake_get(self, url, **kwargs):
        if url == _ROOT_DOC_URL:
            return _Response(_ROOT_TEXT, url=url)
        if url == _CHILD_DOC_URL:
            return _Response(_CHILD_TEXT, url=url)
        raise AssertionError(f"unexpected live request: {url}")

    monkeypatch.setattr(crawl, "discover_form", discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", search_all_categories)
    # Patch the inner requests transport, not PoliteSession.get, so the real
    # PoliteSession counter/cache path still runs (request_count,
    # cache_hit_count, the on-disk cache).
    monkeypatch.setattr(requests.Session, "get", fake_get)


def _crawl_config(
    tmp_path,
    *,
    base="results",
    max_requests=50,
    use_cache=False,
    cache_dir=None,
):
    return CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=2,
        max_requests=max_requests,
        request_delay_seconds=0.0,
        contact="test@example.invalid",
        output_dir=tmp_path / base,
        cache_dir=cache_dir if cache_dir is not None else tmp_path / "cache",
        use_cache=use_cache,
    )


def _finished_counts(messages) -> tuple[int, int, int, int]:
    for message in messages:
        match = _FINISHED_RE.search(message)
        if match:
            return tuple(int(value) for value in match.groups())
    raise AssertionError(f"no 'Crawl finished:' line in {messages!r}")


def _summary_path(tmp_path, base="results"):
    return tmp_path / base / f"Weber_Otto{crawl.RUN_SUMMARY_SUFFIX}"


def _graph_shape(graph):
    people = sorted(person.display_name() for person in graph.people())
    relationships = sorted(
        (rel.type, rel.person_a, rel.person_b) for rel in graph.relationships()
    )
    return people, relationships


def test_crawl_writes_run_summary_next_to_the_other_artefacts(
    tmp_path, monkeypatch, caplog
):
    _install_real_fetch_transport(monkeypatch)
    config = _crawl_config(tmp_path)

    with caplog.at_level(logging.INFO, logger=_CRAWL_LOG.name):
        graph = crawl.run_crawl(config, _CRAWL_LOG)

    output_dir = tmp_path / "results"
    summary_path = output_dir / f"Weber_Otto{crawl.RUN_SUMMARY_SUFFIX}"
    histogram_path = output_dir / f"Weber_Otto{crawl.TIER_HISTOGRAM_SUFFIX}"
    search_path = output_dir / f"Weber_Otto{crawl.SEARCH_OUTCOMES_SUFFIX}"
    fetch_path = output_dir / f"Weber_Otto{crawl.FETCH_OUTCOMES_SUFFIX}"

    assert summary_path.is_file()
    assert (
        summary_path.parent
        == histogram_path.parent
        == search_path.parent
        == fetch_path.parent
    )
    assert histogram_path.is_file() and search_path.is_file() and fetch_path.is_file()

    payload = json.loads(summary_path.read_text(encoding="utf-8"))
    assert list(payload) == RUN_SUMMARY_KEYS
    assert all(isinstance(value, int) for value in payload.values())

    messages = [record.getMessage() for record in caplog.records]
    finished_people, finished_relationships, finished_requests, finished_cached = (
        _finished_counts(messages)
    )

    # The artefact reports exactly the terminal "Crawl finished:" counts and
    # the finished graph they were built from.
    assert payload["people"] == finished_people == len(list(graph.people()))
    assert payload["relationships"] == (
        finished_relationships
    ) == len(list(graph.relationships()))
    assert payload["requests"] == finished_requests
    assert payload["requests"] > 0  # the real fetch seam issued a live request
    assert payload["cache_served"] == finished_cached
    assert payload["budget"] == config.max_requests

    # categories matches the persisted per-category search outcome records.
    search_payload = json.loads(search_path.read_text(encoding="utf-8"))
    assert payload["categories"] == len(search_payload["categories"])

    assert any(
        message.startswith("Wrote run summary:")
        and str(summary_path) in message
        and f"({payload['people']} people, {payload['relationships']} relationships, "
        f"{payload['requests']} requests, {payload['cache_served']} cache-served, "
        f"budget {payload['budget']}, {payload['categories']} categories)"
        in message
        for message in messages
    ), messages

    # INV-05: the artefact carries no person name.
    serialized = summary_path.read_text(encoding="utf-8")
    for forbidden in ("Otto", "Weber", "Anna", "Mueller", "Karl", "Kessler", "Lydia"):
        assert forbidden not in serialized, forbidden


def test_summary_reports_session_counters_including_cache_served(
    tmp_path, monkeypatch, caplog
):
    """A warm-cache replay reports zero live requests and non-zero
    cache-served, matching the terminal line -- the summary reports the
    session's counters, not a fabricated estimate."""
    _install_real_fetch_transport(monkeypatch)
    cache_dir = tmp_path / "shared-cache"

    # Cold run populates the cache; its counts are not under test here.
    crawl.run_crawl(
        _crawl_config(tmp_path, base="cold", use_cache=True, cache_dir=cache_dir),
        _CRAWL_LOG,
    )

    caplog.clear()
    with caplog.at_level(logging.INFO, logger=_CRAWL_LOG.name):
        crawl.run_crawl(
            _crawl_config(tmp_path, base="warm", use_cache=True, cache_dir=cache_dir),
            _CRAWL_LOG,
        )

    payload = json.loads(_summary_path(tmp_path, base="warm").read_text(encoding="utf-8"))
    messages = [record.getMessage() for record in caplog.records]
    finished_people, finished_relationships, finished_requests, finished_cached = (
        _finished_counts(messages)
    )

    assert payload["people"] == finished_people
    assert payload["relationships"] == finished_relationships
    assert payload["requests"] == finished_requests == 0
    assert payload["cache_served"] == finished_cached
    assert payload["cache_served"] > 0


def test_writer_failure_warns_once_and_never_fails_the_crawl(
    tmp_path, monkeypatch, caplog
):
    _install_real_fetch_transport(monkeypatch)

    # Control run with the writer intact: the failure run must return exactly
    # this graph -- a diagnostic artefact can never change what the graph sees.
    control = crawl.run_crawl(_crawl_config(tmp_path, base="control"), _CRAWL_LOG)
    caplog.clear()

    def boom(summary, path):
        raise OSError("deliberate write failure")

    monkeypatch.setattr(crawl, "write_run_summary", boom)

    with caplog.at_level(logging.INFO, logger=_CRAWL_LOG.name):
        graph = crawl.run_crawl(_crawl_config(tmp_path, base="failed"), _CRAWL_LOG)

    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING
        and record.getMessage().startswith("Run summary failed")
    ]
    assert len(warnings) == 1, warnings
    assert "OSError" in warnings[0]
    assert "deliberate write failure" in warnings[0]

    # Non-fatal: the full graph comes back, nothing partial is left behind,
    # and the other telemetry artefacts are unaffected.
    assert _graph_shape(graph) == _graph_shape(control)
    assert not _summary_path(tmp_path, base="failed").exists()
    failed_dir = tmp_path / "failed"
    assert (failed_dir / f"Weber_Otto{crawl.TIER_HISTOGRAM_SUFFIX}").is_file()
    assert (failed_dir / f"Weber_Otto{crawl.SEARCH_OUTCOMES_SUFFIX}").is_file()
    assert (failed_dir / f"Weber_Otto{crawl.FETCH_OUTCOMES_SUFFIX}").is_file()


def test_run_summary_is_a_pure_observer_byte_identical_graphml(
    tmp_path, monkeypatch
):
    """The run summary changes no graph state: suppressing the write produces
    byte-identical exported GraphML."""
    _install_real_fetch_transport(monkeypatch)
    telemetry_on = crawl.run_crawl(
        _crawl_config(tmp_path, base="with-artefact"), _CRAWL_LOG
    )

    monkeypatch.setattr(
        crawl, "write_run_summary",
        lambda summary, path: dict(summary),
    )
    telemetry_off = crawl.run_crawl(
        _crawl_config(tmp_path, base="without-artefact"), _CRAWL_LOG
    )

    export_graphml(telemetry_on, tmp_path / "with.graphml")
    export_graphml(telemetry_off, tmp_path / "without.graphml")
    assert (tmp_path / "with.graphml").read_bytes() == (
        tmp_path / "without.graphml"
    ).read_bytes()

    assert not _summary_path(tmp_path, base="without-artefact").exists()
