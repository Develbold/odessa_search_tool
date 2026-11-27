#!/usr/bin/env python3
"""M059 gate 1: a fresh verified ``git bundle --all`` backup plus a restore proof.

The M059 history rewrite is one-way and destructive, so it may not start until
every ref in the checkout is captured in a verified bundle that has been shown
to restore. This tool is that gate. It is **read-only over git refs** and in
the repository: the only things it writes are the bundle itself and a throwaway
mirror clone used as the restore proof, and both are refused unless they land
outside the work tree or inside a gitignored path.

What it proves, in order:

1. ``git bundle create <bundle> --all`` succeeds;
2. ``git bundle verify <bundle>`` reports the bundle is okay **and** that it
   records a complete history -- a thin bundle with prerequisites is not a
   backup, because restoring it needs objects it does not carry;
3. the bundle's declared ``refs/*`` heads equal the checkout's
   ``git for-each-ref`` listing byte for byte (same shas, same names, nothing
   missing, nothing extra);
4. ``git clone --mirror <bundle> <scratch>`` reproduces exactly the same
   ``refs/*`` set, and every non-``refs/`` head the bundle declares (``HEAD``
   and the per-worktree ``worktrees/<name>/HEAD`` entries) resolves to a commit
   inside the restore;
5. the ref set did not move while the tool ran (GSD auto-snapshots can commit
   mid-run; a bundle spanning two states is not a consistent backup), and any
   ``--require-ref`` ref is present in the bundle with its current sha.

The bundle carries real history, so it is a runtime artifact under a
gitignored path and never a tracked file. Output is name-free by construction:
counts, object ids and ref names only -- no file content and no matched token
is ever printed.

Exit codes: ``0`` = full success, ``1`` = verify/restore/ref mismatch or a git
failure (stop condition: do not rewrite), ``2`` = usage error (bad path, not a
git work tree, a target that is tracked or not gitignored).

Gate 1 also requires the operator's named backup ref and the parked M074 line
to survive, so invoke it as::

    python scripts/m059_backup_bundle.py \\
        --require-ref refs/heads/pre-history-rewrite-backup \\
        --require-ref refs/heads/milestone/M074

``--verify-only`` re-runs steps 2-5 against an existing bundle without
rewriting it, which is how a later step re-checks the same backup before it
mutates anything.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

GATE = "m059-backup"
DEFAULT_BUNDLE = ".gsd/m059-pre-rewrite.bundle"
EXIT_OK = 0
EXIT_MISMATCH = 1
EXIT_USAGE = 2

# Full-history bundles of an old checkout are large; the timeout exists only so
# a wedged git process fails loudly instead of hanging the gate forever.
GIT_TIMEOUT_SECONDS = 1800


class UsageError(RuntimeError):
    """Caller error: bad target path, not a git work tree, unsafe destination."""


@dataclass(frozen=True)
class GitResult:
    """One ``git`` invocation, captured for failure messages."""

    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str


@dataclass
class BackupReport:
    """Everything the gate learned; ``failures`` empty means the gate is green."""

    repo: Path
    bundle: Path
    scratch: Path | None = None
    refs: dict[str, str] = field(default_factory=dict)
    heads: dict[str, str] = field(default_factory=dict)
    pseudo_heads: dict[str, str] = field(default_factory=dict)
    restored_refs: dict[str, str] = field(default_factory=dict)
    required: dict[str, str] = field(default_factory=dict)
    verified: bool = False
    complete_history: bool = False
    heads_match: bool = False
    restore_match: bool = False
    refs_stable: bool = False
    restored_pseudo: int = 0
    failures: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures


# ------------------------------------------------------------------ git plumbing


def run_git(
    repo: Path | str, *args: str, timeout: int | None = None
) -> GitResult:
    """Run one git command with the optional-lock refresh suppressed.

    ``--no-optional-locks`` keeps the tool read-only over the index even when
    git would otherwise opportunistically write it. ``timeout`` defaults to the
    module constant at call time so tests can shrink it without patching
    ``subprocess``.
    """
    limit = GIT_TIMEOUT_SECONDS if timeout is None else timeout
    command = ["git", "--no-optional-locks", "-C", str(repo), *args]
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=limit)
    except FileNotFoundError as exc:  # pragma: no cover - environment guard
        raise RuntimeError("git executable not found on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"git {' '.join(args)} timed out after {limit}s"
        ) from exc
    return GitResult(tuple(args), proc.returncode, proc.stdout, proc.stderr)


def repo_root(repo: Path | str) -> Path:
    """Resolve the work-tree root, or raise ``UsageError`` when there is none."""
    result = run_git(repo, "rev-parse", "--show-toplevel")
    if result.returncode != 0:
        detail = _tail(result.stderr) or _tail(result.stdout)
        raise UsageError(f"not a git work tree: {repo} ({detail})")
    return Path(result.stdout.strip()).resolve()


def head_commit(repo: Path | str) -> str | None:
    """The commit HEAD resolves to, or ``None`` on an unborn branch."""
    result = run_git(repo, "rev-parse", "--verify", "--quiet", "HEAD")
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def read_refs(repo: Path | str) -> dict[str, str]:
    """Every real ref as ``{refname: objectname}``, straight from git."""
    result = run_git(repo, "for-each-ref", "--format=%(objectname) %(refname)")
    if result.returncode != 0:
        raise RuntimeError(f"git for-each-ref failed: {_tail(result.stderr)}")
    return parse_ref_lines(result.stdout)


def parse_ref_lines(text: str) -> dict[str, str]:
    """Parse ``<objectname> <refname>`` lines (for-each-ref and list-heads)."""
    refs: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        objectname, _, refname = line.partition(" ")
        if not objectname or not refname:
            continue
        refs[refname] = objectname
    return refs


def render_ref_lines(refs: dict[str, str]) -> list[str]:
    """Render refs the way ``for-each-ref`` does: sorted by ref name."""
    return [f"{objectname} {refname}" for refname, objectname in sorted(refs.items())]


def split_heads(declared: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """Split bundle heads into real refs and the pseudo refs bundle also records.

    ``git bundle --all`` records ``HEAD`` and one ``worktrees/<name>/HEAD`` per
    linked worktree alongside the real refs. They are not refs, they do not
    clone into refs, and they matter for recovery: a detached worktree's tip
    can be the only pointer to that commit.
    """
    refs = {name: sha for name, sha in declared.items() if name.startswith("refs/")}
    pseudo = {name: sha for name, sha in declared.items() if not name.startswith("refs/")}
    return refs, pseudo


def summarize_refs(refs: dict[str, str]) -> dict[str, int]:
    """Count refs by family for the summary line."""
    counts = {"heads": 0, "tags": 0, "other": 0}
    for name in refs:
        if name.startswith("refs/heads/"):
            counts["heads"] += 1
        elif name.startswith("refs/tags/"):
            counts["tags"] += 1
        else:
            counts["other"] += 1
    return counts


def compare_ref_maps(
    expected: dict[str, str], actual: dict[str, str], side: str = "target"
) -> list[str]:
    """Describe every difference between two ref maps (empty = identical).

    ``side`` names the map being checked, so a failure reads as "missing from
    <side>" / "unexpected in <side>" rather than an ambiguous "missing".
    """
    problems: list[str] = []
    for name in sorted(set(expected) - set(actual)):
        problems.append(f"missing from {side}: {name} {expected[name][:12]}")
    for name in sorted(set(actual) - set(expected)):
        problems.append(f"unexpected in {side}: {name} {actual[name][:12]}")
    for name in sorted(set(expected) & set(actual)):
        if expected[name] != actual[name]:
            problems.append(
                f"object differs in {side}: {name} "
                f"expected {expected[name][:12]} found {actual[name][:12]}"
            )
    return problems


# ------------------------------------------------------------- target safety


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def ensure_writable_target(repo: Path | str, target: Path, what: str) -> Path:
    """Refuse to write a history-carrying artifact into the tracked surface.

    A target that resolves outside the work tree (the ``.gsd`` state directory
    is a symlink to the operator state area) cannot be committed by this
    repository, so it is fine. A target inside the work tree must be
    gitignored and must not be an existing tracked file.
    """
    root = repo_root(repo)
    resolved = target.expanduser().resolve()
    if resolved == root:
        raise UsageError(f"{what} path {target} is the work tree itself")
    if not _is_relative_to(resolved, root):
        return resolved  # outside the work tree: untrackable by this repository
    relative = resolved.relative_to(root).as_posix()
    tracked = run_git(repo, "ls-files", "--error-unmatch", "--", relative)
    if tracked.returncode == 0:
        raise UsageError(
            f"{what} path {relative} is tracked; refusing to overwrite a tracked file"
        )
    ignored = run_git(repo, "check-ignore", "-q", "--no-index", "--", relative)
    if ignored.returncode != 0:
        raise UsageError(
            f"{what} path {relative} is inside the work tree and not gitignored"
        )
    return resolved


def _resolve_target(repo: Path | str, target: Path | str) -> Path:
    """Resolve a CLI path against the repo, then make it absolute.

    Absolute paths matter: the restore clone runs with the scratch directory as
    its working directory, so a relative bundle path would resolve there and
    not in the checkout (the default bundle path is relative by design).
    ``.absolute()`` keeps the ``.gsd`` symlink spelling instead of collapsing it,
    so messages name the path the operator typed.
    """
    path = Path(target).expanduser()
    if not path.is_absolute():
        path = Path(repo) / path
    return path.absolute()


# ------------------------------------------------------------------- the gate


def _tail(text: str, limit: int = 400) -> str:
    text = " ".join(text.split())
    return text[-limit:] if len(text) > limit else text


def run_backup(
    repo: Path | str,
    bundle: Path | str,
    scratch: Path | str | None = None,
    verify_only: bool = False,
    required_refs: tuple[str, ...] = (),
) -> BackupReport:
    """Create (or re-verify) the bundle and run the full restore proof.

    Raises ``UsageError`` for caller mistakes; every git-level problem is
    recorded in ``report.failures`` so the caller can return exit code 1.
    """
    bundle_path = _resolve_target(repo, bundle)
    report = BackupReport(repo=Path(repo), bundle=bundle_path)

    if not verify_only:
        ensure_writable_target(repo, bundle_path, "bundle")
        bundle_path.parent.mkdir(parents=True, exist_ok=True)
        created = run_git(repo, "bundle", "create", str(bundle_path), "--all")
        if created.returncode != 0:
            report.failures.append(f"git bundle create failed: {_tail(created.stderr)}")
            return report
    elif not bundle_path.is_file():
        report.failures.append(f"bundle not found: {bundle_path}")
        return report

    try:
        report.refs = read_refs(repo)
    except RuntimeError as exc:
        report.failures.append(str(exc))
        return report

    verified = run_git(repo, "bundle", "verify", str(bundle_path))
    verification_text = f"{verified.stdout}\n{verified.stderr}"
    report.verified = verified.returncode == 0 and "is okay" in verification_text
    report.complete_history = "records a complete history" in verification_text
    if not report.verified:
        report.failures.append(f"git bundle verify failed: {_tail(verification_text)}")
        return report
    if not report.complete_history:
        report.failures.append(
            "bundle is not self-contained (it records prerequisites); "
            "a backup must carry the whole history"
        )
        return report

    heads_result = run_git(repo, "bundle", "list-heads", str(bundle_path))
    if heads_result.returncode != 0:
        report.failures.append(
            f"git bundle list-heads failed: {_tail(heads_result.stderr)}"
        )
        return report
    declared = parse_ref_lines(heads_result.stdout)
    report.heads, report.pseudo_heads = split_heads(declared)

    report.heads_match = render_ref_lines(report.heads) == render_ref_lines(report.refs)
    if not report.heads_match:
        report.failures.extend(
            f"ref set mismatch vs for-each-ref: {problem}"
            for problem in compare_ref_maps(report.refs, report.heads, side="bundle")
        )

    local_head = head_commit(repo)
    declared_head = report.pseudo_heads.get("HEAD")
    if declared_head is not None and local_head is not None and declared_head != local_head:
        report.failures.append(
            f"HEAD mismatch: checkout {local_head[:12]} bundle {declared_head[:12]}"
        )

    after = read_refs(repo)
    report.refs_stable = after == report.refs
    if not report.refs_stable:
        moved = sorted(
            name
            for name in set(after) | set(report.refs)
            if after.get(name) != report.refs.get(name)
        )
        report.failures.append(
            "refs moved while the backup ran (retry once the checkout is quiet): "
            + ", ".join(moved)
        )

    for name in required_refs:
        sha = report.heads.get(name)
        if sha is None:
            report.failures.append(f"required ref missing from bundle: {name}")
        else:
            report.required[name] = sha

    _restore_and_check(report, repo, bundle_path, scratch)
    return report


def _restore_and_check(
    report: BackupReport,
    repo: Path | str,
    bundle_path: Path,
    scratch: Path | str | None,
) -> bool:
    """Mirror-clone the bundle and prove it reproduces the declared ref set."""
    if scratch is None:
        base = Path(tempfile.mkdtemp(prefix="m059-bundle-restore-"))
        scratch_path = base / "mirror"
    else:
        scratch_path = _resolve_target(repo, scratch)
        ensure_writable_target(repo, scratch_path, "scratch")
        if scratch_path.exists() and (
            not scratch_path.is_dir() or any(scratch_path.iterdir())
        ):
            raise UsageError(
                f"scratch {scratch_path} is not a fresh empty directory"
            )
    report.scratch = scratch_path

    clone = run_git(
        scratch_path.parent,
        "clone",
        "--mirror",
        "--quiet",
        str(bundle_path),
        str(scratch_path),
    )
    if clone.returncode != 0:
        report.failures.append(f"git clone --mirror from bundle failed: {_tail(clone.stderr)}")
        return False

    try:
        report.restored_refs = read_refs(scratch_path)
    except RuntimeError as exc:
        report.failures.append(str(exc))
        return False

    report.restore_match = render_ref_lines(report.restored_refs) == render_ref_lines(
        report.heads
    )
    if not report.restore_match:
        report.failures.extend(
            f"restore mismatch vs bundle: {problem}"
            for problem in compare_ref_maps(
                report.heads, report.restored_refs, side="restore"
            )
        )

    for name, sha in report.pseudo_heads.items():
        present = run_git(scratch_path, "cat-file", "-e", f"{sha}^{{commit}}")
        if present.returncode == 0:
            report.restored_pseudo += 1
        else:
            report.failures.append(
                f"pseudo-ref object missing from the restore: {name} {sha[:12]}"
            )
    return report.ok


def format_report(report: BackupReport, list_refs: bool = False) -> list[str]:
    """Name-free summary lines for stdout.

    ``list_refs`` adds one ``<objectname> <refname>`` line per captured ref --
    still name-free (ids and ref names only), and the operator's audit trail
    for gate 1.
    """
    counts = summarize_refs(report.refs)
    lines = [
        f"{GATE}: bundle {report.bundle}",
        f"{GATE}: refs {len(report.refs)} "
        f"(heads {counts['heads']}, tags {counts['tags']}, other {counts['other']})",
        f"{GATE}: bundle heads {len(report.heads) + len(report.pseudo_heads)} "
        f"(refs {len(report.heads)}, HEAD/worktrees {len(report.pseudo_heads)})",
        f"{GATE}: verify {'ok' if report.verified else 'FAILED'} "
        f"complete-history {'yes' if report.complete_history else 'no'}",
        f"{GATE}: list-heads-matches-for-each-ref "
        f"{'yes' if report.heads_match else 'no'}",
        f"{GATE}: refs-stable-during-run {'yes' if report.refs_stable else 'no'}",
    ]
    if report.scratch is not None:
        lines.append(
            f"{GATE}: restore {report.scratch} refs {len(report.restored_refs)} "
            f"match {'yes' if report.restore_match else 'no'} "
            f"pseudo-objects {report.restored_pseudo}/{len(report.pseudo_heads)}"
        )
    if report.required:
        rendered = " ".join(f"{name}={sha[:12]}" for name, sha in sorted(report.required.items()))
        lines.append(f"{GATE}: required-refs {rendered}")
    if list_refs:
        for refname, objectname in sorted(report.refs.items()):
            lines.append(f"{GATE}: ref {objectname} {refname}")
    lines.append(f"{GATE}: result {'ok' if report.ok else 'stop'}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "M059 gate 1: create and verify a full-history bundle, prove it "
            "restores, and report the ref map name-free."
        )
    )
    parser.add_argument("--repo", default=".", help="work tree to back up")
    parser.add_argument(
        "--bundle",
        default=DEFAULT_BUNDLE,
        help=f"bundle path, relative to --repo (default {DEFAULT_BUNDLE})",
    )
    parser.add_argument(
        "--scratch",
        default=None,
        help="fresh directory for the mirror restore (default: a new temp dir)",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="re-verify an existing bundle instead of creating it",
    )
    parser.add_argument(
        "--list-refs",
        action="store_true",
        help="print every captured ref (object id and ref name) in the summary",
    )
    parser.add_argument(
        "--require-ref",
        action="append",
        dest="require_refs",
        default=None,
        metavar="REFNAME",
        help="fail unless this ref is present in the bundle (repeatable)",
    )
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse already printed usage
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE

    try:
        report = run_backup(
            args.repo,
            args.bundle,
            scratch=args.scratch,
            verify_only=args.verify_only,
            required_refs=tuple(args.require_refs or ()),
        )
    except UsageError as exc:
        print(f"{GATE}: usage error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except RuntimeError as exc:
        # A git-level failure outside the per-step checks (timeout, git missing)
        # is still a stop condition, never an unhandled traceback.
        print(f"{GATE}: FAIL {exc}", file=sys.stderr)
        print(f"{GATE}: stop condition; do not rewrite", file=sys.stderr)
        return EXIT_MISMATCH

    for line in format_report(report, list_refs=args.list_refs):
        print(line)
    for failure in report.failures:
        print(f"{GATE}: FAIL {failure}", file=sys.stderr)
    if not report.ok:
        print(f"{GATE}: stop condition; do not rewrite", file=sys.stderr)
        return EXIT_MISMATCH
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
