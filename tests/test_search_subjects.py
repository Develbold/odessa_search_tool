"""Tests for ``--search-subject`` / ``CrawlConfig.search_subjects`` (F2).

The flag exists so a measurement can ask the crawl to search people the
traversal would never reach on its own -- the blood relatives the parsers can
resolve (docs/open_tasks.md section 55, the yield census's 89 + 6 pairs).  It
must therefore be exactly as safe as a review recall seed: the named person's
own search runs, their relatives are recorded at ``depth + 1`` and never
enqueued, and the default (no flag) changes nothing.

All names are synthetic (INV-05); every document lives at example.invalid.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import cli, crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import SearchHit

_ROOT_DOC = "https://example.invalid/otto_family.txt"
_ANNA_DOC = "https://example.invalid/anna_family.txt"
_KARL_DOC = "https://example.invalid/karl_family.txt"

_ROOT_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
)
_ANNA_TEXT = (
    "husband:   Falk            Jakob            1 Jan 1898 Tarutino\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Brenner           Karl             1 Jan 1925 Arzis\n"
)
_KARL_TEXT = (
    "husband:   Brenner         Karl             1 Jan 1925 Arzis\n"
    "children:                  Emil             1 Jan 1950 Arzis\n"
)


def _parse(*extra):
    return cli.build_arg_parser().parse_args(
        ["--given", "Otto", "--surname", "Weber", "--contact", "you@example.invalid", *extra]
    )


# ---------------------------------------------------------------------------
# Argument parsing and config plumbing
# ---------------------------------------------------------------------------


def test_repeated_flag_keeps_order_and_accepts_both_name_orders():
    args = _parse(
        "--search-subject", "Anna Mueller",
        "--search-subject", "Falk, Karl",
    )
    assert args.search_subject == [("Anna", "Mueller"), ("Karl", "Falk")]


def test_default_is_no_explicit_subjects():
    assert _parse().search_subject is None
    assert CrawlConfig(given_name="Otto", surname="Weber").search_subjects == ()


def test_a_one_part_name_is_rejected():
    """A surname-only phrase search can never be keyed to an identity (D-08),
    so the flag refuses it at parse time rather than spending requests."""
    with pytest.raises(SystemExit) as excinfo:
        _parse("--search-subject", "Mueller")
    assert excinfo.value.code == 2


def test_subjects_reach_the_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None,
                       snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Otto", "--surname", "Weber", "--contact", "you@example.invalid",
        "--search-subject", "Anna Mueller", "--search-subject", "Falk, Karl",
        "--output-dir", str(tmp_path), "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].search_subjects == (("Anna", "Mueller"), ("Karl", "Falk"))


# ---------------------------------------------------------------------------
# Crawl behaviour (stub transport, the real orchestrator)
# ---------------------------------------------------------------------------


def _run(monkeypatch, tmp_path, *, search_subjects=(), max_depth=1):
    """Drive one crawl with a stubbed transport and return (searches, graph)."""
    searches: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger,
                                   village_filter, max_hits, state=None):
        searches.append((given, surname))
        return {
            ("Otto", "Weber"): [SearchHit(document_url=_ROOT_DOC, snippet=_ROOT_TEXT)],
            ("Anna", "Mueller"): [SearchHit(document_url=_ANNA_DOC, snippet=_ANNA_TEXT)],
            ("Karl", "Brenner"): [SearchHit(document_url=_KARL_DOC, snippet=_KARL_TEXT)],
        }.get((given, surname), [])

    def fake_fetch_document(session, url, logger):
        return {_ROOT_DOC: _ROOT_TEXT, _ANNA_DOC: _ANNA_TEXT, _KARL_DOC: _KARL_TEXT}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=max_depth,
        max_requests=100,
        contact="test@example.invalid",
        output_dir=tmp_path,
        search_subjects=tuple(search_subjects),
        # Orthogonal eligibility axis: this battery pins the explicit-subject
        # mechanism, whose whole point is reaching a person the ordinary
        # traversal does not; run the documented pre-gate rollback.
        blood_eligibility_gate=False,
    )
    graph = crawl.run_crawl(config, logging.getLogger("test_search_subjects"))
    return searches, graph


def test_an_explicit_subject_is_searched_where_the_traversal_stops(monkeypatch, tmp_path):
    """Karl is recorded two hops out (depth 2) under depth 1, so the ordinary
    gate never enqueues him; naming him as a subject searches him anyway."""
    without_flag, _ = _run(monkeypatch, tmp_path / "plain", max_depth=1)
    assert ("Karl", "Brenner") not in without_flag

    with_flag, graph = _run(
        monkeypatch, tmp_path / "targeted", max_depth=1,
        search_subjects=[("Karl", "Brenner")],
    )
    assert ("Karl", "Brenner") in with_flag
    assert any(p.primary_surname == "Brenner" and p.primary_given == "Karl" for p in graph.people())


def test_an_explicit_subject_is_terminal(monkeypatch, tmp_path):
    """Karl's own document names a child (Emil): the child is recorded at
    depth + 1 and must not be enqueued, so the traversal is unchanged."""
    searches, graph = _run(
        monkeypatch, tmp_path, max_depth=1,
        search_subjects=[("Karl", "Brenner")],
    )

    assert ("Karl", "Brenner") in searches
    assert not any(given == "Emil" for given, _surname in searches)
    assert any(p.primary_given == "Emil" for p in graph.people())


def test_naming_the_root_as_a_subject_does_not_search_it_twice(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="test_search_subjects")

    searches, _graph = _run(
        monkeypatch, tmp_path, max_depth=1,
        search_subjects=[("Otto", "Weber")],
    )

    assert searches.count(("Otto", "Weber")) == 1
    assert "Explicit search subjects: 0 queued as terminal direct searches (1 duplicate(s) skipped)" in caplog.text
