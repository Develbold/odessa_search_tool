"""Tests for the researcher-facing ``odessa-tool cache`` subcommands.

All fixtures are synthetic: tmp caches built with ``cache_store.write_entry``
(new-format entries carrying request records) plus hand-written plain v1
files (pre-audit entries, the shape every entry in the real cache has
today). Everything here is offline by construction -- the cache commands
never construct a session -- and asserts on metadata lines only, never
response text (INV-05).

The commands are driven through ``cli.main`` so the tests exercise the
real dispatch path: ``odessa-tool cache ...`` must return before
anything crawl-shaped (logging, robots disclosure, config) happens.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from odessa_tool import cache_store, cli


def _key(n: int) -> str:
    """A realistic-looking 64-hex cache key, distinct per n."""
    return f"{n:064x}"


def _write_recorded_entry(
    cache_dir: Path, *, key: str, search_name: str = "", search_category: str = "",
    url: str = "https://odessa3.org/cgi-bin/search.exe",
    at: str = "2026-01-01T00:00:00+00:00",
) -> None:
    """One new-format entry with a full request record (post-audit shape)."""
    cache_store.write_entry(cache_dir, key, {
        "status_code": 200,
        "url": url,
        "text": "<html>synthetic response body</html>",
        "headers": {"Content-Type": "text/html"},
        "request": {
            "method": "POST", "url": url, "params": None, "data": None,
            "search_name": search_name, "search_category": search_category, "at": at,
        },
    })


def _write_plain_v1(
    cache_dir: Path, key: str, url: str = "https://odessa3.org/some/doc.html",
    raw: str | None = None,
) -> None:
    """One hand-written plain v1 entry (pre-audit: no request record).

    ``raw`` overrides the body, e.g. to write a corrupt file.
    """
    payload = raw if raw is not None else json.dumps({
        "status_code": 200, "url": url, "text": "plain v1 body", "headers": {},
    })
    (Path(cache_dir) / f"{key}.json").write_text(payload, encoding="utf-8")


def _entry_lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if " | " in line]


# ---------------------------------------------------------------- list


def test_list_finds_an_entry_by_order_insensitive_name_tokens(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _write_recorded_entry(
        cache_dir, key=_key(1), search_name="Stumpp Karl",
        search_category="Bessarabian Collection", url="https://odessa3.org/cgi-bin/search.exe",
    )

    exit_code = cli.main(["cache", "list", "--cache-dir", str(cache_dir), "--name", "Karl Stumpp"])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "Stumpp Karl | Bessarabian Collection" in out
    assert "2026-01-01T00:00:00+00:00" in out
    assert "1 shown of 1 matching (1 total entries" in out


def test_list_category_filter_is_a_case_insensitive_substring(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _write_recorded_entry(cache_dir, key=_key(1), search_name="Stumpp Karl",
                          search_category="Bessarabian Collection")
    _write_recorded_entry(cache_dir, key=_key(2), search_name="Stumpp Karl",
                          search_category="Cemetery Records")

    exit_code = cli.main(["cache", "list", "--cache-dir", str(cache_dir),
                          "--category", "bessarabian"])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "Bessarabian Collection" in out
    assert "Cemetery Records" not in out
    assert "1 shown of 1 matching (2 total entries" in out


def test_list_name_and_category_filters_combine(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _write_recorded_entry(cache_dir, key=_key(1), search_name="Stumpp Karl",
                          search_category="Bessarabian Collection")
    _write_recorded_entry(cache_dir, key=_key(2), search_name="Anna Sterbdamm",
                          search_category="Bessarabian Collection")

    exit_code = cli.main(["cache", "list", "--cache-dir", str(cache_dir),
                          "--name", "Karl Stumpp", "--category", "bessarabian"])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "1 shown of 1 matching (2 total entries" in out
    assert "Anna Sterbdamm" not in out


def test_pre_audit_entries_match_no_filter_but_count_in_totals(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _write_plain_v1(cache_dir, _key(3), url="https://odessa3.org/some/doc.html")
    _write_recorded_entry(cache_dir, key=_key(1), search_name="Stumpp Karl",
                          search_category="Bessarabian Collection")

    exit_code = cli.main(["cache", "list", "--cache-dir", str(cache_dir), "--name", "Stumpp"])
    out = capsys.readouterr().out
    assert exit_code == 0
    # The pre-audit entry matches no name filter (no request record)...
    assert "https://odessa3.org/some/doc.html" not in out
    # ...but still counts in the directory totals.
    assert "1 shown of 1 matching (2 total entries" in out

    # Reachable only via an unfiltered list, shown with "-" placeholders.
    exit_code = cli.main(["cache", "list", "--cache-dir", str(cache_dir)])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert "https://odessa3.org/some/doc.html" in out
    assert "- | - | 200 |" in out
    assert "2 shown of 2 matching (2 total entries" in out


def test_list_limit_caps_lines_and_the_note_counts_the_remainder(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    for i in range(3):
        _write_recorded_entry(cache_dir, key=_key(i), search_name=f"Person {i}",
                              search_category="Bessarabian Collection")

    exit_code = cli.main(["cache", "list", "--cache-dir", str(cache_dir), "--limit", "2"])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert len(_entry_lines(out)) == 2
    assert "2 shown of 3 matching (3 total entries" in out
    assert "... and 1 more (use --limit 0)" in out

    exit_code = cli.main(["cache", "list", "--cache-dir", str(cache_dir), "--limit", "0"])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert len(_entry_lines(out)) == 3
    assert "3 shown of 3 matching (3 total entries" in out
    assert "--limit 0" not in out  # nothing capped, no note


def test_list_on_an_empty_existing_dir_exits_zero_with_zero_counts(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()

    exit_code = cli.main(["cache", "list", "--cache-dir", str(cache_dir)])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "0 shown of 0 matching (0 total entries, 0 bytes on disk)" in out


def test_list_on_a_missing_cache_dir_exits_2(tmp_path, capsys):
    exit_code = cli.main(["cache", "list", "--cache-dir", str(tmp_path / "nope")])
    assert exit_code == 2
    assert "does not exist" in capsys.readouterr().err


def test_list_rejects_a_negative_limit_with_exit_2(tmp_path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["cache", "list", "--cache-dir", str(cache_dir), "--limit", "-1"])
    assert excinfo.value.code == 2


def test_list_skips_a_corrupt_entry_without_crashing(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _write_plain_v1(cache_dir, _key(9), raw="not json at all")
    _write_recorded_entry(cache_dir, key=_key(1), search_name="Stumpp Karl",
                          search_category="Bessarabian Collection")

    exit_code = cli.main(["cache", "list", "--cache-dir", str(cache_dir)])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "Stumpp Karl" in out
    assert _key(9) not in out  # the corrupt entry produces no line
    assert "1 shown of 1 matching (2 total entries" in out


def test_cache_without_a_subcommand_is_a_usage_error(capsys):
    assert cli.main(["cache"]) == 2
    assert "subcommand" in capsys.readouterr().err


# ------------------------------------------------- --cache-dir wiring


def test_root_cache_dir_given_before_the_subcommand_survives():
    args = cli.build_arg_parser().parse_args(
        ["--cache-dir", "/root/cache", "cache", "list"]
    )
    assert args.cache_dir == Path("/root/cache")


def test_subcommand_cache_dir_overrides_the_root_one():
    args = cli.build_arg_parser().parse_args(
        ["--cache-dir", "/root/cache", "cache", "list", "--cache-dir", "/sub/cache"]
    )
    assert args.cache_dir == Path("/sub/cache")


def test_cache_dir_defaults_to_the_root_default_without_either_form():
    args = cli.build_arg_parser().parse_args(["cache", "list"])
    assert args.cache_dir == Path(".odessa_cache")


# ------------------------------------------------------------ invalidate


def test_invalidate_dry_run_deletes_nothing_and_prints_the_would_delete_lines(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _write_recorded_entry(cache_dir, key=_key(1), search_name="Stumpp Karl",
                          search_category="Bessarabian Collection")
    _write_recorded_entry(cache_dir, key=_key(2), search_name="Anna Sterbdamm",
                          search_category="Cemetery Records")

    cli.main(["cache", "list", "--cache-dir", str(cache_dir), "--name", "Stumpp"])
    list_lines = _entry_lines(capsys.readouterr().out)

    exit_code = cli.main(["cache", "invalidate", "--cache-dir", str(cache_dir),
                          "--name", "Stumpp", "--dry-run"])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert _entry_lines(out) == list_lines  # exactly what list would show
    assert "nothing deleted" in out
    assert (cache_dir / f"{_key(1)}.json.gz").exists()
    assert (cache_dir / f"{_key(2)}.json.gz").exists()


def test_invalidate_deletes_both_formats_of_matching_keys(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _write_recorded_entry(cache_dir, key=_key(1), search_name="Stumpp Karl",
                          search_category="Bessarabian Collection")
    # The crash-mid-migration shape: both a compressed and a plain file
    # for the same key. Both must go.
    _write_plain_v1(cache_dir, _key(1), url="https://odessa3.org/cgi-bin/search.exe")
    _write_recorded_entry(cache_dir, key=_key(2), search_name="Anna Sterbdamm",
                          search_category="Cemetery Records")

    exit_code = cli.main(["cache", "invalidate", "--cache-dir", str(cache_dir),
                          "--name", "Stumpp"])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert not (cache_dir / f"{_key(1)}.json.gz").exists()
    assert not (cache_dir / f"{_key(1)}.json").exists()
    assert (cache_dir / f"{_key(2)}.json.gz").exists()
    assert "removed 2 files" in out
    assert "bytes reclaimed" in out


def test_invalidate_without_a_filter_refuses_with_exit_2(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _write_recorded_entry(cache_dir, key=_key(1), search_name="Stumpp Karl",
                          search_category="Bessarabian Collection")

    exit_code = cli.main(["cache", "invalidate", "--cache-dir", str(cache_dir)])
    assert exit_code == 2
    assert "refusing" in capsys.readouterr().err
    assert (cache_dir / f"{_key(1)}.json.gz").exists()  # nothing deleted

    # A whitespace-only --name is not an effective filter either.
    exit_code = cli.main(["cache", "invalidate", "--cache-dir", str(cache_dir),
                          "--name", "   "])
    assert exit_code == 2
    assert (cache_dir / f"{_key(1)}.json.gz").exists()


def test_invalidate_all_deletes_everything_including_pre_audit_and_corrupt(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _write_recorded_entry(cache_dir, key=_key(1), search_name="Stumpp Karl",
                          search_category="Bessarabian Collection")
    _write_plain_v1(cache_dir, _key(2))
    _write_plain_v1(cache_dir, _key(3), raw="corrupt bytes")

    exit_code = cli.main(["cache", "invalidate", "--cache-dir", str(cache_dir), "--all"])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert sorted(p.name for p in cache_dir.iterdir()) == []
    assert "removed 3 files" in out


def test_invalidate_on_a_missing_cache_dir_exits_2(tmp_path, capsys):
    exit_code = cli.main(["cache", "invalidate", "--cache-dir", str(tmp_path / "nope")])
    assert exit_code == 2
    assert "does not exist" in capsys.readouterr().err


# --------------------------------------------------------------- migrate


def test_migrate_through_the_cli_converts_counts_and_is_idempotent(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _write_plain_v1(cache_dir, _key(1))
    _write_plain_v1(cache_dir, _key(2))
    corrupt = cache_dir / f"{_key(9)}.json"
    corrupt.write_text("corrupt bytes", encoding="utf-8")

    exit_code = cli.main(["cache", "migrate", "--cache-dir", str(cache_dir)])
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "'compressed': 2" in captured.out
    assert "'corrupt': 1" in captured.out
    assert f"{_key(9)}.json" in captured.err  # corrupt filename warned, not printed to stdout
    assert (cache_dir / f"{_key(1)}.json.gz").exists()
    assert not (cache_dir / f"{_key(1)}.json").exists()
    assert corrupt.exists()  # a corrupt entry is left in place

    # Idempotent: the second run converts nothing and still exits 0.
    exit_code = cli.main(["cache", "migrate", "--cache-dir", str(cache_dir)])
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "'compressed': 0" in captured.out
    assert "'corrupt': 1" in captured.out
    assert f"{_key(9)}.json" in captured.err


def test_migrate_on_a_missing_cache_dir_exits_2(tmp_path, capsys):
    exit_code = cli.main(["cache", "migrate", "--cache-dir", str(tmp_path / "nope")])
    assert exit_code == 2
    assert "does not exist" in capsys.readouterr().err


def test_migrate_with_nothing_to_do_exits_zero(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()

    exit_code = cli.main(["cache", "migrate", "--cache-dir", str(cache_dir)])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "'compressed': 0" in out
    assert "'already_gz': 0" in out