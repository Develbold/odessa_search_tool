"""Tests for scripts/m060_message_rewrite.py -- the message-only one-way pass.

The M060 contract re-runs the M059 gate ceremony on a baseline whose blob
surface measures 0 and whose purge population is commit messages only. These
tests pin that promise against throwaway git repositories built in
``tmp_path`` -- never the project's own history, never its ``.gsd`` state:

  * pre-flight: the map equals the committed inventory (0 blob ids over an
    empty block, the live message-hit commit set), the bundle verifies, and a
    clean pass never creates the mirror;
  * the apply: every reachable commit id moves while the reachable commit
    count is preserved; every tree and blob id is unchanged (the message-only
    proof); scrubbed messages scan clean and carry the ``M060`` trailer exactly
    once; refs move, a lightweight tag re-points, an annotated tag is
    re-created with a scrubbed message;
  * the contract guards: a stale inventory, a tree that still carries a blob
    hit, a scope that lost the message-only declaration and a missing bundle
    are stop conditions -- exit 1, no mirror, no mutation;
  * an absent watchlist is the scanner's loud skip (exit 0);
  * the tracked inventory declares the M060 baseline (0 blobs, 10 commits)
    and the tracked scope declares the message-only contract.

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
_SCRIPT = REPO_ROOT / "scripts" / "m060_message_rewrite.py"
INVENTORY_DOC = REPO_ROOT / "docs" / "m059-purge-inventory.md"
SCOPE_DOC = REPO_ROOT / "docs" / "m059-purge-scope.md"


def _load():
    spec = importlib.util.spec_from_file_location(
        "m060_message_rewrite_under_test", _SCRIPT
    )
    assert spec is not None and spec.loader is not None, (
        f"the message-rewrite driver must exist at {_SCRIPT}"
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

# Inherited repository-selecting variables would redirect the synthetic repos.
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
    """One synthetic repository whose live surface is message-only."""

    root: Path
    watchlist: Path
    inventory: Path
    scope: Path
    bundle: Path
    commits: tuple[str, ...]
    blobs: tuple[str, ...]
    message_commits: tuple[str, ...]
    message_hits: int
    backup_commit: str
    tag_object: str
    main_tip: str


def _wrap(ids) -> str:
    return "\n".join(
        " ".join(ids[index : index + 6]) for index in range(0, len(ids), 6)
    )


def _inventory_text(fixture: Fixture, *, commit_ids=None, declared_commits=None) -> str:
    """The inventory's shape with the M060 zero-blob contract."""
    commit_ids = list(
        fixture.message_commits if commit_ids is None else commit_ids
    )
    declared_commits = (
        len(commit_ids) if declared_commits is None else declared_commits
    )
    return "\n".join(
        [
            "# M060 purge inventory (synthetic fixture)",
            "",
            "| surface | hits | distinct sources | matched directives | assertions |",
            "| --- | --- | --- | --- | --- |",
            "| `--tree` | 0 | 0 files | — | n/a |",
            "| `--history` (reachable blobs) | 0 | 0 blobs | — | 0 failed |",
            f"| `--messages` (reachable commit messages) | {fixture.message_hits} "
            f"| {len(commit_ids)} commits | `FAM-k` | 0 failed |",
            "| `--all-objects` (every object, report-only) | 0 | 0 blobs"
            " | — | n/a |",
            "",
            "The 0 in-scope blob ids:",
            "",
            "```",
            "```",
            "",
            f"The {declared_commits} in-scope commit ids:",
            "",
            "```",
            _wrap(commit_ids),
            "```",
            "",
        ]
    )


def _scope_text(*, message_only: bool = True, anchor_absent: bool = True) -> str:
    lines = ["# M060 purge scope (synthetic fixture)", "", "## 1. In scope", ""]
    if anchor_absent:
        lines.append("4. **The anchor at this baseline: none.** The blob surface")
        lines.append("   measures 0; the message surface is the sole purge")
        lines.append("   population.")
    if message_only:
        lines.append("   The pass is message-only by contract.")
    lines.append("")
    return "\n".join(lines)


def _build_fixture(base: Path, *, dirty_tree: bool = False) -> Fixture:
    """A synthetic checkout whose live surface is message-only by construction.

    ``dirty_tree=True`` instead puts the canary inside a tracked blob, which
    the map gate must refuse: the pass is message-only, not a blob pass.
    """
    root = base / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text(".gsd/\n", encoding="utf-8")
    (root / "README.md").write_text("fixture content\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "fixture seed")
    seed_commit = _rev(root, "HEAD")

    # Three message-only hits on main; every blob stays clean.
    _git(root, "commit", "-q", "--allow-empty", "-m", f"fixture step one {CANARY}")
    _git(root, "commit", "-q", "--allow-empty", "-m", "fixture step two")
    (root / "step.txt").write_text("fixture step\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", f"fixture step three\n\nbody {CANARY} tail\n")

    if dirty_tree:
        (root / "anchor.txt").write_text(
            f"fixture line {CANARY}\nharmless tail\n", encoding="utf-8"
        )
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", "fixture dirty tree")

    _git(root, "checkout", "-q", "-b", "pre-history-rewrite-backup")
    (root / "note.txt").write_text("fixture note\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", f"fixture backup {CANARY}")
    backup_commit = _rev(root, "HEAD")

    _git(root, "tag", "fixture-light", "main")
    _git(root, "tag", "-a", "fixture-tag", "-m", f"fixture tag {CANARY}", "main")
    tag_object = _rev(root, "refs/tags/fixture-tag")
    main_tip = _rev(root, "main")
    _git(root, "checkout", "-q", "main")

    watchlist = root / "watchlist.txt"
    watchlist.write_text(f"uni:{CANARY}\nbi:{PARTNER}|{CANARY}\n", encoding="utf-8")

    docs = root / "docs"
    docs.mkdir()
    inventory = docs / "m060-purge-inventory.md"
    scope = docs / "m060-purge-scope.md"

    parsed = _scanner.load_watchlist(watchlist)
    measurement = mod.load_dry_run_module().measure_surfaces(root, parsed, _scanner)

    fixture = Fixture(
        root=root,
        watchlist=watchlist,
        inventory=inventory,
        scope=scope,
        bundle=root / ".gsd" / "m060-pre-rewrite.bundle",
        commits=tuple(mod.load_apply_module().rev_list_all(root)),
        blobs=tuple(measurement.history_blobs),
        message_commits=tuple(measurement.message_commits),
        message_hits=measurement.message_hits,
        backup_commit=backup_commit,
        tag_object=tag_object,
        main_tip=main_tip,
    )
    inventory.write_text(_inventory_text(fixture), encoding="utf-8")
    scope.write_text(_scope_text(), encoding="utf-8")

    # The bundle is created last, so it records every branch and tag above.
    fixture.bundle.parent.mkdir(parents=True, exist_ok=True)
    _git(root, "bundle", "create", str(fixture.bundle), "--all")
    return fixture


def _cli_args(fixture: Fixture, *extra: str) -> tuple[str, ...]:
    return (
        "--repo", str(fixture.root),
        "--watchlist", str(fixture.watchlist),
        "--inventory", str(fixture.inventory),
        "--scope", str(fixture.scope),
        "--bundle", str(fixture.bundle),
        *extra,
    )


def _object_shas_by_kind(repo: Path) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {"blob": set(), "tree": set(), "commit": set()}
    proc = subprocess.run(
        ["git", "cat-file", "--batch-all-objects", "--batch-check"],
        cwd=str(repo),
        capture_output=True,
        text=True,
        env=_env(),
        check=True,
    )
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] in out:
            out[parts[1]].add(parts[0])
    return out


# ------------------------------------------------------------------- fixtures


@pytest.fixture()
def fixture(tmp_path) -> Fixture:
    return _build_fixture(tmp_path)


# ----------------------------------------------------------------- pre-flight


def test_dry_run_is_green_and_never_mirrors(fixture: Fixture):
    proc = _run_cli(*_cli_args(fixture))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "result ok" in proc.stdout
    assert "blob hits 0" in proc.stdout
    assert not any(
        (fixture.root / name).exists()
        for name in (".gsd/rewrite-mirror-m060", ".gsd/rewrite-mirror")
    )


def test_absent_watchlist_is_a_loud_skip(tmp_path):
    fixture = _build_fixture(tmp_path)
    proc = _run_cli(*_cli_args(fixture), "--watchlist", str(tmp_path / "absent.txt"))
    assert proc.returncode == 0
    assert "skipped-watchlist-absent" in proc.stdout


def test_missing_bundle_is_a_stop_condition(fixture: Fixture):
    fixture.bundle.unlink()
    proc = _run_cli(*_cli_args(fixture))
    assert proc.returncode == 1
    assert "bundle" in proc.stdout + proc.stderr


def test_stale_inventory_commits_are_a_stop_condition(tmp_path):
    fixture = _build_fixture(tmp_path)
    stale = fixture.message_commits[:-1]
    fixture.inventory.write_text(
        _inventory_text(fixture, commit_ids=stale,
                        declared_commits=len(stale) + 1),
        encoding="utf-8",
    )
    proc = _run_cli(*_cli_args(fixture))
    assert proc.returncode == 1
    assert "stop" in proc.stdout


def test_a_dirty_tree_stops_the_message_only_pass(tmp_path):
    fixture = _build_fixture(tmp_path, dirty_tree=True)
    assert fixture.blobs, "the dirty-tree variant must carry a blob hit"
    proc = _run_cli(*_cli_args(fixture))
    assert proc.returncode == 1
    assert "message-only" in proc.stdout + proc.stderr


def test_a_scope_that_lost_the_contract_is_a_stop_condition(tmp_path):
    fixture = _build_fixture(tmp_path)
    fixture.scope.write_text(_scope_text(message_only=False, anchor_absent=False),
                             encoding="utf-8")
    proc = _run_cli(*_cli_args(fixture))
    assert proc.returncode == 1


# -------------------------------------------------------------------- apply


def test_apply_moves_every_commit_and_leaves_trees_and_blobs(fixture: Fixture):
    pre_objects = _object_shas_by_kind(fixture.root)
    pre_commits = set(mod.load_apply_module().rev_list_all(fixture.root))

    proc = _run_cli(*_cli_args(fixture), "--apply")
    assert proc.returncode == 0, proc.stdout + proc.stderr

    post_objects = _object_shas_by_kind(fixture.root)
    post_commits = set(mod.load_apply_module().rev_list_all(fixture.root))

    # The one-way proof: nothing old survives, the count is preserved.
    assert pre_commits and not (pre_commits & post_commits)
    assert len(pre_commits) == len(post_commits)
    # The message-only proof: every tree and every blob id is unchanged.
    assert post_objects["tree"] == pre_objects["tree"]
    assert post_objects["blob"] == pre_objects["blob"]

    # Every message scans clean and carries the M060 trailer exactly once.
    log = _git(fixture.root, "log", "--all", "--format=%B").stdout
    assert CANARY not in log and PARTNER not in log
    trailer_count = sum(
        1 for line in log.splitlines() if line.strip() == mod.M060_TRAILER
    )
    assert trailer_count == len(post_commits)


def test_apply_moves_refs_and_scrubs_the_annotated_tag(fixture: Fixture):
    proc = _run_cli(*_cli_args(fixture), "--apply")
    assert proc.returncode == 0, proc.stdout + proc.stderr

    assert _rev(fixture.root, "main") != fixture.main_tip
    assert _rev(fixture.root, "pre-history-rewrite-backup") != fixture.backup_commit

    light_target = _rev(fixture.root, "refs/tags/fixture-light")
    assert light_target in set(mod.load_apply_module().rev_list_all(fixture.root))
    assert light_target != fixture.main_tip

    tag_object = _rev(fixture.root, "refs/tags/fixture-tag")
    assert tag_object != fixture.tag_object
    raw = _git(fixture.root, "cat-file", "tag", "fixture-tag").stdout
    assert CANARY not in raw

    # A clean pass leaves no scratch mirror behind.
    assert not (fixture.root / ".gsd" / "rewrite-mirror-m060").exists()


def test_a_failed_apply_prints_no_token(fixture: Fixture, monkeypatch):
    fixture.inventory.write_text(
        _inventory_text(fixture, commit_ids=(), declared_commits=3),
        encoding="utf-8",
    )
    proc = _run_cli(*_cli_args(fixture), "--apply")
    assert proc.returncode == 1
    out = proc.stdout + proc.stderr
    assert CANARY not in out and PARTNER not in out


# --------------------------------------------------------------- drift guards


def test_tracked_inventory_declares_the_m060_baseline():
    assert mod._INVENTORY_BLOBS_RE.search(
        INVENTORY_DOC.read_text(encoding="utf-8")
    ), "missing tracked inventory"
    ids = mod.parse_m060_inventory_ids(INVENTORY_DOC.read_text(encoding="utf-8"))
    assert ids.declared_blobs == 0 and len(ids.blobs) == 0
    assert ids.declared_commits == 10 and len(ids.commits) == 10


def test_tracked_scope_declares_the_message_only_contract():
    text = SCOPE_DOC.read_text(encoding="utf-8")
    assert mod.MESSAGE_ONLY_MARKER in text
    assert mod.ANCHOR_ABSENT_MARKER in text
