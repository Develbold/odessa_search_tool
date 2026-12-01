"""Git-surface tests for the INV-05 scanner's ``--messages`` and ``--full-names`` modes.

``--history`` sweeps blobs; commit messages are a separate reachable surface,
and the operator's exact-full-name audit is a third surface the surname
watchlist cannot see. These tests build throwaway git repositories (never the
project's own history) and drive the real CLI as a subprocess, so they exercise
argument parsing, the structural assertions, the summary lines and the exit
codes together -- the same way the tracked pre-commit hook invokes the scanner.

Every seed is the scanner's own synthetic canary (``SELF_TEST_CANARY`` and
``SELF_TEST_CANARY_PARTNER``), invented words with no real-world referent, so
this file commits no personal data and stays inside the committed synthetic
lexicon.

What is pinned here:
  * a watchlisted token in a commit message is detected and named;
  * a clean message is not reported;
  * ``history_assertions()`` still bites in messages mode (a configured remote
    and a tracked ``.planning`` tree each fail the gate);
  * the summary line is emitted in both the clean and dirty case;
  * ``--history`` does NOT silently start scanning messages (additivity);
  * ``--full-names`` counts hits per surface (tree/history/messages), prints
    no matched name, is report-only by default, fails ``--strict`` on a hit,
    and rejects a missing/empty/watchlist-shaped names file with exit 2;
  * the default watchlist path is the repository root's
    ``personal_data_watchlist.txt``, and a legacy ``.gsd/``-only watchlist is
    not silently picked up;
  * whole-name matching never fires inside a longer name or a reversed pair.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCANNER_PATH = Path(__file__).parent.parent / "scripts" / "scan_personal_data.py"


def _load_scanner():
    """Load scripts/scan_personal_data.py by path (scripts/ is not importable)."""
    spec = importlib.util.spec_from_file_location(
        "scan_personal_data_git_under_test", SCANNER_PATH
    )
    assert spec is not None and spec.loader is not None, (
        f"the INV-05 scanner must exist at {SCANNER_PATH}"
    )
    module = importlib.util.module_from_spec(spec)
    # Register before exec: dataclass resolution needs sys.modules on 3.12+.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


scanner = _load_scanner()


# --------------------------------------------------------------- git fixtures


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run git inside ``repo`` with a hermetic identity and no user config."""
    return subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=INV-05 Test",
            "-c",
            "user.email=inv05@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        capture_output=True,
        text=True,
        check=True,
    )


def _init_repo(path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def _commit(repo: Path, message: str, filename: str, content: str) -> str:
    """Write ``content`` to ``filename`` and commit with ``message``; return sha."""
    target = repo / filename
    target.write_text(content, encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _write_watchlist(path: Path, *directives: str) -> Path:
    path.write_text("\n".join(directives) + "\n", encoding="utf-8")
    return path


def _run_scanner(repo: Path, watchlist: Path, *modes: str) -> subprocess.CompletedProcess[str]:
    """Run the CLI from ``repo`` so its relative git commands see that repo."""
    return subprocess.run(
        [
            sys.executable,
            str(SCANNER_PATH),
            *modes,
            "--watchlist",
            str(watchlist),
        ],
        cwd=repo,
        capture_output=True,
        text=True,
    )


def _write_names(path: Path, *names: str) -> Path:
    """Write an operator names file (one full name per line, never committed)."""
    path.write_text("\n".join(names) + "\n", encoding="utf-8")
    return path


def _run_full_names(
    repo: Path,
    names_file: Path | str,
    *flags: str,
) -> subprocess.CompletedProcess[str]:
    """Run the exact-name audit from ``repo``; ``names_file`` stays outside it."""
    return subprocess.run(
        [
            sys.executable,
            str(SCANNER_PATH),
            "--full-names",
            "--names-file",
            str(names_file),
            *flags,
        ],
        cwd=repo,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def canary_watchlist(tmp_path: Path) -> Path:
    """A one-directive watchlist for the scanner's synthetic canary."""
    return _write_watchlist(
        tmp_path / "watchlist.txt", f"uni:{scanner.SELF_TEST_CANARY}"
    )


def _run_scanner_default(repo: Path, *modes: str) -> subprocess.CompletedProcess[str]:
    """Run the CLI from ``repo`` without ``--watchlist`` (default path)."""
    return subprocess.run(
        [sys.executable, str(SCANNER_PATH), *modes],
        cwd=repo,
        capture_output=True,
        text=True,
    )


# ------------------------------------------------- default watchlist path


def test_tree_mode_defaults_to_the_repository_root_watchlist(tmp_path):
    """Without ``--watchlist`` the scanner reads the root copy, so the hook's
    explicit path and the everyday scan cannot drift apart."""
    repo = _init_repo(tmp_path / "repo")
    (repo / scanner.DEFAULT_WATCHLIST.name).write_text(
        f"uni:{scanner.SELF_TEST_CANARY}\n", encoding="utf-8"
    )
    _commit(repo, "chore: clean", "a.txt", "clean\n")
    seeded = repo / "seeded.txt"
    seeded.write_text(
        f"{scanner.SELF_TEST_CANARY.capitalize()} Jakob  3 Jan 1901\n",
        encoding="utf-8",
    )
    _git(repo, "add", seeded.name)

    result = _run_scanner_default(repo, "--tree")

    assert result.returncode == 1, (
        "the root watchlist must be the default input; a seeded row it should "
        f"match exited {result.returncode}. stderr={result.stderr!r}"
    )
    assert scanner.SELF_TEST_CANARY in result.stdout, (
        f"the default-path scan must report the canary; stdout={result.stdout!r}"
    )
    assert "tree scan: 1 hit(s)" in result.stdout, result.stdout


def test_tree_mode_does_not_fall_back_to_a_legacy_dot_gsd_watchlist(tmp_path):
    """The move is a move: a watchlist left only under ``.gsd/`` is no longer
    read, so an operator cannot think a gate is running when it is not."""
    repo = _init_repo(tmp_path / "repo")
    legacy = repo / ".gsd" / "personal_data_watchlist.txt"
    legacy.parent.mkdir()
    legacy.write_text(f"uni:{scanner.SELF_TEST_CANARY}\n", encoding="utf-8")
    _commit(repo, "chore: clean", "a.txt", "clean\n")
    seeded = repo / "seeded.txt"
    seeded.write_text(
        f"{scanner.SELF_TEST_CANARY.capitalize()} Jakob  3 Jan 1901\n",
        encoding="utf-8",
    )
    _git(repo, "add", seeded.name)

    result = _run_scanner_default(repo, "--tree")

    assert result.returncode == 0, (
        "no root watchlist means the scan must loud-skip, not fall back to the "
        f"legacy .gsd copy; exit={result.returncode} stdout={result.stdout!r}"
    )
    assert "SKIPPED (loud)" in result.stderr, (
        f"the absence must be loud and explicit; stderr={result.stderr!r}"
    )
    assert scanner.DEFAULT_WATCHLIST.name in result.stderr, result.stderr


# ------------------------------------------------------------ messages mode


def test_messages_mode_detects_a_canary_commit_message(tmp_path, canary_watchlist):
    """A watchlisted token in a commit message is reported against its commit."""
    repo = _init_repo(tmp_path / "repo")
    clean_sha = _commit(repo, "chore: clean commit message", "a.txt", "clean\n")
    dirty_sha = _commit(
        repo,
        f"docs: note the {scanner.SELF_TEST_CANARY.capitalize()} family",
        "b.txt",
        "unrelated body\n",
    )

    result = _run_scanner(repo, canary_watchlist, "--messages")

    assert result.returncode == 1, (
        "a watchlisted token in a commit message must fail the messages gate -- "
        f"got exit {result.returncode}, stdout={result.stdout!r}"
    )
    assert f"commit:{dirty_sha[:12]}" in result.stdout, (
        "the hit must be anchored to the offending commit sha (name-free "
        f"source id); stdout={result.stdout!r}"
    )
    assert scanner.SELF_TEST_CANARY in result.stdout, (
        "the operator-facing stdout must name the matched token so the hit is "
        f"actionable; stdout={result.stdout!r}"
    )
    assert f"commit:{clean_sha[:12]}" not in result.stdout, (
        "a clean commit message must not be reported; "
        f"stdout={result.stdout!r}"
    )
    assert "messages scan: 1 hit(s), 0 assertion failure(s)" in result.stdout, (
        "the summary line is the gate's machine-readable verdict; "
        f"stdout={result.stdout!r}"
    )


def test_messages_mode_passes_a_clean_repository(tmp_path, canary_watchlist):
    """No watchlisted token and no structural failure exits 0 with a clean line."""
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "chore: add a harmless file", "a.txt", "clean\n")

    result = _run_scanner(repo, canary_watchlist, "--messages")

    assert result.returncode == 0, (
        f"a clean repo must pass --messages; stdout={result.stdout!r}"
    )
    assert "messages scan: 0 hit(s), 0 assertion failure(s)" in result.stdout, (
        f"the clean summary line must still be emitted; stdout={result.stdout!r}"
    )
    assert "-- clean" in result.stdout


def test_messages_mode_fails_when_a_remote_is_configured(tmp_path, canary_watchlist):
    """The R002 no-push assertion bites in messages mode, not just --history."""
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "chore: harmless", "a.txt", "clean\n")
    _git(repo, "remote", "add", "origin", "https://example.invalid/repo.git")

    result = _run_scanner(repo, canary_watchlist, "--messages")

    assert result.returncode == 1, (
        "a configured remote must fail the messages gate -- the message surface "
        f"cannot pass while a structural assertion fails; stdout={result.stdout!r}"
    )
    assert "ASSERTION FAILURE" in result.stdout
    assert "1 assertion failure(s)" in result.stdout


def test_messages_mode_fails_when_planning_is_tracked(tmp_path, canary_watchlist):
    """A tracked ``.planning`` tree fails the assertion in messages mode too."""
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "chore: harmless", "a.txt", "clean\n")
    planning = repo / ".planning"
    planning.mkdir()
    (planning / "note.md").write_text("planning note\n", encoding="utf-8")
    _git(repo, "add", ".planning/note.md")
    _git(repo, "commit", "-q", "-m", "chore: add planning")

    result = _run_scanner(repo, canary_watchlist, "--messages")

    assert result.returncode == 1, (
        "a tracked .planning tree must fail the messages gate; "
        f"stdout={result.stdout!r}"
    )
    assert ".planning" in result.stdout
    assert "1 assertion failure(s)" in result.stdout


# ----------------------------------------------------------- full-name audit

CANARY_FULL_NAME = f"{scanner.SELF_TEST_CANARY} {scanner.SELF_TEST_CANARY_PARTNER}"


@pytest.fixture
def names_file(tmp_path: Path) -> Path:
    """An operator names file holding one invented full name, outside the repo."""
    return _write_names(tmp_path / "names.txt", CANARY_FULL_NAME)


def _canary_repo(tmp_path: Path) -> Path:
    """A repo whose tree, history and message each carry the canary full name."""
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "chore: clean commit message", "clean.txt", "no names here\n")
    _commit(
        repo,
        f"docs: note the {CANARY_FULL_NAME.title()} family",
        "family.txt",
        f"{CANARY_FULL_NAME.title()}, Jakob  3 Jan 1901\n",
    )
    return repo


def test_full_names_counts_every_surface_and_prints_no_name(tmp_path, names_file):
    """tree/history/messages each report their hit; stdout carries no name."""
    repo = _canary_repo(tmp_path)

    result = _run_full_names(repo, names_file)

    assert result.returncode == 0, (
        "the audit is report-only by default; hits must not fail the run -- "
        f"got {result.returncode}, stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    assert "full-names tree scan: 1 hit(s)" in result.stdout, result.stdout
    assert "full-names history scan: 1 hit(s)" in result.stdout, result.stdout
    assert "full-names messages scan: 1 hit(s)" in result.stdout, result.stdout
    assert "full-names audit (report-only): 3 hit(s) across 3 surface(s), 1 name(s) checked" in result.stdout, (
        f"the aggregate line must total every surface; stdout={result.stdout!r}"
    )
    # The whole point: an inventory made from this output is committable.
    for part in CANARY_FULL_NAME.split():
        assert part not in result.stdout, (
            "the audit must print source ids only, never the matched name; "
            f"stdout={result.stdout!r}"
        )
        assert part not in result.stderr, f"stderr={result.stderr!r}"


def test_full_names_strict_exits_one_on_a_hit(tmp_path, names_file):
    """--strict turns the report into a gate, without leaking the name."""
    repo = _canary_repo(tmp_path)

    result = _run_full_names(repo, names_file, "--strict")

    assert result.returncode == 1, (
        f"--strict must exit 1 on any hit; stdout={result.stdout!r}"
    )
    for part in CANARY_FULL_NAME.split():
        assert part not in result.stdout


def test_full_names_scope_narrows_to_one_surface(tmp_path, names_file):
    """--scope tree reports only the tree line for that surface."""
    repo = _canary_repo(tmp_path)

    result = _run_full_names(repo, names_file, "--scope", "tree")

    assert result.returncode == 0, result.stdout
    assert "full-names tree scan: 1 hit(s)" in result.stdout
    assert "full-names history scan" not in result.stdout
    assert "full-names messages scan" not in result.stdout
    assert "across 1 surface(s)" in result.stdout


def test_full_names_clean_repository_reports_zero(tmp_path, names_file):
    """A clean repo reports zero hits per surface and says -- clean."""
    repo = _init_repo(tmp_path / "clean")
    _commit(repo, "chore: harmless", "a.txt", "nothing to see\n")

    result = _run_full_names(repo, names_file, "--strict")

    assert result.returncode == 0, (
        f"no hit means --strict stays clean; stdout={result.stdout!r}"
    )
    assert "0 hit(s) across 3 surface(s)" in result.stdout
    assert "-- clean" in result.stdout


def test_full_names_does_not_match_inside_a_longer_name(tmp_path, names_file):
    """Whole-name boundaries: prefix-extension, hyphenation and reversal miss."""
    repo = _init_repo(tmp_path / "boundary")
    surname, given = CANARY_FULL_NAME.split()
    _commit(
        repo,
        "chore: boundary rows",
        "rows.txt",
        # Suffixed longer surname (never a substring match).
        f"{surname.title()} {given.title()}heimer, Jakob  1 Jan 1900\n"
        # Hyphenated compound extension of the given name.
        f"{surname.title()} {given.title()}-Huber, Anna  2 Jan 1901\n"
        # Reversed pair is a different phrase, not this full name.
        f"{given.title()} {surname.title()}, Karl  3 Jan 1902\n",
    )

    result = _run_full_names(repo, names_file, "--scope", "tree", "--strict")

    assert result.returncode == 0, (
        "none of the boundary rows is the exact full name, so the audit must "
        f"stay clean; stdout={result.stdout!r}"
    )
    assert "full-names tree scan: 0 hit(s)" in result.stdout


def test_full_names_missing_names_file_exits_two(tmp_path, names_file):
    """A missing names file is a usage error (exit 2), not a silent clean pass."""
    repo = _canary_repo(tmp_path)

    result = _run_full_names(repo, tmp_path / "absent.txt")

    assert result.returncode == 2, (
        "a missing names file must be a usage error -- reporting clean would "
        f"fake an audit; got {result.returncode}: {result.stderr!r}"
    )
    assert "names file not found" in result.stderr
    assert "Traceback" not in result.stderr


def test_full_names_empty_names_file_exits_two(tmp_path):
    """An empty names file (only comments/blank lines) is a usage error."""
    repo = _canary_repo(tmp_path)
    empty = (tmp_path / "empty.txt")
    empty.write_text("# nothing here\n\n", encoding="utf-8")

    result = _run_full_names(repo, empty)

    assert result.returncode == 2, (
        f"an empty names file must be a usage error; stderr={result.stderr!r}"
    )
    assert "names file is empty" in result.stderr


def test_full_names_rejects_watchlist_directives_exits_two(tmp_path):
    """A uni:/bi: names file is refused so it cannot stand in for the watchlist."""
    repo = _canary_repo(tmp_path)
    confused = _write_names(tmp_path / "confused.txt", f"uni:{scanner.SELF_TEST_CANARY}")

    result = _run_full_names(repo, confused)

    assert result.returncode == 2, (
        f"a watchlist-shaped names file must be refused; stderr={result.stderr!r}"
    )
    assert "watchlist directive prefix" in result.stderr


def test_full_names_undecodable_names_file_exits_two(tmp_path):
    """A non-UTF-8 names file is a usage error, not a traceback."""
    repo = _canary_repo(tmp_path)
    bad = tmp_path / "latin1.txt"
    bad.write_bytes(b"caf\xe9 nebelkranz\n")

    result = _run_full_names(repo, bad)

    assert result.returncode == 2, (
        f"an undecodable names file must be a usage error; stderr={result.stderr!r}"
    )
    assert "not valid UTF-8" in result.stderr
    assert "Traceback" not in result.stderr


def test_full_names_outside_a_git_repository_exits_two(tmp_path, names_file):
    """An unusable git surface is reported as a usage error, not a traceback."""
    not_a_repo = tmp_path / "plain-dir"
    not_a_repo.mkdir()

    result = _run_full_names(not_a_repo, names_file, "--scope", "tree")

    assert result.returncode == 2, (
        "a directory with no git repository cannot be audited; the CLI must "
        f"say so instead of crashing; stderr={result.stderr!r}"
    )
    assert "git surface unavailable" in result.stderr
    assert "Traceback" not in result.stderr


def test_full_names_requires_names_file(tmp_path):
    """--full-names without --names-file is an argparse usage error (exit 2)."""
    result = subprocess.run(
        [sys.executable, str(SCANNER_PATH), "--full-names"],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
    assert "--names-file" in result.stderr


def test_full_names_flags_require_full_names_mode(tmp_path, names_file):
    """--names-file/--scope/--strict and the gate filters require the audit mode."""
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "chore: harmless", "a.txt", "clean\n")

    for flags in (
        ("--names-file", str(names_file)),
        ("--scope", "tree"),
        ("--strict",),
        ("--full-names-only",),
        ("--suppress-committed-lexicon",),
    ):
        result = subprocess.run(
            [sys.executable, str(SCANNER_PATH), "--tree", *flags],
            cwd=repo,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 2, (
            f"{flags} must be rejected without --full-names; "
            f"got {result.returncode}: {result.stderr!r}"
        )


def test_full_names_is_mutually_exclusive_with_other_modes():
    """--full-names cannot be combined with another mode flag."""
    result = subprocess.run(
        [
            sys.executable,
            str(SCANNER_PATH),
            "--full-names",
            "--history",
            "--names-file",
            "names.txt",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2, (
        f"argparse must reject --full-names with --history; stderr={result.stderr!r}"
    )


# ------------------------------------------------- exact-name gate filters


def test_full_names_only_ignores_bare_surname_entries(tmp_path):
    """The gate keeps multi-token names and ignores the audit's bare surnames."""
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "chore: clean", "clean.txt", "clean\n")
    bare = repo / "bare.txt"
    bare.write_text(f"{scanner.SELF_TEST_CANARY.capitalize()} family\n", encoding="utf-8")
    _git(repo, "add", bare.name)
    names = _write_names(
        tmp_path / "names.txt", scanner.SELF_TEST_CANARY, CANARY_FULL_NAME
    )

    reported = _run_full_names(repo, names, "--scope", "tree", "--strict")
    assert reported.returncode == 1, (
        "the bare surname entry must match the bare occurrence; "
        f"stdout={reported.stdout!r}"
    )

    gated = _run_full_names(
        repo, names, "--scope", "tree", "--strict", "--full-names-only"
    )
    assert gated.returncode == 0, (
        "--full-names-only must ignore the bare surname entry; "
        f"stdout={gated.stdout!r}"
    )
    assert "full-names tree scan: 0 hit(s)" in gated.stdout


def test_suppress_committed_lexicon_skips_synthetic_names(tmp_path):
    """A synthetic/sanctioned full name is reported by the audit but skipped
    by the gate filter, so the corpus-wide list cannot block every commit."""
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "chore: clean", "clean.txt", "clean\n")
    seeded = repo / "fixture.txt"
    seeded.write_text("Karl Mustermann  3 Jan 1901\n", encoding="utf-8")
    _git(repo, "add", seeded.name)
    names = _write_names(tmp_path / "names.txt", "Karl Mustermann")

    reported = _run_full_names(repo, names, "--scope", "tree", "--strict")
    assert reported.returncode == 1, (
        "without suppression the audit must report the synthetic full name; "
        f"stdout={reported.stdout!r}"
    )

    gated = _run_full_names(
        repo,
        names,
        "--scope",
        "tree",
        "--strict",
        "--suppress-committed-lexicon",
    )
    assert gated.returncode == 0, (
        "the gate filter must skip the committed synthetic name; "
        f"stdout={gated.stdout!r}"
    )
    assert "full-names tree scan: 0 hit(s)" in gated.stdout
    assert "committed lexicon suppressed" in gated.stdout


def test_suppress_committed_lexicon_still_flags_a_pool_external_name(tmp_path):
    """Suppression must not hide a name outside the committed lexicon."""
    repo = _canary_repo(tmp_path)
    names = _write_names(tmp_path / "names.txt", CANARY_FULL_NAME)

    result = _run_full_names(
        repo,
        names,
        "--scope",
        "tree",
        "--strict",
        "--full-names-only",
        "--suppress-committed-lexicon",
    )

    assert result.returncode == 1, (
        "a pool-external canary full name must survive the gate filter; "
        f"stdout={result.stdout!r}"
    )
    assert "full-names tree scan: 1 hit(s)" in result.stdout


def test_full_names_library_entry_point_is_name_free(tmp_path, names_file, monkeypatch):
    """``scan_names(..., 'all')`` returns source ids only, never a name field."""
    repo = _canary_repo(tmp_path)
    monkeypatch.chdir(repo)

    hits = scanner.scan_names(names_file, "all")

    assert len(hits) == 3, (
        "one hit per surface (tree line, reachable blob line, message line); "
        f"got {[str(hit) for hit in hits]!r}"
    )
    assert {hit.source.split(":")[0] for hit in hits} >= {"blob", "commit"}
    assert not hasattr(hits[0], "name"), (
        "a NameHit must not carry the matched name -- the audit's output has "
        "to stay committable"
    )
    for hit in hits:
        assert CANARY_FULL_NAME not in str(hit)


# -------------------------------------------------------------- additivity


def test_history_mode_does_not_scan_commit_messages(tmp_path, canary_watchlist):
    """--history is blobs-only: the message-only canary is invisible to it.

    This pins the additive surface. If ``--history`` ever starts reading commit
    messages, a rewrite could 'pass' the wrong gate for the wrong reason and the
    dedicated ``--messages`` gate would lose its meaning.
    """
    repo = _init_repo(tmp_path / "repo")
    _commit(
        repo,
        f"docs: the {scanner.SELF_TEST_CANARY.capitalize()} family",
        "a.txt",
        "clean body, no canary\n",
    )

    history = _run_scanner(repo, canary_watchlist, "--history")
    messages = _run_scanner(repo, canary_watchlist, "--messages")

    assert history.returncode == 0, (
        "--history must scan blobs only and therefore pass here; if it fails, "
        "the mode silently widened to the message surface. "
        f"stdout={history.stdout!r}"
    )
    assert "history scan: 0 hit(s), 0 assertion failure(s)" in history.stdout
    assert messages.returncode == 1, (
        "the same repo must fail --messages, proving the canary really is "
        f"present in a message; stdout={messages.stdout!r}"
    )


def test_help_lists_every_mode():
    """--help documents every surface, including the operator full-name audit."""
    result = subprocess.run(
        [sys.executable, str(SCANNER_PATH), "--help"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    for mode in (
        "--tree",
        "--history",
        "--messages",
        "--full-names",
        "--names-file",
        "--scope",
        "--strict",
        "--all-objects",
        "--audit",
        "--self-test",
    ):
        assert mode in result.stdout, (
            f"{mode} must be documented in --help; got {result.stdout!r}"
        )


def test_messages_mode_passes_an_empty_repository(tmp_path, canary_watchlist):
    """A repository with no commits yields an empty log, not a crash or a pass."""
    repo = _init_repo(tmp_path / "empty")

    result = _run_scanner(repo, canary_watchlist, "--messages")

    assert result.returncode == 0, (
        f"an empty repository must scan as clean; stdout={result.stdout!r} "
        f"stderr={result.stderr!r}"
    )
    assert "messages scan: 0 hit(s), 0 assertion failure(s)" in result.stdout
    assert "Traceback" not in result.stderr


def test_messages_mode_survives_a_non_utf8_commit_message(tmp_path, canary_watchlist):
    """A legacy non-UTF-8 message is decoded leniently, not fatal.

    Commit messages are byte strings; an old commit may carry Latin-1 text. The
    gate must scan it (``errors=\"replace\"``) rather than crash and report
    nothing -- a crash that exits non-zero for the wrong reason is as bad as a
    silent pass because it hides whether the message surface is clean.
    """
    repo = _init_repo(tmp_path / "legacy")
    (repo / "a.txt").write_text("clean\n", encoding="utf-8")
    message_file = tmp_path / "message.bin"
    message_file.write_bytes(b"chore: caf\xe9 legacy latin-1 message\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-F", str(message_file))

    result = _run_scanner(repo, canary_watchlist, "--messages")

    assert "Traceback" not in result.stderr, (
        "a non-UTF-8 commit message must not crash the gate; "
        f"stderr={result.stderr!r}"
    )
    assert result.returncode == 0, (
        f"the legacy message carries no watchlist token; stdout={result.stdout!r}"
    )
    assert "messages scan: 0 hit(s), 0 assertion failure(s)" in result.stdout


def test_messages_and_history_are_mutually_exclusive(tmp_path):
    """The modes stay one-of, so a caller cannot believe both ran."""
    result = subprocess.run(
        [
            sys.executable,
            str(SCANNER_PATH),
            "--messages",
            "--history",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2, (
        "argparse must reject --messages together with --history (exit 2); "
        f"got {result.returncode}: {result.stderr!r}"
    )
