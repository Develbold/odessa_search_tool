"""Back-fill the cross-cycle ``stable_key`` into a verdict sidecar (M022/S08).

The verdict sidecar is append-only (review_verdicts): records written
before the stable_key field existed carry no key, and a re-run's shifted
person/fact ids (R083 sibling/spouse derivation) break fact_id-based
matching against a fresh export.  This script closes that gap offline:

1. It loads the source review index copy read-only via
   ``review_harness.load_review_export``, which yields ``facts_by_id``
   (fact_id -> FactEntry, the same shape the explorer's write path and the
   verdict-ground-truth gate read).
2. For every physical sidecar line it looks the record's ``fact_id`` up in
   ``facts_by_id`` and computes the record's cross-cycle key with
   ``review_verdicts.stable_key_for_fact`` (the S08 write/read helper),
   storing it as ``"stable_key"``.  A fact_id with no FactEntry -- a recall
   report (its ``missing/<12 hex>`` id is a content digest the index's fact
   ids can never equal) or a sidecar fact the index no longer lists -- is
   left unchanged and counted "missing".
3. It writes a byte-for-byte ``<sidecar>.pre-migration`` backup of the
   original, then rewrites the sidecar in place with the key back-filled on
   every derivable line.  Malformed lines are preserved verbatim (skipped
   with a stderr warning naming only the line number, never the content --
   INV-05: comments may carry real family data).
4. It prints one name-free coverage line
   ``migrate_verdicts_stable_key: backfilled=<n> missing=<m>`` (INV-05).

The migration is idempotent and order-preserving: it re-serializes every
line and re-derives the key from the fact content, so re-running it over an
already-migrated sidecar produces the identical keys and the same coverage
counts.  It never mutates the index, the PersonGraph, or any export; the
only disk writes are the backup and the rewritten sidecar (the same
annotation-only boundary review_verdicts honours, MEM046).

Usage:
  python scripts/migrate_verdicts_stable_key.py \
      --sidecar odessa_results/<base>_review_verdicts.jsonl \
      --index   odessa_results/<base>_review.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Ensure the worktree source is found before an editable install that may
# point at another checkout (same preamble as scripts/verdict_ground_truth_gate.py).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool.review_harness import load_review_export  # noqa: E402
from odessa_tool.review_verdicts import stable_key_for_fact  # noqa: E402


def backfill_record(record: dict, facts_by_id: dict) -> str:
    """Back-fill ``record["stable_key"]`` in place from the fact it names.

    Looks the record's ``fact_id`` up in *facts_by_id* (a
    ``FactEntry`` keyed by id, as ``load_review_export`` returns) and
    computes the key with ``stable_key_for_fact``.  Returns the key, or
    ``""`` when there is no FactEntry (a recall report or a drifted fact)
    or the fact's kind has no stable key -- in which case the record is
    left untouched.
    """
    fact = facts_by_id.get(record.get("fact_id"))
    if fact is None:
        return ""
    key = stable_key_for_fact(fact)
    if key:
        record["stable_key"] = key
    else:
        record.pop("stable_key", None)
    return key


def _iter_sidecar_lines(sidecar_path: Path):
    """Yield ``(raw, record)`` for every physical sidecar line, preserving
    order.  ``record`` is ``None`` for a malformed or fact_id-less line;
    ``raw`` is the original line text (without the trailing newline) so a
    skipped line can be written back verbatim."""
    with open(sidecar_path, encoding="utf-8") as fh:
        for lineno, raw in enumerate(fh, start=1):
            raw = raw.rstrip("\n")
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                print(
                    f"migrate_verdicts_stable_key: skipping malformed line {lineno} "
                    f"in {sidecar_path}",
                    file=sys.stderr,
                )
                yield raw, None
                continue
            if not obj.get("fact_id"):
                print(
                    f"migrate_verdicts_stable_key: skipping record without fact_id "
                    f"at line {lineno} in {sidecar_path}",
                    file=sys.stderr,
                )
                yield raw, None
                continue
            yield raw, obj


def migrate_sidecar(sidecar_path: Path | str, index_path: Path | str) -> tuple[int, int]:
    """Back-fill ``stable_key`` across a verdict sidecar; return counts.

    Returns ``(backfilled, missing)``: *backfilled* is the number of lines
    that gained a non-empty key, *missing* the number whose ``fact_id``
    resolved to no FactEntry (recall reports and drifted facts).  Writes a
    ``<sidecar>.pre-migration`` backup before touching the original.

    A missing sidecar is an empty migration (nothing to back-fill); a
    missing or invalid index raises the same loud OSError/ValueError that
    ``load_review_export`` raises.
    """
    sidecar_path = Path(sidecar_path)
    facts_by_id = load_review_export(index_path).facts_by_id

    if not sidecar_path.exists():
        return 0, 0

    lines = list(_iter_sidecar_lines(sidecar_path))
    backfilled = 0
    missing = 0
    out_lines: list[str] = []
    for raw, record in lines:
        if record is None:
            out_lines.append(raw)
            continue
        key = backfill_record(record, facts_by_id)
        if key:
            backfilled += 1
        else:
            missing += 1
        out_lines.append(json.dumps(record, ensure_ascii=False))

    backup_path = Path(str(sidecar_path) + ".pre-migration")
    backup_path.write_bytes(sidecar_path.read_bytes())

    with open(sidecar_path, "w", encoding="utf-8") as fh:
        for line in out_lines:
            fh.write(line + "\n")
    return backfilled, missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Back-fill the cross-cycle stable_key into a verdict sidecar "
                    "(offline, name-free).")
    parser.add_argument("--sidecar", required=True,
                        help="Path to the <base>_review_verdicts.jsonl sidecar")
    parser.add_argument("--index", required=True,
                        help="Path to the source <base>_review.json index copy")
    args = parser.parse_args(argv)

    try:
        backfilled, missing = migrate_sidecar(args.sidecar, args.index)
    except (OSError, ValueError) as exc:
        print(f"migrate_verdicts_stable_key: error: {exc}", file=sys.stderr)
        return 2

    print(
        f"migrate_verdicts_stable_key: backfilled={backfilled} missing={missing}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
