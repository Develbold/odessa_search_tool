"""Backfill missing stable fact identities from a backup export snapshot (M056/S03).

A verdict sidecar (``review_verdicts``) is append-only and keyed by the
export's ``fact_id``, which embeds the in-run ``P<n>`` person handle and
therefore recycles when a re-crawl renumbers people (D150).  The explorer's
read path resolves a stored record by a three-tier order (M056/S03):
``stable_fact_id`` -> a drift-safe ``fact_id`` -> an unambiguous legacy
``stable_key``.  A *legacy* label can still be unresolvable from the current
index alone: it was recorded before either identity existed (or its
``stable_key`` is ambiguous), and the fact it names was renamed by a later
crawl.  Its old ``fact_id`` -- together with the identity that fact carried
at the time -- survives in a **backup export snapshot** (an earlier
``_review.json``).

This offline migration rebuilds the missing identity from that snapshot and
reattaches the label, using the M056/S01 two-line contract: a ``cleared``
tombstone on the SOURCE fact id (so the reviewer's one judgment no longer
counts twice) and a live record on the TARGET fact id carrying the TARGET's
``stable_fact_id``/``stable_key`` (so the next re-crawl binds by the current
identity, not by the stale or conflicting source identity).  It never
rewrites or deletes an existing sidecar line and never mutates the index: the
only disk writes are the backup and the appended lines, the same
annotation-only boundary ``review_verdicts`` honours (MEM046).

Planning:

1. ``load_review_export(index)`` loads the current ``_review.json`` and
   yields ``facts_by_id`` (``FactEntry``).  Build
   ``stable_fact_id -> [fact_id]`` and ``stable_key -> [fact_id]`` maps with
   ``review_verdicts.stable_fact_id_for_fact`` / ``stable_key_for_fact`` --
   the same maps ``build_stable_id_to_ids``/``build_key_to_ids`` in
   ``scripts/reanchor_verdicts_by_stable_id.py`` build.
2. Parse the sidecar in order, keeping the last record per ``fact_id`` (the
   store's documented last-line-wins rule).  Malformed and fact_id-less
   lines are counted, never echoed -- a comment may carry real family data
   (INV-05).
3. Only ``verdict in {"correct", "incorrect"}`` participates.  ``cleared``
   tombstones and ``missing`` recall reports are skipped and counted.
4. Resolve each participating record against the CURRENT index with the
   explorer's order (``ReviewSession.resolve_fact_target``): a stored
   ``stable_fact_id`` naming exactly one fact; else the record's own
   ``fact_id`` when it exists and its stored ``stable_key`` still matches
   the fact's content; else an unambiguous ``stable_key``.  Anything that
   resolves is ``already_bound`` and needs no backfill.  An identity naming
   more than one fact is never used (INV-02).
5. For an unresolved record, look its stored ``fact_id`` up in each
   ``--snapshot`` export (in the order given).  Derive
   ``stable_fact_id_for_fact(snapshot_fact)`` and resolve that identity
   against the current index.  Every distinct current target across the
   snapshots is collected: exactly one -> a backfill candidate; more than
   one -> ``ambiguous`` (never guessed); none -> ``gone`` when some snapshot
   named the fact with an identity, ``unverifiable`` when no snapshot fact
   carried a derivable identity at all (an old index written before D151 --
   the identity is genuinely lost, never fabricated).
6. Candidates are deduplicated per *target* fact id: the newest
   ``recorded_at`` wins and ties break by source ``fact_id`` ascending (the
   explorer's ``_reviewed_by_key`` rule); losers are counted ``superseded``.
   A source whose target already holds a live record at least as new as the
   source is dropped as ``already_bound``, so an operator's fresher manual
   re-review survives.
7. The plan carries the original content (``verdict``/``comment``/
   ``recorded_at``) plus two identities: the TARGET's ``stable_key`` and
   ``stable_fact_id`` (derived from the current index's target fact) and the
   SOURCE record's ``person_id``, ``fact_kind``, ``stable_key`` and
   ``stable_fact_id`` (which the tombstone must carry).  The report renders
   ids only, so stdout stays name-free (INV-05).  ``--fact-ids-file`` writes
   the source/target id pairs for operator inspection.

Apply (``--apply``; the default is a dry run) appends the planned records
directly rather than calling ``VerdictStore.record()``: ``record()`` stamps
``recorded_at`` to *now*, which would destroy the original provenance and
change the sidecar's newest-wins ordering.  The migration preserves the
original ``recorded_at`` byte-for-byte.  The steps, in order:

1. Re-read the sidecar and compare its size + SHA-256 with the bytes the
   plan was computed from.  Any change aborts with exit code 3 before a
   single write.  The plan is re-derived and must match the original one,
   otherwise the run is refused as a validation error (exit 2).
2. Write a byte-for-byte backup
   ``<sidecar>.pre-backfill-<UTC timestamp>`` before any append.  A run
   with nothing to append writes no backup at all.
3. Append TWO JSON lines per planned backfill, in target-id order and per
   entry tombstone-then-live, then ``fsync``.  The tombstone is a
   ``cleared`` record on the SOURCE fact id stamped with one ``now``
   timestamp and inheriting the source's ``person_id``/``fact_kind`` and
   (when stored) ``stable_key``/``stable_fact_id`` -- mirroring
   ``VerdictStore.clear()``.  The live record is the ``VerdictStore``
   record shape under the TARGET fact id, preserving the ORIGINAL
   ``recorded_at`` and stamping the TARGET's ``stable_key`` and
   ``stable_fact_id``.  Existing lines are never touched or rewritten.  A
   target whose live record already carries the same verdict, comment and
   ``recorded_at`` (and whose source is already cleared) is skipped and
   counted ``already_bound``, so a second ``--apply`` appends zero lines and
   writes no backup.  A record that still resolves nowhere after consulting
   every snapshot is reported (gone/ambiguous/unverifiable) and left
   clearable -- never rewritten or guessed (INV-02/INV-03).
4. Reload through ``VerdictStore.load()`` and assert every target fact id
   now has the intended live record and every distinct source fact id a
   ``cleared`` tombstone.  A failed assertion exits non-zero (4) with a
   name-free message; the backup remains in place.

Exit codes: 0 success (dry or applied), 2 load/IO/validation error, 3 the
sidecar changed between planning and writing, 4 the post-apply reload did
not observe every intended record (the live backfill or its source
tombstone).

Usage (dry run is the default; ``--apply`` is required to write):
  python scripts/backfill_verdicts_from_snapshot.py \
      --sidecar  odessa_results/<base>_review_verdicts.jsonl \
      --index    odessa_results/<base>_review.json \
      --snapshot odessa_results/backups/older_review.json \
      [--snapshot odessa_results/backups/oldest_review.json] \
      [--fact-ids-file ids.jsonl] [--apply]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# Ensure the worktree source is found before an editable install that may
# point at another checkout (same preamble as the sibling migrations).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool.review_harness import FactEntry, load_review_export  # noqa: E402
from odessa_tool.review_verdicts import (  # noqa: E402
    VERDICT_SCHEMA_VERSION,
    VerdictStore,
    stable_fact_id_for_fact,
    stable_key_for_fact,
)

#: Verdicts that carry reviewer content to re-bind.  ``cleared`` is a
#: tombstone and ``missing`` is a recall report; neither names a fact this
#: migration can re-bind.
PARTICIPATING_VERDICTS: frozenset[str] = frozenset({"correct", "incorrect"})

SUMMARY_PREFIX = "backfill_verdicts_from_snapshot:"

#: Exit codes, restated here (mirroring the S01 re-anchor migration) so the
#: CLI and its tests share one vocabulary.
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
    verdicts yet).  Malformed JSON and non-object / fact_id-less records are
    counted and skipped with a stderr line naming only the line number and
    path -- never the line's content (INV-05).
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
            if (
                not isinstance(obj, dict)
                or not isinstance(obj.get("fact_id"), str)
                or not obj["fact_id"]
            ):
                scan.missing_fact_id += 1
                print(
                    f"{SUMMARY_PREFIX} skipping record without fact_id at line "
                    f"{lineno} in {sidecar_path}",
                    file=sys.stderr,
                )
                continue
            scan.records[obj["fact_id"]] = obj
    return scan


def build_stable_id_to_ids(facts_by_id: dict[str, FactEntry]) -> dict[str, list[str]]:
    """Map every non-empty cross-crawl stable fact id to the fact ids it names.

    A fact whose index entry carries no derivable ``stable_fact_id`` (a
    legacy index written before D151) is omitted: an empty identity must
    never match an empty stored field.  Mirrors
    ``scripts/reanchor_verdicts_by_stable_id.build_stable_id_to_ids``.
    """
    stable_id_to_ids: dict[str, list[str]] = {}
    for fact_id, fact in facts_by_id.items():
        stable_id = stable_fact_id_for_fact(fact)
        if stable_id:
            stable_id_to_ids.setdefault(stable_id, []).append(fact_id)
    return stable_id_to_ids


def build_key_to_ids(facts_by_id: dict[str, FactEntry]) -> dict[str, list[str]]:
    """Map every non-empty legacy ``stable_key`` to the fact ids it names.

    Mirrors ``scripts/reanchor_verdicts_by_stable_id.build_key_to_ids``.
    """
    key_to_ids: dict[str, list[str]] = {}
    for fact_id, fact in facts_by_id.items():
        key = stable_key_for_fact(fact)
        if key:
            key_to_ids.setdefault(key, []).append(fact_id)
    return key_to_ids


def owner_person_id(fact: FactEntry) -> str:
    """The index's primary owner person id for one fact, mirroring the
    explorer's join metadata: the person for person/warning facts,
    ``person_a`` for relationship/marriage facts."""
    if fact.kind in ("relationship", "marriage"):
        return (fact.owner or {}).get("person_a") or ""
    return (fact.owner or {}).get("id") or ""


def _verdict_agrees_with_fact(rec: dict, fact: FactEntry | None) -> bool:
    """Whether a record's stored ``stable_key`` still names *fact* (M048).

    Mirrors ``review_explorer._verdict_agrees_with_fact`` for the tier-2
    ("drift-safe fact_id") check: no stored key, an unknown kind, or a
    fact whose key cannot be computed is not refused on a fabricated
    mismatch; otherwise the stored key must equal the key *fact* computes
    now.  A mismatch means a later crawl reused the id for different
    content.
    """
    if fact is None:
        return False
    stored = rec.get("stable_key") or ""
    if not stored:
        return True
    fact_key = stable_key_for_fact(fact)
    if not fact_key:
        return True
    return stored == fact_key


@dataclass
class CurrentIndex:
    """The current export's fact ids plus the two cross-crawl identity maps."""

    facts_by_id: dict[str, FactEntry]
    stable_id_to_ids: dict[str, list[str]]
    key_to_ids: dict[str, list[str]]


def load_current_index(index_path: Path | str) -> CurrentIndex:
    """Load the current review index and build its identity maps.

    ``load_review_export`` raises loudly (OSError/ValueError) for a
    missing/corrupt index; this migration never guesses against a broken
    export.
    """
    facts_by_id = load_review_export(index_path).facts_by_id
    return CurrentIndex(
        facts_by_id=facts_by_id,
        stable_id_to_ids=build_stable_id_to_ids(facts_by_id),
        key_to_ids=build_key_to_ids(facts_by_id),
    )


def resolve_current_target(rec: dict, current: CurrentIndex) -> str | None:
    """The current fact id one stored record names, or ``None``.

    The M056/S03 order, exactly as the explorer's read path applies it:

    1. the stored ``stable_fact_id`` when it names exactly one fact;
    2. the record's own ``fact_id`` when it exists and is drift-safe;
    3. the stored legacy ``stable_key`` when it names exactly one fact.

    An identity naming more than one fact is never used; it falls through
    to the next, independently checked identity (INV-02).
    """
    stored_stable_id = rec.get("stable_fact_id") or ""
    if stored_stable_id:
        ids = current.stable_id_to_ids.get(stored_stable_id) or ()
        if len(ids) == 1:
            return ids[0]
    stored_id = rec.get("fact_id") or ""
    fact = current.facts_by_id.get(stored_id)
    if fact is not None and _verdict_agrees_with_fact(rec, fact):
        return stored_id
    stored_key = rec.get("stable_key") or ""
    if stored_key:
        ids = current.key_to_ids.get(stored_key) or ()
        if len(ids) == 1:
            return ids[0]
    return None


def snapshot_targets(
    rec: dict,
    current: CurrentIndex,
    snapshots: list[dict[str, FactEntry]],
) -> tuple[set[str], bool, bool]:
    """Resolve one unresolved record's legacy id through the snapshots.

    Returns ``(targets, found_in_snapshot, identity_seen)``: every distinct
    current fact id the record's legacy ``fact_id`` names via a snapshot's
    identity, whether any snapshot listed that fact id at all, and whether
    any snapshot fact carried a derivable identity.  Multiple distinct
    targets are ambiguous; the caller never guesses between them.
    """
    stored_id = rec.get("fact_id") or ""
    targets: set[str] = set()
    found = False
    identity_seen = False
    for snapshot in snapshots:
        fact = snapshot.get(stored_id)
        if fact is None:
            continue
        found = True
        identity = stable_fact_id_for_fact(fact)
        if not identity:
            continue
        identity_seen = True
        for target_id in current.stable_id_to_ids.get(identity) or ():
            targets.add(target_id)
    return targets, found, identity_seen


@dataclass
class BackfillPlan:
    """Planned backfill appends plus a name-free counts dict."""

    entries: list[dict] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)

    def id_pairs(self) -> list[dict]:
        """Name-free per-backfill id pairs for ``--fact-ids-file``."""
        return [
            {
                "source_fact_id": entry["source_fact_id"],
                "target_fact_id": entry["target_fact_id"],
                "verdict": entry["verdict"],
                "fact_kind": entry["fact_kind"],
                "matched_by": entry["matched_by"],
                "recorded_at": entry["recorded_at"],
            }
            for entry in self.entries
        ]

    def report(self) -> dict:
        """The name-free JSON report: counts plus id pairs only.

        The stable key embeds the reviewer's name and the comment may embed
        family data, so neither is rendered here (INV-05).
        """
        return {"counts": dict(self.counts), "backfills": self.id_pairs()}

    def summary_line(self) -> str:
        counts = self.counts
        return (
            f"{SUMMARY_PREFIX} backfilled={counts.get('backfilled', 0)} "
            f"already_bound={counts.get('already_bound', 0)} "
            f"gone={counts.get('gone', 0)} "
            f"ambiguous={counts.get('ambiguous', 0)} "
            f"unverifiable={counts.get('unverifiable', 0)} "
            f"tombstoned={counts.get('tombstoned', 0)}"
        )


def _content_matches(record: dict, verdict: str, comment: str, recorded_at: str) -> bool:
    """True when *record* already carries exactly the content a backfill
    would append -- the idempotency guard for a second ``--apply``."""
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


def plan_backfill(
    sidecar_path: Path | str,
    index_path: Path | str,
    snapshot_paths: list[Path | str],
) -> BackfillPlan:
    """Classify live sidecar records against the current index + snapshots.

    Pure: reads the index, the snapshots and the sidecar, writes nothing.
    ``load_review_export`` raises loudly (OSError/ValueError) for a
    missing/corrupt index or snapshot; a missing sidecar is an empty plan.
    """
    current = load_current_index(index_path)
    snapshots: list[dict[str, FactEntry]] = [
        load_review_export(snapshot_path).facts_by_id
        for snapshot_path in snapshot_paths
    ]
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
        "already_bound": 0,
        "backfilled": 0,
        "gone": 0,
        "ambiguous": 0,
        "unverifiable": 0,
        "candidates": 0,
        "tombstoned": 0,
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

        if resolve_current_target(rec, current) is not None:
            # The read path already reattaches this record; nothing to write.
            counts["already_bound"] += 1
            continue

        targets, found, identity_seen = snapshot_targets(rec, current, snapshots)
        if not found:
            counts["gone"] += 1
            continue
        if len(targets) > 1:
            counts["ambiguous"] += 1
            continue
        if not targets:
            # No snapshot identity reaches a current fact: either the fact
            # is genuinely gone, or the snapshot predates D151 and the
            # identity is unrecoverable.  Never fabricated.
            counts["unverifiable" if not identity_seen else "gone"] += 1
            continue

        target_id = targets.pop()
        target_fact = current.facts_by_id[target_id]

        live_target = scan.records.get(target_id)
        # Convergence guard: never backfill over a target whose live record
        # is at least as new as the source.
        if live_target is not None and (
            (live_target.get("recorded_at") or "")
            >= (rec.get("recorded_at") or "")
        ):
            counts["already_bound"] += 1
            continue
        if _content_matches(
            live_target or {},
            verdict,
            rec.get("comment", ""),
            rec.get("recorded_at", ""),
        ):
            counts["already_bound"] += 1
            continue

        stored_stable_id = rec.get("stable_fact_id") or ""
        stored_key = rec.get("stable_key") or ""
        candidates.append(
            {
                "source_fact_id": fact_id,
                "target_fact_id": target_id,
                "verdict": verdict,
                "comment": rec.get("comment", ""),
                "recorded_at": rec.get("recorded_at", ""),
                "person_id": owner_person_id(target_fact),
                "fact_kind": target_fact.kind,
                # The TARGET's identity: the live record must carry the
                # current export's identity, never the stale source one.
                "stable_key": stable_key_for_fact(target_fact),
                "stable_fact_id": stable_fact_id_for_fact(target_fact),
                "matched_by": "snapshot_stable_fact_id",
                # The SOURCE record's identity: the tombstone inherits it
                # exactly as VerdictStore.clear() does.
                "source_person_id": rec.get("person_id", ""),
                "source_fact_kind": rec.get("fact_kind", ""),
                "source_stable_key": stored_key,
                "source_stable_fact_id": stored_stable_id,
            }
        )

    counts["candidates"] = len(candidates)

    # Deduplicate per target fact id: newest recorded_at wins, ties by
    # source fact_id ascending.  Target-id-sorted entries keep the appended
    # lines deterministic.
    by_target: dict[str, dict] = {}
    superseded = 0
    for candidate in candidates:
        target = candidate["target_fact_id"]
        current_entry = by_target.get(target)
        if current_entry is None:
            by_target[target] = candidate
        elif _is_newer(candidate, current_entry):
            by_target[target] = candidate
            superseded += 1
        else:
            superseded += 1

    counts["backfilled"] = len(by_target)
    # Every reattached source is tombstoned (unless source == target), so one
    # judgment yields one cleared source and one live target record.
    counts["tombstoned"] = sum(
        1
        for entry in by_target.values()
        if entry["source_fact_id"] != entry["target_fact_id"]
    )
    counts["superseded"] = superseded
    entries = [by_target[target] for target in sorted(by_target)]
    return BackfillPlan(entries=entries, counts=counts)


def write_fact_ids_file(path: Path | str, plan: BackfillPlan) -> None:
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
    """Outcome of one ``--apply`` run."""

    appended: int = 0
    already_bound: int = 0
    tombstoned: int = 0
    backup_path: Path | None = None
    verified: bool = True

    def summary_line(self) -> str:
        backup = "written" if self.backup_path is not None else "not-needed"
        return (
            f"{SUMMARY_PREFIX} apply appended={self.appended} "
            f"already_bound={self.already_bound} "
            f"tombstoned={self.tombstoned} backup={backup}"
        )


def _entry_record(entry: dict) -> dict:
    """The live JSON line to append for one planned backfill.

    Mirrors the ``VerdictStore.record()`` shape under the TARGET fact id but
    keeps the ORIGINAL ``recorded_at`` so provenance survives and the
    sidecar's newest-wins ordering is unchanged.  ``stable_key`` and
    ``stable_fact_id`` are the TARGET's identity (derived from the current
    index), stored whenever non-empty exactly as ``record()`` would.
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
    if entry["stable_fact_id"]:
        record["stable_fact_id"] = entry["stable_fact_id"]
    return record


def _tombstone_record(entry: dict, recorded_at: str) -> dict:
    """The ``cleared`` tombstone line to append for one backfilled source.

    Clears the SOURCE fact id so the reviewer's single judgment appears
    once, not twice: ``VerdictStore.resolved()`` drops the cleared source and
    keeps only the live target record.  The identity fields mirror
    ``VerdictStore.clear()``'s inheritance of the prior record's
    ``stable_key``/``stable_fact_id`` (omitted when the source carried none).
    """
    record = {
        "schema_version": VERDICT_SCHEMA_VERSION,
        "fact_id": entry["source_fact_id"],
        "verdict": "cleared",
        "comment": "",
        "person_id": entry["source_person_id"],
        "fact_kind": entry["source_fact_kind"],
        "recorded_at": recorded_at,
    }
    if entry["source_stable_key"]:
        record["stable_key"] = entry["source_stable_key"]
    if entry["source_stable_fact_id"]:
        record["stable_fact_id"] = entry["source_stable_fact_id"]
    return record


def _tombstone_live_matches(record: dict | None) -> bool:
    """True when *record* is already the ``cleared`` source tombstone."""
    return record is not None and record.get("verdict") == "cleared"


def _entry_live_matches(record: dict | None, entry: dict) -> bool:
    """True when *record* is the live sidecar record the backfill intended."""
    return record is not None and (
        record.get("verdict") == entry["verdict"]
        and record.get("comment", "") == entry["comment"]
        and record.get("recorded_at", "") == entry["recorded_at"]
        and record.get("stable_key", "") == entry["stable_key"]
        and record.get("stable_fact_id", "") == entry["stable_fact_id"]
    )


def _backup_path_for(sidecar_path: Path) -> Path:
    """``<sidecar>.pre-backfill-<UTC>``; the microsecond stamp keeps repeated
    operator runs (or a test loop) from colliding."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return Path(str(sidecar_path) + f".pre-backfill-{stamp}")


def apply_backfill(
    sidecar_path: Path | str,
    index_path: Path | str,
    snapshot_paths: list[Path | str],
    *,
    plan: BackfillPlan,
    expected_fingerprint: tuple[int, str] | None = None,
) -> ApplyResult:
    """Append *plan*'s backfills to the sidecar; backup first, verify after.

    Raises :class:`StaleSidecarError` when the sidecar's size/hash no longer
    matches *expected_fingerprint* (checked before any write) or when a
    re-plan over the current bytes no longer matches *plan*.  Every other
    IO/parse problem bubbles up for ``main`` to map to exit 2.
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

    replanned = plan_backfill(sidecar_path, index_path, snapshot_paths)
    if replanned.entries != plan.entries or replanned.counts != plan.counts:
        raise StaleSidecarError(
            "plan no longer matches the current export; re-run the dry run"
        )

    if not plan.entries:
        return ApplyResult(appended=0, already_bound=0, tombstoned=0, backup_path=None)

    # Idempotency guard: skip entries the live file already satisfies.  An
    # entry is satisfied only when BOTH halves of the judgment are present:
    # the live target record with the same content AND (for a distinct
    # source) the cleared source tombstone.
    live = VerdictStore(sidecar_path).load()

    def _needs_tombstone(entry: dict) -> bool:
        return entry["source_fact_id"] != entry["target_fact_id"] and not (
            _tombstone_live_matches(live.get(entry["source_fact_id"]))
        )

    def _needs_live(entry: dict) -> bool:
        return not _content_matches(
            live.get(entry["target_fact_id"], {}),
            entry["verdict"],
            entry["comment"],
            entry["recorded_at"],
        )

    to_append = [
        entry
        for entry in plan.entries
        if _needs_tombstone(entry) or _needs_live(entry)
    ]
    already_bound = len(plan.entries) - len(to_append)
    if not to_append:
        return ApplyResult(
            appended=0,
            already_bound=already_bound,
            tombstoned=0,
            backup_path=None,
        )

    # Step 2: byte-for-byte backup of the verified bytes before any append.
    backup_path = _backup_path_for(sidecar_path)
    backup_path.write_bytes(current_bytes)

    # Step 3: append-only batch, tombstone then live per entry in target-id
    # order, fsync once.  Deliberately not VerdictStore.record(): it stamps
    # recorded_at to now, which would destroy provenance.
    tombstone_now = datetime.now(timezone.utc).isoformat()
    appended = 0
    tombstoned = 0
    with open(sidecar_path, "ab") as fh:
        def _write(record: dict) -> None:
            line = json.dumps(record, ensure_ascii=False)
            assert "\n" not in line, "json.dumps produced an embedded newline"
            fh.write(line.encode("utf-8") + b"\n")

        for entry in to_append:
            if _needs_tombstone(entry):
                _write(_tombstone_record(entry, tombstone_now))
                tombstoned += 1
            if _needs_live(entry):
                _write(_entry_record(entry))
                appended += 1
        fh.flush()
        os.fsync(fh.fileno())

    # Step 4: reload through the store and assert the intended live record
    # and (for a distinct source) the source tombstone.
    live_after = VerdictStore(sidecar_path).load()
    verified = True
    for entry in to_append:
        if entry["source_fact_id"] != entry["target_fact_id"] and not (
            _tombstone_live_matches(live_after.get(entry["source_fact_id"]))
        ):
            verified = False
        if not _entry_live_matches(live_after.get(entry["target_fact_id"]), entry):
            verified = False
    return ApplyResult(
        appended=appended,
        already_bound=already_bound,
        tombstoned=tombstoned,
        backup_path=backup_path,
        verified=verified,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill missing cross-crawl stable fact identities from backup "
            "export snapshots and reattach the labels (offline, name-free, "
            "dry run by default)."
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
        "--snapshot", action="append", required=True, default=None,
        help=(
            "Path to a backup <base>_review.json export snapshot (repeatable; "
            "consulted in the order given)"
        ),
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
        help="Write the backup and append the planned backfills.",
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
        # Fingerprint before planning: an --apply that would write against a
        # file the plan never saw refuses with exit 3.
        fingerprint = sidecar_fingerprint(args.sidecar)
        plan = plan_backfill(args.sidecar, args.index, args.snapshot)
    except (OSError, ValueError) as exc:
        print(f"{SUMMARY_PREFIX} error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    result = ApplyResult(appended=0, already_bound=0, backup_path=None)
    if args.apply:
        try:
            result = apply_backfill(
                args.sidecar,
                args.index,
                args.snapshot,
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
                "every backfilled record; the backup remains in place",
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
