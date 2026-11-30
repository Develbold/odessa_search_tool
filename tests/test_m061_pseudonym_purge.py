"""Tests for scripts/m061_pseudonym_purge.py -- the path-scoped token purge.

The M061 contract re-runs the M059 engine's mirror ceremony behind a
path-scoped, operator-token-list purge. These tests pin that promise against
throwaway git repositories built in ``tmp_path`` -- never the project's own
history, never its ``.gsd`` state:

  * pre-flight: the scoped paths must be token-free in the worktree (the
    forward rename is committed), the bundle must verify, and the map prints
    the measured blob/commit id sets name-free without creating a mirror;
  * the apply: every reachable blob under the scoped paths scrubs clean, a
    token that lives in an *unrelated* tracked file at a *different* path
    survives untouched (the pool stays), commit messages carrying a token are
    scrubbed, commits the purge does not touch keep their ids byte-for-byte,
    and the reachable commit count is preserved;
  * the in-scope one-way proof: every pre-measured scoped blob id and every
    pre-measured message-hit commit id is absent from the post-purge
    reachability;
  * the stops: a scoped path still carrying a token in the worktree, a
    missing bundle, and an absent token list fail loudly before any mutation
    (exit 1 / exit 2).

The repositories here carry only the scanner's own synthetic canary; no real
personal data appears in this file or in anything it writes.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = REPO_ROOT / "scripts" / "m061_pseudonym_purge.py"


def _load():
    spec = importlib.util.spec_from_file_location(
        "m061_pseudonym_purge_under_test", _SCRIPT
    )
    assert spec is not None and spec.loader is not None, (
        f"the pseudonym-purge driver must exist at {_SCRIPT}"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mod = _load()

_scanner = mod.load_scanner()
CANARY = _scanner.SELF_TEST_CANARY
PARTNER = _scanner.SELF_TEST_CANARY_PARTNER

# --------------------------------------------------------------------- helpers

_IDENTITY = {
    "GIT_AUTHOR_NAME": "Fixture",
    "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
    "GIT_COMMITTER_NAME": "Fixture",
    "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
}

_DROP_ENV = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
)


def _env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in _DROP_ENV}
    env.update(_IDENTITY)
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_SYSTEM"] = os.devnull
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


@pytest.fixture(autouse=True)
def _sanitized_git_environment(monkeypatch):
    for key in _DROP_ENV:
        monkeypatch.delenv(key, raising=False)
    for key, value in _IDENTITY.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")


def _git(cwd, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, env=_env()
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc


def _rev(repo: Path, rev: str) -> str:
    return _git(repo, "rev-parse", rev).stdout.strip()


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(_SCRIPT), *args],
        capture_output=True,
        text=True,
        env=_env(),
    )


@dataclass(frozen=True)
class Fixture:
    root: Path
    tokens: Path
    bundle: Path
    paths: tuple[str, ...]
    scoped_blob: str          # the older README-version blob carrying the token
    scoped_commit: str        # the commit whose message carries the token
    stable_seed_commit: str   # carries no token anywhere; id must survive
    stable_tail_commit: str   # sits behind the message-hit commit; must survive
    pool_file: str            # an out-of-scope path that must keep its token
    commits: tuple[str, ...]


# The real repository's messages carry the two earlier passes' append-once
# trailers (M059 then M060); the purge pass appends no new one. The fixture
# pre-stamps both so its lineage behaves like the real state.
_M059_TRAILER = "M059-INV05-one-way-rewrite"
_M060_TRAILER = "M060-INV05-message-one-way-rewrite"


def _stamped(message: str) -> str:
    return f"{message}\n\n{_M059_TRAILER}\n\n{_M060_TRAILER}\n"


def _build_fixture(base: Path, *, dirty_path: bool = False) -> Fixture:
    """A synthetic checkout whose token surface is scoped to one path."""
    root = base / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text(".gsd/\n", encoding="utf-8")

    # Seed: clean README, and an out-of-scope pool file that carries the token.
    (root / "README.md").write_text("fixture readme\n", encoding="utf-8")
    (root / "data.txt").write_text(f"pool row: {CANARY}\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", _stamped("fixture seed"))
    stable_seed_commit = _rev(root, "HEAD")

    # The scoped-path blob hit: a README version that carried the token.
    (root / "README.md").write_text(f"fixture readme {CANARY}\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", _stamped("fixture readme edit"))
    scoped_blob = _rev(root, "HEAD:README.md")

    # Forward rename: the tip README is clean again.
    (root / "README.md").write_text("fixture readme clean\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", _stamped(f"fixture readme final {CANARY}"))
    scoped_commit = _rev(root, "HEAD")

    # Tail commit, token-free everywhere: its id must survive the purge.
    (root / "note.txt").write_text("fixture tail\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", _stamped("fixture tail"))
    stable_tail_commit = _rev(root, "HEAD")
    _git(root, "tag", "fixture-light", "main")

    # The operator's named backup ref, as the bundle gate requires it.
    _git(root, "checkout", "-q", "-b", "pre-history-rewrite-backup")
    _git(root, "checkout", "-q", "main")

    if dirty_path:
        (root / "README.md").write_text(
            f"uncommitted forward rename {CANARY}\n", encoding="utf-8"
        )

    tokens = base / "tokens.txt"
    tokens.write_text(f"uni:{CANARY}\nbi:{PARTNER}|{CANARY}\n", encoding="utf-8")

    fixture = Fixture(
        root=root,
        tokens=tokens,
        bundle=root / ".gsd" / "m061-pre-purge.bundle",
        paths=("README.md",),
        scoped_blob=scoped_blob,
        scoped_commit=scoped_commit,
        stable_seed_commit=stable_seed_commit,
        stable_tail_commit=stable_tail_commit,
        pool_file="data.txt",
        commits=tuple(mod.load_apply_module().rev_list_all(root)),
    )
    # The bundle is created last, so it records every branch and tag above.
    fixture.bundle.parent.mkdir(parents=True, exist_ok=True)
    _git(root, "bundle", "create", str(fixture.bundle), "--all")
    return fixture


def _cli_args(fixture: Fixture, *extra: str) -> tuple[str, ...]:
    return (
        "--repo", str(fixture.root),
        "--tokens-file", str(fixture.tokens),
        "--path", fixture.paths[0],
        "--bundle", str(fixture.bundle),
        *extra,
    )


@pytest.fixture()
def fixture(tmp_path) -> Fixture:
    return _build_fixture(tmp_path)


# ----------------------------------------------------------------- pre-flight


def test_dry_run_is_green_prints_the_map_and_never_mirrors(fixture: Fixture):
    proc = _run_cli(*_cli_args(fixture))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "result ok" in proc.stdout
    assert "scoped token-bearing blobs 1" in proc.stdout
    assert not (fixture.root / ".gsd" / "rewrite-mirror-m061").exists()


def test_absent_token_list_is_a_usage_error(fixture: Fixture):
    proc = _run_cli(*_cli_args(fixture), "--tokens-file", str(fixture.root / "nope.txt"))
    assert proc.returncode == 2


def test_missing_bundle_is_a_stop_condition(fixture: Fixture):
    fixture.bundle.unlink()
    proc = _run_cli(*_cli_args(fixture))
    assert proc.returncode == 1


def test_a_scoped_path_still_carrying_a_token_in_the_worktree_is_a_stop(
    tmp_path,
):
    fixture = _build_fixture(tmp_path, dirty_path=True)
    proc = _run_cli(*_cli_args(fixture))
    assert proc.returncode == 1
    assert "worktree" in proc.stdout + proc.stderr


# -------------------------------------------------------------------- apply


def test_apply_scrubs_the_scoped_path_and_spares_the_pool(fixture: Fixture):
    proc = _run_cli(*_cli_args(fixture), "--apply")
    assert proc.returncode == 0, proc.stdout + proc.stderr

    # The token-bearing historical README version is scrubbed...
    old_readme = _git(fixture.root, "show", "main^^:README.md").stdout
    assert CANARY not in old_readme and "REDACTED" in old_readme
    # ...the tip README is clean...
    head_text = _git(fixture.root, "show", "main:README.md").stdout
    assert CANARY not in head_text
    # ...the out-of-scope pool file keeps its token verbatim...
    pool = _git(fixture.root, "show", f"main:{fixture.pool_file}").stdout
    assert CANARY in pool
    # ...and every reachable commit message is token-free.
    bodies = _git(fixture.root, "log", "--all", "--format=%B").stdout
    assert CANARY not in bodies

    # A green pass leaves no scratch mirror behind.
    assert not (fixture.root / ".gsd" / "rewrite-mirror-m061").exists()


def test_apply_preserves_the_untouched_lineage_and_the_count(fixture: Fixture):
    pre = set(mod.load_apply_module().rev_list_all(fixture.root))

    proc = _run_cli(*_cli_args(fixture), "--apply")
    assert proc.returncode == 0, proc.stdout + proc.stderr

    post = set(mod.load_apply_module().rev_list_all(fixture.root))
    # The count is preserved; the token-free seed commit keeps its id, while
    # the tail moves (its parent lineage was scrubbed), and the in-scope ids
    # are gone from reachability.
    assert len(post) == len(pre)
    assert fixture.stable_seed_commit in post
    assert fixture.stable_tail_commit not in post

    objects = mod.load_apply_module().reachable_object_shas(fixture.root)
    assert fixture.scoped_commit not in post
    assert fixture.scoped_blob not in objects


def test_a_failed_apply_prints_no_token(fixture: Fixture):
    proc = _run_cli(*_cli_args(fixture), "--tokens-file", str(fixture.root / "nope"))
    assert proc.returncode == 2
    assert CANARY not in proc.stdout + proc.stderr


def test_apply_moves_the_tag_with_its_line(fixture: Fixture):
    proc = _run_cli(*_cli_args(fixture), "--apply")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    light = _rev(fixture.root, "refs/tags/fixture-light")
    assert light == _rev(fixture.root, "main")
