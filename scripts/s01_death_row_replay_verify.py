"""Verify the corrected death-attribution shape on the cached review corpus.

M094/S01 (R165) acceptance check for SC1. It replays a reviewed subject
entirely from the on-disk response cache through
``scripts/reexport_cache_only.py`` -- whose session replaces the network
transport with a raising sentinel, so a live request is structurally
impossible -- and then reads the produced ``<base>_blood_relatives.ged``.

The checked shape (all assertions are structural; the script embeds no
person name, only the birth data that identifies the two same-named
identities in the reference export):

* the younger identity born 15 May 1844 in Neu Arcis carries NO ``DEAT``
  event dated 28 Dec 1864 and no death row naming Portland 1973;
* the elder identity born 1809 in Poland carries the 28 Dec 1864 death and
  a name-free corroboration note from the attribution-time guard or the
  post-crawl backstop.

The reference export the roadmap quotes numbers the younger identity
``@I118@``; GEDCOM xrefs are assigned by position inside the filtered
``blood_relatives`` subset, so a fresh replay may number it differently.
The assertion therefore anchors on the birth data, never on the ordinal.

INV-05: the subject and contact arrive as runtime arguments only. The
single finding line carries xrefs, counts and a verdict -- never a name,
place or document text. The replay output goes to a gitignored directory.

Fresh-clone convention (SAFE-02): when the cache is absent the script
loud-skips with exit 0 and a clear message -- it never reports a silent
pass. A cache present but not covering the replay is a loud failure (the
cache-only runner is invoked with ``--on-miss abort``).

Usage:
  python scripts/s01_death_row_replay_verify.py \
      --given <given> --surname <surname> --contact <contact>

Optional:
  --verify-only-gedcom PATH   skip the replay and inspect an existing export
  --output-dir PATH           parent for the fresh replay output directory
  --cache-dir PATH            response cache (default .odessa_cache)
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent

# The two identities the guard separates, identified by birth data only.
_YOUNGER_BIRTH_YEAR = "1844"
_YOUNGER_BIRTH_PLACE_FRAGMENTS = ("neu arcis", "neu arzis")
_ELDER_BIRTH_YEAR = "1809"
_ELDER_BIRTH_PLACE_FRAGMENTS = ("poland", "polen")

# The two dated death rows that must no longer sit on the younger identity.
_WITHHELD_DEATH_MARKERS = ("1864", "1973", "portland")
_ELDER_DEATH_DAY = re.compile(r"\b28\s+DEC\s+1864\b", re.IGNORECASE)
_CORROBORATION_NOTE = "Death attributed from a same-named identity"

_INDI_HEADER = re.compile(r"^0 @(I\d+)@ INDI\s*$")


def _indi_blocks(text: str) -> dict[str, list[str]]:
    """Split a GEDCOM into ``{xref: lines}`` keyed by the INDI xref."""
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        header = _INDI_HEADER.match(line)
        if header:
            current = f"@{header.group(1)}@"
            blocks[current] = [line]
            continue
        if line.startswith("0 ") and not _INDI_HEADER.match(line):
            current = None
            continue
        if current is not None:
            blocks[current].append(line)
    return blocks


def _event_block(lines: list[str], tag: str) -> list[str]:
    """The lines under a level-1 event tag, up to the next level-1 tag."""
    collected: list[str] = []
    inside = False
    for line in lines:
        if line.startswith(f"1 {tag}"):
            inside = True
            collected.append(line)
            continue
        if inside and re.match(r"^1 ", line):
            break
        if inside:
            collected.append(line)
    return collected


def _event_value(event_lines: list[str], tag: str) -> str:
    for line in event_lines:
        if line.startswith(f"2 {tag}"):
            return line.split(" ", 2)[2].strip() if len(line.split(" ", 2)) > 2 else ""
    return ""


def _first_birth(lines: list[str]) -> tuple[str, str]:
    event = _event_block(lines, "BIRT")
    return _event_value(event, "DATE"), _event_value(event, "PLAC")


def _death_lines(lines: list[str]) -> list[str]:
    return _event_block(lines, "DEAT")


def _notes_text(lines: list[str]) -> str:
    return "\n".join(line for line in lines if re.match(r"^[12] (NOTE|CONT)", line))


def _has_fragment(value: str, fragments: tuple[str, ...]) -> bool:
    lowered = value.lower()
    return any(fragment in lowered for fragment in fragments)


def _find_identity(blocks: dict[str, list[str]], *, birth_year: str,
                   place_fragments: tuple[str, ...]) -> str | None:
    matches: list[str] = []
    for xref, lines in blocks.items():
        date, place = _first_birth(lines)
        if birth_year in date and _has_fragment(place, place_fragments):
            matches.append(xref)
    if len(matches) == 1:
        return matches[0]
    if not matches:
        return None
    raise SystemExit(
        "s01_death_row_replay_verify: REFUSED -- the export has "
        f"{len(matches)} identities matching the birth anchor ({birth_year}); "
        "the fixture no longer names exactly one person"
    )


def verify_gedcom(gedcom_path: Path) -> dict[str, object]:
    """Return the name-free verification result for one GEDCOM export.

    Raises ``SystemExit`` with a name-free failure message when the shape
    does not hold; a caller treats the return as a pass.
    """
    text = gedcom_path.read_text(encoding="utf-8", errors="replace")
    blocks = _indi_blocks(text)
    if not blocks:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the export contains no "
            "INDI records"
        )

    younger = _find_identity(
        blocks, birth_year=_YOUNGER_BIRTH_YEAR,
        place_fragments=_YOUNGER_BIRTH_PLACE_FRAGMENTS,
    )
    if younger is None:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- no identity born "
            f"{_YOUNGER_BIRTH_YEAR} in the expected place is present"
        )
    elder = _find_identity(
        blocks, birth_year=_ELDER_BIRTH_YEAR,
        place_fragments=_ELDER_BIRTH_PLACE_FRAGMENTS,
    )
    if elder is None:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- no identity born "
            f"{_ELDER_BIRTH_YEAR} in the expected place is present"
        )

    younger_death = _death_lines(blocks[younger])
    younger_death_text = "\n".join(younger_death)
    offending = [
        marker for marker in _WITHHELD_DEATH_MARKERS
        if marker.lower() in younger_death_text.lower()
    ]
    if offending:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the younger identity "
            f"({younger}) still carries a withheld death row ({len(offending)} "
            "matching marker(s))"
        )

    elder_death = _death_lines(blocks[elder])
    if not elder_death:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the elder identity "
            f"({elder}) carries no death event"
        )
    elder_death_date = _event_value(elder_death, "DATE")
    if not _ELDER_DEATH_DAY.search(elder_death_date):
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the elder identity "
            f"({elder}) does not carry the expected dated death"
        )
    if _CORROBORATION_NOTE not in _notes_text(blocks[elder]):
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the elder identity "
            f"({elder}) carries no name-free corroboration note"
        )

    return {
        "verdict": "pass",
        "younger_xref": younger,
        "elder_xref": elder,
        "younger_death_lines": len(younger_death),
        "elder_death_lines": len(elder_death),
        "individuals": len(blocks),
        "corroboration_note": True,
    }


def _fresh_output_dir(base: Path) -> Path:
    """A replay directory with no pre-existing review verdicts sidecar.

    A reused output dir holding ``*_review_verdicts.jsonl`` makes the crawl
    seed reviewer recalls as extra search subjects, which a warm cache
    cannot serve (D076). Reusing an empty path is safe; otherwise a fresh
    timestamped child is created under the configured parent.
    """
    if not base.exists():
        base.mkdir(parents=True)
        return base
    if base.is_dir() and not any(base.iterdir()):
        return base
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    child = base / f"run-{stamp}"
    counter = 1
    while child.exists():
        child = base / f"run-{stamp}-{counter}"
        counter += 1
    child.mkdir(parents=True)
    return child


def _run_replay(args: argparse.Namespace, output_dir: Path) -> Path:
    """Run the cache-only re-export and return the produced GEDCOM path."""
    runner = _REPO_ROOT / "scripts" / "reexport_cache_only.py"
    if not runner.is_file():
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the cache-only re-export "
            "runner is missing from this checkout"
        )
    report_path = output_dir / "replay_report.json"
    argv = [
        sys.executable, str(runner),
        "--given", args.given,
        "--surname", args.surname,
        "--contact", args.contact,
        # The reviewed corpus is warmed at depth 1; a deeper replay asks the
        # cache for searches it never stored and aborts on the first miss.
        "--max-tree-search-depth", str(args.max_tree_search_depth),
        "--max-generations", "5",
        "--max-requests", "5000",
        "--max-docs-per-person", "10",
        "--gedcom-export-all",
        "--on-miss", "abort",
        "--output-dir", str(output_dir),
        "--cache-dir", str(args.cache_dir),
        "--report-json", str(report_path),
    ]
    log_path = output_dir / "replay_runner.log"
    with open(log_path, "w", encoding="utf-8") as log:
        completed = subprocess.run(argv, stdout=log, stderr=subprocess.STDOUT)
    if completed.returncode != 0:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the cache-only replay "
            f"exited {completed.returncode}; see the runner log in the "
            "gitignored output directory (a cache miss aborts loudly)"
        )
    if not report_path.is_file():
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the replay wrote no "
            "provenance report"
        )
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if report.get("degraded") or report.get("cache_misses"):
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the replay is degraded "
            "(cache misses were served); a degraded export is not evidence"
        )
    if report.get("live_requests") or report.get("search_log_live_request_lines"):
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the replay recorded a "
            "live request; the sentinel session must make that impossible"
        )

    exports = sorted(
        output_dir.glob("*_blood_relatives.ged"),
        key=lambda path: path.stat().st_mtime,
    )
    if not exports:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the replay wrote no "
            "blood-relatives GEDCOM export"
        )
    return exports[-1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify the corrected death-attribution shape on a "
                    "cache-only replay (M094/S01, SC1).")
    parser.add_argument("--given", required=True)
    parser.add_argument("--surname", required=True)
    parser.add_argument("--contact", required=True,
                        help="User-Agent contact string; never stored")
    parser.add_argument("--output-dir", type=Path,
                        default=Path("tmp") / "s01_death_replay",
                        help="parent for the fresh, gitignored replay output")
    parser.add_argument("--cache-dir", type=Path, default=Path(".odessa_cache"),
                        help="warm response cache (default .odessa_cache)")
    parser.add_argument("--max-tree-search-depth", type=int, default=1,
                        help="depth matching the warmed corpus (default 1)")
    parser.add_argument("--verify-only-gedcom", type=Path, default=None,
                        help="inspect an existing export instead of replaying")
    args = parser.parse_args(argv)

    if args.verify_only_gedcom is not None:
        result = verify_gedcom(args.verify_only_gedcom)
        counts = "source=verify-only"
    else:
        if not args.cache_dir.is_dir():
            print(
                "s01_death_row_replay_verify: SKIPPED -- no response cache at "
                f"{args.cache_dir}; the replay cannot be served and a live "
                "request is not permitted. Nothing was verified (fresh-clone "
                "loud skip)."
            )
            return 0
        output_dir = _fresh_output_dir(args.output_dir)
        gedcom_path = _run_replay(args, output_dir)
        result = verify_gedcom(gedcom_path)
        report = json.loads((output_dir / "replay_report.json").read_text(encoding="utf-8"))
        counts = (
            f"cache_hits={report.get('cache_hits')} "
            f"cache_misses={report.get('cache_misses')} "
            f"live_requests={report.get('live_requests')}"
        )

    print(
        "s01_death_row_replay_verify: "
        f"verdict={result['verdict']} "
        f"younger={result['younger_xref']} "
        f"younger_deat_lines={result['younger_death_lines']} "
        f"elder={result['elder_xref']} "
        f"elder_deat_lines={result['elder_death_lines']} "
        f"corroboration_note={'yes' if result['corroboration_note'] else 'no'} "
        f"individuals={result['individuals']} {counts}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
