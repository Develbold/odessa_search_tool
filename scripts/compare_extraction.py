"""Before/after comparison harness for extraction output (D-09).

PERF-01 requires the memoization work in this phase to leave extraction
output unchanged, "measured before and after on the same document, not
estimated" -- and the only corpus that exercises the measured 5.4x
text-parsing amplification (docs/open_tasks.md section 7) is the private
243MB / 13,001-entry ``.odessa_cache``, which can never enter git. This
script is the half of that proof that IS committed: it reads a cache
directory and a subject list off disk, runs extraction over every
(subject, document) pair, and writes a deterministic snapshot -- one run
before the memoization lands, one after -- that two runs can be diffed
byte-for-byte.

It reads ``.odessa_cache`` entries directly, the same way
``http_client._cache_read`` does, and never constructs a
``PoliteSession`` or imports the HTTP layer: a measurement run must
never put load on a site whose robots.txt disallows the paths it reads
(T-01-06).

Its inputs (the subject list) and outputs (the snapshot, the report)
hold real personal genealogy data and must never be committed -- only
this script and its synthetic-fixture test belong in git (D-09).
"""

from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import odessa_tool.normalization as normalization
from odessa_tool import extraction, registers
from scripts.extraction_snapshot import snapshot_extraction

_REPO_ROOT = Path(__file__).resolve().parents[1]


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="compare_extraction",
        description=(
            "Run extraction over every (subject, document) pair found in a cached "
            "run and write a deterministic, diffable snapshot -- so 'the extraction "
            "is unchanged' is a measured fact, not a claim (D-09)."
        ),
    )
    parser.add_argument(
        "--cache-dir", type=Path, default=Path(".odessa_cache"),
        help="Directory holding the on-disk HTTP response cache to read documents "
             "from (default .odessa_cache). Read directly, off disk -- this harness "
             "never constructs a live HTTP session.",
    )
    parser.add_argument(
        "--subjects", type=Path, required=True,
        help="Text file with one 'Given Surname' per line; blank lines and lines "
             "starting with '#' are skipped.",
    )
    parser.add_argument(
        "--out", type=Path, required=True,
        help="Path to write the deterministic, diffable snapshot to. Refused if it "
             "resolves inside this repository -- the snapshot holds real personal data.",
    )
    parser.add_argument(
        "--document-suffix", default=".txt",
        help="A cache entry is a document, not a search-result page, when its URL "
             "path ends with this suffix (default .txt).",
    )
    parser.add_argument(
        "--report", type=Path, default=None,
        help="Path to write the measurement report to (default: stderr). Refused "
             "if it resolves inside this repository -- the report holds real "
             "personal data. Never written into --out -- timings and memory "
             "figures are nondeterministic.",
    )
    return parser


def _refuse_if_inside_repo(label: str, path: Path) -> Path | None:
    """Resolve ``path`` and refuse it if it lands inside the repository.
    Both --out and --report hold real personal genealogy data and must
    never be committed (D-09) -- one helper backs both checks so they
    can never drift apart. Returns the resolved path when it's safe to
    write to, or prints the shared refusal to stderr and returns None."""
    resolved = path.resolve()
    if resolved == _REPO_ROOT or _REPO_ROOT in resolved.parents:
        print(
            f"error: {label} {resolved} resolves inside the repository "
            f"({_REPO_ROOT}); this holds real personal data and must never be "
            "committed",
            file=sys.stderr,
        )
        return None
    return resolved


def load_subjects(path: Path) -> list[tuple[str, str]]:
    """Read one 'Given Surname' pair per line from ``path``; blank lines
    and lines starting with '#' are skipped. A line with fewer than two
    whitespace-separated words is a documented error naming the line
    number, not a guess at which single word is the given name."""
    subjects: list[tuple[str, str]] = []
    for line_number, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2:
            raise ValueError(
                f"{path}:{line_number}: expected 'Given Surname', got {raw_line!r}"
            )
        given, surname = parts[0], " ".join(parts[1:])
        subjects.append((given, surname))
    return subjects


def load_documents(cache_dir: Path, suffix: str) -> tuple[dict[str, str], int]:
    """Read every cache entry under ``cache_dir`` via
    ``cache_store.iter_entries`` (reads both plain ``.json`` and
    compressed ``.json.gz`` entries), and keep the ones that are
    documents (their URL path ends with ``suffix``) rather than
    search-result pages. This harness never constructs a
    ``PoliteSession`` or imports the HTTP layer (``cache_store`` is
    IO-only, no ``requests`` import).

    Malformed entries (bad JSON, corrupt gzip, or a missing ``text``
    key) are counted and skipped rather than aborting the run: the real
    cache holds 13,001 files, and one bad entry must not abort a
    20-minute measurement. Multiple entries for the same URL are
    deduplicated, keeping the longest text -- a snippet-only fetch and
    a full-document fetch can share a URL under different cache keys."""
    from odessa_tool.cache_store import iter_entries

    documents: dict[str, str] = {}
    skipped_entries = 0
    for _path, entry in iter_entries(cache_dir):
        if entry is None:
            skipped_entries += 1
            continue
        try:
            text = entry["text"]
            url = entry["url"]
        except KeyError:
            skipped_entries += 1
            continue
        if not text:
            continue
        if not urlparse(url).path.endswith(suffix):
            continue
        existing = documents.get(url)
        if existing is None or len(text) > len(existing):
            documents[url] = text
    return dict(sorted(documents.items())), skipped_entries


def render_report(
    *,
    documents: int,
    pairs: int,
    skipped_entries: int,
    total_seconds: float,
    timings: list[tuple[str, int, float]],
    peak_rss_kb: int,
) -> str:
    """Render the D-10/D-06 measurement block as plain text, one
    'key: value' per line. Never written into --out -- timings and RSS
    are nondeterministic, and --out is the file two runs get diffed on.

    Reads each memo's ``cache_info()`` defensively
    (``getattr(fn, "cache_info", None)``) rather than assuming it exists:
    at this point in the phase only ``normalize_name`` is memoized (plan
    01-03 memoizes the other two), and the BEFORE run in plan 01-04
    executes this exact script from a worktree at the pre-phase commit,
    where none of the three is memoized yet. A report that raised there
    would make the BEFORE number impossible to take with the committed
    harness."""
    lines = [
        f"documents: {documents}",
        f"pairs: {pairs}",
        f"skipped_entries: {skipped_entries}",
        f"total_seconds: {total_seconds:.3f}",
    ]

    if timings:
        url, byte_length, seconds = max(timings, key=lambda t: t[2])
        lines.append(f"slowest_document: {url} {byte_length} {seconds:.3f}")
    else:
        lines.append("slowest_document: n/a")

    # ru_maxrss is kilobytes on Linux -- this project's only target
    # platform (CLAUDE.md) -- not bytes as on macOS. Callers read it via
    # resource.getrusage(resource.RUSAGE_SELF).ru_maxrss.
    lines.append(f"peak_rss_kb: {peak_rss_kb}")

    for label, fn in (
        ("memo_normalize_name", normalization.normalize_name),
        ("memo_parse_rows", registers._parse_rows),
        ("memo_segment_family_group_sheets", extraction._segment_family_group_sheets),
    ):
        cache_info = getattr(fn, "cache_info", None)
        if cache_info is None:
            lines.append(f"{label}: unavailable")
        else:
            info = cache_info()
            lines.append(
                f"{label}: hits={info.hits} misses={info.misses} "
                f"maxsize={info.maxsize} currsize={info.currsize}"
            )

    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)

    if _refuse_if_inside_repo("--out", args.out) is None:
        return 2

    if args.report is not None and _refuse_if_inside_repo("--report", args.report) is None:
        return 2

    try:
        subjects = load_subjects(args.subjects)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    documents, skipped_entries = load_documents(args.cache_dir, args.document_suffix)

    pairs = [
        (f"{given} {surname}", given, surname, url)
        for given, surname in subjects
        for url in documents
    ]

    if not documents or not pairs:
        print(
            f"error: found {len(documents)} documents and {len(pairs)} pairs -- "
            "refusing to write a snapshot that could be mistaken for a "
            "byte-identical result",
            file=sys.stderr,
        )
        return 2

    lines: list[str] = []
    timings: list[tuple[str, int, float]] = []
    run_start = time.perf_counter()
    for subject, given, surname, url in sorted(pairs, key=lambda p: (p[0], p[3])):
        text = documents[url]
        pair_start = time.perf_counter()
        snapshot = snapshot_extraction(text, given, surname, url)
        elapsed = time.perf_counter() - pair_start
        timings.append((url, len(text.encode("utf-8")), elapsed))
        lines.append(
            json.dumps(
                {"subject": subject, "url": url, "extraction": json.loads(snapshot)},
                sort_keys=True,
                ensure_ascii=False,
            )
        )
    total_seconds = time.perf_counter() - run_start

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    peak_rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    report = render_report(
        documents=len(documents),
        pairs=len(pairs),
        skipped_entries=skipped_entries,
        total_seconds=total_seconds,
        timings=timings,
        peak_rss_kb=peak_rss_kb,
    )
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(report, encoding="utf-8")
    else:
        print(report, file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
