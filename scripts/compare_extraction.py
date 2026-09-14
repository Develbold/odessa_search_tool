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
import sys
from pathlib import Path
from urllib.parse import urlparse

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
        help="Path to write the measurement report to (default: stderr). Never "
             "written into --out -- timings and memory figures are nondeterministic.",
    )
    return parser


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
    """Read every cache entry under ``cache_dir`` in the
    ``{"status_code", "url", "text", "headers"}`` shape
    ``http_client._cache_write`` writes, and keep the ones that are
    documents (their URL path ends with ``suffix``) rather than
    search-result pages. Reads the cache directly, off disk, the same way
    ``http_client._cache_read`` does -- this harness never constructs a
    ``PoliteSession`` or imports the HTTP layer.

    Malformed entries (bad JSON, or a missing ``text`` key) are counted
    and skipped rather than aborting the run: the real cache holds 13,001
    files, and one bad entry must not abort a 20-minute measurement.
    Multiple entries for the same URL are deduplicated, keeping the
    longest text -- a snippet-only fetch and a full-document fetch can
    share a URL under different cache keys."""
    documents: dict[str, str] = {}
    skipped_entries = 0
    for path in sorted(cache_dir.glob("*.json")):
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
            text = entry["text"]
            url = entry["url"]
        except (OSError, json.JSONDecodeError, KeyError):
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


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)

    resolved_out = args.out.resolve()
    if resolved_out == _REPO_ROOT or _REPO_ROOT in resolved_out.parents:
        print(
            f"error: --out {resolved_out} resolves inside the repository "
            f"({_REPO_ROOT}); the snapshot holds real personal data and must "
            "never be committed",
            file=sys.stderr,
        )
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
    for subject, given, surname, url in sorted(pairs, key=lambda p: (p[0], p[3])):
        text = documents[url]
        snapshot = snapshot_extraction(text, given, surname, url)
        lines.append(
            json.dumps(
                {"subject": subject, "url": url, "extraction": json.loads(snapshot)},
                sort_keys=True,
                ensure_ascii=False,
            )
        )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
