"""Argument wiring: a flag that never reaches CrawlConfig is worse than
no flag at all, since it fails silently."""

from __future__ import annotations

import sys

from odessa_tool import cli
from odessa_tool.graph import PersonGraph
from odessa_tool.tui import CrawlState


def _parse(*extra):
    return cli.build_arg_parser().parse_args(
        ["--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid", *extra]
    )


def test_max_docs_per_person_defaults_to_ten():
    assert _parse().max_docs_per_person == 10


def test_max_docs_per_person_reaches_the_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None):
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


def test_categories_defaults_to_searching_every_category():
    # An empty list means "no restriction" -- search whatever the site's
    # form turns out to offer, which is the historical behaviour.
    assert _parse().categories == []


def test_categories_reach_the_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--categories", "Bessarabian Collection", "Cemetery Records",
        "--output-dir", str(tmp_path), "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].categories == ["Bessarabian Collection", "Cemetery Records"]


def test_tui_is_off_by_default():
    assert _parse().tui is False


def test_tui_gives_the_crawl_a_state_to_publish_into(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None):
        captured["state"] = state
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--tui", "--output-dir", str(tmp_path), "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert isinstance(captured["state"], CrawlState)


def test_without_tui_the_crawl_publishes_nothing(tmp_path, monkeypatch):
    # The status display is the only consumer, so there is no reason to
    # pay for it -- however cheap -- on a run that has no display.
    captured = {}

    def fake_run_crawl(config, logger, state=None):
        captured["state"] = state
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--output-dir", str(tmp_path), "--formats", "csv", "--yes",
    ])

    assert captured["state"] is None


def test_tui_falls_back_to_plain_logging_when_stdout_is_not_a_terminal(tmp_path, monkeypatch, capsys):
    # Piping a run to a file has to keep working, and keep logging.
    monkeypatch.setattr(cli, "run_crawl", lambda config, logger, state=None: PersonGraph())
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--tui", "--output-dir", str(tmp_path), "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert "not a terminal" in capsys.readouterr().out


def test_tui_without_rich_stops_before_spending_any_requests(tmp_path, monkeypatch, capsys):
    started: list[int] = []

    def fake_run_crawl(config, logger, state=None):
        started.append(1)
        return PersonGraph()

    monkeypatch.setitem(sys.modules, "rich.console", None)
    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--tui", "--output-dir", str(tmp_path), "--formats", "csv", "--yes",
    ])

    assert exit_code == 2
    assert started == []
    assert "pip install" in capsys.readouterr().err
