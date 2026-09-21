"""Argument wiring: a flag that never reaches CrawlConfig is worse than
no flag at all, since it fails silently."""

from __future__ import annotations

import sys

import pytest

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


def test_crawl_run_with_given_omitted_exits_2_naming_the_missing_args(capsys):
    # --given/--surname/--contact are optional on the parser so the cache
    # subcommands can omit them; the crawl path enforces them by hand and
    # must produce the same argparse-style usage error as before.
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--surname", "Stumpp", "--contact", "you@example.invalid"])
    assert excinfo.value.code == 2
    assert "the following arguments are required: --given" in capsys.readouterr().err


def test_crawl_run_with_all_three_missing_lists_them_together(capsys):
    with pytest.raises(SystemExit) as excinfo:
        cli.main([])
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "the following arguments are required: --given, --surname, --contact" in err


def test_cache_commands_bypass_the_robots_disclosure_and_the_crawl_path(tmp_path, monkeypatch, capsys):
    """A cache command returns before anything crawl-shaped happens: it
    must never build a config, create an odessa_results dir via
    setup_logging, prompt about robots.txt, or run a crawl."""
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()

    def _must_not_run(*args, **kwargs):
        raise AssertionError("cache commands must not touch the crawl path")

    monkeypatch.setattr(cli, "setup_logging", _must_not_run)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", _must_not_run)
    monkeypatch.setattr(cli, "CrawlConfig", _must_not_run)
    monkeypatch.setattr(cli, "run_crawl", _must_not_run)

    exit_code = cli.main(["cache", "list", "--cache-dir", str(cache_dir)])

    assert exit_code == 0
    assert "0 shown of 0 matching (0 total entries, 0 bytes on disk)" in capsys.readouterr().out
