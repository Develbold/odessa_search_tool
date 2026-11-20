"""M064/S04 cache-only replay census: the replay's own provenance plus the
before/after hollow-pair census (counts only, never a name).

This is the measurement instrument for the milestone's closing proof. It
drives the existing ``scripts/reexport_cache_only.py`` replay (or reads a
captured report of one) and answers two questions with numbers instead of
claims:

1. **Is this replay evidence at all?** The runner's own accounting lines are
   read back verbatim -- cache hits, cache misses, the sentinel session's
   live-request count and the search log's live-request line count -- and
   turned into a verdict:

   * ``CLEAN``    -- exit 0, zero live requests, zero live-request log lines,
                     zero cache misses: the whole run was served from the warm
                     cache and may be presented as a clean replay.
   * ``DEGRADED`` -- exit 0 and zero live requests, but at least one cache
                     miss was served (``--on-miss empty404``). The export
                     exists and the counts are measured; it is never called
                     clean, and the collapse checks are reported but not
                     gated, because a missing search cannot prove the corpus
                     was reproduced.
   * ``FAILED``   -- the replay aborted, a live request (or live-request log
                     line) exists, or the provenance lines are missing. A
                     replay in this state is not evidence in either direction.

2. **What did the hollow-pair shape do?** Counter 16 of
   ``scripts/report_identity_defects.py`` (M064/S01) is run over two exports
   with the same instrument: the ``before`` baseline export and the
   ``after`` replayed export. It prints the clean / contaminated / ambiguous
   reason split and the fixed-sorted refusals (``both_source_less``,
   ``stable_id_equal``, ``direct_edge``) for each side, plus the delta and
   two export-side note counters (rows carrying the M064/S02 withheld-
   restatement note and the M064/S03 source-less mint note), which are the
   INV-03 notes the replay leaves where a merge or a mint was withheld.

   The only gated check is ``after_clean_zero`` -- every clean hollow pair
   collapsed -- because that is the one claim the counter measures directly.
   The ambiguous and contaminated counts are reported with their deltas, not
   gated: a both-sourced pair can legitimately collapse when the pair has a
   family-structure asymmetry (the M060 duplicate shape), and a fresh replay
   can re-measure a different corpus population than the baseline (the
   M060/S05 lesson), so an equality gate would misreport the instrument's
   own noise as a defect. The corpus-specific reading of those numbers is the
   closeout record's job, not the counter's.

The M064/S03 ledger vocabulary is counted from the replay's run log, exactly
the surface that slice established for this report: one name-free
``[family-consistency] action=merge-identity reason=duplicate-identity`` line
per collapsed duplicate, one ``action=withhold-merge
reason=duplicate-vital-datum`` per withheld contaminated pair, and
``[identity-mint-guard] action=route reason=source-less-mint`` /
``reason=ambiguous-birth-agreement`` per routed or withheld mint. Counts
only -- no ids, no stated years, no names.

3. **Is the replayed export structurally clean?** The replayed export's own
   GEDCOM is read back with ``odessa_tool.gedcom_validate.validate_gedcom``
   (M052/S03) and the "no duplicate child families" claim is measured on the
   same text with the M060/S06 instrument (a family repeating a ``CHIL``, or
   two families sharing one child set). Reported counts: errors, duplicate
   ``_SID``, dangling references, duplicate child families, repeated ``_STID``
   groups (a warning) and the error codes only. ``after_gedcom_clean`` is a
   gated check -- ``ok`` and all three zero-claims -- and it is gated only on
   a CLEAN replay, like every other check. A replayed export with no GEDCOM
   is **not** clean by omission: the validator claim could not be measured,
   the exit code is 2, and no check is applied.

Usage (run mode drives the replay, then censuses it):

  python3 scripts/m064_replay_census.py \
      --given <given> --surname <surname> --contact <contact> \
      --output-dir odessa_results/M064_replay --cache-dir ../../.odessa_cache \
      --baseline-export-dir odessa_results \
      --on-miss empty404 [--json]

Usage (analysis mode, no replay: re-report an already-captured run):

  python3 scripts/m064_replay_census.py \
      --export-dir odessa_results/M064_replay \
      --baseline-export-dir odessa_results \
      --replay-json odessa_results/M064_replay/m064_replay_provenance.json

``--replay-log`` accepts the runner's captured stdout instead of its JSON
report; both are name-free and neither carries a query body.

A run-mode report is only gated on its own verdict: when the replay is
DEGRADED or FAILED the directory's counts are printed (whatever export the
directory holds) and never presented as this run's evidence. The provenance
file is removed before the replay starts, so a stale report from an earlier
run can never masquerade as this run's accounting.

Exit codes: 0 CLEAN and every applicable check held; 1 FAILED, or CLEAN with
a gated check failed; 2 bad input (unusable/missing export, missing flags) or
could-not-measure (a CLEAN-provenance replay whose export carries no GEDCOM,
so the validator claim cannot be measured); 3 DEGRADED (counts printed, gated
checks reported but not applied). An unexpected internal exception is reported
as could-not-measure (2), never as a measured red -- the M040/S02 wrapper
convention.

INV-05: this script embeds no real name. Subject specifiers arrive as
runtime arguments, and every printed line is a count, a reason string, a
year-free verdict word, a GEDCOM error code or a search-log filename (which
is a timestamp by construction). The GEDCOM filename is never printed: unlike
the search log it carries the subject's own surname. Nothing is written to a
tracked path.
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import re
import sys
from contextlib import redirect_stdout
from dataclasses import dataclass
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

_SCRIPTS_DIR = Path(__file__).resolve().parent

# The sibling scripts are loaded by path so the driver works from any cwd and
# never depends on ``scripts/`` being importable (the tests and every other
# script in this repository load them the same way).
_REEXPORT_SCRIPT = _SCRIPTS_DIR / "reexport_cache_only.py"
_REPORT_SCRIPT = _SCRIPTS_DIR / "report_identity_defects.py"

# Verdict vocabulary -- stable strings, pinned by the tests.
CLEAN = "CLEAN"
DEGRADED = "DEGRADED"
FAILED = "FAILED"

# Exit codes (documented in the module docstring).
EXIT_CLEAN = 0
EXIT_CHECK_FAILED = 1
EXIT_BAD_INPUT = 2
EXIT_DEGRADED = 3

# The provenance file the driver asks the runner to write by default.
PROVENANCE_JSON_NAME = "m064_replay_provenance.json"

# The INV-03 note openings the M064 guards append (S02 withheld restatement,
# S03 source-less mint, S03 ambiguous agreement). Kept as stable markers and
# source-pinned by the tests: rewording a guard's note without updating this
# instrument would silently zero the export-side count.
NOTE_MARKERS: tuple[tuple[str, str], ...] = (
    (
        "withheld_restatement_rows",
        "Identity kept distinct from another same-named person",
    ),
    ("source_less_mint_rows", "A source-less birth datapoint"),
    (
        "ambiguous_agreement_rows",
        "A birth datapoint positively agrees with this identity",
    ),
)

# Ledger line shapes (M064/S02 + M064/S03). Name-free by construction: the
# fields consumed are the family, the action and the reason only.
_LEDGER_RE = re.compile(
    r"\[(family-consistency|identity-mint-guard)\] action=(\S+) reason=(\S+)"
)

# Runner provenance lines, read back verbatim (m061's ``replay_provenance``
# pattern, extended with the abort marker).
_EXIT_RE = re.compile(r"reexport_cache_only: exit=(-?\d+)")
_COUNTS_RE = re.compile(r"cache_hits=(\d+) cache_misses=(\d+) live_requests=(\d+)")
_LIVE_LINES_RE = re.compile(r"search log (\S+) live-request lines=(\d+)")
_ABORT_RE = re.compile(r"ABORTED on cache miss")


def _load_script(module_name: str, path: Path):
    """Import a sibling script by path, registering it before execution.

    ``report_identity_defects`` declares dataclasses, so it must be in
    ``sys.modules`` while it executes (dataclasses resolves annotations
    through ``sys.modules[cls.__module__]``).
    """
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _report_module():
    """Load the census module lazily (import cost stays out of --help)."""
    existing = sys.modules.get("_m064_report_identity_defects")
    if existing is not None:
        return existing
    return _load_script("_m064_report_identity_defects", _REPORT_SCRIPT)


def _reexport_module():
    existing = sys.modules.get("_m064_reexport_cache_only")
    if existing is not None:
        return existing
    return _load_script("_m064_reexport_cache_only", _REEXPORT_SCRIPT)


# ---------------------------------------------------------------------------
# Replay provenance
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Replay:
    """The runner's own accounting, normalised and verdict-bearing."""

    runner_exit: int | None = None
    cache_hits: int | None = None
    cache_misses: int | None = None
    live_requests: int | None = None
    search_log_live_request_lines: int | None = None
    search_log: str | None = None
    missed_samples: int | None = None
    aborted: bool = False
    source: str = "none"

    def verdict(self) -> tuple[str, tuple[str, ...]]:
        """(verdict, failure reasons). Failure reasons never include a miss:
        a served miss is DEGRADED evidence, not a broken replay."""
        failures: list[str] = []
        if self.runner_exit is None or self.cache_misses is None:
            failures.append("provenance-incomplete")
        if self.aborted:
            failures.append("aborted")
        if self.runner_exit not in (None, 0):
            failures.append(f"runner-exit-{self.runner_exit}")
        if self.live_requests is None or self.live_requests > 0:
            failures.append("live-requests")
        if (
            self.search_log_live_request_lines is None
            or self.search_log_live_request_lines > 0
        ):
            failures.append("live-request-lines")
        if failures:
            return FAILED, tuple(failures)
        if (self.cache_misses or 0) > 0:
            return DEGRADED, ()
        return CLEAN, ()

    def as_dict(self) -> dict:
        verdict, failures = self.verdict()
        return {
            "verdict": verdict,
            "failures": list(failures),
            "source": self.source,
            "runner_exit": self.runner_exit,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "live_requests": self.live_requests,
            "search_log_live_request_lines": self.search_log_live_request_lines,
            "search_log": self.search_log,
            "missed_samples": self.missed_samples,
            "aborted": self.aborted,
        }


def replay_from_json(data: dict, source: str = "report-json") -> Replay:
    """Build a Replay from the runner's ``--report-json`` payload."""
    return Replay(
        runner_exit=data.get("exit"),
        cache_hits=data.get("cache_hits"),
        cache_misses=data.get("cache_misses"),
        live_requests=data.get("live_requests"),
        search_log_live_request_lines=data.get("search_log_live_request_lines"),
        search_log=data.get("search_log"),
        missed_samples=data.get("missed_samples"),
        aborted=bool(data.get("aborted")),
        source=source,
    )


def replay_from_stdout(text: str) -> Replay:
    """Build a Replay from the runner's printed lines (older logs, or a run
    whose JSON report was not written because the run died early).

    Absent lines stay ``None`` -- which the verdict reads as a failure. A
    replay whose provenance cannot be read is never treated as clean."""
    exit_match = _EXIT_RE.search(text)
    counts = _COUNTS_RE.search(text)
    live_lines = _LIVE_LINES_RE.search(text)
    if exit_match is None and counts is None:
        return Replay(source="none")
    return Replay(
        runner_exit=int(exit_match.group(1)) if exit_match else None,
        cache_hits=int(counts.group(1)) if counts else None,
        cache_misses=int(counts.group(2)) if counts else None,
        live_requests=int(counts.group(3)) if counts else None,
        search_log_live_request_lines=(
            int(live_lines.group(2)) if live_lines else None
        ),
        search_log=live_lines.group(1) if live_lines else None,
        missed_samples=text.count("reexport_cache_only: MISS "),
        aborted=bool(_ABORT_RE.search(text)),
        source="stdout",
    )


# ---------------------------------------------------------------------------
# The census (counter 16, one instrument, two exports)
# ---------------------------------------------------------------------------


def _note_counts(people_rows: list[dict[str, str]]) -> dict[str, int]:
    """Rows whose ``notes`` cell opens with one of the M064 guard notes.

    Both guard notes are written once per withheld decision (the S02 note on
    BOTH nodes of the pair), so this is a row count, not a pair count -- the
    report labels it ``*_rows`` for exactly that reason."""
    counts = {label: 0 for label, _ in NOTE_MARKERS}
    for row in people_rows:
        notes = row.get("notes") or ""
        for label, marker in NOTE_MARKERS:
            if marker in notes:
                counts[label] += 1
    return counts


def hollow_census(export_dir: Path) -> dict:
    """Counter 16 over one export directory, as a compact dict.

    Uses the recorded census exactly as M064/S01 measured the baseline (same
    module, same helper, same grouping), so the before and after numbers are
    one instrument's output rather than two implementations that must be
    trusted to agree."""
    module = _report_module()
    people_path, relationships_path, _ = module._discover_export_inputs(export_dir)
    people_rows, malformed_people = module.read_people(people_path)
    relationship_rows, malformed_relationships = module.read_relationships(
        relationships_path
    )
    result = module.census(
        people_rows,
        relationship_rows,
        malformed_people_rows=malformed_people,
        malformed_relationship_rows=malformed_relationships,
    )
    refusals = dict(sorted(result.hollow_duplicate_pairs_refusals.items()))
    clean = result.hollow_duplicate_pairs_clean
    contaminated = result.hollow_duplicate_pairs_contaminated
    ambiguous = result.hollow_duplicate_pairs_ambiguous
    return {
        "people_rows": result.people_rows,
        "relationship_rows": result.relationship_rows,
        "clean": clean,
        "contaminated": contaminated,
        "ambiguous": ambiguous,
        "refusals": refusals,
        "pairs_total": clean + contaminated + ambiguous + sum(refusals.values()),
        "inv03_notes": _note_counts(people_rows),
    }


def delta(before: dict, after: dict) -> dict:
    """after - before for every counter the report compares."""
    keys = ("clean", "contaminated", "ambiguous", "pairs_total")
    return {key: after[key] - before[key] for key in keys}


def evaluate_checks(after: dict, gedcom: dict | None = None) -> dict[str, bool]:
    """The checks the counter measures directly.

    ``after_clean_zero`` is the slice's mechanical claim: every clean hollow
    pair (a source-less twin restating its sourced keeper's vital data) is
    one node in the replayed export. Contaminated and ambiguous counts are
    reported, not gated -- see the module docstring for why equality is not
    a sound gate for them.

    ``after_gedcom_clean`` is added when the replayed export carries a GEDCOM
    to validate; the M064 success criterion is 0 validator errors, 0 duplicate
    ``_SID``, 0 dangling references and 0 duplicate child families. A missing
    GEDCOM adds no check -- ``main`` reports it as could-not-measure instead of
    letting an absent artifact read as clean.
    """
    checks = {"after_clean_zero": after["clean"] == 0}
    if gedcom is not None and gedcom["available"]:
        checks["after_gedcom_clean"] = all(gedcom["gates"].values())
    return checks


# ---------------------------------------------------------------------------
# The replayed export's GEDCOM (M052/S03 validator + M060/S06 child sets)
# ---------------------------------------------------------------------------

_M060_CENSUS_SCRIPT = _SCRIPTS_DIR / "m060_s06_replay_census.py"


# The exact full-export name: ``<base>_people.csv`` pairs with ``<base>.ged``.
_PEOPLE_SUFFIX = "_people.csv"


def _m060_module():
    """Load the M060/S06 census for its ``_duplicate_child_families``.

    That function is the recorded definition of the "no duplicate child
    families" claim (docs section 58), so the claim is re-measured with the
    same instrument rather than a second implementation that must be trusted
    to agree."""
    existing = sys.modules.get("_m064_m060_s06_replay_census")
    if existing is not None:
        return existing
    return _load_script("_m064_m060_s06_replay_census", _M060_CENSUS_SCRIPT)


def discover_gedcom(directory: Path) -> Path | None:
    """The one GEDCOM belonging to ``directory``'s export, or ``None``.

    The crawl writes ``<base>.ged`` beside ``<base>_people.csv``, so that
    exact pair is preferred. A directory holding only GEDCOMs (a fixture, or
    a hand-assembled replay) falls back to the largest ``*.ged`` -- the
    M060/S06 discovery rule -- because the full export is the superset of
    every scoped one.
    """
    directory = Path(directory)
    people_csvs = sorted(directory.glob(f"*{_PEOPLE_SUFFIX}"))
    if len(people_csvs) == 1:
        stem = people_csvs[0].name[: -len(_PEOPLE_SUFFIX)]
        canonical = directory / f"{stem}.ged"
        if canonical.is_file():
            return canonical
    geds = sorted(directory.glob("*.ged"))
    return max(geds, key=lambda path: path.stat().st_size) if geds else None


def gedcom_gate(export_dir: Path) -> dict:
    """Validator report for one export's GEDCOM -- counts and codes only.

    ``available: false`` means the directory holds no GEDCOM: the caller
    reports that as could-not-measure, never as a clean export. The path (and
    therefore the subject's name in the filename) is deliberately not in the
    result -- INV-05.
    """
    path = discover_gedcom(export_dir)
    if path is None:
        return {"available": False, "gates": {}}

    from odessa_tool.gedcom_validate import validate_gedcom

    report = validate_gedcom(str(path))
    text = path.read_text(encoding="utf-8", errors="replace")
    families = _m060_module()._duplicate_child_families(text)
    errors = report.get("errors", [])
    codes = [error.get("code") or "error" for error in errors]
    counts = report.get("counts", {})
    duplicate_sid = codes.count("duplicate_sid")
    dangling = sum(1 for code in codes if code.startswith("dangling"))
    duplicate_child_families = families["total"]
    gates = {
        "ok": bool(report.get("ok")),
        "duplicate_sid_zero": duplicate_sid == 0,
        "dangling_refs_zero": dangling == 0,
        "duplicate_child_families_zero": duplicate_child_families == 0,
    }
    return {
        "available": True,
        "ok": gates["ok"],
        "indi": counts.get("indi"),
        "fam": counts.get("fam"),
        "unique_sid": counts.get("unique_sid"),
        "errors": len(errors),
        "duplicate_sid": duplicate_sid,
        "dangling_refs": dangling,
        "duplicate_child_families": duplicate_child_families,
        "duplicate_stid_groups": counts.get("duplicate_stid_groups"),
        "error_kinds": sorted(set(codes)),
        "gates": gates,
    }


# ---------------------------------------------------------------------------
# The ledger
# ---------------------------------------------------------------------------


def ledger_counts(log_path: Path | None) -> dict:
    """Counts of the M064 family-consistency / mint-guard ledger lines.

    Ids, years and URLs are never read: the pattern captures the family,
    the action and the reason only. A missing log reports ``available:
    false`` rather than an empty-but-clean ledger."""
    if log_path is None or not Path(log_path).is_file():
        return {"available": False, "filename": None, "counts": {}}
    text = Path(log_path).read_text(encoding="utf-8", errors="replace")
    counts: dict[str, int] = {}
    for match in _LEDGER_RE.finditer(text):
        key = f"{match.group(1)}/{match.group(2)}/{match.group(3)}"
        counts[key] = counts.get(key, 0) + 1
    return {
        "available": True,
        "filename": Path(log_path).name,
        "counts": dict(sorted(counts.items())),
    }


def newest_search_log(directory: Path) -> Path | None:
    logs = sorted(directory.glob("search_log_*.txt"), key=lambda p: p.stat().st_mtime)
    return logs[-1] if logs else None


# ---------------------------------------------------------------------------
# Report rendering (deterministic, counts only)
# ---------------------------------------------------------------------------


def _signed(value: int) -> str:
    return f"+{value}" if value > 0 else str(value)


def _refusals(block: dict) -> str:
    return " ".join(f"{key}={value}" for key, value in block["refusals"].items()) or "none"


def _notes(block: dict) -> str:
    return " ".join(
        f"{key}={value}" for key, value in block["inv03_notes"].items()
    )


def _flag(value: object) -> str:
    return "true" if value else "false"


def _gedcom_line(side: str, block: dict) -> str:
    """One GEDCOM block, counts and error codes only (never a filename)."""
    if not block["available"]:
        if side == "after":
            return (
                "gedcom after: unavailable -- the validator-clean claim "
                "cannot be measured (no GEDCOM in the replayed export)"
            )
        return f"gedcom {side}: unavailable"
    return (
        f"gedcom {side}: ok={_flag(block['ok'])} indi={block['indi']} "
        f"fam={block['fam']} unique_sid={block['unique_sid']} "
        f"errors={block['errors']} duplicate_sid={block['duplicate_sid']} "
        f"dangling={block['dangling_refs']} "
        f"duplicate_child_families={block['duplicate_child_families']} "
        f"duplicate_stid_groups={block['duplicate_stid_groups']} "
        f"error_kinds={','.join(block['error_kinds']) or 'none'}"
    )


def format_report(result: dict) -> str:
    """The name-free, deterministic report body."""
    replay = result["replay"]
    before = result["before"]
    after = result["after"]
    lines = ["m064 replay census -- counts only (INV-05)"]
    lines.append(
        "replay: verdict={verdict} cache_hits={hits} cache_misses={misses} "
        "live_requests={live} search_log_live_request_lines={log_live} "
        "runner_exit={exit} source={source}".format(
            verdict=replay["verdict"],
            hits=replay["cache_hits"],
            misses=replay["cache_misses"],
            live=replay["live_requests"],
            log_live=replay["search_log_live_request_lines"],
            exit=replay["runner_exit"],
            source=replay["source"],
        )
    )
    if replay["verdict"] == FAILED:
        lines.append("replay failures: " + ",".join(replay["failures"]))
    if replay["verdict"] == DEGRADED:
        lines.append(
            f"replay degraded: {replay['cache_misses']} cache miss(es) served "
            f"(sampled={replay['missed_samples']}) -- the export is measured, "
            "never presented as a clean replay"
        )
    for side in ("before", "after"):
        block = result[side]
        lines.append(
            f"hollow {side}: clean={block['clean']} "
            f"contaminated={block['contaminated']} "
            f"ambiguous={block['ambiguous']} refusals {_refusals(block)}"
        )
        lines.append(f"inv03 {side}: {_notes(block)}")
    lines.append(
        "hollow delta: clean={clean} contaminated={contaminated} "
        "ambiguous={ambiguous} pairs={pairs}".format(
            clean=_signed(result["delta"]["clean"]),
            contaminated=_signed(result["delta"]["contaminated"]),
            ambiguous=_signed(result["delta"]["ambiguous"]),
            pairs=_signed(result["delta"]["pairs_total"]),
        )
    )
    # The population each side was measured over: a truncated replay (a small
    # --max-requests budget, an abort with an empty cache) has few people rows
    # and its delta is not comparable with a full baseline. Reported so a
    # reader can see that instead of inferring a collapse from it.
    lines.append(
        "hollow populations: before_people_rows={before} "
        "after_people_rows={after}".format(
            before=before["people_rows"], after=after["people_rows"]
        )
    )
    lines.append(_gedcom_line("before", result["gedcom"]["before"]))
    lines.append(_gedcom_line("after", result["gedcom"]["after"]))
    ledger = result["ledger"]
    if ledger["available"]:
        rendered = (
            " ".join(f"{key}={value}" for key, value in ledger["counts"].items())
            or "none"
        )
        lines.append(f"ledger: {rendered}")
    else:
        lines.append("ledger: unavailable")
    checks = " ".join(
        f"{key}={_flag(value)}" for key, value in result["checks"].items()
    )
    lines.append(f"checks: {checks}")
    failed = sorted(key for key, value in result["checks"].items() if not value)
    lines.append("checks_failed=" + (",".join(failed) if failed else "none"))
    if result["checks_applied"]:
        lines.append(f"all_checks_true={_flag(result['all_checks_true'])}")
    else:
        lines.append(f"checks_applied=false reason={result['checks_not_applied_reason']}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Replay invocation
# ---------------------------------------------------------------------------


def _runner_argv(args: argparse.Namespace, report_path: Path) -> list[str]:
    """The ``reexport_cache_only.main`` argv this driver replays with."""
    argv = [
        "--given", args.given,
        "--surname", args.surname,
        "--contact", args.contact,
        "--output-dir", args.output_dir,
        "--cache-dir", args.cache_dir,
        "--max-tree-search-depth", str(args.max_tree_search_depth),
        "--max-generations", str(args.max_generations),
        "--max-requests", str(args.max_requests),
        "--max-docs-per-person", str(args.max_docs_per_person),
        "--on-miss", args.on_miss,
        "--report-json", str(report_path),
    ]
    for subject in args.search_subject:
        argv.extend(["--search-subject", subject])
    if args.no_concurrent_union_father_split:
        argv.append("--no-concurrent-union-father-split")
    if args.no_cross_document_row_merge:
        argv.append("--no-cross-document-row-merge")
    if args.no_source_less_mint_guard:
        argv.append("--no-source-less-mint-guard")
    return argv


def run_replay(args: argparse.Namespace, runner_main=None) -> tuple[int, str, Replay]:
    """Run the cache-only replay in-process, returning (rc, stdout, Replay).

    The runner's stdout is captured and returned so the caller can echo it
    (the operator keeps the runner's own provenance lines) and parsed as the
    fallback when the JSON report could not be written.
    """
    if runner_main is None:
        runner_main = _reexport_module().main
    report_path = Path(args.report_json) if args.report_json else (
        Path(args.output_dir) / PROVENANCE_JSON_NAME
    )
    # A stale report from an earlier run must never be read as this run's
    # provenance: remove it before the replay starts.
    report_path.unlink(missing_ok=True)
    argv = _runner_argv(args, report_path)
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        try:
            rc = runner_main(argv)
        except SystemExit as exc:  # the runner exits loudly on unusable input
            rc = int(exc.code) if isinstance(exc.code, int) else 1
    text = buffer.getvalue()
    provenance: Replay | None = None
    if report_path.is_file():
        try:
            provenance = replay_from_json(
                json.loads(report_path.read_text(encoding="utf-8"))
            )
        except (OSError, ValueError):
            provenance = None
    if provenance is None:
        provenance = replay_from_stdout(text)
    return rc, text, provenance


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "M064 cache-only replay census: replay provenance (hit/miss/live "
            "counts, DEGRADED verdict) plus the before/after hollow-pair "
            "census. Counts only; never prints a name."
        )
    )
    parser.add_argument("--export-dir", type=Path, default=None,
                        help="analysis mode: the ALREADY-REPLAYED export directory "
                             "(no replay is run); requires --replay-log or "
                             "--replay-json")
    parser.add_argument("--baseline-export-dir", type=Path, required=True,
                        help="the 'before' export the replayed export is compared "
                             "with; must differ from the replayed directory")
    parser.add_argument("--replay-log", type=Path, default=None,
                        help="analysis mode: the cache-only runner's captured stdout")
    parser.add_argument("--replay-json", type=Path, default=None,
                        help="analysis mode: the runner's --report-json file")
    parser.add_argument("--search-log", type=Path, default=None,
                        help="the run's search log for the ledger counts "
                             "(default: newest search_log_*.txt in the export dir)")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    parser.add_argument("--write-json", type=Path, default=None,
                        help="also write the JSON result here (gitignored location)")

    run = parser.add_argument_group("run mode (drives the replay)")
    run.add_argument("--given")
    run.add_argument("--surname")
    run.add_argument("--contact", help="User-Agent contact string (never stored)")
    run.add_argument("--output-dir", default="odessa_results/M064_replay",
                     help="replay output directory; also the 'after' export")
    run.add_argument("--cache-dir", default=".odessa_cache")
    run.add_argument("--max-tree-search-depth", type=int, default=2)
    run.add_argument("--max-generations", type=int, default=5)
    run.add_argument("--max-requests", type=int, default=5000)
    run.add_argument("--max-docs-per-person", type=int, default=10)
    run.add_argument("--on-miss", choices=["abort", "empty404"], default="empty404",
                     help="forwarded to the runner: empty404 completes a degraded "
                          "replay (reported as DEGRADED), abort fails loudly")
    run.add_argument("--search-subject", action="append", default=[], metavar="NAME",
                     help="forwarded to the runner (repeatable)")
    run.add_argument("--no-concurrent-union-father-split", action="store_true",
                     help="forwarded: the M061 father-split rollback")
    run.add_argument("--no-cross-document-row-merge", action="store_true",
                     help="forwarded: the M057 cross-document-row merge rollback")
    run.add_argument("--no-source-less-mint-guard", action="store_true",
                     help="forwarded: the M064/S03 mint-guard rollback (the "
                          "pre-M064 'before' half of an A/B replay)")
    run.add_argument("--report-json", type=Path, default=None,
                     help="where the runner writes its provenance JSON "
                          f"(default: <output-dir>/{PROVENANCE_JSON_NAME})")
    return parser


def main(argv: list[str] | None = None, runner_main=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # In --json mode stdout carries the JSON result alone; everything else a
    # run produces (the runner's echoed provenance) goes to stderr.
    echo = sys.stderr if args.json else sys.stdout

    if args.export_dir is not None:
        # Analysis mode: no replay. Exactly one captured report must be given.
        if (args.replay_log is None) == (args.replay_json is None):
            parser.error(
                "analysis mode (--export-dir) needs exactly one of "
                "--replay-log or --replay-json"
            )
        if args.given or args.surname or args.contact:
            parser.error(
                "--given/--surname/--contact belong to run mode; "
                "analysis mode reads a captured report instead"
            )
        target = Path(args.export_dir)
        if args.replay_json is not None:
            try:
                provenance = replay_from_json(
                    json.loads(Path(args.replay_json).read_text(encoding="utf-8"))
                )
            except (OSError, ValueError) as exc:
                parser.error(f"cannot read --replay-json {args.replay_json}: {exc}")
        else:
            try:
                text = Path(args.replay_log).read_text(
                    encoding="utf-8", errors="replace")
            except OSError as exc:
                parser.error(f"cannot read --replay-log {args.replay_log}: {exc}")
            provenance = replay_from_stdout(text)
    else:
        # Run mode: drive the replay, then census its output.
        missing = [
            flag
            for flag, value in (
                ("--given", args.given),
                ("--surname", args.surname),
                ("--contact", args.contact),
            )
            if not value
        ]
        if missing:
            parser.error(
                "run mode needs " + ", ".join(missing)
                + " (or use --export-dir with --replay-log/--replay-json)"
            )
        if args.replay_log is not None or args.replay_json is not None:
            parser.error(
                "--replay-log/--replay-json analyse a captured run; run mode "
                "drives the replay itself (drop them, or pass --export-dir)"
            )
        try:
            rc, text, provenance = run_replay(args, runner_main=runner_main)
        except Exception as exc:  # noqa: BLE001 - could-not-measure, never red
            sys.stderr.write(
                f"m064_replay_census: COULD NOT MEASURE: {type(exc).__name__}: {exc}\n"
            )
            return EXIT_BAD_INPUT
        # Echo the runner's own lines: the operator keeps the provenance and
        # the census report below reads as a separate, deterministic block.
        echo.write(text)
        if rc != 0 and provenance.runner_exit is None:
            # The runner died before printing its exit line; do not let the
            # missing provenance read as a clean replay.
            provenance = Replay(aborted=True, source=provenance.source)
        target = Path(args.output_dir)

    target = Path(target)
    baseline = Path(args.baseline_export_dir)
    if not target.is_dir():
        parser.error(f"replayed export directory not found: {target}")
    if not baseline.is_dir():
        parser.error(f"baseline export directory not found: {baseline}")
    if target.resolve() == baseline.resolve():
        parser.error(
            "--baseline-export-dir must differ from the replayed export "
            "directory (a before/after comparison needs two exports)"
        )
    try:
        before = hollow_census(baseline)
    except (ValueError, OSError) as exc:
        parser.error(f"cannot census the baseline export: {exc}")
    try:
        after = hollow_census(target)
    except (ValueError, OSError) as exc:
        parser.error(f"cannot census the replayed export: {exc}")

    search_log = args.search_log
    if search_log is None:
        search_log = newest_search_log(target)
    ledger = ledger_counts(search_log)

    try:
        gedcom_before = gedcom_gate(baseline)
        gedcom_after = gedcom_gate(target)
    except (OSError, ImportError) as exc:
        # A GEDCOM that exists but cannot be read is not a finding about the
        # file (the validator's contract); it is could-not-measure. An
        # environment that cannot load the M060/S06 child-set instrument is
        # the same class of answer, never a measured red.
        sys.stderr.write(
            f"m064_replay_census: COULD NOT MEASURE: cannot measure the "
            f"GEDCOM gate: {type(exc).__name__}: {exc}\n"
        )
        return EXIT_BAD_INPUT

    checks = evaluate_checks(after, gedcom_after)
    verdict, _ = provenance.verdict()
    gedcom_measured = gedcom_after["available"]
    result: dict = {
        "replay": provenance.as_dict(),
        "before": before,
        "after": after,
        "delta": delta(before, after),
        "gedcom": {"before": gedcom_before, "after": gedcom_after},
        "ledger": ledger,
        "checks": checks,
        "all_checks_true": all(checks.values()),
    }
    if verdict == CLEAN and gedcom_measured:
        result["checks_applied"] = True
        result["checks_not_applied_reason"] = None
    else:
        result["checks_applied"] = False
        if verdict == DEGRADED:
            reason = "replay-degraded"
        elif verdict == FAILED:
            reason = "replay-failed"
        else:
            reason = "gedcom-unavailable"
        result["checks_not_applied_reason"] = reason

    if args.write_json is not None:
        # An unwritable report path is could-not-measure, not a measured red:
        # the exit code must never say "a check failed" for an I/O problem.
        try:
            args.write_json.parent.mkdir(parents=True, exist_ok=True)
            args.write_json.write_text(
                json.dumps(result, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            sys.stderr.write(
                f"m064_replay_census: COULD NOT MEASURE: cannot write "
                f"--write-json: {exc}\n"
            )
            return EXIT_BAD_INPUT

    if args.json:
        sys.stdout.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    else:
        sys.stdout.write(format_report(result))

    if verdict == FAILED:
        return EXIT_CHECK_FAILED
    if verdict == DEGRADED:
        return EXIT_DEGRADED
    if not gedcom_measured:
        # CLEAN provenance, but the export carries no GEDCOM: the validator
        # claim is unmeasurable, not clean.
        return EXIT_BAD_INPUT
    return EXIT_CLEAN if result["all_checks_true"] else EXIT_CHECK_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
