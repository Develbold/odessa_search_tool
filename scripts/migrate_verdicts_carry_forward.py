"""Carry live verdicts forward across a re-crawl's shifted fact ids (M048/S02).

A verdict sidecar (``review_verdicts``) is append-only and keyed by the
export's ``fact_id``.  A re-run can shift those ids (sibling/spouse
derivation, person ordering) so a record that was live in cycle 1 is
stranded in cycle 2: its ``fact_id`` no longer names the fact the reviewer
judged, or names nothing at all.  Records written since M022/S08 carry a
cross-cycle ``stable_key`` ("<name>|<field>|<value>") precisely so the fact
can be found again even when the id changed.

This script *carries* those live records forward by appending new records
bound to the current export's fact ids.  It never rewrites or deletes an
existing sidecar line and never mutates the index: the only disk writes are
the backup and appended lines (T02), the same annotation-only boundary
``review_verdicts`` honours (MEM046).

Planning algorithm (this task; no writes):

1. ``load_review_export(index)`` loads the current ``_review.json`` and
   yields ``facts_by_id`` (``FactEntry``).  Build
   ``key_to_ids: dict[str, list[str]]`` with
   ``review_verdicts.stable_key_for_fact(fact)`` for every fact whose key is
   non-empty.  A record that lacks a stored ``stable_key`` is *never* given
   one derived from the current index: the whole point is that a shifted
   index cannot reliably say which old fact the record named, and
   ``scripts/migrate_verdicts_stable_key.py``'s id-based back-fill is
   exactly the unsound guess this migration refuses to repeat.  Such a
   record is counted ``unverifiable`` and left alone.
2. Parse the sidecar in order, keeping the last record per ``fact_id`` (the
   store's documented last-line-wins rule).  Malformed and fact_id-less
   lines are counted, never echoed -- a comment may carry real family data
   (INV-05).
3. Only ``verdict in {"correct", "incorrect"}`` participates.  ``cleared``
   tombstones and ``missing`` recall reports are skipped and counted
   (``cleared``, ``recalls``); any other verdict is counted
   ``other_verdicts``.
4. For a participating record: an empty ``stable_key`` -> ``unverifiable``.
   Otherwise look the key up: zero matches -> ``gone``; more than one ->
   ``ambiguous`` (never guessed); exactly one match whose id equals the
   record's ``fact_id`` -> ``already_bound``; exactly one match otherwise
   -> a *carry* candidate.  That last case covers both a stranded id and a
   recycled id whose stored key names the true current fact.  A record
   whose ``fact_id`` still exists but now names a different fact is also
   counted ``drifted`` for the operator, but the stored key -- not the id
   -- decides the target.

   Before a candidate is kept, the target's own live record is consulted:
   when it exists with a ``recorded_at`` >= the source's, the source is
   counted ``already_bound`` and dropped.  A tie always keeps the live
   record, so a repeat ``--apply`` can never resurrect a superseded
   duplicate as the newest line (which would flip the live content back
   and forth on every re-run), and an operator's fresher manual re-review
   is never clobbered by older carried content.  A live record strictly
   older than the source is still overridden, preserving the first-run
   behaviour for stranded/recycled ids.
5. Carries are deduplicated per *target* fact id: the newest
   ``recorded_at`` wins and ties break by source ``fact_id`` ascending (the
   explorer's ``_reviewed_by_key`` rule); losers are counted ``superseded``
   so the report never hides a dropped candidate.
6. The plan is a list of ``{source_fact_id, target_fact_id, verdict,
   comment, recorded_at, person_id (target owner), fact_kind (index kind),
   stable_key}`` plus a counts dict.  The plan carries the comment and key
   because T02 must append them verbatim; the *report* renders ids only, so
   stdout stays name-free (INV-05).  ``--fact-ids-file`` writes the
   source/target id pairs for operator inspection.

Apply (``--apply``; the default is a dry run) appends the planned records
directly rather than calling ``VerdictStore.record()``: ``record()``
stamps ``recorded_at`` to *now*, which would destroy the original
provenance and change the sidecar's newest-wins ordering.  The migration
preserves the original ``recorded_at`` byte-for-byte.  The steps, in
order:

1. Re-read the sidecar and compare its size + SHA-256 with the bytes the
   plan was computed from.  Any change aborts with exit code 3 before a
   single write (the plan was built against stale content).  The plan is
   re-derived and must match the original one (same last-wins
   classification), otherwise the run is refused as a validation error
   (exit 2).
2. Write a byte-for-byte backup
   ``<sidecar>.pre-carry-forward-<UTC timestamp>`` before any append.
   A run with nothing to append writes no backup at all.
3. Append one JSON line per planned carry, in the ``VerdictStore`` record
   shape, preserving the ORIGINAL ``recorded_at`` and ``stable_key``, then
   ``fsync``.  Existing lines are never touched or rewritten.  A target
   whose live record already carries the same verdict, comment and
   ``recorded_at`` is skipped and counted ``already_bound``, so a second
   ``--apply`` appends zero lines.
4. Reload through ``VerdictStore.load()`` and assert every target fact id
   now has the intended live record.  A failed assertion exits non-zero
   (4) with a name-free message; the backup remains in place.

Exit codes: 0 success (dry or applied), 2 load/IO/validation error, 3 the
sidecar changed between planning and writing, 4 the post-apply reload did
not observe every intended record.

Usage (dry run is the default; ``--apply`` is required to write):
  python scripts/migrate_verdicts_carry_forward.py \
      --sidecar odessa_results/<base>_review_verdicts.jsonl \
      --index   odessa_results/<base>_review.json \
      [--fact-ids-file ids.jsonl] [--apply]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# Ensure the worktree source is found before an editable install that may
# point at another checkout (same preamble as scripts/verdict_ground_truth_gate.py).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool.review_harness import FactEntry, load_review_export  # noqa: E402
from odessa_tool.review_verdicts import (  # noqa: E402
    VERDICT_SCHEMA_VERSION,
    VerdictStore,
    append_verdict_records,
    fact_identity_index,
    resolve_identity_target,
    stable_key_for_fact,
)

#: Verdicts that carry reviewer content to re-bind.  ``cleared`` is a
#: tombstone and ``missing`` is a recall report; neither names a fact to
#: re-bind in this migration.
PARTICIPATING_VERDICTS: frozenset[str] = frozenset({"correct", "incorrect"})

SUMMARY_PREFIX = "migrate_verdicts_carry_forward:"

#: Exit codes, restated here so the CLI and its tests share one vocabulary.
EXIT_OK = 0
EXIT_INPUT_ERROR = 2
EXIT_STALE_SIDECAR = 3
EXIT_VERIFICATION_FAILED = 4


@dataclass
class SidecarScan:
    """One sidecar parse: last-wins live records plus skip counts.

    ``records`` preserves first-seen ``fact_id`` order (a later line
    updates the value without moving the key).  ``malformed`` and
    ``missing_fact_id`` count lines that were skipped; their content is
    never retained or echoed (INV-05).
    """

    records: dict[str, dict]
    malformed: int = 0
    missing_fact_id: int = 0
    empty_lines: int = 0
    total_lines: int = 0


def scan_sidecar(sidecar_path: Path | str) -> SidecarScan:
    """Parse *sidecar_path* with the store's last-line-wins rule.

    A missing sidecar is an empty scan, not an error (a fresh export has no
    verdicts yet).  Malformed JSON and non-object / fact_id-less records
    are counted and skipped with a stderr line naming only the line number
    and path -- never the line's content (INV-05).
    """
    sidecar_path = Path(sidecar_path)
    scan = SidecarScan(records={})
    if not sidecar_path.exists():
        return scan
    with open(sidecar_path, encoding="utf-8") as fh:
        for lineno, raw in enumerate(fh, start=1):
            scan.total_lines += 1
            raw = raw.rstrip("\n")
            if not raw.strip():
                scan.empty_lines += 1
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                scan.malformed += 1
                print(
                    f"{SUMMARY_PREFIX} skipping malformed line {lineno} in "
                    f"{sidecar_path}",
                    file=sys.stderr,
                )
                continue
            if not isinstance(obj, dict) or not isinstance(obj.get("fact_id"), str) or not obj["fact_id"]:
                scan.missing_fact_id += 1
                print(
                    f"{SUMMARY_PREFIX} skipping record without fact_id at line "
                    f"{lineno} in {sidecar_path}",
                    file=sys.stderr,
                )
                continue
            scan.records[obj["fact_id"]] = obj
    return scan


def build_key_to_ids(facts_by_id: dict[str, FactEntry]) -> dict[str, list[str]]:
    """Map every non-empty cross-cycle stable key to the fact ids it names.

    Delegates to ``review_verdicts.fact_identity_index`` -- the ONE identity
    builder the explorer, the export hook and every offline script share
    (M066/S03/T02).  A fact id whose kind yields no key is omitted: an
    empty key must never match an empty stored key.
    """
    return fact_identity_index(facts_by_id).stable_key


def owner_person_id(fact: FactEntry) -> str:
    """The index's primary owner person id for one fact, mirroring the
    explorer's ``_index_fact_map`` join metadata: the person for
    person/warning facts, ``person_a`` for relationship/marriage facts."""
    if fact.kind in ("relationship", "marriage"):
        return (fact.owner or {}).get("person_a") or ""
    return (fact.owner or {}).get("id") or ""


@dataclass
class CarryPlan:
    """Planned carry-forward appends plus a name-free counts dict.

    ``entries`` are the surviving carries (one per target fact id), each
    carrying the content T02 must append.  ``counts`` classifies every live
    record so an operator can see exactly what was and was not carried.
    """

    entries: list[dict] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)

    def id_pairs(self) -> list[dict]:
        """Name-free per-carry id pairs for ``--fact-ids-file``."""
        return [
            {
                "source_fact_id": entry["source_fact_id"],
                "target_fact_id": entry["target_fact_id"],
                "verdict": entry["verdict"],
                "fact_kind": entry["fact_kind"],
                "recorded_at": entry["recorded_at"],
            }
            for entry in self.entries
        ]

    def report(self) -> dict:
        """The name-free JSON report: counts plus id pairs only.

        The stable key embeds the reviewer's name and the comment may embed
        family data, so neither is rendered here (INV-05).  T02's applier
        reads ``entries`` directly; the operator sees ids only.
        """
        return {"counts": dict(self.counts), "carries": self.id_pairs()}

    def summary_line(self) -> str:
        counts = self.counts
        return (
            f"{SUMMARY_PREFIX} carried={counts.get('carried', 0)} "
            f"ambiguous={counts.get('ambiguous', 0)} "
            f"gone={counts.get('gone', 0)} "
            f"drifted={counts.get('drifted', 0)} "
            f"already_bound={counts.get('already_bound', 0)} "
            f"superseded={counts.get('superseded', 0)} "
            f"unverifiable={counts.get('unverifiable', 0)} "
            f"cleared={counts.get('cleared', 0)} "
            f"recalls={counts.get('recalls', 0)}"
        )


def _content_matches(record: dict, verdict: str, comment: str, recorded_at: str) -> bool:
    """True when *record* already carries exactly the content a carry would
    append.  Used at planning time and again before appending, so a second
    ``--apply`` (or a re-plan over an already-carried sidecar) is a no-op."""
    return (
        record.get("verdict") == verdict
        and record.get("comment", "") == comment
        and record.get("recorded_at", "") == recorded_at
    )


def _is_newer(candidate: dict, current: dict) -> bool:
    """The ``_reviewed_by_key`` ordering: higher ``recorded_at`` wins; a tie
    breaks toward the smaller source ``fact_id`` (ascending)."""
    candidate_date = candidate.get("recorded_at") or ""
    current_date = current.get("recorded_at") or ""
    if candidate_date != current_date:
        return candidate_date > current_date
    return candidate["source_fact_id"] < current["source_fact_id"]


def plan_carry_forward(
    sidecar_path: Path | str, index_path: Path | str
) -> CarryPlan:
    """Classify live sidecar records against *index_path*; return a plan.

    Pure: reads the index and sidecar, writes nothing.  ``load_review_export``
    raises loudly (OSError/ValueError) for a missing/corrupt index; a missing
    sidecar is an empty plan.
    """
    facts_by_id = load_review_export(index_path).facts_by_id
    # One shared identity index for the whole pass: the resolution walk is
    # O(1) per record, so this must not be rebuilt inside the loop.
    identity_index = fact_identity_index(facts_by_id)
    scan = scan_sidecar(sidecar_path)

    counts: dict[str, int] = {
        "lines": scan.total_lines,
        "kept_records": len(scan.records),
        "malformed": scan.malformed,
        "missing_fact_id": scan.missing_fact_id,
        "empty_lines": scan.empty_lines,
        "cleared": 0,
        "recalls": 0,
        "other_verdicts": 0,
        "unverifiable": 0,
        "already_bound": 0,
        "ambiguous": 0,
        "gone": 0,
        "drifted": 0,
        "candidates": 0,
        "carried": 0,
        "superseded": 0,
    }

    candidates: list[dict] = []
    for fact_id, rec in scan.records.items():
        verdict = rec.get("verdict")
        if verdict == "cleared":
            counts["cleared"] += 1
            continue
        if verdict == "missing":
            counts["recalls"] += 1
            continue
        if verdict not in PARTICIPATING_VERDICTS:
            counts["other_verdicts"] += 1
            continue

        stored_key = rec.get("stable_key") or ""
        if not stored_key:
            # Never back-fill a key from the index: a shifted index would
            # guess the wrong fact (the bug this migration exists to fix).
            counts["unverifiable"] += 1
            continue

        current_key = ""
        if fact_id in facts_by_id:
            current_key = stable_key_for_fact(facts_by_id[fact_id])
        if fact_id in facts_by_id and current_key != stored_key:
            # The id still exists but now names a different fact: a recycled
            # id.  The stored key, not the id, chooses the target below.
            counts["drifted"] += 1

        # One shared resolution walk (M066/S03/T02): this migration trusts
        # the legacy key alone, so an identity the record does not carry is
        # never consulted.  ``stop_on_ambiguous`` keeps the documented
        # never-guess classification rather than falling through.
        resolution = resolve_identity_target(
            rec, facts_by_id=facts_by_id, index=identity_index,
            tiers=("stable_key",), stop_on_ambiguous=True,
        )
        if resolution.reason == "gone":
            counts["gone"] += 1
            continue
        if resolution.reason == "ambiguous":
            counts["ambiguous"] += 1
            continue

        target_id = resolution.target.fact_id
        target_fact = resolution.target.fact
        if target_id == fact_id and current_key == stored_key:
            counts["already_bound"] += 1
            continue

        # Re-run convergence guard: never carry over a target whose live
        # record is at least as new as the source.  Without this, a
        # superseded duplicate (older recorded_at, different content) whose
        # newer competitor was skipped as already-bound would be appended
        # on every run, resurrecting the older verdict as the newest line
        # and flip-flopping the live content forever.  A tie keeps the live
        # record, so an operator's fresher manual re-review also survives.
        live_target = scan.records.get(target_id)
        if live_target is not None and (
            (live_target.get("recorded_at") or "")
            >= (rec.get("recorded_at") or "")
        ):
            counts["already_bound"] += 1
            continue

        # Idempotency: if the target already carries this exact content
        # (verdict, comment, original recorded_at), appending again would
        # only duplicate the line.  This is what makes a second --apply a
        # no-op even though the stranded source record still plans a carry.
        if _content_matches(
            scan.records.get(target_id, {}),
            verdict,
            rec.get("comment", ""),
            rec.get("recorded_at", ""),
        ):
            counts["already_bound"] += 1
            continue

        candidates.append(
            {
                "source_fact_id": fact_id,
                "target_fact_id": target_id,
                "verdict": verdict,
                "comment": rec.get("comment", ""),
                "recorded_at": rec.get("recorded_at", ""),
                "person_id": owner_person_id(target_fact),
                "fact_kind": target_fact.kind,
                "stable_key": stored_key,
            }
        )

    counts["candidates"] = len(candidates)

    # Deduplicate per target fact id: newest recorded_at wins, ties by
    # source fact_id ascending.  The plan order is target-id sorted so the
    # report and the appended lines are deterministic.
    by_target: dict[str, dict] = {}
    superseded = 0
    for candidate in candidates:
        target = candidate["target_fact_id"]
        current = by_target.get(target)
        if current is None:
            by_target[target] = candidate
        elif _is_newer(candidate, current):
            by_target[target] = candidate
            superseded += 1
        else:
            superseded += 1

    counts["carried"] = len(by_target)
    counts["superseded"] = superseded
    entries = [by_target[target] for target in sorted(by_target)]
    return CarryPlan(entries=entries, counts=counts)


def write_fact_ids_file(path: Path | str, plan: CarryPlan) -> None:
    """Write the name-free source/target id pairs as JSONL for the operator."""
    path = Path(path)
    with open(path, "w", encoding="utf-8") as fh:
        for pair in plan.id_pairs():
            fh.write(json.dumps(pair, ensure_ascii=False) + "\n")
        fh.flush()


class StaleSidecarError(Exception):
    """The sidecar changed after the plan was computed (exit 3)."""


def sidecar_fingerprint(sidecar_path: Path | str) -> tuple[int, str]:
    """Size + SHA-256 of the sidecar bytes (``(0, sha256(b""))`` if absent).

    Captured before planning and re-checked immediately before the backup
    and append, so an ``--apply`` that would act on content the plan never
    saw refuses instead of guessing.
    """
    path = Path(sidecar_path)
    data = path.read_bytes() if path.exists() else b""
    return len(data), hashlib.sha256(data).hexdigest()


@dataclass
class ApplyResult:
    """Outcome of one ``--apply`` run.

    ``appended`` counts lines written this run, ``already_bound`` counts
    planned targets the live sidecar already satisfied, and ``backup_path`` is
    ``None`` when there was nothing to append (a no-op run writes no
    backup).  ``verified`` is False only when the post-append reload did
    not observe every intended record.
    """

    appended: int = 0
    already_bound: int = 0
    backup_path: Path | None = None
    verified: bool = True

    def summary_line(self) -> str:
        backup = "written" if self.backup_path is not None else "not-needed"
        return (
            f"{SUMMARY_PREFIX} apply appended={self.appended} "
            f"already_bound={self.already_bound} backup={backup}"
        )


def _entry_record(entry: dict) -> dict:
    """The JSON line to append for one planned carry.

    Mirrors the ``VerdictStore.record()`` shape, but keeps the ORIGINAL
    ``recorded_at`` (instead of stamping now) so provenance survives and
    the sidecar's newest-wins ordering is unchanged.  ``stable_key`` is
    stored whenever the source carried one, as ``record()`` would.
    """
    record = {
        "schema_version": VERDICT_SCHEMA_VERSION,
        "fact_id": entry["target_fact_id"],
        "verdict": entry["verdict"],
        "comment": entry["comment"],
        "person_id": entry["person_id"],
        "fact_kind": entry["fact_kind"],
        "recorded_at": entry["recorded_at"],
    }
    if entry["stable_key"]:
        record["stable_key"] = entry["stable_key"]
    return record


def _entry_live_matches(record: dict | None, entry: dict) -> bool:
    """True when *record* is the live sidecar record the carry intended."""
    return record is not None and (
        record.get("verdict") == entry["verdict"]
        and record.get("comment", "") == entry["comment"]
        and record.get("recorded_at", "") == entry["recorded_at"]
        and record.get("stable_key", "") == entry["stable_key"]
    )


def _backup_path_for(sidecar_path: Path) -> Path:
    """``<sidecar>.pre-carry-forward-<UTC>``; microsecond stamp keeps
    repeated operator runs (or a test loop) from colliding."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return Path(str(sidecar_path) + f".pre-carry-forward-{stamp}")


def apply_carry_forward(
    sidecar_path: Path | str,
    index_path: Path | str,
    *,
    plan: CarryPlan,
    expected_fingerprint: tuple[int, str] | None = None,
) -> ApplyResult:
    """Append *plan*'s carries to the sidecar; backup first, verify after.

    Raises :class:`StaleSidecarError` when the sidecar's size/hash no
    longer matches *expected_fingerprint* (checked before any write) or
    when a re-plan over the current bytes no longer matches *plan*.
    Every other IO/parse problem bubbles up for ``main`` to map to exit 2.
    """
    sidecar_path = Path(sidecar_path)

    # Step 1: re-read and prove the plan still describes this exact file.
    current_bytes = sidecar_path.read_bytes() if sidecar_path.exists() else b""
    current_fingerprint = (
        len(current_bytes), hashlib.sha256(current_bytes).hexdigest()
    )
    if (
        expected_fingerprint is not None
        and current_fingerprint != expected_fingerprint
    ):
        raise StaleSidecarError(
            "sidecar changed between planning and writing; "
            "re-run the dry run against the current file"
        )

    replanned = plan_carry_forward(sidecar_path, index_path)
    if replanned.entries != plan.entries or replanned.counts != plan.counts:
        raise StaleSidecarError(
            "plan no longer matches the current export; re-run the dry run"
        )

    if not plan.entries:
        return ApplyResult(appended=0, already_bound=0, backup_path=None)

    # Idempotency guard: skip targets the live file already satisfies
    # (a previous --apply, or an equivalent record written by hand).
    live = VerdictStore(sidecar_path).load()
    to_append = [
        entry
        for entry in plan.entries
        if not _content_matches(
            live.get(entry["target_fact_id"], {}),
            entry["verdict"],
            entry["comment"],
            entry["recorded_at"],
        )
    ]
    already_bound = len(plan.entries) - len(to_append)
    if not to_append:
        return ApplyResult(
            appended=0, already_bound=already_bound, backup_path=None
        )

    # Step 2: byte-for-byte backup of the verified bytes before any append.
    backup_path = _backup_path_for(sidecar_path)
    backup_path.write_bytes(current_bytes)

    # Step 3: append-only batch through the ONE shared append path (M066/
    # S03/T02), one JSON line per carry and one fsync.  Deliberately not
    # VerdictStore.record(): it stamps recorded_at to now, which would
    # destroy provenance and newest-wins ordering.
    append_verdict_records(
        sidecar_path, [_entry_record(entry) for entry in to_append]
    )

    # Step 4: reload through the store and assert the intended live record.
    live_after = VerdictStore(sidecar_path).load()
    verified = all(
        _entry_live_matches(live_after.get(entry["target_fact_id"]), entry)
        for entry in to_append
    )
    return ApplyResult(
        appended=len(to_append),
        already_bound=already_bound,
        backup_path=backup_path,
        verified=verified,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Carry live verdicts forward across a re-crawl's shifted fact "
            "ids (offline, name-free, dry run by default)."
        )
    )
    parser.add_argument(
        "--sidecar", required=True,
        help="Path to the <base>_review_verdicts.jsonl sidecar",
    )
    parser.add_argument(
        "--index", required=True,
        help="Path to the current <base>_review.json index",
    )
    parser.add_argument(
        "--fact-ids-file", default=None,
        help="Optional path to write the source/target fact-id pairs (JSONL)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Plan and report only (the default). Conflicts with --apply.",
    )
    parser.add_argument(
        "--apply", action="store_true",
        help="Write the backup and append the planned carries.",
    )
    args = parser.parse_args(argv)

    if args.apply and args.dry_run:
        print(
            f"{SUMMARY_PREFIX} error: --apply and --dry-run are mutually "
            "exclusive",
            file=sys.stderr,
        )
        return EXIT_INPUT_ERROR

    try:
        # Fingerprint before planning: an --apply that would write against
        # a file the plan never saw refuses with exit 3.
        fingerprint = sidecar_fingerprint(args.sidecar)
        plan = plan_carry_forward(args.sidecar, args.index)
    except (OSError, ValueError) as exc:
        print(f"{SUMMARY_PREFIX} error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    result = ApplyResult(appended=0, already_bound=0, backup_path=None)
    if args.apply:
        try:
            result = apply_carry_forward(
                args.sidecar,
                args.index,
                plan=plan,
                expected_fingerprint=fingerprint,
            )
        except StaleSidecarError as exc:
            print(f"{SUMMARY_PREFIX} error: {exc}", file=sys.stderr)
            return EXIT_STALE_SIDECAR
        except (OSError, ValueError) as exc:
            print(f"{SUMMARY_PREFIX} error: {exc}", file=sys.stderr)
            return EXIT_INPUT_ERROR
        print(result.summary_line())
        if not result.verified:
            print(
                f"{SUMMARY_PREFIX} error: post-apply reload did not observe "
                "every carried record; the backup remains in place",
                file=sys.stderr,
            )
            return EXIT_VERIFICATION_FAILED

    if args.fact_ids_file:
        try:
            write_fact_ids_file(args.fact_ids_file, plan)
        except OSError as exc:
            print(f"{SUMMARY_PREFIX} error: {exc}", file=sys.stderr)
            return EXIT_INPUT_ERROR

    print(plan.summary_line())
    print(json.dumps(plan.report(), indent=2, ensure_ascii=False))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
