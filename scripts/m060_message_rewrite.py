"""M060 gate 3: the one-way *message-only* rewrite, reusing the M059 engine.

The INV-05 ledger's remaining surface is commit messages only (the blob
surface measures 0 at the M060 baseline). ``scripts/m059_rewrite_apply.py``
cannot express that baseline: its gate-2 inventory parser requires at least
one in-scope blob and validates the confirmed-blob anchor, which has no live
hit at this baseline. This driver therefore re-runs the same gate ceremony
behind a message-only contract, importing the M059 engine rather than editing
it:

  * the identical mirror ceremony (D009's shape): fresh verified bundle,
    ``git clone --mirror``, rewrite there, apply refs back via a namespaced
    fetch, post-flight guard;
  * the identical content-driven object engine: ``TreeRewriter`` scrubs every
    text blob through the scanner's own rules; a clean tree maps to itself, so
    a message-only pass leaves every tree and blob id unchanged by
    construction;
  * a local commit-object variant that appends the ``M060`` trailer so every
    reachable commit id still moves (the M059 trailer stays on the messages
    that already carry it; the append-once rule applies per line);
  * an M060 pre-flight: the same bundle/no-remote/structural gates, minus the
    M059 anchor, plus the message-only map gate -- the live blob surface must
    measure 0 and the live message-hit commit set must equal the committed
    inventory's id list exactly, name-free.

Scope contract: ``docs/m059-purge-scope.md`` declares the M060 shape in
section 1 item 4 ("The anchor at this baseline: none") and carries the
``message-only`` marker; the inventory carries the ``The 0 in-scope blob
ids:`` headline. Either surface drifting back to a blob-bearing shape is a
stop condition, never a silent wider rewrite.

Exit codes follow the M059 convention: ``0`` = pre-flight green or the
rewrite applied with every post-flight guard green, or a loud
watchlist-absent skip; ``1`` = stop condition or git failure (restore from
the bundle); ``2`` = usage error. The tool is a read-only citizen without
``--apply`` and never prints a matched token: counts, ids and ref names only.
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

GATE = "m060-apply"

DEFAULT_WATCHLIST = ".gsd/personal_data_watchlist.txt"
DEFAULT_INVENTORY = "docs/m059-purge-inventory.md"
DEFAULT_SCOPE = "docs/m059-purge-scope.md"
DEFAULT_BUNDLE = ".gsd/m060-pre-rewrite.bundle"
DEFAULT_MIRROR = ".gsd/rewrite-mirror-m060"

# The refs the bundle gate requires to exist: main and the operator's named
# backup ref. The M059 pass additionally required milestone/M074 because the
# in-scope blobs lived only there; at the M060 baseline that ref is the
# integrated tip's duplicate and carries nothing unique, so the survival
# minimum is the working line plus the backup artifact.
DEFAULT_REQUIRED_REFS = (
    "refs/heads/main",
    "refs/heads/pre-history-rewrite-backup",
)

EXIT_OK = 0
EXIT_STOP = 1
EXIT_USAGE = 2

# A wedged git must fail loudly instead of hanging the operator's terminal.
GIT_TIMEOUT_SECONDS = 1800

# The one-way marker for this pass: appended to every reachable commit message
# so every reachable commit id changes even when its tree did not, exactly the
# M059 trailer's role, carrying this pass's label instead of the previous one's.
M060_TRAILER = "M060-INV05-message-one-way-rewrite"

# The scope document must declare the message-only shape in its item-4
# position; a scope that still names a confirmed blob describes the previous
# pass and must not drive this one.
ANCHOR_ABSENT_MARKER = "The anchor at this baseline: none"
MESSAGE_ONLY_MARKER = "message-only"

# The M059 inventory contract, reused verbatim except that the blob block may
# be empty: at the M060 baseline the blob surface measures 0 and the headline
# honestly says so, which the previous pass's parser treats as malformed.
_INVENTORY_BLOBS_RE = re.compile(r"The (\d+) in-scope blob ids:")
_INVENTORY_COMMITS_RE = re.compile(r"The (\d+) in-scope commit ids:")
_ID_TOKEN_RE = re.compile(r"^[0-9a-f]{12}$")


class UsageError(RuntimeError):
    """Operator error: exit 2, never a rewrite."""


class StopCondition(RuntimeError):
    """A gate failed: exit 1, restore from the bundle, never improvise."""


def _load_script(filename: str, module_name: str):
    """Import ``scripts/<filename>`` by path, cwd-independent (S01 pattern)."""
    script = Path(__file__).resolve().parent / filename
    spec = importlib.util.spec_from_file_location(module_name, script)
    if spec is None or spec.loader is None:  # pragma: no cover - import guard
        raise RuntimeError(f"cannot load {filename} at {script}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def load_apply_module():
    """The M059 engine: mirror ceremony, object engine and post-flight."""
    return _load_script("m059_rewrite_apply.py", "m060_m059_apply")


def load_dry_run_module():
    """``measure_surfaces`` and the shared inventory grammar."""
    return load_apply_module().load_dry_run_module()


def load_backup_module():
    return load_apply_module().load_backup_module()


def load_scanner():
    return load_apply_module().load_scanner()


# --------------------------------------------------------------- the M060 map


@dataclass(frozen=True)
class M060InventoryIds:
    """The committed in-scope id lists; blobs may legitimately be empty."""

    blobs: tuple[str, ...]
    commits: tuple[str, ...]
    declared_blobs: int
    declared_commits: int


def parse_m060_inventory_ids(text: str) -> M060InventoryIds:
    """Read the id lists with the M060 shape contract: empty blobs allowed.

    Same headline-plus-fenced-block grammar as the M059 parser; the difference
    is exactly one promise: a zero-blob headline over an empty block is an
    honest baseline, not a truncated contract.
    """
    dry = load_dry_run_module()
    blob_marker = _INVENTORY_BLOBS_RE.search(text)
    commit_marker = _INVENTORY_COMMITS_RE.search(text)
    if blob_marker is None:
        raise dry.DocumentError("inventory does not declare 'The N in-scope blob ids:'")
    if commit_marker is None:
        raise dry.DocumentError(
            "inventory does not declare 'The N in-scope commit ids:'"
        )
    declared_blobs = int(blob_marker.group(1))
    declared_commits = int(commit_marker.group(1))
    blob_block = dry._fenced_block_after(
        text, blob_marker.group(0), "inventory blob ids"
    )
    commit_block = dry._fenced_block_after(
        text, commit_marker.group(0), "inventory commit ids"
    )

    def _ids(block: str, what: str) -> tuple[str, ...]:
        seen: list[str] = []
        for token in block.split():
            if not _ID_TOKEN_RE.match(token):
                raise dry.DocumentError(f"{what}: malformed id {token!r}")
            if token in seen:
                raise dry.DocumentError(f"{what}: duplicate id {token}")
            seen.append(token)
        return tuple(seen)

    blobs = _ids(blob_block, "inventory blob ids")
    commits = _ids(commit_block, "inventory commit ids")
    if len(blobs) != declared_blobs:
        raise dry.DocumentError(
            f"inventory blob headline says {declared_blobs} but the block lists "
            f"{len(blobs)}"
        )
    if len(commits) != declared_commits:
        raise dry.DocumentError(
            f"inventory commit headline says {declared_commits} but the block "
            f"lists {len(commits)}"
        )
    return M060InventoryIds(blobs, commits, declared_blobs, declared_commits)


def check_message_only_map(
    root, watchlist_path: Path, inventory_text: str, scope_text: str
):
    """The M060 gate-2 equivalent: measure live, compare, name-free.

    Returns ``(measurement, failures, inventory_ids)`` where the failures list
    is empty exactly when the live surface equals the committed contract.
    """
    dry = load_dry_run_module()
    scanner = load_scanner()
    parsed = scanner.load_watchlist(watchlist_path)
    if parsed is None or parsed.is_empty:
        # The scanner's own skip convention; the caller reports it loudly.
        return None, [], None
    measurement = dry.measure_surfaces(root, parsed, scanner)
    try:
        inventory_ids = parse_m060_inventory_ids(inventory_text)
        counts = dry.parse_inventory_counts(inventory_text)
    except ValueError as exc:
        # `DocumentError` derives from ValueError, not RuntimeError: a
        # malformed contract is a map failure the operator reads, never a
        # traceback; the gate stops before any mutation either way.
        return measurement, [f"map: {exc}"], None
    failures: list[str] = []

    # The pass is message-only: any live blob surface is a hard stop, whether
    # the inventory still knows about it or not.
    if measurement.history_hits or measurement.history_blobs:
        failures.append(
            f"blob surface is {measurement.history_hits} hit(s) across "
            f"{len(measurement.history_blobs)} blob(s); the pass is message-only"
        )
    if measurement.all_object_hits:
        failures.append(
            f"all-objects sweep reports {measurement.all_object_hits} hit(s); "
            "unreachable residues are never rewritten blind"
        )
    if set(inventory_ids.blobs) != set(measurement.history_blobs):
        failures.append("inventory blob ids do not equal the live blob-hit set")
    if set(inventory_ids.commits) != set(measurement.message_commits):
        failures.append("inventory commit ids do not equal the live message-hit set")
    if counts.history_hits or counts.history_sources:
        failures.append("inventory still declares a blob surface; refresh it first")
    if counts.all_object_hits or counts.all_object_sources:
        failures.append("inventory table still declares an all-objects blob count")
    if counts.message_hits != measurement.message_hits or counts.message_sources != len(
        measurement.message_commits
    ):
        failures.append(
            "inventory table counts do not equal the measured message surface"
        )
    if ANCHOR_ABSENT_MARKER not in scope_text:
        failures.append("scope does not declare that the anchor is retired")
    if MESSAGE_ONLY_MARKER not in scope_text:
        failures.append("scope does not declare the message-only contract")
    return measurement, failures, inventory_ids


# ------------------------------------------------- local M060 object rewriting


def rewrite_message_m060(text: str, watchlist, scanner) -> str:
    """Scrub a commit message and append this pass's trailer exactly once.

    Mirrors the M059 trailer semantics with the M060 label; a re-scan after
    the append fails closed, because a trailer that trips the watchlist is a
    configuration error, not a silent leak.
    """
    apply_mod = load_apply_module()
    scrubbed = apply_mod.scrub_text(text, watchlist, scanner)
    if M060_TRAILER not in scrubbed.split("\n"):
        stripped = scrubbed.rstrip("\n")
        scrubbed = (stripped + "\n\n" if stripped else "") + M060_TRAILER + "\n"
    if scanner.scan_text(scrubbed, watchlist):
        raise apply_mod.ScrubError(
            "a message still carries a watchlist hit after the trailer"
        )
    return scrubbed


def rewrite_commit_object_m060(
    raw: bytes, new_tree: str, parent_map: dict[str, str], watchlist, scanner
) -> bytes:
    """Rebuild one raw commit with the M060 trailer (M059 engine shape).

    The header surgery is the M059 engine's: tree/parents remapped, author and
    committer idents verbatim, ``gpgsig``/``mergetag`` dropped, ``encoding``
    dropped only when the message changed.
    """
    apply_mod = load_apply_module()
    lines, message = apply_mod._header_lines(raw)
    new_message = rewrite_message_m060(
        message.decode("utf-8", "replace"), watchlist, scanner
    ).encode("utf-8")
    message_changed = new_message != message

    out: list[bytes] = []
    skip_continuation = False
    for line in lines:
        if skip_continuation and line.startswith(b" "):
            continue
        skip_continuation = False
        if line.startswith(b"tree "):
            out.append(b"tree " + new_tree.encode("ascii"))
            continue
        if line.startswith(b"parent "):
            old_parent = line[len(b"parent ") :].decode("ascii", "replace").strip()
            out.append(
                b"parent " + parent_map.get(old_parent, old_parent).encode("ascii")
            )
            continue
        if line.startswith(b"gpgsig") or line.startswith(b"mergetag"):
            skip_continuation = True
            continue
        if line.startswith(b"encoding ") and message_changed:
            continue
        out.append(line)
    if not out or not out[0].startswith(b"tree "):
        raise StopCondition("a commit object does not start with a tree header")
    return b"\n".join(out) + b"\n\n" + new_message


def _rewrite_mirror_m060(
    root: Path, mirror_path: Path, preflight, watchlist, scanner, report
) -> None:
    """The D009 mirror ceremony, reusing the shared primitives.

    Identical to the M059 mirror pass except for the trailer-bearing commit
    rewrite; the blob stage stays content-driven, so a clean tree maps to
    itself and the pass stays message-only by construction.
    """
    apply_mod = load_apply_module()
    clone = apply_mod.run_git(
        mirror_path.parent,
        "clone",
        "--mirror",
        "--quiet",
        str(root),
        str(mirror_path),
    )
    if clone.returncode != 0:
        raise StopCondition(
            f"git clone --mirror failed: {apply_mod._tail(clone.stderr)}"
        )

    mirror_refs = apply_mod.read_refs(mirror_path)
    if mirror_refs != preflight.refs:
        raise StopCondition(
            "the mirror ref map differs from the live ref map; refusing to rewrite"
        )
    order = apply_mod.rev_list_all(mirror_path, reverse_topo=True)
    if set(order) != set(preflight.commits):
        raise StopCondition(
            "the mirror does not reach the same commit set as the checkout; "
            "refusing to rewrite (a detached or unreferenced tip would survive)"
        )
    report.mirrored_commits_match = True

    # Pass 1: enumerate every commit tree and reachable blob.
    trees: dict[str, str] = {}
    rewriter = apply_mod.TreeRewriter(mirror_path, watchlist, scanner)
    for sha in order:
        tree_sha = apply_mod._commit_tree(
            apply_mod.read_object(mirror_path, "commit", sha)
        )
        trees[sha] = tree_sha
        rewriter.collect(tree_sha)

    # Pass 2: the blob stage stays; on a clean tree it is a no-op by content,
    # and a dirty tree would have been stopped at pre-flight anyway.
    rewriter.rewrite_blobs(
        apply_mod.read_text_blobs(mirror_path, rewriter.blob_shas, scanner)
    )
    report.blobs_rewritten = rewriter.blobs_rewritten

    # Pass 3: rebuild commits oldest-first so every parent is mapped.
    commit_map: dict[str, str] = {}
    for sha in order:
        raw = apply_mod.read_object(mirror_path, "commit", sha)
        new_tree = rewriter.rebuild(trees[sha])
        new_raw = rewrite_commit_object_m060(
            raw, new_tree, commit_map, watchlist, scanner
        )
        new_sha = apply_mod.write_object(mirror_path, "commit", new_raw)
        commit_map[sha] = new_sha
        if new_sha != sha:
            report.commits_rewritten += 1
    report.trees_rewritten = rewriter.trees_rewritten

    new_refs, tags_recreated = apply_mod.rewrite_ref_targets(
        mirror_path,
        mirror_refs,
        commit_map,
        rewriter.tree_map,
        rewriter.blob_map,
        watchlist,
        scanner,
    )
    report.tags_recreated = tags_recreated

    # Every ref the pre-flight requires must survive with a mapped target: a
    # rewrite that abandons a ref loses its line irrecoverably from here.
    missing = set(DEFAULT_REQUIRED_REFS) - set(new_refs)
    if missing:
        raise StopCondition(
            "the rewrite would abandon required ref(s): " + ", ".join(sorted(missing))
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

    apply_mod.run_postflight(root, Path(scanner.__file__).resolve(), preflight, report)


# ------------------------------------------------------------------ pre-flight


@dataclass
class M060Preflight:
    """Everything the read-only gate learned; ``failures`` empty means green.

    ``anchor`` and ``in_scope_blobs`` exist for structural compatibility with
    the shared post-flight guard: at the M060 baseline both are empty by
    contract, which the guard itself treats as "nothing to re-check".
    """

    repo: Path
    bundle: Path
    watchlist_path: Path
    inventory_path: Path
    scope_path: Path
    skipped: bool = False
    backup_ok: bool = False
    anchor: str = ""
    in_scope_blobs: dict = field(default_factory=dict)
    watchlist_unigrams: int = 0
    watchlist_bigrams: int = 0
    refs: dict = field(default_factory=dict)
    commits: frozenset = frozenset()
    message_commits: frozenset = frozenset()
    blob_hits: int = 0
    assertions: list = field(default_factory=list)
    failures: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures


def run_m060_preflight(
    repo: Path | str = ".",
    watchlist: Path | str = DEFAULT_WATCHLIST,
    inventory: Path | str = DEFAULT_INVENTORY,
    scope: Path | str = DEFAULT_SCOPE,
    bundle: Path | str = DEFAULT_BUNDLE,
    required_refs: tuple[str, ...] = DEFAULT_REQUIRED_REFS,
) -> M060Preflight:
    """Re-prove the gates read-only: bundle, assertions, message-only map."""
    apply_mod = load_apply_module()
    root = apply_mod.repo_root(repo)
    report = M060Preflight(
        repo=root,
        bundle=apply_mod._resolve(root, bundle),
        watchlist_path=apply_mod._resolve(root, watchlist),
        inventory_path=apply_mod._resolve(root, inventory),
        scope_path=apply_mod._resolve(root, scope),
    )

    backup_mod = load_backup_module()
    try:
        backup = backup_mod.run_backup(
            root, report.bundle, verify_only=True, required_refs=tuple(required_refs)
        )
    except backup_mod.UsageError as exc:
        raise UsageError(str(exc)) from exc
    except RuntimeError as exc:
        report.failures.append(f"bundle: {exc}")
    else:
        if backup is not None:
            report.backup_ok = backup.ok
            if backup is not None and getattr(backup, "failures", None):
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

    measurement, map_failures, _ids = check_message_only_map(
        root,
        report.watchlist_path,
        report.inventory_path.read_text(encoding="utf-8"),
        report.scope_path.read_text(encoding="utf-8"),
    )
    report.failures.extend(f"map: {problem}" for problem in map_failures)
    if measurement is None:
        # The scanner's loud skip convention: an absent or empty watchlist can
        # gate on nothing, so nothing may mutate.
        report.skipped = True
        report.failures.clear()
        return report
    report.message_commits = frozenset(measurement.message_commits)
    report.blob_hits = measurement.history_hits
    parsed = load_scanner().load_watchlist(report.watchlist_path)
    report.watchlist_unigrams = len(parsed.unigrams)
    report.watchlist_bigrams = len(parsed.bigrams)
    return report


# ------------------------------------------------------------------- the pass


@dataclass
class M060ApplyReport:
    repo: Path
    mirror: Path
    preflight: M060Preflight | None = None
    skipped: bool = False
    applied: bool = False
    commits_rewritten: int = 0
    trees_rewritten: int = 0
    blobs_rewritten: int = 0
    tags_recreated: int = 0
    refs_updated: int = 0
    pre_commit_count: int = 0
    post_commit_count: int = 0
    mirrored_commits_match: bool = False
    one_way: bool = False
    history: object | None = None
    messages: object | None = None
    tree: object | None = None
    all_objects: object | None = None
    assertions: list = field(default_factory=list)
    failures: list = field(default_factory=list)
    mirror_kept: bool = False

    @property
    def ok(self) -> bool:
        return self.applied and not self.failures


def _reset_dir(path: Path) -> None:
    """Make ``path`` absent (the engine treats absent-or-empty as safe)."""
    if not path.exists():
        return
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def run_m060_apply(
    repo: Path | str = ".",
    watchlist: Path | str = DEFAULT_WATCHLIST,
    inventory: Path | str = DEFAULT_INVENTORY,
    scope: Path | str = DEFAULT_SCOPE,
    bundle: Path | str = DEFAULT_BUNDLE,
    mirror_dir: Path | str = DEFAULT_MIRROR,
    required_refs: tuple[str, ...] = DEFAULT_REQUIRED_REFS,
    keep_mirror: bool = False,
) -> M060ApplyReport:
    """Run the gated message-only pass; pre-flight first, stop before mutating."""
    apply_mod = load_apply_module()
    root = apply_mod.repo_root(repo)
    mirror_path = apply_mod._resolve(root, mirror_dir)
    preflight = run_m060_preflight(
        root,
        watchlist=watchlist,
        inventory=inventory,
        scope=scope,
        bundle=bundle,
        required_refs=required_refs,
    )
    report = M060ApplyReport(repo=root, mirror=mirror_path, preflight=preflight)
    report.pre_commit_count = len(preflight.commits)
    if preflight.skipped:
        report.skipped = True
        return report
    if not preflight.ok:
        report.failures.append("pre-flight gate is not green; rewrite not started")
        return report

    scanner = load_scanner()
    parsed = scanner.load_watchlist(preflight.watchlist_path)
    if parsed is None or parsed.is_empty:
        report.skipped = True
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

    try:
        _rewrite_mirror_m060(root, mirror_path, preflight, parsed, scanner, report)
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


def _format_preflight(report: M060Preflight) -> list[str]:
    lines = [f"{GATE}: repo {report.repo}"]
    if report.skipped:
        lines.append(f"{GATE}: result skipped-watchlist-absent")
        return lines
    lines.append(
        f"{GATE}: bundle {report.bundle} verify "
        f"{'ok' if report.backup_ok else 'FAILED'}"
    )
    lines.append(
        f"{GATE}: watchlist {report.watchlist_unigrams} uni + "
        f"{report.watchlist_bigrams} bi"
    )
    lines.append(
        f"{GATE}: map {'ok' if not any(f.startswith('map:') for f in report.failures) else 'FAILED'} "
        f"refs {len(report.refs)} commits {len(report.commits)} "
        f"message-hit commits {len(report.message_commits)} "
        f"blob hits {report.blob_hits}"
    )
    for problem in report.failures:
        lines.append(f"{GATE}: FAIL {problem}")
    lines.append(f"{GATE}: result {'ok' if report.ok else 'stop'}")
    return lines


def _bundle_map_lines(preflight: M060Preflight) -> list[str]:
    """The pre-flight's factual lines, without its verdict line."""
    lines = [
        f"{GATE}: repo {preflight.repo}",
        f"{GATE}: bundle {preflight.bundle} verify "
        f"{'ok' if preflight.backup_ok else 'FAILED'}",
        f"{GATE}: watchlist {preflight.watchlist_unigrams} uni + "
        f"{preflight.watchlist_bigrams} bi",
        f"{GATE}: refs {len(preflight.refs)} commits {len(preflight.commits)} "
        f"message-hit commits {len(preflight.message_commits)}",
    ]
    return lines


def _format_apply(report: M060ApplyReport) -> list[str]:
    lines = [f"{GATE}: repo {report.repo}"]
    if report.skipped:
        lines.append(f"{GATE}: result skipped-watchlist-absent")
        return lines
    if report.preflight is not None:
        for problem in report.preflight.failures:
            lines.append(f"{GATE}: pre-flight FAIL {problem}")
        if not report.preflight.ok:
            lines.append(f"{GATE}: result stop")
            return lines
        lines.extend(_bundle_map_lines(report.preflight))
    for problem in report.failures:
        lines.append(f"{GATE}: FAIL {problem}")
    if not report.failures and not report.applied:
        lines.append(f"{GATE}: result stop")
        return lines
    if report.applied:
        lines.append(
            f"{GATE}: applied commits-rewritten {report.commits_rewritten} "
            f"(count {report.post_commit_count}) blobs-rewritten "
            f"{report.blobs_rewritten} trees-rewritten "
            f"{report.trees_rewritten} tags-recreated "
            f"{report.tags_recreated} refs-updated {report.refs_updated}"
        )
        for name in ("history", "messages", "tree", "all_objects"):
            run = getattr(report, name)
            hits = "n/a" if run is None else str(run.hits)
            lines.append(f"{GATE}: post-flight --{name.replace('_', '-')} hits {hits}")
        lines.append(f"{GATE}: one-way {'ok' if report.one_way else 'FAILED'}")
        if report.mirror_kept:
            lines.append(f"{GATE}: mirror kept at {report.mirror} for inspection")
    lines.append(f"{GATE}: result {'ok' if report.ok else 'stop'}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "M060 gate 3: the one-way message-only INV-05 rewrite, gated and "
            "name-free, on the M059 engine's mirror ceremony."
        )
    )
    parser.add_argument("--repo", default=".", help="work tree to analyse")
    parser.add_argument(
        "--watchlist", default=DEFAULT_WATCHLIST, help="operator watchlist path"
    )
    parser.add_argument(
        "--inventory", default=DEFAULT_INVENTORY, help="committed inventory document"
    )
    parser.add_argument(
        "--scope", default=DEFAULT_SCOPE, help="committed scope document"
    )
    parser.add_argument(
        "--bundle", default=DEFAULT_BUNDLE, help="verified fresh bundle path"
    )
    parser.add_argument(
        "--mirror", default=DEFAULT_MIRROR, help="mirror clone directory"
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="run the rewrite (the operator's explicit go-ahead)",
    )
    parser.add_argument(
        "--keep-mirror",
        action="store_true",
        help="keep the scratch mirror after a green pass",
    )
    args = parser.parse_args(argv)
    try:
        if args.apply:
            report = run_m060_apply(
                args.repo,
                watchlist=args.watchlist,
                inventory=args.inventory,
                scope=args.scope,
                bundle=args.bundle,
                mirror_dir=args.mirror,
                keep_mirror=args.keep_mirror,
            )
            lines = _format_apply(report)
            code = EXIT_OK if report.ok else EXIT_STOP
        else:
            report = run_m060_preflight(
                args.repo,
                watchlist=args.watchlist,
                inventory=args.inventory,
                scope=args.scope,
                bundle=args.bundle,
            )
            lines = _format_preflight(report)
            # The M059 convention: a read-only gate that fails still exits 1,
            # so an operator who runs it without --apply sees the stop.
            code = EXIT_OK if report.ok else EXIT_STOP
    except UsageError as exc:
        print(f"{GATE}: usage error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except StopCondition as exc:
        print(f"{GATE}: stop condition; do not rewrite", file=sys.stderr)
        print(f"{GATE}: {exc}", file=sys.stderr)
        return EXIT_STOP
    except RuntimeError as exc:
        print(f"{GATE}: stop condition; do not rewrite", file=sys.stderr)
        print(f"{GATE}: {exc}", file=sys.stderr)
        return EXIT_STOP
    print("\n".join(lines))
    return code


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
