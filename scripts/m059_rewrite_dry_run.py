#!/usr/bin/env python3
"""M059 gate 2: the dry-run token map, compared against the committed inventory.

The M059 INV-05 history rewrite is one-way, so before anything mutates it must
print a *map* of what it intends to change and that map must equal the measured
baseline in ``docs/m059-purge-inventory.md``. This tool is that map, and it is
read-only: it never writes a ref, an object, the index or a file.

What it proves, in order:

1. measures the three watchlist surfaces afresh with the scanner's own
   matching rules (``scan_history`` semantics for reachable blobs,
   ``scan_messages`` for commit messages, ``scan_all_objects`` for the whole
   object database) and reports hits / distinct sources only -- never a
   matched token;
2. reads the committed in-scope id lists (40 reachable blob ids, 48 commit-message
   ids) and the measured per-surface counts out of the inventory document,
   which is the single source of truth, and asserts the live sets and counts
   equal them (any difference is a stop condition: the baseline moved);
3. asserts the all-objects blob set still equals the reachable blob set, i.e.
   zero unreachable residue (scope section 1 item 7);
4. computes every ref that moves: each ``git show-ref`` ref whose reachable
   commits intersect the in-scope commits or whose reachable objects intersect
   the in-scope blobs, and asserts the blob surface is confined to the carrier
   ref the inventory names;
5. asserts ``refs/heads/milestone/M074`` and
   ``refs/heads/pre-history-rewrite-backup`` are both in the moves set -- the
   scope's "any section-1 ref the map does not move is a stop condition";
6. resolves the confirmed full-name blob (scope section 1 item 4) through
   ``git log --all --find-object`` and proves it resolves to exactly the two
   commits the scope names: the one that adds it and the one that replaces it.

Output is name-free by construction: counts, object ids and ref names only. The
only real identifiers the tool touches are the operator watchlist (needed to
measure) and, for gate 3, the operator review export (never read here).

Import discipline: ``scripts/scan_personal_data.py`` is loaded by path (the
``history_name_census.py`` pattern), and the matching itself is delegated to
its ``scan_text`` / ``_iter_blobs_from_batch`` / ``_iter_commit_messages`` so
the dry-run cannot drift from the gate that will judge the rewrite. Git
plumbing is local (``git -C <repo>``) so a caller may point at another
checkout without changing directory and every call carries a timeout.

The analysis functions (``parse_inventory_ids``, ``measure_surfaces``,
``refs_that_move``, ``find_object_commits``, ``resolve_anchor``) are the module
surface S02's apply tool reuses; this file is the dry-run half only.

Exit codes: ``0`` = map green (or a loud watchlist-absent skip, the scanner's
own convention), ``1`` = mismatch/stop condition or a git failure, ``2`` =
usage error (not a git work tree, unreadable document path).
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

GATE = "m059-dry-run"
DEFAULT_INVENTORY = "docs/m059-purge-inventory.md"
DEFAULT_SCOPE = "docs/m059-purge-scope.md"
DEFAULT_WATCHLIST = ".gsd/personal_data_watchlist.txt"

EXIT_OK = 0
EXIT_MISMATCH = 1
EXIT_USAGE = 2

# Every subprocess is bounded so a wedged git fails the gate loudly instead of
# hanging the operator's terminal. The 269 MiB all-objects sweep is the slow
# case and it still finishes in tens of seconds.
GIT_TIMEOUT_SECONDS = 1800

SHA12_RE = re.compile(r"^[0-9a-f]{12}$")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")

# The two refs scope section 1 says the rewrite must move: the carrier of every
# in-scope blob (items 2 and 5) and the operator backup ref, which is in scope
# through the message surface (item 6).
BLOB_CARRIER_REF = "refs/heads/milestone/M074"
REQUIRED_MOVING_REFS = (
    BLOB_CARRIER_REF,
    "refs/heads/pre-history-rewrite-backup",
)

# Scope section 1 item 4 names the anchor; the inventory's section-1 markers
# name the two id lists. Both documents are the committed contract.
_SCOPE_ANCHOR_RE = re.compile(r"confirmed full-name blob `([0-9a-f]{12})`")
_SCOPE_ADDED_RE = re.compile(r"added by\s+`([0-9a-f]{40})`")
_SCOPE_REPLACED_RE = re.compile(r"replaced by\s+`([0-9a-f]{40})`")
_INVENTORY_BLOBS_RE = re.compile(r"The (\d+) in-scope blob ids:")
_INVENTORY_COMMITS_RE = re.compile(r"The (\d+) in-scope commit ids:")
_HISTORY_ROW_RE = re.compile(r"\|\s*`--history`[^|]*\|\s*(\d+)\s*\|\s*(\d+)\s+blobs?\b")
_MESSAGES_ROW_RE = re.compile(r"\|\s*`--messages`[^|]*\|\s*(\d+)\s*\|\s*(\d+)\s+commits?\b")
_ALL_OBJECTS_ROW_RE = re.compile(r"\|\s*`--all-objects`[^|]*\|\s*(\d+)\s*\|\s*(\d+)\s+blobs?\b")


class UsageError(RuntimeError):
    """Caller error: not a work tree, or a document path that cannot be read."""


class DocumentError(ValueError):
    """A committed contract document is malformed: the map cannot be compared."""


# ------------------------------------------------------------------ git plumbing


@dataclass(frozen=True)
class GitResult:
    """One text-mode ``git`` invocation, captured for failure messages."""

    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class GitBytesResult:
    """One byte-mode ``git`` invocation (blob and message payloads)."""

    args: tuple[str, ...]
    returncode: int
    stdout: bytes
    stderr: str


def _command(repo: Path | str, args: tuple[str, ...]) -> list[str]:
    # ``--no-optional-locks`` keeps the tool read-only over the index.
    return ["git", "--no-optional-locks", "-C", str(repo), *args]


def run_git(
    repo: Path | str, *args: str, timeout: int | None = None
) -> GitResult:
    """Run one text-mode git command; timeouts and a missing git raise."""
    limit = GIT_TIMEOUT_SECONDS if timeout is None else timeout
    try:
        proc = subprocess.run(
            _command(repo, args), capture_output=True, text=True, timeout=limit
        )
    except FileNotFoundError as exc:  # pragma: no cover - environment guard
        raise RuntimeError("git executable not found on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"git {' '.join(args)} timed out after {limit}s") from exc
    return GitResult(args, proc.returncode, proc.stdout, proc.stderr)


def run_git_bytes(
    repo: Path | str,
    *args: str,
    input_bytes: bytes | None = None,
    timeout: int | None = None,
) -> GitBytesResult:
    """Run one byte-mode git command (blob bodies, raw commit messages)."""
    limit = GIT_TIMEOUT_SECONDS if timeout is None else timeout
    try:
        proc = subprocess.run(
            _command(repo, args),
            input=input_bytes,
            capture_output=True,
            timeout=limit,
        )
    except FileNotFoundError as exc:  # pragma: no cover - environment guard
        raise RuntimeError("git executable not found on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"git {' '.join(args)} timed out after {limit}s") from exc
    return GitBytesResult(
        args, proc.returncode, proc.stdout, proc.stderr.decode("utf-8", "replace")
    )


def _tail(text: str, limit: int = 400) -> str:
    text = " ".join(text.split())
    return text[-limit:] if len(text) > limit else text


def repo_root(repo: Path | str) -> Path:
    """Resolve the work-tree root, or raise ``UsageError`` when there is none."""
    result = run_git(repo, "rev-parse", "--show-toplevel")
    if result.returncode != 0:
        detail = _tail(result.stderr) or _tail(result.stdout)
        raise UsageError(f"not a git work tree: {repo} ({detail})")
    return Path(result.stdout.strip()).resolve()


def read_refs(repo: Path | str) -> dict[str, str]:
    """Every ref from ``git show-ref`` as ``{refname: objectname}``.

    ``show-ref`` exits 1 with empty stdout in a repository that has no refs;
    that is an empty map, not a failure. Anything else is a real git error.
    """
    result = run_git(repo, "show-ref")
    if result.returncode != 0:
        if result.returncode == 1 and not result.stdout.strip():
            return {}
        raise RuntimeError(f"git show-ref failed: {_tail(result.stderr)}")
    refs: dict[str, str] = {}
    for raw in result.stdout.splitlines():
        objectname, _, refname = raw.strip().partition(" ")
        if objectname and refname:
            refs[refname] = objectname
    return refs


def reachable_objects(repo: Path | str, refname: str) -> set[str]:
    """Every object sha reachable from one ref (commits, trees, blobs)."""
    result = run_git(repo, "rev-list", "--objects", refname)
    if result.returncode != 0:
        raise RuntimeError(
            f"git rev-list --objects {refname} failed: {_tail(result.stderr)}"
        )
    return {
        line.split(" ", 1)[0]
        for line in result.stdout.splitlines()
        if line.strip()
    }


# ------------------------------------------------------- committed documents


@dataclass(frozen=True)
class InventoryIds:
    """The inventory's committed in-scope id lists (12-hex, sorted, unique)."""

    blobs: tuple[str, ...]
    commits: tuple[str, ...]
    declared_blobs: int
    declared_commits: int


@dataclass(frozen=True)
class InventoryCounts:
    """The inventory's measured per-surface hit / source counts."""

    history_hits: int
    history_sources: int
    message_hits: int
    message_sources: int
    all_object_hits: int
    all_object_sources: int


@dataclass(frozen=True)
class Anchor:
    """The confirmed full-name blob and the two commits the scope names for it."""

    blob: str  # 12-hex
    added: str  # 40-hex
    replaced: str  # 40-hex


def _fenced_block_after(text: str, marker: str, what: str) -> str:
    """The first fenced block that follows ``marker`` (fails loudly otherwise)."""
    index = text.find(marker)
    if index < 0:
        raise DocumentError(f"{what} marker not found: {marker!r}")
    open_at = text.find("```", index + len(marker))
    if open_at < 0:
        raise DocumentError(f"{what}: no fenced id block follows the marker")
    body_start = open_at + 3
    close_at = text.find("```", body_start)
    if close_at < 0:
        raise DocumentError(f"{what}: unterminated fenced id block")
    return text[body_start:close_at]


def _ids_from_block(block: str, what: str) -> tuple[str, ...]:
    """Parse one fenced block into sorted unique 12-hex ids (strict)."""
    tokens = block.split()
    if not tokens:
        raise DocumentError(f"{what}: the fenced id block is empty")
    for token in tokens:
        if not SHA12_RE.match(token):
            raise DocumentError(f"{what}: not a 12-hex object id: {token!r}")
    if len(tokens) != len(set(tokens)):
        raise DocumentError(f"{what}: the committed id list repeats an object id")
    return tuple(sorted(tokens))


def parse_inventory_ids(text: str) -> InventoryIds:
    """Read the 40 blob ids and 48 commit ids from ``m059-purge-inventory.md``.

    The headline declares the count and the fenced block carries the ids; a
    disagreement between the two, a malformed token or a duplicate is a
    malformed contract, never a silent truncation.
    """
    blob_marker = _INVENTORY_BLOBS_RE.search(text)
    commit_marker = _INVENTORY_COMMITS_RE.search(text)
    if blob_marker is None:
        raise DocumentError("inventory does not declare 'The N in-scope blob ids:'")
    if commit_marker is None:
        raise DocumentError("inventory does not declare 'The N in-scope commit ids:'")

    declared_blobs = int(blob_marker.group(1))
    declared_commits = int(commit_marker.group(1))
    blobs = _ids_from_block(
        _fenced_block_after(
            text, blob_marker.group(0), "inventory blob ids"
        ),
        "inventory blob ids",
    )
    commits = _ids_from_block(
        _fenced_block_after(
            text, commit_marker.group(0), "inventory commit ids"
        ),
        "inventory commit ids",
    )
    if len(blobs) != declared_blobs:
        raise DocumentError(
            f"inventory blob headline says {declared_blobs} but the block lists "
            f"{len(blobs)}"
        )
    if len(commits) != declared_commits:
        raise DocumentError(
            f"inventory commit headline says {declared_commits} but the block "
            f"lists {len(commits)}"
        )
    return InventoryIds(blobs, commits, declared_blobs, declared_commits)


def parse_inventory_counts(text: str) -> InventoryCounts:
    """Read the measured counts of the three watchlist surfaces from the table."""
    history = _HISTORY_ROW_RE.search(text)
    messages = _MESSAGES_ROW_RE.search(text)
    all_objects = _ALL_OBJECTS_ROW_RE.search(text)
    if history is None:
        raise DocumentError("inventory table has no --history row")
    if messages is None:
        raise DocumentError("inventory table has no --messages row")
    if all_objects is None:
        raise DocumentError("inventory table has no --all-objects row")
    return InventoryCounts(
        history_hits=int(history.group(1)),
        history_sources=int(history.group(2)),
        message_hits=int(messages.group(1)),
        message_sources=int(messages.group(2)),
        all_object_hits=int(all_objects.group(1)),
        all_object_sources=int(all_objects.group(2)),
    )


def parse_scope_anchor(text: str) -> Anchor:
    """Read the confirmed blob and its add/replace commits from the scope doc."""
    blob = _SCOPE_ANCHOR_RE.search(text)
    added = _SCOPE_ADDED_RE.search(text)
    replaced = _SCOPE_REPLACED_RE.search(text)
    if blob is None:
        raise DocumentError("scope does not name a backticked confirmed blob id")
    if added is None:
        raise DocumentError("scope does not name the commit that 'added by' the blob")
    if replaced is None:
        raise DocumentError(
            "scope does not name the commit that 'replaced by' the blob"
        )
    return Anchor(blob.group(1), added.group(1), replaced.group(1))


# ------------------------------------------------------------------ measurement


@dataclass(frozen=True)
class SurfaceMeasurement:
    """A fresh, name-free measurement of the three watchlist surfaces."""

    history_hits: int
    history_blobs: tuple[str, ...]
    message_hits: int
    message_commits: tuple[str, ...]
    all_object_hits: int
    all_object_blobs: tuple[str, ...]

    @property
    def unreachable_residue(self) -> tuple[str, ...]:
        """Blobs in the object database that no ref reaches (scope item 7)."""
        return tuple(sorted(set(self.all_object_blobs) - set(self.history_blobs)))


def load_scanner(path: Path | None = None):
    """Load ``scripts/scan_personal_data.py`` by path (cwd-independent)."""
    script = path or (Path(__file__).resolve().parent / "scan_personal_data.py")
    spec = importlib.util.spec_from_file_location(
        "m059_dry_run_scan_personal_data", script
    )
    if spec is None or spec.loader is None:  # pragma: no cover - import guard
        raise RuntimeError(f"cannot load the INV-05 scanner at {script}")
    module = importlib.util.module_from_spec(spec)
    # Register before exec: dataclass resolution needs sys.modules on 3.12+.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _reachable_object_shas(repo: Path | str) -> list[str]:
    result = run_git(repo, "rev-list", "--objects", "--all")
    if result.returncode != 0:
        raise RuntimeError(f"git rev-list --objects --all failed: {_tail(result.stderr)}")
    return [
        line.split(" ", 1)[0]
        for line in result.stdout.splitlines()
        if line.strip()
    ]


def _scan_blobs(repo, watchlist, scanner, batch_args, shas) -> list:
    """Scan blobs through the scanner's own batch parser and match rules."""
    if shas is not None and not shas:
        return []
    payload = ("\n".join(shas) + "\n").encode("utf-8") if shas is not None else None
    result = run_git_bytes(repo, "cat-file", *batch_args, input_bytes=payload)
    if result.returncode != 0:
        raise RuntimeError(
            f"git cat-file {' '.join(batch_args)} failed: {_tail(result.stderr)}"
        )
    hits = []
    for sha, text in scanner._iter_blobs_from_batch(result.stdout):
        hits.extend(scanner.scan_text(text, watchlist, source=f"blob:{sha[:12]}"))
    return hits


def _scan_messages(repo, watchlist, scanner) -> list:
    """Scan reachable commit messages the way the ``--messages`` gate does."""
    result = run_git_bytes(repo, "log", "--all", "--format=%H%x00%B%x00")
    if result.returncode != 0:
        raise RuntimeError(f"git log --format failed: {_tail(result.stderr)}")
    hits = []
    for sha, message in scanner._iter_commit_messages(
        result.stdout.decode("utf-8", "replace")
    ):
        hits.extend(
            scanner.scan_text(message, watchlist, source=f"commit:{sha[:12]}")
        )
    return hits


def _sources(hits, prefix: str) -> tuple[str, ...]:
    """Distinct source ids of one label family, sorted; other labels are a bug."""
    values: set[str] = set()
    for hit in hits:
        kind, _, value = hit.source.partition(":")
        if kind != prefix or not SHA12_RE.match(value):
            raise RuntimeError(f"unexpected scanner hit label: {hit.source!r}")
        values.add(value)
    return tuple(sorted(values))


def measure_surfaces(repo, watchlist, scanner) -> SurfaceMeasurement:
    """Re-measure ``--history``, ``--messages`` and ``--all-objects`` name-free."""
    history = _scan_blobs(
        repo, watchlist, scanner, ("--batch",), _reachable_object_shas(repo)
    )
    messages = _scan_messages(repo, watchlist, scanner)
    all_objects = _scan_blobs(
        repo, watchlist, scanner, ("--batch-all-objects", "--batch"), None
    )
    return SurfaceMeasurement(
        history_hits=len(history),
        history_blobs=_sources(history, "blob"),
        message_hits=len(messages),
        message_commits=_sources(messages, "commit"),
        all_object_hits=len(all_objects),
        all_object_blobs=_sources(all_objects, "blob"),
    )


# ---------------------------------------------------------------- object ids


def resolve_object_ids(
    repo, prefixes, expected_type: str, what: str
) -> tuple[dict[str, str], list[str]]:
    """Resolve each committed 12-hex id to its full sha and check its type.

    An id that no longer resolves, resolves ambiguously, or names the wrong
    object type means the committed list and the checkout disagree; the caller
    turns the returned problems into exit code 1.
    """
    resolved: dict[str, str] = {}
    problems: list[str] = []
    for prefix in prefixes:
        result = run_git(repo, "rev-parse", "--verify", "--quiet", prefix)
        full = result.stdout.strip()
        if result.returncode != 0 or not full:
            problems.append(f"{what} id does not resolve uniquely: {prefix}")
            continue
        kind_result = run_git(repo, "cat-file", "-t", full)
        kind = kind_result.stdout.strip() if kind_result.returncode == 0 else ""
        if kind != expected_type:
            problems.append(
                f"{what} id {prefix} resolves to {kind or 'nothing'}, "
                f"expected {expected_type}"
            )
            continue
        resolved[prefix] = full
    return resolved, problems


@dataclass(frozen=True)
class RefMovement:
    """How much of the in-scope surface one ref reaches.

    ``peeled`` is the commit the ref finally names (``show-ref`` names the tag
    object for an annotated tag, while reachability is a commit question). It
    lets the carrier-confinement check recognise a ref that simply points at
    the carrier tip instead of walking the history twice.
    """

    refname: str
    objectname: str
    peeled: str
    commit_hits: int
    blob_hits: int

    @property
    def moves(self) -> bool:
        return bool(self.commit_hits or self.blob_hits)


def peeled_commit(repo, refname: str) -> str:
    """The commit a ref peels to, or an empty string when it names none."""
    result = run_git(repo, "rev-parse", "--verify", "--quiet", f"{refname}^{{commit}}")
    return result.stdout.strip() if result.returncode == 0 else ""


def is_ancestor(repo, ancestor: str, descendant: str) -> bool:
    """True when ``ancestor`` is reachable from ``descendant``."""
    if not ancestor or not descendant:
        return False
    result = run_git(repo, "merge-base", "--is-ancestor", ancestor, descendant)
    return result.returncode == 0


def refs_that_move(
    repo, blob_shas, commit_shas
) -> tuple[list[RefMovement], list[str]]:
    """Every ``show-ref`` ref whose reachable objects touch the in-scope set."""
    refs = read_refs(repo)
    blob_set = set(blob_shas)
    commit_set = set(commit_shas)
    movements: list[RefMovement] = []
    failures: list[str] = []
    for refname, objectname in sorted(refs.items()):
        peeled = peeled_commit(repo, refname)
        try:
            objects = reachable_objects(repo, refname)
        except RuntimeError as exc:
            failures.append(f"cannot walk {refname}: {exc}")
            movements.append(RefMovement(refname, objectname, peeled, 0, 0))
            continue
        movements.append(
            RefMovement(
                refname=refname,
                objectname=objectname,
                peeled=peeled,
                commit_hits=len(objects & commit_set),
                blob_hits=len(objects & blob_set),
            )
        )
    return movements, failures


@dataclass(frozen=True)
class ObjectCommit:
    """One commit that touches the anchor blob, with its add/remove role."""

    commit: str
    role: str  # "add", "remove" or "other"


@dataclass(frozen=True)
class AnchorResolution:
    """The confirmed blob, its full sha and the commits ``--find-object`` found."""

    blob_prefix: str
    blob: str
    commits: tuple[ObjectCommit, ...]

    @property
    def added(self) -> str | None:
        return next((c.commit for c in self.commits if c.role == "add"), None)

    @property
    def removed(self) -> str | None:
        return next((c.commit for c in self.commits if c.role == "remove"), None)


def find_object_commits(repo, object_sha: str) -> list[str]:
    """Commits ``git log --all --find-object`` reports for one object.

    ``--no-renames`` keeps git from warning about the rename limit on a large
    checkout; the object id is compared directly, so rename detection cannot
    change the answer and its absence keeps stdout/stderr clean.
    """
    result = run_git(
        repo,
        "log",
        "--all",
        "--no-renames",
        "--format=%H",
        f"--find-object={object_sha}",
    )
    if result.returncode != 0:
        raise RuntimeError(f"git log --find-object failed: {_tail(result.stderr)}")
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def blob_in_tree(repo, commit: str, blob_sha: str) -> bool:
    """True when the commit's tree carries the blob object."""
    result = run_git(repo, "ls-tree", "-r", commit)
    if result.returncode != 0:
        raise RuntimeError(f"git ls-tree {commit[:12]} failed: {_tail(result.stderr)}")
    for line in result.stdout.splitlines():
        meta, _, _path = line.partition("\t")
        fields = meta.split()
        if len(fields) == 3 and fields[2] == blob_sha:
            return True
    return False


def commit_parents(repo, commit: str) -> list[str]:
    """Parent shas of one commit (empty for a root commit)."""
    result = run_git(repo, "rev-list", "--parents", "-n", "1", commit)
    if result.returncode != 0:
        raise RuntimeError(
            f"git rev-list --parents {commit[:12]} failed: {_tail(result.stderr)}"
        )
    fields = result.stdout.split()
    return fields[1:]


def classify_object_commits(repo, blob_sha: str, commits) -> tuple[ObjectCommit, ...]:
    """Label each commit as the blob's add, its removal, or something else."""
    classified: list[ObjectCommit] = []
    for commit in commits:
        present = blob_in_tree(repo, commit, blob_sha)
        parent_present = [
            blob_in_tree(repo, parent, blob_sha) for parent in commit_parents(repo, commit)
        ]
        if present and not any(parent_present):
            role = "add"
        elif not present and any(parent_present):
            role = "remove"
        else:
            role = "other"
        classified.append(ObjectCommit(commit, role))
    return tuple(classified)


def resolve_anchor(repo, anchor: Anchor) -> AnchorResolution:
    """Resolve the confirmed blob and classify every commit that touches it."""
    result = run_git(repo, "rev-parse", "--verify", "--quiet", anchor.blob)
    full = result.stdout.strip()
    if result.returncode != 0 or not full:
        raise DocumentError(f"confirmed blob id does not resolve: {anchor.blob}")
    kind_result = run_git(repo, "cat-file", "-t", full)
    kind = kind_result.stdout.strip() if kind_result.returncode == 0 else ""
    if kind != "blob":
        raise DocumentError(
            f"confirmed blob {anchor.blob} resolves to {kind or 'nothing'}, "
            "expected a blob"
        )
    return AnchorResolution(
        blob_prefix=anchor.blob,
        blob=full,
        commits=classify_object_commits(repo, full, find_object_commits(repo, full)),
    )


# ------------------------------------------------------------------- the gate


def _resolve(repo_root_path: Path, target: Path | str) -> Path:
    """Resolve a CLI path against the work-tree root."""
    path = Path(target).expanduser()
    return path if path.is_absolute() else repo_root_path / path


def _read_document(path: Path, what: str) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise UsageError(f"cannot read the {what} document {path}: {exc}") from exc
    if not text.strip():
        raise UsageError(f"the {what} document {path} is empty")
    return text


def compare_id_sets(committed, live, what: str) -> list[str]:
    """Describe every difference between the committed and live id sets."""
    problems: list[str] = []
    for sha in sorted(set(committed) - set(live)):
        problems.append(f"{what} id recorded in the inventory is not a live hit: {sha}")
    for sha in sorted(set(live) - set(committed)):
        problems.append(f"{what} id in the live scan is missing from the inventory: {sha}")
    return problems


@dataclass
class DryRunReport:
    """Everything the map learned; ``failures`` empty means the gate is green."""

    repo: Path
    inventory_path: Path
    scope_path: Path
    watchlist_path: Path
    skipped: bool = False
    watchlist_unigrams: int = 0
    watchlist_bigrams: int = 0
    inventory: InventoryIds | None = None
    counts: InventoryCounts | None = None
    anchor: Anchor | None = None
    measurement: SurfaceMeasurement | None = None
    resolved_blobs: dict[str, str] = field(default_factory=dict)
    resolved_commits: dict[str, str] = field(default_factory=dict)
    blob_ids_match: bool = False
    commit_ids_match: bool = False
    history_counts_match: bool = False
    message_counts_match: bool = False
    all_object_counts_match: bool = False
    refs_total: int = 0
    movements: list[RefMovement] = field(default_factory=list)
    anchor_resolution: AnchorResolution | None = None
    failures: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures

    def movement(self, refname: str) -> RefMovement | None:
        return next((m for m in self.movements if m.refname == refname), None)


def run_dry_run(
    repo: Path | str = ".",
    watchlist: Path | str = DEFAULT_WATCHLIST,
    inventory: Path | str = DEFAULT_INVENTORY,
    scope: Path | str = DEFAULT_SCOPE,
    scanner=None,
) -> DryRunReport:
    """Build the dry-run map and compare it with the committed contract.

    Raises ``UsageError`` for caller mistakes (not a work tree, unreadable
    document). Every measurement or comparison problem is recorded in
    ``report.failures`` so the caller can return exit code 1.
    """
    root = repo_root(repo)
    report = DryRunReport(
        repo=root,
        inventory_path=_resolve(root, inventory),
        scope_path=_resolve(root, scope),
        watchlist_path=_resolve(root, watchlist),
    )

    inventory_text = _read_document(report.inventory_path, "inventory")
    scope_text = _read_document(report.scope_path, "scope")

    scanner_module = scanner or load_scanner()
    parsed_watchlist = scanner_module.load_watchlist(report.watchlist_path)
    if parsed_watchlist is None or parsed_watchlist.is_empty:
        report.skipped = True
        return report
    report.watchlist_unigrams = len(parsed_watchlist.unigrams)
    report.watchlist_bigrams = len(parsed_watchlist.bigrams)

    try:
        report.inventory = parse_inventory_ids(inventory_text)
        report.counts = parse_inventory_counts(inventory_text)
        report.anchor = parse_scope_anchor(scope_text)
    except DocumentError as exc:
        report.failures.append(str(exc))
        return report

    try:
        report.measurement = measure_surfaces(
            root, parsed_watchlist, scanner_module
        )
    except RuntimeError as exc:
        report.failures.append(f"measurement failed: {exc}")
        return report

    measurement = report.measurement
    counts = report.counts
    if report.inventory is None or measurement is None or counts is None:
        return report

    report.blob_ids_match = set(report.inventory.blobs) == set(measurement.history_blobs)
    report.commit_ids_match = set(report.inventory.commits) == set(
        measurement.message_commits
    )
    report.failures.extend(
        compare_id_sets(
            report.inventory.blobs, measurement.history_blobs, "reachable blob"
        )
    )
    report.failures.extend(
        compare_id_sets(
            report.inventory.commits, measurement.message_commits, "commit-message"
        )
    )

    report.history_counts_match = (
        measurement.history_hits == counts.history_hits
        and len(measurement.history_blobs) == counts.history_sources
    )
    report.message_counts_match = (
        measurement.message_hits == counts.message_hits
        and len(measurement.message_commits) == counts.message_sources
    )
    report.all_object_counts_match = (
        measurement.all_object_hits == counts.all_object_hits
        and len(measurement.all_object_blobs) == counts.all_object_sources
    )
    if not report.history_counts_match:
        report.failures.append(
            f"--history measured {measurement.history_hits} hits / "
            f"{len(measurement.history_blobs)} blobs; inventory records "
            f"{counts.history_hits} / {counts.history_sources}"
        )
    if not report.message_counts_match:
        report.failures.append(
            f"--messages measured {measurement.message_hits} hits / "
            f"{len(measurement.message_commits)} commits; inventory records "
            f"{counts.message_hits} / {counts.message_sources}"
        )
    if not report.all_object_counts_match:
        report.failures.append(
            f"--all-objects measured {measurement.all_object_hits} hits / "
            f"{len(measurement.all_object_blobs)} blobs; inventory records "
            f"{counts.all_object_hits} / {counts.all_object_sources}"
        )

    residue = measurement.unreachable_residue
    if residue:
        report.failures.append(
            f"unreachable residue is not empty: {len(residue)} blob(s) carry a "
            "watchlist hit but no ref reaches them (scope item 7)"
        )

    resolved_blobs, blob_problems = resolve_object_ids(
        root, report.inventory.blobs, "blob", "in-scope blob"
    )
    resolved_commits, commit_problems = resolve_object_ids(
        root, report.inventory.commits, "commit", "in-scope commit"
    )
    report.resolved_blobs = resolved_blobs
    report.resolved_commits = resolved_commits
    report.failures.extend(blob_problems)
    report.failures.extend(commit_problems)

    if (
        len(resolved_blobs) == len(report.inventory.blobs)
        and len(resolved_commits) == len(report.inventory.commits)
    ):
        try:
            movements, movement_failures = refs_that_move(
                root, resolved_blobs.values(), resolved_commits.values()
            )
        except RuntimeError as exc:
            report.failures.append(f"ref map failed: {exc}")
            movements, movement_failures = [], []
        report.movements = movements
        report.refs_total = len(movements)
        report.failures.extend(movement_failures)

    try:
        report.anchor_resolution = resolve_anchor(root, report.anchor)
    except (DocumentError, RuntimeError) as exc:
        report.failures.append(str(exc))

    _check_required_refs(report)
    _check_anchor(report)
    return report


def _check_required_refs(report: DryRunReport) -> None:
    """Scope section 1: a ref the map does not move is a stop condition."""
    if not report.movements:
        return  # the ref map already failed; one failure is enough
    for refname in REQUIRED_MOVING_REFS:
        movement = report.movement(refname)
        if movement is None:
            report.failures.append(
                f"required ref is not present in show-ref: {refname}"
            )
        elif not movement.moves:
            report.failures.append(
                f"required ref does not move under the rewrite: {refname}"
            )

    if report.inventory is None:
        return
    expected = len(report.inventory.blobs)
    carrier = report.movement(BLOB_CARRIER_REF)
    if carrier is None:
        report.failures.append(f"blob-carrier ref is not present: {BLOB_CARRIER_REF}")
        return
    if carrier.blob_hits != expected:
        report.failures.append(
            f"blob-carrier ref {BLOB_CARRIER_REF} reaches {carrier.blob_hits} of "
            f"{expected} in-scope blobs"
        )
    for movement in report.movements:
        if movement.refname == BLOB_CARRIER_REF or not movement.blob_hits:
            continue
        # A ref that simply points at the carrier tip (e.g. an annotated tag on
        # the same commit) or at one of its ancestors reaches no blob the
        # carrier's own rewrite does not already cover.
        if is_ancestor(report.repo, movement.peeled, carrier.peeled):
            continue
        report.failures.append(
            f"in-scope blobs are reachable outside {BLOB_CARRIER_REF}: "
            f"{movement.refname} reaches {movement.blob_hits}"
        )


def _check_anchor(report: DryRunReport) -> None:
    """Scope section 1 item 4: the anchor's add and replace commits must match."""
    resolution = report.anchor_resolution
    if report.anchor is None or resolution is None:
        return
    if report.inventory is not None and report.anchor.blob not in report.inventory.blobs:
        report.failures.append(
            f"confirmed blob {report.anchor.blob} is not in the inventory's "
            "in-scope blob list"
        )
    if report.measurement is not None and (
        report.anchor.blob not in report.measurement.history_blobs
    ):
        report.failures.append(
            f"confirmed blob {report.anchor.blob} is not reachable from any ref; "
            "the baseline already moved"
        )
    adds = sorted(c.commit for c in resolution.commits if c.role == "add")
    removes = sorted(c.commit for c in resolution.commits if c.role == "remove")
    others = sorted(c.commit for c in resolution.commits if c.role == "other")
    if adds != [report.anchor.added]:
        report.failures.append(
            f"confirmed blob {report.anchor.blob} is added by "
            f"{[sha[:12] for sha in adds] or 'no commit'}; the scope records "
            f"{report.anchor.added[:12]}"
        )
    if removes != [report.anchor.replaced]:
        report.failures.append(
            f"confirmed blob {report.anchor.blob} is replaced by "
            f"{[sha[:12] for sha in removes] or 'no commit'}; the scope records "
            f"{report.anchor.replaced[:12]}"
        )
    if others:
        report.failures.append(
            f"confirmed blob {report.anchor.blob} appears in unexpected "
            f"commit(s): {[sha[:12] for sha in others]}"
        )


# -------------------------------------------------------------------- output


def format_report(report: DryRunReport, list_ids: bool = True) -> list[str]:
    """Name-free summary lines: counts, ids and ref names only."""
    lines = [f"{GATE}: repo {report.repo}"]
    if report.skipped:
        lines.append(f"{GATE}: result skipped-watchlist-absent")
        return lines

    if report.inventory is not None:
        lines.append(
            f"{GATE}: inventory {report.inventory_path} "
            f"blobs {len(report.inventory.blobs)} "
            f"commits {len(report.inventory.commits)}"
        )
    lines.append(f"{GATE}: scope {report.scope_path}")
    lines.append(
        f"{GATE}: watchlist {report.watchlist_unigrams} uni + "
        f"{report.watchlist_bigrams} bi"
    )

    measurement = report.measurement
    counts = report.counts
    if measurement is not None and counts is not None:
        lines.append(
            f"{GATE}: history hits {measurement.history_hits} "
            f"blobs {len(measurement.history_blobs)} "
            f"baseline {counts.history_hits}/{counts.history_sources} "
            f"match {'yes' if report.history_counts_match else 'no'}"
        )
        lines.append(
            f"{GATE}: messages hits {measurement.message_hits} "
            f"commits {len(measurement.message_commits)} "
            f"baseline {counts.message_hits}/{counts.message_sources} "
            f"match {'yes' if report.message_counts_match else 'no'}"
        )
        lines.append(
            f"{GATE}: all-objects hits {measurement.all_object_hits} "
            f"blobs {len(measurement.all_object_blobs)} "
            f"baseline {counts.all_object_hits}/{counts.all_object_sources} "
            f"match {'yes' if report.all_object_counts_match else 'no'} "
            f"unreachable-residue {len(measurement.unreachable_residue)}"
        )
        lines.append(
            f"{GATE}: blob-ids-match {'yes' if report.blob_ids_match else 'no'} "
            f"commit-ids-match {'yes' if report.commit_ids_match else 'no'}"
        )

    if report.anchor is not None:
        resolution = report.anchor_resolution
        if resolution is None:
            lines.append(f"{GATE}: confirmed-blob {report.anchor.blob} unresolved")
        else:
            roles = " ".join(
                f"{entry.commit[:12]}={entry.role}" for entry in resolution.commits
            )
            lines.append(
                f"{GATE}: confirmed-blob {report.anchor.blob} "
                f"commits {len(resolution.commits)} ({roles or 'none'})"
            )

    if report.movements:
        moving = [m for m in report.movements if m.moves]
        lines.append(
            f"{GATE}: refs {report.refs_total} moving {len(moving)}"
        )
        for movement in moving:
            lines.append(
                f"{GATE}: ref {movement.objectname} {movement.refname} "
                f"commits {movement.commit_hits} blobs {movement.blob_hits}"
            )
        for refname in REQUIRED_MOVING_REFS:
            movement = report.movement(refname)
            if movement is None:
                lines.append(
                    f"{GATE}: required-ref {refname} present no moving no "
                    "commits 0 blobs 0"
                )
            else:
                lines.append(
                    f"{GATE}: required-ref {refname} present yes "
                    f"moving {'yes' if movement.moves else 'no'} "
                    f"commits {movement.commit_hits} blobs {movement.blob_hits}"
                )

    if list_ids and report.inventory is not None:
        for sha in report.inventory.blobs:
            lines.append(f"{GATE}: blob {sha}")
        for sha in report.inventory.commits:
            lines.append(f"{GATE}: commit {sha}")

    lines.append(f"{GATE}: result {'ok' if report.ok else 'stop'}")
    return lines


def _skip_message(report: DryRunReport) -> str:
    return (
        f"{GATE}: SKIPPED (loud): no watchlist directives at "
        f"{report.watchlist_path} -- the dry-run map needs the operator "
        "watchlist, so it cannot measure this checkout. Fresh clones are "
        "expected to be in this state; on the machine that generated the "
        "watchlist its absence is the failure signal. Exiting 0 (scanner "
        "convention)."
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "M059 gate 2: dry-run token map for the INV-05 history rewrite, "
            "compared name-free against docs/m059-purge-inventory.md."
        )
    )
    parser.add_argument("--repo", default=".", help="work tree to analyse")
    parser.add_argument(
        "--watchlist",
        default=DEFAULT_WATCHLIST,
        help=f"watchlist path, relative to --repo (default {DEFAULT_WATCHLIST})",
    )
    parser.add_argument(
        "--inventory",
        default=DEFAULT_INVENTORY,
        help=f"committed inventory, relative to --repo (default {DEFAULT_INVENTORY})",
    )
    parser.add_argument(
        "--scope",
        default=DEFAULT_SCOPE,
        help=f"committed purge scope, relative to --repo (default {DEFAULT_SCOPE})",
    )
    parser.add_argument(
        "--no-ids",
        action="store_true",
        help="omit the per-object id listing from the summary",
    )
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse already printed usage
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE

    try:
        report = run_dry_run(
            args.repo,
            watchlist=args.watchlist,
            inventory=args.inventory,
            scope=args.scope,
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

    if report.skipped:
        print(_skip_message(report), file=sys.stderr)

    for line in format_report(report, list_ids=not args.no_ids):
        print(line)
    if report.skipped:
        return EXIT_OK

    for failure in report.failures:
        print(f"{GATE}: FAIL {failure}", file=sys.stderr)
    if report.failures:
        print(f"{GATE}: stop condition; do not rewrite", file=sys.stderr)
        return EXIT_MISMATCH
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
