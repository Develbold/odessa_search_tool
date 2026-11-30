"""M061 gate: the path-scoped pseudonym purge, on the M059/M060 engine.

Where the M060 pass was message-only, this driver purges an operator-supplied
token list (a watchlist-format file, itself never committed) from exactly two
surfaces across the whole ref universe:

* every reachable blob under the ``--path`` list -- e.g. the README lineage,
  whose historical versions carry the pseudonym cluster;
* every reachable commit message carrying a token.

Everything else is deliberately out of scope: this pass must never redact an
unrelated synthetic fixture merely because it shares a common name (the pool
surfaces keep their hits; the pre-flight measures them and the post-flight
spares them). Because only the affected lineages move, the M059 one-way proof
(every commit id changes) does *not* apply; the in-scope proof is narrower,
by design: every pre-measured *token-bearing* scoped blob id and message-hit
commit id must be gone from the post-purge reachability, and commits the
purge does not touch keep their ids byte-for-byte.

Gates, unchanged in spirit from the previous passes: a fresh verified bundle,
the measured name-free map, an explicit ``--apply`` go-ahead, and the
no-push rule. No new message trailer is appended: the append-once trailers
the two earlier passes wrote stay, and the purge rewrites only what it
scrubs and what their descendants re-parent.

Exit codes: ``0`` = pre-flight green or the purge applied with every
post-flight guard green, or a loud token-list-absent skip; ``1`` = stop
condition or git failure (restore from the bundle); ``2`` = usage error.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

GATE = "m061-purge"

DEFAULT_BUNDLE = ".gsd/m061-pre-purge.bundle"
DEFAULT_MIRROR = ".gsd/rewrite-mirror-m061"
DEFAULT_PATH = "README.md"

# The refs the bundle gate requires to exist: main and the operator's named
# backup ref (the M060 pass's survival minimum, still expressed the same way).
DEFAULT_REQUIRED_REFS = (
    "refs/heads/main",
    "refs/heads/pre-history-rewrite-backup",
)

EXIT_OK = 0
EXIT_STOP = 1
EXIT_USAGE = 2


class UsageError(RuntimeError):
    """Operator error: exit 2, never a purge."""


class StopCondition(RuntimeError):
    """A gate failed: exit 1, restore from the bundle, never improvise."""


def _load_script(filename: str, module_name: str):
    import importlib.util

    spec_path = Path(__file__).resolve().parent / filename
    spec = importlib.util.spec_from_file_location(module_name, spec_path)
    if spec is None or spec.loader is None:  # pragma: no cover - import guard
        raise RuntimeError(f"cannot load {filename} at {spec_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def load_m060():
    """The M060 driver's loaders (its module itself imports the M059 engine)."""
    return _load_script("m060_message_rewrite.py", "m061_m060_driver")


def load_scanner():
    return load_m060().load_scanner()


def load_backup_module():
    return load_m060().load_backup_module()


def load_apply_module():
    """The M059 engine module (mirror ceremony + object engine)."""
    return load_m060().load_apply_module()


# ------------------------------------------------------------------ pre-flight


@dataclass
class M061Preflight:
    """Everything the read-only gate learned; ``failures`` empty means green."""

    repo: Path
    bundle: Path
    tokens_path: Path
    paths: tuple
    backup_ok: bool = False
    # Only the token-BEARING scoped blobs count for the one-way proof: the
    # token-free blobs under the same paths keep their ids by content, and
    # content-identical objects are never rewritten.
    scoped_blob_hit_ids: set = field(default_factory=set)
    scoped_message_commits: set = field(default_factory=set)
    scoped_blob_count: int = 0
    tree_hit_lines: dict = field(default_factory=dict)
    history_hits: int = 0
    message_hits: int = 0
    refs: dict = field(default_factory=dict)
    commits: frozenset = frozenset()
    assertions: list = field(default_factory=list)
    failures: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures


def _scoped_tree_blobs(mirror: Path, tree: str, apply_mod, paths) -> set:
    """Blob ids of the scoped paths under one tree (``git ls-tree -r``)."""
    result = apply_mod.run_git_bytes(mirror, "ls-tree", "-r", "-z", tree, "--", *paths)
    if result.returncode != 0:
        raise StopCondition(
            f"git ls-tree {tree[:12]} failed: {apply_mod._tail(result.stderr)}"
        )
    shas = set()
    for record in result.stdout.split(b"\x00"):
        if not record:
            continue
        meta, _, _name = record.partition(b"\t")
        fields = meta.split(b" ")
        if len(fields) >= 3 and fields[1] == b"blob":
            shas.add(fields[2].decode("ascii", "replace"))
    return shas


def _all_message_text(root, parsed, scanner):
    """Scan every reachable commit message; return (commit ids, hit count)."""
    apply_mod = load_m060().load_apply_module()
    ids: set = set()
    count = 0
    for sha in apply_mod.rev_list_all(root):
        raw = apply_mod.read_object(root, "commit", sha)
        _, message = apply_mod._header_lines(raw)
        hits = scanner.scan_text(message.decode("utf-8", "replace"), parsed, sha[:12])
        if hits:
            ids.add(sha)
            count += len(hits)
    return ids, count


def run_m061_preflight(
    repo: Path | str = ".",
    tokens_file: Path | str | None = None,
    paths: tuple = (DEFAULT_PATH,),
    bundle: Path | str = DEFAULT_BUNDLE,
    required_refs: tuple = DEFAULT_REQUIRED_REFS,
) -> M061Preflight:
    """Re-prove the gates read-only: bundle, assertions, scoped tree, map."""
    apply_mod = load_m060().load_apply_module()
    scanner = load_scanner()
    root = apply_mod.repo_root(repo)
    if tokens_file is None:
        raise UsageError(
            "an operator-owned token list is required: --tokens-file <path> "
            "(a watchlist-format file; the list itself is never committed)"
        )
    tokens_path = apply_mod._resolve(root, tokens_file)
    report = M061Preflight(
        repo=root,
        bundle=apply_mod._resolve(root, bundle),
        tokens_path=tokens_path,
        paths=tuple(paths),
    )

    backup_mod = load_backup_module()
    try:
        backup = backup_mod.run_backup(
            root, report.bundle, verify_only=True,
            required_refs=tuple(required_refs),
        )
    except backup_mod.UsageError as exc:
        raise UsageError(str(exc)) from exc
    except RuntimeError as exc:
        report.failures.append(f"bundle: {exc}")
    else:
        if backup is not None:
            report.backup_ok = backup.ok
            if getattr(backup, "failures", None):
                report.failures.extend(f"bundle: {p}" for p in backup.failures)

    try:
        report.refs = apply_mod.read_refs(root)
        report.commits = frozenset(apply_mod.rev_list_all(root))
    except RuntimeError as exc:
        report.failures.append(str(exc))

    try:
        report.assertions = apply_mod.live_assertions(root)
    except RuntimeError as exc:
        report.failures.append(str(exc))
    report.failures.extend(f"assertion: {p}" for p in report.assertions)

    parsed = scanner.load_watchlist(tokens_path)
    if parsed is None or parsed.is_empty:
        raise UsageError(
            f"the token list {tokens_path} is absent, empty or unreadable -- "
            "a purge without an explicit token list never starts"
        )

    # Gate: every scoped path in the worktree must already be token-free --
    # the forward rename is a commit that came first, by design.
    scoped_hits = 0
    for rel_path in report.paths:
        path = root / rel_path
        if not path.is_file():
            continue
        hits = scanner.scan_text(
            path.read_text(encoding="utf-8", errors="replace"), parsed, rel_path
        )
        if hits:
            scoped_hits += len(hits)
            report.tree_hit_lines[rel_path] = sorted({h.line for h in hits})
    if scoped_hits:
        report.failures.append(
            f"the scoped path(s) still carry {scoped_hits} token hit(s) in the "
            "worktree -- commit the forward rename first (pre-flight tree gate)"
        )

    # The measured map: every reachable blob under the scoped paths, split
    # into the hit-bearing ids (the purge population) and the rest.
    scoped_all = set()
    for commit_sha in apply_mod.rev_list_all(root):
        tree_sha = apply_mod._commit_tree(
            apply_mod.read_object(root, "commit", commit_sha)
        )
        scoped_all |= _scoped_tree_blobs(root, tree_sha, apply_mod, report.paths)
    report.scoped_blob_count = len(scoped_all)
    for blob_sha in sorted(scoped_all):
        text = apply_mod.read_text_blobs(root, {blob_sha}, scanner).get(blob_sha)
        if text is None:
            continue
        if scanner.scan_text(text, parsed, f"blob:{blob_sha[:12]}"):
            report.scoped_blob_hit_ids.add(blob_sha)
            report.history_hits += len(
                scanner.scan_text(text, parsed, f"blob:{blob_sha[:12]}")
            )
    (
        report.scoped_message_commits,
        report.message_hits,
    ) = _all_message_text(root, parsed, scanner)

    if not report.scoped_blob_hit_ids and not report.scoped_message_commits:
        report.failures.append(
            "the token list measures zero scoped-path blob hits and zero "
            "message hits -- a purge with nothing in scope never starts"
        )
    return report


# ------------------------------------------------------------------- the pass


@dataclass
class M061ApplyReport:
    repo: Path
    mirror: Path
    preflight: M061Preflight | None = None
    skipped: bool = False
    applied: bool = False
    commits_rewritten: int = 0
    blobs_rewritten: int = 0
    tags_recreated: int = 0
    refs_updated: int = 0
    pre_commit_count: int = 0
    post_commit_count: int = 0
    failures: list = field(default_factory=list)
    mirror_kept: bool = False

    @property
    def ok(self) -> bool:
        return self.applied and not self.failures


def _reset_dir(path: Path) -> None:
    import shutil

    if not path.exists():
        return
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def _rewrite_mirror_m061(
    root: Path, mirror_path: Path, preflight: M061Preflight, parsed, scanner, report
) -> None:
    """The D009 mirror ceremony, scoped to the pre-flight's token list."""
    apply_mod = load_m060().load_apply_module()
    clone = apply_mod.run_git(
        mirror_path.parent, "clone", "--mirror", "--quiet", str(root), str(mirror_path)
    )
    if clone.returncode != 0:
        raise StopCondition(
            f"git clone --mirror failed: {apply_mod._tail(clone.stderr)}"
        )

    mirror_refs = apply_mod.read_refs(mirror_path)
    if mirror_refs != preflight.refs:
        raise StopCondition(
            "the mirror ref map differs from the live ref map; refusing to purge"
        )
    order = apply_mod.rev_list_all(mirror_path, reverse_topo=True)
    if set(order) != set(preflight.commits):
        raise StopCondition(
            "the mirror does not reach the same commit set as the checkout; "
            "refusing to purge (a detached or unreferenced tip would survive)"
        )

    # Scope the blob walk to the configured paths: every reachable unique tree
    # contributes the blob ids of the scoped paths only.
    scoped = set()
    for sha in order:
        tree_sha = apply_mod._commit_tree(
            apply_mod.read_object(mirror_path, "commit", sha)
        )
        scoped |= _scoped_tree_blobs(mirror_path, tree_sha, apply_mod, preflight.paths)
    scoped &= set(apply_mod.reachable_object_shas(mirror_path))

    rewriter = apply_mod.TreeRewriter(mirror_path, parsed, scanner)
    rewriter.blob_shas = scoped
    rewriter.rewrite_blobs(apply_mod.read_text_blobs(mirror_path, scoped, scanner))
    report.blobs_rewritten = rewriter.blobs_rewritten

    commit_map: dict = {}
    for sha in order:
        raw = apply_mod.read_object(mirror_path, "commit", sha)
        new_tree = rewriter.rebuild(
            apply_mod._commit_tree(apply_mod.read_object(mirror_path, "commit", sha))
        )
        new_raw = apply_mod.rewrite_commit_object(
            raw, new_tree, commit_map, parsed, scanner
        )
        new_sha = apply_mod.write_object(mirror_path, "commit", new_raw)
        commit_map[sha] = new_sha
        if new_sha != sha:
            report.commits_rewritten += 1

    new_refs, tags_recreated = apply_mod.rewrite_ref_targets(
        mirror_path, mirror_refs, commit_map,
        rewriter.tree_map, rewriter.blob_map, parsed, scanner,
    )
    report.tags_recreated = tags_recreated

    gone = set(DEFAULT_REQUIRED_REFS) - set(new_refs)
    if gone:
        raise StopCondition(
            "the purge would abandon required ref(s): " + ", ".join(sorted(gone))
        )

    for refname, new in sorted(new_refs.items()):
        if new == mirror_refs[refname]:
            continue
        result = apply_mod.run_git(mirror_path, "update-ref", refname, new)
        if result.returncode != 0:
            raise StopCondition(
                f"mirror update-ref {refname} failed: {apply_mod._tail(result.stderr)}"
            )

    updated, apply_failures = apply_mod.fetch_and_apply_refs(
        root, mirror_path, mirror_refs, new_refs, preflight.refs
    )
    report.refs_updated = updated
    report.failures.extend(apply_failures)

    _postflight_m061(root, scanner, preflight, report)


def _postflight_m061(root, scanner, preflight: M061Preflight, report) -> None:
    """The acceptance guard, scoped like the pass.

    Deliberately *not* the M059 ``run_postflight``: a path-scoped purge
    keeps untouched commits by design, so the whole-graph one-way proof
    cannot apply. The scoped proof is: every reachable blob under the
    scoped paths is token-free, every reachable commit message is
    token-free, every pre-measured token-bearing id is unreachable, the
    reachable commit count is preserved, and the operator's watchlist
    surfaces stay clean.
    """
    apply_mod = load_m060().load_apply_module()
    parsed = scanner.load_watchlist(preflight.tokens_path)
    try:
        post_commits = frozenset(apply_mod.rev_list_all(root))
    except RuntimeError as exc:
        report.failures.append(str(exc))
        return

    report.post_commit_count = len(post_commits)
    if report.post_commit_count != len(preflight.commits):
        report.failures.append(
            "the reachable commit count changed: "
            f"{len(preflight.commits)} -> {report.post_commit_count}"
        )

    # 1. every reachable blob under the scoped paths is token-free.
    for commit_sha in post_commits:
        tree_sha = apply_mod._commit_tree(
            apply_mod.read_object(root, "commit", commit_sha)
        )
        for blob_sha in _scoped_tree_blobs(root, tree_sha, apply_mod, preflight.paths):
            text = apply_mod.read_text_blobs(root, {blob_sha}, scanner).get(blob_sha)
            if text is None:
                continue
            if scanner.scan_text(text, parsed, blob_sha[:12]):
                report.failures.append(
                    f"a reachable blob under the scoped paths still carries a "
                    f"token: blob {blob_sha[:12]}"
                )
                return

    # 2. every reachable commit message is token-free.
    hit_commits, _count = _all_message_text(root, parsed, scanner)
    if hit_commits:
        report.failures.append(
            f"{len(hit_commits)} reachable commit message(s) still carry a token"
        )

    # 3. the in-scope one-way proof: every token-bearing id is gone.
    objects = apply_mod.reachable_object_shas(root)
    survivors = set(preflight.scoped_blob_hit_ids) & objects
    if survivors:
        report.failures.append(
            f"{len(survivors)} token-bearing scoped blob id(s) are still "
            "reachable: " + ", ".join(sorted(s[:12] for s in survivors))
        )
    survivors_c = set(preflight.scoped_message_commits) & post_commits
    if survivors_c:
        report.failures.append(
            f"{len(survivors_c)} message-hit commit id(s) are still reachable: "
            + ", ".join(sorted(s[:12] for s in survivors_c))
        )

    # 4. the operator's watchlist stays clean: the purge adds no hit.
    scanner_mod = load_scanner()
    for mode in ("tree", "history", "messages"):
        run = apply_mod.run_scanner_surface(
            root,
            Path(scanner_mod.__file__).resolve(),
            Path(scanner_mod.DEFAULT_WATCHLIST),
            mode,
        )
        if run.timed_out:
            report.failures.append(f"post-purge --{mode} timed out")
        elif run.exit_code != 0:
            report.failures.append(
                f"post-purge --{mode} is not clean under the operator watchlist "
                "(the purge must add no hit anywhere)"
            )


def run_m061_apply(
    repo: Path | str = ".",
    tokens_file: Path | str | None = None,
    paths: tuple = (DEFAULT_PATH,),
    bundle: Path | str = DEFAULT_BUNDLE,
    mirror_dir: Path | str = DEFAULT_MIRROR,
    required_refs: tuple = DEFAULT_REQUIRED_REFS,
    keep_mirror: bool = False,
) -> M061ApplyReport:
    """Run the gated purge; pre-flight first, stop before mutating."""
    apply_mod = load_m060().load_apply_module()
    root = apply_mod.repo_root(repo)
    mirror_path = apply_mod._resolve(root, mirror_dir)
    preflight = run_m061_preflight(
        root, tokens_file=tokens_file, paths=paths, bundle=bundle,
        required_refs=required_refs,
    )
    report = M061ApplyReport(repo=root, mirror=mirror_path, preflight=preflight)
    report.pre_commit_count = len(preflight.commits)
    if not preflight.ok:
        report.failures.append("pre-flight gate is not green; purge not started")
        return report

    backup_mod = load_backup_module()
    try:
        mirror_path = backup_mod.ensure_writable_target(root, mirror_path, "mirror")
    except backup_mod.UsageError as exc:
        raise UsageError(str(exc)) from exc
    report.mirror = mirror_path
    try:
        _reset_dir(mirror_path)
    except OSError as exc:
        raise UsageError(
            f"cannot clear the mirror directory {mirror_path}: {exc.strerror or exc}"
        ) from exc

    scanner = load_scanner()
    parsed = scanner.load_watchlist(preflight.tokens_path)
    if parsed is None or parsed.is_empty:
        report.skipped = True
        return report

    try:
        _rewrite_mirror_m061(root, mirror_path, preflight, parsed, scanner, report)
    except UsageError:
        raise
    except RuntimeError as exc:
        report.failures.append(str(exc))

    if report.failures:
        report.mirror_kept = True
        return report

    report.applied = True
    if keep_mirror:
        report.mirror_kept = True
    else:
        try:
            _reset_dir(mirror_path)
            report.mirror_kept = False
        except OSError:
            report.mirror_kept = True
    return report


# ---------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "M061 gate: purge an operator-supplied token list from the scoped "
            "paths' reachable history and from every commit message, gated "
            "and name-free, on the M059 engine's mirror ceremony."
        )
    )
    parser.add_argument("--repo", default=".", help="work tree to analyse")
    parser.add_argument(
        "--tokens-file", required=True,
        help="watchlist-format token list (operator state, never committed)",
    )
    parser.add_argument(
        "--path", action="append",
        help="blob path to purge across reachable history (repeatable; "
             "default: README.md)",
    )
    parser.add_argument(
        "--bundle", default=DEFAULT_BUNDLE, help="verified fresh bundle path"
    )
    parser.add_argument(
        "--mirror", default=DEFAULT_MIRROR, help="mirror clone directory"
    )
    parser.add_argument(
        "--apply", action="store_true",
        help="run the purge (the operator's explicit go-ahead)",
    )
    parser.add_argument(
        "--keep-mirror", action="store_true",
        help="keep the scratch mirror after a green pass",
    )
    args = parser.parse_args(argv)
    paths = tuple(args.path) if args.path else (DEFAULT_PATH,)
    try:
        if args.apply:
            report = run_m061_apply(
                args.repo,
                tokens_file=args.tokens_file,
                paths=paths,
                bundle=args.bundle,
                mirror_dir=args.mirror,
                keep_mirror=args.keep_mirror,
            )
            lines, code = _format_apply(report), (EXIT_OK if report.ok else EXIT_STOP)
        else:
            report = run_m061_preflight(
                args.repo,
                tokens_file=args.tokens_file,
                paths=paths,
                bundle=args.bundle,
            )
            lines, code = _format_preflight(report), (EXIT_OK if report.ok else EXIT_STOP)
    except UsageError as exc:
        print(f"{GATE}: usage error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except StopCondition as exc:
        print(f"{GATE}: stop condition; do not purge", file=sys.stderr)
        print(f"{GATE}: {exc}", file=sys.stderr)
        return EXIT_STOP
    except RuntimeError as exc:
        print(f"{GATE}: stop condition; do not purge", file=sys.stderr)
        print(f"{GATE}: {exc}", file=sys.stderr)
        return EXIT_STOP
    print("\n".join(lines))
    return code


def _format_preflight(report: M061Preflight) -> list[str]:
    lines = [f"{GATE}: repo {report.repo}"]
    lines.append(
        f"{GATE}: bundle {report.bundle} verify "
        f"{'ok' if report.backup_ok else 'FAILED'}"
    )
    lines.append(f"{GATE}: paths {' '.join(report.paths)}")
    verb = "ok" if not report.failures else "FAILED"
    lines.append(
        f"{GATE}: map {verb} refs {len(report.refs)} commits "
        f"{len(report.commits)} scoped blobs {report.scoped_blob_count} "
        f"scoped token-bearing blobs {len(report.scoped_blob_hit_ids)} "
        f"message-hit commits {len(report.scoped_message_commits)} "
        f"(history {report.history_hits} / messages {report.message_hits} hits)"
    )
    for problem in report.failures:
        lines.append(f"{GATE}: FAIL {problem}")
    lines.append(f"{GATE}: result {'ok' if report.ok else 'stop'}")
    return lines


def _format_apply(report: M061ApplyReport) -> list[str]:
    lines = [f"{GATE}: repo {report.repo}"]
    if report.skipped:
        lines.append(f"{GATE}: result skipped-tokens-absent")
        return lines
    if report.preflight is not None:
        for problem in report.preflight.failures:
            lines.append(f"{GATE}: pre-flight FAIL {problem}")
        if not report.preflight.ok:
            lines.append(f"{GATE}: result stop")
            return lines
        lines.append(
            f"{GATE}: refs {len(report.preflight.refs)} commits "
            f"{len(report.preflight.commits)} scoped blobs "
            f"{report.preflight.scoped_blob_count} scoped token-bearing blobs "
            f"{len(report.preflight.scoped_blob_hit_ids)} message-hit commits "
            f"{len(report.preflight.scoped_message_commits)}"
        )
    for problem in report.failures:
        lines.append(f"{GATE}: FAIL {problem}")
    if not report.failures and not report.applied:
        lines.append(f"{GATE}: result stop")
        return lines
    if report.applied:
        lines.append(
            f"{GATE}: applied commits-rewritten {report.commits_rewritten} "
            f"blobs-rewritten {report.blobs_rewritten} tags-recreated "
            f"{report.tags_recreated} refs-updated {report.refs_updated}"
        )
        if report.mirror_kept:
            lines.append(f"{GATE}: mirror kept at {report.mirror} for inspection")
    lines.append(f"{GATE}: result {'ok' if report.ok else 'stop'}")
    return lines


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
