"""Git-surface tests for the INV-05 scanner's ``--messages`` mode.

``--history`` sweeps blobs; commit messages are a separate reachable surface.
These tests build throwaway git repositories (never the project's own history)
and drive the real CLI as a subprocess, so they exercise argument parsing, the
structural assertions, the summary line and the exit code together -- the same
way the tracked pre-commit hook invokes the scanner.

Every seed is the scanner's own synthetic canary (``SELF_TEST_CANARY``), an
invented surname with no real-world referent, so this file commits no personal
data and stays inside the committed synthetic lexicon.

What is pinned here:
  * a watchlisted token in a commit message is detected and named;
  * a clean message is not reported;
  * ``history_assertions()`` still bites in messages mode (a configured remote
    and a tracked ``.planning`` tree each fail the gate);
  * the summary line is emitted in both the clean and dirty case;
  * ``--history`` does NOT silently start scanning messages (additivity).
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


@pytest.fixture
def canary_watchlist(tmp_path: Path) -> Path:
    """A one-directive watchlist for the scanner's synthetic canary."""
    return _write_watchlist(
        tmp_path / "watchlist.txt", f"uni:{scanner.SELF_TEST_CANARY}"
    )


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
    """--help documents the messages mode alongside the other surfaces."""
    result = subprocess.run(
        [sys.executable, str(SCANNER_PATH), "--help"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    for mode in ("--tree", "--history", "--messages", "--all-objects", "--audit", "--self-test"):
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
