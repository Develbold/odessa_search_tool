"""Ground-truth regression check: one name-free, source-bound line that a
milestone can record as Contract verification evidence (M038/S02).

The verdict-ground-truth gate (``scripts/verdict_ground_truth_gate.py``,
docs/open_tasks.md section 32) already replays the current algorithm from
the warm cache with structurally zero live requests and reds the floor gate
if any reviewer-confirmed fact is lost.  What it does not do is present its
outcome as a single reproducible artifact a milestone can pin.  This wrapper
closes that last mile:

1. **Discover the reviewed corpus, never hardcode it.**  The newest
   ``odessa_results/*_review.json`` whose sibling verdicts sidecar actually
   exists wins (``gate.store_path_for_index`` -- the same sibling-name
   derivation the store uses).  A newer index with no sidecar is skipped, so
   a stray re-export cannot shadow the reviewed corpus.
2. **Fail loudly where the corpus is unreachable (MEM079).**  The reviewed
   corpus and the warm ``.odessa_cache`` are gitignored operator state that
   exists only on the main checkout.  A missing corpus, a missing sidecar or
   a missing cache exits 2 with an explicit MEM079 message and *no* JSON
   line -- this wrapper can never report a green ground-truth run it did not
   measure.  A worktree or CI worker that runs it gets a red, not a pass.
3. **Run the gate through its own CLI surface.**  The subject is read from
   the index's ``subject`` object and handed to ``gate.parse_args`` +
   ``gate.run_and_evaluate``, so the wrapper has no second copy of the
   replay/compare logic and cannot drift from the gate (or from the
   corpus-gated test, which drives the same two entry points).
4. **Emit one JSON line** --
   ``{"source_revision": "sha256:<hex>", "floor_green": <bool>,
   "counts": {...}}`` -- where ``counts`` is exactly ``GateResult.as_counts()``
   and ``source_revision`` is the sha256 of the repository's
   ``git ls-files -s`` output.  Exit code 0 means the floor gate is green,
   1 means it is red (the JSON line is still printed, so a red run leaves
   evidence rather than silence), 2 means the check could not run.

INV-05: stdout is name-free -- counts, a digest and a boolean only.  The
real names, export base name and per-fact detail stay in the gitignored
replay output dir, which defaults to a fresh tmp dir outside the tracked
tree; only the single JSON line is printed.

Honest caveat about ``source_revision``: it digests the tracked *index*
(``git ls-files -s``), not the working tree, so an unstaged edit does not
move it.  It binds "which tracked file set produced this run"; when a
milestone validation tool reports its own source revision and the two
disagree, the tool's value is authoritative (its snapshot hashes file
contents) -- record that one rather than this digest.  Keeping this field
here is what makes the artifact self-describing without a second tool.

Usage (main checkout, docs/open_tasks.md section 32):

    python scripts/ground_truth_check.py

Optional overrides: ``--results-dir``, ``--cache-dir``, ``--output-dir``
(defaults to a fresh tmp dir), ``--contact`` and the three crawl-shape
limits.  ``--on-miss abort`` is not optionable: the whole point is that the
replay issues no live request and degrades honestly.

This module is stdlib-only apart from the repo's own gate module.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

# Ensure the worktree source is found before an editable install that may
# point at another checkout (same preamble as scripts/compare_search_order.py,
# scripts/reexport_cache_only.py and scripts/verdict_ground_truth_gate.py).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts import verdict_ground_truth_gate as gate  # noqa: E402

PROG = "ground_truth_check"

# Exit codes: the gate's own convention (0 green / 1 red) plus a distinct
# setup failure so a caller can never mistake "could not run" for "red".
EXIT_OK = 0
EXIT_RED = 1
EXIT_SETUP = 2

# The operator crawl shape recorded in docs/open_tasks.md section 32: the
# replay must use the flags that warmed the cache, or the honest
# ``--on-miss abort`` reds as a cache miss instead of measuring the gate.
DEFAULT_TREE_DEPTH = 1
DEFAULT_MAX_GENERATIONS = 5
DEFAULT_MAX_REQUESTS = 5000

# A placeholder contact: the replay's raising-sentinel session issues no live
# request, so no real contact is ever needed (INV-05).
PLACEHOLDER_CONTACT = "ground-truth-check@example.invalid"

ABSENT_CORPUS_MESSAGE = (
    "MEM079: no reviewed corpus discovered -- no odessa_results/*_review.json "
    "with a live *_review_verdicts.jsonl sidecar exists under the requested "
    "results dir. The reviewed corpus is gitignored operator state that lives "
    "only on the main checkout; this check refuses to report a ground-truth "
    "run it did not measure (a fresh clone or CI worker must never record a "
    "green result). Run it from the main checkout that holds the corpus."
)

ABSENT_CACHE_MESSAGE = (
    "MEM079: the warm cache directory is absent -- a zero-request replay "
    "cannot run without the gitignored .odessa_cache the reviewed corpus was "
    "crawled into. The check refuses to report a green ground-truth run from "
    "an environment that cannot measure it. Restore the operator cache (main "
    "checkout) and re-run."
)


class SetupError(RuntimeError):
    """A precondition failed: the check cannot measure, so it must not pass."""


# ----------------------------------------------------------------------
# Corpus discovery
# ----------------------------------------------------------------------


def discover_corpus(results_dir: Path | str) -> Path | None:
    """The newest ``*_review.json`` under *results_dir* whose verdicts
    sidecar exists, or ``None`` when there is no reviewed corpus.

    Only indexes with a live sidecar are candidates: a re-export with no
    verdicts is not reviewed ground truth, and letting a newer stray export
    shadow the reviewed one would compare against the wrong baseline.  The
    newest candidate wins (the operator may hold several reviewed exports).
    """
    results_path = Path(results_dir)
    if not results_path.is_dir():
        return None
    candidates = [
        index
        for index in results_path.glob("*_review.json")
        if gate.store_path_for_index(index).exists()
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def read_subject(index_path: Path | str) -> tuple[str, str]:
    """The reviewed subject's (given, surname) from the index's own
    ``subject`` object.

    An unreadable, non-JSON or subject-less index is a setup failure: the
    wrapper never guesses a subject (a wrong subject would replay someone
    else's crawl and could look green by accident).  Messages stay
    name-free -- they identify the problem, never the person."""
    try:
        data = json.loads(Path(index_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SetupError(
            "the discovered review index is unreadable or not valid JSON "
            f"({type(exc).__name__}); refusing to guess the reviewed subject."
        ) from exc
    subject = data.get("subject") if isinstance(data, dict) else None
    if not isinstance(subject, dict):
        raise SetupError(
            "the discovered review index carries no 'subject' object; "
            "refusing to guess the reviewed subject."
        )
    given = subject.get("given")
    surname = subject.get("surname")
    if not (
        isinstance(given, str)
        and given.strip()
        and isinstance(surname, str)
        and surname.strip()
    ):
        raise SetupError(
            "the discovered review index's 'subject' has no usable given/surname; "
            "refusing to guess the reviewed subject."
        )
    return given.strip(), surname.strip()


# ----------------------------------------------------------------------
# Output dir handling (the replay writes the export, sidecar seed and report
# there; on the main checkout that must never be the corpus dir itself)
# ----------------------------------------------------------------------


def validate_output_dir_argument(raw: str | None) -> Path | None:
    """Validate the ``--output-dir`` argument without creating anything.

    ``None`` means "use a fresh tmp dir".  An empty/whitespace argument or a
    path that exists but is not a directory is a setup failure -- both are
    caller typos, and silently substituting a tmp dir would hide them.
    """
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        raise SetupError(
            "--output-dir was given but is empty; omit the flag to use a fresh "
            "tmp dir, or pass a writable directory path."
        )
    path = Path(text)
    if path.exists() and not path.is_dir():
        raise SetupError(
            "--output-dir exists but is not a directory; pass a directory path "
            "(the replay writes the export and its report there)."
        )
    return path


def materialize_output_dir(path: Path | None) -> Path:
    """Create/return the replay output dir.

    A tmp dir is used when the flag was omitted so the tracked tree is never
    written to.  A caller-supplied path is created (parents included) and
    must be writable -- otherwise the gate would fail later with a less
    honest error.
    """
    if path is None:
        return Path(tempfile.mkdtemp(prefix="odessa-ground-truth-check-"))
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SetupError(
            f"--output-dir could not be created ({type(exc).__name__}); pass a "
            "writable directory path."
        ) from exc
    if not os.access(path, os.W_OK):
        raise SetupError("--output-dir is not writable; pass a writable directory path.")
    return path


def ensure_output_dir_is_not_the_corpus(output_dir: Path, index_path: Path) -> None:
    """Refuse to replay into the reviewed corpus's own directory.

    The gate seeds the previous export into the output dir by copying the
    original index onto ``<base>_review.json``; with output dir == corpus dir
    that copy is a same-file copy (an obscure ``SameFileError``) and, worse,
    a future base-name mismatch could overwrite reviewed operator state.  A
    clear refusal is the safe failure.
    """
    resolved_output = Path(output_dir).resolve()
    corpus_dir = Path(index_path).resolve().parent
    if resolved_output == corpus_dir:
        raise SetupError(
            "refusing to use the reviewed corpus's own directory as --output-dir: "
            "the replay writes the replayed export and seeds the original index "
            "there, which must never touch reviewed operator state. Pass a tmp "
            "or other writable directory."
        )


# ----------------------------------------------------------------------
# Source binding
# ----------------------------------------------------------------------


def source_revision(repo_root: Path | str) -> str:
    """``sha256:<hex>`` over the repository's ``git ls-files -s`` output.

    Digests the raw bytes of git's tracked-index listing (mode, blob id,
    stage, path), so the same tracked file set always yields the same
    revision regardless of locale or working-tree noise.  A missing git
    binary or a non-repository path raises ``SetupError``: a check without a
    source binding is not evidence and must not pass as if it were.
    """
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files", "-s"],
            capture_output=True,
        )
    except OSError as exc:
        raise SetupError(
            f"git could not be run to compute source_revision ({type(exc).__name__}); "
            "source-bound evidence cannot be produced without it."
        ) from exc
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", "replace").strip()
        raise SetupError(
            "`git ls-files -s` failed, so source_revision is unavailable "
            f"(exit {completed.returncode}{': ' + detail if detail else ''})."
        )
    return "sha256:" + hashlib.sha256(completed.stdout).hexdigest()


# ----------------------------------------------------------------------
# Gate invocation
# ----------------------------------------------------------------------


def build_gate_argv(
    *,
    index: Path,
    given: str,
    surname: str,
    output_dir: Path,
    cache_dir: Path,
    contact: str,
    max_tree_search_depth: int,
    max_generations: int,
    max_requests: int,
) -> list[str]:
    """The gate's own CLI flags for the discovered corpus.

    ``--on-miss abort`` is fixed: a replay that silently degrades to a cold
    run would measure a different crawl than the reviewed one."""
    return [
        "--index", str(index),
        "--given", given,
        "--surname", surname,
        "--contact", contact,
        "--output-dir", str(output_dir),
        "--cache-dir", str(cache_dir),
        "--max-tree-search-depth", str(max_tree_search_depth),
        "--max-generations", str(max_generations),
        "--max-requests", str(max_requests),
        "--on-miss", "abort",
    ]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=(
            "Run the verdict-ground-truth gate against the discovered reviewed "
            "corpus and print one name-free, source-bound JSON line "
            "(source_revision, floor_green, counts) for milestone Contract "
            "verification evidence."
        ),
    )
    parser.add_argument("--results-dir", default="odessa_results",
                        help="Directory holding the reviewed *_review.json exports "
                             "(default: odessa_results, relative to the cwd)")
    parser.add_argument("--cache-dir", default=".odessa_cache",
                        help="Warm cache the zero-request replay reads "
                             "(default: .odessa_cache)")
    parser.add_argument("--output-dir", default=None,
                        help="Directory for the replayed export and gate report "
                             "(default: a fresh tmp dir outside the tracked tree)")
    parser.add_argument("--contact", default=PLACEHOLDER_CONTACT,
                        help="User-Agent contact string. The replay issues no live "
                             "request, so the name-free placeholder default is "
                             "sufficient (never a real address).")
    parser.add_argument("--max-tree-search-depth", type=int, default=DEFAULT_TREE_DEPTH)
    parser.add_argument("--max-generations", type=int, default=DEFAULT_MAX_GENERATIONS)
    parser.add_argument("--max-requests", type=int, default=DEFAULT_MAX_REQUESTS)
    parser.add_argument("--repo-root", default=None,
                        help="Repository whose tracked index source_revision "
                             "digests (default: this checkout)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    # Preconditions first: a check that cannot measure must never print a
    # result line (MEM079), so every setup failure returns EXIT_SETUP with an
    # explicit stderr message and empty stdout.
    try:
        requested_output_dir = validate_output_dir_argument(args.output_dir)
        index = discover_corpus(args.results_dir)
        if index is None:
            raise SetupError(ABSENT_CORPUS_MESSAGE)
        cache_dir = Path(args.cache_dir)
        if not cache_dir.is_dir():
            raise SetupError(ABSENT_CACHE_MESSAGE)
        output_dir = materialize_output_dir(requested_output_dir)
        ensure_output_dir_is_not_the_corpus(output_dir, index)
        given, surname = read_subject(index)
        revision = source_revision(args.repo_root or _REPO_ROOT)
    except SetupError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return EXIT_SETUP

    gate_argv = build_gate_argv(
        index=index,
        given=given,
        surname=surname,
        output_dir=output_dir,
        cache_dir=cache_dir,
        contact=args.contact,
        max_tree_search_depth=args.max_tree_search_depth,
        max_generations=args.max_generations,
        max_requests=args.max_requests,
    )
    try:
        gate_args = gate.parse_args(gate_argv)
        result = gate.run_and_evaluate(gate_args)
    except SystemExit as exc:
        # The gate aborts (SystemExit) on a replay that cannot run cleanly --
        # a cache miss, a live request, a missing replayed export.  That is
        # "could not measure", never "green".
        print(
            f"{PROG}: MEM079: the verdict-ground-truth gate could not produce a "
            f"result (SystemExit {exc.code!r}); the warm cache does not cover the "
            "replay or a live request was attempted. No ground-truth result is "
            "reported.",
            file=sys.stderr,
        )
        return EXIT_SETUP
    except (OSError, ValueError) as exc:
        print(
            f"{PROG}: MEM079: the verdict-ground-truth gate could not load its "
            f"inputs ({type(exc).__name__}); no ground-truth result is reported.",
            file=sys.stderr,
        )
        return EXIT_SETUP

    payload = {
        "source_revision": revision,
        "floor_green": bool(result.floor_green),
        "counts": result.as_counts(),
    }
    # One line, name-free (INV-05): counts + digest + boolean only.
    print(json.dumps(payload))
    return EXIT_OK if result.floor_green else EXIT_RED


if __name__ == "__main__":
    raise SystemExit(main())
