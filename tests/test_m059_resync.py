"""Tests for scripts/m059_resync.py -- M059 gate 4, the post-rewrite resync.

The rewrite tool deliberately leaves the worktrees on their old trees ("the
worktree is unchanged; refresh the index/worktree from the rewritten HEAD at
your discretion"). The resync tool owns that deferred, operator-gated step:
a read-only name-free report by default, and with ``--apply`` a re-seat of the
main checkout and every linked worktree onto its rewritten target, followed by
the four gate surfaces, ``history_assertions()``, the planning-archive recipe
check, the confirmed-blob probe, the ``--all-objects`` residue record and the
suite.

These tests pin that promise against throwaway git repositories built in
``tmp_path`` -- never the project's own history, never its ``.gsd`` state:

  * a branch worktree whose ref moved underneath it is re-seated with a forced
    checkout, its index/worktree then matching the rewritten tip with a clean
    status, and a second ``--apply`` is idempotent ("already seated");
  * a detached-HEAD worktree is re-seated onto the deterministic rewritten
    successor of its current HEAD, and a detached HEAD that cannot be mapped
    fails closed (exit 1) with the worktree named before any mutation;
  * the recipe check resolves a materialized path (``Path.exists``) and a live
    object (``git cat-file -t``) while reporting a pruned revision as
    unresolved, and the marker parser survives inline code and prose;
  * the residue is exactly the ``--all-objects`` hit blobs minus the reachable
    ``--history`` hit blobs, and a dangling blob carrying the canary is
    reported as unreachable residue by its blob id only;
  * the confirmed-blob probe sees the anchor before a scrub and not after;
  * the default run mutates no ref and no worktree;
  * a residual hit after the re-seat turns the pass into exit 1 (mutation
    already happened; rollback is the S01 bundle, never an auto-restore);
  * usage errors (non-repository, missing --repo path) exit 2, an absent
    watchlist is the scanner's loud skip (exit 0 for the report, refused for
    ``--apply``), and a wedged git is exit 1 without a traceback;
  * no matched token, matched path or blob body ever reaches stdout/stderr;
  * the tracked inventory still declares its 40/48 baseline and the tracked
    scope still names the confirmed blob and its two commits.

The repositories here carry only the invented word "fixture" plus the scanner's
own synthetic canary; no real personal data appears in this file or in anything
it writes.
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
_SCRIPT = REPO_ROOT / "scripts" / "m059_resync.py"
INVENTORY_DOC = REPO_ROOT / "docs" / "m059-purge-inventory.md"
SCOPE_DOC = REPO_ROOT / "docs" / "m059-purge-scope.md"


def _load():
    spec = importlib.util.spec_from_file_location(
        "m059_resync_under_test", _SCRIPT
    )
    assert spec is not None and spec.loader is not None, (
        f"the resync tool must exist at {_SCRIPT}"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mod = _load()

# The scanner's own synthetic canary: already part of the tracked scanner
# source, not a real identifier, and absent from every operator watchlist.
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
    # A developer's global config must not leak branch names, hooks, identity,
    # commit templates or remote helpers into the synthetic repositories.
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_SYSTEM"] = os.devnull
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


@pytest.fixture(autouse=True)
def _sanitized_git_environment(monkeypatch):
    """In-process git calls must see the same clean environment as the CLI."""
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


# --------------------------------------------------------------------- fixtures


@dataclass(frozen=True)
class Fixture:
    """One synthetic repository, its operator-like files, and its ids."""

    root: Path
    watchlist: Path
    recipe: Path
    worktree: Path
    seed_commit: str
    branch: str
    old_tip: str
    old_blob: str


def _init_repo(base: Path, readme: str = "fixture content\n") -> Path:
    root = base / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    # The watchlist must never be tracked: scan_tree would then scan it.
    (root / ".gitignore").write_text("watchlist.txt\n", encoding="utf-8")
    (root / "README.md").write_text(readme, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "fixture seed")
    return root


def _write_watchlist(root: Path) -> Path:
    watchlist = root / "watchlist.txt"
    watchlist.write_text(
        f"uni:{CANARY}\nbi:{PARTNER}|{CANARY}\n", encoding="utf-8"
    )
    return watchlist


def _write_recipe(root: Path, citations: list[str]) -> Path:
    """A synthetic recipe document: one marker per cited source."""
    docs = root / "docs"
    docs.mkdir()
    archive = docs / "planning-archive"
    archive.mkdir()
    (archive / "note.txt").write_text("harmless archive note\n", encoding="utf-8")
    recipe = docs / "open_tasks.md"
    lines = ["## 89. synthetic archive-rebuild recipe", ""]
    lines.extend(f"- `{mod.RECIPE_MARKER} {token}`" for token in citations)
    recipe.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return recipe


def _rewrite_tip(root: Path, watchlist: Path, tip: str) -> str:
    """Derive the deterministic rewritten successor of one commit."""
    apply_module = mod.load_apply_module()
    parsed = _scanner.load_watchlist(watchlist)
    rewriter = apply_module.TreeRewriter(root, parsed, _scanner)
    return mod.rewrite_detached_successor(
        root, tip, parsed, _scanner, apply_module, rewriter, {}
    )


def _advance_branch(root: Path, branch: str, target: str) -> None:
    _git(root, "update-ref", f"refs/heads/{branch}", target)


def _build_branch_fixture(base: Path, *, seed_readme: str = "fixture content\n"):
    """main (seed) plus ``milestone/M074`` (canary blob+message) in a worktree."""
    root = _init_repo(base, readme=seed_readme)
    seed = _rev(root, "HEAD")
    _git(root, "checkout", "-q", "-b", "milestone/M074")
    (root / "anchor.txt").write_text(
        f"fixture line {CANARY}\n{PARTNER} {CANARY} together\nharmless tail\n",
        encoding="utf-8",
    )
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", f"fixture add {CANARY}")
    old_tip = _rev(root, "HEAD")
    old_blob = _rev(root, "HEAD:anchor.txt")
    _git(root, "checkout", "-q", "main")
    worktree = base / "wt-milestone"
    _git(root, "worktree", "add", "-q", str(worktree), "milestone/M074")
    watchlist = _write_watchlist(root)
    recipe = _write_recipe(root, ["docs/planning-archive"])
    return Fixture(
        root=root,
        watchlist=watchlist,
        recipe=recipe,
        worktree=worktree,
        seed_commit=seed,
        branch="milestone/M074",
        old_tip=old_tip,
        old_blob=old_blob,
    )


def _build_detached_fixture(base: Path) -> Fixture:
    """A detached-HEAD worktree whose commit no branch names any more."""
    root = _init_repo(base)
    seed = _rev(root, "HEAD")
    _git(root, "checkout", "-q", "-b", "side")
    (root / "detached.txt").write_text(
        f"fixture line {CANARY}\nharmless tail\n", encoding="utf-8"
    )
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", f"fixture side {CANARY}")
    old_tip = _rev(root, "HEAD")
    old_blob = _rev(root, "HEAD:detached.txt")
    _git(root, "checkout", "-q", "main")
    # The worktree HEAD below is then the only pointer to the commit: exactly
    # the shape the rewrite leaves behind when a detached tip has no ref.
    _git(root, "branch", "-q", "-D", "side")
    worktree = base / "wt-detached"
    _git(root, "worktree", "add", "-q", "--detach", str(worktree), old_tip)
    watchlist = _write_watchlist(root)
    recipe = _write_recipe(root, ["docs/planning-archive"])
    return Fixture(
        root=root,
        watchlist=watchlist,
        recipe=recipe,
        worktree=worktree,
        seed_commit=seed,
        branch="",
        old_tip=old_tip,
        old_blob=old_blob,
    )


def _cli_args(fixture: Fixture, *extra: str) -> list[str]:
    return [
        "--repo",
        str(fixture.root),
        "--watchlist",
        str(fixture.watchlist),
        "--recipe-doc",
        str(fixture.recipe),
        "--skip-bundle-verify",
        *extra,
    ]


@pytest.fixture
def branch_fixture(tmp_path: Path) -> Fixture:
    return _build_branch_fixture(tmp_path)


@pytest.fixture
def detached_fixture(tmp_path: Path) -> Fixture:
    return _build_detached_fixture(tmp_path)


def _assert_name_free(text: str) -> None:
    """No matched token, matched path or blob body may appear in output."""
    for needle in (
        CANARY,
        PARTNER,
        CANARY.capitalize(),
        "anchor.txt",
        "detached.txt",
        "fixture line",
        "harmless tail",
    ):
        assert needle not in text


# ------------------------------------------------------------- the read-only run


def test_default_run_is_a_read_only_name_free_report(branch_fixture: Fixture):
    fixture = branch_fixture
    before_refs = mod.read_refs(fixture.root)
    before_heads = {
        worktree.path: mod.worktree_head(worktree.path)
        for worktree in mod.list_worktrees(fixture.root)
    }

    proc = _run_cli(*_cli_args(fixture))

    assert proc.returncode == 0, proc.stderr
    assert "mode report (read-only; nothing will change)" in proc.stdout
    assert "worktrees 2" in proc.stdout
    assert f"worktree {fixture.worktree} " in proc.stdout
    assert "refs 2 (heads 2, tags 0, other 0)" in proc.stdout
    assert "surface --tree 0 hit(s)" in proc.stdout
    assert "surface --history 3 hit(s)" in proc.stdout
    assert "surface --messages 1 hit(s)" in proc.stdout
    assert "surface --all-objects 3 hit(s)" in proc.stdout
    assert "assertions 0 failure(s)" in proc.stdout
    assert "residue 0 unreachable blob(s)" in proc.stdout
    assert "recipe resolves" in proc.stdout
    assert "confirmed-blob 32145bd3cedd absent" in proc.stdout
    assert "report produced; no --apply, nothing changed" in proc.stdout

    # Read-only means read-only: no ref and no worktree moved.
    assert mod.read_refs(fixture.root) == before_refs
    assert {
        worktree.path: mod.worktree_head(worktree.path)
        for worktree in mod.list_worktrees(fixture.root)
    } == before_heads
    assert CANARY in (fixture.worktree / "anchor.txt").read_text(encoding="utf-8")

    _assert_name_free(proc.stdout + proc.stderr)


def test_worktree_porcelain_parses_detached_and_branch_blocks():
    text = "\n".join(
        [
            "worktree /tmp/fixture/main",
            "HEAD 0123456789abcdef0123456789abcdef01234567",
            "branch refs/heads/main",
            "",
            "worktree /tmp/fixture/wt",
            "HEAD fedcba9876543210fedcba9876543210fedcba98",
            "detached",
            "",
        ]
    )

    worktrees = mod.parse_worktree_porcelain(text)

    assert [worktree.label for worktree in worktrees] == [
        "refs/heads/main",
        "detached",
    ]
    assert worktrees[1].head == "fedcba9876543210fedcba9876543210fedcba98"


# ------------------------------------------------------------ branch worktrees


def test_branch_worktree_is_reseated_onto_the_rewritten_ref(
    branch_fixture: Fixture,
):
    fixture = branch_fixture
    successor = _rewrite_tip(fixture.root, fixture.watchlist, fixture.old_tip)
    assert successor != fixture.old_tip
    _advance_branch(fixture.root, fixture.branch, successor)

    # The ref moved underneath the worktree: HEAD (a symref) already reports
    # the rewritten tip while the index/worktree still hold the old tree.
    assert mod.worktree_head(fixture.worktree) == successor
    assert mod.worktree_change_counts(fixture.worktree)[0] >= 1

    proc = _run_cli(*_cli_args(fixture, "--apply", "--skip-suite"))

    assert proc.returncode == 0, proc.stderr
    assert (
        f"seat {fixture.worktree} branch refs/heads/{fixture.branch} "
        f"-> {successor[:12]} seated"
    ) in proc.stdout
    assert "post: surface --tree 0 hit(s)" in proc.stdout
    assert "post: surface --history 0 hit(s)" in proc.stdout
    assert "post: surface --messages 0 hit(s)" in proc.stdout
    assert "post: assertions 0 failure(s)" in proc.stdout
    assert "resync applied and every guard is green" in proc.stdout

    # The re-seat is proven on the worktree itself, not only in the report.
    assert mod.worktree_head(fixture.worktree) == successor
    assert mod.worktree_change_counts(fixture.worktree) == (0, 0)
    body = (fixture.worktree / "anchor.txt").read_text(encoding="utf-8")
    assert "harmless tail" in body
    assert CANARY not in body and PARTNER not in body
    _assert_name_free(proc.stdout + proc.stderr)

    # A second pass finds everything already seated and stays green.
    again = _run_cli(*_cli_args(fixture, "--apply", "--skip-suite"))

    assert again.returncode == 0, again.stderr
    assert "already seated" in again.stdout
    assert "resync applied and every guard is green" in again.stdout
    assert mod.worktree_head(fixture.worktree) == successor


def test_confirmed_blob_probe_sees_the_anchor_before_and_after_a_scrub(
    branch_fixture: Fixture,
):
    fixture = branch_fixture
    assert mod.confirmed_blob_present(fixture.root, fixture.old_blob[:12]) is True

    successor = _rewrite_tip(fixture.root, fixture.watchlist, fixture.old_tip)
    _advance_branch(fixture.root, fixture.branch, successor)
    assert successor != fixture.old_tip
    assert mod.confirmed_blob_present(fixture.root, fixture.old_blob[:12]) is False


# ---------------------------------------------------------- detached worktrees


def test_detached_worktree_is_reseated_to_its_rewritten_successor(
    detached_fixture: Fixture,
):
    fixture = detached_fixture
    assert mod.worktree_head(fixture.worktree) == fixture.old_tip
    successor = _rewrite_tip(fixture.root, fixture.watchlist, fixture.old_tip)
    assert successor != fixture.old_tip

    proc = _run_cli(*_cli_args(fixture, "--apply", "--skip-suite"))

    assert proc.returncode == 0, proc.stderr
    assert (
        f"seat {fixture.worktree} detached -> {successor[:12]} seated"
    ) in proc.stdout
    assert mod.worktree_head(fixture.worktree) == successor
    assert mod.worktree_change_counts(fixture.worktree) == (0, 0)
    body = (fixture.worktree / "detached.txt").read_text(encoding="utf-8")
    assert "harmless tail" in body and CANARY not in body
    assert "post: residue" in proc.stdout
    _assert_name_free(proc.stdout + proc.stderr)


def test_detached_head_that_cannot_be_mapped_fails_closed(
    detached_fixture: Fixture, monkeypatch, capsys
):
    fixture = detached_fixture
    before_refs = mod.read_refs(fixture.root)
    before_head = mod.worktree_head(fixture.worktree)

    def _unmappable(*_args, **_kwargs):
        raise RuntimeError("synthetic commit object is unreadable")

    monkeypatch.setattr(mod, "rewrite_detached_successor", _unmappable)

    code = mod.main(_cli_args(fixture, "--apply", "--skip-suite"))

    captured = capsys.readouterr()
    assert code == 1
    assert "cannot be mapped to a verified rewritten successor" in captured.err
    # The worktree is named, never silently dropped.
    assert str(fixture.worktree) in captured.err
    # Fail closed before mutating: the plan aborts the whole pass.
    assert mod.read_refs(fixture.root) == before_refs
    assert mod.worktree_head(fixture.worktree) == before_head


# ------------------------------------------------------- reference repair check


def test_recipe_citation_reports_a_pruned_revision(tmp_path: Path):
    repo = _init_repo(tmp_path)
    seed = _rev(repo, "HEAD")
    stale = "bd250c0^"
    recipe = _write_recipe(
        repo, ["docs/planning-archive", seed, stale, "docs/absent-archive"]
    )

    report = mod.check_recipe(repo, recipe)

    resolved = {citation.token: (citation.kind, citation.resolves) for citation in report.citations}
    assert resolved["docs/planning-archive"] == ("path", True)
    assert resolved[seed] == ("object", True)
    # bd250c0^ is the pre-M001-rewrite citation that gc pruned: a rev-shaped
    # token that no longer resolves as a git object.
    assert resolved[stale] == ("object", False)
    assert resolved["docs/absent-archive"] == ("path", False)
    assert report.present is True
    assert report.resolves is False


def test_recipe_marker_parser_survives_inline_code_and_prose():
    text = "\n".join(
        [
            "## 89. recipe",
            "",
            "- `M059-RECIPE-CITATION: docs/planning-archive` is primary.",
            "M059-RECIPE-CITATION: **deadbeefdead** (fallback).",
            "M059-RECIPE-CITATION: docs/planning-archive.",
            "",
        ]
    )

    tokens = mod.parse_recipe_tokens(text)

    assert tokens == ["docs/planning-archive", "deadbeefdead"]


def test_missing_recipe_document_is_reported_as_absent(tmp_path: Path):
    repo = _init_repo(tmp_path)

    report = mod.check_recipe(repo, repo / "docs" / "absent.md")

    assert report.present is False
    assert report.resolves is False
    assert report.citations == ()


# --------------------------------------------------------------------- residue


def test_residue_is_all_objects_hits_minus_history_hits():
    surfaces = mod.SurfaceReport(
        counts={
            "all-objects": mod.SurfaceCount(
                "all-objects",
                3,
                ("blob:aaaaaaaaaaaa", "blob:bbbbbbbbbbbb", "blob:cccccccccccc"),
            ),
            "history": mod.SurfaceCount(
                "history", 2, ("blob:aaaaaaaaaaaa", "blob:bbbbbbbbbbbb")
            ),
        }
    )

    residue = mod.compute_residue(surfaces)

    assert residue.count == 1
    assert residue.unreachable == ("cccccccccccc",)
    assert residue.all_object_hits == 3
    assert residue.history_hits == 2


def test_dangling_blob_is_reported_as_unreachable_residue(tmp_path: Path):
    repo = _init_repo(tmp_path)
    watchlist = _write_watchlist(repo)
    recipe = _write_recipe(repo, ["docs/planning-archive"])
    proc = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=str(repo),
        input=f"fixture dangling {CANARY}\n",
        capture_output=True,
        text=True,
        env=_env(),
        check=True,
    )
    dangling = proc.stdout.strip()
    assert dangling
    dangling12 = dangling[:12]

    report = mod.build_report(
        repo,
        watchlist_path=watchlist,
        recipe_doc=recipe,
        verify_bundle=False,
    )

    assert report.ok, report.failures
    assert report.surfaces.hits("history") == 0
    assert report.surfaces.hits("all-objects") == 1
    assert report.residue.unreachable == (dangling12,)
    lines = mod.format_report(report)
    assert f"{mod.GATE}: residue blob {dangling12}" in lines
    assert all(CANARY not in line for line in lines)

    cli = _run_cli(
        "--repo",
        str(repo),
        "--watchlist",
        str(watchlist),
        "--recipe-doc",
        str(recipe),
        "--skip-bundle-verify",
    )
    assert cli.returncode == 0, cli.stderr
    assert dangling12 in cli.stdout
    _assert_name_free(cli.stdout + cli.stderr)


# -------------------------------------------------------------- apply failures


def test_residual_hit_after_reseat_exits_one(tmp_path: Path):
    """The re-seat happens, then the residual hit stops the pass, loudly."""
    fixture = _build_branch_fixture(
        tmp_path, seed_readme=f"fixture line {CANARY}\nharmless tail\n"
    )
    successor = _rewrite_tip(fixture.root, fixture.watchlist, fixture.old_tip)
    _advance_branch(fixture.root, fixture.branch, successor)

    proc = _run_cli(*_cli_args(fixture, "--apply", "--skip-suite"))

    assert proc.returncode == 1
    assert "post-resync --tree still reports 1 hit(s)" in proc.stderr
    assert "post-resync --history still reports 1 hit(s)" in proc.stderr
    assert "rollback is restoring from" in proc.stderr
    assert "no auto-restore" in proc.stderr
    # Mutation happened before the guard fired: the worktree was re-seated and
    # is clean; the rollback path is the S01 bundle, not an auto-repair.
    assert mod.worktree_head(fixture.worktree) == successor
    assert mod.worktree_change_counts(fixture.worktree) == (0, 0)
    _assert_name_free(proc.stdout + proc.stderr)


# ------------------------------------------------------------------- CLI stops


def test_non_repository_is_a_usage_error(tmp_path: Path):
    plain = tmp_path / "plain"
    plain.mkdir()

    proc = _run_cli("--repo", str(plain))

    assert proc.returncode == 2
    assert "usage error" in proc.stderr
    assert "not a git work tree" in proc.stderr


def test_absent_watchlist_skips_loudly_with_exit_zero(branch_fixture: Fixture):
    fixture = branch_fixture
    before_refs = mod.read_refs(fixture.root)

    proc = _run_cli(
        "--repo",
        str(fixture.root),
        "--watchlist",
        "docs/absent-watchlist.txt",
        "--skip-bundle-verify",
    )

    assert proc.returncode == 0
    assert "watchlist SKIPPED (loud)" in proc.stdout
    assert "surfaces not measured" in proc.stdout
    assert "report produced; no --apply, nothing changed" in proc.stdout
    assert mod.read_refs(fixture.root) == before_refs
    _assert_name_free(proc.stdout + proc.stderr)


def test_apply_refuses_an_absent_watchlist_and_changes_nothing(
    branch_fixture: Fixture,
):
    fixture = branch_fixture
    before_refs = mod.read_refs(fixture.root)
    before_head = mod.worktree_head(fixture.worktree)

    proc = _run_cli(
        "--repo",
        str(fixture.root),
        "--watchlist",
        "docs/absent-watchlist.txt",
        "--skip-bundle-verify",
        "--apply",
        "--skip-suite",
    )

    assert proc.returncode == 1
    assert "SKIPPED (loud)" in proc.stderr
    assert "refusing --apply with the guards disabled" in proc.stderr
    assert mod.read_refs(fixture.root) == before_refs
    assert mod.worktree_head(fixture.worktree) == before_head


def test_git_timeout_is_a_stop_condition_not_a_traceback(
    branch_fixture: Fixture, monkeypatch, capsys
):
    monkeypatch.setattr(mod, "GIT_TIMEOUT_SECONDS", 0)

    code = mod.main(_cli_args(branch_fixture))

    captured = capsys.readouterr()
    assert code == 1
    assert "timed out" in captured.err
    assert "stop condition" in captured.err
    assert "Traceback" not in captured.err


# ------------------------------------------------------------------ drift guards


def test_tracked_inventory_still_declares_the_40_by_48_baseline():
    assert INVENTORY_DOC.is_file(), f"missing tracked inventory at {INVENTORY_DOC}"
    dry = mod.load_apply_module().load_dry_run_module()

    ids = dry.parse_inventory_ids(INVENTORY_DOC.read_text(encoding="utf-8"))

    assert ids.declared_blobs == 40
    assert len(ids.blobs) == 40
    assert ids.declared_commits == 48
    assert len(ids.commits) == 48


def test_tracked_scope_still_names_the_confirmed_blob_and_its_commits():
    assert SCOPE_DOC.is_file(), f"missing tracked scope at {SCOPE_DOC}"
    dry = mod.load_apply_module().load_dry_run_module()

    anchor = dry.parse_scope_anchor(SCOPE_DOC.read_text(encoding="utf-8"))

    assert anchor.blob == "32145bd3cedd"
    assert anchor.added == "c1684aa80724916d99fc4b9e5f215a1781612194"
    assert anchor.replaced == "2fb2eda6582e0878f46a3e019bf85107dfdf06f9"
