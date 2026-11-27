"""Tests for scripts/m059_backup_bundle.py — M059 gate 1, the backup proof.

The M059 history rewrite is one-way, so gate 1 is "a fresh verified bundle of
every ref exists and has been shown to restore". These tests drive the real
tool against throwaway git repositories built in ``tmp_path`` (never the
project's own history, never its ``.gsd`` state directory) and pin each leg of
that claim plus the ways it must stop:

  * ``--all`` captures every branch and tag, including an annotated tag object;
  * ``git bundle verify`` succeeds and the bundle records a complete history --
    a thin range bundle with prerequisites is rejected (exit 1);
  * ``git bundle list-heads`` equals ``git for-each-ref`` byte for byte for
    ``refs/*``, and the extra pseudo heads (``HEAD``, ``worktrees/<n>/HEAD``)
    are reported separately rather than mistaken for refs;
  * a ``--mirror`` clone of the bundle reproduces every ref exactly, and a
    detached worktree tip that no ref names still resolves inside the restore;
  * a moved, extra or dropped ref is a stop condition (exit 1), as is a
    missing required ref and a missing bundle under ``--verify-only``;
  * a bundle path that is tracked or merely untracked-but-not-gitignored is a
    usage error (exit 2), as is a non-repository or a non-empty scratch dir;
  * the tool is read-only over refs: the ref map is identical after a run;
  * the summary is name-free: counts, ids and ref names, never blob content.

The repositories here carry only the invented word "fixture"; no real personal
data appears in this file or in anything it writes.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "m059_backup_bundle.py"


def _load():
    spec = importlib.util.spec_from_file_location("m059_backup_bundle_under_test", _SCRIPT)
    assert spec is not None and spec.loader is not None, (
        f"the backup gate tool must exist at {_SCRIPT}"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mod = _load()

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
    # A developer's global config must not leak branch names, hooks or identity
    # into the synthetic repositories (and vice versa).
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_SYSTEM"] = os.devnull
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _git(cwd, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, env=_env()
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc


def _commit_file(repo: Path, name: str, text: str, message: str) -> str:
    (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A synthetic repository with one commit and a gitignored artifact dir."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text("ignored/\n", encoding="utf-8")
    (root / "data.txt").write_text("fixture content\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "seed commit")
    return root


def _branch_commit(repo: Path, branch: str, filename: str, text: str) -> str:
    """Create ``branch`` with one commit on it and return to ``main``."""
    _git(repo, "checkout", "-q", "-b", branch)
    sha = _commit_file(repo, filename, text, f"{branch} commit")
    _git(repo, "checkout", "-q", "main")
    return sha


def _run_cli(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(_SCRIPT), "--repo", str(repo), *args],
        capture_output=True,
        text=True,
        env=_env(),
    )


# ------------------------------------------------------- bundle content proofs


def test_bundle_captures_every_branch_and_tag(repo, tmp_path):
    _branch_commit(repo, "feature", "feature.txt", "feature body\n")
    _git(repo, "tag", "light-tag")
    _git(repo, "tag", "-a", "annotated-tag", "-m", "annotated tag message")

    report = mod.run_backup(repo, tmp_path / "outside" / "backup.bundle")

    assert report.ok, report.failures
    assert {
        "refs/heads/main",
        "refs/heads/feature",
        "refs/tags/light-tag",
        "refs/tags/annotated-tag",
    } <= set(report.heads)
    # The annotated tag is captured as its tag object, not the commit it names.
    tag_object = _git(repo, "rev-parse", "annotated-tag^{tag}").stdout.strip()
    assert report.heads["refs/tags/annotated-tag"] == tag_object
    counts = mod.summarize_refs(report.refs)
    assert counts == {"heads": 2, "tags": 2, "other": 0}


def test_list_heads_matches_for_each_ref_byte_identically(repo, tmp_path):
    _branch_commit(repo, "feature", "feature.txt", "feature body\n")
    _git(repo, "tag", "light-tag")
    bundle = tmp_path / "outside" / "backup.bundle"

    report = mod.run_backup(repo, bundle)
    assert report.ok, report.failures
    assert report.heads_match is True

    declared = mod.parse_ref_lines(
        _git(repo, "bundle", "list-heads", str(bundle)).stdout
    )
    refs, pseudo = mod.split_heads(declared)
    expected = _git(repo, "for-each-ref", "--format=%(objectname) %(refname)").stdout
    assert mod.render_ref_lines(refs) == expected.splitlines()
    # HEAD is a pseudo head, never counted as a ref.
    assert "HEAD" in pseudo and "HEAD" not in refs
    assert report.pseudo_heads == pseudo


def test_restore_reproduces_every_ref(repo, tmp_path):
    _branch_commit(repo, "feature", "feature.txt", "feature body\n")
    _git(repo, "tag", "light-tag")
    scratch = tmp_path / "outside" / "mirror"

    report = mod.run_backup(
        repo, tmp_path / "outside" / "backup.bundle", scratch=scratch
    )

    assert report.ok, report.failures
    assert report.restore_match is True
    assert mod.render_ref_lines(report.restored_refs) == mod.render_ref_lines(
        report.refs
    )
    assert scratch.is_dir()
    assert _git(scratch, "rev-parse", "refs/heads/main").stdout.strip() == (
        report.refs["refs/heads/main"]
    )
    assert _git(scratch, "rev-parse", "refs/tags/light-tag").stdout.strip() == (
        report.refs["refs/tags/light-tag"]
    )


def test_detached_worktree_tip_survives_the_restore(repo, tmp_path):
    """A worktree HEAD can be the only pointer to a commit; it must restore."""
    tip = _branch_commit(repo, "source-branch", "tip.txt", "worktree tip\n")
    _git(repo, "worktree", "add", "-q", "--detach", str(tmp_path / "wt"), tip)
    _git(repo, "branch", "-D", "source-branch")

    report = mod.run_backup(repo, tmp_path / "outside" / "backup.bundle")

    assert report.ok, report.failures
    worktree_heads = [name for name in report.pseudo_heads if name.startswith("worktrees/")]
    assert worktree_heads, report.pseudo_heads
    assert report.restored_pseudo == len(report.pseudo_heads)
    assert _git(report.scratch, "cat-file", "-e", f"{tip}^{{commit}}").returncode == 0


def test_refs_moving_mid_run_is_a_stop_condition(repo, tmp_path, monkeypatch):
    """A GSD auto-snapshot commit mid-run must not yield a two-state bundle."""
    real_read_refs = mod.read_refs
    calls = {"count": 0}

    def drifting_read_refs(path):
        calls["count"] += 1
        refs = dict(real_read_refs(path))
        if calls["count"] > 1:
            refs["refs/heads/drifted"] = refs["refs/heads/main"]
        return refs

    monkeypatch.setattr(mod, "read_refs", drifting_read_refs)

    report = mod.run_backup(repo, tmp_path / "outside" / "backup.bundle")

    assert not report.ok
    assert report.refs_stable is False
    assert any("refs moved while the backup ran" in f for f in report.failures)
    assert any("refs/heads/drifted" in f for f in report.failures)
    assert mod.main(
        ["--repo", str(repo), "--bundle", str(tmp_path / "outside" / "backup2.bundle")]
    ) == 1


def test_tool_is_read_only_over_refs(repo, tmp_path):
    _branch_commit(repo, "feature", "feature.txt", "feature body\n")
    before = mod.read_refs(repo)

    report = mod.run_backup(repo, tmp_path / "outside" / "backup.bundle")

    assert report.ok, report.failures
    assert mod.read_refs(repo) == before
    assert report.refs == before
    assert report.refs_stable is True


# ------------------------------------------------------- stop conditions (exit 1)


def test_moved_ref_is_a_stop_condition(repo, tmp_path):
    bundle = tmp_path / "outside" / "backup.bundle"
    assert mod.run_backup(repo, bundle).ok
    _commit_file(repo, "later.txt", "later body\n", "later commit")

    report = mod.run_backup(repo, bundle, verify_only=True)

    assert not report.ok
    assert report.heads_match is False
    assert any(
        "object differs in bundle: refs/heads/main" in failure
        for failure in report.failures
    )
    assert mod.main(["--repo", str(repo), "--bundle", str(bundle), "--verify-only"]) == 1


def test_extra_ref_is_a_stop_condition(repo, tmp_path):
    bundle = tmp_path / "outside" / "backup.bundle"
    assert mod.run_backup(repo, bundle).ok
    _git(repo, "branch", "appeared-later")

    report = mod.run_backup(repo, bundle, verify_only=True)

    assert not report.ok
    # The repo gained a ref the bundle does not carry: it is missing FROM the bundle.
    assert any("missing from bundle: refs/heads/appeared-later" in f for f in report.failures)
    assert mod.main(["--repo", str(repo), "--bundle", str(bundle), "--verify-only"]) == 1


def test_dropped_ref_is_a_stop_condition(repo, tmp_path):
    _branch_commit(repo, "doomed", "doomed.txt", "doomed body\n")
    bundle = tmp_path / "outside" / "backup.bundle"
    assert mod.run_backup(repo, bundle).ok
    _git(repo, "branch", "-D", "doomed")

    report = mod.run_backup(repo, bundle, verify_only=True)

    assert not report.ok
    # The bundle still carries a ref the repo dropped: it is unexpected IN the bundle.
    assert any("unexpected in bundle: refs/heads/doomed" in f for f in report.failures)


def test_thin_bundle_is_rejected(repo, tmp_path):
    _commit_file(repo, "second.txt", "second body\n", "second commit")
    thin = tmp_path / "outside" / "thin.bundle"
    thin.parent.mkdir(parents=True)
    _git(repo, "bundle", "create", str(thin), "HEAD~1..HEAD")

    report = mod.run_backup(repo, thin, verify_only=True)

    assert not report.ok
    assert report.verified is True
    assert report.complete_history is False
    assert any("self-contained" in failure for failure in report.failures)
    assert mod.main(["--repo", str(repo), "--bundle", str(thin), "--verify-only"]) == 1


def test_missing_bundle_under_verify_only(repo, tmp_path):
    missing = tmp_path / "outside" / "absent.bundle"
    report = mod.run_backup(repo, missing, verify_only=True)
    assert not report.ok
    assert any("bundle not found" in failure for failure in report.failures)
    assert mod.main(["--repo", str(repo), "--bundle", str(missing), "--verify-only"]) == 1


def test_missing_required_ref_is_a_stop_condition(repo, tmp_path):
    bundle = tmp_path / "outside" / "backup.bundle"
    report = mod.run_backup(
        repo, bundle, required_refs=("refs/heads/absent-backup",)
    )
    assert not report.ok
    assert any(
        "required ref missing from bundle: refs/heads/absent-backup" in failure
        for failure in report.failures
    )
    assert mod.main(
        [
            "--repo",
            str(repo),
            "--bundle",
            str(bundle),
            "--require-ref",
            "refs/heads/absent-backup",
        ]
    ) == 1


def test_present_required_refs_are_reported(repo, tmp_path):
    bundle = tmp_path / "outside" / "backup.bundle"
    report = mod.run_backup(
        repo, bundle, required_refs=("refs/heads/main",)
    )
    assert report.ok, report.failures
    assert report.required == {"refs/heads/main": report.refs["refs/heads/main"]}
    assert mod.main(
        ["--repo", str(repo), "--bundle", str(bundle), "--require-ref", "refs/heads/main"]
    ) == 0


# ------------------------------------------------------------ usage errors (2)


def test_tracked_bundle_target_is_refused(repo):
    tracked = repo / "history.bundle"
    tracked.write_text("tracked content\n", encoding="utf-8")
    _git(repo, "add", "history.bundle")
    _git(repo, "commit", "-q", "-m", "track a bundle path")

    assert mod.main(["--repo", str(repo), "--bundle", "history.bundle"]) == 2
    assert tracked.read_text(encoding="utf-8") == "tracked content\n"


def test_untracked_but_not_ignored_target_is_refused(repo):
    target = repo / "loose.bundle"

    assert mod.main(["--repo", str(repo), "--bundle", "loose.bundle"]) == 2
    assert not target.exists()


def test_target_outside_the_work_tree_is_allowed(repo, tmp_path):
    bundle = tmp_path / "outside" / "backup.bundle"
    assert not mod._is_relative_to(
        bundle.resolve(), mod.repo_root(repo)
    )
    report = mod.run_backup(repo, bundle)
    assert report.ok, report.failures
    assert bundle.is_file()


def test_relative_bundle_path_resolves_against_the_repo(repo, tmp_path, monkeypatch):
    """The default bundle path is relative, and the restore clone changes cwd."""
    monkeypatch.chdir(tmp_path)

    assert mod.main(["--repo", str(repo), "--bundle", "ignored/backup.bundle"]) == 0

    assert (repo / "ignored" / "backup.bundle").is_file()
    report = mod.run_backup(repo, "ignored/backup.bundle", verify_only=True)
    assert report.ok, report.failures
    assert report.restore_match is True


def test_non_empty_scratch_is_refused(repo, tmp_path):
    scratch = repo / "ignored" / "scratch"
    scratch.mkdir(parents=True)
    (scratch / "stale.txt").write_text("stale\n", encoding="utf-8")

    assert mod.main(
        [
            "--repo",
            str(repo),
            "--bundle",
            str(tmp_path / "outside" / "backup.bundle"),
            "--scratch",
            str(scratch),
        ]
    ) == 2


def test_non_repository_is_a_usage_error(tmp_path):
    not_a_repo = tmp_path / "plain"
    not_a_repo.mkdir()
    assert mod.main(
        ["--repo", str(not_a_repo), "--bundle", str(tmp_path / "outside" / "b.bundle")]
    ) == 2


def test_empty_repository_fails_the_create_step(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    _git(empty, "init", "-q", "-b", "main")

    assert mod.main(
        ["--repo", str(empty), "--bundle", str(tmp_path / "outside" / "b.bundle")]
    ) == 1


# ---------------------------------------------------------------- CLI surface


def test_cli_success_summary_is_name_free(repo, tmp_path):
    bundle = tmp_path / "outside" / "backup.bundle"
    proc = _run_cli(
        repo,
        "--bundle",
        str(bundle),
        "--scratch",
        str(tmp_path / "outside" / "mirror"),
        "--list-refs",
    )

    assert proc.returncode == 0, proc.stderr
    assert "m059-backup: result ok" in proc.stdout
    assert "m059-backup: refs 1 (heads 1, tags 0, other 0)" in proc.stdout
    assert "refs/heads/main" in proc.stdout
    # Ref names and ids only: no blob content, no path content.
    assert "fixture content" not in proc.stdout
    assert "data.txt" not in proc.stdout


def test_cli_usage_error_exits_two(repo):
    proc = _run_cli(repo, "--bundle", "loose-dir/bundle")
    assert proc.returncode == 2
    assert "usage error" in proc.stderr


def test_git_timeout_is_a_stop_condition_not_a_traceback(repo, tmp_path, monkeypatch):
    """A wedged git process must fail the gate, not escape as an exception."""
    monkeypatch.setattr(mod, "GIT_TIMEOUT_SECONDS", 0)

    assert mod.main(
        ["--repo", str(repo), "--bundle", str(tmp_path / "outside" / "backup.bundle")]
    ) == 1


def test_list_refs_prints_ids_and_names_only(repo, tmp_path, capsys):
    _branch_commit(repo, "feature", "feature.txt", "feature body\n")
    bundle = tmp_path / "outside" / "backup.bundle"

    assert mod.main(["--repo", str(repo), "--bundle", str(bundle), "--list-refs"]) == 0

    out = capsys.readouterr().out
    ref_lines = [line for line in out.splitlines() if ": ref " in line]
    assert len(ref_lines) == len(mod.read_refs(repo))
    rendered = {line.split(": ref ", 1)[1] for line in ref_lines}
    assert rendered == {
        f"{sha} {name}" for name, sha in mod.read_refs(repo).items()
    }
    assert "feature body" not in out


def test_cli_reports_failures_on_stderr(repo, tmp_path):
    bundle = tmp_path / "outside" / "backup.bundle"
    assert mod.run_backup(repo, bundle).ok
    _git(repo, "branch", "appeared-later")

    proc = _run_cli(repo, "--bundle", str(bundle), "--verify-only")

    assert proc.returncode == 1
    assert "FAIL ref set mismatch vs for-each-ref: missing from bundle: refs/heads/appeared-later" in proc.stderr
    assert "do not rewrite" in proc.stderr
