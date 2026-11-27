#!/usr/bin/env python3
"""M059 gate 3: the gated one-way INV-05 history rewrite (apply half).

``scripts/m059_rewrite_dry_run.py`` (gate 2) prints the map. This tool executes
it -- but only behind an explicit ``--apply`` and only after re-proving the
three S01 gates it depends on. In the default mode it is a **read-only
pre-flight gate**: it re-verifies the S01 backup bundle, re-runs the S01
dry-run map, and re-checks the scanner's structural assertions (zero remotes,
no ``.planning`` in any commit tree). Nothing is written, no ref moves, and the
only subprocesses are git reads.

With ``--apply`` the same pre-flight runs first (any stop condition exits 1
before a single object is written), and only then does the rewrite begin:

1. ``git clone --mirror <repo> .gsd/rewrite-mirror`` -- D009's documented shape;
   the rewrite never runs inside the live work tree.
2. Rewrite every reachable blob through the scanner's **own** matching rules:
   fold (casefold + diacritic fold), whole-word unigram matching, order-
   insensitive bigram matching, place-token suppression and
   ``SANCTIONED_ALLOWLIST`` suppression, all imported by path from
   ``scripts/scan_personal_data.py``. Each matched unigram word and each
   matched bigram pair is replaced by the fixed name-free placeholder
   ``REDACTED``; the rest of the line is kept. Non-hit lines stay byte-identical
   and binary blobs are left alone. Every scrubbed line is re-scanned and must
   yield zero hits, so the engine cannot silently leave a residual behind.
3. Remove ``.planning`` entries from every rewritten tree (defensive; the
   scanner's assertions already report them absent).
4. Rewrite every commit message: scrub the same tokens, then append the fixed
   name-free one-way trailer ``M059-INV05-one-way-rewrite``. The trailer is what
   makes the rewrite *one-way*: every reachable commit hash changes even when
   its tree did not, so the pre-rewrite ids can never be resurrected by a
   fast-forward.
5. Rebuild objects with ``git hash-object -w`` / ``git mktree -z`` /
   ``git hash-object -w -t commit``, memoizing old->new object ids so shared
   trees and blobs are rewritten once. Author/committer idents and timestamps
   are copied byte for byte from the original commit object; signatures
   (``gpgsig``/``mergetag``) are dropped because a signature cannot survive a
   rewrite.
6. Apply the refs back (D009's shape): ``git fetch <mirror>
   '+refs/*:refs/rewrite/*'``, then one ``git update-ref <ref> <new> <old>``
   per original ref (the expected-old argument makes each update atomic),
   then delete the ``refs/rewrite/*`` namespace. Lightweight tags move by
   ``update-ref``; annotated tags are re-created with ``git hash-object -w -t
   tag`` (tagger and tag message preserved, target re-pointed) so no old
   object stays reachable.
7. Post-flight guard, run in the live repo: the scanner's ``--history``,
   ``--messages`` and ``--tree`` modes must exit 0 with 0 hits, the structural
   assertions must still report 0 failures, the confirmed full-name blob (and
   every other in-scope blob) must be absent from ``git rev-list --all
   --objects``, and the post-rewrite reachable commit set must share no id with
   the pre-rewrite set. ``--all-objects`` is report-only: its count is parsed
   and printed, and never gates the exit code. Any residual hit or failed
   check is exit 1 -- fail closed. The rollback is restoring from the S01
   bundle; this tool never auto-restores.

Output is name-free by construction: counts, object ids, ref names and paths
of the tool's own artifacts only. No matched token, no tree path and no blob
body is ever printed -- including the scanner subprocess output, from which
only the trailing ``N hit(s)`` count is extracted.

The tool is a read-only citizen in pre-flight mode (``git --no-optional-locks``
on every call) and every subprocess carries a timeout.

Exit codes: ``0`` = pre-flight green (no ``--apply``) or rewrite applied with
all post-flight guards green, or a loud watchlist-absent skip (the scanner's
own convention); ``1`` = stop condition or git failure (do not rewrite / do
restore from the bundle); ``2`` = usage error (not a git work tree, unreadable
document, unsafe mirror path).
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import shutil
import subprocess
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

GATE = "m059-apply"

DEFAULT_WATCHLIST = ".gsd/personal_data_watchlist.txt"
DEFAULT_INVENTORY = "docs/m059-purge-inventory.md"
DEFAULT_SCOPE = "docs/m059-purge-scope.md"
DEFAULT_BUNDLE = ".gsd/m059-pre-rewrite.bundle"
DEFAULT_MIRROR = ".gsd/rewrite-mirror"

# The two refs scope section 1 and the operator gates require to survive and to
# move: the operator's named backup ref and the parked M074 line that carries
# the in-scope blobs.
DEFAULT_REQUIRED_REFS = (
    "refs/heads/pre-history-rewrite-backup",
    "refs/heads/milestone/M074",
)

EXIT_OK = 0
EXIT_STOP = 1
EXIT_USAGE = 2

# A wedged git must fail loudly instead of hanging the operator's terminal.
GIT_TIMEOUT_SECONDS = 1800

# The one-way marker. Fixed, name-free, and appended to every reachable commit
# message so every reachable commit id changes even when its tree did not.
ONE_WAY_TRAILER = "M059-INV05-one-way-rewrite"

# The fixed name-free replacement for a matched token.
PLACEHOLDER = "REDACTED"

# Mirrors ``scan_personal_data._line_hits`` -- maximal runs of word characters
# in the already-folded line.
_WORD_RE = re.compile(r"[a-z0-9_]+")

# A scrubbed line can still hit when the placeholder abuts a remaining token
# (a bigram the original line did not form), so the scrubber re-scans and
# re-scrubs. Bounded so a pathological watchlist fails closed instead of
# looping.
_MAX_SCRUB_PASSES = 5

# One trailing summary line per scanner surface; only the count is ever read.
_SURFACE_SUMMARY_RE = {
    "history": re.compile(r"history scan: (\d+) hit\(s\)"),
    "messages": re.compile(r"messages scan: (\d+) hit\(s\)"),
    "tree": re.compile(r"tree scan: (\d+) hit\(s\)"),
    "all-objects": re.compile(r"all-objects sweep \(report-only\): (\d+) hit\(s\)"),
}

_SCANNER_CACHE = None


class UsageError(RuntimeError):
    """Caller error: not a git work tree, unreadable document, unsafe path."""


class ScrubError(RuntimeError):
    """The scrubber could not make a line or a message hit-free."""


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


def load_backup_module():
    """The S01 backup/bundle gate (``run_backup``, target safety)."""
    return _load_script("m059_backup_bundle.py", "m059_apply_backup_bundle")


def load_dry_run_module():
    """The S01 dry-run map (``run_dry_run``, ``parse_scope_anchor``)."""
    return _load_script("m059_rewrite_dry_run.py", "m059_apply_rewrite_dry_run")


def load_scanner():
    """The INV-05 scanner: the single matching procedure (D226)."""
    global _SCANNER_CACHE
    if _SCANNER_CACHE is None:
        _SCANNER_CACHE = _load_script(
            "scan_personal_data.py", "m059_apply_scan_personal_data"
        )
    return _SCANNER_CACHE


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
    """One byte-mode ``git`` invocation (blob, commit and tag payloads)."""

    args: tuple[str, ...]
    returncode: int
    stdout: bytes
    stderr: str


def _command(repo: Path | str, args: tuple[str, ...]) -> list[str]:
    # ``--no-optional-locks`` keeps pre-flight read-only over the index.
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
    """Run one byte-mode git command (object payloads, mktree input, stdin)."""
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


def _resolve(root: Path, target: Path | str) -> Path:
    """Resolve a CLI path against the work-tree root."""
    path = Path(target).expanduser()
    return path if path.is_absolute() else root / path


def read_refs(repo: Path | str) -> dict[str, str]:
    """Every real ref as ``{refname: objectname}`` (for-each-ref)."""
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


def rev_list_all(repo: Path | str, reverse_topo: bool = False) -> list[str]:
    """Commit ids reachable from every ref (``rev-list --all``)."""
    args = ["rev-list"]
    if reverse_topo:
        args.extend(["--reverse", "--topo-order"])
    args.append("--all")
    result = run_git(repo, *args)
    if result.returncode != 0:
        raise RuntimeError(f"git rev-list --all failed: {_tail(result.stderr)}")
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def object_type(repo: Path | str, sha: str) -> str:
    """The type of one object, or an empty string when it cannot be read."""
    result = run_git(repo, "cat-file", "-t", sha)
    return result.stdout.strip() if result.returncode == 0 else ""


def read_object(repo: Path | str, kind: str, sha: str) -> bytes:
    """Read one object's raw payload (commit/tag/blob)."""
    result = run_git_bytes(repo, "cat-file", kind, sha)
    if result.returncode != 0:
        raise RuntimeError(
            f"git cat-file {kind} {sha[:12]} failed: {_tail(result.stderr)}"
        )
    return result.stdout


def write_object(repo: Path | str, kind: str, data: bytes) -> str:
    """Hash and store one object, returning its id (name-free failure text)."""
    result = run_git_bytes(
        repo, "hash-object", "-w", "-t", kind, "--stdin", input_bytes=data
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git hash-object -w -t {kind} failed: {_tail(result.stderr)}"
        )
    sha = result.stdout.strip().decode("ascii", "replace")
    if len(sha) != 40:
        raise RuntimeError(f"git hash-object -w -t {kind} returned a malformed id")
    return sha


# ------------------------------------------------------------------ scrubbing


def fold_with_offsets(text: str) -> tuple[str, list[int]]:
    """``scan_personal_data.fold`` plus a map from folded char to source index.

    The scanner folds the whole line and then matches maximal word runs, so a
    scrubber needs to know which original characters produced each folded
    character. Per-character folding is equivalent to whole-string folding for
    the scanner's transforms (casefold is context-free, NFKD decomposes each
    character independently, combining marks are stripped and ``ß`` becomes
    ``ss``), and the offset map makes the replacement exact.
    """
    chars: list[str] = []
    offsets: list[int] = []
    for index, char in enumerate(text):
        decomposed = unicodedata.normalize("NFKD", char.casefold())
        stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
        for folded_char in stripped.replace("ß", "ss"):
            chars.append(folded_char)
            offsets.append(index)
    return "".join(chars), offsets


def _word_spans(folded: str) -> list[tuple[int, int, str]]:
    """Maximal word runs of a folded line, exactly as ``_line_hits`` sees them."""
    return [
        (match.start(), match.end(), match.group()) for match in _WORD_RE.finditer(folded)
    ]


def _redact_spans(
    line: str, watchlist, scanner
) -> list[tuple[int, int]]:
    """Original-character spans to replace for one line (empty = clean line).

    Mirrors ``scan_personal_data._line_hits`` + ``scan_text``: unigram hits are
    suppressed for place tokens and for sanctioned names, bigram hits are
    suppressed only when both components are place tokens.
    """
    folded, offsets = fold_with_offsets(line)
    words = _word_spans(folded)
    redact: set[int] = set()
    for index, (_start, _end, word) in enumerate(words):
        if (
            word in watchlist.unigrams
            and word not in scanner.PLACE_TOKENS
            and word not in scanner.SANCTIONED_ALLOWLIST
        ):
            redact.add(index)
    for index in range(len(words) - 1):
        pair = frozenset((words[index][2], words[index + 1][2]))
        if pair in watchlist.bigrams and not pair <= scanner.PLACE_TOKENS:
            redact.add(index)
            redact.add(index + 1)
    if not redact:
        return []
    spans: list[tuple[int, int]] = []
    for index in sorted(redact):
        start_folded, end_folded, _word = words[index]
        spans.append((offsets[start_folded], offsets[end_folded - 1] + 1))
    return spans


def scrub_line(line: str, watchlist, scanner=None) -> str:
    """Replace every watchlist-matched word/pair on one line with REDACTED.

    A clean line is returned unchanged (byte-identical). The function re-scans
    its own output and re-scrubs when the placeholder creates a new adjacency,
    so a returned line is always ``scan_text``-clean; if it cannot get there in
    ``_MAX_SCRUB_PASSES`` it raises ``ScrubError`` (fail closed, name-free).
    """
    scanner = scanner or load_scanner()
    if scanner.fold(PLACEHOLDER) in watchlist.unigrams:
        raise ScrubError(
            "the fixed placeholder folds to a watchlist unigram; "
            "the watchlist must not name the placeholder"
        )
    for _ in range(_MAX_SCRUB_PASSES):
        spans = _redact_spans(line, watchlist, scanner)
        if not spans:
            return line
        for start, end in reversed(spans):
            line = line[:start] + PLACEHOLDER + line[end:]
    raise ScrubError("a line still carries a watchlist hit after scrubbing")


def scrub_text(text: str, watchlist, scanner=None) -> str:
    """Scrub a whole text payload line by line, keeping its newline structure."""
    scanner = scanner or load_scanner()
    parts = text.split("\n")
    scrubbed_parts: list[str] = []
    for part in parts:
        scrubbed = scrub_line(part, watchlist, scanner)
        if scrubbed != part and scanner.scan_text(scrubbed, watchlist):
            raise ScrubError("a scrubbed line still carries a watchlist hit")
        scrubbed_parts.append(scrubbed)
    return "\n".join(scrubbed_parts)


def rewrite_message(text: str, watchlist, scanner=None) -> str:
    """Scrub a commit/tag message and append the one-way trailer.

    The trailer is a single fixed name-free line. It is appended once (a
    message that already carries it is left alone), and the result is
    re-scanned: a trailer that itself trips the watchlist would be a
    configuration error, not a silent leak.
    """
    scanner = scanner or load_scanner()
    scrubbed = scrub_text(text, watchlist, scanner)
    if ONE_WAY_TRAILER not in scrubbed.split("\n"):
        stripped = scrubbed.rstrip("\n")
        scrubbed = (stripped + "\n\n" if stripped else "") + ONE_WAY_TRAILER + "\n"
    if scanner.scan_text(scrubbed, watchlist):
        raise ScrubError("a message still carries a watchlist hit after the trailer")
    return scrubbed


# ------------------------------------------------------------- object engine


def _header_lines(raw: bytes) -> tuple[list[bytes], bytes]:
    """Split a raw commit/tag object into header lines and message bytes."""
    header, sep, message = raw.partition(b"\n\n")
    if not sep:
        return header.split(b"\n"), b""
    return header.split(b"\n"), message


def _commit_tree(raw: bytes) -> str:
    """The ``tree`` header of one raw commit object."""
    lines, _message = _header_lines(raw)
    for line in lines:
        if line.startswith(b"tree "):
            return line[len(b"tree ") :].decode("ascii", "replace").strip()
    raise RuntimeError("a commit object has no tree header")


def _tag_target(raw: bytes) -> str:
    """The ``object`` header of one raw annotated-tag object."""
    lines, _message = _header_lines(raw)
    for line in lines:
        if line.startswith(b"object "):
            return line[len(b"object ") :].decode("ascii", "replace").strip()
    raise RuntimeError("a tag object has no object header")


def _reset_dir(path: Path) -> None:
    """Make ``path`` an absent-or-empty directory (never follows a symlink)."""
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    path.parent.mkdir(parents=True, exist_ok=True)


class TreeRewriter:
    """Memoized blob/tree rewriting for one mirror repository.

    Trees are listed once, every reachable blob is collected, blobs are
    scrubbed in one batch, and then trees are rebuilt bottom-up. ``.planning``
    entries are dropped at every level. Unchanged objects keep their original
    id, so shared subtrees are stored once and the diff stays minimal.
    """

    def __init__(self, repo: Path | str, watchlist, scanner) -> None:
        self.repo = repo
        self.watchlist = watchlist
        self.scanner = scanner
        self._entries: dict[str, list[tuple[bytes, bytes, bytes, bytes]]] = {}
        self.tree_map: dict[str, str] = {}
        self.blob_map: dict[str, str] = {}
        self.blob_shas: set[str] = set()
        self.blobs_rewritten = 0
        self.trees_rewritten = 0

    def entries(self, tree_sha: str) -> list[tuple[bytes, bytes, bytes, bytes]]:
        """Direct entries of one tree: (mode, type, object id, path) bytes."""
        cached = self._entries.get(tree_sha)
        if cached is not None:
            return cached
        result = run_git_bytes(self.repo, "ls-tree", "-z", tree_sha)
        if result.returncode != 0:
            raise RuntimeError(
                f"git ls-tree {tree_sha[:12]} failed: {_tail(result.stderr)}"
            )
        entries: list[tuple[bytes, bytes, bytes, bytes]] = []
        for record in result.stdout.split(b"\0"):
            if not record:
                continue
            meta, _, path = record.partition(b"\t")
            fields = meta.split(b" ")
            if len(fields) != 3:
                raise RuntimeError(
                    f"git ls-tree {tree_sha[:12]} returned a malformed entry"
                )
            entries.append((fields[0], fields[1], fields[2], path))
        self._entries[tree_sha] = entries
        return entries

    def collect(self, tree_sha: str) -> None:
        """Record every blob id reachable from one tree (minus .planning)."""
        stack = [tree_sha]
        seen: set[str] = set()
        while stack:
            sha = stack.pop()
            if sha in seen:
                continue
            seen.add(sha)
            for _mode, kind, object_sha, path in self.entries(sha):
                if kind == b"tree":
                    if path == b".planning":
                        continue
                    stack.append(object_sha.decode("ascii", "replace"))
                elif kind == b"blob":
                    self.blob_shas.add(object_sha.decode("ascii", "replace"))

    def rewrite_blobs(self, text_by_sha: dict[str, str]) -> None:
        """Scrub each text blob; record old->new for the ones that changed."""
        for sha in sorted(self.blob_shas):
            text = text_by_sha.get(sha)
            if text is None:  # binary/undecodable: never touched
                continue
            scrubbed = scrub_text(text, self.watchlist, self.scanner)
            if scrubbed == text:
                continue
            self.blob_map[sha] = write_object(
                self.repo, "blob", scrubbed.encode("utf-8")
            )
            self.blobs_rewritten += 1

    def rebuild(self, tree_sha: str) -> str:
        """Rewrite one tree bottom-up; return its id (original when unchanged)."""
        cached = self.tree_map.get(tree_sha)
        if cached is not None:
            return cached
        changed = False
        payload = bytearray()
        for mode, kind, object_sha, path in self.entries(tree_sha):
            if path == b".planning":
                changed = True
                continue
            new_sha = object_sha
            if kind == b"tree":
                rewritten = self.rebuild(object_sha.decode("ascii", "replace"))
                new_sha = rewritten.encode("ascii")
            elif kind == b"blob":
                new_sha = self.blob_map.get(
                    object_sha.decode("ascii", "replace"),
                    object_sha.decode("ascii", "replace"),
                ).encode("ascii")
            if new_sha != object_sha:
                changed = True
            payload += mode + b" " + kind + b" " + new_sha + b"\t" + path + b"\0"
        if not changed:
            self.tree_map[tree_sha] = tree_sha
            return tree_sha
        result = run_git_bytes(self.repo, "mktree", "-z", input_bytes=bytes(payload))
        if result.returncode != 0:
            raise RuntimeError(
                f"git mktree for {tree_sha[:12]} failed: {_tail(result.stderr)}"
            )
        new_tree = result.stdout.strip().decode("ascii", "replace")
        if len(new_tree) != 40:
            raise RuntimeError("git mktree returned a malformed tree id")
        self.tree_map[tree_sha] = new_tree
        self.trees_rewritten += 1
        return new_tree


def read_text_blobs(repo: Path | str, shas: set[str], scanner) -> dict[str, str]:
    """Batch-read blob bodies; unreadable/binary blobs are simply absent."""
    if not shas:
        return {}
    ordered = sorted(shas)
    payload = ("\n".join(ordered) + "\n").encode("utf-8")
    result = run_git_bytes(repo, "cat-file", "--batch", input_bytes=payload)
    if result.returncode != 0:
        raise RuntimeError(
            f"git cat-file --batch failed: {_tail(result.stderr)}"
        )
    return {
        sha: text for sha, text in scanner._iter_blobs_from_batch(result.stdout)
    }


def rewrite_commit_object(
    raw: bytes, new_tree: str, parent_map: dict[str, str], watchlist, scanner
) -> bytes:
    """Rebuild one raw commit object: new tree/parents, scrubbed message+trailer.

    Author/committer idents and timestamps are copied verbatim from the source
    header. ``gpgsig``/``mergetag`` headers (and their continuation lines) are
    dropped: a signature over the rewritten object cannot be valid, and a
    mergetag names a parent that no longer exists. An ``encoding`` header is
    dropped only when the message had to be re-encoded.
    """
    lines, message = _header_lines(raw)
    new_message = rewrite_message(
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
                b"parent "
                + parent_map.get(old_parent, old_parent).encode("ascii")
            )
            continue
        if line.startswith(b"gpgsig") or line.startswith(b"mergetag"):
            skip_continuation = True
            continue
        if line.startswith(b"encoding ") and message_changed:
            continue
        out.append(line)
    if not out or not out[0].startswith(b"tree "):
        raise RuntimeError("a commit object does not start with a tree header")
    return b"\n".join(out) + b"\n\n" + new_message


def rewrite_tag_object(
    raw: bytes, new_target: str, watchlist, scanner
) -> bytes:
    """Rebuild an annotated tag: re-point its object, scrub its message.

    The ``tag`` and ``tagger`` headers (and their idents/dates) are preserved
    verbatim; a ``gpgsig`` is dropped because it cannot survive the rewrite.
    """
    lines, message = _header_lines(raw)
    new_message = scrub_text(message.decode("utf-8", "replace"), watchlist, scanner)
    out: list[bytes] = []
    skip_continuation = False
    seen_object = False
    for line in lines:
        if skip_continuation and line.startswith(b" "):
            continue
        skip_continuation = False
        if line.startswith(b"object "):
            out.append(b"object " + new_target.encode("ascii"))
            seen_object = True
            continue
        if line.startswith(b"gpgsig"):
            skip_continuation = True
            continue
        out.append(line)
    if not seen_object:
        raise RuntimeError("a tag object has no object header")
    return b"\n".join(out) + b"\n\n" + new_message.encode("utf-8")


def rewrite_ref_targets(
    repo: Path | str,
    refs: dict[str, str],
    commit_map: dict[str, str],
    tree_map: dict[str, str],
    blob_map: dict[str, str],
    watchlist,
    scanner,
) -> tuple[dict[str, str], int]:
    """Compute the rewritten target of every ref; re-create annotated tags.

    Returns the new ref map and the number of annotated tag objects actually
    re-created (an unchanged tag message and target re-hashes to the same id).
    """
    new_refs: dict[str, str] = {}
    tags_recreated = 0
    for refname, old in sorted(refs.items()):
        kind = object_type(repo, old)
        if kind == "commit":
            new_refs[refname] = commit_map.get(old, old)
        elif kind == "tree":
            new_refs[refname] = tree_map.get(old, old)
        elif kind == "blob":
            new_refs[refname] = blob_map.get(old, old)
        elif kind == "tag":
            raw = read_object(repo, "tag", old)
            old_target = _tag_target(raw)
            new_target = commit_map.get(
                old_target,
                tree_map.get(old_target, blob_map.get(old_target, old_target)),
            )
            new_raw = rewrite_tag_object(raw, new_target, watchlist, scanner)
            new_tag = write_object(repo, "tag", new_raw)
            new_refs[refname] = new_tag
            if new_tag != old:
                tags_recreated += 1
        else:
            new_refs[refname] = old
    return new_refs, tags_recreated


# --------------------------------------------------------------- refs and guard


def _delete_rewrite_namespace(root: Path | str) -> None:
    """Remove the temporary ``refs/rewrite/*`` namespace after applying."""
    listing = run_git(root, "for-each-ref", "--format=%(refname)", "refs/rewrite")
    if listing.returncode != 0:
        raise RuntimeError(
            f"git for-each-ref refs/rewrite failed: {_tail(listing.stderr)}"
        )
    names = [line.strip() for line in listing.stdout.splitlines() if line.strip()]
    if not names:
        return
    payload = "".join(f"delete {name}\n" for name in names).encode("utf-8")
    result = run_git_bytes(root, "update-ref", "--stdin", input_bytes=payload)
    if result.returncode != 0:
        raise RuntimeError(
            f"git update-ref --stdin (delete refs/rewrite) failed: "
            f"{_tail(result.stderr)}"
        )


def fetch_and_apply_refs(
    root: Path | str,
    mirror: Path | str,
    mirror_refs: dict[str, str],
    new_refs: dict[str, str],
    expected_refs: dict[str, str],
) -> tuple[int, list[str]]:
    """Apply rewritten refs back through a temp namespace (D009's shape).

    Each ``update-ref`` carries the expected old id, so a ref that moved after
    the pre-flight gate makes the update fail instead of clobbering it. Failures
    are returned (never raised) so the caller can still run the post-flight
    guard and report the mixed state; the temporary namespace is always removed.
    """
    failures: list[str] = []
    updated = 0
    try:
        current = {
            name: sha
            for name, sha in read_refs(root).items()
            if not name.startswith("refs/rewrite/")
        }
        if current != expected_refs:
            raise RuntimeError(
                "refs moved since the pre-flight gate; refusing to apply"
            )
        fetch = run_git(
            root, "fetch", "--no-tags", str(mirror), "+refs/*:refs/rewrite/*"
        )
        if fetch.returncode != 0:
            raise RuntimeError(
                f"git fetch from the mirror failed: {_tail(fetch.stderr)}"
            )
        fetched_refs = {
            name: sha
            for name, sha in read_refs(root).items()
            if name.startswith("refs/rewrite/")
        }
        for refname in sorted(mirror_refs):
            key = "refs/rewrite/" + refname[len("refs/") :]
            fetched = fetched_refs.get(key)
            if fetched is None:
                raise RuntimeError(f"the fetch did not deliver {refname}")
            if fetched != new_refs[refname]:
                raise RuntimeError(
                    f"the fetched object for {refname} is not the rewritten object"
                )
            old = mirror_refs[refname]
            if fetched == old:
                continue
            result = run_git(root, "update-ref", refname, fetched, old)
            if result.returncode != 0:
                raise RuntimeError(
                    f"git update-ref {refname} failed: {_tail(result.stderr)}"
                )
            updated += 1
    except RuntimeError as exc:
        failures.append(str(exc))
    finally:
        try:
            _delete_rewrite_namespace(root)
        except RuntimeError as exc:
            failures.append(str(exc))
    return updated, failures


def reachable_object_shas(repo: Path | str) -> set[str]:
    """Every object id reachable from every ref and HEAD."""
    result = run_git(repo, "rev-list", "--all", "--objects")
    if result.returncode != 0:
        raise RuntimeError(
            f"git rev-list --all --objects failed: {_tail(result.stderr)}"
        )
    return {
        line.split(" ", 1)[0] for line in result.stdout.splitlines() if line.strip()
    }


def live_assertions(repo: Path | str) -> list[str]:
    """The scanner's two structural assertions, bounded (timeouts, -C).

    ``scan_personal_data.history_assertions`` is cwd-bound and runs git without
    ``-C`` or a timeout; this is the same two checks with the apply tool's
    subprocess discipline: no commit tree holds a ``.planning`` entry, and no
    remote is configured (the R002 no-push guard).
    """
    failures: list[str] = []
    for commit in rev_list_all(repo):
        result = run_git(repo, "ls-tree", commit, "--", ".planning")
        if result.returncode != 0:
            raise RuntimeError(
                f"git ls-tree {commit[:12]} failed: {_tail(result.stderr)}"
            )
        if result.stdout.strip():
            failures.append(f"commit {commit[:12]} still contains .planning entries")
    remotes = run_git(repo, "remote")
    if remotes.returncode != 0:
        raise RuntimeError(f"git remote failed: {_tail(remotes.stderr)}")
    names = remotes.stdout.split()
    if names:
        failures.append(
            f"configured remotes exist (R002 no-push guard): {names}"
        )
    return failures


# --------------------------------------------------------------- pre-flight


@dataclass
class PreflightReport:
    """Everything the read-only gate learned; ``failures`` empty means green."""

    repo: Path
    bundle: Path
    watchlist_path: Path
    inventory_path: Path
    scope_path: Path
    skipped: bool = False
    backup_ok: bool = False
    dry_run_ok: bool = False
    watchlist_unigrams: int = 0
    watchlist_bigrams: int = 0
    refs: dict[str, str] = field(default_factory=dict)
    commits: frozenset[str] = frozenset()
    anchor: str = ""  # full sha of the confirmed full-name blob
    in_scope_blobs: dict[str, str] = field(default_factory=dict)  # 12-hex -> full
    assertions: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures


def run_preflight(
    repo: Path | str = ".",
    watchlist: Path | str = DEFAULT_WATCHLIST,
    inventory: Path | str = DEFAULT_INVENTORY,
    scope: Path | str = DEFAULT_SCOPE,
    bundle: Path | str = DEFAULT_BUNDLE,
    required_refs: tuple[str, ...] = DEFAULT_REQUIRED_REFS,
) -> PreflightReport:
    """Re-prove the S01 gates plus the structural assertions, read-only.

    Raises ``UsageError`` for caller mistakes (not a work tree, unreadable
    document). Every gate problem is recorded in ``report.failures`` so the
    caller can return exit code 1 without mutating anything.
    """
    root = repo_root(repo)
    report = PreflightReport(
        repo=root,
        bundle=_resolve(root, bundle),
        watchlist_path=_resolve(root, watchlist),
        inventory_path=_resolve(root, inventory),
        scope_path=_resolve(root, scope),
    )

    backup_module = load_backup_module()
    backup = None
    try:
        backup = backup_module.run_backup(
            root,
            report.bundle,
            verify_only=True,
            required_refs=tuple(required_refs),
        )
    except backup_module.UsageError as exc:
        raise UsageError(str(exc)) from exc
    except RuntimeError as exc:
        report.failures.append(f"bundle: {exc}")
    if backup is not None:
        report.backup_ok = backup.ok
        report.failures.extend(f"bundle: {problem}" for problem in backup.failures)

    dry_module = load_dry_run_module()
    scanner = load_scanner()
    dry = None
    try:
        dry = dry_module.run_dry_run(
            root,
            watchlist=report.watchlist_path,
            inventory=report.inventory_path,
            scope=report.scope_path,
            scanner=scanner,
        )
    except dry_module.UsageError as exc:
        raise UsageError(str(exc)) from exc
    except RuntimeError as exc:
        report.failures.append(f"dry-run: {exc}")
    if dry is not None:
        report.dry_run_ok = dry.ok
        report.skipped = dry.skipped
        report.watchlist_unigrams = dry.watchlist_unigrams
        report.watchlist_bigrams = dry.watchlist_bigrams
        report.failures.extend(f"dry-run: {problem}" for problem in dry.failures)
        if dry.anchor_resolution is not None:
            report.anchor = dry.anchor_resolution.blob
        report.in_scope_blobs = dict(dry.resolved_blobs)

    if report.skipped:
        # The scanner's own convention: a fresh clone carries no watchlist, so
        # no gate can measure it. Skip loudly (exit 0) and never mutate.
        report.failures.clear()
        return report

    try:
        report.refs = read_refs(root)
        report.commits = frozenset(rev_list_all(root))
    except RuntimeError as exc:
        report.failures.append(str(exc))

    try:
        report.assertions = live_assertions(root)
    except RuntimeError as exc:
        report.failures.append(str(exc))
    report.failures.extend(f"assertion: {problem}" for problem in report.assertions)
    return report


# ------------------------------------------------------------------- the pass


@dataclass(frozen=True)
class SurfaceRun:
    """One scanner-CLI acceptance surface, reduced to its count (name-free)."""

    mode: str
    exit_code: int | None
    hits: int | None
    timed_out: bool = False

    @property
    def clean(self) -> bool:
        return self.exit_code == 0 and self.hits == 0


def run_scanner_surface(
    repo: Path | str,
    scanner_path: Path | str,
    watchlist_path: Path | str,
    mode: str,
    timeout: int | None = None,
) -> SurfaceRun:
    """Run one scanner CLI mode in ``repo`` and keep only its hit count.

    The scanner prints one line per hit (source, line number and the matched
    token). That output is captured and discarded: only the trailing
    ``N hit(s)`` summary is read, so the apply tool stays name-free even when a
    post-flight surface is not clean.
    """
    limit = GIT_TIMEOUT_SECONDS if timeout is None else timeout
    command = [sys.executable, str(scanner_path), f"--{mode}"]
    if watchlist_path is not None:
        command.extend(["--watchlist", str(watchlist_path)])
    try:
        proc = subprocess.run(
            command, cwd=str(repo), capture_output=True, text=True, timeout=limit
        )
    except FileNotFoundError as exc:  # pragma: no cover - environment guard
        raise RuntimeError(
            "python interpreter not found for the scanner subprocess"
        ) from exc
    except subprocess.TimeoutExpired:
        return SurfaceRun(mode, None, None, timed_out=True)
    match = _SURFACE_SUMMARY_RE[mode].search(proc.stdout)
    hits = int(match.group(1)) if match else None
    return SurfaceRun(mode, proc.returncode, hits)


def _check_surface(run: SurfaceRun | None, report: "ApplyReport") -> None:
    """Record a post-flight surface failure (a clean run records nothing)."""
    if run is None:
        return
    if run.timed_out:
        report.failures.append(f"post-flight --{run.mode} timed out")
    elif run.exit_code != 0:
        report.failures.append(f"post-flight --{run.mode} exited {run.exit_code}")
    elif run.hits is None:
        report.failures.append(f"post-flight --{run.mode} printed no hit count")
    elif run.hits != 0:
        report.failures.append(
            f"post-flight --{run.mode} still reports {run.hits} hit(s)"
        )


def run_postflight(
    root: Path | str,
    scanner_path: Path | str,
    preflight: PreflightReport,
    report: "ApplyReport",
) -> None:
    """The full post-rewrite guard: five surfaces plus the one-way proof."""
    report.history = run_scanner_surface(
        root, scanner_path, preflight.watchlist_path, "history"
    )
    report.messages = run_scanner_surface(
        root, scanner_path, preflight.watchlist_path, "messages"
    )
    report.tree = run_scanner_surface(
        root, scanner_path, preflight.watchlist_path, "tree"
    )
    report.all_objects = run_scanner_surface(
        root, scanner_path, preflight.watchlist_path, "all-objects"
    )
    for run in (report.history, report.messages, report.tree):
        _check_surface(run, report)

    try:
        report.assertions = live_assertions(root)
    except RuntimeError as exc:
        report.failures.append(str(exc))
    report.failures.extend(
        f"post-flight assertion: {problem}" for problem in report.assertions
    )

    try:
        post_commits = frozenset(rev_list_all(root))
        reachable = reachable_object_shas(root)
    except RuntimeError as exc:
        report.failures.append(str(exc))
        return

    report.post_commit_count = len(post_commits)
    if not post_commits:
        report.failures.append("the rewritten repository reaches no commits")
    report.one_way = bool(post_commits) and not (preflight.commits & post_commits)
    if post_commits and not report.one_way:
        overlap = preflight.commits & post_commits
        report.failures.append(
            "the one-way proof failed: "
            f"{len(overlap)} pre-rewrite commit id(s) are still reachable"
        )
    if len(post_commits) != len(preflight.commits):
        report.failures.append(
            "the reachable commit count changed: "
            f"{len(preflight.commits)} -> {len(post_commits)}"
        )

    report.anchor_gone = bool(preflight.anchor) and preflight.anchor not in reachable
    if preflight.anchor and not report.anchor_gone:
        report.failures.append(
            f"confirmed full-name blob {preflight.anchor[:12]} is still reachable"
        )
    survivors = set(preflight.in_scope_blobs.values()) & reachable
    report.in_scope_gone = not survivors
    if survivors:
        report.failures.append(
            f"{len(survivors)} in-scope blob id(s) are still reachable"
        )


@dataclass
class ApplyReport:
    """Everything the pass did; ``ok`` means applied and every guard green."""

    repo: Path
    mirror: Path
    preflight: PreflightReport | None = None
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
    history: SurfaceRun | None = None
    messages: SurfaceRun | None = None
    tree: SurfaceRun | None = None
    all_objects: SurfaceRun | None = None
    assertions: list[str] = field(default_factory=list)
    anchor_gone: bool = False
    in_scope_gone: bool = False
    failures: list[str] = field(default_factory=list)
    mirror_kept: bool = False

    @property
    def ok(self) -> bool:
        return self.applied and not self.failures


def _rewrite_mirror(
    root: Path,
    mirror_path: Path,
    preflight: PreflightReport,
    watchlist,
    scanner,
    report: ApplyReport,
) -> None:
    """Clone, rewrite every reachable object, apply refs and run the guard."""
    clone = run_git(
        mirror_path.parent,
        "clone",
        "--mirror",
        "--quiet",
        str(root),
        str(mirror_path),
    )
    if clone.returncode != 0:
        raise RuntimeError(f"git clone --mirror failed: {_tail(clone.stderr)}")

    mirror_refs = read_refs(mirror_path)
    if mirror_refs != preflight.refs:
        raise RuntimeError(
            "the mirror ref map differs from the live ref map; refusing to rewrite"
        )

    order = rev_list_all(mirror_path, reverse_topo=True)
    if set(order) != set(preflight.commits):
        raise RuntimeError(
            "the mirror does not reach the same commit set as the checkout; "
            "refusing to rewrite (a detached or unreferenced tip would survive)"
        )
    report.mirrored_commits_match = True

    # Pass 1: enumerate every commit tree and every reachable blob.
    trees: dict[str, str] = {}
    rewriter = TreeRewriter(mirror_path, watchlist, scanner)
    for sha in order:
        tree_sha = _commit_tree(read_object(mirror_path, "commit", sha))
        trees[sha] = tree_sha
        rewriter.collect(tree_sha)

    # Pass 2: scrub blobs in one batch, then rebuild trees lazily.
    rewriter.rewrite_blobs(
        read_text_blobs(mirror_path, rewriter.blob_shas, scanner)
    )
    report.blobs_rewritten = rewriter.blobs_rewritten

    # Pass 3: rebuild commits oldest-first so every parent is already mapped.
    commit_map: dict[str, str] = {}
    for sha in order:
        raw = read_object(mirror_path, "commit", sha)
        new_tree = rewriter.rebuild(trees[sha])
        new_raw = rewrite_commit_object(
            raw, new_tree, commit_map, watchlist, scanner
        )
        new_sha = write_object(mirror_path, "commit", new_raw)
        commit_map[sha] = new_sha
        if new_sha != sha:
            report.commits_rewritten += 1
    report.trees_rewritten = rewriter.trees_rewritten

    new_refs, tags_recreated = rewrite_ref_targets(
        mirror_path,
        mirror_refs,
        commit_map,
        rewriter.tree_map,
        rewriter.blob_map,
        watchlist,
        scanner,
    )
    report.tags_recreated = tags_recreated

    # Point the mirror's own refs at the rewritten objects so the fetch below
    # has something to name (a dangling object cannot be fetched by refspec).
    for refname, new in sorted(new_refs.items()):
        if new == mirror_refs[refname]:
            continue
        result = run_git(mirror_path, "update-ref", refname, new)
        if result.returncode != 0:
            raise RuntimeError(
                f"mirror update-ref {refname} failed: {_tail(result.stderr)}"
            )

    updated, apply_failures = fetch_and_apply_refs(
        root, mirror_path, mirror_refs, new_refs, preflight.refs
    )
    report.refs_updated = updated
    report.failures.extend(apply_failures)

    run_postflight(
        root, Path(scanner.__file__).resolve(), preflight, report
    )


def run_apply(
    repo: Path | str = ".",
    watchlist: Path | str = DEFAULT_WATCHLIST,
    inventory: Path | str = DEFAULT_INVENTORY,
    scope: Path | str = DEFAULT_SCOPE,
    bundle: Path | str = DEFAULT_BUNDLE,
    mirror_dir: Path | str = DEFAULT_MIRROR,
    required_refs: tuple[str, ...] = DEFAULT_REQUIRED_REFS,
    keep_mirror: bool = False,
) -> ApplyReport:
    """Run the gated one-way pass (pre-flight first; stop before mutating)."""
    root = repo_root(repo)
    mirror_path = _resolve(root, mirror_dir)
    preflight = run_preflight(
        root,
        watchlist=watchlist,
        inventory=inventory,
        scope=scope,
        bundle=bundle,
        required_refs=required_refs,
    )
    report = ApplyReport(
        repo=root,
        mirror=mirror_path,
        preflight=preflight,
        pre_commit_count=len(preflight.commits),
    )
    if preflight.skipped:
        report.skipped = True
        return report
    if not preflight.ok:
        report.failures.append(
            "pre-flight gate is not green; rewrite not started"
        )
        return report

    scanner = load_scanner()
    parsed = scanner.load_watchlist(preflight.watchlist_path)
    if parsed is None or parsed.is_empty:
        report.skipped = True
        return report

    backup_module = load_backup_module()
    try:
        mirror_path = backup_module.ensure_writable_target(
            root, mirror_path, "mirror"
        )
    except backup_module.UsageError as exc:
        raise UsageError(str(exc)) from exc
    report.mirror = mirror_path
    try:
        _reset_dir(mirror_path)
    except OSError as exc:
        raise RuntimeError(
            f"cannot clear the mirror directory {mirror_path}: {exc.strerror or exc}"
        ) from exc

    try:
        _rewrite_mirror(root, mirror_path, preflight, parsed, scanner, report)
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
            # A green pass stays green: a leftover scratch clone is harmless
            # and is reported, not turned into a restore instruction.
            report.mirror_kept = True
    return report


# -------------------------------------------------------------------- output


def format_preflight(report: PreflightReport) -> list[str]:
    """Name-free pre-flight summary: counts, ids and ref counts only."""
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
        f"{GATE}: dry-run {'ok' if report.dry_run_ok else 'FAILED'} "
        f"refs {len(report.refs)} commits {len(report.commits)} "
        f"in-scope-blobs {len(report.in_scope_blobs)}"
    )
    if report.anchor:
        lines.append(f"{GATE}: confirmed-blob {report.anchor[:12]}")
    lines.append(
        f"{GATE}: structural-assertions {len(report.assertions)} failure(s)"
    )
    lines.append(f"{GATE}: result {'ok' if report.ok else 'stop'}")
    return lines


def format_apply(report: ApplyReport) -> list[str]:
    """Name-free apply summary: counts, ids and ref names only."""
    lines: list[str] = []
    if report.preflight is not None:
        lines.extend(format_preflight(report.preflight))
    if report.skipped:
        lines.append(f"{GATE}: result skipped-watchlist-absent")
        return lines
    if report.preflight is not None and not report.preflight.ok:
        return lines
    lines.append(
        f"{GATE}: mirror {report.mirror} "
        f"cloned {'yes' if report.mirrored_commits_match else 'no'}"
    )
    lines.append(
        f"{GATE}: rewrote blobs {report.blobs_rewritten} "
        f"trees {report.trees_rewritten} commits {report.commits_rewritten} "
        f"tags {report.tags_recreated} refs {report.refs_updated}"
    )
    lines.append(
        f"{GATE}: one-way {'yes' if report.one_way else 'no'} "
        f"commits {report.pre_commit_count} -> {report.post_commit_count}"
    )
    for run in (
        report.history,
        report.messages,
        report.tree,
        report.all_objects,
    ):
        if run is None:
            continue
        hits = "unknown" if run.hits is None else str(run.hits)
        exit_text = "timeout" if run.timed_out else str(run.exit_code)
        suffix = " (report-only)" if run.mode == "all-objects" else ""
        lines.append(
            f"{GATE}: post-flight --{run.mode} exit {exit_text} "
            f"hits {hits}{suffix}"
        )
    if report.all_objects is not None and report.all_objects.hits:
        # The object database still holds the pre-rewrite objects until git's
        # own housekeeping prunes them; no ref reaches them any more (proven by
        # the in-scope absence check below), so this is report-only.
        lines.append(
            f"{GATE}: note {report.all_objects.hits} report-only hit(s) are "
            "unreachable pre-rewrite objects awaiting git's own gc"
        )
    lines.append(
        f"{GATE}: post-flight assertions {len(report.assertions)} failure(s)"
    )
    lines.append(
        f"{GATE}: confirmed-blob absent "
        f"{'yes' if report.anchor_gone else 'no'}"
    )
    lines.append(
        f"{GATE}: in-scope-blobs absent {'yes' if report.in_scope_gone else 'no'}"
    )
    lines.append(f"{GATE}: trailer {ONE_WAY_TRAILER}")
    lines.append(f"{GATE}: mirror kept {'yes' if report.mirror_kept else 'no'}")
    lines.append(f"{GATE}: result {'ok' if report.ok else 'stop'}")
    return lines


def _skip_message(watchlist_path: Path | str) -> str:
    return (
        f"{GATE}: SKIPPED (loud): no watchlist directives at "
        f"{watchlist_path} -- the rewrite needs the operator watchlist, so it "
        "cannot measure this checkout. Fresh clones are expected to be in "
        "this state; on the machine that generated the watchlist its absence "
        "is the failure signal. Exiting 0 (scanner convention); rewrite not "
        "started."
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "M059 gate 3: gated one-way INV-05 history rewrite. The default "
            "mode is a read-only pre-flight gate (bundle re-verify, dry-run "
            "map, structural assertions); --apply executes the rewrite in a "
            "mirror clone and re-runs every acceptance surface afterwards."
        )
    )
    parser.add_argument("--repo", default=".", help="work tree to rewrite")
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
        "--bundle",
        default=DEFAULT_BUNDLE,
        help=f"S01 bundle to re-verify, relative to --repo (default {DEFAULT_BUNDLE})",
    )
    parser.add_argument(
        "--mirror-dir",
        default=DEFAULT_MIRROR,
        help=f"mirror clone path, relative to --repo (default {DEFAULT_MIRROR})",
    )
    parser.add_argument(
        "--require-ref",
        action="append",
        dest="require_refs",
        default=None,
        metavar="REFNAME",
        help="fail unless this ref is in the bundle and moves (repeatable)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="execute the rewrite after the pre-flight gate",
    )
    parser.add_argument(
        "--keep-mirror",
        action="store_true",
        help="keep the rewritten mirror clone for inspection",
    )
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse already printed usage
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE

    required_refs = (
        tuple(args.require_refs) if args.require_refs else DEFAULT_REQUIRED_REFS
    )
    options = dict(
        watchlist=args.watchlist,
        inventory=args.inventory,
        scope=args.scope,
        bundle=args.bundle,
        required_refs=required_refs,
    )

    if not args.apply:
        try:
            preflight = run_preflight(args.repo, **options)
        except UsageError as exc:
            print(f"{GATE}: usage error: {exc}", file=sys.stderr)
            return EXIT_USAGE
        except RuntimeError as exc:
            print(f"{GATE}: FAIL {exc}", file=sys.stderr)
            print(f"{GATE}: stop condition; do not rewrite", file=sys.stderr)
            return EXIT_STOP

        if preflight.skipped:
            print(_skip_message(preflight.watchlist_path), file=sys.stderr)
        for line in format_preflight(preflight):
            print(line)
        for failure in preflight.failures:
            print(f"{GATE}: FAIL {failure}", file=sys.stderr)
        if not preflight.ok:
            print(f"{GATE}: stop condition; do not rewrite", file=sys.stderr)
            return EXIT_STOP
        print(f"{GATE}: rewrite not started (no --apply)")
        return EXIT_OK

    try:
        report = run_apply(
            args.repo,
            mirror_dir=args.mirror_dir,
            keep_mirror=args.keep_mirror,
            **options,
        )
    except UsageError as exc:
        print(f"{GATE}: usage error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except RuntimeError as exc:
        # A git-level failure outside the per-step checks (a bundle re-verify
        # timeout, git missing) is still a stop condition before mutation.
        print(f"{GATE}: FAIL {exc}", file=sys.stderr)
        print(f"{GATE}: stop condition; do not rewrite", file=sys.stderr)
        return EXIT_STOP

    if report.skipped:
        watchlist_path = (
            report.preflight.watchlist_path
            if report.preflight is not None
            else Path(DEFAULT_WATCHLIST)
        )
        print(_skip_message(watchlist_path), file=sys.stderr)
    for line in format_apply(report):
        print(line)
    if report.preflight is not None:
        for failure in report.preflight.failures:
            print(f"{GATE}: FAIL {failure}", file=sys.stderr)
    for failure in report.failures:
        print(f"{GATE}: FAIL {failure}", file=sys.stderr)

    if report.skipped:
        return EXIT_OK
    if report.ok:
        print(
            f"{GATE}: rewrite applied and every guard is green; rollback is "
            "restoring from the S01 bundle, never an automatic mutation"
        )
        print(
            f"{GATE}: the worktree is unchanged; refresh the index/worktree "
            "from the rewritten HEAD at your discretion"
        )
        return EXIT_OK

    mutated = report.applied or report.mirror_kept
    if mutated:
        bundle = report.preflight.bundle if report.preflight else DEFAULT_BUNDLE
        print(
            f'{GATE}: FAIL rewrite incomplete; restore from {bundle} (no auto-restore)',
            file=sys.stderr,
        )
    else:
        print(f"{GATE}: stop condition; do not rewrite", file=sys.stderr)
    return EXIT_STOP


if __name__ == "__main__":
    sys.exit(main())


