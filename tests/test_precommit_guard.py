"""Guards for the tracked INV-05 pre-commit hook's two hardenings (M072/S01).

Section 59 of ``docs/open_tasks.md`` records the failure this file exists to
prevent: an unattended working-tree snapshot swept an executor temp dump
(``.gsd-exec-tmp-*/``, ``.gsd-uat-tmp/``, ``.artifacts/``, a tracked
``odessa_results`` symlink) into git history. The hook did not fire because
the milestone worktree carries no ``personal_data_watchlist.txt`` at its root
(watchlists are deliberately uncommitted operator state), so it took its
designed loud-skip path -- exactly the state where a snapshot commit needs
a gate and had none.

The hardened hook lands both halves of section 59's option 1:

  * **Watchlist resolution across the worktree boundary.** Inside the
    documented ``.gsd-worktrees/<id>`` layout the hook reads the parent
    clone's watchlist (``<worktree>/../../personal_data_watchlist.txt``)
    so the personal-data scan actually runs instead of skipping. A plain
    checkout never looks outside itself.
  * **Operator-artifact fail-closed.** Any staged/indexed path in the
    section-59 operator-artifact class blocks the commit *without needing a
    watchlist*, so the exact state that let the sweep through now fails
    closed.

Both are exercised here by driving the real tracked hook as a subprocess
against throwaway git repositories (never the project's own history), the
same way ``tests/test_invariants.py`` drives it. Every seed is the scanner's
own synthetic canary (``SELF_TEST_CANARY``), so this file commits no personal
data.

K002 (skip loudly and never block on the *scan* when the watchlist is
absent in a fresh clone) is preserved and pinned here: the artifact check is
watchlist-independent, but a clean tree with no watchlist still exits 0 with
the loud skip line. The two are not in conflict -- the artifact rule needs no
operator state, so it is the one rule that can fire in a fresh clone.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent
HOOK = REPO_ROOT / ".githooks" / "pre-commit"
SCANNER_PATH = REPO_ROOT / "scripts" / "scan_personal_data.py"


def _load_scanner():
    """Load ``scripts/scan_personal_data.py`` by path (scripts/ is not importable)."""
    spec = importlib.util.spec_from_file_location(
        "scan_personal_data_precommit_under_test", SCANNER_PATH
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
CANARY = scanner.SELF_TEST_CANARY


# ----------------------------------------------------------------- helpers


def _hook_env(ceiling: Path) -> dict[str, str]:
    """A hermetic env: no inherited git pointers, and git cannot ascend past
    ``ceiling`` -- so a non-repo temp dir never resolves to the real checkout."""
    env = os.environ.copy()
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX"):
        env.pop(name, None)
    env["GIT_CEILING_DIRECTORIES"] = str(ceiling)
    return env


def _run_hook(cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    assert HOOK.is_file(), f"the tracked pre-commit hook must exist at {HOOK}"
    return subprocess.run(
        [str(HOOK)], cwd=cwd, env=env, capture_output=True, text=True
    )


def _init_repo(path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def _stage(repo: Path, relative: str, content: str = "seed\n") -> Path:
    """Write ``relative`` under ``repo`` and stage it (``--tree`` scans the index)."""
    target = repo / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", relative], check=True)
    return target


def _write_watchlist(path: Path, *directives: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(directives) + "\n", encoding="utf-8")
    return path


def _blocked(result: subprocess.CompletedProcess[str]) -> bool:
    return result.returncode != 0


# ------------------------------------------------------- contract / shape


def test_hook_is_a_posix_sh_script_that_calls_the_tree_scan():
    """The artifacts git runs directly: a sh script, executable, tree scan."""
    assert HOOK.is_file(), f"the tracked hook must exist at {HOOK}"
    hook_text = HOOK.read_text(encoding="utf-8")
    assert hook_text.startswith("#!/bin/sh"), (
        ".githooks/pre-commit must be a POSIX sh script; git runs it directly."
    )
    assert "scripts/scan_personal_data.py" in hook_text and "--tree" in hook_text, (
        "the hook must still invoke the tree scan; a hook that does not call the "
        "scanner is decoration, not a gate."
    )
    assert HOOK.stat().st_mode & 0o111, (
        ".githooks/pre-commit must be executable -- an unexecutable hook is "
        "silently ignored by git."
    )


# ---------------------------------------- K002: fresh clone still skips loudly


def test_no_watchlist_and_no_artifacts_skips_loudly(tmp_path):
    """K002 preserved: a fresh clone (no watchlist) with a clean tree must
    exit 0 and print the loud skip -- never a silent pass, never a block."""
    bare = tmp_path / "fresh_clone"
    bare.mkdir()
    env = _hook_env(tmp_path)

    result = _run_hook(bare, env)

    assert result.returncode == 0, (
        "a fresh clone carries no watchlist and must not be blocked on the "
        f"scan; the hook exited {result.returncode}.\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "SKIPPED" in result.stderr and "personal_data_watchlist.txt" in result.stderr, (
        "the skip must be loud and name the missing watchlist path -- a silent "
        "pass would be a false sense of security."
    )


# ------------------------------------- worktree: parent watchlist is resolved


def test_worktree_resolves_parent_clone_watchlist_and_runs_the_scan(tmp_path):
    """Inside the ``.gsd-worktrees/<id>`` layout the hook must read the parent
    clone's watchlist, so a seeded watchlisted row fails the scan instead of
    skipping. This is the resolution half of section 59's guard gap."""
    parent = tmp_path / "parent_clone"
    _write_watchlist(
        parent / "personal_data_watchlist.txt", f"uni:{CANARY}"
    )
    worktree = parent / ".gsd-worktrees" / "Mtest"
    _init_repo(worktree)
    _stage(worktree, "seeded_rows.txt", f"{CANARY.capitalize()} Jakob  3 Jan 1901\n")
    env = _hook_env(tmp_path)

    result = _run_hook(worktree, env)

    assert _blocked(result), (
        "the worktree-local watchlist is absent but the parent clone holds one; "
        "the hook must resolve it and block the seeded row -- it exited "
        f"{result.returncode} instead.\nstdout:\n{result.stdout}"
        f"\nstderr:\n{result.stderr}"
    )
    assert CANARY in result.stdout + result.stderr, (
        "the resolved-watchlist scan must name the seeded canary it found; a "
        "non-zero exit with no hit line would mask a different failure."
    )
    assert "SKIPPED" not in result.stderr, (
        "resolving the parent watchlist means the loud skip must not appear."
    )


def test_worktree_without_parent_watchlist_still_skips_loudly(tmp_path):
    """The boundary: a ``.gsd-worktrees/<id>`` checkout whose parent also has
    no watchlist keeps the K002 loud skip (no false block from resolution)."""
    parent = tmp_path / "parent_clone"
    worktree = parent / ".gsd-worktrees" / "Mtest"
    _init_repo(worktree)
    _stage(worktree, "source.py", "x = 1\n")
    env = _hook_env(tmp_path)

    result = _run_hook(worktree, env)

    assert result.returncode == 0, (
        "with no watchlist anywhere, a worktree must skip loudly rather than "
        f"block; the hook exited {result.returncode}.\nstderr:\n{result.stderr}"
    )
    assert "SKIPPED" in result.stderr and "personal_data_watchlist.txt" in result.stderr


def test_plain_checkout_never_resolves_a_parent_watchlist(tmp_path):
    """A non-worktree checkout must not look above itself: a watchlist living
    two directories up (but not in a ``.gsd-worktrees`` layout) is ignored, so
    the hook still skips loudly and never scans an unrelated tree."""
    grandparent = tmp_path / "grandparent"
    _write_watchlist(
        grandparent / "personal_data_watchlist.txt", f"uni:{CANARY}"
    )
    plain = grandparent / "mid" / "main_clone"
    _init_repo(plain)
    _stage(plain, "seeded_rows.txt", f"{CANARY.capitalize()} Jakob  3 Jan 1901\n")
    env = _hook_env(tmp_path)

    result = _run_hook(plain, env)

    assert result.returncode == 0, (
        "a plain checkout must not be redirected to an outside watchlist; the "
        f"hook exited {result.returncode}.\nstderr:\n{result.stderr}"
    )
    assert "SKIPPED" in result.stderr, (
        "the plain checkout's skip must stay loud -- over-resolving a parent "
        "watchlist here would scan an unrelated tree."
    )


# ------------------------------------- relatives gate (exact given+family)

CANARY_FULL_NAME = f"{scanner.SELF_TEST_CANARY} {scanner.SELF_TEST_CANARY_PARTNER}"


def test_relatives_gate_blocks_a_seeded_full_name_without_a_watchlist(tmp_path):
    """The exact-name gate runs independently of the watchlist scan.

    A fresh clone may have both operator files absent; if the generated list
    is present but the curated watchlist is not, the relatives gate must still
    bite. The seed is the scanner's canary full name, outside the committed
    lexicon, so suppression cannot mask it.
    """
    repo = _init_repo(tmp_path / "repo")
    _write_watchlist(repo / "personal_relatives.txt", CANARY_FULL_NAME)
    _stage(
        repo,
        "seeded.txt",
        f"{CANARY_FULL_NAME.title()} Jakob  3 Jan 1901\n",
    )
    env = _hook_env(tmp_path)

    result = _run_hook(repo, env)

    assert _blocked(result), (
        "a relative's exact given+family name in the staged tree must block "
        f"even with no watchlist; the hook exited {result.returncode}.\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "personal-relative" in result.stderr, (
        "the refusal must say the exact-name gate found the hit, not the "
        f"watchlist scan.\nstderr:\n{result.stderr}"
    )
    assert "seeded.txt" in result.stdout + result.stderr, (
        "the scanner's source:line diagnostic must identify the offending "
        f"file.\nstdout:\n{result.stdout}"
    )
    assert CANARY_FULL_NAME not in result.stdout + result.stderr, (
        "the exact-name gate must never print the matched name -- source ids "
        "only, so its output stays committable."
    )


def test_relatives_gate_skips_loudly_when_the_list_is_absent(tmp_path):
    """A fresh clone with no generated list must loud-skip, never block."""
    repo = _init_repo(tmp_path / "repo")
    _stage(repo, "source.py", "x = 1\n")
    env = _hook_env(tmp_path)

    result = _run_hook(repo, env)

    assert result.returncode == 0, (
        "an absent relatives list must not block a clean commit; the hook "
        f"exited {result.returncode}.\nstderr:\n{result.stderr}"
    )
    assert "SKIPPED" in result.stderr and "personal_relatives.txt" in result.stderr, (
        "the skip must be loud and name the missing list path.\n"
        f"stderr:\n{result.stderr}"
    )


def test_relatives_gate_suppresses_committed_lexicon_names(tmp_path):
    """A generated list entry that is a synthetic/sanctioned name is skipped.

    The corpus-wide list necessarily includes fixture and public-figure names.
    The gate's lexicon suppression keeps those from blocking every commit while
    still enforcing pool-external names (the preceding test).
    """
    repo = _init_repo(tmp_path / "repo")
    _write_watchlist(repo / "personal_relatives.txt", "Karl Mustermann")
    _stage(repo, "fixture.txt", "Karl Mustermann  3 Jan 1901\n")
    env = _hook_env(tmp_path)

    result = _run_hook(repo, env)

    assert result.returncode == 0, (
        "a sanctioned/synthetic full name must be suppressed by the exact-name "
        f"gate; the hook exited {result.returncode}.\nstderr:\n{result.stderr}"
    )
    assert "relatives gate clean" in result.stderr, (
        f"the gate must report that it ran clean.\nstderr:\n{result.stderr}"
    )


def test_worktree_resolves_parent_relatives_list(tmp_path):
    """Inside the worktree layout the exact-name gate reads the parent's list."""
    parent = tmp_path / "parent_clone"
    _write_watchlist(parent / "personal_relatives.txt", CANARY_FULL_NAME)
    # A clean, non-matching watchlist so the hook reaches the relatives gate
    # instead of blocking on the watchlist scan (or loud-skipping it).
    _write_watchlist(parent / "personal_data_watchlist.txt", "uni:zzznotpresent")
    worktree = parent / ".gsd-worktrees" / "Mtest"
    _init_repo(worktree)
    _stage(
        worktree,
        "seeded.txt",
        f"{CANARY_FULL_NAME.title()} Jakob  3 Jan 1901\n",
    )
    env = _hook_env(tmp_path)

    result = _run_hook(worktree, env)

    assert _blocked(result), (
        "a worktree with no local relatives list but a parent-clone list must "
        f"resolve it and block; the hook exited {result.returncode}.\n"
        f"stderr:\n{result.stderr}"
    )
    assert "personal-relative" in result.stderr
    assert "SKIPPED" not in result.stderr, (
        "the parent list was resolved, so the relatives skip must not appear."
    )


ARTIFACT_CASES = [
    ".gsd-exec-tmp-t04/doc.json",
    ".gsd-exec-tmp-s02/review.json",
    ".gsd-uat-tmp/evidence.json",
    ".artifacts/browser/session.har",
    "odessa_results",
    "personal_data_watchlist.txt",
    "personal_relatives.txt",
]


@pytest.mark.parametrize("artifact_path", ARTIFACT_CASES)
def test_staged_operator_artifact_fails_closed_without_a_watchlist(
    tmp_path, artifact_path
):
    """Every section-59 operator-artifact class blocks the commit even with no
    watchlist present. This is the exact state -- a worktree with no watchlist
    -- where the old hook only loud-skipped and the sweep got through."""
    repo = _init_repo(tmp_path / "repo")
    _stage(repo, artifact_path, "{}\n")
    env = _hook_env(tmp_path)

    result = _run_hook(repo, env)

    assert _blocked(result), (
        f"staged operator-artifact path {artifact_path!r} must fail closed "
        f"without a watchlist; the hook exited {result.returncode}.\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert artifact_path in result.stderr, (
        "the refusal must name the offending path so the operator can unstage "
        f"it.\nstderr:\n{result.stderr}"
    )
    assert "do not weaken the guard" in result.stderr, (
        "the refusal must carry the same do-not-weaken remedy as the scan block."
    )


def test_worktree_artifact_blocks_where_the_old_hook_only_skipped(tmp_path):
    """Regression for section 59's mechanism: a ``.gsd-worktrees/<id>``
    checkout with no watchlist anywhere that stages an executor temp dump must
    block. Before the hardening this exact state exited 0 with the loud skip."""
    parent = tmp_path / "parent_clone"
    worktree = parent / ".gsd-worktrees" / "Mtest"
    _init_repo(worktree)
    _stage(worktree, ".gsd-exec-tmp-s02/review.json", '{"subject": "x"}\n')
    env = _hook_env(tmp_path)

    result = _run_hook(worktree, env)

    assert _blocked(result), (
        "a worktree with no watchlist that stages an executor temp dump must "
        "fail closed -- this is the section-59 sweep shape; the hook exited "
        f"{result.returncode}.\nstderr:\n{result.stderr}"
    )
    assert "SKIPPED" not in result.stderr, (
        "the artifact rule must fire before the watchlist skip, so no skip line "
        "should appear."
    )


@pytest.mark.parametrize(
    "lookalike",
    [
        ".gsd/notes.txt",
        "docs/artifacts.md",
        "odessa_results.md",
        "tests/fixtures/artifacts/sample.txt",
        "source/gsd_uat_tmp_helper.py",
    ],
)
def test_lookalike_paths_do_not_false_positive(tmp_path, lookalike):
    """Paths that merely mention an artifact word must not block: the rule
    matches a full path component, not a substring."""
    repo = _init_repo(tmp_path / "repo")
    _write_watchlist(repo / "personal_data_watchlist.txt", f"uni:{CANARY}")
    _stage(repo, lookalike, "harmless\n")
    env = _hook_env(tmp_path)

    result = _run_hook(repo, env)

    assert result.returncode == 0, (
        f"lookalike path {lookalike!r} is not an operator artifact and must not "
        f"block; the hook exited {result.returncode}.\nstderr:\n{result.stderr}"
    )
    assert "operator-artifact" not in result.stderr


# -------------------------------------------------- clean path / failure modes


def test_clean_tree_with_watchlist_reports_clean(tmp_path):
    """A watchlist-bearing checkout with a clean staged tree exits 0 and says
    the scan ran clean -- the positive path the blocks must not shadow."""
    repo = _init_repo(tmp_path / "repo")
    _write_watchlist(repo / "personal_data_watchlist.txt", f"uni:{CANARY}")
    _stage(repo, "source.py", "x = 1\n")
    env = _hook_env(tmp_path)

    result = _run_hook(repo, env)

    assert result.returncode == 0, (
        f"a clean tree must pass; the hook exited {result.returncode}.\n"
        f"stderr:\n{result.stderr}"
    )
    assert "clean" in result.stderr.lower()


def test_missing_scanner_blocks_rather_than_silently_passing(tmp_path):
    """Failure mode: the hook's scanner sibling is absent. It must fail closed
    with a fix-the-checkout message -- never pass a commit it could not scan."""
    repo = _init_repo(tmp_path / "repo")
    _write_watchlist(repo / "personal_data_watchlist.txt", f"uni:{CANARY}")
    _stage(repo, "source.py", "x = 1\n")

    # Run a copy of the hook whose ../scripts sibling does not exist.
    isolated_hook = repo / "hookcopy" / "pre-commit"
    isolated_hook.parent.mkdir(parents=True)
    isolated_hook.write_text(HOOK.read_text(encoding="utf-8"), encoding="utf-8")
    isolated_hook.chmod(0o755)
    env = _hook_env(tmp_path)

    result = subprocess.run(
        [str(isolated_hook)], cwd=repo, env=env, capture_output=True, text=True
    )

    assert _blocked(result), (
        "a missing scanner must block, not pass; the hook exited "
        f"{result.returncode}.\nstderr:\n{result.stderr}"
    )
    assert "scan unavailable" in result.stderr, (
        f"the missing-scanner block must say why.\nstderr:\n{result.stderr}"
    )


def test_artifact_check_degrades_safely_outside_a_git_repo(tmp_path):
    """Failure mode: ``git ls-files`` fails (not a repo). The artifact check
    must degrade to 'nothing staged' and the hook must reach its K002 skip
    rather than crashing on git's error."""
    bare = tmp_path / "not_a_repo"
    bare.mkdir()
    env = _hook_env(tmp_path)

    result = _run_hook(bare, env)

    assert result.returncode == 0, (
        "outside a git repo the hook must still exit 0 via the loud skip; "
        f"it exited {result.returncode}.\nstderr:\n{result.stderr}"
    )
    assert "SKIPPED" in result.stderr
