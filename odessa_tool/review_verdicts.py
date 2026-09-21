"""Verdict store for the review workbench (S03).

Contract:
- Append-only: records are never overwritten or deleted from disk; a
  ``"cleared"`` tombstone is the only way to retract a verdict, and the
  raw line stays in the file as history.
- Annotation-only: this module never mutates the PersonGraph, any export
  file, or any other artefact — it only writes to the sidecar JSONL store
  (MEM046).
- Gitignored placement: the store sits next to the review index in the
  same directory; that directory is under ``odessa_results/``, which is
  gitignored, keeping real family data out of version control (INV-05).
- Sole write path: this is the only module in the review stack that
  performs disk writes.  ``review_explorer.py`` calls this module; it does
  not open the store itself.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

VERDICT_SCHEMA_VERSION = 1

ALLOWED_VERDICTS: frozenset[str] = frozenset({"correct", "incorrect", "cleared"})


def store_path_for_index(index_path: Path) -> Path:
    """Derive the JSONL sidecar path from a ``_review.json`` index path.

    ``GruneWoltdamm_Wilhelm_review.json`` → ``GruneWoltdamm_Wilhelm_review_verdicts.jsonl``

    If the index name does not end in ``_review.json`` the fallback appends
    ``_verdicts.jsonl`` to the stem.  The result is always a sibling of the
    index (never escapes its parent directory).
    """
    name = index_path.name
    if name.endswith("_review.json"):
        stem = name[: -len("_review.json")]
        return index_path.parent / f"{stem}_review_verdicts.jsonl"
    return index_path.parent / f"{index_path.stem}_verdicts.jsonl"


class VerdictStore:
    """Append-only, resumable verdict store backed by a JSONL file."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def for_index(cls, index_path: Path) -> "VerdictStore":
        return cls(store_path_for_index(index_path))

    # ------------------------------------------------------------------
    # Read side
    # ------------------------------------------------------------------

    def load(self) -> dict[str, dict]:
        """Read all records from the JSONL file, last-line-wins per fact_id.

        A missing file is treated as an empty store (not an error).
        Malformed lines are skipped with a stderr warning that names the
        line number and the store path but never echoes the line's content
        (INV-05: comments may carry real family data).
        """
        if not self.path.exists():
            return {}

        records: dict[str, dict] = {}
        with open(self.path, encoding="utf-8") as fh:
            for lineno, raw in enumerate(fh, start=1):
                raw = raw.rstrip("\n")
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                except json.JSONDecodeError:
                    print(
                        f"review_verdicts: skipping malformed line {lineno} in {self.path}",
                        file=sys.stderr,
                    )
                    continue
                fact_id = obj.get("fact_id")
                if not fact_id:
                    print(
                        f"review_verdicts: skipping record without fact_id at line {lineno} in {self.path}",
                        file=sys.stderr,
                    )
                    continue
                records[fact_id] = obj
        return records

    def resolved(self) -> dict[str, dict]:
        """Return only live (non-cleared) verdicts."""
        return {
            fid: rec
            for fid, rec in self.load().items()
            if rec.get("verdict") != "cleared"
        }

    # ------------------------------------------------------------------
    # Write side
    # ------------------------------------------------------------------

    def record(
        self,
        *,
        fact_id: str,
        verdict: str,
        comment: str,
        person_id: str,
        fact_kind: str,
    ) -> dict:
        """Validate and append a verdict record; return the persisted dict.

        Raises ValueError for an invalid verdict or an empty fact_id.
        Guarantees exactly one physical line per call even when *comment*
        contains newline characters.
        """
        if verdict not in ALLOWED_VERDICTS:
            raise ValueError(
                f"Invalid verdict {verdict!r}; allowed: {sorted(ALLOWED_VERDICTS)}"
            )
        if not fact_id:
            raise ValueError("fact_id must be a non-empty string")

        entry = {
            "schema_version": VERDICT_SCHEMA_VERSION,
            "fact_id": fact_id,
            "verdict": verdict,
            "comment": comment,
            "person_id": person_id,
            "fact_kind": fact_kind,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        self._append(entry)
        return entry

    def clear(self, *, fact_id: str, person_id: str, fact_kind: str) -> dict:
        """Append a ``"cleared"`` tombstone for *fact_id*; return the record."""
        return self.record(
            fact_id=fact_id,
            verdict="cleared",
            comment="",
            person_id=person_id,
            fact_kind=fact_kind,
        )

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _append(self, entry: dict) -> None:
        line = json.dumps(entry, ensure_ascii=False)
        assert "\n" not in line, "json.dumps produced an embedded newline"
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
