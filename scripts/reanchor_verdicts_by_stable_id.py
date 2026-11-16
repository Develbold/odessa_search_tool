"""Re-anchor live verdicts by the cross-crawl ``stable_fact_id`` (M048/S04).

A verdict sidecar (``review_verdicts``) is append-only and keyed by the
export's ``fact_id``, which embeds the in-run ``P<n>`` person handle and
therefore recycles when a re-crawl renumbers people (D150).  The review
index now exports an additive ``stable_fact_id`` beside every reviewable
fact (D151) and new records persist it, so a record can be bound to the
current export's fact id by the *content* identity rather than by the
legacy ``stable_key`` band-aid (which is not unique: the same name +
field + value can name more than one fact).

This script re-anchors those live records by appending, per judgment, TWO
records: a ``cleared`` tombstone on the SOURCE fact id (so the reviewer's
one judgment no longer counts twice) and a live record on the current
export's fact id carrying the TARGET's ``stable_fact_id``/``stable_key``
(so the next re-crawl binds by the current identity, not by the stale or
conflicting source identity).  It never rewrites or deletes an existing
sidecar line and never mutates the index: the only disk writes are the
backup and the appended lines, the same annotation-only boundary
``review_verdicts`` honours (MEM046).

Planning:

1. ``load_review_export(index)`` loads the current ``_review.json`` and
   yields ``facts_by_id`` (``FactEntry``).  Build
   ``stable_id_to_ids`` with ``review_verdicts.stable_fact_id_for_fact``
   for every fact whose id is non-empty.  A legacy record that carries no
   ``stable_fact_id`` falls back to ``stable_key_for_fact`` exactly like
   the carry-forward migration; a record carrying neither is
   ``unverifiable`` and left alone.  A ``stable_fact_id`` is never
   back-filled from the current index (the same refusal the carry-forward
   migration makes for ``stable_key``: a shifted index cannot reliably say
   which old fact a key-less record named).
2. Parse the sidecar in order, keeping the last record per ``fact_id`` (the
   store's documented last-line-wins rule).  Malformed and fact_id-less
   lines are counted, never echoed -- a comment may carry real family data
   (INV-05).
3. Only ``verdict in {"correct", "incorrect"}`` participates.  ``cleared``
   tombstones and ``missing`` recall reports are skipped and counted
   (``cleared``, ``recalls``); any other verdict is counted
   ``other_verdicts``.
4. For a participating record: no ``stable_fact_id`` and no ``stable_key``
   -> ``unverifiable``.  Otherwise look the identity up: zero matches ->
   ``gone``; more than one -> ``ambiguous`` (never guessed); exactly one
   match whose id equals the record's ``fact_id`` -> ``already_bound``;
   exactly one match otherwise -> a *re-anchor* candidate.  A record whose
   ``fact_id`` still exists but now names different content is also
   counted ``drifted`` for the operator, but the stored identity -- not the
   id -- decides the target.
5. Before a candidate is kept, the target's own live record is consulted:
   when it exists with a ``recorded_at`` >= the source's, or already
   carries the same verdict/comment/recorded_at, the source is counted
   ``already_bound`` and dropped.  That makes a second ``--apply`` a no-op
   and keeps an operator's fresher manual re-review.
6. Candidates are deduplicated per *target* fact id: the newest
   ``recorded_at`` wins and ties break by source ``fact_id`` ascending (the
   explorer's ``_reviewed_by_key`` rule); losers are counted ``superseded``.
7. The plan carries the original content (``verdict``/``comment``/
   ``recorded_at``) plus two identities: the TARGET's ``stable_key`` and
   ``stable_fact_id`` (derived from the current index's target fact, which
   the live record must carry) and the SOURCE record's ``person_id``,
   ``fact_kind``, ``stable_key`` and ``stable_fact_id`` (which the
   tombstone must carry).  The *report* renders ids only, so stdout stays
   name-free (INV-05).  ``--fact-ids-file`` writes the source/target id
   pairs for operator inspection.

Apply (``--apply``; the default is a dry run) appends the planned records
directly rather than calling ``VerdictStore.record()``: ``record()``
stamps ``recorded_at`` to *now*, which would destroy the original
provenance and change the sidecar's newest-wins ordering.  The migration
preserves the original ``recorded_at`` byte-for-byte.  The steps, in order:

1. Re-read the sidecar and compare its size + SHA-256 with the bytes the
   plan was computed from.  Any change aborts with exit code 3 before a
   single write.  The plan is re-derived and must match the original one,
   otherwise the run is refused as a validation error (exit 2).
2. Write a byte-for-byte backup
   ``<sidecar>.pre-reanchor-<UTC timestamp>`` before any append.  A run
   with nothing to append writes no backup at all.
3. Append TWO JSON lines per planned re-anchor, in target-id order and
   per entry tombstone-then-live, then ``fsync``.  The tombstone is a
   ``cleared`` record on the SOURCE fact id stamped with one ``now``
   timestamp and inheriting the source's ``person_id``/``fact_kind`` and
   (when stored) ``stable_key``/``stable_fact_id`` -- mirroring
   ``VerdictStore.clear()``.  The live record is the ``VerdictStore``
   record shape under the TARGET fact id, preserving the ORIGINAL
   ``recorded_at`` and stamping the TARGET's ``stable_key`` and
   ``stable_fact_id``.  Existing lines are never touched or rewritten.  A
   target whose live record already carries the same verdict, comment and
   ``recorded_at`` (and whose source is already cleared) is skipped and
   counted ``already_bound``, so a second ``--apply`` appends zero lines
   and writes no backup.
4. Reload through ``VerdictStore.load()`` and assert every target fact id
   now has the intended live record and every distinct source fact id a
   ``cleared`` tombstone.  A failed assertion exits non-zero (4) with a
   name-free message; the backup remains in place.

Exit codes: 0 success (dry or applied), 2 load/IO/validation error, 3 the
sidecar changed between planning and writing, 4 the post-apply reload did
not observe every intended record (the live re-anchor or its source
tombstone).

Usage (dry run is the default; ``--apply`` is required to write):
  python scripts/reanchor_verdicts_by_stable_id.py \
      --sidecar odessa_results/<base>_review_verdicts.jsonl \
      --index   odessa_results/<base>_review.json \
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
#: tombstone and ``missing`` is a recall report; neither names a fact to
#: re-bind in this migration.
PARTICIPATING_VERDICTS: frozenset[str] = frozenset({"correct", "incorrect"})

SUMMARY_PREFIX = "reanchor_verdicts_by_stable_id:"

#: Exit codes, restated here (mirroring migrate_verdicts_carry_forward) so
#: the CLI and its tests share one vocabulary.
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


def build_stable_id_to_ids(facts_by_id: dict[str, FactEntry]) -> dict[str, list[str]]:
    """Map every non-empty cross-crawl stable fact id to the fact ids it names.

    A fact whose index entry carries no ``stable_fact_id`` (a legacy index
    written before D151) is omitted: an empty id must never match an empty
    stored id.
    """
    stable_id_to_ids: dict[str, list[str]] = {}
    for fact_id, fact in facts_by_id.items():
        stable_id = stable_fact_id_for_fact(fact)
        if stable_id:
            stable_id_to_ids.setdefault(stable_id, []).append(fact_id)
    return stable_id_to_ids


def build_key_to_ids(facts_by_id: dict[str, FactEntry]) -> dict[str, list[str]]:
    """Map every non-empty legacy ``stable_key`` to the fact ids it names.

    The fallback path for a record written before D151: a record without a
    ``stable_fact_id`` is matched by name+field+value exactly as the
    carry-forward migration does.
    """
    key_to_ids: dict[str, list[str]] = {}
    for fact_id, fact in facts_by_id.items():
        key = stable_key_for_fact(fact)
        if key:
            key_to_ids.setdefault(key, []).append(fact_id)
    return key_to_ids


def owner_person_id(fact: FactEntry) -> str:
    """The index's primary owner person id for one fact, mirroring the
    explorer's ``_index_fact_map`` join metadata: the person for
    person/warning facts, ``person_a`` for relationship/marriage facts."""
    if fact.kind in ("relationship", "marriage"):
        return (fact.owner or {}).get("person_a") or ""
    return (fact.owner or {}).get("id") or ""


@dataclass
class ReanchorPlan:
    """Planned re-anchor appends plus a name-free counts dict.

    ``entries`` are the surviving re-anchors (one per target fact id), each
    carrying the content the applier must append.  ``counts`` classifies
    every live record so an operator can see exactly what was and was not
    re-anchored.
    """

    entries: list[dict] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)

    def id_pairs(self) -> list[dict]:
        """Name-free per-re-anchor id pairs for ``--fact-ids-file``."""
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
        family data, so neither is rendered here (INV-05).  The applier
        reads ``entries`` directly; the operator sees ids only.
        """
        return {"counts": dict(self.counts), "reanchors": self.id_pairs()}

    def summary_line(self) -> str:
        counts = self.counts
        return (
            f"{SUMMARY_PREFIX} reanchored={counts.get('reanchored', 0)} "
            f"already_bound={counts.get('already_bound', 0)} "
            f"ambiguous={counts.get('ambiguous', 0)} "
            f"gone={counts.get('gone', 0)} "
            f"unverifiable={counts.get('unverifiable', 0)} "
            f"drifted={counts.get('drifted', 0)} "
            f"recalls={counts.get('recalls', 0)} "
            f"tombstoned={counts.get('tombstoned', 0)}"
        )


def _content_matches(record: dict, verdict: str, comment: str, recorded_at: str) -> bool:
    """True when *record* already carries exactly the content a re-anchor
    would append.  Used at planning time and again before appending, so a
    second ``--apply`` (or a re-plan over an already-re-anchored sidecar) is
    a no-op."""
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


def plan_reanchor(sidecar_path: Path | str, index_path: Path | str) -> ReanchorPlan:
    """Classify live sidecar records against *index_path*; return a plan.

    Pure: reads the index and sidecar, writes nothing.  ``load_review_export``
    raises loudly (OSError/ValueError) for a missing/corrupt index; a missing
    sidecar is an empty plan.
    """
    facts_by_id = load_review_export(index_path).facts_by_id
    stable_id_to_ids = build_stable_id_to_ids(facts_by_id)
    key_to_ids = build_key_to_ids(facts_by_id)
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
        "reanchored": 0,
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

        stored_stable_id = rec.get("stable_fact_id") or ""
        stored_key = rec.get("stable_key") or ""
        if stored_stable_id:
            matched_by = "stable_fact_id"
            current_identity = (
                stable_fact_id_for_fact(facts_by_id[fact_id])
                if fact_id in facts_by_id
                else ""
            )
            if fact_id in facts_by_id and current_identity != stored_stable_id:
                # The id still exists but now names a different fact: a
                # recycled id.  The stored stable id, not the id, picks the
                # target below.
                counts["drifted"] += 1
            matches = stable_id_to_ids.get(stored_stable_id, [])
            stored_identity = stored_stable_id
        elif stored_key:
            matched_by = "stable_key"
            current_identity = (
                stable_key_for_fact(facts_by_id[fact_id])
                if fact_id in facts_by_id
                else ""
            )
            if fact_id in facts_by_id and current_identity != stored_key:
                counts["drifted"] += 1
            matches = key_to_ids.get(stored_key, [])
            stored_identity = stored_key
        else:
            # Never back-fill an identity from the index: a shifted index
            # would guess the wrong fact (the bug this migration exists to
            # fix).  The record stays "not reviewed" rather than fabricated.
            counts["unverifiable"] += 1
            continue

        if not matches:
            counts["gone"] += 1
            continue
        if len(matches) > 1:
            counts["ambiguous"] += 1
            continue

        target_id = matches[0]
        target_fact = facts_by_id[target_id]
        if target_id == fact_id and current_identity == stored_identity:
            counts["already_bound"] += 1
            continue

        live_target = scan.records.get(target_id)
        # Re-run convergence guard: never re-anchor over a target whose live
        # record is at least as new as the source.  A tie keeps the live
        # record, so an operator's fresher manual re-review survives and a
        # repeat --apply cannot resurrect a superseded duplicate.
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
                # current export's identity, never the stale/conflicting
                # source one (that would re-break cross-crawl binding).
                "stable_key": stable_key_for_fact(target_fact),
                "stable_fact_id": stable_fact_id_for_fact(target_fact),
                "matched_by": matched_by,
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

    counts["reanchored"] = len(by_target)
    # Every re-anchored source is tombstoned, so one judgment yields one
    # cleared source and one live target record.
    counts["tombstoned"] = len(by_target)
    counts["superseded"] = superseded
    entries = [by_target[target] for target in sorted(by_target)]
    return ReanchorPlan(entries=entries, counts=counts)


def write_fact_ids_file(path: Path | str, plan: ReanchorPlan) -> None:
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

    ``appended`` counts LIVE (re-anchor) records written this run,
    ``tombstoned`` counts ``cleared`` source tombstones written this run,
    ``already_bound`` counts planned targets the live sidecar already
    satisfied, and ``backup_path`` is ``None`` when there was nothing to
    append (a no-op run writes no backup).  ``verified`` is False only when
    the post-append reload did not observe every intended record or its
    source tombstone.
    """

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
    """The live JSON line to append for one planned re-anchor.

    Mirrors the ``VerdictStore.record()`` shape under the TARGET fact id,
    but keeps the ORIGINAL ``recorded_at`` (instead of stamping now) so
    provenance survives and the sidecar's newest-wins ordering is
    unchanged.  ``stable_key`` and ``stable_fact_id`` are the TARGET's
    identity (derived from the current index), stored whenever non-empty
    exactly as ``record()`` would -- carrying the source's stale or
    conflicting identity here would re-break cross-crawl binding.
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
    """The ``cleared`` tombstone line to append for one re-anchored source.

    Clears the SOURCE fact id so the reviewer's single judgment appears
    once, not twice: ``VerdictStore.resolved()`` drops the cleared source
    and keeps only the live target record.  The identity fields mirror
    ``VerdictStore.clear()``'s inheritance of the prior record's
    ``stable_key``/``stable_fact_id`` (omitted when the source carried
    none), so a cleared source still reads as reviewed under either
    identity.  *recorded_at* is one ``now`` stamp for the whole batch.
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
    """True when *record* is the live sidecar record the re-anchor intended."""
    return record is not None and (
        record.get("verdict") == entry["verdict"]
        and record.get("comment", "") == entry["comment"]
        and record.get("recorded_at", "") == entry["recorded_at"]
        and record.get("stable_key", "") == entry["stable_key"]
        and record.get("stable_fact_id", "") == entry["stable_fact_id"]
    )


def _backup_path_for(sidecar_path: Path) -> Path:
    """``<sidecar>.pre-reanchor-<UTC>``; microsecond stamp keeps repeated
    operator runs (or a test loop) from colliding."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return Path(str(sidecar_path) + f".pre-reanchor-{stamp}")


def apply_reanchor(
    sidecar_path: Path | str,
    index_path: Path | str,
    *,
    plan: ReanchorPlan,
    expected_fingerprint: tuple[int, str] | None = None,
) -> ApplyResult:
    """Append *plan*'s re-anchors to the sidecar; backup first, verify after.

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

    replanned = plan_reanchor(sidecar_path, index_path)
    if replanned.entries != plan.entries or replanned.counts != plan.counts:
        raise StaleSidecarError(
            "plan no longer matches the current export; re-run the dry run"
        )

    if not plan.entries:
        return ApplyResult(appended=0, already_bound=0, tombstoned=0, backup_path=None)

    # Idempotency guard: skip entries the live file already satisfies (a
    # previous --apply, or an equivalent record written by hand).  An entry
    # is satisfied only when BOTH halves of the judgment are present: the
    # live target record with the same content AND (for a distinct source)
    # the cleared source tombstone.  A second --apply therefore appends
    # nothing and writes no backup.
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
    # recorded_at to now, which would destroy provenance and newest-wins
    # ordering.  One `now` stamp serves every tombstone in the batch.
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
        if not _entry_live_matches(
            live_after.get(entry["target_fact_id"]), entry
        ):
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
            "Re-anchor live verdicts by the review index's cross-crawl "
            "stable_fact_id (offline, name-free, dry run by default)."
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
        help="Write the backup and append the planned re-anchors.",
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
        plan = plan_reanchor(args.sidecar, args.index)
    except (OSError, ValueError) as exc:
        print(f"{SUMMARY_PREFIX} error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    result = ApplyResult(appended=0, already_bound=0, backup_path=None)
    if args.apply:
        try:
            result = apply_reanchor(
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
                "every re-anchored record; the backup remains in place",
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
