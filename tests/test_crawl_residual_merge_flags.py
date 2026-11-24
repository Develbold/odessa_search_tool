"""M068/S03 residual same-statement merge and day-level birth tolerance,
wired end to end through the CLI and the crawl.

The graph-side predicates are pinned in
``tests/test_residual_same_statement_merge.py`` and
``tests/test_day_level_birth_tolerance.py``; this battery proves the two
flags are reachable and pinned the way every other field rollback in this
repo is:

* ``CrawlConfig`` carries both fields, default True;
* the CLI ``--no-...`` switches map to False and reach the built config;
* ``crawl.run_crawl`` threads both config values into the one
  ``graph.reconcile_family_consistency`` call that owns the predicate; and
* README documents both rollbacks (the per-flag doc pin, as S02 did).

All names are SYNTHETIC_POOL names (INV-05).
"""

from __future__ import annotations

import logging
from pathlib import Path

from odessa_tool import cli, crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph

_LOG = logging.getLogger("test_crawl_residual_merge_flags")

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_crawl(monkeypatch, config: CrawlConfig, observed: list | None = None) -> PersonGraph:
    """Run the real orchestrator against stub transport.

    ``observed`` (when given) records the keyword arguments of every
    ``reconcile_family_consistency`` call; the original is still called so
    the crawl is a real one.
    """

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        return []

    def fake_fetch_document(session, url, logger):
        return ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    if observed is not None:
        original = PersonGraph.reconcile_family_consistency

        def recording(self, *args, **kwargs):
            observed.append(kwargs)
            return original(self, *args, **kwargs)

        monkeypatch.setattr(
            PersonGraph, "reconcile_family_consistency", recording,
        )

    return crawl.run_crawl(config, _LOG)


def test_config_fields_default_on():
    config = CrawlConfig(given_name="Otto", surname="Brenner")
    assert config.residual_same_statement_merge is True
    assert config.day_level_birth_tolerance is True


def test_reconcile_receives_the_config_values(monkeypatch):
    """Both flags reach the one reconcile call that owns the predicate."""
    observed: list = []
    _run_crawl(
        monkeypatch,
        CrawlConfig(
            given_name="Otto",
            surname="Brenner",
            max_requests=10,
            contact="test@example.invalid",
            residual_same_statement_merge=False,
            day_level_birth_tolerance=False,
        ),
        observed=observed,
    )

    assert observed, "run_crawl never called reconcile_family_consistency"
    for kwargs in observed:
        assert kwargs.get("residual_same_statement_merge") is False
        assert kwargs.get("day_level_birth_tolerance") is False


def test_reconcile_receives_the_defaults_on(monkeypatch):
    observed: list = []
    _run_crawl(
        monkeypatch,
        CrawlConfig(
            given_name="Otto",
            surname="Brenner",
            max_requests=10,
            contact="test@example.invalid",
        ),
        observed=observed,
    )

    assert observed
    for kwargs in observed:
        assert kwargs.get("residual_same_statement_merge") is True
        assert kwargs.get("day_level_birth_tolerance") is True


def test_cli_flags_map_to_false():
    from odessa_tool.cli import build_arg_parser

    parser = build_arg_parser()
    args = parser.parse_args(["--given", "Otto", "--surname", "Brenner"])
    assert args.residual_same_statement_merge is True
    assert args.day_level_birth_tolerance is True

    args = parser.parse_args([
        "--given", "Otto", "--surname", "Brenner",
        "--no-residual-same-statement-merge",
        "--no-day-level-birth-tolerance",
    ])
    assert args.residual_same_statement_merge is False
    assert args.day_level_birth_tolerance is False


def test_rollback_switches_reach_the_built_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, **kwargs):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Otto", "--surname", "Brenner",
        "--contact", "test@example.invalid",
        "--no-residual-same-statement-merge",
        "--no-day-level-birth-tolerance",
        "--output-dir", str(tmp_path), "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].residual_same_statement_merge is False
    assert captured["config"].day_level_birth_tolerance is False


def test_readme_documents_both_rollbacks():
    """The per-flag doc pin: a Key-options row and the identity-matching prose."""
    readme = (_REPO_ROOT / "README.md").read_text(encoding="utf-8")
    lines = readme.splitlines()

    residual_row = next(
        line for line in lines
        if line.lstrip().startswith("| `--no-residual-same-statement-merge`")
    )
    assert "Do not merge duplicate identities whose parent statements agree" in residual_row
    assert "restores today's node-id refusal exactly" in residual_row

    tolerance_row = next(
        line for line in lines
        if line.lstrip().startswith("| `--no-day-level-birth-tolerance`")
    )
    assert "Do not tolerate a same-year day/month birth difference" in tolerance_row
    assert "restores today's year+month+day comparison exactly" in tolerance_row

    prose = readme.replace("\n", " ")
    # The full-statement split suffix (T01).
    assert "keyed on the **whole statement**" in prose
    assert "`statement-...`" in prose
    # The residual same-statement merge and its markers.
    assert "residual_same_statement_merge" in prose
    assert "concurrent-union and fused-spouse markers still refuse it" in prose
    # The day-level tolerance and its unchanged refusals.
    assert "day_level_birth_tolerance" in prose
    assert "same-year day/month difference merges" in prose
