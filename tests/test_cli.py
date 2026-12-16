"""Argument wiring: a flag that never reaches CrawlConfig is worse than
no flag at all, since it fails silently."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from odessa_tool import cli, crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource, SearchHit
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_verdicts import VerdictStore
from odessa_tool.tui import CrawlState


def _parse(*extra):
    return cli.build_arg_parser().parse_args(
        ["--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid", *extra]
    )


def test_max_docs_per_person_defaults_to_ten():
    assert _parse().max_docs_per_person == 10


def test_delay_defaults_to_one_second():
    # The CLI default, the config default, and the README --delay flag-table
    # row must agree on 1 second. Drift pin mirroring the documented-default
    # pin style of tests/test_docs_search_order.py.
    assert _parse().delay == 1.0
    assert CrawlConfig(given_name="Otto", surname="Brenner").request_delay_seconds == 1.0
    repo_root = Path(__file__).resolve().parent.parent
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    delay_row = next(
        line for line in readme.splitlines() if line.lstrip().startswith("| `--delay`")
    )
    assert "(default 1)" in delay_row


def test_max_docs_per_person_reaches_the_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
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

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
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


# ---------------------------------------------------------------------------
# --no-exact-suffix-identity-route (M060/S04/T03): the exact-suffix routing
# rule's field rollback. Routing is on by default; the rollback flag must
# reach CrawlConfig, since a flag that never reaches it fails silently.
# ---------------------------------------------------------------------------


def test_exact_suffix_identity_route_is_on_by_default():
    assert _parse().exact_suffix_identity_route is True
    assert CrawlConfig(
        given_name="Otto", surname="Brenner",
    ).exact_suffix_identity_route is True


def test_no_exact_suffix_identity_route_parses_off():
    assert _parse("--no-exact-suffix-identity-route").exact_suffix_identity_route is False


def test_exact_suffix_route_rollback_is_documented():
    # The slice's contract names a documented CLI flag: the Key options row
    # must carry the flag and say what it rolls back (the same drift guard
    # style as test_delay_defaults_to_one_second).
    repo_root = Path(__file__).resolve().parent.parent
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    row = next(
        line for line in readme.splitlines()
        if line.lstrip().startswith("| `--no-exact-suffix-identity-route`")
    )
    assert "restores the pre-M060 default routing exactly" in row


def test_no_exact_suffix_identity_route_reaches_the_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--no-exact-suffix-identity-route", "--output-dir", str(tmp_path),
        "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].exact_suffix_identity_route is False


# ---------------------------------------------------------------------------
# --no-death-before-family-reattach (M060/S06/T04): the death-before-family
# reattachment pass moves marriages and children between same-named people,
# so it carries a field rollback. On by default; the flag must reach
# CrawlConfig and the crawl must hand it to the consistency pass.
# ---------------------------------------------------------------------------


def test_death_before_family_reattach_is_on_by_default():
    assert _parse().reattach_death_before_family is True
    assert CrawlConfig(
        given_name="Otto", surname="Brenner",
    ).reattach_death_before_family is True


def test_no_death_before_family_reattach_parses_off():
    assert _parse("--no-death-before-family-reattach").reattach_death_before_family is False


def test_death_before_family_rollback_is_documented():
    # Same drift guard style as the exact-suffix rollback: the Key options
    # row must carry the flag and name the shape it restores.
    repo_root = Path(__file__).resolve().parent.parent
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    row = next(
        line for line in readme.splitlines()
        if line.lstrip().startswith("| `--no-death-before-family-reattach`")
    )
    assert "restores the pre-M060/S06 shape exactly" in row


def test_no_death_before_family_reattach_reaches_the_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--no-death-before-family-reattach", "--output-dir", str(tmp_path),
        "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].reattach_death_before_family is False


# ---------------------------------------------------------------------------
# --no-concurrent-union-father-split (M061/S04/T01): the concurrent-union
# father split mints a same-named father out of two overlapping unions, so it
# carries a field rollback. On by default; the flag must reach CrawlConfig and
# the crawl must hand it to the consistency pass.
# ---------------------------------------------------------------------------


def test_concurrent_union_father_split_is_on_by_default():
    assert _parse().split_concurrent_union_fathers is True
    assert CrawlConfig(
        given_name="Otto", surname="Brenner",
    ).split_concurrent_union_fathers is True


def test_no_concurrent_union_father_split_parses_off():
    assert _parse("--no-concurrent-union-father-split").split_concurrent_union_fathers is False


def test_concurrent_union_father_split_rollback_is_documented():
    # Same drift guard style as the other rollback switches: the Key options
    # row must carry the flag and name the shape it restores.
    repo_root = Path(__file__).resolve().parent.parent
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    row = next(
        line for line in readme.splitlines()
        if line.lstrip().startswith("| `--no-concurrent-union-father-split`")
    )
    assert "leaves the single fused father with both unions" in row
    assert "Do not split a father with two recorded unions" in row
    # The prose paragraph names what splits and what refuses, not just the
    # flag table: the rule itself must stay documented.
    prose = readme.replace("\n", " ")
    assert "can also split one father into two" in prose
    assert "an ordinary remarriage is never split" in prose


def test_no_concurrent_union_father_split_reaches_the_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--no-concurrent-union-father-split", "--output-dir", str(tmp_path),
        "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].split_concurrent_union_fathers is False


# ---------------------------------------------------------------------------
# --no-cross-document-row-merge (M057/S03/T01): the cross-document family-row
# merge folds two differently-named nodes into one when they are one sheet
# row transcribed by two documents, so it carries a field rollback. On by
# default; the flag must reach CrawlConfig and the crawl must hand it to the
# consistency pass.
# ---------------------------------------------------------------------------


def test_cross_document_row_merge_is_on_by_default():
    assert _parse().merge_cross_document_rows is True
    assert CrawlConfig(
        given_name="Otto", surname="Brenner",
    ).merge_cross_document_rows is True


def test_no_cross_document_row_merge_parses_off():
    assert _parse("--no-cross-document-row-merge").merge_cross_document_rows is False


def test_cross_document_row_merge_rollback_is_documented():
    # Same drift guard style as the other rollback switches: the Key options
    # row must carry the flag and name the shape it restores, and the prose
    # must state what merges and what is refused.
    repo_root = Path(__file__).resolve().parent.parent
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    row = next(
        line for line in readme.splitlines()
        if line.lstrip().startswith("| `--no-cross-document-row-merge`")
    )
    assert "Do not merge two differently-named nodes" in row
    assert "both transcriptions as separate nodes" in row
    prose = readme.replace("\n", " ")
    assert "one family-sheet row transcribed by two different documents" in prose
    assert "no string similarity" in prose


def test_no_cross_document_row_merge_reaches_the_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--no-cross-document-row-merge", "--output-dir", str(tmp_path),
        "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].merge_cross_document_rows is False


# ---------------------------------------------------------------------------
# --no-childlist-row-provenance / --no-surname-harvest-guard (M063/S02): the
# two row-provenance guards are default-ON withholds, so each carries a field
# rollback. On by default; each --no-... flag must parse to False, reach
# CrawlConfig, and be handed to run_crawl.
# ---------------------------------------------------------------------------


def test_childlist_row_provenance_is_on_by_default():
    assert _parse().childlist_row_provenance is True
    assert CrawlConfig(
        given_name="Otto", surname="Brenner",
    ).childlist_row_provenance is True


def test_no_childlist_row_provenance_parses_off():
    assert _parse("--no-childlist-row-provenance").childlist_row_provenance is False


def test_no_childlist_row_provenance_reaches_the_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--no-childlist-row-provenance", "--output-dir", str(tmp_path),
        "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].childlist_row_provenance is False


def test_surname_harvest_guard_is_on_by_default():
    assert _parse().surname_harvest_guard is True
    assert CrawlConfig(
        given_name="Otto", surname="Brenner",
    ).surname_harvest_guard is True


def test_no_surname_harvest_guard_parses_off():
    assert _parse("--no-surname-harvest-guard").surname_harvest_guard is False


def test_no_surname_harvest_guard_reaches_the_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--no-surname-harvest-guard", "--output-dir", str(tmp_path),
        "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].surname_harvest_guard is False


def test_childlist_row_provenance_rollback_is_documented():
    # Same drift guard style as the other rollback switches: the Key options
    # row must carry the flag and name the shape it restores, and the prose
    # must state what is withheld and that the node (and spouse edge) stays.
    repo_root = Path(__file__).resolve().parent.parent
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    row = next(
        line for line in readme.splitlines()
        if line.lstrip().startswith("| `--no-childlist-row-provenance`")
    )
    assert "Do not withhold a birth fact cited by a bare child-list row" in row
    assert "pre-M063 pass-through" in row
    prose = readme.replace("\n", " ")
    assert "empty surname cell followed by two or more names" in prose
    assert "field rollback is `--no-childlist-row-provenance`" in prose


def test_surname_harvest_guard_rollback_is_documented():
    # Same drift guard style: the flag table row names what is restricted and
    # the prose names the legitimate set and the count-only note.
    repo_root = Path(__file__).resolve().parent.parent
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    row = next(
        line for line in readme.splitlines()
        if line.lstrip().startswith("| `--no-surname-harvest-guard`")
    )
    assert "Do not restrict a person's surname set" in row
    assert "restores today's full harvest" in row
    prose = readme.replace("\n", " ")
    assert "recorded marriage partner's surname" in prose
    assert "never a surname string or person id" in prose
    assert "field rollback is `--no-surname-harvest-guard`" in prose


# ---------------------------------------------------------------------------
# --no-derive-child-search-subjects (M085/S03/T01, R127): the config-level
# derive_child_search_subjects flag already defaults True and its feature-off
# behaviour is pinned elsewhere; the only remaining surface is the CLI opt-out.
# A rollback flag that never reaches CrawlConfig fails silently, so the wiring
# is pinned end-to-end here.
# ---------------------------------------------------------------------------


def test_derive_child_search_subjects_is_on_by_default():
    assert _parse().derive_child_search_subjects is True
    assert CrawlConfig(
        given_name="Otto", surname="Brenner",
    ).derive_child_search_subjects is True


def test_no_derive_child_search_subjects_parses_off():
    assert _parse("--no-derive-child-search-subjects").derive_child_search_subjects is False


def test_positive_derive_child_search_subjects_form_is_rejected(capsys):
    # Only the rollback switch exists; a positive opt-in form must be an
    # unrecognized argument (exit 2), never a silently accepted no-op.
    with pytest.raises(SystemExit) as excinfo:
        _parse("--derive-child-search-subjects")
    assert excinfo.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_derive_child_search_subjects_rollback_is_documented():
    repo_root = Path(__file__).resolve().parent.parent
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    row = next(
        line for line in readme.splitlines()
        if line.lstrip().startswith("| `--no-derive-child-search-subjects`")
    )
    # The rollback skips the derived searches; the placeholder-aware
    # family-surname recovery is deliberately unconditional (a placeholder
    # husband surname must never shadow the wife's stated one), so the row
    # must NOT claim a byte-identical pre-M085 restore.
    assert "skips the derived searches" in row
    assert "unconditional" in row
    assert "pre-M085 crawl exactly" not in row


def test_no_derive_child_search_subjects_reaches_the_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--no-derive-child-search-subjects", "--output-dir", str(tmp_path),
        "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].derive_child_search_subjects is False


# ---------------------------------------------------------------------------
# --no-alternate-surname-search (M088/S01/T02, R142): the config-level
# alternate_surname_search flag defaults True; the only remaining surface is
# the CLI opt-out. A rollback flag that never reaches CrawlConfig fails
# silently, so the wiring is pinned end-to-end here.
# ---------------------------------------------------------------------------


def test_alternate_surname_search_is_on_by_default():
    assert _parse().alternate_surname_search is True
    assert CrawlConfig(
        given_name="Otto", surname="Brenner",
    ).alternate_surname_search is True


def test_no_alternate_surname_search_parses_off():
    assert _parse("--no-alternate-surname-search").alternate_surname_search is False


def test_positive_alternate_surname_search_form_is_rejected(capsys):
    # Only the rollback switch exists; a positive opt-in form must be an
    # unrecognized argument (exit 2), never a silently accepted no-op.
    with pytest.raises(SystemExit) as excinfo:
        _parse("--alternate-surname-search")
    assert excinfo.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_alternate_surname_search_rollback_is_documented():
    repo_root = Path(__file__).resolve().parent.parent
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    row = next(
        line for line in readme.splitlines()
        if line.lstrip().startswith("| `--no-alternate-surname-search`")
    )
    assert "pre-M088 crawl exactly" in row


def test_no_alternate_surname_search_reaches_the_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--no-alternate-surname-search", "--output-dir", str(tmp_path),
        "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].alternate_surname_search is False


# ---------------------------------------------------------------------------
# --strategy wiring (M005 S02 T03, default flipped M027/S03): ancestors-first
# is the default, bfs and direct-first are selectable, the value reaches
# CrawlConfig.search_strategy, and an invalid value is rejected before the
# crawl starts.
# ---------------------------------------------------------------------------


def test_strategy_defaults_to_ancestors_first():
    assert _parse().strategy == "ancestors-first"


def test_strategy_bfs_parses():
    assert _parse("--strategy", "bfs").strategy == "bfs"


def test_strategy_invalid_value_exits_2(capsys):
    with pytest.raises(SystemExit) as excinfo:
        _parse("--strategy", "random-order")
    assert excinfo.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_review_truncation_flag_is_gone(capsys):
    """M008/S02 deleted the write-side truncation mechanism, flag and
    all: argparse must reject the dead flag as unrecognized (exit 2),
    never silently accept and ignore it. The flag is passed bare -- with
    this parser's subcommand positional, a trailing value would land in
    the command slot and misreport as an invalid choice. The flag name
    is assembled from parts so this file carries no contiguous flag
    string -- the slice's absence grep pins the removal; do not join it
    back into a literal."""
    dead_flag = "--review-max" + "-document-chars"
    with pytest.raises(SystemExit) as excinfo:
        _parse(dead_flag)
    assert excinfo.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_strategy_reaches_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--strategy", "bfs", "--output-dir", str(tmp_path), "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].search_strategy == "bfs"


def test_strategy_ancestors_first_reaches_crawl_config_as_default(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--output-dir", str(tmp_path), "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].search_strategy == "ancestors-first"


def test_kinship_detail_is_off_by_default():
    # Carries names into the log, so it must stay opt-in at every layer.
    assert _parse().kinship_detail is False
    assert CrawlConfig(given_name="Otto", surname="Brenner").kinship_detail is False


def test_gedcom_export_all_is_off_by_default():
    # The convenience alias must never silently turn the extra GEDCOM
    # scopes on for an ordinary run.
    assert _parse().gedcom_export_all is False


def test_kinship_detail_reaches_crawl_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--kinship-detail", "--output-dir", str(tmp_path), "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].kinship_detail is True


def test_tui_is_off_by_default():
    assert _parse().tui is False


def test_tui_gives_the_crawl_a_state_to_publish_into(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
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

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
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
    monkeypatch.setattr(cli, "run_crawl", lambda config, logger, state=None, **kwargs: PersonGraph())
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--tui", "--output-dir", str(tmp_path), "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert "not a terminal" in capsys.readouterr().out


def test_tui_without_rich_stops_before_spending_any_requests(tmp_path, monkeypatch, capsys):
    started: list[int] = []

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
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


# ---------------------------------------------------------------------------
# review-serve wiring (S02 T03): the review explorer's operator entry point,
# dispatched before the crawl-argument validation like the cache commands.
# The happy-path server behaviour is covered by build_server tests and the
# e2e; nothing here serves forever -- serve() stays thin over build_server.
# ---------------------------------------------------------------------------


def test_review_serve_parses_index_and_port_default():
    args = cli.build_arg_parser().parse_args(["review-serve", "some_export_review.json"])
    assert args.command == "review-serve"
    assert args.index == Path("some_export_review.json")
    assert args.port == 8765


def test_review_serve_port_flag_reaches_the_args():
    args = cli.build_arg_parser().parse_args(["review-serve", "x.json", "--port", "9000"])
    assert args.port == 9000


def test_review_serve_has_no_host_argument():
    # Loopback-only is structural: no host flag exists to override it.
    with pytest.raises(SystemExit):
        cli.build_arg_parser().parse_args(["review-serve", "x.json", "--host", "0.0.0.0"])


def test_review_serve_missing_index_exits_2_naming_the_file_and_never_binds(
    tmp_path, monkeypatch, capsys,
):
    """A missing index fails before any bind: serve() returns 2 with the
    file named on stderr, and no server is ever constructed."""

    def _must_not_bind(*args, **kwargs):
        raise AssertionError("a broken export must never open a port")

    monkeypatch.setattr(cli.review_explorer, "ThreadingHTTPServer", _must_not_bind)

    exit_code = cli.main(["review-serve", str(tmp_path / "missing_review.json")])

    assert exit_code == 2
    assert "missing_review.json" in capsys.readouterr().err


def test_review_serve_dispatches_before_crawl_argument_validation(tmp_path, monkeypatch, capsys):
    """review-serve needs no --given/--surname/--contact: dispatch happens
    before the crawl-argument check, and nothing crawl-shaped ever runs."""

    def _must_not_run(*args, **kwargs):
        raise AssertionError("review-serve must not touch the crawl path")

    monkeypatch.setattr(cli, "CrawlConfig", _must_not_run)
    monkeypatch.setattr(cli, "setup_logging", _must_not_run)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", _must_not_run)
    monkeypatch.setattr(cli, "run_crawl", _must_not_run)

    exit_code = cli.main(["review-serve", str(tmp_path / "nope_review.json")])

    assert exit_code == 2
    err = capsys.readouterr().err
    assert "nope_review.json" in err
    assert "arguments are required" not in err


def test_review_serve_ctrl_c_is_a_clean_exit_0(tmp_path, monkeypatch, capsys):
    """Ctrl-C during serve_forever exits 0, after printing the bound URL
    and the session counts (metadata only). The fake server stands in for
    the real one, whose behaviour the build_server tests and the e2e pin."""

    class _FakeServer:
        def __init__(self):
            counts = {
                "people": 1, "relationships": 0, "marriages": 0,
                "documents": {"document": 0, "snippet": 0, "absent": 0, "truncated": 0},
            }
            self.session = types.SimpleNamespace(
                session_payload=lambda: {"counts": counts},
                verdicts=types.SimpleNamespace(resolved=lambda: {}),
                candidates_payload=lambda: {
                    "counts": {
                        "total": 2, "pending": 2, "accepted": 0, "rejected": 0,
                        "formats": 1, "kinds": 1,
                    }
                },
            )
            self.server_address = ("127.0.0.1", 8765)
            self.closed = False

        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            self.closed = True

    fake = _FakeServer()
    monkeypatch.setattr(cli.review_explorer, "build_server", lambda index, port: fake)

    exit_code = cli.main(["review-serve", "whatever_review.json"])

    assert exit_code == 0
    assert fake.closed, "server_close must run on the Ctrl-C path"
    out = capsys.readouterr().out
    assert "serving review explorer at http://127.0.0.1:8765" in out
    assert "1 people" in out  # counts line, metadata only
    assert "2 candidates (2 pending, 0 accepted, 0 rejected)" in out


# ---------------------------------------------------------------------------
# review-harness wiring (S04 T02): the verdict corpus's operator entry point,
# dispatched on the same pre-crawl terms as review-serve (D040).  The replay
# and classification behaviour itself is tests/test_review_harness.py's
# subject; here the wiring is proven over a real export with real filed
# verdicts (own local copy of the stub-transport fixture pattern, synthetic
# pool names only).
# ---------------------------------------------------------------------------

_HARNESS_FGS_URL = "https://example.invalid/harness_fgs.txt"
_HARNESS_FGS_TEXT = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino     m. 1922\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
)
_HARNESS_COMMENT_P = "harness smoke: birth year looks off"
_HARNESS_COMMENT_M = "harness smoke: marriage year wrong"


def _harness_stub_transport(monkeypatch) -> None:
    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        if (g, s) == ("Wilhelm", "Gruneberg"):
            return [SearchHit(document_url=_HARNESS_FGS_URL, snippet=_HARNESS_FGS_TEXT)]
        return []

    def fake_fetch(session, url, logger):
        return {_HARNESS_FGS_URL: _HARNESS_FGS_TEXT}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)


def _harness_export(monkeypatch, tmp_path: Path, capsys) -> Path:
    """A real export through the real CLI with stubbed transport, plus real
    verdicts filed with the real store: two incorrect (a person fact and a
    marriage fact, each with a comment) and one correct (a parent-child
    edge).  The CLI's DEBUG log-file handler is detached afterwards (the
    MEM103 gotcha): the review-harness path never calls setup_logging, so
    a real invocation runs with no file handler.  The crawl leg's captured
    console output is consumed here, so the caller's readouterr sees only
    its own review-harness invocation."""
    import logging

    _harness_stub_transport(monkeypatch)
    assert cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg", "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--formats", "review", "--yes",
    ]) == 0
    odessa_logger = logging.getLogger("odessa")
    for handler in list(odessa_logger.handlers):
        odessa_logger.removeHandler(handler)
    capsys.readouterr()  # drop the crawl leg's console output

    index_path = tmp_path / "Gruneberg_Wilhelm_review.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    store = VerdictStore.for_index(index_path)

    person = next(
        p for p in index["people"]
        if (p["primary_given"], p["primary_surname"]) == ("Wilhelm", "Gruneberg")
    )
    birth = next(f for f in person["facts"] if f["field"] == "birth_year")
    assert birth["document_url"], "fixture person fact must cite a stored document"
    store.record(
        fact_id=birth["fact_id"], verdict="incorrect", comment=_HARNESS_COMMENT_P,
        person_id=person["id"], fact_kind="person",
    )

    marriage = index["marriages"][0]
    store.record(
        fact_id=marriage["facts"][0]["fact_id"], verdict="incorrect",
        comment=_HARNESS_COMMENT_M, person_id=marriage["person_a"], fact_kind="marriage",
    )

    edge = next(
        r for r in index["relationships"] if r["type"] == "parent-child"
        and r["evidence"]["document_url"] == _HARNESS_FGS_URL
    )
    store.record(
        fact_id=edge["fact_id"], verdict="correct", comment="",
        person_id=edge["person_a"], fact_kind="relationship",
    )
    return index_path


def test_review_harness_parses_index_and_defaults():
    args = cli.build_arg_parser().parse_args(["review-harness", "x_review.json"])
    assert args.command == "review-harness"
    assert args.index == Path("x_review.json")
    assert args.json is False


def test_review_harness_json_flag_parses():
    args = cli.build_arg_parser().parse_args(["review-harness", "x_review.json", "--json"])
    assert args.json is True


def test_review_harness_missing_index_exits_2_naming_the_file(tmp_path, capsys):
    exit_code = cli.main(["review-harness", str(tmp_path / "missing_review.json")])

    assert exit_code == 2
    assert "missing_review.json" in capsys.readouterr().err


def test_review_harness_missing_documents_store_exits_2_naming_the_file(
    monkeypatch, tmp_path, capsys,
):
    """A moved or deleted documents store is a broken export: exit 2 naming
    the index (the README contract and run()'s own docstring), never a
    report that misreads lost evidence as fixed (UAT-06)."""
    index_path = _harness_export(monkeypatch, tmp_path, capsys)
    documents_dir = tmp_path / "Gruneberg_Wilhelm_review_documents"
    assert documents_dir.is_dir()
    import shutil

    shutil.rmtree(documents_dir)

    exit_code = cli.main(["review-harness", str(index_path)])

    result = capsys.readouterr()  # one drain: err and out must come from the same read
    assert exit_code == 2
    assert "Gruneberg_Wilhelm_review.json" in result.err
    assert "documents store" in result.err
    assert result.out == ""


def test_review_harness_dispatches_before_crawl_argument_validation(tmp_path, monkeypatch, capsys):
    """review-harness needs no --given/--surname/--contact: dispatch happens
    before the crawl-argument check, and nothing crawl-shaped ever runs."""

    def _must_not_run(*args, **kwargs):
        raise AssertionError("review-harness must not touch the crawl path")

    monkeypatch.setattr(cli, "CrawlConfig", _must_not_run)
    monkeypatch.setattr(cli, "setup_logging", _must_not_run)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", _must_not_run)
    monkeypatch.setattr(cli, "run_crawl", _must_not_run)

    exit_code = cli.main(["review-harness", str(tmp_path / "nope_review.json")])

    assert exit_code == 2
    err = capsys.readouterr().err
    assert "nope_review.json" in err
    assert "arguments are required" not in err


def test_review_harness_reports_filed_verdicts_in_human_form(monkeypatch, tmp_path, capsys):
    """The real smoke: verdicts filed through the REAL store API surface in
    a real cli.main(['review-harness', ...]) run -- counts summary first,
    the filed comment text on the incorrect cases."""
    index_path = _harness_export(monkeypatch, tmp_path, capsys)

    exit_code = cli.main(["review-harness", str(index_path)])

    assert exit_code == 0
    out = capsys.readouterr().out
    assert out.startswith("review harness: ")
    assert "2 incorrect verdict(s): 2 still-wrong, 0 fixed, 0 unreplayable" in out
    assert "1 correct verdict(s): 0 no-longer-derived" in out
    assert _HARNESS_COMMENT_P in out
    assert _HARNESS_COMMENT_M in out


def test_review_harness_json_report_is_comment_free(monkeypatch, tmp_path, capsys):
    """--json is for scripted before/after measurement: it parses, carries
    the counts (schema_version 5: recall reports, the identity-split
    question joined the status vocabulary and counts), and holds none of
    the reviewer's comment text."""
    index_path = _harness_export(monkeypatch, tmp_path, capsys)

    exit_code = cli.main(["review-harness", str(index_path), "--json"])

    assert exit_code == 0
    out = capsys.readouterr().out
    assert _HARNESS_COMMENT_P not in out
    assert _HARNESS_COMMENT_M not in out
    payload = json.loads(out)
    assert payload["schema_version"] == 5
    counts = payload["counts"]
    assert counts["incorrect"] == 2 and counts["still_wrong"] == 2
    assert counts["correct"] == 1 and counts["regressions"] == 0


# ---------------------------------------------------------------------------
# Review export wiring (R036): "review" is a default --formats member and
# the export leg writes the self-contained review session into
# --output-dir. The write-side truncation flag is gone (M008/S02) and
# argparse rejects it -- pinned above with the other parser tests.
# ---------------------------------------------------------------------------

_REVIEW_DOC_URL = "https://example.invalid/fgs_doc.txt"
_REVIEW_DOC_TEXT = "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim\n"


def _stubbed_crawl_with_review_data(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
    """A stubbed crawl whose graph cites one document and whose out-param
    dicts hold that document, so the export leg under test has a real
    review session to write."""
    graph = PersonGraph()
    person = graph.get_or_create_person("Wilhelm", "Gruneberg", load_variant_table(), 0)
    graph.merge_person_attrs(
        person.id,
        birth_year="1895",
        birth_place="Waldheim",
        fact_sources={"birth_year": FactSource(_REVIEW_DOC_URL, "husband row")},
    )
    if document_texts is not None:
        document_texts[_REVIEW_DOC_URL] = _REVIEW_DOC_TEXT
    if snippet_texts is not None:
        snippet_texts[_REVIEW_DOC_URL] = _REVIEW_DOC_TEXT
    return graph


def _review_run(monkeypatch, tmp_path, *extra_args, fake=None):
    monkeypatch.setattr(cli, "run_crawl", _stubbed_crawl_with_review_data)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)
    return cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg", "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes", *extra_args,
    ])


def test_formats_default_includes_review():
    assert _parse().formats == ["gedcom", "graphml", "csv", "review"]


def test_default_formats_write_a_complete_review_export(tmp_path, monkeypatch, capsys):
    """A plain run (no --formats flag) writes the review index and the
    documents store into --output-dir, with the cited document stored under
    its sha1 key and the log naming the paths and counts. It writes no
    export-time graph store: the explorer renders family sheets on demand."""
    import json

    assert _review_run(monkeypatch, tmp_path) == 0

    index_path = tmp_path / "Gruneberg_Wilhelm_review.json"
    documents_dir = tmp_path / "Gruneberg_Wilhelm_review_documents"
    graphs_dir = tmp_path / "Gruneberg_Wilhelm_review_graphs"
    assert index_path.is_file(), "review index not written by a default run"
    assert documents_dir.is_dir(), "review documents store not written by a default run"
    assert not graphs_dir.exists(), (
        "a default run must not pre-render the per-person graph store"
    )

    index = json.loads(index_path.read_text(encoding="utf-8"))
    assert index["subject"] == {"given": "Wilhelm", "surname": "Gruneberg"}
    assert index["documents_dir"] == "Gruneberg_Wilhelm_review_documents"
    assert "graphs_dir" not in index, "no graphs store is written any more"
    entry = next(e for e in index["documents"] if e["url"] == _REVIEW_DOC_URL)
    # Both dicts hold the URL: the fetched full text wins (document kind).
    assert entry["kind"] == "document"
    assert (documents_dir / entry["document"]).is_file()

    out = capsys.readouterr().out
    assert "Wrote review index" in out
    assert "Wrote review documents store" in out
    assert "1 stored, 0 snippet, 0 absent" in out
    assert "Review family graphs render on demand" in out
    assert "Wrote review graphs" not in out


def test_default_run_does_not_pre_render_family_graphs(tmp_path, monkeypatch, capsys):
    """Even when the crawl graph has family edges, a default run writes no
    graph store: the explorer renders those families on demand."""
    from odessa_tool.models import Evidence, Relationship

    def _stubbed_with_spouse(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        graph = PersonGraph()
        variants = load_variant_table()
        person = graph.get_or_create_person("Wilhelm", "Gruneberg", variants, 0)
        spouse = graph.get_or_create_person("Anna", "Gruneberg", variants, 0)
        graph.merge_person_attrs(
            person.id,
            birth_year="1895",
            fact_sources={"birth_year": FactSource(_REVIEW_DOC_URL, "husband row")},
        )
        graph.add_relationship(Relationship(
            type="spouse",
            person_a=person.id,
            person_b=spouse.id,
            confidence=0.9,
            evidence=Evidence(
                document_url=_REVIEW_DOC_URL,
                search_name="Wilhelm Gruneberg",
                category="",
                snippet_text="wife: Anna",
                pattern_name="spouse_row",
            ),
        ))
        if document_texts is not None:
            document_texts[_REVIEW_DOC_URL] = _REVIEW_DOC_TEXT
        if snippet_texts is not None:
            snippet_texts[_REVIEW_DOC_URL] = _REVIEW_DOC_TEXT
        return graph

    monkeypatch.setattr(cli, "run_crawl", _stubbed_with_spouse)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)
    exit_code = cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg", "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
    ])
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Review family graphs render on demand" in out
    assert "Wrote review graphs" not in out
    graphs_dir = tmp_path / "Gruneberg_Wilhelm_review_graphs"
    assert not graphs_dir.exists(), "no export-time graph store may be written"


def test_explicit_gedcom_formats_write_no_review_files(tmp_path, monkeypatch):
    """--formats gedcom opts out cleanly: the crawl still populates the
    out-param dicts (the stub proves they are handed over), but the
    export leg writes no review files at all."""
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["document_texts"] = document_texts
        captured["snippet_texts"] = snippet_texts
        return _stubbed_crawl_with_review_data(
            config, logger, state, document_texts, snippet_texts,
        )

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg", "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--formats", "gedcom", "--yes",
    ])

    assert exit_code == 0
    # main() really did pass the dicts down (the stub saw them, filled).
    assert captured["document_texts"] == {_REVIEW_DOC_URL: _REVIEW_DOC_TEXT}
    assert not list(tmp_path.glob("*_review*")), "review files written despite explicit --formats gedcom"


# ---------------------------------------------------------------------------
# --review-only (M011 S01 T04): the review-only export as a first-class mode.
# Resolution happens in main() before CrawlConfig is built, so the flag's
# effect is pinned through the config the stubbed crawl captured, not only
# through the written files. Conflict rule: only the pinned default four-list
# or "review" itself may combine with the flag; anything else is refused
# loudly (parser.error, exit 2) instead of silently overridden.
# ---------------------------------------------------------------------------


def test_review_only_reaches_crawl_config_and_writes_only_the_review_export(
    tmp_path, monkeypatch, capsys,
):
    """The run writes the review index, documents store and graphs dir and
    no .ged/.graphml/.csv/.dot/.png at all -- and the resolved formats land
    in the CrawlConfig the crawl actually received (export_formats ==
    ["review"]), with linked_ids never entering the picture: the review
    index stamps no linked_gedcom badge field (the review-only shape)."""
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return _stubbed_crawl_with_review_data(
            config, logger, state, document_texts, snippet_texts,
        )

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg", "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--review-only", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].export_formats == ["review"], (
        "--review-only must resolve to CrawlConfig.export_formats, not exist as "
        "a parser-only flag the export leg re-invents"
    )
    index_path = tmp_path / "Gruneberg_Wilhelm_review.json"
    assert index_path.is_file(), "review index not written by --review-only"
    assert (tmp_path / "Gruneberg_Wilhelm_review_documents").is_dir()
    assert not (tmp_path / "Gruneberg_Wilhelm_review_graphs").exists()
    for pattern in ("*.ged", "*.graphml", "*.csv", "*.dot", "*.png"):
        assert not list(tmp_path.glob(pattern)), (
            f"{pattern} written despite --review-only"
        )
    # No linked GEDCOM (nothing was written that could stamp it) and the
    # index carries the badge field nowhere: the pre-S03 review-only shape.
    assert "linked_gedcom" not in index_path.read_text(encoding="utf-8")


def test_review_only_with_a_conflicting_explicit_formats_list_exits_2(capsys):
    """--formats gedcom --review-only is refused loudly: usage error exit 2
    naming both flags, before any config is built or any request spent."""
    with pytest.raises(SystemExit) as excinfo:
        cli.main([
            "--given", "Wilhelm", "--surname", "Gruneberg",
            "--contact", "test@example.invalid", "--formats", "gedcom", "--review-only",
        ])
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "--review-only" in err
    assert "--formats" in err
    assert "gedcom" in err


def test_review_only_accepts_explicit_formats_review_and_the_typed_default(
    tmp_path, monkeypatch,
):
    """Redundant-but-unambiguous combinations proceed review-only: the
    explicit review list (test (c) in the plan) and a fully typed default
    list -- an explicitly typed default is indistinguishable from the
    omitted flag and resolves to the same review-only outcome, so the
    conflict is reserved for genuinely contradictory lists."""
    for extra in (["--formats", "review"],
                  ["--formats", "gedcom", "graphml", "csv", "review"]):
        run_dir = tmp_path / "--".join(extra)
        exit_code = _review_run(monkeypatch, run_dir, *extra, "--review-only")
        assert exit_code == 0
        assert (run_dir / "Gruneberg_Wilhelm_review.json").is_file(), (
            f"review-only run with {extra} wrote no review index"
        )
        for pattern in ("*.ged", "*.graphml", "*.csv", "*.dot", "*.png"):
            assert not list(run_dir.glob(pattern)), (
                f"{pattern} written despite --review-only with {extra}"
            )


# ---------------------------------------------------------------------------
# --no-blood-eligibility-gate / --allow-out-of-scope-subject /
# --ambiguity-fallback-max-requests (M093/S02/T04): the gate's field
# rollback, its override and its fallback cap must be reachable from the
# CLI, and the pre-flight refusal must exit non-zero at both run_crawl
# call sites -- the plain call and the TUI branch (admission case 2).
# ---------------------------------------------------------------------------


def test_no_blood_eligibility_gate_flag_rolls_back(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--no-blood-eligibility-gate", "--allow-out-of-scope-subject",
        "--ambiguity-fallback-max-requests", "7",
        "--output-dir", str(tmp_path), "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    # The rollback is a CrawlConfig field, not a parser-only flag: a flag
    # that never reaches the config fails silently.
    assert captured["config"].blood_eligibility_gate is False
    assert captured["config"].allow_out_of_scope_subject is True
    assert captured["config"].ambiguity_fallback_max_requests == 7

    # The documented defaults still stand when the flags are omitted.
    default_args = _parse()
    assert default_args.blood_eligibility_gate is True
    assert default_args.allow_out_of_scope_subject is False
    assert default_args.ambiguity_fallback_max_requests == 96


@pytest.mark.parametrize("call_site", [[], ["--tui"]])
def test_out_of_scope_subject_error_exits_non_zero(
    tmp_path, monkeypatch, capsys, call_site,
):
    """An explicit out-of-scope --search-subject is refused pre-flight: the
    message lands on stderr and the process exits non-zero, from the plain
    call site and the TUI branch alike. The refusal is raised before any
    request, so the fake never writes an export either."""
    message = (
        "Eligibility refusal: an explicit search subject is outside the "
        "root's blood-affinal scope ring (blood relative, affinal spouse, or "
        "in-law parent) or is not recorded: 'Otto Brenner' (canonical "
        "identity: 'Otto' 'Brenner'). Use --allow-out-of-scope-subject to "
        "search this subject as a terminal direct subject, or "
        "--no-blood-eligibility-gate to restore the pre-gate traversal."
    )

    def refusing_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        raise crawl.EligibilityRefusalError(message)

    monkeypatch.setattr(cli, "run_crawl", refusing_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--output-dir", str(tmp_path), "--formats", "csv", "--yes", *call_site,
    ])

    assert exit_code != 0
    captured = capsys.readouterr()
    assert "error:" in captured.err
    assert message in captured.err
    # The refusal is pre-flight: nothing was exported for a refused run.
    for pattern in ("*.csv", "*.ged", "*.json", "*.graphml"):
        assert not list(tmp_path.glob(pattern)), (
            f"{pattern} written despite the pre-flight refusal"
        )
