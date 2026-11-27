#!/usr/bin/env python3
"""M059 gate 4: post-rewrite resync, reference repair and residue record.

The M059 one-way rewrite (``scripts/m059_rewrite_apply.py``) moves every ref
and then deliberately leaves the worktrees untouched: it prints "the worktree
is unchanged; refresh the index/worktree from the rewritten HEAD at your
discretion". This tool owns that deferred step. It also re-checks the
planning-archive rebuild recipe's cited source and measures the
``--all-objects`` residue name-free.

Two modes, one exit contract:

``0`` report produced (read-only) / resync applied and every guard green
``1`` stop condition: a git plumbing failure, a worktree that cannot be
      re-seated (named), a residual hit, an assertion failure, a failed suite
``2`` usage error: bad path, not a git work tree, unusable argument

The default run is **read-only** and prints a name-free report: every worktree
(discovered through ``git worktree list --porcelain``, never a hardcoded path)
with its HEAD id and branch name or the literal ``detached``; the ref count by
family; each acceptance-surface hit count (``--tree``, ``--history``,
``--messages``, ``--all-objects``); the unreachable residue (the
``--all-objects`` hit blobs minus the ``--history`` reachable hit blobs) and its
blob ids; the recipe-resolution status; and the confirmed-full-name blob probe.
Output is name-free by construction: counts, hex object ids, ref and worktree
names only -- never a matched token, a file body, or a matched path.

``--apply`` re-runs that report, then re-seats the main checkout and every
linked worktree onto its rewritten target:

* a worktree on a live branch is re-seated with ``git checkout -f <branch>``
  (the branch ref moved underneath it, so HEAD already names the rewritten
  commit while the index/worktree still holds the old tree -- only a forced
  checkout refreshes it; verified against git 2.x);
* a detached-HEAD worktree is re-seated onto the deterministic rewritten
  successor of its current HEAD, derived by importing the apply tool's own
  per-commit rewrite (scrub + one-way trailer + memoized ``commit-tree``
  rebuild). A detached commit that cannot be mapped fails closed with a named
  report instead of being silently dropped.

After re-seating it re-runs ``--tree``/``--history``/``--messages``, asserts
``history_assertions()`` reports zero failures, runs the suite (``python -m
pytest``; ``--skip-suite`` is for synthetic fixtures), and re-measures the
``--all-objects`` residue. Any residual hit or assertion failure is exit 1.
Rollback is restoring from the S01 bundle (``scripts/m059_backup_bundle.py``),
never an automatic mutation by this tool. The tool never adds a remote, and
every gate run calls ``history_assertions()``, which enforces zero configured
remotes (R002 no-push guard).

``checkout --force`` discards uncommitted *tracked* changes in a worktree, so
the read-only report prints ``changed N path(s)`` for every worktree: the
operator confirms those are stale-index drift (the post-M001 shape is a
symmetric rewrite diff over many files) and not work in progress before
running ``--apply``. Untracked paths survive the re-seat, and nothing else is
discarded: no ref is rewritten, no remote is added, and the object database is
only added to (the derived successors for detached worktrees).

The scanner and the two earlier M059 tools are imported by path, lazily, with
``sys.modules`` registration before ``exec_module`` (MEM1286).

Invoke it as::

    python scripts/m059_resync.py                     # read-only report
    python scripts/m059_resync.py --apply             # the operator-gated pass

Every subprocess carries a timeout, and the scanner is only ever called for a
repo by briefly changing into it (the scanner's git helpers are cwd-relative),
which keeps this tool from forking a second matching procedure.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

GATE = "m059-resync"

DEFAULT_WATCHLIST = ".gsd/personal_data_watchlist.txt"
DEFAULT_BUNDLE = ".gsd/m059-pre-rewrite.bundle"
DEFAULT_RECIPE_DOC = "docs/open_tasks.md"
DEFAULT_ARCHIVE = ".gsd/phases/01-m001/planning-archive"

# The confirmed full-name blob from docs/m059-purge-scope.md. It is a tracked,
# already-disclosed name-free object id; it must be absent from every reachable
# object listing after the rewrite.
DEFAULT_ANCHOR = "32145bd3cedd"

# docs/open_tasks.md section 89 (M059/S03) marks each source the archive
# rebuild recipe cites with this fixed prefix, so the check below has one
# machine-readable contract instead of prose pattern matching.
RECIPE_MARKER = "M059-RECIPE-CITATION:"

EXIT_OK = 0
EXIT_STOP = 1
EXIT_USAGE = 2

# A wedged git must fail loudly instead of hanging the operator's terminal.
GIT_TIMEOUT_SECONDS = 1800
# The suite is short (~1s offline); the limit only catches a wedged pytest.
PYTEST_TIMEOUT_SECONDS = 1800

SURFACE_MODES = ("tree", "history", "messages", "all-objects")

# A full object id or a 12-hex abbreviation, as every name-free report uses.
_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
# A recipe citation that names a git object rather than a path: a hex id, an
# abbreviation, or a rev suffix (``bd250c0^`` style). Anything with a slash is
# a path.
_REV_TOKEN_RE = re.compile(r"^[0-9a-f]{4,40}(?:[\^~][0-9]*)*$")
# The characters a recipe citation token may contain: tracked-path shape plus
# the hex/rev object shape. Nothing else can appear in a legitimate citation.
_RECIPE_TOKEN_RE = re.compile(r"[A-Za-z0-9._/~^-]+")

_MODULE_CACHE: dict[str, object] = {}

class UsageError(RuntimeError):
    """Caller error: not a git work tree, unreadable document, bad path."""


# --------------------------------------------------------------- module loading


def _load_script(filename: str, module_name: str):
    """Import ``scripts/<filename>`` by path, cwd-independent (S01 pattern)."""
    script = Path(__file__).resolve().parent / filename
    spec = importlib.util.spec_from_file_location(module_name, script)
    if spec is None or spec.loader is None:  # pragma: no cover - import guard
        raise RuntimeError(f"cannot load {filename} at {script}")
    module = importlib.util.module_from_spec(spec)
    # Register before exec: dataclass resolution needs sys.modules on 3.12+.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def load_scanner():
    """The INV-05 scanner: the single matching procedure (D226)."""
    module = _MODULE_CACHE.get("scanner")
    if module is None:
        module = _load_script("scan_personal_data.py", "m059_resync_scan_personal_data")
        _MODULE_CACHE["scanner"] = module
    return module


def load_apply_module():
    """The S02 apply tool: the deterministic per-commit rewrite."""
    module = _MODULE_CACHE.get("apply")
    if module is None:
        module = _load_script("m059_rewrite_apply.py", "m059_resync_rewrite_apply")
        _MODULE_CACHE["apply"] = module
    return module


def load_backup_module():
    """The S01 backup/bundle gate, imported only for the bundle-verify line."""
    module = _MODULE_CACHE.get("backup")
    if module is None:
        module = _load_script("m059_backup_bundle.py", "m059_resync_backup_bundle")
        _MODULE_CACHE["backup"] = module
    return module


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
    """One byte-mode ``git`` invocation (object payloads and stdin)."""

    args: tuple[str, ...]
    returncode: int
    stdout: bytes
    stderr: str


def _command(repo: Path | str, args: tuple[str, ...]) -> list[str]:
    # ``--no-optional-locks`` keeps the read-only report read-only over the index.
    return ["git", "--no-optional-locks", "-C", str(repo), *args]


def run_git(repo: Path | str, *args: str, timeout: int | None = None) -> GitResult:
    """Run one text-mode git command; a timeout or missing git raises."""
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
    """Run one byte-mode git command (object payloads, batch stdin)."""
    limit = GIT_TIMEOUT_SECONDS if timeout is None else timeout
    try:
        proc = subprocess.run(
            _command(repo, args), input=input_bytes, capture_output=True, timeout=limit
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


def resolve_path(root: Path, target: Path | str) -> Path:
    """Resolve a CLI path against the repo root, then make it absolute."""
    path = Path(target).expanduser()
    if not path.is_absolute():
        path = root / path
    return path.absolute()


@contextmanager
def _in_repo(repo: Path):
    """Run the scanner's cwd-relative git helpers inside ``repo`` and restore."""
    previous = Path.cwd()
    os.chdir(repo)
    try:
        yield
    finally:
        os.chdir(previous)


# --------------------------------------------------------------------- worktrees


@dataclass(frozen=True)
class Worktree:
    """One ``git worktree list --porcelain`` entry."""

    path: str
    head: str | None
    branch: str | None
    bare: bool = False

    @property
    def label(self) -> str:
        return self.branch if self.branch else "detached"


def parse_worktree_porcelain(text: str) -> list[Worktree]:
    """Parse porcelain blocks (``worktree``/``HEAD``/``branch``/``detached``)."""
    blocks: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            if current:
                blocks.append(current)
                current = {}
            continue
        key, _, value = line.partition(" ")
        current[key] = value
    if current:
        blocks.append(current)

    worktrees: list[Worktree] = []
    for block in blocks:
        path = block.get("worktree")
        if not path:
            continue
        worktrees.append(
            Worktree(
                path=path,
                head=block.get("HEAD") or None,
                branch=block.get("branch") or None,
                bare="bare" in block,
            )
        )
    return worktrees


def list_worktrees(repo: Path | str) -> list[Worktree]:
    """Every linked worktree plus the main checkout, straight from git."""
    result = run_git(repo, "worktree", "list", "--porcelain")
    if result.returncode != 0:
        raise RuntimeError(f"git worktree list failed: {_tail(result.stderr)}")
    return parse_worktree_porcelain(result.stdout)


def worktree_head(path: Path | str) -> str | None:
    """The commit one worktree's HEAD resolves to, or ``None`` when unborn."""
    result = run_git(path, "rev-parse", "--verify", "--quiet", "HEAD")
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def worktree_change_counts(path: Path | str) -> tuple[int, int] | None:
    """Tracked-path changes and untracked paths in one worktree.

    A stale index after a ref move shows up as tracked-path changes (``M``/``A``/
    ``D`` in ``git status --porcelain``); untracked files (``??``) are the
    operator's own state and never prove the index is stale, so the two are
    counted separately. ``None`` means the status could not be read.
    """
    result = run_git(path, "status", "--porcelain")
    if result.returncode != 0:
        return None
    tracked = untracked = 0
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        if line.startswith("??"):
            untracked += 1
        else:
            tracked += 1
    return tracked, untracked


# -------------------------------------------------------------------------- refs


def read_refs(repo: Path | str) -> dict[str, str]:
    """Every real ref as ``{refname: objectname}``, straight from git."""
    result = run_git(repo, "for-each-ref", "--format=%(objectname) %(refname)")
    if result.returncode != 0:
        raise RuntimeError(f"git for-each-ref failed: {_tail(result.stderr)}")
    refs: dict[str, str] = {}
    for raw in result.stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        objectname, _, refname = line.partition(" ")
        if objectname and refname:
            refs[refname] = objectname
    return refs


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


def object_type(repo: Path | str, sha: str) -> str:
    """The type of one object, or an empty string when it cannot be read."""
    result = run_git(repo, "cat-file", "-t", sha)
    return result.stdout.strip() if result.returncode == 0 else ""


# ------------------------------------------------------------ acceptance surfaces


@dataclass(frozen=True)
class SurfaceCount:
    """One acceptance surface reduced to a name-free count and source ids."""

    mode: str
    hits: int | None
    sources: tuple[str, ...] = ()

    @property
    def clean(self) -> bool:
        return self.hits == 0


@dataclass
class SurfaceReport:
    """The four gate surfaces plus ``history_assertions()``."""

    counts: dict[str, SurfaceCount] = field(default_factory=dict)
    assertions: list[str] | None = None
    failures: list[str] = field(default_factory=list)

    def hits(self, mode: str) -> int | None:
        entry = self.counts.get(mode)
        return None if entry is None else entry.hits


def measure_surfaces(
    repo: Path, watchlist, scanner, modes: tuple[str, ...] = SURFACE_MODES
) -> SurfaceReport:
    """Run every scanner surface against ``repo`` and keep counts only.

    The scanner's git helpers are cwd-relative by design (they are the single
    matching procedure, D226), so the call runs with the repo as the working
    directory and every returned ``Hit`` is reduced to its count and its
    ``blob:<id>``/``commit:<id>`` source label. The matched token is never
    read, printed, or stored.
    """
    report = SurfaceReport()
    with _in_repo(repo):
        for mode in modes:
            try:
                if mode == "tree":
                    hits = scanner.scan_tree(watchlist)
                elif mode == "history":
                    hits = scanner.scan_history(watchlist)
                elif mode == "messages":
                    hits = scanner.scan_messages(watchlist)
                elif mode == "all-objects":
                    hits = scanner.scan_all_objects(watchlist)
                else:  # pragma: no cover - programming error
                    raise ValueError(f"unknown scanner mode {mode!r}")
            except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
                report.failures.append(
                    f"surface --{mode} git failure: {_tail(str(exc))}"
                )
                report.counts[mode] = SurfaceCount(mode, None)
                continue
            report.counts[mode] = SurfaceCount(
                mode,
                len(hits),
                tuple(sorted({hit.source for hit in hits})),
            )

        try:
            report.assertions = list(scanner.history_assertions())
        except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
            report.failures.append(f"history_assertions failed: {_tail(str(exc))}")
            report.assertions = None
    return report


def _blob_ids(sources: tuple[str, ...]) -> set[str]:
    """Extract the 12-hex blob ids from ``blob:<id>`` source labels."""
    ids: set[str] = set()
    for source in sources:
        kind, _, value = source.partition(":")
        if kind == "blob" and _SHA_RE.match(value):
            ids.add(value)
    return ids


@dataclass(frozen=True)
class Residue:
    """The unreachable part of the ``--all-objects`` hit set."""

    all_object_hits: int | None
    history_hits: int | None
    all_blobs: tuple[str, ...]
    history_blobs: tuple[str, ...]
    unreachable: tuple[str, ...]

    @property
    def count(self) -> int:
        return len(self.unreachable)


def compute_residue(surfaces: SurfaceReport) -> Residue:
    """``--all-objects`` hit blobs minus the reachable ``--history`` hit blobs."""
    all_objects = surfaces.counts.get("all-objects")
    history = surfaces.counts.get("history")
    all_blobs = _blob_ids(all_objects.sources if all_objects else ())
    history_blobs = _blob_ids(history.sources if history else ())
    return Residue(
        all_object_hits=None if all_objects is None else all_objects.hits,
        history_hits=None if history is None else history.hits,
        all_blobs=tuple(sorted(all_blobs)),
        history_blobs=tuple(sorted(history_blobs)),
        unreachable=tuple(sorted(all_blobs - history_blobs)),
    )


def confirmed_blob_present(
    repo: Path | str, prefix: str = DEFAULT_ANCHOR
) -> bool:
    """Is the confirmed full-name blob in ``git rev-list --all --objects``?"""
    result = run_git(repo, "rev-list", "--all", "--objects")
    if result.returncode != 0:
        raise RuntimeError(f"git rev-list --all --objects failed: {_tail(result.stderr)}")
    for raw in result.stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        objectname = line.split(" ", 1)[0]
        if objectname.startswith(prefix):
            return True
    return False


# ------------------------------------------------------------- reference repair


@dataclass(frozen=True)
class RecipeCitation:
    """One source the archive-rebuild recipe cites and whether it resolves."""

    token: str
    kind: str  # "object" | "path"
    resolves: bool


@dataclass(frozen=True)
class RecipeReport:
    """The recipe-resolution check for one tracked document."""

    doc: str
    present: bool
    citations: tuple[RecipeCitation, ...] = ()

    @property
    def resolves(self) -> bool:
        return self.present and bool(self.citations) and all(
            citation.resolves for citation in self.citations
        )


def parse_recipe_tokens(text: str) -> list[str]:
    """Extract every ``M059-RECIPE-CITATION:`` token from a document.

    The token is the first path-shaped or rev-shaped run after the marker, so
    inline code, quotes and trailing prose punctuation cannot corrupt it
    (``[A-Za-z0-9._/~^-]`` covers tracked paths and hex/rev object names and
    nothing else).
    """
    tokens: list[str] = []
    for raw in text.splitlines():
        if RECIPE_MARKER not in raw:
            continue
        rest = raw.split(RECIPE_MARKER, 1)[1].strip().lstrip("`*_\"'")
        match = _RECIPE_TOKEN_RE.search(rest)
        if match is None:
            continue
        token = match.group(0).rstrip(".,;:")
        if token and token not in tokens:
            tokens.append(token)
    return tokens


def citation_resolves(repo: Path | str, token: str) -> RecipeCitation:
    """Resolve one citation: a git object (``cat-file -t``) or a path."""
    if _REV_TOKEN_RE.match(token):
        result = run_git(repo, "cat-file", "-t", token)
        return RecipeCitation(token, "object", result.returncode == 0)
    path = Path(token).expanduser()
    if not path.is_absolute():
        path = Path(repo) / path
    return RecipeCitation(token, "path", path.exists())


def check_recipe(repo: Path | str, doc_path: Path) -> RecipeReport:
    """Read the recipe note and resolve every source it cites."""
    try:
        text = doc_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return RecipeReport(str(doc_path), present=False)
    tokens = parse_recipe_tokens(text)
    if not tokens:
        return RecipeReport(str(doc_path), present=False)
    return RecipeReport(
        str(doc_path),
        present=True,
        citations=tuple(citation_resolves(repo, token) for token in tokens),
    )


# -------------------------------------------------------------- bundle re-verify


@dataclass(frozen=True)
class BundleReport:
    """The read-only bundle line: present, verifies, self-contained, ref map."""

    path: str
    available: bool
    verified: bool = False
    complete: bool = False
    refs_match: bool = False
    failures: int = 0


def check_bundle(
    repo: Path | str, bundle_path: Path, backup_module
) -> BundleReport:
    """Re-verify an existing bundle without creating or moving anything.

    ``run_backup(verify_only=True)`` creates a throwaway mirror clone outside
    the work tree as its restore proof; it never writes a ref in the checkout.
    A bundle whose ref map no longer matches the current refs is expected after
    a rewrite -- it is the rollback artifact, not a consistency claim.
    """
    if not bundle_path.is_file():
        return BundleReport(str(bundle_path), available=False)
    try:
        report = backup_module.run_backup(repo, bundle_path, verify_only=True)
    except (RuntimeError, UsageError, OSError, subprocess.CalledProcessError):
        return BundleReport(str(bundle_path), available=True, failures=1)
    return BundleReport(
        str(bundle_path),
        available=True,
        verified=report.verified,
        complete=report.complete_history,
        refs_match=report.heads_match,
        failures=len(report.failures),
    )


# ------------------------------------------------------------------ the report


@dataclass
class ResyncReport:
    """Everything the read-only pass learned; ``ok`` means no git failure."""

    repo: Path
    watchlist_path: str = ""
    watchlist: object = None
    skipped: bool = False
    worktrees: list[Worktree] = field(default_factory=list)
    dirty: dict[str, int | None] = field(default_factory=dict)
    untracked: dict[str, int | None] = field(default_factory=dict)
    refs: dict[str, str] = field(default_factory=dict)
    surfaces: SurfaceReport | None = None
    residue: Residue | None = None
    recipe: RecipeReport | None = None
    anchor_present: bool | None = None
    anchor: str = DEFAULT_ANCHOR
    bundle: BundleReport | None = None
    failures: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures


def build_report(
    repo: Path | str,
    watchlist_path: str | Path = DEFAULT_WATCHLIST,
    bundle_path: str | Path = DEFAULT_BUNDLE,
    recipe_doc: str | Path = DEFAULT_RECIPE_DOC,
    anchor: str = DEFAULT_ANCHOR,
    verify_bundle: bool = True,
) -> ResyncReport:
    """Produce the read-only report. Raises ``UsageError`` for caller mistakes."""
    root = repo_root(repo)
    scanner = load_scanner()
    resolved_watchlist = resolve_path(root, watchlist_path)
    report = ResyncReport(
        repo=root,
        watchlist_path=str(resolved_watchlist),
        anchor=anchor,
    )

    watchlist = scanner.load_watchlist(resolved_watchlist)
    if watchlist is None or getattr(watchlist, "is_empty", False):
        report.skipped = True
    report.watchlist = watchlist

    try:
        report.worktrees = list_worktrees(root)
    except RuntimeError as exc:
        report.failures.append(str(exc))
    for worktree in report.worktrees:
        try:
            counts = worktree_change_counts(worktree.path)
        except RuntimeError as exc:
            report.dirty[worktree.path] = None
            report.untracked[worktree.path] = None
            report.failures.append(f"worktree {worktree.path}: {_tail(str(exc))}")
            continue
        if counts is None:
            report.dirty[worktree.path] = None
            report.untracked[worktree.path] = None
        else:
            report.dirty[worktree.path], report.untracked[worktree.path] = counts

    try:
        report.refs = read_refs(root)
    except RuntimeError as exc:
        report.failures.append(str(exc))

    if not report.skipped:
        report.surfaces = measure_surfaces(root, watchlist, scanner)
        report.failures.extend(report.surfaces.failures)
        report.residue = compute_residue(report.surfaces)

    try:
        report.recipe = check_recipe(root, resolve_path(root, recipe_doc))
    except RuntimeError as exc:
        report.failures.append(f"recipe check failed: {_tail(str(exc))}")

    try:
        report.anchor_present = confirmed_blob_present(root, anchor)
    except RuntimeError as exc:
        report.failures.append(str(exc))

    if verify_bundle:
        report.bundle = check_bundle(
            root, resolve_path(root, bundle_path), load_backup_module()
        )
    return report


def format_report(report: ResyncReport, apply_mode: bool = False) -> list[str]:
    """Name-free report lines: counts, ids, ref/worktree names only."""
    mode = "apply" if apply_mode else "report (read-only; nothing will change)"
    counts = summarize_refs(report.refs)
    lines = [
        f"{GATE}: repo {report.repo}",
        f"{GATE}: mode {mode}",
    ]
    if report.skipped:
        lines.append(
            f"{GATE}: watchlist SKIPPED (loud) at {report.watchlist_path} -- "
            "no watchlist, surfaces not measured"
        )
    else:
        watchlist = report.watchlist
        lines.append(
            f"{GATE}: watchlist {len(watchlist.unigrams)} uni + "
            f"{len(watchlist.bigrams)} bi"
        )
    lines.append(f"{GATE}: worktrees {len(report.worktrees)}")
    for worktree in report.worktrees:
        head = worktree.head[:12] if worktree.head else "unborn"
        changed = report.dirty.get(worktree.path)
        untracked = report.untracked.get(worktree.path)
        suffix = " bare" if worktree.bare else ""
        suffix += f" changed {changed} path(s)" if changed else ""
        if untracked:
            suffix += f" untracked {untracked}"
        lines.append(f"{GATE}: worktree {worktree.path} {head} {worktree.label}{suffix}")

    lines.append(
        f"{GATE}: refs {len(report.refs)} "
        f"(heads {counts['heads']}, tags {counts['tags']}, other {counts['other']})"
    )

    if report.surfaces is not None:
        for mode_name in SURFACE_MODES:
            count = report.surfaces.counts.get(mode_name)
            if count is None or count.hits is None:
                lines.append(f"{GATE}: surface --{mode_name} unmeasured")
            else:
                lines.append(f"{GATE}: surface --{mode_name} {count.hits} hit(s)")
        assertions = report.surfaces.assertions
        if assertions is None:
            lines.append(f"{GATE}: assertions unmeasured")
        else:
            lines.append(f"{GATE}: assertions {len(assertions)} failure(s)")

    if report.residue is not None:
        lines.append(f"{GATE}: residue {report.residue.count} unreachable blob(s)")
        for blob in report.residue.unreachable:
            lines.append(f"{GATE}: residue blob {blob}")

    if report.recipe is not None:
        if not report.recipe.present:
            lines.append(
                f"{GATE}: recipe citation absent "
                f"(no {RECIPE_MARKER} marker in {report.recipe.doc})"
            )
        else:
            for citation in report.recipe.citations:
                verdict = "resolves" if citation.resolves else "DOES NOT resolve"
                lines.append(
                    f"{GATE}: recipe citation {citation.token} "
                    f"({citation.kind}) {verdict}"
                )
            lines.append(
                f"{GATE}: recipe {'resolves' if report.recipe.resolves else 'DOES NOT resolve'}"
            )

    if report.anchor_present is not None:
        lines.append(
            f"{GATE}: confirmed-blob {report.anchor} "
            f"{'present' if report.anchor_present else 'absent'}"
        )

    if report.bundle is not None:
        bundle = report.bundle
        if not bundle.available:
            lines.append(f"{GATE}: bundle {bundle.path} absent")
        else:
            lines.append(
                f"{GATE}: bundle {bundle.path} "
                f"verify {'ok' if bundle.verified else 'FAILED'} "
                f"(self-contained {'yes' if bundle.complete else 'no'}, "
                f"refs-match-current {'yes' if bundle.refs_match else 'no'}, "
                f"{bundle.failures} failure(s))"
            )
    return lines


# ------------------------------------------------------------ the gated resync


@dataclass(frozen=True)
class SeatAction:
    """One worktree's planned (and then applied) re-seat."""

    path: str
    kind: str  # "branch" | "detached"
    ref: str | None
    target: str
    head: str | None
    dirty: int | None = None


@dataclass
class SeatResult:
    """The outcome of one re-seat."""

    action: SeatAction
    seated: bool
    already: bool = False
    error: str | None = None
    head_after: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and (
            self.seated or self.already
        ) and self.head_after == self.action.target


def _commit_parents(raw: bytes, apply_module) -> list[str]:
    """The ``parent`` ids of one raw commit object, in header order."""
    header, _message = apply_module._header_lines(raw)
    parents: list[str] = []
    for line in header:
        if line.startswith(b"parent "):
            parents.append(
                line[len(b"parent ") :].decode("ascii", "replace").strip()
            )
    return parents


def rewrite_detached_successor(
    repo: Path | str,
    sha: str,
    watchlist,
    scanner,
    apply_module,
    rewriter,
    memo: dict[str, str],
) -> str:
    """Derive the deterministic rewritten successor of one commit (memoized).

    This is the apply tool's own per-commit rewrite applied locally: trees are
    rewritten first (blob scrub + ``.planning`` drop + bottom-up rebuild), then
    each commit header with the scrubbed message and the fixed one-way trailer,
    parents-first so the parent ids are known. It is deterministic, so when the
    commit *was* rewritten by the gated pass this reproduces the identical id;
    when it was unreachable and never rewritten it produces the id the pass
    would have produced.

    The walk is iterative (an explicit stack) and collects every blob in the
    whole chain before rewriting any of them, so a detached HEAD sitting on a
    long history neither recurses past the interpreter limit nor re-reads the
    same blobs once per commit.
    """
    if sha in memo:
        return memo[sha]

    order: list[str] = []
    raws: dict[str, bytes] = {}
    state: dict[str, int] = {}  # 1 = expanded once, 2 = emitted
    stack: list[tuple[str, bool]] = [(sha, False)]
    while stack:
        current, expanded = stack.pop()
        if current in memo:
            continue
        if expanded:
            state[current] = 2
            order.append(current)
            continue
        if state.get(current) == 1:  # a second path to the same parent
            continue
        state[current] = 1
        raw = apply_module.read_object(repo, "commit", current)
        raws[current] = raw
        rewriter.collect(apply_module._commit_tree(raw))
        stack.append((current, True))
        for parent in _commit_parents(raw, apply_module):
            if parent not in memo and state.get(parent) != 2:
                stack.append((parent, False))

    # One blob pass for the whole chain, then the memoized tree/commit rebuild.
    rewriter.rewrite_blobs(
        apply_module.read_text_blobs(repo, set(rewriter.blob_shas), scanner)
    )
    for current in order:
        raw = raws[current]
        parent_map = {parent: memo[parent] for parent in _commit_parents(raw, apply_module)}
        new_tree = rewriter.rebuild(apply_module._commit_tree(raw))
        new_raw = apply_module.rewrite_commit_object(
            raw, new_tree, parent_map, watchlist, scanner
        )
        memo[current] = apply_module.write_object(repo, "commit", new_raw)
    return memo[sha]


def successor_hits(
    repo: Path | str, successor: str, watchlist, scanner, apply_module
) -> int:
    """Count watchlist hits in one rewritten commit's tree and message.

    Zero means the successor is verified: it resolves as a commit, its tree
    carries no watchlist-confirmed token, and its message (with the trailer) is
    clean. A non-zero count makes the caller fail closed.
    """
    if apply_module.object_type(repo, successor) != "commit":
        raise RuntimeError(f"rewritten successor {successor[:12]} is not a commit")
    raw = apply_module.read_object(repo, "commit", successor)
    tree = apply_module._commit_tree(raw)
    walker = apply_module.TreeRewriter(repo, watchlist, scanner)
    walker.collect(tree)
    texts = apply_module.read_text_blobs(repo, set(walker.blob_shas), scanner)
    hits = 0
    for blob, text in texts.items():
        hits += len(scanner.scan_text(text, watchlist, source=f"blob:{blob[:12]}"))
    _header, message = apply_module._header_lines(raw)
    hits += len(
        scanner.scan_text(
            message.decode("utf-8", "replace"), watchlist, source="commit"
        )
    )
    return hits


def plan_seats(
    repo: Path | str,
    worktrees: list[Worktree],
    refs: dict[str, str],
    dirty: dict[str, int | None],
    watchlist,
    scanner,
    failures: list[str],
) -> list[SeatAction]:
    """Plan every re-seat before mutating anything (fail closed, all or none)."""
    apply_module = load_apply_module()
    rewriter = None
    memo: dict[str, str] = {}
    seats: list[SeatAction] = []
    for worktree in worktrees:
        path = worktree.path
        if worktree.bare:
            # A bare repository has no index or working tree to re-seat.
            continue
        head = worktree.head or worktree_head(path)
        if worktree.branch:
            target = refs.get(worktree.branch)
            if target is None:
                failures.append(
                    f"worktree {path}: branch {worktree.branch} is not a live ref"
                )
                continue
            if object_type(repo, target) != "commit":
                failures.append(
                    f"worktree {path}: branch {worktree.branch} does not name a commit"
                )
                continue
            seats.append(
                SeatAction(
                    path=path,
                    kind="branch",
                    ref=worktree.branch,
                    target=target,
                    head=head,
                    dirty=dirty.get(path),
                )
            )
            continue

        if head is None:
            failures.append(f"worktree {path}: detached HEAD cannot be read")
            continue
        if rewriter is None:
            rewriter = apply_module.TreeRewriter(repo, watchlist, scanner)
        try:
            successor = rewrite_detached_successor(
                repo, head, watchlist, scanner, apply_module, rewriter, memo
            )
            hits = successor_hits(repo, successor, watchlist, scanner, apply_module)
        except (
            RuntimeError,
            OSError,
            subprocess.CalledProcessError,
            apply_module.ScrubError,
        ) as exc:
            failures.append(
                f"worktree {path}: detached HEAD {head[:12]} cannot be mapped "
                f"to a verified rewritten successor ({_tail(str(exc))})"
            )
            continue
        if hits:
            failures.append(
                f"worktree {path}: rewritten successor {successor[:12]} still "
                f"reports {hits} watchlist hit(s)"
            )
            continue
        seats.append(
            SeatAction(
                path=path,
                kind="detached",
                ref=None,
                target=successor,
                head=head,
                dirty=dirty.get(path),
            )
        )
    return seats


def apply_seat(action: SeatAction, timeout: int | None = None) -> SeatResult:
    """Re-seat one worktree onto its target and verify HEAD/index afterwards.

    ``checkout --force`` is the refresh: a branch whose ref moved underneath the
    worktree already has HEAD on the rewritten commit (HEAD is a symref), so a
    plain ``checkout <branch>`` answers "Already on" and leaves the index on the
    old tree. The force is safe because untracked paths survive it and the
    post-check requires every *tracked* path to match the target afterwards; a
    tracked-path change that survives the checkout is reported, never ignored.
    """
    if action.dirty == 0 and action.head == action.target:
        return SeatResult(action, seated=False, already=True, head_after=action.head)

    checkout = (
        ["checkout", "--force", action.ref]
        if action.kind == "branch"
        else ["checkout", "--force", "--detach", action.target]
    )
    result = run_git(action.path, *checkout, timeout=timeout)
    if result.returncode != 0:
        return SeatResult(action, seated=False, error=_tail(result.stderr))

    head_after = worktree_head(action.path)
    if head_after != action.target:
        return SeatResult(
            action,
            seated=False,
            error=f"HEAD is {str(head_after)[:12]} after checkout, expected "
            f"{action.target[:12]}",
            head_after=head_after,
        )
    counts = worktree_change_counts(action.path)
    if counts is None:
        return SeatResult(
            action,
            seated=False,
            error="the worktree status cannot be read after checkout",
            head_after=head_after,
        )
    tracked, _untracked = counts
    if tracked:
        return SeatResult(
            action,
            seated=False,
            error=f"{tracked} tracked path(s) still differ after checkout",
            head_after=head_after,
        )
    return SeatResult(action, seated=True, head_after=head_after)


def apply_seats(
    seats: list[SeatAction], failures: list[str], timeout: int | None = None
) -> list[SeatResult]:
    """Apply every planned re-seat; a failure is recorded, never auto-repaired."""
    results: list[SeatResult] = []
    for action in seats:
        result = apply_seat(action, timeout=timeout)
        results.append(result)
        if not result.ok:
            failures.append(f"worktree {action.path}: re-seat failed: {result.error}")
    return results


def format_seats(results: list[SeatResult]) -> list[str]:
    """One name-free line per re-seat action."""
    lines: list[str] = []
    for result in results:
        action = result.action
        if action.kind == "branch":
            label = f"branch {action.ref}"
        else:
            label = "detached"
        state = (
            "FAILED"
            if result.error
            else "already seated"
            if result.already
            else "seated"
        )
        head = (result.head_after or "unborn")[:12]
        lines.append(
            f"{GATE}: seat {action.path} {label} -> {action.target[:12]} "
            f"{state} (HEAD {head})"
        )
    return lines


@dataclass(frozen=True)
class SuiteResult:
    """The suite run, reduced to its exit code and counts (never its output)."""

    ran: bool
    exit_code: int | None = None
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    timed_out: bool = False
    reason: str = ""

    @property
    def ok(self) -> bool:
        return (not self.ran) or (
            not self.timed_out and self.exit_code == 0 and self.failed == 0
        )


def run_suite(repo: Path | str, timeout: int | None = None) -> SuiteResult:
    """Run ``python -m pytest`` and keep only the exit code and the totals.

    The live integration test self-skips unless its two env vars are set, so an
    offline run is the default. Pytest's output is captured and discarded: a
    failing assertion can echo file content, which must never reach this
    tool's name-free stdout.
    """
    limit = PYTEST_TIMEOUT_SECONDS if timeout is None else timeout
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=limit,
        )
    except subprocess.TimeoutExpired:
        return SuiteResult(ran=True, timed_out=True)
    except FileNotFoundError:  # pragma: no cover - environment guard
        return SuiteResult(ran=True, exit_code=None)

    summary = ""
    for raw in reversed(proc.stdout.splitlines()):
        if "passed" in raw or "failed" in raw or "error" in raw:
            summary = raw
            break
    passed = failed = skipped = 0
    for match in re.finditer(r"(\d+) (passed|failed|skipped|error)", summary):
        count = int(match.group(1))
        kind = match.group(2)
        if kind == "passed":
            passed = count
        elif kind in ("failed", "error"):
            failed += count
        else:
            skipped = count
    return SuiteResult(
        ran=True,
        exit_code=proc.returncode,
        passed=passed,
        failed=failed,
        skipped=skipped,
    )


def format_suite(result: SuiteResult) -> str:
    """One name-free suite summary line."""
    if not result.ran:
        detail = f" ({result.reason})" if result.reason else ""
        return f"{GATE}: suite not run{detail}"
    if result.timed_out:
        return f"{GATE}: suite FAILED (pytest timed out)"
    return (
        f"{GATE}: suite pytest exit {result.exit_code} "
        f"({result.passed} passed, {result.failed} failed, {result.skipped} skipped)"
    )


def run_resync(
    repo: Path | str,
    watchlist_path: str | Path = DEFAULT_WATCHLIST,
    bundle_path: str | Path = DEFAULT_BUNDLE,
    recipe_doc: str | Path = DEFAULT_RECIPE_DOC,
    anchor: str = DEFAULT_ANCHOR,
    verify_bundle: bool = True,
    run_tests: bool = True,
    timeout: int | None = None,
) -> tuple[ResyncReport, list[SeatResult], SurfaceReport | None, Residue | None, SuiteResult]:
    """The gated pass: report, plan, re-seat, then re-verify every guard.

    Mutation is all-or-nothing at the planning boundary: a worktree whose
    rewritten target cannot be derived or verified aborts the pass before any
    checkout runs.
    """
    report = build_report(
        repo,
        watchlist_path=watchlist_path,
        bundle_path=bundle_path,
        recipe_doc=recipe_doc,
        anchor=anchor,
        verify_bundle=verify_bundle,
    )
    if report.skipped:
        report.failures.append(
            "watchlist absent or empty: refusing --apply with the guards disabled"
        )
        return report, [], None, None, SuiteResult(ran=False)
    if not report.ok:
        return report, [], None, None, SuiteResult(ran=False)

    failures: list[str] = []
    seats = plan_seats(
        report.repo,
        report.worktrees,
        report.refs,
        report.dirty,
        report.watchlist,
        load_scanner(),
        failures,
    )
    if failures:
        report.failures.extend(failures)
        return report, [], None, None, SuiteResult(ran=False)

    results = apply_seats(seats, failures, timeout=timeout)
    report.failures.extend(failures)
    if failures:
        return report, results, None, None, SuiteResult(ran=False)

    post = measure_surfaces(
        report.repo, report.watchlist, load_scanner(), ("tree", "history", "messages")
    )
    report.failures.extend(post.failures)
    for mode in ("tree", "history", "messages"):
        hits = post.hits(mode)
        if hits is None:
            report.failures.append(f"post-resync --{mode} is unmeasured")
        elif hits != 0:
            report.failures.append(f"post-resync --{mode} still reports {hits} hit(s)")
    if post.assertions is None:
        report.failures.append("post-resync history_assertions is unmeasured")
    elif post.assertions:
        report.failures.append(
            f"post-resync history_assertions reports {len(post.assertions)} failure(s)"
        )

    try:
        anchor_present = confirmed_blob_present(report.repo, anchor)
    except RuntimeError as exc:
        report.failures.append(str(exc))
        anchor_present = None
    report.anchor_present = anchor_present
    if anchor_present:
        report.failures.append(
            f"confirmed full-name blob {anchor} is still reachable after resync"
        )

    residue: Residue | None = None
    if report.surfaces is not None:
        # Re-measure the all-objects surface after the re-seat: the residue
        # record is about the object database as it stands now.
        all_objects = measure_surfaces(
            report.repo, report.watchlist, load_scanner(), ("history", "all-objects")
        )
        report.failures.extend(all_objects.failures)
        if all_objects.hits("history") is not None:
            residue = compute_residue(all_objects)

    suite = (
        run_suite(report.repo, timeout=timeout)
        if run_tests
        else SuiteResult(ran=False, reason="--skip-suite")
    )
    if not suite.ok:
        report.failures.append("the suite did not pass after resync")

    return report, results, post, residue, suite


# ------------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "M059 gate 4: post-rewrite resync. The default run is a read-only "
            "name-free report (worktrees, refs, gate-surface counts, unreachable "
            "residue, recipe resolution, confirmed-blob probe); --apply re-seats "
            "the main checkout and every worktree onto its rewritten target and "
            "re-runs every guard."
        )
    )
    parser.add_argument("--repo", default=".", help="work tree to resync")
    parser.add_argument(
        "--watchlist",
        default=DEFAULT_WATCHLIST,
        help=f"watchlist path, relative to --repo (default {DEFAULT_WATCHLIST})",
    )
    parser.add_argument(
        "--bundle",
        default=DEFAULT_BUNDLE,
        help=f"S01 rollback bundle to re-verify, relative to --repo "
        f"(default {DEFAULT_BUNDLE})",
    )
    parser.add_argument(
        "--recipe-doc",
        default=DEFAULT_RECIPE_DOC,
        help=f"document carrying the M059-RECIPE-CITATION markers, relative to "
        f"--repo (default {DEFAULT_RECIPE_DOC})",
    )
    parser.add_argument(
        "--anchor",
        default=DEFAULT_ANCHOR,
        help=f"confirmed full-name blob id probe (default {DEFAULT_ANCHOR})",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="re-seat every worktree after the read-only report",
    )
    parser.add_argument(
        "--skip-suite",
        action="store_true",
        help="skip the post-resync pytest run (synthetic fixtures, triage)",
    )
    parser.add_argument(
        "--skip-bundle-verify",
        action="store_true",
        help="skip the read-only bundle re-verify line",
    )
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse already printed usage
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE

    options = dict(
        watchlist_path=args.watchlist,
        bundle_path=args.bundle,
        recipe_doc=args.recipe_doc,
        anchor=args.anchor,
        verify_bundle=not args.skip_bundle_verify,
    )

    try:
        if not args.apply:
            report = build_report(args.repo, **options)
            for line in format_report(report):
                print(line)
            for failure in report.failures:
                print(f"{GATE}: FAIL {failure}", file=sys.stderr)
            if not report.ok:
                print(f"{GATE}: stop condition (git failure); nothing changed",
                      file=sys.stderr)
                return EXIT_STOP
            print(f"{GATE}: report produced; no --apply, nothing changed")
            return EXIT_OK

        report, seats, post, residue, suite = run_resync(
            args.repo, run_tests=not args.skip_suite, **options
        )
    except UsageError as exc:
        print(f"{GATE}: usage error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except RuntimeError as exc:
        # A git-level failure outside the per-step checks is a stop condition.
        print(f"{GATE}: FAIL {exc}", file=sys.stderr)
        print(f"{GATE}: stop condition; nothing re-seated", file=sys.stderr)
        return EXIT_STOP

    if report.skipped:
        print(
            f"{GATE}: SKIPPED (loud): watchlist not found or empty at "
            f"{report.watchlist_path}",
            file=sys.stderr,
        )
    for line in format_report(report, apply_mode=True):
        print(line)
    if seats:
        for line in format_seats(seats):
            print(line)
    if post is not None:
        for mode in ("tree", "history", "messages"):
            hits = post.hits(mode)
            print(f"{GATE}: post: surface --{mode} {hits} hit(s)")
        assertions = post.assertions
        print(
            f"{GATE}: post: assertions "
            f"{'unmeasured' if assertions is None else f'{len(assertions)} failure(s)'}"
        )
        if report.anchor_present is not None:
            print(
                f"{GATE}: post: confirmed-blob {report.anchor} "
                f"{'present' if report.anchor_present else 'absent'}"
            )
    if residue is not None:
        print(f"{GATE}: post: residue {residue.count} unreachable blob(s)")
        for blob in residue.unreachable:
            print(f"{GATE}: post: residue blob {blob}")
    print(format_suite(suite))

    for failure in report.failures:
        print(f"{GATE}: FAIL {failure}", file=sys.stderr)
    if report.ok:
        print(
            f"{GATE}: resync applied and every guard is green; rollback is "
            "restoring from the S01 bundle, never an automatic mutation"
        )
        return EXIT_OK

    print(
        f"{GATE}: FAIL resync incomplete; rollback is restoring from "
        f"{args.bundle} (no auto-restore)",
        file=sys.stderr,
    )
    return EXIT_STOP


if __name__ == "__main__":
    sys.exit(main())
