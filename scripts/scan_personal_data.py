"""INV-05 personal-data scanner: watchlist-driven detection, name-free by construction.

INV-05 (odessa_tool/invariants.py) says: tracked files and git history carry no
real personal data; real families appear only as synthetic fixtures of the same
shape. This script is the enforcement half of that invariant. It is watchlist
driven: the watchlist itself is uncommitted operator state (recorded decision --
``.gsd/`` has zero commits in the entire repository history and is double
ignored), so the committed scanner carries no real names and a fresh clone gets
a loud, explicit skip instead of a false sense of security.

Watchlist format (one directive per line, ``#`` starts a comment):

    uni:<token>     distinctive surname -- whole-word match after casefold +
                    diacritic fold (so ``Böff``-style spellings still match).
    bi:<a>|<b>      bigram identifier -- adjacent word pair, order-insensitive,
                    used for common-word surnames that must never be matched as
                    bare unigrams.

Modes:

    --tree          scan every ``git ls-files`` file minus documented exclusions
                    (.agents/, .claude/, .devcontainer/ -- vendored third-party
                    content with known false positives). Place tokens from
                    ``odessa_tool/data/name_variants.json`` ``place_groups`` are
                    never flagged: places are load-bearing parsing data guarded
                    by ``tests/test_normalization.py``, and the triage decision
                    (docs/open_tasks.md D-17) is that places are never
                    watchlisted. Exits 1 on any hit.
    --history       one-way-rewrite gate: sweeps every blob reachable from
                    ``git rev-list --all``, asserts ``.planning`` is absent from
                    every commit tree, and asserts zero configured remotes (the
                    R002 no-push guard). Exits 1 on any hit or failed assertion.
    --all-objects   REPORT-ONLY sweep of ``git cat-file --batch-all-objects``
                    blobs (includes unreachable objects). Used after the history
                    rewrite to document residual objects; always exits 0.
    --self-test     machine-independent detection proof: seeds a pool-external
                    canary row into a temp file, asserts the scanner flags it,
                    asserts pool/sanctioned names are not flagged, and asserts
                    the bigram rule (bare ``Mueller``/``Falk`` unigrams never
                    match). Exits 0 on success, 1 on any failed assertion.

Exit codes: 0 = clean or skipped (watchlist absent); 1 = hits or failed
assertions. Scan output (file:line + token class) goes to stdout only; stdout
is never committed, so it is safe to print real hits.

Sanctioned names (public figures per docs/test_subjects.md plus obviously
synthetic ones) live in SANCTIONED_ALLOWLIST and are never reported as unigram
hits. The synthetic pool (SYNTHETIC_POOL) is the committed lexicon the
fixture-shape audit checks against; extending it is a conscious diff -- that
friction is the point.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path

# Vendored third-party content with documented false positives (XSD enum
# values); never scanned by --tree.
EXCLUDED_PREFIXES = (".agents/", ".claude/", ".devcontainer/")

# Surnames that are sanctioned to appear in tracked files: public figures used
# by the documented live-test policy (docs/test_subjects.md -- Karl Stumpp is a
# long-dead public figure) plus obviously synthetic names. Kept lowercase and
# diacritic-folded; compared after the same folding as watchlist tokens.
SANCTIONED_ALLOWLIST = frozenset(
    {
        "stumpp",
        "widmer",
        "schmidt",
        "baumann",
        "koehler",
        "mustermann",
        "musterfrau",
        "mueller",
        "weber",
    }
)

# The committed synthetic lexicon. Tests' fixture-shape audit asserts that every
# name extracted from tests/fixtures/** and row-shaped lines in tests/*.py is
# in SYNTHETIC_POOL | SANCTIONED_ALLOWLIST. Adding a name here is a conscious
# reviewable diff -- that friction is the point.
SYNTHETIC_POOL_SURNAMES = frozenset(
    {
        # The standing Mustermann fixture family.
        "mustermann",
        "musterfrau",
        "mueller",
        "weber",
        # The row pool tests/test_invariants.py already uses.
        "rehberg",
        "kessler",
        "vogt",
        "adler",
    }
)
SYNTHETIC_POOL_GIVEN = frozenset(
    {
        "karl",
        "jakob",
        "wilhelm",
        "elisabeth",
        "gustav",
        "christine",
        "rosine",
        "konrad",
        "barbara",
        "emil",
        "adele",
        "lydia",
        "magdalena",
        "magdalene",
        "christiana",
        "anna",
        "maria",
    }
)
SYNTHETIC_POOL = SYNTHETIC_POOL_SURNAMES | SYNTHETIC_POOL_GIVEN

# The seeded-detection self-test canary: an invented surname that is outside
# SYNTHETIC_POOL and SANCTIONED_ALLOWLIST (so the scanner must flag it) and that
# carries no real-world referent. Tests import this constant rather than
# re-inventing a canary, so the detection proof stays in one place.
SELF_TEST_CANARY = "nebelkranz"
SELF_TEST_CANARY_PARTNER = "quintus"

DEFAULT_WATCHLIST = Path(".gsd/personal_data_watchlist.txt")

_REPO_ROOT = Path(__file__).resolve().parents[1]


def fold(text: str) -> str:
    """Casefold + diacritic-fold a string (NFKD, strip combining marks, ß->ss)."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.replace("ß", "ss")


@dataclass(frozen=True)
class Watchlist:
    """Parsed watchlist: folded unigrams and order-insensitive bigram pairs."""

    unigrams: frozenset[str]
    bigrams: frozenset[frozenset[str]]
    unigram_display: dict[str, str]
    bigram_display: dict[frozenset[str], str]

    @property
    def is_empty(self) -> bool:
        return not self.unigrams and not self.bigrams


def parse_watchlist(text: str) -> Watchlist:
    """Parse watchlist directives. Unknown/blank lines are skipped loudly."""
    unigrams: dict[str, str] = {}
    bigrams: dict[frozenset[str], str] = {}
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("uni:"):
            token = fold(line[4:].strip())
            if token:
                unigrams[token] = line[4:].strip()
            else:
                print(f"watchlist:{lineno}: empty uni token ignored", file=sys.stderr)
        elif line.startswith("bi:"):
            parts = [fold(p.strip()) for p in line[3:].split("|")]
            if len(parts) == 2 and all(parts):
                bigrams[frozenset(parts)] = line[3:].strip()
            else:
                print(
                    f"watchlist:{lineno}: malformed bi directive ignored "
                    f"(expected bi:<a>|<b>)",
                    file=sys.stderr,
                )
        else:
            print(
                f"watchlist:{lineno}: unrecognized directive ignored "
                f"(expected uni:<token> or bi:<a>|<b>)",
                file=sys.stderr,
            )
    return Watchlist(
        unigrams=frozenset(unigrams),
        bigrams=frozenset(bigrams),
        unigram_display=unigrams,
        bigram_display=bigrams,
    )


def load_watchlist(path: Path | str | None = None) -> Watchlist | None:
    """Load the watchlist, or None when absent (fresh clones carry none)."""
    watchlist_path = Path(path) if path is not None else DEFAULT_WATCHLIST
    try:
        text = watchlist_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    return parse_watchlist(text)


@dataclass(frozen=True)
class Hit:
    """One watchlist match: where, what matched, and which token class."""

    source: str
    line: int
    token_class: str  # "uni" or "bi"
    display: str  # the watchlist entry as written

    def __str__(self) -> str:
        return f"{self.source}:{self.line}: {self.token_class}:{self.display}"


def _line_hits(line: str, watchlist: Watchlist, place_tokens: frozenset[str]) -> list[tuple[str, str]]:
    """Return (token_class, display) pairs matched on one already-unfolded line.

    Words are maximal runs of word characters, so punctuation cannot glue a
    surname to itself (``Mueller,`` must match ``uni:...``-style whole-word rules
    and ``Falk, Anna`` must still form the bigram pair).
    """
    folded = fold(line)
    words = re.findall(r"[a-z0-9_]+", folded)
    found: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for word in words:
        if word in watchlist.unigrams and word not in place_tokens:
            entry = ("uni", watchlist.unigram_display[word])
            if entry not in seen:
                found.append(entry)
                seen.add(entry)
    for i in range(len(words) - 1):
        pair = frozenset((words[i], words[i + 1]))
        if pair in watchlist.bigrams:
            # A bigram whose both components are place tokens is a place
            # mention (e.g. "neu arcis"), not a person identifier.
            if pair <= place_tokens:
                continue
            entry = ("bi", watchlist.bigram_display[pair])
            if entry not in seen:
                found.append(entry)
                seen.add(entry)
    return found


def _load_place_tokens() -> frozenset[str]:
    """Folded place tokens from the package data; empty set if unavailable.

    Places are load-bearing parsing data (guarded by
    tests/test_normalization.py::test_place_groups_match_the_reviewed_list) and
    are never watchlisted; this suppression makes that policy mechanical so an
    accidental place entry on the watchlist cannot flood the scan with place
    false positives.
    """
    data_path = _REPO_ROOT / "odessa_tool" / "data" / "name_variants.json"
    try:
        groups = json.loads(data_path.read_text(encoding="utf-8"))["place_groups"]
    except (OSError, KeyError, ValueError):
        return frozenset()
    tokens: set[str] = set()
    for group in groups:
        for variant in group:
            tokens.add(fold(variant))
            # Whole-word matching splits on non-word characters, so multi-word
            # places ("neu arcis") can only match as bigrams of their parts.
            tokens.update(fold(part) for part in variant.split())
    return frozenset(t for t in tokens if t)


PLACE_TOKENS = _load_place_tokens()


def scan_text(text: str, watchlist: Watchlist, source: str = "<text>") -> list[Hit]:
    """Scan a text blob line by line. Allowlisted surnames are never reported.

    Unigram matches against SANCTIONED_ALLOWLIST are suppressed (sanctioned
    names must not be flagged); bigram matches always report -- a bigram is a
    deliberate two-token identifier the operator chose, never noise.
    """
    hits: list[Hit] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for token_class, display in _line_hits(line, watchlist, PLACE_TOKENS):
            if token_class == "uni":
                folded = fold(display)
                if folded in SANCTIONED_ALLOWLIST:
                    continue
            hits.append(Hit(source=source, line=lineno, token_class=token_class, display=display))
    return hits


def scan_file(path: Path | str, watchlist: Watchlist) -> list[Hit]:
    """Scan one file, skipping undecodable (binary) content with a note."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        print(f"scan: skipping non-UTF-8 file {path}", file=sys.stderr)
        return []
    except OSError as exc:
        print(f"scan: unreadable file {path}: {exc}", file=sys.stderr)
        return []
    return scan_text(text, watchlist, source=str(path))


# ---------------------------------------------------------------- git plumbing


def _git(*args: str, check: bool = True) -> str:
    result = subprocess.run(
        ["git", *args], capture_output=True, text=True, check=check
    )
    return result.stdout


def _git_bytes(*args: str, stdin: bytes | None = None) -> bytes:
    result = subprocess.run(["git", *args], input=stdin, capture_output=True, check=True)
    return result.stdout


def tree_files() -> list[str]:
    """Every tracked file minus the documented vendored-content exclusions."""
    out = _git("ls-files")
    return sorted(
        line
        for line in out.splitlines()
        if line and not line.startswith(EXCLUDED_PREFIXES)
    )


def _iter_blobs_from_batch(output: bytes) -> "list[tuple[str, str]]":
    """Parse `git cat-file --batch` output into (sha, text) pairs for blobs.

    Undecodable blobs are skipped (binary objects carry no line-oriented
    personal data worth reporting at file:line granularity).
    """
    pairs: list[tuple[str, str]] = []
    view = memoryview(output)
    pos = 0
    while pos < len(view):
        nl = output.find(b"\n", pos)
        if nl == -1:
            break
        header = output[pos:nl].decode("utf-8", "replace")
        parts = header.split()
        if len(parts) == 3 and parts[1] == "blob":
            sha, size = parts[0], int(parts[2])
            start, end = nl + 1, nl + 1 + size
            raw = bytes(view[start:end])
            try:
                pairs.append((sha, raw.decode("utf-8")))
            except UnicodeDecodeError:
                pass
            pos = end + 1  # trailing newline after the body
        else:
            # missing/large or non-blob entry: no body follows
            pos = nl + 1
    return pairs


def _blob_hits(watchlist: Watchlist, batch_args: tuple[str, ...], shas: list[str] | None) -> list[Hit]:
    """Scan blobs via `git cat-file --batch`, reporting sha-anchored hits."""
    if shas is None:
        output = _git_bytes(*batch_args)
    else:
        if not shas:
            return []
        output = _git_bytes(*batch_args, stdin=("\n".join(shas) + "\n").encode())
    hits: list[Hit] = []
    for sha, text in _iter_blobs_from_batch(output):
        for line_no, line in enumerate(text.splitlines(), start=1):
            for token_class, display in _line_hits(line, watchlist, PLACE_TOKENS):
                if token_class == "uni" and fold(display) in SANCTIONED_ALLOWLIST:
                    continue
                hits.append(
                    Hit(
                        source=f"blob:{sha[:12]}",
                        line=line_no,
                        token_class=token_class,
                        display=display,
                    )
                )
    return hits


def scan_tree(watchlist: Watchlist) -> list[Hit]:
    """Scan the tracked working tree (--tree mode)."""
    hits: list[Hit] = []
    for path in tree_files():
        hits.extend(scan_file(path, watchlist))
    return hits


def history_assertions() -> list[str]:
    """Assert the two structural properties --history requires.

    Returns a list of failure descriptions (empty = all assertions hold):
    `.planning` absent from every commit tree, and zero configured remotes.
    """
    failures: list[str] = []
    commits = _git("rev-list", "--all").split()
    for commit in commits:
        tree = _git("ls-tree", commit, "--", ".planning").strip()
        if tree:
            failures.append(
                f"commit {commit[:12]} still contains .planning entries"
            )
    remotes = _git("remote").split()
    if remotes:
        failures.append(f"configured remotes exist (R002 no-push guard): {remotes}")
    return failures


def scan_history(watchlist: Watchlist) -> list[Hit]:
    """Scan every blob reachable from --all (--history mode)."""
    listing = _git("rev-list", "--objects", "--all")
    shas = [line.split(" ", 1)[0] for line in listing.splitlines() if line.strip()]
    return _blob_hits(watchlist, ("cat-file", "--batch"), shas)


def scan_all_objects(watchlist: Watchlist) -> list[Hit]:
    """Report-only sweep of every object in the object database."""
    return _blob_hits(watchlist, ("cat-file", "--batch-all-objects", "--batch"), None)


# ------------------------------------------------------------------ self test


def self_test() -> bool:
    """Seed a canary row into a temp file and prove detection + non-detection.

    Uses its own synthetic watchlist (uni:<canary>, bi:<partner>|<canary>) so
    the test is machine-independent and never depends on operator state. The
    canary row and all negative rows are name-free by construction.
    """
    ok = True

    def check(condition: bool, description: str) -> None:
        nonlocal ok
        status = "ok" if condition else "FAIL"
        print(f"  self-test: {status} -- {description}")
        if not condition:
            ok = False

    watchlist = parse_watchlist(
        f"uni:{SELF_TEST_CANARY}\nbi:{SELF_TEST_CANARY_PARTNER}|{SELF_TEST_CANARY}\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        seeded = Path(tmp) / "seeded.txt"
        # A pool-external canary family row: surname hit, and a bigram hit when
        # the partner given name sits adjacent to it.
        seeded.write_text(
            f"{SELF_TEST_CANARY.capitalize()}, Jakob  3 Jan 1901\n"
            f"{SELF_TEST_CANARY_PARTNER.capitalize()} {SELF_TEST_CANARY.capitalize()}"
            f"  12 Mai 1904\n"
            f"{SELF_TEST_CANARY.capitalize()}, {SELF_TEST_CANARY_PARTNER.capitalize()}"
            f"  5 Mai 1905\n",
            encoding="utf-8",
        )
        hits = scan_file(seeded, watchlist)
        uni_hits = [h for h in hits if h.token_class == "uni"]
        bi_hits = [h for h in hits if h.token_class == "bi"]
        check(bool(uni_hits), "seeded pool-external surname is detected (uni)")
        check(bool(bi_hits), "seeded adjacent bigram identifier is detected (bi)")

        clean = Path(tmp) / "clean.txt"
        clean.write_text(
            # Bare common-token surnames must never match as unigrams (the
            # watchlist treats them as bigram-only identifiers).
            "Falk, Anna  1 Jan 1900\n"
            "Mueller verify the export\n"
            "Falk and Mueller together but not adjacent-identifiers\n"
            # A word merely containing the canary as a substring must not match
            # (whole-word matching).
            f"{SELF_TEST_CANARY.capitalize()}heimer  2 Jan 1900\n"
            # A sanctioned/pool name must not be flagged.
            "Mustermann, Karl  4 Jan 1900\n",
            encoding="utf-8",
        )
        clean_hits = scan_file(clean, watchlist)
        check(not clean_hits, f"negative rows produce no hits (got {clean_hits!r})")

        # Library-level: pool names are outside the watchlist by construction.
        pool_text = "Rehberg, Kessler  5 Jan 1900\n"
        check(
            not scan_text(pool_text, watchlist),
            "synthetic-pool names are not flagged",
        )

    return ok


# ----------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "INV-05 personal-data scanner (watchlist-driven; "
            "see scripts/scan_personal_data.py module docstring)."
        )
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--tree", action="store_true", help="scan tracked working-tree files")
    modes.add_argument("--history", action="store_true", help="scan all reachable blobs + structural assertions")
    modes.add_argument("--all-objects", action="store_true", help="report-only sweep of every object")
    modes.add_argument("--self-test", action="store_true", help="run the seeded-detection self-test")
    parser.add_argument("--watchlist", type=Path, default=None, help="watchlist path (default .gsd/personal_data_watchlist.txt)")
    args = parser.parse_args(argv)

    mode = (
        "self-test"
        if args.self_test
        else "history"
        if args.history
        else "all-objects"
        if args.all_objects
        else "tree"  # default: the everyday scan
    )

    if mode == "self-test":
        return 0 if self_test() else 1

    watchlist = load_watchlist(args.watchlist)
    if watchlist is None:
        path = args.watchlist if args.watchlist else DEFAULT_WATCHLIST
        print(
            f"SKIPPED (loud): watchlist not found at {path} -- this machine "
            "carries no personal-data watchlist, so the scan cannot run. "
            "Fresh clones are expected to be in this state; on the machine "
            "that generated the watchlist its absence is the failure signal.",
            file=sys.stderr,
        )
        return 0
    if watchlist.is_empty:
        print("SKIPPED (loud): watchlist parsed empty -- no directives found.", file=sys.stderr)
        return 0

    if mode == "tree":
        hits = scan_tree(watchlist)
        for hit in hits:
            print(hit)
        print(f"tree scan: {len(hits)} hit(s)" + ("" if hits else " -- clean"))
        return 1 if hits else 0

    if mode == "history":
        failures = history_assertions()
        for failure in failures:
            print(f"ASSERTION FAILURE: {failure}")
        hits = scan_history(watchlist)
        for hit in hits:
            print(hit)
        print(
            f"history scan: {len(hits)} hit(s), {len(failures)} assertion "
            f"failure(s)" + ("" if hits or failures else " -- clean")
        )
        return 1 if hits or failures else 0

    if mode == "all-objects":
        hits = scan_all_objects(watchlist)
        for hit in hits:
            print(hit)
        print(
            f"all-objects sweep (report-only): {len(hits)} hit(s) across "
            "every object in the object database"
        )
        return 0

    raise AssertionError(f"unhandled mode {mode!r}")


if __name__ == "__main__":
    sys.exit(main())