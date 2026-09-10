"""Argument wiring: a flag that never reaches CrawlConfig is worse than
no flag at all, since it fails silently."""

from __future__ import annotations

from odessa_tool import cli
from odessa_tool.graph import PersonGraph


def _parse(*extra):
    return cli.build_arg_parser().parse_args(
        ["--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid", *extra]
    )


def test_max_docs_per_person_defaults_to_ten():
    assert _parse().max_docs_per_person == 10


def test_max_docs_per_person_reaches_the_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--max-docs-per-person", "25", "--output-dir", str(tmp_path),
        "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].max_docs_per_person == 25
